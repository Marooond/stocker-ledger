"""Counts the calls made to Claude, so the app leaves room on the plan for the user's own work."""
from __future__ import annotations

from datetime import datetime, time, timedelta

from stocker import db
from stocker.calendars import ZONES

WINDOW = timedelta(hours=5)  # the plan's own limit runs over five hours


def begin(conn, now: datetime, kind: str, model: str, items: int, cap: int, share: float = 1.0) -> int | None:
    """Take one call from the allowance, or None if there is none left. `share` is the part of the cap this kind may use."""
    conn.execute("BEGIN IMMEDIATE")  # counting and adding in one step, so two workers cannot both take the last call
    with conn:
        used, same = conn.execute("SELECT COUNT(*), COALESCE(SUM(kind = ?), 0) FROM claude_calls WHERE at > ?", (kind, db.to_iso(now - WINDOW))).fetchone()
        if used >= cap or same >= cap * share:
            return None
        return conn.execute("INSERT INTO claude_calls(at,kind,model,items,status) VALUES(?,?,?,?,'running')",
                            (db.to_iso(now, round_up=True), kind, model, items)).lastrowid


def finish(conn, call_id: int, reply, status: str, error: str | None = None) -> None:
    """`status` is ok, limit or failed. """
    with conn:
        conn.execute("UPDATE claude_calls SET status=?, error=?, seconds=?, input_tokens=?, output_tokens=? WHERE id=?",
                     (status, error, *((reply.seconds, reply.input_tokens, reply.output_tokens) if reply else (None,) * 3), call_id))


def close_lost(conn) -> None:
    """At a start nothing can be running, so a call that says so was cut off. It still counts towards the cap, because it may have reached Claude."""
    with conn:
        conn.execute("UPDATE claude_calls SET status='failed', error='The app stopped before Claude answered.' WHERE status='running'")


def usage(conn, now: datetime, cap: int) -> dict:
    """`plan_used` and `plan_kind` come from Claude's own replies and are not stored, so the caller fills them in."""
    recent = [r[0] for r in conn.execute("SELECT at FROM claude_calls WHERE at > ? ORDER BY at", (db.to_iso(now - WINDOW),))]
    # Below the cap this is the oldest call. Above it, after the cap was lowered, more than one has to leave first.
    frees = db.to_iso(db.from_iso(recent[max(0, len(recent) - cap)]) + WINDOW) if recent else None
    midnight = datetime.combine(now.astimezone(ZONES["UK"]).date(), time(), ZONES["UK"])
    today = conn.execute("SELECT COUNT(*) calls, COALESCE(SUM(items * (kind = 'read' AND status = 'ok')), 0) stories, COALESCE(SUM(items * (kind = 'view' AND status = 'ok')), 0) shares, "
                         "COALESCE(SUM(input_tokens), 0) input_tokens, COALESCE(SUM(output_tokens), 0) output_tokens FROM claude_calls WHERE at >= ?", (db.to_iso(midnight),))
    counts = dict(zip([c[0] for c in today.description], today.fetchone()))
    seconds = {}
    for kind in ("read", "view"):
        mean = conn.execute("SELECT AVG(seconds) FROM (SELECT seconds FROM claude_calls WHERE kind=? AND status='ok' ORDER BY id DESC LIMIT 20)", (kind,)).fetchone()[0]
        seconds[kind] = None if mean is None else round(mean, 1)
    return {"calls": len(recent), "cap": cap, "frees_at": frees, "plan_used": None, "plan_kind": None, "today": counts, "seconds": seconds}
