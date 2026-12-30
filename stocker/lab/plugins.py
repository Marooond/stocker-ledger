"""Algorithm folders: reading them, checking the manifest, and unpacking a reply pasted from Claude."""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[2] / "algorithms"
FILES = ("manifest.json", "algorithm.py", "test_algorithm.py", "CARD.md")
MOST = 60_000  # characters in one file
NAME, VERSION = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*"), re.compile(r"(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})")
HORIZONS = ("1d", "1w", "1m")
POINTS = {"news_scorer": "News scorer", "factor": "Factor", "volatility": "Volatility model", "combiner": "Factor combiner",
          "probability": "Probability model", "exit_rule": "Exit rule"}
INPUTS = ("dates", "open", "high", "low", "close", "market_volatility", "factors", "volatility")
HISTORY = 504
TOP_WEIGHT = 0.5
RESERVED = {"con", "prn", "aux", "nul", *(f"{a}{n}" for a in ("com", "lpt") for n in range(10))}  # Windows cannot make these folders


class BadPlugin(ValueError):
    """The folder cannot be used. The message is shown to the user."""


@dataclass(frozen=True)
class Algorithm:
    name: str
    version: str
    point: str
    title: str
    author: str
    idea: str
    inputs: tuple[str, ...]
    timeframes: tuple[str, ...]
    history_days: int
    weight: float
    settings: dict
    files: dict = field(repr=False, compare=False)

    @property
    def code(self) -> str:
        return self.files["algorithm.py"]

    @property
    def key(self) -> str:
        return f"{self.name}@{self.version}"

    @property
    def sha(self) -> str:
        return fingerprint(self.files)


def fingerprint(files: dict[str, str]) -> str:
    return hashlib.sha256("\0".join(f"{n}\0{files[n]}" for n in FILES).encode()).hexdigest()


