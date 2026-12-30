"""SPEC section 7, steps 2 to 5: factors into a probability, a range and an explanation."""
from __future__ import annotations

import math
from functools import lru_cache
from collections.abc import Mapping, Sequence

from scipy.stats import t as student_t

from .common import (FACTORS, QUALITY_REASON, FactorScore, NotAvailable, check_config, check_horizon, clip,
                     fmt, is_num, maths_entry, param)
from .vol import earnings_sigma
from .vol import sigma_h as horizon_sigma

RANGES = {"50": (0.25, 0.75), "80": (0.1, 0.9), "95": (0.025, 0.975)}
ADDED, SWAPPED = "lab_factor", "lab_signal"
PERIOD = {"1d": "day", "1w": "week", "1m": "month"}


@lru_cache(maxsize=64)
def _point(q: float, df: float) -> float:
    return float(student_t.ppf(q, df))


def scale_k(df: float) -> float:
    """Makes a Student-t with df degrees of freedom have standard deviation 1. sqrt(3/5) for df = 5."""
    return math.sqrt((df - 2) / df)


def used_ic(cfg: dict) -> float:
    return clip(param(cfg, "ic"), 0, param(cfg, "ic_max"))


def p_up_bounds(sig_h: float, horizon: str, cfg: dict, ic: float | None = None) -> tuple[float, float]:
    """Lowest and highest chance the formula can give at this volatility, with every factor at its cap."""
    check_horizon(horizon)
    if not is_num(sig_h) or sig_h <= 0:
        raise NotAvailable("Volatility is missing or zero")
    df, cap = param(cfg, "t_df"), param(cfg, "z_cap")
    ic = param(cfg, "ic_max") if ic is None else ic
    d = param(cfg, "daily_drift") * cfg["horizon_days"][horizon] / sig_h
    return tuple(float(student_t.cdf((d + sign * ic * cap) / scale_k(df), df)) for sign in (-1, 1))


