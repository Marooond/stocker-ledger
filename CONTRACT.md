# Shared contract (Stages 1 and 2). SPEC.md is the user's brief and wins on conflict except where noted here.
Python 3.13, FastAPI, stdlib sqlite3, httpx, numpy, scipy OK. All times stored as UTC ISO-8601 with Z. Runs on Windows:
use pathlib, tzdata, no POSIX-only calls. Missing data is `null` plus a reason, never a filled-in value. No emoji, no em dashes in UI copy.

## File ownership (edit only your own)
- DATA agent: stocker/db.py, stocker/adapters/*, stocker/calendars.py, stocker/permissions.py, stocker/labeller.py, stocker/refresh.py, config/sources.json, tests/test_data_*.py
- MATHS agent: stocker/quant/*, config/model.json, config/geo_exposure.json, tests/test_quant_*.py
- SCREENS agent: web/* (Vite + React + TS, builds to web/dist), web/src/fixtures/*
- Lead: stocker/service.py, stocker/api.py, run scripts, tests/test_integration_*.py, requirements.txt, README

## SQLite tables (DATA creates; `db.connect(path)` returns sqlite3.Connection with Row factory, WAL, and runs schema)
prices_daily(symbol, date 'YYYY-MM-DD' exchange-local, close REAL, adj_close REAL, volume, currency, unit, source, fetched_at, PK(symbol,date))
  close/adj_close in the quoted unit; currency 'GBP'|'USD', unit 'pence'|'pounds'|'dollars'|'index'. symbol = our id (config/shares.json). Everything new is in dollars; pence and pounds remain only in rows saved for the UK shares.
quotes(symbol PK, price, prev_close, currency, unit, price_time, fetched_at, source, delay_label 'Live (IEX only)'|'Delayed'|'End of day')
stories(id PK, source, source_story_id, url, domain, title, summary, published_at, seen_at, credibility, may_send_to_ai INT, cluster_id, kind 'news'|'filing'|'official')
story_tickers(story_id, ticker)   story_categories(story_id, category)
labels(cluster_id PK, event_type, category, tickers JSON, direction, relevance, novelty, materiality, driver, reason, evidence_quote, labeller_version, labelled_at, status 'ok'|'rejected', reject_reason)
source_status(source PK, last_ok_at, last_attempt_at, last_error, expected_interval_s, enabled INT, calls_today INT, calls_day)
forecasts(id INTEGER PK, ticker, horizon '1d'|'1w'|'1m', made_at, official INT, base_price, base_price_time, target_date, model_version, payload JSON) -- a trigger blocks UPDATE and DELETE
app_sessions(id PK, started_at, last_alive_at)

## DATA public functions
refresh.refresh_prices(conn, client, cfg), refresh.refresh_news(conn, client, cfg), refresh.label_pending(conn, cfg) -> each returns dict summary and never raises: failures go to source_status.
  Each adapter obeys its rate limit (GDELT: one request per 5s process-wide, combine aliases into OR queries, back off on 429; SEC: under 10/s). First run backfills 2 years daily prices.
calendars.is_open(market, dt), previous_session(market, date), add_sessions(market, date, n), session_close_utc(market, date), sessions_between(market, a, b). Holidays computed for 2024 to 2028.
permissions.allowed(source, action, domain=None) -> bool; default no; domain blocklist (bbc, theguardian, londonstockexchange, investegate, RNS mirrors) overrides the source. labeller calls it itself immediately before sending.
labeller: Ollama at http://127.0.0.1:11434, model from .env STOCKER_MODEL. If unreachable: stories stay unlabelled, status says so. Story text goes in a delimited data field; output validated by schema and word-for-word evidence_quote; numbers clipped is NOT allowed, out of range = reject.

## MATHS public functions (pure; no DB, no clock, no network)
quant.events: score_events(events:list[Event], horizon, cfg) -> NewsScore(N, weights per event); expected_effect(events); priced_in(car,E); z_news(...)
  Event(cluster_id, s, r, c, n, m, age) age in trading days, fractional allowed.
quant.vol: ewma_daily(returns, 0.94); sigma_h(sigma_d,h,attention)
quant.factors: beta(r_i, r_m); car_since(...); reversal_z; trend_z; economy_z(share_returns, macro_returns dict) -> (z, per-driver parts); attention_z(counts60, today)
quant.combine: forecast(z:dict[str,float|None], sigma_d, attention, price, horizon, cfg) -> dict matching `Forecast` below. None z scores 0 and marks unavailable.
quant.moves: unusual_moves(dates, r_i, r_m, window='day'|'week'|'month') -> list of {start,end,return_pct,market_part_pct,own_part_pct,z}; |z|>=2 using only prior data for sigma and beta. No look-ahead.
quant.suggest: suggestion(S, alpha, cost, stale, grade) -> label per SPEC section 8 (held=False for Stage 1)
Company quality and value: see "Stage 3 additions".

## Forecast JSON
{"horizon":"1w","h":5,"p_up":0.513,"mid":100.13,"ranges":{"50":[lo,hi],"80":[..],"95":[..]},"mu":..,"alpha":..,"S":..,"sigma_d":..,"sigma_h":..,"attention":..,"ic":0.03,"price":..,
 "drift":..,"factors":[{"key":"company_news|sector_news|geopolitics|economy|reversal|trend|quality","label":"Company news","weight":..,"z":..|null,"contribution":..,"available":bool,"reason":str|null,"story_ids":[..]}],
 "maths":[{"title":"Combined signal","formula":"S = ...","filled":"S = 0.35 x 0.397 + ...","result":0.194}], "warnings":[str]}
drift + sum(contributions) == mu to 1e-12. mid = the median, P0*exp(mu).

## HTTP API (Lead builds; SCREENS codes against it with fixtures of the same shape)
GET /api/overview -> {app_name,now,categories:[{key,label}],indices:[{id,name,price,change_pct,price_time,delay_label,stale}],lead_ticker,offline_gap:{hours}|null,
  shares:[{ticker,name,market,category,price,currency,unit,change_pct,price_time,delay_label,stale,grade,forecasts:{"1d":{p_up,range80:[lo,hi],mid},"1w":..,"1m":..}|null,suggestion:{label,horizon,reason}}]}
GET /api/news?category=&ticker= -> {stories:[Story]}
  Story={id,title,summary,url,source,domain,published_at,seen_at,tickers:[..],categories:[..],direction:number|null,breaking:bool,credibility,kind,scored:bool,unscored_reason,copies:int}
GET /api/share/{ticker} -> {share:(as overview row),forecasts:[Forecast x3],made_at,model_version,sentence:{"1d":..,"1w":..,"1m":..},
  cases:{"1w":{bear:{price,trigger},base:{..},bull:{..}},..},strongest_objection,would_change:[{text,date|null}],changed_since:[str],
  history:[{date,close}] up to 2y,moves:{day:[Move],week:[Move],month:[Move]},stories:[Story],costs:{round_trip_pct}}
  Move={start,end,return_pct,market_part_pct,own_part_pct,z,stories:[Story]}  empty stories -> UI says "No clear cause found"
GET /api/log?ticker= -> {rows:[{id,ticker,horizon,made_at,official,base_price,p_up,range80,target_date,model_version}],gaps:[{date,reason:"App closed"}]}
GET /api/sources -> {sources:[{key,name,enabled,ok,last_ok_at,last_error,permissions:{..},terms_url,date_checked,note}],labeller:{ok,model,note,reader:'rules'|'ai'}}
POST /api/refresh -> {ok:true}   WS /ws -> {"type":"updated"} ; client refetches.
App name: "The Stocker Ledger".

## Stage 2 additions
Tables: story_tone(story_id, tone), gdelt_files(stamp, state), results(forecast_id PK, no edits), orders (one waiting per ticker, finished ones locked), settings, alerts.
labeller: the model answers in words (effect, size, directness, freshness) and labeller.py turns them into direction, materiality, relevance and novelty. An unknown word is rejected.
quant.events.distinct: one share, one event type, same direction, within two trading days = one event, strongest kept.
quant.record: scores from log rows alone. quant.sizing: limits and costs. results.settle_due writes each result once, at the close of target_date.
GET /api/log.csv, /api/record, /api/portfolio, /api/alerts. POST /api/portfolio/{buy|sell|cancel}, /api/settings, /api/alerts/seen.

## Stage 3 additions

- `config/shares.json`: `shares` (497, all US, 17 categories with at least six in each; `core` marks the first 50, which the Algorithm Lab and the market input use; `context_names` count only beside a business word; an id with `.US` avoids one used by a saved UK forecast; `alpaca` = price symbol, `cik` = SEC number), `former` (UK shares no longer followed: names for the log, no new data), `former_benchmarks`, `benchmarks`, `macro` (`alpaca` = followed through a fund, `official` = `treasury` or `ecb`).
- Prices: `alpaca.get_quotes` (one request for all shares), `alpaca.get_bars` (daily history, up to 10,000 days of data a page). Interest and exchange rates: `adapters/official.py`. A source with `"kind": "figures"` in sources.json has no news.
- The range models' market input is stored in `bars` as `MARKET` (`ranges.market_level`). It replaced the VIX.
- Tables `accounts` (figures), `accounts_basis` (the tags and filing behind each), `accounts_status`, `splits`. `accounts_checks` is no longer used.
- `accounts.refresh_accounts(ctx)`: weekly, on its own thread. `accounts.score_all(...)` -> `{ticker: (FactorScore, page block)}`.
- `/api/share/{ticker}` gains `accounts: {bank, z, reason, measures[], figures[] (each with its `filing`), peers[], from_filings, market_value, fetched_at, ...} | null`.
- With no readable company news, every timeframe says "No view", whatever the grade.

## Forecasting methods

- `stocker.methods.METHODS`: the ten methods. `ledger` is the app's own and the only one that makes suggestions and the official log. A range method swaps `sigma_d`; a direction method swaps `S`.
- Each forecast carries `by_method: {key: {p_up, mid, ranges} | null}`. Share rows carry `by_method: {key: {horizon: {p_up, range80, mid}}}` without `ledger`.
- Table `method_forecasts(forecast_id, method, p_up, low80, high80, low95, high95)`: every method's answer, saved with each official forecast.
- `/api/methods` -> `{default, methods:[{key, changes, study:{horizon:{in80,gain,t}|{ic,t,passes}}, live:{horizon:{n,days,in80,brier,score}}}]}`. `live` counts only forecasts every method made.
- `/api/past/{ticker}` -> `{unit, saved:[{horizon, made_at, base_price, target_date, status, final_price, reason, by:{key:[p_up,low80,high80]}}], replay:{horizon:{key:[[set, due, price, low, high, end]]}}, replay_why}`. `replay` is a practice run, never a saved forecast.
- `/api/overview` gains `since` (last visit against now; settings keys `screen`, `screen_before`; visits under 30 minutes apart count as one) and `live` (`prices_at, news_at, unread, models, models_why`).
- `POST /api/refresh` asks every source at once, at most once a minute -> `{ok, asked}`.

## Stage 4 additions, the Algorithm Lab

- `algorithms/<name>/{manifest.json, algorithm.py, test_algorithm.py, CARD.md}`. The database keeps the approved copy, and only that copy runs. Changed code needs a new version number.
- Steps (`stocker.lab.plugins.POINTS`): news_scorer, factor, volatility, combiner, probability, exit_rule. `points.RETURNS` and `points.BOUNDS` say what each must answer.
- `lab.box.Box.run(code, snapshot, settings, when)`: one run in the sealed box (Monty, a separate process). 5 seconds, 256 MB, 20,000 characters of output. `BoxError` for anything that goes wrong.
- `lab.backtest.Run(a, past, costs, tick, stop).go("choosing" | "final")` -> scores by timeframe, or `{untestable: reason}`. Every share in a snapshot has every input asked for.
- `quant.lab`: pure scores and `gates`, the conditions for the switch. All must be `True`.
- Tables: `algorithms`, `lab_tests` (one per version and period), `lab_forecasts`, `lab_exits`, `lab_events`. Results and events cannot be edited.
- `GET /api/lab`, `/api/lab/job`, `/api/lab/brief?point=`, `/api/lab/algorithm?name=&version=`. `POST /api/lab/{add|approve|test|stop|shadow|activate|retire}`. A refusal is 409 with the reason in words.
- A switched-on algorithm that fails is retired at once, the version before it takes over, and an alert says so. `model_version` on each forecast gains `+name@version`.

## Live updates (30 December 2026)
- `reader.read(title, tickers, categories, aliases, names)` and `reader.filing(...)` -> `(label or None, reason)`, in the AI label's form. `labeller.run_rules` stores them with `labeller_version` = `reader.VERSION`. Change the version whenever a rule changes: every stored story from the last 45 days is then read again.
- `STOCKER_NEWS_READER` in .env: `rules` (default) or `ai`. The model version has `+rules-1` in it when the rules are in use.
- Permission `may_score_by_rules` is separate from `may_send_to_ai`. Both default to no, and the blocked domains bar both.
- One worker for each news source, one for prices, one that makes forecasts. `_build_step` runs a second after news, and while only prices move, at most every 5 seconds or 8 times as long as the last build took.
- `/ws` sends `{type:"prices", quotes:{symbol:{price, price_time, change_pct}}}` within 0.25 s of a change, and `{type:"updated"}` when the pages were made again. The screen shows a quote only when it is later than the page's own.
- `Service.daily_cache` holds figures made only from daily closes. `_check_daily` empties it when any close changes.
- `fetch(..., only_if_changed=True)` sends ETag and Last-Modified back. `forget(source)` must follow a failure to store.
- SEC: the feed of new filings once a minute, then only the companies in it, and every company each 15 minutes (`settings.edgar_sweep`).
- GDELT: a file is asked for from 10 minutes before the time in its name, because that is when they appear.
- `overview.live` gains `reader` and `fast_us`.

## Hundreds of shares

- `svc.rebuild(conn)` makes every page. The worker calls `rebuild(conn, full=False, news=...)`, which makes only pages that are out of date (`_out_of_date`): news about the share, its sector or the world; a price at least 0.1% away; accounts; settings; or ten minutes. What does not fit in about 1.5 seconds follows at once (`svc.waits`).
- Work for one share belongs in `inputs`, `build_share` or `_finish`, never in a loop over all shares in `_rebuild`.
- Anything new that a page depends on must be added to `depends` in `_out_of_date`, or pages will not follow it.
- `svc.stories` is a `StoryList`: use `.about`, `.named`, `.sector`, `.world`. `svc.news` holds entries with private `_` keys, so use `public()`.
- `svc.lab.shares` and `svc.lab.covers(ticker)`: the core shares only.
- Sources never write while they fetch. They add to `ctx.notes`, and `refresh.store_stories` writes the notes and the stories together in one short transaction.
- Alpaca is asked for symbols in groups (`alpaca.in_groups`). A symbol it refuses is left out for a day.
- SEC: 8-K feed every minute, 10-Q and 10-K feeds every ten minutes, every company at most 5,000 requests a day (about every 2.4 hours).

## Claude through the user's own subscription (30 December 2026)
The app runs the user's own installed, signed-in Claude Code (`claude -p`). It never reads, stores or logs the sign-in, and never uses an API key. The rules (`reader.py`)
still read every story at once and the official forecast is unchanged. Claude adds two direction methods, saved and scored beside the others:
`claude` = Claude's own view of a share; `claude_news` = the app's formula with Claude's reading of a story in place of the rules' wherever Claude has read it.
Claude never gives a price or a probability. It picks words, tables turn words into scores, and the app's formula does the maths.

**`stocker/claude/runner.py`** (no database)
- `ClaudeError(msg)`; `NotReady(ClaudeError)` with `.state` in `missing|signed_out|api_key`; `LimitReached(ClaudeError)` with `.resets_at: datetime|None`, `.paid: bool`, `.limit` (as in `ask`, or None).
- `find(env) -> Path|None`: `STOCKER_CLAUDE` in .env (a path, or `off` to never use Claude), else `shutil.which`, else the usual native install folders. `sign_in(exe, stop=None) -> {"plan","version"}` or raises NotReady, from `claude auth status` (any email is dropped at once), falling back to "unknown" when that command is not there.
- `ask(exe, model, system, data, *, timeout=90, stop=None, effort="low") -> Reply(text, model, seconds, input_tokens, output_tokens, limit)`; `limit = {"status","kind","used": 0..1|None,"resets_at": datetime|None,"paid": bool}|None`.
- Command: `-p --output-format stream-json --verbose --tools "" --strict-mcp-config --disable-slash-commands --no-session-persistence --setting-sources "" --model M --system-prompt S`; data on stdin as UTF-8; `MAX_THINKING_TOKENS=0`; effort through `CLAUDE_CODE_EFFORT_LEVEL` (thinking cannot be turned off on these models, only lowered; low for fast, medium for strong); version 2.1.62 was no quicker with it; an empty working folder; no window on Windows. S is one line of plain ASCII without quotes, `%`, `^`, `&`, `|`, `<`, `>`, `!`, because npm installs a `.cmd` file on Windows. Never a shell.
- Removed from the child's environment: anything that would bill an API account or send traffic elsewhere (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, ANTHROPIC_BASE_URL, CLAUDE_CODE_USE_*, AWS_*, GOOGLE_*, and so on), and the app's own keys. If the `init` line's `apiKeySource` is present and not `none`, stop: NotReady("api_key"). If `isUsingOverage` is true, raise LimitReached(paid=True), because that is paid extra usage. Kill the whole process tree on timeout or stop.

**`stocker/claude/prompts.py`** (pure) `VERSION="c1"`
- `READ_SYSTEM`, `read_data(items, names, categories) -> str`, `parse_read(text, items, known, categories) -> {id: label dict | Rejected}`. Item: `{"id","title","tickers":[..]}`. Label dict has the same keys as `labeller.validate` returns, using labeller's word tables. Answer: `{"r":[[n,[tickers],effect,size,directness,freshness,event_type,category,driver,"reason, under 12 words"],...]}`.
- `VIEW_SYSTEM`, `view_data(briefs, world) -> str`, `parse_views(text, briefs) -> {ticker: {"views":{h:word},"why","against","story_ids"} | Rejected}`. Brief: `{"ticker","name","sector","scores":{trend,reversal,economy,quality: z|None},"news":[{"id","title","hours"}]}`; `world`: list of the same news items. Answer: `{"v":[[ticker,d,w,m,"why","against",[line numbers]],...]}`.
- `VIEW = {"strong_up":2.0,"up":1.0,"none":0.0,"down":-1.0,"strong_down":-2.0}`. `VIEW_WORDS` for the screen.
- `Unreadable` is raised when the whole answer is useless: not JSON, the wrong top level, or three or more rows that all have the wrong shape or are missing.
- A reading of no ticker, no category and no effect, size or driver is valid ("this moves nobody"): category and driver `none`.
- One bad row rejects that row only. Nothing is repaired, except that a code fence round the JSON is allowed. A number in `why` or `against` that is not in the data given rejects the row, and so does a link, markup or half of a surrogate pair.

**`stocker/claude/budget.py`** Tables `claude_calls(id, at, kind 'read'|'view', model, items, seconds, input_tokens, output_tokens, status 'running'|'ok'|'limit'|'failed', error)`.
- `begin(conn, now, kind, model, items, cap, share=1.0) -> call_id | None` (atomic: None when the calls in the last 5 hours have reached the cap, or reading has reached `share` of it), `finish(conn, call_id, reply|None, status, error)`, `usage(conn, now, cap) -> {...}` as in `use` below. `close_lost(conn)`: at a start, calls left `running` by a forced stop become `failed` and still count towards the cap. `runner.tidy()` removes the empty folders such a stop leaves in the temp folder.

**`stocker/claude/desk.py`** `Desk(service)`, two workers, `read_step` and `view_step`, so a new story does not wait for a view.
- Tables: `claude_labels` (the columns of `labels`, plus `model`), `claude_views(id, ticker, made_at, model, prompt, views JSON, why, against, story_ids JSON)` never edited, `claude_used(forecast_id, view_id)`.
- Only stories that pass `labeller._may_send` at the moment of sending, headline only, never one that `labeller.addresses_ai`. No price, no Alpaca text, nothing about the portfolio. Scores are the app's own, to one decimal.
- Settings key `claude`: `{"on":true,"auto":true,"model":"fast"|"strong","per_5h":40}`. fast = `claude-haiku-5-5`, strong = `claude-sonnet-5-6`. Reading may use 60% of the cap.
- A view counts while it was made during or after the last finished session. A share is due when it has a sendable headline from the last 5 trading days and either no view that counts or a newer headline, at most every 15 minutes a share. Shares without news are not asked about, and the method shows nothing for them.
- A refused view counts as a look: that share waits for a newer headline, or for the user to ask.
- Backlog reading stops at 40% of the cap, new stories at 60%. From 80% of the cap only asked-for shares and shares with news under 2 hours old get a view. Small batches wait up to 10 minutes.
- `claude_news` uses a Claude label only when it is a reading: status `ok`, or rejected with `labeller.NO_DRIVER` ("nothing here moves the share"). An answer that failed the checks leaves the rules' label in place.
- Everything after `budget.begin`, saving included, is guarded: any exception backs off 1, 2, 4 ... 30 minutes for that kind of question, keeps the work and halves the batch.
- `api_key` found during a call: no more calls until a restart, or until the user presses Ask or saves settings. `limit`: paused until it resets, kept across restarts; pressing Ask, or switching off and on, clears the pause.
- `_ready` waits for a share's view only inside its existing 15 minutes after a start, only for shares `view_step` would ask about now, only until that share has been asked about once
  (answered, refused or failed), never within 20 minutes of its next opening, and never while Claude is off, missing, paused or at its cap.

**HTTP**
- `GET /api/claude` -> `{status:{state:"off|starting|missing|signed_out|api_key|limit|cap|error|ready", words, plan, version, resets_at, busy:{kind,items}|null}, settings, models:[{key,name,id,line}],
  use:{calls, cap, frees_at, plan_used:0..1|null, plan_kind, saving, today:{calls,stories,shares,input_tokens,output_tokens}, seconds:{read,view}}, queue:{stories,shares},
  reads:[{id,title,url,source,tickers,at,claude:{direction,size,reason}|null,reject_reason,rules:{direction,reason}|null,same:bool|null}] (30 newest), agreement:{both,same},
  views:[{ticker,name,made_at,model,views:{h:{word,words,p_up|null}},why,against}] (newest for each share, at most 60), record:{claude|claude_news:{h:{n,days,needed,brier,app_brier,gap,t|null,verdict}}}}`. `gap` below 0 means Claude did better than the app on the same forecasts. `size` is none|small|medium|large.
  `brier`, `app_brier` and `gap` are averages of daily averages. `verdict` is `early` before `needed` days (1d 60, 1w 60, 1m 210), then `better` or `worse` at |t| of 3 or more, else `no_difference`.
  "Nothing here moves the share" comes back as `claude:{direction:0,size:"none",reason}` with `reject_reason` null, and counts in `same` and `agreement`. Those compare only where Claude and the rules both have a reading.
  `plan_used` is 1 while the state is `limit`. Otherwise it is the fullest limit Claude Code last put a figure on, kept in the settings key `claude_plan` until that limit resets. From 0.8, `saving` is true and only what the user asks for is sent.
- `GET /api/claude/share/{ticker}` -> `{state, words, view:(as above)|null, why_none:str|null, stories:[(as reads)], can_ask:bool}`
- `POST /api/claude/settings` (any of the four; per_5h 1 to 500) -> `{ok}`; 422 otherwise. `POST /api/claude/ask {ticker?}` -> `{ok, asked:int}`; 409 with a reason. No ticker means the most useful batch now. An ask skips the 15 minutes, never the cap. `asked` counts shares. `can_ask` is also true at `limit`, because asking tries again.
- `methods.live` keeps counting forecasts that all ten earlier methods made. The two Claude methods never shrink it. `study` is `{}` for them: Claude may remember past prices, so it has no past test.

**How pages follow Claude**
- `Desk.look(conn, stories, now)` runs before `_out_of_date` and works out which views count and a second `StoryList` with Claude's readings in it. It is made again only when the stories or the readings change.
- `Desk.mark(ticker, category)` is part of `depends`: the view that counts, and the Claude readings that touch the share. So a new view or reading, and a view that runs out, remake only the shares concerned.
- `Desk.take(conn, found, now)` scores the news again with Claude's readings, for the shares being remade. `svc.built[0]` must stay complete, because the queue reads every share's inputs from it.
