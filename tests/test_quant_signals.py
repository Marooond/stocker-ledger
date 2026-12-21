import math
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from stocker.quant import NotAvailable, events, factors, load_config, load_geo, moves
from stocker.quant.events import Event

CFG = load_config()
A = Event("a", 0.8, 1, 1, 0.9, 0.6, 1)


def news(ev, car=.01, status="ok", **k):
    return events.news_factor(ev, car, "1w", CFG, status=status, **k)


def test_news_missing_is_not_neutral():
    ok, down, unlabelled = (news([], status=s) for s in ("ok", "sources_down", "not_labelled"))
    assert ok.z == 0 and ok.available and "No relevant news" in ok.reason
    assert down.z is None and unlabelled.z is None and down.reason != unlabelled.reason
    with pytest.raises(TypeError):
        events.news_factor([], 0, "1w", CFG)
    offset = news([A, replace(A, cluster_id="b", s=-.8)])
    assert offset.z is None and "add up to zero" in offset.reason
    three = [replace(A, cluster_id=str(i), s=s) for i, s in enumerate((.3, -.1, -.2))]
    assert news(three).z is None  # floating-point dust is still zero
    assert news([replace(A, s=0)]).z is None
    assert news([A], car=None).z is None and news([A], car=math.nan).z is None
    assert news([A], status="sources_down").available and "missing" in news([A], status="sources_down").reason


def test_bad_and_future_events_rejected():
    bad = [replace(A, cluster_id="f", age=-.01), replace(A, cluster_id="n", s=math.nan), replace(A, cluster_id="o", m=1.2),
           replace(A, cluster_id="i", age=math.inf), replace(A, cluster_id="none", r=None)]
    assert news([A] + bad + [A]).z == news([A]).z
    why = {x["cluster_id"]: x["reason"] for x in news([A] + bad + [A]).details["rejected"]}
    assert "after the forecast" in why["f"] and "copy" in why["a"] and len(why) == 6
    assert news(bad).z is None
    old = replace(A, cluster_id="old", age=99)
    assert news([A, old]).z == news([A]).z and events.recent_events([A, old], "1w", CFG) == [A]


def test_priced_in():
    assert [events.priced_in(c, .04) for c in (-.01, .01, .09)] == [0, .25, 1]
    assert events.priced_in(-.01, -.04) == .25 and events.priced_in(.1, 0) is None
    assert news([A], car=.5).z == 0
    small = news([replace(A, m=.05)], sigma_d=.018)
    assert small.details["phi_unreliable"] and "noise" in small.reason
    clash = news([replace(A, age=9), Event("b", -.8, 1, 1, .9, .4, 0)])
    assert clash.details["sign_conflict"]


def test_event_age_uses_trading_time():
    u = timezone.utc
    closes = [datetime(2026, 12, d, 21, tzinfo=u) for d in (16, 17, 18, 21, 22)]  # 18th is a Friday
    now = datetime(2026, 12, 21, 21, tzinfo=u)
    assert events.event_age(closes[2], now, closes) == 1  # a weekend adds nothing
    assert events.event_age(closes[0], now, closes) == 3
    assert events.event_age(datetime(2026, 12, 17, 9, tzinfo=u), closes[1], closes) == .5
    for t, n in ((now + timedelta(seconds=1), now), (closes[0] - timedelta(days=1), now), (now, closes[-1] + timedelta(1))):
        with pytest.raises(ValueError):
            events.event_age(t, n, closes)
    with pytest.raises(ValueError):
        events.event_age(datetime(2026, 12, 17), now, closes)


def test_geo_and_single_factor():
    geo = load_geo()
    out = events.geo_events([(replace(A, s=-.8), "conflict")], "defence", geo)
    assert out[0].s == pytest.approx(.56)
    assert events.clean_events(events.geo_events([(replace(A, s=-1.4), "conflict")], "defence", geo))[0] == []
    with pytest.raises(ValueError):
        events.geo_events([(A, "earnings")], "defence", geo)

    def f(kind, tickers, cat):
        return events.assign_factor(kind, tickers, cat, "BA", "defence")
    assert f("conflict", [], None) == "geopolitics"
    assert f("conflict", ["BA"], "defence") == "company_news"
    assert f("conflict", ["LMT"], "defence") == "sector_news"
    assert f("conflict", ["AZN"], "pharma") is None and f("earnings", [], "banks") is None


