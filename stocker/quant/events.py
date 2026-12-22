"""SPEC section 7, step 1: stories into scores."""
from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from .common import FactorScore, check_horizon, clip, fmt, is_num, maths_entry, param

GEO_TYPES = ("conflict", "sanctions or tariffs", "energy supply")
STATUSES = ("ok", "sources_down", "not_labelled")


@dataclass(frozen=True)
class Event:
    cluster_id: str
    s: float    # direction, -1 to +1
    r: float    # relevance
    c: float    # credibility
    n: float    # novelty
    m: float    # materiality
    age: float  # trading days, fractions allowed


@dataclass(frozen=True)
class NewsScore:
    N: float
    weights: dict[str, float]
    rejected: list[dict]


def event_age(event_time: datetime, now: datetime, closes: Sequence[datetime]) -> float:
    """Age in trading days. closes: consecutive session closes covering both times.

    The time from one close to the next counts as exactly one trading day, so a
    weekend or holiday adds nothing extra. Raises ValueError for a future event.
    """
    if event_time.tzinfo is None or now.tzinfo is None or any(c.tzinfo is None for c in closes):
        raise ValueError("times must carry a time zone")
    if event_time > now:
        raise ValueError("event is dated after the forecast time")
    if any(b <= a for a, b in zip(closes, closes[1:])):
        raise ValueError("closes must be in increasing order")

    def position(t: datetime) -> float:
        i = bisect_left(closes, t)
        if i == 0 and closes and t == closes[0]:
            return 0.0
        if i == 0 or i == len(closes):
            raise ValueError("closes must start before the event and end after the forecast time")
        return i - 1 + (t - closes[i - 1]) / (closes[i] - closes[i - 1])

    return position(now) - position(event_time)


def _problem(e: Event) -> str | None:
    for name, lo in (("s", -1), ("r", 0), ("c", 0), ("n", 0), ("m", 0)):
        x = getattr(e, name)
        if not is_num(x) or not lo <= x <= 1:
            return f"{name} is missing or outside {lo} to 1"
    if not is_num(e.age):
        return "age is missing"
    if e.age < 0:
        return "dated after the forecast time"
    return None


def clean_events(events: Sequence[Event]) -> tuple[list[Event], list[dict]]:
    """Reject invalid, future-dated and repeated events; never repair them."""
    good, bad, seen = [], [], set()
    for e in events:
        why = _problem(e) or ("repeated copy of the same event" if e.cluster_id in seen else None)
        if why:
            bad.append({"cluster_id": e.cluster_id, "reason": why})
        else:
            seen.add(e.cluster_id)
            good.append(e)
    return good, bad


def recent_events(events: Sequence[Event], horizon: str, cfg: dict) -> list[Event]:
    """The valid events news_factor will use. The oldest one sets the start date for CAR."""
    check_horizon(horizon)
    return [e for e in clean_events(events)[0] if e.age <= cfg["max_event_age"][horizon]]


def score_events(events: Sequence[Event], horizon: str, cfg: dict) -> NewsScore:
    check_horizon(horizon)
    good, bad = clean_events(events)
    H = cfg["half_lives"][horizon]
    w = {e.cluster_id: e.r * e.c * e.n * e.m * 2 ** (-e.age / H) for e in good}
    N = math.fsum(w[e.cluster_id] * e.s for e in good) / (1 + math.fsum(w.values()))
    return NewsScore(N, w, bad)


def expected_effect(events: Sequence[Event], cfg: dict) -> float:
    k = param(cfg, "effect_per_event")
    return math.fsum(k * e.s * e.r * e.c * e.n * e.m for e in clean_events(events)[0])


def priced_in(car: float, E: float, tol: float = 1e-9) -> float | None:
    """Share already in the price, 0 to 1. None when E is zero: the ratio has no meaning."""
    if not is_num(car) or not is_num(E):
        raise ValueError("car and E must be finite numbers")
    return None if abs(E) <= tol else clip(car / E, 0, 1)


def z_news(N: float, phi: float, cap: float = 3) -> float:
    if not is_num(N) or not is_num(phi) or not 0 <= phi <= 1:
        raise ValueError("N must be finite and phi must be from 0 to 1")
    return clip(3 * N * (1 - phi), -cap, cap)


