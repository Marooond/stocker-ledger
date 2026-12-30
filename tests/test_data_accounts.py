import re
from datetime import date, timedelta

import httpx
import pytest

from test_data_helpers import NOW, SHARES, client, make_cfg, write_sources
from stocker import accounts, db, filings, refresh
from stocker.adapters.base import PACER
from stocker.quant import load_config
from stocker.quant.quality import Figure

CFG = load_config()
PEERS = [s["id"] for s in SHARES["shares"] if s["category"] == "pharma" and s.get("core")]
TODAY = date(2026, 12, 21)


@pytest.fixture
def conn():
    PACER.reset()
    return db.connect(":memory:")


def flow(v, start="2025-01-01", end="2025-12-31", filed="2026-02-20", form="10-K"):
    return {"start": start, "end": end, "val": v, "filed": filed, "form": form, "accn": "x", "fy": 2025, "fp": "FY"}


def balance(v, end="2026-09-30", filed="2026-10-28", form="10-Q"):
    return {"end": end, "val": v, "filed": filed, "form": form}


def twelve_months(old, now, then):
    return [flow(old), flow(now, "2026-01-01", "2026-09-30", "2026-10-28", "10-Q"), flow(then, "2025-01-01", "2025-09-30", "2026-10-28", "10-Q")]


def reply(dei=None, **tags):
    """Shaped like the SEC's reply with every figure a company has filed."""
    base = {"OperatingIncomeLoss": twelve_months(20e9, 16e9, 15e9), "NetIncomeLoss": twelve_months(12e9, 10e9, 9e9), "Revenues": twelve_months(80e9, 66e9, 60e9),
            "Assets": [balance(100e9)], "StockholdersEquity": [balance(50e9)], "LongTermDebtNoncurrent": [balance(25e9)], "LongTermDebtCurrent": [balance(5e9)],
            "CashAndCashEquivalentsAtCarryingValue": [balance(8e9)], "ShortTermInvestments": [balance(2e9)]} | tags
    shares = {"EntityCommonStockSharesOutstanding": [balance(1e9, "2026-10-20")]} if dei is None else dei
    return {"cik": 1, "entityName": "A company", "facts": {"us-gaap": {k: {"units": {"USD": v}} for k, v in base.items() if v},
                                                          "dei": {k: {"units": {"shares": v}} for k, v in shares.items()}}}


def read(bank=False, **tags):
    return {r.item: r.fact for r in filings.read([reply(**tags)], TODAY, bank)}


def run(conn, c, cfg):
    return accounts.refresh_accounts(refresh._ctx(conn, c, cfg))


# ---------- reading the filings ----------

def test_twelve_months_are_the_last_year_plus_this_one_so_far():
    got = read()
    f = got["operating_profit"]
    assert (f.value, f.end, f.form, f.filed) == (21e9, date(2026, 9, 30), "10-Q", "2026-10-28") and "OperatingIncomeLoss" in f.how and "less the same months" in f.how
    assert got["revenue"].value == 86e9 and got["net_profit"].value == 13e9
    assert read(NetIncomeLoss=[flow(12e9)])["net_profit"].value == 12e9  # just after a year end


def test_a_missing_comparison_falls_back_to_the_last_full_year():
    f = read(NetIncomeLoss=twelve_months(12e9, 10e9, 9e9)[:2])["net_profit"]
    assert (f.value, f.end) == (12e9, date(2025, 12, 31))


def test_the_latest_filing_of_a_figure_is_used():
    rows = twelve_months(12e9, 10e9, 9e9) + [flow(11e9, filed="2026-06-01", form="10-K/A")]
    assert read(NetIncomeLoss=rows)["net_profit"].value == 12e9 and read(NetIncomeLoss=rows[::-1])["net_profit"].value == 12e9


def test_an_abandoned_tag_gives_way_to_the_one_in_use():
    old = [flow(1e9, "2025-01-01", "2025-12-31")]
    got = read(Revenues=old, RevenueFromContractWithCustomerExcludingAssessedTax=twelve_months(80e9, 66e9, 60e9))["revenue"]
    assert got.value == 86e9 and got.how.startswith("RevenueFromContract")


def test_profit_before_tax_and_interest_stands_in_for_operating_profit_and_says_so():
    pre = filings.PRETAX[0]
    got = read(OperatingIncomeLoss=None, **{pre: twelve_months(10e9, 9e9, 8e9), "InterestExpense": twelve_months(1e9, 1e9, 1e9)})
    assert got["operating_profit"].value == 12e9 and "files no operating profit" in got["operating_profit"].how
    assert "operating_profit" not in read(OperatingIncomeLoss=None, **{pre: twelve_months(10e9, 9e9, 8e9)})  # interest unknown: not guessed


