from algorithm import run

SETTINGS = {"days": 4, "least": 3}


def shares(**prices):
    return {"shares": {k: {"market": "UK", "close": v} for k, v in prices.items()}}


def test_nearest_to_its_high_scores_best():
    got = run(shares(A=[1, 2, 3, 4], B=[4, 3, 2, 1], C=[4, 4, 4, 3]), SETTINGS)
    assert got["A"]["1w"] == 1.5 and got["C"]["1w"] == 0 and got["B"]["1w"] == -1.5


def test_a_share_with_little_history_is_left_out():
    assert run(shares(A=[1, 2], B=[1, 2, 3, 4], C=[4, 3, 2, 1]), SETTINGS).keys() == {"B", "C"}


def test_one_share_alone_scores_nothing():
    assert run(shares(A=[1, 2, 3, 4]), SETTINGS) == {"A": {"1w": 0.0, "1m": 0.0}}
