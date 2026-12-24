"""Other ways to forecast, beside the app's own. Pure maths, shared by the app and research/methods_study.py.

Range methods answer "how far may it move?". Direction methods answer "which way?". None of them is any firm's private
model: each is a published technique, named after the paper or document it comes from.
"""
from __future__ import annotations

import math
import warnings

import numpy as np

QUANTILES = (0.025, 0.1, 0.25, 0.75, 0.9, 0.975)
NET_STEP = 3   # neighbouring days are nearly the same, so the network learns from every third one
NET_SEEDS = 3
OU_DAYS = 60


# ---------- GJR-GARCH: volatility clusters, and falls raise it more than rises ----------

def gjr_path(r, p) -> np.ndarray:
    """One-step-ahead variance for the day after each return. p = (alpha, gamma, beta, long-run variance)."""
    from scipy.signal import lfilter
    a, g, b, v = p
    shock = v * (1 - a - g / 2 - b) + (a + g * (r < 0)) * r**2
    return lfilter([1.0], [1.0, -b], shock, zi=[b * v])[0]


def gjr_fit(r) -> tuple[float, float, float, float] | None:
    """Normal quasi-likelihood with the long-run variance fixed at the sample's (variance targeting). None if it fails."""
    from scipy.optimize import minimize
    r = np.asarray(r, float)
    v = float(np.mean(r**2))
    if len(r) < 500 or not v > 0:
        return None

    def loss(x):
        a, g, b = x
        if a + g / 2 + b >= 0.9995:
            return 1e3 * (1 + a + g / 2 + b)
        h = gjr_path(r[:-1], (a, g, b, v))
        return float(np.mean(np.log(h / v) + r[1:] ** 2 / h))

    best = min((minimize(loss, x0, method="L-BFGS-B", bounds=[(1e-4, 0.3), (0, 0.4), (0.3, 0.995)]) for x0 in ((0.03, 0.08, 0.90), (0.08, 0.10, 0.75))),
               key=lambda o: o.fun)
    a, g, b = map(float, best.x)
    return (a, g, b, v) if math.isfinite(best.fun) and a + g / 2 + b < 0.9995 else None


def gjr_average(h1, p, m: int):
    """Average variance over the next m days: it drifts back towards the long-run level."""
    a, g, b, v = p
    rho = a + g / 2 + b
    return v + (h1 - v) * (1 - rho**m) / (m * (1 - rho))


# ---------- a small neural network on the same seven inputs as HAR and the trees ----------

def net_fit(f, y, v, m: int):
    """Average of three small networks. Predicts log variance relative to the 21-day average, like the trees."""
    from sklearn.exceptions import ConvergenceWarning
    from sklearn.neural_network import MLPRegressor
    f, y, v = f[::NET_STEP], y[::NET_STEP], v[::NET_STEP]
    mean, sd = f.mean(0), f.std(0) + 1e-9
    target = np.log(v) - f[:, 2]
    c, s = target.mean(), target.std() + 1e-9
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)  # 15 passes is the setting that was tested, not a failure
        nets = [MLPRegressor(hidden_layer_sizes=(16, 8), alpha=1e-3, batch_size=512, learning_rate_init=2e-3, max_iter=15, tol=0, n_iter_no_change=50, random_state=k)
                .fit((f - mean) / sd, (target - c) / s) for k in range(NET_SEEDS)]

    def raw(x):
        z = np.clip((x - mean) / sd, -6, 6)
        return np.exp(np.clip(np.mean([n.predict(z) for n in nets], 0), -5, 5) * s + c + x[:, 2])

    scale = float(np.mean(y**2)) / m / float(np.mean(raw(f)))
    return lambda x: raw(x) * scale


# ---------- filtered historical simulation: the share's own past surprises, resized to today's volatility ----------

def past_surprises(y, var, m: int) -> np.ndarray:
    """Past m-day returns divided by the volatility forecast at the time, centred so they carry no view on direction."""
    z = np.asarray(y) / np.sqrt(np.asarray(var) * m)
    z = np.sort(z[np.isfinite(z)])
    return z - np.median(z)


def replay(z, mu: float, sig: float, price: float) -> dict:
    """Chance and ranges from the surprises themselves. No bell curve is assumed, so the two sides can differ."""
    q = np.quantile(z, QUANTILES)
    e = [price * math.exp(mu + sig * float(x)) for x in q]
    n = len(z)
    # A kernel-smoothed count, so one past day cannot make the chance jump.
    width = 1.06 * min(float(z.std()), float(np.subtract(*np.quantile(z, (0.75, 0.25)))) / 1.349) * n ** -0.2
    from scipy.stats import norm
    base = float(norm.cdf(z / width).mean())
    p = float(norm.cdf((z + mu / sig) / width).mean()) - base + 0.5
    return {"p_up": min(1.0, max(0.0, p)), "ranges": {"50": [e[2], e[3]], "80": [e[1], e[4]], "95": [e[0], e[5]]}}


# ---------- statistical arbitrage: how stretched is a share against its sector? ----------

def snap_back(own, sector) -> float | None:
    """Avellaneda and Lee's s-score, turned round so that a positive number means a rise is expected.

    Takes the last 60 daily returns of a share and of its sector. What the sector does not explain is added up into a
    path; if that path tends to return to its middle quickly enough, the score is its distance from it in standard deviations.
    """
    y, x = np.asarray(own, float)[-OU_DAYS:], np.asarray(sector, float)[-OU_DAYS:]
    if len(y) < OU_DAYS or not (np.isfinite(y).all() and np.isfinite(x).all()) or x.std() < 1e-9:
        return None
    b = float(np.cov(x, y, bias=True)[0, 1] / x.var())
    path = np.cumsum(y - y.mean() - b * (x - x.mean()))
    p0, p1 = path[:-1], path[1:]
    if p0.var() < 1e-14:
        return None
    k = float(np.cov(p0, p1, bias=True)[0, 1] / p0.var())
    if not 0 < k < math.exp(-1 / 30):  # the paper needs a typical return time under 30 trading days
        return 0.0
    c = float(p1.mean() - k * p0.mean())
    noise = float(np.std(p1 - c - k * p0))
    spread = noise / math.sqrt(1 - k * k)
    return -(float(path[-1]) - c / (1 - k)) / spread if spread > 1e-12 else None
