# Review of the forecast maths, Stage 1

One author wrote and reviewed this code, working through the five roles in SPEC section 3. It is a self-review, not an independent one.
The brief's formulas were built as written. The problems below are reported, not changed.
Figures marked (sim) come from random numbers, not market data. No real price has been used to test whether the model forecasts anything.

## Most important findings

1. **The priced-in share is mostly noise when E is small.** Suppose the market has not reacted at all. CAR is then random, about half the time with the wrong sign, so the share priced in is 0 about 50% of the time whatever E is. With 1.5% a day of own-share noise (sim):

   | E | Trading days since news | Priced in = 1, news score erased | Average score kept |
   |---|---|---|---|
   | 0.2% | 1 | 45% | 53% |
   | 1% | 1 | 25% | 63% |
   | 1% | 5 | 38% | 56% |
   | 4% | 1 | 0.4% | 85% |

   In the right-hand column 100% would be correct. Small stories behave like a coin toss between a full score and nothing. The app adds a note when E is below one day's volatility, if `sigma_d` is supplied.
2. **Offsetting stories create a cliff.** Two equal stories of +0.8 and -0.8 (r = c = n = 1, m = 0.6) give E = 0 and no score. Change the second to -0.79 and E is 0.06%. A CAR of +1% then gives z = 0, and a CAR of -1% gives z = 0.28. Reversing the sign of a tiny E reverses that result.
3. **E does not fade but N does.** An old story counts in full in E and hardly at all in N, so they can have opposite signs. New bad news can then be called "priced in" because the share rose on older good news. The code notes this. A likely better design measures CAR and the priced-in share for each story separately.
4. **The brief needs a cut-off age.** Without one, old stories would stay in E for ever. This is an addition: 5, 15 and 50 trading days, five half-lives, in `model.json`.
5. **Buy is close to unreachable.** At IC 0.03 and 1.8% daily volatility, S must exceed these values, when S can never pass 3:

   | | US | UK |
   |---|---|---|
   | 1 day | 7.4 | 11.1 |
   | 1 week | 3.3 | 5.0 |
   | 1 month | 1.6 | 2.4 |

   This is an honest result of low skill and real costs. The rules should not be loosened. The app should say so.
6. **The 40% to 60% limit depends on volatility.** With IC 0.05 and every factor at 3, the highest chance at 1.8% daily volatility is 57.8%, 58.5% and 59.7%. It passes 60% when daily volatility is below 0.35%, 0.78% and 1.61%. At 0.5% it reaches 65.8% for one month. The cause is one fixed drift for all shares. Many large, steady shares sit below 1.61%, but passing 60% also needs extreme signals. The app warns when it happens. The brief's "58% to 59%" is slightly low for one month.

## Mathematician

- Checked the worked example. One-month P(up) is 0.526496, which prints as 52.6%, not 52.7%. Everything else matches.
- Drift plus contributions equals mu within 1e-12, and the code refuses to return a forecast otherwise.
- sqrt(3/5) gives the t-distribution a standard deviation of sigma_h.
- News z never reaches 3, because N is always below 1. One perfect fresh story gives at most 1.5.
- mu is a log return, so the middle estimate is the median price, not the average.
- Edge (log return) is compared directly with cost (percent). At these sizes the difference is negligible.

## Statistician

- Neither IC nor any weight has been fitted or tested here.
- Factors are treated as if they had spread 1 and were unrelated. News usually has a smaller spread, and trend, economy and sector news overlap. The real meaning of IC x S therefore differs from the textbook one.
- **Economy z hides weak links.** Dividing by the fitted spread gives a full-size score even when drivers explain nothing. With five unrelated drivers (sim, 400 runs), z had a spread of 1.04 and passed 1 in 30% of runs. The code flagged 92% as weak, but still uses the score as asked. Scaling by R-squared deserves a later test.
- Unusual moves: testing about 500 days for each of 20 shares at 2 standard deviations will flag hundreds by chance or fat tails. A flag is a question, not a finding.
- Attention is unstable for quiet shares. If one story in 60 days is normal, one story today gives z = 7.6 and the full 45% widening. If all past days are identical, it is not available.
- EWMA with decay 0.94 effectively uses about 30 days, so ranges react late to a change in volatility. The 80% range is not yet checked for calibration.

## Investment banker

