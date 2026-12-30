"""The Algorithm Lab: the sealed box, the folder format, the checks on answers, the past test, and the scores."""
import json
import math
import random
import sys

import numpy as np
import pytest
from scipy.stats import norm

from stocker import db, ranges
from stocker.lab import backtest, brief, plugins, points
from stocker.lab.box import Box, BoxError
from stocker.quant import lab as scores
from stocker.quant import load_config

EXAMPLES = sorted(p.name for p in plugins.FOLDER.iterdir() if p.is_dir())


def make(point="factor", code="def run(snapshot, settings):\n    return {}\n", tests="from algorithm import run\n\n\ndef test_it():\n    assert True\n", **m):
    manifest = {"name": "mine", "title": "Mine", "version": "1.0.0", "author": "Me", "point": point, "inputs": ["close"], "history_days": 30, "timeframes": ["1w"],
                "settings": {}, "idea": "An idea."} | m
    return plugins.parse({"manifest.json": json.dumps(manifest), "algorithm.py": code, "test_algorithm.py": tests, "CARD.md": "# Card\n"})


def run_in_box(body, snapshot=None, seconds=1.0):
    with Box(seconds=seconds) as box:
        return box.run("def run(snapshot, settings):\n" + "\n".join("    " + x for x in body.splitlines()), snapshot or {}, {})


# ---------- the sealed box ----------

def test_a_normal_algorithm_runs_and_its_prints_are_kept():
    got, printed = run_in_box("print('hello')\nimport math\nreturn {'a': math.sqrt(snapshot['x'])}", {"x": 9})
    assert got == {"a": 3.0} and printed == "hello\n"


