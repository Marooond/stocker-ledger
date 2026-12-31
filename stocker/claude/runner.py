"""Asks the user's own installed, signed-in Claude Code one question and reads the answer.

The sign-in belongs to Claude Code: this file never opens it, and drops everything about the account except the plan's name.
Nothing here may cost money: keys are taken out of the child's environment, and a call that turns out to use one is stopped."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

WINDOWS = os.name == "nt"
AUTH_SINCE = (2, 1, 41)  # older versions have no "auth status" and would take the words as a question
MESSAGES = {"missing": "Claude Code is not installed on this computer.",
            "signed_out": "Claude Code is not signed in. Open a terminal, type claude, and sign in with your Claude account.",
            "api_key": "Claude Code is set up with an API key or another provider, which would cost extra. Sign in with your Claude subscription instead."}
# Anything that would bill an API account, send the text elsewhere or tie the child to another Claude session, and the app's own keys.
_DROP = re.compile(r"ANTHROPIC|CLAUDE|AWS_|GOOGLE_|GCLOUD_|GCP_|CLOUDSDK_|CLOUD_ML_|VERTEX_|AZURE_|BEDROCK_|OPENAI_|MAX_THINKING_TOKENS$|.*API_?KEY"
                   r"|STOCKER_|ALPACA_|APCA_|GUARDIAN_|SEC_CONTACT$")
_KEEP = {"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH"}  # where the subscription sign-in and Git are
_PLAIN = re.compile(r"[ -~]{1,6000}")  # an npm install is a .cmd file, and Windows allows it about 8,000 characters
_UNSAFE = re.compile(r"[\"'%^&|<>!]")

_LIMIT = re.compile(r"(?:usage|session|weekly|5-hour|rate|opus|sonnet) limit|(?:hit|reached) your .{0,30}\blimit|out of (?:extra )?usage|rate_limit", re.I)
_SIGNED_OUT = re.compile(r"not logged in|please (?:run )?/login|/login\b|authentication[_ ](?:error|failed)|failed to authenticate|oauth token|invalid api key|\b401\b", re.I)
_KEY = re.compile(r"credit balance|external api key", re.I)
_RESETS = re.compile(r"resets?\s+(?:at\s+)?(?:([a-z]{3})[a-z]*\s+(\d{1,2})(?:,|\s+at)?\s+)?(\d{1,2})(?::(\d\d))?\s*([ap])m\s*\(([\w/+-]+)\)", re.I)
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


class ClaudeError(Exception):
    pass


class NotReady(ClaudeError):
    def __init__(self, state: str):
        super().__init__(MESSAGES[state])
        self.state = state


class LimitReached(ClaudeError):
    def __init__(self, resets_at: datetime | None = None, paid: bool = False, limit: dict | None = None):
        super().__init__("Your plan's limit is used up and Claude has moved to paid extra usage, so the app stopped." if paid else "Your Claude plan has reached its usage limit.")
        self.resets_at, self.paid, self.limit = resets_at, paid, limit


@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    seconds: float
    input_tokens: int | None
    output_tokens: int | None
    limit: dict | None


def find(env: dict) -> Path | None:
    if chosen := env.get("STOCKER_CLAUDE"):  # a wrong path is reported, not quietly replaced by another copy
        path = Path(chosen).expanduser()
        return path if path.is_file() else None
    native, npm = Path.home() / ".local/bin", Path(os.environ.get("APPDATA") or Path.home()) / "npm"
    options = ([shutil.which("claude.exe"), native / "claude.exe", shutil.which("claude.cmd"), npm / "claude.cmd"] if WINDOWS else
               [shutil.which("claude"), native / "claude", Path.home() / ".claude/local/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude"])
    return next((Path(p) for p in options if p and Path(p).is_file()), None)


def child_env(base, effort: str = "low") -> dict[str, str]:
    """These models always think before they answer, and effort is the only control over how long. Set here and not as an option,
    because a version of Claude Code from before a setting ignores it, but refuses an option it does not know."""
    kept = {k: v for k, v in base.items() if k.upper() in _KEEP or not _DROP.match(k.upper())}
    return {**kept, "MAX_THINKING_TOKENS": "0", "CLAUDE_CODE_EFFORT_LEVEL": effort, "CLAUDE_CODE_ALWAYS_ENABLE_EFFORT": "1"}


@lru_cache(maxsize=1)
def _temp() -> tempfile.TemporaryDirectory:
    """One empty folder for as long as the app runs, because Claude Code remembers every folder it is started in."""
    return tempfile.TemporaryDirectory(prefix="stocker-claude-", ignore_cleanup_errors=True)


def tidy() -> None:
    """Remove the empty folders of earlier runs that were forced to stop. One with anything in it, or in use on Windows, stays."""
    for folder in Path(tempfile.gettempdir()).glob("stocker-claude-*"):
        try:
            if time.time() - folder.stat().st_mtime > 3600:  # another copy of the app may be starting now
                folder.rmdir()
        except OSError:
            pass


def _end(proc: subprocess.Popen, wait: float) -> None:
    """Give the process `wait` seconds to finish, then stop it and everything it started."""
    if wait:
        try:
            proc.wait(wait)
            return
        except subprocess.TimeoutExpired:
            pass
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGKILL)  # not waited for yet, so the number still belongs to it
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()
        proc.wait(5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _run(exe, args: list[str], data: str, timeout: float, stop, on_line, effort: str = "low") -> str:
    """Give each line of output to on_line until it returns True or the output ends. Returns the end of the error output."""
    folder = Path(_temp().name)
    stopped = getattr(stop, "is_set", stop) or (lambda: False)
    until, lines, errors = time.monotonic() + timeout, queue.Queue(), deque(maxlen=20)
    try:
        folder.mkdir(exist_ok=True)
        proc = subprocess.Popen([str(exe), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=folder, env=child_env(os.environ, effort),
                                **({"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}))
    except OSError as e:
        raise NotReady("missing") from e

    def send():
        try:
            with proc.stdin:
                proc.stdin.write(data.encode("utf-8", "replace"))
        except OSError:
            pass  # it stopped listening, and its output says why

    def read(pipe, put, last):
        with pipe:
            for line in pipe:
                put(line.decode("utf-8", "replace").strip())
        last()

    # Each pipe has its own thread, so a full one can never hold up the others.
    threads = [threading.Thread(target=t, args=a, daemon=True) for t, a in (
        (send, ()), (read, (proc.stdout, lines.put, lambda: lines.put(None))), (read, (proc.stderr, errors.append, lambda: None)))]
    for t in threads:
        t.start()
    grace = 0.0
    try:
        while True:
            if stopped():
                raise ClaudeError("Stopped before Claude answered.")
            if time.monotonic() > until:
                raise ClaudeError(f"Claude did not answer within {timeout:.0f} seconds.")
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None or on_line(line):
                break
        grace = 3.0  # an answered call may still be saving a renewed sign-in
    finally:
        _end(proc, grace)
    threads[2].join(1)
    return "\n".join(errors)


def _time(value) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1.6e9 < value < 4.1e9:
        return None
    return datetime.fromtimestamp(value, UTC)


def _resets(text: str, now: datetime) -> datetime | None:
    """When the limit ends, or None unless the text says it without doubt."""
    if m := re.search(r"\|(\d{10})\b", text):
        return _time(int(m[1]))
    if not (m := _RESETS.search(text)) or (not m[1] and "week" in text.lower()):
        return None
    month, day, hour, minute, half, zone = m.groups()
    try:
        local = now.astimezone(ZoneInfo(zone))
        if not 1 <= int(hour) <= 12:
            return None
        at = local.replace(hour=int(hour) % 12 + 12 * (half.lower() == "p"), minute=int(minute or 0), second=0, microsecond=0)
        if month:
            at = at.replace(month=_MONTHS.index(month.lower()) + 1, day=int(day))
            if at < local - timedelta(days=30):
                at = at.replace(year=at.year + 1)
        elif at <= local:
            at += timedelta(days=1)
    except (ValueError, KeyError, OSError):  # an unknown zone or an impossible date
        return None
    return at.astimezone(UTC)


def _clean(text: str) -> str:
    """A short piece of an error that cannot hold an address, a token, a link or a path."""
    line = next((x for x in text.splitlines() if x.strip()), "")
    words = [w for w in re.sub(r"[^ -~]", " ", line).split() if not re.search(r"[@/\\=]|sk-|\w{20}|[\w.-]{30}", w)]
    return " ".join(words)[:120]


def _known_error(text: str, limit: dict | None) -> ClaudeError | None:
    if _LIMIT.search(text):
        return LimitReached(_resets(text, datetime.now(UTC)) or (limit or {}).get("resets_at"), limit=limit)
    state = "api_key" if _KEY.search(text) else "signed_out" if _SIGNED_OUT.search(text) else None
    return NotReady(state) if state else None


def _error(text: str, limit: dict | None) -> ClaudeError:
    if known := _known_error(text, limit):
        return known
    if re.search(r"overloaded|\b5\d\d\b|connection|network|ENOTFOUND|ECONN", text, re.I):
        return ClaudeError("Claude could not be reached or is busy. The app will try again.")
    if re.search(r"unknown option", text, re.I):
        return ClaudeError("This version of Claude Code is too old. Update it by typing claude update in a terminal.")
    piece = _clean(text)
    return ClaudeError("Claude stopped without an answer" + (f": {piece}" if piece else "."))


def _limit(info: dict) -> dict:
    used = info.get("utilization")
    return {"status": info.get("status") if isinstance(info.get("status"), str) else None, "kind": info.get("rateLimitType") if isinstance(info.get("rateLimitType"), str) else None,
            "used": float(used) if isinstance(used, (int, float)) and not isinstance(used, bool) and 0 <= used <= 1 else None,
            "resets_at": _time(info.get("resetsAt")), "paid": info.get("isUsingOverage") is True}


def _object(line: str) -> dict:
    try:
        d = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    return d if isinstance(d, dict) else {}


def _count(usage: dict, *keys: str) -> int | None:
    found = [usage[k] for k in keys if type(usage.get(k)) is int]
    return sum(found) if found else None


def sign_in(exe, stop=None) -> dict:
    """The version, and the plan's name where Claude Code can tell it. Raises NotReady if it is not signed in to a subscription."""
    out: list[str] = []
    _run(exe, ["--version"], "", 20, stop, out.append)
    found = re.search(r"\d+\.\d+\.\d+", " ".join(out))
    ready = {"plan": "unknown", "version": found[0] if found else "unknown"}
    if not found or tuple(map(int, found[0].split("."))) < AUTH_SINCE:
        return ready
    out.clear()
    errors = _run(exe, ["auth", "status"], "", 20, stop, out.append)
    text = "\n".join(out)
    d = _object(text[text.find("{"):text.rfind("}") + 1])
    method, provider = str(d.get("authMethod") or "").lower(), str(d.get("apiProvider") or "firstParty").lower()
    if provider != "firstparty" or re.search(r"key|third|console", method):
        raise NotReady("api_key")
    if d.get("loggedIn") is False or method == "none" or (not d and _SIGNED_OUT.search(text + errors)):
        raise NotReady("signed_out")
    if isinstance(plan := d.get("subscriptionType"), str) and re.fullmatch(r"[A-Za-z][\w -]{0,19}", plan):
        ready["plan"] = plan
    return ready


