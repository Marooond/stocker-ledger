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
KEY, PAUSE = "claude", "claude_pause"  # settings
MODELS = {"fast": {"name": "Claude Haiku 5.5", "id": "claude-haiku-5-5", "line": "Quick, and uses little of your plan."},
          "strong": {"name": "Claude Sonnet 5.6", "id": "claude-sonnet-5-6", "line": "More careful, slower, and uses more of your plan."}}
DEFAULTS = {"on": True, "auto": True, "model": "fast", "per_5h": 40}
NEWS = ("company_news", "sector_news", "geopolitics")
READ_BATCH, VIEW_BATCH, HEADLINES, WORLD = 20, 8, 6, 3
READ_SHARE, READ_BACKLOG, VIEW_BACKLOG = 0.6, 0.4, 0.8  # parts of the cap. Older work stops first, so new stories and questions still get an answer
READ_DAYS, VIEW_SESSIONS, SCORED_DAYS = 3, 5, 90
NEW, HOT, AGAIN, FILL, RECHECK, SETTLING = (timedelta(minutes=m) for m in (10, 120, 15, 10, 10, 15))
WORDS = {"off": "Claude is switched off.", "starting": "Checking that Claude is installed and signed in.", "limit": "Your Claude plan has reached its limit. The app waits until it resets.",
         "cap": "The app has used all the calls you allow in five hours.", "ready": "Claude is ready.",
         "missing": "Claude Code was not found on this computer. Install it, sign in once, and the app will find it.",
         "signed_out": runner.MESSAGES["signed_out"], "api_key": runner.MESSAGES["api_key"]}


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


