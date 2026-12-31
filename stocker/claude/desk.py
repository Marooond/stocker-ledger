"""Decides what the user's own Claude is asked, when, and what is done with the answers.

Two workers: one reads headlines, the other gives views on shares, so a new story never waits for a view. What Claude says becomes two
methods shown and scored beside the app's forecast. It never touches the forecast itself, the suggestions or the pretend orders.
The app never says which shares are held."""
from __future__ import annotations

import json
import logging
import math
import threading
from datetime import datetime, timedelta

from stocker import calendars, db, labeller, methods, shortlist
from stocker.claude import budget, prompts, runner
from stocker.portfolio import Refused

log = logging.getLogger(__name__)
KEY, PAUSE, PLAN = "claude", "claude_pause", "claude_plan"  # settings
MODELS = {"fast": {"name": "Claude Haiku 5.5", "id": "claude-haiku-5-5", "effort": "low", "line": "Quick, and uses little of your plan."},
          "strong": {"name": "Claude Sonnet 5.6", "id": "claude-sonnet-5-6", "effort": "medium", "line": "More careful, slower, and uses more of your plan."}}
DEFAULTS = {"on": True, "auto": True, "model": "fast", "per_5h": 40}
SAVED = 0.8  # once this much of a plan limit is used, only what the user asks for is sent, so their own chats keep the rest
NEWS = ("company_news", "sector_news", "geopolitics")
READ_BATCH, VIEW_BATCH, HEADLINES, WORLD = 20, 8, 6, 3
READ_SHARE, READ_BACKLOG, VIEW_BACKLOG = 0.6, 0.4, 0.8  # parts of the cap. Older work stops first, so new stories and questions still get an answer
READ_DAYS, VIEW_SESSIONS, SCORED_DAYS = 3, 5, 90
NEW, HOT, AGAIN, FILL, RECHECK, SETTLING, OPENING = (timedelta(minutes=m) for m in (10, 120, 15, 10, 10, 15, 20))
WORDS = {"off": "Claude is switched off.", "starting": "Checking that Claude is installed and signed in.", "limit": "Your Claude plan has reached its limit. The app waits until it resets.",
         "cap": "The app has used all the calls you allow in five hours.", "ready": "Claude is ready.",
         "missing": "Claude Code was not found on this computer. Install it, sign in once, and the app will find it.",
         "signed_out": runner.MESSAGES["signed_out"], "api_key": runner.MESSAGES["api_key"]}


# What a stored label says about direction. "Nothing here moves the share" is a reading too, unlike an answer that failed the checks.
READING = f"CASE WHEN c.status = 'ok' THEN c.direction WHEN c.reject_reason = '{labeller.NO_DRIVER}' THEN 0 END"


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


