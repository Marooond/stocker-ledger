"""Scores are checked against numbers worked out by hand or by a second method."""
import math
import random

import numpy as np
import pytest

from stocker.quant import record, sizing


def row(day="2026-01-05", p=0.52, S=0.1, ret=0.01, index_ret=0.0, base=0.55, inside=1, cost=0.004):
    return {"day": day, "p_up": p, "S": S, "ret": ret, "index_ret": index_ret, "base_rate": base, "in50": inside, "in80": inside, "in95": inside, "cost": cost}


def days(n):
    return [f"d{i:04}" for i in range(n)]


def test_brier_by_hand():
    got = record.score([row(p=0.6, ret=0.02), row(p=0.6, ret=-0.02)], 1)
    assert got["brier"] == pytest.approx((0.16 + 0.36) / 2) and got["coin"]["brier"] == 0.25
    assert got["hits"] == 1 and got["misses"] == 1 and got["rose"] == 1


def test_an_unchanged_price_did_not_rise():
    assert record.score([row(p=0.5, ret=0.0)], 1)["rose"] == 0


def test_newey_west_matches_the_plain_error_without_overlap_and_grows_with_it():
    x = np.random.default_rng(1).normal(size=400)
    assert record.newey_west(x, 0) == pytest.approx(x.std(ddof=1) / 20)
    overlapping = np.convolve(x, np.ones(5) / 5, "valid")
    assert record.newey_west(overlapping, 4) > 1.7 * overlapping.std(ddof=1) / math.sqrt(len(overlapping))
    assert record.newey_west([1.0, 1.0, 1.0], 1) is None and record.newey_west([1.0], 0) is None


def test_newey_west_by_hand():
    e = np.array([1.0, -1.0, 2.0, -2.0])
    var = (10 / 4 + 2 * 0.5 * (-1 - 2 - 4) / 4) * 4 / 3
    assert record.newey_west(e, 1) == pytest.approx(math.sqrt(var / 4))


def test_rank_correlation():
    assert record.spearman([1, 2, 3, 4, 5], [10, 20, 30, 40, 500]) == pytest.approx(1)
    assert record.spearman([1, 2, 3, 4], [1, 2, 3, 4]) is None  # too few shares to rank
    assert record.spearman([1, 1, 1, 1, 1], [1, 2, 3, 4, 5]) is None


def test_ic_used_follows_the_brief():
    assert record.ic_used(0, None) == 0.03 and record.ic_used(1600, 0.05) == pytest.approx(0.04)
    assert record.ic_used(1600, 0.5) == 0.05 and record.ic_used(1600, -0.5) == 0


def test_calibration_counts_every_forecast_once():
    rows = [row(p=p) for p in (0.0, 0.479, 0.48, 0.5, 0.52, 0.539, 0.54, 1.0)]
    assert [b["n"] for b in record.score(rows, 1)["calibration"]] == [2, 1, 1, 2, 2]


def test_wilson_interval_known_value():
    lo, hi = record.wilson(5, 10)
    assert (round(lo, 3), round(hi, 3)) == (0.237, 0.763) and record.wilson(0, 0) is None


def simulated(n_days, skill, seed=3, shares=20, p=lambda s: 0.5 + 0.02 * s):
    rng, out = random.Random(seed), []
    for d in days(n_days):
        for _ in range(shares):
            s = rng.gauss(0, 1)
            r = 0.02 * (skill * s + math.sqrt(1 - skill ** 2) * rng.gauss(0, 1))
            out.append(row(day=d, p=p(s), S=s, ret=r, base=0.5, inside=int(abs(r) < 0.0256)))
    return out


def test_a_known_skill_is_recovered_and_the_effective_number_is_about_right():
    got = record.score(simulated(500, 0.06), 1)
    assert got["ic"] == pytest.approx(0.06, abs=0.025) and 7000 < got["n_effective"] <= 10000
    assert got["level"] == "Medium" or got["level"] == "High"


def test_twenty_copies_of_one_forecast_are_not_twenty_forecasts():
    rng, rows = random.Random(1), []
    for d in days(200):
        good = rng.random() < 0.5
        rows += [row(day=d, S=i, ret=(i if good else -i) * 0.001) for i in range(20)]  # every share says the same thing
    assert record.score(rows, 1)["n_effective"] < 400  # 4,000 rows, but only 200 separate facts


def test_no_error_bar_or_promotion_on_a_short_record():
    got = record.score(simulated(15, 0.5), 1)
    assert got["ic_se"] is None and got["n_effective"] == 0 and got["ic_used"] == 0.03 and got["level"] == "Low"


def test_a_record_that_stays_worse_raises_the_warning_and_a_good_one_does_not():
    bad = simulated(80, 0.0, p=lambda s: 0.8)
    assert record.score(bad, 1)["warning"] and record.score(bad, 1)["level"] == "Low"
    assert not record.score(bad[:59 * 20], 1)["warning"]  # too early
    assert not record.score(simulated(80, 0.3, p=lambda s: 0.5 + 0.1 * max(-1, min(1, s))), 1)["warning"]


def test_overlap_limits_the_effective_number():
    assert record.score(simulated(100, 0.0), 21)["n_effective"] <= 100 * 20 / 21


def test_past_rate_uses_only_the_closes_given():
    assert record.past_rate(list(range(100)), 1) == 1 and record.past_rate(list(range(60)), 1) is None
    assert record.past_rate([1, 2] * 50, 1) == pytest.approx(50 / 99)


def test_costs_split_and_add_up():
    assert sizing.split_cost("UK", 0.006) == pytest.approx((0.0055, 0.0005)) and sizing.split_cost("US", 0.004) == pytest.approx((0.002, 0.002))
    assert sizing.split_cost("UK", 0.003) == pytest.approx((0.003, 0)) and sum(sizing.split_cost("UK", 0.02)) == pytest.approx(0.02)


def test_each_limit_can_be_the_one_that_binds():
    def f(**k):
        return sizing.most_allowed(**({"equity": 10000, "cash": 10000, "in_category": 0, "price": 100, "lower": 95, "buy_cost": 0, "sell_cost": 0} | k))
    assert f()["amount"] == 500 and "one share" in f()["limit"]
    assert f(in_category=2300)["amount"] == pytest.approx(200) and "category" in f(in_category=2300)["limit"]
    assert f(lower=50)["amount"] == pytest.approx(200) and "lower" in f(lower=50)["limit"]
    assert f(cash=20)["amount"] == 20 and f(in_category=9999)["amount"] == 0


def test_several_headlines_about_one_announcement_count_once():
    from stocker.quant.events import Event, distinct
    def e(i, s, m=0.3, age=0.5):
        return Event(i, s, 1, 1, 1, m, age)
    got = distinct([(e("a", 0.5), "merger"), (e("b", 0.5, 0.8), "merger"), (e("c", -0.5), "merger"), (e("d", 0.5), "product"), (e("old", 0.5, age=9), "merger")])
    assert [x.cluster_id for x, _ in got] == ["b", "c", "d", "old"]
