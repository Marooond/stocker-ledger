"""How much pretend money one trade may use (SPEC section 8). Pure."""
from __future__ import annotations

PER_SHARE, PER_CATEGORY, MAX_LOSS = 0.05, 0.25, 0.01
STAMP = 0.005
MIN_TRADE = 10.0


def split_cost(market: str, round_trip: float) -> tuple[float, float]:
    """Round-trip cost as (paid when buying, paid when selling). UK stamp duty is charged only on the purchase."""
    stamp = min(round_trip, STAMP) if market == "UK" else 0.0
    rest = (round_trip - stamp) / 2
    return stamp + rest, rest


def loss_if_stopped(price: float, lower: float, buy_cost: float, sell_cost: float) -> float:
    """Fraction of the money spent that is lost if the price goes straight to the lower 80% edge, costs included."""
    return 1 - (1 - buy_cost) * (lower / price) * (1 - sell_cost)


def most_allowed(equity: float, cash: float, in_category: float, price: float, lower: float, buy_cost: float, sell_cost: float) -> dict:
    """The largest amount in pounds, costs included, and the limit that set it."""
    limits = {
        "5% of the portfolio in one share": PER_SHARE * equity,
        "25% of the portfolio in one category": PER_CATEGORY * equity - in_category,
        "1% of the portfolio lost at the lower 80% edge": MAX_LOSS * equity / loss_if_stopped(price, lower, buy_cost, sell_cost),
        "the cash left": cash,
    }
    why = min(limits, key=limits.get)
    return {"amount": max(0.0, limits[why]), "limit": why, "limits": {k: max(0.0, v) for k, v in limits.items()}}