def ask(exe, model: str, system: str, data: str, *, timeout: float = 90, stop=None, effort: str = "low") -> Reply:
    """`stop` is a threading.Event, or a function that says whether to give up."""
    if not _PLAIN.fullmatch(system) or _UNSAFE.search(system) or not re.fullmatch(r"[\w.-]+", model):
        raise ValueError("The instructions and the model must be plain text that is safe on a Windows command line")
    started, seen, other = time.monotonic(), {"model": model, "limit": None, "result": None}, deque(maxlen=20)

    def on_line(line: str) -> bool:
        d = _object(line)
        kind = d.get("type")
        if kind == "system" and d.get("subtype") == "init":
            if str(d.get("apiKeySource") or "none").lower() != "none":
                raise NotReady("api_key")
            if isinstance(d.get("model"), str):
                seen["model"] = d["model"]
        elif kind == "rate_limit_event" and isinstance(info := d.get("rate_limit_info"), dict):
            limit = seen["limit"] = _limit(info)
            if limit["paid"] or limit["status"] == "rejected":
                raise LimitReached(limit["resets_at"], limit["paid"], limit)
        elif kind == "result":
            seen["result"] = d
        elif not d and not line.startswith("{"):  # plain words can be an error, and half a message cannot
            other.append(line)
        return False  # a limit line can follow the result, so read on to the end

    errors = _run(exe, ["-p", "--output-format", "stream-json", "--verbose", "--tools", "", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                        "--setting-sources", "", "--model", model, "--system-prompt", system], data, timeout, stop, on_line, effort)
    d, limit = seen["result"], seen["limit"]
    if d is None:
        raise _error("\n".join([*other, errors]), limit)
    text = d.get("result") if isinstance(d.get("result"), str) else ""
    if d.get("is_error") is True or d.get("subtype", "success") != "success" or not text.strip():
        raise _error(text or errors, limit)
    if len(text) < 300 and not text.lstrip().startswith(("{", "`")) and (known := _known_error(text, limit)):
        raise known  # some versions report these as an ordinary answer
    usage = d.get("usage") if isinstance(d.get("usage"), dict) else {}
    return Reply(text, seen["model"], round(time.monotonic() - started, 2), _count(usage, "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"),
                 _count(usage, "output_tokens"), limit)
