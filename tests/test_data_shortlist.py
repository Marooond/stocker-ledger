"""Which stories the local AI reads."""
from datetime import timedelta

from test_data_helpers import NOW, add_story

from stocker import db, labeller, shortlist
from stocker.shortlist import Group


def g(i, hours=1, cred=0.6, tickers=(), cats=(), filing=False):
    return Group(i, NOW - timedelta(hours=hours), cred, frozenset(tickers), frozenset(cats), filing)


def test_lists_are_bounded_and_keep_the_most_credible_and_recent():
    many = [g(f"n{i:03}", hours=i, tickers=["NVDA"]) for i in range(100)] + [g("best", 5, 0.9, ["NVDA"])]
    got = [x for x, _ in shortlist.buckets(many, NOW)["share:NVDA"]]
    assert got == ["best"] + [f"n{i:03}" for i in range(9)]


def test_each_list_is_served_in_turn():
    stories = [g(f"n{i}", i, 0.9, ["NVDA"]) for i in range(5)] + [g("b", 30, 0.2, ["BP"]), g("w", 1, 0.5, (), ["world"])]
    assert set(shortlist.queue(stories, NOW)[:3]) == {"n0", "b", "w"}


def test_a_company_story_is_not_sector_or_world_news_and_filings_have_their_own_places():
    got = shortlist.buckets([g("a", tickers=["BP"], cats=["energy", "world"]), g("f", cred=1.0, tickers=["BP"], filing=True), g("s", cats=["energy"])], NOW)
    assert {k: [i for i, _ in v] for k, v in got.items()} == {"share:BP": ["a"], "filing:BP": ["f"], "sector:energy": ["s"]}


def test_unread_share_is_weighted_by_priority():
    assert shortlist.unread_share([("a", 0.9), ("b", 0.1)], {"b"}) == 0.1
    assert shortlist.unread_share([], {"b"}) == 0 and shortlist.unread_share([("a", 0.5)], {"a"}) == 1


def test_the_queue_leaves_out_read_and_forbidden_stories(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    for sid, kw in {"new": {}, "read": {}, "bbc": {"send": 0}}.items():
        add_story(conn, sid, title=f"Nvidia story {sid}", url=f"https://reuters.com/{sid}", **kw)
    conn.execute("INSERT INTO labels(cluster_id,labeller_version,labelled_at,status) VALUES('read','m/p',?,'ok')", (db.to_iso(NOW),))
    assert labeller.pending(conn, "m/p", NOW) == ["new"]
