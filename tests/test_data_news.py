import io
import re
import zipfile
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from test_data_helpers import NOW, SHARES, SOURCES, add_story, client, make_cfg, status, write_sources
from stocker import db, permissions, refresh
from stocker.adapters import edgar, gdelt, gdelt_search
from stocker.adapters.base import PACER, forget
from stocker.adapters.text import clean_text, credibility, headline_tokens, match_categories, match_tickers, safe_url, same_event

# Names that are hard to match. They were followed until 30 December 2026, and the matching rules must still cope with names like them.
HARD = [{"id": i, "category": c, "aliases": a} for i, c, a in (
    ("BP", "energy", ["BP"]), ("SHEL", "energy", ["Shell plc", "Shell"]), ("HSBA", "banks", ["HSBC"]), ("BARC", "banks", ["Barclays"]), ("LLOY", "banks", ["Lloyds Bank", "Lloyds"]),
    ("BA", "defence", ["BAE Systems"]), ("RR", "defence", ["Rolls-Royce"]), ("TSCO", "consumer", ["Tesco"]), ("NG", "utilities", ["National Grid"]), ("SSE", "utilities", ["SSE"]),
    ("ANTO", "materials", ["Antofagasta plc"]))]
S = SHARES["shares"] + HARD


@pytest.fixture
def conn():
    PACER.reset()
    forget("boe")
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
    ("HSBC Championship leaderboard", set()), ("HSBC cuts jobs", {"HSBA"}), ("Boeing BA wins order", {"BA.US"}), ("BAE Systems wins order", {"BA"}),
    ("Raised AMD 50 million from investors", set()), ("A grant of 50 million AMD ", set()), ("AMD 3 chips and 50 million sold", {"AMD"}),
    ("JPMorgan cuts target on Nvidia", {"NVDA"}), ("HSBC analysts see gold rising", set()), ("BP downgraded by JPMorgan", {"BP"}),
    ("JPMorgan raises Shell price target to 3,000p", {"SHEL"}), ("JPMorgan raises its dividend", {"JPM"}), ("JPMorgan cuts 500 jobs", {"JPM"}),
    ("HSBC upgraded to buy by Citi", {"HSBA"})])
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
    assert not same("Chevron raises full year profit forecast after strong oil trading", "Chevron cuts full year profit forecast after strong oil trading")
    assert not same("Pfizer to cut 500 jobs at its Kent research site", "Pfizer to cut 900 jobs at its Kent research site")
    assert not same("Shell denies it is in talks to buy rival BP", "Shell is in talks to buy rival BP")
    assert not same("Shell shares fall", "Shell shares rise")


# ---------- permissions ----------

def test_permissions_default_to_no(tmp_path, monkeypatch):
    assert permissions.allowed("edgar", "send_to_ai", "www.sec.gov") and permissions.allowed("edgar", "may_send_to_ai", "www.sec.gov")
    for source in ("bbc", "guardian", "alpaca", "treasury", "x", "rns", "fed", "nobody", None):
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


# ---------- GDELT 15-minute files ----------

def page(title, url, *, when="20261221214500", tone="-2.5,1,3", author="", published="", domain=None):
    r = [""] * 27
    r[0], r[1], r[2], r[3], r[4], r[15] = when + "-1", when, "1", domain or url.split("/")[2], url, tone
    r[26] = (f"<PAGE_AUTHORS>{author}</PAGE_AUTHORS>" if author else "") + (f"<PAGE_PRECISEPUBTIMESTAMP>{published}</PAGE_PRECISEPUBTIMESTAMP>" if published else "") + f"<PAGE_TITLE>{title}</PAGE_TITLE>"
    return "\t".join(r)


def zipped(*lines, name="x.gkg.csv", files=1):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(files):
            z.writestr(f"{i}{name}", "\n".join(lines) + "\n")
    return out.getvalue()


def files_cfg(hours=0.25, **kw):
    cfg = make_cfg(only=["gdelt"], **kw)
    cfg["sources"]["sources"]["gdelt"] |= {"catch_up_hours": hours, "long_catch_up_hours": 0}
    return cfg


def test_after_days_away_older_news_is_read_from_one_file_an_hour(conn):
    cfg = files_cfg(1)
    cfg["sources"]["sources"]["gdelt"]["long_catch_up_hours"] = 5
    ctx = refresh._ctx(conn, None, cfg)
    got = gdelt.due_files(ctx)
    assert len(got) == 4 + 4 and got == sorted(got, reverse=True) and all(x.endswith("0000") for x in got[4:])