def order(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def _plain(x, depth: int = 0) -> bool:
    """Settings may hold only numbers, text, true/false, lists and named groups."""
    if x is None or type(x) in (bool, int, str):
        return True
    if type(x) is float:
        return math.isfinite(x)
    if depth > 4:
        return False
    return all(_plain(v, depth + 1) for v in x) if type(x) is list else type(x) is dict and all(_plain(v, depth + 1) for v in x.values())


def parse(files: dict[str, str]) -> Algorithm:
    if miss := [n for n in FILES if not files.get(n, "").strip()]:
        raise BadPlugin(f"Missing or empty: {', '.join(miss)}")
    if big := [n for n in FILES if len(files[n]) > MOST]:
        raise BadPlugin(f"Too long: {', '.join(big)}")
    try:
        m = json.loads(files["manifest.json"])
    except ValueError as e:
        raise BadPlugin(f"manifest.json is not valid JSON: {e}") from e
    if not isinstance(m, dict):
        raise BadPlugin("manifest.json must hold one group of named values")
    known = {"name", "title", "version", "author", "point", "inputs", "timeframes", "history_days", "weight", "settings", "idea"}
    if odd := sorted(set(m) - known):
        raise BadPlugin(f"manifest.json has unknown entries: {', '.join(odd)}")

    def text(k: str, most: int) -> str:
        v = m.get(k)
        if not isinstance(v, str) or not v.strip() or len(v) > most:
            raise BadPlugin(f"manifest.json: {k} must be text of at most {most} characters")
        return v.strip()

    name, version, point = text("name", 40), text("version", 14), text("point", 20)
    if not NAME.fullmatch(name):
        raise BadPlugin("manifest.json: name may use only small letters, numbers and single hyphens, and must start with a letter")
    if name in RESERVED:
        raise BadPlugin(f"manifest.json: Windows does not allow a folder called {name}")
    if not VERSION.fullmatch(version):
        raise BadPlugin("manifest.json: version must look like 1.0.0")
    if point not in POINTS:
        raise BadPlugin(f"manifest.json: point must be one of {', '.join(POINTS)}")
    inputs, frames = m.get("inputs"), m.get("timeframes")
    if not isinstance(inputs, list) or any(x not in INPUTS for x in inputs):
        raise BadPlugin(f"manifest.json: inputs must be a list using only {', '.join(INPUTS)}")
    if not isinstance(frames, list) or not frames or any(x not in HORIZONS for x in frames):
        raise BadPlugin("manifest.json: timeframes must be a list using 1d, 1w and 1m")
    if point == "exit_rule" and "1d" in frames:
        raise BadPlugin("manifest.json: an exit rule cannot use 1d, because the app has one closing price a day and a 1-day holding has already ended by then")
    days, weight, settings = m.get("history_days", 260), m.get("weight", 0.2), m.get("settings", {})
    if type(days) is not int or not 1 <= days <= HISTORY:
        raise BadPlugin(f"manifest.json: history_days must be a whole number from 1 to {HISTORY}")
    if type(weight) not in (int, float) or not 0 < weight <= TOP_WEIGHT:
        raise BadPlugin(f"manifest.json: weight must be above 0 and at most {TOP_WEIGHT}")
    if type(settings) is not dict or not _plain(settings):
        raise BadPlugin("manifest.json: settings may hold only numbers, text, true or false, lists and named groups")
    return Algorithm(name, version, point, text("title", 60), text("author", 60), text("idea", 600), tuple(dict.fromkeys(inputs)),
                     tuple(h for h in HORIZONS if h in frames), days, float(weight), settings, {n: files[n] for n in FILES})


def _linked(p: Path) -> bool:
    """A link, or a Windows junction, which anyone can make and which is_symlink() does not see."""
    return p.is_symlink() or p.is_junction()


LINKED = "It is a link to another place. Copy the real folder here instead"


def read_folder(d: Path) -> Algorithm:
    if _linked(d):
        raise BadPlugin(LINKED)
    files = {}
    for n in FILES:
        p = d / n
        if _linked(p) or not p.is_file():
            raise BadPlugin(f"Missing: {n}")
        if p.stat().st_size > 4 * MOST:
            raise BadPlugin(f"Too long: {n}")
        try:
            files[n] = p.read_text(encoding="utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError as e:
            raise BadPlugin(f"{n} is not plain text") from e
    a = parse(files)
    if a.name != d.name:
        raise BadPlugin(f"The folder is called {d.name}, but manifest.json says {a.name}. They must match")
    return a


def scan(folder: Path = FOLDER) -> tuple[dict[str, Algorithm], list[dict]]:
    """Every algorithm on disk, and the folders that cannot be read."""
    good, bad = {}, []
    for d in sorted(folder.iterdir()) if folder.is_dir() else []:
        if d.name.startswith((".", "_")) or not (d.is_dir() or _linked(d)):
            continue
        try:
            good[d.name] = read_folder(d)
        except (BadPlugin, OSError) as e:
            bad.append({"folder": d.name[:60], "why": str(e)})
    return good, bad


MARK = re.compile(r"^=+ *(manifest\.json|algorithm\.py|test_algorithm\.py|CARD\.md) *=+ *$", re.M)


def unpack(text: str) -> dict[str, str]:
    """The four files from one pasted reply, each under a line such as `=== algorithm.py ===`. Code fences are removed."""
    parts, out = MARK.split(text.replace("\r\n", "\n")), {}
    for n, body in zip(parts[1::2], parts[2::2]):
        if n in out:
            raise BadPlugin(f"{n} appears twice")
        body = body.strip()
        if got := re.fullmatch(r"(`{3,})[\w-]*\n(.*)\n\1", body, re.S):
            body = got[2]
        out[n] = body.strip("\n") + "\n"
    if miss := [n for n in FILES if n not in out]:
        raise BadPlugin(f"The text has no part headed {', '.join(f'=== {n} ===' for n in miss)}")
    return out


def add(text: str, folder: Path = FOLDER) -> Algorithm:
    """Save a pasted algorithm as a folder. Nothing is run. An existing folder is replaced only by a higher version."""
    a = parse(unpack(text))
    d = folder / a.name
    if _linked(d):
        raise BadPlugin(f"The folder {a.name} is a link to another place, so nothing was saved. Remove the link first")
    if d.exists():
        try:
            old = read_folder(d).version
        except BadPlugin:
            old = None
        if old is None or order(old) >= order(a.version):
            raise BadPlugin(f"There is already a folder called {a.name}" + (f" with version {old}. Use a higher version number" if old else " that the app cannot read. Rename or remove it first"))
    d.mkdir(parents=True, exist_ok=True)
    for n in FILES:
        (d / n).write_text(a.files[n], encoding="utf-8", newline="\n")
    return a
