"""The Algorithm Lab joined to the app: approval, trial, the switch, failure and going back."""
import json
import math
import shutil
import sqlite3
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stocker import calendars, db, ranges
from stocker.api import create_app
from stocker.lab import plugins
from stocker.portfolio import Refused
from stocker.quant import lab as scores
from stocker.quant.common import NotAvailable
from tests.test_integration_app import NOW, fill, sources_ok, story, svc  # noqa: F401
from tests.test_lab import make


def save(folder, a):
    d = folder / a.name
    d.mkdir(parents=True, exist_ok=True)
    for n, t in a.files.items():
        (d / n).write_text(t)


@pytest.fixture
def app(svc, tmp_path):  # noqa: F811
    """The app with prices, one scored story and an empty algorithms folder."""
    fill(svc.conn, svc.cfg)
    sources_ok(svc.conn)
    story(svc.conn, "a", "NVDA", NOW - timedelta(hours=3), label={})
    with svc.conn:
        svc.conn.executescript(ranges.SCHEMA)
        svc.conn.execute("INSERT INTO bars SELECT symbol, date, close, close*1.01, close*0.99, close FROM prices_daily")
        svc.conn.execute("INSERT INTO bars_fetched SELECT DISTINCT symbol, '2026-12-16' FROM prices_daily")
    svc.lab.folder = tmp_path / "algorithms"
    svc.lab.folder.mkdir()
    return svc


CODE = "def run(snapshot, settings):\n    return {t: {h: VALUE for h in ('1d', '1w', '1m')} for t in snapshot['shares']}\n"


def bring(app, monkeypatch=None, status="active", value="2.0", **m):
    """Approve an algorithm and move it along. The conditions for the switch are met by hand, only here."""
    a = make(**({"code": CODE.replace("VALUE", value), "timeframes": ["1w"]} | m))
    save(app.lab.folder, a)
    app.lab.approve(app.conn, a.name, a.version, a.sha)
    if status != "backtest":
        with app.conn:
            app.conn.execute("INSERT INTO lab_tests(name,version,point,period,made_at,result) VALUES(?,?,?,'choosing',?,?)", (a.name, a.version, a.point, db.to_iso(NOW), '{"untestable": "Made up."}'))
        app.lab.shadow(app.conn, a.name, a.version)
    if status == "active":
        with monkeypatch.context() as p:
            p.setattr(scores, "gates", lambda *x: [{"label": "x", "ok": True, "detail": ""}])
            app.lab.activate(app.conn, a.name, a.version)
    return a


def get(app, ticker="NVDA", h="1w"):
    return next(f for f in app.pages[ticker]["forecasts"] if f["horizon"] == h)


def status(app, name="mine", version="1.0.0"):
    return app.conn.execute("SELECT status FROM algorithms WHERE name=? AND version=?", (name, version)).fetchone()[0]


# ---------- seeing the code first ----------

def test_nothing_runs_until_this_exact_code_is_approved(app, monkeypatch):
    from stocker.lab import manager
    a = make(code=CODE.replace("VALUE", "1.0"))
    save(app.lab.folder, a)
    monkeypatch.setattr(manager, "Box", lambda *x, **k: pytest.fail("ran before approval"))
    app.rebuild(app.conn)
    page = app.lab.page(app.conn)["algorithms"]
    assert [x["status"] for x in page] == ["draft"] and app.lab.detail(app.conn, "mine", "1.0.0")["files"]["algorithm.py"] == a.code
    for action in ("shadow", "activate", "retire"):
        with pytest.raises(Refused):
            getattr(app.lab, action)(app.conn, "mine", "1.0.0")
    with pytest.raises(Refused):
        app.lab.start_test("mine", "1.0.0", "choosing")
    save(app.lab.folder, make(code=CODE.replace("VALUE", "2.0")))  # changed after it was read
    with pytest.raises(Refused, match="changed since"):
        app.lab.approve(app.conn, "mine", "1.0.0", a.sha)
    assert not app.conn.execute("SELECT 1 FROM algorithms").fetchone()


