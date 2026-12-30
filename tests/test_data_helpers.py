"""Shared fakes for the data tests. No test touches the internet."""
from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta

import httpx

from stocker import calendars, db, permissions
from stocker.refresh import ROOT

SHARES = json.loads((ROOT / "config" / "shares.json").read_text(encoding="utf-8"))
SOURCES = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)


def make_cfg(now=NOW, only=None, env=None, tickers=None, benchmarks=False):
    """cfg with a fixed clock, chosen sources on, and chosen shares."""
    shares, sources = copy.deepcopy(SHARES), copy.deepcopy(SOURCES)
    if tickers is not None:
        shares["shares"] = [s for s in shares["shares"] if s["id"] in tickers]
    if not benchmarks:
        shares["benchmarks"], shares["macro"] = {}, {}
    if only is not None:
        for k, s in sources["sources"].items():
            s["enabled"] = k in only
    clock = {"now": now, "mono": 0.0, "slept": []}

    def sleep(s):
        clock["slept"].append(s)
        clock["mono"] += s

    return {"shares": shares, "sources": sources, "env": env or {}, "now": lambda: clock["now"], "clock": lambda: clock["mono"],
            "sleep": sleep, "t": clock}


def client(handler):
    calls = []

    def wrapped(request):
        calls.append(request)
        out = handler(request)
        return out if isinstance(out, httpx.Response) else httpx.Response(200, json=out)

    c = httpx.Client(transport=httpx.MockTransport(wrapped))
    c.calls = calls
    return c


KEYS = {"ALPACA_KEY_ID": "k", "ALPACA_SECRET_KEY": "s"}


def bars(closes, *, split=None, dividends=1.0, volume=100, per_page=10_000):
    """Answers a request for daily bars like Alpaca does. closes: {symbol: {day: split-adjusted close}}.
    split: {symbol: (day, ratio)}, so the unadjusted prices before that day are `ratio` times larger. dividends: what "all" multiplies by."""
    def answer(request):
        q, rows = request.url.params, []
        for sym in q["symbols"].split(","):
            for day, c in sorted(closes.get(sym, {}).items()):
                if not q["start"] <= day <= q["end"][:10]:
                    continue
                k = split[sym][1] if q["adjustment"] == "raw" and split and sym in split and day < split[sym][0] else dividends if q["adjustment"] == "all" else 1
                t = datetime.fromisoformat(day).replace(tzinfo=calendars.ZONES["US"]).astimezone(UTC)
                rows.append((sym, {"t": t.isoformat().replace("+00:00", "Z"), "o": c * k, "h": c * k * 1.01, "l": c * k * 0.99, "c": c * k, "v": volume, "n": 1, "vw": c * k}))
        at = int(q.get("page_token", 0))
        out: dict = {}
        for sym, r in rows[at:at + per_page]:
            out.setdefault(sym, []).append(r)
        return {"bars": out, "next_page_token": str(at + per_page) if at + per_page < len(rows) else None}
    return answer


def snapshot(price, when, before=None):
    """One share in a reply about current prices. before: (day, close) of the previous trading day on IEX."""
    out = {"latestTrade": {"t": when, "p": price}}
    return out | ({"prevDailyBar": {"t": f"{before[0]}T05:00:00Z", "c": before[1]}} if before else {})


def days(market, last, n):
    out = [calendars.add_sessions(market, last, 0)]
    while len(out) < n:
        out.append(calendars.previous_session(market, out[-1]))
    return [d.isoformat() for d in reversed(out)]


def status(conn, key):
    return conn.execute("SELECT * FROM source_status WHERE source=?", (key,)).fetchone()


def add_story(conn, sid="s1", *, title="Nvidia raises its revenue forecast after strong chip demand", source="gdelt", domain="reuters.com", url=None,
              send=1, tickers=("NVDA",), cluster=None, summary=None, published=NOW - timedelta(hours=1), seen=NOW, credibility=0.9, kind="news"):
    conn.execute("INSERT INTO stories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (sid, source, sid, url or f"https://{domain}/a", domain, title, summary, db.to_iso(published), db.to_iso(seen), credibility, send, cluster or sid, kind))
    conn.executemany("INSERT INTO story_tickers VALUES(?,?)", [(sid, t) for t in tickers])
    conn.commit()


def write_sources(tmp_path, monkeypatch, change):
    data = copy.deepcopy(SOURCES)
    change(data)
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(permissions, "SOURCES_PATH", p)
    return data
