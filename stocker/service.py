"""Joins the data to the maths: builds every page's content, saves forecasts, and runs the background updates."""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path

import httpx
from scipy.stats import t as student_t

from stocker import accounts, calendars, db, labeller, methods, portfolio, ranges, reader, refresh, results, shortlist
from stocker.claude.desk import Desk
from stocker.lab.manager import Lab
from stocker.quant import methods as maths
from stocker.quant import FactorScore, NotAvailable, combine, events, factors, load_config, load_geo, moves, record, suggest, vol

log = logging.getLogger(__name__)
HORIZONS = ("1d", "1w", "1m")
PERIOD = {"1d": "day", "1w": "week", "1m": "month"}
TYPE = {"sanctions_tariffs": "sanctions or tariffs", "energy_supply": "energy supply"}  # labeller name -> maths name
NAMES = {"company_news": "Company news", "sector_news": "Sector news", "geopolitics": "Geopolitics"}
NEWS_DAYS = 45
RANGE_MODEL_VERSION = "ranges-4"
RANK = {"Buy": 3, "Lean buy": 2, "Lean sell": 1}
MOVED = 0.001        # a price this much away from the one a page was made with makes the page out of date
PASS_SECONDS = 1.5   # how long one update may take before the shares done so far are shown
RELOAD = timedelta(seconds=60)


class StoryList(list):
    """Every known story, newest first, with quick ways to find those that matter to one share."""

    def __init__(self, stories):
        super().__init__(stories)
        self.at = {s["id"]: i for i, s in enumerate(self)}
        self.about: dict[str, list] = {}   # share -> stories whose headline names it
        self.named: dict[str, list] = {}   # share -> scored stories judged to be about it
        self.sector: dict[str, list] = {}  # sector -> scored stories about it
        self.world: list[dict] = []        # scored world events naming no company
        self.events: dict[tuple, tuple] = {}
        self.marks: dict[tuple, int] = {}
        for s in self:
            for t in s["tickers"]:
                self.about.setdefault(t, []).append(s)
            if lab := s["_label"]:
                who, kind = json.loads(lab["tickers"] or "[]"), TYPE.get(lab["event_type"], lab["event_type"])
                s["_who"], s["_kind"] = who, kind
                for t in who:
                    self.named.setdefault(t, []).append(s)
                if kind in events.GEO_TYPES and not who:
                    self.world.append(s)
                elif lab["category"]:
                    self.sector.setdefault(lab["category"], []).append(s)

    def event(self, s: dict, market: str, now: datetime) -> events.Event:
        """The same for every share in one update, so it is worked out once."""
        if self.events.get((s["id"], market), (None,))[0] != now:
            lab = s["_label"]
            self.events[s["id"], market] = (now, events.Event(s["id"], lab["direction"], lab["relevance"], s["credibility"], lab["novelty"], lab["materiality"],
                                                              calendars.trading_age(market, s["_when"], now)))
        return self.events[s["id"], market][1]

    def mark(self, ticker: str, category: str) -> tuple:
        """Changes whenever a story that this share uses arrives or is read differently."""
        def of(key: tuple, group: list) -> int:
            if key not in self.marks:
                self.marks[key] = hash(tuple((s["id"], s["copies"], s["direction"], s["credibility"], s["scored"]) for s in group))
            return self.marks[key]
        return (of(("about", ticker), self.about.get(ticker, [])), of(("named", ticker), self.named.get(ticker, [])),
                of(("sector", category), self.sector.get(category, [])), of(("world",), self.world))


def _local(now: datetime, market: str) -> date:
    return now.astimezone(calendars.ZONES[market]).date()


def _short(price: float) -> float:
    """Seven figures, for the list of shares, which is sent again after every update."""
    return float(f"{price:.7g}")


def public(s: dict) -> dict:
    return {k: v for k, v in s.items() if not k.startswith("_")}


