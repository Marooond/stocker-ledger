import { useMemo, useState, type ReactNode } from 'react';
import type { Forecast, Horizon, MethodsData, Move, Overview, ShareDetail } from './types';
import { useApi, withQuote, type Quote } from './api';
import { chance, day, HORIZONS, HORIZON_LABEL, isNum, money, plain, pounds, sig, signedPct, stamp } from './format';
import { Change, ErrorBox, Loading, NA, Outdated, StoryLine, Tabs, Term, usePersist } from './ui';
import { BAND, BLUE, PriceChart } from './PriceChart';
import { Compare, MethodPicker, OtherMethodNote, Past } from './Methods';
import { detailBy, methodOf, OWN } from './catalogue';
import { TradeBox } from './Trading';
import { AccountsBlock } from './Accounts';
import { Waterfall } from './Waterfall';
import { PriceNote } from './Front';
import { go } from './route';

const QS = ['50', '80', '95'] as const;
const Sec = ({ title, children, id, className = '' }: { title: ReactNode; children: ReactNode; id: string; className?: string }) =>
  <section aria-labelledby={id} className={`block ${className}`}><h2 id={id}>{title}</h2>{children}</section>;

/** Three nested bars on one scale shared by all three timeframes, so widths can be compared. */
function Strip({ f, lo, hi }: { f: Forecast; lo: number; hi: number }) {
  const X = (v: number) => ((v - lo) / (hi - lo)) * 300;
  return (
    <svg className="strip" viewBox="0 0 300 34" preserveAspectRatio="none" aria-hidden="true">
      {(['95', '80', '50'] as const).map(q => <rect key={q} x={X(f.ranges[q][0])} width={Math.max(1, X(f.ranges[q][1]) - X(f.ranges[q][0]))} y={6} height={22} fill={BAND[q]} stroke="#fff" strokeWidth="2" vectorEffect="non-scaling-stroke" />)}
      <line x1={X(f.price)} x2={X(f.price)} y1={0} y2={34} stroke="#121212" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      <line x1={X(f.mid)} x2={X(f.mid)} y1={3} y2={31} stroke={BLUE} strokeWidth="2" strokeDasharray="4 3" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function Columns({ d }: { d: ShareDetail }) {
  const fs = d.forecasts ?? [];
  const lo = Math.min(...fs.map(f => f.ranges['95'][0])), hi = Math.max(...fs.map(f => f.ranges['95'][1]));
  return (
    <>
      <div className="three">
        {HORIZONS.map(h => {
          const f = fs.find(x => x.horizon === h);
          return (
            <article key={h}>
              <h3>{HORIZON_LABEL[h]}{h === '1d' && <span className="exp"><Term k="experimental">Experimental</Term></span>}</h3>
              {!f ? <NA block reason={d.share.forecast_reason ?? 'No forecast has been made for this timeframe.'} /> : (
                <>
                  <p className="pbig num">{chance(f.p_up)}</p>
                  <p className="plabel"><Term k="chance">chance of rising</Term></p>
                  {(f.p_up > 0.65 || f.p_up < 0.35) && <p className="notice red" role="alert">This chance is further from 50% than the model should ever give. Treat it as a fault.</p>}
                  <Strip f={f} lo={lo} hi={hi} />
                  <dl>
                    <div><dt><Term k="mid">Middle estimate</Term></dt><dd className="num">{money(f.mid, d.share.unit)}</dd></div>
                    {QS.map(q => <div key={q}><dt><i style={{ background: BAND[q] }} />{q === '80' ? <Term k="range">80% range</Term> : `${q}% range`}</dt><dd className="num">{money(f.ranges[q][0], d.share.unit)} to {money(f.ranges[q][1], d.share.unit)}</dd></div>)}
                  </dl>
                </>
              )}
            </article>
          );
        })}
      </div>
      {fs.length > 0 && <p className="quiet">In the bars, the solid line is the price now and the dashed blue line is the middle estimate. All three share one scale, from {money(lo, d.share.unit)} to {money(hi, d.share.unit)}.</p>}
    </>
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
    <Sec title="What a trade would cost" id="cost-h">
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
      {d.share.unit === 'dollars' && <p className="quiet">This is a US share. Any currency conversion charge from your broker is not included, so add it to the cost if you know it.</p>}
    </Sec>
  );
}

function BuySell({ d, h, reload }: { d: ShareDetail; h: Horizon; reload: () => void }) {
  const p = d.plan?.[h], u = d.share.unit;
  return (
    <Sec title="When to buy and when to sell" id="plan-h">
      {!p ? <NA block reason={d.share.forecast_reason ?? 'No suggestion was made for this timeframe.'} /> : (
        <>
          <div className="three plan">
            <article><h3>Suggestion, {HORIZON_LABEL[h]}</h3><p className="pmid">{p.label}</p><p>{p.reason}</p></article>
            <article><h3>Confidence</h3><p className="pmid">{p.confidence.level}</p><p>{p.confidence.why}</p></article>
            <article><h3>Chance of beating the costs</h3><p className="pmid num">{chance(p.p_beat_cost)}</p><p>The chance that the rise is bigger than the cost of buying and selling. Below 50% means a loss is more likely than a gain.</p></article>
          </div>
          <h3 className="gap">If you were buying</h3>
          {d.trade?.held ? <p>You already hold it in the pretend portfolio.</p> : p.buy ? <p>Pay no more than <strong className="num">{money(p.buy.limit, u)}</strong>. This suggestion lasts until {day(p.buy.valid_until)}.</p>
            : <p>The app does not suggest buying on this timeframe.</p>}
          {d.trade?.held ? null : <><h3 className="gap">If you already held it</h3>
          <p>Sell when the first of these happens:</p>
          <ul className="plain">
            <li>The price falls to <strong className="num">{money(p.sell.lower, u)}</strong> or rises to <strong className="num">{money(p.sell.upper, u)}</strong>, the edges of today's 80% range.</li>
            <li>The combined signal for this timeframe falls to {p.sell.signal} or lower.</li>
            <li>The timeframe ends on {day(p.sell.by)}.</li>
          </ul>
          <p className="quiet">These edges are for a purchase made now. A planned selling price is not guaranteed: a share can jump straight past it. Practice only, with pretend money.</p></>}
          <TradeBox key={d.share.ticker + h} d={d} h={h} reload={reload} />
        </>
      )}
    </Sec>
  );
}

export function SharePage({ ticker, version, ov, quote }: { ticker: string; version: number; ov: Overview | null; quote?: Quote }) {
  const q = useApi<ShareDetail>(`/api/share/${encodeURIComponent(ticker)}`, version);
  const [h, setH] = useState<Horizon>('1w');
  const [method, setMethod] = usePersist('ledger.method', OWN), tests = useApi<MethodsData>('/api/methods', version);
  const d = q.data, seen = useMemo(() => q.data && detailBy(q.data, method), [q.data, method]);
  if (!d || !seen) return q.error ? <ErrorBox what={`The page for ${ticker}`} message={q.error} retry={q.reload} /> : <Loading what="forecast" />;
  const s = withQuote(d.share, quote), f = d.forecasts?.find(x => x.horizon === h), c = d.cases?.[h];
  const cat = ov?.categories.find(x => x.key === s.category)?.label;
  const missing = f?.factors.filter(x => !x.available) ?? [];
  const word = d.sentence?.['1w'];
  return (
    <article className="share">
      <Outdated error={q.error} at={q.at} />
      <header className="share-head">
        <p className="kicker"><a href={go({ page: 'front', cat: s.category })}>{cat ?? s.category}</a>, {s.market}, {s.ticker}</p>
        <h1 tabIndex={-1}>{s.name}</h1>
        <p className="sentence">{word || <NA block reason="No forecast sentence was supplied." />}</p>
        <div className="facts">
          <div><span className="fl">Price</span><span className="fv num">{isNum(s.price) ? <span key={s.price} className={s.moved ? 'tick' : undefined}>{money(s.price, s.unit)}</span> : <NA reason={s.price_reason ?? 'No price received.'} />}</span><PriceNote s={s} /></div>
          <div><span className="fl">Today</span><span className="fv"><Change v={s.change_pct} /></span></div>
          <div><span className="fl"><Term k="grade">Data quality</Term></span><span className="fv">{s.grade ? `Grade ${s.grade}` : <NA reason="No grade given." />}</span>{missing.length > 0 && <span className="meta">{missing.length} of {f!.factors.length} factors missing</span>}</div>
          <div><span className="fl">Practice suggestion</span><span className="fv">{s.suggestion?.label ?? <NA reason="No suggestion made." />}</span>{s.suggestion?.horizon && s.suggestion.label !== 'No view' && <span className="meta">{HORIZON_LABEL[s.suggestion.horizon]} view{s.suggestion.confidence && s.suggestion.confidence !== 'None' ? `, confidence ${s.suggestion.confidence.toLowerCase()}` : ''}</span>}</div>
          <div><span className="fl">Forecast made</span><span className="fv small num">{stamp(d.made_at, true) ?? <NA reason="No forecast made." />}</span><span className="meta">Model version {d.model_version ?? 'not given'}</span></div>
        </div>
        {s.suggestion?.reason && <p className="quiet">Why "{s.suggestion.label}": {s.suggestion.reason}</p>}
      </header>

      <div className="pick-row"><MethodPicker value={method} onChange={setMethod} /></div>
      <OtherMethodNote method={method} />
      <Sec title={method === OWN ? 'Three forecasts' : `Three forecasts, using ${methodOf(method).name}`} id="three-h"><Columns d={seen} /></Sec>
      <Sec title="Price and forecast" id="chart-h"><PriceChart detail={seen} /></Sec>

      <div className="scope">
        <p id="scope-l">Explain the forecast for</p>
        <div className="seg" role="group" aria-labelledby="scope-l">{HORIZONS.map(x => <button key={x} type="button" aria-pressed={x === h} onClick={() => setH(x)}>{HORIZON_LABEL[x]}</button>)}</div>
        <p className="quiet">{h === '1w' ? '' : d.sentence?.[h] ?? ''}{h === '1d' ? ' Experimental.' : ''}</p>
      </div>

      <BuySell d={d} h={h} reload={q.reload} />
      <Sec title="What each method says" id="cmp-h"><Compare d={d} h={h} method={method} pick={setMethod} q={tests} /></Sec>
      <Sec title={method === OWN ? 'Earlier forecasts, and what happened' : `Earlier forecasts, and what happened, using ${methodOf(method).name}`} id="past-h"><Past ticker={s.ticker} h={h} method={method} now={seen.forecasts?.find(x => x.horizon === h)} version={version} /></Sec>
      <Sec title={method === OWN ? 'What pushes it up and down' : "What pushes the app's own forecast up and down"} id="wf-h">{f ? <Waterfall f={f} stories={d.stories ?? []} /> : <NA block reason={s.forecast_reason ?? 'No forecast has been made for this timeframe.'} />}</Sec>

      <Sec title="Company quality and value" id="acc-h"><AccountsBlock d={d} sector={cat ?? s.category} /></Sec>

      <Sec title={<Term k="bbb">Bear, base and bull cases</Term>} id="case-h">
        {!c ? <NA block reason="No cases were supplied for this timeframe." /> : (
          <div className="three cases">
            {([['bear', 'Bear case', '1 in 10 chance of ending lower'], ['base', 'Base case', 'Equal chance of higher or lower'], ['bull', 'Bull case', '1 in 10 chance of ending higher']] as const).map(([k, t, n]) => (
              <article key={k}><h3>{t}</h3><p className="pmid num">{isNum(c[k]?.price) ? money(c[k].price!, s.unit) : <NA reason="No price for this case." />}</p><p className="meta">{n}</p><p>{c[k]?.trigger || <NA reason="No news trigger found." />}</p></article>
            ))}
          </div>
        )}
      </Sec>

      <div className="two">
        <Sec title="The strongest objection" id="obj-h" className="objection"><p className="quote">{d.strongest_objection || <NA block reason="None was supplied with this forecast." />}</p>
          {(f?.warnings.length ?? 0) > 0 && <><h3>Warnings</h3><ul className="plain">{f!.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></>}
          {missing.length > 0 && <><h3>Missing factors</h3><ul className="plain">{missing.map(x => <li key={x.key}><strong>{x.label}.</strong> {x.reason ?? 'No reason was given.'}</li>)}</ul></>}
        </Sec>
        <div>
          <Sec title="What would change it" id="wc-h">
            {d.would_change?.length ? <ul className="plain">{d.would_change.map((w, i) => <li key={i}>{w.text}{w.date && <> <span className="meta num">{day(w.date)}</span></>}</li>)}</ul> : <NA block reason="No upcoming events were supplied." />}
          </Sec>
          <Sec title="What changed since the last forecast" id="ch-h">
            {d.changed_since?.length ? <ul className="plain">{d.changed_since.map((w, i) => <li key={i}>{w}</li>)}</ul> : d.changed_since ? <p>No changes were recorded.</p> : <NA block reason="There is no earlier forecast to compare with." />}
          </Sec>
        </div>
      </div>

      <div className="two"><Moves d={d} /><Costs key={s.ticker + String(d.costs?.round_trip_pct)} d={d} f={f} /></div>

      <Sec title="Show the maths" id="maths-h">
        {!f ? <NA block reason="No forecast has been made for this timeframe." /> : (
          <details className="maths"><summary>Open the formulas for {HORIZON_LABEL[h]}, filled in with the actual numbers</summary>
            <ol>{f.maths.map((m, i) => <li key={i}><h3>{m.title}</h3><p className="fx">{m.formula}</p><p className="fx">{m.filled}</p><p className="num">Result: <strong>{isNum(m.result) ? sig(m.result) : m.result ?? 'Not available'}</strong></p></li>)}</ol>
            <p className="quiet">Assumed <Term k="ic">skill (IC)</Term>: {f.ic}. <a href={go({ page: 'about' })}>Which of these numbers are judgements</a></p>
          </details>
        )}
      </Sec>
      <p><a href={go({ page: 'log', ticker: s.ticker })}>See every saved forecast for {s.name}</a></p>
    </article>
  );
}
