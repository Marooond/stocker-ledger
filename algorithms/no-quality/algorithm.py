"""The app's own weighted sum with one factor left out. The other weights are scaled up so they still add to the same total."""


def run(snapshot, settings):
    skip, out = settings["leave_out"], {}
    for ticker, share in snapshot["shares"].items():
        out[ticker] = {}
        for h, z in share["factors"].items():
            weights = snapshot["weights"][h]
            kept = sum(w for k, w in weights.items() if k != skip)
            total = sum(w * (z[k] or 0.0) for k, w in weights.items() if k != skip)
            signal = total * sum(weights.values()) / kept
            out[ticker][h] = max(-3.0, min(3.0, signal))
    return out
