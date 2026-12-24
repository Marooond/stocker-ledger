import copy
import json
import math
import re

import pytest
from scipy.optimize import brentq
from scipy.stats import t as T

from stocker.quant import FactorScore, NotAvailable, combine, events, load_config, load_geo, suggest, vol
from stocker.quant.common import CONFIG_DIR, check_config
from stocker.quant.events import Event

CFG = load_config()
EVENTS = [Event("a", 0.8, 1, 1, 0.9, 0.6, 1), Event("b", -0.4, 0.8, 0.8, 0.5, 0.3, 2)]
OTHER = dict(zip(["sector_news", "geopolitics", "economy", "reversal", "trend", "quality"], [0.5, -0.8, 0.3, -0.4, 1.0, 0.2]))


def worked(hz):
    news = events.news_factor(EVENTS, 0.015, hz, CFG, status="ok", sigma_d=0.018)
    return news, combine.forecast({"company_news": news, **OTHER}, 0.018, 1.0, 100, hz, CFG)


@pytest.mark.parametrize("hz,z,S,sh,mu,p,lo,hi", [
    ("1d", 0.296, 0.093, 2.07, 0.026, 0.5061087, 97.69, 102.42),
    ("1w", 0.397, 0.194, 4.63, 0.127, 0.5134377, 94.97, 105.57),
    ("1m", 0.432, 0.328, 9.49, 0.513, 0.5264961, 90.18, 112.03),  # the brief prints 52.7%; it is 52.6%
])
def test_worked_example(hz, z, S, sh, mu, p, lo, hi):
    news, f = worked(hz)
    assert round(news.z, 3) == z and round(f["S"], 3) == S
    assert round(100 * f["sigma_h"], 2) == sh and round(100 * f["mu"], 3) == mu
    assert f["p_up"] == pytest.approx(p, abs=1e-6)
    assert [round(x, 2) for x in f["ranges"]["80"]] == [lo, hi]


@pytest.mark.parametrize("hz", ["1d", "1w", "1m"])
def test_parts_add_up_and_scale(hz):
    _, f = worked(hz)
    assert abs(f["drift"] + sum(x["contribution"] for x in f["factors"]) - f["mu"]) < 1e-12
    assert f["mid"] == pytest.approx(100 * math.exp(f["mu"]))
    assert T.std(5) * combine.scale_k(5) == pytest.approx(1)
    json.dumps(f, allow_nan=False)


def evaluate(text):
    text = re.sub(r"\bx\b", "*", text).replace("^", "**").replace("T5inv", "ppf").replace("T5", "cdf")
    return eval(text, {"__builtins__": {}}, {"sqrt": math.sqrt, "exp": math.exp, "clip": lambda x, a, b: min(max(x, a), b),
                                              "max": max, "cdf": lambda x: T.cdf(x, 5), "ppf": lambda q: T.ppf(q, 5)})


@pytest.mark.parametrize("hz", ["1d", "1w", "1m"])
def test_printed_maths_recalculates(hz):
    news, _ = worked(hz)
    f = combine.forecast({"company_news": news, **OTHER}, 0.018, 1.0, 100, hz, CFG,
                         earnings_in_window=True, past_earnings_moves=[.05, -.08, .06, -.04])
    assert len(f["maths"]) == 6 + 2 + 5 + 6
    for m in f["maths"]:
        places = len(m["result_text"].partition(".")[2])
        assert f"{evaluate(m['filled']):.{places}f}" == m["result_text"] == f"{m['result']:.{places}f}", m


def test_missing_factor_scores_zero_and_is_marked():
    f = combine.forecast({"trend": 1.0, "economy": float("nan")}, 0.02, None, 50, "1w", CFG)
    rows = {r["key"]: r for r in f["factors"]}
    assert len(rows) == 7 and rows["trend"]["available"]
    for k in ("company_news", "economy", "quality"):
        assert rows[k]["z"] is None and not rows[k]["available"] and rows[k]["contribution"] == 0 and rows[k]["reason"]
    assert "accounts have not arrived" in rows["quality"]["reason"]
    assert f["attention"] is None and any("attention" in w for w in f["warnings"])
    empty = combine.forecast({}, 0.02, 0, 50, "1w", CFG)
    assert empty["S"] == 0 and any("only the assumed" in w for w in empty["warnings"])


@pytest.mark.parametrize("sd,price", [(0, 1), (-.1, 1), (math.nan, 1), (math.inf, 1), (None, 1), (.02, 0), (.02, -5), (.02, math.nan), (.02, None)])
def test_bad_price_or_volatility_refused(sd, price):
    with pytest.raises(NotAvailable):
        combine.forecast({}, sd, 0, price, "1d", CFG)


def test_bounds_and_guard():
    ic5 = copy.deepcopy(CFG)
    ic5["params"]["ic"]["value"] = 0.05
    for hz, top in (("1d", .5783), ("1w", .5848), ("1m", .5972)):
        for sign in (-1, 1):
            f = combine.forecast({k: sign * 99.0 for k in CFG["weights"]}, 0.018, 0, 100, hz, ic5)
            bound = combine.p_up_bounds(f["sigma_h"], hz, CFG)[sign > 0]
            assert f["p_up"] == pytest.approx(bound, abs=1e-12) and .40 < f["p_up"] < .60
            assert not any("outside the expected" in w for w in f["warnings"])
        assert bound == pytest.approx(top, abs=1e-4)
    # A very quiet share does pass 60%, because the same drift is assumed for all shares.
    f = combine.forecast({k: 3.0 for k in CFG["weights"]}, 0.005, 0, 100, "1m", ic5)
    assert f["p_up"] == pytest.approx(.6576, abs=1e-3)
    assert any("outside the expected" in w for w in f["warnings"])
    f = combine.forecast({}, 0.003, 0, 100, "1m", CFG)
    assert any("mainly from the assumed market drift" in w for w in f["warnings"])


