import { useRef, useState } from 'react';
import type { Forecast, Horizon, MethodsData, PastData, ReplayRow, ShareDetail, StudyRow, Unit } from './types';
import { useApi, type Loaded } from './api';
import { chance, day, HORIZONS, HORIZON_LABEL, isNum, money, plain, stamp } from './format';
import { Change, ErrorBox, Ext, Loading, NA, Outdated, Term } from './ui';
import { BAND, BLUE } from './PriceChart';
import { niceStep, useMedia } from './Trading';
import { GROUPS, METHODS, methodOf, OWN, type Method } from './catalogue';
import { go } from './route';

const pct = (v: number) => `${plain(v * 100, 1)}%`;

export function MethodPicker({ value, onChange }: { value: string; onChange: (k: string) => void }) {
  const m = methodOf(value);
  return (
    <div className="picker">
      <label>Forecasting method<select value={m.key} onChange={e => onChange(e.target.value)}>
        {GROUPS.map(([k, l]) => <optgroup key={k} label={l}>{METHODS.filter(x => x.kind === k).map(x => <option key={x.key} value={x.key}>{x.name}</option>)}</optgroup>)}
      </select></label>
      <p>{m.line} <a href={go({ page: 'lab' })}>How each method works</a></p>
    </div>
  );
}

export const OtherMethodNote = ({ method }: { method: string }) => method === OWN ? null
  : <p className="notice">These figures use <strong>{methodOf(method).name}</strong>. Suggestions, pretend trades and the official log still use the app&rsquo;s own method.</p>;

/** How a range method scored against the app's own, in the later test. Negative means a worse score. */
const against = (study: MethodsData['methods'][number]['study'], own: MethodsData['methods'][number]['study'], h: Horizon) => {
  const a = study[h]?.gain, b = own[h]?.gain;
  return isNum(a) && isNum(b) ? a - b : null;
};
const Against = ({ v }: { v: number | null }) => v === null ? <>Not tested</> : Math.abs(v) < 0.05 ? <>score about the same</> : <>score {plain(Math.abs(v), 1)}% {v < 0 ? 'worse' : 'better'}</>;
const Skill = ({ x }: { x: StudyRow | undefined }) => !x || !isNum(x.ic) ? <>Not tested</> : <>{x.ic >= 0 ? '+' : ''}{plain(x.ic, 3)} <span className="meta">strength {plain(x.t, 1)}</span></>;

export function Compare({ d, h, method, pick, q }: { d: ShareDetail; h: Horizon; method: string; pick: (k: string) => void; q: Loaded<MethodsData> }) {
  const f = d.forecasts?.find(x => x.horizon === h);
  if (!f) return <NA block reason={d.share.forecast_reason ?? 'No forecast has been made for this timeframe.'} />;
  const got = METHODS.map(m => ({ m, v: m.key === OWN ? f : f.by_method?.[m.key] ?? null }));
  const all = got.flatMap(x => x.v ? x.v.ranges['80'] : []), lo = Math.min(...all), hi = Math.max(...all), X = (v: number) => ((v - lo) / (hi - lo || 1)) * 200;
  const tests = new Map(q.data?.methods.map(x => [x.key, x])), own = tests.get(OWN);
  return (
    <>
      <p className="quiet">Select a method to see its figures on this page. The blue bar is its 80% range, the black line is the price now, and all bars share one scale.</p>
      <table className="data compare cards" role="table"><thead role="rowgroup"><tr role="row">{['Method', 'Chance of rising', '80% range', `In our test, ${HORIZON_LABEL[h]}`].map(x => <th key={x} role="columnheader" scope="col">{x}</th>)}<th role="columnheader" scope="col"><span className="sr">Range drawn to scale</span></th></tr></thead>
        <tbody role="rowgroup">{got.map(({ m, v }) => {
          const t = tests.get(m.key);
          return (
            <tr key={m.key} role="row" className={m.key === method ? 'sel' : ''}>
              <th role="rowheader" scope="row"><button type="button" className="link" aria-pressed={m.key === method} onClick={() => pick(m.key)}>{m.name}</button><small>{m.kind === 'own' ? 'Makes the suggestions' : m.kind === 'range' ? 'Changes the range' : 'Changes the direction'}</small></th>
              <td role="cell" data-l="Chance of rising">{v ? chance(v.p_up) : <NA reason={m.none ?? 'Not enough price history.'} />}</td>
              <td role="cell" data-l="80% range">{v ? `${money(v.ranges['80'][0], d.share.unit)} to ${money(v.ranges['80'][1], d.share.unit)}` : '-'}</td>
              <td role="cell" data-l={`In our test, ${HORIZON_LABEL[h]}`}>{m.untestable ? <>No past test<span className="meta">Only its live record counts</span></> : !t || !own ? (q.error ? <NA reason={q.error} /> : 'Loading') : m.key === 'drift' ? 'The yardstick' : m.kind === 'direction' ? <>{t.study[h]?.passes ? 'Passed' : 'Did not pass'}</> : m.kind === 'own' ? <>Held {pct(t.study[h]!.in80!)}</> : <>Held {pct(t.study[h]!.in80!)}<span className="meta"><Against v={against(t.study, own.study, h)} /></span></>}</td>
              <td role="cell">{v && <svg className="dots" viewBox="0 0 200 20" preserveAspectRatio="none" aria-hidden="true"><rect x={X(v.ranges['80'][0])} width={X(v.ranges['80'][1]) - X(v.ranges['80'][0])} y="4" height="12" fill={m.key === method ? BAND['50'] : BAND['80']} /><line x1={X(f.price)} x2={X(f.price)} y1="0" y2="20" stroke="#121212" strokeWidth="1.5" vectorEffect="non-scaling-stroke" /><line x1={X(v.mid)} x2={X(v.mid)} y1="3" y2="17" stroke={BLUE} strokeWidth="2" strokeDasharray="3 2" vectorEffect="non-scaling-stroke" /></svg>}</td>
            </tr>);
        })}</tbody></table>
      <p className="quiet">"Held" is how often the real price ended inside the 80% range between January 2024 and December 2026, across all 51 shares. About 80% is ideal. The score below it, compared with the app&rsquo;s own method, also counts how wide the range was. The methods agree closely, so changing method rarely changes the picture.</p>
    </>
  );
}

