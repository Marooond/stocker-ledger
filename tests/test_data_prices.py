import json
import math
import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from test_data_helpers import KEYS, NOW, SHARES, bars, client, days, make_cfg, snapshot, status, write_sources
from stocker import db, refresh
from stocker.adapters import alpaca, official
from stocker.adapters.base import PACER, Ctx, SourceError

FUNDS = {"BNO": "BRENT", "CPER": "COPPER", "GLD": "GOLD"}


@pytest.fixture
def conn():
    PACER.reset()
    return db.connect(":memory:")


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def rows(conn, sym):
    return conn.execute("SELECT * FROM prices_daily WHERE symbol=? ORDER BY date", (sym,)).fetchall()


def quote(conn, sym):
    return conn.execute("SELECT * FROM quotes WHERE symbol=?", (sym,)).fetchone()


def cfg_for(*tickers, now=NOW, only=("alpaca",), **k):
    return make_cfg(now=now, tickers=list(tickers) or None, only=list(only), env=KEYS, **k)


def yahoo_rows(conn, symbol, closes, unit="dollars", currency="USD"):
    conn.executemany("INSERT INTO prices_daily VALUES(?,?,?,?,?,?,?,?,?)", [(symbol, d, c, c, 1, currency, unit, "yahoo", db.to_iso(NOW)) for d, c in closes.items()])
    conn.commit()


def test_history_comes_for_every_share_at_once_with_both_kinds_of_close(conn):
    d = days("US", "2026-12-21", 5)
    c = client(bars({s["alpaca"]: dict(zip(d, [10, 11, 12, 13, 14])) for s in SHARES["shares"]}, dividends=0.9))
    out = refresh.refresh_prices(conn, c, cfg_for())
    n = len(SHARES["shares"])
    assert out == {"ok": True, "history": n, "quotes": 0, "errors": []} and len(c.calls) == 3 * math.ceil(n / 100)  # three kinds of request, each for 100 shares at a time
    r = rows(conn, "NVDA")[-1]
    assert (r["close"], r["adj_close"], r["unit"], r["currency"], r["source"]) == (14, pytest.approx(12.6), "dollars", "USD", "alpaca")
    q = quote(conn, "NVDA")
    assert (q["price"], q["prev_close"], q["delay_label"], q["price_time"]) == (14, 13, "End of day", "2026-12-21T21:00:00Z")
    assert all(x.headers["APCA-API-KEY-ID"] == "k" and x.url.params["feed"] == "sip" for x in c.calls)


def test_long_replies_are_read_page_by_page(conn):
    d = days("US", "2026-12-21", 5)
    c = client(bars({t: dict(zip(d, [1, 2, 3, 4, 5])) for t in ("NVDA", "AMD")}, per_page=3))
    refresh.refresh_prices(conn, c, cfg_for("NVDA", "AMD"))
    assert len(c.calls) == 12 and [len(rows(conn, t)) for t in ("NVDA", "AMD")] == [5, 5]


def test_unfinished_and_impossible_days_are_left_out(conn):
    d = days("US", "2026-12-21", 4)
    reply = bars({"NVDA": dict(zip([*d, "2026-12-19"], [10, 11, 12, 13, 99]))})  # the 19th is a Saturday

    def handler(r):
        return {"NVDA": snapshot(13.2, "2026-12-21T18:14:00Z")} if r.url.path.endswith("snapshots") else reply(r)
    refresh.refresh_prices(conn, client(handler), cfg_for("NVDA", now=utc(2026, 12, 21, 18, 15)))
    assert [r["date"] for r in rows(conn, "NVDA")] == d[:3]
    q = quote(conn, "NVDA")
    assert (q["price"], q["prev_close"], q["delay_label"]) == (13.2, 12, "Live (IEX only)")


def test_the_close_is_asked_for_twenty_minutes_after_the_market_shuts(conn):
    d = days("US", "2026-12-21", 3)
    c, cfg = client(bars({"NVDA": dict(zip(d, [1, 2, 3]))})), cfg_for("NVDA", now=utc(2026, 12, 21, 21, 10))
    refresh.refresh_prices(conn, c, cfg)
    assert rows(conn, "NVDA")[-1]["date"] == d[1] and all(db.from_iso(x.url.params["end"]) <= utc(2026, 12, 21, 20, 54) for x in c.calls)
    cfg["t"]["now"] = utc(2026, 12, 21, 21, 21)
    refresh.refresh_prices(conn, c, cfg)
    assert rows(conn, "NVDA")[-1]["date"] == d[2] and len(c.calls) == 6
    cfg["t"]["now"] = utc(2026, 12, 22, 6)
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 6  # nothing new can have come


