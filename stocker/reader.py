"""Reads headlines with written rules instead of an AI model, in well under a thousandth of a second each.

Every rule is a pattern for one kind of event and says which way it points for the company named. A headline that fits no rule
is left unscored: most headlines are opinion, shopping or side mentions, and saying nothing is the right answer for them.
The same headline always gets the same answer, and the answer names the rule, so a wrong one can be found and corrected."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

VERSION = "rules-1"
NO_RULE = "No rule for scored events fits this headline"
OPINION = "Opinion, advice or shopping, not a reported event"

# How much a kind of event tends to matter. Judgements on the same scale as the AI labels: small 0.1, medium 0.35, large 0.8.
SMALL, MEDIUM, LARGE = 0.1, 0.35, 0.8


@dataclass(frozen=True)
class Rule:
    name: str          # finishes the sentence "This looks like ..."
    event: str
    driver: str
    direction: float
    size: float
    pattern: re.Pattern


def _r(name, event, driver, direction, size, *patterns) -> Rule:
    return Rule(name, event, driver, direction, size, re.compile("|".join(f"(?:{p})" for p in patterns), re.I))


# In the patterns, @ is the company being judged and # is any other followed company in the headline.
_NOISE = re.compile(
    r"\?(?: |$)|\bis (?:it|now|@|#)\b.*\b(?:buy|sell)\b|\bhere(?:'s| is| are)\b|\bwhat (?:it means|to do|to know|happens|if)\b|\bhow (?:to|a|an|the|i|you|much)\b|\bif you(?:'d)? invest"
    r"|\bprediction\b|\bprice target\b|\bbetter buy\b|\bmillionaire\b|\bstocks? (?:that|to (?:buy|watch|sell)|picks?|i\b)|\bmy (?:favou?rites?|most|top)\b|\bi(?:'ve|'m| own| ditched| think)\b"
    r"|\b(?:podcast|opinion|op-?ed|explainer|newsletter|column|interview|obituary|horoscope|quiz|recipe|giveaway)\b|\breview:|\breview$|\bin review\b|\bthings to\b|\btop \d+\b|^\d+ (?!million|billion)"
    r"|\b(?:deals|discounts?|coupons?|clearance|boxing day|black friday|cyber monday|gift(?:s|ing)?|stocking|editor-picked|half[- ]price|freebie)\b|[$£€]\d[\d,.]* (?:on|at|off)\b|\d% off|\boff list\b"
    r"|\b(?:drops?|falls?|down) to (?:just |only |an? |its |the )?(?:[$£€]|all-time|record low|lowest|current)|\bdrops? .*[$£€][\d.]+\b"
    r"|\brating (?:upgrade|downgrade)\)|\b(?:bull|bear) case\b|\bbuy the dip\b|\bdividend (?:stocks?|income)\b|\bwatchlists?\b|\bstill my\b|\bretirees?\b", re.I)

# Checked in order, and the first that fits decides. The most telling and least ambiguous come first.
_COMPANY = (
    _r("a court or regulator siding with the company", "regulation_legal", "risk", 0.5, SMALL,
       r"\b(?:win|victory|boost|relief) for @", r"@(?:, #)* wins? (?:\w+ ){0,4}(?:appeal|dismissal|case|lawsuit|ruling|court|block|injunction|battle|fight)\b",
       r"\b(?:judge|court|jury)\b.*\b(?:dismiss\w*|tosses|throws out|narrows|clears|sides with|rejects)\b.*\b(?:lawsuit|case|claims?|suit)\b.*@", r"\b(?:lawsuit|case|probe|suit|investigation)\b.*@.*\b(?:dismissed|dropped|closed|thrown out)\b",
       r"\bplaintiffs can(?:'t|not)\b", r"@.*\b(?:cleared of|acquitted|wins court)\b", r"\b(?:drops|closes|ends) (?:\w+ ){0,3}(?:probe|investigation|case|lawsuit) (?:into|of|against) @"),
    _r("an official approval", "product", "revenue", 0.5, MEDIUM,
       r"@.*\b(?:wins?|gets?|receives?|secures?|gains?|granted|lands)\b (?:[\w.-]+ ){0,5}(?:approval|clearance|green light|authori[sz]ation|nod)\b",
       r"@: .*\bapproves?\b", r"\b(?:fda|ema|mhra|european commission|eu regulators?|eu|nice)\b (?:\w+ )?(?:approves?|clears?|backs|authori[sz]es) (?!.*\b(?:rival|competitor|compet\w+|challeng\w+)\b)[^@]{0,30}@"),
    _r("a rival's success", "product", "revenue", -0.5, SMALL,
       r"\b(?:approv\w+|nod|launch\w*|wins?|unveils?)\b.*\b(?:rival(?:s|ling)? (?:to|for|of)?|challeng(?:es?|ing)|competitor to|to rival|threat to|taking on|takes on)\b[^,]*@", r"\b(?:loses? out to|overtak\w+|leapfrog\w*) @"),
    _r("a refusal or setback with a regulator", "regulation_legal", "revenue", -0.5, MEDIUM,
       r"\b(?:fda|ema|mhra|cma|ftc|eu|regulators?|commission)\b.*\b(?:rejects?|refus\w+|blocks?|declines? to approve|delays?)\b.*@", r"@.*\b(?:rejected|refused|blocked) by\b"),
    _r("a failed trial of a medicine", "product", "revenue", -0.5, MEDIUM, r"@.*\b(?:trial|study|drug|vaccine|treatment)\b.*\b(?:fail\w*|miss\w*|halt\w*|pause\w*|discontinu\w*|safety concern)\b", r"@.*\b(?:halts?|ends?|scraps?|drops?|pauses?) (?:\w+ ){0,4}(?:trial|study|drug)\b"),
    _r("a successful trial of a medicine", "product", "revenue", 0.5, MEDIUM, r"@.*\b(?:drug|pill|vaccine|treatment|therapy|jab|trial|study)\b.*\b(?:beats?|met|meets|succe\w+|superior|positive|reduc\w+|cuts? risk|effective)\b(?! if)(?<!demonstrate if)", r"\bpositive (?:results|data)\b.*@"),
    _r("a credit rating cut", "earnings", "risk", -0.5, MEDIUM, r"\b(?:s&p|moody'?s|fitch)\b.*\b(?:cuts?|downgrad\w+|lowers?|negative)\b.*@", r"@.*\b(?:s&p|moody'?s|fitch|credit rating)\b.*\b(?:cuts?|downgrad\w+|lower\w*|junk)\b"),
    _r("a credit rating rise", "earnings", "risk", 0.5, SMALL, r"\b(?:s&p|moody'?s|fitch)\b.*\b(?:upgrades?|raises?|lifts?)\b.*@"),
    _r("results or guidance worse than expected", "earnings", "revenue", -0.5, LARGE,
       r"@.*\b(?:profit warning|miss(?:es|ed) (?:\w+ ){0,3}(?:estimates?|expectations?|forecasts?|targets?))", r"@.*\b(?:cuts?|lowers?|slashes|trims|withdraws?|scraps)\b (?:\w+ |-){0,4}(?:guidance|outlook|forecasts?|dividend|targets?)\b",
       r"@.*\b(?:profits?|revenues?|earnings|sales|deliveries|shipments|orders)\b (?:\w+ ){0,3}\b(?:falls?|drops?|slumps?|plunges?|declines?|sinks?|tumbles?|slid\w*|halves|shrinks?)\b", r"\b(?:profit|sales|revenue) warning\b.*@", r"@.*\bforecasts? (?:falls|cut|lowered|slashed)\b"),
    _r("results or guidance better than expected", "earnings", "revenue", 0.5, LARGE,
       r"@.*\b(?:beats?|tops?|exceeds?|smash\w*) (?:\w+ ){0,3}(?:estimates?|expectations?|forecasts?)\b", r"@.*\b(?:raises?|lifts?|hikes?|boosts?|upgrades?) (?:\w+ |-){0,4}(?:guidance|outlook|forecasts?|dividend|profit)\b",
       r"@.*\brecord (?:\w+ ){0,2}(?:profits?|revenues?|earnings|sales|quarter|deliveries)\b", r"@.*\b(?:profits?|revenues?|earnings|sales|deliveries|shipments|orders|cloud|azure)\b (?:\w+ ){0,3}\b(?:rises?|jumps?|surges?|soars?|climbs?|grows?|growth|doubles?|accelerat\w+)\b"),
    _r("shares bought back or a bigger dividend", "funding_dividend", "share_count", 0.5, SMALL, r"@.*\b(?:announces?|launch\w*|starts?|extends?|new|begins|approves|authori[sz]es)\b.*\b(?:buy-?backs?|repurchase|special dividend)\b"),
    _r("fewer buybacks or new shares being sold", "funding_dividend", "share_count", -0.5, SMALL, r"\bbuy-?backs?\b.*@.*\bzero\b", r"@.*\b(?:halts?|pauses?|suspends?|stops?|scraps?|cuts?|ends?)\b.*\bbuy-?backs?\b", r"@.*\b(?:rights issue|share sale|share placing|sells? new shares|dilut\w+)\b"),
    _r("the end of a planned deal", "merger", "revenue", -0.5, SMALL, r"@.*\b(?:deal|sale|takeover|merger|acquisition)\b.*\b(?:delay\w*|collaps\w*|falls? through|scrapped|blocked|abandon\w*|suspend\w*|called off)\b", r"\b(?:delay\w*|blocks?|halts?|suspends?)\b.*@.*\b(?:deal|sale|takeover|merger)\b", r"\bcourt\b.*\bdelays?\b.*@"),
    _r("trade limits easing", "sanctions_tariffs", "revenue", 0.5, SMALL, r"\b(?:extend\w*|agree\w*|sign\w*)\b.*\btrade (?:agreement|truce|deal)\b.*@", r"\b(?:lifts?|eases?|relax\w*|loosens?|scraps?|veto)\b.*\b(?:export|chip|tariff|ban|curbs?)\b.*@", r"@.*\b(?:cleared|allowed|licen[cs]e|approval) to (?:sell|export|ship)\b"),
    _r("trade or export limits on its products", "sanctions_tariffs", "revenue", -0.5, MEDIUM,
       r"\b(?:export|chip|smuggling)s?\b.*\b(?:bills?|curbs?|controls?|restrictions?|ban|bar|crack ?down|limits?|package)\b.*@", r"@.*\b(?:export|chip|smuggling)s?\b.*\b(?:bills?|curbs?|controls?|restrictions?|ban|bar|crack ?down|limits?|package)\b",
       r"\bcurb\w* (?:foreign )?access\b.*@", r"\btariffs?\b.*\bon\b.*@", r"@.*\bchina (?:troubles|ban|curbs?)\b", r"\bcrack down on (?:chip )?smuggling\b.*@", r"\btrack exported .*chips\b.*@"),
    _r("a ban or an order against the company", "regulation_legal", "revenue", -0.5, MEDIUM,
       r"@.*\b(?:ban(?:s|ned)?|barred|prohibited|halt(?:ed)? sales)\b", r"\b(?:bans?|orders?|forces?|tells?|blocks?|bars?|summons?|fines?|sues?)\b (?:\w+ ){0,3}@", r"@ (?:is |was )?(?:ordered|forced|fined|told|summoned|barred)\b", r"@.*\b(?:fined|fine of|penalty|penalties)\b", r"\bfee caps?\b"),
    _r("a new lawsuit or a lost case", "regulation_legal", "risk", -0.5, SMALL,
       r"\bsu(?:es|ed|ing)\b (?:\w+ ){0,3}@", r"@.*\b(?:sued|indicted|prosecuted)\b", r"\b(?:lawsuit|class action|suit|legal action)\b.*\b(?:against|targets?|accus\w+|over)\b.*@", r"@.*\b(?:faces?|hit with|loses)\b.*\b(?:lawsuit|class action|suit|claims?|case|appeal|trial)\b", r"\barbitrators? award\w*\b", r"\btook on @",
       r"@.*\b(?:tax|gst|vat|duty) (?:demand|bill)\b"),
    _r("an official investigation or political pressure", "regulation_legal", "risk", -0.5, SMALL,
       r"\b(?:probes?|investigat\w+|inquir(?:y|ies)|antitrust|scrutiny|subpoena\w*|raid\w*|crisis team|scandal|whistleblower|prosecute[sd]?|prosecution|summon\w*|takedowns?)\b.*@", r"@.*\b(?:probes?|investigat\w+|inquir(?:y|ies)|antitrust|scrutiny|subpoena\w*|raid\w*|crisis team|scandal|whistleblower|prosecute[sd]?|prosecution|summon\w*|takedowns?|unfair edge)\b",
       r"\bgovernment wants answers\b", r"\b(?:drones?|missiles?|weapons?)\b.*\b(?:contain\w*|found|using)\b.*@", r"@.*\bfound in\b.*\b(?:drones?|missiles?|weapons?)\b", r"\b(?:shareholders?|investors?)\b.*\b(?:push|revolt|coming for|demand|against)\b.*\b(?:board|directors|accountability)\b", r"@.*\b(?:shareholders?|investors?)\b.*\b(?:push|revolt|coming for|demand)\b"),
    _r("a recall, outage or stoppage", "product", "revenue", -0.5, SMALL,
       r"@.*\b(?:recalls?|recalled|outage|halts? (?:production|output|operations)|shut ?down|shuts? (?:down|plant|factory|refinery)|end(?:s|ing)? production|to end production|strike action|walkouts?|explosion|oil spill|glut|plummet\w*|defects?)\b", r"\b(?:recalls?|outage|strike|shutdown|explosion|disrupts)\b(?!.*\b(?:sold|bought|listed) (?:on|at|by|from) @).*@", r"\bglut\b"),
    _r("an order or contract won", "product", "revenue", 0.5, SMALL,
       r"@.*\b(?:wins?|win|secures?|lands?|awarded|receives?|bags?|clinch\w*|gets?)\b.*\b(?:contracts?|orders?|commitments?|cargo|modifications?|tender|bid)\b", r"\b(?:contract|order)\b.*\b(?:awarded|goes) to @", r"\b(?:orders?|buys?|committed to buy|to buy)\b.*\b@(?:'s)? .*\b(?:chips|jets|aircraft|missiles|engines|systems)\b",
       r"@.*\b(?:to provide|to supply|will supply|to build|to establish)\b.*\b(?:support|for|complex|plant|at)\b", r"\bcommitted to buy\b.*@", r"\bhands? @ .*\bopportunity\b"),
    _r("a new partnership or agreement", "product", "revenue", 0.5, SMALL,
       r"@.*\b(?:strikes?|signs?|inks?|agrees?|seals?)\b (?:[\w$£.-]+ ){0,6}(?:deal|agreement|pact|partnership|terms|contract)\b", r"@.*\b(?:partners? with|partnership with|teams up|collaborat\w+|expand \w+ (?:\w+ )?collaboration)\b", r"@ (?:,|and) .*\b(?:sign|expand|agree|partner)\b", r"@.*\bto explore\b.*\b(?:oil|gas|blocks)\b", r"\bopens? (?:its )?platform\b"),
    _r("a launch, first sale or expansion", "product", "revenue", 0.5, SMALL,
       r"@.*\b(?:first (?:\w+ ){0,4}(?:deliver\w+|customer|sale|arrives?)|deliver\w* (?:\w+ ){0,3}first|full production|enters? production|starts? production|begins? production|completes? first)\b", r"\bfirst (?:\w+ ){0,2}@.*\b(?:arrives?|delivered|delivers)\b", r"@.*(?<!gets )\b(?:accelerates|expands?|expanding|to invest)\b", r"@.*\b(?:launch\w*|rolls? out|kick ?starts?)\b.*\b(?:service|program(?:me)?|delivery)\b", r"@.*\brapid adoption\b"),
    _r("a broker or analyst raising its rating", "sector", "risk", 0.5, SMALL, r"\b(?:raises?|upgrad\w+|lifts?)\b (?:\w+ )?@ (?:\w+ )?(?:rating|to (?:buy|outperform|overweight))\b", r"@.*\bupgraded (?:to|by)\b"),
    _r("a broker or analyst cutting its rating", "sector", "risk", -0.5, SMALL, r"\b(?:cuts?|downgrad\w+|lowers?)\b (?:\w+ )?@ (?:\w+ )?(?:rating|to (?:sell|hold|neutral|underweight|underperform))\b", r"@.*\bdowngraded (?:to|by)\b"),
)

_MILITARY = r"(?:missiles?|air ?strikes?|drones?|troops|invasion|invad\w+|shelling|bomb\w*|war|military|navy|tanker|fighter jets?|strikes?|attacks?|offensive)"
_WORLD = (
    _r("a truce breaking down", "conflict", "risk", -0.5, SMALL, r"\b(?:ceasefire|truce|peace)\b.*\b(?:violat\w+|marred|collaps\w+|broken|breaks down|rejects?|fails?)\b", r"\b(?:attack|missiles?|strikes?)\b.*\b(?:before|despite|hours before|breaks?)\b.*\b(?:ceasefire|truce)\b"),
    _r("a truce or easing tension", "conflict", "risk", 0.5, SMALL, r"\b(?:ceasefire|truce|peace (?:deal|agreement))\b.*\b(?:begins?|goes into effect|agreed|holds?|signed|extended|starts?|takes effect|chance)\b(?!.*\b(?:amid|attack|missile)\b)", r"\bagrees? (?:to )?(?:a )?(?:ceasefire|truce)\b", r"\beas(?:es|ing)\b.*\b(?:war|tensions?|conflict)\b"),
    _r("trade limits easing", "sanctions_tariffs", "revenue", 0.5, SMALL, r"\b(?:extends?|extension|extended|agree\w*|sign\w*)\b.*\btrade (?:agreement|truce|deal)\b", r"\btrade (?:truce|agreement|deal)\b.*\b(?:extension|extended|signed|agreed)\b", r"\b(?:lifts?|eases?|relax\w*|scraps?|cuts?|willingness to veto|to veto|vetoes)\b.*\b(?:sanctions?|tariffs?|export (?:controls?|curbs?|bans?))\b"),
    _r("new trade or export limits", "sanctions_tariffs", "revenue", -0.5, MEDIUM,
       r"\b(?:sign\w*|pass\w*|approv\w*|impos\w*|tighten\w*|adopts?|restrict\w*|bans?|bars?|new|threat\w*|escalat\w*|not veto|warns?|calls|eyes)\b.*\b(?:export (?:controls?|curbs?|bans?|restrictions?)|sanctions?|tariffs?|chip (?:bill|curbs?|war|exports?)|ai chips?|chip export \w+)\b",
       r"\b(?:export (?:controls?|curbs?|bans?|restrictions?)|sanctions?|tariffs?|chip (?:bill|curbs?|war|export)|chip export \w+)\b.*\b(?:sign\w*|pass\w*|approv\w*|impos\w*|heads? to|retaliat\w*|countermeasures?|threat\w*|bill|weaponis\w*)\b"),
    _r("fighting or a military threat", "conflict", "risk", -0.5, SMALL,
       r"\b(?:kill\w*|hits?|hit by|strikes?|shoots? down|unleash\w*|launch\w*|condemn\w*|claims?|braces? for|weighs?|ramps? up|escalat\w*|declares?)\b.*\b" + _MILITARY + r"\b", r"\b" + _MILITARY + r"\b.*\b(?:kills?|killed|hits?|escalat\w*|tensions? (?:mount|rise|escalate)|unleash\w*|on kyiv|in retaliation)\b"),
    _r("less oil or gas being supplied", "energy_supply", "revenue", -0.5, SMALL, r"\b(?:opec\+?|saudi\w*|russia\w*|iran\w*|strait of hormuz)\b.*\b(?:cuts?|halts?|blocks?|clos\w+)\b.*\b(?:output|production|exports?|oil|hormuz)\b"),
)
_NOT_WORLD = re.compile(r"\bhistory\b|\btoday in\b|\bin dates\b|\bveterans?\b|\bimmigration\b|\bdeport\w*|\bICE\b|\bbest\b|\bmovie\b|\bfilm\b|\bprediction market|\bcould\b|\bprobe finds\b|\bchildren\b|\bhandbook\b|\breluctan\w*|\brelief for\b|\bcabinet\b|\bcautious\b", re.I)

_OIL_UP = _r("a higher oil or gas price", "sector", "revenue", 0.5, SMALL, r"\b(?:oil|brent|crude|gas)\b(?: oil| prices?| futures)*\b (?:\w+ ){0,2}(?:surges?|rises?|jumps?|climbs?|soars?|rall(?:y|ies)|gains?|spikes?)\b")
_OIL_DOWN = _r("a lower oil or gas price", "sector", "revenue", -0.5, SMALL, r"\b(?:oil|brent|crude|gas)\b(?: oil| prices?| futures)*\b (?:\w+ ){0,2}(?:falls?|slips?|drops?|slides?|sinks?|slumps?|dips?|near \S+ low|tumbles?|plunges?)\b", r"\b(?:pullback|fall|drop|slide) (?:by|in) (?:oil|crude)\b")
_SECTOR = {
    "energy": (_OIL_DOWN, _OIL_UP),
    "consumer": (_r("weaker consumer spending", "sector", "revenue", -0.5, SMALL, r"\bconsumer (?:confidence|spending)\b (?:\w+ ){0,2}(?:falls?|retreat\w*|drops?|slumps?|weak\w*|cautious|slows?|slips?)\b", r"\b(?:cautious|weak|falling) consumer (?:spending|confidence)\b", r"\bfails? to deliver\b.*\bretailers?\b", r"\bretail sales\b.*\b(?:falls?|drops?|slump\w*|miss\w*)\b"),
                 _r("stronger consumer spending", "sector", "revenue", 0.5, SMALL, r"\bconsumer (?:confidence|spending)\b (?:\w+ ){0,2}(?:rises?|jumps?|climbs?|improves?|rebounds?)\b", r"\bretail sales\b.*\b(?:rises?|jumps?|beat|surge|grow)\b")),
    "defence": (_r("more defence spending", "sector", "revenue", 0.5, SMALL, r"\b(?:record|raises?|boosts?|approves?|increases?|ramp\w*)\b.*\bdefen[cs]e (?:budget|spending)\b", r"\bdefen[cs]e (?:budget|spending)\b.*\b(?:record|rises?|jumps?|increase|boost)\b"),
                _r("less defence spending", "sector", "revenue", -0.5, SMALL, r"\b(?:cuts?|slash\w*|reduc\w*)\b.*\bdefen[cs]e (?:budget|spending)\b")),
    "pharma": (_r("pressure on drug prices", "sector", "revenue", -0.5, SMALL, r"\b(?:cuts?|caps?|lower|slash\w*|limits?)\b.*\bdrug pric(?:es|ing)\b"),),
    "banks": (_r("a new tax or tighter rules on banks", "sector", "margin", -0.5, SMALL, r"\b(?:raises?|new|higher|impos\w*|tighten\w*)\b.*\bbank(?:ing)? (?:levy|tax|capital|rules)\b"),
              _r("looser rules on banks", "sector", "margin", 0.5, SMALL, r"\b(?:cuts?|eases?|relax\w*|loosens?|scraps?)\b.*\bbank(?:ing)? (?:levy|tax|capital|rules)\b")),
    "utilities": (_r("a cut to what networks or suppliers may charge", "sector", "revenue", -0.5, SMALL, r"\b(?:cuts?|lowers?|slash\w*)\b.*\b(?:price cap|allowed returns?)\b"),),
}
_DENIAL = re.compile(r"\b(?:denies|denied|no plans? to|rumou?rs?|reportedly|may|might|considers?|weighs?|in talks|could)\b", re.I)
_MONEY = re.compile(r"[$£€]\s?(\d[\d,.]*)\s*(bn|billion|b\b|trillion|tn)", re.I)


@lru_cache(maxsize=2048)
def _names(aliases: tuple[str, ...]) -> re.Pattern:
    return re.compile(r"(?<![\w&])(?:" + "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True)) + r")(?!\w)")


def _mark(text: str, me: str, shares: dict[str, tuple[str, ...]]) -> str:
    for t, aliases in shares.items():
        text = _names(aliases).sub("@" if t == me else "#", text)
    return re.sub(r"@(?: \w+)? ?\((?:NYSE|NASDAQ|LSE|LON)?:? ?[A-Z.]{1,5}\)", "@", text)


def _clean(title: str) -> str:
    """Without the publisher's name at the end."""
    title = title.replace("\u2019", "'").replace("\u2018", "'").strip()
    head, sep, tail = title.rpartition(" | ")
    if sep and len(head.split()) >= 4:
        title = head
    head, sep, tail = title.rpartition(" - ")
    if not sep:
        head, sep, tail = title.rpartition(" \u2013 ")
    return head if sep and len(tail.split()) <= 5 and len(head.split()) >= 4 else title


