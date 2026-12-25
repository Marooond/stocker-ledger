"""Closeness to the 52-week high, compared with the other shares in the same market."""


def run(snapshot, settings):
    near = {}
    for ticker, share in snapshot["shares"].items():
        prices = share["close"][-settings["days"]:]
        if len(prices) >= settings["least"]:
            near.setdefault(share["market"], []).append((prices[-1] / max(prices), ticker))
    out = {}
    for market, rows in near.items():
        rows.sort()
        n = len(rows)
        for place, (_, ticker) in enumerate(rows):
            score = 3 * (place / (n - 1) - 0.5) if n > 1 else 0.0  # -1.5 for the furthest below its high, +1.5 for the nearest
            out[ticker] = {"1w": score, "1m": score}
    return out