def test_debt_and_cash_add_up_on_one_day_and_missing_is_never_zero():
    got = read()
    assert (got["debt"].value, got["cash"].value) == (30e9, 10e9) and got["debt"].how == "LongTermDebtNoncurrent + LongTermDebtCurrent"
    assert read(DebtCurrent=[balance(7e9)])["debt"].value == 32e9  # the total for the year ahead, not added to its own part
    assert read(LongTermDebtNoncurrent=None, LongTermDebt=[balance(28e9)], CommercialPaper=[balance(1e9)])["debt"].value == 29e9
    alone = read(LongTermDebtCurrent=None)["debt"]
    assert alone.value == 25e9 and "no shorter debt was reported" in alone.how
    assert "debt" not in read(LongTermDebtNoncurrent=None, LongTermDebtCurrent=None)
    assert read(LongTermDebtCurrent=[balance(5e9, "2026-06-30")])["debt"].value == 25e9  # another day's figure is not mixed in


def test_a_bank_needs_its_preference_shares_to_give_ordinary_equity():
    assert "equity" not in read(bank=True) and read()["equity"].value == 50e9
    assert read(bank=True, PreferredStockValue=[balance(6e9)])["equity"].value == 44e9


def test_share_count_prefers_the_cover_page_unless_it_is_old():
    assert read()["shares"].value == 1e9
    r = reply(dei={"EntityCommonStockSharesOutstanding": [balance(9e9, "2025-10-20")]})
    r["facts"]["us-gaap"]["CommonStockSharesOutstanding"] = {"units": {"shares": [balance(2e9)]}}
    assert {x.item: x.fact.value for x in filings.read([r], TODAY, False)}["shares"] == 2e9


def test_old_future_and_malformed_figures_are_left_out():
    assert "total_assets" not in read(Assets=[balance(1e9, "2025-06-30")])
    bad = [balance(5e9, "2027-01-31"), {"end": "x", "val": 1}, {"val": 2}, None, balance("many"), balance(float("nan")), balance(9e9)]
    assert read(Assets=bad)["total_assets"].value == 9e9
    for junk in ({}, {"facts": None}, {"facts": {"us-gaap": None}}, {"facts": {"us-gaap": {"Assets": None}}}, {"facts": {"us-gaap": {"Assets": {"units": {"USD": None}}}}}):
        assert filings.read([junk], TODAY, False) == []


# ---------- fetching and storing ----------

def test_fetches_each_company_once_a_week(conn):
    cfg, c = make_cfg(tickers=["PFE", "XOM"]), client(lambda r: reply())
    assert run(conn, c, cfg) == {"fetched": 2, "errors": []}
    assert [r.url.path.split("/")[-1] for r in c.calls] == ["CIK0000078003.json", "CIK0002115436.json", "CIK0000034088.json"]  # Exxon's two numbers
    basis = {r["item"]: dict(r) for r in conn.execute("SELECT * FROM accounts_basis WHERE ticker='PFE'")}
    assert basis["debt"]["how"].startswith("LongTermDebtNoncurrent") and basis["debt"]["form"] == "10-Q" and basis["debt"]["cik"] == "0000078003"
    assert run(conn, c, cfg)["fetched"] == 0
    cfg["t"]["now"] = NOW + timedelta(days=8)
    assert run(conn, c, cfg)["fetched"] == 2


def test_figures_from_yahoo_are_replaced_at_once_but_only_by_a_good_reply(conn):
    conn.execute("INSERT INTO accounts VALUES('PFE','total_assets','balance','2026-09-30',1,'USD',?)", (db.to_iso(NOW),))
    conn.execute("INSERT INTO accounts_status VALUES('PFE','figures',?,NULL)", (db.to_iso(NOW),))
    cfg = make_cfg(tickers=["PFE"])
    assert run(conn, client(lambda r: reply(Assets=None)), cfg)["errors"]
    assert conn.execute("SELECT value FROM accounts").fetchall()[0][0] == 1
    cfg["t"]["now"] = NOW + timedelta(hours=7)
    assert run(conn, client(lambda r: reply()), cfg)["fetched"] == 1
    assert accounts._latest(conn)["PFE"]["total_assets"] == Figure(100e9, "2026-09-30", "USD")