def news_factor(events: Sequence[Event], car: float | None, horizon: str, cfg: dict, *,
                status: str, label: str = "Company news", sigma_d: float | None = None) -> FactorScore:
    """Score one news factor.

    status is required, and says what an empty list means:
      "ok"            sources and labeller worked, so no events is a real finding (z = 0)
      "sources_down"  news could not be fetched, so no events is unknown (z = None)
      "not_labelled"  stories exist but were not labelled, so unknown (z = None)
    """
    check_horizon(horizon)
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    good, bad = clean_events(events)
    used = recent_events(events, horizon, cfg)
    details = {"rejected": bad, "too_old": [e.cluster_id for e in good if e not in used], "status": status}
    partial = {"ok": None, "sources_down": "Some news sources were not working, so stories may be missing",
               "not_labelled": "Some stories were not labelled, so they are not counted"}[status]
    if not used:
        if status == "sources_down":
            return FactorScore(None, "News not available: the sources were not working", details=details)
        if status == "not_labelled":
            return FactorScore(None, "News not available: stories have not been labelled", details=details)
        if bad:
            return FactorScore(None, "News not available: every story failed its checks", details=details)
        return FactorScore(0.0, "No relevant news found while the sources were working", details=details)

    ids = [e.cluster_id for e in used]
    E, score = expected_effect(used, cfg), score_events(used, horizon, cfg)
    details |= {"N": score.N, "E": E, "car": car, "weights": score.weights}
    if abs(E) <= param(cfg, "e_zero_tolerance"):
        return FactorScore(None, "Not scored: the expected effects of the stories add up to zero", story_ids=ids, details=details)
    if car is None or not is_num(car):
        return FactorScore(None, "Not scored: the share's move since the news is not available", story_ids=ids, details=details)
    phi = priced_in(car, E, param(cfg, "e_zero_tolerance"))
    z = z_news(score.N, phi, param(cfg, "z_cap"))
    details["phi"] = phi

    notes = [partial] if partial else []
    if sigma_d is not None and is_num(sigma_d) and abs(E) < sigma_d:
        notes.append("The expected effect is smaller than one normal day's move, so the share already priced in is mostly noise")
        details["phi_unreliable"] = True
    if score.N * E < 0:
        notes.append("Newer and older stories disagree, so the share already priced in may describe the older news")
        details["sign_conflict"] = True

    H, k = cfg["half_lives"][horizon], param(cfg, "effect_per_event")
    w_txt = [fmt(score.weights[i]) for i in ids]
    maths = [maths_entry(f"{label}: weight of story {j}", "w = r x c x n x m x 2^(-age / H)",
                         f"{fmt(e.r)} x {fmt(e.c)} x {fmt(e.n)} x {fmt(e.m)} x 2^(-{fmt(e.age)} / {fmt(H)})",
                         score.weights[e.cluster_id]) for j, e in enumerate(used, 1)]
    maths += [
        maths_entry(f"{label}: news score", "N = sum(w x s) / (1 + sum(w))",
                    f"({' + '.join(f'{w} x {fmt(e.s)}' for w, e in zip(w_txt, used))}) / (1 + {' + '.join(w_txt)})", score.N),
        maths_entry(f"{label}: expected effect", f"E = sum({k:g} x s x r x c x n x m)",
                    " + ".join(f"{k:g} x {fmt(e.s)} x {fmt(e.r)} x {fmt(e.c)} x {fmt(e.n)} x {fmt(e.m)}" for e in used), E, 5),
        maths_entry(f"{label}: share already priced in", "phi = clip(CAR / E, 0, 1)", f"clip({fmt(car)} / {fmt(E)}, 0, 1)", phi, 3),
        maths_entry(f"{label}: z", "z = clip(3 x N x (1 - phi), -3, 3)", f"clip(3 x {fmt(score.N)} x (1 - {fmt(phi)}), -3, 3)", z),
    ]
    return FactorScore(z, "; ".join(notes) or None, story_ids=ids, details=details, maths=maths)


def assign_factor(event_type: str, event_tickers: Sequence[str], event_category: str | None,
                  ticker: str, category: str) -> str | None:
    """The one factor a story may count in for this share, or None.

    Named companies come first, because then the direction describes those companies.
    Geopolitics takes only stories naming no company, where direction means the broad market.
    """
    if ticker in event_tickers:
        return "company_news"
    if event_type in GEO_TYPES and not event_tickers:
        return "geopolitics"
    return "sector_news" if event_category == category else None


def distinct(items: Sequence[tuple[Event, str]], days: float = 2.0) -> list[tuple[Event, str]]:
    """Stories of one kind, pointing the same way, within two trading days count as one event: the strongest is kept.
    Different headlines about one announcement would otherwise count several times."""
    kept: list[tuple[Event, str]] = []
    for e, kind in sorted(items, key=lambda x: (-abs(x[0].s) * x[0].r * x[0].c * x[0].n * x[0].m, x[0].age, x[0].cluster_id)):
        if not any(kind == k and (e.s > 0) == (o.s > 0) and abs(e.age - o.age) <= days for o, k in kept):
            kept.append((e, kind))
    return sorted(kept, key=lambda x: (x[0].age, x[0].cluster_id))


def geo_events(events: Sequence[tuple[Event, str]], category: str, geo: dict) -> list[Event]:
    """Multiply each direction by the category's exposure. Zero-exposure events are irrelevant and dropped."""
    out = []
    for e, kind in events:
        if kind not in geo["event_types"]:
            raise ValueError(f"{kind!r} is not a geopolitical event type")
        x = geo["exposures"][category][kind]["value"]
        # A bad direction must stay bad so clean_events can reject it.
        if x and is_num(e.s) and abs(e.s) <= 1:
            out.append(replace(e, s=e.s * x))
        elif x:
            out.append(e)
    return out
