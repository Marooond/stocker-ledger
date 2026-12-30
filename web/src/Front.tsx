import { Fragment, useMemo, useState } from 'react';
import type { MiniForecast, Overview, ShareDetail, ShareRow, Since, Story } from './types';
import { useApi, type Loaded } from './api';
import { chance, HORIZONS, HORIZON_LABEL, isNum, lean, money, stamp, toSecond } from './format';
import { Change, DirectionMark, ErrorBox, Ext, isBreaking, Loading, NA, Outdated, storyAge, Tabs, Term, publisher, usePersist } from './ui';
import { PriceChart } from './PriceChart';
import { MethodPicker, OtherMethodNote } from './Methods';
import { detailBy, OWN, shareBy } from './catalogue';
import { go, type Route } from './route';

export function PriceNote({ s }: { s: ShareRow }) {
  if (!isNum(s.price)) return null;
  return s.stale
    ? <span className="stale">Stale price, {stamp(s.price_time) ?? 'time not given'}</span>
    : <span className="meta num">{s.delay_label ?? 'Delay not given'}, {(s.delay_label?.startsWith('Live') ? toSecond(s.price_time) : stamp(s.price_time)) ?? 'time not given'}</span>;
}

function Mini({ f, s }: { f: MiniForecast | null | undefined; s: ShareRow }) {
  if (!f || !isNum(f.p_up)) return <NA reason={s.forecast_reason ?? 'No forecast made.'} />;
  return (
    <>
      <span className="num p">{chance(f.p_up)}</span>
      <span className="meta num rng">{f.range80 ? `${money(f.range80[0], s.unit)} to ${money(f.range80[1], s.unit)}` : 'Range not available'}</span>
    </>
  );
}

