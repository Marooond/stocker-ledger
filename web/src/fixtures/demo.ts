/**
 * DEMO data. Loaded only when the address has ?demo=1. Every company, price and story is invented,
 * and prices use repeated digits so they cannot be mistaken for real ones.
 */
import { METHODS, OWN } from '../catalogue';
import { isNum } from '../format';
import type { Accounts, AlertsData, ClaudeData, ClaudeOpinion, ClaudeRead, ClaudeShare, Forecast, Horizon, LabData, LabDetail, LabRow, LabScore, LogData, MethodsData, Move, Overview, PastData, PortfolioData, RecordData, RecordRow, ShareDetail, ShareRow, SourcesData, Story, ViewWord } from '../types';

const now = Date.now(), iso = (hoursAgo: number) => new Date(now - hoursAgo * 3600e3).toISOString();
const dayOf = (ms: number) => new Date(ms).toISOString().slice(0, 10);

const CATS = [['ai_chips', 'AI and chips'], ['pharma', 'Pharma'], ['materials', 'Materials'], ['energy', 'Energy'], ['defence', 'Defence'], ['banks', 'Banks'], ['consumer', 'Consumer'], ['utilities', 'Utilities']];

// ticker, name, market, category, price, unit, today %, signals z[7] (null = missing)
type Row = [string, string, 'US', string, number | null, 'dollars', number | null, (number | null)[]];
const ROWS: Row[] = [
  ['DEMOA', 'Acorn Pretend Chips', 'US', 'ai_chips', 111.11, 'dollars', 2.22, [1.9, 0.8, -0.6, 0.3, -0.9, 1.4, 0.55]],
  ['DEMOB', 'Bogus Silicon', 'US', 'ai_chips', 222.22, 'dollars', -1.11, [-1.2, 0.8, -0.6, 0.2, 0.5, 0.4, null]],
  ['DEMOC', 'Cardboard Pharma', 'US', 'pharma', 3333.3, 'dollars', 0.33, [0.4, 0.2, 0, -0.1, 0.1, -0.3, null]],
  ['DEMOD', 'Dummy Medicines', 'US', 'pharma', 444.44, 'dollars', -4.44, [-2.6, -0.4, 0, -0.1, 1.3, -0.8, null]],
  ['DEMOE', 'Example Mining', 'US', 'materials', 5555.5, 'dollars', 1.55, [0.9, 1.1, 0.7, 1.3, -0.4, 0.9, null]],
  ['DEMOF', 'Fictional Copper', 'US', 'materials', 66.66, 'dollars', 0, [0, 1.1, 0.7, 1.2, 0, 0.2, null]],
  ['DEMOG', 'Glasshouse Energy', 'US', 'energy', 777.77, 'dollars', 0.77, [null, 0.6, 1.5, 0.9, -0.2, 0.5, null]],
  ['DEMOH', 'Hollow Shields', 'US', 'defence', 888.88, 'dollars', 1.88, [0.7, 0.5, 2.1, 0, -0.5, 1.1, null]],
  ['DEMOI', 'Imaginary Bank', 'US', 'banks', null, 'dollars', null, []],
  ['DEMOJ', 'Joke Shop Group', 'US', 'consumer', 99.99, 'dollars', -0.99, [-0.5, -0.2, -0.3, 0.1, 0.4, -0.6, null]],
];

const story = (id: string, h: number, title: string, summary: string, tickers: string[], cat: string, direction: number | null, x: Partial<Story> = {}): Story => ({
  id, title, summary, url: `https://example.com/demo/${id}`, source: 'Demo Newswire', domain: 'example.com', published_at: iso(h), seen_at: iso(h - 0.1), tickers,
  categories: [cat], direction, breaking: false, credibility: 0.8, kind: 'news', scored: direction !== null, unscored_reason: direction === null ? 'It names no reason that would change the company\'s value.' : null, copies: 1, ...x,
});
const STORIES: Story[] = [
  story('s1', 0.6, 'Acorn Pretend Chips says invented orders doubled in its make-believe quarter', 'The made-up chip maker raised a made-up sales forecast. This story exists only to show how the page looks.', ['DEMOA', 'DEMOB'], 'ai_chips', 0.8, { breaking: true, copies: 11 }),
  story('s2', 3, 'Dummy Medicines halts a trial of a pill that does not exist', 'The pretend company said the pretend study missed its main goal.', ['DEMOD'], 'pharma', -0.7, { copies: 6 }),
  story('s3', 5, 'Imaginary strait closes to imaginary tankers', 'Fictional shipping firms sent pretend cargoes the long way round.', ['DEMOG', 'DEMOH'], 'energy', 0.4, { source: 'The Demo Courier' }),
  story('s4', 9, 'Example Mining keeps its pretend dividend unchanged', 'No change from last year, in a year that also never happened.', ['DEMOE'], 'materials', 0),
  story('s5', 20, 'Joke Shop Group names a new head of whoopee cushions', 'The appointment starts next month.', ['DEMOJ'], 'consumer', null),
  story('s6', 30, 'Copper stand-in rises on made-up demand', 'Pretend traders pointed to pretend factories.', ['DEMOF', 'DEMOE'], 'materials', 0.5),
  story('s7', 24 * 9, 'Bogus Silicon delays its next invented processor', 'The delay is six fictional months.', ['DEMOB', 'DEMOA'], 'ai_chips', -0.5),
  story('s8', 24 * 24, 'Demo regulator opens a pretend review of chip exports', 'The review covers no real company.', ['DEMOA', 'DEMOB'], 'ai_chips', -0.4, { kind: 'official', source: 'Demo Regulator', credibility: 1 }),
  story('s9', 24 * 46, 'Acorn Pretend Chips files its fictional annual report', 'The filing lists no real figures.', ['DEMOA'], 'ai_chips', 0.3, { kind: 'filing' }),
];

