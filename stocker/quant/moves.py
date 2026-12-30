"""Find past moves too large for the market to explain, using only data from before each move."""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from itertools import groupby

import numpy as np

from .common import NotAvailable
from .factors import TINY, beta

BLOCK = {
    "day": lambda d: d,
    "week": lambda d: tuple(date.fromisoformat(d).isocalendar())[:2],
    "month": lambda d: d[:7],
}


def _before(a: np.ndarray, b: np.ndarray, ok: np.ndarray, lookback: int, min_days: int):
    """A function giving beta and the spread of the share's own part over the days before one day, or (None, None).
    Running totals give the same answer as working out each window afresh, about fifty times faster."""
    x, y = np.where(ok, a, 0.0), np.where(ok, b, 0.0)
    totals = np.concatenate([np.zeros((6, 1)), np.cumsum([ok.astype(float), x, y, x * x, y * y, x * y], axis=1)], axis=1)

    def spread(start: int) -> tuple[float | None, float | None]:
        first = max(0, start - lookback)
        n, sa, sb, saa, sbb, sab = (totals[:, start] - totals[:, first]).tolist()
        if n < min_days or n < 2:
            return None, None
        va, vb, cov = saa - sa * sa / n, sbb - sb * sb / n, sab - sa * sb / n
        if va > 1e-9 * n and vb > 1e-9 * n and (left := va - cov * cov / vb) > 1e-9 * n:
            return cov / vb, math.sqrt(left / (n - 1))
        past = slice(first, start)  # hardly any movement, where running totals lose their precision
        pa, pb = a[past][ok[past]], b[past][ok[past]]
        try:
            slope = beta(pa, pb, min_days)
        except NotAvailable:
            return None, None
        sd = float(np.std(pa - slope * pb, ddof=1))
        return (slope, sd) if sd >= TINY else (None, None)

    return spread


def unusual_moves(dates: Sequence[str], r_i: Sequence[float | None], r_m: Sequence[float | None], window: str = "day", *,
                  lookback: int = 250, min_days: int = 60, threshold: float = 2.0) -> list[dict]:
    """r_i, r_m: daily log returns, oldest first. Weeks and months are calendar blocks.

    Fixed blocks are used because picking the biggest of overlapping windows would let a later
    move decide which earlier one is shown. Beta and spread use days before the block only.
    A block with a missing day is skipped. partial marks the last block, which may still be running.
    """
    if window not in BLOCK:
        raise ValueError(f"window must be one of {sorted(BLOCK)}")
    if not len(dates) == len(r_i) == len(r_m):
        raise ValueError("dates and returns must have the same length")
    if any(b <= a for a, b in zip(dates, dates[1:])):
        raise ValueError("dates must be in increasing order without repeats")
    a, b = (np.array([math.nan if x is None else x for x in r], dtype=float) for r in (r_i, r_m))
    ok = np.isfinite(a) & np.isfinite(b)
    out, spread = [], _before(a, b, ok, lookback, min_days)
    for _, group in groupby(range(len(dates)), key=lambda i: BLOCK[window](dates[i])):
        idx = list(group)
        start, stop = idx[0], idx[-1] + 1
        if not ok[start:stop].all():
            continue
        slope, sd = spread(start)
        if sd is None:
            continue
        total, market = float(a[start:stop].sum()), slope * float(b[start:stop].sum())
        z = (total - market) / (sd * math.sqrt(stop - start))
        if abs(z) >= threshold:
            ret, mkt = 100 * math.expm1(total), 100 * math.expm1(market)
            out.append({"start": dates[start], "end": dates[stop - 1], "return_pct": ret, "market_part_pct": mkt,
                        "own_part_pct": ret - mkt, "z": z, "partial": window != "day" and stop == len(dates)})
    return out