@pytest.mark.parametrize("body", [
    "import socket\nreturn {}", "import urllib.request\nreturn {}", "import http.client\nreturn {}", "import subprocess\nreturn {}", "import ctypes\nreturn {}",
    "import requests\nreturn {}", "import asyncio\nasyncio.open_connection('example.com', 80)\nreturn {}", "import os\nos.system('echo hi')\nreturn {}",
    "return {'x': open('/etc/passwd').read()}", "return {'x': open('.env').read()}", "return {'x': open(r'C:\\Windows\\win.ini').read()}",
    "from pathlib import Path\nreturn {'x': Path('.').resolve().read_text()}", "import os\nreturn {'x': dict(os.environ)}", "import os\nreturn {'x': os.listdir('.')}",
    "open('made.txt', 'w').write('x')\nreturn {}", "return {'x': __import__('os').getcwd()}", "return {'x': (1).__class__.__base__.__subclasses__()}",
])
def test_no_way_to_the_internet_files_keys_or_other_programs(body, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALPACA_SECRET", "do-not-leak")
    (tmp_path / ".env").write_text("SECRET=do-not-leak")
    with pytest.raises(BoxError) as e:
        run_in_box(body)
    assert "do-not-leak" not in str(e.value) and "do-not-leak" not in e.value.printed
    assert [p.name for p in tmp_path.iterdir()] == [".env"]


@pytest.mark.parametrize(("body", "kind"), [
    ("while True:\n    pass", "time"), ("x = [0] * 10**10", "memory"), ("x = []\nwhile True:\n    x.append('y' * 10**6)", "memory"),
    ("def f(n):\n    return f(n + 1)\nf(0)", "crash"), ("return 1 / 0", "crash"), ("while True:\n    print('x' * 1000)", "memory"), ("return 10 ** (10 ** 9)", None), ("return undefined", "crash")])
def test_hangs_crashes_and_greed_are_contained(body, kind):
    with pytest.raises(BoxError) as e:
        run_in_box(body)
    assert kind is None or e.value.kind == kind, str(e.value)
    assert run_in_box("return {'still': 'fine'}")[0] == {"still": "fine"}


def test_nothing_is_remembered_and_nothing_is_random():
    a = make(code="import random\nimport time\nseen = []\n\ndef run(snapshot, settings):\n    seen.append(1)\n    snapshot['x'].append(9)\n    return {'n': len(seen), 'r': random.random(), 't': time.time()}\n")
    data = {"x": [1]}
    with Box(fresh=False) as box:
        first, again = box.run(a.code, data, {}), box.run(a.code, data, {})
    assert first == again and first[0]["n"] == 1 and data == {"x": [1]}  # its own copy of the data, a stopped clock and a clean start


def test_its_own_tests_run_one_by_one_in_the_box():
    a = make(code="def run(snapshot, settings):\n    return 5\n", tests="from algorithm import run\n\ndef test_good():\n    assert run({}, {}) == 5\n\ndef test_bad():\n    assert run({}, {}) == 6\n\n"
             "def test_sly():\n    import socket\n\ndef helper():\n    pass\n")
    with Box() as box:
        got = box.tests(a.code, a.files["test_algorithm.py"])
        with pytest.raises(BoxError):
            box.tests(a.code, "def test_(:")
        with pytest.raises(BoxError):
            box.tests(a.code, "\n".join(f"def test_{i}(): pass" for i in range(31)))
    assert [(t["name"], t["ok"]) for t in got] == [("test_good", True), ("test_bad", False), ("test_sly", False)]


@pytest.mark.parametrize("name", EXAMPLES)
def test_the_examples_are_valid_and_pass_their_own_tests(name):
    a = plugins.read_folder(plugins.FOLDER / name)
    with Box() as box:
        got = box.tests(a.code, a.files["test_algorithm.py"])
    assert len(got) >= 3 and all(t["ok"] for t in got), got


# ---------- folders ----------

@pytest.mark.parametrize("change", [
    {"name": "../up"}, {"name": "Mine"}, {"name": "con"}, {"name": "a--b"}, {"version": "1.0"}, {"version": "01.0.0"}, {"point": "everything"}, {"inputs": ["secrets"]},
    {"timeframes": []}, {"timeframes": ["1y"]}, {"point": "exit_rule", "timeframes": ["1d"]}, {"history_days": 0}, {"history_days": 9999}, {"history_days": True},
    {"weight": 0.9}, {"weight": 0}, {"settings": [1]}, {"title": ""}, {"idea": "x" * 601}, {"extra": 1}])
def test_a_bad_manifest_is_refused_in_words(change):
    with pytest.raises(plugins.BadPlugin):
        make(**change)


def reply(a, **change):
    files = a.files | change
    return "Here you are!\n\n" + "\n\n".join(f"=== {n} ===\n```python\n{files[n].rstrip()}\n```" for n in plugins.FILES) + "\n"


def test_a_pasted_reply_becomes_a_folder_and_older_versions_cannot_replace_it(tmp_path):
    a = make()
    got = plugins.add(reply(a), tmp_path)
    assert plugins.read_folder(tmp_path / "mine").files == got.files and got.code == a.code
    with pytest.raises(plugins.BadPlugin, match="higher version"):
        plugins.add(reply(a), tmp_path)
    assert plugins.add(reply(make(version="1.0.1")), tmp_path).version == "1.0.1"
    with pytest.raises(plugins.BadPlugin, match="no part headed"):
        plugins.add("=== algorithm.py ===\nx = 1\n", tmp_path)
    (tmp_path / "theirs").mkdir()
    (tmp_path / "theirs" / "notes.txt").write_text("keep me")
    with pytest.raises(plugins.BadPlugin, match="cannot read"):
        plugins.add(reply(make(name="theirs")), tmp_path)
    assert (tmp_path / "theirs" / "notes.txt").read_text() == "keep me"
    good, bad = plugins.scan(tmp_path)
    assert list(good) == ["mine"] and bad[0]["folder"] == "theirs"


def link_folder(link, target):
    """A folder link that needs no special rights: a junction on Windows, a symbolic link elsewhere."""
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_folder_must_match_its_name(tmp_path):
    plugins.add(reply(make()), tmp_path)
    (tmp_path / "mine").rename(tmp_path / "other")
    assert "must match" in plugins.scan(tmp_path)[1][0]["why"]


def test_a_linked_folder_is_refused_and_never_written_through(tmp_path):
    lab, away = tmp_path / "lab", tmp_path / "away"
    plugins.add(reply(make()), away)
    lab.mkdir()
    link_folder(lab / "mine", away / "mine")
    before = (away / "mine" / "manifest.json").read_text()
    good, bad = plugins.scan(lab)
    assert not good and "link" in bad[0]["why"]
    with pytest.raises(plugins.BadPlugin, match="link"):
        plugins.add(reply(make(version="2.0.0")), lab)
    assert (away / "mine" / "manifest.json").read_text() == before


def test_a_link_inside_a_folder_cannot_be_read(tmp_path):
    plugins.add(reply(make()), tmp_path / "lab")
    (tmp_path / "away").mkdir()
    (tmp_path / "away" / "notes.txt").write_text("private words")
    mine = tmp_path / "lab" / "mine"
    link_folder(mine / "extra", tmp_path / "away")
    a = plugins.scan(tmp_path / "lab")[0]["mine"]
    assert set(a.files) == set(plugins.FILES) and not any("private words" in x for x in a.files.values())  # only the four named files are ever read
    (mine / "CARD.md").unlink()
    link_folder(mine / "CARD.md", tmp_path / "away")
    assert "Missing" in plugins.scan(tmp_path / "lab")[1][0]["why"]


def test_a_linked_file_is_refused(tmp_path):
    plugins.add(reply(make()), tmp_path / "lab")
    (tmp_path / "secret").write_text("x")
    card = tmp_path / "lab" / "mine" / "CARD.md"
    card.unlink()
    try:
        card.symlink_to(tmp_path / "secret")
    except OSError:
        pytest.skip("Windows lets only some accounts make file links")
    assert "Missing" in plugins.scan(tmp_path / "lab")[1][0]["why"]


def test_a_junction_counts_as_a_link(tmp_path, monkeypatch):
    """Junctions exist only on Windows, so elsewhere the answer is faked."""
    plugins.add(reply(make()), tmp_path)
    monkeypatch.setattr(type(tmp_path), "is_junction", lambda p: p.name == "mine")
    good, bad = plugins.scan(tmp_path)
    assert not good and "link" in bad[0]["why"]


# ---------- answers ----------

@pytest.mark.parametrize("got", [None, [], {"XX": {"1w": 1}}, {"A": 1}, {"A": {"2w": 1}}, {"A": {"1w": float("nan")}}, {"A": {"1w": float("inf")}}, {"A": {"1w": 3.1}},
                                 {"A": {"1w": True}}, {"A": {"1w": "1"}}, {"A": {"1w": 10**400}}])
def test_a_bad_answer_is_refused_not_repaired(got):
    with pytest.raises(points.BadOutput):
        points.check(make(), got, {"A", "B"})


def test_a_good_answer_keeps_only_its_own_timeframes():
    assert points.check(make(), {"A": {"1w": 1, "1d": 2}, "B": {}}, {"A", "B"}) == {"A": {"1w": 1.0}, "B": {"1w": None}}
    assert points.check(make("exit_rule"), {"7": " a\n b "}, {"7"}) == {"7": "a b"}
    with pytest.raises(points.BadOutput):
        points.check(make("exit_rule"), {"7": True}, {"7"})
    assert points.check(make("news_scorer"), {"s": -0.5, "t": None}, {"s", "t"}) == {"s": -0.5, "t": None}


@pytest.mark.parametrize("point", list(plugins.POINTS))
def test_the_brief_describes_a_format_the_app_accepts(point):
    text = brief.write(point, 2, ["Something: an idea."])
    blocks = [json.loads(b.split("```")[0]) for b in text.split("```json\n")[1:]]
    answer, snap, manifest = blocks
    a = make(**{k: v for k, v in manifest.items()})
    ids = snap.get("stories") or ({p["id"] for p in snap["positions"]} if point == "exit_rule" else snap["shares"])
    assert a.point == point and points.check(a, answer, ids) and points.RETURNS[point] in text


# ---------- the past test ----------

SHARES = {"shares": [{"id": f"{m}{i}", "market": m, "category": "energy" if i % 2 else "banks", "yahoo": "x"} for m in ("UK", "US") for i in range(8)]}
DAYS = np.arange(np.datetime64("2016-06-01"), np.datetime64("2026-06-01"))
DAYS = DAYS[np.is_busday(DAYS)]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """Sixteen made-up shares. In each market, shares 0 and 1 really do rise faster, by 0.1% a day."""
    conn, rnd = db.connect(tmp_path_factory.mktemp("lab") / "t.db"), random.Random(7)
    conn.executescript(ranges.SCHEMA)
    for s in SHARES["shares"]:
        p, rows = 100.0, []
        for d in DAYS:
            p *= math.exp(rnd.gauss(0.001 if s["id"][2:] in "01" else 0.0, 0.012))
            rows.append((s["id"], str(d), p, p * 1.005, p * 0.995, p))
        conn.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?)", [("MARKET", str(d), 20, 20, 20, 20 + i) for i, d in enumerate(DAYS)])
    conn.commit()
    panel = points.Panel(conn, SHARES)
    yield backtest.Past(panel, load_config())
    conn.close()


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setitem(backtest.PERIODS, "choosing", (np.datetime64("2021-01-01"), np.datetime64("2023-01-01")))
    monkeypatch.setitem(backtest.PERIODS, "final", (np.datetime64("2025-01-01"), np.datetime64("2100-01-01")))


