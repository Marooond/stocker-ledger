"""US quotes (IEX exchange only) and US company news from Alpaca. Off until both keys are in .env."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from stocker import calendars, db
from stocker.adapters.base import Ctx, SourceError, Story, fetch, json_of
from stocker.adapters.text import clean_text, match_categories, safe_url

KEY = "alpaca"
SNAPSHOTS = "https://data.alpaca.markets/v2/stocks/snapshots"
NEWS = "https://data.alpaca.markets/v1beta1/news"


@dataclass
class Quote:
    symbol: str
    price: float
    prev_close: float | None
    price_time: datetime


def _headers(ctx: Ctx) -> dict:
    env = ctx.cfg["env"]
    return {"APCA-API-KEY-ID": env.get("ALPACA_KEY_ID", ""), "APCA-API-SECRET-KEY": env.get("ALPACA_SECRET_KEY", "")}


def _symbols(ctx: Ctx, benchmark: bool) -> dict[str, str]:
    """Alpaca symbol -> our id"""
    items = [s for s in ctx.shares if s["market"] == "US"]
    if benchmark and (tracker := ctx.cfg["shares"].get("benchmarks", {}).get("US")):
        items = items + [tracker]
    return {s["alpaca"]: s["id"] for s in items if s.get("alpaca")}


def get_quotes(ctx: Ctx) -> list[Quote]:
    ids = _symbols(ctx, benchmark=True)
    data = json_of(fetch(ctx, KEY, SNAPSHOTS, params={"symbols": ",".join(ids), "feed": "iex"}, headers=_headers(ctx)))
    if not isinstance(data, dict):
        raise SourceError("The price reply was not in the expected format")
    data = data.get("snapshots") if isinstance(data.get("snapshots"), dict) else data
    out = []
    for sym, snap in data.items():
        try:
            when, price = db.from_iso(snap["latestTrade"]["t"]), float(snap["latestTrade"]["p"])
            day = when.astimezone(calendars.ZONES["US"]).date()
            if sym not in ids or not price > 0 or when > ctx.now() + timedelta(minutes=5):
                continue
            # Use whichever daily bar really is the trading day before the price.
            want, prev = calendars.previous_session("US", day), None
            for key in ("dailyBar", "prevDailyBar"):
                bar = snap.get(key)
                if bar and db.from_iso(bar["t"]).astimezone(calendars.ZONES["US"]).date() == want:
                    prev = float(bar["c"])
            out.append(Quote(ids[sym], price, prev, when))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fetch_stories(ctx: Ctx) -> tuple[list[Story], list[str]]:
    ids = _symbols(ctx, benchmark=False)
    newest = ctx.conn.execute("SELECT MAX(published_at) FROM stories WHERE source=?", (KEY,)).fetchone()[0]
    start = max(db.to_iso(ctx.now() - timedelta(days=3)), db.to_iso(db.from_iso(newest) - timedelta(minutes=10)) if newest else "")
    params = {"symbols": ",".join(ids), "limit": "50", "sort": "desc", "start": start}
    stories = []
    for _ in range(4):
        data = json_of(fetch(ctx, KEY, NEWS, params=params, headers=_headers(ctx)))
        if not isinstance(data, dict) or not isinstance(data.get("news"), list):
            raise SourceError("The news reply was not in the expected format")
        for n in data["news"]:
            title, url = clean_text(n.get("headline"), 300), safe_url(n.get("url"))
            if not title or n.get("id") is None:
                continue
            try:
                when = db.from_iso(n.get("created_at") or "")
            except ValueError:
                when = None
            tagged = [s for s in n.get("symbols") or [] if s in ids]
            # A story tagged with a long list of symbols is a market round-up, not news about each one.
            tickers = {ids[s] for s in tagged} if len(n.get("symbols") or []) <= 5 else set()
            summary = clean_text(n.get("summary"), 500)
            stories.append(Story(source=KEY, source_story_id=str(n["id"]), title=title, url=url, published_at=when,
                                 summary=summary or None, tickers=tickers, categories=match_categories(title)))
        if not data.get("next_page_token"):
            break
        params = {**params, "page_token": data["next_page_token"]}
    return stories, []