def _sentences(text: str) -> list[str]:
    """Opinion is often a second sentence after real news, so each sentence is judged by itself."""
    return re.split(r"(?<=[a-z\d)'\"][.!?])\s+(?=[A-Z\"'@#])", text)


def _label(rule: Rule, tickers: list[str], category: str | None, title: str, *, reason: str) -> dict:
    size = rule.size
    if size == SMALL and rule.direction and _MONEY.search(title):
        size = MEDIUM  # a sum in billions is named
    return {"event_type": rule.event, "category": category or "none", "tickers": tickers, "direction": rule.direction, "relevance": 1.0,
            "novelty": 0.5 if _DENIAL.search(title) else 1.0, "materiality": size, "driver": rule.driver, "reason": reason, "evidence_quote": title}


_FILINGS = (
    _r("a warning that earlier accounts can no longer be relied on", "earnings", "risk", -1.0, LARGE, r"can no longer be relied on"),
    _r("bankruptcy or receivership", "earnings", "risk", -1.0, LARGE, r"entered bankruptcy"),
    _r("a possible loss of its stock exchange listing", "regulation_legal", "risk", -0.5, MEDIUM, r"may lose a stock exchange listing"),
    _r("a serious cybersecurity incident", "product", "risk", -0.5, MEDIUM, r"serious cybersecurity incident"),
    _r("a write-down of its assets", "earnings", "margin", -0.5, MEDIUM, r"wrote down the value of assets"),
    _r("a debt falling due early", "funding_dividend", "risk", -0.5, MEDIUM, r"brings a debt repayment forward"),
)
FILING = "A filing notice does not say what is in the document"


