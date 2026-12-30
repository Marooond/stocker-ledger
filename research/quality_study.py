"""Did "good and cheap company" scores order the next week's and month's returns? A small, biased check, reported either way.

A simpler cousin of the app's score, because only these figures have clean official filing dates for every US share followed:
  profitability = yearly net profit / total assets, debt = 1 - equity / total assets, price = yearly net profit / market value.
Each is ranked within its sector, turned into a normal score and averaged, as in stocker/quant/quality.py.
Only figures already filed with the SEC on the day are used, in the form first filed.

Known faults: the shares were chosen today, so firms that failed are missing and today's famous winners are included, many of which looked
expensive on the way up. The sectors are tiny (two to eight shares). One version was tested, with nothing tuned.

Run: python research/quality_study.py CACHE_DIR
"""
from __future__ import annotations

import json
import sys
import time
from bisect import bisect_right
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import numpy as np
from scipy.stats import norm, rankdata, spearmanr

ROOT = Path(__file__).resolve().parent.parent
TAGS = {"profit": ("us-gaap", "NetIncomeLoss"), "equity": ("us-gaap", "StockholdersEquity"), "assets": ("us-gaap", "Assets")}
SHARES = [("dei", "EntityCommonStockSharesOutstanding"), ("us-gaap", "CommonStockSharesOutstanding"), ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic")]


def cached(client, folder: Path, name: str, url: str, params=None, agent="StockerLedger/1.0"):
    f = folder / f"{name}.json"
    if not f.exists():
        r = client.get(url, params=params, headers={"User-Agent": agent}, timeout=40)
        time.sleep(0.15)
        f.write_text(r.text if r.status_code == 200 else "null", encoding="utf-8")
    return json.loads(f.read_text(encoding="utf-8"))


def first_filed(data, unit: str, yearly: bool) -> dict[date, tuple[date, float]]:
    """{period end: (date first filed, value first filed)}"""
    out = {}
    for x in ((data or {}).get("units") or {}).get(unit, []):
        end, filed = date.fromisoformat(x["end"]), date.fromisoformat(x["filed"])
        if yearly and not ("start" in x and 350 <= (end - date.fromisoformat(x["start"])).days <= 380):
            continue
        if end not in out or filed < out[end][0]:
            out[end] = (filed, float(x["val"]))
    return out


def known(series: dict, day: date, max_age: int = 550) -> float | None:
    best = max((end for end, (filed, _) in series.items() if filed < day and (day - end).days <= max_age), default=None)
    return series[best][1] if best else None


def load(folder: Path) -> dict:
    cfg = json.loads((ROOT / "config" / "shares.json").read_text(encoding="utf-8"))
    extra = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))["sources"]["edgar"]["extra_ciks"]
    out = {}
    with httpx.Client() as client:
        for s in (s for s in cfg["shares"] if s["market"] == "US"):
            t = s["id"]
            saved = folder / f"{t}_px.json"
            if not saved.exists():
                raise SystemExit("This study used prices downloaded from Yahoo in December 2026. The app no longer uses Yahoo, so they cannot be downloaded again.")
            c = json.loads(saved.read_text(encoding="utf-8"))["chart"]["result"][0]
            days = [datetime.fromtimestamp(x, UTC).date() for x in c["timestamp"]]
            q = {"days": days, "close": c["indicators"]["quote"][0]["close"], "adj": c["indicators"]["adjclose"][0]["adjclose"], "category": s["category"],
                 "splits": sorted((datetime.fromtimestamp(v["date"], UTC).date(), v["numerator"] / v["denominator"]) for v in (c.get("events", {}).get("splits") or {}).values())}
            for k, (tax, tag) in TAGS.items():
                q[k] = {}
                for cik in (*extra.get(t, []), s["cik"]):
                    d = cached(client, folder, f"{t}_{k}_{cik}", f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/{tax}/{tag}.json")
                    q[k] |= first_filed(d, "USD", k == "profit")
            q["shares"] = {}
            for tax, tag in SHARES:
                for cik in (*extra.get(t, []), s["cik"]):
                    d = cached(client, folder, f"{t}_{tag}_{cik}", f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/{tax}/{tag}.json")
                    q["shares"] |= first_filed(d, "shares", False)
                if q["shares"]:
                    break
            out[t] = q
    return out


def measures(q: dict, day: date, i: int) -> tuple | None:
    profit, equity, assets = (known(q[k], day) for k in TAGS)
    end = max((e for e, (filed, _) in q["shares"].items() if filed < day and (day - e).days <= 550), default=None)
    if None in (profit, equity, assets, end) or not q["close"][i]:
        return None
    # Yahoo's closes already allow for every later split, so the share count must too.
    count = q["shares"][end][1] * float(np.prod([r for d, r in q["splits"] if d > end]))
    return profit / assets, equity / assets, profit / (count * q["close"][i])


def main(folder: Path) -> None:
    data = load(folder)
    grid = data["MSFT"]["days"]
    out = {"shares": len(data), "note": __doc__.split("\n\n")[2].strip()}
    for label, h in (("1w", 5), ("1m", 21)):
        ics = {k: [] for k in ("score", "profit", "debt", "price")}
        used = []
        for g in range(0, len(grid) - h, h):
            rows = []
            for t, q in data.items():
                i, j = bisect_right(q["days"], grid[g]) - 1, bisect_right(q["days"], grid[g + h]) - 1
                m = measures(q, grid[g], i) if i >= 0 else None
                if m and q["adj"][i] and q["adj"][j]:
                    rows.append((q["category"], *m, float(np.log(q["adj"][j] / q["adj"][i]))))
            z, ret = [], []
            for cat in {r[0] for r in rows}:
                a = np.array([r[1:] for r in rows if r[0] == cat])
                if len(a) >= 2:
                    z += list(norm.ppf((rankdata(a[:, :3], axis=0) - 0.5) / len(a)))
                    ret += list(a[:, 3] - a[:, 3].mean())
            if len(ret) < 15:
                continue
            z = np.array(z)
            used.append(len(ret))
            for k, x in zip(ics, (z.mean(1), *z.T)):
                ics[k].append(spearmanr(x, ret).statistic)
        out[label] = {"periods": len(used), "shares_each": float(np.mean(used)),
                      **{k: {"mean_ic": float(np.mean(v)), "t": float(np.mean(v) / np.std(v, ddof=1) * np.sqrt(len(v))),
                             "first_half": float(np.mean(v[:len(v) // 2])), "second_half": float(np.mean(v[len(v) // 2:]))} for k, v in ics.items()}}
    (Path(__file__).parent / "quality_results.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    main(folder)
