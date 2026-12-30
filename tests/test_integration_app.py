"""The joined app: no internet, a fixed clock and made-up prices."""
import json
import math
import random
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stocker import calendars, db, methods, ranges, refresh
from stocker.api import create_app
from stocker.service import Service, public

NOW = datetime(2026, 12, 16, 22, 30, tzinfo=UTC)  # Wednesday, both markets closed for the day


def fill(conn, cfg, now=NOW, days=420):
    rnd = random.Random(1)
    c = cfg["shares"]
    items = [(s["id"], s["market"], "pence" if s["market"] == "UK" else "dollars") for s in c["shares"]]
    items += [(b["id"], m, "pence" if m == "UK" else "dollars") for m, b in c["benchmarks"].items()]
    items += [(m["id"], "US", "index") for m in c["macro"].values()]
    for s in c["shares"]:
        for item in ("operating_profit", "net_profit", "total_assets", "equity", "debt", "cash", "shares"):
            conn.execute("INSERT INTO accounts VALUES(?,?,?,?,?,?,?)", (s["id"], item, "balance", (now - timedelta(days=60)).date().isoformat(), rnd.uniform(1e9, 5e9), "USD", db.to_iso(now)))
    for sym, market, unit in items:
        last, p, cur = calendars.last_finished_session(market, now), 100.0, "GBP" if unit == "pence" else "USD"
        for d in calendars.sessions_between(market, last - timedelta(days=int(days * 1.45)), last):
            p *= math.exp(rnd.gauss(0.0002, 0.015))
            conn.execute("INSERT INTO prices_daily VALUES(?,?,?,?,?,?,?,?,?)", (sym, d.isoformat(), p, p, 1, cur, unit, "alpaca", db.to_iso(now)))
        conn.execute("INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?)", (sym, p, p / 1.01, cur, unit, db.to_iso(calendars.session_close_utc(market, last)), db.to_iso(now), "alpaca", "End of day"))
    conn.commit()


def story(conn, sid, ticker, published, seen=None, *, label=None, source="gdelt", may=1, title=None, category=None):
    seen = seen or published
    conn.execute("INSERT INTO stories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (sid, source, sid, "https://example.com/" + sid, "example.com", title or f"Story {sid}", None,
                 db.to_iso(published), db.to_iso(seen), 0.9, may, sid, "news"))
    if ticker:
        conn.execute("INSERT INTO story_tickers VALUES(?,?)", (sid, ticker))
    if category:
        conn.execute("INSERT INTO story_categories VALUES(?,?)", (sid, category))
    if label is not None:
        d = {"event_type": "earnings", "category": "ai_chips", "tickers": [ticker] if ticker else [], "direction": 1.0, "at": seen} | label
        conn.execute("INSERT INTO labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (sid, d["event_type"], d["category"], json.dumps(d["tickers"]), d["direction"], 1, 1, 0.8,
                     "revenue", "why", "Story", "stub/p2", db.to_iso(d["at"]), "ok", None))
    conn.commit()


def sources_ok(conn, now=NOW, error=None):
    for s in ("gdelt", "edgar", "labeller", "alpaca"):
        conn.execute("INSERT OR REPLACE INTO source_status VALUES(?,?,?,?,900,1,0,NULL)", (s, db.to_iso(now), db.to_iso(now), error if s == "labeller" else None))
    conn.commit()


def core_config():
    """The first 50 shares, which keeps these tests quick. tests/test_many_shares.py covers the full list."""
    cfg = refresh.load_config()
    cfg["shares"]["shares"] = ranges.core_shares(cfg["shares"])
    return cfg


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path / "t.db", cfg=core_config(), now=lambda: s.clock)
    s.clock = NOW
    s.conn = s.connect()
    yield s
    s.conn.close()


def factor(svc, ticker, key, h="1w"):
    f = next(x for x in svc.pages[ticker]["forecasts"] if x["horizon"] == h)
    return next(x for x in f["factors"] if x["key"] == key)


def test_empty_database_shows_missing_not_made_up(svc):
    svc.rebuild(svc.conn)
    for s in svc.front["shares"]:
        assert s["price"] is None and s["forecasts"] is None and s["price_reason"]
    assert svc.front["lead_ticker"] is None
    assert svc.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 0


