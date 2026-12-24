"""Download 12 years of daily open, high, low, close for the followed shares, the trackers and the VIX. Usage: fetch_ohlc.py OUT_DIR"""
import json, sys, time
from pathlib import Path
import httpx
ROOT = Path(__file__).resolve().parent.parent
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
c = json.loads((ROOT / "config/shares.json").read_text(encoding="utf-8"))
syms = {s["id"]: s["yahoo"] for s in c["shares"]} | {b["id"]: b["yahoo"] for b in c["benchmarks"].values()} | {"VIX": "^VIX"}
with httpx.Client(headers={"User-Agent": "Mozilla/5.0"}, timeout=30) as cl:
    for k, y in syms.items():
        r = cl.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}", params={"range": "12y", "interval": "1d"})
        if r.status_code != 200 or not r.json()["chart"]["result"]:
            r = cl.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}", params={"range": "10y", "interval": "1d"})
        r.raise_for_status(); (out / f"{k}.json").write_text(r.text); time.sleep(0.4)
        print(k, len(r.json()["chart"]["result"][0]["timestamp"]), end="  ")
