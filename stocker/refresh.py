"""Fetches prices and news and stores them. Nothing here raises: problems are recorded in source_status."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from stocker import calendars, db, labeller, permissions
from stocker.adapters import alpaca, edgar, feeds, gdelt, gdelt_search, x, yahoo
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

def _instruments(ctx: Ctx) -> list[tuple[str, str, str | None]]:
    c = ctx.cfg["shares"]
    return ([(s["id"], s["yahoo"], s["market"]) for s in c["shares"]]
            + [(b["id"], b["yahoo"], m) for m, b in c.get("benchmarks", {}).items()]
            + [(m["id"], m["yahoo"], None) for m in (*c.get("macro", {}).values(), *c.get("currencies", {}).values())])


def _history_due(ctx: Ctx, symbol: str, market: str | None, now: datetime) -> bool:
    row = ctx.conn.execute("SELECT MAX(fetched_at) f, MAX(date) d FROM prices_daily WHERE symbol=?", (symbol,)).fetchone()
    if not row["f"]:
        return True
    fetched = db.from_iso(row["f"])
    if market is None:
        return now - fetched >= timedelta(hours=3)
    last = calendars.last_finished_session(market, now, yahoo.SETTLE)
    close = calendars.session_close_utc(market, last)
    if fetched < close + yahoo.SETTLE:
        return True
    # The feed was slow with the last close: keep looking for a while, then accept that it is missing.
    return row["d"] < last.isoformat() and fetched < close + timedelta(hours=3) and now - fetched >= timedelta(minutes=30)


def _quote_due(ctx: Ctx, symbol: str, market: str | None, now: datetime) -> bool:
    row = ctx.conn.execute("SELECT price_time, fetched_at, source FROM quotes WHERE symbol=?", (symbol,)).fetchone()
    if not row:
        return True
    fetched, price_time = db.from_iso(row["fetched_at"]), db.from_iso(row["price_time"])
    if market is None:
        return now.weekday() < 5 and now - fetched >= timedelta(minutes=15)
    if calendars.is_open(market, now):
        if now - fetched < timedelta(seconds=50):
            return False  # the price is delayed by minutes anyway
        return not (row["source"] == alpaca.KEY and now - price_time < timedelta(minutes=15))
    close = calendars.session_close_utc(market, calendars.last_finished_session(market, now))
    return fetched < close + yahoo.SETTLE or (price_time < close and fetched < close + timedelta(hours=3))


_POUNDS = {"pence": 0.01}


def _check_scale(ctx: Ctx, symbol: str, price: float, unit: str, has_split: bool) -> None:
    """Refuse a price about 100 times out, which is how a pence and pounds mix-up shows itself."""
    row = ctx.conn.execute("SELECT close, unit FROM prices_daily WHERE symbol=? ORDER BY date DESC LIMIT 1", (symbol,)).fetchone()
    if row and not has_split:
        ratio = (price * _POUNDS.get(unit, 1)) / (row["close"] * _POUNDS.get(row["unit"], 1))
        if not 0.2 < ratio < 5:
            raise SourceError(f"Price {price:g} {unit} does not fit the last close of {row['close']:g} {row['unit']}; not stored")


def _save_history(ctx: Ctx, symbol: str, c: yahoo.Chart, now: str) -> None:
    if not c.bars:
        raise SourceError("No finished daily prices in the reply")
    _check_scale(ctx, symbol, c.bars[-1].close, c.unit, bool(c.splits))
    old = ctx.conn.execute("SELECT COUNT(*) FROM prices_daily WHERE symbol=?", (symbol,)).fetchone()[0]
    if len(c.bars) < old * 0.8:
        raise SourceError(f"Only {len(c.bars)} daily prices came back where {old} are stored; kept the old ones")
    with ctx.conn:  # all rows change together, because every split or dividend restates the adjusted history
        ctx.conn.execute("DELETE FROM prices_daily WHERE symbol=?", (symbol,))
        ctx.conn.executemany("INSERT INTO prices_daily VALUES(?,?,?,?,?,?,?,?,?)",
                             [(symbol, b.date, b.close, b.adj_close, b.volume, c.currency, c.unit, yahoo.KEY, now) for b in c.bars])
        ctx.conn.execute("DELETE FROM splits WHERE symbol=?", (symbol,))
        ctx.conn.executemany("INSERT OR REPLACE INTO splits VALUES(?,?,?)", [(symbol, d, ratio) for d, ratio in c.splits])


def _save_quote(ctx: Ctx, symbol: str, price, prev, currency, unit, price_time: datetime, source: str, label: str, now: str) -> None:
    ctx.conn.execute(
        "INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET price=excluded.price, prev_close=excluded.prev_close, "
        "currency=excluded.currency, unit=excluded.unit, price_time=excluded.price_time, source=excluded.source, delay_label=excluded.delay_label "
        "WHERE excluded.price_time >= quotes.price_time",  # a late reply never replaces a newer price
        (symbol, price, prev, currency, unit, db.to_iso(price_time), now, source, label))
    ctx.conn.execute("UPDATE quotes SET fetched_at=? WHERE symbol=?", (now, symbol))
    ctx.conn.commit()


def _restated(ctx: Ctx, symbol: str, c: yahoo.Chart) -> bool:
    """Do recent closes disagree with the stored ones (a split, a correction or a change of unit)?"""
    for b in c.bars:
        row = ctx.conn.execute("SELECT close, unit FROM prices_daily WHERE symbol=? AND date=?", (symbol, b.date)).fetchone()
        if row and (row["unit"] != c.unit or abs(row["close"] / b.close - 1) > 0.005):
            return True
    return False


def _refresh_yahoo(ctx: Ctx, out: dict) -> None:
    """Current prices come 20 symbols to a request. The two-year history is one request each, once a day."""
    check_on(ctx, yahoo.KEY)
    if not (permissions.allowed(yahoo.KEY, "store") and permissions.allowed(yahoo.KEY, "display")):
        raise SourceOff("Permissions in config/sources.json do not allow storing and showing this source")
    force, now = ctx.cfg.get("force", False), ctx.now()
    history, quotes = [], []
    for x in _instruments(ctx):
        if _history_due(ctx, x[0], x[2], now):
            history.append(x)
        elif force or _quote_due(ctx, x[0], x[2], now):
            quotes.append(x)
    in_a_row = 0

    def failed(symbol: str, e: SourceError) -> None:
        nonlocal in_a_row
        out["errors"].append(f"{symbol}: {e}")
        in_a_row += 1
        if in_a_row >= 4 and not out["quotes"]:
            raise e

    def save(symbol: str, c: yahoo.Chart, full: bool) -> None:
        nonlocal in_a_row
        stamp = db.to_iso(ctx.now())
        if full:
            _save_history(ctx, symbol, c, stamp)
            out["history"] += 1
            if c.missing:
                out["missing"][symbol] = c.missing
        out["errors"] += [f"{symbol}: {w}" for w in c.warnings]
        if c.price is None:
            out["errors"].append(f"{symbol}: no current price in the reply")
        else:
            _check_scale(ctx, symbol, c.price, c.unit, bool(c.splits))
            _save_quote(ctx, symbol, c.price, c.prev_close, c.currency, c.unit, c.price_time, yahoo.KEY, c.delay_label, stamp)
            out["quotes"] += 1
        in_a_row = 0

    for i in range(0, len(quotes), yahoo.BATCH):
        part = quotes[i:i + yahoo.BATCH]
        got = yahoo.get_quotes(ctx, [(ysym, market) for _, ysym, market in part])
        for symbol, ysym, market in part:
            c = got[ysym]
            try:
                if isinstance(c, SourceError):
                    raise c
                if _restated(ctx, symbol, c):
                    history.append((symbol, ysym, market))
                else:
                    save(symbol, c, False)
            except SourceError as e:
                failed(symbol, e)
    for symbol, ysym, market in history:
        try:
            save(symbol, yahoo.get_chart(ctx, ysym, market, "2y"), True)
        except (SourceBusy, SourceOff):
            raise
        except SourceError as e:
            failed(symbol, e)
    if history or quotes:
        note_status(ctx, yahoo.KEY, ok=out["quotes"] > 0, error="; ".join(out["errors"])[:300] or None)
    else:
        note_status(ctx, yahoo.KEY)


def _refresh_alpaca(ctx: Ctx, out: dict) -> None:
    check_on(ctx, alpaca.KEY)
    if not calendars.is_open("US", ctx.now()):
        return
    for q in alpaca.get_quotes(ctx):
        try:
            _check_scale(ctx, q.symbol, q.price, "dollars", False)
        except SourceError as e:
            out["errors"].append(f"{q.symbol}: {e}")
            continue
        prev = q.prev_close
        if prev is None:
            want = calendars.previous_session("US", q.price_time.astimezone(calendars.ZONES["US"]).date()).isoformat()
            row = ctx.conn.execute("SELECT close FROM prices_daily WHERE symbol=? AND date=?", (q.symbol, want)).fetchone()
            prev = row["close"] if row else None
        _save_quote(ctx, q.symbol, q.price, prev, "USD", "dollars", q.price_time, alpaca.KEY, "Live (IEX only)", db.to_iso(ctx.now()))
        out["live_quotes"] += 1
    note_status(ctx, alpaca.KEY, ok=True)


def refresh_prices(conn, client: httpx.Client, cfg: dict | None = None) -> dict:
    """Two years of daily closes on the first run, then whatever is due. Returns a summary."""
    out = {"ok": True, "history": 0, "quotes": 0, "live_quotes": 0, "missing": {}, "errors": []}
    try:
        ctx = _ctx(conn, client, cfg)
        for key, fn in ((alpaca.KEY, _refresh_alpaca), (yahoo.KEY, _refresh_yahoo)):
            try:
                fn(ctx, out)
            except SourceOff as e:
                note_status(ctx, key, error=str(e), enabled=str(e).startswith("Daily limit"))
                out["ok"] &= key != yahoo.KEY
            except Exception as e:
                conn.rollback()
                text = str(e) if isinstance(e, SourceError) else f"Unexpected problem: {type(e).__name__}"
                note_status(ctx, key, ok=False, error=text)
                out["errors"].append(f"{key}: {text}")
                out["ok"] &= key != yahoo.KEY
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
    if not stories:
        return 0
    with _STORING:
        return _store(ctx, stories)


def _store(ctx: Ctx, stories: list[Story]) -> int:
    conn, new = ctx.conn, 0
    now = ctx.now()
    seen = db.to_iso(now, round_up=True)
    oldest = now - timedelta(days=KEEP_NEWS_DAYS)
    clusters = _Clusters(conn, db.to_iso(oldest - CLUSTER_WINDOW))
    table, share_category = ctx.cfg["sources"].get("credibility", {}), {s["id"]: s["category"] for s in ctx.shares}
    with conn:
        for s in sorted(stories, key=lambda s: (s.published_at or now, s.source_story_id)):
            if not (permissions.allowed(s.source, "store") and permissions.allowed(s.source, "display")):
                continue
            if s.published_at and (s.published_at > now + timedelta(minutes=10) or (s.kind != "filing" and s.published_at < oldest)):
                continue  # an announcement of something still to come, or too old
            sid, domain = story_id(s.source, s.source_story_id), permissions.host_of(s.url)
            if not conn.execute("SELECT 1 FROM stories WHERE id=?", (sid,)).fetchone():
                send = not s.no_ai and permissions.allowed(s.source, "send_to_ai", domain) and not permissions.blocked_text(f"{s.title}\n{s.summary or ''}")
                when = s.published_at or now
                cluster = None if s.kind == "filing" else clusters.find(s.title, s.url, when, s.tickers)
                conn.execute("INSERT INTO stories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (sid, s.source, s.source_story_id, s.url, domain, s.title, s.summary, db.to_iso(s.published_at) if s.published_at else None,
                              seen, max(credibility(domain, table), s.min_credibility), int(send), cluster or sid, s.kind))
                if cluster is None and s.kind != "filing":
                    clusters.add(sid, s.title, s.url, when, s.tickers)
                if s.tone is not None:
                    conn.execute("INSERT INTO story_tone VALUES(?,?)", (sid, s.tone))
                new += 1
            conn.executemany("INSERT OR IGNORE INTO story_tickers VALUES(?,?)", [(sid, t) for t in sorted(s.tickers)])
            conn.executemany("INSERT OR IGNORE INTO story_categories VALUES(?,?)",
                             [(sid, c) for c in sorted(s.categories | {share_category[t] for t in s.tickers if t in share_category})])
    return new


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
    return [k for k in cfg["sources"].get("sources", {}) if k != yahoo.KEY]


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
                limit = str(e).startswith("Daily limit")
                note_status(ctx, key, error=str(e), enabled=limit)
                out["sources"][key] = "limit reached" if limit else "off"
            except Exception as e:
                conn.rollback()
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
