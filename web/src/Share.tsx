import { useEffect, useMemo, useState, type ReactNode } from 'react';
import type { Forecast, Horizon, MethodsData, Move, Overview, ShareDetail } from './types';
import { ClaudeView } from './Claude';
import { useApi, withQuote, type Quote } from './api';
import { chance, day, HORIZONS, HORIZON_LABEL, isNum, money, plain, pounds, sig, signedPct, stamp } from './format';
import { Change, ErrorBox, Loading, NA, Outdated, StoryLine, Tabs, Term, usePersist } from './ui';
import { BAND, BLUE, ChartNews, PriceChart } from './PriceChart';
import { Compare, MethodPicker, OtherMethodNote, Past } from './Methods';
import { detailBy, methodOf, OWN } from './catalogue';
import { TradeBox, useMedia } from './Trading';
import { AccountsBlock } from './Accounts';
import { Waterfall } from './Waterfall';
import { PriceNote, Star, Timeframe, useTimeframe } from './List';
import { buyNeeds, driftOnly, labelNote, labelWord, outcomes, reword, sym, visited } from './lib';
import { go, type ShareTab } from './route';

const Sec = ({ title, children, id, className = '' }: { title: ReactNode; children: ReactNode; id: string; className?: string }) =>
  <section aria-labelledby={id} className={`block ${className}`}><h2 id={id}>{title}</h2>{children}</section>;
const OVER: Record<Horizon, string> = { '1d': 'the next day', '1w': 'the next week', '1m': 'the next month' };

