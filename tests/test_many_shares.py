"""Hundreds of shares and stories: only what changed is worked out again, and the answer is the same as working everything out."""
import copy
import json
import threading
from datetime import timedelta

import httpx
import pytest
from test_data_helpers import KEYS, SHARES, bars, client, make_cfg
from test_data_news import conn  # noqa: F401
from test_integration_app import NOW, fill, set_price, sources_ok, story, svc  # noqa: F401

from stocker import db, filings, ranges, refresh, service
from stocker.adapters import alpaca, gdelt
from stocker.adapters.base import Story
from stocker.adapters.text import match_tickers
from stocker.service import Service, public


@pytest.fixture
def built(svc):  # noqa: F811
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    svc.rebuild(svc.conn)
    return svc


def later(svc, seconds=30):  # noqa: F811
    svc.clock += timedelta(seconds=seconds)
    return svc.clock


def test_only_the_shares_a_story_matters_to_are_made_again(built):
    before = dict(built.pages)
    now = later(built)
    story(built.conn, "a", "NVDA", now - timedelta(minutes=5), label={})
    built.rebuild(built.conn, full=False)
    remade = {t for t in before if built.pages[t] is not before[t]}
    assert remade == {t for t, s in built.shares.items() if s["category"] == "ai_chips"} and not built.waits
    part = copy.deepcopy(built.pages)
    built.rebuild(built.conn)
    assert {t: part[t]["forecasts"] for t in remade} == {t: built.pages[t]["forecasts"] for t in remade}
    assert part["NVDA"]["stories"] == built.pages["NVDA"]["stories"] and part["NVDA"]["stories"][0]["id"] == "a"


def test_a_tiny_price_change_shows_in_the_list_and_a_larger_one_makes_the_forecast_again(built):
    price = built.pages["AMD"]["share"]["price"]
    for change, again in ((1.0005, False), (1.004, True)):
        before, now = built.pages["AMD"], later(built)
        set_price(built, "AMD", price * change, now)
        built.rebuild(built.conn, full=False, news=False)
        assert (built.pages["AMD"] is not before) == again
        assert next(r for r in built.front["shares"] if r["ticker"] == "AMD")["price"] == pytest.approx(price * change)


def test_pages_are_made_again_as_their_stories_age(built):
    before = dict(built.pages)
    later(built, 660)
    built.rebuild(built.conn, full=False, news=False)
    assert all(built.pages[t] is not before[t] for t in before)


def test_a_change_of_costs_reaches_every_page(built):
    built.save_settings(built.conn, {"cost_US": 0.03})
    built.rebuild(built.conn, full=False)
    assert json.dumps(built.pages["NVDA"]["plan"]) and all("3" in json.dumps(p["plan"]) for p in built.pages.values())
    part = {t: p["plan"] for t, p in built.pages.items()}
    built.rebuild(built.conn)
    assert part == {t: p["plan"] for t, p in built.pages.items()}


def test_when_there_is_too_much_for_one_update_the_rest_follows_at_once(built, monkeypatch):
    monkeypatch.setattr(service, "PASS_SECONDS", 0)
    built.shares = {f"{t}{i}" if i else t: {**s, "core": not i, "id": f"{t}{i}" if i else t} for i in range(3) for t, s in built.shares.items()}
    built.known = {**built.known, **built.shares}
    with built.conn:
        for t, s in built.shares.items():
            if not s["core"]:
                for table, col in (("quotes", "symbol"), ("prices_daily", "symbol")):
                    cols = [r[1] for r in built.conn.execute(f"PRAGMA table_info({table})")]
                    built.conn.execute(f"INSERT INTO {table} SELECT {','.join('?' if c == col else c for c in cols)} FROM {table} WHERE {col}=?", (t, t[:-1]))
    built.pages, built.marks = {}, {}
    built.rebuild(built.conn)
    assert len(built.pages) == 150
    now = later(built)
    with built.conn:
        built.conn.execute("INSERT INTO stories VALUES('w','gdelt','w','https://example.com/w','example.com','US widens sanctions on oil',NULL,?,?,0.9,1,'w','news')", (db.to_iso(now),) * 2)
        built.conn.execute("INSERT INTO story_categories VALUES('w','world')")
        built.conn.execute("INSERT INTO labels VALUES('w','sanctions or tariffs','energy','[]',-1,1,1,0.8,'supply','why','US','stub/p2',?,'ok',NULL)", (db.to_iso(now),))
    before, rounds = dict(built.pages), 0
    built.rebuild(built.conn, full=False)
    assert sum(built.pages[t] is not before[t] for t in before) == 60 and built.waits
    while built.waits:
        later(built, 1)
        built.rebuild(built.conn, full=False, news=False)
        rounds += 1
    assert rounds == 2 and all(built.pages[t] is not before[t] for t in before)