// Claude's invented views, a word for each timeframe. Shares that are not here have none.
const VIEW_VALUE: Record<ViewWord, number> = { strong_up: 2, up: 1, none: 0, down: -1, strong_down: -2 };
const VIEW_TEXT: Record<ViewWord, string> = { strong_up: 'Strongly up', up: 'Up', none: 'No clear view', down: 'Down', strong_down: 'Strongly down' };
const VIEWS: Record<string, [number, ViewWord, ViewWord, ViewWord, string, string]> = {
  DEMOA: [0.4, 'up', 'strong_up', 'none', 'The invented orders are new and touch the main pretend product.', 'The share has already risen, so the made-up news may be in the price.'],
  DEMOD: [2.8, 'strong_down', 'down', 'down', 'A failed pretend trial removes the reason many made-up buyers had.', 'The fall today is large, and large falls sometimes reverse.'],
  DEMOG: [4.6, 'up', 'none', 'none', 'Longer pretend routes could lift imaginary energy prices for a while.', 'The strait could reopen at any time.'],
  DEMOE: [8.7, 'none', 'none', 'none', 'An unchanged pretend dividend tells nobody anything new.', 'Rising made-up metal prices could still help.'],
};

// Student-t with 5 degrees of freedom.
const T = { '50': 0.7266868, '80': 1.4758840, '95': 2.5705818 } as const;
const cdf5 = (t: number) => { const a = Math.atan(t / Math.sqrt(5)), c = Math.cos(a), s = Math.sin(a); return 0.5 + (a + s * (c + (2 / 3) * c ** 3)) / Math.PI; };
const W: Record<Horizon, number[]> = { '1d': [0.4, 0.15, 0.15, 0.1, 0.15, 0.05, 0], '1w': [0.35, 0.15, 0.15, 0.1, 0.1, 0.1, 0.05], '1m': [0.25, 0.1, 0.1, 0.1, 0.05, 0.2, 0.2] };
const F = [['company_news', 'Company news'], ['sector_news', 'Sector news'], ['geopolitics', 'Geopolitics'], ['economy', 'Economy'], ['reversal', 'Recent price move'], ['trend', 'Trend'], ['quality', 'Company quality and value']];
const HS: [Horizon, number][] = [['1d', 1], ['1w', 5], ['1m', 21]];

function forecast(r: Row, horizon: Horizon, h: number): Forecast {
  const P = r[4]!, z = r[7], w = W[horizon], sd = 0.018, att = 1, ic = 0.03;
  const S = w.reduce((a, x, i) => a + x * (z[i] ?? 0), 0), sh = sd * Math.sqrt(h) * 1.15, alpha = ic * sh * S, drift = 0.0002 * h, mu = drift + alpha, k = Math.sqrt(3 / 5);
  const q = (t: number): [number, number] => [P * Math.exp(mu - sh * k * t), P * Math.exp(mu + sh * k * t)];
  const n = (v: number) => v.toFixed(4);
  // The other methods, by the same rule as the real app: a range method changes the width and a direction method changes the signal.
  const other = (key: string, i: number) => {
    const m = METHODS.find(x => x.key === key)!, w2 = sh * (m.kind === 'range' ? [0.94, 1.03, 0.97, 1.08, 1.16, 1.01][i - 1] : 1), S2 = m.kind === 'direction' ? ({ trend: z[5] ?? 0, snapback: -0.8, drift: 0, claude: VIEWS[r[0]] ? VIEW_VALUE[VIEWS[r[0]][horizon === '1d' ? 1 : horizon === '1w' ? 2 : 3]] : 0, claude_news: S + 0.2 }[key] ?? 0) : S, mu2 = drift + ic * w2 * S2;
    const span = (t: number): [number, number] => [P * Math.exp(mu2 - w2 * k * t), P * Math.exp(mu2 + w2 * k * t)];
    return { p_up: cdf5(mu2 / (w2 * k)), mid: P * Math.exp(mu2), ranges: { '50': span(T['50']), '80': span(T['80']), '95': span(T['95']) } };
  };
  return {
    horizon, h, p_up: cdf5(mu / (sh * k)), mid: P * Math.exp(mu), ranges: { '50': q(T['50']), '80': q(T['80']), '95': q(T['95']) },
    by_method: Object.fromEntries(METHODS.map((m, i) => [m.key, m.key === OWN ? null : (m.key === 'snapback' && r[0] === 'DEMOB') || (m.untestable && !VIEWS[r[0]]) ? null : other(m.key, i)])),
    mu, alpha, S, sigma_d: sd, sigma_h: sh, attention: att, ic, price: P, drift,
    factors: F.map(([key, label], i) => ({
      key, label, weight: w[i], z: z[i] ?? null, contribution: ic * sh * w[i] * (z[i] ?? 0), available: z[i] !== null, reason: z[i] !== null ? null : i === 6 ? 'The company accounts have not arrived yet.' : 'The labeller has not finished reading this company\'s stories.',
      story_ids: z[i] === null ? [] : i === 0 ? STORIES.filter(s => s.scored && s.tickers.includes(r[0]) && s.id !== 's3').map(s => s.id) : i === 2 && ['energy', 'defence'].includes(r[3]) ? ['s3'] : i === 1 && r[3] === 'ai_chips' ? ['s8'] : [],
    })),
    maths: [
      { title: 'Combined signal', formula: 'S = sum of (weight x score)', filled: `S = ${w.map((x, i) => `${x} x ${z[i] ?? 0}`).join(' + ')}`, result: S },
      { title: 'Expected size of moves', formula: 'sigma_h = sigma_d x sqrt(h) x (1 + 0.15 x clip(attention, 0, 3))', filled: `sigma_h = ${sd} x sqrt(${h}) x (1 + 0.15 x ${att})`, result: sh },
      { title: 'Expected edge', formula: 'alpha = IC x sigma_h x S', filled: `alpha = ${ic} x ${n(sh)} x ${n(S)}`, result: alpha },
      { title: 'Chance of rising', formula: 'P(up) = T5( mu / (sigma_h x sqrt(3/5)) )', filled: `P(up) = T5( ${mu.toFixed(6)} / (${n(sh)} x 0.7746) )`, result: cdf5(mu / (sh * k)) },
    ],
    warnings: horizon === '1m' ? ['Earnings dates are not known, so the range may be too narrow.'] : [],
  };
}
const forecasts = (r: Row) => (r[4] === null ? null : HS.map(([a, b]) => forecast(r, a, b)));

