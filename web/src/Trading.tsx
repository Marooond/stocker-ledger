import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import type { AlertsData, CalBin, Horizon, PortfolioData, RecordData, RecordRow, ShareDetail, Versus } from './types';
import { DEMO, send, useApi } from './api';
import { chance, day, HORIZONS, HORIZON_LABEL, isNum, money, plain, pounds, signedPct, stamp } from './format';
import { ErrorBox, Loading, NA, Outdated, Term } from './ui';
import { BLUE } from './PriceChart';
import { go } from './route';

export const Head = ({ title, children }: { title: string; children: ReactNode }) => <header className="page-head"><h1 tabIndex={-1}>{title}</h1><p className="sentence">{children}</p></header>;
export const Block = ({ title, children }: { title: ReactNode; children: ReactNode }) => { const id = useId(); return <section className="block" aria-labelledby={id}><h2 id={id}>{title}</h2>{children}</section>; };
const Gain = ({ v }: { v: number }) => { const z = Math.abs(v) < 0.005; return <span className={`num chg ${z ? '' : v > 0 ? 'up' : 'down'}`}><span aria-hidden="true">{z ? '●' : v > 0 ? '▲' : '▼'} </span><span className="sr">{z ? '' : v > 0 ? 'gain of ' : 'loss of '}</span>{pounds(Math.abs(v))}</span>; };
export const Table = ({ label, heads, children }: { label: string; heads: string[]; children: ReactNode }) =>
  <table className="log cards" role="table" aria-label={label}><thead role="rowgroup"><tr role="row">{heads.map(x => <th role="columnheader" scope="col" key={x}>{x}</th>)}</tr></thead><tbody role="rowgroup">{children}</tbody></table>;
export const Cell = ({ l, children }: { l: string; children: ReactNode }) => <td role="cell" data-l={l} className="num">{children}</td>;
const who = (p: string) => (p === 'app' ? 'The app' : 'You');

/** Sends one instruction, shows what came back, and never guesses that it worked. */
function useSend(after: () => void) {
  const [busy, setBusy] = useState(false), [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const run = async (path: string, body: object, done: string) => {
    setBusy(true); setMsg(null);
    try { await send(path, body); setMsg({ ok: true, text: DEMO ? 'Demo mode: nothing was placed.' : done }); after(); }
    catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : 'It did not work.' }); }
    finally { setBusy(false); }
  };
  return { busy, run, note: <p className={msg ? `notice ${msg.ok ? '' : 'amber'}` : 'sr'} role="status">{msg?.text}</p> };
}

/** The pretend order box on a share page. */
export function TradeBox({ d, h, reload }: { d: ShareDetail; h: Horizon; reload: () => void }) {
  const t = d.trade, room = t?.room[h], { busy, run, note } = useSend(reload);
  const [text, setText] = useState('');
  if (!t) return null;
  const n = text.trim() === '' ? null : Number(text), bad = n !== null && !(Number.isFinite(n) && n > 0);
  const u = d.share.unit;
  return (
    <div className="trade">
      <h3>Pretend order</h3>
      {t.waiting ? (
        <><p>A pretend {t.waiting.side === 'buy' ? `order to buy ${pounds(t.waiting.amount!)}` : 'sale'} is waiting for the next price{t.waiting.limit_price ? <>, at no more than <strong className="num">{money(t.waiting.limit_price, u)}</strong>, until {day(t.waiting.valid_until)}</> : ''}.</p>
          <button type="button" className="btn" disabled={busy} onClick={() => run('/api/portfolio/cancel', { id: t.waiting!.id }, 'Order cancelled.')}>Cancel this order</button></>
      ) : t.held ? (
        <><p>You hold {pounds(t.held.value)} of pretend shares, bought at <span className="num">{money(t.held.price, u)}</span> for {HORIZON_LABEL[t.held.horizon]}. Result so far: <Gain v={t.held.gain} />.</p>
          <p>The app sells at the next price once the share reaches <strong className="num">{money(t.held.lower, u)}</strong> or <strong className="num">{money(t.held.upper, u)}</strong>, the signal turns, or {day(t.held.exit_by)} arrives.</p>
          <button type="button" className="btn" disabled={busy} onClick={() => run('/api/portfolio/sell', { ticker: d.share.ticker }, 'Sale placed. It fills at the next price.')}>Sell all of it</button></>
      ) : room ? (
        <form onSubmit={(e: FormEvent) => { e.preventDefault(); if (!bad) run('/api/portfolio/buy', { ticker: d.share.ticker, horizon: h, amount: n }, 'Order placed. It fills at the next price, not at the price shown now.'); }}>
          <p>The most you can put in for {HORIZON_LABEL[h]} is <strong className="num">{pounds(Math.floor(room.amount * 100) / 100)}</strong>, set by this limit: {room.limit}.</p>
          <div className="fields"><label>Amount in pretend pounds<input inputMode="decimal" value={text} placeholder={(Math.floor(room.amount * 100) / 100).toFixed(2)} aria-invalid={bad} onChange={e => setText(e.target.value)} /></label>
            <button className="btn" disabled={busy || bad || room.amount < 10}>Place pretend order</button></div>
        </form>
      ) : <p>No pretend order can be placed on this timeframe now: {d.plan?.[h]?.label === 'Lean sell' ? 'the signal is negative, so the rules say to avoid buying.' : d.share.stale ? 'the price is out of date.' : 'the app has no view on this share.'}</p>}
      {note}
    </div>
  );
}

