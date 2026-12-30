# The Stocker Ledger

A private practice app that shows sourced news beside 51 UK and US shares, explains past price moves, and gives fully worked
1-day, 1-week and 1-month forecasts. A pretend £10,000 portfolio follows the suggestions, and a track record checks every
forecast against what happened. Ten forecasting methods can be compared side by side, and the Algorithm Lab
lets you add, test and switch to algorithms of your own. It uses pretend money only.

**Practice tool. Forecasts are often wrong. Not financial advice.**

## Start it (Windows)

1. Install [Python 3.13](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. Double-click `start.bat`. The first start takes a few minutes to set up. Your browser then opens http://127.0.0.1:8765.

On Mac or Linux: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp .env.example .env && .venv/bin/python run.py`

The app updates only while it is open. Every start asks all price and news sources at once, collects the news
missed while it was closed (up to three days), and shows what changed since the last visit. Look at made-up data at any time with
http://127.0.0.1:8765/?demo=1.

## How live it is

| What | How old it is when you see it |
|---|---|
| US prices with a free Alpaca key | About 3 seconds. One exchange only (IEX) |
| US prices without it | About a minute, from Yahoo |
| UK prices | 15 to 20 minutes. The London exchange charges for anything faster |
| US company filings, central banks, UK statistics | About a minute after the feed shows them |
| World press through GDELT | Usually 1 to 4 hours after publication. That is GDELT's delay, and the app cannot shorten it |
| US company news with a free Alpaca key | Asked for every 15 seconds |

A new price is on the page within a quarter of a second of reaching the app. A new story is scored and in the forecasts about two seconds
after it arrives. Every source has its own worker, so a slow one holds nothing up.

**To add the Alpaca key:** make a free [paper only account](https://docs.alpaca.markets/us/docs/paper-trading), which needs an email address and
no money. Create a key there, open the file `.env` in the app's folder, paste the two parts after `ALPACA_KEY_ID=` and
`ALPACA_SECRET_KEY=`, save, and restart the app. Never paste them into a chat. The app only reads prices and news with them.

**Yahoo.** Its [terms](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) do not allow data to be collected automatically without
permission. The app still uses it for UK prices, past prices and company accounts, because no free official source was found for them.
Switch it off with `"enabled": false` in `config/sources.json`, but then the app has no UK prices or past prices.

**The news reader.** Written rules read each headline. An AI model is optional: install [Ollama](https://ollama.com/download), run
`ollama pull qwen2.5:7b`, and set `STOCKER_NEWS_READER=ai` and `STOCKER_MODEL=qwen2.5:7b` in `.env`. It takes seconds a story.

## Add your own algorithm

1. Open **Algorithm Lab**, choose the step to change and press "Make the brief". Paste the brief into Claude with your idea at the top.
2. Paste Claude's reply into the box. It is saved in the `algorithms` folder as a draft. Nothing runs yet.
3. Read the code, then approve it. The app runs its own tests in a sealed box.
4. Run the past test (2018 to 2023), then open the final period (from January 2024) once.
5. Start the live trial. The algorithm forecasts beside the app and changes nothing.
6. After 60 trading days, the switch opens if every condition is met. You press it. One press takes you back.

Four examples come with the app: `high-52w`, `no-quality`, `steady-range` and `trailing-stop`. Each has its formula, evidence and weaknesses
in `CARD.md`. They show how the Lab works and are not recommendations.

The sealed box is [Monty](https://github.com/pydantic/monty), a small free Python that has no way to reach the internet, files or
other programs. It could still have a fault nobody has found, so read the code first.

## What is where

| Folder | What it does |
|---|---|
| `stocker/adapters`, `refresh.py` | Fetch prices and news, within each source's limits |
| `stocker/permissions.py`, `config/sources.json` | What each source may be used for. Nothing is allowed unless it says so |
| `stocker/reader.py` | The written rules that read headlines |
| `stocker/labeller.py` | Runs the rules, or the optional local AI, on stories that may be scored. It never gives a price or a probability |
| `research/news_study.py` | The test of ways to read news, its hand-marked headlines and its results |
| `stocker/quant` | The forecast formulas. `REVIEW.md` lists their weak points |
| `stocker/ranges.py` | The price-range model: four models averaged, and the practice run over the past year |
| `stocker/methods.py`, `quant/methods.py` | The ten forecasting methods, saved and scored beside each other |
| `research/volatility_study.py`, `methods_study.py` | The tests that chose the price-range model, and their results |
| `research/direction_study.py` | The test of ten ways to guess up or down, and its results |
| `stocker/accounts.py`, `quant/quality.py` | Company accounts, the check against official US filings, and the quality and value score |
| `research/quality_study.py` | The test of "good and cheap" companies, and its results |
| `stocker/shortlist.py` | Which stories count first, and when a news factor is ready to use |
| `stocker/portfolio.py`, `quant/sizing.py` | Pretend orders, limits, costs and automatic exits |
| `stocker/results.py`, `quant/record.py` | Scores for finished forecasts, worked out from the saved log only |
| `stocker/lab`, `quant/lab.py` | The Algorithm Lab: the sealed box, past tests, live trials, the conditions and the switch |
| `algorithms` | Your algorithms, one folder each |
| `config/model.json` | Every weight and threshold, each with a reason |
| `web` | The screens. `web/dist` is the built version, so Node is not needed |

## Checks

`python -m pip install pytest` then `python -m pytest -q`. For the screens: `cd web && npm ci && npm run build && npm run test:screens`.

## Check the track record yourself

Press "Download the log" on the Track record page. The file has every official forecast with its inputs and result. Every score on that
page can be worked out again from that file. Saved forecasts, results and finished orders cannot be edited: the database refuses it.

## Data use

News comes from GDELT's free 15-minute files, about 5 MB each while the app is open. After a day closed, catching up can use up to
about 450 MB, and after three days or more up to about 700 MB. Set `catch_up_hours` and `long_catch_up_hours` in `config/sources.json` to
smaller numbers to use less.

## Limits

- The app's price factors showed a small real skill at 1 day in tests (0.023, where 0 is luck and 1 is perfect). That is too small to
  cover the cost of trading. The news factors have no test yet, only the track record you build by running the app.
- No bank or trading firm publishes the models it trades with. The methods here come from public research, and J.P. Morgan's RiskMetrics
  from 1994. Changing method changes the figures you see, never the suggestions.
- The news reader is a set of written rules. It leaves unscored what fits no rule, and it is sometimes wrong. The About page has its test result.
  Its author marked the test headlines, so the result probably flatters it. Reading news correctly is not the same as predicting prices.
- Dividends are left out of the pretend portfolio and of the market line it is compared with.

- The weights, half-lives, thresholds and skill setting are judgements. Nobody has shown that they predict share prices.
- Yahoo prices are unofficial and for personal use only. They can stop without notice.
- Company accounts come from Yahoo, which is not an official source. Yearly profit, equity and total assets are checked against US filings
  where the company makes them. Rolls-Royce, BAE Systems, Tesco, Glencore, Antofagasta, SSE and Centrica do not, so theirs are unchecked.
- "Good and cheap" companies did slightly worse, not better, in our own test. See the About page.
- Next results dates are not available from the free sources.
- The Lab's past tests cover only companies that still trade today, and have no past news. An AI that writes an algorithm may also remember
  how these shares did. The live trial is the fair test.
- Before sharing this app or using real money, check the data licences and the FCA rules.
