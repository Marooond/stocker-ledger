import math
import random

from algorithm import run

SETTINGS = {"decay": 0.94, "warm_up": 60, "own_share": 1.0, "inside": 0.8, "t_edge": 1.1434}


def prices(size, days=504):
    random.seed(1)
    out = [100.0]
    for _ in range(days - 1):
        out.append(out[-1] * math.exp(random.gauss(0, size)))
    return out


def ask(close, **changes):
    snapshot = {"horizon_days": {"1d": 1, "1w": 5}, "shares": {"A": {"close": close, "volatility": {"1d": 0.02, "1w": 0.02}}}}
    return run(snapshot, {**SETTINGS, **changes})["A"]


def test_finds_the_size_of_steady_moves():
    assert 0.014 < ask(prices(0.02))["1d"] < 0.028


def test_wilder_prices_give_a_wider_range():
    assert ask(prices(0.04))["1w"] > 1.5 * ask(prices(0.02))["1w"]


def test_no_view_with_little_history():
    assert ask(prices(0.02, 100)) == {"1d": None, "1w": None}


def test_with_no_share_of_its_own_it_repeats_the_app():
    assert abs(ask(prices(0.04), own_share=0.0)["1d"] - 0.02) < 1e-12