def filing(title: str, tickers: set[str], categories: set[str], shares: dict, names: dict[str, str]) -> tuple[dict | None, str | None]:
    """A company filing, by the numbered items the company itself ticked. Most say that something happened, not whether it was good."""
    rule = next((r for r in _FILINGS if r.pattern.search(title)), None)
    if not rule or not tickers:
        return None, FILING
    who = " and ".join(names.get(t, t) for t in sorted(tickers))
    return _label(rule, sorted(tickers), None, title, reason=f"The filing's item number reports {rule.name}, which is usually bad for {who}."), None


def company(title: str, ticker: str, shares: dict[str, tuple[str, ...]]) -> Rule | None:
    """The rule this headline fits for one company it names."""
    text = " ".join(x for x in _sentences(_mark(_clean(title), ticker, shares)) if not _NOISE.search(x))
    return next((r for r in _COMPANY if r.pattern.search(text)), None) if "@" in text else None


def wider(title: str, categories: set[str]) -> tuple[Rule, str | None] | None:
    """The rule a headline naming no followed company fits, and its industry when it is about one."""
    parts = [x for x in _sentences(_clean(title)) if not _NOISE.search(x)]
    text = " ".join(parts)
    world = " ".join(x for x in parts if not _NOT_WORLD.search(x))
    if world and (categories & {"world", "ai_chips", "materials", "energy", "defence"}):
        for r in _WORLD:
            if r.pattern.search(world):
                return r, None
    for c in sorted(categories & set(_SECTOR)):
        for r in _SECTOR[c]:
            if r.pattern.search(text):
                return r, c
    return None


