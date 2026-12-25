"""Scores for an added algorithm against the version in use. Pure: the past test and the live test share this file.

Every comparison is made on the same forecasts, averaged within each trading day, and given a Newey-West error because
neighbouring forecasts overlap. A negative Brier or range gap means the new version did better.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from scipy.stats import norm, rankdata

from .record import newey_west

EULER = 0.5772156649
MIN_DAYS = 20
SIGNALS = ("factor", "combiner", "probability", "news_scorer")
SHADOW_DAYS = 60
DSR = 0.95
MISS = 10  # the 80% range score adds 10 times any amount by which the price ended outside (2 / 0.2)


def sharpe(returns: Sequence[float]) -> dict | None:
    """The Sharpe ratio of one period's returns, with what is needed to judge it later."""
    x = np.asarray(returns, float)
    if len(x) < MIN_DAYS or x.std(ddof=1) < 1e-12:
        return None
    z = (x - x.mean()) / x.std()
    return {"sharpe": float(x.mean() / x.std(ddof=1)), "skew": float((z**3).mean()), "kurtosis": float((z**4).mean()), "periods": len(x)}


def deflate(s: dict | None, trials: Sequence[float]) -> dict | None:
    """Deflated Sharpe ratio, Bailey and Lopez de Prado (2014). `trials` holds the Sharpe ratio of every version tried, this one included.

    SR0 = sqrt(Var(SR)) x [(1 - g) x Zinv(1 - 1/N) + g x Zinv(1 - 1/(N e))]
    DSR = Z((SR - SR0) x sqrt(T - 1) / sqrt(1 - skew x SR + (kurtosis - 1)/4 x SR^2))
    With few versions their spread is badly measured, so it is never taken to be smaller than chance alone would give, 1/(T - 1).
    """
    if not s:
        return None
    sr, t, n = s["sharpe"], s["periods"], max(1, len(trials))
    var = max(float(np.var(trials, ddof=1)) if n > 1 else 0.0, 1 / (t - 1))
    bar = math.sqrt(var) * ((1 - EULER) * norm.ppf(1 - 1 / n) + EULER * norm.ppf(1 - 1 / (n * math.e))) if n > 1 else 0.0
    spread = max(1 - s["skew"] * sr + (s["kurtosis"] - 1) / 4 * sr**2, 1e-9)
    return {"sharpe": sr, "bar": float(bar), "dsr": float(norm.cdf((sr - bar) * math.sqrt(t - 1) / math.sqrt(spread))), "periods": t, "trials": n}


def daily(day, values) -> np.ndarray:
    """The average for each day, in date order."""
    day, values = np.asarray(day), np.asarray(values, float)
    ok = np.isfinite(values)
    _, i = np.unique(day[ok], return_inverse=True)
    return np.bincount(i, values[ok]) / np.bincount(i) if ok.any() else np.array([])


def mean_t(x, lags: int) -> tuple[float | None, float | None]:
    x = np.asarray(x, float)
    if not len(x):
        return None, None
    se = newey_west(x, lags) if len(x) >= MIN_DAYS else None
    return float(x.mean()), float(x.mean() / se) if se else None


def calibration_error(p, up, bins: int = 10) -> float:
    """Average gap between the chance given and how often it happened, over ten equal-sized groups."""
    p, up = np.asarray(p, float), np.asarray(up, float)
    groups = np.array_split(np.argsort(p, kind="stable"), min(bins, len(p)))
    return float(sum(len(g) * abs(p[g].mean() - up[g].mean()) for g in groups) / len(p))