/** Three nested bars on one scale shared by all three timeframes, so widths can be compared. */
function Strip({ f, lo, hi }: { f: Forecast; lo: number; hi: number }) {
  const X = (v: number) => ((v - lo) / (hi - lo)) * 300;
  return (
    <svg className="strip" viewBox="0 0 300 26" preserveAspectRatio="none" aria-hidden="true">
      {(['95', '80', '50'] as const).map(q => <rect key={q} x={X(f.ranges[q][0])} width={Math.max(1, X(f.ranges[q][1]) - X(f.ranges[q][0]))} y={5} height={16} fill={BAND[q]} stroke="#fff" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />)}
      <line x1={X(f.price)} x2={X(f.price)} y1={0} y2={26} stroke="#121212" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      <line x1={X(f.mid)} x2={X(f.mid)} y1={2} y2={24} stroke={BLUE} strokeWidth="2" strokeDasharray="4 3" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** Twenty equally likely endings, stacked where they fall. */
function Dots({ f, d }: { f: Forecast; d: ShareDetail }) {
  const ends = useMemo(() => outcomes(f), [f]), phone = useMedia('(max-width: 700px)');
  if (!ends) return null;
  // Columns start at today's price, so no column mixes endings above and below it.
  const lo = Math.min(ends[0], f.price), hi = Math.max(ends[19], f.price), step = (hi - lo) / 10, left = Math.ceil((f.price - lo) / step), n = left + Math.ceil((hi - f.price) / step), from = f.price - left * step, to = from + n * step;
  const W = phone ? 358 : 660, R = phone ? 11 : 13, pad = phone ? 4 : 24;
  const stack: number[] = Array(n).fill(0), at = ends.map(v => { const i = Math.max(0, Math.min(n - 1, v > f.price ? left + Math.ceil((v - f.price) / step) - 1 : left - 1 - Math.floor((f.price - v) / step))); return { v, i, j: stack[i]++ }; });
  const tall = Math.max(...stack), H = tall * R * 2 + 44, X = (v: number) => pad + ((v - from) / (to - from)) * (W - 2 * pad), up = ends.filter(v => v > f.price).length, u = d.share.unit;
  return (
    <figure className="dotplot">
      <p><strong>Picture 20 possible endings, all equally likely.</strong> In {up} the price ends higher than now, and in {20 - up} it ends lower.</p>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`20 equally likely end prices, from ${money(ends[0], u)} to ${money(ends[19], u)}`}>
        <line x1={X(f.price)} x2={X(f.price)} y1={4} y2={H - 22} className="now-line" />
        {at.map(p => <circle key={p.v} cx={pad + (p.i + 0.5) * ((W - 2 * pad) / n)} cy={H - 24 - R - p.j * R * 2} r={R - 2} className={p.v > f.price ? 'dot-up' : 'dot-down'} />)}
        <line x1={pad} x2={W - pad} y1={H - 23} y2={H - 23} stroke="#8a8a8a" />
        <text x={pad} y={H - 6} className="ax">{money(ends[0], u)}</text><text x={W - pad} y={H - 6} textAnchor="end" className="ax">{money(ends[19], u)}</text>
        <text x={X(f.price)} y={H - 6} textAnchor="middle" className="end">Now {money(f.price, u)}</text>
      </svg>
      <div className="legend"><span><i className="k-up" />Ends higher</span><span><i className="k-down" />Ends lower</span></div>
    </figure>
  );
}

/** How much of the chance is the drift assumed for every share, and how much is the signal. */
function WhereFrom({ f }: { f: Forecast }) {
  const base = driftOnly(f);
  if (base === null) return null;
  const extra = 100 * (f.p_up - base), flat = Math.abs(extra) < 0.05;
  return <p className="from">With no news and no signals the model would already say {chance(base)}, because it assumes every share <Term k="drift">drifts up a little</Term>. {flat ? 'The signals for this share change nothing.' : <>The signals for this share {extra > 0 ? 'add' : 'take off'} <strong className="num">{plain(Math.abs(extra), 1)} {plain(Math.abs(extra), 1) === '1.0' ? 'point' : 'points'}</strong>.</>}</p>;
}

function ForecastBlock({ d, h, setH, own }: { d: ShareDetail; h: Horizon; setH: (h: Horizon) => void; own: boolean }) {
  const fs = d.forecasts ?? [], f = fs.find(x => x.horizon === h), u = d.share.unit;
  if (!f) return <Sec title="Forecast" id="fc-h"><NA block reason={d.share.forecast_reason ?? 'No forecast has been made for this timeframe.'} /></Sec>;
  const lo = Math.min(...fs.map(x => x.ranges['95'][0])), hi = Math.max(...fs.map(x => x.ranges['95'][1])), pc = (v: number) => signedPct(100 * (v / f.price - 1), 1);
  return (
    <Sec title={`Forecast for ${OVER[h]}`} id="fc-h">
      <div className="answer">
        <div><p className="fl"><Term k="range">Likely range</Term></p><p className="ans num">{money(f.ranges['80'][0], u)} to {money(f.ranges['80'][1], u)}</p><p className="meta num">{pc(f.ranges['80'][0])} to {pc(f.ranges['80'][1])}. Should hold about 8 times in 10</p></div>
        <div><p className="fl"><Term k="chance">Chance of rising</Term></p><p className="ans num">{chance(f.p_up)}</p><p className="meta">50% is a coin toss{h === '1d' && <>. <Term k="experimental">Experimental</Term></>}</p></div>
      </div>
      {(f.p_up > 0.65 || f.p_up < 0.35) && <p className="notice red" role="alert">This chance is further from 50% than the model should ever give. Treat it as a fault.</p>}
      {own && <WhereFrom f={f} />}
      <Dots f={f} d={d} />
      <table className="data frames"><caption>All three timeframes, on one scale</caption><thead><tr><th scope="col">Over</th><th scope="col"><span className="sr">Range drawn to scale</span></th><th scope="col">80% range</th><th scope="col">Middle</th><th scope="col">Chance of rising</th></tr></thead>
        <tbody>{HORIZONS.map(x => { const g = fs.find(y => y.horizon === x); return <tr key={x} className={x === h ? 'sel' : ''}><th scope="row"><button type="button" className="link" aria-pressed={x === h} onClick={() => setH(x)}>{HORIZON_LABEL[x]}</button></th>
          {g ? <><td className="wide"><Strip f={g} lo={lo} hi={hi} /></td><td>{money(g.ranges['80'][0], u)} to {money(g.ranges['80'][1], u)}</td><td>{money(g.mid, u)}</td><td>{chance(g.p_up)}</td></> : <td colSpan={4}>Not available</td>}</tr>; })}</tbody></table>
      <p className="quiet">Black line: the price now. Dashed blue line: the middle estimate. Darker blue is the 50% range, then 80%, then 95%.</p>
    </Sec>
  );
}

/** The case for and against, side by side, from the model's own factors. */
function BothSides({ d, h, to }: { d: ShareDetail; h: Horizon; to: string }) {
  const f = d.forecasts?.find(x => x.horizon === h);
  if (!f) return null;
  const used = f.factors.filter(x => x.available && Math.abs(x.contribution) >= 5e-5).sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution));
  const Side = ({ rows, none }: { rows: typeof used; none: string }) => rows.length ? <ul className="plain">{rows.slice(0, 3).map(x => {
    const s = x.story_ids.map(id => d.stories?.find(y => y.id === id)).find(Boolean);
    return <li key={x.key}><span className="side-l"><strong>{x.label}</strong><span className="num">{signedPct(100 * x.contribution, 2)}</span></span>{s && <span className="meta">{s.title}</span>}</li>; })}</ul> : <p className="quiet">{none}</p>;
  return (
    <Sec title="For and against" id="sides-h">
      <div className="two sides">
        <div><h3>Pointing up</h3><Side rows={used.filter(x => x.contribution > 0)} none="No signal points up." /></div>
        <div><h3>Pointing down</h3><Side rows={used.filter(x => x.contribution < 0)} none="No signal points down." /></div>
      </div>
      {d.strongest_objection && <p className="objection"><strong>Strongest objection.</strong> {reword(d.strongest_objection)}</p>}
      <p className="quiet">Each figure is how much that signal moves the expected return over {OVER[h]}. <a href={to}>See the full working</a></p>
    </Sec>
  );
}