function share(r: Row): ShareRow {
  const spark = history(r).slice(-30).map(x => x.close), fs = forecasts(r), cost = 0.004, wk = fs?.[1], stale = r[0] === 'DEMOG';
  const label = !wk || stale ? 'No view' : wk.S >= 0.5 ? (wk.alpha > cost ? 'Buy' : 'Lean buy') : wk.S <= -0.5 ? 'Lean sell' : 'No clear edge';
  return {
    spark, ticker: r[0], name: r[1], market: r[2], category: r[3], price: r[4], currency: 'USD', unit: r[5], change_pct: r[6],
    price_time: r[4] === null ? null : stale ? iso(24 * 5) : iso(0.3), delay_label: r[4] === null ? null : 'Live (IEX only)', stale, grade: r[4] === null ? 'D' : 'B',
    price_reason: r[4] === null ? 'The demo price source sent nothing.' : null, forecast_reason: r[4] === null ? 'No price to start from.' : null, source: r[4] === null ? null : 'a made-up source',
    forecasts: fs && Object.fromEntries(fs.map(f => [f.horizon, { p_up: f.p_up, range80: f.ranges['80'], mid: f.mid }])) as ShareRow['forecasts'],
    by_method: fs ? Object.fromEntries(METHODS.filter(m => m.key !== OWN).map(m => [m.key, Object.fromEntries(fs.flatMap(f => { const v = f.by_method![m.key]; return v ? [[f.horizon, { p_up: v.p_up, range80: v.ranges['80'], mid: v.mid }]] : []; }))])) : undefined,
    suggestion: { label, horizon: '1w', reason: { 'No view': 'The price is missing or too old.', 'Lean buy': 'The combined score is 0.5 or more, but the expected edge does not cover the cost of trading.', 'Lean sell': 'The combined score is -0.5 or less.', 'No clear edge': 'The combined score is between -0.5 and 0.5.', Buy: 'The combined score is 0.5 or more and the edge covers the cost.' }[label]! },
  };
}

function history(r: Row) {
  if (r[4] === null) return [];
  let seed = r[0].charCodeAt(4) * 7919;
  const rnd = () => ((seed = (seed * 48271) % 2147483647) / 2147483647), out: { date: string; close: number }[] = [];
  let p = r[4] / (1 + (r[6] ?? 0) / 100);
  for (let i = 1; out.length < 504; i++) {
    const t = now - i * 864e5, w = new Date(t).getUTCDay();
    if (w === 0 || w === 6) continue;
    out.unshift({ date: dayOf(t), close: p });
    p /= Math.exp((rnd() + rnd() + rnd() - 1.5) * 0.036 + 0.0004 + (out.length === 7 ? -0.062 : 0));
  }
  return out;
}

const GROUP = ['Acorn Pretend Chips', 'Bogus Silicon', 'Clockwork Circuits', 'Daydream Devices', 'Everso Electric', 'Fairground Phones'];
const ACCOUNTS: Accounts = {
  bank: false, z: 0.55, reason: null, fetched_at: iso(30), market_value: 111.1e9, market_value_currency: 'USD', from_filings: true,
  measures: [
    { key: 'profit', name: 'Profitability', title: 'Operating profit as a share of assets', value: 0.222, z: 0.67, rank: 5, of: 6, reason: null, higher_is_better: true },
    { key: 'debt', name: 'Debt', title: 'Debt left after cash, as a share of assets', value: -0.055, z: 1.38, rank: 6, of: 6, reason: null, higher_is_better: false },
    { key: 'price', name: 'Price', title: 'Operating profit as a share of the full price, debts included', value: 0.033, z: -0.4, rank: 2.5, of: 6, reason: null, higher_is_better: true }],
  figures: [{ key: 'revenue', value: 11.1e9, as_of: '2026-09-30', currency: 'USD', filing: { form: '10-Q', filed: '2026-10-28', how: 'Made up for the demo', url: 'https://example.com/demo/filing' } }, { key: 'operating_profit', value: 4.44e9, as_of: '2026-09-30', currency: 'USD', filing: { form: '10-Q', filed: '2026-10-28', how: 'Made up for the demo', url: 'https://example.com/demo/filing' } }, { key: 'total_assets', value: 20e9, as_of: '2026-09-30', currency: 'USD', filing: { form: '10-Q', filed: '2026-10-28', how: 'Made up for the demo', url: 'https://example.com/demo/filing' } }],
  peers: GROUP.map((name, i) => ({ ticker: `DEMO${'ABUVWX'[i]}`, name, values: { profit: [0.222, 0.111, 0.055, 0.166, 0.088, 0.333][i], debt: [-0.055, 0.111, 0.333, 0.222, 0.055, 0.166][i], price: [0.033, 0.033, 0.022, 0.044, 0.055, 0.066][i] } })),
};

