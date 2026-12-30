"""Which way of reading a headline is most often right, and how long does it take?

Compares scoring nothing, the app's written rules, a finance word list, the FinBERT classifier and local AI chat models on the same headlines.

    python research/news_study.py --finbert --ollama qwen2.5:3b qwen2.5:7b --words --public

Needs, for some readers only: pip install onnxruntime "tokenizers<1" pysentiment2 (use a separate environment, not the app's).
Files are downloaded from Hugging Face into data/study, which is not committed. FinBERT's weights and the word list are for non-commercial use.
BBC, Guardian and RNS headlines are not in the test, because their text must not go to an AI model."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import httpx  # noqa: E402

from stocker import labeller, reader  # noqa: E402

HERE, STORE = Path(__file__).parent, ROOT / "data" / "study"
MODEL = "https://huggingface.co/Xenova/finbert/resolve/main/"
ROWS = "https://datasets-server.huggingface.co/rows"
cfg = json.loads((ROOT / "config" / "shares.json").read_text(encoding="utf-8"))
SHARES = {s["id"]: tuple(s["aliases"]) for s in cfg["shares"]}
NAMES = {s["id"]: s["name"] for s in cfg["shares"]}


def sign(x: float, dead: float = 0.0) -> int:
    return 1 if x > dead else -1 if x < -dead else 0


# Each reader takes (title, tickers, categories) and returns {ticker or None: -1, 0 or 1}.

def nothing(title, tickers, cats):
    return dict.fromkeys(tickers or [None], 0)


def rules(title, tickers, cats):
    if not tickers:
        got = reader.wider(title, set(cats))
        return {None: sign(got[0].direction) if got else 0}
    return {t: sign(r.direction) if (r := reader.company(title, t, SHARES)) else 0 for t in tickers}


def word_list():
    import pysentiment2
    lm = pysentiment2.LM()

    def read(title, tickers, cats):
        return dict.fromkeys(tickers or [None], sign(lm.get_score(lm.tokenize(title))["Polarity"]))
    return read


def finbert(file: str):
    import numpy as np
    import onnxruntime
    from tokenizers import Tokenizer
    STORE.mkdir(parents=True, exist_ok=True)
    hashes = {}
    with httpx.Client(follow_redirects=True, timeout=600) as c:
        for name in ("onnx/" + file, "tokenizer.json", "config.json"):
            p = STORE / ("finbert_" + name.replace("/", "_"))
            if not p.exists():
                p.write_bytes(c.get(MODEL + name).raise_for_status().content)
            hashes[name] = hashlib.sha256(p.read_bytes()).hexdigest()
    print("FinBERT files", json.dumps(hashes))
    labels = {int(k): v for k, v in json.loads((STORE / "finbert_config.json").read_text())["id2label"].items()}
    tok = Tokenizer.from_file(str(STORE / "finbert_tokenizer.json"))
    tok.enable_truncation(128)
    run = onnxruntime.InferenceSession(str(STORE / ("finbert_onnx_" + file)), providers=onnxruntime.get_available_providers())
    wanted = {i.name for i in run.get_inputs()}

    def scores(title: str) -> dict[str, float]:
        e = tok.encode(title)
        feed = {"input_ids": e.ids, "attention_mask": e.attention_mask, "token_type_ids": e.type_ids}
        out = run.run(None, {k: np.array([v], dtype=np.int64) for k, v in feed.items() if k in wanted})[0][0]
        p = np.exp(out - out.max())
        return {labels[i]: float(x) for i, x in enumerate(p / p.sum())}

    def read(title, tickers, cats):
        p = scores(title)
        best = max(p, key=p.get)
        return dict.fromkeys(tickers or [None], {"positive": 1, "negative": -1}.get(best, 0))

    def both(title, tickers, cats):
        """The rules decide whether a headline counts, and FinBERT may only cancel a score it firmly disagrees with."""
        got = rules(title, tickers, cats)
        if any(got.values()):
            p = scores(title)
            got = {t: 0 if (d > 0 and p["negative"] > 0.8) or (d < 0 and p["positive"] > 0.8) else d for t, d in got.items()}
        return got
    return read, both


def ollama(model: str):
    client, cats_all = httpx.Client(trust_env=False), list(cfg["categories"])

    def read(title, tickers, cats):
        story = {"title": title, "summary": None, "may_send_to_ai": 1, "source": "edgar", "domain": None, "url": None}
        raw = labeller._ask(client, labeller.OLLAMA_URL, model, story, sorted(tickers), NAMES, cats_all)
        try:
            d = labeller.validate(raw, title, known=set(NAMES), candidates=set(tickers), categories=set(cats_all))
        except labeller.Rejected:
            return dict.fromkeys(tickers or [None], 0)
        s = 0 if d["driver"] == "none" else sign(d["direction"])
        return {t: s if t in d["tickers"] else 0 for t in tickers} if tickers else {None: s}
    return read


def grade(read, items: list[tuple[str, list[str], list[str], dict]]) -> dict:
    """items: (title, tickers, categories, right answers)."""
    pairs, ms = [], []
    read(*items[0][:3])  # the first call loads the model
    for title, tickers, cats, right in items:
        t = time.perf_counter()
        got = read(title, tickers, cats)
        ms.append(1000 * (time.perf_counter() - t))
        pairs += [(y, got.get(k, 0)) for k, y in right.items() if y is not None]
    n, real, noise = len(pairs), [p for p in pairs if p[0]], [p for p in pairs if not p[0]]
    f1 = []
    for c in (-1, 0, 1):
        tp, said, was = sum(y == g == c for y, g in pairs), sum(g == c for _, g in pairs), sum(y == c for y, _ in pairs)
        f1.append(2 * tp / (said + was) if said + was else 0.0)
    boot = random.Random(1)
    acc = sorted(statistics.fmean(y == g for y, g in boot.choices(pairs, k=n)) for _ in range(2000))
    return {"n": n, "right": sum(y == g for y, g in pairs), "accuracy": sum(y == g for y, g in pairs) / n, "accuracy_95": [acc[50], acc[1949]], "macro_f1": statistics.fmean(f1),
            "important": len(real), "important_right": sum(y == g for y, g in real), "missed": sum(g == 0 for _, g in real), "backwards": sum(y * g < 0 for y, g in real),
            "noise": len(noise), "noise_scored": sum(g != 0 for _, g in noise), "ms_median": statistics.median(ms), "ms_95": sorted(ms)[int(0.95 * len(ms))]}


def rows(dataset: str, split: str) -> list[dict]:
    p = STORE / f"{dataset.replace('/', '_')}_{split}.json"
    if not p.exists():
        STORE.mkdir(parents=True, exist_ok=True)
        out, total = [], 1
        with httpx.Client(timeout=60) as c:
            while len(out) < total:
                r = c.get(ROWS, params={"dataset": dataset, "config": "default", "split": split, "offset": len(out), "length": 100}).raise_for_status().json()
                total = r["num_rows_total"]
                out += [x["row"] for x in r["rows"]]
                time.sleep(0.5)
        p.write_text(json.dumps(out), encoding="utf-8")
    return json.loads(p.read_text(encoding="utf-8"))


def public_sets() -> dict[str, list]:
    """Labelled by people. They ask about the tone towards a company, and hold little of the noise the app sees, so they test direction only.
    The rules need a company to be named, so these are scored on the readers that do not."""
    tweets = [(r["text"], [], [], {None: {0: -1, 1: 1, 2: 0}[r["label"]]}) for r in rows("zeroshot/twitter-financial-news-sentiment", "validation")]
    fiqa = [(r["sentence"], [], [], {None: sign(float(r["sentiment_score"]), 0.2)}) for s in ("train", "validation", "test") for r in rows("pauri32/fiqa-2018", s) if r.get("format") == "headline"]
    return {"FiQA 2018 headlines": fiqa, "Finance tweets, validation part": random.Random(3).sample(tweets, min(600, len(tweets)))}


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--finbert", nargs="?", const="model_quantized.onnx")
    a.add_argument("--ollama", nargs="*", default=[])
    a.add_argument("--words", action="store_true")
    a.add_argument("--public", action="store_true")
    a.add_argument("--extra", help="another JSON list of {title, tickers, categories, labels}")
    o = a.parse_args()
    known = json.loads((HERE / "news_labels.json").read_text(encoding="utf-8"))
    sets = {"Company headlines, held out": [(x["title"], list(x["labels"]), [], x["labels"]) for x in known["company"] if x["split"] == "test"],
            "Industry and world headlines, held out": [(x["title"], [], x["categories"], {None: x["direction"]}) for x in known["wider"] if x["split"] == "test"]}
    if o.extra:
        sets["Second key"] = [(x["title"], x["tickers"], x.get("categories", []), x["labels"] or {None: 0}) for x in json.loads(Path(o.extra).read_text(encoding="utf-8"))]
    readers = {"Score nothing": nothing, "Written rules": rules}
    if o.words:
        readers["Loughran-McDonald word list"] = word_list()
    if o.finbert:
        readers["FinBERT"], readers["Rules, checked by FinBERT"] = finbert(o.finbert)
    readers |= {m: ollama(m) for m in o.ollama}
    out_file = HERE / "news_results.json"
    out = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {}
    out["note"] = ("Held-out headlines were labelled by Claude before any reader was run, by the same author as the rules, so the rules' score is likely flattered. "
                   "This tests reading only. It says nothing about whether news predicts prices.")
    work = [(s, items, readers) for s, items in sets.items()]
    if o.public:
        work += [(s, items, {k: v for k, v in readers.items() if "ules" not in k}) for s, items in public_sets().items()]
    for s, items, use in work:
        for name, read in use.items():
            g = out.setdefault("results", {}).setdefault(s, {})[name] = grade(read, items)
            out_file.write_text(json.dumps(out, indent=1), encoding="utf-8")
            print(f"{s} | {name}: {g['right']}/{g['n']} right, F1 {g['macro_f1']:.2f}, important {g['important_right']}/{g['important']}, missed {g['missed']}, "
                  f"backwards {g['backwards']}, noise scored {g['noise_scored']}/{g['noise']}, {g['ms_median']:.2f} ms", flush=True)
