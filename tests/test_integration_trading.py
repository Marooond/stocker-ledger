"""The pretend portfolio, the exit rules, results and alerts, with made-up prices and a clock that moves."""
import csv
import io
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_integration_app import NOW, fill, sources_ok, story, svc  # noqa: F401  (svc is a fixture)

from stocker import calendars, db, portfolio, results
from stocker.api import create_app
from stocker.portfolio import Refused

OPEN = datetime(2026, 12, 17, 15, 0, tzinfo=UTC)  # Thursday, both markets open


def price(svc, ticker, value, at, prev=None):
    svc.conn.execute("UPDATE quotes SET price=?, prev_close=?, price_time=?, fetched_at=? WHERE symbol=?", (value, prev or value, db.to_iso(at), db.to_iso(at), ticker))
    svc.conn.commit()


def everything_fresh(svc, at):
    svc.conn.execute("UPDATE quotes SET price_time=?, fetched_at=?", (db.to_iso(at),) * 2)
    svc.conn.commit()
    sources_ok(svc.conn, at)


def now_price(svc, ticker):
    return svc.conn.execute("SELECT price FROM quotes WHERE symbol=?", (ticker,)).fetchone()[0]


def close_day(svc, day, prices=None):
    """Add a finished day to every symbol."""
    rows = svc.conn.execute("SELECT q.symbol, q.price, q.currency, q.unit FROM quotes q").fetchall()
    for r in rows:
        p = (prices or {}).get(r["symbol"], r["price"])
        svc.conn.execute("INSERT OR IGNORE INTO prices_daily VALUES(?,?,?,?,?,?,?,?,?)", (r["symbol"], day, p, p, 1, r["currency"], r["unit"], "alpaca", db.to_iso(svc.clock)))
    svc.conn.commit()


@pytest.fixture
def ready(svc):  # noqa: F811
    """Market open, fresh prices, news working, sterling at 1.25."""
    fill(svc.conn, svc.cfg)
    svc.conn.execute("UPDATE quotes SET price=1.25 WHERE symbol='GBPUSD'")
    svc.conn.execute("UPDATE prices_daily SET close=1.25, adj_close=1.25 WHERE symbol='GBPUSD'")
    svc.clock = OPEN
    everything_fresh(svc, OPEN - timedelta(minutes=5))
    svc.rebuild(svc.conn)
    assert svc.pages["NVDA"]["plan"]["1w"]["label"] != "No view", svc.pages["NVDA"]["plan"]["1w"]["reason"]
    return svc


def buy(svc, t="NVDA", h="1w", amount=None, move=1.0):
    svc.order(svc.conn, "buy", t, h, amount)
    svc.clock += timedelta(minutes=10)
    p = now_price(svc, t) * move
    everything_fresh(svc, svc.clock - timedelta(minutes=1))
    price(svc, t, p, svc.clock - timedelta(minutes=1))
    svc.rebuild(svc.conn)
    return portfolio.held(svc.conn).get(t)


def test_an_order_is_filled_at_the_next_price_not_the_one_that_prompted_it(ready):
    first = now_price(ready, "NVDA")
    ready.order(ready.conn, "buy", "NVDA", "1w", 200)
    assert portfolio.held(ready.conn) == {} and "NVDA" in portfolio.pending(ready.conn)
    ready.clock += timedelta(minutes=2)
    ready.rebuild(ready.conn)  # the same old price again: still waiting
    assert portfolio.held(ready.conn) == {}
    price(ready, "NVDA", first * 1.002, ready.clock)
    ready.rebuild(ready.conn)
    p = portfolio.held(ready.conn)["NVDA"]
    assert p["price"] == pytest.approx(first * 1.002) and p["filled_at"] > p["created_at"]
    assert p["cash"] == -200 and p["cost"] == pytest.approx(200 * 0.002)
    assert p["shares"] == pytest.approx(200 * 0.998 / (first * 1.002 / 1.25))
    assert ready.portfolio_page(ready.conn)["equity"] == pytest.approx(10000 - 0.4)