/** Whether the page is up to date, in one line. */
function LiveLine({ o }: { o: Overview }) {
  const l = o.live;
  if (!l) return null;
  return (
    <>
    {l.price_key === false && <p className="notice amber"><strong>No new prices are arriving.</strong> Share prices come from Alpaca, which needs a free key. Make a <a href="https://docs.alpaca.markets/us/docs/paper-trading" target="_blank" rel="noopener noreferrer">paper only account</a>, which needs only an email address. Then paste the two parts of its key into the file called .env in the app's folder and restart the app.</p>}
    <p className="live-line num"><strong>Up to date?</strong> Latest price {stamp(l.prices_at) ?? 'not received yet'}. News last checked {stamp(l.news_at) ?? 'not yet'}.{' '}
      {l.unread ? `${l.unread} ${l.unread === 1 ? 'story is' : 'stories are'} waiting to be read.` : 'Every story on the list has been read.'}{' '}
      {l.models ? 'Forecast models trained.' : `The better forecast models are not ready because ${l.models_why ?? 'they are still training'}.`}</p>
    </>
  );
}

function SinceLast({ s }: { s: Since }) {
  const moved = s.shares.filter(x => Math.abs(x.change_pct) >= 0.005), label = s.shares.filter(x => x.label_then !== x.label_now);
  return (
    <section className="since" aria-labelledby="since-h">
      <h2 id="since-h" className="sec">Since you last had the app open, {stamp(s.at)}</h2>
      <p>{s.stories === 1 ? '1 news event has' : `${s.stories.toLocaleString('en-GB')} news events have`} arrived.{' '}
        {s.scored ? `${s.scored} ${s.scored === 1 ? 'forecast has' : 'forecasts have'} finished, and the price ended inside the 80% range for ${s.inside} of them.` : 'No saved forecast has finished.'}{' '}
        {moved.length ? <>The biggest price moves were {moved.slice(0, 3).map((x, i, a) => <Fragment key={x.ticker}>{i ? (i === a.length - 1 ? ' and ' : ', ') : ''}<a href={go({ page: 'share', ticker: x.ticker })}>{x.name}</a> <Change v={x.change_pct} dp={1} /></Fragment>)}.</> : 'No price has changed, so the markets have probably been closed.'}</p>
      {label.length > 0 && <p>{label.length === 1 ? 'One suggestion' : `${label.length} suggestions`} changed: {label.slice(0, 4).map(x => `${x.name} from "${x.label_then}" to "${x.label_now}"`).join('; ')}{label.length > 4 ? ', and others in the table' : ''}.</p>}
      {s.shares.length > 0 && <details><summary>See every share, then and now</summary><div className="scroll" tabIndex={0} role="region" aria-label="Every share, then and now">
        <table className="data"><thead><tr>{['Share', 'Price then', 'Price now', 'Change', '1-month chance of rising then', 'Now', 'Suggestion'].map(h => <th key={h} scope="col">{h}</th>)}</tr></thead>
          <tbody>{s.shares.map(x => <tr key={x.ticker}><th scope="row"><a href={go({ page: 'share', ticker: x.ticker })}>{x.name}</a></th><td>{money(x.price_then, x.unit)}</td><td>{money(x.price_now, x.unit)}</td><td><Change v={x.change_pct} /></td>
            <td>{isNum(x.p_then) ? chance(x.p_then) : 'Not saved'}</td><td>{chance(x.p_now)}</td><td>{x.label_then === x.label_now ? x.label_now : `${x.label_then}, now ${x.label_now}`}</td></tr>)}</tbody></table></div></details>}
    </section>
  );
}

function Lead({ share, chosen, version, method }: { share: ShareRow; chosen: boolean; version: number; method: string }) {
  const d = useApi<ShareDetail>(`/api/share/${encodeURIComponent(share.ticker)}`, version);
  const f = share.forecasts?.['1w'];
  const detail = useMemo(() => (d.data && d.data.share.ticker === share.ticker ? detailBy(d.data, method) : null), [d.data, share.ticker, method]);
  return (
    <section className="lead" aria-labelledby="lead-h">
      <p className="kicker">{chosen ? 'Selected share' : 'Lead forecast'}, {share.ticker}</p>
      <h2 id="lead-h"><a href={go({ page: 'share', ticker: share.ticker })}>{share.name}: {f && isNum(f.p_up) ? lean(f.p_up, '1w') : 'no forecast available'}</a></h2>
      <div className="lead-grid">
        <div className="lead-facts">
          <dl>
            <div><dt>Price now</dt><dd className="num">{isNum(share.price) ? money(share.price, share.unit) : <NA reason={share.price_reason ?? 'No price received.'} />}</dd><dd><PriceNote s={share} /></dd></div>
            <div><dt><Term k="chance">Chance of rising</Term>, 1 week</dt><dd className="num big">{f && isNum(f.p_up) ? chance(f.p_up) : <NA reason={share.forecast_reason ?? 'No forecast made.'} />}</dd></div>
            {f && isNum(f.mid) && <div><dt><Term k="mid">Middle estimate</Term></dt><dd className="num">{money(f.mid, share.unit)}</dd></div>}
            {f?.range80 && <div><dt><Term k="range">80% range</Term></dt><dd className="num">{money(f.range80[0], share.unit)} to {money(f.range80[1], share.unit)}</dd></div>}
            {share.suggestion && <div><dt>Practice suggestion</dt><dd><strong>{share.suggestion.label}</strong></dd></div>}
          </dl>
        </div>
        <div className="lead-chart">
          {detail ? <PriceChart detail={detail} compact /> : d.error ? <p className="notice amber">The chart could not be loaded. {d.error}</p> : <Loading what="chart" />}
        </div>
      </div>
      <p className="more"><a href={go({ page: 'share', ticker: share.ticker })}>See the full forecast and how it was worked out</a></p>
    </section>
  );
}

function NewsItem({ s, on, select, names }: { s: Story; on: boolean; select: () => void; names: Map<string, string> }) {
  return (
    <li className={on ? 'story on' : 'story'}>
      {isBreaking(s) && <p className="breaking">Breaking</p>}
      <h3><button type="button" aria-pressed={on} onClick={select}>{s.title}</button></h3>
      {s.summary && <p className="dek">{s.summary}</p>}
      <p className="meta">
        <Ext url={s.url}>Read at {publisher(s)}</Ext>, {storyAge(s)}{s.copies > 1 ? `, ${s.copies} reports of this event` : ''}
      </p>
      <p className="meta"><DirectionMark s={s} /></p>
      {s.tickers.length > 0
        ? <p className="tickers"><span className="sr">Names </span>{s.tickers.map(t => <a key={t} href={go({ page: 'share', ticker: t })} title={names.get(t)}>{t}</a>)}</p>
        : <p className="meta">No tracked share named</p>}
    </li>
  );
}

const PAGE = 20;

export function Front({ ov, route, version }: { ov: Loaded<Overview>; route: Route; version: number }) {
  const [tab, setTab] = useState<'news' | 'forecasts'>('news');
  const [shown, setShown] = useState(PAGE), [all, setAll] = useState(false), [sort, setSort] = useState('group'), [method, setMethod] = usePersist('ledger.method', OWN);
  const { cat, share: sel, story } = route;
  const qs = new URLSearchParams();
  if (cat) qs.set('category', cat);
  if (sel) qs.set('ticker', sel);
  const news = useApi<{ stories: Story[] }>(`/api/news${qs.size ? `?${qs}` : ''}`, version);
  const o = ov.data, shares = useMemo(() => (o?.shares ?? []).map(s => shareBy(s, method)), [o, method]);
  const set = (p: Partial<Route>) => { location.hash = go({ page: 'front', cat, share: sel, story, ...p }).slice(1); };

  const order = o?.categories.map(c => c.key) ?? [], swing = (s: ShareRow) => Math.max(0, ...HORIZONS.map(h => Math.abs((s.forecasts?.[h]?.p_up ?? 0.5) - 0.5)));
  const rows = shares.filter(s => !cat || s.category === cat).sort((a, b) =>
    sort === 'signal' ? swing(b) - swing(a) : sort === 'move' ? Math.abs(b.change_pct ?? 0) - Math.abs(a.change_pct ?? 0) : order.indexOf(a.category) - order.indexOf(b.category));
  const names = new Map((o?.shares ?? []).map(s => [s.ticker, s.name]));
  const picked = shares.find(s => s.ticker === sel) ?? null;
  const lead = picked ?? rows.find(s => s.ticker === o?.lead_ticker) ?? rows.find(s => s.forecasts) ?? rows[0];
  const stories = news.data?.stories ?? [];
  const linked = stories.filter(s => s.scored || (s.tickers.length > 0 && !s.minor)), list = all ? stories : linked, others = stories.length - linked.length;
  const active = stories.find(s => s.id === story);
  const hit = new Set(active?.affects ?? active?.tickers ?? []);
  const catName = o?.categories.find(c => c.key === cat)?.label;

  return (
    <>
      <h1 className="sr">{catName ?? 'Top stories'}: news and forecasts</h1>
      {o && !cat && !sel && o.since && <SinceLast s={o.since} />}
      {o && <LiveLine o={o} />}
      <div className="phone-tabs">
        <Tabs label="Front page sections" panel="front" value={tab} onChange={setTab} items={[{ key: 'news', label: 'News' }, { key: 'forecasts', label: 'Forecasts' }]} />
      </div>
      <div className="front" id="front" data-tab={tab}>
        <section className="news" aria-labelledby="news-h">
          <h2 id="news-h" className="sec">{catName ? `${catName} news` : 'Latest news'}</h2>
          {picked && <p className="filter">Showing news for <strong>{picked.name}</strong>. <button type="button" className="link" onClick={() => set({ share: undefined })}>Show all shares</button></p>}
          <Outdated error={news.error} at={news.at} />
          {!news.data ? (news.error ? <ErrorBox what="News" message={news.error} retry={news.reload} /> : <Loading what="news" />)
            : stories.length === 0 ? <p className="quiet">No stories{picked ? ` about ${picked.name}` : ''}{catName ? ` in ${catName}` : ''} have been collected yet. Check the <a href={go({ page: 'sources' })}>sources page</a> to see whether every source is working.</p>
            : <><p className="quiet hint">Select a headline to highlight the shares it affects.</p>
              <ul className={news.busy ? 'stories busy' : 'stories'}>{list.slice(0, shown).map(s => <NewsItem key={s.id} s={s} names={names} on={s.id === story} select={() => set({ story: s.id === story ? undefined : s.id })} />)}</ul>
              {list.length > shown ? <button type="button" className="btn" onClick={() => setShown(shown + PAGE)}>Show more news</button>
                : !all && others > 0 && <button type="button" className="btn" onClick={() => { setAll(true); setShown(shown + PAGE); }}>Show {others} smaller {others === 1 ? 'story' : 'stories'} with no score</button>}</>}
        </section>
        <div className="fc">
          {!o ? (ov.error ? <ErrorBox what="Forecasts" message={ov.error} retry={ov.reload} /> : <Loading what="forecasts" />) : (
            <>
              <MethodPicker value={method} onChange={setMethod} />
              <OtherMethodNote method={method} />
              {lead && <Lead key={lead.ticker} share={lead} chosen={!!picked} version={version} method={method} />}
              <section aria-labelledby="tbl-h">
                <h2 id="tbl-h" className="sec">{catName ? `${catName} shares` : 'All shares'}</h2>
                <p className="quiet" aria-live="polite">
                  {active ? <><strong>{hit.size ? `This story affects ${[...hit].map(t => names.get(t) ?? t).join(', ')}.` : 'This story affects no single tracked share.'}</strong> <button type="button" className="link" onClick={() => set({ story: undefined })}>Clear</button></>
                    : 'Select a share to show only its news. Forecast columns give the chance of rising, with the 80% range below.'}
                </p>
                {rows.length > 0 && rows.every(s => s.suggestion?.label === 'No view') && <p className="notice amber">There are no suggestions right now. {rows[0].suggestion?.reason} <a href={go({ page: 'sources' })}>See what is missing</a></p>}
                {rows.length > 1 && <label className="sort">Show first<select value={sort} onChange={e => setSort(e.target.value)}>
                  <option value="group">{cat ? 'Usual order' : 'By sector'}</option><option value="signal">Furthest from 50%</option><option value="move">Biggest move today</option></select></label>}
                {rows.length === 0 ? <p className="quiet">No shares in this category.</p> : (
                  <table className="shares cards" role="table">
                    <thead role="rowgroup"><tr role="row">
                      <th role="columnheader" scope="col">Share</th><th role="columnheader" scope="col">Price</th><th role="columnheader" scope="col">Today</th>
                      {HORIZONS.map(h => <th role="columnheader" key={h} scope="col">{HORIZON_LABEL[h]}{h === '1d' && <small> <Term k="experimental">Experimental</Term></small>}</th>)}
                      <th role="columnheader" scope="col">Suggestion</th>
                    </tr></thead>
                    <tbody role="rowgroup">{rows.map((s, i) => (
                      <Fragment key={s.ticker}>
                      {!cat && sort === 'group' && s.category !== rows[i - 1]?.category && <tr role="row" className="group"><th role="rowheader" scope="rowgroup" colSpan={7}>{o.categories.find(c => c.key === s.category)?.label ?? s.category}</th></tr>}
                      <tr role="row" className={`${hit.has(s.ticker) ? 'hit' : ''} ${s.ticker === sel ? 'sel' : ''}`}>
                        <th role="rowheader" scope="row">
                          <button type="button" className="pick" aria-pressed={s.ticker === sel} onClick={() => set({ share: s.ticker === sel ? undefined : s.ticker, story: undefined })}>{s.name}</button>
                          <span className="meta">{s.ticker}, {s.market} <a className="open" href={go({ page: 'share', ticker: s.ticker })}>Full forecast<span className="sr"> for {s.name}</span></a>{hit.has(s.ticker) && <b className="tag">In this story</b>}</span>
                        </th>
                        <td role="cell" data-l="Price">{isNum(s.price) ? <span key={s.price} className={s.moved ? 'num tick' : 'num'}>{money(s.price, s.unit)}</span> : <NA reason={s.price_reason ?? 'No price received.'} />}{s.stale && <PriceNote s={s} />}</td>
                        <td role="cell" data-l="Today"><Change v={s.change_pct} /></td>
                        {HORIZONS.map(h => <td role="cell" key={h} data-l={h === '1d' ? '1 day, experimental' : HORIZON_LABEL[h]}><Mini f={s.forecasts?.[h]} s={s} /></td>)}
                        <td role="cell" data-l="Suggestion">{s.suggestion ? <><strong className="sug">{s.suggestion.label}</strong>{s.suggestion.horizon && s.suggestion.label !== 'No view' && <span className="meta">{HORIZON_LABEL[s.suggestion.horizon]} view{s.suggestion.confidence && s.suggestion.confidence !== 'None' ? `, confidence ${s.suggestion.confidence.toLowerCase()}` : ''}</span>}</> : <NA reason="No suggestion made." />}</td>
                      </tr></Fragment>))}</tbody>
                  </table>
                )}
                <p className="quiet">Suggestions are for practice only. Most will say "No clear edge" or "Lean", because the model has not yet proved any skill.</p>
              </section>
            </>
          )}
        </div>
      </div>
    </>
  );
}
