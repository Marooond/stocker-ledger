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
    "Meta": r"[\s-]*(?i:analy[sz]\w+|physic\w+|data|descriptions?|tags?|games?|narratives?|cognition|commentary)\b",
    "Apple": r"[\s-]+(?i:tv|pies?|cider|juice|orchards?|trees?|crops?|farm(?:s|ers?|ing)?|picking|harvests?|growers?|sauce|blossoms?|valley|crumble|martin|varieties)\b",
    "Intel": r"\s+(?i:agenc(?:y|ies)|officials?|chiefs?|communit(?:y|ies)|reports?|officers?|sharing|sources?|brief(?:ing)?s?|assessments?|services?|committee|panel|operations?|analysts?|directorate|gathering|inputs?|failures?|headquarters|hq|wing|bureau|leaks?|dossier)\b",
    "Tesla": r"\s+(?i:coils?|valves?|scans?|mri|magnets?|tower|museum)\b",
    "RTX": r"\s*(?:\d|(?i:pro|spark|graphics|gpus?|laptops?|powered|ai pcs?)\b)",  # Nvidia's graphics cards
    "Barclays": r"\s+(?i:cent(?:er|re)|arena|women's|wsl|premier league|championships?|scottish open|dubai)\b",
    "Bank of America": r"\s+(?i:stadium|plaza|tower|chicago marathon|arena|cent(?:er|re))\b",
    "Lloyds": r"\s+(?i:pharmac(?:y|ies)|metals|register|list|building|auctions?)\b",
    "Rolls-Royce": r"\s+(?i:cars?|motor cars|motor|phantom|ghosts?|cullinan|spectre|wraith|dawn|silver|corniche|limousines?|suvs?|sedans?|convertible|owners?)\b",
    "Walmart": r"\s+(?i:parking lot|shoot(?:ing|er)|car ?park|robbery|shoplift\w+|arrest|stabbing|amp)\b",
    "Tesco": r"\s+(?i:car ?park|shoplift\w+|robbery|stabbing)\b",
    "Merck": r",?\s+KGaA\b",  # a separate German company
    "British Gas": r"\s+(?i:field|works)\b",
    # Named stadiums, events and places.
    **dict.fromkeys(("MetLife", "Raymond James", "Truist", "M&T Bank", "Capital One", "Xcel Energy", "Globe Life", "T-Mobile", "AT&T", "CenterPoint Energy", "Oracle", "Dollar General",
                     "State Street", "PNC Bank", "American Express", "Mastercard", "AIG", "Northern Trust", "Charles Schwab", "Schwab", "FedEx", "Synchrony", "Public Storage", "PNC", "PPG", "Intuit"),
                    r"\s+(?i:stadium|arena|field|park|cent(?:er|re)|cup|open|championships?|classic|challenge|coliseum|dome|pavilion|theat(?:er|re)|hall|music|plaza|tower|building|women's|bowl|400|500)\b"),
    "Berkshire Hathaway": r"\s+(?i:homeservices|home services|realty|starck)\b",
    "Coca-Cola": r"\s+(?i:stadium|arena|field|park|cent(?:er|re)|cup|classic|roxy|music|600|consolidated|bottling|europacific|hbc|hellenic|femsa|icecek|\u0130\u00e7ecek|beverages|bottlers|can|bottle|recipe|truck|trucks|christmas)\b",
    "S&P Global": r"\s+(?i:ratings|market intelligence|commodity|commodities|mobility|platts|energy|pmi|flash|manufacturing|services|composite|us|uk|eurozone|canada|australia|india)\b",
    "Everest Group": r"(?:'s)?\s+(?i:peak|names|recogni[sz]es|report|matrix|research|analyst)\b",
    "Hormel": r"\s+(?i:chili|girls|institute|historic)\b",
    "Nike": r"\s+(?i:missiles?|ajax|hercules|dunks?|air|sneakers?|shoes?|trainers|pro|tech fleece|vomero|pegasus|outlet|hoodies?)\b",
    "Starbucks": r"\s+(?i:near me|holiday hours|tumblers?|cups?)\b",
    "Dell Technologies": r"\s+(?i:match play|championship)\b",
    "Uber": r"\s+(?i:drivers? (?:charged|accused|killed|shot|arrested|assaulted|attacked)|cool|rich|passenger)\b",
    "UPS": r"\s+(?i:and downs|systems?|batter(?:y|ies)|power|market|backup)\b",
    "Aon": r"\s+(?i:center|centre|next|open|swing)\b",
    "Southern California Edison": r"\s+(?i:outage map)\b",
    "International Paper": r"\s+(?i:machine|size)\b",
    "Realty Income": r"\s+(?i:tax)\b",
    "DuPont": r"\s+(?i:circle|registry|forest|highway|hospital|manual|road|street)\b",
    "Schwab": r"\s+(?i:foundation|report|us dividend|u\.s\. dividend|short-term|international)\b",
    "Vistra": r"\s+(?i:communications)\b",
    "Deere": r"\s+(?i:park|run|classic)\b",
    "Caterpillar": r"\s+(?i:club|fungus|outbreak|invasion|infestation)\b",
}
_NOT_BEFORE = {
    "AMD": r"\d[\d,.]*\s*(?i:million|billion|bn|mn|m)?\s+$",  # Armenian drams
    "Shell": r"(?i:mortal|taco|egg|turtle|sea|tortoise|mortar|artillery|tank|bomb|outer|hard|soft|empty|clam|snail|crab|nut)[\s-]+$",
    "BP": r"(?i:high|low|systolic|diastolic|your)\s+$",
    "Apple": r"(?i:big|fiona|adam's|candy|toffee|custard|kashmiri?|washington)[\s-]+$",
    "Intel": r"(?i:military|army|naval|cia|us|u\.s\.|israeli|russian|ukrainian|iranian|pakistani?|indian|british|foreign|police|criminal|defen[cs]e|national|threat|secret|western|chinese|spy|human)\s+$",
    "Tesla": r"(?i:nikola|\d)[\s-]*$",
    "Chevron": r"(?i:gold|striped|sergeant's)\s+$",
    "Caterpillar": r"(?i:hungry|woolly|moth|butterfly)\s+$",
    "Target": r"(?i:price|sales|profit|prime|moving|easy|soft|key|main|on|off)\s+$",
    "3M": r"[$\u00a3\u20ac\u20b9]\s*$",
    "Ford": r"(?i:harrison|doug|premier|gerald|betty|tom|rob|henry|christine|blasey|glenn|faith|john|steven|president|mr\.?|ont\.|ontario's|trevor|carl|mike|kyle|scott)\s+$",
    "Abbott": r"(?i:greg|governor|gov\.?|tony|diane|texas|sean|josh|jim)\s+$",
    "Hilton": r"(?i:paris|perez|nicky|tyler|kathy|t\.?y\.?)\s+$",
    "Schwab": r"(?i:klaus|kyle|dr\.?)\s+$",
    "UPS": r"(?i:push|pull|sit|start|follow|line|pop|top|back|break|hook)[\s-]+$",
    "Carrier": r"(?i:aircraft|flag|mail|letter|air|wireless|national|insurance|bulk|cargo|troop|personnel|baby|low-cost|budget|major|telecom)\s+$",
    "Block": r"[\w'\u2019-]\s+$",  # only at the start of a headline or after punctuation
    "Visa": r"(?i:h-1b|student|work|tourist|golden|travel|free|gold card|entry|skilled|immigrant|h1b|schengen|transit|u\.?s\.?|new|for|uk|family|spouse)\s+$",
    "Eaton": r"(?i:the|after|in)\s+$",
    "Best Buy": r"(?i:the|a|our|\d)\s+$",
}
_LOCAL = (r"(?i)\b(?:police|killed|murder\w*|stabb\w+|shot|gunman|arrest\w*|accused|pedestrian|shoplift\w*|robb\w+|dies|(?:car|fatal|deadly) crash|sentenced|pleads|jailed)\b"
          r"|\b(?:opening|closing|christmas|holiday) (?:times|hours)\b|\bopen on\b"
          r"|\b(?:thefts?|thief|assault\w*|yellow sticker|donat\w+)\b|\b(?:hours|clos\w+) (?:on|for) (?:christmas|new year)|\bstores? (?:are )?(?:open|clos\w+)\b")
