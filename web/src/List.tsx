import { useMemo, useState, type ReactNode } from 'react';
import type { Horizon, Overview, ShareRow } from './types';
import type { Loaded } from './api';
import { chance, HORIZONS, HORIZON_LABEL, isNum, money, plain, signedPct, stamp, toSecond } from './format';
import { Change, ErrorBox, Loading, NA, Term, usePersist } from './ui';
import { find, labelNote, labelWord, rangePct, SIGNALS, sym, toggleWatch, watch } from './lib';
import { go, type Route } from './route';

export function PriceNote({ s }: { s: ShareRow }) {
  if (!isNum(s.price)) return null;
  return s.stale
    ? <span className="stale">Stale price, {stamp(s.price_time) ?? 'time not given'}</span>
    : <span className="meta num">{s.delay_label ?? 'Delay not given'}, {(s.delay_label?.startsWith('Live') ? toSecond(s.price_time) : stamp(s.price_time)) ?? 'time not given'}</span>;
}

export function Star({ s, words }: { s: ShareRow; words?: boolean }) {
  const on = watch.use().includes(s.ticker);
  return (
    <button type="button" className={`star ${on ? 'on' : ''} ${words ? 'btn' : ''}`} aria-pressed={on} title={on ? 'Remove from your watchlist' : 'Add to your watchlist'} onClick={() => toggleWatch(s.ticker)}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.2l2.7 5.6 6.1.8-4.5 4.2 1.1 6.1L12 17l-5.4 2.9 1.1-6.1L3.2 9.6l6.1-.8z" /></svg>
      {words ? (on ? 'Watching' : 'Watch') : <span className="sr">Watch {s.name}</span>}
    </button>
  );
}

/** Up to 30 daily closes. Its own scale, so it shows shape and never size. */
export function Spark({ v }: { v: number[] | undefined }) {
  if (!v || v.length < 2) return <span className="meta">No line yet</span>;
  const lo = Math.min(...v), hi = Math.max(...v), X = (i: number) => 2 + (i / (v.length - 1)) * 86, Y = (p: number) => 26 - ((p - lo) / (hi - lo || 1)) * 22;
  return <svg className="spark" viewBox="0 0 92 30" aria-hidden="true"><polyline points={v.map((p, i) => `${X(i).toFixed(1)},${Y(p).toFixed(1)}`).join(' ')} /><circle cx={X(v.length - 1)} cy={Y(v[v.length - 1])} r="2.4" /></svg>;
}

/** The 80% range as a bar around today's price. Every row in a table shares one scale. */
function RangeCell({ s, h, most }: { s: ShareRow; h: Horizon; most: number }) {
  const r = rangePct(s, h), f = s.forecasts?.[h];
  if (!r || !f?.range80) return <NA reason={s.forecast_reason ?? 'No forecast made.'} />;
  const X = (v: number) => 50 + (Math.max(-most, Math.min(most, v)) / most) * 50;
  return (
    <span className="rc">
      <span className="num rc-n">{signedPct(r[0], 1)} to {signedPct(r[1], 1)}</span>
      <span className="rc-bar" aria-hidden="true"><i style={{ left: `${X(r[0])}%`, width: `${X(r[1]) - X(r[0])}%` }} /><b /></span>
      <span className="meta num rc-p">{money(f.range80[0], s.unit)} to {money(f.range80[1], s.unit)}</span>
    </span>
  );
}

export function Signal({ s }: { s: ShareRow }) {
  const g = s.suggestion;
  if (!g) return <NA reason="No suggestion made." />;
  const note = labelNote(g.label), timed = g.horizon && !['No view', 'No clear edge'].includes(g.label);
  return <span className="sig"><strong className={/^Lean|^Buy/.test(g.label) ? '' : 'soft'}>{labelWord(g.label)}</strong>{(note || timed) && <span className="meta">{timed ? HORIZON_LABEL[g.horizon!] : ''}{timed && note ? '. ' : ''}{note ?? ''}</span>}</span>;
}