function Costs({ d, f }: { d: ShareDetail; f: Forecast | undefined }) {
  const given = d.costs?.round_trip_pct;
  const [amount, setAmount] = usePersist('ledger.amount', '1000');
  const [fee, setFee] = usePersist('ledger.fee', '');
  const [pct, setPct] = useState(isNum(given) ? String(given) : '');
  const num = (s: string) => (s.trim() !== '' && Number.isFinite(Number(s)) && Number(s) >= 0 ? Number(s) : null);
  const a = num(amount), p = num(pct), c = fee.trim() === '' ? 0 : num(fee);
  const ok = a !== null && a > 0 && p !== null && c !== null;
  const spread = ok ? (a * p) / 100 : 0, fees = ok ? 2 * c : 0, total = spread + fees;
  const edge = ok && f ? a * f.alpha : null;
  return (
    <details className="costs"><summary>What a trade would cost</summary>
      <p className="quiet">Simple arithmetic on the amount you type. Nothing is bought or sent anywhere.</p>
      <div className="fields">
        <label>Amount in pounds<input inputMode="decimal" value={amount} onChange={e => setAmount(e.target.value)} aria-invalid={a === null || a <= 0} /></label>
        <label>Buy and sell cost, %<input inputMode="decimal" value={pct} onChange={e => setPct(e.target.value)} aria-invalid={p === null} /></label>
        <label>Fixed fee per trade, £ (optional)<input inputMode="decimal" value={fee} placeholder="0" onChange={e => setFee(e.target.value)} aria-invalid={c === null} /></label>
      </div>
      {!isNum(given) && <p className="quiet">The app did not give a default cost for this share. Type one to see the sum.</p>}
      {!ok ? <p className="notice amber" role="status">Enter an amount above 0, and costs of 0 or more, using digits only.</p> : (
        <table className="data sums" aria-live="polite">
          <tbody>
            <tr><th scope="row"><Term k="roundtrip">Buy and sell cost</Term>, {p}% of {pounds(a)}</th><td>{pounds(spread)}</td></tr>
            <tr><th scope="row">Fixed fees, 2 trades at {pounds(c!)}</th><td>{pounds(fees)}</td></tr>
            <tr className="sum"><th scope="row">Total cost</th><td>{pounds(total)}</td></tr>
            <tr><th scope="row">Rise needed to break even, roughly</th><td>{signedPct((total / a) * 100)}</td></tr>
            <tr><th scope="row"><Term k="edge">Expected edge</Term> before costs{f ? `, ${HORIZON_LABEL[f.horizon]}, roughly` : ''}</th><td>{edge === null ? <NA reason="No forecast." /> : pounds(edge)}</td></tr>
            {edge !== null && <tr className="sum"><th scope="row">Edge after costs, roughly</th><td>{pounds(edge - total)}</td></tr>}
          </tbody>
        </table>
      )}
      {d.share.unit === 'dollars' && <p className="quiet">Any currency conversion charge from your broker is not included, so add it to the cost if you know it.</p>}
    </details>
  );
}