def test_the_contact_goes_to_the_sec_only_if_given(conn):
    c = client(lambda r: reply())
    run(conn, c, make_cfg(tickers=["PFE"]))
    run(conn, c, make_cfg(tickers=["MRK"], env={"SEC_CONTACT": "someone@example.com"}))
    assert "@" not in c.calls[0].headers["user-agent"] and "someone@example.com" in c.calls[1].headers["user-agent"] and {r.url.host for r in c.calls} == {"data.sec.gov"}


def test_failures_are_recorded_and_old_figures_kept(conn):
    cfg = make_cfg(tickers=["PFE", "MRK"])
    run(conn, client(lambda r: reply()), cfg)
    before = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    cfg["t"]["now"] = NOW + timedelta(days=8)
    for bad in (httpx.Response(500), httpx.Response(404), {"no": 1}, [], httpx.Response(200, text="<html>")):
        out = run(conn, client(lambda r: bad), cfg)
        assert out["fetched"] == 0 and len(out["errors"]) == 2
        assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == before
        assert run(conn, client(lambda r: bad), cfg)["errors"] == []  # not hammered
        cfg["t"]["now"] += timedelta(hours=7)


def test_permission_is_needed(conn, tmp_path, monkeypatch):
    write_sources(tmp_path, monkeypatch, lambda d: d["sources"]["edgar"]["permissions"].update(may_store=False))
    c = client(lambda r: reply())
    assert "not allowed" in run(conn, c, make_cfg(tickers=["PFE"]))["errors"][0] and not c.calls


# ---------- scoring ----------

def score(conn):
    shares = {s["id"]: s for s in SHARES["shares"] if s["id"] in PEERS}
    return accounts.score_all(conn, shares, {t: {"price": 100.0, "unit": "dollars", "currency": "USD"} for t in shares}, TODAY, CFG)


def test_scores_need_five_peers_and_show_where_each_figure_came_from(conn):
    profits = {s["cik"]: i * 10e9 for i, s in enumerate((s for s in SHARES["shares"] if s["id"] in PEERS), 1)}
    run(conn, client(lambda r: reply(OperatingIncomeLoss=[flow(profits[re.search(r"\d{10}", str(r.url))[0]])])), make_cfg(tickers=PEERS))
    got = score(conn)
    zs = [got[t][0].z for t in PEERS]
    assert zs == sorted(zs) and sum(zs) == pytest.approx(0)
    m, page = got[PEERS[-1]][1]["measures"][0], got[PEERS[-1]][1]
    assert (m["value"], m["rank"], m["of"]) == (0.6, 6, 6) and page["from_filings"] and page["market_value"] == 100e9
    f = next(x for x in page["figures"] if x["key"] == "total_assets")["filing"]
    assert f["form"] == "10-Q" and f["how"] == "Assets" and f["url"].startswith("https://www.sec.gov/")
    conn.execute("DELETE FROM accounts WHERE ticker=?", (PEERS[0],))
    got = score(conn)
    assert got[PEERS[-1]][0].z is None and got[PEERS[0]][1] is None and "not arrived" in got[PEERS[0]][0].reason


def test_market_value_needs_a_price_and_a_share_count_from_after_the_last_split():
    figs, q = {"shares": Figure(2e9, "2026-06-30", "USD")}, {"price": 50.0}
    assert accounts.market_value(q, figs, None) == (100e9, None)
    assert "split" in accounts.market_value(q, figs, "2026-07-10")[1] and accounts.market_value(q, figs, "2026-05-10")[0]
    assert accounts.market_value(None, figs, None)[0] is None and accounts.market_value(q, {}, None)[0] is None


def test_every_share_is_set_up_properly():
    s, old = SHARES["shares"], SHARES["former"]
    assert len({x["id"] for x in (*s, *old)}) == len(s) + len(old) and len({x["cik"] for x in s}) == len(s) >= 50
    for cat in SHARES["categories"]:
        assert sum(x["category"] == cat for x in s) >= 6, cat  # five peers and the share itself
    for x in s:
        assert x["category"] in SHARES["categories"] and (x["aliases"] or x["context_names"]) and x["market"] == "US" and x["alpaca"] and re.fullmatch(r"\d{10}", x["cik"])
    from stocker.adapters.text import _TOPICS
    from stocker.quant import load_geo
    assert set(SHARES["categories"]) == set(load_geo()["exposures"]) == set(_TOPICS) - {"world", "economy"}