def test_every_page_builds_and_adds_up(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    story(svc.conn, "a", "NVDA", NOW - timedelta(hours=3), label={})
    svc.rebuild(svc.conn)
    json.dumps([svc.front, svc.pages, [public(s) for s in svc.news]], allow_nan=False)
    for p in svc.pages.values():
        for f in p["forecasts"]:
            assert abs(f["drift"] + sum(x["contribution"] for x in f["factors"]) - f["mu"]) < 1e-12
            assert set(f["ranges"]) == {"50", "80", "95"}
            assert "simpler formula" in " ".join(f["warnings"])  # no long history here, and the page says so
            ids = {i for x in f["factors"] for i in x["story_ids"]}
            assert ids <= {s["id"] for s in p["stories"]}
    assert (factor(svc, "NVDA", "company_news")["z"] or 0) > 0, factor(svc, "NVDA", "company_news")["reason"]
    assert factor(svc, "AMD", "sector_news")["story_ids"] == ["a"]
    assert factor(svc, "AMD", "company_news")["z"] == 0  # looked, and found nothing


def test_quality_and_value_reaches_the_forecast_and_the_page(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    for t, p in svc.pages.items():
        if sum(s["category"] == p["share"]["category"] for s in svc.shares.values()) < 6:
            continue  # only some shares are followed here
        q, a = factor(svc, t, "quality", "1m"), p["accounts"]
        assert q["available"] and q["z"] == a["z"] and q["weight"] == 0.2, t
        assert {x["ticker"] for x in a["peers"]} == {k for k, s in svc.shares.items() if s["category"] == p["share"]["category"]}
        assert any(m["title"] == "Company quality and value: z" for f in p["forecasts"] for m in f["maths"])
    for cat in {p["share"]["category"] for p in svc.pages.values() if p["accounts"] and p["accounts"]["z"] is not None}:  # ranks within a sector cancel out, so no sector is favoured as a whole
        assert abs(sum(svc.pages[t]["accounts"]["z"] for t, s in svc.shares.items() if s["category"] == cat)) < 1e-9
    with svc.conn:
        svc.conn.execute("DELETE FROM accounts WHERE ticker='NVDA'")
    svc.rebuild(svc.conn)
    q = factor(svc, "NVDA", "quality", "1m")
    assert not q["available"] and q["contribution"] == 0 and "not arrived" in q["reason"] and svc.pages["NVDA"]["accounts"] is None


def test_large_moves_are_worked_out_again_only_for_new_prices(svc, monkeypatch):
    from stocker.quant import moves
    fill(svc.conn, svc.cfg)
    svc.rebuild(svc.conn)
    before, calls, real = svc.pages["NVDA"]["moves"], [], moves.unusual_moves
    monkeypatch.setattr(moves, "unusual_moves", lambda *a: calls.append(1) or real(*a))
    svc.rebuild(svc.conn)
    assert not calls and svc.pages["NVDA"]["moves"] == before
    with svc.conn:
        svc.conn.execute("UPDATE prices_daily SET adj_close=adj_close*1.2 WHERE symbol='NVDA' AND date=(SELECT MAX(date) FROM prices_daily WHERE symbol='NVDA')")
    svc.rebuild(svc.conn)
    assert len(calls) == 3 and svc.pages["NVDA"]["moves"] != before


def test_forecast_cannot_use_a_story_or_label_from_later(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    story(svc.conn, "late", "NVDA", NOW - timedelta(hours=5), seen=NOW + timedelta(minutes=1), label={})
    story(svc.conn, "late_label", "NVDA", NOW - timedelta(hours=5), label={"at": NOW + timedelta(minutes=1)})
    svc.rebuild(svc.conn)
    f = factor(svc, "NVDA", "company_news")
    assert f["story_ids"] == [] and not f["available"]  # one story is known to be waiting, so "no news" would be untrue
    assert "late" not in {s["id"] for s in svc.news}


def test_news_waits_until_most_of_the_shortlist_is_read(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    when = NOW - timedelta(hours=3)
    for i in range(3):
        story(svc.conn, f"s{i}", "NVDA", when, label={"event_type": f"type{i}"} if i < 2 else None)
    svc.rebuild(svc.conn)
    f = factor(svc, "NVDA", "company_news")
    assert f["z"] is None and "has read 67%" in f["reason"]  # two of three equal stories is below the 70% needed
    story(svc.conn, "s3", "NVDA", when, label={"event_type": "type3"})
    svc.rebuild(svc.conn)
    assert factor(svc, "NVDA", "company_news")["z"] > 0


def test_war_news_helps_defence_and_hurts_chips(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    story(svc.conn, "war", None, NOW - timedelta(hours=1), category="world", label={"event_type": "conflict", "category": None, "tickers": [], "direction": -0.9})
    svc.rebuild(svc.conn)
    d = {t: next(x for x in svc.pages[t]["forecasts"][0]["factors"] if x["key"] == "geopolitics") for t in ("LMT", "NVDA")}
    assert d["LMT"]["story_ids"] == d["NVDA"]["story_ids"] == ["war"]
    assert d["LMT"]["contribution"] >= 0 >= d["NVDA"]["contribution"] and d["LMT"]["contribution"] != d["NVDA"]["contribution"]


@pytest.mark.parametrize("break_it, words", [("gdelt", "sources were not working"), ("labeller", "not been labelled")])
def test_news_that_cannot_be_read_gives_no_view_and_says_why(svc, break_it, words):
    svc.rules = False  # the AI model is in use
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.conn.execute("UPDATE source_status SET last_ok_at=?, last_error='down' WHERE source=?", (db.to_iso(NOW - timedelta(hours=9)), break_it))
    svc.conn.commit()
    svc.rebuild(svc.conn)
    s = svc.pages["PFE"]["share"]
    assert s["suggestion"]["label"] == "No view" and words in s["suggestion"]["reason"] and s["price"]


def test_stale_price_blocks_suggestions_and_saving(svc):
    fill(svc.conn, svc.cfg, now=NOW - timedelta(days=5))
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    for p in svc.pages.values():
        assert p["share"]["stale"] and {x["label"] for x in p["plan"].values()} == {"No view"}
    assert svc.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 0


def test_forecasts_are_saved_once_a_day_and_never_changed(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    for m in (0, 5, 50):
        svc.clock = NOW + timedelta(minutes=m)
        svc.rebuild(svc.conn)
    assert svc.conn.execute("SELECT COUNT(*), COUNT(DISTINCT ticker||horizon) FROM forecasts").fetchone()[:] == (3 * len(svc.shares),) * 2
    assert svc.conn.execute("SELECT DISTINCT target_date FROM forecasts WHERE ticker='PFE' AND horizon='1d'").fetchone()[0] == "2026-12-17"
    for sql in ("UPDATE forecasts SET base_price=1", "DELETE FROM forecasts"):
        with pytest.raises(sqlite3.DatabaseError):
            svc.conn.execute(sql)
    assert svc.pages["PFE"]["changed_since"] == []


def test_days_with_the_app_closed_are_listed_and_not_filled_in(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.conn.execute("INSERT INTO app_sessions VALUES(1,?,?)", (db.to_iso(NOW), db.to_iso(NOW + timedelta(hours=1))))
    svc.conn.commit()
    svc.rebuild(svc.conn)
    svc.clock = NOW + timedelta(days=2, hours=1)
    svc.rebuild(svc.conn)
    log = svc.log_page(svc.conn, None)
    assert {"date": "2026-12-17", "reason": "US: App closed"} in log["gaps"]
    assert {r["made_at"][:10] for r in log["rows"]} == {"2026-12-16"}


def test_nothing_is_saved_while_the_market_is_open(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.clock = datetime(2026, 12, 17, 15, 0, tzinfo=UTC)
    svc.conn.execute("UPDATE quotes SET price_time=?", (db.to_iso(svc.clock),))
    svc.conn.commit()
    svc.rebuild(svc.conn)
    assert not svc.pages["PFE"]["share"]["stale"]
    assert svc.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 0


def test_after_a_start_the_official_forecast_waits_for_the_models_and_the_news(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)

    def saved():
        svc.rebuild(svc.conn)
        return svc.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0]

    svc.started = NOW
    assert saved() == 0
    svc.tried = {"news", "ranges"}
    svc.conn.execute("DELETE FROM labels")
    story(svc.conn, "w", "PFE", NOW - timedelta(hours=1), title="Pfizer cuts its profit forecast")
    everyone = 3 * len(svc.shares)
    assert saved() == everyone - 3  # Pfizer's only story has not been read yet
    svc.clock = NOW + timedelta(minutes=16)
    assert saved() == everyone


def test_closing_early_still_saves_what_was_on_screen(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.started = NOW
    svc.rebuild(svc.conn)
    svc.close()
    assert svc.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 3 * len(svc.shares)


def test_the_better_range_model_is_used_when_it_can_be_trained(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.conn.executescript(ranges.SCHEMA)
    rnd = random.Random(2)
    for sym in svc.shares:
        p, last = 100.0, calendars.last_finished_session("US", NOW)
        for d in calendars.sessions_between("US", "2024-06-03", last):
            o, p = p, p * math.exp(rnd.gauss(0, 0.015))
            svc.conn.execute("INSERT INTO bars VALUES(?,?,?,?,?,?)", (sym, d.isoformat(), o, max(o, p) * 1.003, min(o, p) * 0.997, p))
    svc.conn.commit()
    ranges.save_market(svc.conn, svc.cfg["shares"])
    svc.range_model = ranges.RangeModel(svc.conn, svc.cfg["shares"])
    svc.rebuild(svc.conn)
    f = svc.pages["PFE"]["forecasts"][1]
    assert f["range_model"]["name"].startswith("Average") and f["model_version"].endswith("ranges-4")
    assert 0.010 < f["sigma_d"] < 0.022  # the made-up prices move 1.5% a day
    assert all(v for k, v in f["by_method"].items() if k not in methods.CLAUDE) and set(f["by_method"]) == set(methods.METHODS)
    by = svc.pages["PFE"]["share"]["by_method"]
    assert "ledger" not in by and by["har"]["1w"]["range80"] == pytest.approx(f["by_method"]["har"]["ranges"]["80"], rel=1e-6)
    saved = {r["method"]: r["p_up"] for r in svc.conn.execute("SELECT m.* FROM method_forecasts m JOIN forecasts f ON f.id=m.forecast_id WHERE f.ticker='PFE' AND f.horizon='1w'")}
    assert saved == {k: v["p_up"] for k, v in f["by_method"].items() if v}
    # The replay learns only from the time before it starts, and its answers match the real later price.
    svc.replays = ranges.replay(svc.conn, svc.cfg["shares"], 0.0002, svc._shape)
    past = svc.past_page(svc.conn, "PFE")
    close = {r["date"]: r["close"] for r in svc.conn.execute("SELECT date, close FROM bars WHERE symbol='PFE'")}
    assert set(past["replay"]["1w"]) == set(ranges.REPLAYED) and len(past["replay"]["1m"]["har"]) > 40
    for made, due, price, low, high, end in past["replay"]["1w"]["ledger"]:
        assert low < price < high and close[made] == price and close[due] == end and made < due
    assert len(past["saved"]) == 3 and set(past["saved"][0]["by"]) == set(methods.METHODS) - set(methods.CLAUDE) and past["saved"][0]["status"] is None
    # One share a week behind must fall back, not use old inputs.
    day, x = svc.range_model.last["MRK"]
    svc.range_model.last["MRK"] = ("2026-12-01", x)
    svc.rebuild(svc.conn)
    assert svc.pages["MRK"]["forecasts"][1]["range_model"]["name"].startswith("Exponentially")


def test_api_answers_this_computer_only(svc):
    fill(svc.conn, svc.cfg)
    svc.rebuild(svc.conn)
    c = TestClient(create_app(svc, background=False), base_url="http://127.0.0.1:8765")
    for path in ("/api/overview", "/api/news", "/api/news?category=banks", "/api/share/PFE", "/api/log", "/api/log?ticker=PFE", "/api/sources", "/api/methods", "/api/past/PFE", "/"):
        assert c.get(path).status_code == 200, path
    assert c.get("/api/share/NOPE").status_code == 404 and c.get("/api/past/NOPE").status_code == 404
    assert c.get("/api/overview", headers={"host": "evil.example"}).status_code == 403
    assert c.post("/api/refresh", headers={"origin": "https://evil.example"}).status_code == 403


def test_methods_are_scored_side_by_side_after_the_target_day(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    by = svc.pages["PFE"]["forecasts"][0]["by_method"]
    assert by["riskmetrics"] and by["drift"] and by["trend"] and by["har"] is None  # no long price history in this test
    assert methods.live(svc.conn) == {k: {} for k in methods.METHODS}
    f = svc.conn.execute("SELECT id FROM forecasts WHERE ticker='PFE' AND horizon='1d'").fetchone()[0]
    spare = svc.conn.execute("SELECT low80, high80, low95, high95 FROM method_forecasts WHERE forecast_id=? AND method='ledger'", (f,)).fetchone()
    for k in methods.METHODS:  # give every method a forecast, one of them far off
        low, high = (1.0, 2.0) if k == "garch" else spare[:2]
        svc.conn.execute("INSERT OR REPLACE INTO method_forecasts VALUES(?,?,?,?,?,?,?)", (f, k, 0.6, low, high, spare[2], spare[3]))
    svc.conn.execute("INSERT INTO results(forecast_id, scored_at, status, final_price, ret, in50, in80, in95) VALUES(?,?,'scored',?,0.001,1,1,1)",
                     (f, db.to_iso(NOW), svc.pages["PFE"]["share"]["price"]))
    got = methods.live(svc.conn)
    assert got["har"]["1d"]["n"] == 1 and got["har"]["1d"]["in80"] == 1 and got["garch"]["1d"]["in80"] == 0
    assert got["har"]["1d"]["brier"] == pytest.approx(0.16) and got["garch"]["1d"]["score"] > got["har"]["1d"]["score"]


def test_the_front_page_says_what_changed_since_the_last_visit(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc._remember(svc.conn, NOW)
    svc.rebuild(svc.conn)
    assert svc.front["since"] is None  # the first visit has nothing to compare with
    svc.clock = NOW + timedelta(hours=20)
    svc._remember(svc.conn, svc.clock)
    svc.conn.execute("UPDATE quotes SET price = price * 1.1 WHERE symbol='PFE'")
    story(svc.conn, "n", "PFE", svc.clock)
    svc.rebuild(svc.conn)
    s = svc.front["since"]
    assert s["at"] == db.to_iso(NOW) and s["stories"] == 1 and s["shares"][0]["ticker"] == "PFE"
    assert s["shares"][0]["change_pct"] == pytest.approx(10) and s["shares"][0]["price_then"] < s["shares"][0]["price_now"]
    # Closing and opening again within minutes keeps the same starting point.
    svc.clock += timedelta(minutes=5)
    svc._remember(svc.conn, svc.clock)
    svc.rebuild(svc.conn)
    assert svc.front["since"]["at"] == db.to_iso(NOW)


def test_one_slow_ai_answer_does_not_blank_the_news(svc):
    svc.rules = False
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn, error="timed out")
    assert svc._news_status(svc.conn, "US", NOW + timedelta(minutes=10)) == "ok"
    assert svc._news_status(svc.conn, "US", NOW + timedelta(minutes=20)) == "not_labelled"


def test_every_start_and_the_button_ask_all_sources_at_once(svc):
    assert set(svc.wakes) == {"prices", *svc.sources} and {"gdelt", "edgar", "alpaca", "fed", "boe"} <= set(svc.sources) and "treasury" not in svc.sources
    assert all(svc._cfg(k).get("force") for k in svc.wakes) and not svc._cfg("gdelt").get("force")
    svc.clock = NOW
    assert svc.ask_now() and all(svc._cfg(k).get("force") and e.is_set() for k, e in svc.wakes.items())
    assert not svc.ask_now() and not svc._cfg("gdelt").get("force")  # not twice in a minute
    svc.clock += timedelta(minutes=2)
    assert svc.ask_now()


def test_an_update_applies_new_name_rules_to_stored_news(svc):
    shares = svc.cfg["shares"]["shares"]
    story(svc.conn, "a", None, NOW, title="Wells Fargo to close 40 branches", category="banks", label={})
    story(svc.conn, "b", "INTC", NOW, title="INVESTOR ALERT: Pomerantz Law Firm Reminds Investors in Intel", category="ai_chips", label={})
    story(svc.conn, "c", "NVDA", NOW, title="Nvidia opens a plant", category="ai_chips", label={})
    svc.conn.execute("INSERT INTO gdelt_files VALUES('20261216220000','x','read',3)")
    assert refresh.relink_stories(svc.conn, shares) == 2
    assert {tuple(r) for r in svc.conn.execute("SELECT * FROM story_tickers")} == {("a", "WFC"), ("c", "NVDA")}
    assert [r[0] for r in svc.conn.execute("SELECT cluster_id FROM labels")] == ["c"]  # the other two are read again
    assert not svc.conn.execute("SELECT 1 FROM gdelt_files").fetchone()  # so new shares get the last day's news
    assert {s["id"] for s in svc._stories(svc.conn, NOW)} == {"a", "c"}
    svc.conn.execute("INSERT INTO gdelt_files VALUES('20261216220000','x','read',3)")
    assert refresh.relink_stories(svc.conn, shares) == 0 and svc.conn.execute("SELECT 1 FROM gdelt_files").fetchone()


def test_unread_small_stories_never_push_out_the_shortlist(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    for i in range(260):
        story(svc.conn, f"n{i}", "NVDA", NOW - timedelta(minutes=10 + i))
    story(svc.conn, "old", "JPM", NOW - timedelta(days=2))
    svc.rebuild(svc.conn)
    got = TestClient(create_app(svc, background=False), base_url="http://127.0.0.1:8765").get("/api/news").json()["stories"]
    assert len([x for x in got if x["minor"]]) == 200 and [x["id"] for x in got if not x["minor"]][-1] == "old"


def test_no_probability_is_extreme(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    for i in range(5):
        story(svc.conn, f"s{i}", "NVDA", NOW - timedelta(minutes=10 + i), label={})
    svc.rebuild(svc.conn)
    assert all(0.4 < f["p_up"] < 0.62 for p in svc.pages.values() for f in p["forecasts"])


def test_a_story_that_names_a_share_but_affects_another_says_so(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    story(svc.conn, "both", "PFE", NOW - timedelta(hours=3), label={"tickers": ["PFE"], "category": "pharma", "direction": -1.0})
    svc.conn.execute("INSERT INTO story_tickers VALUES('both','MRK')")
    svc.conn.commit()
    svc.rebuild(svc.conn)
    got = {t: next(s for s in svc.pages[t]["stories"] if s["id"] == "both") for t in ("PFE", "MRK")}
    assert (got["PFE"]["direction"], got["MRK"]["direction"]) == (-1.0, None)
    assert "not judged to be about this share" in got["MRK"]["unscored_reason"]


def set_price(svc, ticker, price, at):
    svc.conn.execute("UPDATE quotes SET price=?, price_time=? WHERE symbol=?", (price, db.to_iso(at), ticker))
    svc.conn.commit()


def test_a_new_price_reaches_the_screen_without_new_forecasts(svc, monkeypatch):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    svc.find_ticks(svc.conn)
    monkeypatch.setattr(svc, "rebuild", lambda conn: pytest.fail("prices must not wait for forecasts"))
    c = TestClient(create_app(svc, background=False), base_url="http://127.0.0.1:8765")
    with c.websocket_connect("ws://127.0.0.1:8765/ws", headers={"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:8765"}) as ws:
        first = ws.receive_json()
        assert first["type"] == "prices" and "NVDA" in first["quotes"] and len(first["quotes"]) == svc.tick_no
        set_price(svc, "NVDA", 123.0, NOW + timedelta(seconds=3))
        assert svc.find_ticks(svc.conn) == 1 and svc.find_ticks(svc.conn) == 0
        got = ws.receive_json()
        prev = svc.conn.execute("SELECT prev_close FROM quotes WHERE symbol='NVDA'").fetchone()[0]
        assert got == {"type": "prices", "quotes": {"NVDA": {"price": 123.0, "price_time": db.to_iso(NOW + timedelta(seconds=3)), "change_pct": pytest.approx(100 * (123 / prev - 1))}}}


def test_forecasts_follow_news_at_once_and_prices_every_few_seconds(svc, monkeypatch):
    built = []
    monkeypatch.setattr(svc, "rebuild", lambda conn, full, news: built.append(news))
    monkeypatch.setattr(svc.stop, "wait", lambda s: False)
    clock = {"t": 1000.0}
    monkeypatch.setattr("stocker.service.time.monotonic", lambda: clock["t"])
    svc.built_at = 1000.0

    def step(after, *, news=False, moved=False):
        clock["t"] += after
        if news:
            svc.fresh.set()
        svc.moved |= moved
        before = len(built)
        svc._build_step(None, None)
        return len(built) > before

    assert not step(1) and step(0, news=True) and not svc.fresh.is_set()
    assert not step(2, moved=True) and step(4) and not svc.moved and not step(6) and step(25)


def test_a_slow_news_source_holds_nothing_up(svc, monkeypatch):
    """Every source has its own worker. One that never answers must not stop another's story from being read and shown."""
    import threading
    import time as clock
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    stuck = threading.Event()

    def fake(conn, client, cfg=None, only=None):
        if only == "gdelt_search":
            stuck.wait(20)
        if only == "gdelt" and not conn.execute("SELECT 1 FROM stories WHERE id='live'").fetchone():
            story(conn, "live", "PFE", svc.now(), title="Pfizer wins FDA approval for lung cancer drug", category="pharma")
            conn.commit()
            return {"ok": True, "new": 1, "sources": {}}
        return {"ok": True, "new": 0, "sources": {}}

    monkeypatch.setattr(refresh, "refresh_news", fake)
    monkeypatch.setattr(refresh, "refresh_prices", lambda *a: None)
    monkeypatch.setattr(svc, "_range_step", lambda *a: None)
    monkeypatch.setattr(svc, "_accounts_step", lambda *a: None)
    real = datetime.now(NOW.tzinfo)
    monkeypatch.setattr(svc, "now", lambda: NOW + (datetime.now(NOW.tzinfo) - real))
    svc.cfg = svc.cfg | {"now": svc.now}
    svc.start()
    try:
        began, got = clock.monotonic(), None
        while clock.monotonic() - began < 12 and not (got and got["scored"]):
            got = next((s for s in svc.pages.get("PFE", {}).get("stories") or [] if s["id"] == "live"), None)
            clock.sleep(0.05)
        assert got and got["scored"] and got["direction"] > 0
    finally:
        stuck.set()
        svc.close()


def test_figures_from_daily_closes_are_kept_until_a_close_changes(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    kept, page = svc.daily_cache, svc.pages["PFE"]
    set_price(svc, "PFE", svc.pages["PFE"]["share"]["price"] * 1.01, NOW)
    svc.rebuild(svc.conn)
    assert svc.daily_cache is kept and svc.pages["PFE"]["share"]["price"] != page["share"]["price"]
    svc.conn.execute("UPDATE prices_daily SET adj_close=adj_close*1.02 WHERE symbol='PFE' AND date=(SELECT MAX(date) FROM prices_daily WHERE symbol='PFE')")
    svc.conn.commit()
    svc.rebuild(svc.conn)
    assert svc.daily_cache is not kept
    # The same answer as an app that has just been opened.
    again = Service(svc.path, cfg=svc.cfg, now=lambda: NOW)
    again.conn = again.connect()
    again.rebuild(again.conn)
    assert again.pages["PFE"]["forecasts"] == svc.pages["PFE"]["forecasts"]
    again.conn.close()


def test_the_rules_read_news_without_an_ai_model_and_leave_saved_forecasts_alone(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    saved = [tuple(r) for r in svc.conn.execute("SELECT * FROM forecasts ORDER BY id")]
    svc.conn.execute("DELETE FROM source_status WHERE source='labeller'")
    story(svc.conn, "yes", "PFE", NOW - timedelta(hours=2), title="Pfizer wins FDA approval for lung cancer drug", category="pharma")
    story(svc.conn, "bbc", "PFE", NOW - timedelta(hours=2), title="Pfizer wins approval for a new drug", source="bbc", may=0, category="pharma")
    svc.conn.commit()
    refresh.read_by_rules(svc.conn, svc.cfg | {"now": lambda: NOW})
    svc.rebuild(svc.conn)
    got = {s["id"]: s for s in svc.pages["PFE"]["stories"]}
    assert got["yes"]["scored"] and not got["bbc"]["scored"] and "not score them" in got["bbc"]["unscored_reason"]
    assert svc.pages["PFE"]["plan"]["1w"]["label"] and "rules-1" in svc.pages["PFE"]["model_version"]
    assert [tuple(r) for r in svc.conn.execute("SELECT * FROM forecasts ORDER BY id")][:len(saved)] == saved