function Ticket({ d, h, reload }: { d: ShareDetail; h: Horizon; reload: () => void }) {
  const p = d.plan?.[h], u = d.share.unit, f = d.forecasts?.find(x => x.horizon === h), need = f ? buyNeeds(f, d) : null;
  if (!p) return <aside className="ticket" aria-label="Signal and pretend order"><h2>Signal</h2><NA block reason={d.share.forecast_reason ?? 'No signal was made for this timeframe.'} /></aside>;
  const note = labelNote(p.label);
  return (
    <aside className="ticket" aria-label="Signal and pretend order">
      <p className="fl">Signal, {HORIZON_LABEL[h]}</p>
      <h2>{labelWord(p.label)}{note && <span>{note}</span>}</h2>
      <p className="quiet">{reword(p.reason)}</p>
      <dl>
        <div><dt>Confidence</dt><dd>{p.confidence.level}</dd></div>
        <div><dt>Chance the rise beats the costs</dt><dd className="num">{chance(p.p_beat_cost)}</dd></div>
        <div><dt><Term k="grade">Data quality</Term></dt><dd>Grade {p.grade}</dd></div>
      </dl>
      {p.p_beat_cost < 0.5 && !d.trade?.held && <p className="quiet">Below 50% means a trade is more likely to lose than gain after costs.</p>}
      <TradeBox key={d.share.ticker + h} d={d} h={h} reload={reload} />
      {!d.trade?.held && <details><summary>When to sell, if you bought now</summary>
        <ul className="plain"><li>The price falls to <strong className="num">{money(p.sell.lower, u)}</strong> or rises to <strong className="num">{money(p.sell.upper, u)}</strong>, the edges of today's 80% range.</li><li>The combined signal falls to {p.sell.signal} or lower.</li><li>The timeframe ends on {day(p.sell.by)}.</li></ul>
        <p className="quiet">A planned selling price is not guaranteed. A share can jump straight past it.</p></details>}
      <details><summary>What a full Buy would need</summary>
        <p>{p.confidence.why}</p>
        {need !== null && <p>The combined signal is now {plain(f!.S, 2)}. A full Buy needs {plain(need, 2)} or more here, and the scale stops at 3.{need > 3 ? ` So a full Buy cannot happen for this share over ${OVER[h]}: the moves are too small to pay for trading.` : ''}</p>}</details>
      <Costs key={d.share.ticker + String(d.costs?.round_trip_pct)} d={d} f={f} />
      <p className="quiet">Pretend money only. Not financial advice.</p>
    </aside>
  );
}

function MoveItem({ m, name }: { m: Move; name: string }) {
  const when = m.start === m.end ? day(m.end) : `${day(m.start)} to ${day(m.end)}`;
  return (
    <li className="move">
      <div className="move-n"><Change v={m.return_pct} dp={1} /></div>
      <div>
        <p className="meta num">{when}</p>
        {m.stories.length
          ? <><p>{name} moved {isNum(m.return_pct) ? signedPct(m.return_pct, 1) : 'by an unknown amount'} <strong>at the same time as</strong> {m.stories.length === 1 ? 'this story' : 'these stories'}:</p><ul>{m.stories.map(s => <StoryLine key={s.id} s={s} />)}</ul></>
          : <p><strong>No clear cause found</strong></p>}
        <p className="meta num">
          <Term k="market">Market part</Term> {isNum(m.market_part_pct) ? signedPct(m.market_part_pct, 1) : 'not available'}, <Term k="own">own part</Term> {isNum(m.own_part_pct) ? signedPct(m.own_part_pct, 1) : 'not available'}, <Term k="z">unusualness</Term> {isNum(m.z) ? plain(m.z, 1) : 'not available'}
        </p>
      </div>
    </li>
  );
}

