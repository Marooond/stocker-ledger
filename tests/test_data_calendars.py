from datetime import UTC, date, datetime

import pytest

from stocker import calendars as c


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def test_holidays():
    assert not c.is_session("UK", "2026-12-28")       # Boxing Day moved from Saturday
    assert c.is_session("US", "2026-12-28")
    assert not c.is_session("US", "2026-07-03") and c.is_session("UK", "2026-07-03")
    assert not c.is_session("US", "2025-01-09")       # one-off closure
    assert not c.is_session("UK", "2027-03-29") and c.is_session("US", "2027-03-29")  # Easter Monday
    assert not c.is_session("UK", "2028-01-03") and c.is_session("US", "2028-01-03")
    assert not c.is_session("US", "2026-12-26")


@pytest.mark.parametrize("market,day,close", [
    ("UK", "2026-01-15", utc(2026, 1, 15, 16, 30)), ("UK", "2026-07-15", utc(2026, 7, 15, 15, 30)),
    ("US", "2026-01-15", utc(2026, 1, 15, 21, 0)), ("US", "2026-07-15", utc(2026, 7, 15, 20, 0)),
    ("US", "2026-03-10", utc(2026, 3, 10, 20, 0)), ("UK", "2026-03-10", utc(2026, 3, 10, 16, 30)),  # US clocks changed, UK's not yet
    ("UK", "2026-12-24", utc(2026, 12, 24, 12, 30)), ("US", "2026-12-24", utc(2026, 12, 24, 18, 0))])
def test_close_times_and_clock_changes(market, day, close):
    assert c.session_close_utc(market, day) == close


def test_open_close_boundaries():
    assert c.is_open("UK", utc(2026, 7, 15, 7, 0)) and not c.is_open("UK", utc(2026, 7, 15, 6, 59))
    assert not c.is_open("UK", utc(2026, 7, 15, 15, 30))
    assert not c.is_open("US", utc(2026, 12, 25, 16, 0))
    with pytest.raises(ValueError):
        c.is_open("UK", datetime(2026, 7, 15, 9, 0))


def test_session_arithmetic():
    assert c.previous_session("UK", "2026-12-29") == date(2026, 12, 24)
    assert c.add_sessions("UK", "2026-12-24", 1) == date(2026, 12, 29)
    assert c.add_sessions("US", "2026-12-24", 1) == date(2026, 12, 28)
    assert c.add_sessions("US", "2026-12-26", 0) == date(2026, 12, 28)
    assert c.add_sessions("UK", "2026-12-29", -1) == date(2026, 12, 24)
    assert c.sessions_between("UK", "2026-12-24", "2026-12-29") == [date(2026, 12, 24), date(2026, 12, 29)]
    assert c.sessions_between("UK", "2026-12-25", "2026-12-28") == []


def test_outside_range_and_unknown_market():
    with pytest.raises(ValueError):
        c.is_session("UK", "2029-01-02")
    with pytest.raises(ValueError):
        c.is_session("FR", "2026-01-02")


def test_trading_age():
    assert c.trading_age("US", utc(2026, 12, 18, 21, 0), utc(2026, 12, 21, 14, 30)) == 0  # weekend
    assert c.trading_age("US", utc(2026, 12, 18, 21, 0), utc(2026, 12, 22, 21, 0)) == pytest.approx(2)
    assert c.trading_age("UK", utc(2026, 12, 21, 12, 15), utc(2026, 12, 21, 16, 30)) == pytest.approx(0.5)
    assert c.trading_age("UK", utc(2026, 12, 21, 12), utc(2026, 12, 21, 11)) == 0
