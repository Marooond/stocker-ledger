import re
from datetime import date, timedelta

import httpx
import pytest

from test_data_helpers import NOW, SHARES, client, make_cfg, write_sources
from stocker import accounts, db, refresh
from stocker.adapters.base import PACER
from stocker.quant import load_config
from stocker.quant.quality import Figure

CFG = load_config()
PEERS = ["AZN", "GSK", "LLY", "PFE", "MRK", "JNJ"]


@pytest.fixture
def conn():
    PACER.reset()
    return db.connect(":memory:")


def point(v, day="2026-09-30", cur="USD"):
    return {"asOfDate": day, "periodType": "12M", "currencyCode": cur, "reportedValue": {"raw": v, "fmt": str(v)}}


def yahoo_reply(profit=20e9, assets=100e9, cur="USD", **replace):
    items = {"trailingOperatingIncome": [point(profit, cur=cur)], "annualOperatingIncome": [point(1, "2025-12-31", cur)],
             "trailingNetIncomeCommonStockholders": [point(15e9, cur=cur)], "annualNetIncome": [None, point(12e9, "2025-12-31", cur)],
             "quarterlyTotalAssets": [point(assets, cur=cur)], "annualTotalAssets": [point(90e9, "2025-12-31", cur)],
             "quarterlyStockholdersEquity": [point(50e9, cur=cur)], "quarterlyCommonStockEquity": [point(50e9, cur=cur)], "quarterlyTotalDebt": [point(30e9, cur=cur)],
             "quarterlyCashCashEquivalentsAndShortTermInvestments": [point(10e9, cur=cur)], "quarterlyOrdinarySharesNumber": [point(1e9, cur=cur)]} | replace
    return {"timeseries": {"result": [{"meta": {"type": [k]}, "timestamp": [1], k: v} for k, v in items.items()], "error": None}}


def sec_reply(url, cur="USD", profit=12e9, assets=100e9):
    if "NetIncomeLoss" in url or "ProfitLoss" in url:
        rows = [{"start": "2025-01-01", "end": "2025-12-31", "val": profit, "filed": "2026-02-20", "form": "10-K"},
                {"start": "2025-10-01", "end": "2025-12-31", "val": 3e9, "filed": "2026-02-20", "form": "10-K"}]
    elif "Assets" in url:
        rows = [{"end": "2026-09-27", "val": assets, "filed": "2026-10-30", "form": "10-Q"}]
    else:
        rows = [{"end": "2026-09-30", "val": 50e9, "filed": "2026-10-30", "form": "10-Q"}]
    return {"units": {cur: rows}}


def handler(r, **k):
    url = str(r.url)
    return sec_reply(url, **k) if "sec.gov" in url else yahoo_reply()


def run(conn, c, cfg):
    return accounts.refresh_accounts(refresh._ctx(conn, c, cfg))


def test_fetches_once_a_week_and_checks_against_the_official_figures(conn):
    cfg, c = make_cfg(tickers=["PFE", "AZN", "GLEN"]), client(handler)
    out = run(conn, c, cfg)
    assert out == {"fetched": 3, "checked": 3, "errors": []}
    urls = [str(r.url) for r in c.calls]
    assert len(urls) == 3 + 3 + 3  # Glencore does not file with the SEC
    assert any("/us-gaap/NetIncomeLoss" in u and "0000078003" in u for u in urls) and any("/ifrs-full/ProfitLossAttributableToOwnersOfParent" in u for u in urls)
    checks = {r["item"]: dict(r) for r in conn.execute("SELECT * FROM accounts_checks WHERE ticker='PFE'")}
    assert checks["reported_profit"]["official"] == 12e9  # the full year, not the quarter ending on the same day
    assert all(x["ok"] for x in checks.values()) and checks["total_assets"]["as_of"] == "2026-09-30"
    run(conn, c, cfg)
    assert len(c.calls) == 9
    cfg["t"]["now"] = NOW + timedelta(days=8)
    run(conn, c, cfg)
    assert len(c.calls) == 18


def test_no_personal_details_are_sent(conn):
    c = client(handler)
    run(conn, c, make_cfg(tickers=["PFE"]))
    assert all("@" not in r.headers["user-agent"] for r in c.calls)


def test_a_figure_that_disagrees_with_the_filing_is_not_used(conn):
    run(conn, client(lambda r: handler(r, assets=150e9 if "0000078003" in str(r.url) else 100e9)), make_cfg(tickers=PEERS))
    got = score(conn)
    assert got["PFE"][1]["checks"] and not all(c["ok"] for c in got["PFE"][1]["checks"])
    m = {x["key"]: x for x in got["PFE"][1]["measures"]}
    assert m["profit"]["value"] is None and "total assets" in m["profit"]["reason"]
    assert got["PFE"][0].z is None  # only the price measure is left


def score(conn, quotes=None, **k):
    shares = {s["id"]: s for s in SHARES["shares"] if s["id"] in PEERS}
    quotes = quotes or {t: {"price": 100.0, "unit": "dollars", "currency": "USD"} for t in shares}
    return accounts.score_all(conn, shares, quotes, k.get("fx", {"USD": 1.0, "GBP": 1.25}), date(2026, 12, 21), CFG)