def test_file_stories_are_filtered_tagged_and_dated(conn):
    body = zipped(
        page("Nvidia&#x27;s sales rise 5%, beating forecasts", "https://www.reuters.com/a?utm_source=x", published="20261221180000"),
        page("Singer announces a new world tour today", "https://www.reuters.com/b"),
        page("US widens sanctions on oil tankers", "https://someblog.net/c"),
        page("US widens sanctions on more oil tankers", "https://localpaper.net/c", author="Matthew Brown;Associated Press"),
        page("Pfizer cuts jobs in the North East region", "https://www.bbc.co.uk/news/1"),
        page("Pfizer vaccine trial begins in Leeds", "https://localpaper.net/p", author="Jane Doe, BBC News"),
        page("JPMorgan to open ten new branches in Wales", "https://mirror.example.org/h", domain="theguardian.com"),
        page("Exxon to sell its solar business", "https://www.standard.co.uk/2026/04/02/exxon-solar"),
        page("Nvidia dated in the future by its site", "https://www.reuters.com/f", published="20270101000000"),
        page("Nvidia link is unsafe here", "javascript:alert(1)//x"), "too\tshort")
    out = refresh.refresh_news(conn, client(lambda r: httpx.Response(200, content=body)), files_cfg())
    got = {s["title"]: s for s in stories(conn)}
    assert out["ok"] and out["errors"] == []
    assert set(got) == {"Nvidia's sales rise 5%, beating forecasts", "US widens sanctions on more oil tankers", "Pfizer cuts jobs in the North East region",
                        "Pfizer vaccine trial begins in Leeds", "JPMorgan to open ten new branches in Wales", "Nvidia dated in the future by its site"}
    n = got["Nvidia's sales rise 5%, beating forecasts"]
    assert n["published_at"] == "2026-12-21T18:00:00Z" and n["seen_at"] == "2026-12-21T22:00:00Z" and n["url"] == "https://www.reuters.com/a"
    assert got["Nvidia dated in the future by its site"]["published_at"] == "2026-12-21T21:45:00Z"
    assert got["US widens sanctions on more oil tankers"]["credibility"] == 0.6 and n["credibility"] == 0.9
    assert {t for t, s in got.items() if not s["may_send_to_ai"]} == {
        "Pfizer cuts jobs in the North East region", "Pfizer vaccine trial begins in Leeds", "JPMorgan to open ten new branches in Wales"}
    assert conn.execute("SELECT DISTINCT tone FROM story_tone").fetchall()[0][0] == -2.5


def test_an_old_page_read_again_keeps_its_old_date():
    ctx = refresh._ctx(None, None, make_cfg())
    old = gdelt.parse_line(page("Nvidia opens a new design centre", "https://www.reuters.com/2026/12/10/nvidia"), ctx)
    new = gdelt.parse_line(page("Nvidia opens a new design centre", "https://www.reuters.com/2026/12/21/nvidia"), ctx)
    assert old.published_at == datetime(2026, 12, 10, 23, 59, tzinfo=UTC) and new.published_at == datetime(2026, 12, 21, 21, 45, tzinfo=UTC)
    assert gdelt.parse_line(page("Nvidia opens a new design centre", "https://www.reuters.com/a", tone="nan"), ctx).tone is None


def test_files_are_read_newest_first_and_only_once(conn):
    c = client(lambda r: httpx.Response(200, content=zipped(page("A quiet day in the village hall", "https://x.org/1"))))
    cfg = files_cfg(hours=3)  # 12 files, 8 in one pass
    refresh.refresh_news(conn, c, cfg)
    names = [r.url.path.split("/")[-1][:14] for r in c.calls]
    assert names[0] == "20261221220000" and names == sorted(names, reverse=True) and len(names) == 8
    refresh.refresh_news(conn, c, cfg)   # still behind, so it carries on at once
    assert len(c.calls) == 12 and len({str(r.url) for r in c.calls}) == 12
    assert refresh.refresh_news(conn, c, cfg)["sources"]["gdelt"] == "not due" and len(c.calls) == 12


