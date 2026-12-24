"""Daily closes and delayed quotes from Yahoo's chart address (unofficial)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote as urlquote
from zoneinfo import ZoneInfo

from stocker import calendars
from stocker.adapters.base import BROWSER_UA, Ctx, SourceError, fetch, json_of

KEY = "yahoo"
URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
BATCH_URL = "https://query1.finance.yahoo.com/v7/finance/spark"
BATCH = 20  # the most symbols Yahoo answers in one request
SETTLE = timedelta(minutes=20)  # closing auction plus the feed's own delay
UNITS = {"GBp": ("GBP", "pence"), "GBX": ("GBP", "pence"), "GBP": ("GBP", "pounds"), "USD": ("USD", "dollars")}


@dataclass
class Bar:
    date: str
    close: float
    adj_close: float | None
    volume: float | None


@dataclass
class Chart:
    bars: list[Bar]            # finished days only
    missing: list[str]         # finished days for which Yahoo gave no close
    currency: str
    unit: str
    price: float | None
    prev_close: float | None
    price_time: datetime | None
    delay_label: str
    splits: list[tuple[str, str]]  # (date, "4:1")
    warnings: list[str]


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0 else None


def _finished(day: date, market: str | None, now: datetime, price_time: datetime | None, period_end: datetime | None, zone: ZoneInfo) -> bool:
    """Has this day's bar stopped changing?"""
    if market:
        if not calendars.is_session(market, day):
            return False  # a bar on a day the exchange was closed is an error
        close = calendars.session_close_utc(market, day)
        if now < close + SETTLE:
            return False
        # The feed must have caught up with the close, unless so long has passed that no more trades are coming.
        return (price_time is not None and price_time >= close) or now >= close + timedelta(hours=3)
    if day < now.astimezone(zone).date():
        return True
    return bool(period_end and period_end.astimezone(zone).date() == day and now >= period_end + SETTLE)


def adjust_for_dividends(closes: list[tuple[str, float]], dividends: list[tuple[str, float]]) -> tuple[dict[str, float], list[str]]:
    """Back-adjusted closes: each earlier price is multiplied by (1 - dividend / last close before the ex-date).
    Closes and dividends must be in the same unit. Splits are already inside Yahoo's closes."""
    warnings, by_day = [], {}
    for day, amount in dividends:
        by_day[day] = by_day.get(day, 0.0) + amount
    out, factor, pending = {}, 1.0, sorted(by_day.items())
    for day, close in reversed(closes):
        while pending and pending[-1][0] > day:
            ex, amount = pending.pop()
            if closes[-1][0] < ex:
                continue  # not yet in the finished prices
            if amount / close > 0.25:
                warnings.append(f"Dividend of {amount:g} on {ex} looks wrong for a price of {close:g}; not used")
                continue
            factor *= 1 - amount / close
        out[day] = close * factor
    return out, warnings