export const niceStep = (span: number) => { const p = 10 ** Math.floor(Math.log10(span / 4)); return [1, 2, 5, 10].map(m => m * p).find(s => span / s <= 5) ?? 10 * p; };

export function useMedia(query: string) {
  const [yes, setYes] = useState(() => matchMedia(query).matches);
  useEffect(() => { const m = matchMedia(query), set = () => setYes(m.matches); set(); m.addEventListener('change', set); return () => m.removeEventListener('change', set); }, [query]);
  return yes;
}

function Growth({ rows }: { rows: PortfolioData['history'] }) {
  const [at, setAt] = useState<number | null>(null), box = useRef<SVGSVGElement>(null);
  const T = 14, B = 30;
  const phone = useMedia('(max-width: 700px)'), W = phone ? 372 : 900, H = 300, L = phone ? 62 : 66, R = phone ? 92 : 130;
  const all = rows.flatMap(r => [r.portfolio, ...(isNum(r.tracker) ? [r.tracker] : [])]);
  const lo0 = Math.min(...all), hi0 = Math.max(...all), pad = Math.max((hi0 - lo0) * 0.12, 20), lo = lo0 - pad, hi = hi0 + pad;
  const X = (i: number) => L + (rows.length < 2 ? 0 : (i / (rows.length - 1)) * (W - L - R)), Y = (v: number) => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const step = niceStep(hi - lo), ticks: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ticks.push(v);
  const path = (k: 'portfolio' | 'tracker') => rows.map((r, i) => (isNum(r[k]) ? `${i && isNum(rows[i - 1][k]) ? 'L' : 'M'}${X(i).toFixed(1)},${Y(r[k]!).toFixed(1)}` : '')).join('');
  const last = rows[rows.length - 1], i = at ?? rows.length - 1, r = rows[i];
  let yp = Y(last.portfolio), yt = isNum(last.tracker) ? Y(last.tracker) : null;
  if (yt !== null && Math.abs(yp - yt) < 34) { const mid = (yp + yt) / 2, s = yp <= yt ? 1 : -1; yp = mid - 17 * s; yt = mid + 17 * s; }
  const move = (x: number) => { const b = box.current!.getBoundingClientRect(); setAt(Math.max(0, Math.min(rows.length - 1, Math.round(((x - b.left) / b.width * W - L) / (W - L - R) * (rows.length - 1))))); };
  return (
    <figure className="growth">
      <p className="readout num" aria-live="polite">{day(r.date)}: portfolio <strong>{pounds(r.portfolio)}</strong>, the market <strong>{isNum(r.tracker) ? pounds(r.tracker) : 'not available'}</strong></p>
      <div className="scroll-x" tabIndex={0} role="group" aria-label="Portfolio value chart. Use the left and right arrow keys to read each day."
        onKeyDown={e => { const j = e.key === 'ArrowLeft' ? i - 1 : e.key === 'ArrowRight' ? i + 1 : -1; if (j >= 0 && j < rows.length) { e.preventDefault(); setAt(j); } }}>
        <svg ref={box} viewBox={`0 0 ${W} ${H}`} aria-hidden="true" onPointerMove={e => move(e.clientX)} onPointerLeave={() => setAt(null)}>
          {ticks.map(v => <g key={v}><line x1={L} x2={W - R} y1={Y(v)} y2={Y(v)} stroke="#dcdcdc" /><text x={L - 8} y={Y(v) + 4} textAnchor="end" className="ax">£{v.toLocaleString('en-GB', { maximumFractionDigits: 0 })}</text></g>)}
          <text x={L} y={H - 8} className="ax">{day(rows[0].date)}</text>{rows.length > 1 && <text x={W - R} y={H - 8} textAnchor="end" className="ax">{day(last.date)}</text>}
          <path d={path('tracker')} fill="none" stroke={BLUE} strokeWidth="2" strokeDasharray="7 4" /><path d={path('portfolio')} fill="none" stroke="#121212" strokeWidth="3" />
          <line x1={X(i)} x2={X(i)} y1={T} y2={H - B} stroke="#5a5a5a" /><circle cx={X(i)} cy={Y(r.portfolio)} r="5" fill="#121212" stroke="#fff" strokeWidth="2" />{isNum(r.tracker) && <circle cx={X(i)} cy={Y(r.tracker)} r="5" fill={BLUE} stroke="#fff" strokeWidth="2" />}
          <text x={W - R + 12} y={yp} className="end">Portfolio<tspan x={W - R + 12} dy="16">{pounds(last.portfolio)}</tspan></text>
          {yt !== null && <text x={W - R + 12} y={yt} className="end">The market<tspan x={W - R + 12} dy="16">{pounds(last.tracker!)}</tspan></text>}
        </svg>
      </div>
      <p className="quiet">Solid black: your pretend portfolio. Dashed blue: the same £10,000 split equally between an S&P 500 tracker and the FTSE 100 index on the day of the first trade, with buying costs. In pounds, at daily closing prices. Dividends are left out of both. The scale does not start at zero.</p>
      <details><summary>View chart as a table</summary><div className="scroll" tabIndex={0} role="region" aria-label="Portfolio value table"><table className="data"><thead><tr><th scope="col">Day</th><th scope="col">Portfolio</th><th scope="col">The market</th></tr></thead>
        <tbody>{[...rows].reverse().map(x => <tr key={x.date}><th scope="row">{day(x.date)}</th><td>{pounds(x.portfolio)}</td><td>{isNum(x.tracker) ? pounds(x.tracker) : 'Not available'}</td></tr>)}</tbody></table></div></details>
    </figure>
  );
}

