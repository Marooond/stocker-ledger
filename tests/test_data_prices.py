import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from test_data_helpers import NOW, chart, client, days, make_cfg, status, write_sources
from stocker import db, refresh
from stocker.adapters import alpaca, yahoo
from stocker.adapters.base import PACER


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


def test_pence_and_dollars_are_stored_with_their_unit(conn):
    uk, us = days("UK", "2026-12-21", 5), days("US", "2026-12-21", 5)
    c = client(lambda r: chart("UK", dict(zip(uk, [100, 101, 102, 103, 104])), currency="GBp") if "AZN.L" in str(r.url)
               else chart("US", dict(zip(us, [10, 11, 12, 13, 14])), currency="USD"))
    out = refresh.refresh_prices(conn, c, make_cfg(tickers=["AZN", "NVDA"]))
    assert out["ok"] and out["errors"] == []
    assert (rows(conn, "AZN")[-1]["unit"], rows(conn, "AZN")[-1]["currency"]) == ("pence", "GBP")
    assert (rows(conn, "NVDA")[-1]["unit"], rows(conn, "NVDA")[-1]["currency"]) == ("dollars", "USD")
    q = quote(conn, "AZN")
    assert (q["price"], q["prev_close"], q["delay_label"], q["price_time"]) == (104, 103, "End of day", "2026-12-21T16:30:00Z")


def test_unfinished_day_is_not_stored_as_a_close(conn):
    d = days("US", "2026-12-21", 4)
    data = chart("US", dict(zip(d, [10, 11, 12, 13])), currency="USD", price=13, price_time=utc(2026, 12, 21, 18, 0))
    refresh.refresh_prices(conn, client(lambda r: data), make_cfg(now=utc(2026, 12, 21, 18, 15), tickers=["NVDA"]))
    assert [r["date"] for r in rows(conn, "NVDA")] == d[:3]
    q = quote(conn, "NVDA")
    assert (q["price"], q["prev_close"], q["delay_label"]) == (13, 12, "Delayed")


def test_close_is_only_final_after_the_auction_and_once_the_feed_caught_up(conn):
    d = days("UK", "2026-12-21", 3)
    before = chart("UK", dict(zip(d, [1, 2, 3])), currency="GBp", price_time=utc(2026, 12, 21, 16, 29))
    assert yahoo.parse(before, "UK", utc(2026, 12, 21, 16, 55)).bars[-1].date == d[1]
    after = chart("UK", dict(zip(d, [1, 2, 3])), currency="GBp", price_time=utc(2026, 12, 21, 16, 35))
    early = yahoo.parse(after, "UK", utc(2026, 12, 21, 16, 40))
    assert early.bars[-1].date == d[1] and early.delay_label == "Delayed"
    late = yahoo.parse(after, "UK", utc(2026, 12, 21, 16, 55))
    assert late.bars[-1].date == d[2] and late.delay_label == "End of day"


def test_missing_closes_stay_missing_and_do_not_become_the_previous_close(conn):
    d = days("UK", "2026-12-21", 4)
    data = chart("UK", dict(zip(d, [1000, 1029.6, None, 1045.4])), currency="GBp", fulldayPrice=1045.4, fulldayChange=7.6)
    out = refresh.refresh_prices(conn, client(lambda r: data), make_cfg(tickers=["BP"]))
    assert d[2] not in [r["date"] for r in rows(conn, "BP")] and out["missing"] == {"BP": [d[2]]}
    assert quote(conn, "BP")["prev_close"] == pytest.approx(1037.8)  # Yahoo's own daily change, not Thursday's close
    del data["chart"]["result"][0]["meta"]["fulldayChange"]
    assert yahoo.parse(data, "UK", NOW).prev_close is None


def test_uk_dividends_adjust_the_whole_amount(conn):
    d = days("UK", "2026-12-21", 4)
    data = chart("UK", dict(zip(d, [100.0, 100.0, 95.0, 96.0])), currency="GBp", dividends={d[2]: 5.0}, adj=[99.95, 99.95, 95, 96])
    refresh.refresh_prices(conn, client(lambda r: data), make_cfg(tickers=["BP"]))
    assert [r["adj_close"] for r in rows(conn, "BP")] == pytest.approx([95, 95, 95, 96])
    assert [r["close"] for r in rows(conn, "BP")] == [100, 100, 95, 96]


def test_absurd_dividend_is_refused():
    out, warnings = yahoo.adjust_for_dividends([("a", 100.0), ("b", 99.0)], [("b", 50.0)])
    assert out == {"a": 100.0, "b": 99.0} and "looks wrong" in warnings[0]


