"""Can past prices predict which of the app's 20 shares will beat their own index? Walk-forward test.

Usage: direction_study.py OHLC_DIR [RESULTS_FILE]
Eight candidates, fixed before looking at any result. 2018 to 2023 is for choosing; January 2024 onwards is the final test.
Score: each day, the rank correlation (IC) between a method's score and the later return above the share's index, averaged,
with a Newey-West error because the timeframes overlap. With 8 methods x 3 timeframes, about one of 24 results would pass
t = 2 by luck, so a method needs t > 3 in the choosing years and the same sign with t > 2 in the final test.
Limits: the 20 shares were chosen today, so past failures are missing, which flatters trend methods most. Prices only: there is
no free archive of past news as it was seen at the time, so the news factors cannot be tested this way.
best4_pct is the average return above the index of the four highest-scored shares, before costs (0.4% US, 0.6% UK a round trip).
all_pct is the same for all 20 shares: any gain there comes from knowing today which companies did well, not from a method.
Second run (24 December 2026, direction_results_51.json): all 51 shares and two more candidates, fixed before that run: Avellaneda and
Lee's snap-back score and a small neural network. With 10 methods x 3 timeframes, luck alone would pass t = 2 about once or twice.
Both percentages were added after the first run, to show whether a passing method could pay its costs. Nothing else changed.
"""
import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from stocker.quant.methods import snap_back
from stocker.quant.record import newey_west, spearman

H = {"1d": 1, "1w": 5, "1m": 21}
CHOOSE, TEST = np.datetime64("2018-01-01"), np.datetime64("2024-01-01")


def load(path):
    r = json.loads(path.read_text())["chart"]["result"][0]
    a = np.array([x if x else np.nan for x in r["indicators"]["adjclose"][0]["adjclose"]], float)
    d = np.array(r["timestamp"], "datetime64[s]").astype("datetime64[D]")
    ok = np.isfinite(a)
    return d[ok], a[ok]


def rolling(x, n, f):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        out[n - 1:] = f(np.lib.stride_tricks.sliding_window_view(x, n), axis=1)
    return out


def lag_sum(x, first, last):
    """Sum of x from `first` to `last` days ago, both included."""
    c = np.concatenate([[0], np.cumsum(x)])
    out = np.full(len(x), np.nan)
    i = np.arange(first, len(x))
    out[i] = c[i - last + 1] - c[i - first]
    return out


def one_share(d, p, di, pi):
    """Features known at each close, and the return above the index afterwards."""
    days, a, b = np.intersect1d(d, di, return_indices=True)
    lp, li = np.log(p[a]), np.log(pi[b])
    r, m = np.diff(lp, prepend=lp[0]), np.diff(li, prepend=li[0])
    x = r - m
    vol = rolling(r, 60, np.std)
    f = {"week": lag_sum(x, 4, 0), "month": lag_sum(x, 20, 0), "trend": lag_sum(x, 251, 21), "half_year": lag_sum(x, 125, 21), "vol": vol,
         "high": lp - rolling(lp, 252, np.max)}
    f["return"] = r
    y = {}
    for k, h in H.items():
        y[k] = np.full(len(x), np.nan)
        y[k][:-h] = (lp[h:] - lp[:-h]) - (li[h:] - li[:-h])
    return days, f, y


