"""How far may a share move? The price-range model chosen by research/volatility_study.py and research/methods_study.py.

Four models each predict a share's variance over the next 1, 5 or 21 trading days, and the app uses their geometric average:
  1. Log-HAR: a straight-line model on daily, weekly, monthly and half-yearly volatility, how rough the US market was, and recent falls.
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
from datetime import date
from urllib.parse import quote as urlquote

import numpy as np

from stocker import calendars, db, permissions
from stocker.adapters import alpaca
from stocker.adapters.base import SourceError, check_on
from stocker.quant import methods

log = logging.getLogger(__name__)
H = {"1d": 1, "1w": 5, "1m": 21}
FLOOR = 1e-6
FIRST_DAY = date(2016, 1, 1)  # the earliest the free plan gives
MARKET = "MARKET"  # how rough the US market was, worked out here from the followed US shares and kept beside their prices
MARKET_SHARES = 10  # the fewest shares it may be worked out from
INPUTS = ["today", "last 5 days", "last 21 days", "last 126 days", "US market, last 5 days", "fall today", "average fall over 5 days"]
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


def inputs(days, r, rv, market_days, market_level):
    # New York closes after London, so every share uses the US market of an earlier date.
    j = np.searchsorted(market_days, days) - 1
    market = np.where(j >= 0, market_level[np.maximum(j, 0)], np.nan)
    with np.errstate(invalid="ignore"):
        return np.column_stack([np.log(rv), np.log(roll(rv, 5)), np.log(roll(rv, 21)), np.log(roll(rv, 126)),
                                np.log((market / 100) ** 2 / 252), np.minimum(r, 0), np.minimum(roll(r, 5), 0)])


def market_level(found: list[tuple]) -> tuple[np.ndarray, np.ndarray]:
    """(days, the middle US share's average daily variance over the last 5 days, as a yearly volatility in percent).

    It replaced the VIX on 30 December 2026, because the VIX's owner does not allow it to be stored without consent. On 114,000 past
    forecasts the ranges were as good (research/market_input_study.py). `found` is [(days, daily variance)], one for each US share."""
    days = np.unique(np.concatenate([d for d, _ in found]))
    grid = np.full((len(found), len(days)), np.nan)
    for i, (d, rv) in enumerate(found):
        grid[i, np.searchsorted(days, d)] = roll(rv, 5)
    ok = np.isfinite(grid).sum(0) >= min(MARKET_SHARES, len(found))
    return days[ok], 100 * np.sqrt(252 * np.nanmedian(grid[:, ok], 0))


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

def _store(conn, sym: str, bars: list[tuple], last) -> None:
    if len(bars) < 500:
        raise SourceError(f"only {len(bars)} days came back")
    with conn:
        conn.execute("DELETE FROM bars WHERE symbol=?", (sym,))
        conn.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?)", [(sym, *b) for b in bars])
        conn.execute("INSERT OR REPLACE INTO bars_fetched VALUES(?,?)", (sym, last.isoformat()))


def _behind(conn, sym: str, last) -> bool:
    row = conn.execute("SELECT last_session FROM bars_fetched WHERE symbol=?", (sym,)).fetchone()
    return not row or row["last_session"] < last.isoformat()


def core_shares(shares: dict) -> list[dict]:
    return [s for s in shares["shares"] if s.get("core")] or shares["shares"]


def save_market(conn, shares: dict) -> None:
    """Work out the market's roughness from the core shares. The Lab reads it from the same place."""
    found = [(d[1:], daily_variance(*v)[1]) for d, v in (_bars(conn, s["id"]) for s in core_shares(shares) if s["market"] == "US") if len(d) >= 500]
    if len(found) < MARKET_SHARES:
        return
    days, level = market_level(found)
    with conn:
        conn.execute("DELETE FROM bars WHERE symbol IN (?, 'VIX')", (MARKET,))
        conn.execute("DELETE FROM bars_fetched WHERE symbol='VIX'")
        conn.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?)", [(MARKET, str(d), *[float(x)] * 4) for d, x in zip(days, level)])


