"""A stand-in for the claude command, for tests and demos. It never leaves this computer.

FAKE_CLAUDE names what happens: ok, slow (or slow:3 to answer after 3 seconds), limit, limit_text, overage, api_key, signed_out, garbage, partly_bad, crash.
The answers are built from the headlines it is given. FAKE_CLAUDE_LOG names a file that gets one JSON line for each run.
Point STOCKER_CLAUDE at the script that install() writes."""
import json
import os
import re
import sys
import time
from pathlib import Path

GOOD = r"\b(?:wins?|beats?|approv\w+|record|raises?|rises?|surges?|jumps?|lands?|order|ceasefire)\b"
BAD = r"\b(?:cuts?|falls?|probe|fined?|ban\w*|loses?|lawsuit|recalls?|misses|warn\w*|strikes?|war|halts?)\b"


def install(folder) -> Path:
    """Write the wrapper that is started in place of claude, and return its path."""
    path = Path(folder) / ("claude.cmd" if os.name == "nt" else "claude")
    path.write_text(f'@"{sys.executable}" "{__file__}" %*\r\n' if os.name == "nt" else f'#!/bin/sh\n"{sys.executable}" "{__file__}" "$@"\n', newline="")
    path.chmod(0o755)
    return path


def tone(title: str) -> int:
    return bool(re.search(GOOD, title, re.I)) - bool(re.search(BAD, title, re.I))


def read(data: dict) -> dict:
    rows = []
    for n, title, tickers in data["items"]:
        t, war = tone(title), bool(re.search(r"\b(?:war|ceasefire|missiles?|troops)\b", title, re.I))
        rows.append([n, tickers, ("bad", "neither", "good")[t + 1], "small" if t else "none", "main" if tickers else "partly", "new", "conflict" if war else "product",
                     "none" if tickers or war else data["categories"][0], ("risk" if war else "sales") if t else "none",
                     ("This may reduce sales.", "This does not change money for the company.", "This may add to sales.")[t + 1]])
    return {"r": rows}


def view(data: dict) -> dict:
    titles, rows = {n: title for n, title, _ in data["news"]}, []
    for s in data["shares"]:
        line = next((n for n in s["news"] if tone(titles[n])), None)
        word = "none" if line is None else "up" if tone(titles[line]) > 0 else "down"
        rows.append([s["ticker"], word, word, "none", f"No recent headline changes the outlook for {s['name']}." if line is None else f"Fresh news about {s['name']} is likely to matter.",
                     "Later news could change this." if line is None else "The price may already include it.", [] if line is None else [line]])
    return {"v": rows}


def spoil(answer: dict) -> dict:
    """Break the first row in a way that must be caught, and leave out the last one of three or more."""
    (key, rows), = answer.items()
    rows[0][-1 if key == "r" else 4] = "Profit will rise 987 percent, see https://example.com"
    return {key: rows[:-1] if len(rows) > 2 else rows}


def say(**d) -> None:
    print(json.dumps(d, ensure_ascii=False), flush=True)


def main(args: list[str]) -> int:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    mode, _, wait = os.environ.get("FAKE_CLAUDE", "ok").partition(":")
    asked = "-p" in args
    data = sys.stdin.read() if asked else ""
    if log := os.environ.get("FAKE_CLAUDE_LOG"):
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": args, "env": sorted(os.environ), "thinking": os.environ.get("MAX_THINKING_TOKENS"), "effort": os.environ.get("CLAUDE_CODE_EFFORT_LEVEL"), "files": os.listdir(), "cwd": os.getcwd(),
                                "pid": os.getpid(), "data": data}) + "\n")
    if "--version" in args:
        print("2.1.62 (Claude Code)")
        return 0
    if args[:2] == ["auth", "status"]:
        inside = mode != "signed_out"
        print(json.dumps({"loggedIn": inside, "authMethod": "none" if not inside else "api_key" if mode == "api_key" else "claude.ai", "apiProvider": "firstParty",
                          "email": "someone@example.com", "orgName": "Someone's Organization", "subscriptionType": "max" if inside else None}, indent=2))
        return 0 if inside else 1
    if not asked:
        return 2
    model, resets = args[args.index("--model") + 1], int(time.time()) + 7200
    if mode == "crash":
        print('{"type":"system","subty', flush=True)
        print("TypeError: broke for someone@example.com with sk-ant-oat01-abcdefghijklmnopqrstuvwxyz at /home/someone/x.js", file=sys.stderr)
        return 1
    say(type="system", subtype="init", apiKeySource="ANTHROPIC_API_KEY" if mode == "api_key" else "none", model=model, tools=[])
    if mode in ("slow", "api_key"):  # with a key, a caller that waits for the answer is too late
        time.sleep(float(wait or 60))
    if mode in ("limit_text", "signed_out"):
        say(type="result", subtype="success", is_error=True, result=f"Claude AI usage limit reached|{resets}" if mode == "limit_text" else "Not logged in · Please run /login")
        return 1
    say(type="rate_limit_event", rate_limit_info={"status": "rejected" if mode == "limit" else "allowed", "resetsAt": resets, "rateLimitType": "five_hour",
                                                  "utilization": 1.0 if mode in ("limit", "overage") else 0.42, "isUsingOverage": mode == "overage"})
    if mode in ("limit", "overage"):
        time.sleep(60)
    if mode == "garbage":
        answer = "Sure! Here are my thoughts on these headlines."
    else:
        given = json.loads(data)
        found = read(given) if "items" in given else view(given)
        answer = json.dumps(spoil(found) if mode == "partly_bad" else found, ensure_ascii=False)
    say(type="assistant", message={"role": "assistant", "content": [{"type": "text", "text": answer}]})
    say(type="something_new", detail=1)
    say(type="result", subtype="success", is_error=False, result=answer,
        usage={"input_tokens": 3, "cache_creation_input_tokens": 700, "cache_read_input_tokens": len(data) // 4, "output_tokens": len(answer) // 4})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