function detail(ticker: string): ShareDetail | null {
  const r = ROWS.find(x => x[0] === ticker);
  if (!r) return null;
  const s = share(r), fs = forecasts(r), hist = history(r), mine = STORIES.filter(x => x.tickers.includes(ticker));
  const used = new Set(fs?.flatMap(f => f.factors.flatMap(x => x.story_ids)) ?? []);
  const mv = (back: number, len: number, stories: Story[]): Move => {
    const e = hist[hist.length - back], a = hist[hist.length - back - len + 1], b = hist[hist.length - back - len], ret = (e.close / b.close - 1) * 100;
    return { start: a.date, end: e.date, return_pct: ret, market_part_pct: ret * 0.2, own_part_pct: ret * 0.8, z: ret / 1.9, stories };
  };
  return {
    share: s, forecasts: fs, made_at: fs ? iso(0.25) : null, model_version: fs ? 'demo-1.0' : null,
    sentence: fs && { '1d': 'Close to an even chance of rising or falling over the next day.', '1w': fs[1].p_up >= 0.505 ? 'Slightly more likely to rise than fall over the next week.' : fs[1].p_up <= 0.495 ? 'Slightly more likely to fall than rise over the next week.' : 'About as likely to rise as fall over the next week.', '1m': 'Over the next month the range of outcomes is wide.' },
    cases: fs && Object.fromEntries(fs.map(f => [f.horizon, {
      bear: { price: f.ranges['80'][0], trigger: 'The pretend export review ends in new limits.' }, base: { price: f.mid, trigger: 'No large news in either direction.' }, bull: { price: f.ranges['80'][1], trigger: f.horizon === '1d' ? null : 'The invented orders are confirmed in the next pretend filing.' },
    }])) as ShareDetail['cases'],
    strongest_objection: fs ? 'Most of the push comes from one made-up story. If the price already reflects it, little of the expected edge is left.' : null,
    would_change: fs ? [{ text: 'The next pretend results', date: dayOf(now + 12 * 864e5) }, { text: 'The end of the demo regulator\'s review', date: null }] : null,
    changed_since: fs ? ['Company news now adds more, because of one new story.', 'The price range is slightly wider, because more stories than usual were published.'] : null,
    history: hist, accounts: ticker === 'DEMOA' ? ACCOUNTS : null, moves: hist.length ? { day: [mv(7, 1, mine.filter(x => x.id === 's7')), mv(40, 1, [])], week: [mv(6, 5, mine.filter(x => x.id === 's7'))], month: [] } : null,
    stories: STORIES.filter(x => x.tickers.includes(ticker) || used.has(x.id)), costs: { round_trip_pct: 0.4 },
    plan: fs && Object.fromEntries(fs.map(f => [f.horizon, {
      label: s.suggestion!.label, reason: s.suggestion!.reason!, grade: 'B', p_beat_cost: 0.45, confidence: { level: 'Low', why: 'The demo has no track record.' },
      buy: s.suggestion!.label.endsWith('uy') ? { limit: f.price * (1 + 0.25 * f.sigma_h), valid_until: dayOf(now + 864e5) } : null,
      sell: { lower: f.ranges['80'][0], upper: f.ranges['80'][1], by: dayOf(now + f.h * 1.4 * 864e5), signal: -0.5 },
    }])) as ShareDetail['plan'],
    trade: fs && { held: ticker === 'DEMOA' ? { ...PORTFOLIO.holdings[0], price: 100.11, filled_at: iso(50) } : null, waiting: null, room: ticker === 'DEMOA' ? {} : { '1d': { amount: 500, limit: '5% of the portfolio in one share' }, '1w': { amount: 444.44, limit: '1% of the portfolio lost at the lower 80% edge' }, '1m': null } },
  };
}

function log(ticker: string | null): LogData {
  const rows = [0, 1, 4, 5].flatMap((d, i) => ROWS.slice(0, 4).filter(r => !ticker || r[0] === ticker).flatMap((r, j) => forecasts(r)!.map((f, k) => ({
    id: 1000 - i * 100 - j * 10 - k, ticker: r[0], horizon: f.horizon, made_at: iso(d * 24 + 1), official: i > 0, base_price: f.price, p_up: f.p_up, range80: f.ranges['80'], target_date: dayOf(now + ([1, 7, 30][k] - d) * 864e5), model_version: 'demo-1.0', unit: r[5],
    result: d >= [1, 7, 30][k] ? { status: 'scored' as const, reason: null, price: f.price * 1.0111, ret: 0.0111, in80: 1 } : null,
  }))));
  return { rows, gaps: [2, 3].map(d => ({ date: dayOf(now - d * 864e5), reason: 'App closed' })) };
}