COSTS = {"UK": 0.006, "US": 0.004}
KNOWS = "def run(snapshot, settings):\n    return {t: {'1w': 2.0 if t[2:] in '01' else -0.5} for t in snapshot['shares']}\n"
LUCK = "import random\n\ndef run(snapshot, settings):\n    random.seed(str(snapshot['as_of']))\n    return {t: {'1w': random.uniform(-2, 2)} for t in snapshot['shares']}\n"


def test_the_past_test_never_shows_the_future(world, quick):
    a, seen = make(inputs=["dates", "open", "close", "market_volatility", "factors", "volatility"], history_days=5), []
    run = backtest.Run(a, world, COSTS)
    run._ask = lambda box, snap, ids: seen.append(snap) or {t: {"1w": 1.0} for t in ids}
    run.go("choosing")
    assert len(seen) > 1000
    kinds = set()
    for s in seen:
        us, uk = {x["dates"][-1] for t, x in s["shares"].items() if x["market"] == "US"}, {x["dates"][-1] for t, x in s["shares"].items() if x["market"] == "UK"}
        assert max(uk) == s["as_of"] and max(us) <= s["as_of"]
        kinds.add(max(us) < s["as_of"])
        market_day = DAYS[int(s["market_volatility"][-1]) - 20]
        assert market_day < np.datetime64(s["as_of"]) and market_day <= np.datetime64(max(us))
        for t, x in s["shares"].items():
            i = int(np.searchsorted(DAYS, np.datetime64(x["dates"][-1])))
            j = world.tickers.index(t)
            assert x["close"][-1] == world.close[i, j] and x["volatility"]["1w"] == world.sigma[i, j] and x["factors"]["1w"]["trend"] == world.z["trend"][i, j]
            assert x["factors"]["1w"]["company_news"] is None
    assert kinds == {True, False}  # London's close comes before New York's, so each market is asked about separately


