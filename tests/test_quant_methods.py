"""The other forecasting methods: checked against sums done another way, or against made-up data with a known answer."""
import math

import numpy as np
import pytest

from stocker import methods
from stocker.quant import methods as maths


def garch_returns(n=6000, p=(0.03, 0.10, 0.88), v=0.0002, seed=4):
    a, g, b = p
    rnd, h, out = np.random.default_rng(seed), v, []
    for _ in range(n):
        r = math.sqrt(h) * rnd.standard_normal()
        out.append(r)
        h = v * (1 - a - g / 2 - b) + (a + g * (r < 0)) * r * r + b * h
    return np.array(out)


def test_garch_path_matches_a_plain_loop():
    r, p = garch_returns(300), (0.05, 0.08, 0.86, 0.0002)
    a, g, b, v = p
    h, want = v, []
    for x in r:
        h = v * (1 - a - g / 2 - b) + (a + g * (x < 0)) * x * x + b * h
        want.append(h)
    assert np.allclose(maths.gjr_path(r, p), want, rtol=1e-12)


def test_garch_fit_finds_the_settings_that_made_the_data():
    a, g, b, v = maths.gjr_fit(garch_returns())
    assert abs(a + g / 2 + b - 0.96) < 0.03 and 0.04 < g < 0.17 and v > 0
    assert maths.gjr_fit(garch_returns(400)) is None  # too little history


def test_garch_average_matches_a_day_by_day_sum():
    p, h = (0.05, 0.08, 0.86, 0.0002), 0.0009
    rho, x, days = 0.95, h, []
    for _ in range(21):
        days.append(x)
        x = p[3] + rho * (x - p[3])
    assert maths.gjr_average(h, p, 21) == pytest.approx(np.mean(days), rel=1e-12)
    assert maths.gjr_average(h, p, 1) == pytest.approx(h)


def test_history_method_has_no_view_of_its_own_and_follows_the_middle_estimate():
    z = maths.past_surprises(np.random.default_rng(1).standard_t(4, 3000) * 0.02 + 0.004, np.full(3000, 0.0004), 1)
    assert np.median(z) == pytest.approx(0, abs=1e-12)
    flat, up, down = (maths.replay(z, m, 0.02, 100.0) for m in (0.0, 0.002, -0.002))
    assert flat["p_up"] == pytest.approx(0.5, abs=1e-12) and up["p_up"] > 0.5 > down["p_up"]
    r = flat["ranges"]
    assert r["95"][0] < r["80"][0] < r["50"][0] < 100 < r["50"][1] < r["80"][1] < r["95"][1]
    lo, hi = np.quantile(z, (0.1, 0.9))
    assert r["80"] == pytest.approx([100 * math.exp(0.02 * lo), 100 * math.exp(0.02 * hi)])


def stretched(end: float, seed=3, n=60):
    """A share that follows its sector plus a gap that keeps closing, and finishes `end` above or below the usual."""
    rnd = np.random.default_rng(seed)
    sector, gap = rnd.normal(0, 0.01, n), [0.0]
    for _ in range(n):
        gap.append(0.6 * gap[-1] + rnd.normal(0, 0.01))
    gap = np.array(gap)
    gap[-1] = end
    return 1.2 * sector + np.diff(gap), sector


def test_snap_back_expects_a_fall_after_a_share_runs_ahead_of_its_sector():
    assert maths.snap_back(*stretched(0.05)) < -1 and maths.snap_back(*stretched(-0.05)) > 1
    assert maths.snap_back([0.01] * 30, [0.01] * 30) is None  # under 60 days
    assert maths.snap_back(np.zeros(60), np.zeros(60)) is None  # a sector that never moved
    drifting = np.cumsum(np.random.default_rng(0).normal(0, 1, 60)) * 0.001
    assert maths.snap_back(drifting, np.random.default_rng(5).normal(0, 0.01, 60)) == 0.0  # the gap does not close


def app_forecast():
    f = {"sigma_d": 0.02, "sigma_h": 0.02 * math.sqrt(5) * 1.1, "S": 0.8, "drift": 0.001, "ic": 0.03, "price": 200.0}
    mu = f["drift"] + f["ic"] * f["sigma_h"] * f["S"]
    return f | {"p_up": 0.52, "mid": 200 * math.exp(mu), "ranges": methods.shape("ledger", None, mu, f["sigma_h"], 200.0)}


def test_each_method_changes_one_step_only():
    f, got = app_forecast(), {"har": 0.018, "trees": 0.02, "net": 0.021, "garch": 0.025, "sigma_d": 0.02}
    z = maths.past_surprises(np.random.default_rng(1).standard_normal(3000) * 0.02, np.full(3000, 0.0004), 1)
    by = {k: methods.variant(f, k, got, 0.03, z, {"trend": 1.0, "snapback": -2.0, "claude": 2.0, "claude_news": -1.0}.get(k), 5) for k in methods.METHODS}
    width = {k: math.log(v["ranges"]["80"][1] / v["ranges"]["80"][0]) for k, v in by.items()}
    assert by["ledger"]["p_up"] == f["p_up"] and by["ledger"]["ranges"] == f["ranges"]
    for k in ("har", "trees", "net", "garch"):  # a range method makes the range wider or narrower in step with its own volatility
        assert width[k] / width["ledger"] == pytest.approx(got[k] / 0.02)
    assert width["riskmetrics"] / width["ledger"] == pytest.approx(1.5)
    for k in ("trend", "snapback", "drift", *methods.CLAUDE):  # a direction method keeps the width and moves the middle
        assert width[k] == pytest.approx(width["ledger"])
    assert by["trend"]["mid"] > by["drift"]["mid"] > by["snapback"]["mid"] and by["drift"]["mid"] == pytest.approx(200 * math.exp(0.001))


def test_a_method_with_nothing_to_go_on_gives_nothing():
    f = app_forecast()
    assert all(methods.variant(f, k, None, 0.02, None, None, 5) is None for k in ("har", "trees", "net", "garch", "history", "trend", "snapback", *methods.CLAUDE))
    assert methods.variant(f, "riskmetrics", None, 0.02, None, None, 5) and methods.variant(f, "drift", None, 0.02, None, None, 5)


def test_every_method_has_a_saved_test_result():
    s = methods.study()
    assert set(s) == set(methods.METHODS) and s["drift"] == s["claude"] == s["claude_news"] == {}
    assert all(set(s[k]) == {"1d", "1w", "1m"} for k in s if s[k])
    assert all(0.7 < x["in80"] < 0.9 for k, (kind, _) in methods.METHODS.items() if kind != "direction" for x in s[k].values())