def parse(data: dict, market: str | None, now: datetime) -> Chart:
    try:
        chart = data["chart"]
        if chart.get("error") or not chart.get("result"):
            raise SourceError(f"No data: {str((chart.get('error') or {}).get('description', 'empty reply'))[:120]}")
        res = chart["result"][0]
        meta = res["meta"]
        zone = ZoneInfo(meta["exchangeTimezoneName"])
        stamps = res.get("timestamp") or []
        q = (res.get("indicators", {}).get("quote") or [{}])[0]
        closes, volumes = q.get("close") or [], q.get("volume") or []
        adj = ((res.get("indicators", {}).get("adjclose") or [{}])[0] or {}).get("adjclose") or []
    except (KeyError, TypeError, IndexError, AttributeError, ValueError, OSError) as e:
        raise SourceError("The price reply was not in the expected format") from e
    if meta.get("currency") not in UNITS:
        raise SourceError(f"Unexpected currency {str(meta.get('currency'))[:10]!r}")
    currency, unit = UNITS[meta["currency"]]
    if meta.get("instrumentType") == "INDEX":
        unit = "index"

    price, price_time = _num(meta.get("regularMarketPrice")), None
    if isinstance(meta.get("regularMarketTime"), (int, float)):
        price_time = datetime.fromtimestamp(meta["regularMarketTime"], UTC)
        if price_time > now + timedelta(minutes=5):
            price_time = None
    end = ((meta.get("currentTradingPeriod") or {}).get("regular") or {}).get("end")
    period_end = datetime.fromtimestamp(end, UTC) if isinstance(end, (int, float)) else None

    rows: dict[str, Bar | None] = {}
    for i, t in enumerate(stamps):
        if not isinstance(t, (int, float)):
            continue
        day = datetime.fromtimestamp(t, UTC).astimezone(zone).date()
        if not _finished(day, market, now, price_time, period_end, zone):
            continue
        close = _num(closes[i]) if i < len(closes) else None
        if close is None:
            rows.setdefault(day.isoformat(), None)
            continue
        rows[day.isoformat()] = Bar(day.isoformat(), close, _num(adj[i]) if i < len(adj) else None,
                                    _num(volumes[i]) if i < len(volumes) else None)
    bars = [b for _, b in sorted(rows.items()) if b]
    missing = sorted(d for d, b in rows.items() if b is None)

    events, warnings = res.get("events") or {}, []
    splits = sorted((datetime.fromtimestamp(v["date"], UTC).astimezone(zone).date().isoformat(), str(v.get("splitRatio", ""))[:20])
                    for v in (events.get("splits") or {}).values() if isinstance(v.get("date"), (int, float)))
    if unit == "pence" and bars:
        # Yahoo's adjusted close divides pence dividends by 100, so the adjustment is redone here.
        divs = [(datetime.fromtimestamp(v["date"], UTC).astimezone(zone).date().isoformat(), a)
                for v in (events.get("dividends") or {}).values() if (a := _num(v.get("amount")))]
        fixed, warnings = adjust_for_dividends([(b.date, b.close) for b in bars], divs)
        for b in bars:
            b.adj_close = fixed[b.date]

    prev = None
    if price is not None and price_time is not None:
        day = price_time.astimezone(zone).date()
        if market:
            want = calendars.previous_session(market, day).isoformat()
            prev = next((b.close for b in reversed(bars) if b.date == want), None)
        else:
            prev = next((b.close for b in reversed(bars) if b.date < day.isoformat()), None)
        if prev is None:
            full, change = _num(meta.get("fulldayPrice")), meta.get("fulldayChange")
            pct = meta.get("regularMarketChangePercent")
            if full and isinstance(change, (int, float)):
                prev = _num(round(full - change, 6))
            elif isinstance(pct, (int, float)) and pct > -100:
                prev = price / (1 + pct / 100)
    label = "Delayed"
    if market and price_time:
        day = price_time.astimezone(zone).date()
        if calendars.is_session(market, day) and price_time >= (close := calendars.session_close_utc(market, day)) and now >= close + SETTLE:
            label = "End of day"
    return Chart(bars, missing, currency, unit, price if price_time else None, prev, price_time, label, splits, warnings)


def get_chart(ctx: Ctx, yahoo_symbol: str, market: str | None, range_: str) -> Chart:
    r = fetch(ctx, KEY, URL + urlquote(yahoo_symbol, safe="=^"), params={"range": range_, "interval": "1d", "events": "split,div"},
              headers={"User-Agent": BROWSER_UA}, ok_statuses=(200, 404))
    return parse(json_of(r), market, ctx.now())


def get_quotes(ctx: Ctx, symbols: list[tuple[str, str | None]]) -> dict[str, Chart | SourceError]:
    """The last five days and the current price for up to 20 (symbol, market) pairs in one request.
    One bad symbol does not spoil the others. Splits and dividends are not in this reply."""
    r = fetch(ctx, KEY, BATCH_URL, params={"symbols": ",".join(s for s, _ in symbols), "range": "5d", "interval": "1d"},
              headers={"User-Agent": BROWSER_UA})
    try:
        found = {x["symbol"]: x["response"][0] for x in json_of(r)["spark"]["result"]}
    except (KeyError, TypeError, IndexError) as e:
        raise SourceError("The price reply was not in the expected format") from e
    out: dict[str, Chart | SourceError] = {}
    for sym, market in symbols:
        try:
            out[sym] = parse({"chart": {"result": [found[sym]] if sym in found else None}}, market, ctx.now())
        except SourceError as e:
            out[sym] = e
    return out
