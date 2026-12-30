"""RSS and Atom headline feeds: Federal Reserve, Bank of England, ONS, GOV.UK, BBC and The Guardian."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from stocker import db
from stocker.adapters.base import Ctx, SourceBusy, SourceError, Story, fetch, json_of
from stocker.adapters.text import ECONOMY, clean_text, match_categories, match_tickers, safe_url

KEYS = ("fed", "boe", "ons", "govuk", "bbc", "guardian")
GUARDIAN_API = "https://content.guardianapis.com/search"


def _when(text: str | None) -> datetime | None:
    text = (text or "").strip()
    for read in (db.from_iso, parsedate_to_datetime):
        try:
            d = read(text)
            return d.astimezone(UTC) if d.tzinfo else None
        except (TypeError, ValueError, IndexError):
            continue
    return None


def _story(ctx: Ctx, source: str, kind: str, default: str | None, *, sid, title, url, when, summary) -> Story | None:
    title, url = clean_text(title, 300), safe_url(url)
    if not title or not url:
        return None
    summary = clean_text(summary, 400) or None
    tickers, categories = match_tickers(title, ctx.shares), match_categories(title)
    if default:
        categories.add(default)
    if not tickers and not categories:
        categories.add(ECONOMY)  # a business page headline that names no topic we know
    return Story(source=source, source_story_id=clean_text(sid, 500) or url, title=title, url=url, published_at=_when(when),
                 summary=summary, kind=kind, tickers=tickers, categories=categories)


def parse(content: bytes, ctx: Ctx, source: str, kind: str, default: str | None) -> list[Story]:
    if re.search(rb"<!ENTITY", content[:20000], re.I):
        raise SourceError("The feed contained unsafe markup and was ignored")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as e:
        raise SourceError("The feed was not in the expected format") from e

    def name(el) -> str:
        return el.tag.rpartition("}")[2].lower() if isinstance(el.tag, str) else ""

    if name(root) not in ("rss", "feed", "rdf"):
        raise SourceError("The address did not return a news feed")
    out = []
    for item in (e for e in root.iter() if name(e) in ("item", "entry")):
        f: dict[str, str] = {}
        for child in item:
            n = name(child)
            if n == "link" and child.get("href"):
                if child.get("rel", "alternate") == "alternate":
                    f["link"] = child.get("href")
            elif n not in f:
                f[n] = "".join(child.itertext())
        s = _story(ctx, source, kind, default, sid=f.get("guid") or f.get("id"), title=f.get("title"), url=f.get("link"),
                   when=f.get("pubdate") or f.get("published") or f.get("date") or f.get("updated"),
                   summary=f.get("description") or f.get("summary"))
        if s:
            out.append(s)
    return out


def _guardian_api(ctx: Ctx, key: str) -> list[Story]:
    data = json_of(fetch(ctx, "guardian", GUARDIAN_API, params={"section": "business|world", "order-by": "newest", "page-size": "50", "api-key": key}))
    try:
        results = data["response"]["results"]
        found = [_story(ctx, "guardian", "news", "world" if r.get("sectionId") == "world" else None, sid=r["id"], title=r["webTitle"],
                        url=r["webUrl"], when=r.get("webPublicationDate"), summary=None) for r in results]
    except (KeyError, TypeError) as e:
        raise SourceError("The reply was not in the expected format") from e
    return [s for s in found if s]


def fetch_stories(ctx: Ctx, source: str) -> tuple[list[Story], list[str]]:
    s = ctx.source(source)
    if source == "guardian" and (key := ctx.cfg["env"].get("GUARDIAN_API_KEY")):
        return _guardian_api(ctx, key), []
    stories, errors, worked = [], [], 0
    for feed in s.get("feeds", []):
        try:
            r = fetch(ctx, source, feed["url"], only_if_changed=True)
            if r.status_code != 304:
                stories += parse(r.content, ctx, source, s.get("kind", "news"), feed.get("category"))
            worked += 1
        except SourceBusy:
            raise
        except SourceError as e:
            errors.append(str(e))
    if not worked:
        raise SourceError(errors[-1] if errors else "No feed address is set")
    return stories, errors