def test_live_price_uses_the_full_market_close_before_it(conn):
    d = days("US", "2026-12-18", 3)
    reply = bars({"NVDA": dict(zip(d, [3.0, 3.1, 3.2]))})

    def handler(r):
        return {"NVDA": snapshot(3.3, "2026-12-21T15:59:58.123456789Z", ("2026-12-18", 3.1))} if r.url.path.endswith("snapshots") else reply(r)
    cfg = cfg_for("NVDA", now=utc(2026, 12, 21, 16, 0))
    assert refresh.refresh_prices(conn, client(handler), cfg)["errors"] == []
    q = quote(conn, "NVDA")
    assert (q["price"], q["prev_close"], q["delay_label"], q["source"]) == (3.3, 3.2, "Live (IEX only)", "alpaca")
    cfg["t"]["now"] += timedelta(seconds=3)
    c = client(lambda r: {"NVDA": snapshot(3.0, "2026-12-21T15:00:00Z")})
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 1 and quote(conn, "NVDA")["price"] == 3.3  # an older trade never replaces a newer one


def test_split_restates_all_history(conn):
    d = days("US", "2026-12-21", 6)
    cfg = cfg_for("NVDA", now=utc(2026, 12, 18, 22, 0))
    refresh.refresh_prices(conn, client(bars({"NVDA": dict(zip(d[:5], [1000, 1010, 1020, 1030, 1040]))})), cfg)
    cfg["t"]["now"] = NOW
    out = refresh.refresh_prices(conn, client(bars({"NVDA": dict(zip(d, [100, 101, 102, 103, 104, 105]))}, split={"NVDA": (d[5], 10)})), cfg)
    assert out["errors"] == [] and [r["close"] for r in rows(conn, "NVDA")] == [100, 101, 102, 103, 104, 105]
    assert [tuple(r) for r in conn.execute("SELECT * FROM splits")] == [("NVDA", d[5], "10:1")]


def test_splits_are_told_from_the_two_kinds_of_close():
    def series(*x):
        return {f"d{i}": (0, 0, 0, v, 0) for i, v in enumerate(x)}
    assert alpaca.splits_in(series(100, 100, 25, 26), series(25, 25, 25, 26)) == [("d2", "4:1")]
    assert alpaca.splits_in(series(1, 1, 10), series(10, 10, 10)) == [("d2", "1:10")]
    assert alpaca.splits_in(series(100, 100.1, 101), series(100, 100, 101)) == []


def test_a_price_five_times_out_is_refused(conn):
    d = days("US", "2026-12-21", 6)
    cfg = cfg_for("NVDA", now=utc(2026, 12, 18, 22, 0))
    refresh.refresh_prices(conn, client(bars({"NVDA": dict(zip(d[:5], [130.0] * 5))})), cfg)
    cfg["t"]["now"] = NOW
    out = refresh.refresh_prices(conn, client(bars({"NVDA": dict(zip(d, [1.3] * 6))})), cfg)
    assert "does not fit" in out["errors"][0] and quote(conn, "NVDA")["price"] == 130 == rows(conn, "NVDA")[-1]["close"]


def test_a_reply_missing_most_days_does_not_replace_the_history(conn):
    d = days("US", "2026-12-21", 11)
    cfg = cfg_for("NVDA", now=utc(2026, 12, 18, 22, 0))
    refresh.refresh_prices(conn, client(bars({"NVDA": dict.fromkeys(d[:10], 5.0)})), cfg)
    cfg["t"]["now"] = NOW
    out = refresh.refresh_prices(conn, client(bars({"NVDA": dict.fromkeys(d[-3:], 5.0)})), cfg)
    assert "kept the old ones" in out["errors"][0] and len(rows(conn, "NVDA")) == 10


def test_figures_from_yahoo_are_replaced_at_the_first_chance(conn):
    d = days("US", "2026-12-21", 5)
    yahoo_rows(conn, "NVDA", dict.fromkeys(d, 13.0))
    yahoo_rows(conn, "BRENT", dict.fromkeys(d, 500.0))  # a barrel, where the fund is about 30 dollars
    conn.execute("INSERT INTO quotes VALUES('BRENT',500,500,'USD','dollars','2026-12-21T21:30:00Z','2026-12-21T21:30:00Z','yahoo','Delayed')")
    c = client(bars({"NVDA": dict.fromkeys(d, 13.1), **{f: dict.fromkeys(d, 30.0) for f in (*FUNDS, "SPY")}}))
    out = refresh.refresh_prices(conn, c, cfg_for("NVDA", benchmarks=True))
    assert out["errors"] == [] and out["history"] == 5
    assert {r[0] for r in conn.execute("SELECT DISTINCT source FROM prices_daily")} == {"alpaca"}
    assert rows(conn, "BRENT")[-1]["close"] == 30 == quote(conn, "BRENT")["price"]


