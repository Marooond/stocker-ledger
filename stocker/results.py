"""Fills in what happened to each official forecast, once, and builds the track record from the saved log alone."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta

from stocker import calendars, db
from stocker.quant import record

HORIZONS = {"1d": 1, "1w": 5, "1m": 21}
SETTLE = timedelta(hours=1)
GIVE_UP = 10  # trading days to wait for a missing closing price
COLUMNS = ("id", "ticker", "horizon", "made_at", "day", "target_date", "model_version", "grade", "label", "base_price", "unit", "p_up", "S", "ic", "base_rate",
           "cost", "low50", "high50", "low80", "high80", "low95", "high95", "status", "reason", "final_price", "ret", "index_ret", "in50", "in80", "in95",
           "scored_at")


def _closes(conn, symbol: str) -> dict[str, float]:
    return {r["date"]: r["close"] for r in conn.execute("SELECT date, close FROM prices_daily WHERE symbol=? ORDER BY date", (symbol,))}


def base_day(row, market: str) -> str:
    """The trading day whose close the forecast started from."""
    return db.from_iso(row["base_price_time"]).astimezone(calendars.ZONES[market]).date().isoformat()


def settle_due(conn, shares: dict, bench: dict, now: datetime, followed: set[str] | None = None) -> int:
    """Record the result of every official forecast whose timeframe has ended. A result is written once and never changed."""
    rows = conn.execute("SELECT f.* FROM forecasts f LEFT JOIN results r ON r.forecast_id = f.id WHERE f.official=1 AND r.forecast_id IS NULL "
                        "AND f.target_date <= ? ORDER BY f.id", (now.date().isoformat(),)).fetchall()
    cache, done = {}, 0

    def closes(symbol: str) -> dict[str, float]:
        if symbol not in cache:
            cache[symbol] = _closes(conn, symbol)
        return cache[symbol]

    with conn:
        for f in rows:
            share = shares.get(f["ticker"])
            if not share:
                continue  # no longer followed: stays unfinished and visible in the log
            market, target = share["market"], f["target_date"]
            if now < calendars.session_close_utc(market, target) + SETTLE:
                continue
            own, start = closes(f["ticker"]), base_day(f, market)
            if target not in own or start not in own:
                if followed is not None and f["ticker"] not in followed:
                    conn.execute("INSERT INTO results(forecast_id,status,reason,scored_at) VALUES(?,'no_price',?,?)",
                                 (f["id"], "The app stopped following this share before the timeframe ended, so there is no closing price", db.to_iso(now)))
                    done += 1
                elif calendars.add_sessions(market, target, GIVE_UP) < now.date():
                    conn.execute("INSERT INTO results(forecast_id,status,reason,scored_at) VALUES(?,'no_price',?,?)",
                                 (f["id"], "The free data has no closing price for this day", db.to_iso(now)))
                    done += 1
                continue
            # Later splits restate every stored close, so the return comes from one series and is applied to the saved price.
            ratio = own[target] / own[start]
            if 0.8 < f["base_price"] / own[start] < 1.25:
                ratio = own[target] / f["base_price"]
            final, p = f["base_price"] * ratio, json.loads(f["payload"])["ranges"]
            idx = closes(bench[market]["id"])
            index_ret = idx[target] / idx[start] - 1 if target in idx and start in idx else None
            inside = [int(p[k][0] <= final <= p[k][1]) for k in ("50", "80", "95")]
            conn.execute("INSERT INTO results VALUES(?,'scored',NULL,?,?,?,?,?,?,?)", (f["id"], final, ratio - 1, index_ret, *inside, db.to_iso(now)))
            done += 1
    return done


def log_rows(conn, shares: dict) -> list[dict]:
    """The whole official log, oldest first, one flat row per forecast. The scores use nothing else."""
    out = []
    for r in conn.execute("SELECT f.*, r.status, r.reason, r.final_price, r.ret, r.index_ret, r.in50, r.in80, r.in95, r.scored_at FROM forecasts f "
                          "LEFT JOIN results r ON r.forecast_id = f.id WHERE f.official=1 ORDER BY f.id"):
        p, market = json.loads(r["payload"]), shares.get(r["ticker"], {}).get("market")
        plan = p.get("suggestion") or {}
        out.append({**{k: r[k] for k in ("id", "ticker", "horizon", "made_at", "target_date", "model_version", "base_price", "reason", "final_price", "ret",
                                         "index_ret", "in50", "in80", "in95", "scored_at")},
                    "day": base_day(r, market) if market else r["base_price_time"][:10], "grade": plan.get("grade"), "label": plan.get("label"), "unit": p.get("unit"),
                    "p_up": p["p_up"], "S": p["S"], "ic": p["ic"], "base_rate": p.get("base_rate"),
                    "cost": p.get("cost", 0.006 if market == "UK" else 0.004), "status": r["status"] or "waiting",
                    **{f"{side}{k}": p["ranges"][k][i] for k in ("50", "80", "95") for i, side in enumerate(("low", "high"))}})
    return out


def to_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    w = csv.DictWriter(out, COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def track_record(rows: list[dict], prior: float, top: float) -> dict[str, dict]:
    return {k: record.score([r for r in rows if r["status"] == "scored" and r["horizon"] == k], h, prior, top)
            | {"waiting": sum(r["status"] == "waiting" and r["horizon"] == k for r in rows),
               "no_price": sum(r["status"] == "no_price" and r["horizon"] == k for r in rows)} for k, h in HORIZONS.items()}
