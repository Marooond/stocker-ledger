import math
from datetime import date

import pytest
from scipy.stats import norm

from stocker.quant import load_config, quality
from stocker.quant.quality import Figure, Measure

CFG, TODAY = load_config(), date(2026, 12, 24)


def fig(v, day="2026-09-30", cur="USD"):
    return Figure(v, day, cur)


def company(profit=20, assets=100, debt=30, cash=10, **more):
    return {"operating_profit": fig(profit), "total_assets": fig(assets), "debt": fig(debt), "cash": fig(cash)} | more


def test_company_measures_by_hand():
    m = quality.measures(company(minorities=fig(5)), 175, None, False, TODAY, CFG)
    assert (m["profit"].value, m["debt"].value, m["price"].value) == (0.2, 0.2, 20 / (175 + 30 - 10 + 5))


def test_bank_measures_use_equity_and_never_need_debt_or_operating_profit():
    m = quality.measures({"net_profit": fig(12), "equity": fig(100), "total_assets": fig(1000)}, 150, None, True, TODAY, CFG)
    assert (m["profit"].value, m["debt"].value, m["price"].value) == (0.12, 0.1, 0.08)


def test_missing_old_mixed_and_meaningless_figures_are_not_available():
    f = company()
    del f["cash"]
    m = quality.measures(f, 100, None, False, TODAY, CFG)
    assert m["profit"].value == 0.2 and m["debt"].value is None and "cash" in m["debt"].reason
    m = quality.measures(company(operating_profit=fig(20, "2025-06-30")), 100, None, False, TODAY, CFG)
    assert m["profit"].value is None and "too old" in m["profit"].reason
    m = quality.measures(company(total_assets=fig(100, cur="GBP")), 100, None, False, TODAY, CFG)
    assert "different currencies" in m["profit"].reason and m["price"].value is not None
    m = quality.measures(company(debt=1, cash=500), 100, None, False, TODAY, CFG)
    assert m["price"].value is None and "zero or below" in m["price"].reason
    m = quality.measures(company(), None, "No price has arrived yet", False, TODAY, CFG)
    assert m["price"].reason == "No price has arrived yet"
    m = quality.measures({"net_profit": fig(5), "equity": fig(-10), "total_assets": fig(100)}, 100, None, True, TODAY, CFG)
    assert m["profit"].value is None


def test_a_loss_ranks_last_and_is_not_hidden():
    m = quality.measures(company(profit=-5), 100, None, False, TODAY, CFG)
    assert m["profit"].value < 0 and m["price"].value < 0


def test_rank_score():
    z, rank, n = quality.rank_score(5, [1, 2, 3, 4, 9], True)
    assert (rank, n) == (5, 6) and z == pytest.approx(norm.ppf(4.5 / 6))
    assert quality.rank_score(5, [1, 2, 3, 4, 9], False)[0] == pytest.approx(-z)
    assert quality.rank_score(3, [3, 3, 3, 3, 3], True)[0] == 0  # all level
    assert quality.rank_score(1e9, [1, 2, 3, 4, 5], True)[0] == quality.rank_score(6, [1, 2, 3, 4, 5], True)[0]  # an extreme value counts once


def group(n, **change):
    g = {f"S{i}": {"profit": Measure(i / 10), "debt": Measure(i / 10), "price": Measure(i / 10)} for i in range(n)}
    for k, v in change.items():
        g[k] = g[k] | v
    return g


def test_scores_of_a_group_average_to_zero_and_lower_debt_is_better():
    g = group(7)
    zs = [quality.quality_z(t, g, False, CFG).z for t in g]
    assert math.fsum(zs) == pytest.approx(0) and zs == sorted(zs)
    top = {m["key"]: m["z"] for m in quality.quality_z("S6", g, False, CFG).details["measures"]}
    assert top["profit"] > 0 > top["debt"]
    assert quality.quality_z("S6", g, True, CFG).details["measures"][1]["z"] > 0  # for a bank it is a cushion, so more is better


def test_needs_five_other_companies():
    assert quality.quality_z("S0", group(5), False, CFG).z is None
    assert quality.quality_z("S0", group(6), False, CFG).z is not None
    f = quality.quality_z("S0", group(6, S3={"debt": Measure(None, "x")}), False, CFG)
    assert f.z is not None and "two of the three" in f.reason and "Only 4 other" in f.reason
    f = quality.quality_z("S0", group(6, S3={"debt": Measure(None, "x"), "price": Measure(None, "x")}), False, CFG)
    assert f.z is None and "Only 4 other" in f.reason


def test_the_working_gives_the_shown_result():
    figs = {f"S{i}": quality.measures(company(profit=3 * i - 4, debt=10 + i, cash=i * i), 90 + i, None, False, TODAY, CFG) for i in range(6)}
    f = quality.quality_z("S1", figs, False, CFG)
    assert len(f.maths) == 7
    for m in f.maths:
        got = eval(m["filled"], {"__builtins__": {}}, {"Ninv": norm.ppf})
        assert got == pytest.approx(m["result"], abs=1e-6), m