def read(title: str, tickers: set[str], categories: set[str], shares: dict[str, tuple[str, ...]], names: dict[str, str]) -> tuple[dict | None, str | None]:
    """A label in the same form as the AI's, or None and the reason. One direction is kept for each story, so when it is good for one
    company named and bad for another, the label covers the side with more companies, or the first named."""
    title_in, mine = _clean(title), sorted(tickers & set(shares))
    if not mine:
        got = wider(title, categories)
        if not got:
            return None, OPINION if _NOISE.search(title_in) else NO_RULE
        rule, cat = got
        return _label(rule, [], cat, title_in, reason=f"The headline looks like {rule.name}."), None
    found = {t: r for t in mine if (r := company(title, t, shares))}
    if not found:
        return None, OPINION if _NOISE.search(title_in) else NO_RULE
    first = lambda t: min((m.start() for m in [_names(shares[t]).search(title_in)] if m), default=999)  # noqa: E731
    lead = min(found, key=lambda t: (-sum((r.direction > 0) == (found[t].direction > 0) for r in found.values()), first(t)))
    rule = found[lead]
    same = [t for t in found if (found[t].direction > 0) == (rule.direction > 0)]
    who = " and ".join(names.get(t, t) for t in same)
    way = "good" if rule.direction > 0 else "bad"
    return _label(rule, same, None, title_in, reason=f"The headline looks like {rule.name}, which is usually {way} for {who}."), None
