"""Price-based factors. Histories are {date 'YYYY-MM-DD': adjusted close}.

Prices, not returns, are taken so that series with different holidays are lined up
on shared dates first; each return then covers the same days in every series.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np

from .common import (FactorScore, NotAvailable, check_fresh, clean_prices, clip, finite_array, fmt,
                     is_num, maths_entry, param)

Prices = Mapping[str, float | None]
TINY = 1e-8


def beta(r_i: Sequence[float], r_m: Sequence[float], min_days: int = 60) -> float:
    a, b = finite_array(r_i, "Share returns"), finite_array(r_m, "Market returns")
    if len(a) != len(b):
        raise ValueError("share and market returns must have the same length")
    if len(a) < min_days:
        raise NotAvailable(f"Market sensitivity needs at least {min_days} shared days; only {len(a)} available")
    v = float(np.var(b))
    if math.sqrt(v) < TINY:
        raise NotAvailable("The market series has not moved, so market sensitivity cannot be measured")
    return float(np.mean((a - a.mean()) * (b - b.mean())) / v)


def aligned_returns(share: Prices, other: Prices, cfg: dict, what: str = "Market") -> tuple[list[str], np.ndarray, np.ndarray]:
    """Daily log returns of both series over their shared dates."""
    a, b = clean_prices(share, "Share"), clean_prices(other, what)
    check_fresh(a, b, param(cfg, "max_lag_days"), what)
    days = sorted(a.keys() & b.keys())
    if len(days) < 2:
        raise NotAvailable(f"Share and {what} have too few shared dates")
    la, lb = (np.log([p[d] for d in days]) for p in (a, b))
    return days[1:], np.diff(la), np.diff(lb)


def car_since(price_before: float, price_now: float, market_before: float, market_now: float, beta_: float) -> float:
    """Log return since the news, beyond beta x the market. 'before' is the last price before the news."""
    if not all(is_num(p) and p > 0 for p in (price_before, price_now, market_before, market_now)):
        raise NotAvailable("A price needed to measure the move since the news is missing or invalid")
    if not is_num(beta_):
        raise NotAvailable("Market sensitivity is not available")
    return math.log(price_now / price_before) - beta_ * math.log(market_now / market_before)


def reversal_z(share: Prices, peers: Mapping[str, Prices], market: Prices, cfg: dict) -> FactorScore:
    """Last 5 days against the average peer, sign reversed. peers must not include the share itself."""
    n, lookback, least = (int(param(cfg, k)) for k in ("recent_days", "history_window", "min_beta_days"))
    dropped = {}
    try:
        own = clean_prices(share, "Share")
        if len(own) < n + least + 1:
            raise NotAvailable(f"Needs at least {n + least + 1} days of prices; only {len(own)} available")
        usable = {}
        for name, p in peers.items():
            try:
                q = clean_prices(p, name)
                check_fresh(own, q, param(cfg, "max_lag_days"), name)
                if len(own.keys() & q.keys()) < n + least + 1:
                    raise NotAvailable(f"{name} has too little shared history")
                usable[name] = q
            except NotAvailable as e:
                dropped[name] = str(e)
        note = None
        if not usable:
            note = ("Compared with the market, because no other share in this sector " +
                    ("has usable prices" if peers else "is followed"))
            q = clean_prices(market, "Market")
            check_fresh(own, q, param(cfg, "max_lag_days"), "Market")
            usable = {"market": q}
        days = sorted(own.keys() & set.intersection(*(set(p) for p in usable.values())))[-(n + lookback + 1):]
        if len(days) < n + least + 1:
            raise NotAvailable("Too few dates shared with the comparison group")
        group = np.mean([np.diff(np.log([p[d] for d in days])) for p in usable.values()], axis=0)
        rel = np.diff(np.log([own[d] for d in days])) - group
        move, sd = float(rel[-n:].sum()), float(np.std(rel[:-n], ddof=1))
        if sd < TINY:
            raise NotAvailable("The share has not moved apart from the comparison group, so there is no scale")
    except NotAvailable as e:
        return FactorScore(None, str(e), details={"dropped_peers": dropped})
    cap = param(cfg, "z_cap")
    z = clip(-move / (sd * math.sqrt(n)), -cap, cap)
    return FactorScore(z, note, details={"relative_move": move, "daily_sd": sd, "compared_with": sorted(usable),
                                         "dropped_peers": dropped},
                       maths=[maths_entry("Recent price move: z", f"z = clip(-(share - group over {n} days) / (daily spread x sqrt({n})), -3, 3)",
                                          f"clip(-{fmt(move)} / ({fmt(sd)} x sqrt({n})), -{cap:g}, {cap:g})", z)])


def trend_z(share: Prices, market: Prices, cfg: dict) -> FactorScore:
    """Return from 12 months ago to 1 month ago, against the market, scaled by the spread over that window."""
    start, end, cap = int(param(cfg, "trend_start")), int(param(cfg, "trend_end")), param(cfg, "z_cap")
    try:
        _, a, b = aligned_returns(share, market, cfg)
        if len(a) < start:
            raise NotAvailable(f"Needs {start + 1} days of shared prices; only {len(a) + 1} available")
        rel = (a - b)[-start:-end]
        sd, total = float(np.std(rel, ddof=1)), float(rel.sum())
        if sd < TINY:
            raise NotAvailable("The share has not moved apart from the market, so there is no scale")
    except NotAvailable as e:
        return FactorScore(None, str(e))
    z = clip(total / (sd * math.sqrt(len(rel))), -cap, cap)
    return FactorScore(z, details={"relative_return": total, "daily_sd": sd, "days": len(rel)},
                       maths=[maths_entry("Trend: z", f"z = clip(return against market / (daily spread x sqrt({len(rel)})), -3, 3)",
                                          f"clip({fmt(total)} / ({fmt(sd)} x sqrt({len(rel)})), -{cap:g}, {cap:g})", z)])


def economy_z(share: Prices, market: Prices, drivers: Mapping[str, Prices], cfg: dict,
              difference: Sequence[str] = ("rates",)) -> FactorScore:
    """Ridge regression of (share - market) daily returns on driver moves, applied to the last 5 days.

    Drivers named in `difference` (yields, quoted in percent) use point changes; others use log returns.
    The last 5 days are kept out of the fit. Per-driver parts add up to z.
    """
    n, lookback, least = (int(param(cfg, k)) for k in ("recent_days", "history_window", "economy_min_days"))
    lag, cap, dropped, used = param(cfg, "max_lag_days"), param(cfg, "z_cap"), {}, {}
    try:
        own, mkt = clean_prices(share, "Share"), clean_prices(market, "Market")
        check_fresh(own, mkt, lag, "Market")
        base = sorted(own.keys() & mkt.keys())[-(n + lookback + 1):]
        if len(base) < n + least + 1:
            raise NotAvailable(f"Needs {n + least + 1} days of shared prices; only {len(base)} available")
        for name, p in drivers.items():
            try:
                q = clean_prices(p, name)
                check_fresh(own, q, lag, name)
                # A driver covering little of the window would shorten the sample for every other driver.
                if sum(d in q for d in base) < max(n + least + 1, 0.8 * len(base)):
                    raise NotAvailable("history too short")
                used[name] = q
            except NotAvailable as e:
                dropped[name] = str(e)
        if not used:
            raise NotAvailable("No economic driver has enough up-to-date history")
        days = [d for d in base if all(d in q for q in used.values())]
        if len(days) < n + least + 1:
            raise NotAvailable("Too few dates shared by the share, market and economic drivers")

        def moves(name: str) -> np.ndarray:
            v = np.array([used[name][d] for d in days])
            return np.diff(v if name in difference else np.log(v))

        cols = {k: moves(k) for k in used}
        for k in [k for k, x in cols.items() if np.std(x[:-n]) < TINY]:
            dropped[k] = "has not moved"
            del cols[k]
        if not cols:
            raise NotAvailable("No economic driver has moved")
        names = list(cols)
        X = np.column_stack([cols[k] for k in names])
        y = np.diff(np.log([own[d] for d in days])) - np.diff(np.log([mkt[d] for d in days]))
        fit, yfit = X[:-n], y[:-n]
        mean, sd = fit.mean(0), fit.std(0)
        Z, yc = (fit - mean) / sd, yfit - yfit.mean()
        ridge = param(cfg, "economy_ridge") * len(Z)
        coef = np.linalg.solve(Z.T @ Z + ridge * np.eye(len(names)), Z.T @ yc) / sd
        fitted = (fit - mean) @ coef
        scale = float(np.std(np.convolve(fitted, np.ones(n), "valid"), ddof=1))
        if scale < TINY:
            raise NotAvailable("The share shows no measurable link to the economic drivers")
    except NotAvailable as e:
        return FactorScore(None, str(e), details={"dropped": dropped})

    recent = X[-n:].sum(0)
    raw_parts = coef * recent / scale
    raw = float(raw_parts.sum())
    z = clip(raw, -cap, cap)
    shrink = z / raw if raw else 1.0
    parts = [{"driver": k, "sensitivity": float(c), "move": float(m), "move_unit": "points" if k in difference else "log return",
              "z_part": float(q * shrink)} for k, c, m, q in zip(names, coef, recent, raw_parts)]
    r2 = 1 - float(np.sum((yc - fitted) ** 2) / np.sum(yc**2)) if yc.any() else 0.0
    weak = len(names) / (len(yc) - 1)  # average R-squared from pure noise
    notes = [f"Left out: {', '.join(sorted(dropped))}"] if dropped else []
    if r2 < 2 * weak:
        notes.append("The measured link to these drivers is weak and may be chance")
    return FactorScore(z, "; ".join(notes) or None, parts=parts,
                       details={"r_squared": r2, "scale": scale, "days": len(yc), "dropped": dropped, "z_before_cap": raw},
                       maths=[maths_entry("Economy: z", f"z = clip(sum(sensitivity x {n}-day move) / normal {n}-day size, -3, 3)",
                                          f"clip(({' + '.join(f'{fmt(c)} x {fmt(m)}' for c, m in zip(coef, recent))}) / {fmt(scale)}, -{cap:g}, {cap:g})", z)])


def attention_z(counts: Sequence[float | None], today: float, cfg: dict) -> float | None:
    """z of today's story count against earlier days (not including today).

    None in counts means the app was closed or sources were down that day: unknown, not zero.
    Returns None with too little history, or when every past day was identical and today differs.
    """
    if not is_num(today) or today < 0:
        return None
    past = [c for c in list(counts)[-int(param(cfg, "attention_days")):] if c is not None]
    if any(not is_num(c) or c < 0 for c in past) or len(past) < param(cfg, "attention_min_days"):
        return None
    mean, sd = float(np.mean(past)), float(np.std(past, ddof=1))
    if sd < TINY:
        return 0.0 if abs(today - mean) < TINY else None
    return (today - mean) / sd