def test_a_file_not_there_yet_is_tried_again_and_an_old_one_is_given_up(conn):
    def reply(r):
        return httpx.Response(200, content=zipped("")) if "20261221214500" in r.url.path else httpx.Response(404)
    cfg = files_cfg(hours=3)
    assert refresh.refresh_news(conn, client(reply), cfg)["ok"]
    cfg["force"] = True
    refresh.refresh_news(conn, client(reply), cfg)
    got = dict(tuple(r) for r in conn.execute("SELECT name, status FROM gdelt_files"))
    assert got["20261221214500"] == "read" and "20261221220000" not in got and "20261221213000" not in got
    assert "missing" not in got.values() or min(k for k, v in got.items() if v == "missing") < "20261221200000"


def test_silence_from_gdelt_does_not_look_healthy(conn):
    out = refresh.refresh_news(conn, client(lambda r: httpx.Response(404)), files_cfg())
    assert not out["ok"] and "over two hours" in status(conn, "gdelt")["last_error"] and not status(conn, "gdelt")["last_ok_at"]
    down = client(lambda r: httpx.Response(500))
    cfg = files_cfg(hours=3)
    cfg["force"] = True
    assert not refresh.refresh_news(conn, down, cfg)["ok"] and len(down.calls) == 1


@pytest.mark.parametrize("body, words", [(b"not a zip", "damaged"), (zipped("a\tb"), "layout has changed"), (zipped("", files=2), "exactly one table")])
def test_bad_files_are_reported(body, words):
    with pytest.raises(Exception, match=words):
        gdelt.parse(body, refresh._ctx(None, None, make_cfg()))


def test_a_zip_that_unpacks_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(gdelt, "MAX_UNZIPPED", 1000)
    with pytest.raises(Exception, match="too large"):
        gdelt.parse(zipped("a" * 5000), refresh._ctx(None, None, make_cfg()))


def test_stories_are_kept_if_storing_them_fails(conn, monkeypatch):
    c = client(lambda r: httpx.Response(200, content=zipped(page("Nvidia wins a large new order", "https://www.reuters.com/1"))))
    with monkeypatch.context() as m:
        m.setattr(refresh, "store_stories", lambda *a: 1 / 0)
        assert not refresh.refresh_news(conn, c, files_cfg())["ok"]
    assert conn.execute("SELECT COUNT(*) FROM gdelt_files").fetchone()[0] == 0  # so the file is read again


# ---------- GDELT search (backup) ----------

def test_search_queries_fit_and_name_every_share():
    ctx = refresh._ctx(None, None, make_cfg())
    qs = gdelt_search.queries(ctx)
    assert max(map(len, qs)) <= gdelt_search.MAX_QUERY and len(qs) <= 8
    assert '"BP"' not in " ".join(qs)  # GDELT refuses two-letter words
    for s in (s for s in SHARES["shares"] if s.get("core")):  # the files, which are the main source, are searched for all of them
        assert any(f'"{t}"'.replace("-", " ") in q for q in qs for t in SOURCES["sources"]["gdelt_search"]["search_terms"].get(s["id"], s["aliases"]))


def test_search_stories_are_filtered_tagged_and_paced(conn):
    reply = {"articles": [art("Nvidia ' s sales rise 5 % , beating forecasts", "https://www.reuters.com/a?utm_source=x"),
                          art("Singer announces a new world tour today", "https://www.reuters.com/b"),
                          art("US widens sanctions on oil tankers", "https://www.reuters.com/c"), art("US widens sanctions on oil tankers again", "https://someblog.net/c"),
                          art("Pfizer cuts jobs in the North East region", "https://www.bbc.co.uk/news/1", domain="bbc.co.uk"), art("Nvidia link is unsafe here", "javascript:alert(1)")]}
    cfg = make_cfg(only=["gdelt_search"])
    out = refresh.refresh_news(conn, client(lambda r: reply), cfg)
    got = {s["title"]: s for s in stories(conn)}
    assert out["ok"] and set(got) == {"Nvidia's sales rise 5%, beating forecasts", "US widens sanctions on oil tankers", "Pfizer cuts jobs in the North East region"}
    assert got["Pfizer cuts jobs in the North East region"]["may_send_to_ai"] == 0 and got["US widens sanctions on oil tankers"]["may_send_to_ai"] == 1
    assert len(cfg["t"]["slept"]) >= 4 and min(cfg["t"]["slept"]) >= 5