def test_split_restates_all_history(conn):
    d = days("US", "2026-12-21", 6)
    cfg = make_cfg(tickers=["NVDA"], now=utc(2026, 12, 18, 22, 0))
    refresh.refresh_prices(conn, client(lambda r: chart("US", dict(zip(d[:5], [1000, 1010, 1020, 1030, 1040])), currency="USD")), cfg)
    after = chart("US", dict(zip(d, [100, 101, 102, 103, 104, 105])), currency="USD", splits={d[5]: 10})
    cfg["t"]["now"] = NOW
    out = refresh.refresh_prices(conn, client(lambda r: after), cfg)
    assert out["errors"] == [] and [r["close"] for r in rows(conn, "NVDA")] == [100, 101, 102, 103, 104, 105]


def test_pence_pounds_mix_up_is_refused(conn):
    d = days("UK", "2026-12-21", 6)
    cfg = make_cfg(tickers=["AZN"], now=utc(2026, 12, 18, 22, 0))
    refresh.refresh_prices(conn, client(lambda r: chart("UK", dict(zip(d[:5], [13000.0] * 5)), currency="GBp")), cfg)
    cfg["t"]["now"] = NOW
    glitch = client(lambda r: chart("UK", dict(zip(d, [130.0] * 6)), currency="GBp"))
    out = refresh.refresh_prices(conn, glitch, cfg)
    assert "does not fit" in out["errors"][0]
    assert quote(conn, "AZN")["price"] == 13000 and rows(conn, "AZN")[-1]["close"] == 13000
    cfg["force"] = True
    genuine = client(lambda r: chart("UK", dict(zip(d, [130.0] * 6)), currency="GBP"))
    assert refresh.refresh_prices(conn, genuine, cfg)["errors"] == [] and quote(conn, "AZN")["unit"] == "pounds"


def test_unknown_currency_and_broken_replies_are_recorded_not_raised(conn):
    d = days("US", "2026-12-21", 3)
    for reply in (chart("US", dict(zip(d, [1, 2, 3])), currency="EUR"), {"chart": {"result": None, "error": {"description": "No data found"}}},
                  {"nonsense": 1}, httpx.Response(200, text="<html>"), httpx.Response(500)):
        out = refresh.refresh_prices(conn, client(lambda r: reply), make_cfg(tickers=["NVDA"]))
        assert out["errors"] and rows(conn, "NVDA") == [] and status(conn, "yahoo")["last_error"]


def test_source_down_or_off_is_reported_and_old_prices_kept(conn):
    d = days("US", "2026-12-21", 3)
    cfg = make_cfg(tickers=["NVDA"])
    refresh.refresh_prices(conn, client(lambda r: chart("US", dict(zip(d, [1, 2, 3])), currency="USD")), cfg)

    def down(r):
        raise httpx.ConnectError("no network")
    cfg["force"] = True
    out = refresh.refresh_prices(conn, client(down), cfg)
    assert "Could not reach" in status(conn, "yahoo")["last_error"] and out["errors"]
    off = make_cfg(only=[], tickers=["NVDA"])
    c = client(down)
    assert refresh.refresh_prices(conn, c, off)["ok"] is False
    assert c.calls == [] and status(conn, "yahoo")["enabled"] == 0 and "Switched off" in status(conn, "yahoo")["last_error"]
    assert quote(conn, "NVDA")["price"] == 3


def test_slow_down_reply_stops_the_round(conn):
    c = client(lambda r: httpx.Response(429))
    refresh.refresh_prices(conn, c, make_cfg())
    assert len(c.calls) == 1 and "slow down" in status(conn, "yahoo")["last_error"]


def test_daily_limit_is_enforced(conn):
    cfg = make_cfg(tickers=["NVDA", "MSFT", "AMD"])
    cfg["sources"]["sources"]["yahoo"]["daily_limit"] = 2
    d = days("US", "2026-12-21", 3)
    c = client(lambda r: chart("US", dict(zip(d, [1, 2, 3])), currency="USD"))
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 2 and "Daily limit" in status(conn, "yahoo")["last_error"]
    cfg["t"]["now"] = NOW + timedelta(days=1)
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 4


def test_nothing_is_fetched_when_the_market_is_shut_and_prices_are_final(conn):
    d = days("US", "2026-12-21", 3)
    cfg = make_cfg(tickers=["NVDA"])
    c = client(lambda r: chart("US", dict(zip(d, [1, 2, 3])), currency="USD"))
    refresh.refresh_prices(conn, c, cfg)
    cfg["t"]["now"] = NOW + timedelta(hours=8)
    refresh.refresh_prices(conn, c, cfg)
    assert len(c.calls) == 1