def forecast(z: Mapping[str, float | None | FactorScore], sigma_d: float, attention: float | None, price: float,
             horizon: str, cfg: dict, *, earnings_in_window: bool | None = None,
             past_earnings_moves: Sequence[float] | None = None, added: tuple[str, float, FactorScore] | None = None,
             swap: tuple[str, float] | None = None) -> dict:
    """Raises NotAvailable when no honest forecast exists (bad price or volatility).

    From the Algorithm Lab: `added` is one more factor (label, weight, score), and the brief's seven share the rest of the weight.
    `swap` is (label, S), a combined signal worked out by an algorithm. Its difference from the usual sum gets its own row, so
    the rows still add up to mu."""
    check_horizon(horizon)
    check_config(cfg)
    if set(z) - set(FACTORS):
        raise ValueError(f"unknown factors: {sorted(set(z) - set(FACTORS))}")
    if not is_num(price) or price <= 0:
        raise NotAvailable("Price is missing or invalid")
    warnings: list[str] = []
    h, df, cap = cfg["horizon_days"][horizon], param(cfg, "t_df"), param(cfg, "z_cap")
    ic = used_ic(cfg)
    if ic != param(cfg, "ic"):
        warnings.append(f"The skill setting was outside its limits and was held at {ic:g}")

    if attention is None or not is_num(attention):
        attention = None
        warnings.append("News attention is not available, so the range has not been widened for it")
    widening, att_cap = param(cfg, "attention_widening"), param(cfg, "attention_cap")
    plain = horizon_sigma(sigma_d, h, attention, widening, att_cap)
    sig = plain
    maths = [maths_entry("Volatility over the timeframe", f"sigma_h = sigma_d x sqrt(h) x (1 + {widening:g} x clip(attention, 0, {att_cap:g}))",
                         f"{fmt(sigma_d)} x sqrt({h}) x (1 + {widening:g} x clip({fmt(attention or 0)}, 0, {att_cap:g}))", plain, 5)]
    if earnings_in_window is None:
        warnings.append("The next earnings date is not available. If results fall inside this timeframe, the range is too narrow")
    elif earnings_in_window:
        moves = list(past_earnings_moves or [])
        need = int(param(cfg, "min_earnings_moves"))
        if len(moves) >= need and all(is_num(m) for m in moves):
            sig = earnings_sigma(plain, sigma_d, moves)
            j2 = math.fsum(m * m for m in moves) / len(moves)
            maths.append(maths_entry("Widened for earnings", "sigma_h = sqrt(sigma_h^2 + max(0, mean squared earnings move - sigma_d^2))",
                                     f"sqrt({fmt(plain)}^2 + max(0, {fmt(j2)} - {fmt(sigma_d)}^2))", sig, 5))
        else:
            warnings.append("Earnings fall inside this timeframe and past earnings moves are not available, so the range is too narrow")

    rows, terms = [], []
    extra = {ADDED: added[0]} if added else {}
    room = 1 - (added[1] if added else 0)
    for key, label in (FACTORS | extra).items():
        item = added[2] if key == ADDED else z.get(key)
        score = item if isinstance(item, FactorScore) else FactorScore(item)
        val, reason = score.z, score.reason
        if val is not None and not is_num(val):
            val, reason = None, "The score was not a valid number"
        if val is None:
            reason = reason or (QUALITY_REASON if key == "quality" else "Not available")
        elif abs(val) > cap:
            warnings.append(f"{label} was outside its limits and was held at {cap:g}")
            val = clip(val, -cap, cap)
        weight = added[1] if key == ADDED else cfg["weights"][key][horizon] * room
        zval = float(val) if val is not None else 0.0
        rows.append({"key": key, "label": label, "weight": weight, "z": None if val is None else zval,
                     "contribution": ic * sig * weight * zval, "available": val is not None, "reason": reason,
                     "story_ids": list(score.story_ids), "parts": list(score.parts)})
        terms.append((weight, zval))
        maths += score.maths

    S = usual = math.fsum(w * v for w, v in terms)
    if swap:
        S = clip(swap[1], -cap, cap)
        rows.append({"key": SWAPPED, "label": swap[0], "weight": 0.0, "z": S - usual, "contribution": ic * sig * (S - usual), "available": True,
                     "reason": f"Your algorithm set the combined signal to {S:+.3f}. The usual sum was {usual:+.3f}", "story_ids": [], "parts": []})
    drift = param(cfg, "daily_drift") * h
    alpha = ic * sig * S
    mu = drift + alpha
    if abs(drift + math.fsum(r["contribution"] for r in rows) - mu) > 1e-12:
        raise ArithmeticError("contributions do not add up to mu")

    missing = [r["label"] for r in rows if not r["available"] and r["weight"] > 0]
    if len(missing) == sum(r["weight"] > 0 for r in rows):
        warnings.append("No factor was available. This shows only the assumed usual market drift")
    elif missing:
        warnings.append(f"Not available, so scored as 0: {', '.join(missing)}")

    k = scale_k(df)
    p_up = float(student_t.cdf(mu / (sig * k), df))
    ranges = {name: [price * math.exp(mu + sig * k * _point(q, df)) for q in qs] for name, qs in RANGES.items()}
    lo, hi = param(cfg, "p_up_guard_low"), param(cfg, "p_up_guard_high")
    if not lo <= p_up <= hi:
        drift_led = abs(drift) > abs(alpha)
        warnings.append(f"The chance of rising, {p_up:.1%}, is outside the expected {lo:.0%} to {hi:.0%}. " +
                        ("It comes mainly from the assumed market drift on a share with very low volatility, not from the signals"
                         if drift_led else "Treat it as a possible fault in the inputs"))

    T = f"T{df:g}"
    maths += [
        maths_entry("Combined signal", "S = sum(weight x z), with missing factors as 0",
                    " + ".join(f"{fmt(w)} x {fmt(v)}" for w, v in terms), usual),
        *([maths_entry("Combined signal from your algorithm", f"{swap[0]}, held between -{cap:g} and {cap:g}", f"{fmt(swap[1])}", S)] if swap else []),
        maths_entry("Expected edge from the signals", "alpha = IC x sigma_h x S", f"{fmt(ic)} x {fmt(sig)} x {fmt(S)}", alpha, 6),
        maths_entry("Expected log return", "mu = daily drift x h + alpha", f"{fmt(param(cfg, 'daily_drift'))} x {h} + {fmt(alpha)}", mu, 6),
        maths_entry("Chance of rising", f"P(up) = {T}(mu / (sigma_h x k)), k = sqrt({df - 2:g} / {df:g})",
                    f"{T}({fmt(mu)} / ({fmt(sig)} x sqrt({df - 2:g} / {df:g})))", p_up),
        maths_entry("Middle estimate", "P0 x exp(mu)", f"{fmt(price)} x exp({fmt(mu)})", price * math.exp(mu), 2),
    ]
    for name, qs in RANGES.items():
        for side, q, val in zip(("lower", "upper"), qs, ranges[name]):
            maths.append(maths_entry(f"{name}% range, {side} edge", f"P0 x exp(mu + sigma_h x k x {T}inv(q))",
                                     f"{fmt(price)} x exp({fmt(mu)} + {fmt(sig)} x sqrt({df - 2:g} / {df:g}) x {T}inv({q:g}))", val, 2))

    return {"horizon": horizon, "h": h, "p_up": p_up, "mid": price * math.exp(mu), "ranges": ranges, "mu": mu, "alpha": alpha,
            "S": S, "sigma_d": float(sigma_d), "sigma_h": sig, "attention": attention, "ic": ic, "price": float(price),
            "drift": drift, "factors": rows, "maths": maths, "warnings": warnings, "model_version": cfg["model_version"]}


def sentence(p_up: float, horizon: str) -> str:
    """One plain sentence. Within half a point of even is called even."""
    check_horizon(horizon)
    if not is_num(p_up) or not 0 <= p_up <= 1:
        raise ValueError("p_up must be from 0 to 1")
    over = f"over the next {PERIOD[horizon]}."
    if abs(p_up - 0.5) < 0.005:
        return f"About as likely to rise as fall {over}"
    size = "Slightly more" if abs(p_up - 0.5) < 0.05 else "More"
    return f"{size} likely to {'rise than fall' if p_up > 0.5 else 'fall than rise'} {over}"