def test_search_429_backs_off_and_does_not_retry_at_once(conn):
    c = client(lambda r: httpx.Response(429, text="Please limit requests to one every 5 seconds"))
    cfg = make_cfg(only=["gdelt_search"])
    out = refresh.refresh_news(conn, c, cfg)
    assert not out["ok"] and len(c.calls) == 1 and "slow down" in status(conn, "gdelt_search")["last_error"]
    cfg["force"] = True
    refresh.refresh_news(conn, c, cfg)
    assert len(c.calls) == 1  # still waiting
    cfg["t"]["mono"] += 3600
    refresh.refresh_news(conn, c, cfg)
    assert len(c.calls) == 2


def test_search_odd_replies(conn):
    ctx = refresh._ctx(conn, None, make_cfg())
    assert gdelt_search.parse("{}", ctx) == []
    ok = gdelt_search.parse('{"articles":[{"url":"https://reuters.com/a","title":"Nvidia \\q wins a large order","seendate":"20261221T200000Z"}]}', ctx)
    assert ok[0].tickers == {"NVDA"} and ok[0].published_at == datetime(2026, 12, 21, 20, tzinfo=UTC)
    with pytest.raises(Exception, match="refused the search"):
        gdelt_search.parse("Your query was too short or too long.", ctx)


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
    refresh.refresh_news(conn, c, make_cfg(only=["alpaca"], env={"ALPACA_KEY_ID": "k", "ALPACA_SECRET_KEY": "s"}))
    assert c.calls[0].url.params["start"] == "2026-12-18T22:00:00Z" and c.calls[-1].url.params["start"] == "2026-12-21T07:50:00Z"


# ---------- the whole round ----------

def test_every_source_can_be_off_and_the_round_carries_on(conn):
    c = client(lambda r: httpx.Response(500))
    out = refresh.refresh_news(conn, c, make_cfg(only=[]))
    assert out["ok"] and c.calls == []
    keys = set(SOURCES["sources"]) - {"treasury", "ecb"}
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
    for seconds, calls in ((0, 1), (30, 1), (31, 2)):
        cfg["t"]["now"] += timedelta(seconds=seconds)
        refresh.refresh_news(conn, c, cfg)
        assert len(c.calls) == calls


