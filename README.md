# The Stocker Ledger

A private practice app that shows sourced news beside 497 US shares, explains past price moves, and gives fully worked
1-day, 1-week and 1-month forecasts. A pretend £10,000 portfolio follows the suggestions, and a track record checks every
forecast against what happened. Twelve forecasting methods, two of them using Claude, can be compared side by side, and the Algorithm Lab
lets you add, test and switch to algorithms of your own. It uses pretend money only.

**Practice tool. Forecasts are often wrong. Not financial advice.**

## Start it (Windows)

1. Install [Python 3.13](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. Double-click `start.bat`. The first start takes a few minutes to set up. Your browser then opens http://127.0.0.1:8765.

On Mac or Linux: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp .env.example .env && .venv/bin/python run.py`

The app updates only while it is open. Every start asks all price and news sources at once, collects the news
missed while it was closed (up to three days), and shows what changed since the last visit. Look at made-up data at any time with
http://127.0.0.1:8765/?demo=1.

## Find your way round

- **Home**: what changed, your pretend portfolio, your watchlist, signals, the biggest moves and the news that counts.
- **Shares**: every share, with a search box, sector and signal filters, and columns you can sort. The star adds a share to your watchlist.
- **A share's page**: the forecast and pretend order first, then tabs for its news, the reasons and the maths, and past results.
- Press `/` on any page to search. Track record, alerts, methods, the Algorithm Lab, the log and sources are under **More**.

The screens say "Leaning up" and "Leaning down" where the saved log says "Lean buy" and "Lean sell". The rules are the same. The watchlist is
kept in your browser, so another browser starts with an empty one.

## How live it is

| What | How old it is when you see it |
|---|---|
| Share prices | About 3 seconds, from one exchange (IEX). Needs a free Alpaca key |
| Daily closing prices | About 20 minutes after New York closes, from every US exchange |
| Interest and exchange rates | Once each working day |
| US company filings, central banks, UK statistics | About a minute after the feed shows them. Quarterly and yearly reports can take ten |
| World press through GDELT | Usually 1 to 4 hours after publication. That is GDELT's delay, and the app cannot shorten it |
| Company news from Alpaca | Asked for every 15 seconds |

A new price is on the page within a quarter of a second of reaching the app. A new story is scored and in the forecasts about two seconds
after it arrives. Every source has its own worker, so a slow one holds nothing up.

**The Alpaca key is needed for prices.** Without it the app shows news and the last prices it stored, marks them as out of date, and saves no forecasts.
To add it, make a free [paper only account](https://docs.alpaca.markets/us/docs/paper-trading), which needs an email address and
no money. Create a key there, open the file `.env` in the app's folder, paste the two parts after `ALPACA_KEY_ID=` and
`ALPACA_SECRET_KEY=`, save, and restart the app. Never paste them into a chat. The app only reads prices and news with them.

**Where figures come from.** Share prices: Alpaca. Company accounts: each company's own filings with the SEC. Interest rates: the US Treasury.
Exchange rates: the European Central Bank (Source: ECB statistics). Oil, copper and gold: funds traded in the US that follow them (BNO, CPER and GLD).

**The shares.** 497 companies in the S&P 500, one share class each, in 17 sectors. The names and SEC numbers came from
[Wikipedia's list](https://en.wikipedia.org/wiki/List_of_S%26P_500_companies) on 30 December 2026. Only shares whose news or price has changed are worked
out again, which is why the list can be this long. With 497 shares and 100,000 stories stored, a new story takes about a second to reach the forecasts, and when every
price moves at once the last share follows within about half a minute. The first start after this update also downloads ten years of prices for each new share.
The Algorithm Lab stays with the first 50 shares, so that its past tests and live trials remain comparable.

**Yahoo and UK shares.** Both were dropped on 30 December 2026. Yahoo's [terms](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) do not allow
data to be collected automatically without permission, and no free official source of UK prices was found. Nineteen US companies took the
places of the 20 UK ones, because a share needs at least five others in its sector to be compared with. Saved UK forecasts stay in the log. One whose
timeframe had not ended is marked as having no closing price, and does not count in the track record.

**The news reader.** Written rules read every headline as it arrives. The app's own forecast and suggestions use only these.

## Claude, through your own plan

The app can ask your own Claude Code for two more forecasts, shown beside the app's own and scored against it. No API key is needed.

1. Install [Claude Code](https://code.claude.com/docs/en/setup), open a terminal, type `claude` and sign in with your Claude account.
2. Start the app and open **More**, then **Claude**. The page says whether Claude was found, what it has read, how much was used, and how it is doing.

- **What it does:** it reads a short list of the most important headlines and gives an up, down or no view for shares in the news, at 1 day, 1 week and 1 month.
  Claude picks words. The app's own formula turns them into chances and ranges.
- **What it never changes:** the app's own forecast, the suggestions, the pretend orders and the saved log. Pick "Claude's view" or "Claude reads the news" as the method
  on a share's page to see its figures.
- **What it uses:** your plan's normal limits, which your chats and other Claude Code work share. The app stops at 40 calls in five hours unless you change that. That cap
  counts this app only, not your chats or other apps on the same plan. Once Claude reports
  that 80% of a plan limit is used, the app asks Claude only when you press a button, so your chats keep the rest. At your
  plan's limit it waits for the reset. If your account has paid extra usage switched on, the app stops when Claude Code reports it, but one call may already have
  counted. Switch extra usage off in your Claude settings to rule that out.
- **What is sent:** headlines whose source allows it, company names and the app's own scores. Never prices, Alpaca's news, or your pretend portfolio.
- **Your sign-in:** Claude Code keeps it. The app never reads or stores it, and stops if Claude Code is set up with an API key.
- **To switch it off:** use the switch on the Claude page, or put `STOCKER_CLAUDE=off` in `.env`. If the app cannot find Claude Code, put its full path there instead.

This is for your own use. A Claude plan may not be used to serve other people, so sharing this app would need an API key and
[Anthropic's commercial terms](https://code.claude.com/docs/en/legal-and-compliance).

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
| `stocker/claude` | Asks your own Claude Code, within your cap, and checks its answers. `CONTRACT.md` has the details |
| `stocker/labeller.py` | Runs the rules, or an optional local AI (`STOCKER_NEWS_READER=ai`), on stories that may be scored. It never gives a price or a probability |
| `research/news_study.py` | The test of ways to read news, its hand-marked headlines and its results |
| `stocker/quant` | The forecast formulas. `REVIEW.md` lists their weak points |
| `stocker/ranges.py` | The price-range model: four models averaged, and the practice run over the past year |
| `stocker/methods.py`, `quant/methods.py` | The twelve forecasting methods, saved and scored beside each other |
| `research/volatility_study.py`, `methods_study.py` | The tests that chose the price-range model, and their results |
| `research/direction_study.py` | The test of ten ways to guess up or down, and its results |
| `stocker/filings.py`, `accounts.py`, `quant/quality.py` | Company accounts read from SEC filings, and the quality and value score |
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
- Current prices come from one exchange (IEX), which handles a small part of US trading. They can differ slightly from the full market.
- Companies label figures in their filings differently. The app tries a short list of labels and shows which one it used. What it cannot find stays missing.
- "Good and cheap" companies did slightly worse, not better, in our own test. See the About page.
- Next results dates are not available from the free sources.
- The Lab's past tests cover only companies that still trade today, and have no past news. An AI that writes an algorithm may also remember
  how these shares did. The live trial is the fair test.
- Before sharing this app or using real money, check the data licences and the FCA rules.