_NOT_WITH = {"BP": r"(?i)blood pressure|hypertension|mmhg", "AMD": r"(?i)macular|\bwet AMD|\bdry AMD|retina|eye disease",
             "RTX": r"(?i)geforce|nvidia|graphics card|gaming (?:laptop|pc)",
             "Merck": r"(?i)KGaA|Darmstadt",
             "Rolls-Royce": r"(?i)\bBMW\b|bentley|lamborghini|ferrari|wedding|chauffeur|vintage|luxury car|car collection|goodwood|police|stealing|stolen|driver|wheels|(?:car|fatal|deadly) crash|rapper|supercar",
             "Rolls Royce": r"(?i)\bBMW\b|bentley|lamborghini|ferrari|wedding|chauffeur|vintage|luxury car|car collection|goodwood|police|stealing|stolen|driver|wheels|(?:car|fatal|deadly) crash|rapper|supercar|\b(?:phantom|ghost|cullinan|spectre)\b",
             # Other countries also call their power network the national grid.
             "National Grid": r"(?i)nigeria|kenya|ghana|uganda|zambia|zimbabwe|tanzania|malawi|bangladesh|sri lanka|pakistan|\bindia|nepal|philippines|vietnam|cuba|lebanon|iraq|jamaica|guyana|ethiopia|cameroon|south africa|eskom|\bTCN\b|\bKPLC\b|\bNGCP\b|ukrain|malaysia|indonesia|australia|spain|disco?s\b",
             # Supermarkets are also where things happen that have nothing to do with the company.
             **dict.fromkeys(("Walmart", "Home Depot", "Costco", "Target", "Lowe's", "Kroger", "CVS", "Dollar General", "Dollar Tree", "Starbucks", "McDonald's", "Marriott", "Hilton", "Best Buy", "AutoZone", "Uber",
                              "Airbnb", "Valero", "FedEx", "UPS", "T-Mobile", "Verizon", "Chipotle", "Domino's", "Tractor Supply", "Capital One", "Truist", "Fifth Third", "KeyBank", "Regions Bank", "PNC Bank",
                              "M&T Bank", "Public Storage", "Extra Space Storage", "DoorDash", "O'Reilly Auto Parts", "Ulta Beauty", "Ross Stores", "Phillips 66", "Huntington Bank", "Rocket Mortgage"), _LOCAL),
             "Eaton": r"(?i)\bfires?\b|wildfire|altadena|rebuild", "Nike": r"(?i)\b(?:sneaker|colou?rway|release date|restock)s?\b",
             "Oracle": r"(?i)philosoph|delphi|of omaha|prophe[ct]|\bpoet|tarot|astrolog",
             "FICO": r"(?i)\bscores?\b", "UPS": r"(?i)uninterruptible|data cent(?:er|re)",
             "Schwab": r"(?i)world economic forum|\bWEF\b|\bdavos\b|\betfs?\b|\bSCHD\b", "Invesco": r"(?i)\betfs?\b|\bfund\b|\bQQQ\b|\btrust\b",
             "BlackRock": r"(?i)\bishares\b", "Franklin Templeton": r"(?i)\betfs?\b|\bfund\b",
             "SSE": r"(?i)shanghai|shenzhen|composite|\bSSE \d|china|chinese|beijing|server-sent|colombo"}

