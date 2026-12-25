"""Tests an algorithm on past prices, walking forward: on each past day it sees only what was known that evening.

2018 to 2023 is the choosing period. January 2024 onwards is the final period, kept shut until the user opens it, once per version.
Limits, shown with every result: the shares were picked today, so failed companies are missing; no archive of past news exists,
so only the price factors take part; dividends are left out. Each share is compared with the average of the followed shares in its
own market, which removes most of the gain that comes from having picked today's survivors.
"""
from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.special import stdtr, stdtrit

from stocker import ranges
from stocker.lab.box import Box, BoxError
from stocker.lab.plugins import Algorithm
from stocker.lab.points import BadOutput, Panel, check, snapshot, visible
from stocker.quant import lab as scores
from stocker.quant.combine import scale_k

H = ranges.H
CHOOSE, TEST = np.datetime64("2018-01-01"), np.datetime64("2024-01-01")
PERIODS = {"choosing": (CHOOSE, TEST), "final": (TEST, np.datetime64("2100-01-01"))}
STRIDES = (1, 2, 3, 5)
BUDGET = 240.0  # seconds; a slower algorithm is tested on every 2nd, 3rd or 5th day instead
WORKERS = 2
ENTRY_EVERY = 5
PRICE_FACTORS = ("reversal", "trend")
FACTORS = ("company_news", "sector_news", "geopolitics", "economy", "reversal", "trend", "quality")


class Stopped(Exception):
    pass


def _roll(x: np.ndarray, n: int, f) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        out[n - 1:] = f(np.lib.stride_tricks.sliding_window_view(x, n), axis=1)
    return out


def _between(x: np.ndarray, first: int, last: int) -> np.ndarray:
    """Sum of x from `first` to `last` days ago, both included."""
    c, out, i = np.concatenate([[0], np.cumsum(x)]), np.full(len(x), np.nan), np.arange(last, len(x))
    out[i] = c[i - first + 1] - c[i - last]
    return out


def _average(a: np.ndarray) -> np.ndarray:
    """Each day's average of the shares that have a value, as a column. 0 when none has."""
    ok = np.isfinite(a)
    return (np.where(ok, a, 0).sum(1, keepdims=True) / np.maximum(ok.sum(1, keepdims=True), 1))


def _fill(a: np.ndarray) -> np.ndarray:
    """Each column's latest known value."""
    i = np.where(np.isfinite(a), np.arange(len(a))[:, None], 0)
    np.maximum.accumulate(i, axis=0, out=i)
    return a[i, np.arange(a.shape[1])]