class Desk:
    def __init__(self, svc):
        self.svc = svc
        self.wakes = {k: threading.Event() for k in ("read", "view")}
        self.halt = threading.Event()  # set to stop the calls that are running now
        self.checking, self.on_duty, self.closed = threading.Lock(), False, False
        self.exe, self.ready, self.about, self.checked = None, "starting", {}, None  # what the last look at Claude Code found
        self.fails: dict[str, int] = {}        # each kind of question backs off on its own
        self.retry: dict[str, datetime] = {}
        self.error = ""
        self.state, self.auto = "starting", True  # as last worked out, for expected()
        self.busy: dict[str, dict] = {}
        self.limit: dict = {}
        self.asked: set[str] = set()
        self.read_now = False
        self.last_call: dict[str, datetime] = {}
        self.tried: dict[str, datetime] = {}   # share -> when Claude was last asked about it
        self.moves: dict[str, float] = {}      # share -> its news score at that moment
        self.refused: dict[str, str] = {}      # share -> why Claude's last answer was not used
        self.left: set[str] = set()            # stories Claude skipped once
        self.can: dict[tuple, bool] = {}
        self.labels: tuple = (None, {})
        self.saves = 0
        self.views: dict[str, dict] = {}       # share -> the view that counts now
        self.news: dict[str, tuple] = {}       # share -> (stories Claude has read, its news factors with Claude's labels)
        self.awaited: set[str] = set()

    # ---------- settings and state ----------

    def settings(self, conn) -> dict:
        return DEFAULTS | (self._setting(conn, KEY) or {})

    @staticmethod
    def _setting(conn, key: str):
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    def change(self, conn, changes: dict) -> None:
        self.svc.save_settings(conn, {KEY: self.settings(conn) | changes})
        if changes.get("on") is False:
            self.halt.set()
        elif changes.get("on") and self.halt.is_set() and not self.closed:
            self.halt = threading.Event()  # a call still being stopped keeps the old one
        self._look_again()

    def _look_again(self) -> None:
        if self.ready != "ready":
            self.checked = None
        for e in self.wakes.values():
            e.set()

    def _barred(self) -> bool:
        return self.svc.cfg["env"].get("STOCKER_CLAUDE", "").lower() == "off"

    def check(self) -> None:
        """Is Claude Code there and signed in? Looked at when the app starts, and every 10 minutes until it is."""
        with self.checking:
            now = self.svc.now()
            if self.ready == "ready" or self.checked and now - self.checked < RECHECK:
                return
            try:
                self.exe = runner.find(self.svc.cfg["env"])
                if not self.exe:
                    raise runner.NotReady("missing")
                self.about, self.ready = runner.sign_in(self.exe), "ready"
            except runner.NotReady as e:
                self.ready = e.state
            except Exception as e:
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
        self.state, self.auto = state, s["auto"]
        use |= {"plan_used": self.limit.get("used"), "plan_kind": self.limit.get("kind")}
        return {"state": state, "words": words or WORDS[state], "resets_at": until, "settings": s, "use": use}

    # ---------- the two methods ----------

    def take(self, conn, found: dict, stories: list[dict], now: datetime) -> None:
        """Before the pages are made: which views count, and each share's news scores with Claude's labels."""
        try:
            self.views, self.news = self._views(conn, now), self._reread(conn, found, stories, now)
        except Exception:  # nothing about Claude may hold up the app's own forecast
            self.views, self.news = {}, {}
            log.exception("Claude's two methods could not be made this time")
        waits = self.on_duty and self.svc.started and now - self.svc.started <= SETTLING and self.state in ("starting", "ready") and self.auto
        self.awaited = {x["ticker"] for x in self.shares(conn, now) if x["due"]} if waits else set()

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

    def expected(self, ticker: str) -> bool:
        """Should an official forecast wait a little for Claude's view of this share? Only asked in the first minutes after a start."""
        return self.on_duty and self.state in ("starting", "ready") and ticker in self.awaited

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

    def _reread(self, conn, found: dict, stories: list[dict], now: datetime) -> dict[str, tuple]:
        """The news factors again with Claude's labels in place of the app's, for the shares where that could matter."""
        labels = self._labels(conn, now)
        if not labels:
            return {}
        at, read, told = db.to_iso(now), set(), []
        where: dict[tuple, list[int]] = {}  # ("ticker", x), ("category", x) or ("world",) -> places in `told`
        touched = set()

        def keys(lab) -> list[tuple]:
            if not lab:
                return []
            named = json.loads(lab["tickers"] or "[]")
            return [("ticker", t) for t in named] + [("category", lab["category"])] + ([("world",)] if lab["event_type"] in labeller.WORLD_EVENTS and not named else [])

        for s in stories:
            if s["_when"] < now - timedelta(days=SCORED_DAYS):
                break
            old, got = s["_label"], labels.get(s["id"])
            new = old
            if got and got["labelled_at"] <= at:
                new = got if got["status"] == "ok" else None
                read.add(s["id"])
                touched.update(keys(old), keys(new))
            for k in (places := keys(new)):
                where.setdefault(k, []).append(len(told))
            if places:
                told.append(s if new is old else s | {"_label": new})
        out = {}
        for t, x in found.items():
            mine = (("ticker", t), ("category", x["share"]["category"]), ("world",))
            if touched.intersection(mine):
                out[t] = read, self.svc.news_by_horizon(conn, t, x, [told[n] for n in sorted({n for k in mine for n in where.get(k, ())})], now)
        return out

    # ---------- what to ask about ----------

    def _fresh(self, conn, cluster: str):
        """The copy of a story that may be sent to Claude now, checked from scratch, or None."""
        rows = conn.execute("SELECT * FROM stories WHERE cluster_id=? ORDER BY credibility DESC, seen_at, id", (cluster,))
        return next((r for r in rows if r["kind"] != "filing" and labeller._may_send(r) and not labeller.addresses_ai(labeller.story_text(r))), None)

    def _sendable(self, conn, s: dict) -> bool:
        key = s["id"], s["copies"]
        if key not in self.can:
            self.can[key] = self._fresh(conn, s["id"]) is not None
        return self.can[key]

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
        return sorted((found[i] for i in shortlist.queue(groups, now) if i not in done), key=lambda s: -(bool(s["tickers"]) + s["scored"]))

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
            looked = tried if view and tried else made  # a headline that came while Claude was answering is still new
            new = [s for s in mine if not looked or db.from_iso(s["seen_at"]) > looked]
            last = max((x for x in (made, tried) if x), default=None)
            big = max((s["_when"].timestamp() for s in new if s["scored"] and t in s["affects"]), default=0)
            score = math.fsum(self.svc.model["weights"][k]["1w"] * (found[t]["z"]["1w"][k].z or 0) for k in NEWS)
            out.append({"ticker": t, "news": mine, "asked": t in self.asked, "big": big, "score": score, "due": t in self.asked or bool(new) and (not last or now - last >= AGAIN),
                        "rank": (t not in self.asked, -big, -abs(score - self.moves.get(t, 0)), view is not None, t)})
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
        return st["settings"] | {"calls": st["use"]["calls"]} if self.ready == "ready" and st["state"] in ("ready", "error") and self.retry.get(kind, now) <= now else None

    def _waited(self, kind: str, now: datetime) -> bool:
        """A small batch waits a while for more to join it."""
        return kind not in self.last_call or now - self.last_call[kind] >= FILL

    def _call(self, conn, s: dict, kind: str, items: int, system: str, data: str, parse, share: float = 1.0) -> dict | None:
        """One question to Claude. None when there was no answer to use, and then the same work comes up again."""
        now, halt = self.svc.now(), self.halt
        call = budget.begin(conn, now, kind, MODELS[s["model"]]["id"], items, s["per_5h"], share)
        if call is None:
            return None
        self.last_call[kind], self.busy[kind] = now, {"kind": kind, "items": items}
        reply, status, error = None, "failed", None
        try:
            reply = runner.ask(self.exe, MODELS[s["model"]]["id"], system, data, timeout=90, stop=halt)
            self.limit = reply.limit or self.limit
            got = parse(reply.text)
            if items > 2 and all(isinstance(x, labeller.Rejected) and str(x) == "Not valid JSON" for x in got.values()):
                raise runner.ClaudeError("Claude's answer could not be read.")
            status, self.fails[kind] = "ok", 0
            return got
        except runner.LimitReached as e:
            now, status, error = self.svc.now(), "limit", str(e)
            until = max(e.resets_at, now + timedelta(minutes=1)) if e.resets_at else now + timedelta(minutes=30)
            self.svc.save_settings(conn, {PAUSE: {"until": db.to_iso(until, round_up=True), "paid": e.paid}})
        except runner.NotReady as e:
            self.ready, self.checked, error = e.state, self.svc.now(), str(e)
        except Exception as e:
            error = str(e) or type(e).__name__
            if not halt.is_set():
                n = self.fails[kind] = self.fails.get(kind, 0) + 1
                self.error = error if isinstance(e, runner.ClaudeError) else "Claude's answer could not be used."
                self.last_call.pop(kind)  # the next try has waited long enough
                self.retry[kind] = self.svc.now() + timedelta(minutes=min(30, 2 ** min(n - 1, 5)))
                log.warning("Claude: %s", error)
        finally:
            self.busy.pop(kind, None)
            budget.finish(conn, call, reply, status, error)
        return None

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
        got = self._call(conn, s, "read", len(items), prompts.READ_SYSTEM, prompts.read_data(items, {t: x["name"] for t, x in self.svc.shares.items()}, c),
                         lambda text: prompts.parse_read(text, items, set(self.svc.shares), c), READ_SHARE if new or self.read_now else READ_BACKLOG)
        if got is None:
            return
        self.read_now = False
        self._save_labels(conn, got, MODELS[s["model"]]["id"])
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

    def view_step(self, conn, client=None) -> None:
        self.wakes["view"].clear()
        now = self.svc.now()
        s = self._open(conn, "view", now)
        if not s or not (s["auto"] or self.asked):
            return
        due = [x for x in self.shares(conn, now) if x["due"] and (s["auto"] or x["asked"])]
        urgent = bool(due) and (due[0]["asked"] or now.timestamp() - due[0]["big"] <= HOT.total_seconds())
        settling = self.svc.started and now - self.svc.started <= SETTLING  # official forecasts may be waiting
        if not due or not urgent and (s["calls"] >= VIEW_BACKLOG * s["per_5h"] or len(due) < VIEW_BATCH and not settling and not self._waited("view", now)):
            return
        world = self._world(conn, now)
        pairs = [(x, b) for x in due[:max(1, VIEW_BATCH >> min(self.fails.get("view", 0), 3))] if (b := self._brief(conn, x, now))["news"]]
        if not pairs:
            self.can.clear()
            return
        briefs = [b for _, b in pairs]
        got = self._call(conn, s, "view", len(briefs), prompts.VIEW_SYSTEM, prompts.view_data(briefs, world), lambda text: prompts.parse_views(text, briefs, world))
        if got is None:
            return
        at, model = db.to_iso(self.svc.now(), round_up=True), MODELS[s["model"]]["id"]
        with conn:
            for x, b in pairs:
                t, v = b["ticker"], got[b["ticker"]]
                self.tried[t], self.moves[t] = now, x["score"]
                self.asked.discard(t)
                if isinstance(v, labeller.Rejected):
                    self.refused[t] = str(v)
                    continue
                self.refused.pop(t, None)
                conn.execute("INSERT INTO claude_views(ticker,made_at,model,prompt,views,why,against,story_ids) VALUES(?,?,?,?,?,?,?,?)",
                             (t, at, model, prompts.VERSION, json.dumps(v["views"]), v["why"], v["against"], json.dumps(v["story_ids"])))
        self.svc.fresh.set()

    # ---------- the screens ----------

    def ask(self, conn, ticker: str | None = None) -> int:
        """The reader pressed Ask Claude. Skips the 15 minutes between two views of a share, never the cap. Returns how many shares were asked about."""
        now = self.svc.now()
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
        for r in conn.execute("SELECT c.*, l.status rule_status, l.direction rule_direction, l.reason rule_reason FROM claude_labels c LEFT JOIN labels l ON l.cluster_id = c.cluster_id "
                              f"{only} ORDER BY c.labelled_at DESC, c.rowid DESC LIMIT ?", (*([ticker] if ticker else []), limit)).fetchall():
            s = conn.execute("SELECT * FROM stories WHERE cluster_id=? ORDER BY credibility DESC, seen_at, id", (r["cluster_id"],)).fetchone()
            if not s:
                continue
            tickers = conn.execute("SELECT DISTINCT x.ticker FROM story_tickers x JOIN stories s ON s.id = x.story_id WHERE s.cluster_id=? ORDER BY 1", (r["cluster_id"],))
            ok, rules = r["status"] == "ok", r["rule_status"] == "ok"
            out.append({"id": r["cluster_id"], "title": s["title"], "url": s["url"], "source": self.svc._source_name(s["source"]), "tickers": [x[0] for x in tickers], "at": r["labelled_at"],
                        "claude": {"direction": r["direction"], "size": size.get(r["materiality"], "none"), "reason": r["reason"]} if ok else None, "reject_reason": r["reject_reason"],
                        "rules": {"direction": r["rule_direction"], "reason": r["rule_reason"]} if rules else None,
                        "same": _sign(r["direction"]) == _sign(r["rule_direction"]) if ok and rules else None})
        return out

    def page(self, conn) -> dict:
        now = self.svc.now()
        st = self.status(conn, now)
        both, same = conn.execute("SELECT COUNT(*), COALESCE(SUM(SIGN(c.direction) = SIGN(l.direction)), 0) FROM claude_labels c JOIN labels l ON l.cluster_id = c.cluster_id "
                                  "WHERE c.status = 'ok' AND l.status = 'ok'").fetchone()
        views = conn.execute("SELECT * FROM claude_views WHERE id IN (SELECT MAX(id) FROM claude_views GROUP BY ticker) ORDER BY id DESC").fetchall()
        return {"status": {k: st[k] for k in ("state", "words", "resets_at")} | {"plan": self.about.get("plan"), "version": self.about.get("version"), "busy": next(iter(list(self.busy.values())), None)},
                "settings": st["settings"], "models": [{"key": k, **m} for k, m in MODELS.items()], "use": st["use"],
                "queue": {"stories": len(self.to_read(conn, now)), "shares": sum(x["due"] for x in self.shares(conn, now))},
                "reads": self._reads(conn, 30), "agreement": {"both": both, "same": same},
                "views": [self._view(self._row(r)) for r in views if r["ticker"] in self.svc.shares][:60], "record": methods.against_app(conn)}

    def share(self, conn, ticker: str) -> dict:
        now = self.svc.now()
        st, view, why = self.status(conn, now), self._views(conn, now).get(ticker), None
        x = next((x for x in self.shares(conn, now) if x["ticker"] == ticker), None)
        if not view:
            why = (WORDS["starting"] if not self.svc.built else self._no_news(ticker) if not x else
                   f"Claude answered, but the answer failed the app's checks: {self.refused[ticker]}." if ticker in self.refused else
                   "Claude has not been asked about this share yet." if st["state"] == "ready" else st["words"])
        return {"state": st["state"], "words": st["words"], "view": self._view(view) if view else None, "why_none": why, "stories": self._reads(conn, 20, ticker),
                "can_ask": st["state"] == "ready" and x is not None and ticker not in self.asked}
