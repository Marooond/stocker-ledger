from algorithm import run


def signal(z):
    weights = {"trend": 0.3, "reversal": 0.3, "quality": 0.4}
    snapshot = {"weights": {"1m": weights}, "shares": {"A": {"factors": {"1m": z}}}}
    return run(snapshot, {"leave_out": "quality"})["A"]["1m"]


def test_quality_makes_no_difference():
    assert signal({"trend": 1, "reversal": 1, "quality": 3}) == signal({"trend": 1, "reversal": 1, "quality": -3})


def test_the_other_weights_still_add_to_one():
    assert abs(signal({"trend": 1, "reversal": 1, "quality": None}) - 1) < 1e-9


def test_a_missing_factor_counts_as_zero():
    assert abs(signal({"trend": 1, "reversal": None, "quality": 0}) - 0.5) < 1e-9