@pytest.mark.parametrize("reply", [{"bars": None}, {"nonsense": 1}, [], httpx.Response(200, text="<html>"), httpx.Response(500)])
def test_broken_replies_are_recorded_not_raised(conn, reply):
    out = refresh.refresh_prices(conn, client(lambda r: reply), cfg_for("NVDA"))
    assert out["errors"] and rows(conn, "NVDA") == [] and status(conn, "alpaca")["last_error"]


def test_a_failing_history_is_not_asked_for_every_few_seconds(conn):
    cfg, c = cfg_for("NVDA"), client(lambda r: httpx.Response(500))
    for _ in range(5):
        refresh.refresh_prices(conn, c, cfg)
        cfg["t"]["now"] += timedelta(seconds=3)
        cfg["t"]["mono"] += 3
    assert len(c.calls) == 1
    cfg["t"]["now"] += timedelta(minutes=6)
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 2


def test_source_down_or_off_is_reported_and_old_prices_kept(conn):
    d = days("US", "2026-12-21", 3)
    refresh.refresh_prices(conn, client(bars({"NVDA": dict(zip(d, [1, 2, 3]))})), cfg_for("NVDA"))

    def down(r):
        raise httpx.ConnectError("no network")
    out = refresh.refresh_prices(conn, client(down), cfg_for("NVDA", now=NOW + timedelta(days=1)))
    assert "Could not reach" in status(conn, "alpaca")["last_error"] and out["errors"] and not out["ok"]
    c = client(down)
    assert refresh.refresh_prices(conn, c, cfg_for("NVDA", only=()))["ok"] is False
    assert c.calls == [] and status(conn, "alpaca")["enabled"] == 0 and "Switched off" in status(conn, "alpaca")["last_error"]
    assert quote(conn, "NVDA")["price"] == 3


def test_slow_down_reply_stops_the_round(conn):
    c = client(lambda r: httpx.Response(429))
    refresh.refresh_prices(conn, c, cfg_for())
    assert len(c.calls) == 1 and "slow down" in status(conn, "alpaca")["last_error"]


def test_daily_limit_is_enforced(conn):
    cfg = cfg_for("NVDA")
    cfg["sources"]["sources"]["alpaca"]["daily_limit"] = 2
    c = client(bars({"NVDA": dict(zip(days("US", "2026-12-21", 3), [1, 2, 3]))}))
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 2 and "Daily limit" in status(conn, "alpaca")["last_error"]


def test_a_whole_day_open_stays_under_the_daily_limit():
    s = make_cfg()["sources"]["sources"]["alpaca"]
    assert 6.5 * 3600 / 3 + 86400 / 15 * 4 + 50 < s["daily_limit"] and 60 / s["min_gap_s"] < 200  # the free plan allows 200 a minute


def test_storing_needs_permission(conn, tmp_path, monkeypatch):
    write_sources(tmp_path, monkeypatch, lambda d: [d["sources"][k]["permissions"].pop("may_store") for k in ("alpaca", "treasury", "ecb")])
    c = client(lambda r: {})
    assert refresh.refresh_prices(conn, c, cfg_for(only=("alpaca", "treasury", "ecb"), benchmarks=True))["ok"] is False
    assert c.calls == []


def test_no_price_is_asked_of_anyone_without_keys(conn):
    c = client(lambda r: {})
    out = refresh.refresh_prices(conn, c, make_cfg(only=["alpaca"], tickers=["NVDA"]))
    assert c.calls == [] and not out["ok"] and "needs ALPACA_KEY_ID" in status(conn, "alpaca")["last_error"]


def test_nothing_in_the_app_can_reach_yahoo():
    text = "".join(p.read_text(encoding="utf-8") for p in (refresh.ROOT / "stocker").rglob("*.py")) + json.dumps(make_cfg()["sources"]["sources"]) + json.dumps(SHARES)
    assert "finance.yahoo.com" not in text and "yahooapis" not in text


# ---------- interest and exchange rates ----------

def rates_xml(values):
    entries = "".join(f"<entry><content><m:properties><d:NEW_DATE m:type='Edm.DateTime'>{d}T00:00:00</d:NEW_DATE><d:BC_2YEAR>1</d:BC_2YEAR>"
                      f"<d:BC_10YEAR m:type='Edm.Double'>{v}</d:BC_10YEAR></m:properties></content></entry>" for d, v in values.items())
    return (f"<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom' xmlns:m='urn:m' xmlns:d='urn:d'>{entries}</feed>").encode()


