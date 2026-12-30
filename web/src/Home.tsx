import { Fragment, useMemo } from 'react';
import type { Overview, PortfolioData, ShareRow, Since, Story } from './types';
import { useApi, type Loaded } from './api';
import { chance, day, isNum, money, pounds, signedPct, stamp } from './format';
import { Change, ErrorBox, Loading, Outdated } from './ui';
import { labelWord, SIGNALS, sym, watch } from './lib';
import { ShareTable, Spark, Timeframe, useTimeframe } from './List';
import { counts, NewsItem } from './News';
import { go } from './route';

/** Whether the page is up to date, in one line. */
function LiveLine({ o }: { o: Overview }) {
  const l = o.live;
  if (!l) return null;
  return (
    <p className="live-line num"><strong>Up to date?</strong> Latest price {stamp(l.prices_at) ?? 'not received yet'}. News last checked {stamp(l.news_at) ?? 'not yet'}.{' '}
      {l.unread ? `${l.unread} ${l.unread === 1 ? 'story is' : 'stories are'} waiting to be read.` : 'Every story on the list has been read.'}{' '}
      {l.models ? 'Forecast models trained.' : `The better forecast models are not ready because ${l.models_why ?? 'they are still training'}.`} <a href={go({ page: 'sources' })}>See the sources</a></p>
  );
}

function SinceLast({ s, gap }: { s: Since; gap?: number }) {
  const moved = s.shares.filter(x => Math.abs(x.change_pct) >= 0.005), label = s.shares.filter(x => x.label_then !== x.label_now);
  return (
    <section className="since" aria-labelledby="since-h">
      <h2 id="since-h" className="sec">Since you last had the app open, {stamp(s.at)}{gap && gap >= 1 ? `. It was closed for ${Math.round(gap)} ${Math.round(gap) === 1 ? 'hour' : 'hours'}` : ''}</h2>
      <p>{moved.length ? <>Biggest price moves: {moved.slice(0, 3).map((x, i) => <Fragment key={x.ticker}>{i ? ', ' : ''}<a href={go({ page: 'share', ticker: x.ticker })}>{x.name}</a> <Change v={x.change_pct} dp={1} /></Fragment>)}. </> : 'No price has changed, so the markets have probably been closed. '}
        {s.scored ? `${s.scored} ${s.scored === 1 ? 'forecast' : 'forecasts'} finished, and the price ended inside the 80% range for ${s.inside} of them. ` : ''}
        {s.stories.toLocaleString('en-GB')} news {s.stories === 1 ? 'event' : 'events'} arrived.
        {label.length > 0 && ` ${label.length === 1 ? 'One signal' : `${label.length} signals`} changed.`}</p>
      {s.shares.length > 0 && <details><summary>See every share, then and now</summary><div className="scroll" tabIndex={0} role="region" aria-label="Every share, then and now">
        <table className="data"><thead><tr>{['Share', 'Price then', 'Price now', 'Change', '1-month chance of rising then', 'Now', 'Signal'].map(h => <th key={h} scope="col">{h}</th>)}</tr></thead>
          <tbody>{s.shares.map(x => <tr key={x.ticker}><th scope="row"><a href={go({ page: 'share', ticker: x.ticker })}>{x.name}</a></th><td>{money(x.price_then, x.unit)}</td><td>{money(x.price_now, x.unit)}</td><td><Change v={x.change_pct} /></td>
            <td>{isNum(x.p_then) ? chance(x.p_then) : 'Not saved'}</td><td>{chance(x.p_now)}</td><td>{x.label_then === x.label_now ? labelWord(x.label_now) : `${labelWord(x.label_then)}, now ${labelWord(x.label_now)}`}</td></tr>)}</tbody></table></div></details>}
    </section>
  );
}

function Money({ version }: { version: number }) {
  const q = useApi<PortfolioData>('/api/portfolio', version), p = q.data;
  if (!p) return q.error ? <p className="notice amber">The portfolio could not be loaded. {q.error}</p> : <Loading what="portfolio" />;
  const last = p.history[p.history.length - 1], gap = last && isNum(last.tracker) ? last.portfolio - last.tracker : null;
  return (
    <section className="purse" aria-labelledby="purse-h">
      <div><h2 id="purse-h" className="sec">Pretend portfolio</h2><p className="purse-n num">{pounds(p.equity)}</p></div>
      <dl>
        <div><dt>Gain or loss</dt><dd className={p.gain > 0.004 ? 'up num' : p.gain < -0.004 ? 'down num' : 'num'}>{p.gain > 0.004 ? '▲ ' : p.gain < -0.004 ? '▼ ' : ''}{pounds(Math.abs(p.gain))} <small>{signedPct(p.gain_pct)}</small></dd></div>
        <div><dt>Against the market</dt><dd className="num">{gap === null ? <small>Starts after your first trade</small> : <>{pounds(Math.abs(gap))} <small>{gap >= 0 ? 'ahead' : 'behind'}, {day(last.date)}</small></>}</dd></div>
        <div><dt>Holding</dt><dd className="num">{p.holdings.length} {p.holdings.length === 1 ? 'share' : 'shares'} <small>{pounds(p.cash)} in cash</small></dd></div>
      </dl>
      <a className="btn" href={go({ page: 'portfolio' })}>Open portfolio</a>
    </section>
  );
}

