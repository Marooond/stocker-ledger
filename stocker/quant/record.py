"""SPEC section 9: scores for finished forecasts. Pure: everything comes from the rows passed in, so anyone can recalculate it.

A row is one finished forecast:
  day        the trading day it was made for (ISO date)
  p_up, S    what it said
  base_rate  how often the share had risen over the same timeframe, measured when the forecast was made, or None
  ret, index_ret   what happened to the share and to its index, as simple returns
  in50, in80, in95  whether the final price was inside each range
  cost       the round-trip cost as a fraction
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence

import numpy as np
from scipy.stats import rankdata

from .common import clip

NEEDED = 1600            # independent forecasts needed to show an IC of 0.05 with t = 2
PRIOR_IC, IC_MAX = 0.03, 0.05
MIN_DAYS = 20            # daily values before an average is given an error bar
WARN_DAYS, RECENT = 60, 30
MIN_SHARES = 5           # shares in one day before their ranking means anything
BINS = (0.0, 0.48, 0.50, 0.52, 0.54, 1.0)


def newey_west(x: Sequence[float], lags: int) -> float | None:
    """Standard error of a mean when neighbouring values overlap (Bartlett weights). None if it cannot be estimated."""
    x = np.asarray(x, float)
    n = len(x)
    if n < 2 or n <= lags:
        return None
    e = x - x.mean()
    var = e @ e / n
    for k in range(1, lags + 1):
        var += 2 * (1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n
    var *= n / (n - 1)
    return math.sqrt(var / n) if var > 1e-18 else None


def spearman(a: Sequence[float], b: Sequence[float]) -> float | None:
    if len(a) < MIN_SHARES or len(set(a)) < 2 or len(set(b)) < 2:
        return None
    return float(np.corrcoef(rankdata(a), rankdata(b))[0, 1])


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if not n:
        return None
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def ic_used(n_effective: float, observed: float | None, prior: float = PRIOR_IC, top: float = IC_MAX) -> float:
    """IC used = (1600 x 0.03 + n x IC observed) / (1600 + n), held between 0 and 0.05."""
    if observed is None or n_effective <= 0:
        return clip(prior, 0, top)
    return clip((NEEDED * prior + n_effective * observed) / (NEEDED + n_effective), 0, top)


def _mean(x) -> float | None:
    x = list(x)
    return math.fsum(x) / len(x) if x else None


def _daily(rows: Sequence[dict], f) -> list[float]:
    """One average per trading day, in date order, so a day with many shares does not count many times."""
    days = defaultdict(list)
    for r in rows:
        if (v := f(r)) is not None:
            days[r["day"]].append(v)
    return [_mean(days[d]) for d in sorted(days)]


def _brier(p: float | None, r: dict) -> float | None:
    return None if p is None else (p - (r["ret"] > 0)) ** 2


def _versus(rows: Sequence[dict], other, h: int) -> dict | None:
    """Average Brier gap to a simple guess on the same forecasts. Negative means the app did better."""
    gaps = _daily(rows, lambda r: None if other(r) is None else _brier(r["p_up"], r) - _brier(other(r), r))
    if not gaps:
        return None
    se = newey_west(gaps, h - 1) if len(gaps) >= MIN_DAYS else None
    return {"brier": _mean(b for r in rows if (b := _brier(other(r), r)) is not None), "gap": _mean(gaps), "se": se,
            "t": _mean(gaps) / se if se else None, "recent_gap": _mean(gaps[-RECENT:]), "days": len(gaps)}


def score(rows: Sequence[dict], h: int, prior: float = PRIOR_IC, top: float = IC_MAX) -> dict:
    """Everything the Track record page shows for one timeframe of h trading days."""
    n, days = len(rows), len({r["day"] for r in rows})
    out = {"n": n, "days": days, "needed": NEEDED, "n_effective": 0.0, "progress": 0.0, "ic": None, "ic_se": None, "ic_t": None, "ic_days": 0,
           "ic_used": clip(prior, 0, top), "warning": False, "level": "Low"}
    if not n:
        return out
    up = [r["ret"] > 0 for r in rows]
    called = [(r["p_up"] > 0.5) == u for r, u in zip(rows, up) if r["p_up"] != 0.5]
    out |= {"rose": sum(up), "hits": sum(called), "misses": len(called) - sum(called), "brier": _mean(_brier(r["p_up"], r) for r in rows),
            "coin": _versus(rows, lambda r: 0.5, h), "own_rate": _versus(rows, lambda r: r["base_rate"], h),
            "coverage": {k: _mean(float(r["in" + k]) for r in rows) for k in ("50", "80", "95")}}

    out["calibration"] = []
    for lo, hi in zip(BINS, BINS[1:]):
        got = [r for r in rows if lo <= r["p_up"] < hi or (hi == 1.0 and r["p_up"] == 1.0)]
        k = sum(r["ret"] > 0 for r in got)
        out["calibration"].append({"from": lo, "to": hi, "n": len(got), "said": _mean(r["p_up"] for r in got),
                                   "rose": k / len(got) if got else None, "likely": wilson(k, len(got))})

    # Would acting on strong signals have beaten simply holding the index tracker, after costs on both?
    strong = [r for r in rows if r["S"] >= 0.5]
    out["strong"] = {"n": len(strong), "share_after_cost": _mean(r["ret"] - r["cost"] for r in strong),
                     "index_after_cost": _mean(r["index_ret"] - r["cost"] for r in strong if r["index_ret"] is not None)}

    by_day = defaultdict(list)
    for r in rows:
        if r["index_ret"] is not None:
            by_day[r["day"]].append((r["S"], r["ret"] - r["index_ret"]))
    ics = [v for d in sorted(by_day) if (v := spearman(*zip(*by_day[d]))) is not None]
    out["ic_series"] = ics
    out["ic_days"], out["ic"] = len(ics), _mean(ics)
    if len(ics) >= MIN_DAYS and (se := newey_west(ics, h - 1)):
        out["ic_se"], out["ic_t"] = se, out["ic"] / se
        # For independent forecasts the error of an IC is about 1/sqrt(n), so 1/se^2 is the number this record is worth.
        # Overlapping timeframes can never be worth more than the forecasts divided by their length.
        out["n_effective"] = min(1 / se ** 2, n / h)
    out["progress"] = min(1.0, out["n_effective"] / NEEDED)
    out["ic_used"] = ic_used(out["n_effective"], out["ic"], prior, top)

    guesses = [g for g in (out["coin"], out["own_rate"]) if g]
    out["warning"] = days >= WARN_DAYS and all(g["gap"] > 0 and g["recent_gap"] > 0 for g in guesses)
    better = all(g["gap"] < 0 for g in guesses) and 0.75 <= out["coverage"]["80"] <= 0.87
    if better and out["ic_t"] is not None and not out["warning"]:
        if out["n_effective"] >= NEEDED and out["ic_t"] >= 3:
            out["level"] = "High"
        elif out["n_effective"] >= NEEDED / 4 and out["ic_t"] >= 2:
            out["level"] = "Medium"
    return out


def past_rate(closes: Sequence[float], h: int, least: int = 60) -> float | None:
    """How often the price was higher h trading days later, using only the closes given."""
    n = len(closes) - h
    return sum(closes[i + h] > closes[i] for i in range(n)) / n if n >= least else None