def fx_xml(values):
    return ("<?xml version='1.0'?><gesmes:Envelope xmlns:gesmes='urn:g' xmlns='urn:e'><Cube>" + "".join(
        f"<Cube time='{d}'><Cube currency='USD' rate='{usd}'/><Cube currency='GBP' rate='{gbp}'/></Cube>" for d, (usd, gbp) in values.items()) + "</Cube></gesmes:Envelope>").encode()


def test_rates_and_the_pound_come_from_official_sources(conn):
    d = days("US", "2026-12-21", 6)
    yahoo_rows(conn, "TNX", dict.fromkeys(d, 4.1), "index")
    conn.execute("INSERT INTO quotes VALUES('TNX',4.1,4,'USD','index','2026-12-21T21:30:00Z','2026-12-21T21:30:00Z','yahoo','Delayed')")

    def handler(r):
        if "treasury.gov" in r.url.host:
            y = r.url.params["field_tdr_date_value"]
            return httpx.Response(200, content=rates_xml(dict(zip(d, [4.0, 4.1, 4.2, 4.3, "N/A", 4.4]))) if y == "2026" else rates_xml({}))
        return httpx.Response(200, content=fx_xml({x: (1.2, 0.8) for x in reversed(d)}))
    cfg = cfg_for("NVDA", only=("treasury", "ecb"), benchmarks=True)
    c = client(handler)
    out = refresh.refresh_prices(conn, c, cfg)
    assert out["errors"] == [] and len(c.calls) == 4 and out["history"] == 2
    assert [r["close"] for r in rows(conn, "TNX")] == [4.0, 4.1, 4.2, 4.3, 4.4]  # a missing day stays missing
    q = quote(conn, "TNX")
    assert (q["price"], q["prev_close"], q["source"], q["unit"], q["delay_label"]) == (4.4, 4.3, "treasury", "index", "End of day")
    assert quote(conn, "GBPUSD")["price"] == pytest.approx(1.5) and rows(conn, "GBPUSD")[0]["source"] == "ecb"
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 4  # looked at every three hours, not every pass


@pytest.mark.parametrize("body", [b"<html>", b"<!DOCTYPE a [<!ENTITY b 'c'>]><feed/>", b"", rates_xml({}), rates_xml({"2026-12-21": 400})])
def test_a_broken_rates_reply_keeps_the_old_figures(conn, body):
    yahoo_rows(conn, "TNX", dict.fromkeys(days("US", "2026-12-21", 4), 4.1), "index")
    out = refresh.refresh_prices(conn, client(lambda r: httpx.Response(200, content=body)), cfg_for("NVDA", only=("treasury",), benchmarks=True))
    assert out["errors"] and len(rows(conn, "TNX")) == 4 and status(conn, "treasury")["last_error"]


def test_figures_sources_are_not_asked_for_news():
    assert not {"treasury", "ecb"} & set(refresh.news_sources(make_cfg())) and {"alpaca", "edgar", "gdelt"} <= set(refresh.news_sources(make_cfg()))


def test_a_date_after_today_is_ignored(conn):
    ctx = Ctx(conn, client(lambda r: httpx.Response(200, content=fx_xml({"2026-12-21": (1.2, 0.8), "2026-12-29": (9, 1)}))), make_cfg())
    ctx.now = lambda: NOW
    assert official.history(ctx, "ecb", [{"id": "GBPUSD", "currency": "GBP"}]) == {"GBPUSD": {"2026-12-21": pytest.approx(1.5)}}


def test_forecasts_cannot_be_changed(conn):
    row = (1, "NVDA", "1d", "2026-12-21T22:00:00Z", 1, 1.0, "2026-12-21T21:00:00Z", "2026-12-22", "v1", "{}")
    q = "INSERT {} INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?)"
    conn.execute(q.format(""), row)
    for sql in ("UPDATE forecasts SET official=0", "DELETE FROM forecasts"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(q.format("OR REPLACE"), row)
    assert conn.execute("SELECT official FROM forecasts").fetchone()[0] == 1


def test_times_need_a_timezone():
    with pytest.raises(ValueError):
        db.to_iso(datetime(2026, 1, 1))
    assert db.to_iso(datetime.fromisoformat("2026-07-01T09:00:00+01:00")) == "2026-07-01T08:00:00Z"


def test_the_long_history_may_start_before_the_apps_calendar(conn):
    """The calendar covers 2024 on. The price range models learn from 2016 on."""
    from datetime import date
    http = client(bars({"NVDA": {"2016-01-02": 9.0, "2016-01-04": 10.0, "2026-12-16": 20.0}}))
    got = alpaca.get_bars(Ctx(conn, http, cfg_for("NVDA")), ["NVDA"], date(2016, 1, 1), "split")
    assert set(got["NVDA"]) == {"2016-01-04", "2026-12-16"}  # 2 January 2016 was a Saturday