class Past:
    """The app's own price factors, simple volatility and outcomes on every past day. Rows are days, columns are shares."""

    def __init__(self, panel: Panel, model: dict):
        self.panel, self.tickers, p = panel, panel.tickers, model["params"]
        self.markets = np.array([panel.shares[t]["market"] for t in self.tickers])
        cats = [panel.shares[t]["category"] for t in self.tickers]
        self.days = np.unique(np.concatenate([panel.data[t]["days"] for t in self.tickers]))
        shape = (len(self.days), len(self.tickers))
        self.drift, self.ic, self.k, self.df = p["daily_drift"]["value"], p["ic"]["value"], scale_k(p["t_df"]["value"]), p["t_df"]["value"]
        self.weights = {k: {h: model["weights"][k][h] for h in H} for k in FACTORS}
        self.rows = [np.searchsorted(self.days, panel.data[t]["days"]) for t in self.tickers]
        self.close, ret, self.sigma = (np.full(shape, np.nan) for _ in range(3))
        for j, t in enumerate(self.tickers):
            c, i = np.array(panel.data[t]["close"]), self.rows[j]
            r = np.diff(np.log(c), prepend=np.log(c[0]))
            self.close[i, j], ret[i, j] = c, r
            self.sigma[i, j] = np.sqrt(ranges.ewma_path(r))
            self.sigma[i[:60], j] = np.nan
        self.traded = np.isfinite(self.close)
        excess = ret - np.where(self.markets == "UK", *(_average(ret[:, self.markets == m]) for m in ("UK", "US")))
        week, trend, vol = (np.full(shape, np.nan) for _ in range(3))
        self.out = {h: np.full(shape, np.nan) for h in H}    # log return over the timeframe
        self.end = {h: np.full(shape, -1) for h in H}        # the day it ends
        for j, i in enumerate(self.rows):
            x, lc = excess[i, j], np.log(self.close[i, j])
            week[i, j], trend[i, j], vol[i, j] = _between(x, 0, 4), _between(x, 21, 251), _roll(ret[i, j], 60, np.std)
            for h, n in H.items():
                self.out[h][i[:-n], j], self.end[h][i[:-n], j] = lc[n:] - lc[:-n], i[n:]
        w, self.z = _fill(week), {}
        before = np.vstack([np.full((1, shape[1]), np.nan), w[:-1]])
        sector = np.full(shape, np.nan)
        for j, c in enumerate(cats):
            mates = [n for n in range(shape[1]) if cats[n] == c and n != j]
            # London closes first, so a London share may only be compared with yesterday's New York prices.
            cols = [(before if self.markets[j] == "UK" and self.markets[n] == "US" else w)[:, n] for n in mates]
            sector[:, j] = _average(np.column_stack(cols))[:, 0] if cols else 0
        with np.errstate(invalid="ignore", divide="ignore"):
            self.z["reversal"] = np.clip(-(week - sector) / (vol * math.sqrt(5)), -3, 3)
            self.z["trend"] = np.clip(trend / (vol * math.sqrt(231)), -3, 3)
        self.S = {h: sum(self.weights[k][h] * np.nan_to_num(self.z[k]) for k in PRICE_FACTORS) for h in H}
        self.current: dict | None = None

    def excess(self, h: str) -> np.ndarray:
        """The return above the average of the followed shares in the same market."""
        y, out = np.expm1(self.out[h]), np.full(self.close.shape, np.nan)
        for m in np.unique(self.markets):
            c = self.markets == m
            out[:, c] = y[:, c] - _average(y[:, c])
        return out

    def chance(self, S, sigma, h: str):
        n = H[h]
        return stdtr(self.df, (self.drift * n / (sigma * math.sqrt(n)) + self.ic * S) / self.k)

    def signal_of(self, p, sigma, h: str):
        """The signal that gives this chance, held to the app's usual limits, so no algorithm can claim more skill than the record allows."""
        n = H[h]
        return np.clip((stdtrit(self.df, p) * self.k - self.drift * n / (sigma * math.sqrt(n))) / self.ic, -3, 3)

    def current_ranges(self, conn, shares: dict, tick=lambda: None) -> dict:
        """The app's four-model volatility for every past day, trained again each January on earlier outcomes only. About a minute, done once."""
        if self.current is None:
            import warnings
            got = {h: np.full(self.close.shape, np.nan) for h in H}
            col = {t: j for j, t in enumerate(self.tickers)}
            data = ranges.load_panel(conn, shares)
            last = int(str(self.days[-1])[:4])
            for y in range(2018, last + 1):
                tick()
                a, b = np.datetime64(f"{y}-01-01"), np.datetime64(f"{y + 1}-01-01")
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)  # a share not yet listed has nothing to average
                    fit = ranges.Fitted([p for p in data if (p["days"] < a).sum() > 520], a)
                for p in data:
                    at = np.flatnonzero((p["days"] >= a) & (p["days"] < b) & np.isfinite(p["f"]).all(1))
                    if not len(at) or p["id"] not in fit.garch:
                        continue
                    rows = np.searchsorted(self.days, p["days"][at])
                    for h in H:
                        got[h][rows, col[p["id"]]] = fit.sigmas(p, h, at)["sigma_d"]
            self.current = got
        return self.current


def _moments(past: Past, period: str, stride: int) -> list[tuple[int, str]]:
    a, b = PERIODS[period]
    out = []
    for m in ("UK", "US"):
        cols = past.markets == m
        rows = [i for i in np.flatnonzero((past.days >= a) & (past.days < b)) if past.traded[i, cols].sum() >= 5]
        out += [(i, m) for i in rows[::stride]]
    return sorted(out)


def _until(past: Past, i: int, m: str) -> dict:
    """At London's close, New York has only finished the day before."""
    d = past.days[i]
    return {"UK": d, "US": d if m == "US" else d - np.timedelta64(1, "D")}


