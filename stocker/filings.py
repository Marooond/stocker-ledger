"""US company accounts, read from the figures each company filed itself with the SEC (public records, no key needed).

One reply holds every tagged figure a company has filed. Companies choose slightly different tags for the same thing, so each
figure has a short list to try. Which one was used, and the filing it came from, is kept and shown. A missing figure stays missing.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from stocker.quant.common import is_num

URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
MAX_AGE = timedelta(days=460)
NEAR = timedelta(days=100)  # a tag this far behind the newest one is no longer the one the company uses
_PRETAX = "IncomeLossFromContinuingOperationsBeforeIncomeTaxes"

NET_PROFIT = ("NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLoss")  # the last can include the share of outside owners, so it is used only where neither of the others is recent
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "RevenuesNetOfInterestExpense")
PRETAX = (_PRETAX + "ExtraordinaryItemsNoncontrollingInterest", _PRETAX + "MinorityInterestAndIncomeLossFromEquityMethodInvestments")
INTEREST = ("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense")
EQUITY = ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
PREFERRED = ("PreferredStockValue", "PreferredStockValueOutstanding", "PreferredStockIncludingAdditionalPaidInCapitalNetOfDiscount", "PreferredStockIncludingAdditionalPaidInCapital")
LONG_PART = ("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations")
LONG_ALL = ("LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities")
DUE_SOON = ("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent")
SHORT = ("ShortTermBorrowings", "CommercialPaper", "LoansPayableCurrent")
CASH = ("CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents")
CASH_LIKE = ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent")
SHARES = ("dei:EntityCommonStockSharesOutstanding", "CommonStockSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic")


@dataclass(frozen=True)
class Fact:
    end: date
    value: float
    filed: str
    form: str
    how: str = ""
    start: date | None = None


@dataclass(frozen=True)
class Row:
    item: str
    period: str
    fact: Fact


class Facts:
    """The latest filed value for each tag and period. Several replies are merged when a company has changed its SEC number."""

    def __init__(self, replies: list[dict], today: date):
        self.today, self.tags = today, {}
        for data in replies:
            for tax, tags in (data.get("facts") or {}).items():
                for tag, body in tags.items() if isinstance(tags, dict) else ():
                    units = body.get("units") if isinstance(body, dict) else None
                    if tax in ("us-gaap", "dei") and isinstance(units, dict):
                        self._add(tag if tax == "us-gaap" else f"dei:{tag}", units.get("USD") or units.get("shares") or [])

    def _add(self, tag: str, rows: list) -> None:
        kept = self.tags.setdefault(tag, {})
        for x in rows:
            try:
                start = date.fromisoformat(x["start"]) if x.get("start") else None
                f = Fact(date.fromisoformat(x["end"]), float(x["val"]), date.fromisoformat(x["filed"]).isoformat(), str(x["form"])[:12], "", start)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if is_num(f.value) and self.today - MAX_AGE * 2 <= f.end <= self.today and ((start, f.end) not in kept or kept[start, f.end].filed <= f.filed):
                kept[start, f.end] = f

    def at(self, tags: tuple[str, ...], day: date) -> tuple[str, Fact] | None:
        """The first tag with a balance on exactly this day."""
        return next(((t, f) for t in tags if (f := self.tags.get(t, {}).get((None, day)))), None)

    def days(self, *tags: str) -> list[date]:
        """Balance sheet days on which any of these tags has a figure, newest first."""
        return sorted({f.end for t in tags for f in self.tags.get(t, {}).values() if f.start is None and self.today - f.end <= MAX_AGE}, reverse=True)

    def year(self, tag: str) -> Fact | None:
        """The last twelve months: a full year, or the last full year plus this year so far, less the same part of last year."""
        found = [f for f in self.tags.get(tag, {}).values() if f.start and self.today - f.end <= MAX_AGE * 2]
        full = [f for f in found if 350 <= (f.end - f.start).days <= 380]

        def near(a: date, b: date, days: int = 10) -> bool:
            return abs((a - b).days) <= days

        for end in sorted({f.end for f in found if self.today - f.end <= MAX_AGE}, reverse=True):
            if f := next((f for f in full if f.end == end), None):
                return Fact(end, f.value, f.filed, f.form, "a full year")
            for now in sorted((f for f in found if f.end == end and (f.end - f.start).days < 350), key=lambda f: f.start):
                last = next((f for f in full if near(f.end + timedelta(days=1), now.start)), None)
                then = last and next((f for f in found if near(f.start, last.start) and near(f.end + timedelta(days=365), end)
                                      and abs((f.end - f.start).days - (now.end - now.start).days) <= 10), None)
                if then:
                    return Fact(end, last.value + now.value - then.value, now.filed, now.form, "last full year, plus this year so far, less the same months last year")
        return None

    def best_year(self, tags: tuple[str, ...]) -> tuple[str, Fact] | None:
        return _first_recent([(t, f) for t in tags if (f := self.year(t))])


def _first_recent(got: list[tuple[str, Fact]]) -> tuple[str, Fact] | None:
    newest = max((f.end for _, f in got), default=None)
    return next(((t, f) for t, f in got if newest - f.end <= NEAR), None)


def _joined(parts: list[tuple[str, Fact]], value: float, note: str = "") -> Fact:
    last = max((f for _, f in parts), key=lambda f: f.filed)
    how = " + ".join(t.removeprefix("dei:") for t, _ in parts)
    return Fact(parts[0][1].end, value, last.filed, last.form, f"{how} ({note})" if note else how)


def _debt(x: Facts) -> Fact | None:
    for day in x.days(*LONG_PART, *LONG_ALL):
        soon = x.at(("DebtCurrent",), day)
        rest = [p for tags in (DUE_SOON, SHORT) if (p := x.at(tags, day))]
        if long := x.at(LONG_PART, day):
            parts = [long, *([soon] if soon else rest)]
        else:
            parts = [x.at(LONG_ALL, day), *([p] if (p := x.at(SHORT, day)) else [])]
        note = "" if len(parts) > 1 else "no shorter debt was reported beside it"
        return _joined(parts, sum(f.value for _, f in parts), note)
    return None


def _operating_profit(x: Facts) -> Fact | None:
    got = x.best_year(("OperatingIncomeLoss",))
    before, interest = x.best_year(PRETAX), x.best_year(INTEREST)
    if got and not (before and before[1].end - got[1].end > NEAR):
        return _joined([got], got[1].value, got[1].how)
    if before and interest and before[1].end == interest[1].end:
        return _joined([before, interest], before[1].value + interest[1].value, "this company files no operating profit, so this is profit before tax and interest")
    return None


def read(replies: list[dict], today: date, bank: bool) -> list[Row]:
    x, out = Facts(replies, today), []

    def add(item: str, period: str, f: Fact | None) -> None:
        if f and today - f.end <= MAX_AGE:
            out.append(Row(item, period, f))

    add("operating_profit", "trailing", _operating_profit(x))
    for item, tags in (("net_profit", NET_PROFIT), ("revenue", REVENUE)):
        got = x.best_year(tags)
        add(item, "trailing", got and _joined([got], got[1].value, got[1].how))
    for item, tags in (("total_assets", ("Assets",)), ("minorities", ("MinorityInterest",))):
        add(item, "balance", next((_joined([p], p[1].value) for d in x.days(*tags) if (p := x.at(tags, d))), None))
    for day in x.days(*EQUITY)[:1]:
        whole, pref = x.at(EQUITY, day), x.at(PREFERRED, day)
        if pref:
            f = _joined([whole], whole[1].value - pref[1].value, f"less {pref[0]}")
        else:
            f = _joined([whole], whole[1].value)
        if pref or not bank:  # banks have large preference shares, so ordinary equity cannot be told without them
            add("equity", "balance", f)
    add("debt", "balance", _debt(x))
    for day in x.days(*CASH)[:1]:
        parts = [x.at(CASH, day), *([p] if (p := x.at(CASH_LIKE, day)) else [])]
        add("cash", "balance", _joined(parts, sum(f.value for _, f in parts)))
    counts = []
    for t in SHARES:
        rows = [f for f in x.tags.get(t, {}).values() if f.value > 0 and (f.start is None or (f.end - f.start).days <= 100)]
        if rows:
            counts.append((t, max(rows, key=lambda f: (f.end, f.filed))))
    if got := _first_recent(counts):
        add("shares", "balance", _joined([got], got[1].value))
    return out