def _bars(conn, sym: str) -> tuple[np.ndarray, np.ndarray]:
    rows = conn.execute("SELECT date, open, high, low, close FROM bars WHERE symbol=? ORDER BY date", (sym,)).fetchall()
    return np.array([r[0] for r in rows], "datetime64[D]"), np.array([tuple(r)[1:] for r in rows], float).T.reshape(4, -1)


def refresh_bars(ctx) -> dict:
    """Fetch the long history of every share once after each close: about ten requests in all."""
    ctx.conn.executescript(SCHEMA)
    out = {"fetched": 0, "errors": []}
    last = calendars.last_finished_session("US", ctx.now(), alpaca.SETTLE)
    due = {s["alpaca"]: s["id"] for s in ctx.cfg["shares"]["shares"] if _behind(ctx.conn, s["id"], last)}
    if due and permissions.allowed(alpaca.KEY, "store"):
        try:
            check_on(ctx, alpaca.KEY)
            got = alpaca.get_bars(ctx, list(due), FIRST_DAY, "split")
        except SourceError as e:
            got = {}
            out["errors"].append(f"Long price history: {e}")
        for sym, rows in got.items():
            try:
                _store(ctx.conn, due[sym], [(d, *v[:4]) for d, v in sorted(rows.items())], last)
                out["fetched"] += 1
            except SourceError as e:
                out["errors"].append(f"{due[sym]}: {e}")
    if out["fetched"] or not ctx.conn.execute("SELECT 1 FROM bars WHERE symbol=? LIMIT 1", (MARKET,)).fetchone():
        save_market(ctx.conn, ctx.cfg["shares"])
    return out


PARTS = ("har", "trees", "garch", "net")
REPLAY_DAYS = 252
FULL_SHARES = 50


def load_panel(conn, shares: dict) -> list[dict]:
    """Every share's history, inputs and outcomes, ready for training."""
    conn.executescript(SCHEMA)

    md, level = _bars(conn, MARKET)
    if not len(md):
        raise SourceError("The US price history has not arrived yet")
    out = []
    for s in shares["shares"]:
        d, a = _bars(conn, s["id"])
        if len(d) < 500:
            continue
        r, rv = daily_variance(*a)
        days = d[1:]
        out.append({"id": s["id"], "days": days, "close": a[3][1:], "r": r, "f": inputs(days, r, rv, md, level[3]),
                    "y": {k: outcomes(days, r, rv, m) for k, m in H.items()}})
    if len(out) < 10:
        raise SourceError(f"Only {len(out)} shares have enough price history")
    return out


class Fitted:
    """The four models, trained on outcomes known before `until` (everything known, if None)."""

    def __init__(self, panel: list[dict], until=None):
        self.pooled, self.garch, self.surprise, self.coef, self.rows = {}, {}, {}, {}, {}
        # With hundreds of shares every tenth day of each is enough: as many rows as 50 whole histories, from ten times the companies.
        step = max(1, round(len(panel) / FULL_SHARES))
        for p in panel:
            self.garch[p["id"]] = methods.gjr_fit(p["r"] if until is None else p["r"][p["days"] < until])
        for k, m in H.items():
            f = np.concatenate([p["f"] for p in panel])
            y, var, known = (np.concatenate([p["y"][k][j] for p in panel]) for j in range(3))
            usable = np.isfinite(f).all(1) & np.isfinite(y)
            if until is not None:
                usable &= known < until
            ok = usable & np.concatenate([np.arange(len(p["days"])) % step == n % step for n, p in enumerate(panel)])
            pair, self.coef[k] = fit_pair(f[ok], y[ok], var[ok], m)
            self.pooled[k], self.rows[k] = [*pair, methods.net_fit(f[ok], y[ok], var[ok], m)], int(ok.sum())
            pos = np.concatenate([np.full(len(p["y"][k][0]), n) for n, p in enumerate(panel)])
            har = np.full(len(y), np.nan)
            har[usable] = pair[0](f[usable])
            everyone = methods.past_surprises(y[ok], har[ok], m)
            for n, p in enumerate(panel):
                mine = usable & (pos == n)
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
        finished = calendars.last_finished_session(market, now, alpaca.SETTLE)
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
