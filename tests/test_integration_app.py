"""The joined app: no internet, a fixed clock and made-up prices."""
import json
import math
import random
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stocker import calendars, db, ranges, refresh
from stocker.api import create_app
from stocker.service import Service

NOW = datetime(2026, 12, 16, 22, 30, tzinfo=UTC)  # Wednesday, both markets closed for the day


def fill(conn, cfg, now=NOW, days=420):
    rnd = random.Random(1)
    c = cfg["shares"]
    items = [(s["id"], s["market"], "pence" if s["market"] == "UK" else "dollars") for s in c["shares"]]
    items += [(b["id"], m, "pence" if m == "UK" else "dollars") for m, b in c["benchmarks"].items()]
    items += [(m["id"], "US", "index") for m in (*c["macro"].values(), *c["currencies"].values())]
    for s in c["shares"]:
        for item in ("operating_profit", "net_profit", "total_assets", "equity", "debt", "cash", "shares"):
            conn.execute("INSERT INTO accounts VALUES(?,?,?,?,?,?,?)", (s["id"], item, "balance", (now - timedelta(days=60)).date().isoformat(), rnd.uniform(1e9, 5e9), "USD", db.to_iso(now)))
    for sym, market, unit in items:
        last, p, cur = calendars.last_finished_session(market, now), 100.0, "GBP" if unit == "pence" else "USD"
        for d in calendars.sessions_between(market, last - timedelta(days=int(days * 1.45)), last):
            p *= math.exp(rnd.gauss(0.0002, 0.015))
            conn.execute("INSERT INTO prices_daily VALUES(?,?,?,?,?,?,?,?,?)", (sym, d.isoformat(), p, p, 1, cur, unit, "yahoo", db.to_iso(now)))
        conn.execute("INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?)", (sym, p, p / 1.01, cur, unit, db.to_iso(calendars.session_close_utc(market, last)), db.to_iso(now), "yahoo", "End of day"))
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
    for s in ("gdelt", "edgar", "labeller", "yahoo"):
        conn.execute("INSERT OR REPLACE INTO source_status VALUES(?,?,?,?,900,1,0,NULL)", (s, db.to_iso(now), db.to_iso(now), error if s == "labeller" else None))
    conn.commit()


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path / "t.db", cfg=refresh.load_config(), now=lambda: s.clock)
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
    json.dumps([svc.front, svc.pages, svc.news], allow_nan=False)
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
        q, a = factor(svc, t, "quality", "1m"), p["accounts"]
        assert q["available"] and q["z"] == a["z"] and q["weight"] == 0.2, t
        assert {x["ticker"] for x in a["peers"]} == {k for k, s in svc.shares.items() if s["category"] == p["share"]["category"]}
        assert any(m["title"] == "Company quality and value: z" for f in p["forecasts"] for m in f["maths"])
    for cat in svc.cfg["shares"]["categories"]:  # ranks within a sector cancel out, so no sector is favoured as a whole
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
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.conn.execute("UPDATE source_status SET last_ok_at=?, last_error='down' WHERE source=?", (db.to_iso(NOW - timedelta(hours=9)), break_it))
    svc.conn.commit()
    svc.rebuild(svc.conn)
    s = svc.pages["AZN"]["share"]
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
    assert svc.conn.execute("SELECT DISTINCT target_date FROM forecasts WHERE ticker='AZN' AND horizon='1d'").fetchone()[0] == "2026-12-17"
    for sql in ("UPDATE forecasts SET base_price=1", "DELETE FROM forecasts"):
        with pytest.raises(sqlite3.DatabaseError):
            svc.conn.execute(sql)
    assert svc.pages["AZN"]["changed_since"] == []