RNG = np.random.default_rng(7)
N = 300
DAYS = [(date(2025, 1, 1) + timedelta(i)).isoformat() for i in range(N + 1)]


def px(r):
    return dict(zip(DAYS, 100 * np.exp(np.concatenate([[0], np.cumsum(r)]))))


MKT = RNG.normal(0, .01, N)
RDAYS = DAYS[1:]  # returns start one day after prices


def test_beta_and_car():
    assert factors.beta(1.5 * MKT, MKT) == pytest.approx(1.5)
    for a, b in ((MKT[:59], MKT[:59]), (MKT, 0 * MKT), (np.where(MKT == MKT[3], np.nan, MKT), MKT)):
        with pytest.raises(NotAvailable):
            factors.beta(a, b)
    assert factors.car_since(100, 110, 100, 105, 2) == pytest.approx(math.log(1.1) - 2 * math.log(1.05))
    with pytest.raises(NotAvailable):
        factors.car_since(100, -1, 100, 100, 1)


def test_reversal():
    r = MKT + RNG.normal(0, .01, N)
    r[-5:] = MKT[-5:] + .01
    f = factors.reversal_z(px(r), {"P": px(MKT), "Q": px(MKT)}, px(0 * MKT), CFG)
    sd = np.std((r - MKT)[-255:-5], ddof=1)
    assert f.z == pytest.approx(max(-3, -.05 / (sd * 5**.5))) and f.z < 0 and f.reason is None
    alone = factors.reversal_z(px(r), {}, px(MKT), CFG)
    assert alone.z == pytest.approx(f.z) and "no other share in this sector is followed" in alone.reason
    stale = dict(list(px(MKT).items())[:-10])
    f = factors.reversal_z(px(r), {"P": stale}, px(MKT), CFG)
    assert "market" in f.details["compared_with"] and "out of date" in f.details["dropped_peers"]["P"]
    assert factors.reversal_z(px(r), {}, stale, CFG).z is None
    assert factors.reversal_z(px(MKT), {}, px(MKT), CFG).z is None  # no relative movement
    assert factors.reversal_z(dict(list(px(r).items())[:40]), {}, px(MKT), CFG).z is None


def test_trend():
    r = RNG.normal(0, .01, N)
    r[-252:-21] += MKT[-252:-21] + .001
    base = factors.trend_z(px(r), px(MKT), CFG)
    rel = (r - MKT)[-252:-21]
    assert len(rel) == 231 and base.z == pytest.approx(np.clip(rel.sum() / (np.std(rel, ddof=1) * 231**.5), -3, 3))
    r2 = r.copy()
    r2[-21:] += .05  # the last month must not count
    assert factors.trend_z(px(r2), px(MKT), CFG).z == pytest.approx(base.z)
    short = dict(list(px(r).items())[-252:])
    assert factors.trend_z(short, px(MKT), CFG).z is None
    assert factors.trend_z({**short, DAYS[-1]: math.nan}, px(MKT), CFG).z is None