# A bank or a fund giving its opinion on another company is not news about itself.
_BROKERS = {"banks", "finance", "insurance"}
_BROKER_AFTER = (r"(?:\s+(?:Chase|Sachs))?(?:'s)?\s+(?i:analysts?\b|strategists?\b|(?:downgrades?|upgrades?|reiterates|initiates)\b"
                 r"|(?:cuts|raises|lifts|lowers|trims|hikes|sets|maintains|boosts)\s+(?:[\w&.'-]+\s+){0,4}(?:targets?|ratings?)\b"
                 r"|(?:forecasts|resets|predicts|sees|calls)\b(?!.*\b(?:profits?|earnings|its|dividends?|costs|income)\b))")
_BROKER_BEFORE = r"(?i:downgraded|upgraded|(?:targets?|ratings?)\s+(?:cut|raised|lifted|lowered|trimmed|set))\s+(?:by|at)\s+$"


# Law firms looking for clients, and shopping offers. They name companies but report nothing about them.
_ADVERT = re.compile(
    r"(?i)pomerantz|levi & korsinsky|\brosen law|\bROSEN,|faruqi|hagens berman|robbins geller|schall law|glancy prongay|bronstein, gewirtz|kessler topaz|bragar eagel"
    r"|\b(?:investor|shareholder|stockholder|securities (?:lawsuit|fraud)) (?:alert|deadline|reminder)\b|class action filed against .{0,60}\([A-Z]{1,5}\)"
    r"|class action (?:lawsuit )?(?:filed|launched|announced|commenced)\b(?! against .{3,60}\bover\b)|\blead plaintiff\b|\binvestor notice\b|\blaw group\b|sued for securities|investors have opportunity|securities fraud (?:class action|lawsuit|investigation)"
    r"|investors? (?:with (?:substantial )?losses|who lost|may contact|to secure counsel)|^for sale\b"
    r"|\bdeals?: .*(?:\bsave\b|% off|\bdown \d+%|(?:under|only) [$\u00a3]\d|[$\u00a3]\d+ off|record.low|lowest)|\bbest (?:[\w'-]+ ){1,3}deals\b|\bdeal alert\b|\d% off (?:at|on|this|these|right|now|for)\b|lowest price (?:ever|yet)|\bon sale for\b|\bsave (?:up to )?[$\u00a3]\d")


