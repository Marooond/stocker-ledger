"""Can the price-range model do without the VIX? Its owner, Cboe, does not allow the figures to be kept in a database without consent.

Replacement, fixed before looking: the middle value across the followed US shares of their own average daily variance over the last 5 days,
from the day before, exactly as the VIX was used. Compared with the VIX and with a constant (no market input at all).
Everything else is the app's own code. All four models are fitted again each January on outcomes already known. The choice uses 2018 to 2023, and 2024 onwards is the check.

Usage: market_input_study.py DATABASE vix|market|none YEAR     (one line of numbers for each; `report` puts them together)
"""
import json, sqlite3, sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stocker import ranges
from stocker.ranges import H, Fitted, daily_variance, inputs, outcomes, roll

HERE = Path(__file__).parent


def panel(path, kind):
    conn = sqlite3.connect(path); cfg = json.loads((HERE.parent / "config" / "shares.json").read_text())
    def get(s):
        r = conn.execute("SELECT date, open, high, low, close FROM bars WHERE symbol=? ORDER BY date", (s,)).fetchall()
        return np.array([x[0] for x in r], "datetime64[D]"), np.array([x[1:] for x in r], float).T
    got = {s["id"]: get(s["id"]) for s in cfg["shares"]}
    made = {t: (d[1:], *daily_variance(*a)) for t, (d, a) in got.items() if len(d) >= 500}
    if kind == "vix":
        days, close = get("VIX"); close = close[3]
    else:
        us = [s["id"] for s in cfg["shares"] if s["market"] == "US" and s["id"] in made]
        days = np.unique(np.concatenate([made[t][0] for t in us]))
        grid = np.full((len(us), len(days)), np.nan)
        for i, t in enumerate(us):
            grid[i, np.searchsorted(days, made[t][0])] = roll(made[t][2], 5)
        close = 100 * np.sqrt(252 * np.nanmedian(grid[:, 5:], 0)); days = days[5:]
        if kind == "none":
            close = np.full(len(days), 20.0)
    return [{"id": t, "days": d, "r": r, "f": inputs(d, r, rv, days, close), "y": {k: outcomes(d, r, rv, m) for k, m in H.items()}} for t, (d, r, rv) in made.items()]


def one(path, kind, year):
    P = panel(path, kind); a, b = np.datetime64(f"{year}-01-01"), np.datetime64(f"{year + 1}-01-01"); fit = Fitted(P, a); out = {}
    for k, m in H.items():
        rows = []
        for p in P:
            at = np.where((p["days"] >= a) & (p["days"] < b) & np.isfinite(p["f"]).all(1) & np.isfinite(p["y"][k][0]))[0]
            if len(at):
                s = fit.sigmas(p, k, at)["sigma_d"]
                rows += [[str(d), p["id"], float(x), float(y), float(v)] for d, x, y, v in zip(p["days"][at], s, p["y"][k][0][at], p["y"][k][1][at])]
        out[k] = rows
    Path(sys.argv[4]).mkdir(exist_ok=True, parents=True); (Path(sys.argv[4]) / f"{kind}_{year}.json").write_text(json.dumps(out))


def report(folder):
    from scipy.stats import t as T
    from volatility_study import nw_t
    K = np.sqrt(3 / 5); res = {}
    for k, m in H.items():
        data = {n: {(r[0], r[1]): r[2:] for f in sorted(Path(folder).glob(f"{n}_*.json")) for r in json.loads(f.read_text())[k]} for n in ("vix", "market", "none")}
        keys = sorted(set.intersection(*(set(d) for d in data.values())))
        for period, use in (("choose", [q for q in keys if q[0] < "2024"]), ("test", [q for q in keys if q[0] >= "2024"])):
            day, sc = np.array([q[0] for q in use]), {}
            for n, d in data.items():
                s, y, v = np.array([d[q] for q in use]).T; sig = s * np.sqrt(m); z = (y - 0.0002 * m) / sig
                sc[n] = T.logpdf(z / K, 5) - np.log(sig * K); inside = float(np.mean(np.abs(z / K) < T.ppf(.9, 5)))
                g = sc[n] - sc["vix"]
                res[f"{k}|{period}|{n}"] = {"n": len(use), "log_gain_against_vix": float(g.mean()), "t": 0.0 if n == "vix" else float(nw_t(g, day, max(5, 2 * m))), "in80": inside}
                print(k, period, n, res[f"{k}|{period}|{n}"])
    (HERE / "market_input_results.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    report(sys.argv[2]) if sys.argv[1] == "report" else one(sys.argv[1], sys.argv[2], int(sys.argv[3]))
