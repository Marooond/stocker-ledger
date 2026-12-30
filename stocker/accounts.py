"""Company accounts: read once a week from each company's own filings with the SEC, and turned into the quality and value score."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from stocker import db, filings, permissions
from stocker.adapters import edgar
from stocker.adapters.base import APP_UA, Ctx, SourceBusy, SourceError, SourceOff, check_on, fetch, json_of
from stocker.quant import quality
from stocker.quant.common import FactorScore
from stocker.quant.quality import Figure

log = logging.getLogger(__name__)
EVERY, RETRY = timedelta(days=7), timedelta(hours=6)


# ---------- fetching ----------

def _fetch_filed(ctx: Ctx, share: dict) -> None:
    contact, replies = ctx.cfg["env"].get("SEC_CONTACT"), []
    # A company that changed its SEC number has its older filings under the old one.
    ciks = [str(c).zfill(10) for c in (share["cik"], *ctx.source(edgar.KEY).get("extra_ciks", {}).get(share["id"], []))]
    for cik in ciks:
        r = fetch(ctx, edgar.KEY, filings.URL.format(cik=cik), headers={"User-Agent": f"{APP_UA} {contact}" if contact else APP_UA}, ok_statuses=(200, 404))
        if r.status_code == 200 and isinstance(data := json_of(r), dict):
            replies.append(data)
    rows, stamp = filings.read(replies, ctx.now().date(), share["category"] in ctx.cfg["shares"].get("bank_accounts", ["banks"])), db.to_iso(ctx.now())
    if not {"net_profit", "total_assets"} <= {r.item for r in rows}:
        raise SourceError("The company's filings did not give its profit and total assets")
    with ctx.conn:  # one source at a time: whatever was stored before for this share goes
        for table in ("accounts", "accounts_basis", "accounts_checks"):
            ctx.conn.execute(f"DELETE FROM {table} WHERE ticker=?", (share["id"],))
        ctx.conn.executemany("INSERT INTO accounts VALUES(?,?,?,?,?,?,?)",
                             [(share["id"], r.item, r.period, r.fact.end.isoformat(), r.fact.value, "USD", stamp) for r in rows])
        ctx.conn.executemany("INSERT INTO accounts_basis VALUES(?,?,?,?,?,?)",
                             [(share["id"], r.item, r.fact.form, r.fact.filed, ciks[0], r.fact.how) for r in rows])


def _due(ctx: Ctx, ticker: str) -> bool:
    r = ctx.conn.execute("SELECT * FROM accounts_status WHERE ticker=? AND part='figures'", (ticker,)).fetchone()
    if not r:
        return True
    if not r["error"] and not ctx.conn.execute("SELECT 1 FROM accounts_basis WHERE ticker=? LIMIT 1", (ticker,)).fetchone():
        return True  # its figures are still the ones from Yahoo, which the app used until 30 December 2026
    if ctx.now() - db.from_iso(r["tried_at"]) >= (RETRY if r["error"] else EVERY):
        return True
    # A quarterly or yearly report has arrived since: its figures are at the SEC a little later.
    newer = ctx.conn.execute("SELECT MAX(s.published_at) FROM stories s JOIN story_tickers t ON t.story_id=s.id WHERE t.ticker=? AND s.source='edgar' AND s.summary LIKE 'SEC form 10-%'", (ticker,)).fetchone()[0]
    return bool(newer and newer > r["tried_at"] and ctx.now() - db.from_iso(newer) >= timedelta(minutes=30))


def refresh_accounts(ctx: Ctx) -> dict:
    """Once a week for each share: one request to the SEC, or two where the company has had two numbers there. Problems are recorded, not raised."""
    out, in_a_row = {"fetched": 0, "errors": []}, 0
    if not (permissions.allowed(edgar.KEY, "store") and permissions.allowed(edgar.KEY, "display")):
        return out | {"errors": ["Storing and showing SEC filings is not allowed in config/sources.json"]}
    for s in ctx.shares:
        if not _due(ctx, s["id"]):
            continue
        error = None
        try:
            check_on(ctx, edgar.KEY)
            _fetch_filed(ctx, s)
            out["fetched"] += 1
            in_a_row = 0
        except (SourceBusy, SourceOff) as e:
            out["errors"].append(str(e))
            break  # nothing is recorded for this share, so it is tried again on the next pass
        except Exception as e:
            error = str(e) if isinstance(e, SourceError) else f"Unexpected problem: {type(e).__name__}"
            out["errors"].append(f"{s['id']}: {error}")
            in_a_row += 1
        with ctx.conn:
            ctx.conn.execute("INSERT OR REPLACE INTO accounts_status VALUES(?,'figures',?,?)", (s["id"], db.to_iso(ctx.now()), error))
        if in_a_row >= 4:
            break
    return out


# ---------- scoring ----------

def _latest(conn) -> dict[str, dict[str, Figure]]:
    """The newest figure for each item. The last twelve months are preferred to a full year that ended earlier or on the same day."""
    out: dict[str, dict[str, Figure]] = {}
    for r in conn.execute("SELECT * FROM accounts ORDER BY as_of, period = 'trailing'"):
        out.setdefault(r["ticker"], {})[r["item"]] = Figure(r["value"], r["as_of"], r["currency"])
    return out


def market_value(quote: dict | None, figs: dict[str, Figure], last_split: str | None) -> tuple[float | None, str | None]:
    """(price x number of shares, or None, reason). Both are in dollars."""
    n = figs.get("shares")
    if not n or n.value <= 0:
        return None, "The number of shares is not available"
    if not quote:
        return None, "No price has arrived yet"
    if last_split and last_split > n.as_of:
        return None, f"The shares were split on {last_split}, after the last count of shares, so the two cannot be combined"
    return quote["price"] * n.value, None


def _filing_list(cik: str, form: str) -> str:
    return f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={form.split('/')[0]}"


def score_all(conn, shares: dict[str, dict], quotes: dict[str, dict], today: date, cfg: dict, bank_like=("banks",)) -> dict[str, tuple[FactorScore, dict]]:
    """{ticker: (score, what the share page shows)} for every share."""
    figs, errors, basis = _latest(conn), {}, {}
    for r in conn.execute("SELECT * FROM accounts_basis"):
        basis.setdefault(r["ticker"], {})[r["item"]] = {"form": r["form"], "filed": r["filed"], "how": r["how"], "url": _filing_list(r["cik"], r["form"])}
    for r in conn.execute("SELECT ticker, error FROM accounts_status WHERE part='figures' AND error IS NOT NULL"):
        errors[r["ticker"]] = r["error"]
    fetched = dict(conn.execute("SELECT ticker, MAX(fetched_at) FROM accounts GROUP BY ticker").fetchall())
    splits = dict(conn.execute("SELECT symbol, MAX(date) FROM splits GROUP BY symbol").fetchall())
    groups: dict[str, dict[str, dict]] = {}
    values = {}
    for t, s in shares.items():
        value, why = market_value(quotes.get(t), figs.get(t, {}), splits.get(t))
        values[t] = value
        groups.setdefault(s["category"], {})[t] = quality.measures(figs.get(t, {}), value, why, s["category"] in bank_like, today, cfg)
    out = {}
    for cat, group in groups.items():
        bank = cat in bank_like
        for t in group:
            if t not in figs:
                out[t] = (FactorScore(None, f"The company accounts could not be read: {errors[t]}" if t in errors else "The company accounts have not arrived yet"), None)
                continue
            score = quality.quality_z(t, group, bank, cfg)
            f = figs[t]
            shown = [k for k in ("revenue", "operating_profit", "net_profit", "total_assets", "equity", "debt", "cash", "minorities", "shares")
                     if k in f and not (bank and k in ("operating_profit", "debt", "cash", "revenue"))]
            out[t] = (score, {
                "bank": bank, "z": score.z, "reason": score.reason, "measures": score.details["measures"], "fetched_at": fetched.get(t),
                "market_value": values[t], "market_value_currency": "USD",
                "figures": [{"key": k, "value": f[k].value, "as_of": f[k].as_of, "currency": None if k == "shares" else f[k].currency, "filing": basis.get(t, {}).get(k)} for k in shown],
                "from_filings": t in basis,
                "peers": [{"ticker": p, "name": shares[p]["name"], "values": {k: m.value for k, m in g.items()}} for p, g in group.items()]})
    return out