def test_failing_its_own_tests_keeps_it_out(app):
    a = make(tests="def test_no():\n    assert run({'shares': {}}, {}) == 1\n")
    save(app.lab.folder, a)
    with pytest.raises(Refused, match="1 of its 1 tests failed"):
        app.lab.approve(app.conn, "mine", "1.0.0", a.sha)
    b = make(tests="x = 1\n")
    save(app.lab.folder, b)
    with pytest.raises(Refused, match="has no tests"):
        app.lab.approve(app.conn, "mine", "1.0.0", b.sha)


def test_a_file_changed_after_approval_is_never_run(app, monkeypatch):
    bring(app, monkeypatch, value="2.0")
    save(app.lab.folder, make(code=CODE.replace("VALUE", "-2.0")))
    app.rebuild(app.conn)
    row = next(x for x in get(app)["factors"] if x["key"] == "lab_factor")
    assert row["z"] == 2.0 and app.lab.page(app.conn)["algorithms"][0]["changed"]
    for sql in ("UPDATE algorithms SET files='{}'", "UPDATE algorithms SET sha='x'", "DELETE FROM algorithms", "UPDATE lab_tests SET result='{}'", "DELETE FROM lab_tests"):
        with pytest.raises(sqlite3.IntegrityError):
            app.conn.execute(sql)


# ---------- the live trial ----------

def test_a_trial_is_saved_beside_the_forecast_and_changes_nothing(app):
    app.rebuild(app.conn)
    def shown():
        return json.dumps([[f["p_up"], f["mu"], f["ranges"], f["model_version"]] for p in app.pages.values() for f in p["forecasts"]] + [p["plan"] for p in app.pages.values()])
    before = shown()
    bring(app, status="shadow", value="3.0")
    bring(app, status="shadow", point="exit_rule", name="seller", code="def run(snapshot, settings):\n    return {p['id']: 'x' for p in snapshot['positions']}\n", timeframes=["1w"])
    app.rebuild(app.conn)
    assert shown() == before
    app.clock = datetime(2026, 12, 17, 22, 30, tzinfo=NOW.tzinfo)
    with app.conn:  # the next day's prices arrive
        for m in ("UK", "US"):
            ids = [t for t, s in app.shares.items() if s["market"] == m] + [app.bench[m]["id"]]
            app.conn.executemany("UPDATE quotes SET price_time=?, price=price*1.001 WHERE symbol=?", [(db.to_iso(calendars.session_close_utc(m, "2026-12-17")), t) for t in ids])
    sources_ok(app.conn, app.clock)
    app.rebuild(app.conn)
    rows = app.conn.execute("SELECT f.horizon, x.p_up mine, json_extract(f.payload,'$.p_up') theirs, f.model_version FROM lab_forecasts x JOIN forecasts f ON f.id=x.forecast_id").fetchall()
    assert len(rows) == len(app.shares) and {r["horizon"] for r in rows} == {"1w"}
    assert all(r["mine"] > r["theirs"] and "mine" not in r["model_version"] for r in rows)
    assert not any(x["key"] == "lab_factor" for p in app.pages.values() for f in p["forecasts"] for x in f["factors"])
    assert app.conn.execute("SELECT COUNT(*) FROM lab_exits").fetchone()[0] == len(app.shares) and not app.lab.exits  # yesterday's 1-week forecasts
    with pytest.raises(sqlite3.IntegrityError):
        app.conn.execute("UPDATE lab_forecasts SET p_up=0.9")
    first = app.conn.execute("SELECT COUNT(*) FROM lab_forecasts").fetchone()[0]
    app.rebuild(app.conn)
    assert app.conn.execute("SELECT COUNT(*) FROM lab_forecasts").fetchone()[0] == first


