"""Fetches prices and news and stores them. Nothing here raises: problems are recorded in source_status."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import httpx

from stocker import calendars, db, labeller, permissions
from stocker.adapters import alpaca, edgar, feeds, gdelt, gdelt_search, official, x
from stocker.adapters import text as names
from stocker.adapters.base import Ctx, SourceBusy, SourceError, SourceOff, Story, check_on, forget, note_status
from stocker.adapters.text import credibility, headline_tokens, same_event

ROOT = Path(__file__).resolve().parent.parent
ENV_KEYS = ("SEC_CONTACT", "STOCKER_MODEL", "STOCKER_NEWS_READER", "ALPACA_KEY_ID", "ALPACA_SECRET_KEY", "GUARDIAN_API_KEY", "STOCKER_CLAUDE")
NEWS = {"edgar": edgar.fetch_stories, "gdelt": gdelt.fetch_stories, "gdelt_search": gdelt_search.fetch_stories,
        "alpaca": alpaca.fetch_stories, "x": x.fetch_stories, **{k: (lambda ctx, k=k: feeds.fetch_stories(ctx, k)) for k in feeds.KEYS}}
CLUSTER_WINDOW = timedelta(hours=48)
KEEP_NEWS_DAYS = 45
_STORING = threading.Lock()
HISTORY_DAYS = 730


def read_env(path: Path) -> dict[str, str]:
    out = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, eq, value = line.strip().removeprefix("export ").partition("=")
            if eq and not key.startswith("#"):
                out[key.strip()] = value.strip().strip("\"'")
    out.update({k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)})
    return {k: v for k, v in out.items() if v}


def load_config(root: Path = ROOT) -> dict:
    """The cfg every function here takes: shares.json, sources.json and .env. `force: True` ignores the polling intervals."""
    return {"shares": json.loads((root / "config" / "shares.json").read_text(encoding="utf-8")),
            "sources": permissions.load_sources(), "env": read_env(root / ".env")}


def _ctx(conn, client, cfg) -> Ctx:
    cfg = dict(cfg or load_config())
    cfg.setdefault("sources", permissions.load_sources())
    cfg.setdefault("env", {})
    ctx = Ctx(conn, client, cfg)
    for name in ("now", "clock", "sleep"):  # tests pass their own clock
        if name in cfg:
            setattr(ctx, name, cfg[name])
    return ctx


def _failed(conn, e: Exception) -> dict:
    try:
        conn.rollback()
    except Exception:
        pass
    return {"ok": False, "errors": [f"Unexpected problem: {type(e).__name__}: {str(e)[:200]}"]}


# ---------- prices ----------

@dataclass(frozen=True)
class Bar:
    date: str
    close: float               # adjusted for splits
    adj_close: float | None    # adjusted for splits and dividends
    volume: float | None = None


def _funds(ctx: Ctx) -> set[str]:
    """Our ids for the commodities, which are followed through funds."""
    return {x["id"] for x in ctx.cfg["shares"].get("macro", {}).values() if x.get("alpaca")}


def _from_alpaca(ctx: Ctx) -> dict[str, str]:
    """Alpaca symbol -> our id, for the shares, the market tracker and the commodity funds."""
    c = ctx.cfg["shares"]
    return {x["alpaca"]: x["id"] for x in (*c["shares"], *c.get("benchmarks", {}).values(), *c.get("macro", {}).values()) if x.get("alpaca")}


def _history_due(ctx: Ctx, symbol: str, now: datetime) -> bool:
    row = ctx.conn.execute("SELECT MAX(fetched_at) f, MAX(date) d, MAX(source) s FROM prices_daily WHERE symbol=?", (symbol,)).fetchone()
    if not row["f"] or row["s"] != alpaca.KEY:
        return True
    fetched, last = db.from_iso(row["f"]), calendars.last_finished_session("US", now, alpaca.SETTLE)
    close = calendars.session_close_utc("US", last)
    if fetched < close + alpaca.SETTLE:
        return True
    # The feed was slow with the last close: keep looking for a while, then accept that it is missing.
    return row["d"] < last.isoformat() and fetched < close + timedelta(hours=3) and now - fetched >= timedelta(minutes=30)


def _check_scale(ctx: Ctx, symbol: str, price: float, has_split: bool) -> None:
    """Refuse a price more than five times out: a fault in the feed, or a split the stored history does not have yet."""
    row = ctx.conn.execute("SELECT close FROM prices_daily WHERE symbol=? ORDER BY date DESC LIMIT 1", (symbol,)).fetchone()
    if row and not has_split and not 0.2 < price / row["close"] < 5:
        raise SourceError(f"Price {price:g} does not fit the last close of {row['close']:g}; not stored")


def _save_history(ctx: Ctx, symbol: str, bars: list[Bar], unit: str, source: str, splits: list[tuple[str, str]], rescaled: bool) -> None:
    """`rescaled`: this series is on a different scale from the one stored, as when a fund took over from a commodity's own price."""
    if not bars:
        raise SourceError("No finished daily prices in the reply")
    if not rescaled:
        _check_scale(ctx, symbol, bars[-1].close, bool(splits))
    old = ctx.conn.execute("SELECT COUNT(*) FROM prices_daily WHERE symbol=?", (symbol,)).fetchone()[0]
    if len(bars) < old * 0.8:
        raise SourceError(f"Only {len(bars)} daily prices came back where {old} are stored; kept the old ones")
    now = db.to_iso(ctx.now())
    with ctx.conn:  # all rows change together, because every split or dividend restates the adjusted history
        for table in ("prices_daily", "splits"):
            ctx.conn.execute(f"DELETE FROM {table} WHERE symbol=?", (symbol,))
        ctx.conn.executemany("INSERT INTO prices_daily VALUES(?,?,?,?,?,'USD',?,?,?)",
                             [(symbol, b.date, b.close, b.adj_close, b.volume, unit, source, now) for b in bars])
        ctx.conn.executemany("INSERT INTO splits VALUES(?,?,?)", [(symbol, d, ratio) for d, ratio in splits])