def test_costs_are_paid_on_buying_and_on_selling(ready):
    p = buy(ready, "CVX", amount=300)
    assert p["cost"] == pytest.approx(300 * 0.002) and p["shares"] == pytest.approx((300 - 0.6) / (p["price"] / 1.25))
    everything_fresh(ready, ready.clock)
    ready.order(ready.conn, "sell", "CVX")
    ready.clock += timedelta(minutes=5)
    everything_fresh(ready, ready.clock - timedelta(minutes=1))
    ready.rebuild(ready.conn)
    page = ready.portfolio_page(ready.conn)
    assert page["holdings"] == [] and page["closed"][0]["gain"] == pytest.approx(-0.6 - 299.4 * 0.002)
    assert page["cash"] == page["equity"] == pytest.approx(10000 + page["closed"][0]["gain"])


def test_the_limits_hold(ready):
    room = ready.pages["NVDA"]["trade"]["room"]["1w"]
    f = next(x for x in ready.pages["NVDA"]["forecasts"] if x["horizon"] == "1w")
    assert room["amount"] <= 500 and set(room["limits"]) == {"5% of the portfolio in one share", "25% of the portfolio in one category",
                                                             "1% of the portfolio lost at the lower 80% edge", "the cash left"}
    with pytest.raises(Refused, match="too much"):
        ready.order(ready.conn, "buy", "NVDA", "1w", room["amount"] + 1)
    with pytest.raises(Refused, match="at least"):
        ready.order(ready.conn, "buy", "NVDA", "1w", 1)
    p = buy(ready)
    lost = -p["cash"] - p["shares"] * f["ranges"]["80"][0] / 1.25 * (1 - 0.002)
    assert lost <= 100.01
    with pytest.raises(Refused, match="already held"):
        ready.order(ready.conn, "buy", "NVDA", "1d", 100)


def test_one_category_cannot_pass_a_quarter(ready):
    book = ready.book(ready.conn)
    for t in ("NVDA", "MSFT", "GOOGL", "AMD"):
        ready.conn.execute("INSERT INTO orders(created_at,ticker,side,horizon,placed_by,reason,amount,status,filled_at,price,unit,fx,shares,cost,cash,base_day,lower,upper,exit_by) "
                           "VALUES('x',?,'buy','1m','you','t',600,'filled','2026-12-17T14:00:00Z',?,'dollars',1.25,?,0,-600,'2026-12-17',1,1e9,'2027-01-15')",
                           (t, now_price(ready, t), 600 / (now_price(ready, t) / 1.25)))
    ready.conn.commit()
    book = ready.book(ready.conn)
    ready.conn.execute("SELECT 1")
    assert book.equity == pytest.approx(10000)
    chip = {**ready.shares["NVDA"], "id": "NEW"}
    book.shares = {**book.shares, "NEW": chip}
    assert book.room("NEW", 100, 99)["amount"] == pytest.approx(100)  # 25% of 10,000 less 2,400


def test_a_price_above_the_limit_waits_and_then_runs_out(ready):
    assert buy(ready, move=1.05) is None and "NVDA" in portfolio.pending(ready.conn)
    ready.clock = calendars.session_close_utc("US", "2026-12-18") + timedelta(hours=2)
    everything_fresh(ready, calendars.session_close_utc("US", "2026-12-18"))
    ready.rebuild(ready.conn)
    page = ready.portfolio_page(ready.conn)
    assert page["orders"] == [] and "ran out" in page["cancelled"][0]["note"] and page["cash"] == 10000


def test_no_order_on_an_old_price_or_without_a_view(ready):
    ready.clock += timedelta(hours=2)
    ready.rebuild(ready.conn)
    with pytest.raises(Refused, match="out of date"):
        ready.order(ready.conn, "buy", "NVDA", "1w", 100)
    everything_fresh(ready, ready.clock)
    ready.conn.execute("UPDATE source_status SET last_error='down', last_ok_at=NULL WHERE source='gdelt'")
    ready.conn.commit()
    ready.rebuild(ready.conn)
    with pytest.raises(Refused, match="no view"):
        ready.order(ready.conn, "buy", "NVDA", "1w", 100)