// Invented trades and scores, only to show the layout.
const PORTFOLIO: PortfolioData = {
  start: 10000, cash: 8888.88, equity: 10022.22, gain: 22.22, gain_pct: 0.2222, costs_paid: 11.11, auto_buy: true, costs: { UK: 0.006, US: 0.004 }, cost_defaults: { UK: 0.006, US: 0.004 },
  limits: { share: 0.05, category: 0.25, loss: 0.01 }, categories: { ai_chips: 0.0444, materials: 0.0666 },
  holdings: [
    { ticker: 'DEMOA', name: 'Acorn Pretend Chips', category: 'ai_chips', horizon: '1w', placed_by: 'you', shares: 5.5, unit: 'dollars', bought_at: 100.11, bought_on: iso(50), price: 111.11, price_time: iso(0.3), stale: false, value: 444.44, weight: 0.0444, gain: 33.33, lower: 99.99, upper: 122.22, exit_by: dayOf(now + 5 * 864e5), selling: false },
    { ticker: 'DEMOE', name: 'Example Mining', category: 'materials', horizon: '1m', placed_by: 'app', shares: 12, unit: 'dollars', bought_at: 5666.6, bought_on: iso(75), price: 5555.5, price_time: iso(0.3), stale: false, value: 666.66, weight: 0.0666, gain: -11.11, lower: 5111.1, upper: 6111.1, exit_by: dayOf(now + 25 * 864e5), selling: true }],
  orders: [{ id: 7, ticker: 'DEMOE', name: 'Example Mining', side: 'sell', horizon: '1m', placed_by: 'you', created_at: iso(0.2), amount: null, limit_price: null, valid_until: null, reason: 'Sold by you', unit: 'dollars' },
    { id: 8, ticker: 'DEMOC', name: 'Cardboard Pharma', side: 'buy', horizon: '1w', placed_by: 'you', created_at: iso(0.1), amount: 222.22, limit_price: 3366.6, valid_until: dayOf(now + 864e5), reason: 'No clear edge at 1 week', unit: 'dollars' }],
  closed: [{ ticker: 'DEMOD', name: 'Dummy Medicines', horizon: '1w', placed_by: 'you', unit: 'dollars', bought_at: 466.66, bought_on: iso(300), sold_at: 444.44, sold_on: iso(170), why_bought: 'No clear edge at 1 week', why_sold: 'The price reached the lower edge of the 80% range saved at entry', costs: 2.22, gain: -22.22, gain_pct: -5.55 }],
  cancelled: [{ id: 3, ticker: 'DEMOB', name: 'Bogus Silicon', side: 'buy', created_at: iso(400), note: 'Not filled: no price at or below the limit arrived before the order ran out' }],
  history: Array.from({ length: 30 }, (_, i) => ({ date: dayOf(now - (30 - i) * 864e5), portfolio: 10000 + 40 * Math.sin(i / 4) + i, tracker: 9966 + 50 * Math.sin(i / 6) + i * 2 })),
};
const none = { days: 0, needed: 1600, n: 0, n_effective: 0, progress: 0, ic: null, ic_se: null, ic_t: null, ic_days: 0, ic_used: 0.03, warning: false, level: 'Low', waiting: 44, no_price: 0 } satisfies RecordRow;
const RECORD: RecordData = { saved: 1111, first: iso(2000), prior: 0.03, horizons: {
  '1d': { ...none, n: 555, days: 55, n_effective: 222, progress: 222 / 1600, ic: 0.022, ic_se: 0.044, ic_t: 0.5, ic_days: 55, ic_used: 0.029, waiting: 11, no_price: 1, rose: 288, hits: 282, misses: 273, brier: 0.2505,
    coin: { brier: 0.25, gap: 0.0005, se: 0.001, t: 0.5, recent_gap: 0.0002, days: 55 }, own_rate: { brier: 0.2522, gap: -0.0017, se: 0.0005, t: -3.4, recent_gap: -0.001, days: 55 }, coverage: { 50: 0.48, 80: 0.79, 95: 0.94 },
    calibration: [{ from: 0, to: 0.48, n: 22, said: 0.466, rose: 0.44, likely: [0.26, 0.63] }, { from: 0.48, to: 0.5, n: 111, said: 0.492, rose: 0.51, likely: [0.42, 0.6] }, { from: 0.5, to: 0.52, n: 333, said: 0.51, rose: 0.52, likely: [0.47, 0.57] }, { from: 0.52, to: 0.54, n: 89, said: 0.528, rose: 0.55, likely: [0.45, 0.65] }, { from: 0.54, to: 1, n: 0, said: null, rose: null, likely: null }],
    strong: { n: 44, share_after_cost: -0.0033, index_after_cost: -0.0044 } }, '1w': none, '1m': { ...none, waiting: 222 } } };
const ALERTS: AlertsData = { unseen: 2, alerts: [
  { id: 4, created_at: iso(0.2), kind: 'news', ticker: 'DEMOA', text: 'Breaking: a made-up headline about a made-up company', seen: false },
  { id: 3, created_at: iso(1), kind: 'sell', ticker: 'DEMOE', text: 'Time to sell Example Mining: the 1 month timeframe has ended. The pretend sale happens at the next price, which may be better or worse.', seen: false },
  { id: 2, created_at: iso(26), kind: 'bought', ticker: 'DEMOA', text: 'Pretend purchase: £444.44 of Acorn Pretend Chips, to hold for 1 week.', seen: true }, { id: 1, created_at: iso(30), kind: 'scored', ticker: null, text: '11 saved forecasts have been checked against what happened.', seen: true }] };

