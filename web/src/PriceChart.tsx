import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import {
  createChart, LineSeries, LineStyle, ColorType, CrosshairMode,
  type IChartApi, type ISeriesApi, type ISeriesPrimitive, type SeriesAttachedParameter, type Time, type Logical,
} from 'lightweight-charts';
import type { Forecast, Horizon, ShareDetail, Story } from './types';
import { day, HORIZON_LABEL, HORIZONS, isNum, londonDay, money, parse, stamp, unitWords, weekdaysAfter } from './format';
import { NA, StoryLine } from './ui';

export const BLUE = '#1746A2', INK = '#121212', GREY = '#5A5A5A';
export const BAND = { '95': '#E1E9F7', '80': '#B9CCED', '50': '#87A8DF' } as const;
const Q = ['95', '80', '50'] as const;

interface FanPoint { date: string; h: Horizon | null; mid: number; r: Record<'50' | '80' | '95', [number, number]> }

/** Draws the three ranges, the Now divider and the end labels. Only the server's points are used; edges are straight lines between them. */
class Fan implements ISeriesPrimitive<Time> {
  private p: SeriesAttachedParameter<Time> | null = null;
  constructor(private pts: FanPoint[], private now: string, private label: (v: number) => string, private small: boolean, private news: { n: number; date: string; close: number }[]) {}
  attached(p: SeriesAttachedParameter<Time>) { this.p = p; }
  detached() { this.p = null; }
  updateAllViews() { /* coordinates are read at draw time */ }
  autoscaleInfo() {
    if (!this.pts.length) return null;
    const all = this.pts.flatMap(x => x.r['95']);
    return { priceRange: { minValue: Math.min(...all), maxValue: Math.max(...all) } };
  }
  paneViews() {
    return [
      { zOrder: () => 'bottom' as const, renderer: () => ({ draw: (t: any) => t.useMediaCoordinateSpace((s: any) => this.bands(s.context)) }) },
      { zOrder: () => 'top' as const, renderer: () => ({ draw: (t: any) => t.useMediaCoordinateSpace((s: any) => this.text(s.context, s.mediaSize.height)) }) },
    ];
  }
  private x(d: string) { return this.p?.chart.timeScale().timeToCoordinate(d as Time) ?? null; }
  private y(v: number) { return this.p?.series.priceToCoordinate(v) ?? null; }
  private bands(c: CanvasRenderingContext2D) {
    if (!this.pts.length) return;
    const xs = this.pts.map(p => this.x(p.date));
    if (xs.some(x => x === null)) return;
    for (const q of Q) {
      const lo = this.pts.map(p => this.y(p.r[q][0])), hi = this.pts.map(p => this.y(p.r[q][1]));
      if ([...lo, ...hi].some(v => v === null)) return;
      c.beginPath();
      xs.forEach((x, i) => (i ? c.lineTo(x!, hi[i]!) : c.moveTo(x!, hi[i]!)));
      for (let i = xs.length - 1; i >= 0; i--) c.lineTo(xs[i]!, lo[i]!);
      c.closePath();
      c.fillStyle = BAND[q]; c.fill();
      c.strokeStyle = '#fff'; c.lineWidth = 2; c.stroke();
    }
  }
  private text(c: CanvasRenderingContext2D, height: number) {
    const nx = this.x(this.now);
    if (nx !== null) {
      c.strokeStyle = INK; c.lineWidth = 1; c.beginPath(); c.moveTo(Math.round(nx) + 0.5, 0); c.lineTo(Math.round(nx) + 0.5, height); c.stroke();
      c.font = "600 12px 'Libre Franklin Variable', sans-serif"; c.textBaseline = 'top';
      const w = c.measureText('Now').width;
      c.fillStyle = INK; c.fillRect(nx - w - 11, 0, w + 11, 19); c.fillStyle = '#fff'; c.fillText('Now', nx - w - 6, 4);
    }
    // News flags, matching the numbered list under the chart. Close neighbours are stacked upwards.
    let last = -99, level = 0;
    c.font = "600 11px 'Libre Franklin Variable', sans-serif"; c.textAlign = 'center';
    for (const k of this.news.slice().reverse()) {
      const x0 = this.x(k.date), y0 = this.y(k.close);
      if (x0 === null || y0 === null || x0 < 0) continue;
      level = x0 - last < 19 ? (level + 1) % 4 : 0; last = x0;
      const top = Math.max(22, y0 - 34 - level * 20), bx = k.date === this.now ? x0 - 12 : x0;
      c.strokeStyle = GREY; c.lineWidth = 1; c.beginPath(); c.moveTo(bx, top + 17); c.lineTo(x0, y0 - 3); c.stroke();
      c.fillStyle = '#fff'; c.fillRect(bx - 10, top - 1, 20, 19); c.fillStyle = INK; c.fillRect(bx - 9, top, 18, 17);
      c.fillStyle = '#fff'; c.fillText(String(k.n), bx, top + 4);
    }
    c.textAlign = 'left';
    const e = this.pts.at(-1);
    if (!e || this.pts.length < 2) return;
    const x = this.x(e.date);
    if (x === null) return;
    const rows = [
      ...Q.map(q => ({ t: `${q}%`, v: e.r[q][1] })), { t: 'Middle', v: e.mid }, ...[...Q].reverse().map(q => ({ t: `${q}%`, v: e.r[q][0] })),
    ].map(r => ({ ...r, y: this.y(r.v) as number }));
    if (rows.some(r => r.y === null)) return;
    const gap = this.small ? 12 : 14;
    for (let i = 2; i >= 0; i--) rows[i].y = Math.min(rows[i].y, rows[i + 1].y - gap);
    for (let i = 4; i < 7; i++) rows[i].y = Math.max(rows[i].y, rows[i - 1].y + gap);
    c.textBaseline = 'middle';
    rows.forEach((r, i) => {
      c.font = `${i === 3 ? 700 : 500} ${this.small ? 10 : 12}px 'Libre Franklin Variable', sans-serif`;
      c.fillStyle = i === 3 ? BLUE : INK;
      c.fillText(this.small ? this.label(r.v) : `${r.t}  ${this.label(r.v)}`, x + 7, r.y);
    });
  }
}

