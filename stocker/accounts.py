"""Company accounts: fetched weekly, checked against official US filings, and turned into the quality and value score.

Yahoo gives the same set of figures for every company, which a fair ranking needs, but it is not an official source. So three
of the figures (yearly profit, shareholders' equity, total assets) are compared with the numbers the company itself filed
with the SEC, wherever it files there. A figure that disagrees is shown and is not used.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from urllib.parse import quote as urlquote

from stocker import db, permissions
from stocker.adapters import edgar, yahoo
from stocker.adapters.base import APP_UA, BROWSER_UA, Ctx, SourceBusy, SourceError, SourceOff, check_on, fetch, json_of
from stocker.quant import quality
from stocker.quant.common import FactorScore, is_num
from stocker.quant.quality import Figure

log = logging.getLogger(__name__)
URL = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
OFFICIAL_URL = "https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/{taxonomy}/{tag}.json"
EVERY, RETRY = timedelta(days=7), timedelta(hours=6)
TOLERANCE = 0.01  # figures within 1% count as the same
CHECK_AGE = timedelta(days=460)  # an older official figure says nothing about the ones in use
CURRENCIES = {"USD", "GBP", "EUR"}

# our name: (Yahoo's name, periods to ask for). "trailing" is the last twelve months.
ITEMS = {
    "operating_profit": ("OperatingIncome", ("trailing", "annual")), "net_profit": ("NetIncomeCommonStockholders", ("trailing", "annual")),
    "reported_profit": ("NetIncome", ("annual",)), "revenue": ("OperatingRevenue", ("trailing", "annual")),
    "total_assets": ("TotalAssets", ("quarterly", "annual")), "equity": ("CommonStockEquity", ("quarterly", "annual")),
    "all_equity": ("StockholdersEquity", ("quarterly", "annual")), "debt": ("TotalDebt", ("quarterly", "annual")),
    "cash": ("CashCashEquivalentsAndShortTermInvestments", ("quarterly", "annual")), "minorities": ("MinorityInterest", ("quarterly", "annual")),
    "shares": ("OrdinarySharesNumber", ("quarterly", "annual")),
}
_TYPES = {period + name: (item, "balance" if period in ("quarterly", "annual") and "trailing" not in periods and item != "reported_profit" else period)
          for item, (name, periods) in ITEMS.items() for period in periods}
# our name: (tag under US rules, tag under international rules)
OFFICIAL = {"reported_profit": ("NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent"),
            "all_equity": ("StockholdersEquity", "EquityAttributableToOwnersOfParent"), "total_assets": ("Assets", "Assets")}
# A failed check on the left makes the figures on the right unusable.
AFFECTS = {"reported_profit": ("net_profit",), "all_equity": ("equity",), "total_assets": ("total_assets",)}


# ---------- fetching ----------

def parse(data: dict) -> list[tuple[str, str, str, float, str]]:
    """[(item, period, as_of, value, currency)]. Anything malformed is left out."""
    try:
        results = data["timeseries"]["result"]
    except (KeyError, TypeError) as e:
        raise SourceError("The accounts reply was not in the expected format") from e
    out = []
    for r in results or []:
        for key, (item, period) in _TYPES.items():
            for x in r.get(key) or []:
                try:
                    value, currency, day = x["reportedValue"]["raw"], x["currencyCode"], date.fromisoformat(x["asOfDate"]).isoformat()
                except (KeyError, TypeError, ValueError):
                    continue
                if is_num(value) and currency in CURRENCIES:
                    out.append((item, period, day, float(value), currency))
    if not out:
        raise SourceError("No accounts came back")
    return out


def _fetch_figures(ctx: Ctx, share: dict) -> None:
    now = ctx.now()
    r = fetch(ctx, yahoo.KEY, URL + urlquote(share["yahoo"], safe=""), headers={"User-Agent": BROWSER_UA},
              params={"symbol": share["yahoo"], "type": ",".join(_TYPES), "period1": int((now - timedelta(days=5 * 366)).timestamp()), "period2": int(now.timestamp())})
    rows, stamp = parse(json_of(r)), db.to_iso(now)
    with ctx.conn:
        # Restated figures replace the old ones. Newer periods already stored stay, because some of Yahoo's servers lag a quarter behind.
        ctx.conn.executemany("INSERT OR REPLACE INTO accounts VALUES(?,?,?,?,?,?,?)", [(share["id"], *x, stamp) for x in rows])


def official_figures(data: dict, item: str, currency: str) -> list[dict]:
    """Filed values for one tag, keeping only full years for profit."""
    out = []
    for x in (data.get("units") or {}).get(currency) or []:
        try:
            end = date.fromisoformat(x["end"])
            if item == "reported_profit" and not 350 <= (end - date.fromisoformat(x["start"])).days <= 380:
                continue
            if is_num(x["val"]):
                out.append({"end": end, "value": float(x["val"]), "filed": date.fromisoformat(x["filed"]).isoformat(), "form": str(x["form"])[:12]})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def compare(ours: list[tuple[str, float]], official: list[dict], today: date) -> dict | None:
    """The newest of our figures that has an official one. Yahoo rounds period ends to the end of the month, so a week either way is the same period.
    Later filings may restate a figure, so agreeing with any filing for that period is enough."""
    for day, value in sorted(ours, reverse=True):
        if today - date.fromisoformat(day) > CHECK_AGE:
            break
        same = [o for o in official if abs((o["end"] - date.fromisoformat(day)).days) <= 7]
        if same:
            best = min(same, key=lambda o: (abs(o["value"] - value), o["filed"]))
            return {"as_of": day, "ours": value, "official": best["value"], "filed": best["filed"], "form": best["form"],
                    "ok": abs(best["value"] - value) <= TOLERANCE * abs(best["value"])}
    return None


def _check_official(ctx: Ctx, share: dict) -> None:
    first = share.get("cik") or share.get("sec_accounts")
    if not first:
        return
    ciks = [first, *ctx.source(edgar.KEY).get("extra_ciks", {}).get(share["id"], [])]
    us = bool(share.get("cik"))
    contact = ctx.cfg["env"].get("SEC_CONTACT")
    rows = []
    for item, tags in OFFICIAL.items():
        ours = ctx.conn.execute("SELECT as_of, value, currency FROM accounts WHERE ticker=? AND item=?", (share["id"], item)).fetchall()
        if not ours:
            continue
        currency, found = max(ours, key=lambda r: r["as_of"])["currency"], []
        for cik in ciks:
            r = fetch(ctx, edgar.KEY, OFFICIAL_URL.format(cik=str(cik).zfill(10), taxonomy="us-gaap" if us else "ifrs-full", tag=tags[0 if us else 1]),
                      headers={"User-Agent": f"{APP_UA} {contact}" if contact else APP_UA}, ok_statuses=(200, 404))
            if r.status_code == 200:
                found += official_figures(json_of(r), item, currency)
        if c := compare([(r["as_of"], r["value"]) for r in ours if r["currency"] == currency], found, ctx.now().date()):
            rows.append((share["id"], item, c["as_of"], c["ours"], c["official"], currency, c["form"], c["filed"], str(first).zfill(10), int(c["ok"])))
    with ctx.conn:
        ctx.conn.execute("DELETE FROM accounts_checks WHERE ticker=?", (share["id"],))
        ctx.conn.executemany("INSERT INTO accounts_checks VALUES(?,?,?,?,?,?,?,?,?,?)", rows)


def _due(ctx: Ctx, ticker: str, part: str) -> bool:
    r = ctx.conn.execute("SELECT * FROM accounts_status WHERE ticker=? AND part=?", (ticker, part)).fetchone()
    if not r:
        return True
    return ctx.now() - db.from_iso(r["tried_at"]) >= (RETRY if r["error"] else EVERY)


def refresh_accounts(ctx: Ctx) -> dict:
    """Once a week for each share: one request to Yahoo and, where the company files in the US, three to the SEC. Problems are recorded, not raised."""
    out = {"fetched": 0, "checked": 0, "errors": []}
    for part, source, fn, count in (("figures", yahoo.KEY, _fetch_figures, "fetched"), ("official", edgar.KEY, _check_official, "checked")):
        if not (permissions.allowed(source, "store") and permissions.allowed(source, "display")):
            out["errors"].append(f"{source}: storing and showing this source is not allowed in config/sources.json")
            continue
        in_a_row = 0
        for s in ctx.shares:
            if not _due(ctx, s["id"], part):
                continue
            error = None
            try:
                check_on(ctx, source)
                fn(ctx, s)
                out[count] += 1
                in_a_row = 0
            except (SourceBusy, SourceOff) as e:
                out["errors"].append(f"{source}: {e}")
                break  # nothing is recorded for this share, so it is tried again on the next pass
            except Exception as e:
                error = str(e) if isinstance(e, SourceError) else f"Unexpected problem: {type(e).__name__}"
                out["errors"].append(f"{s['id']} {part}: {error}")
                in_a_row += 1
            with ctx.conn:
                ctx.conn.execute("INSERT OR REPLACE INTO accounts_status VALUES(?,?,?,?)", (s["id"], part, db.to_iso(ctx.now()), error))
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


def market_value(share: dict, quote: dict | None, figs: dict[str, Figure], usd_per: dict[str, float], last_split: str | None) -> tuple[float | None, str | None]:
    """(price x number of shares in the currency of the accounts, or None, reason)."""
    n, to = figs.get("shares"), next((f.currency for k, f in figs.items() if k in ("operating_profit", "net_profit")), None)
    if not n or n.value <= 0 or not to:
        return None, "The number of shares is not available"
    if not quote:
        return None, "No price has arrived yet"
    if last_split and last_split > n.as_of:
        return None, f"The shares were split on {last_split}, after the last count of shares, so the two cannot be combined"
    price = quote["price"] * (0.01 if quote["unit"] == "pence" else 1)
    if quote["currency"] != to:
        if not (usd_per.get(quote["currency"]) and usd_per.get(to)):
            return None, "The exchange rate is not available"
        price *= usd_per[quote["currency"]] / usd_per[to]
    return price * n.value, None


def score_all(conn, shares: dict[str, dict], quotes: dict[str, dict], usd_per: dict[str, float], today: date, cfg: dict) -> dict[str, tuple[FactorScore, dict]]:
    """{ticker: (score, what the share page shows)} for every share."""
    figs, checks, errors = _latest(conn), {}, {}
    for r in conn.execute("SELECT * FROM accounts_checks"):
        checks.setdefault(r["ticker"], []).append(dict(r))
    for r in conn.execute("SELECT ticker, error FROM accounts_status WHERE part='figures' AND error IS NOT NULL"):
        errors[r["ticker"]] = r["error"]
    fetched = dict(conn.execute("SELECT ticker, MAX(fetched_at) FROM accounts GROUP BY ticker").fetchall())
    splits = dict(conn.execute("SELECT symbol, MAX(date) FROM splits GROUP BY symbol").fetchall())
    groups: dict[str, dict[str, dict]] = {}
    values = {}
    for t, s in shares.items():
        mine = dict(figs.get(t, {}))
        for c in checks.get(t, []):
            if not c["ok"]:
                for k in AFFECTS[c["item"]]:
                    mine.pop(k, None)
        value, why = market_value(s, quotes.get(t), figs.get(t, {}), usd_per, splits.get(t))
        values[t] = value
        groups.setdefault(s["category"], {})[t] = quality.measures(mine, value, why, s["category"] == "banks", today, cfg)
    out = {}
    for cat, group in groups.items():
        bank = cat == "banks"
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
                "market_value": values[t], "market_value_currency": next((f[k].currency for k in ("operating_profit", "net_profit") if k in f), None),
                "figures": [{"key": k, "value": f[k].value, "as_of": f[k].as_of, "currency": None if k == "shares" else f[k].currency} for k in shown],
                "peers": [{"ticker": p, "name": shares[p]["name"], "values": {k: m.value for k, m in g.items()}} for p, g in group.items()],
                "checks": [{k: c[k] for k in ("item", "as_of", "ours", "official", "currency", "form", "filed")} | {
                    "ok": bool(c["ok"]), "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={c['cik']}&type={c['form'].split('/')[0]}"} for c in checks.get(t, [])],
                "files_in_us": bool(shares[t].get("cik") or shares[t].get("sec_accounts"))})
    return out