class Desk:
    def __init__(self, svc):
        self.svc = svc
        self.wakes = {k: threading.Event() for k in ("read", "view")}
        self.halt = threading.Event()  # set to stop the calls that are running now
        self.checking, self.on_duty, self.closed = threading.Lock(), False, False
        self.exe, self.ready, self.about, self.checked = None, "starting", {}, None  # what the last look at Claude Code found
        self.keyed = False                     # a call was about to use an API key, although the sign-in looked fine
        self.fails: dict[str, int] = {}        # each kind of question backs off on its own
        self.retry: dict[str, datetime] = {}
        self.error = ""
        self.state = "starting"                # as last worked out, for expected()
        self.busy: dict[str, dict] = {}
        self.asked: set[str] = set()
        self.read_now = False
        self.last_call: dict[str, datetime] = {}
        self.tried: dict[str, datetime] = {}   # share -> when Claude was last asked about it
        self.moves: dict[str, float] = {}      # share -> its news score at that moment
        self.refused: dict[str, str] = {}      # share -> why Claude's last answer was not used
        self.left: set[str] = set()            # stories Claude skipped once
        self.attempted: set[str] = set()       # shares asked about since the start, whatever came of it
        self.stuck: set[str] = set()           # stories and shares whose own small batch failed, so they go last
        self.record: tuple = (None, {})
        self.can: dict[tuple, bool] = {}
        self.labels: tuple = (None, {})
        self.saves = 0
        self.views: dict[str, dict] = {}       # share -> the view that counts now
        self.news: dict[str, tuple] = {}       # share -> (stories Claude has read, its news factors with Claude's labels)
        self.told, self.read, self.touched = None, set(), set()  # the stories with Claude's labels, which ones it read, and whom that touches
        self.told_from: tuple | None = None    # what those were made from
        self.awaited: set[str] = set()

    # ---------- settings and state ----------

    def settings(self, conn) -> dict:
        return DEFAULTS | (self._setting(conn, KEY) or {})

    @staticmethod
    def _setting(conn, key: str):
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    def change(self, conn, changes: dict) -> None:
        if changes.get("on") and not self.settings(conn)["on"]:
            self._unpause(conn)
        self.svc.save_settings(conn, {KEY: self.settings(conn) | changes})
        if changes.get("on") is False:
            self.halt.set()
        elif changes.get("on") and self.halt.is_set() and not self.closed:
            self.halt = threading.Event()  # a call still being stopped keeps the old one
        self._look_again()

    def _unpause(self, conn) -> None:
        """The user wants to try again, so the next call finds out if the limit is still there."""
        self.svc.save_settings(conn, {PAUSE: None, PLAN: None})
        self.retry.clear()

    def _note(self, conn, limit: dict | None) -> None:
        """Keep what Claude Code says is used of each of the plan's limits. It names one limit at a time, and often without a figure."""
        if not limit or not (kind := limit["kind"]):
            return
        old = self._setting(conn, PLAN) or {}
        new = {k: v for k, v in old.items() if k != kind}
        if limit["used"] is not None:
            until = limit["resets_at"] or self.svc.now() + (timedelta(days=7) if kind.startswith("seven_day") else budget.WINDOW)
            new[kind] = {"used": limit["used"], "until": db.to_iso(until, round_up=True)}
        if new != old:
            self.svc.save_settings(conn, {PLAN: new})

    def _plan(self, conn, now: datetime) -> tuple[float | None, str | None]:
        """The fullest of the plan's limits, as last reported and not reset since."""
        known = [(v["used"], k) for k, v in (self._setting(conn, PLAN) or {}).items() if db.from_iso(v["until"]) > now]
        return max(known, default=(None, None))

    @staticmethod
    def _terms(st: dict) -> dict:
        """The settings to work by now: the calls used, and nothing by itself while the rest of the plan is being saved."""
        return st["settings"] | {"calls": st["use"]["calls"], "auto": st["settings"]["auto"] and not st["use"]["saving"]}

    def _look_again(self) -> None:
        self.keyed = False
        if self.ready != "ready":
            self.checked = None
        for e in self.wakes.values():
            e.set()

    def _barred(self) -> bool:
        return self.svc.cfg["env"].get("STOCKER_CLAUDE", "").lower() == "off"

    def check(self) -> None:
        """Is Claude Code there and signed in? Looked at when the app starts, and every 10 minutes until it is."""
        with self.checking:
            now, halt = self.svc.now(), self.halt
            if self.ready == "ready" or self.keyed or self.checked and now - self.checked < RECHECK:
                return
            try:
                self.exe = runner.find(self.svc.cfg["env"])
                if not self.exe:
                    raise runner.NotReady("missing")
                self.about, self.ready = runner.sign_in(self.exe, halt), "ready"
            except runner.NotReady as e:
                self.ready = e.state
            except Exception as e:
                if halt.is_set():
                    self.ready, self.checked = "starting", None
                    return
                self.ready, self.error = "error", str(e)
            self.checked = now

    def status(self, conn, now: datetime | None = None) -> dict:
        now, s = now or self.svc.now(), self.settings(conn)
        use = budget.usage(conn, now, s["per_5h"])
        pause = self._setting(conn, PAUSE)
        until, words = None, None
        if not s["on"] or self._barred():
            state = "off"
        elif self.ready != "ready":
            state = self.ready
        elif pause and db.from_iso(pause["until"]) > now:
            state, until = "limit", pause["until"]
            words = "Your plan's limit is used up and going on would cost extra, so the app stopped." if pause["paid"] else None
        elif waits := [t for t in list(self.retry.values()) if t > now]:
            state, until = "error", db.to_iso(min(waits))
        elif use["calls"] >= s["per_5h"]:
            state, until = "cap", use["frees_at"]
        else:
            state = "ready"
        if state == "error":
            words = f"{self.error or 'Claude did not answer.'} The app will try again."
        self.state = state
        used, kind = self._plan(conn, now)
        use |= {"plan_used": 1.0 if state == "limit" else used, "plan_kind": kind, "saving": used is not None and used >= SAVED}
        return {"state": state, "words": words or WORDS[state], "resets_at": until, "settings": s, "use": use}

    # ---------- the two methods ----------

    def look(self, conn, stories: list[dict], now: datetime) -> None:
        """Before the app decides which pages to make again: which views count, and the stories as Claude reads them."""
        try:
            self.views = self._views(conn, now)
            self._reread(conn, stories, now)
        except Exception:  # nothing about Claude may hold up the app's own forecast
            self.views, self.told, self.told_from = {}, None, None
            log.exception("Claude's views and readings could not be used this time")

    def mark(self, ticker: str, category: str) -> tuple:
        """Changes whenever Claude has something new for this share, or its view has run out."""
        return (self.views.get(ticker) or {}).get("id"), self.told.mark(ticker, category) if self._touches(ticker, category) else None

    def _touches(self, ticker: str, category: str) -> bool:
        return self.told is not None and not self.touched.isdisjoint((("ticker", ticker), ("category", category), ("world",)))

    def take(self, conn, found: dict, now: datetime) -> None:
        """For the shares whose pages are being made: the news factors again with Claude's readings in place of the app's, where that could matter."""
        try:
            for t, x in found.items():
                self.news.pop(t, None)
                if self._touches(t, x["share"]["category"]):
                    self.news[t] = self.read, self.svc.news_by_horizon(conn, t, x, self.told, now)
            self.awaited = self._awaited(conn, now)
        except Exception:
            self.news, self.awaited = {}, set()
            log.exception("Claude's reading of the news could not be used this time")

    def _awaited(self, conn, now: datetime) -> set[str]:
        """Just after a start, the shares whose first view is about to be asked for."""
        if not (self.on_duty and self.svc.started and now - self.svc.started <= SETTLING):
            return set()
        st = self.status(conn, now)
        return {x["ticker"] for x in self._due(conn, self._terms(st), now)} - self.attempted if st["state"] in ("starting", "ready") else set()

    def add(self, f: dict, ticker: str) -> None:
        """The two methods beside the others, where Claude has something to go on."""
        def swap(key, score):
            return methods.variant(f, key, None, 0.0, None, score, self.svc.model["params"]["t_df"]["value"])
        h = f["horizon"]
        if v := self.views.get(ticker):
            f["by_method"]["claude"] = swap("claude", prompts.VIEW[v["views"][h]]) | {"view_id": v["id"]}
        if ticker in self.news:
            read, got = self.news[ticker]
            rows = {r["key"]: r for r in f["factors"] if r["key"] in NEWS}
            if read & {i for k, r in rows.items() for i in (*r["story_ids"], *got[h][k].story_ids)}:
                f["by_method"]["claude_news"] = swap("claude_news", f["S"] + math.fsum(r["weight"] * ((got[h][k].z or 0) - (r["z"] or 0)) for k, r in rows.items()))

    @staticmethod
    def used(conn, forecast_id: int, f: dict) -> None:
        if v := f["by_method"].get("claude"):
            conn.execute("INSERT INTO claude_used VALUES(?,?)", (forecast_id, v["view_id"]))

    def expected(self, ticker: str, now: datetime) -> bool:
        """Should an official forecast wait a little for Claude's view of this share? Only asked in the first minutes after a start.
        Never close to the next opening, because a forecast that is not saved by then is lost."""
        if ticker not in self.awaited or self.state not in ("starting", "ready"):
            return False
        market = self.svc.shares[ticker]["market"]
        return now < calendars.session_open_utc(market, calendars.add_sessions(market, calendars.last_finished_session(market, now), 1)) - OPENING

    def _views(self, conn, now: datetime) -> dict[str, dict]:
        """The newest view of each share, if it was made during or after the last finished session."""
        since = {m: calendars.session_open_utc(m, calendars.last_finished_session(m, now)) for m in {s["market"] for s in self.svc.shares.values()}}
        out = {}
        for r in conn.execute("SELECT * FROM claude_views WHERE made_at >= ? AND made_at <= ? ORDER BY id", (db.to_iso(min(since.values())), db.to_iso(now))):
            share = self.svc.shares.get(r["ticker"])
            if share and db.from_iso(r["made_at"]) >= since[share["market"]]:
                out[r["ticker"]] = self._row(r)
        return out

    @staticmethod
    def _row(r) -> dict:
        return dict(r) | {k: json.loads(r[k]) for k in ("views", "story_ids")}

    def _labels(self, conn, now: datetime) -> dict[str, dict]:
        """What Claude has read, kept until it reads more, because the pages are made every few seconds."""
        key = (self.saves, *conn.execute("SELECT COUNT(*), MAX(labelled_at) FROM claude_labels").fetchone())
        if self.labels[0] != key:
            self.labels = key, {r["cluster_id"]: dict(r) for r in conn.execute("SELECT * FROM claude_labels WHERE labelled_at >= ?", (db.to_iso(now - timedelta(days=SCORED_DAYS)),))}
        return self.labels[1]

    def _reread(self, conn, stories: list[dict], now: datetime) -> None:
        """The stories with Claude's label in place of the app's wherever Claude has read one. Made again only when either changes."""
        at = db.to_iso(now)
        # A failed answer replaces nothing.
        labels = {k: r for k, r in self._labels(conn, now).items() if r["labelled_at"] <= at and (r["status"] == "ok" or r["reject_reason"] == labeller.NO_DRIVER)}
        if self.told_from and self.told_from[0] is stories and self.told_from[1:] == (self.labels[0], len(labels)):
            return
        told, read, touched = [], set(), set()
        for s in stories:
            if got := labels.get(s["id"]):
                new = got if got["status"] == "ok" else None
                read.add(s["id"])
                for lab in (s["_label"], new):
                    if lab:
                        named = json.loads(lab["tickers"] or "[]")
                        touched.update(("ticker", t) for t in named)
                        touched.add(("category", lab["category"]))
                        if not named and lab["event_type"] in labeller.WORLD_EVENTS:
                            touched.add(("world",))
                s = s | {"_label": new, "direction": new and new["direction"], "scored": bool(new)}
            told.append(s)
        self.told, self.read, self.touched = type(stories)(told) if touched else None, read, touched
        self.told_from = stories, self.labels[0], len(labels)

    # ---------- what to ask about ----------

    def _fresh(self, conn, cluster: str):
        """The copy of a story that may be sent to Claude now, checked from scratch, or None."""
        rows = conn.execute("SELECT * FROM stories WHERE cluster_id=? ORDER BY credibility DESC, seen_at, id", (cluster,))
        return next((r for r in rows if r["kind"] != "filing" and labeller._may_send(r) and not labeller.addresses_ai(labeller.story_text(r))), None)

    def _sendable(self, conn, s: dict) -> bool:
        key = s["id"], s["copies"]
        may = self.can.get(key)  # the other threads can empty this at any moment
        if may is None:
            may = self.can[key] = self._fresh(conn, s["id"]) is not None
        return may

    def _stories(self, conn, since: datetime) -> list[dict]:
        built, out = self.svc.built, []
        for s in built[1] if built else ():
            if s["_when"] < since:
                break
            if s["kind"] != "filing" and self._sendable(conn, s):
                out.append(s)
        return out

    def to_read(self, conn, now: datetime) -> list[dict]:
        """Headlines Claude has not read, most useful first: about a share and scored by the app, then one of the two, then the rest."""
        found = {s["id"]: s for s in self._stories(conn, now - timedelta(days=READ_DAYS))}
        done = {k for k, r in self._labels(conn, now).items() if r["labeller_version"] == prompts.VERSION}
        groups = (shortlist.Group(s["id"], s["_when"], s["credibility"], frozenset(s["tickers"]), frozenset(s["categories"])) for s in found.values())
        return sorted((found[i] for i in shortlist.queue(groups, now) if i not in done), key=lambda s: (s["id"] in self.stuck, -(bool(s["tickers"]) + s["scored"])))

    def shares(self, conn, now: datetime) -> list[dict]:
        """Shares with news Claude may see, the most urgent first."""
        if not self.svc.built:
            return []
        found, shares = self.svc.built[0], self.svc.shares
        since = {m: calendars.session_open_utc(m, calendars.add_sessions(m, calendars.last_finished_session(m, now), 1 - VIEW_SESSIONS)) for m in {x["share"]["market"] for x in found.values()}}
        news: dict[str, list] = {}
        for s in self._stories(conn, min(since.values())) if since else ():
            for t in s["tickers"]:
                if t in found and s["_when"] >= since[shares[t]["market"]]:
                    news.setdefault(t, []).append(s)
        out = []
        for t, mine in news.items():
            view, tried = self.views.get(t), self.tried.get(t)
            made = db.from_iso(view["made_at"]) if view else None
            # A headline that came while Claude was answering is still new. A view that failed the checks would fail again, so it counts as a look.
            looked = tried if tried and (view or t in self.refused) else made
            new = [s for s in mine if not looked or db.from_iso(s["seen_at"]) > looked]
            last = max((x for x in (made, tried) if x), default=None)
            big = max((s["_when"].timestamp() for s in new if s["scored"] and t in s["affects"]), default=0)
            score = math.fsum(self.svc.model["weights"][k]["1w"] * (found[t]["z"]["1w"][k].z or 0) for k in NEWS)
            out.append({"ticker": t, "news": mine, "asked": t in self.asked, "big": big, "score": score, "due": t in self.asked or bool(new) and (not last or now - last >= AGAIN),
                        "rank": (t in self.stuck, t not in self.asked, -big, -abs(score - self.moves.get(t, 0)), view is not None, t)})
        return sorted(out, key=lambda x: x["rank"])

    def _brief(self, conn, x: dict, now: datetime) -> dict:
        t = x["ticker"]
        z = {k: getattr(v, "z", v) for k, v in self.svc.built[0][t]["z"]["1w"].items() if k in prompts.SCORES}
        best = sorted(x["news"], key=lambda s: (not s["scored"], -s["_when"].timestamp()))[:HEADLINES]
        return {"ticker": t, "name": self.svc.shares[t]["name"], "sector": self.svc.cfg["shares"]["categories"][self.svc.shares[t]["category"]],
                "scores": {k: None if z.get(k) is None else round(z[k], 1) for k in prompts.SCORES}, "news": self._lines(conn, best, now)}

    def _lines(self, conn, stories: list[dict], now: datetime) -> list[dict]:
        return [{"id": s["id"], "title": r["title"], "hours": max(0.0, (now - s["_when"]).total_seconds() / 3600)} for s in stories if (r := self._fresh(conn, s["id"]))]

    def _world(self, conn, now: datetime) -> list[dict]:
        found = [s for s in self._stories(conn, now - timedelta(days=READ_DAYS)) if "world" in s["categories"] and not s["tickers"]]
        return self._lines(conn, sorted(found, key=lambda s: (not s["scored"], -s["credibility"], -s["_when"].timestamp()))[:WORLD], now)

    # ---------- the two workers ----------

    def jobs(self) -> list[tuple]:
        """For Service.start. Until this is called nothing here ever starts Claude."""
        self.on_duty = not self._barred()
        if self.on_duty:
            runner.tidy()
            conn = self.svc.connect()
            budget.close_lost(conn)
            conn.close()
        return [(self.read_step, 3, self.wakes["read"], "claude reads"), (self.view_step, 3, self.wakes["view"], "claude views")] if self.on_duty else []

    def close(self) -> None:
        self.closed = True
        self.halt.set()
        for e in self.wakes.values():
            e.set()

    def _open(self, conn, kind: str, now: datetime) -> dict | None:
        """The settings if Claude can be asked this kind of question now, or None."""
        if self.closed or self._barred() or not self.settings(conn)["on"]:
            self.status(conn, now)
            return None
        self.check()
        st = self.status(conn, now)
        return self._terms(st) if self.ready == "ready" and st["state"] in ("ready", "error") and self.retry.get(kind, now) <= now else None

    def _waited(self, kind: str, now: datetime) -> bool:
        """A small batch waits a while for more to join it."""
        return kind not in self.last_call or now - self.last_call[kind] >= FILL

    def _call(self, conn, s: dict, kind: str, ids: list[str], system: str, data: str, use, share: float = 1.0) -> bool:
        """One question to Claude. `use` checks and saves the answer. False when nothing came of it, and then the same work comes up again,
        after a wait that grows each time, whatever went wrong."""
        now, halt = self.svc.now(), self.halt
        call = budget.begin(conn, now, kind, MODELS[s["model"]]["id"], len(ids), s["per_5h"], share)
        if call is None:
            return False
        self.last_call[kind], self.busy[kind] = now, {"kind": kind, "items": len(ids)}
        reply, status, error = None, "failed", None
        try:
            reply = runner.ask(self.exe, MODELS[s["model"]]["id"], system, data, timeout=90, stop=halt, effort=MODELS[s["model"]]["effort"])
            self._note(conn, reply.limit)
            try:
                use(reply.text)
            except prompts.Unreadable as e:
                raise runner.ClaudeError("Claude's answer could not be read.") from e
            status, self.fails[kind] = "ok", 0
            self.stuck.difference_update(ids)
            return True
        except runner.LimitReached as e:
            now, status, error = self.svc.now(), "limit", str(e)
            until = max(e.resets_at, now + timedelta(minutes=1)) if e.resets_at else now + timedelta(minutes=30)
            self.retry[kind] = until  # kept here first, in case it cannot be stored
            self.svc.save_settings(conn, {PAUSE: {"until": db.to_iso(until, round_up=True), "paid": e.paid}})
            self._note(conn, e.limit and e.limit | {"used": 1.0, "resets_at": until})
        except runner.NotReady as e:
            self.ready, self.keyed, self.checked, error = e.state, e.state == "api_key", self.svc.now(), str(e)
        except Exception as e:
            error = (str(e) or type(e).__name__).encode("ascii", "replace").decode()
            if not halt.is_set():
                n = self.fails[kind] = self.fails.get(kind, 0) + 1
                self.error = error if isinstance(e, runner.ClaudeError) else "Claude's answer could not be used."
                self.last_call.pop(kind, None)  # the next try has waited long enough
                if len(ids) <= 2:
                    self.stuck.update(ids)
                self.retry[kind] = self.svc.now() + timedelta(minutes=min(30, 2 ** min(n - 1, 5)))
                log.warning("Claude: %s", error)
        finally:
            self.busy.pop(kind, None)
            if kind == "view":
                self.attempted.update(ids)
            budget.finish(conn, call, reply, status, error)
        return False

    def read_step(self, conn, client=None) -> None:
        self.wakes["read"].clear()
        now = self.svc.now()
        s = self._open(conn, "read", now)
        if not s or not (s["auto"] or self.read_now):
            return
        queue = self.to_read(conn, now)
        if not queue:
            self.read_now = False
            return
        new = [x for x in queue if x["tickers"] and now - x["_when"] <= HOT and now - db.from_iso(x["seen_at"]) <= NEW]
        if not (new or self.read_now or len(queue) >= READ_BATCH or self._waited("read", now)):
            return
        first = {x["id"] for x in new}
        batch = [*new, *(x for x in queue if x["id"] not in first)][:max(1, READ_BATCH >> min(self.fails.get("read", 0), 5))]
        items = [{"id": x["id"], "title": r["title"], "tickers": self._tickers(conn, r["id"])} for x in batch if (r := self._fresh(conn, x["id"]))]
        if len(items) < len(batch):
            self.can.clear()  # the permissions have changed
        if not items:
            return
        c = self.svc.cfg["shares"]["categories"]
        model = MODELS[s["model"]]["id"]
        if self._call(conn, s, "read", [i["id"] for i in items], prompts.READ_SYSTEM, prompts.read_data(items, {t: x["name"] for t, x in self.svc.shares.items()}, c),
                      lambda text: self._save_labels(conn, prompts.parse_read(text, items, set(self.svc.shares), c), model), READ_SHARE if new or self.read_now else READ_BACKLOG):
            self.read_now = False
            self.svc.fresh.set()

    def _tickers(self, conn, story: str) -> list[str]:
        return [r[0] for r in conn.execute("SELECT ticker FROM story_tickers WHERE story_id=? ORDER BY ticker", (story,)) if r[0] in self.svc.shares]

    def _save_labels(self, conn, got: dict, model: str) -> None:
        at = db.to_iso(self.svc.now(), round_up=True)
        with conn:
            for cid, d in got.items():
                why, d = (str(d), {}) if isinstance(d, labeller.Rejected) else (labeller.NO_DRIVER if d["driver"] == "none" else None, d)
                if why == prompts.LEFT_OUT and cid not in self.left:
                    self.left.add(cid)  # asked once more, then given up
                    continue
                conn.execute("INSERT OR REPLACE INTO claude_labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    cid, d.get("event_type"), None if d.get("category") == "none" else d.get("category"), json.dumps(d.get("tickers", [])),
                    *(d.get(k) for k in ("direction", "relevance", "novelty", "materiality")), None if d.get("driver") == "none" else d.get("driver"),
                    d.get("reason"), d.get("evidence_quote"), prompts.VERSION, at, "rejected" if why else "ok", why, model))
        self.saves += 1

    def _due(self, conn, s: dict, now: datetime) -> list[dict]:
        """The shares to ask about now, most urgent first. Empty while a small batch waits for more. `s` is the settings with the calls used."""
        due = [x for x in self.shares(conn, now) if x["due"] and (s["auto"] or x["asked"])]
        urgent = [x for x in due if x["asked"] or now.timestamp() - x["big"] <= HOT.total_seconds()]
        settling = self.svc.started and now - self.svc.started <= SETTLING  # official forecasts may be waiting
        if s["calls"] >= VIEW_BACKLOG * s["per_5h"]:
            return urgent[:VIEW_BATCH * max(0, s["per_5h"] - s["calls"])]
        return due if urgent or settling or len(due) >= VIEW_BATCH or self._waited("view", now) else []

    def view_step(self, conn, client=None) -> None:
        self.wakes["view"].clear()
        now = self.svc.now()
        s = self._open(conn, "view", now)
        if not s or not (s["auto"] or self.asked):
            return
        due = self._due(conn, s, now)
        if not due:
            return
        world = self._world(conn, now)
        pairs = [(x, b) for x in due[:max(1, VIEW_BATCH >> min(self.fails.get("view", 0), 3))] if (b := self._brief(conn, x, now))["news"]]
        if not pairs:
            self.can.clear()
            return
        briefs, model = [b for _, b in pairs], MODELS[s["model"]]["id"]

        def use(text):
            got, at = prompts.parse_views(text, briefs, world), db.to_iso(self.svc.now(), round_up=True)
            with conn:
                conn.executemany("INSERT INTO claude_views(ticker,made_at,model,prompt,views,why,against,story_ids) VALUES(?,?,?,?,?,?,?,?)",
                                 [(t, at, model, prompts.VERSION, json.dumps(v["views"]), v["why"], v["against"], json.dumps(v["story_ids"]))
                                  for t, v in got.items() if not isinstance(v, labeller.Rejected)])
            for x, b in pairs:
                t, v = b["ticker"], got[b["ticker"]]
                self.tried[t], self.moves[t] = now, x["score"]
                self.asked.discard(t)
                self.refused.pop(t, None)
                if isinstance(v, labeller.Rejected):
                    self.refused[t] = str(v)
        if self._call(conn, s, "view", [b["ticker"] for b in briefs], prompts.VIEW_SYSTEM, prompts.view_data(briefs, world), use):
            self.svc.fresh.set()

    # ---------- the screens ----------

    def ask(self, conn, ticker: str | None = None) -> int:
        """The reader pressed Ask Claude. Skips the 15 minutes between two views of a share, never the cap. Returns how many shares were asked about."""
        now = self.svc.now()
        if (st := self.status(conn, now))["state"] == "limit":
            self._unpause(conn)
            st = self.status(conn, now)
        if st["state"] != "ready":
            self._look_again()
            raise Refused(st["words"])
        found = [x["ticker"] for x in sorted(self.shares(conn, now), key=lambda x: not x["due"])]
        if ticker:
            if ticker not in found:
                raise Refused(self._no_news(ticker))
            found = [ticker]
        elif not found and not self.to_read(conn, now):
            raise Refused("There is no recent news that Claude may see.")
        else:
            self.read_now = True
        self.asked |= (picked := set(found[:VIEW_BATCH]))
        self._look_again()
        return len(picked)

    def _no_news(self, ticker: str) -> str:
        return f"No headline about {self.svc.shares[ticker]['name']} in the last {VIEW_SESSIONS} trading days may be sent to Claude, so there is nothing to ask about."

    def _view(self, r: dict) -> dict:
        page, t = self.svc.pages.get(r["ticker"]) or {}, r["ticker"]
        made = {f["horizon"]: v["p_up"] for f in page.get("forecasts") or [] if (v := f["by_method"].get("claude")) and v["view_id"] == r["id"]}
        return {"ticker": t, "name": self.svc.shares[t]["name"], **{k: r[k] for k in ("made_at", "model", "why", "against")},
                "views": {h: {"word": w, "words": prompts.VIEW_WORDS[w], "p_up": made.get(h)} for h, w in r["views"].items()}}

    def _reads(self, conn, limit: int, ticker: str | None = None) -> list[dict]:
        """What Claude said about each headline beside what the app's own reader said."""
        size, out = {v: k for k, v in labeller.SIZE.items()}, []
        only = "WHERE c.cluster_id IN (SELECT s.cluster_id FROM stories s JOIN story_tickers x ON x.story_id = s.id WHERE x.ticker = ?)" if ticker else ""
        for r in conn.execute(f"SELECT c.*, {READING} reading, l.status rule_status, l.direction rule_direction, l.reason rule_reason FROM claude_labels c LEFT JOIN labels l ON l.cluster_id = c.cluster_id "
                              f"{only} ORDER BY c.labelled_at DESC, c.rowid DESC LIMIT ?", (*([ticker] if ticker else []), limit)).fetchall():
            s = conn.execute("SELECT * FROM stories WHERE cluster_id=? ORDER BY credibility DESC, seen_at, id", (r["cluster_id"],)).fetchone()
            if not s:
                continue
            tickers = conn.execute("SELECT DISTINCT x.ticker FROM story_tickers x JOIN stories s ON s.id = x.story_id WHERE s.cluster_id=? ORDER BY 1", (r["cluster_id"],))
            said, rules = r["reading"], r["rule_status"] == "ok"
            out.append({"id": r["cluster_id"], "title": s["title"], "url": s["url"], "source": self.svc._source_name(s["source"]), "tickers": [x[0] for x in tickers], "at": r["labelled_at"],
                        "claude": None if said is None else {"direction": said, "size": size.get(r["materiality"], "none") if said else "none", "reason": r["reason"]},
                        "reject_reason": r["reject_reason"] if said is None else None,
                        "rules": {"direction": r["rule_direction"], "reason": r["rule_reason"]} if rules else None,
                        "same": _sign(said) == _sign(r["rule_direction"]) if rules and said is not None else None})
        return out

    def page(self, conn) -> dict:
        now = self.svc.now()
        st = self.status(conn, now)
        both, same = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(SIGN({READING}) = SIGN(l.direction)), 0) FROM claude_labels c JOIN labels l ON l.cluster_id = c.cluster_id "
                                  f"WHERE l.status = 'ok' AND {READING} IS NOT NULL").fetchone()
        views = conn.execute("SELECT * FROM claude_views WHERE id IN (SELECT MAX(id) FROM claude_views GROUP BY ticker) ORDER BY id DESC").fetchall()
        return {"status": {k: st[k] for k in ("state", "words", "resets_at")} | {"plan": self.about.get("plan"), "version": self.about.get("version"), "busy": next(iter(list(self.busy.values())), None)},
                "settings": st["settings"], "models": [{"key": k, **{x: m[x] for x in ("name", "id", "line")}} for k, m in MODELS.items()], "use": st["use"],
                "queue": {"stories": len(self.to_read(conn, now)), "shares": sum(x["due"] for x in self.shares(conn, now))},
                "reads": self._reads(conn, 30), "agreement": {"both": both, "same": same},
                "views": [self._view(self._row(r)) for r in views if r["ticker"] in self.svc.shares][:60], "record": self._record(conn)}

    def _record(self, conn) -> dict:
        """Worked out again only when a forecast has been saved or scored, because an open page asks every few seconds."""
        key = tuple(conn.execute("SELECT (SELECT COUNT(*) FROM results), (SELECT MAX(rowid) FROM method_forecasts)").fetchone())
        if self.record[0] != key:
            self.record = key, methods.against_app(conn)
        return self.record[1]

    def share(self, conn, ticker: str) -> dict:
        now = self.svc.now()
        st, view, why = self.status(conn, now), self._views(conn, now).get(ticker), None
        x = next((x for x in self.shares(conn, now) if x["ticker"] == ticker), None)
        if not view:
            why = (WORDS["starting"] if not self.svc.built else self._no_news(ticker) if not x else
                   f"Claude answered, but the answer failed the app's checks: {self.refused[ticker]}." if ticker in self.refused else
                   "Claude has not been asked about this share yet." if st["state"] == "ready" else st["words"])
        return {"state": st["state"], "words": st["words"], "view": self._view(view) if view else None, "why_none": why, "stories": self._reads(conn, 20, ticker),
                "can_ask": st["state"] in ("ready", "limit") and x is not None and ticker not in self.asked}