# What has to follow a name that is also an ordinary word or another person, such as Target, Visa or Ford.
_BUSINESS_WORD = (r"(?:'s?)?,?\s+(?:(?i:inc|corp(?:oration)?|ceo|cfo|chief executive|stocks?|shares?|shareholders|investors|earnings|revenues?|profits?|quarterly|q[1-4]|(?:first|second|third|fourth)[ -]quarter"
                  r"|guidance|dividends?|market cap|buyback|layoffs?|recalls?|recalling|beats?|misses|tops|to acquire|acquires|to buy|raises (?:its )?(?:full|outlook|forecast|guidance|dividend)|cuts (?:its )?(?:outlook|forecast|guidance|dividend|\d[\d,]* jobs))\b"
                  r"|(?:Co|Plc|PLC|plc)\b)|\s*\((?:NYSE|NASDAQ|Nasdaq|NasdaqGS)\s*:")
# Funds reporting last quarter's holdings, and insiders' routine sales. Months old, and written by machine for every share every day.
_HOLDINGS = re.compile(r"(?i)\b(?:shares|stake|position|holdings?|stock)\b.{0,60}\b(?:sold|bought|acquired|purchased|trimmed|raised|lowered|reduced|increased|boosted|cut|decreased|held|owned|lifted|grown|lessened) by\b"
                       r"|\b(?:buys|sells|purchases|acquires|takes|has|invests|trims|raises|lowers|reduces|increases|boosts|cuts|grows|lifts|decreases|holds|makes|opens)\b.{0,40}\b(?:shares (?:of|in)|stake in|position in|holdings? (?:of|in)|stock (?:position|holdings) in|investment in)\b.*(?:\$[A-Z]{1,5}\b|\((?:NYSE|NASDAQ)\s*:)"
                       r"|\b(?:insider|director|cfo|ceo|coo|evp|svp|major shareholder)\b.{0,60}\bsells\b.*\bshares\b|\bshares gap (?:up|down)\b|\bstock price (?:up|down)\b")


class _Finder:
    """One search for every followed name at once. Where names overlap, the longest wins, so "Honeywell Aerospace" is not also Honeywell."""

    def __init__(self, shares: list[dict]):
        self.shares, self.category = shares, {s["id"]: s.get("category") for s in shares}
        self.sure = {a: s["id"] for s in shares for a in s["aliases"]}
        self.unsure = {a: s["id"] for s in shares for a in s.get("context_names", ())}
        every = sorted({*self.sure, *self.unsure}, key=len, reverse=True)
        self.rx = re.compile(r"(?<![\w&])(?:" + "|".join(map(re.escape, every)) + r")(?!\w)") if every else None


_FINDERS: list[_Finder] = []


def _finder(shares: list[dict]) -> _Finder:
    for f in _FINDERS:
        if f.shares is shares:
            return f
    _FINDERS.insert(0, _Finder(shares))
    del _FINDERS[4:]
    return _FINDERS[0]


def match_tickers(text: str, shares: list[dict]) -> set[str]:
    """Shares named in the text: whole words, same capital letters, and not an ordinary phrase such as "shell company"."""
    text = text.replace("\u2019", "'")
    f, found = _finder(shares), set()
    if not f.rx or not (matches := list(f.rx.finditer(text))) or _ADVERT.search(text) or _HOLDINGS.search(text):
        return found
    for m in matches:
        a, after, before = m[0], text[m.end():], text[: m.start()]
        me = f.sure.get(a) or f.unsure[a]
        if me in found:
            continue
        if a in _NOT_WITH and re.search(_NOT_WITH[a], text):
            continue
        if a in _NOT_AFTER and re.match(_NOT_AFTER[a], after) or a in _NOT_BEFORE and re.search(_NOT_BEFORE[a], before):
            continue
        if a not in f.sure and not re.match(_BUSINESS_WORD, after):
            continue
        if f.category[me] in _BROKERS and (re.match(_BROKER_AFTER, after) or re.search(_BROKER_BEFORE, before)):
            continue
        found.add(me)
    return found