function Settings({ p, reload }: { p: PortfolioData; reload: () => void }) {
  const show = (v: number) => String(Number((v * 100).toFixed(4)));
  const [uk, setUk] = useState(show(p.costs.UK)), [us, setUs] = useState(show(p.costs.US)), { busy, run, note } = useSend(reload);
  const ok = (s: string) => s.trim() !== '' && Number(s) >= 0 && Number(s) <= 5;
  return (
    <>
      <p><label className="tick"><input type="checkbox" checked={p.auto_buy} disabled={busy} onChange={e => run('/api/settings', { auto_buy: e.target.checked }, 'Saved.')} /> Let the app place a pretend order when a share earns a full "Buy" label</label></p>
      <p className="quiet">This only uses pretend money. "Buy" is rare by design, because the expected gain must be larger than the costs.</p>
      <form onSubmit={e => { e.preventDefault(); if (ok(uk) && ok(us)) run('/api/settings', { cost_UK: Number(uk) / 100, cost_US: Number(us) / 100 }, 'Saved. New suggestions and orders use these costs.'); }}>
        <div className="fields"><label>UK buy and sell cost, %<input inputMode="decimal" value={uk} aria-invalid={!ok(uk)} onChange={e => setUk(e.target.value)} /></label>
          <label>US buy and sell cost, %<input inputMode="decimal" value={us} aria-invalid={!ok(us)} onChange={e => setUs(e.target.value)} /></label>
          <button className="btn" disabled={busy || !ok(uk) || !ok(us)}>Save costs</button></div>
      </form>
      <p className="quiet">Starting values: {show(p.cost_defaults.UK)}% for UK shares, including 0.5% stamp duty, and {show(p.cost_defaults.US)}% for US shares.</p>
      {note}
    </>
  );
}