def main(folder):
    cfg = json.loads((ROOT / "config" / "shares.json").read_text())
    model = json.loads((ROOT / "config" / "model.json").read_text())["weights"]
    index = {m: load(folder / f"{b['id']}.json") for m, b in cfg["benchmarks"].items()}
    got = {s["id"]: one_share(*load(folder / f"{s['id']}.json"), *index[s["market"]]) for s in cfg["shares"]}
    names, cats = list(got), [s["category"] for s in cfg["shares"]]
    days = np.unique(np.concatenate([g[0] for g in got.values()]))
    keys = ["week", "month", "trend", "half_year", "vol", "high"]
    R = np.full((len(days), len(names)), np.nan)
    F, Y = np.full((len(keys), len(days), len(names)), np.nan), {k: np.full((len(days), len(names)), np.nan) for k in H}
    for j, (dd, f, y) in enumerate(got.values()):
        i = np.searchsorted(days, dd)
        R[i, j] = f["return"]
        for n, k in enumerate(keys):
            F[n, i, j] = f[k]
        for k in H:
            Y[k][i, j] = y[k]
    A = dict(zip(keys, F))
    group = np.array(cats)
    sector = np.stack([np.nanmean(np.where(group == c, A["week"], np.nan), axis=1) for c in cats], axis=1)
    unit = A["vol"] * np.sqrt(5)
    reversal, trend = np.clip(-(A["week"] - sector) / unit, -3, 3), np.clip(A["trend"] / (A["vol"] * np.sqrt(231)), -3, 3)

    # Each share against the average of the others in its sector, on the days both traded.
    snap = np.full(R.shape, np.nan)
    for j, c in enumerate(cats):
        others = np.nanmean(R[:, [n for n in range(len(names)) if cats[n] == c and n != j]], axis=1)
        own = np.flatnonzero(np.isfinite(R[:, j]) & np.isfinite(others))
        for n in range(60, len(own)):
            v = snap_back(R[own[n - 59:n + 1], j], others[own[n - 59:n + 1]])
            snap[own[n], j] = np.nan if v is None else np.clip(v, -3, 3)

    def ranks(x):  # each day's features on a common 0 to 1 scale
        o = np.where(np.isfinite(x), x, np.inf).argsort(1).argsort(1).astype(float)
        n = np.isfinite(x).sum(1, keepdims=True)
        return np.where(np.isfinite(x), o / np.maximum(n - 1, 1) - 0.5, np.nan)

    X = np.stack([ranks(A[k]) for k in keys] + [ranks(reversal)], axis=-1)
    out = {}
    for k, h in H.items():
        w = model
        methods = {"Short-term reversal (last 5 days, against the sector)": reversal, "Trend (12 months ago to 1 month ago)": trend,
                   "Trend (6 months ago to 1 month ago)": A["half_year"], "Closeness to the 52-week high": A["high"], "Low volatility": -A["vol"],
                   "The app's own price factors with its weights": w["reversal"][k] * np.nan_to_num(reversal) + np.where(np.isfinite(trend), w["trend"][k] * trend, np.nan)}
        ridge, trees, net = (np.full(Y[k].shape, np.nan) for _ in range(3))
        target = ranks(Y[k])
        good = np.isfinite(X).all(-1)
        starts = [np.datetime64(f"{y}-01-01") for y in range(2018, 2027)]
        for a, b in zip(starts, starts[1:] + [np.datetime64("2100-01-01")]):
            cut = np.searchsorted(days, a)
            fit, use = np.zeros_like(good), np.zeros_like(good)
            fit[:max(0, cut - h - 1)] = True  # only outcomes already known on that day
            use[(days >= a) & (days < b)] = True
            fit &= good & np.isfinite(target)
            use &= good
            ridge[use] = Ridge(alpha=100.0).fit(X[fit], target[fit]).predict(X[use])
            trees[use] = HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=100, min_samples_leaf=200, random_state=0).fit(X[fit], target[fit]).predict(X[use])
            net[use] = np.mean([MLPRegressor(hidden_layer_sizes=(16, 8), alpha=1.0, batch_size=512, max_iter=10, tol=0, n_iter_no_change=50, random_state=q)
                                .fit(X[fit], 3 * target[fit]).predict(X[use]) for q in range(3)], 0)
        methods["Snap-back against the sector (Avellaneda and Lee)"] = snap
        methods["Neural network on all of these"] = net
        methods |= {"Ridge regression on all of these": ridge, "Boosted trees on all of these": trees}
        out[k] = {}
        for name, s in methods.items():
            res = {}
            for part, on in (("choosing", (days >= CHOOSE) & (days < TEST)), ("final", days >= TEST)):
                ics, best, every = [], [], []
                for i in np.flatnonzero(on):
                    ok = np.isfinite(s[i]) & np.isfinite(Y[k][i])
                    v = spearman(s[i][ok], Y[k][i][ok]) if ok.sum() >= 10 else None
                    if v is not None:
                        ics.append(v)
                        best.append(np.expm1(Y[k][i][ok][np.argsort(-s[i][ok], kind="stable")[:4]]).mean())
                        every.append(np.expm1(Y[k][i][ok]).mean())
                se = newey_west(ics, h - 1)
                res[part] = {"ic": round(float(np.mean(ics)), 4), "t": round(float(np.mean(ics) / se), 2), "days": len(ics), "best4_pct": round(100 * float(np.mean(best)), 3), "all_pct": round(100 * float(np.mean(every)), 3)}
            c, t = res["choosing"], res["final"]
            res["passes"] = bool(abs(c["t"]) > 3 and abs(t["t"]) > 2 and c["ic"] * t["ic"] > 0)
            out[k][name] = res
            print(f"{k} {name[:52]:52} choosing IC {c['ic']:+.3f} t {c['t']:+.1f} | final IC {t['ic']:+.3f} t {t['t']:+.1f} best four {t['best4_pct']:+.3f}% all {t['all_pct']:+.3f}% {'PASS' if res['passes'] else ''}", flush=True)
    (ROOT / "research" / (sys.argv[2] if len(sys.argv) > 2 else "direction_results.json")).write_text(json.dumps({"from": str(days[0]), "to": str(days[-1]), "results": out}, indent=1) + "\n")


main(Path(sys.argv[1]))
