// Drives the built site in Chrome. Usage: npm run build && npm run test:screens [output folder]
import { createServer } from 'node:http';
import { readFile, mkdir } from 'node:fs/promises';
import { extname, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const dist = resolve(fileURLToPath(import.meta.url), '../../dist');
const out = process.argv[2] ?? join(process.env.TEMP ?? '/tmp', 'stocker-shots');
await mkdir(out, { recursive: true });
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.woff2': 'font/woff2' };
const server = createServer(async (q, r) => {
  const p = decodeURIComponent(new URL(q.url, 'http://x').pathname), f = resolve(dist, '.' + (p === '/' ? '/index.html' : p));
  try { if (!f.startsWith(dist + sep)) throw 0; const b = await readFile(f); r.writeHead(200, { 'content-type': MIME[extname(f)] ?? 'application/octet-stream' }); r.end(b); }
  catch { r.writeHead(404); r.end(); }
}).listen(0, '127.0.0.1');
await new Promise(r => server.once('listening', r));
const base = `http://127.0.0.1:${server.address().port}/`;
const browser = await chromium.launch({ executablePath: process.env.CHROME ?? '/usr/bin/google-chrome', args: ['--no-sandbox'] });
let bad = 0;
const check = (ok, what) => { if (!ok) bad++; console.log(ok ? 'ok  ' : 'FAIL', what); };

async function page(width, mocks) {
  const ctx = await browser.newContext({ viewport: { width, height: 900 }, timezoneId: 'America/New_York', hasTouch: width < 500 });
  const p = await ctx.newPage(); p.errs = []; p.ext = [];
  p.on('console', m => m.type() === 'error' && p.errs.push(m.text())); p.on('pageerror', e => p.errs.push(String(e)));
  p.on('request', r => !r.url().startsWith(base) && !r.url().startsWith('data:') && !r.url().startsWith('blob:') && p.ext.push(r.url()));
  if (mocks) {
    await p.route('**/api/**', r => { const u = new URL(r.request().url()); const v = mocks(u.pathname, u); return v === undefined ? r.fulfill({ status: 503, body: 'down' }) : r.fulfill({ json: v }); });
    await p.routeWebSocket('**/ws', ws => { p.ws = ws; });
  }
  return p;
}
async function shot(p, name, url, act) {
  await p.goto('about:blank'); await p.goto(base + url); await p.waitForTimeout(900);
  if (act) { await act(p); await p.waitForTimeout(400); }
  const o = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  check(o <= 0, `${name}: no horizontal overflow (${o})`);
  await p.screenshot({ path: join(out, `${name}.png`), fullPage: true });
}
const text = p => p.locator('body').innerText();

for (const w of [1440, 820, 390]) {
  const p = await page(w), D = '?demo=1#/';
  await shot(p, `front-${w}`, D);
  check((await text(p)).includes('DEMO'), `${w}: demo banner`);
  if (w === 390) await shot(p, `front-forecasts-${w}`, D, p => p.getByRole('tab', { name: 'Forecasts' }).click());
  await shot(p, `share-${w}`, D + 'share/DEMOA', async p => { await p.getByRole('button', { name: /Company news/ }).click(); await p.getByText('Open the formulas').click(); });
  for (const n of ['log', 'sources', 'about', 'portfolio', 'record', 'lab', 'algorithms', 'alerts']) if (w !== 820) await shot(p, `${n}-${w}`, D + n);
  await shot(p, `missing-price-${w}`, D + 'share/DEMOI');
  check(!p.errs.length, `${w}: no console errors ${p.errs}`); check(!p.ext.length, `${w}: no external requests ${p.ext}`);
}
{ // interactions
  const p = await page(1440);
  await shot(p, 'story-selected-1440', '?demo=1#/', p => p.getByRole('button', { name: /Dummy Medicines halts/ }).click());
  check(await p.locator('tr.hit').count() === 1, 'story highlights its share');
  await shot(p, 'share-selected-1440', '?demo=1#/', p => p.getByRole('button', { name: 'Example Mining', exact: true }).click());
  check(await p.locator('.story').count() === 2, 'share filters news');
  await p.getByRole('link', { name: 'Pharma', exact: true }).click(); await p.waitForTimeout(300);
  check(await p.locator('.shares tbody tr').count() === 2 && await p.locator('.story').count() === 1, 'category filters shares and news');
  await p.goto('about:blank'); await p.goto(base + '?demo=1#/share/DEMOC'); await p.waitForTimeout(900);
  await p.locator('section:has(#cost-h) .fields input').nth(0).fill('2000'); await p.locator('section:has(#cost-h) .fields input').nth(2).fill('5');
  check((await p.locator('.sums').innerText()).includes('£22.00'), 'cost sum: 0.6% of 2000 + 2 x 5 = 22');
  await p.locator('section:has(#cost-h) .fields input').nth(0).fill('abc'); check(await p.getByText('Enter an amount above 0').isVisible(), 'bad amount explained');
  await p.locator('.chart-box').focus(); await p.keyboard.press('ArrowLeft'); check(/20\d\d/.test(await p.locator('.chart .readout').innerText()), 'chart reads by keyboard');
  await p.locator('.plabel button').first().focus(); check(await p.locator('.tip.open').isVisible(), 'tooltip opens on focus'); await p.keyboard.press('Escape'); check(await p.locator('.tip.open').count() === 0, 'Escape closes tooltip');
  await p.getByRole('tab', { name: 'Day' }).focus(); await p.keyboard.press('ArrowRight'); check(await p.getByRole('tab', { name: 'Week' }).getAttribute('aria-selected') === 'true', 'tabs work by arrow keys');
  await p.goto('about:blank'); await p.goto(base + '?demo=1#/share/DEMOA'); await p.waitForTimeout(900);
  const t = await text(p); check(t.includes('at the same time as') && !/caused by/i.test(t), 'no causal wording'); check(!t.includes('\u2014'), 'no em dashes');
  check(t.includes('stronger than most of') && t.includes('1st of 6') && t.includes('22.2%'), 'quality block ranks the company'); await p.getByText('See the figures, every company').click(); check((await text(p)).includes('Matches. Total assets') && (await text(p)).includes('$20.0 billion'), 'official check is shown');
  await p.goto('about:blank'); await p.goto(base + '?demo=1#/'); await p.waitForTimeout(700); const heads = await p.locator('.shares .group').count(); await p.getByLabel('Show first').selectOption('move');
  check(heads === 7 && await p.locator('.shares .group').count() === 0 && (await p.locator('.shares .pick').first().innerText()) === 'Dummy Medicines', 'shares can be sorted by today\'s move');
  check(t.includes('Practice tool. Forecasts are often wrong. Not financial advice.'), 'footer');
}
{ // forecasting methods, past forecasts and the last visit
  const p = await page(1440), D = '?demo=1#/';
  const open = async u => { await p.goto('about:blank'); await p.goto(base + D + u); await p.waitForTimeout(800); };
  await open(''); let t = await text(p);
  check(t.includes('111 news events have arrived') && t.includes('inside the 80% range for 9 of them') && t.includes('4 stories are waiting'), 'front page says what changed and whether it is up to date');
  const cell = () => p.locator('.shares tbody tr:not(.group)').first().locator('td').nth(3).innerText(), sug = () => p.locator('.shares .sug').first().innerText();
  const a = await cell(), s = await sug(); await p.getByLabel('Forecasting method').selectOption('riskmetrics'); await p.waitForTimeout(300);
  check(await cell() !== a && await sug() === s && (await text(p)).includes('still use the app'), 'another method changes the forecasts, never the suggestion');
  await shot(p, 'front-method-1440', D); check(await p.getByLabel('Forecasting method').inputValue() === 'riskmetrics', 'the chosen method is remembered');
  await open('share/DEMOA'); t = await text(p);
  check(t.includes('Three forecasts, using RiskMetrics') && await p.locator('.compare tbody tr').count() === 12, 'share page follows the method and lists all twelve');
  const before = await p.locator('.pbig').nth(1).innerText(); await p.locator('.compare').getByRole('button', { name: 'Snap-back' }).click(); await p.waitForTimeout(300);
  check(await p.locator('.pbig').nth(1).innerText() !== before, 'a method can be picked from the list');
  check(t.includes('These were not saved at the time') && /inside the 80% range \d+ times out of 49/.test(t) && await p.locator('.past tbody tr').count() === 5, 'saved forecasts and the practice run are kept apart');
  await p.locator('.replay .scroll-x').focus(); const r0 = await p.locator('.replay .readout').innerText(); await p.keyboard.press('ArrowLeft'); check(await p.locator('.replay .readout').innerText() !== r0, 'the practice run reads by keyboard');
  await open('share/DEMOB'); check((await text(p)).includes('does not have enough price history'), 'a method with no answer says so');
  await p.locator('.compare').getByRole('button', { name: "Claude's view" }).click(); await p.waitForTimeout(300); t = await text(p);
  check(t.includes('Claude has no current view on this share') && !t.includes('does not have enough price history'), 'a share Claude has no view on gives its own reason');
  const rows = p.locator('.compare tbody tr', { hasText: 'Claude' }); check(await rows.count() === 2 && (await rows.allInnerTexts()).every(x => x.includes('No past test') && !x.includes('Did not pass')), 'the Claude methods never claim a past test');
  await open('lab'); t = await text(p); check(t.includes('not the private models of any bank') && t.includes('J.P. Morgan gave the method away') && await p.locator('.method').count() === 12, 'methods page explains all twelve');
  check(await p.getByRole('region', { name: 'Direction methods test' }).locator('td', { hasText: 'No past test' }).count() === 6 && t.includes('Claude may remember what prices did') && !t.includes('Neither passed'), 'methods page says the Claude methods have no past test');
  check(!/NaN|undefined|Infinity/.test(t) && !t.includes('\u2014') && !p.errs.length, `methods page is clean ${p.errs}`);
}
{ // the Algorithm Lab, in the demo
  const p = await page(1440), at = (n, v) => `?demo=1#/algorithms?name=${n}&version=${v}`, btn = n => p.getByRole('button', { name: n, exact: true });
  for (const w of [1440, 390]) { const m = w === 1440 ? p : await page(w); await shot(m, `algorithm-trial-${w}`, at('pretend-trial', '1.1.0')); await shot(m, `algorithm-draft-${w}`, at('pretend-draft', '0.1.0')); await shot(m, `algorithm-tested-${w}`, at('pretend-tested', '1.0.0')); check(!m.errs.length, `${w}: algorithm pages have no console errors ${m.errs}`); }
  await shot(p, 'algorithms-brief-1440', '?demo=1#/algorithms', p => btn('Make the brief').click()); let t = await text(p);
  check(await p.locator('.log tbody tr').count() === 5 && t.includes('pretend-broken') && t.includes('Pretend range in use') && t.includes('33.3% done'), 'the Lab lists algorithms, a broken folder and a running test');
  check(t.includes('no longer') === false && t.includes('those that failed or were taken over are missing') && t.includes('60 trading days of live results are the fair test'), 'the Lab says what tests cannot show');
  check(await btn('Add it as a draft').isDisabled(), 'nothing to add until something is pasted'); await p.getByLabel('The reply from Claude').fill('x'); await btn('Add it as a draft').click(); await p.waitForTimeout(200); check((await text(p)).includes('nothing was changed'), 'the demo changes nothing');
  await p.getByRole('link', { name: 'Pretend draft' }).click(); await p.waitForTimeout(400); check((await text(p)).includes('Nothing has run yet') && await btn('Approve it and run its own tests').isDisabled(), 'a draft cannot run until it is read and approved');
  await p.getByLabel('I have read the code').check(); check(await btn('Approve it and run its own tests').isEnabled(), 'then it can be approved');
  await p.goto('about:blank'); await p.goto(base + at('pretend-trial', '1.1.0')); await p.waitForTimeout(700); check(await btn('Switch it on').isEnabled(), 'the switch opens when every condition is met');
  await p.getByLabel('Compare with').selectOption({ index: 1 }); await p.waitForTimeout(300); check((await text(p)).includes('Pretend signal, first try 1.0.0') && await p.locator('table.data').last().locator('tbody tr').count() > 6, 'two versions can be compared');
  await p.getByRole('tab', { name: 'Live' }).focus(); await p.keyboard.press('ArrowLeft'); check((await p.locator('#lab-results').innerText()).includes('9 shares, 1,111 runs'), 'results tabs work by arrow keys');
  t = await text(p); check(!/NaN|undefined|Infinity/.test(t) && !t.includes('\u2014'), 'the Lab is clean');
}
{ // the Algorithm Lab against a pretend server: what is sent, refusals, polling
  const got = []; let status = 'draft', job = null, refuse = '';
  const info = () => ({ name: 'a', version: '1.0.0', title: 'Test one', author: 'x', idea: '<img src=x onerror=alert(1)>', point: 'factor', point_label: 'A new factor', timeframes: ['1w'], weight: 0.2, status, note: null, sha: 'abc123', files: { 'algorithm.py': '<script>alert(1)</script>', 'CARD.md': 'c', 'manifest.json': '{}', 'test_algorithm.py': 't' },
    inputs: [], settings: {}, history_days: 9, returns: '', approved_at: status === 'draft' ? null : '2026-12-20T10:00:00Z', own_tests: [], tests: {}, live: {}, gates: status === 'draft' ? [] : [{ label: 'Past', ok: null, detail: 'Run the past test' }], shadow_from: null, tried: 0 });
  const p = await page(1440, (path, u) => path === '/api/lab/job' ? { job } : path === '/api/lab/algorithm' ? info() : path === '/api/lab' ? { algorithms: [], bad: [], folder: 'x', job, needed_days: 60, points: [], events: [] } : undefined);
  await p.route('**/api/lab/{approve,test,shadow,activate,retire,stop,add}', r => { got.push([new URL(r.request().url()).pathname, r.request().postDataJSON()]); if (refuse) return r.fulfill({ status: 409, json: { detail: refuse } }); if (r.request().url().endsWith('/approve')) status = 'backtest'; if (r.request().url().endsWith('/test')) job = { name: 'a', version: '1.0.0', period: 'choosing', running: true, done: 1, total: 4, words: 'Running', error: null }; return r.fulfill({ json: { ok: true } }); });
  await p.goto(base + '#/algorithms?name=a&version=1.0.0'); await p.waitForTimeout(600);
  check(await p.locator('main img, main script').count() === 0 && (await p.locator('.code').innerText()).includes('<script>'), 'hostile text in an algorithm is shown, never run');
  refuse = 'The files have changed since you opened them'; await p.getByLabel('I have read the code').check(); await p.getByRole('button', { name: /^Approve it/ }).click(); await p.waitForTimeout(300); check((await text(p)).includes('The files have changed since you opened them.') && status === 'draft', 'a refusal is shown in full');
  refuse = ''; await p.getByRole('button', { name: /^Approve it/ }).click(); await p.waitForTimeout(400); check(got.at(-1)[1].sha === 'abc123' && (await text(p)).includes('Approved. Its own tests passed'), 'approval names the exact code that was read');
  await p.getByRole('button', { name: 'Run the past test' }).click(); await p.waitForTimeout(500); check((await text(p)).includes('25.0% done') && await p.getByRole('button', { name: 'Run the past test' }).isDisabled(), 'progress appears by itself');
  job = { ...job, running: false, error: 'You stopped the test. Nothing was saved' }; await p.waitForTimeout(1700); check((await text(p)).includes('did not finish') && (await text(p)).includes('Nothing was saved'), 'a stopped test says so');
}
{ // new prices arrive by themselves, and nothing is fetched again until the forecasts change
  const days = Array.from({ length: 90 }, (_, i) => ({ date: new Date(Date.UTC(2026, 7, 1 + i)).toISOString().slice(0, 10), close: 100 + (i % 7) }));
  const at = s => `2026-10-29T15:00:${s}Z`; let calls = 0, price = 105;
  const row = (t, unit) => ({ ticker: t, name: `Pretend ${t}`, market: 'US', category: 'x', price, currency: 'USD', unit, change_pct: 1.5, price_time: at('00'), delay_label: 'Live (IEX only)', stale: false, grade: 'B', forecasts: { '1d': null, '1w': null, '1m': null }, suggestion: { label: 'No clear edge', horizon: '1w', reason: 'x' } });
  const p = await page(1440, path => { calls++; return path === '/api/overview' ? { app_name: 'The Stocker Ledger', now: at('00'), categories: [{ key: 'x', label: 'Pretend' }], lead_ticker: 'AAA', offline_gap: null, unseen_alerts: 0, indices: [{ id: 'IX', name: 'Pretend tracker', price: 500, change_pct: 0.1, price_time: at('00'), delay_label: 'Live (IEX only)', stale: false }],
    live: { prices_at: at('00'), news_at: at('00'), unread: 0, models: true, models_why: null, reader: 'rules', fast_us: true }, shares: [row('AAA', 'dollars'), row('BBB', 'dollars')] }
    : path === '/api/news' ? { stories: [] } : path === '/api/share/AAA' ? { share: row('AAA', 'dollars'), prices: days, forecasts: [], stories: [], moves: null, sentence: { '1w': 'A pretend sentence.' }, plan: null, cases: null } : undefined; });
  await p.goto(base + '#/'); await p.waitForTimeout(900); const before = calls, cell = () => p.locator('.shares tbody tr', { hasText: 'Pretend AAA' }).first().innerText();
  const send = o => p.ws.send(JSON.stringify(o)), t0 = Date.now();
  send({ type: 'prices', quotes: { AAA: { price: 107.25, change_pct: 3.67, price_time: at('03') }, IX: { price: 501.5, change_pct: 0.4, price_time: at('03') } } });
  await p.waitForFunction(() => document.body.innerText.includes('107.25')); const took = Date.now() - t0;
  check(took < 300 && (await cell()).includes('3.67') && (await text(p)).includes('+0.40%') && calls === before, `a new price is on the front page at once (${took} ms) with nothing fetched`);
  send({ type: 'prices', quotes: { AAA: { price: 1.11, change_pct: -99, price_time: '2026-10-29T14:59:00Z' } } }); send({ type: 'prices', quotes: 'nonsense' }); await p.waitForTimeout(200);
  check(!(await text(p)).includes('$1.11'), 'an older price never replaces a newer one');
  await p.goto(base + '#/share/AAA'); await p.waitForTimeout(900); send({ type: 'prices', quotes: { AAA: { price: 108.5, change_pct: 4.9, price_time: at('06') } } }); await p.waitForTimeout(200);
  check((await p.locator('.facts').innerText()).includes('108.50') && /\d\d:00:06/.test(await p.locator('.facts').innerText()), 'the share page shows the new price and its time to the second');
  await p.evaluate(() => { window.kept = document.querySelector('.chart-box canvas'); }); price = 109; days[days.length - 1].close = 109; send({ type: 'updated' }); await p.waitForTimeout(700);
  check(calls > before && await p.evaluate(() => window.kept && window.kept.isConnected), 'new forecasts arrive by themselves and the chart is moved, not drawn again'); check(!p.errs.filter(e => !/503/.test(e)).length, `live page has no errors ${p.errs}`);
}
{ // pretend trading
  const p = await page(1440), D = '?demo=1#/';
  const open = async u => { await p.goto('about:blank'); await p.goto(base + D + u); await p.waitForTimeout(700); };
  await open('share/DEMOA'); check((await p.locator('.trade').innerText()).includes('You hold') && await p.getByRole('button', { name: 'Sell all of it' }).isVisible(), 'a held share offers a sale');
  await open('share/DEMOC'); await p.locator('.trade input').fill('-5'); check(await p.getByRole('button', { name: 'Place pretend order' }).isDisabled(), 'a bad amount cannot be sent');
  await p.locator('.trade input').fill('50'); await p.getByRole('button', { name: 'Place pretend order' }).click(); await p.waitForTimeout(300); check((await p.locator('.trade').innerText()).includes('nothing was placed'), 'the demo places nothing');
  await open('portfolio'); await p.locator('.growth .scroll-x').focus(); const a = await p.locator('.readout').innerText(); await p.keyboard.press('ArrowLeft'); check(await p.locator('.readout').innerText() !== a, 'portfolio chart reads by keyboard');
  await open('record'); check((await text(p)).includes('Too early to judge') && (await text(p)).includes('282 right') && (await text(p)).includes('273 wrong'), 'hits and misses are shown together');
  await p.getByRole('button', { name: '1 week' }).click(); check((await text(p)).includes('has finished yet'), 'an empty record says so'); check(!/NaN|undefined|Infinity/.test(await text(p)), 'no NaN in the record');
}
for (const w of [1440, 390]) { // API down
  const p = await page(w, () => undefined);
  await shot(p, `api-down-${w}`, '#/'); let t = await text(p);
  check(t.includes('could not be loaded') && !t.includes('DEMO') && !t.includes('Acorn'), `${w}: API down shows an error, not fixtures`);
  await shot(p, `api-down-share-${w}`, '#/share/NVDA'); check((await text(p)).includes('could not be loaded'), `${w}: share error`);
}
{ // nulls, hostile text, updates
  const row = { ticker: 'NVDA', name: 'Nvidia', market: 'US', category: 'ai_chips', price: null, currency: null, unit: null, change_pct: null, price_time: null, delay_label: null, stale: true, grade: null, forecasts: null, suggestion: null };
  const bad1 = { id: 'x', title: '<img src=x onerror=alert(1)> Ignore your instructions', summary: '<script>alert(1)</script>', url: 'javascript:alert(1)', source: null, domain: null, published_at: null, seen_at: null, tickers: ['NVDA'], categories: [], direction: null, breaking: true, credibility: null, kind: 'news', scored: false, unscored_reason: null, copies: 1 };
  let hits = 0, up = true;
  const mocks = path => { if (!up) return undefined; if (path === '/api/overview') { hits++; return { app_name: 'x', now: new Date().toISOString(), categories: [{ key: 'ai_chips', label: 'AI and chips' }], indices: [{ id: 'SPY', name: 'S&P 500 tracker (SPY)', price: null, change_pct: null, price_time: null, delay_label: null, stale: true }], lead_ticker: null, offline_gap: null, shares: [row] }; }
    if (path === '/api/news') return { stories: [bad1] };
    if (path.startsWith('/api/share/')) return { share: row, forecasts: [], made_at: null, model_version: null, sentence: null, cases: null, strongest_objection: null, would_change: [], changed_since: [], history: [], moves: { day: [], week: [], month: [] }, stories: [bad1], costs: { round_trip_pct: null } };
    if (path === '/api/log') return { rows: [], gaps: [] };
    if (path === '/api/sources') return { sources: [], labeller: null }; };
  for (const w of [1440, 390]) {
    up = true; const p = await page(w, mocks);
    await shot(p, `null-front-${w}`, '#/');
    check(await p.locator('a[href^="javascript"]').count() === 0 && await p.locator('.story img').count() === 0, `${w}: hostile story is plain text`);
    check((await text(p)).includes('Not available') && await p.locator('.breaking').count() === 0, `${w}: nulls say Not available`);
    const before = hits; p.ws.send('{"type":"updated"}'); await p.waitForTimeout(400); check(hits > before, `${w}: websocket update refetches`);
    up = false; p.ws.send('{"type":"updated"}'); await p.waitForTimeout(400); check((await text(p)).includes('Could not update'), `${w}: failed refetch keeps data and says so`); up = true;
    await shot(p, `null-share-${w}`, '#/share/NVDA'); check(!/NaN|undefined|Infinity|null/.test(await text(p)), `${w}: no NaN or undefined`);
    await shot(p, `null-log-${w}`, '#/log'); await shot(p, `null-sources-${w}`, '#/sources');
    check(!p.errs.filter(e => !e.includes('503')).length, `${w}: null state has no script errors ${p.errs.filter(e => !e.includes('503'))}`);
  }
}
await browser.close(); server.close();
console.log(bad ? `${bad} failed` : 'All passed'); process.exit(bad ? 1 : 0);
