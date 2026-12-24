"""Which model best predicts how far a share may move? Walk-forward test on the app's 20 shares.

Usage: volatility_study.py OHLC_DIR [RESULTS_FILE]
Seven candidates, fixed before looking at any result. The choice uses 2018 to 2023 only; 2024 onwards is the final test.
The study was run twice. The first run showed impossible highs and lows in the free data, so a cap was added in
stocker/ranges.py (daily_variance) and it was run again. Candidates and settings did not change between runs.
Every model is refitted each January and July on data whose outcome was already known on that day.
Scores: QLIKE (how well variance is predicted, lower is better) and the average log score of the app's own
Student-t range for the realised return (higher is better), plus how often the 80% range held the result.
Stage 3 ran it once more, unchanged, on all 51 shares, to see whether the chosen model also holds for the new ones (volatility_results_51.json).
Limits: the shares were chosen today, so past failures are missing; no news or earnings dates are used.
"""
import json, sys
from pathlib import Path
import numpy as np
from scipy.stats import t as T

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stocker.ranges import H, daily_variance, fit_pair, inputs, ols, outcomes  # the app runs this exact code

TEST = np.datetime64("2024-01-01"); START = np.datetime64("2018-01-01")
K = np.sqrt(3 / 5)


def load(path):
    r = json.loads(path.read_text())["chart"]["result"][0]
    q = r["indicators"]["quote"][0]; adj = r["indicators"]["adjclose"][0]["adjclose"]
    a = np.array([[x if x else np.nan for x in v] for v in (q["open"], q["high"], q["low"], q["close"], adj)], float)
    ok = np.isfinite(a).all(0)
    d = np.array(r["timestamp"], "datetime64[s]").astype("datetime64[D]")
    return d[ok], a[:, ok]


def ewma(v, decay=0.94, warm=60):
    out = np.full(len(v), np.nan); s = v[:warm].mean()
    for i in range(warm, len(v)):
        s = decay * s + (1 - decay) * v[i]; out[i] = s
    return out


def panel(folder):
    vd, v = load(folder / "VIX.json"); rows = []
    shares = [p for p in sorted(folder.glob("*.json")) if p.stem not in ("VIX", "SPY", "ISF", "UKX")]
    for i, p in enumerate(shares):
        d, (o, h, l, c, adj) = load(p)
        r, rv = daily_variance(o, h, l, c); d = d[1:]             # price return, matching a price range
        f = inputs(d, r, rv, vd, v[3]); t = {k: outcomes(d, r, rv, m) for k, m in H.items()}
        rows.append(dict(name=p.stem, i=i, d=d, f=f, e=ewma(r ** 2), er=ewma(rv), t=t))
    return rows


def ols(X, y):
    A = np.column_stack([np.ones(len(X)), X])
    return np.linalg.lstsq(A, y, rcond=None)[0]