def test_scores_use_the_last_twelve_months_and_need_five_peers(conn):
    profits = dict(zip(PEERS, (10e9, 20e9, 30e9, 40e9, 50e9, 60e9)))
    ids = {s["yahoo"]: s["id"] for s in SHARES["shares"]}
    run(conn, client(lambda r: sec_reply(str(r.url)) if "sec.gov" in str(r.url) else yahoo_reply(profits[ids[r.url.params["symbol"]]])), make_cfg(tickers=PEERS))
    got = score(conn)
    zs = [got[t][0].z for t in PEERS]
    assert zs == sorted(zs) and sum(zs) == pytest.approx(0)
    m = got["JNJ"][1]["measures"][0]
    assert (m["value"], m["rank"], m["of"]) == (0.6, 6, 6)
    conn.execute("DELETE FROM accounts WHERE ticker='AZN'")
    got = score(conn)
    assert got["JNJ"][0].z is None and got["AZN"][1] is None and "not arrived" in got["AZN"][0].reason


def test_market_value_handles_pence_currencies_and_splits():
    figs = {"shares": Figure(2e9, "2026-06-30", "USD"), "operating_profit": Figure(1, "2026-06-30", "USD")}
    q = {"price": 5000.0, "unit": "pence", "currency": "GBP"}
    assert accounts.market_value({}, q, figs, {"USD": 1.0, "GBP": 1.25}, None) == (pytest.approx(50 * 2e9 * 1.25), None)
    assert "exchange rate" in accounts.market_value({}, q, figs, {"USD": 1.0}, None)[1]
    assert "split" in accounts.market_value({}, q, figs, {"USD": 1.0, "GBP": 1.25}, "2026-07-10")[1]
    assert accounts.market_value({}, q, figs, {"USD": 1.0, "GBP": 1.25}, "2026-05-10")[0]
    euro = figs | {"operating_profit": Figure(1, "2026-06-30", "EUR")}
    assert accounts.market_value({}, q, euro, {"USD": 1.0, "GBP": 1.25, "EUR": 1.0}, None)[0] == pytest.approx(125e9)
    assert accounts.market_value({}, None, figs, {}, None)[0] is None


def test_compare_takes_the_newest_recent_match():
    today, off = date(2026, 12, 21), lambda end, v, filed="2026-02-01": {"end": date.fromisoformat(end), "value": v, "filed": filed, "form": "10-K"}
    assert accounts.compare([("2022-12-31", 5.0)], [off("2022-12-31", 9.0)], today) is None  # too old to say anything
    c = accounts.compare([("2025-12-31", 100.0), ("2026-09-30", 70.0)], [off("2025-12-28", 100.5), off("2025-12-28", 90.0)], today)
    assert c["ok"] and c["as_of"] == "2025-12-31" and c["official"] == 100.5  # a week's rounding, and one of two filings agrees
    assert not accounts.compare([("2025-12-31", 100.0)], [off("2025-12-31", 90.0)], today)["ok"]


def test_failures_are_recorded_and_old_figures_kept(conn):
    cfg = make_cfg(tickers=["GLEN", "RR"])
    run(conn, client(handler), cfg)
    before = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    cfg["t"]["now"] = NOW + timedelta(days=8)
    for bad in (httpx.Response(500), {"timeseries": {"result": []}}, {"no": 1}, httpx.Response(200, text="<html>")):
        out = run(conn, client(lambda r: bad), cfg)
        assert out["fetched"] == 0 and len(out["errors"]) == 2
        assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == before
        assert run(conn, client(lambda r: bad), cfg)["errors"] == []  # not hammered
        cfg["t"]["now"] += timedelta(hours=7)


def test_an_older_reply_never_removes_a_newer_quarter(conn):
    cfg = make_cfg(tickers=["GLEN"])
    run(conn, client(handler), cfg)
    cfg["t"]["now"] = NOW + timedelta(days=8)
    run(conn, client(lambda r: yahoo_reply(quarterlyTotalAssets=[point(80e9, "2026-06-30")])), cfg)
    assert accounts._latest(conn)["GLEN"]["total_assets"] == Figure(100e9, "2026-09-30", "USD")


def test_malformed_points_and_unknown_currencies_are_left_out():
    rows = accounts.parse(yahoo_reply(trailingOperatingIncome=[point(float("nan")), point(5, "not a date"), {"x": 1}, point(7, cur="JPY"), point(8, "2026-06-30")]))
    assert [r[3] for r in rows if r[0] == "operating_profit" and r[1] == "trailing"] == [8.0]


def test_permission_is_needed(conn, tmp_path, monkeypatch):
    write_sources(tmp_path, monkeypatch, lambda d: d["sources"]["yahoo"]["permissions"].update(may_store=False))
    c = client(handler)
    out = run(conn, c, make_cfg(tickers=["GLEN"]))
    assert not c.calls and "not allowed" in out["errors"][0]


def test_every_share_is_set_up_properly():
    s = SHARES["shares"]
    assert len({x["id"] for x in s}) == len({x["yahoo"] for x in s}) == len(s) >= 50
    for cat in SHARES["categories"]:
        assert sum(x["category"] == cat for x in s) >= 6, cat  # five peers and the share itself
    for x in s:
        assert x["category"] in SHARES["categories"] and x["aliases"]
        assert (x["market"] == "US") == bool(x.get("cik")) == ("alpaca" in x) and x["yahoo"].endswith(".L") == (x["market"] == "UK")
        assert re.fullmatch(r"\d{10}", x.get("cik") or x.get("sec_accounts") or "0" * 10)
    from stocker.adapters.text import _TOPICS
    from stocker.quant import load_geo
    assert set(SHARES["categories"]) == set(load_geo()["exposures"]) == set(_TOPICS) - {"world", "economy"}