type Key = 'name' | 'price' | 'today' | 'range' | 'chance' | 'signal';
type Sort = { key: Key; up: boolean };
const value = (s: ShareRow, k: Key, h: Horizon): number | string | null => {
  if (k === 'name') return s.name.toLowerCase();
  if (k === 'price') return s.price;
  if (k === 'today') return s.change_pct;
  if (k === 'chance') return s.forecasts?.[h]?.p_up ?? null;
  if (k === 'signal') return s.suggestion ? -SIGNALS.indexOf(s.suggestion.label) : null;
  const r = rangePct(s, h); return r && r[1] - r[0];
};

export function ShareTable({ rows, h, cats, label, sort, onSort }: { rows: ShareRow[]; h: Horizon; cats: Map<string, string>; label: string; sort?: Sort; onSort?: (k: Key) => void }) {
  const most = Math.max(1, ...rows.flatMap(s => rangePct(s, h)?.map(Math.abs) ?? []));
  const Th = ({ k, children, c }: { k: Key; children: ReactNode; c?: string }) => (
    <th role="columnheader" scope="col" className={c} aria-sort={sort?.key === k ? (sort.up ? 'ascending' : 'descending') : undefined}>
      {onSort ? <button type="button" onClick={() => onSort(k)}>{children}<span aria-hidden="true" className="arrow">{sort?.key === k ? (sort.up ? '▲' : '▼') : ''}</span></button> : children}</th>);
  return (
    <table className="list" role="table" aria-label={label}>
      <thead role="rowgroup"><tr role="row">
        <th role="columnheader" scope="col" className="c-star"><span className="sr">Watchlist</span></th><Th k="name" c="c-name">Share</Th><th role="columnheader" scope="col" className="c-spark">30 days</th>
        <Th k="price">Price</Th><Th k="today">Today</Th><Th k="range" c="c-range">Likely range, {HORIZON_LABEL[h]}</Th><Th k="chance" c="c-chance">Chance of rising</Th><Th k="signal" c="c-sig">Signal</Th></tr></thead>
      <tbody role="rowgroup">{rows.map(s => (
        <tr role="row" key={s.ticker}>
          <td role="cell" className="c-star"><Star s={s} /></td>
          <th role="rowheader" scope="row" className="c-name"><a href={go({ page: 'share', ticker: s.ticker })}>{s.name}</a><span className="meta">{sym(s.ticker)}{cats.get(s.category) ? `, ${cats.get(s.category)}` : ''}</span></th>
          <td role="cell" className="c-spark"><Spark v={s.spark} /></td>
          <td role="cell" className="c-price">{isNum(s.price) ? <span key={s.price} className={s.moved ? 'num flash' : 'num'}>{money(s.price, s.unit)}</span> : <NA reason={s.price_reason ?? 'No price received.'} />}{s.stale && isNum(s.price) && <span className="stale">Stale</span>}</td>
          <td role="cell" className="c-today">{isNum(s.price) ? <Change v={s.change_pct} /> : null}</td>
          <td role="cell" className="c-range"><RangeCell s={s} h={h} most={most} /></td>
          <td role="cell" className="c-chance num">{isNum(s.forecasts?.[h]?.p_up) ? chance(s.forecasts![h]!.p_up!) : ''}</td>
          <td role="cell" className="c-sig"><Signal s={s} /></td>
        </tr>))}</tbody>
    </table>
  );
}

export function Timeframe({ h, set, label = 'Timeframe' }: { h: Horizon; set: (h: Horizon) => void; label?: string }) {
  return <div className="seg" role="group" aria-label={label}>{HORIZONS.map(x => <button key={x} type="button" aria-pressed={x === h} onClick={() => set(x)}>{HORIZON_LABEL[x]}</button>)}</div>;
}
export function useTimeframe(): [Horizon, (h: Horizon) => void] {
  const [v, set] = usePersist('ledger.timeframe', '1w');
  return [HORIZONS.find(x => x === v) ?? '1w', set];
}