def test_economy():
    oil, gold, rate = (RNG.normal(0, .01, N) for _ in range(3))
    oil[-5:] = .004
    share = px(MKT + .8 * oil - .3 * gold + RNG.normal(0, .002, N))
    yields = dict(zip(DAYS, 4 + np.concatenate([[0], np.cumsum(rate)])))
    f = factors.economy_z(share, px(MKT), {"oil": px(oil), "gold": px(gold), "rates": yields}, CFG)
    by = {p["driver"]: p for p in f.parts}
    assert by["oil"]["sensitivity"] == pytest.approx(.8, abs=.06) and by["gold"]["sensitivity"] == pytest.approx(-.3, abs=.04)
    assert by["rates"]["move"] == pytest.approx(rate[-5:].sum())
    assert sum(p["z_part"] for p in f.parts) == pytest.approx(f.z) and abs(f.z) <= 3
    assert f.details["r_squared"] > .9 and f.reason is None
    # independent rebuild of the scale: spread of rolling 5-day fitted moves
    X = np.column_stack([oil, gold, rate])[-255:-5]
    fitted = (X - X.mean(0)) @ [by[k]["sensitivity"] for k in ("oil", "gold", "rates")]
    scale = np.std([fitted[i:i + 5].sum() for i in range(len(fitted) - 4)], ddof=1)
    assert f.details["scale"] == pytest.approx(scale)
    assert f.details["z_before_cap"] == pytest.approx(sum(p["sensitivity"] * p["move"] for p in f.parts) / scale)

    short = dict(list(px(gold).items())[-50:])
    g = factors.economy_z(share, px(MKT), {"oil": px(oil), "gold": short, "flat": dict.fromkeys(DAYS, 5.0),
                                         "negative": {**px(gold), DAYS[-9]: -37.0}}, CFG)
    assert [p["driver"] for p in g.parts] == ["oil"] and set(g.details["dropped"]) == {"gold", "flat", "negative"}
    assert g.reason.startswith("Left out")
    assert factors.economy_z(share, px(MKT), {}, CFG).z is None
    gaps = {d: p for i, (d, p) in enumerate(px(oil).items()) if i % 17}  # other market's holidays
    assert factors.economy_z(share, px(MKT), {"oil": gaps}, CFG).parts[0]["sensitivity"] == pytest.approx(.8, abs=.08)
    noise = factors.economy_z(px(MKT + RNG.normal(0, .01, N)), px(MKT), {"oil": px(oil)}, CFG)
    assert noise.details["r_squared"] < .05


def test_capped_economy_parts_still_add_up():
    oil = RNG.normal(0, .01, N)
    oil[-5:] = .05
    f = factors.economy_z(px(MKT + oil), px(MKT), {"oil": px(oil)}, CFG)
    assert f.z == 3 and sum(p["z_part"] for p in f.parts) == pytest.approx(3)


def test_attention():
    c = [2, 4] * 30
    assert factors.attention_z(c, 3 + np.std(c, ddof=1), CFG) == pytest.approx(1)
    assert factors.attention_z([None] * 41 + [1] * 19, 3, CFG) is None
    assert factors.attention_z([0] * 60, 0, CFG) == 0 and factors.attention_z([0] * 60, 5, CFG) is None
    assert factors.attention_z(c, math.nan, CFG) is None


@pytest.mark.parametrize("window", ["day", "week", "month"])
def test_moves_no_look_ahead(window):
    r = 1.2 * MKT + RNG.standard_t(4, N) * .008
    r[90] += .2  # guarantees an early hit for every window
    before = moves.unusual_moves(RDAYS, r, MKT, window)
    assert before and all(abs(m["z"]) >= 2 for m in before)
    assert all(m["return_pct"] == pytest.approx(m["market_part_pct"] + m["own_part_pct"]) for m in before)
    cut = 200
    key = moves.BLOCK[window]
    first_changed = next(i for i in range(N) if key(RDAYS[i]) == key(RDAYS[cut]))
    r2, m2 = r.copy(), MKT.copy()
    r2[cut:] = RNG.normal(0, .3, N - cut)
    m2[cut:] = RNG.normal(0, .2, N - cut)

    def early(ms):
        return [{k: v for k, v in m.items() if k != "partial"} for m in ms if m["start"] < RDAYS[first_changed]]
    assert early(before) and early(moves.unusual_moves(RDAYS, r2, m2, window)) == early(before)
    assert early(moves.unusual_moves(RDAYS[:first_changed], r[:first_changed], MKT[:first_changed], window)) == early(before)


def test_move_own_day_not_in_scale():
    r = MKT + RNG.normal(0, .01, N)
    r[150] += .2
    m = next(m for m in moves.unusual_moves(RDAYS, r, MKT) if m["start"] == RDAYS[150])
    b = factors.beta(r[:150], MKT[:150])
    assert m["z"] == pytest.approx((r[150] - b * MKT[150]) / np.std((r - b * MKT)[:150], ddof=1))
    r[100] = np.nan
    assert all(x["start"] != RDAYS[100] for x in moves.unusual_moves(RDAYS, r, MKT))
    assert moves.unusual_moves(RDAYS[:50], r[:50], MKT[:50]) == []
    assert moves.unusual_moves(RDAYS, MKT, MKT) == []
    with pytest.raises(ValueError):
        moves.unusual_moves(RDAYS[::-1], r, MKT)
