"""SQLite storage. Every time is UTC ISO-8601 with whole seconds and a Z, so text order is time order."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices_daily(
  symbol TEXT NOT NULL, date TEXT NOT NULL, close REAL NOT NULL CHECK(close > 0), adj_close REAL CHECK(adj_close > 0),
  volume REAL, currency TEXT NOT NULL CHECK(currency IN ('GBP','USD')),
  unit TEXT NOT NULL CHECK(unit IN ('pence','pounds','dollars','index')),
  source TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(symbol, date));
CREATE TABLE IF NOT EXISTS quotes(
  symbol TEXT PRIMARY KEY, price REAL NOT NULL CHECK(price > 0), prev_close REAL,
  currency TEXT NOT NULL CHECK(currency IN ('GBP','USD')),
  unit TEXT NOT NULL CHECK(unit IN ('pence','pounds','dollars','index')),
  price_time TEXT NOT NULL, fetched_at TEXT NOT NULL, source TEXT NOT NULL,
  delay_label TEXT NOT NULL CHECK(delay_label IN ('Live (IEX only)','Delayed','End of day')));
CREATE TABLE IF NOT EXISTS splits(symbol TEXT NOT NULL, date TEXT NOT NULL, ratio TEXT NOT NULL, PRIMARY KEY(symbol, date));
CREATE TABLE IF NOT EXISTS accounts(
  ticker TEXT NOT NULL, item TEXT NOT NULL, period TEXT NOT NULL CHECK(period IN ('trailing','annual','balance')), as_of TEXT NOT NULL,
  value REAL NOT NULL, currency TEXT NOT NULL CHECK(currency IN ('GBP','USD','EUR')), fetched_at TEXT NOT NULL, PRIMARY KEY(ticker, item, period, as_of));
CREATE TABLE IF NOT EXISTS accounts_basis(
  ticker TEXT NOT NULL, item TEXT NOT NULL, form TEXT NOT NULL, filed TEXT NOT NULL, cik TEXT NOT NULL, how TEXT NOT NULL, PRIMARY KEY(ticker, item));
CREATE TABLE IF NOT EXISTS accounts_checks(
  ticker TEXT NOT NULL, item TEXT NOT NULL, as_of TEXT NOT NULL, ours REAL NOT NULL, official REAL NOT NULL, currency TEXT NOT NULL,
  form TEXT NOT NULL, filed TEXT NOT NULL, cik TEXT NOT NULL, ok INTEGER NOT NULL, PRIMARY KEY(ticker, item));
CREATE TABLE IF NOT EXISTS accounts_status(
  ticker TEXT NOT NULL, part TEXT NOT NULL CHECK(part IN ('figures','official')), tried_at TEXT NOT NULL, error TEXT, PRIMARY KEY(ticker, part));
CREATE TABLE IF NOT EXISTS stories(
  id TEXT PRIMARY KEY, source TEXT NOT NULL, source_story_id TEXT, url TEXT, domain TEXT, title TEXT NOT NULL,
  summary TEXT, published_at TEXT, seen_at TEXT NOT NULL, credibility REAL NOT NULL,
  may_send_to_ai INTEGER NOT NULL DEFAULT 0, cluster_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('news','filing','official')));
CREATE INDEX IF NOT EXISTS ix_stories_published ON stories(published_at);
CREATE INDEX IF NOT EXISTS ix_stories_seen ON stories(seen_at);
CREATE INDEX IF NOT EXISTS ix_stories_cluster ON stories(cluster_id);
CREATE TABLE IF NOT EXISTS story_tickers(story_id TEXT NOT NULL REFERENCES stories(id), ticker TEXT NOT NULL, PRIMARY KEY(story_id, ticker));
CREATE INDEX IF NOT EXISTS ix_story_tickers ON story_tickers(ticker);
CREATE TABLE IF NOT EXISTS story_categories(story_id TEXT NOT NULL REFERENCES stories(id), category TEXT NOT NULL, PRIMARY KEY(story_id, category));
CREATE INDEX IF NOT EXISTS ix_story_categories ON story_categories(category);
CREATE TABLE IF NOT EXISTS story_tone(story_id TEXT PRIMARY KEY REFERENCES stories(id), tone REAL NOT NULL);
CREATE TABLE IF NOT EXISTS gdelt_files(name TEXT PRIMARY KEY, handled_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('read','missing','bad')), kept INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS labels(
  cluster_id TEXT PRIMARY KEY, event_type TEXT, category TEXT, tickers TEXT, direction REAL, relevance REAL, novelty REAL,
  materiality REAL, driver TEXT, reason TEXT, evidence_quote TEXT, labeller_version TEXT NOT NULL, labelled_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('ok','rejected')), reject_reason TEXT);
CREATE INDEX IF NOT EXISTS ix_labels_at ON labels(labelled_at);
CREATE TABLE IF NOT EXISTS source_status(
  source TEXT PRIMARY KEY, last_ok_at TEXT, last_attempt_at TEXT, last_error TEXT, expected_interval_s INTEGER,
  enabled INTEGER NOT NULL DEFAULT 0, calls_today INTEGER NOT NULL DEFAULT 0, calls_day TEXT);
CREATE TABLE IF NOT EXISTS forecasts(
  id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, horizon TEXT NOT NULL CHECK(horizon IN ('1d','1w','1m')),
  made_at TEXT NOT NULL, official INTEGER NOT NULL DEFAULT 0, base_price REAL NOT NULL, base_price_time TEXT NOT NULL,
  target_date TEXT NOT NULL, model_version TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_forecasts ON forecasts(ticker, horizon, made_at);
CREATE TRIGGER IF NOT EXISTS forecasts_no_update BEFORE UPDATE ON forecasts
  BEGIN SELECT RAISE(ABORT, 'forecasts are never edited'); END;
CREATE TRIGGER IF NOT EXISTS forecasts_no_delete BEFORE DELETE ON forecasts
  BEGIN SELECT RAISE(ABORT, 'forecasts are never deleted'); END;
-- INSERT OR REPLACE deletes the old row without firing the delete trigger, so it needs its own guard.
CREATE TRIGGER IF NOT EXISTS forecasts_no_replace BEFORE INSERT ON forecasts
  WHEN NEW.id IS NOT NULL AND EXISTS(SELECT 1 FROM forecasts WHERE id = NEW.id)
  BEGIN SELECT RAISE(ABORT, 'forecasts are never replaced'); END;
CREATE TABLE IF NOT EXISTS results(
  forecast_id INTEGER PRIMARY KEY REFERENCES forecasts(id), status TEXT NOT NULL CHECK(status IN ('scored','no_price')), reason TEXT,
  final_price REAL, ret REAL, index_ret REAL, in50 INTEGER, in80 INTEGER, in95 INTEGER, scored_at TEXT NOT NULL,
  CHECK(status = 'no_price' OR (final_price > 0 AND ret IS NOT NULL AND in80 IS NOT NULL)));
CREATE TRIGGER IF NOT EXISTS results_no_update BEFORE UPDATE ON results BEGIN SELECT RAISE(ABORT, 'results are never edited'); END;
CREATE TRIGGER IF NOT EXISTS results_no_delete BEFORE DELETE ON results BEGIN SELECT RAISE(ABORT, 'results are never deleted'); END;
CREATE TRIGGER IF NOT EXISTS results_no_replace BEFORE INSERT ON results WHEN EXISTS(SELECT 1 FROM results WHERE forecast_id = NEW.forecast_id)
  BEGIN SELECT RAISE(ABORT, 'results are never replaced'); END;
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, ticker TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('buy','sell')),
  horizon TEXT NOT NULL CHECK(horizon IN ('1d','1w','1m')), placed_by TEXT NOT NULL CHECK(placed_by IN ('you','app')), reason TEXT NOT NULL,
  amount REAL CHECK(amount IS NULL OR amount > 0), limit_price REAL, valid_until TEXT, lower REAL, upper REAL, exit_by TEXT, snapshot TEXT,
  buy_id INTEGER REFERENCES orders(id), status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','filled','cancelled')), note TEXT,
  filled_at TEXT, price REAL, unit TEXT, fx REAL, shares REAL, cost REAL, cash REAL, base_day TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ix_orders_one_pending ON orders(ticker) WHERE status = 'pending';
CREATE TRIGGER IF NOT EXISTS orders_no_edit BEFORE UPDATE ON orders WHEN OLD.status <> 'pending'
  BEGIN SELECT RAISE(ABORT, 'finished orders are never edited'); END;
CREATE TRIGGER IF NOT EXISTS orders_no_delete BEFORE DELETE ON orders BEGIN SELECT RAISE(ABORT, 'orders are never deleted'); END;
CREATE TABLE IF NOT EXISTS method_forecasts(
  forecast_id INTEGER NOT NULL REFERENCES forecasts(id), method TEXT NOT NULL, p_up REAL NOT NULL, low80 REAL NOT NULL, high80 REAL NOT NULL,
  low95 REAL NOT NULL, high95 REAL NOT NULL, PRIMARY KEY(forecast_id, method));
CREATE TABLE IF NOT EXISTS algorithms(
  name TEXT NOT NULL, version TEXT NOT NULL, point TEXT NOT NULL, files TEXT NOT NULL, sha TEXT NOT NULL, approved_at TEXT NOT NULL, tests TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('backtest','shadow','active','retired')), shadow_from TEXT, replaced TEXT, note TEXT, PRIMARY KEY(name, version));
CREATE UNIQUE INDEX IF NOT EXISTS ix_algorithms_one_active ON algorithms(point) WHERE status = 'active';
CREATE TRIGGER IF NOT EXISTS algorithms_same_code BEFORE UPDATE OF name, version, point, files, sha ON algorithms
  BEGIN SELECT RAISE(ABORT, 'approved code is never edited'); END;
CREATE TRIGGER IF NOT EXISTS algorithms_no_delete BEFORE DELETE ON algorithms BEGIN SELECT RAISE(ABORT, 'algorithms are never deleted'); END;
CREATE TABLE IF NOT EXISTS lab_tests(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL, point TEXT NOT NULL, period TEXT NOT NULL CHECK(period IN ('choosing','final')),
  made_at TEXT NOT NULL, result TEXT NOT NULL, UNIQUE(name, version, period), FOREIGN KEY(name, version) REFERENCES algorithms(name, version));
CREATE TRIGGER IF NOT EXISTS lab_tests_no_update BEFORE UPDATE ON lab_tests BEGIN SELECT RAISE(ABORT, 'test results are never edited'); END;
CREATE TRIGGER IF NOT EXISTS lab_tests_no_delete BEFORE DELETE ON lab_tests BEGIN SELECT RAISE(ABORT, 'test results are never deleted'); END;
CREATE TABLE IF NOT EXISTS lab_events(id INTEGER PRIMARY KEY, at TEXT NOT NULL, name TEXT NOT NULL, version TEXT NOT NULL, what TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lab_forecasts(
  forecast_id INTEGER NOT NULL REFERENCES forecasts(id), name TEXT NOT NULL, version TEXT NOT NULL, S REAL NOT NULL, p_up REAL NOT NULL,
  low80 REAL NOT NULL, high80 REAL NOT NULL, low95 REAL NOT NULL, high95 REAL NOT NULL, PRIMARY KEY(forecast_id, name, version));
CREATE TRIGGER IF NOT EXISTS lab_forecasts_no_update BEFORE UPDATE ON lab_forecasts BEGIN SELECT RAISE(ABORT, 'forecasts are never edited'); END;
CREATE TRIGGER IF NOT EXISTS lab_forecasts_no_delete BEFORE DELETE ON lab_forecasts BEGIN SELECT RAISE(ABORT, 'forecasts are never deleted'); END;
CREATE TABLE IF NOT EXISTS lab_exits(
  forecast_id INTEGER NOT NULL REFERENCES forecasts(id), name TEXT NOT NULL, version TEXT NOT NULL, day TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(forecast_id, name, version));
-- What the user's own Claude has read and said. labeller_version is the wording of the question, model is who answered.
CREATE TABLE IF NOT EXISTS claude_labels(
  cluster_id TEXT PRIMARY KEY, event_type TEXT, category TEXT, tickers TEXT, direction REAL, relevance REAL, novelty REAL,
  materiality REAL, driver TEXT, reason TEXT, evidence_quote TEXT, labeller_version TEXT NOT NULL, labelled_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('ok','rejected')), reject_reason TEXT, model TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_claude_labels ON claude_labels(labelled_at);
CREATE TABLE IF NOT EXISTS claude_views(
  id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, made_at TEXT NOT NULL, model TEXT NOT NULL, prompt TEXT NOT NULL, views TEXT NOT NULL,
  why TEXT NOT NULL, against TEXT NOT NULL, story_ids TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_claude_views ON claude_views(made_at);
CREATE TRIGGER IF NOT EXISTS claude_views_no_update BEFORE UPDATE ON claude_views BEGIN SELECT RAISE(ABORT, 'views are never edited'); END;
CREATE TRIGGER IF NOT EXISTS claude_views_no_delete BEFORE DELETE ON claude_views BEGIN SELECT RAISE(ABORT, 'views are never deleted'); END;
CREATE TRIGGER IF NOT EXISTS claude_views_no_replace BEFORE INSERT ON claude_views WHEN NEW.id IS NOT NULL AND EXISTS(SELECT 1 FROM claude_views WHERE id = NEW.id)
  BEGIN SELECT RAISE(ABORT, 'views are never replaced'); END;
CREATE TABLE IF NOT EXISTS claude_used(forecast_id INTEGER PRIMARY KEY REFERENCES forecasts(id), view_id INTEGER NOT NULL REFERENCES claude_views(id));
CREATE TRIGGER IF NOT EXISTS claude_used_no_update BEFORE UPDATE ON claude_used BEGIN SELECT RAISE(ABORT, 'views are never edited'); END;
CREATE TRIGGER IF NOT EXISTS claude_used_no_delete BEFORE DELETE ON claude_used BEGIN SELECT RAISE(ABORT, 'views are never deleted'); END;
CREATE TRIGGER IF NOT EXISTS claude_used_no_replace BEFORE INSERT ON claude_used WHEN EXISTS(SELECT 1 FROM claude_used WHERE forecast_id = NEW.forecast_id)
  BEGIN SELECT RAISE(ABORT, 'views are never replaced'); END;
CREATE TABLE IF NOT EXISTS claude_calls(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('read','view')), model TEXT NOT NULL, items INTEGER NOT NULL, seconds REAL,
  input_tokens INTEGER, output_tokens INTEGER, status TEXT NOT NULL CHECK(status IN ('running','ok','limit','failed')), error TEXT);
CREATE INDEX IF NOT EXISTS ix_claude_calls ON claude_calls(at);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, kind TEXT NOT NULL, ticker TEXT,
  text TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS app_sessions(id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, last_alive_at TEXT NOT NULL);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (and create) the database. Use one connection per thread."""
    conn = sqlite3.connect(str(path), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_iso(dt: datetime, *, round_up: bool = False) -> str:
    if dt.tzinfo is None:
        raise ValueError("A time without a timezone cannot be stored")
    dt = dt.astimezone(UTC)
    if round_up and dt.microsecond:
        dt += timedelta(seconds=1)
    return dt.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError("Stored time has no timezone")
    return dt.astimezone(UTC)


def stories_known_at(conn: sqlite3.Connection, when: str | datetime, ticker: str | None = None) -> list[sqlite3.Row]:
    """Stories a forecast made at `when` may use: already seen by the app, and not dated after that moment."""
    t = to_iso(when) if isinstance(when, datetime) else to_iso(from_iso(when))
    sql = "SELECT s.* FROM stories s WHERE s.seen_at <= ? AND (s.published_at IS NULL OR s.published_at <= ?)"
    args: list = [t, t]
    if ticker:
        sql += " AND EXISTS(SELECT 1 FROM story_tickers x WHERE x.story_id = s.id AND x.ticker = ?)"
        args.append(ticker)
    return conn.execute(sql + " ORDER BY COALESCE(s.published_at, s.seen_at) DESC, s.id", args).fetchall()
