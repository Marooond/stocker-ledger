"""Trading days and hours for London ("UK") and New York ("US"), computed for 2024 to 2028."""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

FIRST_YEAR, LAST_YEAR = 2024, 2028
ZONES = {"UK": ZoneInfo("Europe/London"), "US": ZoneInfo("America/New_York")}
HOURS = {"UK": (time(8, 0), time(16, 30), time(12, 30)), "US": (time(9, 30), time(16, 0), time(13, 0))}  # open, close, early close
ONE_OFF_CLOSURES = {"UK": set(), "US": {date(2025, 1, 9)}}  # US: day of mourning for President Carter


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e, g = b // 4, b % 4, (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    """n-th weekday of a month; n = -1 is the last one."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta((weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = (date(year, month + 1, 1) if month < 12 else date(year + 1, 1, 1)) - timedelta(1)
    return last - timedelta((last.weekday() - weekday) % 7)


@lru_cache
def _year(market: str, year: int) -> tuple[frozenset[date], frozenset[date]]:
    """(closed weekdays, early-close days)"""
    if market not in ZONES:
        raise ValueError(f"Unknown market {market!r}")
    if not FIRST_YEAR <= year <= LAST_YEAR:
        raise ValueError(f"The trading calendar covers {FIRST_YEAR} to {LAST_YEAR}, not {year}")
    easter = _easter(year)
    if market == "UK":
        def next_monday(d: date) -> date:
            return d + timedelta((7 - d.weekday()) % 7) if d.weekday() >= 5 else d
        christmas, boxing = date(year, 12, 25), date(year, 12, 26)
        if christmas.weekday() == 4:      # Friday: Boxing Day is Saturday
            boxing = date(year, 12, 28)
        elif christmas.weekday() == 5:
            christmas, boxing = date(year, 12, 27), date(year, 12, 28)
        elif christmas.weekday() == 6:
            christmas = date(year, 12, 27)
        closed = {next_monday(date(year, 1, 1)), easter - timedelta(2), easter + timedelta(1),
                  _nth(year, 5, 0, 1), _nth(year, 5, 0, -1), _nth(year, 8, 0, -1), christmas, boxing}
        early = set()
        for d in (date(year, 12, 24), date(year, 12, 31)):  # moved to Friday when they fall at a weekend
            early.add(d - timedelta(max(0, d.weekday() - 4)))
    else:
        def observed(d: date) -> date:
            return d + timedelta({5: -1, 6: 1}.get(d.weekday(), 0))
        new_year = date(year, 1, 1)
        closed = {_nth(year, 1, 0, 3), _nth(year, 2, 0, 3), easter - timedelta(2), _nth(year, 5, 0, -1),
                  observed(date(year, 6, 19)), observed(date(year, 7, 4)), _nth(year, 9, 0, 1), _nth(year, 11, 3, 4),
                  observed(date(year, 12, 25))}
        if new_year.weekday() != 5:       # a Saturday New Year's Day is not moved to Friday
            closed.add(observed(new_year))
        early = {_nth(year, 11, 3, 4) + timedelta(1)}
        for d in (date(year, 7, 3), date(year, 12, 24)):
            if d.weekday() < 4:
                early.add(d)
    closed |= {d for d in ONE_OFF_CLOSURES[market] if d.year == year}
    return frozenset(closed), frozenset(early - closed)


def _date(d: date | str) -> date:
    if isinstance(d, str):
        return date.fromisoformat(d)
    if isinstance(d, datetime):
        raise TypeError("Pass the exchange-local date, not a datetime")
    return d


def is_session(market: str, day: date | str) -> bool:
    day = _date(day)
    closed, _ = _year(market, day.year)
    return day.weekday() < 5 and day not in closed


def is_early_close(market: str, day: date | str) -> bool:
    day = _date(day)
    return day in _year(market, day.year)[1]


def _at(market: str, day: date, t: time) -> datetime:
    return datetime.combine(day, t, ZONES[market]).astimezone(UTC)


def session_open_utc(market: str, day: date | str) -> datetime:
    day = _date(day)
    if not is_session(market, day):
        raise ValueError(f"{market} market is closed on {day}")
    return _at(market, day, HOURS[market][0])


def session_close_utc(market: str, day: date | str) -> datetime:
    day = _date(day)
    if not is_session(market, day):
        raise ValueError(f"{market} market is closed on {day}")
    return _at(market, day, HOURS[market][2 if is_early_close(market, day) else 1])


def is_open(market: str, dt: datetime) -> bool:
    if dt.tzinfo is None:
        raise ValueError("is_open needs a time with a timezone")
    day = dt.astimezone(ZONES[market]).date()
    return is_session(market, day) and session_open_utc(market, day) <= dt < session_close_utc(market, day)


def previous_session(market: str, day: date | str) -> date:
    """Last trading day strictly before `day`."""
    day = _date(day) - timedelta(1)
    while not is_session(market, day):
        day -= timedelta(1)
    return day


def add_sessions(market: str, day: date | str, n: int) -> date:
    """The n-th trading day after `day` (before it, if n is negative). n = 0 gives `day`, or the next trading day if closed."""
    day = _date(day)
    if n == 0:
        while not is_session(market, day):
            day += timedelta(1)
        return day
    step = timedelta(1 if n > 0 else -1)
    left = abs(n)
    while left:
        day += step
        left -= is_session(market, day)
    return day


def sessions_between(market: str, a: date | str, b: date | str) -> list[date]:
    """Trading days from a to b, both ends included."""
    a, b = _date(a), _date(b)
    return [d for i in range((b - a).days + 1) if is_session(market, d := a + timedelta(i))]


def last_finished_session(market: str, now: datetime, settle: timedelta = timedelta(0)) -> date:
    """Most recent trading day whose close (plus `settle`) has passed."""
    day = now.astimezone(ZONES[market]).date()
    if is_session(market, day) and now >= session_close_utc(market, day) + settle:
        return day
    return previous_session(market, day)


def trading_age(market: str, since: datetime, now: datetime) -> float:
    """Trading days between two moments, fractional: only time while the market is open counts."""
    if now <= since:
        return 0.0
    zone, total = ZONES[market], 0.0
    for d in sessions_between(market, since.astimezone(zone).date(), now.astimezone(zone).date()):
        o, c = session_open_utc(market, d), session_close_utc(market, d)
        total += max(0.0, (min(c, now) - max(o, since)).total_seconds()) / (c - o).total_seconds()
    return total