@pytest.mark.parametrize("edge, move, words", [("lower", 0.999, "lower edge"), ("upper", 1.001, "upper edge")])
def test_reaching_an_edge_sells_at_the_price_after_it(ready, edge, move, words):
    p = buy(ready, amount=200)
    ready.clock += timedelta(minutes=10)
    everything_fresh(ready, ready.clock)
    price(ready, "NVDA", p[edge] * move, ready.clock)
    ready.rebuild(ready.conn)
    o = portfolio.pending(ready.conn)["NVDA"]
    assert o["side"] == "sell" and o["placed_by"] == "app" and words in o["reason"] and "NVDA" in portfolio.held(ready.conn)
    ready.clock += timedelta(minutes=5)
    price(ready, "NVDA", p[edge] * move * 0.98, ready.clock)  # the next price is worse, and that is what it gets
    ready.rebuild(ready.conn)
    sold = ready.portfolio_page(ready.conn)["closed"][0]
    assert sold["sold_at"] == pytest.approx(p[edge] * move * 0.98) and words in sold["why_sold"]
    kinds = [a["kind"] for a in ready.alerts_page(ready.conn)["alerts"]]
    assert kinds.count("sold") == 1 and kinds.count("sell") == 1 and kinds.count("bought") == 1


def test_the_end_of_the_timeframe_sells_near_the_close(ready):
    p = buy(ready, h="1d", amount=200)
    close = calendars.session_close_utc("US", p["exit_by"])
    for minutes, selling in ((-45, False), (-20, True)):
        ready.clock = close + timedelta(minutes=minutes)
        everything_fresh(ready, ready.clock - timedelta(minutes=1))
        ready.rebuild(ready.conn)
        assert ("NVDA" in portfolio.pending(ready.conn)) is selling
    assert "timeframe has ended" in portfolio.pending(ready.conn)["NVDA"]["reason"]


def test_a_held_share_says_hold_then_sell_when_the_signal_turns(ready):
    buy(ready, h="1w", amount=200)
    plan = ready.pages["NVDA"]["plan"]
    assert {x["label"] for x in plan.values()} == {"Hold"} and "that timeframe decides" in plan["1m"]["reason"]
    assert ready.front["shares"][[s["ticker"] for s in ready.front["shares"]].index("NVDA")]["suggestion"]["horizon"] == "1w"
    for i in range(4):
        story(ready.conn, f"bad{i}", "NVDA", ready.clock - timedelta(minutes=9 - i), label={"direction": -1.0, "event_type": ("earnings", "guidance", "product", "management")[i]})
    everything_fresh(ready, ready.clock)
    ready.rebuild(ready.conn)
    S = next(f["S"] for f in ready.pages["NVDA"]["forecasts"] if f["horizon"] == "1w")
    if S > -0.5:
        assert ready.book(ready.conn).exit_reason("NVDA", -0.5) and not ready.book(ready.conn).exit_reason("NVDA", -0.499)
    else:
        assert ready.pages["NVDA"]["plan"]["1w"]["label"] == "Sell" and "signal" in portfolio.pending(ready.conn)["NVDA"]["reason"]


def test_a_split_does_not_look_like_a_crash(ready):
    p = buy(ready, amount=200)
    value = ready.book(ready.conn).equity
    day = p["base_day"]
    close_day(ready, day, {"NVDA": p["price"] / 10})  # the feed now states that day's close after a 10 for 1 split
    ready.clock += timedelta(minutes=10)
    everything_fresh(ready, ready.clock)
    price(ready, "NVDA", p["price"] / 10, ready.clock)
    ready.rebuild(ready.conn)
    book = ready.book(ready.conn)
    assert book.equity == pytest.approx(value) and book.held["NVDA"]["shares"] == pytest.approx(10 * p["shares"])
    assert "NVDA" not in portfolio.pending(ready.conn)


def test_finished_orders_and_results_cannot_be_changed(ready):
    buy(ready, amount=200)
    for sql in ("UPDATE orders SET price=1", "DELETE FROM orders"):
        with pytest.raises(sqlite3.IntegrityError):
            ready.conn.execute(sql)
    ready.conn.rollback()


def test_the_app_buys_only_on_a_buy_label_and_only_if_switched_on(ready, monkeypatch):
    real = ready._plan
    monkeypatch.setattr(ready, "_plan", lambda share, f, *a: real(share, f, *a) | ({"label": "Buy", "buy": None} if share["id"] == "PFE" and f["horizon"] == "1m" else {}))
    ready.save_settings(ready.conn, {"auto_buy": False})
    ready.rebuild(ready.conn)
    assert portfolio.pending(ready.conn) == {}
    ready.save_settings(ready.conn, {"auto_buy": True})
    ready.rebuild(ready.conn)
    ready.rebuild(ready.conn)
    got = portfolio.pending(ready.conn)
    assert set(got) == {"PFE"} and got["PFE"]["placed_by"] == "app" and got["PFE"]["horizon"] == "1m"