def _shown(past: Past, a: Algorithm, i: int, m: str, sigma: dict) -> dict:
    out = {}
    for j, t in enumerate(past.tickers):
        r = i if past.traded[i, j] and not (m == "UK" and past.markets[j] == "US") else None
        if r is None:
            earlier = past.rows[j][past.rows[j] < i]
            if not len(earlier):
                continue
            r = int(earlier[-1])
        f = {}
        for h in H:
            s = float(sigma[h][r, j])
            if not math.isfinite(s):
                break
            z = {k: float(past.z[k][r, j]) if k in PRICE_FACTORS and math.isfinite(past.z[k][r, j]) else None for k in FACTORS}
            S = float(past.S[h][r, j])
            f[h] = {"factors": z, "volatility": s, "signal": S, "chance": float(past.chance(S, s, h))}
        else:
            out[t] = visible(a, f)
    return out


class Run:
    """One past test. `tick(done, total, words)` reports progress, `stop` ends it early."""

    def __init__(self, a: Algorithm, past: Past, costs: dict[str, float], tick=lambda *x: None, stop: threading.Event | None = None):
        self.a, self.past, self.costs, self.tick, self.stop = a, past, costs, tick, stop or threading.Event()

    def _ask(self, box: Box, snap: dict, ids) -> dict:
        try:
            return check(self.a, box.run(self.a.code, snap, self.a.settings)[0], ids)
        except (BoxError, BadOutput) as e:
            raise BoxError(f"On {snap['as_of']}: {e}", getattr(e, "kind", "output"), getattr(e, "printed", "")) from e

    def _over(self, moments: list, make) -> list:
        """Run `make(box, moment)` for every moment on a few sealed workers. The first failure ends the test."""
        done, lock = [0], threading.Lock()
        with Box(WORKERS, fresh=False) as box, ThreadPoolExecutor(WORKERS) as pool:
            def one(x):
                if self.stop.is_set():
                    raise Stopped
                got = make(box, x)
                with lock:
                    done[0] += 1
                    if done[0] % 20 == 0 or done[0] == len(moments):
                        self.tick(done[0], len(moments), "Walking forward through past days")
                return got
            jobs = [pool.submit(one, x) for x in moments]
            try:
                return [j.result() for j in jobs]
            except BaseException:
                for j in jobs:
                    j.cancel()
                raise

    def go(self, period: str, conn=None, shares: dict | None = None) -> dict:
        """Scores by timeframe, plus "about". Or {"untestable": reason}."""
        a, past = self.a, self.past
        if a.point == "news_scorer":
            return {"untestable": "There is no free archive of past news as it was seen at the time, so this cannot be tested on the past."}
        if a.point == "exit_rule":
            return self._exits(period)
        n_years = list(range(2018, int(str(past.days[-1])[:4]) + 1))
        if a.point == "volatility":
            count = [0]

            def step():
                if self.stop.is_set():
                    raise Stopped
                count[0] += 1
                self.tick(count[0], len(n_years) + 1, "Training the app's own range models on each past year")
            sigma = past.current_ranges(conn, shares, step)
        else:
            sigma = {h: past.sigma for h in H}
        moments = _moments(past, period, 1)
        if not moments:
            return {"untestable": "There are not enough past prices for this period."}

        def make(box, x):
            i, m = x
            shown = _shown(past, a, i, m, sigma)
            more = {"weights": {h: {k: past.weights[k][h] for k in FACTORS} for h in H}} if a.point == "combiner" else {}
            snap = snapshot(a, past.panel, _until(past, i, m), shown, more)
            return self._ask(box, snap, snap["shares"])

        stride = self._pace(moments, make)
        moments = _moments(past, period, stride)
        got = self._over(moments, make)
        answer = {h: np.full(past.close.shape, np.nan) for h in a.timeframes}
        col = {t: j for j, t in enumerate(past.tickers)}
        for (i, m), by in zip(moments, got):
            for t, v in by.items():
                if past.markets[col[t]] == m and past.traded[i, col[t]]:
                    for h in a.timeframes:
                        if v[h] is not None:
                            answer[h][i, col[t]] = v[h]
        asked = np.zeros(past.close.shape, bool)
        for i, m in moments:
            asked[i] |= (past.markets == m) & past.traded[i]
        out = {h: self._score(h, answer[h], asked, sigma[h], stride) for h in a.timeframes}
        if all(x is None for x in out.values()):
            return {"untestable": "There are not enough finished past days in this period."}
        if any(x is None for x in out.values()):
            return {"untestable": "One of its timeframes has too few finished past days in this period."}
        if all(x["same"] or (a.point == "combiner" and x["same_order"]) for x in out.values()):
            return {"untestable": "On past prices it ranked the shares exactly as the version in use does, because what it changes has no past record here."}
        return out | {"about": self._about(moments, stride)}

    def _about(self, moments: list, stride: int) -> dict:
        d = [i for i, _ in moments]
        return {"from": str(self.past.days[min(d)]), "to": str(self.past.days[max(d)]), "every": stride, "shares": len(self.past.tickers), "runs": len(moments)}

    def _pace(self, moments: list, make) -> int:
        """Try it on a few days spread through the period, then choose how many days there is time for."""
        few = [moments[int(q * (len(moments) - 1))] for q in (0.1, 0.5, 0.9)]
        with Box(1, fresh=False) as box:
            make(box, few[0])
            t = time.perf_counter()
            for x in few:
                make(box, x)
            each = (time.perf_counter() - t) / len(few)
        return next((s for s in STRIDES if each * len(moments) / s / WORKERS <= BUDGET), STRIDES[-1])

    def _score(self, h: str, v: np.ndarray, asked: np.ndarray, sigma: np.ndarray, stride: int) -> dict | None:
        a, p, n = self.a, self.past, H[h]
        use = asked & np.isfinite(p.out[h]) & np.isfinite(sigma)
        i, j = np.nonzero(use)
        if len(np.unique(i)) < scores.MIN_DAYS:
            return None
        lags, x, sig, y, S = max(0, math.ceil(n / stride) - 1), v[i, j], sigma[i, j], p.out[h][i, j], p.S[h][i, j]
        have = np.isfinite(x)
        if a.point == "volatility":
            q = float(stdtrit(p.df, 0.9)) * p.k * math.sqrt(n)
            a_, b_ = p.drift * n, np.where(have, x, sig)
            r = scores.range_scores(i, y, (a_ - q * b_, a_ + q * b_), (a_ - q * sig, a_ + q * sig), lags)
            return r | {"answered": float(have.mean())}
        if a.point == "factor":
            new = np.where(have, (1 - a.weight) * S + a.weight * np.nan_to_num(x), S)
        elif a.point == "combiner":
            new = np.where(have, x, S)
        else:
            new = np.where(have, p.signal_of(np.where(have, x, 0.5), sig, h), S)
        ex, group = p.excess(h)[i, j], (p.markets == "UK")[j].astype(int)
        r = scores.signals(i, group, ex, (y > 0).astype(float), {"S": new, "p": p.chance(new, sig, h)}, {"S": S, "p": p.chance(S, sig, h)}, lags,
                           raw=x if a.point == "factor" else None)
        rank = x if a.point == "factor" else new
        r["top_pct"], per = self._top_fifth(i, j, rank, ex, h)
        r["sharpe"] = scores.sharpe(per)
        r["years"] = self._years(i, group, ex, new, S)
        return r | {"answered": float(have.mean())}

    def _years(self, i, group, ex, new, old) -> list:
        a, b = scores.day_ics(i, group, new, ex), scores.day_ics(i, group, old, ex)
        year = {d: str(self.past.days[d])[:4] for d in set(a) | set(b)}
        return [[y, *(float(np.mean([v for d, v in s.items() if year[d] == y] or [0])) for s in (a, b))] for y in sorted(set(year.values()))]

    def _top_fifth(self, i, j, score, ex, h: str) -> tuple[float | None, list[float]]:
        """Pretend to hold the best-scored fifth of each market for one timeframe at a time, and pay to swap shares. Returns above the market average."""
        n, out, markets = H[h], {}, self.past.markets
        for m in ("UK", "US"):
            held, due = set(), -1
            on = (markets[j] == m) & np.isfinite(score)
            rows, cols, sc, e = i[on], j[on], score[on], ex[on]
            starts = np.flatnonzero(np.diff(rows, prepend=-1))
            for a_, b_ in zip(starts, [*starts[1:], len(rows)]):
                r = int(rows[a_])
                if r < due or b_ - a_ < 5:
                    continue
                k = max(2, round((b_ - a_) / 5))
                top = a_ + np.argsort(-sc[a_:b_], kind="stable")[:k]
                names = set(cols[top].tolist())
                same = held if r <= due + 3 else set()  # after a gap everything had been sold
                swapped = len(names - same) / k
                out.setdefault(r, []).append((b_ - a_, float(e[top].mean()) - swapped * self.costs[m]))
                held, due = names, int(self.past.end[h][r, cols[top[0]]])
        # London and New York start on nearly the same days; days are pooled by week number of the series so each period counts once.
        keys = sorted(out)
        per: dict[int, list] = {}
        for r in keys:
            per.setdefault(r // n if n > 1 else r, []).extend(out[r])
        vals = [sum(w * x for w, x in v) / sum(w for w, _ in v) for _, v in sorted(per.items())]
        return (100 * float(np.mean(vals)) if vals else None), vals

    # ---------- exit rules ----------

    def _exits(self, period: str) -> dict:
        """Pretend purchases of every share every 5 trading days, held with the app's own exits, with and without the new rule."""
        past, a = self.past, self.a
        lo_day, hi_day = PERIODS[period]
        q = float(stdtrit(past.df, 0.9)) * past.k
        books = []
        for j, t in enumerate(past.tickers):
            rows = past.rows[j]
            c = past.close[rows, j]
            for h in a.timeframes:
                n = H[h]
                for s in range(260, len(rows) - n):
                    if rows[s] % ENTRY_EVERY or not lo_day <= past.days[rows[s]] < hi_day:
                        continue
                    sig, mu = past.sigma[rows[s], j] * math.sqrt(n), past.drift * n
                    lo, hi = c[s] * math.exp(mu - q * sig), c[s] * math.exp(mu + q * sig)
                    path = c[s + 1:s + n + 1]
                    out = np.flatnonzero((path <= lo) | (path >= hi))
                    books.append({"id": str(len(books)), "t": t, "j": j, "h": h, "s": s, "end": s + 1 + (int(out[0]) if len(out) else n - 1), "lo": float(lo), "hi": float(hi)})
        if not books:
            return {"untestable": "There are not enough past prices for this period."}
        open_on: dict[int, list] = {}
        for b in books:
            for k in range(b["s"] + 1, b["end"]):  # on its last day the app sells anyway
                open_on.setdefault(int(past.rows[b["j"]][k]), []).append((b, k))
        sold: dict[str, int] = {}
        days = sorted(open_on)

        def make(box, i):
            found = {}
            for m in ("UK", "US"):
                pos = [{"id": b["id"], "ticker": b["t"], "horizon": b["h"], "entry_price": past.panel.data[b["t"]]["close"][b["s"]], "entry_date": past.panel.data[b["t"]]["date"][b["s"]],
                        "days_held": k - b["s"], "days_left": H[b["h"]] - (k - b["s"]), "lower": b["lo"], "upper": b["hi"], "price": past.panel.data[b["t"]]["close"][k]}
                       for b, k in open_on[i] if past.markets[b["j"]] == m]
                if pos:
                    snap = snapshot(a, past.panel, _until(past, i, m), _shown(past, a, i, m, {h: past.sigma for h in H}) if {"factors", "volatility"} & set(a.inputs) else None, {"positions": pos})
                    found |= self._ask(box, snap, {x["id"] for x in pos})
            return found

        for i, found in zip(days, self._over(days, make)):
            for b, k in open_on[i]:
                if b["id"] in found:
                    sold[b["id"]] = min(sold.get(b["id"], 1 << 30), k)
        out = {}
        for h in a.timeframes:
            day, gap = [], []
            for b in books:
                if b["h"] == h:
                    c = past.panel.data[b["t"]]["close"]
                    day.append(int(past.rows[b["j"]][b["s"]]))
                    gap.append((c[min(sold.get(b["id"], b["end"]), b["end"])] - c[b["end"]]) / c[b["s"]])
            r = scores.exit_scores(np.array(day), np.array(gap), max(0, math.ceil(H[h] / ENTRY_EVERY) - 1))
            per = scores.daily(day, gap)[::max(1, H[h] // ENTRY_EVERY)]
            out[h] = r | {"sharpe": scores.sharpe(per)}
        if all(x["same"] for x in out.values()):
            return {"untestable": "It never sold earlier than the app would have, so there is nothing to compare."}
        return out | {"about": {"from": str(past.days[days[0]]), "to": str(past.days[days[-1]]), "every": 1, "shares": len(past.tickers), "runs": len(days)}}