function ReplayChart({ rows, unit, name, h }: { rows: ReplayRow[]; unit: Unit; name: string; h: Horizon }) {
  const [at, setAt] = useState<number | null>(null), box = useRef<SVGSVGElement>(null);
  const phone = useMedia('(max-width: 700px)'), W = phone ? 372 : 1200, H = phone ? 260 : 330, L = 74, R = 16, T = 12, B = 30;
  const xs = rows.map(r => Date.parse(r[1])), x0 = xs[0], x1 = xs[xs.length - 1], all = rows.flatMap(r => [r[3], r[4], r[5]]);
  const lo0 = Math.min(...all), hi0 = Math.max(...all), pad = (hi0 - lo0) * 0.06, lo = lo0 - pad, hi = hi0 + pad;
  const step = niceStep(hi - lo), ticks: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ticks.push(v);
  const X = (i: number) => L + ((xs[i] - x0) / (x1 - x0 || 1)) * (W - L - R), Y = (v: number) => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const i = at ?? rows.length - 1, r = rows[i], out = (x: ReplayRow) => x[5] < x[3] || x[5] > x[4], held = rows.filter(x => !out(x)).length;
  const move = (px: number) => {
    const b = box.current!.getBoundingClientRect(), x = ((px - b.left) / b.width) * W;
    setAt(rows.reduce((best, _, k) => Math.abs(X(k) - x) < Math.abs(X(best) - x) ? k : best, 0));
  };
  const pts = (k: 3 | 4 | 5) => rows.map((x, j) => `${X(j).toFixed(1)},${Y(x[k]).toFixed(1)}`);
  return (
    <figure className="replay">
      <p>The real price ended inside the 80% range <strong>{held} times out of {rows.length}</strong> ({pct(held / rows.length)}).{h === '1m' ? ' Neighbouring forecasts overlap, so these are far fewer than that many separate tests.' : ''}</p>
      <div className="legend"><span><i className="k-line" />Real price</span><span><i style={{ background: BAND['80'] }} />80% range set {HORIZON_LABEL[h]} earlier</span><span><i className="k-miss" />Ended outside the range</span></div>
      <p className="readout num" aria-live="polite"><strong>{day(r[1])}</strong> ended at {money(r[5], unit)}. On {day(r[0])} the range was {money(r[3], unit)} to {money(r[4], unit)}, so it was {out(r) ? 'outside' : 'inside'}.</p>
      <div className="scroll-x" tabIndex={0} role="group" aria-label={`${name}: past ranges and real prices. Use the left and right arrow keys to read each one.`}
        onKeyDown={e => { const j = e.key === 'ArrowLeft' ? i - 1 : e.key === 'ArrowRight' ? i + 1 : -1; if (j >= 0 && j < rows.length) { e.preventDefault(); setAt(j); } }}>
        <svg ref={box} viewBox={`0 0 ${W} ${H}`} aria-hidden="true" onPointerMove={e => move(e.clientX)} onPointerLeave={() => setAt(null)}>
          {ticks.map(v => <g key={v}><line x1={L} x2={W - R} y1={Y(v)} y2={Y(v)} stroke="#dcdcdc" /><text x={L - 8} y={Y(v) + 4} textAnchor="end" className="ax">{money(v, unit)}</text></g>)}
          <polygon points={[...pts(4), ...pts(3).reverse()].join(' ')} fill={BAND['80']} />
          <polyline points={pts(5).join(' ')} fill="none" stroke="#121212" strokeWidth="2.5" strokeLinejoin="round" />
          {rows.map((x, j) => out(x) && <circle key={x[1]} cx={X(j)} cy={Y(x[5])} r={phone ? 4 : 5.5} fill="#b3261e" stroke="#fff" strokeWidth="2" />)}
          <line x1={X(i)} x2={X(i)} y1={T} y2={H - B} stroke="#5a5a5a" /><circle cx={X(i)} cy={Y(r[5])} r="4" fill={out(r) ? '#b3261e' : '#121212'} stroke="#fff" strokeWidth="1.5" />
          <text x={L} y={H - 8} className="ax">{day(rows[0][1])}</text><text x={W - R} y={H - 8} textAnchor="end" className="ax">{day(rows[rows.length - 1][1])}</text>
        </svg>
      </div>
      <details><summary>View chart as a table</summary><div className="scroll" tabIndex={0} role="region" aria-label="Past ranges table"><table className="data"><thead><tr>{['Range set on', 'For', '80% range', 'Real price', 'Result'].map(x => <th key={x} scope="col">{x}</th>)}</tr></thead>
        <tbody>{[...rows].reverse().map(x => <tr key={x[1]}><th scope="row">{day(x[0])}</th><td>{day(x[1])}</td><td>{money(x[3], unit)} to {money(x[4], unit)}</td><td>{money(x[5], unit)}</td><td>{out(x) ? 'Outside' : 'Inside'}</td></tr>)}</tbody></table></div></details>
    </figure>
  );
}

