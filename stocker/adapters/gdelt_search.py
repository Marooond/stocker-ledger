"""Optional backup for GDELT's 15-minute files: its search service, which can look back three days but is often busy."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from stocker.adapters.base import Ctx, SourceBusy, SourceError, Story, fetch
from stocker.adapters.text import clean_text, credibility, match_categories, match_tickers, safe_url

KEY = "gdelt_search"
URL = "https://api.gdeltproject.org/api/v2/doc/doc"
MAX_QUERY = 240  # GDELT refuses long queries


def queries(ctx: Ctx) -> list[str]:
    """The core shares' names, because hundreds would take this slow backup too long, packed into as few OR queries as fit, then the world-news queries."""
    s = ctx.source(KEY)
    terms = [t for share in ctx.shares if share.get("core") for t in s.get("search_terms", {}).get(share["id"], share["aliases"])]
    suffix, packed, group = " sourcelang:english", [], []
    for t in dict.fromkeys('"' + t.replace('"', "").replace("-", " ") + '"' for t in terms):
        if group and len("(" + " OR ".join(group + [t]) + ")" + suffix) > MAX_QUERY:
            packed.append(group)
            group = []
        group.append(t)
    if group:
        packed.append(group)
    return ["(" + " OR ".join(g) + ")" + suffix if len(g) > 1 else g[0] + suffix for g in packed] + \
           [q + suffix for q in s.get("world_queries", [])]


def tidy(title: str) -> str:
    """GDELT puts spaces around punctuation; close them up."""
    title = re.sub(r"\s+([,.;:!?%)])", r"\1", title)
    title = re.sub(r"([($\u00a3])\s+", r"\1", title)
    return re.sub(r"(\w) ?(['\u2019]) (s|t|re|ve|ll)\b", r"\1\2\3", title)


def parse(body: str, ctx: Ctx) -> list[Story]:
    body = body.strip()
    if not body or body == "{}":
        return []
    if not body.startswith("{"):
        raise SourceError("GDELT refused the search: " + clean_text(body, 120))
    try:
        data = json.loads(body, strict=False)
    except ValueError:
        try:  # it sometimes sends broken backslashes inside titles
            data = json.loads(re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", body), strict=False)
        except ValueError as e:
            raise SourceError("The reply was not in the expected format") from e
    articles = data.get("articles") if isinstance(data, dict) else None
    if not isinstance(articles, list):
        return []
    out, table = [], ctx.cfg["sources"].get("credibility", {})
    for a in articles:
        if not isinstance(a, dict):
            continue
        title, url = tidy(clean_text(a.get("title"), 300)), safe_url(a.get("url"))
        if len(title) < 15 or not url:
            continue
        try:
            when = datetime.strptime(a.get("seendate") or "", "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except (TypeError, ValueError):
            when = None
        tickers, categories = match_tickers(title, ctx.shares), match_categories(title)
        if not tickers and (not categories or credibility(url, table) < 0.4):
            continue  # general news only from publishers we rate
        out.append(Story(source=KEY, source_story_id=url, title=title, url=url, published_at=when, tickers=tickers, categories=categories))
    return out


def fetch_stories(ctx: Ctx) -> tuple[list[Story], list[str]]:
    seen_before = ctx.conn.execute("SELECT 1 FROM stories WHERE source=? LIMIT 1", (KEY,)).fetchone()
    stories, errors, worked = [], [], 0
    for q in queries(ctx):
        try:
            r = fetch(ctx, KEY, URL, params={"query": q, "mode": "artlist", "format": "json", "maxrecords": "250", "sort": "datedesc",
                                             "timespan": "1d" if seen_before else "3d"})
            stories += parse(r.text, ctx)
            worked += 1
        except SourceBusy as e:
            errors.append(str(e))
            break  # keep what we have; the rest waits for the next round
        except SourceError as e:
            errors.append(str(e))
            if not worked and len(errors) >= 2:
                break
    if not worked:
        raise SourceError(errors[-1] if errors else "No searches to run")
    return stories, list(dict.fromkeys(errors))
