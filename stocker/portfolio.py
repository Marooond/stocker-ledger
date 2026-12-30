"""The pretend portfolio. No real money, no broker, no link to any account.

Every number is worked out from the orders table. An order is filled at the first price stamped after the order was placed,
never at the price that prompted it."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta

from stocker import calendars, db
from stocker.quant import sizing

START = 10_000.0
PENCE = {"pence": 0.01, "pounds": 1.0, "dollars": 1.0}
WORDS = {"1d": "1 day", "1w": "1 week", "1m": "1 month"}
BUYABLE = ("Buy", "Lean buy", "No clear edge")
NOT_FOLLOWED = "The app no longer follows this share, so there are no new prices for it"
EXIT_LEAD = timedelta(minutes=30)  # a timeframe that ends today is closed near today's close


class Refused(ValueError):
    """The order breaks a rule. The message is shown to the user."""


def alert(conn, key: str, kind: str, text: str, now: datetime, ticker: str | None = None) -> None:
    """One alert per key, however often the same thing is noticed."""
    conn.execute("INSERT OR IGNORE INTO alerts(key,created_at,kind,ticker,text) VALUES(?,?,?,?,?)", (key, db.to_iso(now), kind, ticker, text))


def held(conn) -> dict[str, dict]:
    """Open positions by ticker: filled buys with no filled sale."""
    rows = conn.execute("SELECT * FROM orders b WHERE side='buy' AND status='filled' AND NOT EXISTS("
                        "SELECT 1 FROM orders s WHERE s.buy_id=b.id AND s.status='filled') ORDER BY id")
    return {r["ticker"]: dict(r) for r in rows}


def pending(conn) -> dict[str, dict]:
    return {r["ticker"]: dict(r) for r in conn.execute("SELECT * FROM orders WHERE status='pending' ORDER BY id")}


SPLITS = [n / d for n in range(1, 51) for d in (1, 2, 3, 4) if n != d and (n == 1 or d == 1 or n < 6)]


def after_split(p: dict, base_close: float | None) -> dict:
    """If the share has split since the purchase, restate the share count, purchase price and exits. The money does not change.
    `base_close` is the purchase day's close as the price feed states it now, which already allows for later splits."""
    if not base_close or 0.7 < p["price"] / base_close < 1.45:
        return p
    r = p["price"] / base_close
    k = min(SPLITS + [1 / x for x in SPLITS], key=lambda x: abs(math.log(r / x)))
    if abs(math.log(r / k)) > 0.2:
        return p
    return {**p, "shares": p["shares"] * k, **{f: p[f] / k for f in ("price", "lower", "upper")}}


def cash(conn) -> float:
    return START + math.fsum(r["cash"] for r in conn.execute("SELECT cash FROM orders WHERE status='filled'"))


def in_pounds(price: float, unit: str, fx: float | None) -> float:
    """One share in pounds. `fx` is dollars per pound."""
    if unit == "dollars":
        if not fx:
            raise Refused("The pound to dollar rate is not available")
        return price / fx
    return price * PENCE[unit]