def day_ics(day, group, score, excess, least: int = 5) -> dict:
    """Rank skill for each day: worked out within each group (market), then averaged by the number of shares."""
    day, group, score, excess = map(np.asarray, (day, group, score, excess))
    total: dict = {}
    ok = np.isfinite(score) & np.isfinite(excess)
    order = np.lexsort((group[ok], day[ok]))
    d, g, s, e = day[ok][order], group[ok][order], score[ok][order], excess[ok][order]
    cuts = np.flatnonzero((d[1:] != d[:-1]) | (g[1:] != g[:-1])) + 1 if len(d) else []
    for i in np.split(np.arange(len(d)), cuts):
        if len(i) < least or np.ptp(s[i]) == 0 or np.ptp(e[i]) == 0:
            continue
        a, b = rankdata(s[i]), rankdata(e[i])
        n, x = total.get(d[i[0]], (0, 0.0))
        total[d[i[0]]] = (n + len(i), x + len(i) * float(np.corrcoef(a, b)[0, 1]))
    return {k: x / n for k, (n, x) in sorted(total.items())}


def signals(day, group, excess, up, new: dict, old: dict, lags: int, raw=None) -> dict:
    """new and old hold "S" (what ranks the shares) and "p" (the chance of rising). raw is a factor's own score."""
    a, b = day_ics(day, group, new["S"], excess), day_ics(day, group, old["S"], excess)
    # On a day when one of them ranks every share the same, it showed no skill.
    gap = [a.get(k, 0.0) - b.get(k, 0.0) for k in sorted(set(a) | set(b))]
    bn, bo = ((np.asarray(x["p"]) - up) ** 2 for x in (new, old))
    out = {"days": len(np.unique(day)), "n": len(up), "ic_new": mean_t(list(a.values()), lags)[0], "ic_old": mean_t(list(b.values()), lags)[0]}
    out["ic_gap"], out["ic_gap_t"] = mean_t(gap, lags)
    out["brier_new"], out["brier_old"] = float(bn.mean()), float(bo.mean())
    out["brier_gap"], out["brier_t"] = mean_t(daily(day, bn - bo), lags)
    out["cal_new"], out["cal_old"] = calibration_error(new["p"], up), calibration_error(old["p"], up)
    out["raw_ic"], out["raw_t"] = mean_t(list(day_ics(day, group, raw, excess).values()), lags) if raw is not None else (None, None)
    out["same_order"] = a.keys() == b.keys() and bool(np.allclose(gap, 0, atol=1e-12))
    out["same"] = bool(np.allclose(new["S"], old["S"], atol=1e-9) and np.allclose(new["p"], old["p"], atol=1e-9))
    return out


def range_loss(y, lo, hi) -> np.ndarray:
    return (hi - lo) + MISS * np.maximum(lo - y, 0) + MISS * np.maximum(y - hi, 0)


def range_scores(day, y, new: tuple, old: tuple, lags: int) -> dict:
    """y is the log return, new and old are (low, high) of the 80% range as log returns. Each share counts by the size of its own usual range."""
    y, unit = np.asarray(y), np.asarray(old[1]) - np.asarray(old[0])
    ln, lo = range_loss(y, *new) / unit, range_loss(y, *old) / unit
    held = [float(((y >= a) & (y <= b)).mean()) for a, b in (new, old)]
    gap, t = mean_t(daily(day, ln - lo), lags)
    return {"days": len(np.unique(day)), "n": len(y), "in80_new": held[0], "in80_old": held[1], "range_gap_pct": 100 * gap / float(daily(day, lo).mean()), "range_t": t,
            "same": bool(np.allclose(ln, lo, atol=1e-9))}


def exit_scores(day, gap, lags: int) -> dict:
    """gap is the return with the new exit rule minus the return with the app's own, for the same pretend purchase."""
    d = daily(day, gap)
    m, t = mean_t(d, lags)
    return {"days": len(d), "n": len(gap), "gap_pct": 100 * m if m is not None else None, "gap_t": t, "changed": float(np.mean(np.abs(gap) > 1e-12)) if len(gap) else 0.0,
            "same": bool(np.allclose(gap, 0, atol=1e-12))}


# ---------- may it be switched on? ----------