function Moves({ d }: { d: ShareDetail }) {
  const [w, setW] = useState<'day' | 'week' | 'month'>('day');
  const [all, setAll] = useState(false);
  const list = (d.moves?.[w] ?? []).slice().sort((a, b) => (a.end < b.end ? 1 : -1));
  return (
    <Sec title="What moved it" id="moves-h">
      <Tabs label="Length of move" panel="moves" value={w} onChange={k => { setW(k); setAll(false); }} items={[{ key: 'day', label: 'Day' }, { key: 'week', label: 'Week' }, { key: 'month', label: 'Month' }]} />
      <div role="tabpanel" id="moves" aria-labelledby={`moves-${w}`}>
        <p className="quiet">Unusually large moves over one {w}. Timing alone does not prove a link between a story and a move.</p>
        {!d.moves ? <NA block reason="Not enough price history yet." /> : !list.length ? <p>No unusually large moves over one {w} were found in this price history.</p> : (
          <><ul className="moves">{(all ? list : list.slice(0, 4)).map(m => <MoveItem key={m.start + m.end} m={m} name={d.share.name} />)}</ul>
            {list.length > 4 && <button type="button" className="btn" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${list.length} moves`}</button>}</>
        )}
      </div>
    </Sec>
  );
}

export function SharePage({ ticker, tab, version, ov, quote }: { ticker: string; tab: ShareTab; version: number; ov: Overview | null; quote?: Quote }) {
  const q = useApi<ShareDetail>(`/api/share/${encodeURIComponent(ticker)}`, version);
  const [h, setH] = useTimeframe();
  const [method, setMethod] = usePersist('ledger.method', OWN), tests = useApi<MethodsData>('/api/methods', version);
  const d = q.data, seen = useMemo(() => q.data && detailBy(q.data, method), [q.data, method]);
  const known = !!d;
  useEffect(() => { if (known) visited(ticker); }, [ticker, known]);
  if (!d || !seen) return q.error ? <ErrorBox what={`The page for ${ticker}`} message={q.error} retry={q.reload} /> : <Loading what="forecast" />;
  const s = withQuote(d.share, quote), f = d.forecasts?.find(x => x.horizon === h), c = d.cases?.[h], own = method === OWN, at = (t: ShareTab) => go({ page: 'share', ticker, tab: t });
  const cat = ov?.categories.find(x => x.key === s.category)?.label;
  const missing = f?.factors.filter(x => !x.available) ?? [];
  return (
    <article className="share">
      <Outdated error={q.error} at={q.at} />
      <header className="share-head">
        <div>
          <p className="kicker"><a href={go({ page: 'shares', cat: s.category })}>{cat ?? s.category}</a>, {s.market}, {sym(s.ticker)}</p>
          <h1 tabIndex={-1}>{s.name}</h1>
          <p className="price-line">{isNum(s.price) ? <><span key={s.price} className={`big num${s.moved ? ' flash' : ''}`}>{money(s.price, s.unit)}</span> <Change v={s.change_pct} /> <span className="meta">today</span></> : <NA reason={s.price_reason ?? 'No price received.'} />}</p>
          <PriceNote s={s} />
        </div>
        <Star s={s} words />
      </header>
      <div className="share-bar">
        <Tabs label="Parts of this page" panel="share-panel" value={tab} onChange={t => { location.replace(at(t)); }} items={[{ key: 'overview', label: 'Overview' }, { key: 'news', label: 'News' }, { key: 'why', label: 'Why' }, { key: 'past', label: 'Past results' }]} />
        {tab !== 'news' && <Timeframe h={h} set={setH} label="Forecast timeframe" />}
      </div>
      {!own && <div className="other"><OtherMethodNote method={method} /><button type="button" className="link" onClick={() => setMethod(OWN)}>Go back to the app's own method</button></div>}

      <div role="tabpanel" id="share-panel" aria-labelledby={`share-panel-${tab}`}>
        {tab === 'overview' && (
          <div className="desk">
            <div className="desk-main">
              <section aria-label="Price and forecast"><PriceChart detail={seen} newsAt={at('news')} /></section>
              <ForecastBlock d={seen} h={h} setH={setH} own={own} />
              <ClaudeView ticker={d.share.ticker} version={version} h={h} />
              <BothSides d={d} h={h} to={at('why')} />
            </div>
            <div className="desk-side"><Ticket d={d} h={h} reload={q.reload} />
                <Sec title="What would change it" id="wc-h">{d.would_change?.length ? <ul className="plain">{d.would_change.map((w, i) => <li key={i}>{w.text}{w.date && <> <span className="meta num">{day(w.date)}</span></>}</li>)}</ul> : <NA block reason="No upcoming events were supplied." />}</Sec>
                <Sec title="What changed" id="ch-h">{d.changed_since?.length ? <ul className="plain">{d.changed_since.map((w, i) => <li key={i}>{reword(w)}</li>)}</ul> : d.changed_since ? <p>Nothing since the last forecast.</p> : <NA block reason="There is no earlier forecast to compare with." />}</Sec>
            </div>
          </div>
        )}
        {tab === 'news' && <><ChartNews detail={seen} /><Moves d={d} /></>}
        {tab === 'why' && (
          <>
            <Sec title={own ? 'What pushes it up and down' : "What pushes the app's own forecast up and down"} id="wf-h">{f ? <Waterfall f={f} stories={d.stories ?? []} /> : <NA block reason={s.forecast_reason ?? 'No forecast has been made for this timeframe.'} />}
              {missing.length > 0 && <><h3 className="gap">Missing factors</h3><ul className="plain">{missing.map(x => <li key={x.key}><strong>{x.label}.</strong> {x.reason ?? 'No reason was given.'}</li>)}</ul></>}
              {(f?.warnings.length ?? 0) > 0 && <><h3 className="gap">Warnings</h3><ul className="plain">{f!.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></>}</Sec>
            <Sec title={<Term k="bbb">Bear, base and bull cases</Term>} id="case-h">
              {!c ? <NA block reason="No cases were supplied for this timeframe." /> : (
                <div className="three cases">
                  {([['bear', 'Bear case', '1 in 10 chance of ending lower'], ['base', 'Base case', 'Equal chance of higher or lower'], ['bull', 'Bull case', '1 in 10 chance of ending higher']] as const).map(([k, t, n]) => (
                    <article key={k}><h3>{t}</h3><p className="pmid num">{isNum(c[k]?.price) ? money(c[k].price!, s.unit) : <NA reason="No price for this case." />}</p><p className="meta">{n}</p><p>{c[k]?.trigger || <NA reason="No news trigger found." />}</p></article>
                  ))}
                </div>
              )}
            </Sec>
            <Sec title="Company quality and value" id="acc-h"><AccountsBlock d={d} sector={cat ?? s.category} /></Sec>
            <Sec title="What each method says" id="cmp-h"><MethodPicker value={method} onChange={setMethod} /><Compare d={d} h={h} method={method} pick={setMethod} q={tests} /></Sec>
            <Sec title="Show the maths" id="maths-h">
              {!f ? <NA block reason="No forecast has been made for this timeframe." /> : (
                <details className="maths"><summary>Open the formulas for {HORIZON_LABEL[h]}, filled in with the actual numbers</summary>
                  <ol>{f.maths.map((m, i) => <li key={i}><h3>{m.title}</h3><p className="fx">{m.formula}</p><p className="fx">{m.filled}</p><p className="num">Result: <strong>{isNum(m.result) ? sig(m.result) : m.result ?? 'Not available'}</strong></p></li>)}</ol>
                  <p className="quiet">Assumed <Term k="ic">skill (IC)</Term>: {f.ic}. <a href={go({ page: 'about' })}>Which of these numbers are judgements</a></p>
                </details>
              )}
              <p className="quiet">Forecast made {stamp(d.made_at, true) ?? 'at an unknown time'}. Model version {d.model_version ?? 'not given'}.</p>
            </Sec>
          </>
        )}
        {tab === 'past' && <Sec title={own ? 'Earlier forecasts, and what happened' : `Earlier forecasts, and what happened, using ${methodOf(method).name}`} id="past-h"><Past ticker={s.ticker} h={h} method={method} now={seen.forecasts?.find(x => x.horizon === h)} version={version} />
          <p className="more"><a href={go({ page: 'log', ticker: s.ticker })}>See every saved forecast for {s.name}</a></p></Sec>}
      </div>
    </article>
  );
}
