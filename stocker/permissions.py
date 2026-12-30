"""What may be done with each source's content. Anything not clearly allowed is refused."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

SOURCES_PATH = Path(__file__).resolve().parent.parent / "config" / "sources.json"
ACTIONS = {"display", "store", "send_to_ai", "score_by_rules"}

# Never sent to AI, whichever service delivered the story. This is code, not config, so an edit to
# sources.json cannot switch it off by accident.
BLOCKED_NAMES = {"bbc", "bbci", "theguardian", "guardian", "guardianapis", "londonstockexchange", "investegate"}
BLOCKED_DOMAINS = {"bbc.co.uk", "bbc.com", "theguardian.com", "londonstockexchange.com", "investegate.co.uk",
                   # sites that republish RNS announcements
                   "lse.co.uk", "advfn.com", "voxmarkets.co.uk", "sharecast.com", "marketscreener.com",
                   "research-tree.com", "directorstalkinterviews.com", "proactiveinvestors.co.uk"}
_BLOCKED_TEXT = re.compile(r"\bRNS\b|Regulatory News Service|\bBBC News\b|(?:[-|\u2013\u2014]\s*(?:BBC|The Guardian)\s*$)")
_cache: dict = {}


def load_sources() -> dict:
    """sources.json, re-read whenever the file changes. Unreadable means nothing is allowed."""
    path = Path(SOURCES_PATH)
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
        if _cache.get("key") != key:
            _cache.update(key=key, data=json.loads(path.read_text(encoding="utf-8")))
        return _cache["data"]
    except (OSError, ValueError):
        return {"sources": {}}


def host_of(url_or_domain: str | None) -> str | None:
    if not url_or_domain or not isinstance(url_or_domain, str):
        return None
    text = url_or_domain.strip()
    try:
        host = urlsplit(text if "://" in text else "//" + text).hostname
    except ValueError:
        return None
    return host.rstrip(".").lower() if host else None


def blocked_domain(domain: str | None) -> bool:
    host = host_of(domain)
    if not host:
        return False
    if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
        return True
    return bool(BLOCKED_NAMES & set(re.split(r"[.\-]", host)))  # also catches mirrors such as www-bbc-co-uk.example.org


def blocked_text(text: str | None) -> bool:
    """Text that says it came from a blocked publisher, even though another site carried it."""
    return bool(text and _BLOCKED_TEXT.search(text))


def allowed(source: str, action: str, domain: str | None = None) -> bool:
    """True only if sources.json says exactly true. `action` is display, store, send_to_ai or score_by_rules."""
    action = action.removeprefix("may_") if isinstance(action, str) else ""
    record = load_sources().get("sources", {}).get(source)
    if action not in ACTIONS or not isinstance(record, dict):
        return False
    if record.get("permissions", {}).get("may_" + action) is not True:
        return False
    if action in ("send_to_ai", "score_by_rules"):  # publishers who bar computer analysis bar both
        if record.get("needs_domain") and not host_of(domain):
            return False  # an aggregator's story whose real publisher is unknown
        if blocked_domain(domain):
            return False
    return True