def test_live_scores_compare_the_same_forecasts(app):
    bring(app, status="shadow", value="3.0")
    bring(app, status="shadow", point="volatility", name="wide", value="0.05", timeframes=["1w"])
    app.rebuild(app.conn)
    ids = app.conn.execute("SELECT f.id, f.base_price, f.horizon FROM forecasts f").fetchall()
    with app.conn:
        for n, r in enumerate(ids):
            app.conn.execute("INSERT INTO results VALUES(?,'scored',NULL,?,?,0,1,1,1,?)", (r["id"], r["base_price"] * (1.01 if n % 2 else 0.99), 0.01 if n % 2 else -0.01, db.to_iso(NOW)))
    d = app.lab.detail(app.conn, "mine", "1.0.0")
    assert set(d["live"]) == {"1w"} and d["live"]["1w"]["days"] == 1
    assert d["live"]["1w"]["n"] == len(app.shares) and d["live"]["1w"]["cal_new"] != d["live"]["1w"]["cal_old"]
    w = app.lab.detail(app.conn, "wide", "1.0.0")["live"]["1w"]
    assert w["in80_new"] == 1 and w["range_gap_pct"] > 0  # far too wide, so it scores worse
    with pytest.raises(Refused, match="trading days of live results"):
        app.lab.activate(app.conn, "mine", "1.0.0")


def test_a_trial_that_fails_loses_a_day_and_tells_the_user(app):
    a = bring(app, status="shadow", value="99")
    app.rebuild(app.conn)
    assert not app.conn.execute("SELECT 1 FROM lab_forecasts").fetchone() and app.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 3 * len(app.shares)
    assert "outside the limits" in app.conn.execute("SELECT text FROM alerts WHERE key LIKE 'lab:%'").fetchone()[0] and status(app, a.name) == "shadow"


# ---------- switched on ----------

@pytest.mark.parametrize(("point", "value"), [("factor", "2.0"), ("volatility", "0.03"), ("combiner", "1.5"), ("probability", "0.53")])
def test_a_switched_on_algorithm_changes_only_its_own_step_and_timeframe(app, monkeypatch, point, value):
    app.rebuild(app.conn)
    before = {h: get(app, h=h) for h in ("1d", "1w", "1m")}
    bring(app, monkeypatch, value=value, point=point)
    app.rebuild(app.conn)
    json.dumps(app.pages, allow_nan=False)
    f, old = get(app), before["1w"]
    assert f["model_version"] == old["model_version"] + "+mine@1.0.0"
    for h in ("1d", "1m"):
        assert (get(app, h=h)["p_up"], get(app, h=h)["ranges"]) == (before[h]["p_up"], before[h]["ranges"])
    for p in app.pages.values():
        for g in p["forecasts"]:
            assert abs(g["drift"] + math.fsum(x["contribution"] for x in g["factors"]) - g["mu"]) < 1e-12
    if point == "factor":
        assert f["S"] == pytest.approx(0.8 * old["S"] + 0.2 * 2) and sum(x["weight"] for x in f["factors"]) == pytest.approx(sum(x["weight"] for x in old["factors"]))
    elif point == "volatility":
        assert f["sigma_d"] == 0.03 and f["S"] == old["S"] and "Your algorithm" in f["range_model"]["name"]
    elif point == "combiner":
        assert f["S"] == 1.5 and f["sigma_h"] == old["sigma_h"]
    else:
        assert f["p_up"] == pytest.approx(0.53) or abs(f["S"]) == 3


def test_the_news_scorer_replaces_only_the_direction(app, monkeypatch):
    app.rebuild(app.conn)
    assert get(app)["factors"][0]["z"] > 0
    bring(app, monkeypatch, point="news_scorer", code="def run(snapshot, settings):\n    assert snapshot['stories']['a']['direction'] == 1\n    return {k: -1.0 for k in snapshot['stories']}\n")
    app.rebuild(app.conn)
    assert get(app)["factors"][0]["z"] < 0 and get(app)["factors"][0]["story_ids"] == ["a"] and get(app, h="1m")["factors"][0]["z"] > 0