const METHOD_TESTS: MethodsData = { default: OWN, methods: METHODS.map((m, i) => ({
  key: m.key, changes: m.kind === 'own' ? null : m.kind, study: m.key === 'drift' || m.untestable ? {} : Object.fromEntries(HS.map(([h]) => [h, m.kind === 'direction' ? { ic: 0.011 * (i - 8), t: 0.5, passes: false } : { in80: 0.777, in95: 0.944, gain: -0.11 * i, t: -1.1 }])),
  live: m.untestable ? {} : { '1d': { n: 111, days: 11, in80: 0.777, brier: 0.25, score: 0.044 } } })) };

const READS: ClaudeRead[] = STORIES.slice(0, 7).map((s, i) => {
  const [dir, size, reason] = ([[1, 'large', 'Doubled pretend orders lift sales'], [-1, 'large', 'The main pretend trial failed'], [0.5, 'small', 'Longer routes help pretend energy sellers'], [0, 'none', 'Nothing changed'],
    [0, 'none', 'A routine pretend appointment'], [0, 'none', 'Demand is only talked about'], null] as ([number, 'none' | 'small' | 'large', string] | null)[])[i] ?? [];
  const rules = isNum(s.direction) ? { direction: s.direction, reason: ['Orders up', 'Trial halted', 'Supply route closed', 'Dividend unchanged', '', 'Demand up', 'Launch delayed'][i] } : null;
  return { id: s.id, title: s.title, url: s.url, source: s.source, tickers: s.tickers, at: s.published_at, claude: size ? { direction: dir!, size, reason: reason! } : null, reject_reason: size ? null : 'It gave a figure that was not in the headline.',
    rules, same: size && rules ? Math.sign(dir!) === Math.sign(rules.direction) : null };
});
const opinion = (ticker: string): ClaudeOpinion | null => {
  const r = ROWS.find(x => x[0] === ticker), v = VIEWS[ticker];
  return r && v ? { ticker, name: r[1], made_at: iso(v[0]), model: 'claude-haiku-5-5', why: v[4], against: v[5],
    views: Object.fromEntries(HS.map(([h], i) => { const word = v[i + 1] as ViewWord; return [h, { word, words: VIEW_TEXT[word], p_up: forecasts(r)?.[i].by_method?.claude?.p_up ?? null }]; })) } : null;
};
const claudeData = (): ClaudeData => ({
  status: { state: 'ready', words: 'Ready', plan: 'Pretend plan', version: '1.1.1', resets_at: null, busy: null }, settings: { on: true, auto: true, model: 'fast', per_5h: 40 },
  models: [{ key: 'fast', name: 'Claude Haiku 5.5', id: 'claude-haiku-5-5', line: 'Quick, and uses little of your plan.' }, { key: 'strong', name: 'Claude Sonnet 5.6', id: 'claude-sonnet-5-6', line: 'More careful, slower, and uses more of your plan.' }],
  use: { calls: 11, cap: 40, frees_at: iso(-2), plan_used: 0.22, plan_kind: 'five_hour', saving: false, today: { calls: 22, stories: 111, shares: 44, input_tokens: 55555, output_tokens: 11111 }, seconds: { read: 3.3, view: 5.5 } },
  queue: { stories: 2, shares: 1 }, reads: READS, agreement: { both: READS.filter(x => x.same !== null).length, same: READS.filter(x => x.same).length },
  views: Object.keys(VIEWS).map(t => opinion(t)!),
  record: { claude: { '1d': { n: 666, days: 66, needed: 60, verdict: 'better', brier: 0.2477, app_brier: 0.2499, gap: -0.0022, t: -3.3 }, '1w': { n: 111, days: 11, needed: 60, verdict: 'early', brier: 0.2511, app_brier: 0.25, gap: 0.0011, t: 2.5 } },
    claude_news: { '1d': { n: 666, days: 66, needed: 60, verdict: 'no_difference', brier: 0.25, app_brier: 0.2499, gap: 0.0001, t: 0.3 } } },
});
function claudeShare(ticker: string): ClaudeShare {
  const view = opinion(ticker), stories = READS.filter(x => x.tickers.includes(ticker));
  return { state: 'ready', words: 'Ready', view, why_none: view ? null : stories.length ? 'Claude has not been asked about this share yet.' : 'There is no recent news about this share, so Claude has not been asked.', stories, can_ask: true };
}

function past(r: Row): PastData {
  const hist = history(r), fs = forecasts(r) ?? [], replay = (len: number) => Object.fromEntries(METHODS.filter(m => m.kind !== 'direction').map((m, j) => [m.key,
    Array.from({ length: Math.floor((252 - len) / 5) }, (_, i) => hist.length - 252 + i * 5).map(i => { const p = hist[i].close, w = 0.0125 * Math.sqrt(len) * T['80'] * (1 + j / 40); return [hist[i].date, hist[i + len].date, p, p * Math.exp(-w), p * Math.exp(w), hist[i + len].close]; })]));
  return { unit: r[5], replay: hist.length ? { '1w': replay(5), '1m': replay(21) } as PastData['replay'] : null, replay_why: 'The demo has no prices for this share.',
    saved: fs.flatMap(f => [3, 9, 16, 40].map(d => { const over = d > [1, 7, 30][HS.findIndex(x => x[0] === f.horizon)]; return {
      horizon: f.horizon, made_at: iso(d * 24 + 1), base_price: f.price, target_date: dayOf(now + ([1, 7, 30][HS.findIndex(x => x[0] === f.horizon)] - d) * 864e5), status: over ? 'scored' as const : null, final_price: over ? f.price * (d === 9 ? 1.2222 : 1.0111) : null, reason: null,
      by: Object.fromEntries(METHODS.flatMap(m => { const v = m.key === OWN ? f : f.by_method![m.key]; return v && (d < 30 || m.key === OWN) ? [[m.key, [v.p_up, ...v.ranges['80']]]] : []; })) as PastData['saved'][number]['by'] }; })) };
}

