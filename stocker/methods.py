"""The forecasting methods the user can switch between. Each one changes a single step of the app's own forecast.

The app's own method ("ledger") always makes the suggestions and the official log. The others are shown beside it and scored
beside it, so a better one can earn its place. No bank or trading firm publishes the models it trades with, so nothing here
claims to be one: each entry names the public work it comes from. The two Claude methods are made by the user's own Claude.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from scipy.special import stdtr, stdtrit

from stocker.quant import methods as maths
from stocker.quant import record
from stocker.quant.combine import RANGES, scale_k
from stocker.quant.common import clip

DEFAULT = "ledger"
HORIZONS = {"1d": 1, "1w": 5, "1m": 21}
RANGE, DIRECTION = "range", "direction"
RESEARCH = Path(__file__).resolve().parent.parent / "research"
# key: (what it changes, its name in the research results)
METHODS = {"ledger": (None, "All four averaged"), "har": (RANGE, "Log-HAR"), "trees": (RANGE, "Boosted trees"), "net": (RANGE, "Neural network"),
           "garch": (RANGE, "GJR-GARCH"), "riskmetrics": (RANGE, "RiskMetrics"), "history": (RANGE, "Historical simulation"),
           "trend": (DIRECTION, "Trend (12 months ago to 1 month ago)"), "snapback": (DIRECTION, "Snap-back against the sector (Avellaneda and Lee)"),
           "drift": (DIRECTION, None), "claude": (DIRECTION, None), "claude_news": (DIRECTION, None)}
NEEDED, SURE = {"1d": 60, "1w": 60, "1m": 210}, 3.0  # days of results, and the t value, before anything is said to be better or worse
CLAUDE = ("claude", "claude_news")  # these can have nothing to say, so they are counted on their own forecasts


def shape(key: str, z, mu: float, sig: float, price: float, df: float = 5) -> dict:
    """The ranges around the middle estimate. Historical simulation uses past surprises, everything else a Student-t."""
    if key == "history":
        return maths.replay(z, mu, sig, price)["ranges"]
    k = scale_k(df)
    return {name: [price * math.exp(mu + sig * k * float(stdtrit(df, q))) for q in qs] for name, qs in RANGES.items()}


def variant(f: dict, key: str, got: dict | None, simple: float, surprise, score: float | None, df: float) -> dict | None:
    """The app's forecast `f` with one step swapped. None when this method has nothing to go on."""
    kind = METHODS[key][0]
    widen = f["sigma_h"] / f["sigma_d"]  # time and news attention, the same for every method
    if kind is None:
        return {"p_up": f["p_up"], "mid": f["mid"], "ranges": f["ranges"]}
    if kind == RANGE:
        daily = simple if key == "riskmetrics" else (got or {}).get("har" if key == "history" else key)
        if daily is None or (key == "history" and surprise is None):
            return None
        sig, S = daily * widen, f["S"]
    else:
        if score is None and key != "drift":
            return None
        sig, S = f["sigma_h"], 0.0 if key == "drift" else clip(score, -3, 3)
    mu = f["drift"] + f["ic"] * sig * S
    if key == "history":
        r = maths.replay(surprise, mu, sig, f["price"])
        return {"p_up": r["p_up"], "mid": f["price"] * math.exp(mu), "ranges": r["ranges"]}
    return {"p_up": float(stdtr(df, mu / (sig * scale_k(df)))), "mid": f["price"] * math.exp(mu), "ranges": shape(key, None, mu, sig, f["price"], df)}


def study() -> dict[str, dict]:
    """The research results for each method and timeframe, read from the saved files."""
    ranges_, ways = (json.loads((RESEARCH / n).read_text(encoding="utf-8")) for n in ("methods_results.json", "direction_results_51.json"))
    out = {}
    for key, (kind, name) in METHODS.items():
        out[key] = {}
        for h in ("1d", "1w", "1m"):
            if kind == DIRECTION and name:
                r = ways["results"][h][name]
                out[key][h] = {"ic": r["final"]["ic"], "t": r["final"]["t"], "ic_before": r["choosing"]["ic"], "t_before": r["choosing"]["t"], "passes": r["passes"]}
            elif kind != DIRECTION:
                a, b = (ranges_[f"{h}|{part}|{name}"] for part in ("choose", "test"))
                out[key][h] = {"in80": b["in80"], "in95": b["in95"], "gain": b["gain_pct"], "t": b["t"], "gain_before": a["gain_pct"], "t_before": a["t"]}
    return out


