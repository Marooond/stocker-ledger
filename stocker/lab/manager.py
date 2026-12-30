"""Runs the Algorithm Lab: approval, past tests, shadow forecasts, the switch, and going back.

Approved code is copied into the database and only that copy is ever run, so changing a file on disk changes nothing until the
new version has been shown to the user and approved.
"""
from __future__ import annotations

import json
import logging
import math
import threading
from datetime import timedelta
from pathlib import Path

import numpy as np

from stocker import calendars, db, results
from stocker.lab import backtest, plugins, points
from stocker.lab.box import Box, BoxError
from stocker.lab.plugins import HORIZONS, POINTS, Algorithm, BadPlugin
from stocker.portfolio import Refused, alert
from stocker.quant import FactorScore
from stocker.quant import lab as scores
from stocker.quant.combine import scale_k

log = logging.getLogger(__name__)
MOST_SHADOWS = 5
STORIES = 400
H = points.H


class Failed(Exception):
    def __init__(self, a: Algorithm, why: str):
        super().__init__(why)
        self.a = a


class Lab:
    def __init__(self, svc, folder: Path | None = None):
        self.svc, self.folder = svc, folder or plugins.FOLDER
        # Algorithms see and are tested on the core shares only: the same ones in the past test, the live trial and in use.
        self.shares = {**svc.cfg["shares"], "shares": points.ranges.core_shares(svc.cfg["shares"])}
        self.ids = {s["id"] for s in self.shares["shares"]}
        self.job: dict | None = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.cache: dict[tuple, dict] = {}
        self.panel_cache: tuple = (None, None)
        self.past_cache: tuple = (None, None)
        self.exits: dict[str, str] = {}  # ticker -> why the switched-on exit rule says to sell

    # ---------- what is stored ----------

    @staticmethod
    def _algorithm(row) -> Algorithm:
        return plugins.parse(json.loads(row["files"]))

    def _row(self, conn, name: str, version: str):
        r = conn.execute("SELECT * FROM algorithms WHERE name=? AND version=?", (name, version)).fetchone()
        if not r:
            raise Refused("That algorithm has not been approved yet")
        return r

    def chosen(self, conn) -> dict[str, Algorithm]:
        """The switched-on algorithm for each step."""
        return {r["point"]: self._algorithm(r) for r in conn.execute("SELECT * FROM algorithms WHERE status='active'")}

    def _shadows(self, conn) -> list[tuple]:
        return [(r, self._algorithm(r)) for r in conn.execute("SELECT * FROM algorithms WHERE status='shadow' ORDER BY name, version")]

    def _event(self, conn, name: str, version: str, what: str) -> None:
        conn.execute("INSERT INTO lab_events(at,name,version,what) VALUES(?,?,?,?)", (db.to_iso(self.svc.now()), name, version, what))

    def _panel(self, conn) -> points.Panel:
        conn.executescript(points.ranges.SCHEMA)
        key = tuple(conn.execute("SELECT COUNT(*), MAX(last_session) FROM bars_fetched").fetchone()) + tuple(conn.execute("SELECT COUNT(*) FROM bars").fetchone())
        if self.panel_cache[0] != key:
            self.panel_cache = (key, points.Panel(conn, self.shares))
        return self.panel_cache[1]

    # ---------- running one algorithm ----------

    def call(self, a: Algorithm, snap: dict, ids) -> dict:
        """Its checked answer. The same data is never sent twice. One retry, because a busy computer can make a run late."""
        key = (a.sha, hash(json.dumps(snap, sort_keys=True)))
        if key in self.cache:
            return self.cache[key]
        for last in (False, True):
            try:
                with Box() as box:
                    got = points.check(a, box.run(a.code, snap, a.settings, self.svc.now())[0], ids)
                break
            except points.BadOutput as e:
                raise Failed(a, str(e)) from e
            except BoxError as e:
                if last or e.kind != "time":
                    raise Failed(a, str(e)) from e
        while len(self.cache) >= 16:
            self.cache.pop(next(iter(self.cache)))
        self.cache[key] = got
        return got

    def _live(self, conn) -> tuple:
        """The price history, each market's day now, and today's prices where the history does not have them yet."""
        panel, now, latest = self._panel(conn), self.svc.now(), {}
        until = {m: np.datetime64(now.astimezone(calendars.ZONES[m]).date()) for m in ("UK", "US")}
        for t in panel.tickers:
            q = conn.execute("SELECT price, price_time FROM quotes WHERE symbol=?", (t,)).fetchone()
            if q and 0.5 < q["price"] / panel.data[t]["close"][-1] < 2:  # a larger gap means a split the history has not caught up with
                latest[t] = (db.from_iso(q["price_time"]).astimezone(calendars.ZONES[panel.shares[t]["market"]]).date().isoformat(), q["price"])
        return panel, until, latest

    @staticmethod
    def _shown(f: dict[str, dict]) -> dict:
        return {h: {"factors": {x["key"]: x["z"] for x in g["factors"] if x["key"] in backtest.FACTORS}, "volatility": g["sigma_d"], "signal": g["S"], "chance": g["p_up"]}
                for h, g in f.items()}

    def covers(self, ticker: str) -> bool:
        return ticker in self.ids

    def _ask(self, conn, a: Algorithm, made: dict[str, dict], more: dict | None = None) -> dict:
        made = {t: f for t, f in made.items() if self.covers(t)}
        panel, until, latest = self._live(conn)
        snap = points.snapshot(a, panel, until, {t: points.visible(a, self._shown(f)) for t, f in made.items()}, more, latest)
        snap["shares"] = {t: s for t, s in snap["shares"].items() if t in made}
        return self.call(a, snap, snap["shares"])

    def rescored(self, a: Algorithm, stories: list[dict], now) -> list[dict]:
        """The stories with the news scorer's direction in place of the app's. A story it leaves out keeps the app's."""
        usable = [s for s in stories if s["_label"] and s["_when"] > now - timedelta(days=self.svc.NEWS_DAYS)][:STORIES]
        snap = {"as_of": db.to_iso(now), "stories": {s["id"]: {
            "title": s["title"], "source": s["source"], "credibility": s["credibility"], "copies": s["copies"], "tickers": json.loads(s["_label"]["tickers"] or "[]"),
            "age_hours": round((now - s["_when"]).total_seconds() / 3600, 1), **{k: s["_label"][k] for k in ("event_type", "category", "direction", "relevance", "novelty", "materiality")}}
            for s in usable}}
        got = self.call(a, snap, snap["stories"]) if usable else {}
        return [s if got.get(s["id"]) is None else s | {"_label": s["_label"] | {"direction": got[s["id"]]}, "direction": got[s["id"]]} for s in stories]

    def forecasts(self, conn, found: dict[str, dict], stories: list[dict], now, chosen: dict[str, Algorithm]) -> dict[str, dict]:
        """ticker -> timeframe -> forecast, with these algorithms in their places. `found` is each share's inputs from the service."""
        svc, swap = self.svc, {}
        news = chosen.get("news_scorer")
        if news:
            told = type(stories)(self.rescored(news, stories, now))
            found = {t: x | {"z": {h: x["z"][h] | (v if h in news.timeframes else {}) for h, v in svc.news_by_horizon(conn, t, x, told, now).items()}} for t, x in found.items()}

        def make(added=None, sigma=None) -> dict:
            return {t: {h: svc.app_forecast(x, h, added=(added or {}).get((t, h)), sigma=(sigma or {}).get((t, h)), swap=swap.get((t, h))) for h in HORIZONS} for t, x in found.items()}

        made = make()
        if not (set(chosen) - {"news_scorer", "exit_rule"}) or not made:
            return made
        added, sigma = {}, {}
        if a := chosen.get("factor"):
            got = self._ask(conn, a, made)
            for t in filter(self.covers, made):
                for h in a.timeframes:
                    z = got.get(t, {}).get(h)
                    added[t, h] = (a.title, a.weight, FactorScore(z, None if z is not None else "Your algorithm gave no score for this share"))
        if a := chosen.get("volatility"):
            got = self._ask(conn, a, made)
            sigma = {(t, h): (a.title, v) for t, by in got.items() for h, v in by.items() if v is not None}
        if added or sigma:
            made = make(added, sigma)
        if a := chosen.get("combiner"):
            got = self._ask(conn, a, made, {"weights": {h: {k: svc.model["weights"][k][h] for k in backtest.FACTORS} for h in HORIZONS}})
            swap |= {(t, h): (a.title, v) for t, by in got.items() for h, v in by.items() if v is not None}
            made = make(added, sigma)
        if a := chosen.get("probability"):
            from scipy.special import stdtrit
            df = svc.model["params"]["t_df"]["value"]
            for t, by in self._ask(conn, a, made).items():
                for h, p in by.items():
                    f = made[t][h]
                    if p is not None and f["ic"] > 0:  # the signal limits still apply, so it cannot claim more skill than the record allows
                        swap[t, h] = (a.title, (float(stdtrit(df, p)) * scale_k(df) * f["sigma_h"] - f["drift"]) / (f["ic"] * f["sigma_h"]))
            made = make(added, sigma)
        return made

    def make(self, conn, found: dict, stories: list[dict], now) -> tuple[dict, dict[str, Algorithm]]:
        """The forecasts the app shows and acts on. If a switched-on algorithm fails, the previous version takes over at once."""
        while True:
            chosen = self.chosen(conn)
            if chosen and not self._panel(conn).tickers:
                chosen = {k: a for k, a in chosen.items() if k == "news_scorer"}  # no price history yet: the app's own version stands in
            try:
                return self.forecasts(conn, found, stories, now, chosen), chosen
            except Failed as e:
                self._demote(conn, e.a, str(e))

    def _demote(self, conn, a: Algorithm, why: str) -> None:
        log.warning("%s was switched off: %s", a.key, why)
        with conn:
            back = self._go_back(conn, a.name, a.version, f"Switched off by the app. {why}")
            alert(conn, f"lab:{a.key}:{db.to_iso(self.svc.now())}", "warning", f"Your algorithm {a.title} {a.version} failed and was switched off: {why}. The app went back to {back}.", self.svc.now())

    # ---------- shadow forecasts ----------

    def shadow_forecasts(self, conn, found: dict, stories: list[dict], now, chosen: dict) -> list[tuple[Algorithm, dict]]:
        """What the forecasts would be with each shadow in its place. A failure costs that shadow one day, and is reported."""
        out, found = [], {t: x for t, x in found.items() if self.covers(t)}
        for _, a in self._shadows(conn):
            if a.point == "exit_rule" or (a.point != "news_scorer" and not self._panel(conn).tickers):
                continue
            try:
                out.append((a, self.forecasts(conn, found, stories, now, chosen | {a.point: a})))
            except Failed as e:
                self._missed(conn, e.a, str(e), now)
        return out

    def _missed(self, conn, a: Algorithm, why: str, now) -> None:
        with conn:
            conn.execute("UPDATE algorithms SET note=? WHERE name=? AND version=?", (f"No forecast on {now:%d %B %Y}: {why}", a.name, a.version))
            alert(conn, f"lab:{a.key}:{now:%Y-%m-%d}", "warning", f"Your algorithm {a.title} {a.version} failed in its live trial today: {why}. Suggestions were not affected.", now)

    @staticmethod
    def save_shadow(conn, forecast_id: int, ticker: str, h: str, shadows: list) -> None:
        for a, made in shadows:
            if h in a.timeframes and ticker in made:
                f = made[ticker][h]
                conn.execute("INSERT INTO lab_forecasts VALUES(?,?,?,?,?,?,?,?,?)", (forecast_id, a.name, a.version, f["S"], f["p_up"], *f["ranges"]["80"], *f["ranges"]["95"]))

    def _positions(self, conn, a: Algorithm, rows: list[dict]) -> dict:
        """rows: id, ticker, horizon, entry_price, entry_day, lower, upper, exit_by, price. Returns id -> why to sell."""
        if not rows:
            return {}
        panel, until, latest = self._live(conn)
        pos = []
        for r in rows:
            m, today = self.svc.shares[r["ticker"]]["market"], str(until[self.svc.shares[r["ticker"]]["market"]])
            pos.append({"id": str(r["id"]), "ticker": r["ticker"], "horizon": r["horizon"], "entry_price": r["entry_price"], "entry_date": r["entry_day"],
                        "days_held": max(0, len(calendars.sessions_between(m, r["entry_day"], today)) - 1), "days_left": max(0, len(calendars.sessions_between(m, today, r["exit_by"])) - 1),
                        "lower": r["lower"], "upper": r["upper"], "price": r["price"]})
        extra = {t: points.visible(a, self._shown({f["horizon"]: f for f in p["forecasts"]})) for t, p in self.svc.pages.items() if p.get("forecasts") and self.covers(t)}
        snap = points.snapshot(a, panel, until, extra, {"positions": pos}, latest)
        return self.call(a, snap, {p["id"] for p in pos})

    def find_exits(self, conn, book) -> None:
        """Ask the switched-on exit rule about the pretend holdings."""
        self.exits, a = {}, self.chosen(conn).get("exit_rule")
        rows = [{"id": p["id"], "ticker": t, "horizon": p["horizon"], "entry_price": p["price"], "entry_day": p["base_day"], "lower": p["lower"], "upper": p["upper"],
                 "exit_by": p["exit_by"], "price": book.quotes[t]["price"]} for t, p in book.held.items() if a and self.covers(t) and p["horizon"] in a.timeframes and t in book.quotes and not book.quotes[t]["stale"]]
        if not rows:
            return
        try:
            got = self._positions(conn, a, rows)
            self.exits = {r["ticker"]: f"Your algorithm {a.title} says to sell: {got[str(r['id'])]}" for r in rows if str(r["id"]) in got}
        except Failed as e:
            self._demote(conn, e.a, str(e))

    def shadow_exits(self, conn, book, tickers: set[str], now) -> None:
        """Treat each saved forecast as a pretend purchase, and note when a shadow exit rule would first have sold it."""
        for r, a in self._shadows(conn):
            if a.point != "exit_rule":
                continue
            rows = []
            for f in conn.execute("SELECT id, ticker, horizon, base_price, base_price_time, target_date, json_extract(payload,'$.ranges.80') rng FROM forecasts f WHERE official=1 "
                                  "AND made_at>=? AND target_date>? AND NOT EXISTS(SELECT 1 FROM lab_exits x WHERE x.forecast_id=f.id AND x.name=? AND x.version=?)",
                                  (r["shadow_from"], now.date().isoformat(), a.name, a.version)):
                q = book.quotes.get(f["ticker"])
                if f["ticker"] not in tickers or not self.covers(f["ticker"]) or f["horizon"] not in a.timeframes or not q or q["stale"] or q["price_time"] <= f["base_price_time"]:
                    continue
                lo, hi = json.loads(f["rng"])
                rows.append({"id": f["id"], "ticker": f["ticker"], "horizon": f["horizon"], "entry_price": f["base_price"], "lower": lo, "upper": hi, "exit_by": f["target_date"],
                             "entry_day": results.base_day(f, self.svc.shares[f["ticker"]]["market"]), "price": q["price"], "day": q["price_time"]})
            try:
                got = self._positions(conn, a, rows)
            except Failed as e:
                self._missed(conn, e.a, str(e), now)
                continue
            with conn:
                for x in rows:
                    if str(x["id"]) in got:
                        day = results.base_day({"base_price_time": x["day"]}, self.svc.shares[x["ticker"]]["market"])
                        conn.execute("INSERT OR IGNORE INTO lab_exits VALUES(?,?,?,?,?)", (x["id"], a.name, a.version, day, got[str(x["id"])]))

    def live_scores(self, conn, row, a: Algorithm) -> dict[str, dict]:
        """The shadow's finished forecasts against the version in use at the time, on the same forecasts."""
        if not row["shadow_from"]:
            return {}
        return self._exit_scores(conn, row, a) if a.point == "exit_rule" else self._forecast_scores(conn, row, a)

    def _forecast_scores(self, conn, row, a: Algorithm) -> dict:
        got: dict[str, list] = {}
        for r in conn.execute("SELECT f.ticker, f.horizon, f.base_price, f.base_price_time, json_extract(f.payload,'$.p_up') p, json_extract(f.payload,'$.S') s, "
                              "json_extract(f.payload,'$.ranges.80') rng, x.S, x.p_up, x.low80, x.high80, r.ret, r.index_ret, r.final_price FROM lab_forecasts x "
                              "JOIN forecasts f ON f.id=x.forecast_id JOIN results r ON r.forecast_id=f.id AND r.status='scored' WHERE x.name=? AND x.version=? AND f.made_at>=?",
                              (a.name, a.version, row["shadow_from"])):
            if r["ticker"] in self.svc.known:
                got.setdefault(r["horizon"], []).append(dict(r) | {"day": results.base_day(r, self.svc.known[r["ticker"]]["market"])})
        out = {}
        for h, rows in got.items():
            day, lags = np.array([r["day"] for r in rows]), H[h] - 1

            def col(k, rows=rows):
                return np.array([r[k] if r[k] is not None else math.nan for r in rows], float)
            if a.point == "volatility":
                old = np.array([json.loads(r["rng"]) for r in rows], float)
                base = col("base_price")
                out[h] = scores.range_scores(day, np.log(col("final_price") / base), tuple(np.log(col(k) / base) for k in ("low80", "high80")), tuple(np.log(old[:, i] / base) for i in (0, 1)), lags)
            else:
                out[h] = scores.signals(day, np.zeros(len(rows)), col("ret") - col("index_ret"), (col("ret") > 0).astype(float), {"S": col("S"), "p": col("p_up")}, {"S": col("s"), "p": col("p")}, lags)
        return out

    def _exit_scores(self, conn, row, a: Algorithm) -> dict:
        got: dict[str, tuple] = {}
        closes: dict[str, dict] = {}
        for r in conn.execute("SELECT f.*, json_extract(f.payload,'$.ranges.80') rng, x.day FROM forecasts f JOIN results r ON r.forecast_id=f.id AND r.status='scored' "
                              "LEFT JOIN lab_exits x ON x.forecast_id=f.id AND x.name=? AND x.version=? WHERE f.official=1 AND f.made_at>=?", (a.name, a.version, row["shadow_from"])):
            if r["ticker"] not in self.svc.known or r["horizon"] not in a.timeframes:
                continue
            c = closes.setdefault(r["ticker"], results._closes(conn, r["ticker"]))
            start = results.base_day(r, self.svc.known[r["ticker"]]["market"])
            if start not in c or r["target_date"] not in c:
                continue
            path = [(d, p / c[start]) for d, p in c.items() if start < d <= r["target_date"]]
            lo, hi = (x / r["base_price"] for x in json.loads(r["rng"]))
            app = next((i for i, (_, x) in enumerate(path) if x <= lo or x >= hi), len(path) - 1)
            mine = next((i for i, (d, _) in enumerate(path) if r["day"] and d >= r["day"]), app)
            days, gaps = got.setdefault(r["horizon"], ([], []))
            days.append(start)
            gaps.append(path[min(app, mine)][1] - path[app][1])
        return {h: scores.exit_scores(np.array(d), np.array(g), H[h] - 1) for h, (d, g) in got.items()}

    # ---------- what the user can do ----------

    def approve(self, conn, name: str, version: str, sha: str) -> None:
        """The user has read this exact code. Keep a copy, then run its own tests in the sealed box: its first run."""
        a = plugins.scan(self.folder)[0].get(name)
        if not a or a.version != version or a.sha != sha:
            raise Refused("The files have changed since you opened them. Read the new code, then approve it")
        if conn.execute("SELECT 1 FROM algorithms WHERE name=? AND version=?", (name, version)).fetchone():
            raise Refused("This version has already been approved. Give changed code a higher version number")
        try:
            with Box() as box:
                tests = box.tests(a.code, a.files["test_algorithm.py"])
        except BoxError as e:
            raise Refused(str(e)) from e
        if not tests:
            raise Refused("test_algorithm.py has no tests. Each one must be a function whose name starts with test_")
        if bad := [t for t in tests if not t["ok"]]:
            raise Refused(f"{len(bad)} of its {len(tests)} tests failed, so it was not accepted. {bad[0]['name']}: {bad[0]['why']}")
        with conn:
            conn.execute("INSERT INTO algorithms(name,version,point,files,sha,approved_at,tests,status) VALUES(?,?,?,?,?,?,?,'backtest')",
                         (name, version, a.point, json.dumps(a.files), a.sha, db.to_iso(self.svc.now()), json.dumps(tests)))
            self._event(conn, name, version, f"You read the code and approved it. {len(tests)} of its own tests passed")

    def tests_of(self, conn, name: str, version: str) -> dict[str, dict]:
        return {r["period"]: json.loads(r["result"]) | {"made_at": r["made_at"]} for r in conn.execute("SELECT * FROM lab_tests WHERE name=? AND version=?", (name, version))}

    def trials(self, conn, point: str) -> dict[str, list[float]]:
        """The Sharpe ratio of every version tried at this step, by timeframe."""
        out: dict[str, list[float]] = {h: [] for h in HORIZONS}
        for r in conn.execute("SELECT result FROM lab_tests WHERE point=? AND period='choosing' ORDER BY id", (point,)):
            for h, x in json.loads(r["result"]).items():
                if h in out and x.get("sharpe"):
                    out[h].append(x["sharpe"]["sharpe"])
        return out

    def with_luck(self, conn, a_point: str, tests: dict[str, dict]) -> dict[str, dict]:
        """Adds the deflated Sharpe ratio, worked out again each time because every further version tried raises the bar."""
        tried = self.trials(conn, a_point)
        return {p: {h: x | {"deflated": scores.deflate(x.get("sharpe"), tried[h])} if h in tried else x for h, x in t.items()} for p, t in tests.items()}

    def start_test(self, name: str, version: str, period: str) -> None:
        with self.lock:
            if self.job and self.job["running"]:
                raise Refused("Another past test is running. Wait for it or stop it")
            conn = self.svc.connect()
            try:
                a, done = self._algorithm(self._row(conn, name, version)), self.tests_of(conn, name, version)
            finally:
                conn.close()
            if period in done:
                raise Refused("This test has already been run for this version, and is run only once")
            if period == "final" and ("choosing" not in done or "untestable" in done["choosing"]):
                raise Refused("Run the first past test before opening the final period")
            self.stop.clear()
            self.job = {"name": name, "version": version, "period": period, "running": True, "done": 0, "total": 0, "words": "Getting ready", "error": None}
        threading.Thread(target=self._test, args=(a, period), name="lab test", daemon=True).start()

    def _past(self, conn) -> backtest.Past:
        panel = self._panel(conn)
        if not panel.tickers:
            raise BoxError("The long price history has not arrived yet. Leave the app open for a few minutes, then try again")
        if self.past_cache[0] is not panel:
            self.past_cache = (panel, backtest.Past(panel, self.svc.model))
        return self.past_cache[1]

    def _test(self, a: Algorithm, period: str) -> None:
        conn, job = self.svc.connect(), self.job

        def tick(done: int, total: int, words: str) -> None:
            job.update(done=done, total=total, words=words)

        try:
            got = backtest.Run(a, self._past(conn), self.svc.costs, tick, self.stop).go(period, conn, self.shares)
            with conn:
                conn.execute("INSERT INTO lab_tests(name,version,point,period,made_at,result) VALUES(?,?,?,?,?,?)",
                             (a.name, a.version, a.point, period, db.to_iso(self.svc.now()), json.dumps(got, allow_nan=False)))
                self._event(conn, a.name, a.version, "Past test finished, 2018 to 2023" if period == "choosing" else "Final period opened, 2024 on")
        except backtest.Stopped:
            job["error"] = "You stopped the test. Nothing was saved"
        except BoxError as e:
            job["error"] = str(e)
        except Exception:
            log.exception("The past test of %s failed", a.key)
            job["error"] = "The past test stopped because of a fault in the app. The black window has the details"
        finally:
            job["running"] = False
            conn.close()
            self.svc.version += 1

    def shadow(self, conn, name: str, version: str) -> None:
        r = self._row(conn, name, version)
        if r["status"] not in ("backtest", "retired"):
            raise Refused("It is already running")
        if "choosing" not in self.tests_of(conn, name, version):
            raise Refused("Run the past test first")
        if len(self._shadows(conn)) >= MOST_SHADOWS:
            raise Refused(f"At most {MOST_SHADOWS} algorithms can be on trial at once. Retire one first")
        with conn:
            conn.execute("UPDATE algorithms SET status='shadow', shadow_from=?, note=NULL WHERE name=? AND version=?", (db.to_iso(self.svc.now()), name, version))
            self._event(conn, name, version, "Live trial started. It does not affect suggestions")

    def gates(self, conn, row, a: Algorithm, tests: dict | None = None, live: dict | None = None) -> list[dict]:
        tests = self.with_luck(conn, a.point, self.tests_of(conn, a.name, a.version)) if tests is None else tests
        return scores.gates(a.point, a.timeframes, tests.get("choosing"), tests.get("final"), self.live_scores(conn, row, a) if live is None else live)

    def activate(self, conn, name: str, version: str) -> None:
        """The switch. Only the user presses it, and only when every condition is met."""
        r = self._row(conn, name, version)
        if r["status"] != "shadow":
            raise Refused("Only an algorithm on live trial can be switched on")
        if short := [g["label"] for g in self.gates(conn, r, self._algorithm(r)) if g["ok"] is not True]:
            raise Refused(f"It cannot be switched on yet. Not met: {'; '.join(short)}")
        now = db.to_iso(self.svc.now())
        with conn:
            old = conn.execute("SELECT name, version FROM algorithms WHERE point=? AND status='active'", (r["point"],)).fetchone()
            if old:
                conn.execute("UPDATE algorithms SET status='retired', note=? WHERE name=? AND version=?", (f"Replaced by {name} {version}", *old))
                self._event(conn, *old, f"Replaced by {name} {version}")
            conn.execute("UPDATE algorithms SET status='active', replaced=?, note=NULL WHERE name=? AND version=?", (f"{old['name']}@{old['version']}" if old else None, name, version))
            self._event(conn, name, version, "You switched it on")
            self._restart_trials(conn, r["point"], now)

    def _restart_trials(self, conn, point: str, now: str) -> None:
        """The version in use has changed, so trials against it begin again."""
        for x in conn.execute("SELECT name, version FROM algorithms WHERE point=? AND status='shadow'", (point,)).fetchall():
            conn.execute("UPDATE algorithms SET shadow_from=? WHERE name=? AND version=?", (now, *x))
            self._event(conn, *x, "Live trial started again, because the version in use changed")

    def _go_back(self, conn, name: str, version: str, why: str) -> str:
        """Retire a switched-on algorithm and bring back the one it replaced, or the app's own. Returns what is in use now."""
        r = conn.execute("SELECT * FROM algorithms WHERE name=? AND version=?", (name, version)).fetchone()
        conn.execute("UPDATE algorithms SET status='retired', note=? WHERE name=? AND version=?", (why, name, version))
        self._event(conn, name, version, why)
        back = "its own method"
        if r["replaced"]:
            old = r["replaced"].split("@")
            conn.execute("UPDATE algorithms SET status='active', note=NULL WHERE name=? AND version=?", old)
            self._event(conn, *old, f"In use again, after {name} {version}")
            back = f"{old[0]} {old[1]}"
        self._restart_trials(conn, r["point"], db.to_iso(self.svc.now()))
        return back

    def retire(self, conn, name: str, version: str) -> None:
        """One press. A switched-on algorithm hands back to the version before it. Old forecasts keep the version that made them."""
        r = self._row(conn, name, version)
        if r["status"] == "retired":
            raise Refused("It is already retired")
        with conn:
            if r["status"] == "active":
                self._go_back(conn, name, version, "You switched it off")
            else:
                conn.execute("UPDATE algorithms SET status='retired', note='You retired it' WHERE name=? AND version=?", (name, version))
                self._event(conn, name, version, "You retired it")

    def add(self, text: str) -> dict:
        try:
            a = plugins.add(text, self.folder)
        except BadPlugin as e:
            raise Refused(str(e)) from e
        return {"name": a.name, "version": a.version}

    # ---------- the pages ----------

    @staticmethod
    def _facts(a: Algorithm) -> dict:
        return {k: getattr(a, k) for k in ("name", "version", "title", "author", "idea", "point", "timeframes")} | {"point_label": POINTS[a.point], "weight": a.weight if a.point == "factor" else None}

    def page(self, conn) -> dict:
        disk, bad = plugins.scan(self.folder)
        rows, out = conn.execute("SELECT * FROM algorithms ORDER BY approved_at DESC, name").fetchall(), []
        have = {(r["name"], r["version"]): r["sha"] for r in rows}
        for a in disk.values():
            if (a.name, a.version) not in have:
                out.append(self._facts(a) | {"status": "draft", "note": None, "days": 0, "met": 0, "conditions": 0, "changed": False})
        for r in rows:
            a = self._algorithm(r)
            live = self.live_scores(conn, r, a)
            gates = self.gates(conn, r, a, live=live)
            d = disk.get(a.name)
            out.append(self._facts(a) | {"status": r["status"], "note": r["note"], "days": min((live.get(h, {}).get("days", 0) for h in a.timeframes), default=0),
                                         "met": sum(g["ok"] is True for g in gates), "conditions": len(gates), "changed": bool(d and d.version == a.version and d.sha != r["sha"])})
        rank = {"active": 0, "shadow": 1, "backtest": 2, "draft": 3, "retired": 4}
        out.sort(key=lambda x: (rank[x["status"]], x["name"], [-n for n in plugins.order(x["version"])]))
        active = {x["point"]: x["title"] for x in out if x["status"] == "active"}
        return {"algorithms": out, "bad": bad, "folder": str(self.folder), "job": self.job, "needed_days": scores.SHADOW_DAYS,
                "points": [{"key": k, "label": v, "returns": points.RETURNS[k], "in_use": active.get(k, "The app's own")} for k, v in POINTS.items()],
                "events": [dict(r) for r in conn.execute("SELECT at, name, version, what FROM lab_events ORDER BY id DESC LIMIT 40")]}

    def detail(self, conn, name: str, version: str) -> dict:
        r = conn.execute("SELECT * FROM algorithms WHERE name=? AND version=?", (name, version)).fetchone()
        a = self._algorithm(r) if r else plugins.scan(self.folder)[0].get(name)
        if not a or a.version != version:
            raise Refused("There is no such algorithm")
        out = self._facts(a) | {"sha": a.sha, "files": a.files, "status": r["status"] if r else "draft", "inputs": a.inputs, "settings": a.settings, "history_days": a.history_days,
                                "returns": points.RETURNS[a.point], "approved_at": None, "own_tests": [], "tests": {}, "live": {}, "gates": [], "note": None, "shadow_from": None, "tried": 0}
        if r:
            tests, live = self.with_luck(conn, a.point, self.tests_of(conn, name, version)), self.live_scores(conn, r, a)
            out |= {"approved_at": r["approved_at"], "own_tests": json.loads(r["tests"]), "tests": tests, "live": live, "gates": self.gates(conn, r, a, tests, live), "note": r["note"],
                    "shadow_from": r["shadow_from"], "tried": conn.execute("SELECT COUNT(*) FROM lab_tests WHERE point=? AND period='choosing'", (a.point,)).fetchone()[0]}
        return out
