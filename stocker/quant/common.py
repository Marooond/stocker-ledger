"""Shared types and checks. Pure: no database, clock or network."""
from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FACTORS = {
    "company_news": "Company news",
    "sector_news": "Sector news",
    "geopolitics": "Geopolitics",
    "economy": "Economy",
    "reversal": "Recent price move",
    "trend": "Trend",
    "quality": "Company quality and value",
}
HORIZONS = ("1d", "1w", "1m")
QUALITY_REASON = "The company accounts have not arrived yet"
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


class NotAvailable(ValueError):
    """The number cannot be calculated honestly. str(e) is safe to show."""


@dataclass(frozen=True)
class FactorScore:
    """z is None when not available. reason may also carry a note on an available score."""

    z: float | None
    reason: str | None = None
    parts: list[dict] = field(default_factory=list)
    story_ids: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)
    maths: list[dict] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.z is not None


def load_config(path: Path | str | None = None) -> dict:
    cfg = json.loads(Path(path or CONFIG_DIR / "model.json").read_text(encoding="utf-8"))
    check_config(cfg)
    return cfg


def load_geo(path: Path | str | None = None) -> dict:
    geo = json.loads(Path(path or CONFIG_DIR / "geo_exposure.json").read_text(encoding="utf-8"))
    for cat, row in geo["exposures"].items():
        for kind in geo["event_types"]:
            cell = row[kind]
            if not (is_num(cell["value"]) and -1 <= cell["value"] <= 1 and cell["why"].strip()):
                raise ValueError(f"geo_exposure.json: {cat} / {kind} needs a value from -1 to 1 and a reason")
    return geo


def check_config(cfg: dict) -> None:
    if set(cfg["weights"]) != set(FACTORS):
        raise ValueError("model.json: weights must list exactly the seven factors")
    for hz in HORIZONS:
        ws = [row[hz] for row in cfg["weights"].values()]
        if not all(is_num(w) and w >= 0 for w in ws) or abs(math.fsum(ws) - 1) > 1e-9:
            raise ValueError(f"model.json: weights for {hz} must be 0 or more and add up to 1")
        if not (cfg["horizon_days"][hz] > 0 and cfg["half_lives"][hz] > 0):
            raise ValueError(f"model.json: horizon and half-life for {hz} must be positive")
    if param(cfg, "t_df") <= 2:
        raise ValueError("model.json: t_df must be above 2, or the spread is undefined")


def param(cfg: dict, name: str) -> float:
    x = cfg["params"][name]["value"]
    if not is_num(x):
        raise ValueError(f"model.json: {name} must be a finite number")
    return x


def check_horizon(horizon: str) -> None:
    if horizon not in HORIZONS:
        raise ValueError(f"unknown horizon {horizon!r}; use one of {HORIZONS}")


def is_num(x) -> bool:
    return isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool) and math.isfinite(x)


def clip(x: float, lo: float, hi: float) -> float:
    return float(min(max(x, lo), hi))


def finite_array(xs: Iterable[float], what: str) -> np.ndarray:
    a = np.asarray([math.nan if x is None else x for x in xs], dtype=float)
    if not np.all(np.isfinite(a)):
        raise NotAvailable(f"{what} contains missing or invalid values")
    return a


def clean_prices(prices: Mapping[str, float | None], what: str) -> dict[str, float]:
    """None means missing and is skipped. NaN, infinity, zero and negatives are errors."""
    out, values = {}, list(prices.values())
    if values and set(map(type, values)) == {float}:  # the usual case, checked all at once
        a = np.array(values)
        if np.isfinite(a).all() and (a > 0).all():
            days = list(prices)
            return dict(prices) if days == (order := sorted(days)) else {d: prices[d] for d in order}
    for d in sorted(prices):
        p = prices[d]
        if p is None:
            continue
        if not is_num(p) or p <= 0:
            raise NotAvailable(f"{what} has an invalid price on {d}")
        out[d] = float(p)
    if not out:
        raise NotAvailable(f"{what} has no prices")
    return out


def check_fresh(share: dict, other: dict, max_lag: int, what: str) -> None:
    last = max(other)
    if sum(1 for d in share if d > last) > max_lag:
        raise NotAvailable(f"{what} is out of date: last price {last}")


def fmt(x: float) -> str:
    s = f"{x:.7g}"
    return f"({s})" if x < 0 else s


def maths_entry(title: str, formula: str, filled: str, result: float, decimals: int = 4) -> dict:
    """filled is an evaluable expression; result is the unrounded value the app used."""
    return {"title": title, "formula": formula, "filled": filled, "result": float(result),
            "result_text": f"{result:.{decimals}f}"}
