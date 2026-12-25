from algorithm import run


def ask(price, close, held=3):
    snapshot = {"shares": {"A": {"close": close, "volatility": {"1m": 0.02}}},
                "positions": [{"id": "7", "ticker": "A", "horizon": "1m", "entry_price": 100.0, "price": price, "days_held": held}]}
    return run(snapshot, {"moves": 2.5})


def test_sells_after_a_large_fall_from_the_best_price():
    assert "7" in ask(103.0, [90.0, 105.0, 110.0, 103.0])


def test_keeps_a_share_after_a_small_fall():
    assert ask(107.0, [90.0, 105.0, 110.0, 107.0]) == {}


def test_a_high_from_before_the_purchase_does_not_count():
    assert ask(99.0, [150.0, 100.0, 101.0, 99.0]) == {}