def test_the_price_factors_cannot_see_later_prices(world):
    panel = points.Panel.__new__(points.Panel)
    panel.shares, panel.tickers = world.panel.shares, world.panel.tickers
    cut = 1500
    panel.data = {k: {c: v[:cut] for c, v in d.items()} for k, d in world.panel.data.items()}
    short = backtest.Past(panel, load_config())
    for k in ("trend", "reversal"):
        assert np.allclose(short.z[k], world.z[k][:cut], equal_nan=True)
    assert np.allclose(short.sigma, world.sigma[:cut], equal_nan=True)


def test_real_skill_is_found_and_luck_is_not(world, quick):
    good = backtest.Run(make(code=KNOWS, weight=0.5), world, COSTS).go("choosing")["1w"]
    luck = backtest.Run(make(code=LUCK, weight=0.5), world, COSTS).go("choosing")["1w"]
    assert good["raw_t"] > 3 and good["ic_gap"] > 0 and good["top_pct"] > 0 and good["sharpe"]["sharpe"] > 0
    assert abs(luck["raw_t"]) < 3 and luck["top_pct"] < 0  # with no skill, trading costs are all that is left


def test_costs_are_taken_off(world, quick):
    a = make(code=LUCK)
    free, dear = (backtest.Run(a, world, c).go("choosing")["1w"]["top_pct"] for c in ({"UK": 0, "US": 0}, COSTS))
    assert 0.3 < free - dear < 0.5  # about 0.5% a round trip on average, a little less when a share is kept


def test_what_the_past_cannot_show_is_said(world, quick):
    assert "news" in backtest.Run(make("news_scorer"), world, COSTS).go("choosing")["untestable"]
    copy = "def run(snapshot, settings):\n    return {t: {'1w': s['signal']['1w'] * 0.5} for t, s in snapshot['shares'].items()}\n"
    assert "exactly" in backtest.Run(make("combiner", copy), world, COSTS).go("choosing")["untestable"]
    assert "exactly" in backtest.Run(make(), world, COSTS).go("choosing")["untestable"]


def test_a_probability_cannot_claim_more_than_the_signal_limits(world):
    sig = np.array([0.02])
    for p in (0.01, 0.99):
        S = world.signal_of(np.array([p]), sig, "1w")
        assert abs(S[0]) == 3 and 0.4 < world.chance(S, sig, "1w")[0] < 0.6
    assert world.chance(world.signal_of(np.array([0.51]), sig, "1w"), sig, "1w")[0] == pytest.approx(0.51)


