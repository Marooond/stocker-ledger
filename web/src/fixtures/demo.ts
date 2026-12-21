/**
 * DEMO data. Loaded only when the address has ?demo=1. Every company, price and story is invented,
 * and prices use repeated digits so they cannot be mistaken for real ones.
 */
import type { Forecast, Horizon, LogData, Move, Overview, ShareDetail, ShareRow, SourcesData, Story } from '../types';

const now = Date.now(), iso = (hoursAgo: number) => new Date(now - hoursAgo * 3600e3).toISOString();
const dayOf = (ms: number) => new Date(ms).toISOString().slice(0, 10);

const CATS = [['ai_chips', 'AI and chips'], ['pharma', 'Pharma'], ['materials', 'Materials'], ['energy', 'Energy'], ['defence', 'Defence'], ['banks', 'Banks'], ['consumer', 'Consumer']];

// ticker, name, market, category, price, unit, today %, signals z[7] (null = missing)
type Row = [string, string, 'UK' | 'US', string, number | null, 'pence' | 'dollars', number | null, (number | null)[]];
const ROWS: Row[] = [
  ['DEMOA', 'Acorn Pretend Chips', 'US', 'ai_chips', 111.11, 'dollars', 2.22, [1.9, 0.8, -0.6, 0.3, -0.9, 1.4, null]],
  ['DEMOB', 'Bogus Silicon', 'US', 'ai_chips', 222.22, 'dollars', -1.11, [-1.2, 0.8, -0.6, 0.2, 0.5, 0.4, null]],
  ['DEMOC', 'Cardboard Pharma', 'UK', 'pharma', 3333.3, 'pence', 0.33, [0.4, 0.2, 0, -0.1, 0.1, -0.3, null]],
  ['DEMOD', 'Dummy Medicines', 'UK', 'pharma', 444.44, 'pence', -4.44, [-2.6, -0.4, 0, -0.1, 1.3, -0.8, null]],
  ['DEMOE', 'Example Mining', 'UK', 'materials', 5555.5, 'pence', 1.55, [0.9, 1.1, 0.7, 1.3, -0.4, 0.9, null]],
  ['DEMOF', 'Fictional Copper', 'US', 'materials', 66.66, 'dollars', 0, [0, 1.1, 0.7, 1.2, 0, 0.2, null]],
  ['DEMOG', 'Glasshouse Energy', 'UK', 'energy', 777.77, 'pence', 0.77, [null, 0.6, 1.5, 0.9, -0.2, 0.5, null]],
  ['DEMOH', 'Hollow Shields', 'UK', 'defence', 888.88, 'pence', 1.88, [0.7, 0.5, 2.1, 0, -0.5, 1.1, null]],
  ['DEMOI', 'Imaginary Bank', 'UK', 'banks', null, 'pence', null, []],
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
  return {
    horizon, h, p_up: cdf5(mu / (sh * k)), mid: P * Math.exp(mu), ranges: { '50': q(T['50']), '80': q(T['80']), '95': q(T['95']) },
    mu, alpha, S, sigma_d: sd, sigma_h: sh, attention: att, ic, price: P, drift,
    factors: F.map(([key, label], i) => ({
      key, label, weight: w[i], z: z[i] ?? null, contribution: ic * sh * w[i] * (z[i] ?? 0), available: z[i] !== null, reason: z[i] !== null ? null : i === 6 ? 'Needs at least five sector peers; planned for Stage 3.' : 'The labeller has not finished reading this company\'s stories.',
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
  const fs = forecasts(r), cost = r[2] === 'UK' ? 0.006 : 0.004, wk = fs?.[1], stale = r[0] === 'DEMOG';
  const label = !wk || stale ? 'No view' : wk.S >= 0.5 ? (wk.alpha > cost ? 'Buy' : 'Lean buy') : wk.S <= -0.5 ? 'Lean sell' : 'No clear edge';
  return {
    ticker: r[0], name: r[1], market: r[2], category: r[3], price: r[4], currency: r[2] === 'UK' ? 'GBP' : 'USD', unit: r[5], change_pct: r[6],
    price_time: r[4] === null ? null : stale ? iso(24 * 5) : iso(0.3), delay_label: r[4] === null ? null : r[2] === 'US' ? 'Live (IEX only)' : 'Delayed', stale, grade: r[4] === null ? 'D' : 'B',
    price_reason: r[4] === null ? 'The demo price source sent nothing.' : null, forecast_reason: r[4] === null ? 'No price to start from.' : null, source: r[4] === null ? null : 'a made-up source',
    forecasts: fs && Object.fromEntries(fs.map(f => [f.horizon, { p_up: f.p_up, range80: f.ranges['80'], mid: f.mid }])) as ShareRow['forecasts'],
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
    history: hist, moves: hist.length ? { day: [mv(7, 1, mine.filter(x => x.id === 's7')), mv(40, 1, [])], week: [mv(6, 5, mine.filter(x => x.id === 's7'))], month: [] } : null,
    stories: STORIES.filter(x => x.tickers.includes(ticker) || used.has(x.id)), costs: { round_trip_pct: r[2] === 'UK' ? 0.6 : 0.4 },
    plan: fs && Object.fromEntries(fs.map(f => [f.horizon, {
      label: s.suggestion!.label, reason: s.suggestion!.reason!, grade: 'B', p_beat_cost: 0.45, confidence: { level: 'Low', why: 'The demo has no track record.' },
      buy: s.suggestion!.label.endsWith('uy') ? { limit: f.price * (1 + 0.25 * f.sigma_h), valid_until: dayOf(now + 864e5) } : null,
      sell: { lower: f.ranges['80'][0], upper: f.ranges['80'][1], by: dayOf(now + f.h * 1.4 * 864e5), signal: -0.5 },
    }])) as ShareDetail['plan'],
  };
}

function log(ticker: string | null): LogData {
  const rows = [0, 1, 4, 5].flatMap((d, i) => ROWS.slice(0, 4).filter(r => !ticker || r[0] === ticker).flatMap((r, j) => forecasts(r)!.map((f, k) => ({
    id: 1000 - i * 100 - j * 10 - k, ticker: r[0], horizon: f.horizon, made_at: iso(d * 24 + 1), official: i > 0, base_price: f.price, p_up: f.p_up, range80: f.ranges['80'], target_date: dayOf(now + ([1, 7, 30][k] - d) * 864e5), model_version: 'demo-1.0', unit: r[5],
  }))));
  return { rows, gaps: [2, 3].map(d => ({ date: dayOf(now - d * 864e5), reason: 'App closed' })) };
}

const SOURCES: SourcesData = {
  sources: [
    { key: 'demo_prices', name: 'Demo price feed', enabled: true, ok: true, last_ok_at: iso(0.3), last_error: null, permissions: { store: true, display: true, send_to_ai: false, redistribute: false }, terms_url: 'https://example.com/terms', date_checked: dayOf(now), note: 'Invented prices.' },
    { key: 'demo_news', name: 'Demo Newswire', enabled: true, ok: false, last_ok_at: iso(7), last_error: 'Too many requests (429). Trying again later.', permissions: { store: true, display: true, send_to_ai: true, redistribute: null }, terms_url: 'https://example.com/terms', date_checked: dayOf(now), note: null },
    { key: 'demo_off', name: 'Demo filings', enabled: false, ok: null, last_ok_at: null, last_error: null, permissions: null, terms_url: null, date_checked: null, note: 'Needs a key.' },
  ],
  labeller: { ok: true, model: 'demo-model', note: 'Pretend labeller for the demo.' },
};

export function respond(path: string, method = 'GET'): unknown {
  const u = new URL(path, 'http://demo.invalid'), q = u.searchParams;
  if (method === 'POST') return { ok: true };
  if (u.pathname === '/api/overview') return {
    app_name: 'The Stocker Ledger', now: iso(0), categories: CATS.map(([key, label]) => ({ key, label })), lead_ticker: 'DEMOA', offline_gap: { hours: 14 }, shares: ROWS.map(share),
    indices: [{ id: 'X1', name: 'Pretend 500 tracker', price: 555.55, change_pct: 0.44, price_time: iso(0.3), delay_label: 'Delayed', stale: false }, { id: 'X2', name: 'Pretend 100 tracker', price: 11.11, change_pct: -0.22, price_time: iso(0.3), delay_label: 'Delayed', stale: false }],
  } satisfies Overview;
  if (u.pathname === '/api/news') return { stories: STORIES.filter(s => (!q.get('category') || s.categories.includes(q.get('category')!)) && (!q.get('ticker') || s.tickers.includes(q.get('ticker')!))) };
  if (u.pathname.startsWith('/api/share/')) { const d = detail(decodeURIComponent(u.pathname.slice(11))); if (d) return d; throw new Error('The demo has no share with that name.'); }
  if (u.pathname === '/api/log') return log(q.get('ticker'));
  if (u.pathname === '/api/sources') return SOURCES;
  throw new Error('The demo has no data for this page.');
}
