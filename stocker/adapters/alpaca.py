"""US prices, price history and company news from Alpaca. Off until both keys are in .env.

Live prices come from one exchange (IEX). The history covers every US exchange, which the free plan allows once it is 15 minutes old."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from stocker import calendars, db
from stocker.adapters.base import Ctx, SourceError, Story, fetch, json_of
from stocker.adapters.text import clean_text, match_categories, safe_url

KEY = "alpaca"
SNAPSHOTS = "https://data.alpaca.markets/v2/stocks/snapshots"
BARS = "https://data.alpaca.markets/v2/stocks/bars"
NEWS = "https://data.alpaca.markets/v1beta1/news"


SETTLE = timedelta(minutes=20)  # when a day's closing prices are complete and allowed
DELAY = timedelta(minutes=16)  # the free plan refuses anything newer from the full market
MAX_PAGES = 60


@dataclass
class Quote:
    symbol: str
    price: float
    prev_close: float | None
    price_time: datetime


def _headers(ctx: Ctx) -> dict:
    env = ctx.cfg["env"]
    return {"APCA-API-KEY-ID": env.get("ALPACA_KEY_ID", ""), "APCA-API-SECRET-KEY": env.get("ALPACA_SECRET_KEY", "")}


def _open_day(day: date) -> bool:
    """The app's own calendar starts in 2024. Before that only weekends can be ruled out, and the exchange sends no bar for a holiday."""
    return calendars.is_session("US", day) if day.year >= calendars.FIRST_YEAR else day.weekday() < 5


def get_bars(ctx: Ctx, symbols: list[str], start: date, adjustment: str) -> dict[str, dict[str, tuple[float, float, float, float, float]]]:
    """{symbol: {day: (open, high, low, close, volume)}} for finished trading days. `adjustment` is raw, split or all (splits, dividends and spin-offs)."""
    last = calendars.last_finished_session("US", ctx.now(), SETTLE).isoformat()
    params = {"symbols": ",".join(symbols), "timeframe": "1Day", "start": start.isoformat(), "end": db.to_iso(ctx.now() - DELAY),
              "adjustment": adjustment, "feed": "sip", "limit": "10000"}
    out: dict[str, dict] = {s: {} for s in symbols}
    for _ in range(MAX_PAGES):
        data = json_of(fetch(ctx, KEY, BARS, params=params, headers=_headers(ctx)))
        if not isinstance(data, dict) or "bars" not in data or not isinstance(data["bars"] or {}, dict):
            raise SourceError("The price history was not in the expected format")
        for sym, rows in (data.get("bars") or {}).items():
            for b in rows if sym in out else ():
                try:
                    day = db.from_iso(b["t"]).astimezone(calendars.ZONES["US"]).date()
                    v = tuple(float(b[k]) for k in "ohlcv")
                except (KeyError, TypeError, ValueError):
                    continue
                if day.isoformat() <= last and _open_day(day) and all(0 < x < 1e9 for x in v[:4]) and v[1] >= v[2]:
                    out[sym][day.isoformat()] = v
        if not data.get("next_page_token"):
            return out
        params = {**params, "page_token": data["next_page_token"]}
    raise SourceError("The price history had more pages than expected")


def splits_in(raw: dict[str, tuple], adjusted: dict[str, tuple]) -> list[tuple[str, str]]:
    """[(first day after the split, "10:1")], found where the gap between raw and split-adjusted closes changes."""
    out, before = [], None
    for day in sorted(raw.keys() & adjusted.keys()):
        now = raw[day][3] / adjusted[day][3]
        if before and abs(before / now - 1) > 0.02:
            r = before / now
            out.append((day, f"{r:.4g}:1" if r > 1 else f"1:{1 / r:.4g}"))
        before = now
    return out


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