def test_every_share_gets_one_saved_forecast_also_when_made_in_parts(built):
    n = built.conn.execute("SELECT COUNT(*), COUNT(DISTINCT ticker || horizon) FROM forecasts WHERE official=1").fetchone()
    assert tuple(n) == (150, 150)
    for _ in range(2):
        later(built, 700)
        built.rebuild(built.conn, full=False)
    assert built.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 150


def test_reopening_after_the_close_saves_nothing_until_the_models_and_news_are_ready(svc, monkeypatch):  # noqa: F811
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    monkeypatch.setattr(svc, "_loop", lambda *a: None)
    svc.start()

    def saved():
        return svc.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0]
    assert svc.pages["NVDA"]["forecasts"] and saved() == 0
    svc.tried = {"news", "ranges"}
    later(svc, 5)
    svc.rebuild(svc.conn, full=False)
    assert saved() == 150


def test_reading_only_what_is_new_gives_the_same_stories(built):
    def add(i, minutes, **kw):
        story(built.conn, f"s{i}", ["NVDA", "XOM", "JPM"][i % 3], built.clock + timedelta(minutes=minutes), **kw)

    for i in range(6):
        add(i, -60 * i - 1, label={} if i % 2 else None)
    built._stories(built.conn, built.clock)
    steps = [lambda: add(10, -3), lambda: add(11, 2, label={}), lambda: story(built.conn, "copy", "NVDA", built.clock, label=None),
             lambda: built.conn.execute("UPDATE stories SET cluster_id='s1' WHERE id='copy'"), lambda: add(12, 0, label={"direction": -0.5}),
             lambda: built.conn.execute("INSERT INTO story_tickers VALUES('s2','AMD')"), lambda: None, lambda: later(built, 7200),
             lambda: built.conn.execute("DELETE FROM labels WHERE cluster_id='s3'")]
    for k, step in enumerate(steps):
        step()
        built.conn.commit()
        if k == 3:
            built.read = None  # a story never changes its group in the app, so this is only a fresh start
        later(built, 61)
        part, unread, waiting = [public(s) for s in built._stories(built.conn, built.clock, again=False)], built.unread, built.waiting
        assert part == [public(s) for s in built._stories(built.conn, built.clock)] and (unread, waiting) == (built.unread, built.waiting), k


def test_the_full_list_builds_before_any_price_has_arrived(tmp_path):
    s = Service(tmp_path / "all.db", now=lambda: NOW)
    c = s.connect()
    s.rebuild(c)
    assert len(s.pages) == len(SHARES["shares"]) >= 490 and {r["price"] for r in s.front["shares"]} == {None}
    c.close()


def test_the_lab_keeps_to_the_shares_its_trials_began_with(svc):  # noqa: F811
    full = Service(svc.path, cfg=refresh.load_config(), now=lambda: NOW)
    assert full.lab.ids == {s["id"] for s in SHARES["shares"] if s.get("core")} and len(full.lab.ids) == 50 and len(full.shares) > 490
    assert full.lab.covers("NVDA") and not full.lab.covers("BA.US")


def test_a_newly_listed_share_does_not_blank_its_sector(built):
    with built.conn:
        built.conn.execute("DELETE FROM prices_daily WHERE symbol='AMD' AND date < '2026-12-01'")
    assert 0 < built.conn.execute("SELECT COUNT(*) FROM prices_daily WHERE symbol='AMD'").fetchone()[0] < 15
    built.rebuild(built.conn)
    ok = next(x for x in built.pages["NVDA"]["forecasts"] if x["horizon"] == "1d")
    assert next(x for x in ok["factors"] if x["key"] == "reversal")["available"] and built._snap_back(built.conn).get("NVDA") is not None


# ---------- sources ----------

def test_a_symbol_alpaca_does_not_know_is_left_out_and_the_rest_arrive(conn, monkeypatch):
    monkeypatch.setattr(alpaca, "_UNKNOWN", {})
    symbols = [s["alpaca"] for s in SHARES["shares"]]
    good = bars({s: {"2026-12-18": 10.0, "2026-12-21": 11.0} for s in symbols})

    def answer(r):
        asked = r.url.params["symbols"].split(",")
        assert len(asked) <= 100
        return httpx.Response(400, json={"message": "invalid symbol"}) if {"NVDA", "ZTS"} & set(asked) else good(r)
    c, cfg = client(answer), make_cfg(env=KEYS, only=["alpaca"])
    ctx = refresh._ctx(conn, c, cfg)
    got = alpaca.get_bars(ctx, symbols, (NOW - timedelta(days=9)).date(), "all")
    assert {s for s, v in got.items() if not v} == {"NVDA", "ZTS"} and len(got) == len(symbols)
    before = len(c.calls)
    alpaca.get_bars(ctx, symbols, (NOW - timedelta(days=9)).date(), "all")
    assert len(c.calls) - before == 5 and set(alpaca._UNKNOWN) == {"NVDA", "ZTS"}  # not asked for again today


