"""SPEC section 8 labels, and the data-quality grade they depend on."""
from __future__ import annotations

import math
from collections.abc import Sequence

from .common import is_num, param


def round_trip_cost(market: str, cfg: dict) -> float:
    if market not in ("UK", "US"):
        raise ValueError("market must be UK or US")
    return param(cfg, f"cost_{market.lower()}")


def data_grade(factors: Sequence[dict], cfg: dict) -> str:
    """A to D by the share of factor weight that was available."""
    have = math.fsum(f["weight"] for f in factors if f["available"]) + 1e-9
    return next((g for g in "ABC" if have >= param(cfg, f"grade_{g.lower()}")), "D")


def suggestion(S: float | None, alpha: float | None, cost: float, stale: bool, grade: str, held: bool = False,
               exit_reason: str | None = None, threshold: float = 0.5) -> dict:
    """Returns {label, reason}. Rules run in the brief's order.

    exit_reason: plain text when a price-edge or end-of-timeframe exit is met. The signal exit is checked here.
    """
    if grade not in ("A", "B", "C", "D"):
        raise ValueError("grade must be A, B, C or D")
    if not is_num(cost) or cost < 0:
        raise ValueError("cost must be zero or more")

    def out(label: str, reason: str) -> dict:
        return {"label": label, "reason": reason}

    if stale:
        return out("No view", "The price is out of date, so no suggestion is made.")
    if grade == "D":
        return out("No view", "Data quality is D: too much of the information is missing.")
    if not is_num(S) or not is_num(alpha):
        return out("No view", "The forecast is not available.")
    sig = f"The combined signal is {S:+.3f}"
    edge = f"The expected edge is {alpha:.3%} and the round-trip cost is {cost:.3%}"
    if held:
        if exit_reason:
            return out("Sell", f"Held, and an exit rule is met: {exit_reason}")
        if S <= -threshold:
            return out("Sell", f"Held, and an exit rule is met. {sig}, at or below -{threshold:g}.")
        return out("Hold", f"Held, and no exit rule is met. {sig}, above -{threshold:g}.")
    if S >= threshold:
        if alpha > cost:
            return out("Buy", f"{sig}, at or above {threshold:g}. {edge}, so the edge covers the cost.")
        return out("Lean buy", f"{sig}, at or above {threshold:g}. {edge}, so the edge does not cover the cost.")
    if S <= -threshold:
        return out("Lean sell", f"{sig}, at or below -{threshold:g}. Avoid buying. The app does not short sell.")
    return out("No clear edge", f"{sig}, between -{threshold:g} and {threshold:g}, too weak to act on.")
