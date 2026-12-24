"""Company quality and value: profitability, debt and price, each ranked against sector peers.

Ranks are used instead of raw distances because a group has only six to eight members and one extreme company
(Nvidia's profitability, say) would otherwise set the scale for everyone. Pure: figures in, scores out.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from scipy.stats import norm

from .common import FactorScore, NotAvailable, clip, fmt, is_num, maths_entry, param


@dataclass(frozen=True)
class Figure:
    value: float
    as_of: str  # the last day of the period, or the balance sheet's date
    currency: str


@dataclass(frozen=True)
class Measure:
    """value is None when it cannot be worked out, and reason says why."""

    value: float | None
    reason: str | None = None
    filled: str = ""


# key: (group, title, formula, higher is better)
COMPANY = {
    "profit": ("Profitability", "Operating profit as a share of assets", "operating profit / total assets", True),
    "debt": ("Debt", "Debt left after cash, as a share of assets", "(debt - cash) / total assets", False),
    "price": ("Price", "Operating profit as a share of the full price, debts included",
              "operating profit / (market value + debt - cash + minority interests)", True),
}
# A bank's debts are its raw material, and it has no operating profit in this sense, so banks are measured on their own terms.
BANK = {
    "profit": ("Profitability", "Profit as a share of shareholders' money", "profit for shareholders / ordinary equity", True),
    "debt": ("Safety cushion", "Shareholders' money as a share of assets", "ordinary equity / total assets", True),
    "price": ("Price", "Profit as a share of market value", "profit for shareholders / market value", True),
}
NEEDED = {"company": ("operating_profit", "total_assets", "debt", "cash"), "bank": ("net_profit", "equity", "total_assets")}
WORDS = {"operating_profit": "operating profit", "net_profit": "profit for shareholders", "total_assets": "total assets", "debt": "debt",
         "cash": "cash", "equity": "ordinary equity", "minorities": "minority interests", "shares": "number of shares"}


def spec(bank: bool) -> dict:
    return BANK if bank else COMPANY


def _get(figs: Mapping[str, Figure], keys: tuple[str, ...], today: date, max_age: float) -> list[float]:
    out, currency = [], None
    for k in keys:
        f = figs.get(k)
        if f is None or not is_num(f.value):
            raise NotAvailable(f"The accounts give no figure for {WORDS[k]}")
        if (today - date.fromisoformat(f.as_of)).days > max_age:
            raise NotAvailable(f"The latest figure for {WORDS[k]} is from {f.as_of}, which is too old")
        if currency not in (None, f.currency):
            raise NotAvailable("The figures are in different currencies")
        currency = f.currency
        out.append(float(f.value))
    return out


def measures(figs: Mapping[str, Figure], market_value: float | None, value_reason: str | None, bank: bool, today: date, cfg: dict) -> dict[str, Measure]:
    """market_value must be in the currency of the accounts. value_reason explains a missing one."""
    age = param(cfg, "accounts_max_age_days")

    def ratio(top: float, bottom: float, filled: str, what: str) -> Measure:
        return Measure(top / bottom, None, filled) if bottom > 0 else Measure(None, f"{what} is zero or below, so this would mean nothing")

    def profit() -> Measure:
        a, b = _get(figs, ("net_profit", "equity") if bank else ("operating_profit", "total_assets"), today, age)
        return ratio(a, b, f"{fmt(a)} / {fmt(b)}", "Equity" if bank else "Total assets")

    def debt() -> Measure:
        if bank:
            a, b = _get(figs, ("equity", "total_assets"), today, age)
            return ratio(a, b, f"{fmt(a)} / {fmt(b)}", "Total assets")
        d, c, b = _get(figs, ("debt", "cash", "total_assets"), today, age)
        return ratio(d - c, b, f"({fmt(d)} - {fmt(c)}) / {fmt(b)}", "Total assets")

    def price() -> Measure:
        if market_value is None:
            raise NotAvailable(value_reason or "The market value is not available")
        if bank:
            (a,) = _get(figs, ("net_profit",), today, age)
            return ratio(a, market_value, f"{fmt(a)} / {fmt(market_value)}", "Market value")
        a, d, c = _get(figs, ("operating_profit", "debt", "cash"), today, age)
        m = max(0.0, _get(figs, ("minorities", "debt"), today, 1e9)[0]) if "minorities" in figs else 0.0
        return ratio(a, market_value + d - c + m, f"{fmt(a)} / ({fmt(market_value)} + {fmt(d)} - {fmt(c)} + {fmt(m)})", "The cost of buying the business")

    out = {}
    for key, f in (("profit", profit), ("debt", debt), ("price", price)):
        try:
            out[key] = f()
        except NotAvailable as e:
            out[key] = Measure(None, str(e))
    return out


def rank_score(value: float, others: list[float], higher_is_better: bool) -> tuple[float, float, int]:
    """(score, rank from the worst, group size). A rank becomes the matching point of a normal curve. Ties share a rank."""
    sign = 1 if higher_is_better else -1
    n = len(others) + 1
    below, same = sum(sign * o < sign * value for o in others), sum(o == value for o in others)
    rank = 1 + below + same / 2
    return float(norm.ppf((rank - 0.5) / n)), rank, n


def quality_z(me: str, group: Mapping[str, Mapping[str, Measure]], bank: bool, cfg: dict) -> FactorScore:
    """group: {ticker: its measures}, for one sector, including this share."""
    least, cap = int(param(cfg, "quality_min_peers")), param(cfg, "z_cap")
    table, scores, gaps, maths = {}, [], [], []
    for key, (name, title, formula, high) in spec(bank).items():
        mine = group[me][key]
        others = [g[key].value for t, g in group.items() if t != me and g[key].value is not None]
        reason = mine.reason
        if mine.value is not None and len(others) < least:
            reason = f"Only {len(others)} other companies in the sector have this figure, and {least} are needed"
        row = {"key": key, "name": name, "title": title, "value": mine.value, "z": None, "rank": None, "of": None, "reason": reason, "higher_is_better": high}
        if mine.value is not None:
            maths.append(maths_entry(f"{name}: {title.lower()}", formula, mine.filled, mine.value))
        if reason:
            gaps.append(f"{name}: {reason}")
        else:
            z, rank, n = rank_score(mine.value, others, high)
            row |= {"z": z, "rank": rank, "of": n}
            scores.append(z)
            maths.append(maths_entry(f"{name}: score from its place in the sector", "point on a normal curve at (place from the worst - 0.5) / group size",
                                     f"Ninv(({rank:g} - 0.5) / {n})", z))
        table[key] = row
    details = {"measures": list(table.values()), "bank": bank}
    if len(scores) < 2:
        return FactorScore(None, "; ".join(gaps) or "Not available", details=details, maths=maths)
    raw = math.fsum(scores) / len(scores)
    z = clip(raw, -cap, cap)
    maths.append(maths_entry("Company quality and value: z", "average of the scores", f"({' + '.join(fmt(s) for s in scores)}) / {len(scores)}", z))
    return FactorScore(z, f"Based on two of the three measures. {gaps[0]}" if gaps else None, details=details, maths=maths)