class Book:
    """The portfolio at one moment. `quotes` is ticker -> {price, unit, price_time, stale}; `fx` is dollars per pound.
    `shares` also names shares no longer followed, which can be shown but not traded; `followed` leaves them out."""

    def __init__(self, conn, shares: dict, quotes: dict, fx: float | None, costs: dict[str, float], now: datetime, followed: set[str] | None = None):
        self.followed = set(shares) if followed is None else followed
        self.conn, self.shares, self.quotes, self.fx, self.costs, self.now = conn, shares, quotes, fx, costs, now
        self._load()

    def _load(self) -> None:
        self.held = {t: after_split(p, self._close(t, p["base_day"])) for t, p in held(self.conn).items() if t in self.shares}
        self.pending, self.cash = pending(self.conn), cash(self.conn)

    def _close(self, ticker: str, day: str) -> float | None:
        r = self.conn.execute("SELECT close FROM prices_daily WHERE symbol=? AND date=?", (ticker, day)).fetchone()
        return r["close"] if r else None

    def value(self, p: dict) -> float:
        """Market value in pounds. With no newer price, the purchase price is used."""
        q = self.quotes.get(p["ticker"]) or p
        return p["shares"] * in_pounds(q["price"], q["unit"], self.fx or p["fx"])

    @property
    def equity(self) -> float:
        return self.cash + math.fsum(self.value(p) for p in self.held.values())

    def in_category(self, category: str) -> float:
        return math.fsum(self.value(p) for t, p in self.held.items() if self.shares[t]["category"] == category) + math.fsum(
            o["amount"] for t, o in self.pending.items() if o["side"] == "buy" and self.shares[t]["category"] == category)

    def room(self, ticker: str, price: float, lower: float, *, own_order: float = 0.0) -> dict:
        s = self.shares[ticker]
        reserved = math.fsum(o["amount"] for o in self.pending.values() if o["side"] == "buy") - own_order
        return sizing.most_allowed(self.equity, self.cash - reserved, self.in_category(s["category"]) - own_order, price, lower,
                                   *sizing.split_cost(s["market"], self.costs[s["market"]]))

    # ---------- placing orders ----------

    def buy(self, ticker: str, horizon: str, forecast: dict, plan: dict, amount: float | None = None, by: str = "you") -> int:
        q, name = self.quotes.get(ticker), self.shares[ticker]["name"]
        if ticker not in self.followed:
            raise Refused(NOT_FOLLOWED)
        if not q or q["stale"]:
            raise Refused("The price is out of date, so no order can be placed")
        if plan["label"] not in BUYABLE:
            raise Refused({"No view": "The app has no view on this share, so there is no range to set the exits",
                           "Lean sell": "The signal is negative, so the rules say to avoid buying"}.get(plan["label"], f"{name} is already held"))
        if ticker in self.held:
            raise Refused(f"{name} is already held. Sell it before buying again")
        if ticker in self.pending:
            raise Refused(f"{name} already has an order waiting")
        lower, upper = forecast["ranges"]["80"]
        room = self.room(ticker, q["price"], lower)
        if amount is None:
            amount = math.floor(room["amount"] * 100) / 100
        if not math.isfinite(amount) or amount < sizing.MIN_TRADE:
            raise Refused(f"An order must be at least £{sizing.MIN_TRADE:.0f}. The most allowed now is £{room['amount']:.2f}, set by {room['limit']}")
        if amount > room["amount"] + 0.005:
            raise Refused(f"£{amount:.2f} is too much. The most allowed now is £{room['amount']:.2f}, set by {room['limit']}")
        market = self.shares[ticker]["market"]
        today = self.now.astimezone(calendars.ZONES[market]).date()
        snap = {k: forecast[k] for k in ("p_up", "S", "alpha", "model_version")} | {"label": plan["label"], "price": q["price"], "price_time": q["price_time"]}
        with self.conn:
            n = self.conn.execute(
                "INSERT INTO orders(created_at,ticker,side,horizon,placed_by,reason,amount,limit_price,valid_until,lower,upper,exit_by,snapshot) "
                "VALUES(?,?,'buy',?,?,?,?,?,?,?,?,?,?)",
                (db.to_iso(self.now, round_up=True), ticker, horizon, by, f"{plan['label']} at {WORDS[horizon]}", amount, forecast["price"] * (1 + 0.25 * forecast["sigma_h"]),
                 calendars.add_sessions(market, today, 1).isoformat(), lower, upper, forecast["target_date"], json.dumps(snap))).lastrowid
        self.pending = pending(self.conn)
        return n

    def sell(self, ticker: str, reason: str, by: str = "you") -> int:
        p = self.held.get(ticker)
        if not p:
            raise Refused("This share is not held")
        if ticker not in self.followed:
            raise Refused(NOT_FOLLOWED)
        if ticker in self.pending:
            raise Refused("A sale is already waiting for the next price")
        with self.conn:
            n = self.conn.execute("INSERT INTO orders(created_at,ticker,side,horizon,placed_by,reason,buy_id) VALUES(?,?,'sell',?,?,?,?)",
                                  (db.to_iso(self.now, round_up=True), ticker, p["horizon"], by, reason, p["id"])).lastrowid
        self.pending = pending(self.conn)
        return n

    def cancel(self, order_id: int, note: str = "Cancelled by you") -> None:
        with self.conn:
            if not self.conn.execute("UPDATE orders SET status='cancelled', note=? WHERE id=? AND status='pending'", (note, order_id)).rowcount:
                raise Refused("That order is no longer waiting")
        self.pending = pending(self.conn)

    # ---------- the rules, run on every update ----------

    def exit_reason(self, ticker: str, S: float | None) -> str | None:
        """Why the exit rules say to sell now, or None. S is the current signal for the timeframe chosen at entry."""
        p, q = self.held[ticker], self.quotes.get(ticker)
        if q and not q["stale"] and q["price_time"] > p["filled_at"]:
            if q["price"] <= p["lower"]:
                return "The price reached the lower edge of the 80% range saved at entry"
            if q["price"] >= p["upper"]:
                return "The price reached the upper edge of the 80% range saved at entry"
        if self.now >= calendars.session_close_utc(self.shares[ticker]["market"], p["exit_by"]) - EXIT_LEAD:
            return f"The {WORDS[p['horizon']]} timeframe has ended"
        if S is not None and S <= -0.5:
            return f"The combined signal fell to {S:+.2f}, at or below -0.5"
        return None

    def fill(self) -> int:
        """Fill waiting orders at the first price stamped after they were placed. Returns how many finished."""
        done = 0
        for t, o in list(self.pending.items()):
            q, s, name = self.quotes.get(t), self.shares[t], self.shares[t]["name"]
            if t not in self.followed:
                self._cancel(o, NOT_FOLLOWED, f"Your pretend order for {name} was cancelled because the app no longer follows this share.")
                done += 1
                continue
            if o["side"] == "buy" and self.now > calendars.session_close_utc(s["market"], o["valid_until"]) + timedelta(hours=1):
                note = "Not filled: no price at or below the limit arrived before the order ran out"
                self._cancel(o, note, f"Your pretend order to buy {name} ran out without being filled.")
                done += 1
                continue
            if not q or q["price_time"] <= o["created_at"]:
                continue
            try:
                each = in_pounds(q["price"], q["unit"], self.fx)
            except Refused:
                continue  # wait for the exchange rate
            buy_cost, sell_cost = sizing.split_cost(s["market"], self.costs[s["market"]])
            if o["side"] == "sell":
                p = self.held[t]
                gross = p["shares"] * each
                fee = gross * sell_cost
                self._filled(o, q, p["shares"], fee, gross - fee)
                gain = gross - fee + p["cash"]
                alert(self.conn, f"fill:{o['id']}", "sold", f"Pretend sale: {name}, {'gain' if gain >= 0 else 'loss'} of £{abs(gain):.2f} after costs. {o['reason']}.", self.now, t)
            else:
                if q["price"] > o["limit_price"]:
                    continue  # above the limit: wait
                if not o["lower"] < q["price"] < o["upper"]:
                    self._cancel(o, "Not filled: the price had already left the 80% range", f"Your pretend order to buy {name} was cancelled because the price moved too far.")
                    done += 1
                    continue
                room = self.room(t, q["price"], o["lower"], own_order=o["amount"])
                amount = min(o["amount"], math.floor(room["amount"] * 100) / 100)  # the limits hold at the fill price too
                if amount < sizing.MIN_TRADE:
                    self._cancel(o, f"Not filled: no room left under the limit of {room['limit']}", f"Your pretend order to buy {name} was cancelled: no room under the limits.")
                    done += 1
                    continue
                fee = amount * buy_cost
                self._filled(o, q, (amount - fee) / each, fee, -amount)
                alert(self.conn, f"fill:{o['id']}", "bought", f"Pretend purchase: £{amount:.2f} of {name}, to hold for {WORDS[o['horizon']]}.", self.now, t)
            self.conn.commit()
            self._load()
            done += 1
        return done

    def _filled(self, o: dict, q: dict, shares: float, cost: float, cash_change: float) -> None:
        day = db.from_iso(q["price_time"]).astimezone(calendars.ZONES[self.shares[o["ticker"]]["market"]]).date().isoformat()
        self.conn.execute("UPDATE orders SET status='filled', filled_at=?, price=?, unit=?, fx=?, shares=?, cost=?, cash=?, base_day=? WHERE id=? AND status='pending'",
                          (q["price_time"], q["price"], q["unit"], self.fx if q["unit"] == "dollars" else None, shares, cost, cash_change, day, o["id"]))

    def _cancel(self, o: dict, note: str, text: str) -> None:
        self.conn.execute("UPDATE orders SET status='cancelled', note=? WHERE id=? AND status='pending'", (note, o["id"]))
        alert(self.conn, f"cancel:{o['id']}", "cancelled", text, self.now, o["ticker"])
        self.conn.commit()
        self.pending = pending(self.conn)

    # ---------- the page ----------

    def page(self) -> dict:
        equity, rows = self.equity, []
        for t, p in self.held.items():
            q, v = self.quotes.get(t) or p, self.value(p)
            rows.append({"ticker": t, "name": self.shares[t]["name"], "category": self.shares[t]["category"], "horizon": p["horizon"], "placed_by": p["placed_by"],
                         "shares": p["shares"], "unit": p["unit"], "bought_at": p["price"], "bought_on": p["filled_at"], "price": q["price"],
                         "price_time": q.get("price_time"), "stale": bool(q.get("stale", True)), "value": v, "weight": v / equity, "gain": v + p["cash"],
                         "lower": p["lower"], "upper": p["upper"], "exit_by": p["exit_by"], "selling": t in self.pending, "followed": t in self.followed})
        cats: dict[str, float] = {}
        for r in rows:
            cats[r["category"]] = cats.get(r["category"], 0) + r["weight"]
        closed = []
        for r in self.conn.execute("SELECT s.*, b.cash bc, b.price bp, b.filled_at bf, b.cost bcost, b.placed_by bby, b.reason breason FROM orders s "
                                   "JOIN orders b ON b.id=s.buy_id WHERE s.status='filled' ORDER BY s.id DESC"):
            closed.append({"ticker": r["ticker"], "name": self.shares[r["ticker"]]["name"], "horizon": r["horizon"], "placed_by": r["bby"], "unit": r["unit"],
                           "bought_at": r["bp"], "bought_on": r["bf"], "sold_at": r["price"], "sold_on": r["filled_at"], "why_bought": r["breason"],
                           "why_sold": r["reason"], "costs": r["cost"] + r["bcost"], "gain": r["cash"] + r["bc"], "gain_pct": 100 * (r["cash"] + r["bc"]) / -r["bc"]})
        orders = [{k: o[k] for k in ("id", "ticker", "side", "horizon", "placed_by", "created_at", "amount", "limit_price", "valid_until", "reason")}
                  | {"name": self.shares[t]["name"], "unit": (self.quotes.get(t) or {}).get("unit")} for t, o in self.pending.items()]
        cancelled = [{"id": r["id"], "ticker": r["ticker"], "name": self.shares[r["ticker"]]["name"], "side": r["side"], "created_at": r["created_at"], "note": r["note"]}
                     for r in self.conn.execute("SELECT * FROM orders WHERE status='cancelled' ORDER BY id DESC LIMIT 20")]
        costs = self.conn.execute("SELECT COALESCE(SUM(cost),0) FROM orders WHERE status='filled'").fetchone()[0]
        return {"start": START, "cash": self.cash, "equity": equity, "gain": equity - START, "gain_pct": 100 * (equity / START - 1), "costs_paid": costs,
                "holdings": rows, "orders": orders, "closed": closed, "cancelled": cancelled, "categories": cats, "costs": self.costs,
                "limits": {"share": sizing.PER_SHARE, "category": sizing.PER_CATEGORY, "loss": sizing.MAX_LOSS}}