def test_a_failure_ends_the_past_test_with_the_day(world, quick):
    with pytest.raises(BoxError, match=r"On 202\d-\d\d-\d\d: It tried to load socket"):
        backtest.Run(make(code="def run(snapshot, settings):\n    if snapshot['as_of'] > '2021-02':\n        import socket\n    return {t: {'1w': 1} for t in snapshot['shares']}\n"), world, COSTS).go("choosing")


def test_stopping_and_pacing(world, quick, monkeypatch):
    r = backtest.Run(make(code=KNOWS), world, COSTS)
    r.stop.set()
    with pytest.raises(backtest.Stopped):
        r.go("choosing")
    monkeypatch.setattr(backtest, "BUDGET", 0.001)
    got = backtest.Run(make(code=KNOWS), world, COSTS).go("choosing")
    assert got["about"]["every"] == 5 and got["about"]["runs"] < 230


def test_an_exit_rule_is_compared_trade_by_trade(world, quick):
    rule = "def run(snapshot, settings):\n    return {p['id']: 'Sold' for p in snapshot['positions'] if p['ticker'][2:] TEST '01' and p['days_held'] >= 1}\n"
    bad, good = (backtest.Run(make("exit_rule", rule.replace("TEST", t), timeframes=["1m"]), world, COSTS).go("final")["1m"] for t in ("in", "not in"))
    assert bad["gap_pct"] < 0 < bad["changed"] and good["gap_pct"] > bad["gap_pct"]  # selling the shares that rise loses money
    assert "nothing to compare" in backtest.Run(make("exit_rule", timeframes=["1m"]), world, COSTS).go("final")["untestable"]


def test_the_current_ranges_are_trained_only_on_the_past(world, monkeypatch):
    asked = []

    class Fake:
        def __init__(self, panel, until):
            self.garch = {p["id"]: 1 for p in panel}
            self.until = until

        def sigmas(self, p, h, at):
            asked.append((self.until, p["days"][at].min()))
            return {"sigma_d": np.full(len(at), 0.02)}
    monkeypatch.setattr(ranges, "Fitted", Fake)
    monkeypatch.setattr(ranges, "load_panel", lambda *a: [{"id": "US0", "days": DAYS, "f": np.ones((len(DAYS), 7))}])
    monkeypatch.setattr(world, "current", None)
    got = world.current_ranges(None, None)
    assert asked and all(until <= first for until, first in asked) and np.nanmax(got["1w"]) == 0.02


# ---------- scores and conditions ----------

def test_deflated_sharpe_matches_the_published_formula():
    x = np.random.default_rng(1).normal(0.1, 1, 200)
    s = scores.sharpe(x)
    sr, z = x.mean() / x.std(ddof=1), (x - x.mean()) / x.std()
    trials = [sr, 0.05, -0.02, 0.2, 0.01]
    n, sd = 5, max(np.std(trials, ddof=1), math.sqrt(1 / 199))
    bar = sd * ((1 - 0.5772156649) * norm.ppf(1 - 1 / n) + 0.5772156649 * norm.ppf(1 - 1 / (n * math.e)))
    want = norm.cdf((sr - bar) * math.sqrt(199) / math.sqrt(1 - (z**3).mean() * sr + ((z**4).mean() - 1) / 4 * sr**2))
    assert scores.deflate(s, trials)["dsr"] == pytest.approx(want)
    assert scores.deflate(s, [sr])["bar"] == 0 and scores.deflate(s, [sr] * 20)["dsr"] < scores.deflate(s, [sr] * 2)["dsr"]  # each version tried raises the bar
    assert scores.sharpe([1.0] * 50) is None and scores.sharpe([1, 2]) is None and scores.deflate(None, []) is None


def test_signal_scores_have_the_right_signs():
    rng = np.random.default_rng(2)
    day, y = np.repeat(np.arange(300), 20), rng.normal(0, 0.02, 6000)
    up = (y > 0).astype(float)
    knows, noise = {"S": y + rng.normal(0, 0.05, 6000), "p": 0.5 + 0.1 * np.sign(y) + rng.normal(0, 0.05, 6000)}, {"S": rng.normal(0, 1, 6000), "p": np.full(6000, 0.5)}
    got = scores.signals(day, np.zeros(6000), y, up, knows, noise, 4, raw=knows["S"])
    assert got["ic_gap_t"] > 3 and got["brier_t"] < -3 and got["raw_t"] > 3 and got["days"] == 300 and not got["same"]
    same = scores.signals(day, np.zeros(6000), y, up, knows, knows, 4)
    assert same["same"] and same["ic_gap"] == 0


