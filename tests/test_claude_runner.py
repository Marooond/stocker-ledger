import json
import os
import threading
import time
from datetime import UTC, datetime

import pytest

import fake_claude
from stocker.claude import prompts, runner

ITEMS = [{"id": "a", "title": "Nvidia wins a record chip order – “huge”", "tickers": ["NVDA"]}]
DATA = prompts.read_data(ITEMS, {"NVDA": "Nvidia"}, ["ai_chips"])
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    log = tmp_path / "log.jsonl"
    (folder := tmp_path / "with space").mkdir()
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    exe = fake_claude.install(folder)

    def call(mode="ok", fn=None, **kw):
        monkeypatch.setenv("FAKE_CLAUDE", mode)
        return fn(exe) if fn else runner.ask(exe, "claude-haiku-5-5", prompts.READ_SYSTEM, DATA, **{"timeout": 20, **kw})
    call.exe, call.runs = exe, lambda: [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    return call


def script(tmp_path, *lines, stderr="", code=0):
    """A command that prints these lines, for the shapes the stand-in does not make."""
    body = tmp_path / "out.py"
    body.write_text(f"import sys\nsys.stdin.read()\nsys.stdout.write({chr(10).join(x if isinstance(x, str) else json.dumps(x) for x in lines)!r})\nsys.stderr.write({stderr!r})\nsys.exit({code})\n", encoding="utf-8")
    exe = fake_claude.install(tmp_path)
    exe.write_text(exe.read_text().replace(fake_claude.__file__, str(body)))
    return exe


def ask(exe):
    return runner.ask(exe, "claude-haiku-5-5", "Say hello.", "{}", timeout=20)


def alive(pid):
    try:
        os.kill(pid, 0)
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def test_an_answer_comes_back_with_its_cost_and_the_state_of_the_plan(fake):
    reply = fake()
    assert prompts.parse_read(reply.text, ITEMS, {"NVDA"}, ["ai_chips"])["a"]["direction"] == 0.5
    assert reply.model == "claude-haiku-5-5" and reply.input_tokens == 703 + len(DATA) // 4 and reply.output_tokens > 0 and reply.seconds > 0
    assert reply.limit["used"] == 0.42 and reply.limit["kind"] == "five_hour" and not reply.limit["paid"] and reply.limit["resets_at"] > datetime.now(UTC)


def test_the_command_is_exact_and_no_key_or_other_session_reaches_it(fake, monkeypatch):
    gone = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDECODE", "AWS_PROFILE", "GOOGLE_CLOUD_PROJECT", "ALPACA_SECRET_KEY", "GUARDIAN_API_KEY", "SEC_CONTACT", "STOCKER_MODEL")
    for name in (*gone, "CLAUDE_CONFIG_DIR"):
        monkeypatch.setenv(name, "x")
    fake()
    run = fake.runs()[0]
    assert run["argv"] == ["-p", "--output-format", "stream-json", "--verbose", "--tools", "", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                           "--setting-sources", "", "--model", "claude-haiku-5-5", "--system-prompt", prompts.READ_SYSTEM]
    assert not set(gone) & set(run["env"]) and {"PATH", "CLAUDE_CONFIG_DIR"} <= set(run["env"])
    assert run["thinking"] == "0" and run["effort"] == "low" and run["files"] == [] and run["data"] == DATA


@pytest.mark.parametrize("mode, paid", [("limit", False), ("limit_text", False), ("overage", True)])
def test_a_used_up_plan_stops_at_once_and_says_when_it_returns(fake, mode, paid):
    started = time.monotonic()
    with pytest.raises(runner.LimitReached) as e:
        fake(mode)
    assert e.value.paid is paid and e.value.resets_at > datetime.now(UTC) and time.monotonic() - started < 10


@pytest.mark.parametrize("mode", ["api_key", "signed_out"])
def test_a_key_or_no_sign_in_is_refused_before_and_during_a_call(fake, mode):
    for fn in (runner.sign_in, None):
        with pytest.raises(runner.NotReady) as e:
            fake(mode, fn)
        assert e.value.state == mode


def test_sign_in_keeps_only_the_plan_and_the_version(fake):
    assert fake("ok", runner.sign_in) == {"plan": "max", "version": "2.1.62"}


@pytest.mark.parametrize("stop, words", [(False, "within 2 seconds"), (True, "Stopped")])
def test_a_slow_call_is_ended_with_everything_it_started(fake, stop, words):
    event = threading.Event()
    if stop:
        threading.Timer(2, event.set).start()
    with pytest.raises(runner.ClaudeError, match=words):
        fake("slow", timeout=20 if stop else 2, stop=event)
    if os.path.isdir("/proc"):
        time.sleep(0.2)
        assert not alive(fake.runs()[0]["pid"])


def test_a_crash_is_reported_without_private_details(fake):
    with pytest.raises(runner.ClaudeError) as e:
        fake("crash")
    assert "TypeError: broke" in str(e.value) and not any(x in str(e.value) for x in ("@", "sk-", "/home", "—"))


def test_a_bare_answer_is_enough_and_anything_missing_is_unknown(tmp_path):
    reply = ask(script(tmp_path, "not json", "[]", {"type": "rate_limit_event", "rate_limit_info": {"utilization": True, "resetsAt": "soon"}}, {"type": "result", "result": "{}"}))
    assert (reply.text, reply.model, reply.input_tokens, reply.output_tokens) == ("{}", "claude-haiku-5-5", None, None)
    assert reply.limit == {"status": None, "kind": None, "used": None, "resets_at": None, "paid": False}


@pytest.mark.parametrize("text, kind", [("You've hit your limit · resets 3pm (Europe/London)", runner.LimitReached), ("Invalid API key · Please run /login", runner.NotReady),
                                        ("API Error: 529 Overloaded", runner.ClaudeError), ("", runner.ClaudeError)])
@pytest.mark.parametrize("flagged", [True, False])
def test_errors_are_recognised_whether_or_not_they_are_marked(tmp_path, text, kind, flagged):
    exe = script(tmp_path, {"type": "result", "subtype": "success", "is_error": flagged, "result": text})
    if text.startswith("API") and not flagged:
        assert ask(exe).text == text  # an unknown sentence is passed on, and the checks on answers reject it
        return
    with pytest.raises(runner.ClaudeError) as e:
        ask(exe)
    assert type(e.value) is kind


def test_an_error_only_on_the_error_output_is_understood(tmp_path):
    with pytest.raises(runner.NotReady):
        ask(script(tmp_path, stderr="Not logged in. Please run /login", code=1))
    with pytest.raises(runner.ClaudeError, match="too old"):
        ask(script(tmp_path, stderr="error: unknown option '--tools'", code=1))


@pytest.mark.parametrize("text, want", [
    ("limit reached|1767139200", datetime(2025, 12, 31, 0, 0, tzinfo=UTC)), ("resets 3pm (Europe/London)", datetime(2026, 12, 30, 15, 0, tzinfo=UTC)),
    ("resets 6:30am (America/New_York)", datetime(2026, 12, 31, 11, 30, tzinfo=UTC)), ("resets Jan 3 at 3pm (Europe/London)", datetime(2027, 1, 3, 15, 0, tzinfo=UTC)),
    ("weekly limit, resets 3pm (Europe/London)", None), ("resets 3pm", None), ("resets 3pm (Nowhere/Else)", None), ("resets Feb 31, 3pm (Europe/London)", None), ("resets 13pm (UTC)", None)])
def test_reset_times_are_read_only_when_they_are_certain(text, want):
    assert runner._resets(text, NOW) == want


def test_a_program_that_is_not_there_is_missing(tmp_path, fake):
    assert runner.find({"STOCKER_CLAUDE": str(tmp_path / "none")}) is None and runner.find({"STOCKER_CLAUDE": str(fake.exe)}) == fake.exe
    with pytest.raises(runner.NotReady) as e:
        ask(tmp_path / "none")
    assert e.value.state == "missing"


def test_windows_prefers_the_program_to_the_npm_script(tmp_path, monkeypatch):
    for name in ("claude.exe", "claude.cmd"):
        (tmp_path / name).touch()
    monkeypatch.setattr(runner, "WINDOWS", True)
    monkeypatch.setattr(runner.shutil, "which", lambda name: str(tmp_path / name))
    assert runner.find({}) == tmp_path / "claude.exe"
    (tmp_path / "claude.exe").unlink()
    assert runner.find({}) == tmp_path / "claude.cmd"


@pytest.mark.parametrize("system", ['Say "hi"', "50%", "two\nlines", "caf\u00e9", "x" * 7000])
def test_text_that_a_windows_command_line_could_misread_is_refused(system):
    with pytest.raises(ValueError):
        runner.ask("claude", "claude-haiku-5-5", system, "")