export interface ChartModel {
  line: { date: string; close: number }[]; fan: FanPoint[]; future: string[]; now: string; fanWhy: string | null;
  news: { n: number; date: string; stories: Story[] }[];
}

export function buildModel(d: ShareDetail): ChartModel | null {
  const line = (d.history ?? []).filter(p => p && isNum(p.close) && p.date).slice().sort((a, b) => (a.date < b.date ? -1 : 1))
    .filter((p, i, a) => i === 0 || p.date !== a[i - 1].date);
  const pt = parse(d.share.price_time);
  // The latest quote is a real price, so it extends the line if it is newer than the last daily close.
  if (isNum(d.share.price) && pt && (!line.length || londonDay(pt) > line.at(-1)!.date)) line.push({ date: londonDay(pt), close: d.share.price });
  if (!line.length) return null;
  const now = line.at(-1)!.date;
  const fs = HORIZONS.map(h => d.forecasts?.find(f => f.horizon === h)).filter((f): f is Forecast => !!f && isNum(f.mid) && !!f.ranges);
  let fan: FanPoint[] = [], fanWhy: string | null = fs.length ? null : 'No forecast has been made for this share yet.';
  let future: string[] = [];
  if (fs.length) {
    const days = weekdaysAfter(now, 45);
    const pts = fs.map(f => ({ date: f.target_date?.slice(0, 10) ?? days[f.h - 1], h: f.horizon, mid: f.mid, r: f.ranges }));
    if (pts.every((p, i) => p.date > (i ? pts[i - 1].date : now)) && pts.at(-1)!.date <= days[44]) {
      const p0 = fs[0].price;
      fan = [{ date: now, h: null, mid: p0, r: { '50': [p0, p0], '80': [p0, p0], '95': [p0, p0] } }, ...pts];
      future = [...new Set([...days.filter(x => x <= pts.at(-1)!.date), ...pts.map(p => p.date)])].sort();
    } else fanWhy = 'The latest forecast is older than the latest price, so it is not drawn here.';
  }
  const by = new Map<string, Story[]>();
  for (const s of d.stories ?? []) {
    const t = parse(s.published_at);
    if (!t) continue;
    const sd = londonDay(t);
    if (sd < line[0].date) continue;
    const at = line.find(p => p.date >= sd)?.date ?? now;
    by.set(at, [...(by.get(at) ?? []), s]);
  }
  const news = [...by].sort((a, b) => (a[0] < b[0] ? 1 : -1)).map(([date, stories], i) => ({ n: i + 1, date, stories }));
  return { line, fan, future, now, fanWhy, news };
}