- "Materiality 1 = 10%" treats a merger bid and a product launch alike. A bid can move a target 30%.
- One drift for all shares ignores their different risk and dividends.
- Conflict stories need a clear meaning of direction. Here it is the effect on the broad market, and exposure -1 means the category moves the opposite way. The labeller must follow this, or defence and energy scores will have the wrong sign.
- Stories naming a company use the direction for that company and skip the exposure table. A story naming only companies in another category is not counted.
- "Materials" mixes gold and copper miners, which often react in opposite ways to conflict.

## Quant researcher

- Unusual moves use only earlier days for beta and spread. Changing later data leaves earlier results the same, by test. Calendar weeks and months are used because choosing the largest overlapping window would leak later data.
- The economy fit excludes the last five days. The reversal scale does too.
- London, New York and futures prices close at different times. Same-date returns are not simultaneous, which biases UK sensitivities, usually towards zero. Peers in the other market have the same problem.
- Economy uses share minus market, not share minus beta x market, so a high-beta share keeps some market movement.
- A sector average of one or two peers is mostly another share's own news. With no usable peer the market is used, and the reason says so. Today that applies to Amazon.
- Reversal and trend are well known. Any edge may be gone, or smaller than cost.
- The first proper comparison is with the drift-only forecast.

## Risk officer

- Invalid price, NaN, infinity or zero volatility gives no forecast, with a reason. Missing factors score 0 and are marked.
- **Edge grows with uncertainty.** Alpha is IC x sigma_h x S, so heavy media attention or earnings raises the edge and makes Buy easier, although attention is not meant to be a signal. Recommendation: test alpha with the unwidened volatility.
- An unknown earnings date gives a warning rather than silence.
- Several UK/US pairs will move together. Forecasts are made one share at a time and show no combined risk.
- A stale comparison series, more than three trading days behind, is dropped.

## Disagreements

| Question | Views | Recommendation |
|---|---|---|
| Keep the priced-in step? | Banker: yes, the idea is right. Statistician: no, it adds noise for small E. | Keep it, show the note, and compare it with a no-adjustment version in the Algorithm Lab. |
| Should a weak economy link count? | Quant: shrink it. Mathematician: follow the definition given. | Follow the definition now and show the weak-link note. |
| Is "no edge" nearly always acceptable? | Risk: yes. Banker: users may find it unhelpful. | Accept it. Skill has not been shown. |

# Stage 2 review

Same author, same five roles, still not independent.

## Mathematician
- Checked the portfolio against hand-worked cases: size limits, buying and selling costs, splits, and cash that always adds up.
- Scores are recalculated from the downloaded log and must match the page exactly, by test.
- The 1% loss limit uses the lower edge of the 80% range. A gap can lose more, and the screen says so.

## Statistician
- Twenty shares on one day are not twenty tests. Skill is measured per day, with an error that allows for overlapping timeframes, and turned into an "independent forecasts" count. Confidence depends on that count.
- The starting skill of 0.03 counts as 1,600 forecasts, so early luck barely moves it. It can fall to 0 but not rise above 0.05.
- The bars on the calibration chart assume independent forecasts, so they are too short. The caption says so.
- 24 method and timeframe pairs were tested for direction. One passed. With t > 3 needed first and t > 2 again later, luck alone is unlikely, but the shares were picked today and that flatters every method.

## Investment banker
- Different headlines about one announcement now count once. Two real events of one type, in the same direction and within two days, will also merge. That loses less than counting one sale four times.
- The AI often picks the wrong event type. That can stop two headlines from merging. It does not change the direction.
- Dividends are left out, so high-dividend shares look slightly worse than they are, and so do the trackers.

## Quant researcher
- An order fills at the first price stamped after it. A test tries to fill at the price that prompted it and fails.
- Upper and lower exits are checked only while the app is open. A price that touched an edge while it was closed is missed.
- The price factors' 1-day skill is worth about 0.07% a day above the average share, against a cost of 0.4% to 0.6%. Daily trading on it would lose money.

## Risk officer
- "Buy" drops to "Lean buy", and automatic buying stops, when the record is worse than both simple guesses.
- Automatic pretend buying is on by default and can be turned off. There is no code that can reach a broker's order service.
- UK shares are bought in pounds and US shares in dollars at the latest exchange rate, so the portfolio carries currency risk.

## Found by running it on live data, 22 December 2026

