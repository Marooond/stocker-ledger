"""The sealed box. An added algorithm never runs as ordinary Python on this computer.

It runs in Monty (github.com/pydantic/monty, MIT licence), a separate program that understands Python but has no way to open a
file, reach the internet, read keys or settings, or start another program. Each run gets a fresh process, a copy of the data, a
stopped clock, fixed random numbers, and a limit on time and memory. Only the returned value comes back, and points.py checks it.
What it cannot promise: like any software, Monty could have an undiscovered fault. That is why new code is also shown to the
user before its first run.
"""
from __future__ import annotations

import ast
import re
import sys
import sysconfig
from datetime import UTC, datetime
from pathlib import Path

SECONDS, MEMORY = 5.0, 256 * 1024 * 1024
MOST_TESTS = 30
OUTPUT = 20_000  # characters an algorithm may print in one run
BLOCKED = ("socket", "urllib", "http", "requests", "httpx", "ssl", "ftplib", "smtplib", "subprocess", "ctypes", "multiprocessing", "threading")


class BoxError(Exception):
    """The algorithm failed or was stopped. The message is safe to show. `kind` is time, memory, blocked, crash or output."""

    def __init__(self, message: str, kind: str = "crash", printed: str = ""):
        super().__init__(message)
        self.kind, self.printed = kind, printed


def _binary() -> str:
    """The copy installed with this app, never one that happens to be on the computer's search path."""
    name = "monty.exe" if sys.platform == "win32" else "monty"
    for d in (sysconfig.get_path("scripts"), Path(sys.executable).parent):
        if (p := Path(d) / name).is_file():
            return str(p)
    raise BoxError("The sealed box is not installed. Close the app and start it again with start.bat", "missing")


def _explain(e: Exception) -> tuple[str, str]:
    if getattr(e, "timed_out", False):
        return "It did not stop when its time ran out, so the app ended it", "time"
    text = e.display(format="type-msg") if hasattr(e, "display") else str(e)
    name, _, rest = text.partition(":")
    if name == "TimeoutError":
        return f"It ran for longer than {SECONDS:g} seconds and was stopped", "time"
    if name == "MemoryError":
        return "It used too much memory or printed too much, and was stopped", "memory"
    if type(e).__name__ == "MontyCrashedError":
        return "The sealed box itself stopped while running it", "crash"
    if name == "ModuleNotFoundError":
        got = re.search(r"'([\w.]+)'", rest)
        mod = got[1] if got else "a module"
        why = "Nothing in the sealed box can reach the internet or start programs" if mod.split(".")[0] in BLOCKED else "Only part of Python's own library is available there"
        return f"It tried to load {mod}. {why}", "blocked"
    if name == "PermissionError" or "not supported in this environment" in rest:
        return f"It tried to reach a file or a setting on this computer, which the sealed box does not allow ({text.strip()[:160]})", "blocked"
    where = re.findall(r"line (\d+)", e.display()) if hasattr(e, "display") else []
    return f"{text.strip()[:300]}" + (f" (line {where[-1]})" if where else ""), "crash"


class Box:
    """A small set of sealed worker processes. Use as a context manager, and from several threads if wanted."""

    def __init__(self, workers: int = 1, fresh: bool = True, seconds: float = SECONDS):
        from pydantic_monty import Monty
        self.seconds = seconds
        self.pool = Monty(binary_path=_binary(), min_processes=1, max_processes=workers, checkout_timeout=60, request_timeout=seconds + 3,
                          max_checkouts_per_worker=1 if fresh else 200)

    def __enter__(self) -> Box:
        self.pool.__enter__()
        return self

    def __exit__(self, *a) -> None:
        self.pool.__exit__(*a)

    def _session(self, when: datetime | None):
        return self.pool.checkout(limits={"max_feed_duration_secs": self.seconds, "max_memory": MEMORY, "max_suspensions": 1000},
                                  os_policy={"datetime": when or datetime(2000, 1, 1, tzinfo=UTC), "timezone": "utc", "sleep": "zero", "random_start": {"seed": 0}})

    def _feed(self, sources: list[tuple[str, dict | None]], when: datetime | None):
        from pydantic_monty import CollectString, MontyError
        out = CollectString(max_bytes=OUTPUT)
        try:
            with self._session(when) as s:
                for code, inputs in sources:
                    got = s.feed_run(code, inputs=inputs, print_callback=out)
            return got, out.output
        except (MontyError, TimeoutError, RecursionError, ValueError) as e:
            msg, kind = _explain(e)
            raise BoxError(msg, kind, out.output) from e

    def run(self, code: str, snapshot: dict, settings: dict, when: datetime | None = None):
        """What run(snapshot, settings) returned, unchecked, and anything it printed. Nothing is remembered between runs."""
        return self._feed([(code, None), ("run(snapshot, settings)", {"snapshot": snapshot, "settings": settings})], when)

    def tests(self, code: str, tests: str) -> list[dict]:
        """Run each test_ function by itself. `from algorithm import run` is taken out, because the algorithm is already loaded."""
        tests = re.sub(r"^from algorithm import .*$", "", tests, flags=re.M)
        try:
            names = [n.name for n in ast.parse(tests).body if isinstance(n, ast.FunctionDef) and re.fullmatch(r"test_\w+", n.name)]
        except (SyntaxError, ValueError) as e:
            raise BoxError(f"test_algorithm.py cannot be read: {e}") from e
        if len(names) > MOST_TESTS:
            raise BoxError(f"test_algorithm.py has {len(names)} tests. The most allowed is {MOST_TESTS}")
        out = []
        for n in names:
            try:
                self._feed([(code, None), (tests, None), (f"{n}()", None)], None)
                out.append({"name": n, "ok": True, "why": None})
            except BoxError as e:
                out.append({"name": n, "ok": False, "why": str(e)})
                if e.kind == "time":
                    break  # one endless test is enough to know
        return out
