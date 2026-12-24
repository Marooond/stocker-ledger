"""Shared fakes for the data tests. No test touches the internet."""
from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta

import httpx

from stocker import calendars, db, permissions
from stocker.adapters import yahoo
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
        shares["benchmarks"], shares["macro"], shares["currencies"] = {}, {}, {}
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

    def batch(request):
        """A many-symbol price reply, put together from the handler's one-symbol replies."""
        found = []
        for sym in request.url.params["symbols"].split(","):
            out = handler(httpx.Request("GET", yahoo.URL + sym))
            if isinstance(out, httpx.Response):
                if out.status_code != 200:
                    return out
                out = out.json()
            if out["chart"]["result"]:
                res = {k: v for k, v in out["chart"]["result"][0].items() if k != "events"}
                found.append({"symbol": sym, "response": [res]})
        return {"spark": {"result": found, "error": None}}

    def wrapped(request):
        calls.append(request)
        out = batch(request) if request.url.path.endswith("/spark") else handler(request)
        return out if isinstance(out, httpx.Response) else httpx.Response(200, json=out)

    c = httpx.Client(transport=httpx.MockTransport(wrapped))
    c.calls = calls
    return c


def chart(market, closes, *, currency, price=None, price_time=None, start_day=None, dividends=None, splits=None, adj=None, **meta):
    """A reply shaped like Yahoo's. closes: {date: close or None}."""
    zone = calendars.ZONES[market]
    def ts(day):
        return int(calendars.session_open_utc(market, day).timestamp())
    days = sorted(closes)
    last = [closes[d] for d in days if closes[d] is not None][-1]
    pt = price_time or calendars.session_close_utc(market, days[-1])
    events = {}
    if dividends:
        events["dividends"] = {str(ts(d)): {"amount": a, "date": ts(d)} for d, a in dividends.items()}
    if splits:
        events["splits"] = {str(ts(d)): {"date": ts(d), "numerator": n, "denominator": 1, "splitRatio": f"{n}:1"} for d, n in splits.items()}
    res = {"meta": {"currency": currency, "instrumentType": "EQUITY", "exchangeTimezoneName": str(zone), "regularMarketTime": int(pt.timestamp()),
                    "regularMarketPrice": price or last, "chartPreviousClose": 1.0, **meta},
           "timestamp": [ts(d) for d in days],
           "indicators": {"quote": [{"close": [closes[d] for d in days], "volume": [None if closes[d] is None else 100 for d in days]}],
                          "adjclose": [{"adjclose": adj or [closes[d] for d in days]}]}}
    if events:
        res["events"] = events
    return {"chart": {"result": [res], "error": None}}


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