| Problem | Effect | Fix |
|---|---|---|
| Yahoo had no closing price for the FTSE 100 fund on 18 and 21 December | UK shares could not be compared with the market, so their news was not scored | Compare with the FTSE 100 index itself |
| News factors were used before 70% of the reading list was read | A view could rest on one story | They now wait, by test |
| Training the range model used every processor core | The local AI slowed from seconds to minutes | One maths thread |
| The AI misquoted a real AstraZeneca story, so it was rejected | An important story was lost | The AI answers with a line number and the app copies the line |
| Filing notices say that a form was filed, not what it says | The AI spent time on nothing | They are shown but not sent |

## Disagreements

| Question | Views | Recommendation |
|---|---|---|
| Score news before every story is read? | Statistician: wait for all. Banker: the top stories carry the information. | Use it at 70% of the shortlist by importance, and show what is waiting. |
| Use boosted trees, which did best in 2024 to 2026? | Quant: they failed in the choosing years, so picking them now is hindsight. | Not used. Run them beside the current model in the Algorithm Lab. |

# Stage 3 review

Same author, same five roles, still not independent.

## Mathematician
- Each measure is a place in the sector, turned into a point on a normal curve. Scores in a sector add up to zero, by test, so no sector is favoured as a whole.
- Ranks throw away distance: first by a mile and first by an inch score the same. With six to eight companies that is safer than letting one set the scale.
- The average of three scores has a smaller spread than the other factors (about 0.7 against 1), so this factor pushes a little less than its weight suggests. Left alone, because the evidence for it is weak.

## Statistician
- One test was run, on a simpler version of the score. At 1 month the ranking skill was -0.044 (t = -2.3, 143 months), at 1 week -0.018 (t = -1.9). It points the wrong way and does not reach the t > 3 asked of any new signal, in either direction.
- The shares were chosen today. Winners that once looked expensive are over-represented, which pulls the result down. How much cannot be measured with free data, because failed companies are missing.
- The price ranges were tested again on all 51 shares with nothing changed. The 80% range held 80.3% (1 day), 77.5% (1 week) and 78.3% (1 month) in 2024 to 2026. Still slightly narrow beyond a day.

## Investment banker
- Banks are measured on return on equity, equity to assets and earnings yield. Net debt and operating profit mean nothing for a bank.
- Operating profit is compared with the price of the whole business, debts included, so a company cannot look cheap only because it borrowed.
- UK and US accounting differ (leases, development costs, and how banks net their derivatives), so a close ranking between a UK and a US company means little. US banks look slightly better cushioned than UK banks for this reason.
- Sectors are broad. Tesla, Tesco and Diageo share a group, and an oil-services firm sits with oil producers.

## Quant researcher
- Figures have no filing date in Yahoo's data, so past scores cannot be rebuilt from the app's own table. The study used SEC filing dates instead.
- A share split after the last share count would make the market value wrong by the split ratio. The app detects this and leaves the price measure out.

## Risk officer
- Adding this factor raised the 1-month data quality to C when no news could be read, which would have allowed a suggestion without news. Now no share gets a view without its own news. This is stricter than the brief.
- Accounts are up to six months old for UK companies. A profit warning reaches the forecast through news, not through this factor.
- A figure that disagrees with the official filing by more than 1% is shown and not used.

## Found by running it on live data, 24 December 2026

