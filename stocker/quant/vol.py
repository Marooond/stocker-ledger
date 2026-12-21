"""Volatility: daily estimate, horizon scaling and earnings widening."""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from .common import NotAvailable, clip, finite_array, is_num


def ewma_daily(returns: Sequence[float], decay: float = 0.94, min_days: int = 20) -> float:
    """Oldest first. sqrt of the weighted mean square; weights add to 1, so no start value is needed."""
    if not 0 < decay < 1:
        raise ValueError("decay must be between 0 and 1")
    r = finite_array(returns, "Return history")
    if len(r) < min_days:
        raise NotAvailable(f"Volatility needs at least {min_days} daily returns; only {len(r)} available")
    w = decay ** np.arange(len(r) - 1, -1, -1)
    s = math.sqrt(float(w @ r**2 / w.sum()))
    if s < 1e-8:
        raise NotAvailable("The price has not moved, so volatility cannot be measured")
    return s


def sigma_h(sigma_d: float, h: float, attention: float | None, widening: float = 0.15, cap: float = 3) -> float:
    if not is_num(sigma_d) or sigma_d <= 0:
        raise NotAvailable("Volatility is missing or zero")
    if not is_num(h) or h <= 0:
        raise ValueError("h must be positive")
    if attention is not None and not is_num(attention):
        raise NotAvailable("Attention is not a valid number")
    return sigma_d * math.sqrt(h) * (1 + widening * clip(attention or 0, 0, cap))


def earnings_sigma(sig_h: float, sigma_d: float, past_moves: Sequence[float]) -> float:
    """Swap one ordinary day's variance for the mean square of past earnings-day log moves. Never narrows."""
    j2 = float(np.mean(finite_array(past_moves, "Past earnings moves") ** 2))
    return math.sqrt(sig_h**2 + max(0.0, j2 - sigma_d**2))