const SOURCES: SourcesData = {
  sources: [
    { key: 'demo_prices', name: 'Demo price feed', enabled: true, ok: true, last_ok_at: iso(0.3), last_error: null, permissions: { store: true, display: true, send_to_ai: false, redistribute: false }, terms_url: 'https://example.com/terms', date_checked: dayOf(now), note: 'Invented prices.' },
    { key: 'demo_news', name: 'Demo Newswire', enabled: true, ok: false, last_ok_at: iso(7), last_error: 'Too many requests (429). Trying again later.', permissions: { store: true, display: true, send_to_ai: true, redistribute: null }, terms_url: 'https://example.com/terms', date_checked: dayOf(now), note: null },
    { key: 'demo_off', name: 'Demo filings', enabled: false, ok: null, last_ok_at: null, last_error: null, permissions: null, terms_url: null, date_checked: null, note: 'Needs a key.' },
  ],
  labeller: { ok: true, model: 'demo-model', note: 'Pretend reader for the demo.', reader: 'ai' },
};

export function respond(path: string, method = 'GET'): unknown {
  const u = new URL(path, 'http://demo.invalid'), q = u.searchParams;
  if (method === 'POST') return { ok: true, asked: 0 };
  if (u.pathname === '/api/overview') return {
    app_name: 'The Stocker Ledger', now: iso(0), categories: CATS.map(([key, label]) => ({ key, label })), lead_ticker: 'DEMOA', offline_gap: { hours: 14 }, unseen_alerts: 2, record_warnings: [], shares: ROWS.map(share),
    live: { prices_at: iso(0.3), news_at: iso(0.1), unread: 4, models: true, models_why: null, reader: 'rules', price_key: true },
    since: { at: iso(14), stories: 111, scored: 11, inside: 9, shares: ROWS.map(share).filter(s => s.forecasts).map(s => ({ ticker: s.ticker, name: s.name, unit: s.unit, price_then: s.price! / (1 + s.change_pct! / 100), price_now: s.price!, change_pct: s.change_pct!, p_then: 0.511, p_now: s.forecasts!['1m']!.p_up!, label_then: 'No clear edge', label_now: s.suggestion!.label })).sort((a, b) => Math.abs(b.change_pct) - Math.abs(a.change_pct)) },
    indices: [{ id: 'X1', name: 'Pretend 500 tracker', price: 555.55, change_pct: 0.44, price_time: iso(0.3), delay_label: 'Delayed', stale: false }, { id: 'X2', name: 'Pretend 100 tracker', price: 11.11, change_pct: -0.22, price_time: iso(0.3), delay_label: 'Delayed', stale: false }],
  } satisfies Overview;
  if (u.pathname === '/api/news') return { stories: STORIES.filter(s => (!q.get('category') || s.categories.includes(q.get('category')!)) && (!q.get('ticker') || s.tickers.includes(q.get('ticker')!))) };
  if (u.pathname.startsWith('/api/share/')) { const d = detail(decodeURIComponent(u.pathname.slice(11))); if (d) return d; throw new Error('The demo has no share with that name.'); }
  if (u.pathname === '/api/claude') return claudeData();
  if (u.pathname.startsWith('/api/claude/share/')) return claudeShare(decodeURIComponent(u.pathname.slice(18)));
  if (u.pathname === '/api/methods') return METHOD_TESTS;
  if (u.pathname.startsWith('/api/past/')) return past(ROWS.find(x => x[0] === decodeURIComponent(u.pathname.slice(10)))!);
  if (u.pathname === '/api/log') return log(q.get('ticker'));
  if (u.pathname === '/api/sources') return SOURCES;
  if (u.pathname === '/api/portfolio') return PORTFOLIO;
  if (u.pathname === '/api/record') return RECORD;
  if (u.pathname === '/api/alerts') return ALERTS;
  if (u.pathname === '/api/lab') return LAB;
  if (u.pathname === '/api/lab/job') return { job: LAB.job };
  if (u.pathname === '/api/lab/brief') return { text: 'DEMO BRIEF\n\nThe real app puts the full brief for Claude here.' };
  if (u.pathname === '/api/lab/algorithm') { const x = labDetail(q.get('name'), q.get('version')); if (x) return x; throw new Error('The demo has no algorithm with that name.'); }
  throw new Error('The demo has no data for this page.');
}

// ---------- the Algorithm Lab ----------
const labRow = (name: string, version: string, title: string, point: LabRow['point'], point_label: string, status: LabRow['status'], more: Partial<LabRow> = {}): LabRow => ({
  name, version, title, author: 'Demo author', idea: `A made-up idea, shown so that you can see how the page works. ${title} is not a real algorithm.`, point, point_label, timeframes: ['1w', '1m'],
  weight: point === 'factor' ? 0.2 : null, status, note: null, days: 0, met: 0, conditions: 0, changed: false, ...more });