def _better(point: str, r: dict) -> tuple[bool, float, str]:
    """Is it ahead, how sure (t, larger is better), and in words."""
    if point == "volatility":
        return r["range_gap_pct"] < 0, -(r["range_t"] or 0), f"range score {abs(r['range_gap_pct']):.2f}% {'better' if r['range_gap_pct'] < 0 else 'worse'}"
    if point == "exit_rule":
        return r["gap_pct"] > 0, r["gap_t"] or 0, f"{r['gap_pct']:+.3f}% a trade"
    ic, br = r["ic_gap"] or 0, -(r["brier_gap"] or 0)
    ti, tb = r["ic_gap_t"] or 0, -(r["brier_t"] or 0)
    return (ic > 0, ti, f"ranking skill {ic:+.4f}") if ti >= tb else (br > 0, tb, f"Brier score {-br:+.5f}")


def _calibrated(point: str, r: dict) -> tuple[bool, str]:
    if point == "volatility":
        a, b = abs(r["in80_new"] - 0.8), abs(r["in80_old"] - 0.8)
        return a <= b + 0.01, f"80% range held {r['in80_new']:.1%}, against {r['in80_old']:.1%} now"
    return r["cal_new"] <= r["cal_old"] + 0.005, f"chances were off by {r['cal_new']:.2%} on average, against {r['cal_old']:.2%} now"


def gates(point: str, timeframes: Sequence[str], choosing: dict | None, final: dict | None, shadow: dict | None, needed_days: int = SHADOW_DAYS) -> list[dict]:
    """Every condition for the switch, each with ok True, False or None (not known yet). All must be True.

    choosing, final and shadow map a timeframe to its scores. choosing or final may be {"untestable": reason}.
    """
    out, signal = [], point in SIGNALS
    live_only = bool(choosing and "untestable" in choosing)

    def row(label: str, results: dict | None, test, waiting: str) -> None:
        if results is None or any(h not in results for h in timeframes):
            out.append({"label": label, "ok": None, "detail": waiting})
            return
        got = [(h, *test(results[h])) for h in timeframes]
        out.append({"label": label, "ok": all(ok for _, ok, _ in got), "detail": "; ".join(f"{h}: {why}" for h, _, why in got)})

    def sure(need: float):
        def f(r):
            ahead, t, why = _better(point, r)
            return ahead and t >= need, f"{why}, strength {t:.1f}"
        return f

    if live_only:
        out.append({"label": "Past prices", "ok": True, "detail": choosing["untestable"] + " So it must prove itself live, to the stricter level"})
    else:
        first, last = (3, 2) if signal else (2, 2)
        if point == "factor":
            row("Its own score predicts returns, strength 3 or more", choosing, lambda r: ((r["raw_t"] or 0) >= 3, f"skill {r['raw_ic'] or 0:+.4f}, strength {r['raw_t'] or 0:.1f}"), "Run the past test")
            row("Beats the version in use, 2018 to 2023", choosing, lambda r: (_better(point, r)[0], _better(point, r)[2]), "Run the past test")
        else:
            row(f"Beats the version in use, 2018 to 2023, strength {first} or more", choosing, sure(first), "Run the past test")
        if point != "volatility":
            row("Still pays after costs and luck", choosing, lambda r: (bool(r.get("deflated")) and r["deflated"]["dsr"] > DSR,
                f"{r['deflated']['dsr']:.0%} sure, needs {DSR:.0%}" if r.get("deflated") else "not enough separate periods"), "Run the past test")
        row(f"Beats it again from 2024 on, strength {last} or more", final, sure(last), "Open the final period")
        if point != "exit_rule":
            row("Calibration no worse from 2024 on", final, lambda r: _calibrated(point, r), "Open the final period")
    days = min((shadow or {}).get(h, {}).get("days", 0) for h in timeframes)
    out.append({"label": f"{needed_days} trading days of live results", "ok": days >= needed_days or None, "detail": f"{days} of {needed_days}"})
    need = 3 if live_only and signal else 2
    ready = shadow if days >= needed_days else None
    row(f"Beats the version in use live, strength {need} or more", ready, sure(need), "Waiting for live results")
    if point != "exit_rule":
        row("Live calibration no worse", ready, lambda r: _calibrated(point, r), "Waiting for live results")
    return out
