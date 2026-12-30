"""World news from GDELT's 15-minute files: headline, link, publisher, byline, time and GDELT's own tone score.

Each file lists every English-language page GDELT read in that quarter hour. Only stories about our shares or topics are kept."""
from __future__ import annotations

import io
import math
import re
import zipfile
from datetime import UTC, datetime, timedelta

from stocker import db, permissions
from stocker.adapters.base import Ctx, SourceBusy, SourceError, SourceOff, Story, fetch
from stocker.adapters.gdelt_search import tidy
from stocker.adapters.text import clean_text, credibility, match_categories, match_tickers, safe_url

KEY = "gdelt"
URL = "https://data.gdeltproject.org/gdeltv2/{}.gkg.csv.zip"
STEP = timedelta(minutes=15)
EARLY = timedelta(minutes=10)  # a file named 14:30 has been appearing at about 14:19
GIVE_UP = timedelta(hours=2)  # a file still absent after this is recorded as missing
MAX_UNZIPPED = 150_000_000
COLUMNS = 27
_STAMP = "%Y%m%d%H%M%S"
_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)
_BYLINE = re.compile(r"<PAGE_AUTHORS>(.*?)</PAGE_AUTHORS>", re.S)
_TIME = re.compile(r"<PAGE_PRECISEPUBTIMESTAMP>(\d{14})</PAGE_PRECISEPUBTIMESTAMP>")
_URL_DATE = re.compile(r"/(20\d\d)(?:(?P<sep>[/-])(\d{1,2})(?P=sep)(\d{1,2})|(\d\d)(\d\d))(?!\d)")
_BLOCKED_BYLINE = re.compile(r"\bBBC\b|\bGuardian\b|\bRNS\b|Regulatory News Service")


def due_files(ctx: Ctx) -> list[str]:
    """Files not handled yet, newest first: every file from the last catch_up_hours, then one an hour back to long_catch_up_hours.

    Big stories are repeated for hours, so one file an hour finds them after a few days away without a very long download."""
    now = ctx.now().astimezone(UTC)
    ahead = now + EARLY
    newest = ahead.replace(minute=ahead.minute - ahead.minute % 15, second=0, microsecond=0)
    n = int(float(ctx.source(KEY).get("catch_up_hours", 24)) * 4)
    far = int(float(ctx.source(KEY).get("long_catch_up_hours", 0)) * 4)
    times = [newest - i * STEP for i in range(max(n, far))]
    names = [t.strftime(_STAMP) for i, t in enumerate(times) if i < n or t.minute == 0]
    done = {r["name"] for r in ctx.conn.execute("SELECT name FROM gdelt_files WHERE name >= ?", (names[-1],))}
    return [x for x in names if x not in done]


def behind(ctx: Ctx) -> bool:
    """Is there a file that should exist by now and has not been read? The newest may be a few minutes late, so it is asked for once a minute."""
    return bool(due_files(ctx))


def _when(record: list[str], extras: str, seen: datetime) -> datetime:
    """The publisher's time if given. A page whose address carries an older date keeps that date, because GDELT re-reads old pages."""
    if m := _TIME.search(extras):
        try:
            return min(seen, datetime.strptime(m[1], _STAMP).replace(tzinfo=UTC))
        except ValueError:
            pass
    if m := _URL_DATE.search(record[4]):
        try:
            end_of_day = datetime(int(m[1]), int(m[3] or m[5]), int(m[4] or m[6]), 23, 59, tzinfo=UTC)
            if seen - end_of_day > timedelta(days=1):
                return end_of_day
        except ValueError:
            pass
    return seen