WORLD, ECONOMY = "world", "economy"
_TOPICS = {k: re.compile(r"\b(?:" + v + r")\b", re.I) for k, v in {
    "ai_chips": r"semiconductors?|chipmakers?|chip(?: makers?| exports?| export controls| sales)|AI chips?|artificial intelligence|data cent(?:er|re)s?|GPUs?",
    "pharma": r"drugmakers?|drug (?:prices?|pricing|approvals?|trials?)|pharmaceuticals?|big pharma|vaccines?|FDA|weight[- ]loss drugs?|clinical trials?|NHS drug",
    "materials": r"copper|gold (?:price|prices|mine|mines|miners?)|iron ore|miners|mining|lithium|metals? (?:prices?|tariffs?)|rare earths?",
    "energy": r"oil (?:prices?|supply|output|exports?|tankers?|fields?|majors?|production|giants?)|crude|brent|opec\+?|natural gas|gas prices?|LNG|refiner(?:y|ies)|energy (?:prices?|crisis|supply)|windfall tax",
    "defence": r"defen[cs]e (?:spending|budgets?|contracts?|stocks?|firms?|contractors?|industry)|arms (?:sales?|deals?|exports?)|fighter jets?|missile defen[cs]e|NATO spending|warships?|submarines?",
    "banks": r"banks? (?:shares|stocks|profits?|capital|levy|regulation|rules)|banking (?:sector|rules|crisis)|lenders|investment banks?|bank stress tests?|net interest margins?",
    "utilities": r"electricity (?:prices?|bills?|demand|supply|networks?|grid)|power (?:grids?|bills?|demand|plants?|stations?|networks?)|energy bills?|nuclear (?:power|plants?|reactors?|energy)|utilit(?:y|ies) (?:bills?|stocks?|shares|compan(?:y|ies)|sector)|renewable (?:energy|power)|(?:offshore|onshore) wind|wind farms?|ofgem|price cap|small modular reactors?",
    "consumer": r"retail sales|consumer (?:spending|confidence)|retailers?|e-commerce|online shopping|holiday sales",
    "software": r"software (?:stocks?|shares|makers?|firms?|compan(?:y|ies)|sector|spending)|cloud (?:computing|spending)|cyber ?security (?:stocks?|firms?|compan(?:y|ies)|spending)",
    "media": r"streaming (?:services?|wars?|subscribers?|prices?)|wireless carriers?|telecoms? (?:stocks?|firms?|compan(?:y|ies)|sector|operators?)|broadband providers?|(?:ad|advertising) (?:spending|market|sales)",
    "health": r"health insurers?|medicare advantage|medicare (?:payments?|rates?|cuts?)|medicaid (?:cuts?|funding|spending)|medical devices?|medtech|medical costs|hospital (?:operators?|chains?|stocks?)",
    "industrials": r"factory (?:orders|output|activity)|manufacturing (?:activity|sector|output|orders|index|PMI)|industrial (?:production|output|orders|stocks?)|durable goods|machinery (?:orders|makers?|sales|exports?)",
    "travel": r"airline (?:stocks?|shares|profits?|industry|sector)|airfares?|air travel|travel demand|jet fuel|cruise (?:lines|operators?|stocks?)|freight (?:rates?|demand|volumes?|railroads?)|railroads|trucking (?:firms?|industry|rates?)",
    "insurance": r"(?<!health )insurers|insurance (?:rates|stocks?|industry|premiums)|insured losses|catastrophe losses|reinsur(?:ers?|ance)",
    "finance": r"asset managers?|swipe fees|credit card (?:fees|rates|spending|debt|delinquenc(?:y|ies)|interest)|payments? (?:firms|industry|networks?)|private (?:credit|equity) (?:firms?|funds?)|stock exchanges",
    "food": r"grocery prices|food (?:prices|makers?|inflation|stocks?|compan(?:y|ies))|packaged foods?|(?:beef|egg|cocoa|coffee|wheat|sugar) prices|tobacco (?:firms?|compan(?:y|ies)|industry|stocks?)|soft drinks?",
    "property": r"REITs?|real estate (?:investment trusts?|stocks?|market)|commercial (?:real estate|property)|office vacanc(?:y|ies)|mortgage rates|housing (?:starts|market)|home (?:sales|prices)",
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