# ---------- results ----------

def run_days(svc, n=8, start="2026-12-16"):
    """Live through n closes, saving forecasts after each."""
    import random
    rnd = random.Random(5)
    day = datetime.fromisoformat(start).date()
    for _ in range(n):
        svc.clock = datetime(day.year, day.month, day.day, 22, 30, tzinfo=UTC)
        for r in svc.conn.execute("SELECT symbol, price FROM quotes").fetchall():
            price(svc, r["symbol"], r["price"] * (1 + rnd.gauss(0, 0.015)), calendars.session_close_utc("UK" if r["symbol"] in ("UKX",) or svc.shares.get(r["symbol"], {}).get("market") == "UK" else "US", day))
        close_day(svc, day.isoformat())
        sources_ok(svc.conn, svc.clock)
        svc.rebuild(svc.conn)
        day = calendars.add_sessions("US", day, 1)
        while not calendars.is_session("US", day):
            day = calendars.add_sessions("US", day, 1)


def test_results_are_filled_in_once_and_scores_come_from_the_log_alone(svc):  # noqa: F811
    fill(svc.conn, svc.cfg, now=datetime(2026, 12, 11, 22, 30, tzinfo=UTC))
    run_days(svc, 6, "2026-12-14")
    rows = results.log_rows(svc.conn, svc.shares)
    done = [r for r in rows if r["status"] == "scored"]
    n = len(svc.shares)
    assert len(rows) == 6 * n * 3 and {r["horizon"] for r in done} == {"1d", "1w"}
    assert len([r for r in done if r["horizon"] == "1d"]) == 5 * n and len([r for r in done if r["horizon"] == "1w"]) == n
    r = done[0]
    closes = dict(svc.conn.execute("SELECT date, close FROM prices_daily WHERE symbol=?", (r["ticker"],)).fetchall())
    assert r["ret"] == pytest.approx(closes[r["target_date"]] / closes[r["day"]] - 1) and r["in80"] == int(r["low80"] <= closes[r["target_date"]] <= r["high80"])

    page = svc.record_page(svc.conn)
    text = results.to_csv(rows)
    numbers = [{k: (None if v == "" else float(v) if k in ("p_up", "S", "ret", "index_ret", "base_rate", "cost", "in50", "in80", "in95") else v) for k, v in x.items()}
               for x in csv.DictReader(io.StringIO(text))]
    again = results.track_record(numbers, *svc._skill())
    assert json.dumps(again, sort_keys=True, default=float) == json.dumps(page["horizons"], sort_keys=True, default=float)
    mine = [(x["p_up"] - (x["ret"] > 0)) ** 2 for x in numbers if x["horizon"] == "1d" and x["status"] == "scored"]
    assert page["horizons"]["1d"]["brier"] == pytest.approx(sum(mine) / len(mine))
    assert results.settle_due(svc.conn, svc.shares, svc.bench, svc.clock) == 0
    for sql in ("UPDATE results SET ret=0", "DELETE FROM results", "INSERT OR REPLACE INTO results SELECT * FROM results LIMIT 1"):
        with pytest.raises(sqlite3.IntegrityError):
            svc.conn.execute(sql)
    svc.conn.rollback()


def test_no_result_before_the_close_and_a_missing_price_is_reported(svc):  # noqa: F811
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    target = "2026-12-17"
    close_day(svc, target)
    before = calendars.session_close_utc("US", target) + timedelta(minutes=30)
    assert results.settle_due(svc.conn, svc.shares, svc.bench, before) == 0
    svc.conn.execute("DELETE FROM prices_daily WHERE symbol='CVX' AND date=?", (target,))
    results.settle_due(svc.conn, svc.shares, svc.bench, before + timedelta(hours=10))
    got = {r["ticker"]: r["status"] for r in results.log_rows(svc.conn, svc.shares) if r["horizon"] == "1d"}
    assert got.pop("CVX") == "waiting" and set(got.values()) == {"scored"}
    results.settle_due(svc.conn, svc.shares, svc.bench, before + timedelta(days=30))
    bp = next(r for r in results.log_rows(svc.conn, svc.shares) if r["ticker"] == "CVX" and r["horizon"] == "1d")
    assert bp["status"] == "no_price" and svc.record_page(svc.conn)["horizons"]["1d"]["no_price"] == 1