const LAB: LabData = {
  algorithms: [
    labRow('pretend-switch', '2.0.0', 'Pretend range in use', 'volatility', 'How big the moves will be', 'active', { days: 74, met: 6, conditions: 6 }),
    labRow('pretend-trial', '1.1.0', 'Pretend signal on trial', 'factor', 'A new factor', 'shadow', { days: 60, met: 8, conditions: 8 }),
    labRow('pretend-trial', '1.0.0', 'Pretend signal, first try', 'factor', 'A new factor', 'retired', { days: 12, met: 1, conditions: 8, note: 'You retired it' }),
    labRow('pretend-tested', '1.0.0', 'Pretend signal being tested', 'factor', 'A new factor', 'backtest', { met: 3, conditions: 8 }),
    labRow('pretend-draft', '0.1.0', 'Pretend draft', 'exit_rule', 'When to sell', 'draft', { timeframes: ['1m'] }),
  ],
  bad: [{ folder: 'pretend-broken', why: 'manifest.json is missing' }], folder: 'C:\\demo\\algorithms', needed_days: 60,
  job: { name: 'pretend-tested', version: '1.0.0', period: 'final', running: true, done: 333, total: 1000, words: 'Running it on past days', error: null },
  points: [['news_scorer', 'How each story is scored'], ['factor', 'A new factor'], ['volatility', 'How big the moves will be'], ['combiner', 'How the factors are combined'], ['probability', 'How the signal becomes a chance'], ['exit_rule', 'When to sell']]
    .map(([key, label]) => ({ key: key as LabRow['point'], label, returns: 'A made-up description of the answer.', in_use: key === 'volatility' ? 'Pretend range in use' : "The app's own" })),
  events: [{ at: iso(3), name: 'pretend-trial', version: '1.1.0', what: 'Live trial started. It does not affect suggestions' }, { at: iso(200), name: 'pretend-switch', version: '2.0.0', what: 'You switched it on' }],
};
const labScore = (d: number, k: number): LabScore => ({ days: d, n: d * 9, answered: 1, ic_new: 0.0222 * k, ic_old: 0.0111, ic_gap: 0.0222 * k - 0.0111, ic_gap_t: 3.3 * k, brier_new: 0.2489, brier_old: 0.2499, brier_gap: -0.001, brier_t: -2.2 * k, cal_new: 0.0111, cal_old: 0.0122,
  raw_ic: 0.0333 * k, raw_t: 3.4 * k, top_pct: 0.44 * k, deflated: { sharpe: 0.2, bar: 0.05, dsr: k > 0.9 ? 0.966 : 0.333, periods: 72, trials: 3 }, years: [[2022, 0.0222 * k, 0.0111], [2023, -0.0111, 0.0111]] });
const labRange = (d: number): LabScore => ({ days: d, n: d * 9, answered: 1, in80_new: 0.801, in80_old: 0.777, range_gap_pct: -1.11, range_t: -3.3 });
function labDetail(name: string | null, version: string | null): LabDetail | null {
  const r = LAB.algorithms.find(x => x.name === name && x.version === version);
  if (!r) return null;
  const range = r.point === 'volatility', draft = r.status === 'draft', live = r.status === 'shadow' || r.status === 'active', k = live ? 1 : 0.4;
  const set = (d: number) => Object.fromEntries(r.timeframes.map(h => [h, range ? labRange(d) : labScore(d, k)]));
  const about = (from: string, to: string) => ({ from, to, every: 5, shares: 9, runs: 1111 });
  const labels = ['Its own score predicts returns, strength 3 or more', 'Beats the version in use, 2018 to 2023', 'Still pays after costs and luck', 'Beats it again from 2024 on, strength 2 or more', 'Calibration no worse from 2024 on', '60 trading days of live results', 'Beats the version in use live, strength 2 or more', 'Live calibration no worse'];
  return {
    ...r, sha: 'demo', inputs: ['close'], settings: { days: 11 }, history_days: 252, returns: 'A made-up answer.', approved_at: draft ? null : iso(2000), shadow_from: live || r.days ? iso(2100) : null, tried: draft ? 0 : 3,
    files: { 'algorithm.py': '# DEMO: this code is never run.\ndef run(snapshot, settings):\n    return {ticker: {"1m": 0.0} for ticker in snapshot["shares"]}\n', 'CARD.md': '# Demo card\n\nFormula, evidence and weaknesses go here.\n', 'manifest.json': '{\n "name": "demo"\n}\n', 'test_algorithm.py': 'def test_demo():\n    assert True\n' },
    own_tests: draft ? [] : [{ name: 'test_demo', ok: true, why: null }, { name: 'test_demo_two', ok: true, why: null }, { name: 'test_demo_three', ok: true, why: null }],
    tests: draft ? {} : { choosing: { ...set(1444), about: about('2018-01-02', '2023-12-29'), made_at: iso(1900) }, ...(live ? { final: { ...set(555), about: about('2024-01-02', '2026-11-20'), made_at: iso(1800) } } : {}) },
    live: live || r.days ? set(r.days) : {},
    gates: draft ? [] : (range ? labels.slice(1).filter((_, i) => i !== 1) : labels).map((label, i) => ({ label, ok: live ? true : i < r.met ? true : i === r.met ? false : null, detail: live || i < r.met ? '1w: a made-up result; 1m: a made-up result' : i === r.met ? '1w: a made-up result that fell short' : 'Waiting for more results' })),
  };
}
