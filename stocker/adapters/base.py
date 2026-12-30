"""Shared plumbing: polite requests, daily limits, and a record of whether each source is working."""
from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, field
from datetime import datetime

import httpx

from stocker import db

MAX_BYTES = 40_000_000
APP_UA = "StockerLedger/1.0 (private practice app)"


class SourceError(Exception):
    """A source could not be used. The message is shown to the user."""


class SourceOff(SourceError):
    """Switched off, missing its keys, or at its daily limit."""


class BadRequest(SourceError):
    """The source refused the question itself (HTTP 400), for example because it does not know one of the symbols."""


class SourceBusy(SourceError):
    """The source asked us to slow down, or every request is failing: stop asking for now."""


@dataclass
class Story:
    source: str
    source_story_id: str
    title: str
    url: str | None
    published_at: datetime | None
    summary: str | None = None
    kind: str = "news"
    tickers: set[str] = field(default_factory=set)
    categories: set[str] = field(default_factory=set)
    tone: float | None = None  # GDELT's own tone score: shown, never scored
    min_credibility: float = 0.0  # set when the byline names a news agency
    no_ai: bool = False  # the byline names a publisher whose text must not go to AI


class _Pacer:
    """Spaces requests to each source across the whole process, and remembers when one asked us to wait."""

    def __init__(self):
        self.lock = threading.Lock()
        self.next_at: dict[str, float] = {}
        self.blocked_until: dict[str, float] = {}
        self.strikes: dict[str, int] = {}

    def wait(self, source: str, gap: float, clock, sleep) -> None:
        with self.lock:
            now = clock()
            if (until := self.blocked_until.get(source, 0)) > now:
                raise SourceBusy(f"Waiting {round(until - now)} seconds because the source asked us to slow down")
            start = max(now, self.next_at.get(source, 0))
            self.next_at[source] = start + gap
        if start > now:
            sleep(start - now)

    def back_off(self, source: str, retry_after: float | None, clock) -> float:
        with self.lock:
            n = self.strikes[source] = self.strikes.get(source, 0) + 1
            wait = min(1800.0, max(retry_after or 0, 30.0 * 2 ** n))
            self.blocked_until[source] = clock() + wait
            return wait

    def ok(self, source: str) -> None:
        with self.lock:
            self.strikes.pop(source, None)

    def reset(self) -> None:
        with self.lock:
            self.next_at.clear(), self.blocked_until.clear(), self.strikes.clear()


PACER = _Pacer()
_SEEN: dict[tuple[str, str], dict[str, str]] = {}  # (source, address) -> what to send back so that an unchanged page costs almost nothing


def forget(source: str) -> None:
    """Ask for full pages again, because the last ones were not stored."""
    for k in [k for k in _SEEN if k[0] == source]:
        del _SEEN[k]


@dataclass
class Ctx:
    conn: sqlite3.Connection
    client: httpx.Client
    cfg: dict
    now: Callable[[], datetime] = db.utcnow
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    notes: list[tuple[str, list]] = field(default_factory=list)  # what a source wants remembered, written together with its stories.
    # Writing it at once would keep the database locked until the stories are ready, and every other part of the app waiting.

    def source(self, key: str) -> dict:
        return self.cfg["sources"].get("sources", {}).get(key, {})

    @property
    def shares(self) -> list[dict]:
        return self.cfg["shares"]["shares"]


def check_on(ctx: Ctx, source: str) -> dict:
    """The source's settings, or SourceOff with a plain reason."""
    s = ctx.source(source)
    if s.get("enabled") is not True:
        raise SourceOff("Switched off in config/sources.json")
    missing = [k for k in s.get("needs_env", []) if not ctx.cfg["env"].get(k)]
    if missing:
        raise SourceOff("Off: needs " + " and ".join(missing) + " in .env")
    return s


def note_status(ctx: Ctx, source: str, *, ok: bool | None = None, error: str | None = None, enabled: bool = True) -> None:
    """ok=True clears the last error. ok=None records only whether the source is on."""
    now = db.to_iso(ctx.now())
    interval = ctx.source(source).get("expected_interval_s")
    ctx.conn.execute(
        "INSERT INTO source_status(source, expected_interval_s, enabled) VALUES(?,?,?) "
        "ON CONFLICT(source) DO UPDATE SET expected_interval_s=excluded.expected_interval_s, enabled=excluded.enabled",
        (source, interval, int(enabled)))
    if ok is not None:
        ctx.conn.execute("UPDATE source_status SET last_attempt_at=? WHERE source=?", (now, source))
    if ok:
        ctx.conn.execute("UPDATE source_status SET last_ok_at=?, last_error=? WHERE source=?", (now, error, source))
    elif error is not None:
        ctx.conn.execute("UPDATE source_status SET last_error=? WHERE source=?", (error[:300], source))
    ctx.conn.commit()


def _count_call(ctx: Ctx, source: str, limit: int | None) -> None:
    today = db.to_iso(ctx.now())[:10]
    row = ctx.conn.execute("SELECT calls_today, calls_day FROM source_status WHERE source=?", (source,)).fetchone()
    used = row["calls_today"] if row and row["calls_day"] == today else 0
    if limit is not None and used >= limit:
        raise SourceOff(f"Daily limit of {limit} requests reached; starts again at midnight UTC")
    ctx.conn.execute(
        "INSERT INTO source_status(source, enabled, calls_today, calls_day) VALUES(?,1,1,?) "
        "ON CONFLICT(source) DO UPDATE SET calls_today=?, calls_day=excluded.calls_day", (source, today, used + 1))
    ctx.conn.commit()


def fetch(ctx: Ctx, source: str, url: str, *, params: dict | None = None, headers: dict | None = None,
          ok_statuses: tuple[int, ...] = (200,), only_if_changed: bool = False) -> httpx.Response:
    """One GET that obeys the source's switch, spacing and daily limit. With only_if_changed, an unchanged page answers 304 with no content."""
    s = check_on(ctx, source)
    PACER.wait(source, float(s.get("min_gap_s", 1)), ctx.clock, ctx.sleep)
    _count_call(ctx, source, s.get("daily_limit"))
    try:
        known = _SEEN.get((source, url), {}) if only_if_changed else {}
        r = ctx.client.get(url, params=params, headers={"User-Agent": APP_UA, **known, **(headers or {})}, timeout=25, follow_redirects=True)
    except httpx.HTTPError as e:
        raise SourceError(f"Could not reach the source ({type(e).__name__})") from e
    if r.status_code in (429, 503):
        ra = r.headers.get("retry-after", "")
        wait = PACER.back_off(source, float(ra) if ra.isdigit() else None, ctx.clock)
        raise SourceBusy(f"The source asked us to slow down (HTTP {r.status_code}); trying again in {round(wait / 60, 1)} minutes")
    if r.status_code == 304 and known:
        PACER.ok(source)
        return r
    if r.status_code not in ok_statuses:
        raise (BadRequest if r.status_code in (400, 422) else SourceError)(f"The source answered HTTP {r.status_code}")
    if len(r.content) > MAX_BYTES:
        raise SourceError("The reply was too large")
    PACER.ok(source)
    if only_if_changed:
        _SEEN[source, url] = {ask: v for ask, got in (("If-None-Match", "etag"), ("If-Modified-Since", "last-modified")) if (v := r.headers.get(got))}
    return r


def json_of(r: httpx.Response):
    try:
        return r.json()
    except ValueError as e:
        raise SourceError("The reply was not in the expected format") from e