def test_volatility_where_bound_crosses_60_percent():
    cross = {hz: brentq(lambda s: combine.p_up_bounds(s * math.sqrt(h), hz, CFG)[1] - .6, .001, .1)
             for hz, h in (("1d", 1), ("1w", 5), ("1m", 21))}
    assert cross == pytest.approx({"1d": .0035, "1w": .0078, "1m": .0161}, abs=1e-4)


def test_ic_is_capped():
    for given, used in ((.5, .05), (-1, 0)):
        c = copy.deepcopy(CFG)
        c["params"]["ic"]["value"] = given
        f = combine.forecast({"trend": 1}, .02, 0, 10, "1w", c)
        assert f["ic"] == used and any("skill" in w for w in f["warnings"])


def test_attention_widens_without_direction():
    a, b, c = (combine.forecast({}, .02, x, 100, "1d", CFG) for x in (0, 3, 50))
    assert b["sigma_h"] == pytest.approx(1.45 * a["sigma_h"]) == c["sigma_h"]
    assert a["mu"] == b["mu"]


def test_earnings():
    def go(**k):
        return combine.forecast({"trend": 1}, .02, 0, 100, "1w", CFG, **k)
    base = go(earnings_in_window=False)
    wide = go(earnings_in_window=True, past_earnings_moves=[.1, -.1, .1, -.1])
    assert wide["sigma_h"] == pytest.approx(math.sqrt(5 * .0004 + .01 - .0004))
    assert go(earnings_in_window=True, past_earnings_moves=[.001] * 4)["sigma_h"] == pytest.approx(base["sigma_h"])
    for moves in (None, [.1], [.1, .1, .1, math.nan]):
        f = go(earnings_in_window=True, past_earnings_moves=moves)
        assert f["sigma_h"] == base["sigma_h"] and any("too narrow" in w for w in f["warnings"])
    assert any("earnings date is not available" in w for w in go()["warnings"])
    assert not base["warnings"] or all("earnings" not in w.lower() for w in base["warnings"])


def test_ewma():
    r = [.01, -.02] * 15
    v = sum(.94**i * x * x for i, x in enumerate(reversed(r))) / sum(.94**i for i in range(30))
    assert vol.ewma_daily(r) == pytest.approx(math.sqrt(v))
    for bad in (r[:19], [0.0] * 30, r + [math.nan], r + [math.inf], [None] + r, []):
        with pytest.raises(NotAvailable):
            vol.ewma_daily(bad)


def test_config_has_reasons_and_is_checked():
    for name, p in CFG["params"].items():
        assert "Judgement" in p["why"], name
    assert all("Judgement" in r["why"] for r in CFG["weights"].values())
    geo = load_geo()
    shares = json.loads((CONFIG_DIR / "shares.json").read_text(encoding="utf-8"))
    assert set(geo["exposures"]) == set(shares["categories"])
    assert all(c["why"].startswith("Judgement") for row in geo["exposures"].values() for c in row.values())
    bad = copy.deepcopy(CFG)
    bad["weights"]["trend"]["1d"] = .9
    with pytest.raises(ValueError):
        check_config(bad)


@pytest.mark.parametrize("args,label", [
    ((1, 1, .004, True, "A", True, "edge hit"), "No view"),
    ((1, 1, .004, False, "D", True, "edge hit"), "No view"),
    ((None, None, .004, False, "A"), "No view"),
    ((math.nan, .1, .004, False, "A"), "No view"),
    ((2, 1, .004, False, "A", True, "The timeframe has ended."), "Sell"),
    ((-.5, -.01, .004, False, "A", True), "Sell"),
    ((2, 1, .004, False, "A", True), "Hold"),
    ((.5, .0041, .004, False, "C"), "Buy"),
    ((.5, .004, .004, False, "C"), "Lean buy"),
    ((-.5, -.01, .004, False, "B"), "Lean sell"),
    ((.4999, 1, .004, False, "A"), "No clear edge"),
    ((-.4999, 0, .004, False, "A"), "No clear edge"),
])
def test_suggestion_order(args, label):
    s = suggest.suggestion(*args)
    assert s["label"] == label and s["reason"].endswith(".")


def test_suggestion_reason_has_numbers_and_costs():
    s = suggest.suggestion(.6, .001, suggest.round_trip_cost("UK", CFG), False, "B")
    assert all(x in s["reason"] for x in ("+0.600", "0.100%", "0.600%"))
    assert suggest.round_trip_cost("US", CFG) == .004
    with pytest.raises(ValueError):
        suggest.suggestion(1, 1, math.nan, False, "A")


def test_grade():
    def grade(zs, hz):
        return suggest.data_grade(combine.forecast(zs, .02, 0, 1, hz, CFG)["factors"], CFG)
    every = dict.fromkeys(CFG["weights"], 0.0)
    assert grade(every, "1m") == "A"
    del every["quality"]
    assert [grade(every, h) for h in ("1d", "1w", "1m")] == ["A", "A", "B"]
    assert grade({"trend": 1}, "1w") == "D"


def test_sentence():
    assert combine.sentence(.513, "1w") == "Slightly more likely to rise than fall over the next week."
    assert combine.sentence(.502, "1d") == "About as likely to rise as fall over the next day."
    assert "fall than rise" in combine.sentence(.44, "1m")
