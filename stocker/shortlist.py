"""Chooses which story groups the local AI reads. A small model on a home computer cannot read a thousand headlines a day,
so each share, industry and world news gets its most credible and recent ones. The choice never looks at good or bad."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

# Judgements, not measured values.
SIZE = {"share": 10, "sector": 6, "world": 12}
HALF_LIFE_DAYS = 5.0
MAX_WAITING = 0.3  # a news factor is used once at least 70% of its shortlist, by priority, has been read


@dataclass(frozen=True)
class Group:
    id: str
    when: datetime
    credibility: float
    tickers: frozenset[str]
    categories: frozenset[str]
    filing: bool = False


def priority(g: Group, now: datetime) -> float:
    age = max(0.0, (now - g.when).total_seconds() / 86400)
    return g.credibility * 2 ** (-age / HALF_LIFE_DAYS)


def buckets(groups: Iterable[Group], now: datetime) -> dict[str, list[tuple[str, float]]]:
    """{"share:NVDA": [(group id, priority), ...]}, best first. A group naming a company is not general sector or world news.
    Filing notices are left out: the free index says that a form was filed, not what it says."""
    found: dict[str, list[tuple[str, float]]] = {}
    for g in groups:
        if g.filing:
            continue
        p = priority(g, now)
        if g.tickers:
            keys = ["share:" + t for t in g.tickers]
        else:
            keys = ["world" if c == "world" else "sector:" + c for c in g.categories if c != "economy"]  # that factor uses rates and prices, not news
        for k in keys:
            found.setdefault(k, []).append((g.id, p))
    return {k: sorted(v, key=lambda x: (-x[1], x[0]))[:SIZE[k.partition(":")[0]]] for k, v in sorted(found.items())}


def queue(groups: Iterable[Group], now: datetime) -> list[str]:
    """Every shortlisted group once: the best of each list first, then the second best of each, so no share waits for another."""
    lists = buckets(groups, now).values()
    ranked = sorted(((rank, -p, gid) for lst in lists for rank, (gid, p) in enumerate(lst)))
    return list(dict.fromkeys(gid for _, _, gid in ranked))


def unread_share(chosen: list[tuple[str, float]], unread: set[str]) -> float:
    """How much of a shortlist, by priority, is still waiting to be read."""
    total = sum(p for _, p in chosen)
    return sum(p for gid, p in chosen if gid in unread) / total if total else 0.0