def test_an_exit_rule_can_only_add_a_sale(app, monkeypatch):
    app.rebuild(app.conn)
    t = next(t for t, p in app.pages.items() if any(x["label"] in ("Buy", "Lean buy", "No clear edge") for x in p["plan"].values()))
    h = next(h for h in ("1w", "1m") if app.pages[t]["plan"][h]["label"] in ("Buy", "Lean buy", "No clear edge"))
    app.order(app.conn, "buy", t, h, 200)
    app.clock = app.clock + timedelta(minutes=5)
    with app.conn:
        app.conn.execute("UPDATE quotes SET price_time=? WHERE symbol=?", (db.to_iso(app.clock), t))
    app.rebuild(app.conn)
    assert app.pages[t]["plan"][h]["label"] == "Hold"
    bring(app, monkeypatch, point="exit_rule", timeframes=["1w", "1m"], code="def run(snapshot, settings):\n    return {p['id']: 'I have seen enough' for p in snapshot['positions']}\n")
    app.rebuild(app.conn)
    o = app.conn.execute("SELECT * FROM orders WHERE side='sell'").fetchone()
    assert app.pages[t]["plan"][h]["label"] == "Sell" and "I have seen enough" in o["reason"] and o["placed_by"] == "app"


@pytest.mark.parametrize("code", ["def run(snapshot, settings):\n    import socket\n", "def run(snapshot, settings):\n    return {'NVDA': {'1w': 50}}\n", "def run(snapshot, settings):\n    return 1 / 0\n"])
def test_when_it_fails_the_version_before_it_takes_over_and_the_user_is_told(app, monkeypatch, code):
    bring(app, monkeypatch, value="1.0")
    bring(app, monkeypatch, version="1.1.0", code=code)
    assert (status(app), status(app, version="1.1.0")) == ("retired", "active")
    app.rebuild(app.conn)
    assert (status(app), status(app, version="1.1.0")) == ("active", "retired")
    assert next(x for x in get(app)["factors"] if x["key"] == "lab_factor")["z"] == 1.0 and get(app)["model_version"].endswith("+mine@1.0.0")
    assert "went back to mine 1.0.0" in app.conn.execute("SELECT text FROM alerts WHERE key LIKE 'lab:%'").fetchone()[0]


def test_a_hang_is_cut_short_and_the_app_goes_back_to_its_own_method(app, monkeypatch):
    from stocker.lab import manager
    from stocker.lab.box import Box
    monkeypatch.setattr(manager, "Box", lambda: Box(seconds=0.3))
    app.rebuild(app.conn)
    before = get(app)["p_up"]
    bring(app, monkeypatch, code="def run(snapshot, settings):\n    while True:\n        pass\n")
    t = time.monotonic()
    app.rebuild(app.conn)
    assert status(app) == "retired" and get(app)["p_up"] == before and time.monotonic() - t < 15
    assert "went back to its own method" in app.conn.execute("SELECT text FROM alerts WHERE key LIKE 'lab:%'").fetchone()[0]


def test_switching_and_going_back_with_one_press_keeps_old_forecasts(app, monkeypatch):
    a = bring(app, monkeypatch, value="1.0")
    app.rebuild(app.conn)
    made = app.conn.execute("SELECT DISTINCT model_version FROM forecasts").fetchall()
    assert made[0][0].endswith("+mine@1.0.0")
    bring(app, status="shadow", name="other", value="0.5")
    began = app.conn.execute("SELECT shadow_from FROM algorithms WHERE name='other'").fetchone()[0]
    app.clock += timedelta(minutes=1)
    app.lab.retire(app.conn, a.name, a.version)
    app.rebuild(app.conn)
    assert status(app) == "retired" and "+mine" not in get(app)["model_version"]
    assert app.conn.execute("SELECT DISTINCT model_version FROM forecasts").fetchall()[0][0] == made[0][0]
    assert app.conn.execute("SELECT shadow_from FROM algorithms WHERE name='other'").fetchone()[0] > began  # its yardstick changed, so its trial starts again
    with pytest.raises(Refused):
        app.lab.retire(app.conn, a.name, a.version)


