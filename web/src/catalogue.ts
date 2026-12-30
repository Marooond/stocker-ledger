import type { ShareDetail, ShareRow } from './types';
import { HORIZONS } from './format';

export type Kind = 'own' | 'range' | 'direction';
export interface Source { url: string; text: string; strength: 'Strong' | 'Mixed' | 'Weak' | 'Background' }
export interface Method { key: string; name: string; kind: Kind; line: string; how: string; formula: string; who: string; weak: string; sources: Source[];
  /** True when no past test is possible, so only the live record counts. */
  untestable?: boolean;
  /** Why this method has nothing for a share, when the reason is not a short price history. */
  none?: string }

export const OWN = 'ledger';

/** Plain-English notes for each method. The test results come from the app, not from here. */
export const METHODS: Method[] = [
  { key: OWN, name: "The app's own", kind: 'own', line: 'Averages four range models, and gets its lean from news, the economy and past prices.',
    how: 'Four models each guess how much the share will move: Log-HAR, boosted trees, GARCH and a small neural network. The app averages them, because different models make different mistakes. The lean up or down then comes from seven factors, with news first.',
    formula: 'daily volatility = (HAR x trees x GARCH x network)^(1/4), middle = drift + IC x volatility x signal',
    who: 'Averaging several forecasts is common practice. This exact mix was chosen by this app\'s own test, not taken from a firm.',
    weak: 'The news part cannot be tested on the past, so its value is unproven. The 1-week and 1-month ranges have been a little too narrow.', sources: [] },
  { key: 'har', name: 'HAR volatility', kind: 'range', line: 'Volatility over the last day, week, month and half year, combined by a straight-line formula.',
    how: 'Calm days tend to follow calm days, and rough days follow rough days. HAR looks at how much the share moved over the last day, week, month and half year, adds how rough the whole market has been and recent falls, and finds the mix that best predicted the next move over 12 years.',
    formula: 'ln(next variance) = a + b1 ln(day) + b2 ln(week) + b3 ln(month) + b4 ln(half year) + b5 ln(market) + b6 (falls)',
    who: 'A standard starting point in published volatility research. New models are usually judged by whether they beat it.',
    weak: 'It reacts after a shock, not before it.',
    sources: [{ url: 'https://ideas.repec.org/a/oup/jfinec/v7y2009i2p174-196.html', text: 'Corsi, 2009 (abstract read): the original model, with "remarkably good" forecasts for its simplicity', strength: 'Strong' },
      { url: 'https://arxiv.org/pdf/2607.05291', text: 'Brini, 2026 (abstract read): large pre-trained AI models do not beat HAR as a group', strength: 'Mixed' }] },
  { key: 'trees', name: 'Boosted trees', kind: 'range', line: 'Machine learning: many small yes-or-no rules added together.',
    how: 'The computer builds 150 small decision trees one after another. Each new tree corrects the mistakes of those before it. It uses the same inputs as HAR, but can learn rules such as "a fall matters more when the whole market is already rough".',
    formula: 'ln(next variance / monthly variance) = tree 1 + tree 2 + ... + tree 150',
    who: 'Widely used in published machine learning research on markets.',
    weak: 'It can learn patterns that were only luck. In our test it was no better than HAR in the years used for choosing.',
    sources: [{ url: 'https://econpapers.repec.org/RePEc:oup:jfinec:v:21:y:2023:i:5:p:1680-1727.', text: 'Christensen, Siggaard and Veliyev, 2023 (abstract read): machine learning beat HAR for volatility', strength: 'Mixed' },
      { url: 'https://nber.org/papers/w25398', text: 'Gu, Kelly and Xiu, 2020 (abstract read): trees and neural networks did best among many methods for US shares', strength: 'Mixed' }] },
  { key: 'net', name: 'Neural network', kind: 'range', line: 'A small network that learns curved patterns in the same inputs as HAR.',
    how: 'Three small networks, each with two hidden layers of 16 and 8 units, learn from the same inputs as HAR. Their answers are averaged, because one network alone changes a lot with its random starting point. It trains in seconds on a laptop processor.',
    formula: 'ln(next variance / monthly variance) = average of 3 networks',
    who: 'Published research on markets uses much larger versions, trained on far more data.',
    weak: 'Nobody can read its reasons directly. With daily data for 51 shares it has little to learn from.',
    sources: [{ url: 'https://nber.org/papers/w25398', text: 'Gu, Kelly and Xiu, 2020 (abstract read): trees and neural networks did best among many methods for US shares', strength: 'Mixed' }] },
  { key: 'garch', name: 'GARCH', kind: 'range', line: 'Volatility jumps after a shock, more after a fall, then fades back to normal.',
    how: 'Each share gets its own model. Today\'s volatility is part long-run average, part yesterday\'s volatility and part the size of the latest move. Falls count for more than rises. This version is called GJR-GARCH.',
    formula: 'variance tomorrow = w + (a + g if the price fell) x (last move)^2 + b x variance today',
    who: 'A textbook risk model, taught widely and used in risk research for decades.',
    weak: 'It only sees daily closing prices, so it misses what happened within the day.',
    sources: [{ url: 'https://econpapers.repec.org/RePEc:jae:japmet:v:20:y:2005:i:7:p:873-889', text: 'Hansen and Lunde, 2005 (abstract read): for IBM shares, versions that treat falls differently beat the basic model', strength: 'Mixed' }] },
  { key: 'riskmetrics', name: 'RiskMetrics (J.P. Morgan)', kind: 'range', line: "J.P. Morgan's published 1990s risk formula. Recent days count most.",
    how: 'An average of past squared moves, where each day counts 6% less than the day after it. It has no training step. J.P. Morgan gave the method away in 1994 so that others could measure risk in the same way. It is not what the bank trades with today.',
    formula: 'variance tomorrow = 0.94 x variance today + 0.06 x (last move)^2',
    who: 'Published by J.P. Morgan in October 1994, and one of the best known risk methods.',
    weak: 'The weakest range method in our test at all three timeframes. It is here as a well-known yardstick.',
    sources: [{ url: 'https://www.msci.com/research-and-insights/paper/return-to-riskmetrics-the-evolution-of-a-standard', text: 'MSCI, Return to RiskMetrics: the history of the method', strength: 'Background' }] },
  { key: 'history', name: 'Historical simulation', kind: 'range', line: "Replays the share's own past surprises, resized to today's volatility.",
    how: 'It takes every past surprise in the share, measured against what HAR expected at the time, and resizes them to today. The range then comes from what really happened, with no assumed bell curve. The two sides of the range can differ.',
    formula: 'price = price now x exp(middle + volatility today x past surprise)',
    who: 'A common family of methods for measuring risk at banks. The Bank of England has studied it.',
    weak: 'It assumes the future will bring the same kinds of surprise as the past. It was clearly worse at 1 month in our later test.',
    sources: [{ url: 'https://ideas.repec.org/p/boe/boeewp/0525.html', text: 'Gurrola-Perez and Murphy, 2015, Bank of England (abstract read): resizing past surprises often works better than using them as they are', strength: 'Mixed' }] },
  { key: 'trend', name: 'Trend', kind: 'direction', line: 'Past winners keep winning. Uses the return from 12 months ago to 1 month ago.',
    how: 'Shares are ranked by how they did from 12 months ago to 1 month ago, against their market. The method leans towards past winners. The last month is left out because very recent moves often reverse.',
    formula: 'signal = (return from 12 months ago to 1 month ago, against the market) / its usual size, between -3 and +3',
    who: 'One of the most studied effects in finance. The fund manager AQR has published research on it.',
    weak: 'It did not pass our test on these 51 shares, and it can fail badly when markets turn.',
    sources: [{ url: 'https://econpapers.repec.org/RePEc:bla:jfinan:v:48:y:1993:i:1:p:65-91', text: 'Jegadeesh and Titman, 1993 (abstract read): past winners beat past losers over 3 to 12 months, and part of the gain later faded', strength: 'Strong' },
      { url: 'https://www.aqr.com/Insights/Research/Journal-Article/A-Century-of-Evidence-on-Trend-Following-Investing', text: 'AQR, A Century of Evidence on Trend-Following Investing (summary read): tested back to 1880, by a firm that sells funds', strength: 'Mixed' }] },
  { key: 'snapback', name: 'Snap-back (statistical arbitrage)', kind: 'direction', line: 'A share stretched away from its sector should come back towards it.',
    how: 'It takes 60 days of returns and removes what the sector explains. If the gap that is left usually closes within about 30 trading days, the method expects it to close again. Trading desks call this family of ideas statistical arbitrage.',
    formula: 'signal = -(gap now - usual gap) / usual spread of the gap',
    who: 'Published by two researchers in quantitative finance. Trading firms are known for this family of ideas, but their versions are private, trade far faster and pay much lower costs.',
    weak: 'It did not pass our test. The paper itself found that its profits shrank after 2002.',
    sources: [{ url: 'https://ideas.repec.org/a/taf/quantf/v10y2010i7p761-782.html', text: 'Avellaneda and Lee, 2010 (abstract read): it worked on US shares from 1997 to 2007, but less well from 2003', strength: 'Mixed' }] },
  { key: 'drift', name: 'No view', kind: 'direction', line: 'No opinion at all. Assumes only the small usual rise of the market.',
    how: 'It ignores the news and all signals. Every share gets the same small daily rise. This is the yardstick: a method that cannot beat it over time is adding nothing.',
    formula: 'signal = 0, middle = 0.02% a day',
    who: 'The usual starting point in honest testing.',
    weak: 'It can never tell one share from another.', sources: [] },
  { key: 'claude', name: "Claude's view", kind: 'direction', line: 'Claude reads the headlines and scores, then says which way it leans.', untestable: true,
    none: 'Claude has no current view on this share. It is only asked about shares with recent news, and only while it is switched on.',
    how: "Claude, through your own Claude plan, sees the share's recent headlines and four of the app's scores. It picks one word for each timeframe, from strong down to strong up, with its reason and the strongest reason against. It never gives a price or a chance. The app turns the word into a number and does the rest.",
    formula: 'signal = strong up +2, up +1, none 0, down -1, strong down -2, middle = drift + IC x volatility x signal',
    who: 'A general AI model made by Anthropic. It was not built to forecast shares, and nobody has shown that it can.',
    weak: 'No past test is possible, because Claude may remember what prices did. Only the live record counts. The same question can also get a different answer on another day.', sources: [] },
  { key: 'claude_news', name: 'Claude reads the news', kind: 'direction', line: "The app's own formula, with Claude's reading of each story in place of the rules' reading.", untestable: true,
    none: 'Claude has read no recent story about this share, so there is nothing to compare.',
    how: "The app's written rules label each headline as good or bad and say how much it matters. This method swaps in Claude's labels wherever Claude has read the story, and changes nothing else. So any difference in results comes from the reading alone.",
    formula: "signal = the app's own weighted factors, with news scores from Claude's labels where there are any",
    who: "This app's own design. Claude is made by Anthropic and runs through your own Claude plan.",
    weak: 'No past test is possible, because Claude may remember what prices did. Only the live record counts. Reading a headline well is also not the same as predicting a price.', sources: [] },
];

export const methodOf = (key: string) => METHODS.find(m => m.key === key) ?? METHODS[0];
export const GROUPS: [Kind, string][] = [['own', "The app's own method"], ['range', 'How far might it move?'], ['direction', 'Which way might it go?']];

const WHY = 'This method does not have enough price history for this share.';
/** The same share as another method sees it. Prices, news and suggestions stay as they are. */
export function shareBy(s: ShareRow, key: string): ShareRow {
  if (key === OWN || !s.forecasts) return s;
  const by = s.by_method?.[key];
  return { ...s, forecast_reason: methodOf(key).none ?? WHY, forecasts: Object.fromEntries(HORIZONS.map(h => [h, by?.[h] ?? null])) as ShareRow['forecasts'] };
}
export function detailBy(d: ShareDetail, key: string): ShareDetail {
  if (key === OWN || !d.forecasts) return d;
  return { ...d, share: shareBy(d.share, key), forecasts: d.forecasts.flatMap(f => { const v = f.by_method?.[key]; return v ? [{ ...f, ...v }] : []; }) };
}
