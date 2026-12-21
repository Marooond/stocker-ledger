"""Joins the data to the maths: builds every page's content, saves forecasts, and runs the background updates."""
from __future__ import annotations

import json
import logging
import math
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from scipy.stats import t as student_t

from stocker import calendars, db, labeller, ranges, refresh
from stocker.quant import FactorScore, NotAvailable, combine, events, factors, load_config, load_geo, moves, suggest, vol

log = logging.getLogger(__name__)
HORIZONS = ("1d", "1w", "1m")
PERIOD = {"1d": "day", "1w": "week", "1m": "month"}
TYPE = {"sanctions_tariffs": "sanctions or tariffs", "energy_supply": "energy supply"}  # labeller name -> maths name
NAMES = {"company_news": "Company news", "sector_news": "Sector news", "geopolitics": "Geopolitics"}
NEWS_DAYS = 45
RANGE_MODEL_VERSION = "ranges-1"
RANK = {"Buy": 3, "Lean buy": 2, "Lean sell": 1}


def _local(now: datetime, market: str) -> date:
    return now.astimezone(calendars.ZONES[market]).date()


def public(s: dict) -> dict:
    return {k: v for k, v in s.items() if not k.startswith("_")}


class Service:
    def __init__(self, db_path: Path | str, cfg: dict | None = None, now=db.utcnow):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.path, self.now = db_path, now
        self.cfg = cfg or refresh.load_config()
        self.model, self.geo = load_config(), load_geo()
        self.shares = {s["id"]: s for s in self.cfg["shares"]["shares"]}
        self.bench = self.cfg["shares"]["benchmarks"]
        self.range_model: ranges.RangeModel | None = None
        self.range_error = "it has not been trained yet"
        self.lock = threading.Lock()
        self.pages: dict[str, dict] = {}  # ticker -> share page
        self.front: dict | None = None
        self.news: list[dict] = []
        self.version = 0                  # goes up whenever the pages change
        self.stop = threading.Event()
        self.fresh = threading.Event()    # something arrived, so rebuild the pages without waiting
        self.threads: list[threading.Thread] = []
        self.gap_hours: float | None = None
        self.session: int | None = None

    def connect(self):
        return db.connect(self.path)

    def model_version(self) -> str:
        return f"{self.model['model_version']}+{RANGE_MODEL_VERSION if self.range_model else 'ewma'}"

    # ---------- reading ----------

    @staticmethod
    def _prices(conn, symbol: str, col: str = "adj_close") -> dict[str, float]:
        return {r["date"]: r[col] for r in conn.execute(f"SELECT date, {col} FROM prices_daily WHERE symbol=? ORDER BY date", (symbol,)) if r[col]}

    def _quote(self, conn, symbol: str, market: str, now: datetime) -> dict | None:
        row = conn.execute("SELECT * FROM quotes WHERE symbol=?", (symbol,)).fetchone()
        if not row:
            return None
        q = dict(row)
        q["stale"] = self._stale(market, db.from_iso(q["price_time"]), now)
        q["change_pct"] = 100 * (q["price"] / q["prev_close"] - 1) if q["prev_close"] else None
        return q

    @staticmethod
    def _stale(market: str, price_time: datetime, now: datetime) -> bool:
        """Open market: more than 35 minutes old, about twice the update interval plus the feed's delay.
        Closed: not from the end of the last session."""
        if calendars.is_open(market, now) and now - calendars.session_open_utc(market, _local(now, market)) > timedelta(minutes=35):
            return now - price_time > timedelta(minutes=35)
        last = calendars.last_finished_session(market, now, timedelta(hours=1))
        return price_time < calendars.session_close_utc(market, last) - timedelta(minutes=30)

    def _source_name(self, key: str) -> str:
        return self.cfg["sources"]["sources"].get(key, {}).get("name", key)

    def _stories(self, conn, now: datetime) -> list[dict]:
        """One entry per event (copies grouped), newest first, using only what the app had seen by `now`."""
        tick: dict[str, set] = {}
        cat: dict[str, set] = {}
        for sid, x in conn.execute("SELECT story_id, ticker FROM story_tickers"):
            tick.setdefault(sid, set()).add(x)
        for sid, x in conn.execute("SELECT story_id, category FROM story_categories"):
            cat.setdefault(sid, set()).add(x)
        labels = {r["cluster_id"]: dict(r) for r in conn.execute("SELECT * FROM labels WHERE labelled_at <= ?", (db.to_iso(now),))}
        groups: dict[str, list[dict]] = {}
        for r in db.stories_known_at(conn, now):
            groups.setdefault(r["cluster_id"], []).append(dict(r))
        out = []
        for cid, g in groups.items():
            first = min(g, key=lambda r: r["published_at"] or r["seen_at"])
            when = db.from_iso(first["published_at"] or first["seen_at"])
            best, lab = max(g, key=lambda r: r["credibility"]), labels.get(cid)
            ok, may_send = bool(lab and lab["status"] == "ok"), any(r["may_send_to_ai"] for r in g)
            if ok:
                why = None
            elif lab:
                why = lab["reject_reason"] or "The label failed its checks"
            else:
                why = "Waiting for the AI labeller" if may_send else "Shown only: this source is not sent to the AI"
            strength = lab["relevance"] * best["credibility"] * lab["novelty"] * lab["materiality"] * abs(lab["direction"]) if ok else 0
            out.append({
                "id": cid, "title": best["title"], "summary": best["summary"], "url": best["url"], "source": self._source_name(best["source"]),
                "domain": best["domain"], "published_at": first["published_at"], "seen_at": min(r["seen_at"] for r in g),
                "tickers": sorted(set().union(*(tick.get(r["id"], set()) for r in g))),
                "categories": sorted(set().union(*(cat.get(r["id"], set()) for r in g))),
                "direction": lab["direction"] if ok else None, "breaking": strength >= 0.2 and now - when < timedelta(hours=2),
                "credibility": best["credibility"], "kind": best["kind"], "scored": ok, "unscored_reason": why, "copies": len(g),
                "reason": lab["reason"] if ok else None,
                "_when": when, "_label": lab if ok else None, "_waiting": lab is None and may_send})
        out.sort(key=lambda s: s["_when"], reverse=True)
        return out

    def _news_status(self, conn, market: str, now: datetime) -> str:
        """Were the sources that can be scored working? One failed poll is forgiven; two hours of silence is not."""
        st = {r["source"]: dict(r) for r in conn.execute("SELECT * FROM source_status")}

        def fresh(key: str) -> bool:
            r = st.get(key)
            return bool(r and r["enabled"] and r["last_ok_at"] and now - db.from_iso(r["last_ok_at"]) < timedelta(hours=2))

        if not fresh("gdelt") or (market == "US" and not fresh("edgar")):
            return "sources_down"
        return "ok" if fresh(labeller.KEY) and not st[labeller.KEY]["last_error"] else "not_labelled"

    # ---------- one share ----------

    def _news_scores(self, conn, share: dict, stories: list[dict], quote: dict, own: dict, mkt: dict, mkt_quote: dict | None,
                     sigma: float, now: datetime) -> dict[str, dict[str, FactorScore]]:
        market, cat, me = share["market"], share["category"], share["id"]
        buckets: dict[str, list] = {k: [] for k in NAMES}
        waiting = dict.fromkeys(NAMES, False)
        when = {}
        for s in stories:
            if s["_when"] < now - timedelta(days=90):
                break  # newest first, and nothing older than 50 trading days is ever scored
            if s["_waiting"]:
                waiting["company_news"] |= me in s["tickers"]
                waiting["sector_news"] |= cat in s["categories"] and me not in s["tickers"]
                waiting["geopolitics"] |= "world" in s["categories"]
            lab = s["_label"]
            if not lab:
                continue
            kind = TYPE.get(lab["event_type"], lab["event_type"])
            key = events.assign_factor(kind, json.loads(lab["tickers"] or "[]"), lab["category"], me, cat)
            if key:
                buckets[key].append((events.Event(s["id"], lab["direction"], lab["relevance"], s["credibility"], lab["novelty"],
                                                  lab["materiality"], calendars.trading_age(market, s["_when"], now)), kind))
                when[s["id"]] = s["_when"]
        try:
            _, ri, rm = factors.aligned_returns(own, mkt, self.model)
            b = factors.beta(ri, rm)
        except NotAvailable:
            b = None

        def before(prices: dict, t: datetime) -> float | None:
            """The last close at or before the news."""
            d = calendars.last_finished_session(market, t).isoformat()
            return prices.get(d)

        status, out = self._news_status(conn, market, now), {}
        for key, items in buckets.items():
            ev = events.geo_events(items, cat, self.geo) if key == "geopolitics" else [e for e, _ in items]
            st = "not_labelled" if status == "ok" and waiting[key] else status
            out[key] = {}
            for h in HORIZONS:
                used, car = events.recent_events(ev, h, self.model), None
                if used and b is not None and mkt_quote:
                    t0 = min(when[e.cluster_id] for e in used)
                    try:
                        car = factors.car_since(before(own, t0), quote["price"], before(mkt, t0), mkt_quote["price"], b)
                    except NotAvailable:
                        pass
                out[key][h] = events.news_factor(ev, car, h, self.model, status=st, label=NAMES[key], sigma_d=sigma)
        return out

    def _attention(self, conn, ticker: str, now: datetime) -> float | None:
        """Story counts per day, by when the app first saw them. Days the app was not running are unknown, not zero."""
        today, ran = now.date(), set()
        for r in conn.execute("SELECT started_at, last_alive_at FROM app_sessions"):
            d, end = db.from_iso(r["started_at"]).date(), db.from_iso(r["last_alive_at"]).date()
            while d <= end:
                ran.add(d)
                d += timedelta(1)
        counts = dict(conn.execute(
            "SELECT substr(s.seen_at,1,10), COUNT(DISTINCT s.cluster_id) FROM stories s JOIN story_tickers t ON t.story_id=s.id "
            "WHERE t.ticker=? AND julianday(s.seen_at) - julianday(s.published_at) < 2 GROUP BY 1", (ticker,)).fetchall())
        n = int(self.model["params"]["attention_days"]["value"])
        days = [today - timedelta(i) for i in range(n, 0, -1)]
        return factors.attention_z([counts.get(d.isoformat(), 0) if d in ran else None for d in days], counts.get(today.isoformat(), 0), self.model)

    def build_share(self, conn, ticker: str, now: datetime, stories: list[dict]) -> dict:
        share = self.shares[ticker]
        market, cat, bench = share["market"], share["category"], self.bench[share["market"]]["id"]
        quote, mkt_quote = self._quote(conn, ticker, market, now), self._quote(conn, bench, market, now)
        cost = suggest.round_trip_cost(market, self.model)
        row = {"ticker": ticker, "name": share["name"], "market": market, "category": cat, "stale": True,
               **dict.fromkeys(("price", "currency", "unit", "change_pct", "price_time", "delay_label", "grade", "forecasts", "suggestion",
                                "price_reason", "forecast_reason", "source"))}
        own, mkt = self._prices(conn, ticker), self._prices(conn, bench)
        mine = [s for s in stories if ticker in s["tickers"]]
        page = {"share": row, "made_at": db.to_iso(now), "model_version": self.model_version(),
                **dict.fromkeys(("forecasts", "sentence", "cases", "strongest_objection", "would_change", "changed_since", "plan")),
                "history": [{"date": d, "close": c} for d, c in self._prices(conn, ticker, "close").items()],
                "moves": self._moves(own, mkt, mine, market), "stories": [public(s) for s in mine[:60]],
                "costs": {"round_trip_pct": 100 * cost}}
        if not quote:
            row["price_reason"] = row["forecast_reason"] = "No price has arrived yet"
            return page
        row.update({k: quote[k] for k in ("price", "currency", "unit", "change_pct", "price_time", "delay_label", "stale")})
        row["source"] = self._source_name(quote["source"])
        try:
            p = list(own.values())
            simple = vol.ewma_daily([math.log(b / a) for a, b in zip(p, p[1:])], self.model["params"]["ewma_decay"]["value"])
            news = self._news_scores(conn, share, stories, quote, own, mkt, mkt_quote, simple, now)
            peers = {s["id"]: self._prices(conn, s["id"]) for s in self.shares.values() if s["category"] == cat and s["id"] != ticker}
            drivers = {k: self._prices(conn, m["id"]) for k, m in self.cfg["shares"]["macro"].items()}
            fixed = {"economy": factors.economy_z(own, mkt, drivers, self.model), "reversal": factors.reversal_z(own, peers, mkt, self.model),
                     "trend": factors.trend_z(own, mkt, self.model), "quality": None}
            attention = self._attention(conn, ticker, now)
            fc = [self._forecast(share, h, fixed | {k: v[h] for k, v in news.items()}, simple, attention, quote, now) for h in HORIZONS]
        except NotAvailable as e:
            row["forecast_reason"] = str(e)
            return page

        plans = {f["horizon"]: self._plan(share, f, cost, quote, now) for f in fc}
        best = max(HORIZONS, key=lambda h: (RANK.get(plans[h]["label"], 0), plans[h]["label"] != "No view", h == "1m"))
        row["grade"] = plans[best]["grade"]
        row["suggestion"] = {"label": plans[best]["label"], "horizon": best, "reason": plans[best]["reason"], "confidence": plans[best]["confidence"]["level"]}
        row["forecasts"] = {f["horizon"]: {"p_up": f["p_up"], "range80": f["ranges"]["80"], "mid": f["mid"]} for f in fc}
        ids = {i for f in fc for x in f["factors"] for i in x["story_ids"]}
        shown = {s["id"] for s in mine[:60]} | ids
        page |= {"forecasts": fc, "plan": plans, "sentence": {f["horizon"]: combine.sentence(f["p_up"], f["horizon"]) for f in fc},
                 "stories": [public(s) for s in stories if s["id"] in shown], "cases": {f["horizon"]: self._cases(f, stories) for f in fc},
                 "strongest_objection": self._objection(fc), "would_change": self._would_change(share, fc),
                 "changed_since": self._changed(conn, ticker, fc, ids, stories)}
        return page

    def _forecast(self, share: dict, h: str, z: dict, simple: float, attention: float | None, quote: dict, now: datetime) -> dict:
        market = share["market"]
        got = self.range_model.sigma_d(share["id"], h, market, now) if self.range_model else None
        f = combine.forecast(z, got["sigma_d"] if got else simple, attention, quote["price"], h, self.model)
        if got:
            f["maths"][:0] = [
                {"title": "Daily volatility from the price-range model", "formula": "sigma_d = sqrt(Log-HAR x boosted trees), each fitted to this timeframe",
                 "filled": f"sqrt({got['har']:.6f} x {got['trees']:.6f}), using prices to {got['as_of']}", "result": f"{got['sigma_d']:.6f}"},
                {"title": "For comparison: the simpler formula", "formula": "Exponentially weighted volatility, decay 0.94",
                 "filled": "Not used in this forecast", "result": f"{simple:.6f}"}]
            f["range_model"] = {"name": "Average of Log-HAR and boosted trees", **got, "simple": simple}
        else:
            why = self.range_error if not self.range_model else "this share's price history is missing or behind"
            f["warnings"].append(f"The better price-range model was not used because {why}. The simpler formula was used instead")
            f["range_model"] = {"name": "Exponentially weighted (simpler fallback)", "sigma_d": simple, "simple": simple}
        f["target_date"] = calendars.add_sessions(market, _local(db.from_iso(quote["price_time"]), market), f["h"]).isoformat()
        f["model_version"] = self.model_version()
        return f

    def _plan(self, share: dict, f: dict, cost: float, quote: dict, now: datetime) -> dict:
        """The practice suggestion, with when to buy, when to sell, and how sure the app is."""
        p, market = self.model["params"], share["market"]
        grade = suggest.data_grade(f["factors"], self.model)
        got = suggest.suggestion(f["S"], f["alpha"], cost, quote["stale"], grade)
        if got["label"] == "No view" and not quote["stale"]:
            off = next((x["reason"] for x in f["factors"] if x["key"] in NAMES and not x["available"]), None)
            if off:
                got["reason"] = f"Too much information is missing. {off}."
        df = p["t_df"]["value"]
        beat = float(student_t.sf((math.log1p(cost) - f["mu"]) / (f["sigma_h"] * combine.scale_k(df)), df))
        lo, hi = f["ranges"]["80"]
        if got["label"] == "No view":
            sure = {"level": "None", "why": "There is not enough up-to-date information to have a view."}
        else:
            sure = {"level": "Low", "why": "The app has no scored track record yet, so confidence stays Low however strong the signal looks. "
                                           "It can rise only after its saved forecasts have been checked against what happened."}
        buy = None
        if got["label"] in ("Buy", "Lean buy"):
            buy = {"limit": f["price"] * (1 + 0.25 * f["sigma_h"]), "valid_until": calendars.add_sessions(market, _local(now, market), 1).isoformat()}
        return {**got, "grade": grade, "p_beat_cost": beat, "confidence": sure, "buy": buy,
                "sell": {"lower": lo, "upper": hi, "by": f["target_date"], "signal": -p["signal_threshold"]["value"]}}

    @staticmethod
    def _cases(f: dict, stories: list[dict]) -> dict:
        ids = {i for x in f["factors"] for i in x["story_ids"]}
        used = [s for s in stories if s["id"] in ids and s["direction"]]
        lo, hi = f["ranges"]["80"]

        def trigger(sign: int, word: str) -> str:
            s = next((s for s in used if s["direction"] * sign > 0), None)
            return (f"More news like \"{s['title']}\" could do this" if s else
                    f"No scored story points {word}, so it would take news the app has not seen")

        return {"bear": {"price": lo, "trigger": trigger(-1, "down")}, "bull": {"price": hi, "trigger": trigger(1, "up")},
                "base": {"price": f["mid"], "trigger": "No major surprise: the usual drift plus today's small signals"}}

    @staticmethod
    def _objection(fc: list[dict]) -> str:
        week = next(f for f in fc if f["horizon"] == "1w")
        off = [x["label"].lower() for x in week["factors"] if not x["available"] and x["weight"] > 0]
        return (f"The expected move over a week is {100 * week['mu']:+.2f}%, while a normal week moves about {100 * week['sigma_h']:.1f}% either way, "
                "so chance could easily outweigh the forecast." + (f" It also had to leave out: {', '.join(off)}." if off else ""))

    @staticmethod
    def _would_change(share: dict, fc: list[dict]) -> list[dict]:
        month = fc[-1]
        signal = (f"The 1-month signal rising to +0.5 (now {month['S']:+.2f})" if month["S"] < 0.5 else
                  f"The 1-month signal falling below +0.5 (now {month['S']:+.2f})")
        out = [f"A new scored story about {share['name']}, its sector or world events", signal]
        if any(not x["available"] and x["key"] in NAMES for x in month["factors"]):
            out.append("The missing news factors becoming available")
        out.append("Company results. The free sources do not give the next date, so check the company's own site")
        return [{"text": t, "date": None} for t in out]

    @staticmethod
    def _changed(conn, ticker: str, fc: list[dict], ids: set, stories: list[dict]) -> list[str] | None:
        """Compared with the last saved forecast. None when there is none."""
        out, any_old = [], False
        titles = {s["id"]: s["title"] for s in stories}
        for f in fc:
            r = conn.execute("SELECT payload FROM forecasts WHERE ticker=? AND horizon=? ORDER BY id DESC LIMIT 1", (ticker, f["horizon"])).fetchone()
            if not r:
                continue
            old, any_old = json.loads(r["payload"]), True
            if abs(old["p_up"] - f["p_up"]) >= 0.001:
                was = {x["key"]: x["contribution"] for x in old["factors"]}
                top = max(f["factors"], key=lambda x: abs(x["contribution"] - was.get(x["key"], 0)))
                resized = abs(f["sigma_h"] / old["sigma_h"] - 1) > 0.05 and abs(f["S"] - old["S"]) < 0.02
                why = "the expected size of moves" if resized else top["label"].lower()
                out.append(f"1-{PERIOD[f['horizon']]} chance of rising moved from {old['p_up']:.1%} to {f['p_up']:.1%}. Largest change: {why}")
            if f["horizon"] == "1m":
                new = ids - {i for x in old["factors"] for i in x["story_ids"]}
                out += [f"New story counted: {titles[i]}" for i in sorted(new) if i in titles][:3]
        return out if any_old else None

    def _moves(self, own: dict, mkt: dict, mine: list[dict], market: str) -> dict | None:
        try:
            days, ri, rm = factors.aligned_returns(own, mkt, self.model)
        except NotAvailable:
            return None
        out = {}
        for w in ("day", "week", "month"):
            found = moves.unusual_moves(days, ri, rm, w)[::-1][:25]
            for m in found:
                # From the close before the move began (four hours earlier, for news that leaked late) to its last close.
                a = calendars.session_close_utc(market, calendars.previous_session(market, m["start"])) - timedelta(hours=4)
                b = calendars.session_close_utc(market, m["end"])
                m["stories"] = [public(s) for s in mine if a <= s["_when"] <= b][:6]
            out[w] = found
        return out

    # ---------- all shares ----------

    def rebuild(self, conn) -> None:
        now = self.now().replace(microsecond=0)
        stories = self._stories(conn, now)
        pages = {t: self.build_share(conn, t, now, stories) for t in self.shares}
        self._save(conn, pages, now)

        def interest(t: str) -> tuple:
            p = pages[t]
            if not p["forecasts"]:
                return (-1, 0.0)
            return (max(RANK.get(x["label"], 0) for x in p["plan"].values()), max(abs(f["S"]) for f in p["forecasts"]))

        lead = max(pages, key=interest)
        indices = []
        for market, b in self.bench.items():
            q = self._quote(conn, b["id"], market, now) or {"stale": True, "reason": "No price has arrived yet"}
            indices.append({"id": b["id"], "name": b["name"], **{k: q.get(k) for k in ("price", "change_pct", "price_time", "delay_label", "stale", "reason")}})
        front = {"app_name": "The Stocker Ledger", "now": db.to_iso(now), "categories": [{"key": k, "label": v} for k, v in self.cfg["shares"]["categories"].items()],
                 "indices": indices, "lead_ticker": lead if pages[lead]["forecasts"] else None,
                 "offline_gap": {"hours": self.gap_hours} if self.gap_hours else None, "shares": [p["share"] for p in pages.values()]}
        with self.lock:
            self.pages, self.front = pages, front
            self.news = [public(s) for s in stories if s["_when"] > now - timedelta(days=NEWS_DAYS)]
            self.version += 1

    def _save(self, conn, pages: dict, now: datetime) -> None:
        """One official forecast per share, timeframe and trading day: the first time the app is open between half an
        hour after that day's close and the next opening. A day without the app has none, and is never filled in later."""
        for t, p in pages.items():
            market = p["share"]["market"]
            if not p["forecasts"] or p["share"]["stale"]:
                continue
            session = calendars.last_finished_session(market, now, timedelta(minutes=30))
            close = calendars.session_close_utc(market, session)
            if now >= calendars.session_open_utc(market, calendars.add_sessions(market, session, 1)):
                continue
            if db.from_iso(p["share"]["price_time"]) < close - timedelta(minutes=30):
                continue
            with conn:
                conn.execute("BEGIN IMMEDIATE")  # two rebuilds at once must not both save
                if conn.execute("SELECT 1 FROM forecasts WHERE ticker=? AND official=1 AND made_at >= ?", (t, db.to_iso(close))).fetchone():
                    continue
                for f in p["forecasts"]:
                    payload = {**f, "suggestion": p["plan"][f["horizon"]], "unit": p["share"]["unit"]}
                    conn.execute("INSERT INTO forecasts(ticker,horizon,made_at,official,base_price,base_price_time,target_date,model_version,payload) "
                                 "VALUES(?,?,?,1,?,?,?,?,?)", (t, f["horizon"], db.to_iso(now), f["price"], p["share"]["price_time"], f["target_date"],
                                                               f["model_version"], json.dumps(payload, allow_nan=False)))

    def log_page(self, conn, ticker: str | None) -> dict:
        out = []
        for r in conn.execute("SELECT * FROM forecasts WHERE (? IS NULL OR ticker=?) ORDER BY id DESC LIMIT 600", (ticker, ticker)):
            p = json.loads(r["payload"])
            out.append({k: r[k] for k in ("id", "ticker", "horizon", "made_at", "base_price", "target_date", "model_version")}
                       | {"official": bool(r["official"]), "p_up": p["p_up"], "range80": p["ranges"]["80"], "unit": p.get("unit")})
        return {"rows": out, "gaps": self._gaps(conn)}

    def _gaps(self, conn) -> list[dict]:
        first = conn.execute("SELECT MIN(made_at) FROM forecasts").fetchone()[0]
        if not first:
            return []
        out, now, first = [], self.now(), db.from_iso(first)
        for market in self.bench:
            ids = [s["id"] for s in self.shares.values() if s["market"] == market]
            for d in calendars.sessions_between(market, _local(first, market), calendars.last_finished_session(market, now)):
                a = calendars.session_close_utc(market, d)
                b = calendars.session_open_utc(market, calendars.add_sessions(market, d, 1))
                if a < first or b > now:
                    continue
                span = (db.to_iso(a), db.to_iso(b))
                if conn.execute(f"SELECT 1 FROM forecasts WHERE ticker IN ({','.join('?' * len(ids))}) AND made_at>=? AND made_at<?", (*ids, *span)).fetchone():
                    continue
                ran = conn.execute("SELECT 1 FROM app_sessions WHERE last_alive_at>=? AND started_at<?", span).fetchone()
                out.append({"date": d.isoformat(), "reason": f"{market}: no usable price" if ran else f"{market}: App closed"})
        return sorted(out, key=lambda g: g["date"], reverse=True)

    def sources_page(self, conn) -> dict:
        st = {r["source"]: dict(r) for r in conn.execute("SELECT * FROM source_status")}
        out = []
        for key, s in self.cfg["sources"]["sources"].items():
            r = st.get(key, {})
            on = bool(r["enabled"]) if r else bool(s.get("enabled"))
            last_ok, tried = r.get("last_ok_at"), r.get("last_attempt_at") or ""
            ok = bool(last_ok) and not (r.get("last_error") and tried > last_ok) if on and r else None
            out.append({"key": key, "name": s["name"], "enabled": on, "ok": ok, "last_ok_at": last_ok, "last_error": r.get("last_error"),
                        "permissions": s["permissions"], **{k: s.get(k) for k in ("terms_url", "date_checked", "note")}})
        r = st.get(labeller.KEY, {})
        return {"sources": out, "labeller": {"ok": bool(r.get("last_ok_at")) and not r.get("last_error"), "model": self.cfg["env"].get("STOCKER_MODEL"),
                                             "note": r.get("last_error")},
                "range_model": {"ok": bool(self.range_model), "note": None if self.range_model else f"Not in use because {self.range_error}"}}

    # ---------- background work ----------

    def start(self) -> None:
        conn, now = self.connect(), self.now()
        last = conn.execute("SELECT MAX(last_alive_at) FROM app_sessions").fetchone()[0]
        self.gap_hours = round((now - db.from_iso(last)).total_seconds() / 3600, 1) if last else None
        with conn:
            self.session = conn.execute("INSERT INTO app_sessions(started_at,last_alive_at) VALUES(?,?)", (db.to_iso(now),) * 2).lastrowid
        self.rebuild(conn)
        conn.close()
        for step, seconds in ((self._price_step, 30), (self._news_step, 30), (self._label_step, 20), (self._range_step, 300)):
            t = threading.Thread(target=self._loop, args=(step, seconds), name=step.__name__, daemon=True)
            t.start()
            self.threads.append(t)

    def close(self) -> None:
        self.stop.set()
        self.fresh.set()
        for t in self.threads:
            t.join(3)

    def _loop(self, step, seconds: float) -> None:
        conn = self.connect()
        with httpx.Client() as client:
            while not self.stop.is_set():
                try:
                    step(conn, client)
                except Exception:
                    log.exception("A background update failed and will be tried again")
                (self.fresh if step == self._price_step else self.stop).wait(seconds)
        conn.close()

    def _price_step(self, conn, client) -> None:
        self.fresh.clear()
        with conn:
            conn.execute("UPDATE app_sessions SET last_alive_at=? WHERE id=?", (db.to_iso(self.now()), self.session))
        refresh.refresh_prices(conn, client, self.cfg)
        self.rebuild(conn)

    @staticmethod
    def _count(conn) -> int:
        return conn.execute("SELECT COUNT(*) FROM stories").fetchone()[0]

    def _news_step(self, conn, client) -> None:
        before = self._count(conn)
        refresh.refresh_news(conn, client, self.cfg)
        if self._count(conn) != before:
            self.fresh.set()

    def _label_step(self, conn, client) -> None:
        got = refresh.label_pending(conn, self.cfg)
        if got.get("labelled") or got.get("rejected"):
            self.fresh.set()

    def _range_step(self, conn, client) -> None:
        got = ranges.refresh_bars(refresh._ctx(conn, client, self.cfg))
        if self.range_model is None or got["fetched"]:
            try:
                self.range_model = ranges.RangeModel(conn, self.cfg["shares"])
                self.fresh.set()
            except Exception as e:
                self.range_error = str(e) or type(e).__name__
                log.warning("Price-range model not trained: %s", e)