def parse_line(line: str, ctx: Ctx) -> Story | None:
    record = line.rstrip("\r").split("\t")
    if len(record) != COLUMNS or record[2] != "1":  # 1 means a web page
        return None
    extras = record[-1]
    m = _TITLE.search(extras)
    title, url = tidy(clean_text(m[1], 300)) if m else "", safe_url(record[4])
    if len(title) < 15 or not url:
        return None
    tickers, categories = match_tickers(title, ctx.shares), match_categories(title)
    if not tickers and not categories:
        return None
    by = _BYLINE.search(extras)
    byline = clean_text(by[1], 300) if by else ""
    floor = max((float(v) for k, v in ctx.source(KEY).get("wire_credit", {}).items()
                 if re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", byline)), default=0.0)
    if not tickers and max(floor, credibility(url, ctx.cfg["sources"].get("credibility", {}))) < 0.4:
        return None  # general news only from publishers or agencies we rate
    try:
        seen = datetime.strptime(record[1], _STAMP).replace(tzinfo=UTC)
    except ValueError:
        return None
    try:
        tone = float(record[15].split(",")[0])
    except ValueError:
        tone = math.nan
    # GDELT's own publisher column is checked as well as the link, so neither can hide a blocked publisher.
    no_ai = bool(_BLOCKED_BYLINE.search(byline)) or permissions.blocked_domain(record[3])
    return Story(source=KEY, source_story_id=url, title=title, url=url, published_at=_when(record, extras, seen), tickers=tickers,
                 categories=categories, tone=round(tone, 2) if -100 <= tone <= 100 else None, min_credibility=floor, no_ai=no_ai)


def parse(body: bytes, ctx: Ctx) -> list[Story]:
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            files = z.infolist()
            if len(files) != 1:
                raise SourceError("A GDELT file did not hold exactly one table")
            with z.open(files[0]) as f:
                raw = f.read(MAX_UNZIPPED + 1)  # the size written in the zip is not trusted
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError) as e:
        raise SourceError("A GDELT file was damaged") from e
    if len(raw) > MAX_UNZIPPED:
        raise SourceError("A GDELT file was too large")
    lines = [x for x in raw.decode("utf-8", "replace").split("\n") if x]
    if lines and not any(x.count("\t") == COLUMNS - 1 for x in lines[:50]):
        raise SourceError("GDELT's file layout has changed")
    return [s for x in lines if (s := parse_line(x, ctx))]


def fetch_stories(ctx: Ctx) -> tuple[list[Story], list[str]]:
    """Read the newest unread files. A file counts as read only once its stories are in the caller's hands."""
    todo = due_files(ctx)[:int(ctx.source(KEY).get("files_per_pass", 8))]
    stories, errors, handled, reached = [], [], [], not todo
    for name in todo:
        age = ctx.now().astimezone(UTC) - datetime.strptime(name, _STAMP).replace(tzinfo=UTC)
        try:
            r = fetch(ctx, KEY, URL.format(name), ok_statuses=(200, 404))
            reached = True
            if r.status_code == 404:
                if age > GIVE_UP:
                    handled.append((name, "missing", 0))
                continue
            got = parse(r.content, ctx)
            stories += got
            handled.append((name, "read", len(got)))
        except (SourceBusy, SourceOff) as e:
            errors.append(str(e))
            break
        except SourceError as e:
            errors.append(str(e))
            if not reached:
                break  # nothing answers, so stop asking
            if age > GIVE_UP:
                handled.append((name, "bad", 0))
    if not reached or (errors and not any(h[1] == "read" for h in handled)):
        raise SourceError(errors[-1])
    if not any(h[1] == "read" for h in handled):  # files may simply have stopped, and that must not look healthy
        last = ctx.conn.execute("SELECT MAX(name) FROM gdelt_files WHERE status='read'").fetchone()[0]
        if not last or ctx.now() - datetime.strptime(last, _STAMP).replace(tzinfo=UTC) > GIVE_UP:
            raise SourceError("GDELT has not published a new file for over two hours")
    now = db.to_iso(ctx.now())
    ctx.conn.executemany("INSERT OR REPLACE INTO gdelt_files VALUES(?,?,?,?)", [(n, now, s, k) for n, s, k in handled])
    return stories, list(dict.fromkeys(errors))