def test_a_share_without_a_price_is_left_alone(app, monkeypatch):
    with app.conn:
        app.conn.execute("DELETE FROM quotes WHERE symbol='SHEL'")
    bring(app, monkeypatch)
    app.rebuild(app.conn)
    assert app.pages["SHEL"]["forecasts"] is None and app.pages["SHEL"]["share"]["price_reason"] and status(app) == "active"
    with pytest.raises(NotAvailable):
        app.inputs(app.conn, "SHEL", NOW, [])


def test_without_long_history_the_app_uses_its_own_version(app, monkeypatch):
    bring(app, monkeypatch)
    with app.conn:
        app.conn.execute("DELETE FROM bars")
    app.rebuild(app.conn)
    assert status(app) == "active" and "+mine" not in get(app)["model_version"]


# ---------- through the website ----------

def test_the_whole_path_through_the_website(app, monkeypatch):
    app.rebuild(app.conn)
    shutil.copytree(plugins.FOLDER / "high-52w", app.lab.folder / "high-52w")
    web = TestClient(create_app(app, background=False), base_url="http://127.0.0.1:8765")
    me = {"name": "high-52w", "version": "1.0.0"}
    d = web.get("/api/lab/algorithm", params=me).json()
    assert d["status"] == "draft" and "def run" in d["files"]["algorithm.py"]
    assert web.post("/api/lab/approve", json=me | {"sha": "0" * 64}).status_code == 409
    assert web.post("/api/lab/approve", json=me | {"sha": d["sha"]}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert web.post("/api/lab/approve", json=me | {"sha": d["sha"]}).json() == {"ok": True}
    assert web.post("/api/lab/shadow", json=me).status_code == 409  # the past test comes first
    assert web.post("/api/lab/test", json=me | {"period": "final"}).status_code == 409
    assert web.post("/api/lab/test", json=me | {"period": "choosing"}).status_code == 200
    for _ in range(300):
        if not (job := web.get("/api/lab/job").json()["job"])["running"]:
            break
        time.sleep(0.1)
    assert job["error"] is None and not job["running"]
    d = web.get("/api/lab/algorithm", params=me).json()
    assert "not enough past prices" in d["tests"]["choosing"]["untestable"]  # the made-up history starts in 2025
    assert web.post("/api/lab/test", json=me | {"period": "choosing"}).status_code == 409  # once only
    assert web.post("/api/lab/shadow", json=me).status_code == 200
    r = web.post("/api/lab/activate", json=me)
    assert r.status_code == 409 and "60 trading days" in r.json()["detail"] and app.lab.chosen(app.conn) == {}
    assert web.post("/api/lab/retire", json=me).status_code == 200 and web.get("/api/lab").json()["algorithms"][0]["status"] == "retired"
    text = web.get("/api/lab/brief", params={"point": "factor"}).json()["text"]
    assert "Closeness to the 52-week high" in text and str(app.lab.folder) not in text
    assert web.get("/api/lab/brief", params={"point": "x"}).status_code == 422 and web.post("/api/lab/launch", json=me).status_code == 404
    a = make(name="pasted")
    assert web.post("/api/lab/add", json={"text": "\n".join(f"=== {n} ===\n{t}" for n, t in a.files.items())}).json() == {"ok": True, "name": "pasted", "version": "1.0.0"}
    assert web.post("/api/lab/add", json={"text": "hello"}).status_code == 409 and web.post("/api/lab/add", json={"text": 5}).status_code == 422


def test_no_other_status_can_be_stored(app):
    bring(app, status="backtest")
    with pytest.raises(sqlite3.IntegrityError):
        app.conn.execute("UPDATE algorithms SET status=?", ("on",))
