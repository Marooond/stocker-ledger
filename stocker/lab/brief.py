"""The ready-made brief: everything Claude needs to write a new algorithm, ready to copy. It holds nothing about the user."""
from __future__ import annotations

import json

from stocker.lab import points
from stocker.lab.box import MEMORY, SECONDS
from stocker.lab.plugins import HISTORY, INPUTS, POINTS, TOP_WEIGHT

SHARE = {"market": "US", "sector": "energy", "dates": ["2026-12-23", "2026-12-24"], "close": [101.2, 102.9]}
FACTORS = {"company_news": 0.4, "sector_news": 0.0, "geopolitics": None, "economy": -0.2, "reversal": 0.9, "trend": 1.1, "quality": -0.3}
EXTRA = {
    "factor": {}, "volatility": {"volatility": {"1d": 0.018, "1w": 0.019, "1m": 0.02}},
    "combiner": {"factors": {"1w": FACTORS}, "signal": {"1w": 0.21}},
    "probability": {"signal": {"1w": 0.21}, "volatility": {"1w": 0.019}, "chance": {"1w": 0.52}}, "exit_rule": {},
}
STORY = {"title": "Example headline", "source": "Reuters", "credibility": 0.9, "copies": 3, "tickers": ["SHEL"], "age_hours": 5.5, "event_type": "earnings", "category": "energy",
         "direction": 0.5, "relevance": 1.0, "novelty": 0.8, "materiality": 0.6}
POSITION = {"id": "12", "ticker": "SHEL", "horizon": "1m", "entry_price": 100.0, "entry_date": "2026-12-10", "days_held": 9, "days_left": 12, "lower": 91.0, "upper": 109.5, "price": 102.9}
ANSWER = {"factor": {"SHEL": {"1w": 0.8, "1m": None}}, "volatility": {"SHEL": {"1d": 0.017, "1w": 0.018}}, "combiner": {"SHEL": {"1w": 0.4}},
          "probability": {"SHEL": {"1w": 0.53}}, "news_scorer": {"story-id": -0.6}, "exit_rule": {"12": "The trend has turned down since you bought it"}}
WEAK = {"factor": "Prices only. Past news is not available for testing. Test each idea against the app's own reversal and trend factors, which it must improve on.",
        "volatility": "The app already averages Log-HAR, boosted trees, GJR-GARCH and a small neural network. Its 80% range held 80.1%, 77.3% and 78.0% of the time at 1 day, 1 week and 1 month.",
        "combiner": "In the past test only reversal and trend have values. The other factors are None there.",
        "probability": "The app turns the signal into a chance with a Student-t curve. Its skill is small, so chances far from 50% will score badly.",
        "news_scorer": "This cannot be tested on the past, because no free archive shows news as it was seen at the time. It must prove itself live.",
        "exit_rule": "A share can be missing from `shares`, so look it up with `.get`. The app already sells at the edges of the 80% range, at the end of the timeframe, and when the signal turns negative."}


def write(point: str, tried: int, latest: list[str]) -> str:
    story = point == "news_scorer"
    snap = {"as_of": "2026-12-24T21:30:00Z", "stories": {"story-id": STORY}} if story else {
        "as_of": "2026-12-24", "horizon_days": points.H, "shares": {"SHEL": SHARE | EXTRA[point]}}
    if point == "combiner":
        snap["weights"] = {"1w": dict.fromkeys(FACTORS, 0.1)}
    if point == "exit_rule":
        snap["positions"] = [POSITION]
    manifest = {"name": "my-algorithm", "title": "A short plain name", "version": "1.0.0", "author": "Written with Claude", "point": point, "inputs": [] if story else ["close"],
                "history_days": 252, "timeframes": ["1m"] if point == "exit_rule" else ["1w", "1m"], **({"weight": 0.2} if point == "factor" else {}), "settings": {"days": 20},
                "idea": "Two or three plain sentences saying why this should work."}
    history = "\n".join(f"- {x}" for x in latest) or "- Nothing yet."
    return f"""# Write a new algorithm for The Stocker Ledger

You are writing one algorithm for a private practice app that forecasts US shares over 1 day, 1 week and 1 month. No real money is used. It takes the place of one step: **{POINTS[point]}**.

**My idea:** [write your idea here, or ask for the best-evidenced one that is not in the list of what has been tried]

## What to give back

Four files in one reply, each under its own heading line, exactly like this, so that I can paste the whole reply into the app:

=== manifest.json ===
=== algorithm.py ===
=== test_algorithm.py ===
=== CARD.md ===

## What it does

`algorithm.py` has one function, `run(snapshot, settings)`. It is called once for all shares together.

**It returns:** {points.RETURNS[point]} Use None, or leave an entry out, when there is not enough data. The app then keeps its own figure. Example:

```json
{json.dumps(ANSWER[point])}
```

**It receives** a snapshot like this. Lists run from oldest to newest. Any factor can be None:

```json
{json.dumps(snap, indent=1)}
```

{"The snapshot holds stories only." if story else f'''Prices are in dollars, adjusted for splits but not dividends. `inputs` in the manifest decides what is included. Choose from: {", ".join(INPUTS)}. If you ask for open, high or low, the last row is the last finished day. If you ask for close alone, the last value is the latest price. `market_volatility` is how rough the whole market was over the last 5 days, as a yearly percentage, and is one day behind. A newly listed share appears once the app can forecast it, and may have a shorter history than you asked for.'''}

## manifest.json

```json
{json.dumps(manifest, indent=1)}
```

`name` uses small letters, numbers and hyphens. `history_days` is at most {HISTORY}.{f" `weight` is the share of the total signal this factor gets, at most {TOP_WEIGHT}." if point == "factor" else ""}{" An exit rule cannot use 1d." if point == "exit_rule" else ""} Leave out any timeframe the idea does not suit, because every timeframe listed must pass.

## Rules

- It runs in a sealed box (Monty, a small Python). There is no internet, no files, no numpy or pandas, and no memory between runs. Use plain Python with `math`, `statistics`, `collections`, `itertools`, `functools`, `json`, `re`, `random` or `datetime`. Do not define exception classes.
- One run must finish in {SECONDS:g} seconds and {MEMORY // 2**20} MB, for about 50 shares. Under 0.1 seconds is best, because the past test runs it about 4,500 times.
- Return plain numbers inside the limits. NaN, infinity or a number outside the limits counts as a failure.
- Never look ahead: every value must use only what is in the snapshot.
- `test_algorithm.py` starts with `from algorithm import run` and has at least three `test_` functions using plain `assert`, with small made-up data.
- `CARD.md` gives the formula, the evidence with links and how strong it is, and the weaknesses. Cite only sources you have opened. If you find no good evidence, say so.
- Keep settings few and choose them from published work or plain reasoning. Do not tune them to past prices, and say so if you remember how these shares did.

## What it must beat

{WEAK[point]} It is tested on 2018 to 2023, then once on 2024 onwards, after costs, and then for at least 60 trading days live. Each version tried raises the bar for the next, so aim for one good version.

**Tried so far at this step ({tried}):**
{history}
"""


def for_point(conn, lab, point: str) -> str:
    rows = [r for r in lab.page(conn)["algorithms"] if r["point"] == point and r["status"] != "draft"]
    return write(point, len(rows), [f"{r['title']} {r['version']}: {r['idea']} Conditions met: {r['met']} of {r['conditions']}." for r in rows[:8]])