def run(rows, k):
    m = H[k]
    d, f, e, er, i = (np.concatenate(x) for x in ([r["d"] for r in rows], [r["f"] for r in rows], [r["e"] for r in rows],
                                                [r["er"] for r in rows], [np.full(len(r["d"]), r["i"]) for r in rows]))
    y, y2, end = (np.concatenate([r["t"][k][j] for r in rows]) for j in range(3))
    good = np.isfinite(f).all(1) & np.isfinite(e) & np.isfinite(er)
    names = ["EWMA 0.94 (brief)", "EWMA on price range", "Log-HAR per share", "Log-HAR pooled", "Log-HAR pooled + VIX + falls", "Boosted trees"]
    P = {n: np.full(len(d), np.nan) for n in names + ["Average of HAR+VIX and trees"]}
    P[names[0]] = e.copy()                                                  # exactly as the brief: no calibration
    cuts = [np.datetime64(f"{yr}-{mo}-01") for yr in range(2018, 2027) for mo in ("01", "07")]
    for a, b in zip(cuts, cuts[1:] + [np.datetime64("2027-07-01")]):
        tr, te = good & (end < a), good & (d >= a) & (d < b)
        if not te.any(): continue
        ly = np.log(y2)
        def put(name, ptr, pte, per=None):                                  # one scale factor so variance matches past returns
            P[name][te] = pte * np.mean(y[tr] ** 2) / m / np.mean(ptr)
        put(names[1], er[tr], er[te])
        q1, q2 = np.empty(tr.sum()), np.empty(te.sum())
        for s in np.unique(i):
            u, w = tr & (i == s), te & (i == s)
            if u.sum() < 250: q1[i[tr] == s] = er[u]; q2[i[te] == s] = er[w]; continue
            co = ols(f[u][:, :3], ly[u]); g = lambda x: np.exp(co[0] + x[:, :3] @ co[1:])
            q1[i[tr] == s] = g(f[u]); q2[i[te] == s] = g(f[w])
        put(names[2], q1, q2)
        co = ols(f[tr][:, :4], ly[tr]); g = lambda x: np.exp(co[0] + x[:, :4] @ co[1:]); put(names[3], g(f[tr]), g(f[te]))
        pair, _ = fit_pair(f[tr], y[tr], y2[tr], m)
        P[names[4]][te], P[names[5]][te] = pair[0](f[te]), pair[1](f[te])
    P["Average of HAR+VIX and trees"] = np.sqrt(P[names[4]] * P[names[5]])
    have = good & np.isfinite(y) & (d >= START) & np.all([np.isfinite(p) for p in P.values()], 0)
    out = {}
    for period, mask in (("choose", have & (end < TEST)), ("test", have & (d >= TEST))):
        for n, p in P.items():
            s = np.sqrt(p[mask] * m); z = (y[mask] - 0.0002 * m) / s
            ll = T.logpdf(z / K, 5) - np.log(s * K); c80 = np.mean(np.abs(z / K) < T.ppf(.9, 5)); c95 = np.mean(np.abs(z / K) < T.ppf(.975, 5))
            ql = y2[mask] / p[mask] * (np.mean(y[mask] ** 2) / m / np.mean(y2[mask])) + np.log(p[mask])
            out[period, n] = dict(ll=ll, ql=ql, c80=c80, c95=c95, day=d[mask])
    return out


def nw_t(x, day, lag):
    """t-statistic of the mean daily gain: average over shares each day, then allow for overlap (Newey-West)."""
    u, inv = np.unique(day, return_inverse=True); g = np.bincount(inv, x) / np.bincount(inv); g0 = g - g.mean(); n = len(g)
    v = g0 @ g0 / n + 2 * sum((1 - j / (lag + 1)) * (g0[j:] @ g0[:-j]) / n for j in range(1, lag + 1))
    return g.mean() / np.sqrt(v / n)


if __name__ == "__main__":
    rows = panel(Path(sys.argv[1])); res = {}
    for k in H:
        o = run(rows, k); base = "EWMA 0.94 (brief)"
        for period in ("choose", "test"):
            print(f"\n{k} {period}: {len(o[period, base]['ll'])} share-days, {o[period, base]['day'].min()} to {o[period, base]['day'].max()}")
            print(f"{'model':32}{'log score gain':>15}{'t':>7}{'QLIKE gain':>12}{'t':>7}{'in 80%':>8}{'in 95%':>8}")
            for (p, n), x in o.items():
                if p != period: continue
                b = o[p, base]; g, q = x["ll"] - b["ll"], b["ql"] - x["ql"]; lag = max(5, 2 * H[k])
                tt = (0, 0) if n == base else (nw_t(g, x["day"], lag), nw_t(q, x["day"], lag))
                print(f"{n:32}{g.mean():15.4f}{tt[0]:7.1f}{q.mean():12.4f}{tt[1]:7.1f}{x['c80']:8.1%}{x['c95']:8.1%}")
                res[f"{k}|{period}|{n}"] = dict(log_gain=g.mean(), t=tt[0], qlike_gain=q.mean(), qt=tt[1], in80=x["c80"], in95=x["c95"], n=len(g))
    Path(__file__).with_name(sys.argv[2] if len(sys.argv) > 2 else "volatility_results.json").write_text(json.dumps(res, indent=1, default=float))
