"""Cleaning untrusted text, matching companies and topics, and grouping copies of one story."""
from __future__ import annotations

import html
import re
import unicodedata
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from stocker.permissions import host_of

# ---------- cleaning ----------


class _Stripper(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        self.out.append(" ")

    def handle_startendtag(self, tag, attrs):
        self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        self.out.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _strip_tags(text: str) -> str:
    p = _Stripper()
    p.feed(text)
    p.close()
    return "".join(p.out)


def clean_text(text, limit: int) -> str:
    """Plain text only: no tags, scripts, control or direction-changing characters. Shortened at a word."""
    if not isinstance(text, str):
        return ""
    text = text[: limit * 20]
    for _ in range(3):  # feeds often escape twice, which would otherwise turn back into a tag
        new = _strip_tags(text) if "<" in text else html.unescape(text)
        if new == text:
            break
        text = new
    text = re.sub(r"<[/!?a-zA-Z][^>]*>?", " ", text)
    text = "".join(" " if c in "\t\n\r" else c for c in text if c in "\t\n\r" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs"))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 3].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."
    return text


_TRACKING = re.compile(r"^(utm_.*|at_.*|cmp|fbclid|gclid|ocid|ns_.*|src|ref)$", re.I)


def safe_url(url) -> str | None:
    """An http(s) link without tracking parameters, or None."""
    if not isinstance(url, str) or len(url) > 2000 or re.search(r"[\s\x00-\x1f\x7f<>\"'`\\]", url.strip()):
        return None
    try:
        p = urlsplit(url.strip())
        if p.scheme.lower() not in ("http", "https") or not p.hostname or "." not in p.hostname or p.username or p.password:
            return None
        p.port  # noqa: B018  raises ValueError when invalid
    except ValueError:
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k)])
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path, query, ""))


# ---------- companies and topics ----------

# Ordinary phrases that contain a company's name. Checked against the text just after or before the match.
_NOT_AFTER = {
    "AMD": r"\s*\d[\d,.]*\s*(?i:million|billion|bn|mn)\b",
    "Shell": r"[\s-]+(?i:compan(?:y|ies)|corporations?|firms?|entit(?:y|ies)|scripts?|shock(?:ed)?|casings?|games?|structures?|fire|egg|beach|life insurance)\b",
    "Amazon": r"[\s-]+(?i:rain ?forest|river|basin|jungle|forest|deforestation|delta|region|trib(?:e|es|al)|indigenous|wildfires?|fires|dieback)\b",
    "Alphabet": r"[\s-]+(?i:soup|letters?|agenc(?:y|ies)|city|songs?)\b",
    "HSBC": r"\s+(?i:championships?|svns|sevens|women's|golf|world rugby|open|stadium|arena)\b",
    "BP": r"\s*(?i:monitors?|readings?|levels|medication|\d{2,3}/\d{2,3}|mmhg|control|cuffs?)\b",
}
_NOT_BEFORE = {
    "AMD": r"\d[\d,.]*\s*(?i:million|billion|bn|mn|m)?\s+$",  # Armenian drams
    "Shell": r"(?i:mortal|taco|egg|turtle|sea|tortoise|mortar|artillery|tank|bomb|outer|hard|soft|empty|clam|snail|crab|nut)[\s-]+$",
    "BP": r"(?i:high|low|systolic|diastolic|your)\s+$",
}
_NOT_WITH = {"BP": r"(?i)blood pressure|hypertension|mmhg", "AMD": r"(?i)macular|\bwet AMD|\bdry AMD|retina|eye disease"}

# A bank giving its opinion on another company is not news about the bank.
_BROKER_AFTER = (r"(?:\s+Chase)?(?:'s)?\s+(?i:analysts?\b|strategists?\b|(?:downgrades|upgrades|reiterates|initiates)\b"
                 r"|(?:cuts|raises|lifts|lowers|trims|hikes|sets|maintains|boosts)\s+(?:[\w&.'-]+\s+){0,4}(?:targets?|ratings?)\b)")
_BROKER_BEFORE = r"(?i:downgraded|upgraded|(?:targets?|ratings?)\s+(?:cut|raised|lifted|lowered|trimmed|set))\s+(?:by|at)\s+$"


@lru_cache(maxsize=256)
def _alias(alias: str) -> re.Pattern:
    return re.compile(r"(?<![\w&])" + re.escape(alias) + r"(?!\w)")


def match_tickers(text: str, shares: list[dict]) -> set[str]:
    """Shares named in the text: whole words, same capital letters, and not an ordinary phrase such as "shell company"."""
    text = text.replace("\u2019", "'")
    found = set()
    for s in shares:
        for a in s["aliases"]:
            if a in _NOT_WITH and re.search(_NOT_WITH[a], text):
                continue
            for m in _alias(a).finditer(text):
                if a in _NOT_AFTER and re.match(_NOT_AFTER[a], text[m.end():]):
                    continue
                if a in _NOT_BEFORE and re.search(_NOT_BEFORE[a], text[: m.start()]):
                    continue
                if s.get("category") == "banks" and (re.match(_BROKER_AFTER, text[m.end():]) or re.search(_BROKER_BEFORE, text[: m.start()])):
                    continue
                found.add(s["id"])
                break
    return found