def test_a_split_before_the_result_is_allowed_for(svc):  # noqa: F811
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    base = now_price(svc, "NVDA")
    svc.conn.execute("UPDATE prices_daily SET close=close/10, adj_close=adj_close/10 WHERE symbol='NVDA'")
    close_day(svc, "2026-12-17", {"NVDA": base / 10 * 1.01})
    results.settle_due(svc.conn, svc.shares, svc.bench, datetime(2026, 12, 18, 3, tzinfo=UTC))
    r = next(r for r in results.log_rows(svc.conn, svc.shares) if r["ticker"] == "NVDA" and r["horizon"] == "1d")
    assert r["ret"] == pytest.approx(0.01) and r["final_price"] == pytest.approx(base * 1.01)


def test_a_poor_record_pauses_buy_labels_and_a_good_one_raises_the_skill_used(ready, monkeypatch):
    from stocker.quant import suggest
    monkeypatch.setattr(suggest, "suggestion", lambda *a, **k: {"label": "Buy", "reason": "x"})
    ready.record["1w"] |= {"warning": True}
    ready.record["1m"] |= {"level": "Medium", "ic_used": 0.041}
    ready.rebuild(ready.conn)
    plan = ready.pages["NVDA"]["plan"]
    assert plan["1w"]["label"] == "Lean buy" and "paused" in plan["1w"]["reason"] and plan["1d"]["label"] == "Buy"
    assert plan["1m"]["confidence"]["level"] == "Medium" and next(f for f in ready.pages["NVDA"]["forecasts"] if f["horizon"] == "1m")["ic"] == 0.041
    assert ready.front["record_warnings"] == ["1w"]


# ---------- the web side ----------

def test_the_api_places_orders_and_explains_refusals(ready):
    with TestClient(create_app(ready, background=False), base_url="http://127.0.0.1") as c:
        assert c.post("/api/portfolio/buy", json={"ticker": "NVDA", "horizon": "1w", "amount": 150}).status_code == 200
        r = c.post("/api/portfolio/buy", json={"ticker": "NVDA", "horizon": "1w", "amount": 150})
        assert r.status_code == 409 and "waiting" in r.json()["detail"]
        page = c.get("/api/portfolio").json()
        assert page["orders"][0]["amount"] == 150 and page["cash"] == 10000
        assert c.get("/api/share/NVDA").json()["trade"]["waiting"]["side"] == "buy"
        assert c.post("/api/portfolio/cancel", json={"id": page["orders"][0]["id"]}).status_code == 200
        for bad in ({"ticker": "NVDA", "horizon": "9y"}, {"ticker": "NVDA", "horizon": "1w", "amount": -5}, {"ticker": "NVDA", "horizon": "1w", "amount": "all"}):
            assert c.post("/api/portfolio/buy", json=bad).status_code == 422
        assert c.post("/api/portfolio/buy", json={"ticker": "ZZZZ", "horizon": "1w"}).status_code == 404
        assert c.post("/api/portfolio/buy", json={"ticker": "NVDA", "horizon": "1w"}, headers={"Origin": "https://evil.example"}).status_code == 403


def test_costs_can_be_edited_and_reach_the_forecast_and_the_log(ready):
    with TestClient(create_app(ready, background=False), base_url="http://127.0.0.1") as c:
        assert c.post("/api/settings", json={"cost_US": 0.01}).status_code == 200
        assert c.get("/api/share/NVDA").json()["costs"]["round_trip_pct"] == pytest.approx(1.0)
        assert c.post("/api/settings", json={"cost_US": 0.5}).status_code == 422 and c.post("/api/settings", json={"x": 1}).status_code == 422
        assert c.get("/api/portfolio").json()["costs"] == {"UK": 0.006, "US": 0.01}
        assert c.get("/api/record").json()["horizons"]["1m"]["needed"] == 1600
        assert c.get("/api/log.csv").text.startswith("id,ticker,horizon")


def test_alerts_are_raised_once_and_can_be_marked_seen(ready):
    ready.clock += timedelta(minutes=1)
    story(ready.conn, "boom", "NVDA", ready.clock - timedelta(minutes=5), label={"at": ready.clock - timedelta(minutes=1)}, title="Nvidia raises its forecast sharply")
    ready.rebuild(ready.conn)
    ready.rebuild(ready.conn)
    with TestClient(create_app(ready, background=False), base_url="http://127.0.0.1") as c:
        got = [a for a in c.get("/api/alerts").json()["alerts"] if a["kind"] == "news"]
        assert len(got) == 1 and "Nvidia raises" in got[0]["text"] and c.get("/api/overview").json()["unseen_alerts"] >= 1
        c.post("/api/alerts/seen")
        assert c.get("/api/overview").json()["unseen_alerts"] == 0 and c.get("/api/alerts").json()["unseen"] == 0