def test_storing_needs_permission(conn, tmp_path, monkeypatch):
    write_sources(tmp_path, monkeypatch, lambda d: d["sources"]["yahoo"]["permissions"].pop("may_store"))
    c = client(lambda r: {})
    assert refresh.refresh_prices(conn, c, make_cfg())["ok"] is False
    assert c.calls == []


def test_alpaca_quotes_when_keys_are_present(conn):
    now = utc(2026, 12, 21, 16, 0)
    d = days("US", "2026-12-18", 3)

    def reply(r):
        if r.url.host == "data.alpaca.markets":
            assert r.headers["APCA-API-KEY-ID"] == "k" and r.url.params["feed"] == "iex"
            return {"NVDA": {"latestTrade": {"t": "2026-12-21T15:59:58.123456789Z", "p": 3.3},
                             "dailyBar": {"t": "2026-12-21T05:00:00Z", "c": 3.3}, "prevDailyBar": {"t": "2026-12-18T05:00:00Z", "c": 3.1}}}
        return chart("US", dict(zip(d, [1, 2, 3])), currency="USD", price_time=utc(2026, 12, 21, 15, 40))
    cfg = make_cfg(now=now, tickers=["NVDA"], env={"ALPACA_KEY_ID": "k", "ALPACA_SECRET_KEY": "s"})
    out = refresh.refresh_prices(conn, client(reply), cfg)
    assert out["errors"] == []
    q = quote(conn, "NVDA")
    assert (q["price"], q["prev_close"], q["delay_label"], q["source"]) == (3.3, 3.1, "Live (IEX only)", alpaca.KEY)  # Yahoo's older price did not replace it


def test_alpaca_stays_off_without_keys(conn):
    c = client(lambda r: {})
    refresh.refresh_prices(conn, c, make_cfg(only=["alpaca"], tickers=["NVDA"]))
    assert c.calls == [] and "needs ALPACA_KEY_ID" in status(conn, "alpaca")["last_error"]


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


def test_current_prices_come_twenty_to_a_request(conn):
    cfg = make_cfg(now=utc(2026, 12, 21, 15, 0))
    uk, us = days("UK", "2026-12-21", 5), days("US", "2026-12-21", 5)

    def reply(r):
        return (chart("UK", dict(zip(uk, [100, 101, 102, 103, 104])), currency="GBp", price_time=utc(2026, 12, 21, 14, 59)) if ".L" in str(r.url)
                else chart("US", dict(zip(us, [10, 11, 12, 13, 14])), currency="USD", price_time=utc(2026, 12, 21, 14, 59)))

    n = len(cfg["shares"]["shares"])
    first = client(reply)
    assert refresh.refresh_prices(conn, first, cfg)["history"] == n == len(first.calls)
    again = client(reply)
    assert refresh.refresh_prices(conn, again, cfg)["quotes"] == 0 and not again.calls  # asked again within a minute
    cfg["t"]["now"] += timedelta(minutes=1)
    out = refresh.refresh_prices(conn, again, cfg)
    assert out["quotes"] == n and out["history"] == 0 and out["errors"] == [] and len(again.calls) == -(-n // 20)
    # Open all day, both markets: every minute from 8:00 to 21:00, with room to spare under our own daily limit.
    assert len(again.calls) * 60 * 13 + 3 * n < cfg["sources"]["sources"]["yahoo"]["daily_limit"]


def test_one_bad_symbol_does_not_spoil_a_batch(conn):
    cfg = make_cfg(now=utc(2026, 12, 21, 18, 0), tickers=["NVDA", "AMD", "PFE"])
    d = days("US", "2026-12-21", 4)
    good = chart("US", dict(zip(d, [10, 11, 12, 13])), currency="USD", price_time=utc(2026, 12, 21, 17, 50))
    refresh.refresh_prices(conn, client(lambda r: good), cfg)
    cfg["t"]["now"] += timedelta(minutes=2)
    newer = chart("US", dict(zip(d, [10, 11, 12, 13.5])), currency="USD", price_time=utc(2026, 12, 21, 18, 1))
    out = refresh.refresh_prices(conn, client(lambda r: {"chart": {"result": None, "error": {"description": "gone"}}} if "AMD" in str(r.url) else newer), cfg)
    assert out["quotes"] == 2 and out["errors"] == ["AMD: No data: empty reply"]
    assert (quote(conn, "NVDA")["price"], quote(conn, "AMD")["price"]) == (13.5, 13)


def test_splits_are_kept_for_the_market_value(conn):
    d = days("US", "2026-12-21", 4)
    refresh.refresh_prices(conn, client(lambda r: chart("US", dict(zip(d, [10, 11, 12, 13])), currency="USD", splits={d[2]: 4})), make_cfg(tickers=["NVDA"]))
    assert [tuple(r) for r in conn.execute("SELECT * FROM splits")] == [("NVDA", d[2], "4:1")]