def test_days_with_the_app_closed_are_listed_and_not_filled_in(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.conn.execute("INSERT INTO app_sessions VALUES(1,?,?)", (db.to_iso(NOW), db.to_iso(NOW + timedelta(hours=1))))
    svc.conn.commit()
    svc.rebuild(svc.conn)
    svc.clock = NOW + timedelta(days=2, hours=1)
    svc.rebuild(svc.conn)
    log = svc.log_page(svc.conn, None)
    assert {"date": "2026-12-17", "reason": "UK: App closed"} in log["gaps"] and {"date": "2026-12-17", "reason": "US: App closed"} in log["gaps"]
    assert {r["made_at"][:10] for r in log["rows"]} == {"2026-12-16"}


def test_nothing_is_saved_while_the_market_is_open(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.clock = datetime(2026, 12, 17, 15, 0, tzinfo=UTC)
    svc.conn.execute("UPDATE quotes SET price_time=?", (db.to_iso(svc.clock),))
    svc.conn.commit()
    svc.rebuild(svc.conn)
    assert not svc.pages["AZN"]["share"]["stale"]
    assert svc.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 0


def test_the_better_range_model_is_used_when_it_can_be_trained(svc):
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.conn.executescript(ranges.SCHEMA)
    rnd = random.Random(2)
    for sym, _, market in ranges._symbols(svc.cfg["shares"]):
        p = 20.0 if sym == "VIX" else 100.0
        last = calendars.last_finished_session(market, NOW)
        for d in calendars.sessions_between(market, "2024-06-03", last):
            o, p = p, p * math.exp(rnd.gauss(0, 0.015)) if sym != "VIX" else rnd.uniform(14, 26)
            svc.conn.execute("INSERT INTO bars VALUES(?,?,?,?,?,?)", (sym, d.isoformat(), o, max(o, p) * 1.003, min(o, p) * 0.997, p))
    svc.conn.commit()
    svc.range_model = ranges.RangeModel(svc.conn, svc.cfg["shares"])
    svc.rebuild(svc.conn)
    f = svc.pages["AZN"]["forecasts"][1]
    assert f["range_model"]["name"].startswith("Average") and f["model_version"].endswith("ranges-1")
    assert 0.010 < f["sigma_d"] < 0.022  # the made-up prices move 1.5% a day
    # One share a week behind must fall back, not use old inputs.
    day, x = svc.range_model.last["GSK"]
    svc.range_model.last["GSK"] = ("2026-12-01", x)
    svc.rebuild(svc.conn)
    assert svc.pages["GSK"]["forecasts"][1]["range_model"]["name"].startswith("Exponentially")


def test_api_answers_this_computer_only(svc):
    fill(svc.conn, svc.cfg)
    svc.rebuild(svc.conn)
    c = TestClient(create_app(svc, background=False), base_url="http://127.0.0.1:8765")
    for path in ("/api/overview", "/api/news", "/api/news?category=banks", "/api/share/AZN", "/api/log", "/api/log?ticker=AZN", "/api/sources", "/"):
        assert c.get(path).status_code == 200, path
    assert c.get("/api/share/NOPE").status_code == 404
    assert c.get("/api/overview", headers={"host": "evil.example"}).status_code == 403
    assert c.post("/api/refresh", headers={"origin": "https://evil.example"}).status_code == 403


def test_an_update_applies_new_name_rules_to_stored_news(svc):
    shares = svc.cfg["shares"]["shares"]
    story(svc.conn, "a", None, NOW, title="Barclays to close 40 branches", category="banks", label={})
    story(svc.conn, "b", "INTC", NOW, title="INVESTOR ALERT: Pomerantz Law Firm Reminds Investors in Intel", category="ai_chips", label={})
    story(svc.conn, "c", "NVDA", NOW, title="Nvidia opens a plant", category="ai_chips", label={})
    svc.conn.execute("INSERT INTO gdelt_files VALUES('20261216220000','x','read',3)")
    assert refresh.relink_stories(svc.conn, shares) == 2
    assert {tuple(r) for r in svc.conn.execute("SELECT * FROM story_tickers")} == {("a", "BARC"), ("c", "NVDA")}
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
    story(svc.conn, "old", "HSBA", NOW - timedelta(days=2))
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
    story(svc.conn, "both", "AZN", NOW - timedelta(hours=3), label={"tickers": ["AZN"], "category": "pharma", "direction": -1.0})
    svc.conn.execute("INSERT INTO story_tickers VALUES('both','PFE')")
    svc.conn.commit()
    svc.rebuild(svc.conn)
    got = {t: next(s for s in svc.pages[t]["stories"] if s["id"] == "both") for t in ("AZN", "PFE")}
    assert (got["AZN"]["direction"], got["PFE"]["direction"]) == (-1.0, None)
    assert "not about this share" in got["PFE"]["unscored_reason"]
