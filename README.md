# The Stocker Ledger

A private practice app that shows sourced news beside 20 UK and US shares, explains past price moves, and gives fully worked
1-day, 1-week and 1-month forecasts. It uses pretend money only.

**Practice tool. Forecasts are often wrong. Not financial advice.**

## Start it (Windows)

1. Install [Python 3.13](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. Install [Ollama](https://ollama.com/download), then run `ollama pull qwen2.5:3b` in a terminal. This is the free AI model that
   labels the news on your own computer. Without it, news is shown but not scored, and the app gives no suggestions.
3. Double-click `start.bat`. The first start takes a few minutes to set up. Your browser then opens http://127.0.0.1:8765.

On Mac or Linux: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp .env.example .env && .venv/bin/python run.py`

For live US prices, make a free [Alpaca](https://alpaca.markets) practice account and put its two keys in `.env`. Until then the app
uses delayed Yahoo prices. The app updates only while it is open. Look at made-up data at any time with
http://127.0.0.1:8765/?demo=1.

## What is where

| Folder | What it does |
|---|---|
| `stocker/adapters`, `refresh.py` | Fetch prices and news, within each source's limits |
| `stocker/permissions.py`, `config/sources.json` | What each source may be used for. Nothing is allowed unless it says so |
| `stocker/labeller.py` | Sends allowed stories to the local AI and checks its answers. It never gives a price or a probability |
| `stocker/quant` | The forecast formulas. `REVIEW.md` lists their weak points |
| `stocker/ranges.py` | The price-range model |
| `research` | The test that chose the price-range model, and its results |
| `config/model.json` | Every weight and threshold, each with a reason |
| `web` | The screens. `web/dist` is the built version, so Node is not needed |

## Checks

`python -m pip install pytest` then `python -m pytest -q`. For the screens: `cd web && npm ci && npm run build && npm run test:screens`.

## Limits

- The weights, half-lives, thresholds and skill setting are judgements. Nobody has shown that they predict share prices.
- Yahoo prices are unofficial and for personal use only. They can stop without notice.
- Company quality and value is not calculated yet, and next results dates are not available from the free sources.
- Before sharing this app or using real money, check the data licences and the FCA rules.