def test_the_portfolio_chart_values_each_day_and_the_tracker(ready):
    p = buy(ready, amount=400)
    close_day(ready, "2026-12-17")
    ready.clock = datetime(2026, 12, 18, 22, 30, tzinfo=UTC)
    spy = now_price(ready, "SPY")
    close_day(ready, "2026-12-18", {"NVDA": p["price"] * 1.1, "SPY": spy * 1.02})
    first, second = ready.portfolio_page(ready.conn)["history"]
    assert first["portfolio"] == pytest.approx(10000 - p["cost"]) and second["portfolio"] == pytest.approx(10000 - 400 + (400 - p["cost"]) * 1.1)
    assert first["tracker"] == pytest.approx(10000 * 0.998) and second["tracker"] == pytest.approx(10000 * 0.998 * 1.02)


def test_a_share_no_longer_followed_keeps_its_record_and_gets_nothing_new(ready):
    """What happened to the UK shares on 30 December 2026."""
    conn, old = ready.conn, "AZN"
    ready.clock = NOW
    everything_fresh(ready, calendars.session_close_utc("US", "2026-12-16"))
    ready.rebuild(conn)
    # Forecasts, a holding and a waiting order made while it was followed.
    for h, target in (("1d", "2026-12-17"), ("1w", "2026-12-23")):
        p = conn.execute("SELECT * FROM forecasts WHERE ticker='NVDA' AND horizon=?", (h,)).fetchone()
        conn.execute("INSERT INTO forecasts(ticker,horizon,made_at,official,base_price,base_price_time,target_date,model_version,payload) VALUES(?,?,?,1,100,'2026-12-16T16:30:00Z',?,?,?)",
                     (old, h, p["made_at"], target, p["model_version"], json.dumps(json.loads(p["payload"]) | {"unit": "pence"})))
    for d, c in (("2026-12-16", 100), ("2026-12-17", 102)):
        conn.execute("INSERT INTO prices_daily VALUES(?,?,?,?,1,'GBP','pence','yahoo','2026-12-17T20:00:00Z')", (old, d, c, c))
    conn.execute("INSERT INTO quotes VALUES(?,102,100,'GBP','pence','2026-12-17T16:30:00Z','2026-12-17T20:00:00Z','yahoo','End of day')", (old,))
    order = "INSERT INTO orders(created_at,ticker,side,horizon,placed_by,reason,amount,limit_price,valid_until,lower,upper,exit_by,snapshot) VALUES('2026-12-16T12:00:00Z',?,'buy','1w','you','x',200,200,?,90,110,'2026-12-23','{}')"
    conn.execute(order, (old, "2026-12-17"))
    conn.execute("UPDATE orders SET status='filled', filled_at='2026-12-16T12:05:00Z', price=100, unit='pence', shares=200, cost=1, cash=-201, base_day='2026-12-16' WHERE ticker=?", (old,))
    conn.execute(order, ("GSK", "2026-12-29"))
    conn.commit()
    close_day(ready, "2026-12-17")
    ready.clock = datetime(2026, 12, 24, 22, 30, tzinfo=UTC)
    ready.rebuild(conn)
    got = {r["horizon"]: (r["status"], r["reason"]) for r in results.log_rows(conn, ready.known) if r["ticker"] == old}
    assert got["1d"][0] == "scored" and got["1w"][0] == "no_price" and "stopped following" in got["1w"][1]
    page = ready.portfolio_page(conn)
    h = next(x for x in page["holdings"] if x["ticker"] == old)
    assert h["name"] == "AstraZeneca" and h["value"] == pytest.approx(204) and h["stale"] and h["followed"] is False and not h["selling"]
    assert page["orders"] == [] and page["cancelled"][0]["ticker"] == "GSK" and "no longer follows" in page["cancelled"][0]["note"]
    with pytest.raises(Refused, match="no longer follows"):
        ready.order(conn, "sell", old)
    assert old not in ready.pages and old in results.to_csv(results.log_rows(conn, ready.known))