const PAGE = 50;
export function SharesPage({ ov, route }: { ov: Loaded<Overview>; route: Route }) {
  const o = ov.data, mine = watch.use(), { cat, show } = route;
  const [text, setText] = useState(''), [h, setH] = useTimeframe(), [sort, setSort] = useState<Sort | undefined>(), [shown, setShown] = useState(PAGE);
  const cats = useMemo(() => new Map((o?.categories ?? []).map(c => [c.key, c.label])), [o]);
  const all = o?.shares ?? [];
  const rows = useMemo(() => {
    const kept = find(all, text).filter(s => (!cat || s.category === cat) && (!show || (show === 'watching' ? mine.includes(s.ticker) : s.suggestion?.label === show)));
    if (!sort) return kept;
    return kept.slice().sort((a, b) => {
      const x = value(a, sort.key, h), y = value(b, sort.key, h);
      if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1;  // missing figures always go last
      return (x < y ? -1 : x > y ? 1 : 0) * (sort.up ? 1 : -1);
    });
  }, [all, text, cat, show, mine, sort, h]);
  const set = (p: Partial<Route>) => { setShown(PAGE); location.hash = go({ page: 'shares', cat, show, ...p }).slice(1); };
  const onSort = (k: Key) => setSort(sort?.key === k ? (sort.up === (k === 'name') ? { key: k, up: !sort.up } : undefined) : { key: k, up: k === 'name' });
  const used = new Set(all.map(s => s.suggestion?.label));
  return (
    <>
      <header className="page-top"><h1 tabIndex={-1}>{cat ? cats.get(cat) ?? 'Shares' : 'Shares'}</h1><Timeframe h={h} set={setH} label="Forecast timeframe" /></header>
      {!o ? (ov.error ? <ErrorBox what="Shares" message={ov.error} retry={ov.reload} /> : <Loading what="shares" />) : (
        <>
          <div className="tools">
            <label className="grow"><span>Find</span><input type="search" value={text} placeholder="Name or ticker" onChange={e => { setText(e.target.value); setShown(PAGE); }} /></label>
            <label><span>Sector</span><select value={cat ?? ''} onChange={e => set({ cat: e.target.value || undefined })}><option value="">All sectors</option>{[...cats].filter(([k]) => all.some(s => s.category === k)).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
            <label><span>Show</span><select value={show ?? ''} onChange={e => set({ show: e.target.value || undefined })}><option value="">Every signal</option><option value="watching">My watchlist</option>{SIGNALS.filter(x => used.has(x) || x === show).map(x => <option key={x} value={x}>{labelWord(x)}</option>)}</select></label>
          </div>
          <p className="quiet" role="status">{rows.length === all.length ? `${all.length} shares` : `${rows.length} of ${all.length} shares`}. The <Term k="range">likely range</Term> is where the price should end about 8 times in 10.</p>
          {rows.length === 0 ? <p className="empty">{show === 'watching' && !mine.length ? 'Your watchlist is empty. Press the star beside any share to add it.' : 'No share matches. Try fewer letters or another sector.'} {(cat || show || text) && <button type="button" className="link" onClick={() => { setText(''); set({ cat: undefined, show: undefined }); }}>Show every share</button>}</p>
            : <ShareTable rows={rows.slice(0, shown)} h={h} cats={cats} label="Shares" sort={sort} onSort={onSort} />}
          {rows.length > shown && <button type="button" className="btn" onClick={() => setShown(shown + PAGE)}>Show {Math.min(PAGE, rows.length - shown)} more of {plain(rows.length, 0)}</button>}
          <p className="quiet foot">"Leaning up" means the signals point up but the expected gain is smaller than the cost of trading. The model has not yet proved any skill, so most shares say "No clear edge".</p>
        </>
      )}
    </>
  );
}
