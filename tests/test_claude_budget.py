import threading
from datetime import UTC, datetime, timedelta

import pytest

from stocker import db
from stocker.claude import budget
from stocker.claude.runner import Reply

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
TABLE = """CREATE TABLE IF NOT EXISTS claude_calls(id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, model TEXT NOT NULL, items INTEGER NOT NULL,
  seconds REAL, input_tokens INTEGER, output_tokens INTEGER, status TEXT NOT NULL, error TEXT)"""
REPLY = Reply("{}", "m", 4.0, 100, 20, None)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    c.execute(TABLE)
    c.commit()
    yield c
    c.close()


def begin(conn, at=NOW, kind="read", items=3, cap=5, share=1.0):
    return budget.begin(conn, at, kind, "m", items, cap, share)


def test_calls_stop_at_the_cap_until_the_oldest_is_five_hours_old(conn):
    first = [begin(conn, NOW + timedelta(minutes=n)) for n in range(5)]
    assert None not in first and begin(conn, NOW + timedelta(minutes=9)) is None  # never finished, and they still count
    assert budget.usage(conn, NOW + timedelta(minutes=9), 5)["frees_at"] == "2026-12-30T17:00:00Z"
    assert begin(conn, NOW + timedelta(hours=5, seconds=-1)) is None and begin(conn, NOW + timedelta(hours=5)) is not None


def test_reading_leaves_room_for_views(conn):
    assert [begin(conn, share=0.6) is not None for _ in range(4)] == [True, True, True, False]
    assert [begin(conn, kind="view") is not None for _ in range(3)] == [True, True, False]


def test_two_workers_cannot_both_take_the_last_calls(conn, tmp_path):
    got, start = [], threading.Barrier(4)

    def work():
        c = db.connect(tmp_path / "t.db")
        start.wait()
        got.extend(begin(c, cap=20) for _ in range(10))
        c.close()
    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    taken = [g for g in got if g is not None]
    assert len(got) == 40 and len(taken) == len(set(taken)) == 20


def test_usage_adds_up_today_and_ignores_calls_that_failed(conn):
    budget.finish(conn, begin(conn, NOW - timedelta(days=1)), REPLY, "ok")
    budget.finish(conn, begin(conn), REPLY, "ok")
    budget.finish(conn, begin(conn, kind="view", items=8), REPLY, "ok")
    budget.finish(conn, begin(conn), None, "failed", "Claude did not answer")
    got = budget.usage(conn, NOW, 5)
    assert got["today"] == {"calls": 3, "stories": 3, "shares": 8, "input_tokens": 200, "output_tokens": 40} and got["seconds"] == {"read": 4.0, "view": 4.0}
    assert got["calls"] == 3 and got["cap"] == 5 and conn.execute("SELECT error FROM claude_calls WHERE status='failed'").fetchone()[0] == "Claude did not answer"


def test_a_lowered_cap_waits_for_as_many_calls_as_it_must(conn):
    for n in range(4):
        begin(conn, NOW + timedelta(hours=n / 2))
    assert budget.usage(conn, NOW + timedelta(hours=2), 2)["frees_at"] == "2026-12-30T18:00:00Z"
    assert budget.usage(conn, NOW + timedelta(days=1), 2)["frees_at"] is None
