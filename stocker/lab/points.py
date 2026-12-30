"""What each kind of algorithm is given, and what it must give back. Used unchanged for past tests and for live forecasts."""
from __future__ import annotations

import math

import numpy as np

from stocker import ranges
from stocker.lab.plugins import Algorithm

H = ranges.H
COLUMNS = ("open", "high", "low", "close")
RETURNS = {
    "factor": "For each share and timeframe, a score from -3 (expected to do worse than the market) to +3 (better).",
    "volatility": "For each share and timeframe, the expected size of a normal day's move, as a fraction. 0.02 means 2%. From 0.001 to 0.3.",
    "combiner": "For each share and timeframe, the combined signal S from -3 to +3, which replaces the app's weighted sum of factors.",
    "probability": "For each share and timeframe, the chance that the price is higher at the end, from 0.01 to 0.99.",
    "news_scorer": "For each story, a number from -1 (bad for the company) to +1 (good). It replaces the direction the app's news reader gave.",
    "exit_rule": "For each position to sell now, a short reason in words. Leave out the positions to keep. It can only make the app sell earlier, never later.",
}
BOUNDS = {"factor": (-3.0, 3.0), "volatility": (0.001, 0.3), "combiner": (-3.0, 3.0), "probability": (0.01, 0.99), "news_scorer": (-1.0, 1.0)}


class BadOutput(ValueError):
    pass


class Panel:
    """About 12 years of daily prices for every share, held once and cut to length for each snapshot."""

    def __init__(self, conn, shares: dict):
        conn.executescript(ranges.SCHEMA)
        self.shares, self.data = {s["id"]: s for s in shares["shares"]}, {}
        for sym in (*self.shares, ranges.MARKET):
            rows = conn.execute("SELECT date, open, high, low, close FROM bars WHERE symbol=? ORDER BY date", (sym,)).fetchall()
            if len(rows) >= 300:
                cols = {k: [r[k] for r in rows] for k in ("date", *COLUMNS)}
                self.data[sym] = cols | {"days": np.array(cols["date"], "datetime64[D]")}
        self.tickers = [t for t in self.shares if t in self.data]

    def history(self, sym: str, until: np.datetime64, n: int, columns, now: tuple[str, float] | None = None) -> dict | None:
        """The last n rows dated `until` or earlier. `now` adds today's price, only when the algorithm uses nothing but closes."""
        d = self.data.get(sym)
        i = int(np.searchsorted(d["days"], until, side="right")) if d else 0
        if not i:
            return None
        out = {k: d[k][max(0, i - n):i] for k in ("date", *columns)}
        if now and now[0] > out["date"][-1] and set(columns) <= {"close"}:
            out = {k: [*v, now[0] if k == "date" else now[1]][-n:] for k, v in out.items()}
        return out


def snapshot(a: Algorithm, panel: Panel, until: dict[str, np.datetime64], extra: dict[str, dict] | None = None, more: dict | None = None,
             now: dict[str, tuple[str, float]] | None = None) -> dict:
    """Everything known at one moment, and nothing later. `until` gives the last usable day for each market.
    `extra` is ticker -> {factors, volatility, signal, chance}, already limited to what this kind of algorithm may see.
    A share the app cannot forecast yet, such as one listed last week, is left out, so every share present has everything asked for."""
    columns = [c for c in COLUMNS if c in a.inputs]
    shares = {}
    for t in panel.tickers:
        if extra is not None and t not in extra:
            continue
        s = panel.shares[t]
        got = panel.history(t, until[s["market"]], a.history_days, columns, (now or {}).get(t))
        if got is None:
            continue
        dates = got.pop("date")
        shares[t] = {"market": s["market"], "sector": s["category"], **({"dates": dates} if "dates" in a.inputs else {}), **got, **(extra or {}).get(t, {})}
    out = {"as_of": str(max(until.values())), "horizon_days": dict(H), "shares": shares, **(more or {})}
    if "market_volatility" in a.inputs:  # New York closes after London, so everyone gets the US market of an earlier day
        got = panel.history(ranges.MARKET, min(until.values()) - np.timedelta64(1, "D"), a.history_days, ("close",))
        out["market_volatility"] = got["close"] if got else []
    return out


def visible(a: Algorithm, f: dict[str, dict]) -> dict:
    """The parts of the app's own working that this kind of algorithm may see. `f` is timeframe -> {factors, volatility, signal, chance}."""
    keys = {"volatility": {"volatility"}, "combiner": {"factors", "signal"}, "probability": {"signal", "volatility", "chance"}}.get(a.point, set())
    keys |= {k for k in ("factors", "volatility") if k in a.inputs}
    return {k: {h: x[k] for h, x in f.items() if k in x} for k in sorted(keys)}


def check(a: Algorithm, got, ids) -> dict:
    """The algorithm's answer, or BadOutput. Numbers outside the limits are refused, not trimmed, so a fault is seen."""
    if type(got) is not dict:
        raise BadOutput("It must return one group of named values")
    if odd := [k for k in got if k not in ids]:
        raise BadOutput(f"It returned something for {str(odd[0])[:40]!r}, which was not in the data it was given")
    if a.point == "exit_rule":
        if any(type(v) is not str or not v.strip() for v in got.values()):
            raise BadOutput("Each reason to sell must be words")
        return {k: " ".join(v.split())[:160] for k, v in got.items()}
    lo, hi = BOUNDS[a.point]

    def number(v, what: str) -> float | None:
        if v is None:
            return None
        if type(v) not in (int, float) or v != v:
            raise BadOutput(f"The value for {what} is not a number")
        if not lo <= v <= hi:
            raise BadOutput(f"The value for {what} is {str(v)[:12]}, outside the limits of {lo:g} to {hi:g}")
        return float(v)

    if a.point == "news_scorer":
        return {k: number(v, "a story") for k, v in got.items()}
    out = {}
    for t, by in got.items():
        if type(by) is not dict or any(h not in H for h in by):
            raise BadOutput(f"{t} needs a value for each timeframe, such as {{'1d': 0.5}}")
        out[t] = {h: number(by.get(h), f"{t}, {h}") for h in a.timeframes}
    return out
