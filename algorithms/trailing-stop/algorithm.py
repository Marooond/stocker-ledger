"""Sell when the price has fallen from its best close since purchase by more than a set number of normal daily moves."""


def run(snapshot, settings):
    out = {}
    for p in snapshot["positions"]:
        share = snapshot["shares"].get(p["ticker"])
        if not share or "volatility" not in share or p["days_held"] < 1:
            continue
        since = share["close"][-p["days_held"]:]
        best = max([p["entry_price"], *since])
        fall = p["price"] / best - 1
        limit = -settings["moves"] * share["volatility"][p["horizon"]]
        if fall < limit:
            out[p["id"]] = f"It fell {-100 * fall:.1f}% from its best price since you bought it, more than the {-100 * limit:.1f}% allowed"
    return out