def _save_quote(ctx: Ctx, symbol: str, price: float, prev: float | None, unit: str, price_time: datetime, source: str, label: str) -> None:
    now = db.to_iso(ctx.now())
    with ctx.conn:
        ctx.conn.execute(
            "INSERT INTO quotes VALUES(?,?,?,'USD',?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET price=excluded.price, prev_close=excluded.prev_close, "
            "currency=excluded.currency, unit=excluded.unit, price_time=excluded.price_time, source=excluded.source, delay_label=excluded.delay_label "
            "WHERE excluded.price_time >= quotes.price_time",  # a late reply never replaces a newer price
            (symbol, price, prev, unit, db.to_iso(price_time), now, source, label))
        ctx.conn.execute("UPDATE quotes SET fetched_at=? WHERE symbol=?", (now, symbol))


def _waited(ctx: Ctx, key: str, least: timedelta) -> bool:
    """Has it been long enough since this was last tried? Notes the time if so, so a failing request is not repeated every few seconds."""
    row = ctx.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row and not ctx.cfg.get("force") and timedelta(0) <= ctx.now() - db.from_iso(json.loads(row[0])) < least:
        return False
    with ctx.conn:
        ctx.conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(db.to_iso(ctx.now()))))
    return True


def _refresh_history(ctx: Ctx, out: dict) -> None:
    """Two years of daily closes for everything traded in the US, in a handful of requests, once after each close."""
    now, funds = ctx.now(), _funds(ctx)
    due = {sym: ours for sym, ours in _from_alpaca(ctx).items() if _history_due(ctx, ours, now)}
    if not due or not _waited(ctx, "alpaca_history", timedelta(minutes=5)):
        return
    start = (now - timedelta(days=HISTORY_DAYS)).date()
    split, full, raw = (alpaca.get_bars(ctx, list(due), start, a) for a in ("split", "all", "raw"))
    for sym, symbol in due.items():
        rows = split[sym]
        bars = [Bar(d, rows[d][3], full[sym][d][3] if d in full[sym] else None, rows[d][4]) for d in sorted(rows)]
        old = ctx.conn.execute("SELECT source FROM prices_daily WHERE symbol=? LIMIT 1", (symbol,)).fetchone()
        changed = symbol in funds and bool(old) and old["source"] != alpaca.KEY
        try:
            _save_history(ctx, symbol, bars, "dollars", alpaca.KEY, alpaca.splits_in(raw[sym], rows), changed)
        except SourceError as e:
            out["errors"].append(f"{symbol}: {e}")
            continue
        if changed:
            ctx.conn.execute("DELETE FROM quotes WHERE symbol=?", (symbol,))
        close = calendars.session_close_utc("US", datetime.fromisoformat(bars[-1].date).date())
        _save_quote(ctx, symbol, bars[-1].close, bars[-2].close if len(bars) > 1 else None, "dollars", close, alpaca.KEY, "End of day")
        out["history"] += 1