WORLD, ECONOMY = "world", "economy"
_TOPICS = {k: re.compile(r"\b(?:" + v + r")\b", re.I) for k, v in {
    "ai_chips": r"semiconductors?|chipmakers?|chip(?: makers?| exports?| export controls| sales)|AI chips?|artificial intelligence|data cent(?:er|re)s?|GPUs?",
    "pharma": r"drugmakers?|drug (?:prices?|pricing|approvals?|trials?)|pharmaceuticals?|big pharma|vaccines?|FDA|weight[- ]loss drugs?|clinical trials?|NHS drug",
    "materials": r"copper|gold (?:price|prices|mine|mines|miners?)|iron ore|miners|mining|lithium|metals? (?:prices?|tariffs?)|rare earths?",
    "energy": r"oil (?:prices?|supply|output|exports?|tankers?|fields?|majors?|production|giants?)|crude|brent|opec\+?|natural gas|gas prices?|LNG|refiner(?:y|ies)|energy (?:prices?|crisis|supply)|windfall tax",
    "defence": r"defen[cs]e (?:spending|budgets?|contracts?|stocks?|firms?|contractors?|industry)|arms (?:sales?|deals?|exports?)|fighter jets?|missile defen[cs]e|NATO spending|warships?|submarines?",
    "banks": r"banks? (?:shares|stocks|profits?|capital|levy|regulation|rules)|banking (?:sector|rules|crisis)|lenders|investment banks?|bank stress tests?|net interest margins?",
    "consumer": r"retail sales|consumer (?:spending|confidence)|retailers?|e-commerce|online shopping|holiday sales",
    WORLD: r"sanctions?|tariffs?|trade war|ceasefire|invasion|invades?|missiles?|air ?strikes?|drone (?:strikes?|attacks?)|military|troops|war|blockade|export controls?|embargo|geopolitical|strait of hormuz|red sea|peace (?:talks|deal)",
    ECONOMY: r"interest rates?|rate (?:cuts?|hikes?|rises?|decision)|cuts rates|raises rates|holds rates|inflation|CPI|central banks?|federal reserve|the fed|bank of england|gilts?|treasury yields?|bond yields|GDP|unemployment|jobs report|payrolls|recession|FOMC",
}.items()}


def match_categories(text: str) -> set[str]:
    return {k for k, rx in _TOPICS.items() if rx.search(text)}


def credibility(domain: str | None, table: dict) -> float:
    host, tiers = host_of(domain), table.get("by_domain", {})
    while host:
        if host in tiers:
            return float(tiers[host])
        host = host.partition(".")[2]
    return float(table.get("unknown", 0.2))


# ---------- grouping copies ----------

_STOP = set("a an the of to in on for and or as at by with from is are was be its it that this after over amid says said say will has have new".split())
_UP = set("rise rises rose rising raise raises raised gain gains gained jump jumps jumped surge surges surged soar soars soared climb climbs up beat beats win wins won approve approves approved approval upgrade upgrades upgraded higher boost boosts boosted buy accept accepts increase increases increased profit".split())
_DOWN = set("fall falls fell falling cut cuts drop drops dropped slump slumps slumped plunge plunges plunged sink sinks sank down miss misses missed lose loses lost reject rejects rejected rejection downgrade downgrades downgraded lower slash slashes slashed sell decline declines declined decrease loss halt halts halted deny denies denied".split())
_NEGATIVE = {"no", "not", "never", "without", "wont", "isnt", "doesnt", "fails", "failed", "denies", "denied"}


def headline_tokens(title: str) -> frozenset[str]:
    t = title.replace("\u2019", "'")
    head, sep, tail = t.rpartition(" - ")
    if not sep:
        head, sep, tail = t.rpartition(" | ")
    if sep and len(tail.split()) <= 5 and len(head.split()) >= 4:
        t = head  # drop the publisher's name
    t = re.sub(r"'s\b|(?<=\d),(?=\d)", "", t.lower()).replace("'", "")
    return frozenset(w for w in re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", t) if w not in _STOP)


def same_event(a: frozenset[str], b: frozenset[str]) -> bool:
    """Near-identical headlines. Different numbers or opposite directions mean different claims, so they stay apart."""
    if a == b:
        return bool(a)
    common, only_a, only_b = a & b, a - b, b - a
    if len(common) < 4:
        return False
    if len(common) / len(a | b) < 0.65 and len(common) / min(len(a), len(b)) < 0.9:
        return False
    if any(w[0].isdigit() for w in only_a) and any(w[0].isdigit() for w in only_b):
        return False
    if (only_a & _UP and only_b & _DOWN) or (only_a & _DOWN and only_b & _UP):
        return False
    return not (only_a ^ only_b) & _NEGATIVE
