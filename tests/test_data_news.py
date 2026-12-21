from datetime import UTC, datetime, timedelta

import httpx
import pytest

from test_data_helpers import NOW, SHARES, SOURCES, add_story, client, make_cfg, status, write_sources
from stocker import db, permissions, refresh
from stocker.adapters import edgar, gdelt
from stocker.adapters.base import PACER
from stocker.adapters.text import clean_text, credibility, headline_tokens, match_categories, match_tickers, safe_url, same_event

S = SHARES["shares"]


@pytest.fixture
def conn():
    PACER.reset()
    return db.connect(":memory:")


def stories(conn):
    return conn.execute("SELECT * FROM stories ORDER BY published_at, title").fetchall()


def art(title, url, seen="20261221T200000Z", domain="reuters.com"):
    return {"url": url, "title": title, "seendate": seen, "domain": domain, "language": "English", "sourcecountry": "United States"}


def rss(*items):
    body = "".join(f"<item><title>{t}</title><link>{u}</link><guid>{u}</guid><pubDate>{d}</pubDate><description>{s}</description></item>" for t, u, d, s in items)
    return httpx.Response(200, content=f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{body}</channel></rss>'.encode())


# ---------- text ----------

@pytest.mark.parametrize("text,want", [
    ("BP raises its dividend", {"BP"}), ("Shares in BP, Shell and Nvidia's rivals", {"BP", "SHEL", "NVDA"}), ("Oil group BP-led venture", {"BP"}),
    ("BPs and bps are not companies", set()), ("bp in small letters", set()), ("Lower your BP with this diet", set()), ("BP 120/80 is normal", set()),
    ("BP and hypertension: new blood pressure rules", set()),
    ("Police probe shell companies", set()), ("Shell companies used to hide cash", set()), ("Shell-shocked fans", set()), ("Taco Shell recall", set()),
    ("Shell profits fall", {"SHEL"}), ("SHELL SHOCK", set()), ("Shellfish exports", set()), ("Bombshell report", set()),
    ("Amazon rainforest fires spread", set()), ("Amazon opens a warehouse", {"AMZN"}), ("Wet AMD eye drug approved", set()), ("AMD unveils a chip", {"AMD"}),
    ("HSBC Championship leaderboard", set()), ("HSBC cuts jobs", {"HSBA"}), ("Boeing BA wins order", set()), ("BAE Systems wins order", {"BA"})])
def test_company_matching(text, want):
    assert match_tickers(text, S) == want


def test_topics():
    assert "world" in match_categories("US widens sanctions on oil tankers")
    assert "economy" in match_categories("Bank of England holds interest rates")
    assert match_categories("Singer announces tour") == set()


def test_untrusted_text_is_reduced_to_plain_text():
    assert clean_text("<b>Shell</b> &amp; BP<script>alert(1)</script>", 100) == "Shell & BP"
    assert clean_text("&lt;img src=x onerror=alert(1)&gt;Hello", 100) == "Hello"
    assert clean_text("&amp;lt;i&amp;gt;x", 100) == "x"
    assert clean_text("a\u202eb\u200bc\x00d", 100) == "abcd"
    assert clean_text("Profit < forecast > cost", 100) == "Profit < forecast > cost"
    assert len(clean_text("word " * 500, 300)) <= 300 and clean_text(None, 10) == ""


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,x", "//x.com/a", "ftp://x.com", "https://user:pw@x.com/", "https://x", None, 'https://x.com/"onclick', "http://[bad"])
def test_only_web_links_are_kept(url):
    assert safe_url(url) is None


def test_tracking_is_removed():
    assert safe_url("https://X.com/a?utm_source=rss&id=3#top") == "https://x.com/a?id=3"


def test_credibility_tiers():
    t = SOURCES["credibility"]
    assert credibility("www.sec.gov", t) == 1 and credibility("uk.reuters.com", t) == 0.9 and credibility("news.sky.com", t) == 0.8
    assert credibility("notreuters.com", t) == 0.2 and credibility("someblog.net", t) == 0.2 and credibility(None, t) == 0.2 and credibility("x.com", t) <= 0.2


def same(a, b):
    return same_event(headline_tokens(a), headline_tokens(b))


def test_grouping_of_headlines():
    assert same("Nvidia beats forecasts as data centre sales double - Reuters", "Nvidia beats forecasts as data centre sales double")
    assert same("AstraZeneca wins US approval for breast cancer drug", "AstraZeneca wins approval in US for breast cancer drug | Sky News")
    assert not same("BP raises full year profit forecast after strong oil trading", "BP cuts full year profit forecast after strong oil trading")
    assert not same("Pfizer to cut 500 jobs at its Kent research site", "Pfizer to cut 900 jobs at its Kent research site")
    assert not same("Shell denies it is in talks to buy rival BP", "Shell is in talks to buy rival BP")
    assert not same("Shell shares fall", "Shell shares rise")


# ---------- permissions ----------

def test_permissions_default_to_no(tmp_path, monkeypatch):
    assert permissions.allowed("edgar", "send_to_ai", "www.sec.gov") and permissions.allowed("edgar", "may_send_to_ai", "www.sec.gov")
    for source in ("bbc", "guardian", "alpaca", "yahoo", "x", "rns", "fed", "nobody", None):
        assert not permissions.allowed(source, "send_to_ai", "reuters.com")
    assert not permissions.allowed("edgar", "sell") and not permissions.allowed("edgar", None)
    write_sources(tmp_path, monkeypatch, lambda d: d["sources"]["edgar"]["permissions"].update(may_send_to_ai="yes", may_store=1))
    assert not permissions.allowed("edgar", "send_to_ai", "sec.gov") and not permissions.allowed("edgar", "store")
    monkeypatch.setattr(permissions, "SOURCES_PATH", tmp_path / "gone.json")
    assert not permissions.allowed("edgar", "display")


@pytest.mark.parametrize("domain", ["bbc.co.uk", "www.bbc.com", "feeds.bbci.co.uk", "WWW.BBC.CO.UK.", "https://www.bbc.co.uk/news/1", "theguardian.com", "amp.theguardian.com",
                                    "www-bbc-co-uk.cdn.example.org", "londonstockexchange.com", "www.investegate.co.uk", "uk.advfn.com", "lse.co.uk", "https://bbc.co.uk:443/x", None, ""])
def test_blocked_or_unknown_publishers_never_go_to_ai(domain):
    assert not permissions.allowed("gdelt", "send_to_ai", domain)


def test_ordinary_publishers_may_go_to_ai():
    assert permissions.allowed("gdelt", "send_to_ai", "reuters.com") and permissions.allowed("gdelt", "send_to_ai", "https://abbc-news.com/x")


# ---------- EDGAR ----------

def filings(cik, *rows, tickers=("NVDA",)):
    keys = ("accessionNumber", "acceptanceDateTime", "form", "items")
    return {"cik": cik, "name": "X", "tickers": list(tickers), "filings": {"recent": {k: [r[i] for r in rows] for i, k in enumerate(keys)}, "files": []}}


def test_edgar_titles_links_and_times(conn):
    data = filings("0001045810", ("0001045810-26-000001", "2026-12-18T21:05:00.000Z", "8-K", "2.02,9.01"), ("0001045810-26-000002", "2026-12-17T22:05:00.000Z", "4", ""),
                   ("0001045810-26-000003", "2026-12-16T12:00:00.000Z", "8-K", "5.02,8.01"), ("0001045810-26-000004", "2026-12-15T12:00:00.000Z", "10-Q", ""),
                   ("bad", "2026-12-15T12:00:00.000Z", "8-K", ""), ("0001045810-20-000005", "2020-12-15T12:00:00.000Z", "8-K", "8.01"))
    c = client(lambda r: data)
    cfg = make_cfg(only=["edgar"], tickers=["NVDA"], env={"SEC_CONTACT": "contact-from-env"})
    assert refresh.refresh_news(conn, c, cfg)["new"] == 3
    q, m, r = stories(conn)
    assert r["title"] == "Nvidia reported financial results (8-K)" and q["title"] == "Nvidia filed its quarterly report (10-Q)"
    assert m["title"] == "Nvidia announced a change of directors or senior managers and reported another event it considers important (8-K)"
    assert r["url"] == "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000001/0001045810-26-000001-index.htm"
    assert (r["published_at"], r["seen_at"], r["kind"], r["credibility"], r["may_send_to_ai"]) == ("2026-12-18T21:05:00Z", "2026-12-21T22:00:00Z", "filing", 1.0, 1)
    assert "contact-from-env" in c.calls[0].headers["user-agent"]


def test_edgar_user_agent_names_nobody_by_default(conn):
    c = client(lambda r: filings("1"))
    refresh.refresh_news(conn, c, make_cfg(only=["edgar"], tickers=["NVDA"]))
    assert "@" not in c.calls[0].headers["user-agent"] and "Stocker" in c.calls[0].headers["user-agent"]


def test_edgar_follows_exxon_to_its_new_number_and_warns_when_a_ticker_is_gone(conn):
    c = client(lambda r: filings("2115436", tickers=("XOM",)) if "0002115436" in str(r.url) else filings("34088", tickers=()))
    assert refresh.refresh_news(conn, c, make_cfg(only=["edgar"], tickers=["XOM"]))["errors"] == [] and len(c.calls) == 2
    cfg = make_cfg(only=["edgar"], tickers=["NVDA"])
    out = refresh.refresh_news(conn, client(lambda r: filings("1", tickers=())), {**cfg, "force": True})
    assert "no longer lists" in out["errors"][0]


def test_many_items_are_summarised():
    t = edgar.title_for("Exxon Mobil", "8-K", "8-K", "1.01,2.01,3.01,3.03,5.02,5.03,9.01")
    assert t.endswith("and reported 3 other matters (8-K)") and len(t) < 300


# ---------- GDELT ----------

def test_gdelt_queries_fit_and_name_every_share():
    ctx = refresh._ctx(None, None, make_cfg())
    qs = gdelt.queries(ctx)
    assert max(map(len, qs)) <= gdelt.MAX_QUERY and len(qs) <= 6
    assert '"BP"' not in " ".join(qs)  # GDELT refuses two-letter words
    for s in S:
        assert any(f'"{t}"'.replace("-", " ") in q for q in qs for t in SOURCES["sources"]["gdelt"]["search_terms"].get(s["id"], s["aliases"]))


def test_gdelt_stories_are_filtered_tagged_and_paced(conn):
    reply = {"articles": [art("Nvidia ' s sales rise 5 % , beating forecasts", "https://www.reuters.com/a?utm_source=x"),
                          art("Singer announces a new world tour today", "https://www.reuters.com/b"),
                          art("US widens sanctions on oil tankers", "https://www.reuters.com/c"), art("US widens sanctions on oil tankers again", "https://someblog.net/c"),
                          art("BP cuts jobs in the North Sea region", "https://www.bbc.co.uk/news/1", domain="bbc.co.uk"), art("Nvidia link is unsafe here", "javascript:alert(1)")]}
    cfg = make_cfg(only=["gdelt"])
    out = refresh.refresh_news(conn, client(lambda r: reply), cfg)
    got = {s["title"]: s for s in stories(conn)}
    assert out["ok"] and set(got) == {"Nvidia's sales rise 5%, beating forecasts", "US widens sanctions on oil tankers", "BP cuts jobs in the North Sea region"}
    assert got["BP cuts jobs in the North Sea region"]["may_send_to_ai"] == 0 and got["US widens sanctions on oil tankers"]["may_send_to_ai"] == 1
    assert len(cfg["t"]["slept"]) >= 4 and min(cfg["t"]["slept"]) >= 5


def test_gdelt_429_backs_off_and_does_not_retry_at_once(conn):
    c = client(lambda r: httpx.Response(429, text="Please limit requests to one every 5 seconds"))
    cfg = make_cfg(only=["gdelt"])
    out = refresh.refresh_news(conn, c, cfg)
    assert not out["ok"] and len(c.calls) == 1 and "slow down" in status(conn, "gdelt")["last_error"]
    cfg["force"] = True
    refresh.refresh_news(conn, c, cfg)
    assert len(c.calls) == 1  # still waiting
    cfg["t"]["mono"] += 3600
    refresh.refresh_news(conn, c, cfg)
    assert len(c.calls) == 2


def test_gdelt_odd_replies(conn):
    ctx = refresh._ctx(conn, None, make_cfg())
    assert gdelt.parse("{}", ctx) == []
    ok = gdelt.parse('{"articles":[{"url":"https://reuters.com/a","title":"Nvidia \\q wins a large order","seendate":"20261221T200000Z"}]}', ctx)
    assert ok[0].tickers == {"NVDA"} and ok[0].published_at == datetime(2026, 12, 21, 20, tzinfo=UTC)
    with pytest.raises(Exception, match="refused the search"):
        gdelt.parse("Your query was too short or too long.", ctx)


# ---------- feeds and Alpaca news ----------

def test_rss_and_atom_feeds(conn):
    atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>tag:1</id><title>Budget date &lt;b&gt;announced&lt;/b&gt;</title>
      <link rel="self" href="https://www.gov.uk/self"/><link rel="alternate" href="https://www.gov.uk/n/1"/><updated>2026-12-21T09:00:00+00:00</updated></entry></feed>"""

    def reply(r):
        if "gov.uk" in r.url.host:
            return httpx.Response(200, content=atom)
        return rss(("Glencore to cut copper output", "https://www.bbc.co.uk/news/1", "Mon, 21 Dec 2026 10:00:00 +0100", "&lt;p&gt;Summary&lt;/p&gt;"),
                   ("Future event", "https://www.bbc.co.uk/news/2", "Tue, 29 Dec 2026 10:00:00 GMT", ""))
    assert refresh.refresh_news(conn, client(reply), make_cfg(only=["bbc", "govuk"]))["errors"] == []
    got = {s["title"]: s for s in stories(conn)}
    assert set(got) == {"Budget date announced", "Glencore to cut copper output"}
    g = got["Glencore to cut copper output"]
    assert (g["published_at"], g["summary"], g["may_send_to_ai"], g["source"]) == ("2026-12-21T09:00:00Z", "Summary", 0, "bbc")
    assert got["Budget date announced"]["kind"] == "official" and got["Budget date announced"]["url"] == "https://www.gov.uk/n/1"
    cats = {r[0] for r in conn.execute("SELECT category FROM story_categories WHERE story_id=?", (g["id"],))}
    assert "materials" in cats


@pytest.mark.parametrize("content", [b"<html><body>Sorry</body></html>", b"not xml", b'<!DOCTYPE x [<!ENTITY a "b">]><rss><channel/></rss>'])
def test_bad_feeds_are_recorded(conn, content):
    out = refresh.refresh_news(conn, client(lambda r: httpx.Response(200, content=content)), make_cfg(only=["fed", "boe"]))
    assert not out["ok"] and status(conn, "fed")["last_error"] and status(conn, "boe")["last_error"] and stories(conn) == []


def test_guardian_uses_its_api_with_a_key(conn):
    def reply(r):
        assert r.url.host == "content.guardianapis.com" and r.url.params["api-key"] == "g"
        return {"response": {"status": "ok", "results": [{"id": "business/1", "webTitle": "HSBC cuts jobs", "webUrl": "https://www.theguardian.com/business/1",
                                                          "webPublicationDate": "2026-12-21T08:00:00Z", "sectionId": "business"}]}}
    refresh.refresh_news(conn, client(reply), make_cfg(only=["guardian"], env={"GUARDIAN_API_KEY": "g"}))
    assert stories(conn)[0]["title"] == "HSBC cuts jobs" and stories(conn)[0]["may_send_to_ai"] == 0


def test_alpaca_news(conn):
    item = {"id": 5, "headline": "Nvidia wins order", "summary": "Text", "created_at": "2026-12-21T08:00:00Z", "url": "https://www.benzinga.com/5", "symbols": ["NVDA"]}
    many = {**item, "id": 6, "headline": "Ten stocks to watch", "symbols": ["NVDA", "AMD", "A", "B", "C", "D"]}
    pages = {None: {"news": [item], "next_page_token": "p2"}, "p2": {"news": [many], "next_page_token": None}}
    c = client(lambda r: pages[r.url.params.get("page_token")])
    refresh.refresh_news(conn, c, make_cfg(only=["alpaca"], env={"ALPACA_KEY_ID": "k", "ALPACA_SECRET_KEY": "s"}))
    assert len(stories(conn)) == 2 and all(s["may_send_to_ai"] == 0 for s in stories(conn))
    assert [tuple(r) for r in conn.execute("SELECT ticker FROM story_tickers")] == [("NVDA",)]


# ---------- the whole round ----------

def test_every_source_can_be_off_and_the_round_carries_on(conn):
    c = client(lambda r: httpx.Response(500))
    out = refresh.refresh_news(conn, c, make_cfg(only=[]))
    assert out["ok"] and c.calls == []
    keys = set(SOURCES["sources"]) - {"yahoo"}
    assert {r["source"] for r in conn.execute("SELECT source FROM source_status WHERE enabled=0 AND last_error LIKE 'Switched off%'")} == keys


def test_x_stays_off_even_if_switched_on(conn):
    c = client(lambda r: {})
    refresh.refresh_news(conn, c, make_cfg(only=["x"]))
    assert c.calls == [] and status(conn, "x")["enabled"] == 0 and status(conn, "x")["last_error"]


def test_one_broken_source_does_not_stop_the_next(conn):
    def reply(r):
        if "federalreserve" in r.url.host:
            raise httpx.ReadTimeout("slow")
        return rss(("Bank Rate held", "https://www.bankofengland.co.uk/1", "Mon, 21 Dec 2026 12:00:00 GMT", ""))
    out = refresh.refresh_news(conn, client(reply), make_cfg(only=["fed", "boe"]))
    assert out["sources"]["fed"] == "failed" and out["sources"]["boe"] == "1 new"
    assert "Could not reach" in status(conn, "fed")["last_error"] and status(conn, "boe")["last_ok_at"]


def test_a_broken_database_does_not_raise():
    conn = db.connect(":memory:")
    conn.close()
    cl = client(lambda r: {})
    assert not refresh.refresh_news(conn, cl, make_cfg())["ok"] and not refresh.refresh_prices(conn, cl, make_cfg())["ok"] and not refresh.label_pending(conn, make_cfg())["ok"]


def test_polling_interval_is_respected(conn):
    c = client(lambda r: rss(("Bank Rate held", "https://www.bankofengland.co.uk/1", "Mon, 21 Dec 2026 12:00:00 GMT", "")))
    cfg = make_cfg(only=["boe"])
    for minutes, calls in ((0, 1), (5, 1), (11, 2)):
        cfg["t"]["now"] += timedelta(minutes=minutes)
        refresh.refresh_news(conn, c, cfg)
        assert len(c.calls) == calls


def test_duplicates_are_grouped_and_seen_time_is_never_moved(conn):
    first = [art("Nvidia beats forecasts as data centre sales double", "https://www.reuters.com/1", "20261221T190000Z")]
    cfg = make_cfg(only=["gdelt"], tickers=["NVDA"])
    cfg["sources"]["sources"]["gdelt"]["world_queries"] = []
    refresh.refresh_news(conn, client(lambda r: {"articles": first}), cfg)
    later = first + [art("Nvidia beats forecasts as data centre sales double - AP", "https://apnews.com/2", "20261221T200000Z"),
                     art("Nvidia beats forecasts as data centre sales double", "https://www.cnbc.com/3", "20261217T200000Z")]
    cfg["t"]["now"] = NOW + timedelta(hours=1)
    assert refresh.refresh_news(conn, client(lambda r: {"articles": later}), cfg)["new"] == 2
    old, one, copy = stories(conn)
    assert one["seen_at"] == "2026-12-21T22:00:00Z" and copy["seen_at"] == "2026-12-21T23:00:00Z"
    assert copy["cluster_id"] == one["cluster_id"] and old["cluster_id"] != one["cluster_id"]  # four days apart is not the same event


def test_contradictory_headlines_stay_separate(conn):
    reply = {"articles": [art("BP raises full year profit forecast after strong oil trading", "https://www.reuters.com/1"),
                          art("BP cuts full year profit forecast after strong oil trading", "https://www.ft.com/2")]}
    refresh.refresh_news(conn, client(lambda r: reply), make_cfg(only=["gdelt"]))
    assert len({s["cluster_id"] for s in stories(conn)}) == 2


def test_forecasts_only_see_what_was_known_then(conn):
    t = NOW
    add_story(conn, "early", published=t - timedelta(hours=3), seen=t - timedelta(hours=2))
    add_story(conn, "seen_late", published=t - timedelta(hours=3), seen=t + timedelta(seconds=1))
    add_story(conn, "dated_later", published=t + timedelta(minutes=5), seen=t - timedelta(minutes=1))
    assert [s["id"] for s in db.stories_known_at(conn, t)] == ["early"]
    assert [s["id"] for s in db.stories_known_at(conn, "2026-12-21T22:00:00+00:00", "NVDA")] == ["early"]
    assert db.stories_known_at(conn, t, "BP") == []


def test_seen_time_rounds_up():
    assert db.to_iso(datetime(2026, 12, 21, 1, 2, 3, 5, tzinfo=UTC), round_up=True) == "2026-12-21T01:02:04Z"


def test_storing_news_needs_permission(conn, tmp_path, monkeypatch):
    write_sources(tmp_path, monkeypatch, lambda d: d["sources"]["bbc"]["permissions"].update(may_store=False))
    c = client(lambda r: rss())
    refresh.refresh_news(conn, c, make_cfg(only=["bbc"]))
    assert c.calls == [] and "Permissions" in status(conn, "bbc")["last_error"]


def test_env_file(tmp_path, monkeypatch):
    for k in refresh.ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    (tmp_path / ".env").write_text('# note\nSTOCKER_MODEL="m:1"\nEMPTY=\nexport SEC_CONTACT=someone\n', encoding="utf-8")
    assert refresh.read_env(tmp_path / ".env") == {"STOCKER_MODEL": "m:1", "SEC_CONTACT": "someone"}