class Service:
    NEWS_DAYS = NEWS_DAYS

    def __init__(self, db_path: Path | str, cfg: dict | None = None, now=db.utcnow, algorithms: Path | None = None):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.path, self.now = db_path, now
        self.cfg = cfg or refresh.load_config()
        self.model, self.geo = load_config(), load_geo()
        self.shares = {s["id"]: s for s in self.cfg["shares"]["shares"]}
        self.bench = self.cfg["shares"]["benchmarks"]
        # Shares the app used to follow: their saved forecasts and trades are kept and shown, but nothing new is made for them.
        self.known = {s["id"]: s for s in self.cfg["shares"].get("former", [])} | self.shares
        self.known_bench = self.cfg["shares"].get("former_benchmarks", {}) | self.bench
        self.range_model: ranges.RangeModel | None = None
        self.range_error = "it has not been trained yet"
        self.lock, self.building = threading.Lock(), threading.Lock()
        self.costs = {m: suggest.round_trip_cost(m, self.model) for m in ("UK", "US")}
        self.auto_buy = True
        self.waiting: set[str] = set()
        self.sources = refresh.news_sources(self.cfg)
        self.wakes = {k: threading.Event() for k in ("prices", *self.sources)}  # one for each worker that asks a source
        self.force, self.asked_at = set(self.wakes), None  # every start asks every source at once
        self.ticks: dict[str, dict] = {}  # symbol -> its newest price, sent to the screen without waiting for new forecasts
        self.tick_no = 0
        self.moved = False                # a price has changed since the forecasts were last made
        self.snap: dict[str, float | None] = {}
        self.replays: dict[str, dict] = {}
        self.lab = Lab(self, algorithms)
        self.claude = Desk(self)
        self.in_use: tuple[str, ...] = ()  # the added algorithms that made the current forecasts
        self.built: tuple | None = None    # what they were made from, for the shadow forecasts
        self.before: dict | None = None  # what the app showed when it was last closed
        self.record: dict[str, dict] = results.track_record([], *self._skill())
        self.pages: dict[str, dict] = {}  # ticker -> share page
        self.front: dict | None = None
        self.news: list[dict] = []  # newest first. Use public() before showing one
        self.unread: dict[str, float] = {}  # how much of each reading list the AI has not read yet
        self.price_cache: dict[tuple[str, str], dict[str, float]] = {}
        self.daily: tuple | None = None  # says which daily closes the two caches were made from
        self.daily_cache: dict[tuple, object] = {}  # figures made only from daily closes, so a new price in the day leaves them alone
        self.move_cache: dict[str, tuple] = {}
        self.counted: dict = {}  # stories a day for each share
        self.accounts: dict[str, tuple] = {}  # ticker -> (quality score, what its page shows)
        self.built_at, self.build_took = 0.0, 0.0
        self.stories: StoryList | None = None
        self.read: dict | None = None          # what `_stories` worked out last time
        self.stories_at = self.accounts_at = None
        self.inputs_now: dict[str, dict] = {}  # what each page was made from
        self.marks: dict[str, tuple] = {}      # what each page depends on, to see when it is out of date
        self.waits = False                     # some pages are still out of date, so carry on without a pause
        self.per_share = 0.01                  # seconds one page takes on this computer, measured as it runs
        self.version = 0                  # goes up whenever the pages change
        self.stop = threading.Event()
        self.fresh = threading.Event()    # something arrived, so rebuild the pages without waiting
        self.threads: list[threading.Thread] = []
        self.gap_hours: float | None = None
        self.session: int | None = None
        self.started: datetime | None = None  # set while the background work runs
        self.rules = not labeller.uses_ai(self.cfg)
        self.tried: set[str] = set()  # background steps that have finished at least once

    def connect(self):
        return db.connect(self.path)

    def _skill(self) -> tuple[float, float]:
        return self.model["params"]["ic"]["value"], self.model["params"]["ic_max"]["value"]

    def load_settings(self, conn) -> None:
        got = {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT * FROM settings")}
        self.costs = {m: got.get("cost_" + m, suggest.round_trip_cost(m, self.model)) for m in ("UK", "US")}
        self.auto_buy = got.get("auto_buy", True)

    def save_settings(self, conn, changes: dict) -> None:
        with conn:
            conn.executemany("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             [(k, json.dumps(v)) for k, v in changes.items()])
        self.load_settings(conn)

    def book(self, conn, now: datetime | None = None) -> portfolio.Book:
        now = now or self.now()
        quotes = {t: q for t, s in self.known.items() if (q := self._quote(conn, t, s["market"], now))}
        fx = conn.execute("SELECT price FROM quotes WHERE symbol=?", (self.cfg["shares"].get("macro", {}).get("sterling", {}).get("id"),)).fetchone()
        return portfolio.Book(conn, self.known, quotes, fx["price"] if fx else None, self.costs, now, set(self.shares))

    def model_version(self) -> str:
        return "+".join((self.model["model_version"], *([reader.VERSION] if self.rules else []), RANGE_MODEL_VERSION if self.range_model else "ewma", *self.in_use))

    # ---------- reading ----------

    @staticmethod
    def _read_prices(conn, symbol: str, col: str) -> dict[str, float]:
        return {r["date"]: r[col] for r in conn.execute(f"SELECT date, {col} FROM prices_daily WHERE symbol=? ORDER BY date", (symbol,)) if r[col]}

    def _prices(self, conn, symbol: str, col: str = "adj_close") -> dict[str, float]:
        """Kept until a new daily close arrives, because every share in a sector needs its peers' prices."""
        key = (symbol, col)
        if key not in self.price_cache:
            self.price_cache[key] = self._read_prices(conn, symbol, col)
        return self.price_cache[key]

    def _check_daily(self, conn) -> None:
        """Forget everything made from daily closes as soon as any of them changes."""
        now = tuple(conn.execute("SELECT COUNT(*), MAX(fetched_at), MAX(date), TOTAL(close), TOTAL(adj_close) FROM prices_daily").fetchone())
        if now != self.daily:
            self.daily, self.price_cache, self.daily_cache = now, {}, {}

    def _once(self, key: tuple, make):
        """make(), worked out once for each set of daily closes. "Not available" is remembered too."""
        if key not in self.daily_cache:
            try:
                self.daily_cache[key] = make()
            except NotAvailable as e:
                self.daily_cache[key] = e
        got = self.daily_cache[key]
        if isinstance(got, NotAvailable):
            raise got
        return got

    def _quote(self, conn, symbol: str, market: str, now: datetime) -> dict | None:
        row = conn.execute("SELECT * FROM quotes WHERE symbol=?", (symbol,)).fetchone()
        if not row:
            return None
        q = dict(row)
        q["stale"] = self._stale(market, db.from_iso(q["price_time"]), now)
        q["change_pct"] = 100 * (q["price"] / q["prev_close"] - 1) if q["prev_close"] else None
        return q

    @staticmethod
    def _stale(market: str, price_time: datetime, now: datetime) -> bool:
        """Open market: more than 35 minutes old, about twice the update interval plus the feed's delay.
        Closed: not from the end of the last session."""
        if calendars.is_open(market, now) and now - calendars.session_open_utc(market, _local(now, market)) > timedelta(minutes=35):
            return now - price_time > timedelta(minutes=35)
        last = calendars.last_finished_session(market, now, timedelta(hours=1))
        return price_time < calendars.session_close_utc(market, last) - timedelta(minutes=30)

    def _source_name(self, key: str) -> str:
        return self.cfg["sources"]["sources"].get(key, {}).get("name", key)

    def _stories(self, conn, now: datetime, again: bool = True) -> list[dict]:
        """One entry per event (copies grouped), newest first, using only what the app had seen by `now`.
        `again` False reads only what has arrived or been scored since the last time: there can be a hundred thousand stories."""
        sizes = tuple(conn.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {t}").fetchone()[0] for t in ("stories", "story_tickers", "story_categories"))
        counts = tuple(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("stories", "labels"))
        old = None if again else self.read
        if old and (now < old["now"] or any(a < b for a, b in zip(sizes + counts, old["sizes"] + old["counts"]))):
            old = None  # something was removed, or the clock went back
        if old:
            changed = {r[0] for r in conn.execute("SELECT cluster_id FROM stories WHERE rowid > ?", (old["sizes"][0],))} | old["later"]
            for t, n in (("story_tickers", old["sizes"][1]), ("story_categories", old["sizes"][2])):
                changed |= {r[0] for r in conn.execute(f"SELECT s.cluster_id FROM {t} x JOIN stories s ON s.id = x.story_id WHERE x.rowid > ?", (n,))}
            changed |= {r[0] for r in conn.execute("SELECT cluster_id FROM labels WHERE labelled_at >= ?", (db.to_iso(old["now"]),))}
            changed |= {k for k, s in old["out"].items() if s["breaking"]}
            out = old["out"]
            for k in changed:
                out.pop(k, None)
        else:
            changed, out = None, {}
        if changed is None or changed:
            out |= {s["id"]: s for s in self._entries(conn, now, changed)}
        stamp = db.to_iso(now)
        later = {r[0] for r in conn.execute("SELECT cluster_id FROM stories WHERE seen_at > ? OR published_at > ?", (stamp, stamp))} | {
            r[0] for r in conn.execute("SELECT cluster_id FROM labels WHERE labelled_at > ?", (stamp,))}
        self.read = {"now": now, "sizes": sizes, "counts": counts, "later": later, "out": out}
        found = sorted(out.values(), key=lambda s: s["_when"], reverse=True)
        # Which stories the reading list leaves out matters only for lists holding one that has not been scored.
        open_ = [s for s in found if s["_waiting"] or (not s["scored"] and s["_may_send"])]
        about, kinds = {t for s in open_ for t in s["tickers"]}, {c for s in open_ for c in s["categories"]}
        lists = shortlist.buckets((shortlist.Group(s["id"], s["_when"], s["credibility"], frozenset(s["tickers"]), frozenset(s["categories"]), s["kind"] == "filing")
                                   for s in found if s["_may_send"] and s["_when"] >= now - timedelta(days=NEWS_DAYS)
                                   and (about.intersection(s["tickers"]) or kinds.intersection(s["categories"]))), now) if open_ else {}
        chosen = {gid for lst in lists.values() for gid, _ in lst}
        for s in found:
            s["minor"] = (not s["scored"] and s["_may_send"] if self.rules else s["_waiting"]) and s["id"] not in chosen
            if s["minor"] and not self.rules:
                s["unscored_reason"] = ("A filing notice does not say what is in the document" if s["kind"] == "filing" else
                                        "The AI reads the most credible and recent stories first")
        unread = {s["id"] for s in open_ if s["_waiting"]}
        self.waiting = unread & chosen
        self.unread = {k: shortlist.unread_share(lst, unread) for k, lst in lists.items()}
        return found

    def _entries(self, conn, now: datetime, only: set[str] | None) -> list[dict]:
        """The entries themselves: all of them, or only some groups of stories."""
        mine = "" if only is None else " AND s.cluster_id IN (SELECT value FROM json_each(:only))"
        args = {"now": db.to_iso(now), "only": json.dumps(sorted(only or ()))}
        tick: dict[str, set] = {}
        cat: dict[str, set] = {}
        join = "" if only is None else " x JOIN stories s ON s.id = x.story_id" + mine
        for sid, x in conn.execute("SELECT story_id, ticker FROM story_tickers" + join, args):
            tick.setdefault(sid, set()).add(x)
        tone = dict(tuple(r) for r in conn.execute("SELECT story_id, tone FROM story_tone" + join, args))
        for sid, x in conn.execute("SELECT story_id, category FROM story_categories" + join, args):
            cat.setdefault(sid, set()).add(x)
        labels = {r["cluster_id"]: dict(r) for r in conn.execute("SELECT * FROM labels s WHERE labelled_at <= :now" + mine, args)}
        groups: dict[str, list[dict]] = {}
        for r in conn.execute("SELECT s.* FROM stories s WHERE s.seen_at <= :now AND (s.published_at IS NULL OR s.published_at <= :now)" + mine +
                              " ORDER BY COALESCE(s.published_at, s.seen_at) DESC, s.id", args):
            groups.setdefault(r["cluster_id"], []).append(dict(r))
        out = []
        for cid, g in groups.items():
            if not any(tick.get(r["id"]) or cat.get(r["id"]) for r in g):
                continue  # nothing we follow, since the matching rules changed
            first = min(g, key=lambda r: r["published_at"] or r["seen_at"])
            when = db.from_iso(first["published_at"] or first["seen_at"])
            best, lab = max(g, key=lambda r: r["credibility"]), labels.get(cid)
            ok, may_send = bool(lab and lab["status"] == "ok"), any(r["may_send_to_ai"] for r in g)
            if self.rules:
                may_send = bool(lab) or any(labeller.may_read(r) for r in g)
            if ok:
                why = None
            elif lab:
                why = lab["reject_reason"] or "The label failed its checks"
            else:
                why = "Waiting to be read" if may_send else "The app may show this source's headlines but not score them"
            strength = lab["relevance"] * best["credibility"] * lab["novelty"] * lab["materiality"] * abs(lab["direction"]) if ok else 0
            out.append({
                "id": cid, "title": best["title"], "summary": best["summary"], "url": best["url"], "source": self._source_name(best["source"]),
                "domain": best["domain"], "published_at": first["published_at"], "seen_at": min(r["seen_at"] for r in g),
                "tickers": sorted(set().union(*(tick.get(r["id"], set()) for r in g))),
                "categories": sorted(set().union(*(cat.get(r["id"], set()) for r in g))),
                "direction": lab["direction"] if ok else None, "breaking": strength >= 0.2 and now - when < timedelta(hours=2),
                "credibility": best["credibility"], "kind": best["kind"], "scored": ok, "unscored_reason": why, "copies": len(g),
                "affects": json.loads(lab["tickers"] or "[]") if ok else None, "reason": lab["reason"] if ok else None, "tone": tone.get(best["id"]),
                "_when": when, "_label": lab if ok else None, "_waiting": lab is None and may_send, "_may_send": may_send})
        return out

    def _news_status(self, conn, market: str, now: datetime) -> str:
        """Were the sources that can be scored working? One failed poll is forgiven; two hours of silence is not."""
        st = {r["source"]: dict(r) for r in conn.execute("SELECT * FROM source_status")}

        def fresh(key: str) -> bool:
            r = st.get(key)
            return bool(r and r["enabled"] and r["last_ok_at"] and now - db.from_iso(r["last_ok_at"]) < timedelta(hours=2))

        if not fresh("gdelt") or (market == "US" and not fresh("edgar")):
            return "sources_down"
        if self.rules:
            return "ok"
        ai = st.get(labeller.KEY)
        # One slow answer from the AI must not blank every share's news, so a failure counts once it has lasted 15 minutes.
        good = fresh(labeller.KEY) and (not ai["last_error"] or now - db.from_iso(ai["last_ok_at"]) < timedelta(minutes=15))
        return "ok" if good else "not_labelled"

    def _score_accounts(self, conn, book: portfolio.Book) -> dict[str, tuple]:
        return accounts.score_all(conn, self.shares, book.quotes, book.now.date(), self.model, self.cfg["shares"].get("bank_accounts", ("banks",)))

    # ---------- one share ----------

    def _news_scores(self, conn, share: dict, stories: list[dict], quote: dict, own: dict, mkt: dict, mkt_quote: dict | None,
                     sigma: float, now: datetime) -> dict[str, dict[str, FactorScore]]:
        market, cat, me = share["market"], share["category"], share["id"]
        buckets: dict[str, list] = {k: [] for k in NAMES}
        stories = stories if isinstance(stories, StoryList) else StoryList(stories)
        unread = {"company_news": self.unread.get("share:" + me, 0), "sector_news": self.unread.get("sector:" + cat, 0),
                  "geopolitics": self.unread.get("world", 0)}
        when = {}
        oldest = now - timedelta(days=90)
        for group in (stories.named.get(me, ()), stories.sector.get(cat, ()), stories.world):
            for s in group:
                if s["_when"] < oldest:
                    break  # newest first, and nothing older than 50 trading days is ever scored
                key = events.assign_factor(s["_kind"], s["_who"], s["_label"]["category"], me, cat)
                if key and s["id"] not in when:
                    buckets[key].append((stories.event(s, market, now), s["_kind"]))
                    when[s["id"]] = s["_when"]
        try:
            b = self._once(("beta", me), lambda: factors.beta(*factors.aligned_returns(own, mkt, self.model)[1:]))
        except NotAvailable:
            b = None

        def before(prices: dict, t: datetime) -> float | None:
            """The last close at or before the news."""
            d = calendars.last_finished_session(market, t).isoformat()
            return prices.get(d)

        status, out = self._news_status(conn, market, now), {}
        for key, items in buckets.items():
            items = events.distinct(items)
            ev = events.geo_events(items, cat, self.geo) if key == "geopolitics" else [e for e, _ in items]
            out[key] = {}
            if unread[key] > shortlist.MAX_WAITING:  # half a picture could point the wrong way
                gap = FactorScore(None, f"Not available yet: the app has read {100 * (1 - unread[key]):.0f}% of the stories on its list, and needs {100 * (1 - shortlist.MAX_WAITING):.0f}%",
                                  details={"status": "not_labelled"})
                out[key] = dict.fromkeys(HORIZONS, gap)
                continue
            for h in HORIZONS:
                used, car = events.recent_events(ev, h, self.model), None
                if used and b is not None and mkt_quote:
                    t0 = min(when[e.cluster_id] for e in used)
                    try:
                        car = factors.car_since(before(own, t0), quote["price"], before(mkt, t0), mkt_quote["price"], b)
                    except NotAvailable:
                        pass
                out[key][h] = events.news_factor(ev, car, h, self.model, status=status, label=NAMES[key], sigma_d=sigma)
        return out

    def _attention(self, conn, ticker: str, now: datetime) -> float | None:
        """Story counts per day, by when the app first saw them. Days the app was not running are unknown, not zero."""
        today, n = now.date(), int(self.model["params"]["attention_days"]["value"])
        if self.counted.get("key") != (today, self.stories_at):
            ran, by = set(), {}
            for r in conn.execute("SELECT started_at, last_alive_at FROM app_sessions"):
                d, end = db.from_iso(r["started_at"]).date(), db.from_iso(r["last_alive_at"]).date()
                while d <= end:
                    ran.add(d)
                    d += timedelta(1)
            for t, day, k in conn.execute(
                    "SELECT t.ticker, substr(s.seen_at,1,10), COUNT(DISTINCT s.cluster_id) FROM stories s JOIN story_tickers t ON t.story_id=s.id "
                    "WHERE s.seen_at >= ? AND julianday(s.seen_at) - julianday(s.published_at) < 2 GROUP BY 1, 2", ((today - timedelta(n)).isoformat(),)):
                by.setdefault(t, {})[day] = k
            self.counted = {"key": (today, self.stories_at), "ran": ran, "by": by}
        ran, counts = self.counted["ran"], self.counted["by"].get(ticker, {})
        days = [today - timedelta(i) for i in range(n, 0, -1)]
        return factors.attention_z([counts.get(d.isoformat(), 0) if d in ran else None for d in days], counts.get(today.isoformat(), 0), self.model)

    def inputs(self, conn, ticker: str, now: datetime, stories: list[dict]) -> dict:
        """Everything a share's forecasts are made from. Raises NotAvailable when no honest forecast exists."""
        share = self.shares[ticker]
        market, cat, bench = share["market"], share["category"], self.bench[share["market"]]["id"]
        quote, mkt_quote = self._quote(conn, ticker, market, now), self._quote(conn, bench, market, now)
        if not quote:
            raise NotAvailable("No price has arrived yet")
        own, mkt = self._prices(conn, ticker), self._prices(conn, bench)

        def simple_vol() -> float:
            p = list(own.values())
            return vol.ewma_daily([math.log(b / a) for a, b in zip(p, p[1:])], self.model["params"]["ewma_decay"]["value"])

        simple = self._once(("simple", ticker), simple_vol)
        x = {"share": share, "quote": quote, "mkt_quote": mkt_quote, "simple": simple, "now": now,
             "got": {h: self.range_model.sigma_d(ticker, h, market, now) if self.range_model else None for h in HORIZONS}}
        news = self.news_by_horizon(conn, ticker, x, stories, now)

        def from_closes() -> dict:
            peers = {s["id"]: self._prices(conn, s["id"]) for s in self.shares.values() if s["category"] == cat and s["id"] != ticker}
            drivers = {k: self._prices(conn, m["id"]) for k, m in self.cfg["shares"]["macro"].items()}
            return {"economy": factors.economy_z(own, mkt, drivers, self.model), "reversal": factors.reversal_z(own, peers, mkt, self.model),
                    "trend": factors.trend_z(own, mkt, self.model)}

        fixed = self._once(("factors", ticker), from_closes) | {"quality": self.accounts.get(ticker, (None,))[0]}
        return x | {"z": {h: fixed | news[h] for h in HORIZONS}, "attention": self._attention(conn, ticker, now)}

    def news_by_horizon(self, conn, ticker: str, x: dict, stories: list[dict], now: datetime) -> dict[str, dict[str, FactorScore]]:
        market = x["share"]["market"]
        got = self._news_scores(conn, x["share"], stories, x["quote"], self._prices(conn, ticker), self._prices(conn, self.bench[market]["id"]), x["mkt_quote"], x["simple"], now)
        return {h: {k: v[h] for k, v in got.items()} for h in HORIZONS}

    def build_share(self, conn, ticker: str, now: datetime, stories: list[dict], book: portfolio.Book, x: dict | None, made: dict | None, why: str | None) -> dict:
        """One share's page. x and made are its inputs and forecasts, or why says what is missing."""
        share = self.shares[ticker]
        market, bench = share["market"], self.bench[share["market"]]["id"]
        quote = x["quote"] if x else self._quote(conn, ticker, market, now)
        cost = self.costs[market]
        row = {"ticker": ticker, "name": share["name"], "market": market, "category": share["category"], "stale": True,
               **dict.fromkeys(("price", "currency", "unit", "change_pct", "price_time", "delay_label", "grade", "forecasts", "suggestion",
                                "price_reason", "forecast_reason", "source")),
               "spark": list(self._prices(conn, ticker, "close").values())[-30:]}
        own, mkt = self._prices(conn, ticker), self._prices(conn, bench)
        mine = [s if not s["scored"] or ticker in s["affects"] else s | {"direction": None, "scored": False, "unscored_reason": "This headline was not judged to be about this share, so at most it counts as sector news"}
                for s in stories.about.get(ticker, [])]
        page = {"share": row, "made_at": db.to_iso(now), "model_version": self.model_version(),
                **dict.fromkeys(("forecasts", "sentence", "cases", "strongest_objection", "would_change", "changed_since", "plan", "trade")),
                "history": [{"date": d, "close": c} for d, c in self._prices(conn, ticker, "close").items()],
                "moves": self._moves(ticker, own, mkt, mine, market), "stories": [public(s) for s in mine[:60]],
                "costs": {"round_trip_pct": 100 * cost}, "accounts": self.accounts.get(ticker, (None, None))[1]}
        if not quote:
            row["price_reason"] = row["forecast_reason"] = "No price has arrived yet"
            return page
        row.update({k: quote[k] for k in ("price", "currency", "unit", "change_pct", "price_time", "delay_label", "stale")})
        row["source"] = self._source_name(quote["source"])
        if not made:
            row["forecast_reason"] = why
            return page
        fc = [self._finish(made[h], x, h) for h in HORIZONS]
        shown = [c for d, c in self._prices(conn, ticker, "close").items() if d <= _local(db.from_iso(quote["price_time"]), market).isoformat()]
        for f in fc:
            f["base_rate"], f["cost"] = record.past_rate(shown, f["h"]), cost

        plans = {f["horizon"]: self._plan(share, f, cost, quote, now) for f in fc}
        best = max(HORIZONS, key=lambda h: (RANK.get(plans[h]["label"], 0), plans[h]["label"] != "No view", h == "1m"))
        if ticker in book.held:
            best = book.held[ticker]["horizon"]
            self._held_plans(plans, {f["horizon"]: f for f in fc}, book, ticker, cost, quote)
        row["grade"] = plans[best]["grade"]
        row["suggestion"] = {"label": plans[best]["label"], "horizon": best, "reason": plans[best]["reason"], "confidence": plans[best]["confidence"]["level"]}
        row["forecasts"] = {f["horizon"]: {"p_up": f["p_up"], "range80": f["ranges"]["80"], "mid": f["mid"]} for f in fc}
        row["by_method"] = {k: {f["horizon"]: {"p_up": round(v["p_up"], 4), "range80": [_short(x) for x in v["ranges"]["80"]], "mid": _short(v["mid"])} for f in fc if (v := f["by_method"][k])}
                            for k in methods.METHODS if k != methods.DEFAULT}
        ids = {i for f in fc for x in f["factors"] for i in x["story_ids"]}
        named = {s["id"]: s for s in mine}
        shown = {s["id"] for s in mine[:60]} | ids
        used = [stories[i] for i in sorted(stories.at[i] for i in shown | {s["id"] for s in mine} if i in stories.at)]
        page |= {"forecasts": fc, "plan": plans, "sentence": {f["horizon"]: combine.sentence(f["p_up"], f["horizon"]) for f in fc},
                 "stories": [public(named.get(s["id"], s)) for s in used if s["id"] in shown], "cases": {f["horizon"]: self._cases(f, used) for f in fc},
                 "strongest_objection": self._objection(fc), "would_change": self._would_change(share, fc),
                 "changed_since": self._changed(conn, ticker, fc, ids, used), "trade": self._trade(book, ticker, fc, plans)}
        return page

    def _held_plans(self, plans: dict, fc: dict, book: portfolio.Book, ticker: str, cost: float, quote: dict) -> None:
        """While a share is held, the timeframe chosen at entry decides between Hold and Sell for the whole share."""
        h = book.held[ticker]["horizon"]
        p, f = plans[h], fc[h]
        got = suggest.suggestion(f["S"], f["alpha"], cost, quote["stale"], p["grade"], held=True, exit_reason=book.exit_reason(ticker, None) or self.lab.exits.get(ticker))
        for k, x in plans.items():
            x["buy"] = None
            if got["label"] == "No view":
                x |= {} if k == h else {"label": "No view", "reason": p["reason"], "confidence": p["confidence"]}
            else:
                x |= {**got, "reason": got["reason"] if k == h else f"You hold this share for {portfolio.WORDS[h]}, so that timeframe decides. {got['reason']}"}

    @staticmethod
    def _trade(book: portfolio.Book, ticker: str, fc: list[dict], plans: dict) -> dict:
        """What the pretend portfolio could do with this share now."""
        q, p, o = book.quotes[ticker], book.held.get(ticker), book.pending.get(ticker)
        can = {}
        for f in fc:
            ok = plans[f["horizon"]]["label"] in portfolio.BUYABLE and not (p or o or q["stale"])
            can[f["horizon"]] = book.room(ticker, q["price"], f["ranges"]["80"][0]) if ok else None
        return {"held": {k: p[k] for k in ("horizon", "shares", "price", "filled_at", "lower", "upper", "exit_by")} | {"value": book.value(p), "gain": book.value(p) + p["cash"]}
                if p else None, "waiting": {k: o[k] for k in ("id", "side", "horizon", "amount", "created_at", "limit_price", "valid_until")} if o else None, "room": can}

    def _finish(self, f: dict, x: dict, h: str) -> dict:
        """The other methods beside the app's forecast, and the details that every saved forecast carries."""
        me, market, z = x["share"]["id"], x["share"]["market"], x["z"][h]
        surprise = self.range_model.fitted.surprise.get((me, h)) if self.range_model else None
        scores = {"trend": z["trend"].z if hasattr(z["trend"], "z") else z["trend"], "snapback": self.snap.get(me)}
        f["by_method"] = {k: methods.variant(f, k, x["got"][h], x["simple"], surprise, scores.get(k), self.model["params"]["t_df"]["value"]) for k in methods.METHODS}
        self.claude.add(f, me)
        f["target_date"] = calendars.add_sessions(market, _local(db.from_iso(x["quote"]["price_time"]), market), f["h"]).isoformat()
        f["model_version"] = self.model_version()
        return f

    def app_forecast(self, x: dict, h: str, added=None, sigma: tuple[str, float] | None = None, swap=None) -> dict:
        """The forecast for one timeframe. added, sigma and swap come from switched-on or shadow algorithms; see combine.forecast."""
        got, simple = x["got"][h], x["simple"]
        ic = self.model["params"]["ic"] | {"value": self.record[h]["ic_used"]}
        model = self.model | {"params": self.model["params"] | {"ic": ic}}
        own = got["sigma_d"] if got else simple
        f = combine.forecast(x["z"][h], sigma[1] if sigma else own, x["attention"], x["quote"]["price"], h, model, added=added, swap=swap)
        if got:
            f["maths"][:0] = [
                {"title": "Daily volatility from the price-range model", "formula": "sigma_d = (Log-HAR x boosted trees x GARCH x neural network)^(1/4), each fitted to this timeframe",
                 "filled": f"({' x '.join(f'{got[k]:.6f}' for k in ranges.PARTS if k in got)})^(1/{sum(k in got for k in ranges.PARTS)}), using prices to {got['as_of']}", "result": f"{got['sigma_d']:.6f}"},
                {"title": "For comparison: the simpler formula", "formula": "Exponentially weighted volatility, decay 0.94",
                 "filled": "Not used in this forecast", "result": f"{simple:.6f}"}]
            f["range_model"] = {"name": "Average of four models", **got, "simple": simple}
        else:
            why = self.range_error if not self.range_model else "this share's price history is missing or behind"
            f["warnings"].append(f"The better price-range model was not used because {why}. The simpler formula was used instead")
            f["range_model"] = {"name": "Exponentially weighted (simpler fallback)", "sigma_d": simple, "simple": simple}
        if sigma:
            f["maths"].insert(0, {"title": "Daily volatility from your algorithm", "formula": f"{sigma[0]}. This replaces the app's own figure below", "filled": f"The app's own: {own:.6f}", "result": f"{sigma[1]:.6f}"})
            f["range_model"] |= {"name": f"Your algorithm: {sigma[0]}", "sigma_d": sigma[1]}
        return f

    def _plan(self, share: dict, f: dict, cost: float, quote: dict, now: datetime) -> dict:
        """The practice suggestion, with when to buy, when to sell, and how sure the app is."""
        p, market = self.model["params"], share["market"]
        grade = suggest.data_grade(f["factors"], self.model)
        got = suggest.suggestion(f["S"], f["alpha"], cost, quote["stale"], grade)
        if not quote["stale"]:
            off = {x["key"]: x["reason"] for x in f["factors"] if x["key"] in NAMES and not x["available"]}
            if "company_news" in off:  # stricter than the brief: accounts and past prices cannot show what happened this morning
                got = {"label": "No view", "reason": f"The app has no view without this share's own news. {off['company_news']}."}
            elif off and got["label"] == "No view":
                got["reason"] = f"Too much information is missing. {next(iter(off.values()))}."
        df = p["t_df"]["value"]
        beat = float(student_t.sf((math.log1p(cost) - f["mu"]) / (f["sigma_h"] * combine.scale_k(df)), df))
        lo, hi = f["ranges"]["80"]
        if got["label"] == "Buy" and self.record[f["horizon"]]["warning"]:
            got = {"label": "Lean buy", "reason": got["reason"] + " Buy labels are paused, because this timeframe's saved forecasts have done worse than simple guesses."}
        level = self.record[f["horizon"]]["level"]
        if got["label"] == "No view":
            sure = {"level": "None", "why": "There is not enough up-to-date information to have a view."}
        elif level == "Low":
            sure = {"level": "Low", "why": "The scored track record is still too short or too weak, so confidence stays Low however strong the signal looks. "
                                           "It can rise only when enough saved forecasts have beaten simple guesses."}
        else:
            level = "Medium" if grade == "C" else level
            sure = {"level": level, "why": "Saved forecasts for this timeframe have beaten simple guesses so far. That can stop at any time. See Track record."}
        buy = None
        if got["label"] in ("Buy", "Lean buy"):
            buy = {"limit": f["price"] * (1 + 0.25 * f["sigma_h"]), "valid_until": calendars.add_sessions(market, _local(now, market), 1).isoformat()}
        return {**got, "grade": grade, "p_beat_cost": beat, "confidence": sure, "buy": buy,
                "sell": {"lower": lo, "upper": hi, "by": f["target_date"], "signal": -p["signal_threshold"]["value"]}}

    @staticmethod
    def _cases(f: dict, stories: list[dict]) -> dict:
        ids = {i for x in f["factors"] for i in x["story_ids"]}
        used = [s for s in stories if s["id"] in ids and s["direction"]]
        lo, hi = f["ranges"]["80"]

        def trigger(sign: int, word: str) -> str:
            s = next((s for s in used if s["direction"] * sign > 0), None)
            return (f"More news like \"{s['title']}\" could do this" if s else
                    f"No scored story points {word}, so it would take news the app has not seen")

        return {"bear": {"price": lo, "trigger": trigger(-1, "down")}, "bull": {"price": hi, "trigger": trigger(1, "up")},
                "base": {"price": f["mid"], "trigger": "No major surprise: the usual drift plus today's small signals"}}

    @staticmethod
    def _objection(fc: list[dict]) -> str:
        week = next(f for f in fc if f["horizon"] == "1w")
        off = [x["label"].lower() for x in week["factors"] if not x["available"] and x["weight"] > 0]
        return (f"The expected move over a week is {100 * week['mu']:+.2f}%, while a normal week moves about {100 * week['sigma_h']:.1f}% either way, "
                "so chance could easily outweigh the forecast." + (f" It also had to leave out: {', '.join(off)}." if off else ""))

    @staticmethod
    def _would_change(share: dict, fc: list[dict]) -> list[dict]:
        month = fc[-1]
        signal = (f"The 1-month signal rising to +0.5 (now {month['S']:+.2f})" if month["S"] < 0.5 else
                  f"The 1-month signal falling below +0.5 (now {month['S']:+.2f})")
        out = [f"A new scored story about {share['name']}, its sector or world events", signal]
        if any(not x["available"] and x["key"] in NAMES for x in month["factors"]):
            out.append("The missing news factors becoming available")
        out.append("Company results. The free sources do not give the next date, so check the company's own site")
        return [{"text": t, "date": None} for t in out]

    @staticmethod
    def _changed(conn, ticker: str, fc: list[dict], ids: set, stories: list[dict]) -> list[str] | None:
        """Compared with the last saved forecast. None when there is none."""
        out, any_old = [], False
        titles = {s["id"]: s["title"] for s in stories}
        for f in fc:
            r = conn.execute("SELECT payload FROM forecasts WHERE ticker=? AND horizon=? ORDER BY id DESC LIMIT 1", (ticker, f["horizon"])).fetchone()
            if not r:
                continue
            old, any_old = json.loads(r["payload"]), True
            if abs(old["p_up"] - f["p_up"]) >= 0.001:
                was = {x["key"]: x["contribution"] for x in old["factors"]}
                top = max(f["factors"], key=lambda x: abs(x["contribution"] - was.get(x["key"], 0)))
                resized = abs(f["sigma_h"] / old["sigma_h"] - 1) > 0.05 and abs(f["S"] - old["S"]) < 0.02
                why = "the expected size of moves" if resized else top["label"].lower()
                out.append(f"1-{PERIOD[f['horizon']]} chance of rising moved from {old['p_up']:.1%} to {f['p_up']:.1%}. Largest change: {why}")
            if f["horizon"] == "1m":
                new = ids - {i for x in old["factors"] for i in x["story_ids"]}
                out += [f"New story counted: {titles[i]}" for i in sorted(new) if i in titles][:3]
        return out if any_old else None

    def _find_moves(self, ticker: str, own: dict, mkt: dict) -> dict[str, list[dict]] | None:
        """Two years of moves are worked out again only when a new daily close arrives."""
        key = tuple((len(p), *(list(p.items())[-1] if p else ()), sum(p.values())) for p in (own, mkt))
        if self.move_cache.get(ticker, (None,))[0] != key:
            try:
                days, ri, rm = factors.aligned_returns(own, mkt, self.model)
                got = {w: moves.unusual_moves(days, ri, rm, w)[::-1][:25] for w in ("day", "week", "month")}
            except NotAvailable:
                got = None
            self.move_cache[ticker] = (key, got)
        return self.move_cache[ticker][1]

    def _moves(self, ticker: str, own: dict, mkt: dict, mine: list[dict], market: str) -> dict | None:
        got = self._find_moves(ticker, own, mkt)
        if got is None:
            return None
        out = {}
        for w, kept in got.items():
            found = [dict(m) for m in kept]
            for m in found:
                # From the close before the move began (four hours earlier, for news that leaked late) to its last close.
                a = calendars.session_close_utc(market, calendars.previous_session(market, m["start"])) - timedelta(hours=4)
                b = calendars.session_close_utc(market, m["end"])
                m["stories"] = [public(s) for s in mine if a <= s["_when"] <= b][:6]
            out[w] = found
        return out

    def _snap_back(self, conn) -> dict[str, float | None]:
        """How stretched each share is against the average of the other shares in its sector, on the days they all traded."""
        out = {}
        for t, s in self.shares.items():
            own = list(self._prices(conn, t).items())[-130:]
            peers = [self._prices(conn, x["id"]) for x in self.shares.values() if x["category"] == s["category"] and x["id"] != t]
            peers = [p for p in peers if own and p and next(iter(p)) <= own[0][0] and next(reversed(p)) >= own[-4 if len(own) > 3 else 0][0]]  # not one listed only lately
            days = [d for d, _ in own if all(d in p for p in peers)][-maths.OU_DAYS - 1:]
            if len(peers) < 3 or len(days) <= maths.OU_DAYS or days[-1] != own[-1][0] and len([d for d, _ in own if d > days[-1]]) > 3:
                out[t] = None
                continue
            mine = dict(own)
            pairs = list(zip(days, days[1:]))
            z = maths.snap_back([math.log(mine[b] / mine[a]) for a, b in pairs],
                                [math.fsum(math.log(p[b] / p[a]) for p in peers) / len(peers) for a, b in pairs])
            out[t] = None if z is None else max(-3.0, min(3.0, z))
        return out

    # ---------- since last time, past forecasts and methods ----------

    def _remember(self, conn, now: datetime) -> None:
        """At the start, keep what the last visit showed. Two visits within half an hour count as one."""
        got = {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT * FROM settings WHERE key IN ('screen','screen_before')")}
        last = got.get("screen")
        self.before = last if last and now - db.from_iso(last["at"]) > timedelta(minutes=30) else got.get("screen_before")
        if self.before:
            with conn:
                conn.execute("INSERT OR REPLACE INTO settings VALUES('screen_before',?)", (json.dumps(self.before),))

    def _since(self, conn, pages: dict, now: datetime) -> dict | None:
        """What changed between the end of the last visit and now."""
        seen = {t: {"price": p["share"]["price"], "p_up": {h: x["p_up"] for h, x in p["share"]["forecasts"].items()}, "label": p["share"]["suggestion"]["label"]}
                for t, p in pages.items() if p["forecasts"]}
        if seen:
            with conn:
                conn.execute("INSERT OR REPLACE INTO settings VALUES('screen',?)", (json.dumps({"at": db.to_iso(now), "shares": seen}),))
        if not self.before:
            return None
        at, rows = self.before["at"], []
        split = {r["symbol"] for r in conn.execute("SELECT symbol FROM splits WHERE date >= ?", (at[:10],))}
        for t, x in seen.items():
            old = self.before["shares"].get(t)
            if old and t not in split and old["price"]:
                rows.append({"ticker": t, "name": self.shares[t]["name"], "unit": pages[t]["share"]["unit"], "price_then": old["price"], "price_now": x["price"],
                             "change_pct": 100 * (x["price"] / old["price"] - 1), "p_then": old["p_up"].get("1m"), "p_now": x["p_up"]["1m"],
                             "label_then": old["label"], "label_now": x["label"]})
        n, inside = conn.execute("SELECT COUNT(*), COALESCE(SUM(in80),0) FROM results WHERE status='scored' AND scored_at > ?", (at,)).fetchone()
        return {"at": at, "stories": conn.execute("SELECT COUNT(DISTINCT cluster_id) FROM stories WHERE seen_at > ?", (at,)).fetchone()[0], "scored": n, "inside": inside,
                "shares": sorted(rows, key=lambda r: -abs(r["change_pct"]))}

    def _price_key(self) -> bool:
        """Without both parts of the Alpaca key there are no new prices."""
        return all(self.cfg["env"].get(k) for k in self.cfg["sources"]["sources"]["alpaca"]["needs_env"])

    def _live_status(self, conn, pages: dict) -> dict:
        st = {r["source"]: r["last_ok_at"] for r in conn.execute("SELECT source, last_ok_at FROM source_status")}
        return {"prices_at": max((p["share"]["price_time"] for p in pages.values() if p["share"]["price_time"]), default=None), "news_at": max((st[k] for k in self.sources if st.get(k)), default=None),
                "unread": sum(1 for s in self.waiting), "reader": "rules" if self.rules else "ai", "price_key": self._price_key(), "models": bool(self.range_model), "models_why": None if self.range_model else self.range_error}

    def methods_page(self, conn) -> dict:
        tests, live = methods.study(), methods.live(conn)
        return {"default": methods.DEFAULT, "methods": [{"key": k, "changes": kind, "study": tests[k], "live": live[k]} for k, (kind, _) in methods.METHODS.items()]}

    def past_page(self, conn, ticker: str) -> dict:
        """Forecasts already made for one share, by every method, beside what happened. Replays are kept apart from saved forecasts."""
        saved: dict[int, dict] = {}
        for r in conn.execute("SELECT f.id, f.horizon, f.made_at, f.base_price, f.target_date, f.payload, r.status, r.final_price, r.reason, m.method, m.p_up, m.low80, m.high80 "
                              "FROM forecasts f LEFT JOIN results r ON r.forecast_id=f.id LEFT JOIN method_forecasts m ON m.forecast_id=f.id "
                              "WHERE f.ticker=? AND f.official=1 ORDER BY f.id DESC LIMIT 7200", (ticker,)):
            if r["id"] not in saved:
                p = json.loads(r["payload"])
                saved[r["id"]] = {**{k: r[k] for k in ("horizon", "made_at", "base_price", "target_date", "status", "final_price", "reason")},
                                  "by": {methods.DEFAULT: [p["p_up"], *p["ranges"]["80"]]}}
            if r["method"]:
                saved[r["id"]]["by"][r["method"]] = [r["p_up"], r["low80"], r["high80"]]
        return {"unit": self.pages[ticker]["share"]["unit"], "saved": list(saved.values()), "replay": self.replays.get(ticker),
                "replay_why": None if self.replays else "The replay is worked out in the background and is not ready yet"}

    # ---------- all shares ----------

    def rebuild(self, conn, full: bool = True, news: bool = True) -> None:
        """Make the pages again: all of them, or only those that are out of date. `news`: stories may have arrived or been read."""
        with self.building:  # one at a time, because this also fills pretend orders
            self._rebuild(conn, full, news)

    def _out_of_date(self, conn, book: portfolio.Book, stories: StoryList, now: datetime, full: bool, status: str) -> tuple[list[str], dict[str, tuple]]:
        """The shares whose page should be made again, the most pressing first, and what every page depends on now.
        First those to save for the record, then held shares and those with new stories, then the ones whose price has moved, the longest waiting first."""
        base = (self.daily, id(self.range_model), id(self.record), status, now.date(), tuple(self.costs.items()), self.auto_buy)
        quotes, unsaved = book.quotes, self._unsaved(conn, now)
        marks, order = {}, []
        for i, (t, s) in enumerate(self.shares.items()):
            q, old = quotes.get(t), self.marks.get(t)
            z = self.accounts.get(t, (None,))[0]
            news = stories.mark(t, s["category"])
            busy = t in book.held or t in book.pending
            depends = (base, round(z.z, 1) if z and z.z is not None else None, bool(q) and q["stale"], busy, self.lab.exits.get(t),
                       tuple(self.unread.get(k, 0) > shortlist.MAX_WAITING for k in ("share:" + t, "sector:" + s["category"], "world")), self.claude.mark(t, s["category"]))
            marks[t] = (depends, news, q["price"] if q else None, now)
            if full or not old or t not in self.pages:
                order.append((0, not s.get("core"), i, t))
                continue
            moved = bool(q) and (not old[2] or abs(q["price"] / old[2] - 1) >= (0 if busy else MOVED)) and q["price"] != old[2]
            if t in unsaved:
                order.append((0, not s.get("core"), i, t))  # the Lab's trials compare the core shares with each other, so these go together
            elif busy and moved or news[:2] != old[1][:2] or busy != old[0][3]:
                order.append((1, 0, i, t))
            elif depends != old[0] or news != old[1]:
                order.append((2, 0, i, t))
            elif moved or now - old[3] >= timedelta(minutes=10):  # stories lose weight as they age
                order.append((3, old[3], i, t))
        return [x[-1] for x in sorted(order, key=lambda x: (x[0], x[1], x[2]))], marks

    def _rebuild(self, conn, full: bool, news: bool) -> None:
        now = self.now().replace(microsecond=0)
        self.load_settings(conn)
        if (n := results.settle_due(conn, self.known, self.known_bench, now, set(self.shares))) or not self.version:
            self.record = results.track_record(results.log_rows(conn, self.known), *self._skill())
            if n:
                with conn:
                    portfolio.alert(conn, f"scored:{db.to_iso(now)}", "scored", f"{n} saved forecast{'s have' if n > 1 else ' has'} been checked against what happened.", now)
        new_list = full or news or self.stories is None or not timedelta(0) <= now - self.stories_at < RELOAD
        if new_list:
            self.stories, self.stories_at = StoryList(self._stories(conn, now, again=full)), now
        stories = self.stories
        book = self.book(conn, now)
        book.fill()
        self._check_daily(conn)
        if full or self.accounts_at is None or not timedelta(0) <= now - self.accounts_at < RELOAD:
            self.accounts, self.accounts_at = self._score_accounts(conn, book), now
        self.snap = self._once(("snap",), lambda: self._snap_back(conn))
        self.lab.find_exits(conn, book)
        status = self._news_status(conn, "US", now)
        self.claude.look(conn, stories, now)
        todo, marks = self._out_of_date(conn, book, stories, now, full, status)
        began, waiting = time.monotonic(), []
        if not full:
            n = max(60, int(PASS_SECONDS / self.per_share))
            if self.lab.chosen(conn) and any(self.shares[t].get("core") for t in todo[:n]):  # a switched-on algorithm looks at the core shares together
                together = [t for t, s in self.shares.items() if s.get("core")]
                todo = together + [t for t in todo if t not in set(together)]
            todo, waiting = todo[:n], todo[n:]
        found, why = {}, {}
        for t in todo:
            try:
                found[t] = self.inputs(conn, t, now, stories)
            except NotAvailable as e:
                why[t] = str(e)
        made, chosen = self.lab.make(conn, found, stories, now)
        self.in_use = tuple(a.key for _, a in sorted(chosen.items()))
        remade = set(todo)
        self.inputs_now = {t: x for t, x in self.inputs_now.items() if t not in remade} | found  # a new one, because other workers may be reading the old one
        self.built = (self.inputs_now, stories, chosen)
        self.claude.take(conn, found, now)
        done = {t: self.build_share(conn, t, now, stories, book, found.get(t), made.get(t), why.get(t)) for t in todo}
        pages = {t: done.get(t) or self.pages[t] for t in self.shares}
        self.marks |= {t: marks[t] for t in todo}
        if len(todo) >= 10:
            self.per_share = max(0.001, (time.monotonic() - began) / len(todo))
        self.waits = any(marks[t][:2] != self.marks[t][:2] for t in waiting) or bool(waiting and self._unsaved(conn, now) & set(waiting))
        self._act(conn, book, pages, stories, now)
        if saved := self._save(conn, done, now):
            self.lab.shadow_exits(conn, book, saved, now)

        def interest(t: str) -> tuple:
            p = pages[t]
            if not p["forecasts"]:
                return (-1, 0.0)
            return (max(RANK.get(x["label"], 0) for x in p["plan"].values()), max(abs(f["S"]) for f in p["forecasts"]))

        def row(t: str) -> dict:
            """The list shows the newest price, also where the forecasts were made a moment before it."""
            r, q = pages[t]["share"], book.quotes.get(t)
            return r if t in done or not q or r["price"] is None else r | {k: q[k] for k in ("price", "change_pct", "price_time", "delay_label", "stale")}

        lead = max(pages, key=interest)
        indices = []
        for market, b in self.bench.items():
            q = self._quote(conn, b["id"], market, now) or {"stale": True, "reason": "No price has arrived yet"}
            indices.append({"id": b["id"], "name": b["name"], **{k: q.get(k) for k in ("price", "change_pct", "price_time", "delay_label", "stale", "reason")}})
        front = {"app_name": "The Stocker Ledger", "now": db.to_iso(now), "categories": [{"key": k, "label": v} for k, v in self.cfg["shares"]["categories"].items()],
                 "indices": indices, "lead_ticker": lead if pages[lead]["forecasts"] else None,
                 "offline_gap": {"hours": self.gap_hours} if self.gap_hours and self.gap_hours >= 1 else None,
                 "unseen_alerts": conn.execute("SELECT COUNT(*) FROM alerts WHERE seen=0").fetchone()[0],
                 "since": self._since(conn, pages, now), "live": self._live_status(conn, pages),
                 "record_warnings": [h for h in HORIZONS if self.record[h]["warning"]], "shares": [row(t) for t in pages]}
        latest = [s for s in stories if s["_when"] > now - timedelta(days=NEWS_DAYS)] if new_list or not self.version else self.news
        with self.lock:
            self.pages, self.front, self.news = pages, front, latest
            self.version += 1

    def _act(self, conn, book: portfolio.Book, pages: dict, stories: list[dict], now: datetime) -> None:
        """Apply the exit rules, follow Buy labels if that is switched on, and raise alerts."""
        for t, p in list(book.held.items()):
            if t in book.pending or t not in pages:
                continue
            page = pages[t]
            plan = (page["plan"] or {}).get(p["horizon"])
            usable = plan and plan["label"] != "No view"
            S = next(f["S"] for f in page["forecasts"] if f["horizon"] == p["horizon"]) if usable else None
            if why := book.exit_reason(t, S) or self.lab.exits.get(t):
                n = book.sell(t, why, by="app")
                with conn:
                    portfolio.alert(conn, f"exit:{n}", "sell", f"Time to sell {self.shares[t]['name']}: {why[0].lower() + why[1:]}. The pretend sale happens at the next price, "
                                                               "which may be better or worse.", now, t)
        for t, page in pages.items():
            if not page["plan"]:
                continue
            day = _local(now, self.shares[t]["market"]).isoformat()
            best = page["share"]["suggestion"]
            if best["label"] == "Buy":  # with hundreds of shares, an alert for each slight lean would bury the ones that matter
                with conn:
                    portfolio.alert(conn, f"label:{t}:{best['label']}:{day}", "buy", f"{best['label']}: {self.shares[t]['name']} at {portfolio.WORDS[best['horizon']]}. "
                                                                                    f"Confidence is {best['confidence'].lower()}.", now, t)
            if self.auto_buy and best["label"] == "Buy" and t not in book.held and t not in book.pending and not conn.execute(
                    "SELECT 1 FROM orders WHERE ticker=? AND side='buy' AND placed_by='app' AND created_at >= ?", (t, db.to_iso(now - timedelta(hours=20)))).fetchone():
                try:
                    book.buy(t, best["horizon"], next(f for f in page["forecasts"] if f["horizon"] == best["horizon"]), page["plan"][best["horizon"]], by="app")
                except portfolio.Refused as e:
                    log.info("No pretend order for %s: %s", t, e)
        with conn:
            for s in stories:
                if s["breaking"] and s["tickers"]:
                    portfolio.alert(conn, f"news:{s['id']}", "news", f"Breaking: {s['title']}", now, s["tickers"][0])
            for h, r in self.record.items():
                if r["warning"]:
                    portfolio.alert(conn, f"warning:{h}:{now:%Y-%m}", "warning", f"The {portfolio.WORDS[h]} forecasts have done worse than simple guesses, so Buy labels are paused.", now)

    def portfolio_page(self, conn) -> dict:
        now = self.now()
        self.load_settings(conn)
        page = self.book(conn, now).page()
        fx = self.cfg["shares"].get("macro", {}).get("sterling", {}).get("id", "")
        return page | {"history": portfolio.history(conn, self.known, self.bench, fx, self.costs, now), "auto_buy": self.auto_buy,
                       "cost_defaults": {m: suggest.round_trip_cost(m, self.model) for m in ("UK", "US")}, "now": db.to_iso(now)}

    def order(self, conn, action: str, ticker: str | None = None, horizon: str | None = None, amount: float | None = None, order_id: int | None = None) -> None:
        """A pretend order placed by the user, then fresh pages."""
        with self.building:
            book = self.book(conn)
            if action == "cancel":
                book.cancel(order_id)
            elif action == "sell":
                book.sell(ticker, "Sold by you")
            else:
                page = self.pages.get(ticker) or {}
                if not page.get("plan"):
                    raise portfolio.Refused("There is no forecast for this share, so there is no range to set the exits")
                book.buy(ticker, horizon, next(f for f in page["forecasts"] if f["horizon"] == horizon), page["plan"][horizon], amount)
        self.rebuild(conn, full=False)

    def record_page(self, conn) -> dict:
        rows = results.log_rows(conn, self.known)
        return {"horizons": results.track_record(rows, *self._skill()), "saved": len(rows), "first": rows[0]["made_at"] if rows else None, "prior": self._skill()[0]}

    @staticmethod
    def alerts_page(conn) -> dict:
        rows = [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 100")]
        return {"alerts": [{**{k: r[k] for k in ("id", "created_at", "kind", "ticker", "text")}, "seen": bool(r["seen"])} for r in rows],
                "unseen": conn.execute("SELECT COUNT(*) FROM alerts WHERE seen=0").fetchone()[0]}

    def _ready(self, ticker: str, now: datetime) -> bool:
        """A saved forecast can never be corrected, so just after a start it waits for the models and this share's news, for up to 15 minutes."""
        if self.started is None or now - self.started > timedelta(minutes=15):
            return True
        return {"news", "ranges"} <= self.tried and self.unread.get("share:" + ticker, 0) <= 0.3 and not self.claude.expected(ticker, now)

    def _closed(self, market: str, now: datetime) -> datetime | None:
        """The close that a forecast made now would follow, or None outside the hours when forecasts are saved."""
        session = calendars.last_finished_session(market, now, timedelta(minutes=30))
        return None if now >= calendars.session_open_utc(market, calendars.add_sessions(market, session, 1)) else calendars.session_close_utc(market, session)

    def _unsaved(self, conn, now: datetime) -> set[str]:
        """Shares that still need a saved forecast for the last close, and are ready for one."""
        out = set()
        for market in self.bench:
            if not (close := self._closed(market, now)):
                continue
            have = {r[0] for r in conn.execute("SELECT DISTINCT ticker FROM forecasts WHERE official=1 AND made_at >= ?", (db.to_iso(close),))}
            timely = {r[0] for r in conn.execute("SELECT symbol FROM quotes WHERE price_time >= ?", (db.to_iso(close - timedelta(minutes=30)),))}
            out |= {t for t, s in self.shares.items() if s["market"] == market and t in timely and t not in have and self._ready(t, now)}
        return out

    def _save(self, conn, pages: dict, now: datetime) -> set[str]:
        """One official forecast per share, timeframe and trading day: the first time the app is open between half an
        hour after that day's close and the next opening. A day without the app has none, and is never filled in later.
        Returns the shares saved. Algorithms on live trial make theirs at the same moment, from the same information."""
        saved, shadows, wanted = set(), None, self._unsaved(conn, now)
        for t, p in pages.items():
            if t not in wanted or not p["forecasts"] or p["share"]["stale"]:
                continue
            close = self._closed(p["share"]["market"], now)
            if db.from_iso(p["share"]["price_time"]) < close - timedelta(minutes=30):
                continue
            if shadows is None:
                shadows = self.lab.shadow_forecasts(conn, self.built[0], self.built[1], now, self.built[2]) if self.built and any(self.lab.covers(x) for x in wanted) else []
            with conn:
                conn.execute("BEGIN IMMEDIATE")  # two rebuilds at once must not both save
                if conn.execute("SELECT 1 FROM forecasts WHERE ticker=? AND official=1 AND made_at >= ?", (t, db.to_iso(close))).fetchone():
                    continue
                for f in p["forecasts"]:
                    payload = {**{k: v for k, v in f.items() if k != "by_method"}, "suggestion": p["plan"][f["horizon"]], "unit": p["share"]["unit"]}
                    cur = conn.execute("INSERT INTO forecasts(ticker,horizon,made_at,official,base_price,base_price_time,target_date,model_version,payload) "
                                 "VALUES(?,?,?,1,?,?,?,?,?)", (t, f["horizon"], db.to_iso(now), f["price"], p["share"]["price_time"], f["target_date"],
                                                               f["model_version"], json.dumps(payload, allow_nan=False)))
                    methods.save(conn, cur.lastrowid, f["by_method"])
                    self.claude.used(conn, cur.lastrowid, f)
                    self.lab.save_shadow(conn, cur.lastrowid, t, f["horizon"], shadows)
                saved.add(t)
        return saved

    def log_page(self, conn, ticker: str | None) -> dict:
        out = []
        for r in conn.execute("SELECT f.*, r.status, r.reason, r.final_price, r.ret, r.in80 FROM forecasts f LEFT JOIN results r ON r.forecast_id=f.id "
                              "WHERE (? IS NULL OR ticker=?) ORDER BY f.id DESC LIMIT 600", (ticker, ticker)):
            p = json.loads(r["payload"])
            out.append({k: r[k] for k in ("id", "ticker", "horizon", "made_at", "base_price", "target_date", "model_version")}
                       | {"official": bool(r["official"]), "p_up": p["p_up"], "range80": p["ranges"]["80"], "unit": p.get("unit"), "label": (p.get("suggestion") or {}).get("label"),
                          "result": {"status": r["status"], "reason": r["reason"], "price": r["final_price"], "ret": r["ret"], "in80": r["in80"]} if r["status"] else None})
        return {"rows": out, "gaps": self._gaps(conn)}

    def _gaps(self, conn) -> list[dict]:
        first = conn.execute("SELECT MIN(made_at) FROM forecasts").fetchone()[0]
        if not first:
            return []
        out, now, first = [], self.now(), db.from_iso(first)
        for market in self.bench:
            ids = [s["id"] for s in self.shares.values() if s["market"] == market]
            for d in calendars.sessions_between(market, _local(first, market), calendars.last_finished_session(market, now)):
                a = calendars.session_close_utc(market, d)
                b = calendars.session_open_utc(market, calendars.add_sessions(market, d, 1))
                if a < first or b > now:
                    continue
                span = (db.to_iso(a), db.to_iso(b))
                if conn.execute(f"SELECT 1 FROM forecasts WHERE ticker IN ({','.join('?' * len(ids))}) AND made_at>=? AND made_at<?", (*ids, *span)).fetchone():
                    continue
                ran = conn.execute("SELECT 1 FROM app_sessions WHERE last_alive_at>=? AND started_at<?", span).fetchone()
                out.append({"date": d.isoformat(), "reason": f"{market}: no usable price" if ran else f"{market}: App closed"})
        return sorted(out, key=lambda g: g["date"], reverse=True)

    def sources_page(self, conn) -> dict:
        st = {r["source"]: dict(r) for r in conn.execute("SELECT * FROM source_status")}
        out = []
        for key, s in self.cfg["sources"]["sources"].items():
            r = st.get(key, {})
            on = bool(r["enabled"]) if r else bool(s.get("enabled"))
            last_ok, tried = r.get("last_ok_at"), r.get("last_attempt_at") or ""
            ok = bool(last_ok) and not (r.get("last_error") and tried > last_ok) if on and r else None
            out.append({"key": key, "name": s["name"], "enabled": on, "ok": ok, "last_ok_at": last_ok, "last_error": r.get("last_error"),
                        "permissions": s["permissions"], **{k: s.get(k) for k in ("terms_url", "date_checked", "note")}})
        r = st.get(labeller.KEY, {})
        return {"sources": out, "labeller": {"ok": bool(r.get("last_ok_at")) and not r.get("last_error"), "model": self.cfg["env"].get("STOCKER_MODEL"),
                                             "note": r.get("last_error"), "reader": "rules" if self.rules else "ai"},
                "range_model": {"ok": bool(self.range_model), "note": None if self.range_model else f"Not in use because {self.range_error}"}}

    # ---------- background work ----------

    def start(self) -> None:
        conn, now = self.connect(), self.now()
        last = conn.execute("SELECT MAX(last_alive_at) FROM app_sessions").fetchone()[0]
        self.gap_hours = round((now - db.from_iso(last)).total_seconds() / 3600, 1) if last else None
        with conn:
            self.session = conn.execute("INSERT INTO app_sessions(started_at,last_alive_at) VALUES(?,?)", (db.to_iso(now),) * 2).lastrowid
        refresh.relink_stories(conn, self.cfg["shares"]["shares"])
        if self.rules:
            refresh.read_by_rules(conn, self.cfg)
        self._remember(conn, now)
        self.started = now  # before the first pages, so that no forecast is saved until the models and the news are ready
        self.rebuild(conn)
        conn.close()
        # Every source has its own worker, and so has the making of forecasts, so nothing waits for anything slower than itself.
        jobs = [(self._price_step, 3, self.wakes["prices"], "prices"), (self._build_step, 1, self.fresh, "forecasts"),
                (self._range_step, 300, self.stop, "ranges"), (self._accounts_step, 600, self.stop, "accounts"), (self._alive_step, 30, self.stop, "alive")]
        jobs += [(partial(self._news_step, k), 15 if k == "alpaca" else 10, self.wakes[k], k) for k in self.sources]
        if not self.rules:
            jobs.append((self._label_step, 1, self.stop, "labels"))
        jobs += self.claude.jobs()
        for step, seconds, wake, name in jobs:
            t = threading.Thread(target=self._loop, args=(step, seconds, wake), name=name, daemon=True)
            t.start()
            self.threads.append(t)
        self.fresh.set()  # the news read a moment ago is stamped to the next full second

    def close(self) -> None:
        self.stop.set()
        self.lab.stop.set()
        self.claude.close()
        for e in (self.fresh, *self.wakes.values()):
            e.set()
        for t in self.threads:
            t.join(3)
        if self.started and self.pages:  # closed within the first minutes: save what was on screen
            self.started = None
            conn = self.connect()
            try:
                self._save(conn, self.pages, self.now())
            finally:
                conn.close()

    def ask_now(self) -> bool:
        """The reader pressed "Get new data". Asks every source at once, but not more than once a minute."""
        now = self.now()
        if self.asked_at and now - self.asked_at < timedelta(minutes=1):
            return False
        self.asked_at = now
        self.force |= set(self.wakes)
        for e in self.wakes.values():
            e.set()
        return True

    def _cfg(self, kind: str) -> dict:
        """The settings for one update. The first after a start or a press of the button ignores the usual waiting times."""
        forced = kind in self.force
        self.force.discard(kind)
        return {**self.cfg, "force": True} if forced else self.cfg

    def _loop(self, step, seconds: float, wake: threading.Event) -> None:
        conn = self.connect()
        with httpx.Client() as client:
            while not self.stop.is_set():
                try:
                    step(conn, client)
                except Exception:
                    log.exception("A background update failed and will be tried again")
                wake.wait(seconds)
        conn.close()

    def _alive_step(self, conn, client) -> None:
        with conn:
            conn.execute("UPDATE app_sessions SET last_alive_at=? WHERE id=?", (db.to_iso(self.now()), self.session))

    def _price_step(self, conn, client) -> None:
        self.wakes["prices"].clear()
        refresh.refresh_prices(conn, client, self._cfg("prices"))
        self.find_ticks(conn)

    def find_ticks(self, conn) -> int:
        """Notice which prices have changed. The browser gets these within a quarter of a second."""
        n = 0
        for r in conn.execute("SELECT symbol, price, prev_close, price_time FROM quotes").fetchall():
            old = self.ticks.get(r["symbol"])
            if old and (old["price"], old["price_time"]) == (r["price"], r["price_time"]):
                continue
            n += 1
            self.ticks[r["symbol"]] = {"price": r["price"], "price_time": r["price_time"], "no": self.tick_no + n,
                                       "change_pct": 100 * (r["price"] / r["prev_close"] - 1) if r["prev_close"] else None}
        self.tick_no += n
        self.moved |= n > 0
        return n

    def ticks_since(self, no: int) -> dict[str, dict]:
        return {k: {x: v[x] for x in ("price", "price_time", "change_pct")} for k, v in list(self.ticks.items()) if v["no"] > no}

    def _build_step(self, conn, client) -> None:
        """Make the forecasts again: about a second after news arrives, and at most every few seconds while only prices move. Only shares that are out of date are done.
        Without either, every half minute, because stories age and prices go stale."""
        waited = time.monotonic() - self.built_at
        if self.fresh.is_set():
            self.stop.wait(1)  # times are kept to the second, and stories often arrive together
        elif not self.waits and not (self.moved and waited >= max(5.0, 8 * self.build_took)) and waited < 30:
            return
        news = self.fresh.is_set()
        self.fresh.clear()
        self.moved, began = False, time.monotonic()
        self.rebuild(conn, full=False, news=news)
        self.built_at, self.build_took = time.monotonic(), time.monotonic() - began

    def _news_step(self, key: str, conn, client) -> None:
        self.wakes[key].clear()
        got = refresh.refresh_news(conn, client, self._cfg(key), only=key)
        read = refresh.read_by_rules(conn, self.cfg) if self.rules and (got.get("new") or not self.tried) else 0
        self.tried.add(key)
        first = "news" not in self.tried and set(self.sources) <= self.tried
        if first:
            self.tried.add("news")
        if first or read or got.get("new"):
            self.fresh.set()

    def _label_step(self, conn, client) -> None:
        got = refresh.label_pending(conn, self.cfg)
        if got.get("labelled") or got.get("rejected"):
            self.fresh.set()

    def _accounts_step(self, conn, client) -> None:
        got = accounts.refresh_accounts(refresh._ctx(conn, client, self.cfg))
        if got["fetched"]:
            self.fresh.set()

    def _shape(self, *a) -> dict:
        return methods.shape(*a, self.model["params"]["t_df"]["value"])

    def _range_step(self, conn, client) -> None:
        got = ranges.refresh_bars(refresh._ctx(conn, client, self.cfg))
        if self.range_model is None or got["fetched"]:
            try:
                self.range_model = ranges.RangeModel(conn, self.cfg["shares"])
                self.fresh.set()
                self.replays = ranges.replay(conn, self.cfg["shares"], self.model["params"]["daily_drift"]["value"], self._shape)
                self.fresh.set()
            except Exception as e:
                self.range_error = str(e) or type(e).__name__
                log.warning("Price-range model not trained: %s", e)
        self.tried.add("ranges")