export function PortfolioPage({ version, cats }: { version: number; cats: Map<string, string> }) {
  const q = useApi<PortfolioData>('/api/portfolio', version), p = q.data, { busy, run, note } = useSend(q.reload);
  return (
    <>
      <Head title="My portfolio">Pretend money only. Nothing here is connected to a bank, a broker or a real account.</Head>
      <Outdated error={q.error} at={q.at} />
      {!p ? (q.error ? <ErrorBox what="The portfolio" message={q.error} retry={q.reload} /> : <Loading what="portfolio" />) : (
        <>
          <div className="facts four">
            <div><span className="fl">Worth now</span><span className="fv num">{pounds(p.equity)}</span><span className="meta">Started with {pounds(p.start)}</span></div>
            <div><span className="fl">Gain or loss</span><span className="fv"><Gain v={p.gain} /></span><span className="meta num">{signedPct(p.gain_pct)} after costs</span></div>
            <div><span className="fl">Cash left</span><span className="fv num">{pounds(p.cash)}</span><span className="meta num">{chance(p.cash / p.equity)} of the portfolio</span></div>
            <div><span className="fl">Costs paid so far</span><span className="fv num">{pounds(p.costs_paid)}</span></div>
          </div>
          {note}
          <Block title="What it holds">
            {!p.holdings.length ? <p>Nothing yet. Open a share and place a pretend order to start. <a href="#/">See all shares</a></p> : (
              <Table label="Shares held" heads={['Share', 'Worth', 'Result', 'Bought at', 'Price now', 'Sells at', 'Ends', '']}>
                {p.holdings.map(x => <tr role="row" key={x.ticker}>
                  <th role="rowheader" scope="row"><a href={go({ page: 'share', ticker: x.ticker })}>{x.name}</a><small>{HORIZON_LABEL[x.horizon]} trade, chosen by {who(x.placed_by).toLowerCase()}</small></th>
                  <Cell l="Worth">{pounds(x.value)}<span className="meta">{chance(x.weight)} of the portfolio</span></Cell><Cell l="Result"><Gain v={x.gain} /></Cell>
                  <Cell l="Bought at">{money(x.bought_at, x.unit)}<span className="meta">{stamp(x.bought_on)}</span></Cell>
                  <Cell l="Price now">{money(x.price, x.unit)}{x.stale && <span className="stale">Out of date</span>}</Cell>
                  <Cell l="Sells at">{money(x.lower, x.unit)} or {money(x.upper, x.unit)}</Cell><Cell l="Ends">{day(x.exit_by)}</Cell>
                  <td role="cell">{x.selling ? 'Sale waiting' : <button type="button" className="btn" disabled={busy} onClick={() => run('/api/portfolio/sell', { ticker: x.ticker }, 'Sale placed. It fills at the next price.')}>Sell<span className="sr"> {x.name}</span></button>}</td></tr>)}
              </Table>
            )}
            {p.orders.length > 0 && <><h3 className="gap">Waiting for the next price</h3>
              <ul className="plain">{p.orders.map(o => <li key={o.id}>{o.side === 'buy' ? `Buy ${pounds(o.amount!)} of ${o.name}, up to ${money(o.limit_price!, o.unit)}, until ${day(o.valid_until)}` : `Sell ${o.name}`}. {o.reason}. <button type="button" className="link" disabled={busy} onClick={() => run('/api/portfolio/cancel', { id: o.id }, 'Order cancelled.')}>Cancel<span className="sr"> the {o.name} order</span></button></li>)}</ul></>}
          </Block>
          <Block title="Against simply buying the market">{p.history.length > 1 ? <Growth rows={p.history} /> : <p>The chart needs two finished trading days. It starts on the day of your first pretend trade.</p>}</Block>
          <div className="two">
            <Block title="Limits">
              <ul className="plain">
                <li>At most {chance(p.limits.share)} of the portfolio goes into one share.</li><li>At most {chance(p.limits.category)} goes into one category.</li>
                <li>A trade is small enough that hitting the lower edge of its 80% range loses at most {chance(p.limits.loss)} of the portfolio.</li>
                <li>Orders fill at the first price after they are placed, never at the price that prompted them.</li>
                <li>A price can jump past the lower edge, so a real loss could be bigger than planned.</li>
              </ul>
              {Object.keys(p.categories).length > 0 && <table className="data"><caption>In each category now</caption><tbody>{Object.entries(p.categories).map(([k, v]) => <tr key={k}><th scope="row">{cats.get(k) ?? k}</th><td>{chance(v)} of {chance(p.limits.category)}</td></tr>)}</tbody></table>}
            </Block>
            <Block title="Settings"><Settings key={`${p.costs.UK}/${p.costs.US}`} p={p} reload={q.reload} /></Block>
          </div>
          <Block title="Finished trades">
            {!p.closed.length ? <p>None yet. Gains and losses will both be listed here, and none can be removed.</p> : (
              <Table label="Finished trades" heads={['Share', 'Result', 'Bought', 'Sold', 'Costs', 'Why it was sold']}>
                {p.closed.map((x, i) => <tr role="row" key={i}><th role="rowheader" scope="row">{x.name}<small>{HORIZON_LABEL[x.horizon]} trade, chosen by {who(x.placed_by).toLowerCase()}</small></th>
                  <Cell l="Result"><Gain v={x.gain} /><span className="meta">{signedPct(x.gain_pct)}</span></Cell><Cell l="Bought">{money(x.bought_at, x.unit)}<span className="meta">{stamp(x.bought_on, true)}</span></Cell>
                  <Cell l="Sold">{money(x.sold_at, x.unit)}<span className="meta">{stamp(x.sold_on, true)}</span></Cell><Cell l="Costs">{pounds(x.costs)}</Cell><td role="cell" data-l="Why it was sold">{x.why_sold}</td></tr>)}
              </Table>
            )}
            {p.cancelled.length > 0 && <details><summary>Orders that were never filled ({p.cancelled.length})</summary><ul className="plain">{p.cancelled.map(x => <li key={x.id}>{x.side === 'buy' ? 'Buy' : 'Sell'} {x.name}, {stamp(x.created_at, true)}. {x.note}</li>)}</ul></details>}
          </Block>
        </>
      )}
    </>
  );
}

