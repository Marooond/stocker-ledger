"""How far may a share move? The price-range model chosen by research/volatility_study.py and research/methods_study.py.

Four models each predict a share's variance over the next 1, 5 or 21 trading days, and the app uses their geometric average:
  1. Log-HAR: a straight-line model on daily, weekly, monthly and half-yearly volatility, the VIX and recent falls.
  2. Boosted trees on the same seven inputs.
  3. GJR-GARCH, fitted to each share's own daily returns.
  4. A small neural network on the same seven inputs.
All learn from about 12 years of prices for the followed shares, using only outcomes already known.
The brief's own formula (EWMA) stays as the fallback, and is always shown beside the result.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import timedelta
from urllib.parse import quote as urlquote

import numpy as np

from stocker import calendars, db, permissions
from stocker.adapters import yahoo
from stocker.adapters.base import BROWSER_UA, SourceError, fetch, json_of
from stocker.quant import methods

log = logging.getLogger(__name__)
H = {"1d": 1, "1w": 5, "1m": 21}
FLOOR = 1e-6
VIX = "VIX"
INPUTS = ["today", "last 5 days", "last 21 days", "last 126 days", "VIX", "fall today", "average fall over 5 days"]
SCHEMA = """CREATE TABLE IF NOT EXISTS bars(symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL,
  PRIMARY KEY(symbol, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS bars_fetched(symbol TEXT PRIMARY KEY, last_session TEXT NOT NULL);"""


# ---------- pure maths, shared with the study ----------

def roll(x, n):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def daily_variance(o, h, l, c):
    """Range-based (Garman-Klass) variance plus the overnight gap. Less noisy than squared daily returns.

    Free data contains some impossible highs and lows (Shell, 7 November 2019: a high 770 times the low), so a
    day's value may not exceed 25 times the median of the 21 days before it, unless the close itself moved that much.
    """
    r, gap = np.diff(np.log(c)), np.log(o[1:] / c[:-1])
    gk = np.maximum(0.5 * np.log(h[1:] / l[1:]) ** 2 - (2 * math.log(2) - 1) * np.log(c[1:] / o[1:]) ** 2, 0)
    rv = gk + gap**2 + FLOOR
    for i in range(21, len(rv)):
        rv[i] = min(rv[i], max(25 * np.median(rv[i - 21:i]), 2 * r[i] ** 2))
    return r, rv


def inputs(days, r, rv, vix_days, vix_close):
    # The VIX closes after London, so every share uses the VIX of an earlier date.
    j = np.searchsorted(vix_days, days) - 1
    vix = np.where(j >= 0, vix_close[np.maximum(j, 0)], np.nan)
    with np.errstate(invalid="ignore"):
        return np.column_stack([np.log(rv), np.log(roll(rv, 5)), np.log(roll(rv, 21)), np.log(roll(rv, 126)),
                                np.log((vix / 100) ** 2 / 252), np.minimum(r, 0), np.minimum(roll(r, 5), 0)])


def outcomes(days, r, rv, m):
    """For each day: the return over the next m days, the average variance over them, and the day the answer is known."""
    n, idx = len(r), np.arange(max(0, len(r) - m))
    y, v, known = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.datetime64("2100-01-01"))
    cum, cv = np.insert(np.cumsum(r), 0, 0), np.insert(np.cumsum(rv), 0, 0)
    y[idx], v[idx], known[idx] = cum[idx + 1 + m] - cum[idx + 1], (cv[idx + 1 + m] - cv[idx + 1]) / m, days[idx + m]
    return y, v, known


def ols(X, y):
    return np.linalg.lstsq(np.column_stack([np.ones(len(X)), X]), y, rcond=None)[0]


def fit_pair(f, y, v, m):
    """Fit both models. Each is scaled by one number so its average variance matches past squared returns."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    ly, base, target = np.log(v), f[:, 2], float(np.mean(y**2)) / m
    co = ols(f, ly)
    tree = HistGradientBoostingRegressor(max_iter=150, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=200,
                                         l2_regularization=1.0, random_state=0).fit(f, ly - base)
    raw = [lambda x: np.exp(co[0] + x @ co[1:]), lambda x: np.exp(tree.predict(x) + x[:, 2])]
    scale = [target / float(np.mean(g(f))) for g in raw]
    return [lambda x, g=g, s=s: g(x) * s for g, s in zip(raw, scale)], co


# ---------- in the app ----------

def _symbols(shares: dict) -> list[tuple[str, str, str]]:
    return [(s["id"], s["yahoo"], s["market"]) for s in shares["shares"]] + [(VIX, "^VIX", "US")]


def refresh_bars(ctx) -> dict:
    """Fetch the long history once per finished session. About 21 requests."""
    ctx.conn.executescript(SCHEMA)
    out = {"fetched": 0, "errors": []}
    if not permissions.allowed(yahoo.KEY, "store"):
        return out | {"errors": ["Storing Yahoo data is not allowed in config/sources.json"]}
    for sym, ysym, market in _symbols(ctx.cfg["shares"]):
        last = calendars.last_finished_session(market, ctx.now(), yahoo.SETTLE)
        row = ctx.conn.execute("SELECT last_session FROM bars_fetched WHERE symbol=?", (sym,)).fetchone()
        if row and row["last_session"] >= last.isoformat():
            continue
        try:
            r = fetch(ctx, yahoo.KEY, yahoo.URL + urlquote(ysym, safe="^="), params={"range": "12y", "interval": "1d"},
                      headers={"User-Agent": BROWSER_UA})
            bars = parse_bars(json_of(r), market, last)
            if len(bars) < 500:
                raise SourceError(f"only {len(bars)} days came back")
            with ctx.conn:
                ctx.conn.execute("DELETE FROM bars WHERE symbol=?", (sym,))
                ctx.conn.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?)", [(sym, *b) for b in bars])
                ctx.conn.execute("INSERT OR REPLACE INTO bars_fetched VALUES(?,?)", (sym, last.isoformat()))
            out["fetched"] += 1
        except Exception as e:  # a missing history only means the simpler model is used
            out["errors"].append(f"{sym}: {e}")
            if len(out["errors"]) >= 3:
                break
    return out


def parse_bars(data: dict, market: str, last) -> list[tuple]:
    from datetime import UTC, datetime
    try:
        res = data["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        stamps, cols = res["timestamp"], [q[k] for k in ("open", "high", "low", "close")]
    except (KeyError, TypeError, IndexError) as e:
        raise SourceError("The price reply was not in the expected format") from e
    out = {}
    for t, *v in zip(stamps, *cols):
        day = datetime.fromtimestamp(t, UTC).astimezone(calendars.ZONES[market]).date()
        if day <= last and all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in v) and v[1] >= v[2]:
            out[day.isoformat()] = (day.isoformat(), *map(float, v))
    return [out[d] for d in sorted(out)]


PARTS = ("har", "trees", "garch", "net")
REPLAY_DAYS = 252


def load_panel(conn, shares: dict) -> list[dict]:
    """Every share's history, inputs and outcomes, ready for training."""
    conn.executescript(SCHEMA)

    def get(sym):
        rows = conn.execute("SELECT * FROM bars WHERE symbol=? ORDER BY date", (sym,)).fetchall()
        return (np.array([r["date"] for r in rows], "datetime64[D]"),
                np.array([[r[k] for r in rows] for k in ("open", "high", "low", "close")], float))

    vd, v = get(VIX)
    if not len(vd):
        raise SourceError("The VIX history has not arrived yet")
    out = []
    for s in shares["shares"]:
        d, a = get(s["id"])
        if len(d) < 500:
            continue
        r, rv = daily_variance(*a)
        days = d[1:]
        out.append({"id": s["id"], "days": days, "close": a[3][1:], "r": r, "f": inputs(days, r, rv, vd, v[3]),
                    "y": {k: outcomes(days, r, rv, m) for k, m in H.items()}})
    if len(out) < 10:
        raise SourceError(f"Only {len(out)} shares have enough price history")
    return out


class Fitted:
    """The four models, trained on outcomes known before `until` (everything known, if None)."""

    def __init__(self, panel: list[dict], until=None):
        self.pooled, self.garch, self.surprise, self.coef, self.rows = {}, {}, {}, {}, {}
        for p in panel:
            self.garch[p["id"]] = methods.gjr_fit(p["r"] if until is None else p["r"][p["days"] < until])
        for k, m in H.items():
            f = np.concatenate([p["f"] for p in panel])
            y, var, known = (np.concatenate([p["y"][k][j] for p in panel]) for j in range(3))
            ok = np.isfinite(f).all(1) & np.isfinite(y)
            if until is not None:
                ok &= known < until
            pair, self.coef[k] = fit_pair(f[ok], y[ok], var[ok], m)
            self.pooled[k], self.rows[k] = [*pair, methods.net_fit(f[ok], y[ok], var[ok], m)], int(ok.sum())
            pos = np.concatenate([np.full(len(p["y"][k][0]), n) for n, p in enumerate(panel)])
            har = np.full(len(y), np.nan)
            har[ok] = pair[0](f[ok])
            everyone = methods.past_surprises(y[ok], har[ok], m)
            for n, p in enumerate(panel):
                mine = ok & (pos == n)
                self.surprise[p["id"], k] = methods.past_surprises(y[mine], har[mine], m) if mine.sum() > 500 else everyone

    def sigmas(self, p: dict, k: str, at) -> dict[str, np.ndarray]:
        """Daily volatility from each model on the days `at` (positions in this share's history), and their average, `sigma_d`."""
        x, m, g = p["f"][at], H[k], self.garch[p["id"]]
        var = dict(zip(("har", "trees", "net"), (f(x) for f in self.pooled[k])))
        if g:
            var["garch"] = methods.gjr_average(methods.gjr_path(p["r"], g), g, m)[at]
        out = {n: np.sqrt(v) for n, v in var.items()}
        return out | {"sigma_d": np.exp(np.mean([np.log(v) for v in out.values()], 0))}


class RangeModel:
    """Trained models held in memory. `sigma_d(ticker, horizon)` returns the daily volatilities for that timeframe."""

    def __init__(self, conn, shares: dict):
        panel = load_panel(conn, shares)
        self.fitted = Fitted(panel)
        self.coef, self.rows, self.shares = self.fitted.coef, self.fitted.rows, len(panel)
        self.last = {p["id"]: (str(p["days"][-1]), {k: {n: float(v[0]) for n, v in self.fitted.sigmas(p, k, [-1]).items()} for k in H})
                     for p in panel if np.isfinite(p["f"][-1]).all()}

    def sigma_d(self, ticker: str, horizon: str, market: str, now) -> dict | None:
        """None when this share's history is missing or behind."""
        if ticker not in self.last:
            return None
        day, by = self.last[ticker]
        finished = calendars.last_finished_session(market, now, yahoo.SETTLE)
        if day < calendars.add_sessions(market, finished, -2).isoformat():
            return None
        s = by[horizon]
        return s | {"as_of": day} if math.isfinite(s["sigma_d"]) and 1e-4 < s["sigma_d"] < 0.5 else None


def replay(conn, shares: dict, drift: float, shape) -> dict[str, dict]:
    """What each range method would have said over the past year, from models that had seen nothing later than the year's start.

    These are not saved forecasts. They leave out news, so they show ranges only. One point every 5 trading days, and for the
    1-month timeframe the ranges overlap. `shape(method, z, mu, sig, price)` returns the ranges, so the app's own code draws them.
    """
    panel = load_panel(conn, shares)
    start = np.sort(np.unique(np.concatenate([p["days"] for p in panel])))[-REPLAY_DAYS]
    fit, out = Fitted(panel, start), {}
    for p in panel:
        out[p["id"]] = {}
        at = np.arange(len(p["days"]))[::-5][::-1]
        at = at[(p["days"][at] >= start) & np.isfinite(p["f"][at]).all(1)]
        ewma = np.sqrt(ewma_path(p["r"]))
        for k in ("1w", "1m"):
            m, use = H[k], [i for i in at if i + H[k] < len(p["days"])]
            if not use:
                continue
            sig = fit.sigmas(p, k, use) | {"riskmetrics": ewma[use]}
            rows = {n: [] for n in REPLAYED}
            for j, i in enumerate(use):
                price, end = float(p["close"][i]), float(p["close"][i + m])
                for n, src in REPLAYED.items():
                    s = float(sig.get(src, sig["sigma_d"])[j]) * math.sqrt(m)
                    lo, hi = shape(n, fit.surprise[p["id"], k], drift * m, s, price)["80"]
                    rows[n].append([str(p["days"][i]), str(p["days"][i + m]), price, lo, hi, end])
            out[p["id"]][k] = rows
    return out


REPLAYED = {"ledger": "sigma_d", "har": "har", "trees": "trees", "net": "net", "garch": "garch", "riskmetrics": "riskmetrics", "history": "har"}


def ewma_path(r, decay: float = 0.94):
    from scipy.signal import lfilter
    return lfilter([1 - decay], [1, -decay], r**2, zi=[decay * float(np.mean(r[:60] ** 2))])[0]