def save(conn, forecast_id: int, by: dict[str, dict]) -> None:
    conn.executemany("INSERT INTO method_forecasts VALUES(?,?,?,?,?,?,?)",
                     [(forecast_id, k, v["p_up"], *v["ranges"]["80"], *v["ranges"]["95"]) for k, v in by.items() if v])


def live(conn) -> dict[str, dict]:
    """How each method's saved forecasts have done, counting only forecasts where all the earlier methods made one.
    Each Claude method is counted on every forecast it made itself."""
    out: dict[str, dict] = {k: {} for k in METHODS}
    ours = "(" + ",".join(f"'{k}'" for k in METHODS if k not in CLAUDE) + ")"
    for r in conn.execute(
            "SELECT m.method, f.horizon, COUNT(*) n, COUNT(DISTINCT substr(f.made_at,1,10)) days, AVG(r.final_price BETWEEN m.low80 AND m.high80) in80, "
            "AVG((m.p_up - (r.ret > 0)) * (m.p_up - (r.ret > 0))) brier, "
            "AVG((m.high80 - m.low80 + 10*MAX(m.low80 - r.final_price, 0) + 10*MAX(r.final_price - m.high80, 0)) / f.base_price) score "
            "FROM method_forecasts m JOIN forecasts f ON f.id = m.forecast_id JOIN results r ON r.forecast_id = f.id AND r.status='scored' "
            f"WHERE m.method NOT IN {ours} OR f.id IN (SELECT forecast_id FROM method_forecasts WHERE method IN {ours} GROUP BY forecast_id HAVING COUNT(*) = ?) "
            "GROUP BY m.method, f.horizon", (len(METHODS) - len(CLAUDE),)):
        if r["method"] in out:
            out[r["method"]][r["horizon"]] = {k: r[k] for k in ("n", "days", "in80", "brier", "score")}
    return out


def against_app(conn) -> dict[str, dict]:
    """Each Claude method against the app on the same forecasts. A gap below 0 means Claude did better.
    Every figure is an average of daily averages, so a day with many shares does not count many times."""
    out: dict[str, dict] = {k: {} for k in CLAUDE}
    rows: dict[tuple, list] = {}
    for r in conn.execute("SELECT m.method, f.horizon, substr(f.base_price_time,1,10) day, m.p_up, a.p_up app, r.ret FROM method_forecasts m "
                          "JOIN method_forecasts a ON a.forecast_id = m.forecast_id AND a.method = ? JOIN forecasts f ON f.id = m.forecast_id AND f.official = 1 "
                          "JOIN results r ON r.forecast_id = f.id AND r.status = 'scored' WHERE m.method IN (?,?)", (DEFAULT, *CLAUDE)):
        rows.setdefault((r["method"], r["horizon"]), []).append(dict(r))
    for (k, h), got in rows.items():
        brier, app = ([(r[p] - (r["ret"] > 0)) ** 2 for r in got] for p in ("p_up", "app"))
        by_day: dict[str, list[int]] = {}
        for n, r in enumerate(got):
            by_day.setdefault(r["day"], []).append(n)
        mine, theirs = ([math.fsum(x[n] for n in ns) / len(ns) for _, ns in sorted(by_day.items())] for x in (brier, app))
        gaps, days = [a - b for a, b in zip(mine, theirs)], len(by_day)
        gap = math.fsum(gaps) / days
        se = record.newey_west(gaps, HORIZONS[h] - 1) if days >= record.MIN_DAYS else None
        t = gap / se if se else None
        verdict = "early" if days < NEEDED[h] else "no_difference" if t is None or abs(t) < SURE else "better" if t < 0 else "worse"
        out[k][h] = {"n": len(got), "days": days, "needed": NEEDED[h], "brier": math.fsum(mine) / days, "app_brier": math.fsum(theirs) / days, "gap": gap, "t": t, "verdict": verdict}
    return out
