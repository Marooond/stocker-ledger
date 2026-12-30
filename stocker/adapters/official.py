"""Interest rates from the US Treasury and exchange rates from the European Central Bank. Both publish one figure for each working day."""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta

from stocker.adapters.base import Ctx, SourceError, fetch

TREASURY, ECB = "treasury", "ecb"
RATES_URL = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
FX_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml"
DAYS = 730


def _xml(content: bytes, what: str) -> ET.Element:
    if re.search(rb"<!(?:ENTITY|DOCTYPE)", content[:20000], re.I):
        raise SourceError(f"The {what} reply contained unsafe markup and was ignored")
    try:
        return ET.fromstring(content)
    except ET.ParseError as e:
        raise SourceError(f"The {what} reply was not in the expected format") from e


def _name(el) -> str:
    return el.tag.rpartition("}")[2] if isinstance(el.tag, str) else ""


def _num(text) -> float | None:
    try:
        x = float(text)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def _day(text) -> str | None:
    try:
        return date.fromisoformat((text or "")[:10]).isoformat()
    except ValueError:
        return None


def ten_year(content: bytes) -> dict[str, float]:
    """{day: the 10-year par yield, in percent}"""
    out = {}
    for row in _xml(content, "interest rate").iter():
        if _name(row) == "properties":
            f = {_name(x): x.text for x in row}
            if (d := _day(f.get("NEW_DATE"))) and (v := _num(f.get("BC_10YEAR"))) and v < 30:
                out[d] = v
    return out


def dollars_per(content: bytes, currency: str, since: str) -> dict[str, float]:
    """{day: US dollars for one unit of `currency`}, worked out through the euro."""
    out = {}
    for row in _xml(content, "exchange rate").iter():
        if (d := _day(row.get("time"))) and d >= since:
            per_euro = {x.get("currency"): _num(x.get("rate")) for x in row} | {"EUR": 1.0}
            if per_euro.get("USD") and per_euro.get(currency):
                out[d] = per_euro["USD"] / per_euro[currency]
    return out


def history(ctx: Ctx, key: str, items: list[dict]) -> dict[str, dict[str, float]]:
    """{our id: {day: value}} for the last two years. `items` are the entries in shares.json that name this source."""
    today = ctx.now().date()
    since = (today - timedelta(days=DAYS)).isoformat()
    if key == TREASURY:
        found: dict[str, float] = {}
        for year in range(today.year - 2, today.year + 1):
            found |= ten_year(fetch(ctx, key, RATES_URL, params={"data": "daily_treasury_yield_curve", "field_tdr_date_value": str(year)}).content)
        got = {x["id"]: {d: v for d, v in found.items() if since <= d} for x in items}
    else:
        body = fetch(ctx, key, FX_URL).content
        got = {x["id"]: dollars_per(body, x["currency"], since) for x in items}
    limit = today.isoformat()
    return {k: {d: v for d, v in sorted(rows.items()) if d <= limit} for k, rows in got.items()}