function Movers({ title, rows }: { title: string; rows: ShareRow[] }) {
  return (
    <div><h3>{title}</h3>
      {!rows.length ? <p className="quiet">None today.</p> : <ul className="movers">{rows.map(s => <li key={s.ticker}><a href={go({ page: 'share', ticker: s.ticker })}><span><strong>{s.name}</strong><span className="meta">{sym(s.ticker)}</span></span><Spark v={s.spark} /><span className="num mv">{money(s.price!, s.unit)}<Change v={s.change_pct} /></span></a></li>)}</ul>}
    </div>
  );
}

export function Home({ ov, version, search }: { ov: Loaded<Overview>; version: number; search: () => void }) {
  const o = ov.data, mine = watch.use(), [h, setH] = useTimeframe();
  const news = useApi<{ stories: Story[] }>('/api/news', version);
  const by = useMemo(() => new Map((o?.shares ?? []).map(s => [s.ticker, s])), [o]), cats = useMemo(() => new Map((o?.categories ?? []).map(c => [c.key, c.label])), [o]);
  const all = news.data?.stories ?? [], scored = all.filter(counts), stories = (scored.length ? scored : all).slice(0, 6);
  if (!o) return <><h1 className="sr">Home</h1>{ov.error ? <ErrorBox what="The home page" message={ov.error} retry={ov.reload} /> : <Loading what="shares and forecasts" />}</>;
  const watched = mine.flatMap(t => by.get(t) ?? []), fresh = o.shares.filter(s => isNum(s.price) && !s.stale && isNum(s.change_pct));
  const up = fresh.filter(s => s.change_pct! > 0).sort((a, b) => b.change_pct! - a.change_pct!).slice(0, 5), down = fresh.filter(s => s.change_pct! < 0).sort((a, b) => a.change_pct! - b.change_pct!).slice(0, 5);
  const tally = SIGNALS.map(l => [l, o.shares.filter(s => s.suggestion?.label === l).length] as const).filter(([l, n]) => n || l === 'Buy');
  const blocked = o.shares.length > 0 && o.shares.every(s => s.suggestion?.label === 'No view') ? o.shares[0].suggestion?.reason : null;
  return (
    <>
      <h1 className="sr">Home</h1>
      {o.since && <SinceLast s={o.since} gap={o.offline_gap?.hours} />}
      {o.live?.price_key === false && <p className="notice amber"><strong>No new prices are arriving.</strong> Share prices come from Alpaca, which needs a free key. Make a <a href="https://docs.alpaca.markets/us/docs/paper-trading" target="_blank" rel="noopener noreferrer">paper only account</a>, which needs only an email address. Then paste the two parts of its key into the file called .env in the app's folder and restart the app.</p>}
      {blocked && o.live?.price_key !== false && <p className="notice amber">There are no signals right now. {blocked} <a href={go({ page: 'sources' })}>See what is missing</a></p>}
      <div className="home">
        <div className="home-main">
          <Money version={version} />
          <section aria-labelledby="watch-h" className="block">
            <div className="block-top"><h2 id="watch-h">Your watchlist</h2>{watched.length > 0 && <Timeframe h={h} set={setH} label="Forecast timeframe" />}</div>
            {watched.length ? <><ShareTable rows={watched.slice(0, 12)} h={h} cats={cats} label="Your watchlist" />{watched.length > 12 && <p className="more"><a href={go({ page: 'shares', show: 'watching' })}>See all {watched.length}</a></p>}</>
              : <div className="empty"><p>Nothing here yet. Press the star beside any share, and it will wait for you on this page.</p><p><button type="button" className="btn" onClick={search}>Find a share</button> <a className="btn" href={go({ page: 'shares' })}>See all {o.shares.length}</a></p></div>}
          </section>
          <section aria-labelledby="sig-h" className="block">
            <h2 id="sig-h">Signals today</h2>
            <ul className="tally">{tally.map(([l, n]) => <li key={l}><a href={go({ page: 'shares', show: l })} aria-label={`${labelWord(l)}: ${n}`}><strong className="num">{n}</strong><span>{labelWord(l)}</span></a></li>)}</ul>
            <p className="quiet">With this many shares, a few will look strong by luck alone. The app has not yet shown that its signals work. <a href={go({ page: 'record' })}>See the track record</a></p>
          </section>
          <section aria-labelledby="mov-h" className="block"><h2 id="mov-h">Biggest moves today</h2><div className="two"><Movers title="Up" rows={up} /><Movers title="Down" rows={down} /></div></section>
        </div>
        <section className="home-news" aria-labelledby="news-h">
          <div className="block-top"><h2 id="news-h">News that counts</h2><a href={go({ page: 'news' })}>All news</a></div>
          <Outdated error={news.error} at={news.at} />
          {!news.data ? (news.error ? <ErrorBox what="News" message={news.error} retry={news.reload} /> : <Loading what="news" />)
            : !stories.length ? <p className="quiet">No stories have been collected yet. <a href={go({ page: 'sources' })}>Check the sources</a></p>
            : <>{!scored.length && <p className="quiet">No story so far changes a forecast, so these are the newest ones.</p>}<ul className="stories">{stories.map((s, i) => <NewsItem key={s.id} s={s} shares={by} lead={!i} />)}</ul></>}
        </section>
      </div>
      <LiveLine o={o} />
    </>
  );
}
