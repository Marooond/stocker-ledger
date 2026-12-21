"""How far may a share move? The price-range model chosen by research/volatility_study.py.

Two models each predict a share's variance over the next 1, 5 or 21 trading days, and the app uses their geometric average:
  1. Log-HAR: a straight-line model on daily, weekly, monthly and half-yearly volatility, the VIX and recent falls.
  2. Boosted trees on the same seven inputs.
Both learn from about 12 years of open, high, low and close prices for the followed shares, using only outcomes already known.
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


class RangeModel:
    """Fitted models held in memory. `sigma_d(ticker, horizon)` returns a daily volatility for that timeframe."""

    def __init__(self, conn, shares: dict):
        conn.executescript(SCHEMA)
        def get(sym):
            rows = conn.execute("SELECT * FROM bars WHERE symbol=? ORDER BY date", (sym,)).fetchall()
            return (np.array([r["date"] for r in rows], "datetime64[D]"),
                    np.array([[r[k] for r in rows] for k in ("open", "high", "low", "close")], float))
        vd, v = get(VIX)
        if not len(vd):
            raise SourceError("The VIX history has not arrived yet")
        self.last, self.pred, self.coef, parts = {}, {}, {}, []
        for s in shares["shares"]:
            d, a = get(s["id"])
            if len(d) < 500:
                continue
            r, rv = daily_variance(*a)
            f = inputs(d[1:], r, rv, vd, v[3])
            parts.append((s["id"], d[1:], r, rv, f))
            if np.isfinite(f[-1]).all():
                self.last[s["id"]] = (str(d[-1]), f[-1:])
        if len(parts) < 10:
            raise SourceError(f"Only {len(parts)} shares have enough price history")
        self.rows = {}
        for k, m in H.items():
            f = np.concatenate([p[4] for p in parts])
            y, var = (np.concatenate([outcomes(p[1], p[2], p[3], m)[j] for p in parts]) for j in (0, 1))
            ok = np.isfinite(f).all(1) & np.isfinite(y)
            self.pred[k], self.coef[k] = fit_pair(f[ok], y[ok], var[ok], m)
            self.rows[k] = int(ok.sum())
        self.shares = len(parts)

    def sigma_d(self, ticker: str, horizon: str, market: str, now) -> dict | None:
        """None when this share's history is missing or behind."""
        if ticker not in self.last:
            return None
        day, x = self.last[ticker]
        finished = calendars.last_finished_session(market, now, yahoo.SETTLE)
        if day < calendars.add_sessions(market, finished, -2).isoformat():
            return None
        har, tree = (math.sqrt(float(g(x)[0])) for g in self.pred[horizon])
        s = math.sqrt(har * tree)
        return {"sigma_d": s, "har": har, "trees": tree, "as_of": day} if math.isfinite(s) and 1e-4 < s < 0.5 else None
