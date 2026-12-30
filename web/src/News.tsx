import { useMemo, useState } from 'react';
import type { Overview, ShareRow, Story } from './types';
import { useApi } from './api';
import { isNum } from './format';
import { Change, DirectionMark, ErrorBox, Ext, isBreaking, Loading, Outdated, publisher, storyAge } from './ui';
import { go, type Route } from './route';

/** Scored stories change a forecast, so they come first. Newest first inside each group is the order the app already sends. */
export const counts = (s: Story) => s.scored && isNum(s.direction);

export function NewsItem({ s, shares, lead }: { s: Story; shares: Map<string, ShareRow>; lead?: boolean }) {
  const named = [...new Set([...s.tickers, ...(s.affects ?? [])])], few = named.slice(0, 4);
  return (
    <li className={lead ? 'story lead-story' : 'story'}>
      {isBreaking(s) && <p className="breaking">Breaking</p>}
      <h3><Ext url={s.url}>{s.title}</Ext></h3>
      {s.summary && <p className="dek">{s.summary}</p>}
      <p className="meta">{publisher(s)}, {storyAge(s)}{s.copies > 1 ? `, ${s.copies} reports` : ''}. <DirectionMark s={s} /></p>
      {few.length > 0 && <p className="tickers"><span className="sr">Names </span>{few.map(t => { const x = shares.get(t); return <a key={t} href={go({ page: 'share', ticker: t })}>{x?.name ?? t}{isNum(x?.change_pct) && <Change v={x.change_pct} dp={1} />}</a>; })}{named.length > few.length && <span className="meta">and {named.length - few.length} more</span>}</p>}
    </li>
  );
}

const PAGE = 24;
export function NewsPage({ ov, route, version }: { ov: Overview | null; route: Route; version: number }) {
  const { cat, show } = route, everything = show === 'all';
  const q = useApi<{ stories: Story[] }>(`/api/news${cat ? `?category=${encodeURIComponent(cat)}` : ''}`, version);
  const [shown, setShown] = useState(PAGE);
  const shares = useMemo(() => new Map((ov?.shares ?? []).map(s => [s.ticker, s])), [ov]);
  const all = q.data?.stories ?? [], scored = all.filter(counts), list = everything ? all : scored;
  const cats = ov?.categories.filter(c => c.key && !['top', 'all'].includes(c.key)) ?? [];
  const to = (p: Partial<Route>) => go({ page: 'news', cat, show, ...p });
  return (
    <>
      <header className="page-top"><h1 tabIndex={-1}>News</h1>
        <div className="seg" role="group" aria-label="Stories to show">{([[undefined, 'Counts in a forecast'], ['all', 'Everything']] as const).map(([k, l]) => <button key={l} type="button" aria-pressed={show === k} onClick={() => { setShown(PAGE); location.hash = to({ show: k }).slice(1); }}>{l}</button>)}</div></header>
      <nav className="chips" aria-label="Sectors"><a href={to({ cat: undefined })} aria-current={!cat ? 'page' : undefined}>All sectors</a>{cats.map(c => <a key={c.key} href={to({ cat: c.key })} aria-current={cat === c.key ? 'page' : undefined}>{c.label}</a>)}</nav>
      <Outdated error={q.error} at={q.at} />
      {!q.data ? (q.error ? <ErrorBox what="News" message={q.error} retry={q.reload} /> : <Loading what="news" />)
        : !list.length ? <p className="empty">{all.length ? `None of the ${all.length} stories here changes a forecast.` : 'No stories here have been collected yet.'} {all.length ? <a href={to({ show: 'all' })}>Show everything</a> : <a href={go({ page: 'sources' })}>Check the sources</a>}</p>
        : <>
          <ul className={q.busy ? 'stories grid busy' : 'stories grid'}>{list.slice(0, shown).map(s => <NewsItem key={s.id} s={s} shares={shares} />)}</ul>
          {list.length > shown && <button type="button" className="btn" onClick={() => setShown(shown + PAGE)}>Show more news</button>}
          {!everything && all.length > scored.length && list.length <= shown && <p className="quiet foot">{all.length - scored.length} other {all.length - scored.length === 1 ? 'story does' : 'stories do'} not change any forecast. <a href={to({ show: 'all' })}>Show everything</a></p>}
        </>}
    </>
  );
}
