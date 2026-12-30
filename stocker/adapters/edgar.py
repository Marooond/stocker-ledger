"""Company filings from the SEC. Only the filing index is read, never the document."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from stocker import db
from stocker.adapters.base import APP_UA, Ctx, SourceBusy, SourceError, SourceOff, Story, fetch, json_of
from stocker.adapters.text import clean_text

KEY = "edgar"
URL = "https://data.sec.gov/submissions/CIK{cik}.json"
LATEST = "https://www.sec.gov/cgi-bin/browse-edgar"  # the SEC's own feed of filings as they are accepted
SWEEP = timedelta(minutes=15)  # every company is asked for this often, or less often when there are hundreds. In between, only those that appear in the feed
REPORTS = timedelta(minutes=10)  # the feeds of quarterly and yearly reports. Results come first in an 8-K, which is looked for every minute
SWEEPS_A_DAY = 5000  # requests that full looks may use

ITEMS = {
    "1.01": "signed a major agreement", "1.02": "ended a major agreement", "1.03": "entered bankruptcy or receivership",
    "1.04": "reported a mine safety shutdown or violation", "1.05": "reported a serious cybersecurity incident",
    "2.01": "completed a purchase or sale of a business or assets", "2.02": "reported financial results",
    "2.03": "took on a major debt or other financial obligation", "2.04": "had an event that brings a debt repayment forward",
    "2.05": "committed to closures or restructuring costs", "2.06": "wrote down the value of assets",
    "3.01": "changed or may lose a stock exchange listing", "3.02": "sold shares privately", "3.03": "changed the rights of its shareholders",
    "4.01": "changed its auditor", "4.02": "said earlier accounts can no longer be relied on",
    "5.01": "had a change of control", "5.02": "announced a change of directors or senior managers",
    "5.03": "changed its company rules or financial year", "5.04": "paused trading in its employee share plans",
    "5.05": "changed its code of ethics", "5.06": "stopped being a shell company", "5.07": "reported shareholder voting results",
    "5.08": "set the date for shareholder director nominations", "7.01": "shared information with investors",
    "8.01": "reported another event it considers important",
}
FORMS = {"10-Q": "filed its quarterly report", "10-K": "filed its annual report", "13D": "had a large shareholder report its stake"}
_ACCESSION = re.compile(r"^\d{10}-\d{2}-\d{6}$")


def title_for(name: str, form: str, kind: str, items: str) -> str:
    amended = " (correction to an earlier filing)" if form.endswith("/A") else ""
    if kind != "8-K":
        return f"{name} {FORMS[kind]} ({form}){amended}"
    codes = [c.strip() for c in (items or "").split(",") if c.strip() and c.strip() != "9.01"]  # 9.01 only lists attachments
    parts = list(dict.fromkeys(ITEMS.get(c, f"filed an item numbered {c}") if re.fullmatch(r"\d\.\d\d", c) else "" for c in codes))
    parts = [p for p in parts if p]
    if not parts:
        return f"{name} filed a report of a company event ({form}){amended}"
    if len(parts) > 3:
        parts = parts[:3] + [f"reported {len(parts) - 3} other matters" if len(parts) > 4 else "reported 1 other matter"]
    text = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"{name} {text} ({form}){amended}"


def parse(data: dict, share: dict, forms: dict, since: datetime) -> list[Story]:
    try:
        recent = data["filings"]["recent"]
        cols = [recent[k] for k in ("accessionNumber", "acceptanceDateTime", "form", "items")]
        cik = int(data["cik"])
    except (KeyError, TypeError, ValueError) as e:
        raise SourceError("The filings reply was not in the expected format") from e
    out = []
    for acc, accepted, form, items in zip(*cols):
        kind = forms.get(form)
        if not kind or not _ACCESSION.match(str(acc)):
            continue
        try:
            when = db.from_iso(accepted)
        except (TypeError, ValueError):
            continue
        if when < since:
            continue
        codes = clean_text(items, 200)
        out.append(Story(
            source=KEY, source_story_id=acc, title=title_for(share["name"], form, kind, codes),
            url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{acc}-index.htm",
            published_at=when, summary=f"SEC form {form}" + (f", items {codes.replace(',', ', ')}" if codes else ""),
            kind="filing", tickers={share["id"]}, categories={share["category"]}))
    return out


def just_filed(ctx: Ctx, headers: dict, forms: tuple[str, ...]) -> set[int]:
    """Company numbers in the feeds of the newest event, quarterly and yearly filings."""
    out = set()
    for form in forms:
        body = fetch(ctx, KEY, LATEST, params={"action": "getcurrent", "type": form, "count": "100", "output": "atom"}, headers=headers).text
        if "<feed" not in body[:2000]:
            raise SourceError("The feed of new filings was not in the expected format")
        out |= {int(x) for x in re.findall(r"\((\d{10})\) \((?:Filer|Subject)\)", body)}
    return out


def fetch_stories(ctx: Ctx) -> tuple[list[Story], list[str]]:
    s = ctx.source(KEY)
    contact = ctx.cfg["env"].get("SEC_CONTACT")
    headers = {"User-Agent": f"{APP_UA} {contact}" if contact else APP_UA}
    since = ctx.now() - timedelta(days=s.get("backfill_days", 45))
    stories, errors, only = [], [], None
    every = max(SWEEP, timedelta(days=1) * len(ctx.shares) / SWEEPS_A_DAY)
    row = ctx.conn.execute("SELECT value FROM settings WHERE key='edgar_sweep'").fetchone()
    if row and not ctx.cfg.get("force") and timedelta(0) <= ctx.now() - db.from_iso(json.loads(row[0])) < every:
        try:
            late = ctx.conn.execute("SELECT value FROM settings WHERE key='edgar_reports'").fetchone()
            reports = not late or not timedelta(0) <= ctx.now() - db.from_iso(json.loads(late[0])) < REPORTS
            only = just_filed(ctx, headers, ("8-K", "10-Q", "10-K") if reports else ("8-K",))
            if reports:
                ctx.notes.append(("INSERT OR REPLACE INTO settings VALUES(?,?)", [("edgar_reports", json.dumps(db.to_iso(ctx.now())))]))
        except (SourceBusy, SourceOff):
            raise
        except SourceError as e:  # the next full look still finds everything
            return [], [f"The quick check for new filings failed: {e}"]
    for share in ctx.shares:
        if not share.get("cik"):
            continue
        ciks = [share["cik"], *s.get("extra_ciks", {}).get(share["id"], [])]
        if only is not None and not only & {int(c) for c in ciks}:
            continue
        listed = False
        for cik in ciks:
            data = json_of(fetch(ctx, KEY, URL.format(cik=str(cik).zfill(10)), headers=headers))
            listed |= share["alpaca"].replace(".", "-") in (data.get("tickers") or [])
            stories += parse(data, share, s["forms"], since)
        if not listed:
            errors.append(f"{share['id']}: the SEC no longer lists this ticker under the company number in use, so new filings may be missing")
    if only is None:
        ctx.notes.append(("INSERT OR REPLACE INTO settings VALUES(?,?)", [(k, json.dumps(db.to_iso(ctx.now()))) for k in ("edgar_sweep", "edgar_reports")]))
    return stories, errors