def _refresh_alpaca(ctx: Ctx, out: dict) -> None:
    check_on(ctx, alpaca.KEY)
    _may_keep(alpaca.KEY)
    before = len(out["errors"])
    _refresh_history(ctx, out)
    is_open = calendars.is_open("US", ctx.now())
    for q in alpaca.get_quotes(ctx) if is_open else ():
        try:
            _check_scale(ctx, q.symbol, q.price, False)
        except SourceError as e:
            out["errors"].append(f"{q.symbol}: {e}")
            continue
        want = calendars.previous_session("US", q.price_time.astimezone(calendars.ZONES["US"]).date()).isoformat()
        row = ctx.conn.execute("SELECT close FROM prices_daily WHERE symbol=? AND date=?", (q.symbol, want)).fetchone()
        prev = row["close"] if row else q.prev_close  # the close from every exchange, before the one from IEX alone
        _save_quote(ctx, q.symbol, q.price, prev, "dollars", q.price_time, alpaca.KEY, "Live (IEX only)")
        out["quotes"] += 1
    problems = "; ".join(out["errors"][before:])[:300] or None
    if is_open or out["history"] or problems:
        note_status(ctx, alpaca.KEY, ok=bool(out["quotes"] or out["history"]) or not problems, error=problems)


def _refresh_official(ctx: Ctx, key: str, out: dict) -> None:
    c = ctx.cfg["shares"]
    items = [x for x in (*c.get("macro", {}).values(), *c.get("currencies", {}).values()) if x.get("official") == key]
    check_on(ctx, key)
    _may_keep(key)
    if not items or not _waited(ctx, f"{key}_tried", timedelta(seconds=ctx.source(key).get("expected_interval_s", 10800))):
        return
    unit, hour = ("index", 20) if key == official.TREASURY else ("dollars", 14)
    for symbol, rows in official.history(ctx, key, items).items():
        days = sorted(rows)
        _save_history(ctx, symbol, [Bar(d, rows[d], rows[d]) for d in days], unit, key, [], False)
        ctx.conn.execute("DELETE FROM quotes WHERE symbol=? AND source<>?", (symbol, key))
        when = datetime.fromisoformat(days[-1]).replace(hour=hour, tzinfo=UTC)
        _save_quote(ctx, symbol, rows[days[-1]], rows[days[-2]] if len(days) > 1 else None, unit, min(when, ctx.now()), key, "End of day")
        out["history"] += 1
    note_status(ctx, key, ok=True)


def _may_keep(key: str) -> None:
    if not (permissions.allowed(key, "store") and permissions.allowed(key, "display")):
        raise SourceOff("Permissions in config/sources.json do not allow storing and showing this source")