| Problem | Effect | Fix |
|---|---|---|
| Prices were asked for one share at a time, twice a minute | 3,106 requests by 17:23 on 22 December with 20 shares. With 51, the app's own daily limit would have been reached the same afternoon | 20 shares to a request, at most once a minute |
| Names with a second meaning (Apple, Intel, Rolls-Royce cars, RTX graphics cards, other countries' national grids) | Unrelated stories linked to shares | Exclusions, by test |
| Law firms looking for clients, and shopping offers | 220 of the stored stories named a followed share but reported nothing about it. The AI marked one law firm advert as bad for Intel | Such headlines are no longer linked to shares |
| Yahoo's servers do not all hold the newest quarter | HSBC's accounts went back from June to March | A newer quarter already stored is kept |
| Only six banks | One missing figure removed the score for all of them | A seventh bank, NatWest |

## Disagreements

| Question | Views | Recommendation |
|---|---|---|
| Keep the 20% weight at 1 month after a bad test? | Statistician: cut it. Banker: decades of published evidence outweigh one biased test. | Keep the brief's weight for now, say so on the page, and let the saved forecasts decide. A version without it is the first thing to try in the Algorithm Lab. |

# Forecasting methods, 24 December 2026

## Mathematician
- The app's own range is now the geometric mean of four daily volatilities. That is the plain average on a log scale, so no model can dominate by being large.
- GJR-GARCH fixes the long-run variance at the sample's own. This leaves three numbers to fit per share and avoids the usual failures of the full fit.
- Historical simulation is centred on the median past surprise. Without that, 12 years of rising prices would be passed off as a view on direction.
- Snap-back returns zero, not a guess, when the gap does not close within about 30 trading days. This is the paper's own condition.

## Statistician
- The rule was written before the results: replace the default only if better with t > 2 in both periods, at two of three timeframes. The four-model average passed at all three (choosing t 3.0, 3.9, 3.6; testing t 4.3, 4.2, 5.1). The gain in score is 0.2% to 0.5%, so a reader will not notice it.
- The 2024 to 2026 years have now been used for several studies. They are no longer untouched. The saved live forecasts are the only clean test left.
- Official forecasts now wait up to 15 minutes after a start for the models and the news of each share. On 24 December some were saved in the first seconds, with the simpler formula, and those stay in the log as they are.
- Live scores compare methods only on forecasts that all ten made. Shares move together, so the number of days matters more than the number of forecasts, and both are shown.
- The practice run at 1 month uses overlapping periods. About 12 of its results are independent. The page says so.

## Investment banker
- "The models JPMorgan or Jane Street use" cannot be supplied: they are private. The page says this first, and each method names the public work behind it.
- RiskMetrics is a real J.P. Morgan method, and it came last. A famous name is not evidence.

## Quant researcher
- Snap-back is run by trading firms within the day, across thousands of shares, at far lower cost. Here it has daily closes and 51 shares. A failed test here says little about theirs.
- The neural network is small on purpose. Larger ones need more data than 51 shares can give.
- Each method changes one step only, so a difference between two rows has one cause.

## Risk officer
- Ten methods invite picking the one that agrees with you. So the choice changes what is shown and never the suggestion, the pretend trades or the official log.
- A replayed past can look like a track record. It has its own heading, says it was not saved at the time, and covers ranges only.
- The app fetches more at each start. A press of the button is limited to once a minute, and each source's daily limit still applies.

## Disagreements

| Question | Views | Recommendation |
|---|---|---|
| Let the best live method take over by itself? | Quant: yes, after enough results. Risk officer: no, the switch is the user's. | Show the live record. The user presses the switch, which arrives with Stage 4. |
| Keep RiskMetrics when it does worst? | Statistician: remove it. Banker: it is the best known yardstick. | Keep it, and say it came last. |

# Stage 4 review, the Algorithm Lab, 25 December 2026

## Mathematician
- The deflated Sharpe ratio is worked out again whenever a version is tried, because each try raises the bar for all of them. With few tries their spread is badly measured, so it is never taken to be smaller than chance alone gives, 1/(T - 1).
- An algorithm answers in fixed units with fixed limits. A number outside them counts as a failure and is never clipped in silence.
- A probability is turned back into the signal that would give it, and that signal keeps the app's limits. So no algorithm can claim a 90% chance.

## Statistician
- Every condition is judged on the same forecasts as the version in use, averaged by day, with Newey-West errors for the overlap.
- Sixty days of 1-month forecasts hold only about three separate months. The error allows for overlap but is itself shaky with so few. Passing at 1 month after 60 days is weak evidence, and the app should be watched for longer.
- The choosing period's last 1-month results fall in January 2024, inside the final period. This is one month in three years. It is known and accepted.
- The final period is opened once for each version, but the same years are used for all versions and were used in earlier studies here. The live trial is the only clean test.
- A combiner or factor that gives the same ranking as the version in use on past prices is called untestable. It must then reach strength 3 live, not 2.

## Investment banker
- The four examples cover ideas people often ask for. None beat the app's own method on 2018 to 2023, and that is the useful result: a good story and a published paper are not enough.
- Buying near the 52-week high worked in the published US data to 2001. On these 51 shares it did not.

## Quant researcher
| Example | Past test, 2018 to 2023 | Strength | Verdict |
|---|---|---|---|
| `high-52w` | Its score alone: skill -0.004 (1 week), -0.019 (1 month). It lowers the 1-month ranking skill from 0.032 to 0.005 | -0.3, -0.7; ranking -2.3 | Fails |
| `no-quality` | Cannot be tested on the past: no free record of past accounts scores | | Live trial only |
| `steady-range` | Range score 0.23% (1 day) and 0.24% (1 week) worse | -4.1, -2.9 | Fails |
| `trailing-stop` | 0.32% worse a trade, and it changed 66% of trades | -2.0 | Fails |

- While building, `trailing-stop` was also run on the final period (0.62% worse a trade, strength -3.9) and `high-52w` was tested in an earlier study here. So for those two the final period is not untouched.
- Earlier reviews promised three trials. Leaving out quality is `no-quality`. Boosted trees are on the Forecasting methods page. A version without the priced-in step is not built: no plug-in step can see a story before that adjustment, so it needs a change to the app.

## Risk officer
- The code runs in Monty, a separate Python with no way to reach files, the internet, keys or programs, with limits on time and memory. Crashes, endless loops, huge memory use and attempts to connect were all tried and contained.
- Monty limits what the language can do. It is not a full wall around the process, and a public bounty found faults that have since been fixed. So the code is shown first and runs only after approval, and approval is tied to the exact files that were shown.
- pytest never collects the `algorithms` folder, because that would run unread code outside the box.
- A switched-on algorithm that fails is retired at once, the version before it takes over, and an alert says so. An exit rule can only make the app sell earlier.
- The switch, the approval and the final period need a press each. The app never presses them.

## Found by running it on live data, 25 December 2026

| Problem | Effect | Fix |
|---|---|---|
| A company listed in January 2022 had a price but no factors yet | The past test of `no-quality` crashed on that day | A share is shown to an algorithm only once the app can forecast it |
| On Windows, a folder junction was not recognised as a link | An algorithm folder could point somewhere else on the computer | Links and junctions are both refused, and the page says why |
| Any running past test blocked every button | A finished trial could not be switched on for some minutes | Only the test buttons wait |

## Disagreements

| Question | Views | Recommendation |
|---|---|---|
| Is 60 days enough at 1 month? | Statistician: no. Quant: the brief sets 60, and the past tests must pass too. | Keep 60 as the brief says, and treat an early pass at 1 month with care. |
| Ship examples that fail? | Banker: it looks odd. Risk officer: they show the conditions working. | Ship them as drafts, and say on the README that they are not recommendations. |


# Live updates and reading news without an AI model, 30 December 2026

## Statistician
- 217 company checks on headlines kept apart until the rules were fixed: rules 205 right, nothing 174, Loughran-McDonald word list 121. On 74 industry and world headlines: 72, 52, 51.
- The person who wrote the rules also marked the headlines, before running any reader. That flatters the rules. Evidence: weak. A second set of 57 stories, marked by someone else, is still to be run through the rules.
- On that second set, qwen2.5:3b got 36 right, qwen2.5:7b 52, and scoring nothing 48. The 7b's lead over scoring nothing is 4 stories, which could be luck.
- Accuracy hides what matters, because most headlines deserve no score. The study also reports missed, backwards and wrongly scored headlines.

## Investment banker
- Faster is worth most for company news. For the forecasts here, which look 1 day to 1 month ahead, seconds change almost nothing. Speed helps the reader see what is happening. It does not add skill.

## Quant researcher
- The rules give the same answer every time, name the rule used and can be tested honestly on old headlines. An AI model cannot, because it may have seen what happened next.
- No test here shows that news read by either method predicts returns. The track record decides that.
- Forecasts saved from now on have `rules-1` in their version, so the two readers can be told apart. Forecasts saved before are unchanged. In a live trial, both sides use the same reader on the same day, so the comparison stays fair.

## Risk officer
- Publishers who bar computer analysis (the BBC, the Guardian, the London Stock Exchange) are not scored by rules either. This is a second permission, and it defaults to no.
- Yahoo's terms were read for the first time. They do not allow automatic collection without permission. Nothing new uses Yahoo. The existing use is the owner's decision, and is stated in the README and on the Sources page.
- More requests are made to official feeds, each at most once a minute and with a daily limit. Feeds that support it answer "not changed" and send nothing.

## Computer scientist
| Problem | Effect | Fix |
|---|---|---|
| All news sources were asked one after another | One slow source held up the rest: a round took 35 seconds on the owner's PC | One worker for each source |
| The AI read five stories, then waited | A backlog of hundreds of stories took many minutes | Rules read 345 stories before the first page opened |
| A new price waited for the forecasts to be made again | Up to 30 seconds | Prices go to the screen by themselves within 0.25 seconds |
| Figures from daily closes were worked out for each new price | Each rebuild took about twice as long | Kept until a daily close changes |
| GDELT files were asked for after the time in their name | About 20 minutes lost | Asked for from 10 minutes before it |
| The chart was drawn again from nothing at each update | It flickered and lost its place | The chart is moved |

## Disagreements

| Question | Views | Recommendation |
|---|---|---|
| Use the 7b model in the background to check the rules? | Statistician: its lead is too small to know. Computer scientist: it doubles the parts that can fail. | Leave it off. Look again once the second set has been run through every reader. |
| Rebuild forecasts for every price? | Banker: no use at these timeframes. | At most every few seconds. |


# Leaving Yahoo and the UK shares, 30 December 2026

## Statistician
- The VIX was replaced by the middle share's volatility over the last 5 days. On about 114,000 past forecasts at each timeframe, walk-forward from 2018 to 2026, the differences were at most 0.05%, with a strength of about 1 or less (`research/market_input_study.py`). Using no market input at all was slightly worse at 1 day and 1 week. Evidence: good for "about as good", none for "better".
- The live trial goes on. Each trial forecast is compared with the app's own forecast for the same share and day, so both sides changed together. UK forecasts whose timeframe had not ended get no result and do not count. The 60 days are counted from US results.
- The studies of 51 shares were made with the old list. They have not been run again on the new one.

## Investment banker
- UK and US accounts follow different rules, so dropping the UK shares makes sector comparisons cleaner. It also leaves a portfolio in one country and one currency.
- Nineteen US companies were added so that every sector still has six. They were picked by size and sector, not by how their shares did.
- A company that reports no operating profit gets profit before tax and interest instead. That can include one-off gains.

## Risk officer
- Every price now depends on one free service. If it stops, prices go out of date, and the app says so and saves no forecasts.
- Alpaca's market data page was read. Its full customer agreement was not.

## Computer scientist
| Problem | Effect | Fix |
|---|---|---|
| A fund's price is on another scale than the commodity it follows | The guard against wrong prices would refuse it | The guard is skipped once, when the source changes |
| A dropped share has no new prices | Its forecasts would wait for ever | They are closed as "no closing price", with the reason |
| Debt has no single label in filings | A missing part could look like zero debt | The label used is stored and shown, and nothing is filled in |


# From 50 to 497 shares, 30 December 2026

## Statistician
- More shares mean more lucky ones. The highest of 497 forecasts overstates its own chance by more than the highest of 50 does. The Buy rule asks each share to pass on its own and does not correct for this. The track record is the check.
- Shares in one sector move together, so ten times the shares does not give ten times the evidence.
- The range models learn from every share, on every tenth day. With the same number of rows, all shares on staggered days did as well as or better than whole histories of half as many (0.0002 to 0.0033 in QLIKE, t from 0.1 to 3.3, two splits of the first 50). Tested on the first 50 only.
- Shares the models had never seen were forecast slightly worse, by 0.001 to 0.005 (t from 0.3 to 3.4).
- Today's S&P 500 leaves out companies that failed or shrank, so past ranges may look a little calmer than they were.

## Investment banker
- The exposures of the nine new sectors to world events are judgements, like the first eight.
- With 14 to 49 companies in a sector, "good and cheap for its sector" compares like with like better than six did. The figures of the 447 new companies have not been checked by hand.
- Procter & Gamble moved from Consumer to Food and household.

## Quant researcher
- The live trials and past tests keep to the first 50 shares. Changing the list halfway would mix two experiments.
- The direction and range studies were not run again on the new list.

## Risk officer
- Alerts are raised only for a full Buy and for shares held. Slight leans on 497 shares would hide them.
- The pretend portfolio's limits are unchanged, so it still holds only a few shares.

## Computer scientist
| Problem | Effect | Fix |
|---|---|---|
| Every page was made again each time | 27 seconds with 497 shares | Only pages that are out of date, in short passes. Checked to equal making everything again |
| Every story was read again each time | 4 seconds with 100,000 stories | Only new or newly scored ones. Checked in the same way |
| Company names that are ordinary words | False news about Target, Ford or Visa | They count only beside a business word. On 16 GDELT files not used for tuning, 4 of about 185 headlines were wrong, and those 4 were then fixed |
| One symbol Alpaca does not know | It may refuse the whole request | The group is split until only that symbol is left out |
| A news source marked its files as read, then waited for another source | "Database is locked" for up to 15 seconds | Everything is written in one short step |
| A company files its profit under a new name | No accounts for Broadcom | The other name is used where the usual ones have stopped |

Not tested: real replies from Alpaca for any share, because there is no key yet.
