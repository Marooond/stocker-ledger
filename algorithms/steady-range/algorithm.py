"""A simple volatility estimate, resized so that its past 80% ranges would have held 80% of the time, mixed with the app's own."""
import math


def corrected(close, days, settings):
    """Daily volatility for the next `days`, or None with too little history."""
    r = [math.log(b / a) for a, b in zip(close, close[1:])]
    warm, decay = settings["warm_up"], settings["decay"]
    if len(r) < warm + 100 + days:
        return None
    var = sum(x * x for x in r[:warm]) / warm
    misses = []
    for i in range(warm, len(r)):
        # var uses returns before i, so each past range is one that could have been set at the time
        if i + days <= len(r) and var > 0:
            misses.append(abs(sum(r[i:i + days])) / math.sqrt(var * days))
        var = decay * var + (1 - decay) * r[i] * r[i]
    misses.sort()
    place = min(len(misses) - 1, math.ceil(settings["inside"] * (len(misses) + 1)) - 1)
    return math.sqrt(var) * misses[place] / settings["t_edge"]


def run(snapshot, settings):
    out, w = {}, settings["own_share"]
    for ticker, share in snapshot["shares"].items():
        out[ticker] = {}
        for h in ("1d", "1w"):
            app = share["volatility"][h] if "volatility" in share else None
            mine = corrected(share["close"], snapshot["horizon_days"][h], settings)
            if app is None or mine is None or mine <= 0:
                out[ticker][h] = None
            else:
                out[ticker][h] = min(0.3, max(0.001, math.exp((1 - w) * math.log(app) + w * math.log(mine))))
    return out