def refresh_prices(conn, client: httpx.Client, cfg: dict | None = None) -> dict:
    """Share prices from Alpaca, interest rates from the US Treasury and exchange rates from the European Central Bank: whatever is due."""
    out = {"ok": True, "history": 0, "quotes": 0, "errors": []}
    try:
        ctx = _ctx(conn, client, cfg)
        for key, fn in ((alpaca.KEY, _refresh_alpaca), (official.TREASURY, partial(_refresh_official, key=official.TREASURY)), (official.ECB, partial(_refresh_official, key=official.ECB))):
            try:
                fn(ctx, out=out)
            except SourceOff as e:
                conn.rollback()
                note_status(ctx, key, error=str(e), enabled=str(e).startswith("Daily limit"))
                out["ok"] &= key != alpaca.KEY
            except Exception as e:
                conn.rollback()
                text = str(e) if isinstance(e, SourceError) else f"Unexpected problem: {type(e).__name__}"
                note_status(ctx, key, ok=False, error=text)
                out["errors"].append(f"{key}: {text}")
                out["ok"] &= key != alpaca.KEY
        return out
    except Exception as e:
        return _failed(conn, e)


# ---------- news ----------

def _news_due(ctx: Ctx, key: str) -> bool:
    if ctx.cfg.get("force"):
        return True
    row = ctx.conn.execute("SELECT last_ok_at, last_attempt_at, expected_interval_s FROM source_status WHERE source=?", (key,)).fetchone()
    if key == alpaca.KEY:  # its status row is shared with prices, and the worker that asks for its news sets the pace
        return True
    if not row or not row["last_attempt_at"]:
        return True
    waited = (ctx.now() - db.from_iso(row["last_attempt_at"])).total_seconds()
    if key == gdelt.KEY and row["last_ok_at"] == row["last_attempt_at"] and (n := len(gdelt.due_files(ctx))) and (n > 2 or waited >= 55):
        return True  # still catching up, and the last pass worked
    interval = float(ctx.source(key).get("expected_interval_s") or 900)
    if not row["last_ok_at"] or row["last_ok_at"] < row["last_attempt_at"]:
        interval = min(interval, 120)
    return waited >= interval * 0.9


def story_id(source: str, source_story_id: str) -> str:
    return hashlib.sha256(f"{source}|{source_story_id}".encode()).hexdigest()[:20]


class _Clusters:
    """Finds the group a new story belongs to. Each group is represented by its first story, so groups cannot drift."""

    def __init__(self, conn, since: str):
        self.items = []
        rows = conn.execute("SELECT s.id, s.title, s.url, COALESCE(s.published_at, s.seen_at) t, "
                            "(SELECT group_concat(ticker) FROM story_tickers x WHERE x.story_id = s.id) k FROM stories s "
                            "WHERE s.id = s.cluster_id AND s.kind <> 'filing' AND COALESCE(s.published_at, s.seen_at) >= ?", (since,))
        for r in rows:
            self.add(r["id"], r["title"], r["url"], db.from_iso(r["t"]), set((r["k"] or "").split(",")) - {""})

    def add(self, cid, title, url, when, tickers):
        self.items.append((cid, headline_tokens(title), url, when, tickers))

    def find(self, title, url, when, tickers) -> str | None:
        tokens = headline_tokens(title)
        for cid, other, other_url, other_when, other_tickers in self.items:
            if abs(when - other_when) > CLUSTER_WINDOW:
                continue
            if url and url == other_url:
                return cid
            if tickers and other_tickers and not tickers & other_tickers:
                continue
            if same_event(tokens, other):
                return cid
        return None


def store_stories(ctx: Ctx, stories: list[Story]) -> int:
    """Save new stories. A story already stored keeps its first seen_at. One source at a time, so copies of a story still find each other."""
    if not stories and not ctx.notes:
        return 0
    with _STORING:
        return _store(ctx, stories)