def test_a_better_range_scores_better():
    rng = np.random.default_rng(3)
    day, sig = np.repeat(np.arange(200), 20), np.exp(rng.normal(-4, 0.5, 4000))
    y = rng.normal(0, sig)
    right, rough = (-1.28 * sig, 1.28 * sig), (np.full(4000, -0.03), np.full(4000, 0.03))
    got = scores.range_scores(day, y, right, rough, 0)
    assert got["range_gap_pct"] < 0 and got["range_t"] < -3 and abs(got["in80_new"] - 0.8) < 0.03


GOOD = {"raw_ic": 0.03, "raw_t": 3.5, "ic_gap": 0.01, "ic_gap_t": 3.2, "brier_gap": -1e-4, "brier_t": -1.0, "cal_new": 0.02, "cal_old": 0.02, "deflated": {"dsr": 0.97}, "days": 70}


def met(point="factor", choosing=GOOD, final=GOOD, shadow=GOOD):
    return [g["ok"] for g in scores.gates(point, ["1w"], *({"1w": x} if x and "untestable" not in x else x for x in (choosing, final, shadow)))]


def test_every_condition_must_be_met_before_the_switch_works():
    assert all(met()) and all(met("combiner"))
    assert None in met(choosing=None) and None in met(final=None) and None in met(shadow=None)
    for change in ({"raw_t": 2.9}, {"deflated": {"dsr": 0.94}}, {"deflated": None}, {"ic_gap": -0.01, "ic_gap_t": -3, "brier_gap": 1e-4, "brier_t": 1}):
        assert False in met(choosing=GOOD | change), change
    assert False in met("combiner", choosing=GOOD | {"ic_gap_t": 2.9}) and False in met(final=GOOD | {"ic_gap_t": 1.9}) and False in met(final=GOOD | {"cal_new": 0.03})
    assert None in met(shadow=GOOD | {"days": 59}) and False in met(shadow=GOOD | {"ic_gap_t": 1.9})
    assert False in [g["ok"] for g in scores.gates("factor", ["1w", "1m"], *({"1w": GOOD, "1m": GOOD | {"ic_gap_t": 1.0, "raw_t": 1.0}} for _ in range(3)))]  # every timeframe must pass


def test_what_cannot_be_tested_on_the_past_needs_stronger_live_proof():
    no = {"untestable": "No news."}
    assert all(met("news_scorer", no, None, GOOD)) and False in met("news_scorer", no, None, GOOD | {"ic_gap_t": 2.9})


def test_range_and_exit_conditions():
    r = {"range_gap_pct": -0.4, "range_t": -2.5, "in80_new": 0.79, "in80_old": 0.78, "days": 60}
    assert all(met("volatility", r, r, r)) and False in met("volatility", r, r | {"in80_new": 0.7}, r) and False in met("volatility", r | {"range_gap_pct": 0.4, "range_t": 2.5}, r, r)
    e = {"gap_pct": 0.1, "gap_t": 2.4, "deflated": {"dsr": 0.96}, "days": 61}
    assert all(met("exit_rule", e, e, e)) and False in met("exit_rule", e, e | {"gap_t": 1}, e)


def test_a_newly_listed_share_waits_until_it_has_everything(world, quick):
    """Found on real prices: a share listed in January 2022 was handed over with a price but no factors, and the algorithm crashed."""
    start = int(np.searchsorted(DAYS, np.datetime64("2022-01-19")))
    panel = points.Panel.__new__(points.Panel)
    panel.shares, panel.tickers = world.panel.shares, world.panel.tickers
    panel.data = {k: {c: v[start:] if k == "US3" else v for c, v in d.items()} for k, d in world.panel.data.items()}
    past, seen = backtest.Past(panel, load_config()), {}
    for point, inputs in (("combiner", ["close"]), ("factor", ["close", "volatility"])):
        run = backtest.Run(make(point, inputs=inputs), past, COSTS)
        run._ask = lambda box, snap, ids: [seen.setdefault((point, t), []).append((snap["as_of"], x)) for t, x in snap["shares"].items()] and {t: {"1w": 1.0} for t in ids}
        run.go("choosing")
        new = seen[point, "US3"]
        assert new[0][0] > "2022-02" and len(seen[point, "US4"]) > len(new) > 50
        assert all(("factors" if point == "combiner" else "volatility") in x and x["close"] for k, v in seen.items() if k[0] == point for _, x in v)