const SPANS = [['1 month', 21], ['3 months', 63], ['6 months', 126], ['1 year', 252], ['2 years', 520]] as const;

/** The stories behind the numbered flags. */
export function ChartNews({ detail, pick, setPick }: { detail: ShareDetail; pick?: number | null; setPick?: (n: number | null) => void }) {
  const m = useMemo(() => buildModel(detail), [detail]), [all, setAll] = useState(false);
  if (!m) return <NA block reason="No price history has been downloaded for this share yet, so stories cannot be placed on it." />;
  const shown = pick ? m.news.filter(x => x.n === pick) : all ? m.news : m.news.slice(0, 8);
  return (
    <section className="marker-news" aria-labelledby="cn-h">
      <h2 id="cn-h">News on the chart</h2>
      {m.news.length === 0 ? <p className="quiet">No stories with a date fall inside this price history.</p> : (
        <>
          <p className="quiet">Numbers match the flags on the price chart. Each story sits on the trading day it was published, or the next one.</p>
          <ol>{shown.map(x => <li key={x.n}><span className="mk num" aria-label={`Flag ${x.n}`}>{x.n}</span><div><p className="meta num">{day(x.date)}</p><ul>{x.stories.map(s => <StoryLine key={s.id} s={s} />)}</ul></div></li>)}</ol>
          {pick ? <button type="button" className="btn" onClick={() => setPick?.(null)}>Close</button> : m.news.length > 8 && <button type="button" className="btn" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${m.news.length} days with news`}</button>}
        </>
      )}
    </section>
  );
}

export function PriceChart({ detail, compact, newsAt }: { detail: ShareDetail; compact?: boolean; newsAt?: string }) {
  const { share } = detail;
  const m = useMemo(() => buildModel(detail), [detail]);
  const box = useRef<HTMLDivElement>(null), api = useRef<{ chart: IChartApi; line: ISeriesApi<'Line'>; show: (m: ChartModel) => void } | null>(null);
  const latest = useRef(m), shape = m && `${m.line.length} ${m.line[0]?.date} ${m.future.length} ${m.fan.length}`;
  latest.current = m;
  const [span, setSpan] = useState<number>(63);
  const [at, setAt] = useState<string | null>(null);
  const [pick, setPick] = useState<number | null>(null);
  const fmt = (v: number) => money(v, share.unit);

  useEffect(() => {
    const el = box.current;
    if (!m || !el) return;
    let dead = false, chart: IChartApi | null = null, ro: ResizeObserver | null = null;
    const build = () => {
      if (dead) return;
      const small = el.clientWidth < 560;
      chart = createChart(el, {
        autoSize: true,
        layout: { background: { type: ColorType.Solid, color: '#fff' }, textColor: GREY, fontFamily: "'Libre Franklin Variable', sans-serif", fontSize: small ? 11 : 12, attributionLogo: true },
        grid: { vertLines: { visible: false }, horzLines: { color: '#ECECEC' } },
        rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.09, bottom: 0.06 }, entireTextOnly: true, minimumWidth: small ? 50 : 64 },
        timeScale: { borderColor: '#C8C8C8', fixLeftEdge: true, minBarSpacing: 0.3 },
        crosshair: { mode: CrosshairMode.Magnet, vertLine: { color: GREY, style: LineStyle.Solid, labelBackgroundColor: INK }, horzLine: { visible: false, labelVisible: false } },
        handleScroll: { mouseWheel: false, vertTouchDrag: false }, handleScale: { mouseWheel: false },
        localization: { locale: 'en-GB', dateFormat: 'd MMM yyyy', priceFormatter: fmt },
      });
      const line = chart.addSeries(LineSeries, { color: INK, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerRadius: 4 });
      const mid = chart.addSeries(LineSeries, { color: BLUE, lineWidth: 2, lineStyle: LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      let fan: Fan | null = null;
      // Called again for every new price, so the chart moves without being drawn from nothing.
      const show = (m: ChartModel) => {
        line.setData([...m.line.map(p => ({ time: p.date as Time, value: p.close })), ...m.future.map(d => ({ time: d as Time }))]);
        mid.setData(m.fan.map(p => ({ time: p.date as Time, value: p.mid })));
        if (fan) line.detachPrimitive(fan);
        line.attachPrimitive(fan = new Fan(m.fan, m.now, fmt, small, compact ? [] : m.news.map(x => ({ n: x.n, date: x.date, close: m.line.find(p => p.date === x.date)!.close }))));
      };
      show(latest.current!);
      chart.subscribeCrosshairMove(e => setAt(e.time ? String(e.time) : null));
      chart.subscribeClick(e => { const hit = latest.current?.news.find(x => x.date === e.time); if (hit && !compact) setPick(hit.n); });
      api.current = { chart, line, show };
      const fit = () => {
        const m = latest.current!;
        const back = Math.min(compact ? (small ? 21 : 63) : span, m.line.length - 1);
        const bars = back + m.future.length, w = Math.max(200, el.clientWidth - (small ? 56 : 72));
        const pad = m.fan.length ? (small ? 56 : 112) : 12;
        chart!.timeScale().setVisibleLogicalRange({ from: (m.line.length - 1 - back) as Logical, to: (m.line.length - 1 + m.future.length + (bars * pad) / (w - pad)) as Logical });
      };
      fit();
      ro = new ResizeObserver(fit); ro.observe(el);
      el.querySelectorAll('a').forEach(a => { a.rel = 'noopener noreferrer'; });
    };
    // Canvas text needs the local fonts to be ready first.
    Promise.all([document.fonts.load("12px 'Libre Franklin Variable'"), document.fonts.load("600 12px 'Libre Franklin Variable'")]).then(build, build);
    return () => { dead = true; ro?.disconnect(); chart?.remove(); api.current = null; };
    // eslint-disable-next-line
  }, [shape, span, compact, share.unit]);

  useEffect(() => { if (m) api.current?.show(m); }, [m]);

  if (!m) return <NA block reason="No price history has been downloaded for this share yet." />;

  const steps = [...m.line, ...m.fan.slice(1).map(p => ({ date: p.date, close: p.mid }))];
  const key = (e: KeyboardEvent) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    let i = at ? steps.findIndex(s => s.date >= at) : m.line.length - 1;
    if (i < 0) i = steps.length - 1;
    i = Math.max(0, Math.min(steps.length - 1, i + (e.key === 'ArrowRight' ? 1 : -1)));
    api.current?.chart.setCrosshairPosition(steps[i].close, steps[i].date as Time, api.current.line);
    setAt(steps[i].date);
  };
  const past = at ? m.line.find(p => p.date === at) : null, fut = at ? m.fan.find(p => p.h && p.date === at) : null;

  return (
    <figure className={compact ? 'chart compact' : 'chart'}>
      {!compact && (
        <div className="chart-top">
          <div className="seg" role="group" aria-label="Past prices to show">
            {SPANS.map(([l, n]) => <button key={n} type="button" aria-pressed={span === n} onClick={() => setSpan(n)}>{l}</button>)}
          </div>
        </div>
      )}
      <div className="legend">
        <span><i className="k-line" />Past price</span>
        {m.fan.length > 0 && <><span><i className="k-dash" />Middle estimate</span>{(['50', '80', '95'] as const).map(q => <span key={q}><i style={{ background: BAND[q] }} />{q}% range</span>)}</>}
        {!compact && m.news.length > 0 && <span><i className="k-news" />News, numbered</span>}
      </div>
      <p className="readout num" aria-live="polite">
        {past ? <><strong>{day(past.date)}</strong> {fmt(past.close)}</>
          : fut ? <><strong>{day(fut.date)}, {HORIZON_LABEL[fut.h!]} forecast</strong> middle {fmt(fut.mid)}, 80% range {fmt(fut.r['80'][0])} to {fmt(fut.r['80'][1])}</>
          : at ? <><strong>{day(at)}</strong> between calculated points</>
          : isNum(share.price) ? <><strong>Latest</strong> {fmt(share.price)}, {stamp(share.price_time) ?? 'time not given'}{share.stale ? ', stale price' : ''}</> : 'No current price'}
      </p>
      <div ref={box} className="chart-box" tabIndex={0} role="group" onKeyDown={key}
        aria-label={`${share.name} price chart with forecast ranges. Use the left and right arrow keys to read values, or open the table below.`} />
      {m.fanWhy && <p className="notice amber">{m.fanWhy}</p>}
      <figcaption>
        Prices in {unitWords(share.unit)}. {share.delay_label ? `${share.delay_label} prices` : 'Price delay not given'}{share.source ? ` from ${share.source}` : ''}, {stamp(share.price_time, true) ?? 'time not given'}.
        {m.fan.length > 0 && ' Ranges are calculated at 1 day, 1 week and 1 month only; the edges between them are straight lines. '}
        {m.fan.length > 0 && !detail.forecasts?.[0]?.target_date && 'Forecast dates skip weekends but not bank holidays. '}
        Chart by <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">TradingView Lightweight Charts<span className="sr"> (opens in a new tab)</span></a>.
      </figcaption>
      <details>
        <summary>View {compact ? 'this chart' : 'chart'} as a table</summary>
        <div className="scroll" tabIndex={0} role="region" aria-label="Chart data">
          {m.fan.length > 0 && (
            <table className="data">
              <caption>Forecast points</caption>
              <thead><tr><th scope="col">Date</th><th scope="col">Middle</th><th scope="col">50% range</th><th scope="col">80% range</th><th scope="col">95% range</th></tr></thead>
              <tbody>{m.fan.slice(1).map(p => <tr key={p.date}><th scope="row">{day(p.date)}</th><td>{fmt(p.mid)}</td>{(['50', '80', '95'] as const).map(q => <td key={q}>{fmt(p.r[q][0])} to {fmt(p.r[q][1])}</td>)}</tr>)}</tbody>
            </table>
          )}
          <table className="data">
            <caption>Past prices, newest first</caption>
            <thead><tr><th scope="col">Date</th><th scope="col">Price</th></tr></thead>
            <tbody>{m.line.slice(compact ? -63 : 0).reverse().map(p => <tr key={p.date}><th scope="row">{day(p.date)}</th><td>{fmt(p.close)}</td></tr>)}</tbody>
          </table>
        </div>
      </details>
      {!compact && m.news.length > 0 && (pick
        ? <ChartNews detail={detail} pick={pick} setPick={setPick} />
        : <p className="quiet">Select a numbered flag to read its stories{newsAt && <>, or <a href={newsAt}>see them all</a></>}.</p>)}
    </figure>
  );
}