def test_an_unchanged_feed_is_not_downloaded_again(conn, monkeypatch):
    def reply(r):
        if r.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        page = rss(("Bank Rate held", "https://www.bankofengland.co.uk/1", "Mon, 21 Dec 2026 12:00:00 GMT", ""))
        return httpx.Response(200, content=page.content, headers={"etag": '"v1"'})
    c, cfg = client(reply), {**make_cfg(only=["boe"]), "force": True}
    feeds_n = len(cfg["sources"]["sources"]["boe"]["feeds"])
    assert refresh.refresh_news(conn, c, cfg)["new"] == 1
    out = refresh.refresh_news(conn, c, cfg)
    assert out["ok"] and out["new"] == 0 and len(c.calls) == 2 * feeds_n and c.calls[-1].headers["if-none-match"] == '"v1"'
    # When storing fails, the page is asked for in full next time, so nothing is lost.
    forget("boe")
    for table in ("story_categories", "story_tickers", "stories"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    with monkeypatch.context() as m:
        m.setattr(refresh, "store_stories", lambda *a: 1 / 0)
        assert not refresh.refresh_news(conn, c, cfg)["ok"]
    assert refresh.refresh_news(conn, c, cfg)["new"] == 1


def test_one_source_can_be_asked_by_itself(conn):
    c = client(lambda r: rss(("Bank Rate held", "https://www.bankofengland.co.uk/1", "Mon, 21 Dec 2026 12:00:00 GMT", "")))
    out = refresh.refresh_news(conn, c, make_cfg(only=["fed", "boe"]), only="boe")
    assert set(out["sources"]) == {"boe"} and {r.url.host for r in c.calls} == {"www.bankofengland.co.uk"}


def test_the_newest_file_is_asked_for_early_and_once_a_minute_until_it_is_there(conn):
    there = {"yes": False}

    def reply(r):
        ok = there["yes"] or "20261221221500" not in r.url.path
        return httpx.Response(200, content=zipped(page("A quiet day in the village hall", "https://x.org/1"))) if ok else httpx.Response(404)
    c, cfg = client(reply), files_cfg()
    refresh.refresh_news(conn, c, cfg)
    asked = lambda: sum("20261221221500" in r.url.path for r in c.calls)  # noqa: E731
    cfg["t"]["now"] = NOW + timedelta(minutes=5, seconds=1)  # ten minutes before the time in its name
    refresh.refresh_news(conn, c, cfg)
    assert asked() == 1
    cfg["t"]["now"] += timedelta(seconds=20)
    refresh.refresh_news(conn, c, cfg)
    assert asked() == 1
    there["yes"] = True
    cfg["t"]["now"] += timedelta(seconds=40)
    refresh.refresh_news(conn, c, cfg)
    assert asked() == 2 and conn.execute("SELECT status FROM gdelt_files WHERE name='20261221221500'").fetchone()[0] == "read"


def test_reports_are_looked_for_every_ten_minutes_and_everything_less_often_with_hundreds_of_shares(conn):
    c = client(lambda r: httpx.Response(200, content=b"<?xml version='1.0'?><feed></feed>") if r.url.path == "/cgi-bin/browse-edgar" else filings("1", tickers=()))
    cfg = make_cfg(only=["edgar"], tickers=[s["id"] for s in SHARES["shares"][:200]])
    cfg["sources"]["sources"]["edgar"]["daily_limit"] = 10**6
    kinds = []
    for minute in range(75):
        before = len(c.calls)
        refresh.refresh_news(conn, c, cfg)
        new = c.calls[before:]
        kinds.append(sorted(r.url.params["type"] for r in new) if len(new) < 10 else len(new))
        cfg["t"]["now"] += timedelta(minutes=1)
    assert [i for i, k in enumerate(kinds) if k == 201] == [0, 58]  # 200 shares, one with two company numbers, and 5,000 requests a day
    assert [i for i, k in enumerate(kinds) if k == ["10-K", "10-Q", "8-K"]] == [10, 20, 30, 40, 50, 68] and kinds.count(["8-K"]) == 75 - 8


def test_the_ticker_is_checked_by_its_own_symbol_not_the_apps_name_for_it(conn):
    """Boeing is BA.US here, because BA was BAE Systems. The SEC writes BRK.B as BRK-B."""
    cik = {s["cik"]: s["alpaca"].replace(".", "-") for s in SHARES["shares"]}
    c = client(lambda r: filings("1", tickers=(cik[re.search(r"\d{10}", r.url.path)[0]],)))
    assert refresh.refresh_news(conn, c, make_cfg(only=["edgar"], tickers=["BA.US", "TSCO.US", "BRK.B"]))["errors"] == [] and len(c.calls) == 3


def test_a_new_filing_is_found_through_the_feed_without_asking_for_every_company(conn):
    listed = {"n": "0000000001"}

    def reply(r):
        if r.url.path == "/cgi-bin/browse-edgar":
            return httpx.Response(200, content=f"<?xml version='1.0'?><feed><entry><title>8-K - SOMEONE ({listed['n']}) (Filer)</title></entry></feed>".encode())
        return filings("1045810", ("0001045810-26-000001", "2026-12-21T21:05:00.000Z", "8-K", "2.02")) if "1045810" in r.url.path else filings("2488", tickers=("AMD",))
    c, cfg = client(reply), make_cfg(only=["edgar"], tickers=["NVDA", "AMD"])
    refresh.refresh_news(conn, c, cfg)
    assert len(c.calls) == 2  # the first look asks for every company
    for want, extra in (("0000000001", 1), ("0001045810", 2)):  # the feed alone, then the feed and the one company in it
        listed["n"], before = want, len(c.calls)
        cfg["t"]["now"] += timedelta(minutes=1)
        refresh.refresh_news(conn, c, cfg)
        assert len(c.calls) - before == extra
    before = len(c.calls)
    cfg["t"]["now"] += timedelta(minutes=15)
    refresh.refresh_news(conn, c, cfg)
    assert len(c.calls) - before == 2  # everything again, in case the feed missed one


def test_filings_are_still_found_when_the_feed_is_broken(conn):
    c = client(lambda r: httpx.Response(200, content=b"<html>Down</html>") if r.url.path == "/cgi-bin/browse-edgar" else filings("1045810"))
    cfg = make_cfg(only=["edgar"], tickers=["NVDA"])
    refresh.refresh_news(conn, c, cfg)
    cfg["t"]["now"] += timedelta(minutes=1)
    out = refresh.refresh_news(conn, c, cfg)
    assert "quick check" in out["errors"][0] and status(conn, "edgar")["last_ok_at"] == db.to_iso(cfg["t"]["now"])
    cfg["t"]["now"] += timedelta(minutes=15)
    refresh.refresh_news(conn, c, cfg)
    assert [r.url.host for r in c.calls].count("data.sec.gov") == 2


def test_duplicates_are_grouped_and_seen_time_is_never_moved(conn):
    first = [art("Nvidia beats forecasts as data centre sales double", "https://www.reuters.com/1", "20261221T190000Z")]
    cfg = make_cfg(only=["gdelt_search"], tickers=["NVDA"])
    cfg["sources"]["sources"]["gdelt_search"]["world_queries"] = []
    refresh.refresh_news(conn, client(lambda r: {"articles": first}), cfg)
    later = first + [art("Nvidia beats forecasts as data centre sales double - AP", "https://apnews.com/2", "20261221T200000Z"),
                     art("Nvidia beats forecasts as data centre sales double", "https://www.cnbc.com/3", "20261217T200000Z")]
    cfg["t"]["now"], cfg["force"] = NOW + timedelta(hours=1), True
    assert refresh.refresh_news(conn, client(lambda r: {"articles": later}), cfg)["new"] == 2
    old, one, copy = stories(conn)
    assert one["seen_at"] == "2026-12-21T22:00:00Z" and copy["seen_at"] == "2026-12-21T23:00:00Z"
    assert copy["cluster_id"] == one["cluster_id"] and old["cluster_id"] != one["cluster_id"]  # four days apart is not the same event


def test_contradictory_headlines_stay_separate(conn):
    reply = {"articles": [art("Chevron raises full year profit forecast after strong oil trading", "https://www.reuters.com/1"),
                          art("Chevron cuts full year profit forecast after strong oil trading", "https://www.ft.com/2")]}
    refresh.refresh_news(conn, client(lambda r: reply), make_cfg(only=["gdelt_search"]))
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


@pytest.mark.parametrize("title,want", [
    ("Intel Officials Warn of New Threat", set()), ("New Intel CEO outlines plan", {"INTC"}), ("Big Apple braces for snow", set()), ("Apple shares slip", {"AAPL"}),
    ("Meta-analysis finds statins work", set()), ("Meta fined by the EU", {"META"}), ("RTX 5090 prices rise", set()), ("RTX wins Patriot order", {"RTX"}),
    ("Rolls-Royce Cullinan owner sues", set()), ("Rolls-Royce lifts profit forecast", {"RR"}), ("Nigeria's National Grid collapses again", set()), ("National Grid raises dividend", {"NG"}),
    ("SSE Composite falls 1%", set()), ("SSE agrees stake sale", {"SSE"}), ("Barclays Center concert tonight", set()), ("Barclays cuts Tesco price target", {"TSCO"}),
    ("Merck KGaA buys rival", set()), ("Lloyd's of London losses grow", set()), ("Lloyds shares rise", {"LLOY"}), ("Costco opening times for Christmas", set()), ("Two arrested after theft at Home Depot", set()), ("Home Depot cuts its profit forecast", {"HD"}),
    ("Police: man shot at Walmart", set()), ("Walmart shares crash after warning", {"WMT"}), ("Goldman Sachs raises Nvidia price target", {"NVDA"}), ("Antofagasta region hit by quake", set()),
    ("INVESTOR ALERT: Pomerantz Law Firm Reminds Investors with Losses in Intel", set()), ("Levi & Korsinsky Notifies Intel Corporation Shareholders of", set()),
    ("For Sale (30 Pieces) New Apple iPhone 18 Pro", set()), ("Best Amazon deal: Meta Ray-Ban down 25%", set()), ("Judge approves class action against Amazon", {"AMZN"}),
    ("Amazon signs cloud deal with the Pentagon", {"AMZN"}), ("Amazon nears deal: sources say talks could end this week", {"AMZN"}),
    ("Class action filed against Amazon over warehouse injuries", {"AMZN"}), ("JBL Amazon Deals: Flip 7 Under $100, Audio Up to 55% Off", set()), ("JPMorgan Forecasts $140 Billion Of Stock Buying Into Year's End", set()), ("Bank of America resets SpaceX stock forecast", set()),
    ("Penalty risk triggers JPMorgan downgrade", set()), ("Barclays forecasts higher profits for 2027", {"BARC"}), ("Goldman Sachs to take control of Tmap Mobility", {"GS"}),
    ("Walmart, Target cut hours on Christmas Eve", set()), ("Tesco raises profit forecast after strong Christmas", {"TSCO"}), ("A Rare Apple TV Miniseries Better Than the Book", set())])
def test_names_that_mean_something_else(title, want):
    assert match_tickers(title, S) == want