def _store(ctx: Ctx, stories: list[Story]) -> int:
    """Everything is worked out first, so that the database is locked only for the moment it takes to write."""
    conn, now = ctx.conn, ctx.now()
    seen = db.to_iso(now, round_up=True)
    oldest = now - timedelta(days=KEEP_NEWS_DAYS)
    table, share_category = ctx.cfg["sources"].get("credibility", {}), {s["id"]: s["category"] for s in ctx.shares}
    stories = [s for s in stories if permissions.allowed(s.source, "store") and permissions.allowed(s.source, "display")
               and not (s.published_at and (s.published_at > now + timedelta(minutes=10) or (s.kind != "filing" and s.published_at < oldest)))]  # still to come, or too old
    ids = {id(s): story_id(s.source, s.source_story_id) for s in stories}
    known = {r[0] for r in conn.execute("SELECT id FROM stories WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(list(ids.values())),))}
    fresh = [s.published_at or now for s in stories if s.kind != "filing" and ids[id(s)] not in known]
    clusters = _Clusters(conn, db.to_iso(min(fresh) - CLUSTER_WINDOW)) if fresh else None
    rows, tones, tickers, categories = [], [], [], []
    for s in sorted(stories, key=lambda s: (s.published_at or now, s.source_story_id)):
        sid, domain = ids[id(s)], permissions.host_of(s.url)
        if sid not in known:
            known.add(sid)
            send = not s.no_ai and permissions.allowed(s.source, "send_to_ai", domain) and not permissions.blocked_text(f"{s.title}\n{s.summary or ''}")
            when = s.published_at or now
            cluster = None if s.kind == "filing" else clusters.find(s.title, s.url, when, s.tickers)
            rows.append((sid, s.source, s.source_story_id, s.url, domain, s.title, s.summary, db.to_iso(s.published_at) if s.published_at else None,
                         seen, max(credibility(domain, table), s.min_credibility), int(send), cluster or sid, s.kind))
            if cluster is None and s.kind != "filing":
                clusters.add(sid, s.title, s.url, when, s.tickers)
            if s.tone is not None:
                tones.append((sid, s.tone))
        tickers += [(sid, t) for t in sorted(s.tickers)]
        categories += [(sid, c) for c in sorted(s.categories | {share_category[t] for t in s.tickers if t in share_category})]
    with conn:
        conn.executemany("INSERT INTO stories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.executemany("INSERT INTO story_tone VALUES(?,?)", tones)
        conn.executemany("INSERT OR IGNORE INTO story_tickers VALUES(?,?)", tickers)
        conn.executemany("INSERT OR IGNORE INTO story_categories VALUES(?,?)", categories)
        for sql, args in ctx.notes:
            conn.executemany(sql, args)
    ctx.notes.clear()
    return len(rows)


def relink_stories(conn, shares: list[dict]) -> int:
    """After an update adds shares or changes how names are matched, apply the new rules to the news already stored.

    The AI reads a story again if the shares it names have changed. With new shares, the last day of news files is read again."""
    rules = hashlib.sha1((json.dumps(shares, sort_keys=True) + Path(names.__file__).read_text(encoding="utf-8")).encode()).hexdigest()
    row = conn.execute("SELECT value FROM settings WHERE key='name_matching'").fetchone()
    before = json.loads(row[0]) if row else {"rules": None, "shares": []}
    if before["rules"] == rules:
        return 0
    category, changed = {s["id"]: s["category"] for s in shares}, 0
    old: dict[str, set] = {}
    for sid, t in conn.execute("SELECT story_id, ticker FROM story_tickers"):
        old.setdefault(sid, set()).add(t)
    by_title = ("gdelt", "gdelt_search", *feeds.KEYS)
    with conn:
        for sid, title, cluster in conn.execute(f"SELECT id, title, cluster_id FROM stories WHERE kind='news' AND source IN ({','.join('?' * len(by_title))})", by_title).fetchall():
            now = names.match_tickers(title, shares)
            if now == old.get(sid, set()):
                continue
            conn.execute("DELETE FROM story_tickers WHERE story_id=?", (sid,))
            topics = {r[0] for r in conn.execute("SELECT category FROM story_categories WHERE story_id=?", (sid,))} - {category.get(t) for t in old.get(sid, ())}
            conn.execute("DELETE FROM story_categories WHERE story_id=?", (sid,))
            conn.executemany("INSERT INTO story_tickers VALUES(?,?)", [(sid, t) for t in sorted(now)])
            conn.executemany("INSERT INTO story_categories VALUES(?,?)", [(sid, c) for c in sorted(topics | names.match_categories(title) | {category[t] for t in now})])
            conn.execute("DELETE FROM labels WHERE cluster_id=?", (cluster,))
            changed += 1
        if set(category) - set(before["shares"]):
            conn.execute("DELETE FROM gdelt_files")
        conn.execute("INSERT OR REPLACE INTO settings VALUES('name_matching',?)", (json.dumps({"rules": rules, "shares": sorted(category)}),))
    return changed


def news_sources(cfg: dict) -> list[str]:
    return [k for k, s in cfg["sources"].get("sources", {}).items() if s.get("kind") != "figures"]


def refresh_news(conn, client: httpx.Client, cfg: dict | None = None, only: str | None = None) -> dict:
    """Ask every news source that is on and due, or just one. One failing source never stops the others."""
    out = {"ok": True, "new": 0, "sources": {}, "errors": []}
    try:
        ctx = _ctx(conn, client, cfg)
        for key in [only] if only else news_sources(ctx.cfg):
            fn = NEWS.get(key)
            try:
                check_on(ctx, key)
                if fn is None:
                    raise SourceOff("No reader exists for this source")
                if not (permissions.allowed(key, "store") and permissions.allowed(key, "display")):
                    raise SourceOff("Permissions in config/sources.json do not allow storing and showing this source")
                if not _news_due(ctx, key):
                    out["sources"][key] = "not due"
                    continue
                stories, errors = fn(ctx)
                new = store_stories(ctx, stories)
                note_status(ctx, key, ok=True, error="; ".join(errors)[:300] or None)
                out["new"] += new
                out["sources"][key] = f"{new} new"
                out["errors"] += [f"{key}: {e}" for e in errors]
            except SourceOff as e:
                ctx.notes.clear()
                limit = str(e).startswith("Daily limit")
                note_status(ctx, key, error=str(e), enabled=limit)
                out["sources"][key] = "limit reached" if limit else "off"
            except Exception as e:
                conn.rollback()
                ctx.notes.clear()
                forget(key)
                text = str(e) if isinstance(e, SourceError) else f"Unexpected problem: {type(e).__name__}"
                note_status(ctx, key, ok=False, error=text)
                out["sources"][key] = "failed"
                out["errors"].append(f"{key}: {text}")
                out["ok"] = False
        return out
    except Exception as e:
        return _failed(conn, e)


def read_by_rules(conn, cfg: dict | None = None) -> int:
    """Score every story the written rules have not read yet. It takes a fraction of a millisecond each, so it runs as soon as stories arrive."""
    ctx = _ctx(conn, None, cfg)
    n = labeller.run_rules(conn, ctx.cfg, now=ctx.now)
    note_status(ctx, labeller.KEY, ok=True)
    return n


def label_pending(conn, cfg: dict | None = None) -> dict:
    """Label waiting stories with the local model. If it is not there, stories stay unlabelled and the status says why."""
    try:
        ctx = _ctx(conn, None, cfg)
        try:
            out = labeller.run(conn, ctx.cfg, now=ctx.now, limit=ctx.cfg.get("label_limit", 5))
            note_status(ctx, labeller.KEY, ok=True)
            return {"ok": True, **out}
        except labeller.LabellerDown as e:
            note_status(ctx, labeller.KEY, ok=False, error=str(e), enabled=bool(ctx.cfg["env"].get("STOCKER_MODEL")))
            return {"ok": False, "labelled": 0, "errors": [str(e)]}
    except Exception as e:
        return _failed(conn, e)