const FEW = 6;
export function Past({ ticker, h, method, now, version }: { ticker: string; h: Horizon; method: string; now: Forecast | undefined; version: number }) {
  const q = useApi<PastData>(`/api/past/${encodeURIComponent(ticker)}`, version), [all, setAll] = useState(false);
  const p = q.data, m = methodOf(method);
  if (!p) return q.error ? <ErrorBox what="Earlier forecasts" message={q.error} retry={q.reload} /> : <Loading what="earlier forecasts" />;
  const rows = p.saved.filter(r => r.horizon === h), done = rows.filter(r => r.status === 'scored'), u = p.unit;
  const inside = done.filter(r => { const b = r.by[method]; return b && r.final_price! >= b[1] && r.final_price! <= b[2]; }).length, counted = done.filter(r => r.by[method]).length;
  const rh = h === '1d' ? '1w' : h, replay = p.replay?.[rh]?.[m.kind === 'direction' ? OWN : method];
  return (
    <>
      <Outdated error={q.error} at={q.at} />
      <h3>Forecasts saved at the time, {HORIZON_LABEL[h]}</h3>
      <p className="quiet">{!rows.length ? 'None has been saved yet. The app saves one after each market close, if it is open.'
        : counted ? `${counted} finished. The price ended inside the 80% range for ${inside} of them.` : `None of these has finished yet. The first result is due after the market closes on ${day(rows[rows.length - 1].target_date)}.`} They are never changed afterwards.</p>
      {(rows.length > 0 || now) && <table className="data past cards" role="table"><thead role="rowgroup"><tr role="row">{['Made', 'Price then', 'Chance of rising', '80% range', 'Ends on', 'What happened'].map(x => <th key={x} role="columnheader" scope="col">{x}</th>)}</tr></thead>
        <tbody role="rowgroup">
          {now && <tr role="row" className="now"><th role="rowheader" scope="row">Now</th><td role="cell" data-l="Price now">{money(now.price, u)}</td><td role="cell" data-l="Chance of rising">{chance(now.p_up)}</td><td role="cell" data-l="80% range">{money(now.ranges['80'][0], u)} to {money(now.ranges['80'][1], u)}</td><td role="cell" data-l="Ends on">{day(now.target_date) ?? 'Not given'}</td><td role="cell" data-l="What happened">Still changing</td></tr>}
          {(all ? rows : rows.slice(0, FEW)).map(r => { const b = r.by[method], end = r.final_price; return (
            <tr role="row" key={r.made_at}>
              <th role="rowheader" scope="row">{stamp(r.made_at, true)}</th><td role="cell" data-l="Price then">{money(r.base_price, u)}</td>
              <td role="cell" data-l="Chance of rising">{b ? chance(b[0]) : <NA reason={m.untestable ? 'Claude had nothing for this share then.' : 'This method was not in the app then.'} />}</td><td role="cell" data-l="80% range">{b ? `${money(b[1], u)} to ${money(b[2], u)}` : '-'}</td>
              <td role="cell" data-l="Ends on">{day(r.target_date)}</td>
              <td role="cell" data-l="What happened">{r.status === 'no_price' ? <NA reason={r.reason} /> : isNum(end) ? <><Change v={100 * (end / r.base_price - 1)} /><span className="meta">{money(end, u)}{b ? `, ${end >= b[1] && end <= b[2] ? 'inside' : 'outside'} the range` : ''}</span></> : 'Waiting'}</td>
            </tr>); })}
        </tbody></table>}
      {rows.length > FEW && <button type="button" className="btn" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${rows.length}`}</button>}

      <h3 className="gap">Practice run over the past year, {HORIZON_LABEL[rh]}</h3>
      <p className="quiet"><strong>These were not saved at the time.</strong> The app worked them out afterwards, with models trained only on prices from before the year began. News cannot be replayed, so this tests the range and not the direction.{h === '1d' ? ' The practice run covers 1 week and 1 month only.' : ''}{m.kind === 'direction' ? ` ${m.name} uses the same range as the app's own method, so that is shown.` : ''}</p>
      {!replay?.length ? <NA block reason={p.replay_why ?? 'There is not enough price history for this share.'} /> : <ReplayChart key={rh + method} rows={replay} unit={u} name={m.name} h={rh} />}
    </>
  );
}

const Card = ({ m, x }: { m: Method; x: MethodsData['methods'][number] | undefined }) => (
  <section className="block method" id={`m-${m.key}`} aria-labelledby={`mh-${m.key}`}>
    <h2 id={`mh-${m.key}`}>{m.name}</h2>
    <p className="dek">{m.line}</p>
    <p>{m.how}</p>
    <p className="fx">{m.formula}</p>
    <dl>
      <div><dt>Where it comes from</dt><dd>{m.who}</dd></div>
      <div><dt>Weak point</dt><dd>{m.weak}</dd></div>
      <div><dt>Live record</dt><dd>{x && Object.keys(x.live).length ? HORIZONS.filter(h => x.live[h]).map(h => `${HORIZON_LABEL[h]}: ${x.live[h]!.n} checked over ${x.live[h]!.days} ${x.live[h]!.days === 1 ? 'day' : 'days'}, ${pct(x.live[h]!.in80)} inside the 80% range, chance score ${plain(x.live[h]!.brier, 3)}`).join('. ') : 'No saved forecast from this method has finished yet.'}</dd></div>
    </dl>
    {m.sources.length > 0 && <ul className="plain">{m.sources.map(s => <li key={s.url}><Ext url={s.url}>{s.text}</Ext><span className="meta">Evidence: {s.strength.toLowerCase()}</span></li>)}</ul>}
  </section>
);

export function MethodsPage({ version }: { version: number }) {
  const q = useApi<MethodsData>('/api/methods', version), by = new Map(q.data?.methods.map(x => [x.key, x])), own = by.get(OWN);
  return (
    <>
      <header className="page-head"><h1 tabIndex={-1}>Forecasting methods</h1><p className="sentence">Twelve ways to forecast the same share, side by side. Ten are worked out on this computer, and two use Claude through your own Claude plan. Pick one on the front page or on any share page.</p></header>
      <div className="prose">
        <p className="notice"><strong>These are not the private models of any bank or trading firm.</strong> Firms such as JPMorgan and Jane Street do not publish what they trade with, and they have faster data and lower costs. Apart from the two that use Claude, each method here comes from public research or a document a firm chose to publish.</p>
        <p>Jane Street did once run a public forecasting contest, using data it had disguised. That shows the kind of problem it works on, but not its answers. <Ext url="https://anilkeshwani.github.io/garden/Clippings/Jane-Street-Real-Time-Market-Data-Forecasting--Kaggle">See a saved copy of the contest page</Ext></p>
        <ul className="plain">
          <li><strong>Range methods</strong> judge how far the price may move. This is the part that can be forecast fairly well.</li>
          <li><strong>Direction methods</strong> judge whether it goes up or down. This is close to a coin toss for every method tested. The two Claude methods have no past test.</li>
          <li><strong>The app&rsquo;s own method</strong> makes every suggestion and pretend trade. The others are saved and scored beside it, so a better one can take over later if its live record earns it.</li>
        </ul>
      </div>
      <Outdated error={q.error} at={q.at} />
      {!q.data ? (q.error ? <ErrorBox what="The test results" message={q.error} retry={q.reload} /> : <Loading what="test results" />) : own && (
        <div className="prose">
          <section className="block"><h2>Which range method was best?</h2>
            <div className="scroll" tabIndex={0} role="region" aria-label="Range methods test"><table className="data weights"><caption>How often the 80% range held the real price, January 2024 to December 2026, 51 shares. About 80% is ideal</caption>
              <thead><tr><th scope="col">Method</th>{HORIZONS.map(h => <th key={h} scope="col">{HORIZON_LABEL[h]}</th>)}</tr></thead>
              <tbody>{METHODS.filter(m => m.kind !== 'direction').map(m => <tr key={m.key}><th scope="row"><a href={`#m-${m.key}`} onClick={e => { e.preventDefault(); document.getElementById(`m-${m.key}`)?.scrollIntoView(); }}>{m.name}</a></th>{HORIZONS.map(h => { const s = by.get(m.key)?.study[h]; return <td key={h}>{isNum(s?.in80) ? pct(s.in80) : 'Not tested'}{m.key !== OWN && <span className="meta"><Against v={against(by.get(m.key)!.study, own.study, h)} /></span>}</td>; })}</tr>)}</tbody></table></div>
            <p>The line under each figure compares its full score with the app&rsquo;s own method. That score counts both the width of the range and how far outside the price landed. Averaging all four models scored best at every timeframe, in 2018 to 2023 and again in 2024 to 2026. The lead is small but steady. The comparison rule was fixed before looking at the results.</p>
          </section>
          <section className="block"><h2>Which direction method was best?</h2>
            <div className="scroll" tabIndex={0} role="region" aria-label="Direction methods test"><table className="data weights"><caption>Ranking skill, January 2024 to December 2026. Zero is pure luck, and a strength below 2 could easily be luck</caption>
              <thead><tr><th scope="col">Method</th>{HORIZONS.map(h => <th key={h} scope="col">{HORIZON_LABEL[h]}</th>)}</tr></thead>
              <tbody>{METHODS.filter(m => m.kind === 'direction' && m.key !== 'drift').map(m => <tr key={m.key}><th scope="row">{m.name}</th>{HORIZONS.map(h => <td key={h}>{m.untestable ? 'No past test' : <Skill x={by.get(m.key)?.study[h]} />}</td>)}</tr>)}</tbody></table></div>
            <p>Trend and snap-back did not pass. To pass, a method had to show clear skill in both periods. The only one that did was the app&rsquo;s own mix of price factors, at 1 day, and even that was too small to pay for trading. <a href={go({ page: 'about' })}>See the full test</a></p>
            <p>The two Claude methods cannot be tested on the past, because Claude may remember what prices did. Only their live record counts.</p>
          </section>
          {METHODS.map(m => <Card key={m.key} m={m} x={by.get(m.key)} />)}
          <section className="block"><h2>Adding your own</h2><p>The <a href={go({ page: 'algorithms' })}>Algorithm Lab</a> lets you add an algorithm of your own, test it, run it beside the app and switch it on once it has earned it.</p>
            <p className="quiet"><Term k="brier">Chance score</Term>: lower is better, and always saying 50% scores 0.25. Test source: the research folder of this app. The shares were picked today, so companies that failed are missing and real results may be worse.</p></section>
        </div>
      )}
    </>
  );
}