function Calibration({ bins }: { bins: CalBin[] }) {
  const got = bins.filter(b => b.n > 0), W = 520, H = 340, L = 54, B = 46, T = 12, R = 16, lo = 0.3, hi = 0.8;
  const X = (v: number) => L + ((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * (W - L - R), Y = (v: number) => T + ((hi - Math.min(hi, Math.max(lo, v))) / (hi - lo)) * (H - T - B);
  return (
    <figure className="cal">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Calibration chart. The table below has the same figures.">
        {[0.3, 0.4, 0.5, 0.6, 0.7, 0.8].map(v => <g key={v}><line x1={L} x2={W - R} y1={Y(v)} y2={Y(v)} stroke="#dcdcdc" /><text x={L - 8} y={Y(v) + 4} textAnchor="end" className="ax">{v * 100}%</text><text x={X(v)} y={H - B + 18} textAnchor="middle" className="ax">{v * 100}%</text></g>)}
        <line x1={X(lo)} y1={Y(lo)} x2={X(hi)} y2={Y(hi)} stroke={BLUE} strokeWidth="2" strokeDasharray="7 4" /><text x={X(0.71)} y={Y(0.71) - 12} textAnchor="end" className="ax">Perfect match</text>
        {got.map(b => <g key={b.from}><title>{`Said ${chance(b.said!)}, rose ${chance(b.rose!)}, ${b.n} forecasts`}</title><line x1={X(b.said!)} x2={X(b.said!)} y1={Y(b.likely![1])} y2={Y(b.likely![0])} stroke="#121212" strokeWidth="2" /><circle cx={X(b.said!)} cy={Y(b.rose!)} r="6" fill="#121212" stroke="#fff" strokeWidth="2" /></g>)}
        <text x={(L + W - R) / 2} y={H - 6} textAnchor="middle" className="ax">What the app said the chance was</text><text transform={`translate(12 ${(T + H - B) / 2}) rotate(-90)`} textAnchor="middle" className="ax">How often it rose</text>
      </svg>
      <p className="quiet">Each dot is a group of forecasts. A dot on the dashed line means the chances were right. The upright bars show where the true figure could be, and they are too short because shares move together.</p>
      <table className="data"><thead><tr><th scope="col">The app said</th><th scope="col">Forecasts</th><th scope="col">Average said</th><th scope="col">Really rose</th></tr></thead>
        <tbody>{bins.map(b => <tr key={b.from}><th scope="row">{b.from === 0 ? `Below ${b.to * 100}%` : b.to === 1 ? `${b.from * 100}% or more` : `${b.from * 100}% to ${b.to * 100}%`}</th><td>{b.n}</td><td>{isNum(b.said) ? chance(b.said) : 'None'}</td><td>{isNum(b.rose) ? chance(b.rose) : 'None'}</td></tr>)}</tbody></table>
    </figure>
  );
}

const verdict = (v: Versus | null) => (!v ? <NA reason="Not enough price history when the forecasts were made." /> : <>{plain(v.brier!, 4)}<span className="meta">{v.gap === 0 ? 'The same as the app' : v.gap < 0 ? `The app is better by ${plain(-v.gap, 4)}` : `The app is worse by ${plain(v.gap, 4)}`}{isNum(v.t) ? (Math.abs(v.t) >= 2 ? '' : ', which could be chance') : ', too early to judge'}</span></>);

function Score({ r, h }: { r: RecordRow; h: Horizon }) {
  if (!r.n) return <p>No {HORIZON_LABEL[h]} forecast has finished yet. {r.waiting ? `${r.waiting} saved forecasts are waiting for their end date.` : 'Forecasts are saved once per trading day while the app is open.'}</p>;
  return (
    <>
      <div className="facts four">
        <div><span className="fl">Forecasts checked</span><span className="fv num">{r.n}</span><span className="meta">Over {r.days} trading {r.days === 1 ? 'day' : 'days'}. {r.waiting} still waiting</span></div>
        <div><span className="fl">Right about up or down</span><span className="fv num">{r.hits} right</span><span className="fv num">{r.misses} wrong</span><span className="meta">{r.rose} of {r.n} prices rose</span></div>
        <div><span className="fl">Inside the <Term k="range">80% range</Term></span><span className="fv num">{chance(r.coverage!['80'])}</span><span className="meta">Should be about 80%. The 50% range: {chance(r.coverage!['50'])}. The 95% range: {chance(r.coverage!['95'])}</span></div>
        <div><span className="fl"><Term k="icm">Ranking skill (IC)</Term></span><span className="fv num">{isNum(r.ic) ? plain(r.ic, 3) : <NA reason="Needs at least five shares on one day." />}</span><span className="meta">{isNum(r.ic_se) ? `Give or take ${plain(2 * r.ic_se, 3)}` : 'Too few days for an error estimate'}. The app now uses {plain(r.ic_used, 3)}</span></div>
      </div>
      <div className="two"><div>
      <h3 className="gap">Against simple guesses</h3>
      <table className="data"><caption><Term k="brier">Brier score</Term>, where lower is better</caption><tbody>
        <tr><th scope="row">This app</th><td><strong>{plain(r.brier!, 4)}</strong></td></tr><tr><th scope="row">Always saying 50%</th><td>{verdict(r.coin!)}</td></tr><tr><th scope="row">The share's own past rate of rising</th><td>{verdict(r.own_rate!)}</td></tr></tbody></table>
      <h3 className="gap">Would strong signals have beaten the index?</h3>
      {r.strong!.n ? <p>{r.strong!.n} forecasts had a signal of 0.5 or more. Those shares returned <strong className="num">{signedPct(100 * r.strong!.share_after_cost!)}</strong> on average after costs. The index returned <strong className="num">{isNum(r.strong!.index_after_cost) ? signedPct(100 * r.strong!.index_after_cost) : 'an unknown amount'}</strong> over the same days, also after costs.</p>
        : <p>No finished forecast had a signal of 0.5 or more, so there is nothing to compare yet.</p>}
      </div><div>
      <h3 className="gap"><Term k="cal">Calibration</Term></h3><Calibration bins={r.calibration!} />
      {r.no_price > 0 && <p className="quiet">{r.no_price} {r.no_price === 1 ? 'forecast' : 'forecasts'} could not be checked because the free data had no closing price.</p>}
      </div></div>
    </>
  );
}

export function RecordPage({ version }: { version: number }) {
  const q = useApi<RecordData>('/api/record', version), [h, setH] = useState<Horizon>('1d'), d = q.data, r = d?.horizons[h];
  return (
    <>
      <Head title="Track record">Every official forecast is checked against what happened. Hits and misses count the same, and nothing can be deleted.</Head>
      <Outdated error={q.error} at={q.at} />
      {!d || !r ? (q.error ? <ErrorBox what="The track record" message={q.error} retry={q.reload} /> : <Loading what="track record" />) : (
        <>
          {HORIZONS.filter(x => d.horizons[x].warning).map(x => <p key={x} className="notice red" role="alert">The {HORIZON_LABEL[x]} forecasts have done worse than simple guesses for at least 60 trading days. Buy labels on this timeframe are paused.</p>)}
          <div className="scope"><p id="rec-l">Show</p><div className="seg" role="group" aria-labelledby="rec-l">{HORIZONS.map(x => <button key={x} type="button" aria-pressed={x === h} onClick={() => setH(x)}>{HORIZON_LABEL[x]}</button>)}</div></div>
          <Block title={r.progress >= 1 ? 'Is there enough evidence?' : 'Too early to judge'}>
            <div className="bar" role="progressbar" aria-label="Evidence collected" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(100 * r.progress)}><i style={{ width: `${100 * r.progress}%` }} /></div>
            <p>The record is worth about <strong className="num">{Math.round(r.n_effective)}</strong> independent forecasts. It takes about {r.needed.toLocaleString('en-GB')} to tell a small real skill from luck.{r.ic_days < 20 && ' This count starts after 20 trading days with results.'}</p>
            <p className="quiet">Twenty shares on one day do not count as 20 separate tests, because they move together. Overlapping timeframes also repeat each other.</p>
          </Block>
          <Block title={`${HORIZON_LABEL[h]} forecasts`}><Score r={r} h={h} /></Block>
          <Block title="Check it yourself">
            <p>The download has every official forecast with its inputs, its result and the date it was scored. Every figure on this page comes from that file alone.</p>
            <p>{DEMO ? 'The demo has no file to download. ' : <><a href="/api/log.csv" download>Download the log for a spreadsheet (CSV)</a>. </>}<a href={go({ page: 'log' })}>See the forecast log</a></p>
          </Block>
        </>
      )}
    </>
  );
}

const KIND: Record<string, string> = { buy: 'Suggestion', sell: 'Time to sell', bought: 'Pretend purchase', sold: 'Pretend sale', cancelled: 'Order not filled', news: 'Breaking news', scored: 'Results', warning: 'Warning' };
export function AlertsPage({ version }: { version: number }) {
  const [n, setN] = useState(0), q = useApi<AlertsData>('/api/alerts', version + n), { busy, run, note } = useSend(() => setN(x => x + 1));
  return (
    <>
      <Head title="Alerts">Suggestions, pretend trades, breaking news on the shares you follow, and results. The app only watches while it is open.</Head>
      <Outdated error={q.error} at={q.at} />
      {!q.data ? (q.error ? <ErrorBox what="Alerts" message={q.error} retry={q.reload} /> : <Loading what="alerts" />) : (
        <>
          {q.data.unseen > 0 && <p><button type="button" className="btn" disabled={busy} onClick={() => run('/api/alerts/seen', {}, 'All alerts marked as seen.')}>Mark all as seen</button></p>}
          {note}
          {!q.data.alerts.length ? <p>No alerts yet.</p> : <ul className="alerts">{q.data.alerts.map(a => (
            <li key={a.id} className={a.seen ? '' : 'new'}><p className="kicker">{!a.seen && <strong>New. </strong>}{KIND[a.kind] ?? a.kind}, {stamp(a.created_at)}</p><p>{a.text} {a.ticker && <a href={go({ page: 'share', ticker: a.ticker })}>Open {a.ticker}</a>}</p></li>))}</ul>}
        </>
      )}
    </>
  );
}
