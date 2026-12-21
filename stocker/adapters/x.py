"""X (Twitter): permanently off. It charges per post read, and the app never scrapes it.

To add it later, write fetch_stories the way the other adapters do and review its terms and costs first."""
from __future__ import annotations

from stocker.adapters.base import Ctx, SourceOff, Story

KEY = "x"


def fetch_stories(ctx: Ctx) -> tuple[list[Story], list[str]]:
    raise SourceOff("Off: X charges for each post read and has no free tier")