def history(conn, shares: dict, bench: dict, fx_symbol: str, costs: dict[str, float], now: datetime) -> list[dict]:
    """The portfolio at each finished day since the first purchase, beside the same £10,000 in an S&P 500 tracker."""
    fills = [dict(r) for r in conn.execute("SELECT * FROM orders WHERE status='filled' ORDER BY filled_at, id")]
    if not fills:
        return []
    start = min(f["base_day"] for f in fills)
    closes: dict[str, dict[str, float]] = {}

    def upto(symbol: str, day: str) -> float | None:
        if symbol not in closes:
            closes[symbol] = {r["date"]: r["close"] for r in conn.execute("SELECT date, close FROM prices_daily WHERE symbol=? ORDER BY date", (symbol,))}
        got = [c for d, c in closes[symbol].items() if d <= day]
        return got[-1] if got else None

    units = {b["id"]: (conn.execute("SELECT unit FROM prices_daily WHERE symbol=? LIMIT 1", (b["id"],)).fetchone() or ["pounds"])[0] for b in bench.values()}
    days = sorted({d.isoformat() for m in bench for d in calendars.sessions_between(m, start, calendars.last_finished_session(m, now))})

    def tracker(day: str) -> float | None:
        parts = []
        for market, b in bench.items():
            a, z = upto(b["id"], start), upto(b["id"], day)
            f0, f1 = (upto(fx_symbol, start), upto(fx_symbol, day)) if units[b["id"]] == "dollars" else (1.0, 1.0)
            if None in (a, z, f0, f1):
                return None
            parts.append(START / len(bench) * (1 - sizing.split_cost(market, costs[market])[0]) * (z / f1) / (a / f0))
        return math.fsum(parts)

    out = []
    for day in days:
        done = [f for f in fills if f["base_day"] <= day]
        sold = {f["buy_id"] for f in done if f["side"] == "sell"}
        total = START + math.fsum(f["cash"] for f in done)
        for f in done:
            if f["side"] == "buy" and f["id"] not in sold:
                f = after_split(f, upto(f["ticker"], f["base_day"]))
                total += f["shares"] * in_pounds(upto(f["ticker"], day) or f["price"], f["unit"], upto(fx_symbol, day) or f["fx"])
        out.append({"date": day, "portfolio": total, "tracker": tracker(day)})
    return out
