"""Do four more ways of setting the price range beat the one the app uses? Walk-forward test on all 51 shares.

Usage: methods_study.py OHLC_DIR
Fixed before looking at any result: GJR-GARCH, a small neural network, filtered historical simulation (on Log-HAR), and an equal
average of Log-HAR, trees, GARCH and network. They are compared with the app's own method (Log-HAR and trees averaged) and with
J.P. Morgan's 1996 RiskMetrics formula. Same data, refits and periods as volatility_study.py: 2018 to 2023 to choose, 2024 on to test.
Score: the interval score of the 80% range (Gneiting and Raftery): its width, plus a penalty when the price ends outside. Lower is
better, and it can be used for every method, including the one with no formula for its shape. Divided by the default's average.
Rule: a new method replaces the default only if it is better with t > 2 in both periods, at two of the three timeframes.
"""
import json, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
from scipy.stats import t as T

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT.parent)]
from volatility_study import H, K, START, TEST, load, nw_t, panel
from stocker.quant import methods as M
from stocker.ranges import daily_variance, fit_pair

DEFAULT = "HAR and trees (the app)"
NAMES = [DEFAULT, "Log-HAR", "Boosted trees", "RiskMetrics", "GJR-GARCH", "Neural network", "Historical simulation", "All four averaged"]
CUTS = [np.datetime64(f"{y}-{mo}-01") for y in range(2018, 2027) for mo in ("01", "07")]
Q = T.ppf(.9, 5) * K, T.ppf(.975, 5) * K


def period(job):
    folder, k, a, b = job
    rows = panel(Path(folder)); m = H[k]
    for r in rows:
        o = load(Path(folder) / f"{r['name']}.json")[1]
        r["r"] = daily_variance(*o[:4])[0]
    cat = lambda f: np.concatenate([f(r) for r in rows])
    d, f, e, i, r1 = cat(lambda r: r["d"]), cat(lambda r: r["f"]), cat(lambda r: r["e"]), cat(lambda r: np.full(len(r["d"]), r["i"])), cat(lambda r: r["r"])
    y, v, end = (cat(lambda r: r["t"][k][j]) for j in range(3))
    good = np.isfinite(f).all(1) & np.isfinite(e)
    tr, te = good & (end < a), good & (d >= a) & (d < b) & np.isfinite(y)
    if not te.any(): return None
    (har, tree), _ = fit_pair(f[tr], y[tr], v[tr], m)
    net = M.net_fit(f[tr], y[tr], v[tr], m)
    P = {"Log-HAR": har(f[te]), "Boosted trees": tree(f[te]), "RiskMetrics": e[te], "Neural network": net(f[te])}
    g, lo, hi, lo95, hi95 = (np.empty(te.sum()) for _ in range(5)); gt = np.empty(tr.sum()); known = np.array([False]); failed = 0
    h_all = har(f[tr])
    for s in np.unique(i[te]):
        mine, w, u = i == s, te & (i == s), i[te] == s
        p = M.gjr_fit(r1[mine & (d < a)])
        if p: g[u] = M.gjr_average(M.gjr_path(r1[mine], p), p, m)[te[mine]]
        else: g[u] = e[w]; failed += 1
        own = i[tr] == s
        z = M.past_surprises(y[tr][own] if own.sum() > 500 else y[tr], h_all[own] if own.sum() > 500 else h_all, m)
        lo95[u], lo[u], _, _, hi[u], hi95[u] = np.quantile(z, M.QUANTILES)
    P["GJR-GARCH"] = g
    P[DEFAULT] = np.sqrt(P["Log-HAR"] * P["Boosted trees"])
    P["All four averaged"] = (P["Log-HAR"] * P["Boosted trees"] * g * P["Neural network"]) ** 0.25
    out = {}
    yy = y[te]
    for n in NAMES:
        s = np.sqrt((P["Log-HAR"] if n == "Historical simulation" else P[n]) * m); mid = 0.0002 * m
        L, U = (lo * s, hi * s) if n == "Historical simulation" else (-Q[0] * s, Q[0] * s)
        L95, U95 = (lo95 * s, hi95 * s) if n == "Historical simulation" else (-Q[1] * s, Q[1] * s)
        x = yy - mid
        out[n] = (U - L + 10 * np.maximum(L - x, 0) + 10 * np.maximum(x - U, 0), (x >= L) & (x <= U), (x >= L95) & (x <= U95))
    return k, d[te], end[te], out, failed


if __name__ == "__main__":
    jobs = [(sys.argv[1], k, a, b) for k in H for a, b in zip(CUTS, CUTS[1:] + [np.datetime64("2027-07-01")])]
    with ProcessPoolExecutor(4) as ex: got = [x for x in ex.map(period, jobs) if x]
    res = {}
    for k in H:
        part = [x for x in got if x[0] == k]; d = np.concatenate([x[1] for x in part]); end = np.concatenate([x[2] for x in part])
        print(f"\n{k}: GARCH fits that failed {sum(x[4] for x in part)}")
        for name, mask in (("choose", (d >= START) & (end < TEST)), ("test", d >= TEST)):
            base = np.concatenate([x[3][DEFAULT][0] for x in part])[mask]
            for n in NAMES:
                sc, c80, c95 = (np.concatenate([x[3][n][j] for x in part])[mask] for j in range(3))
                gain = (base - sc) / base.mean()
                t = 0.0 if n == DEFAULT else float(nw_t(gain, d[mask], max(5, 2 * H[k])))
                res[f"{k}|{name}|{n}"] = dict(gain_pct=round(100 * float(gain.mean()), 3), t=round(t, 2), in80=round(float(c80.mean()), 4), in95=round(float(c95.mean()), 4), n=int(mask.sum()))
                print(f"{k} {name:6} {n:26} gain {100*gain.mean():+7.3f}% t {t:+6.2f}  in80 {c80.mean():.1%}  in95 {c95.mean():.1%}")
    (ROOT / "methods_results.json").write_text(json.dumps(res, indent=1) + "\n")