def test_when_alpaca_refuses_the_question_itself_it_is_not_asked_hundreds_of_times(conn, monkeypatch):
    monkeypatch.setattr(alpaca, "_UNKNOWN", {})
    c = client(lambda r: httpx.Response(400, json={"message": "bad request"}))
    with pytest.raises(Exception, match="refused|400"):
        alpaca.get_bars(refresh._ctx(conn, c, make_cfg(env=KEYS, only=["alpaca"])), [s["alpaca"] for s in SHARES["shares"]], NOW.date(), "all")
    assert len(c.calls) <= 20 and not alpaca._UNKNOWN


def test_a_waiting_news_source_does_not_lock_the_database(tmp_path):
    """GDELT once marked its files as read, then waited for another source to finish storing, which waited for the database."""
    path = tmp_path / "t.db"
    a, b = db.connect(path), db.connect(path)
    b.execute("PRAGMA busy_timeout=300")
    ctx = refresh._ctx(a, None, make_cfg())
    ctx.notes.append(("INSERT INTO gdelt_files VALUES(?,?,?,?)", [("20261221210000", "x", "read", 0)]))
    s = Story(source="gdelt", source_story_id="1", url="https://www.reuters.com/1", title="Nvidia raises its forecast", published_at=ctx.now(), tickers={"NVDA"})
    done = []
    with refresh._STORING:  # another source is storing
        t = threading.Thread(target=lambda: done.append(refresh.store_stories(ctx, [s])))
        t.start()
        t.join(0.2)
        with b:
            b.execute("INSERT INTO settings VALUES('x','1')")  # raised "database is locked" before
    t.join(5)
    assert done == [1] and b.execute("SELECT COUNT(*) FROM gdelt_files").fetchone()[0] == 1 and not ctx.notes
    a.close()
    b.close()


def test_no_source_writes_before_its_stories_are_ready(conn, monkeypatch):
    monkeypatch.setattr(gdelt, "due_files", lambda ctx: ["20261221210000"])
    monkeypatch.setattr(gdelt, "parse", lambda body, ctx: [])
    ctx = refresh._ctx(conn, client(lambda r: httpx.Response(200, content=b"x")), make_cfg(only=["gdelt"]))
    gdelt.fetch_stories(ctx)
    assert not conn.in_transaction and len(ctx.notes) == 1


def test_profit_is_found_when_a_company_changes_the_name_it_files_it_under():
    """Broadcom's filings use ProfitLoss since its 2025 year. The older names stop at November 2024."""
    def year(v, end, filed):
        return {"start": f"{int(end[:4]) - 1}{end[4:]}", "end": end, "val": v, "filed": filed, "form": "10-K"}

    def facts(**tags):
        return [{"facts": {"us-gaap": {k: {"units": {"USD": v}} for k, v in tags.items()}, "dei": {}}}]

    def profit(**tags):
        return next(r.fact.value for r in filings.read(facts(**tags), NOW.date(), False) if r.item == "net_profit")
    old, new = year(5.9e9, "2024-11-03", "2024-12-20"), year(45.466e9, "2026-11-01", "2026-12-18")
    assert profit(NetIncomeLoss=[old], ProfitLoss=[old, new]) == 45.466e9
    assert profit(NetIncomeLoss=[year(44e9, "2026-11-01", "2026-12-18")], ProfitLoss=[new]) == 44e9  # without the share of outside owners, where it is given


@pytest.mark.parametrize("title,want", [
    ("Honeywell Aerospace wins engine order", {"HONA"}), ("Honeywell raises profit forecast", {"HON"}), ("Honeywell and Honeywell Aerospace shares rise", {"HON", "HONA"}),
    ("Boeing wins order for 50 jets", {"BA.US"}), ("BAE Systems wins submarine contract", set()), ("Tractor Supply shares fall after results", {"TSCO.US"}),
    ("Target shares jump after earnings beat", {"TGT"}), ("Police target gangs in city raid", set()), ("Ford recalls 100,000 trucks", {"F"}), ("Harrison Ford returns to the screen", set()),
    ("Visa shares slip after results", {"V"}), ("How to apply for a student visa", set())])
def test_names_that_are_also_ordinary_words(title, want):
    assert match_tickers(title, SHARES["shares"]) == want


def test_the_core_shares_are_the_first_fifty():
    core = ranges.core_shares(SHARES)
    assert len(core) == ranges.FULL_SHARES == 50 and core == SHARES["shares"][:50]
