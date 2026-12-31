import { useEffect, useMemo, useRef, useState } from 'react';
import type { Overview } from './types';
import { DEMO, refreshAll, useApi, useLive, withQuote } from './api';
import { HORIZON_LABEL, mastDate, plain } from './format';
import { Boundary, Change, Outdated } from './ui';
import { go, useRoute, type Page } from './route';
import { Home } from './Home';
import { SharesPage } from './List';
import { NewsPage } from './News';
import { PLACES, Search } from './Search';
import { SharePage } from './Share';
import { AboutPage, LogPage, SourcesPage } from './Pages';
import { MethodsPage } from './Methods';
import { ClaudePage } from './Claude';
import { AlgorithmsPage } from './Algorithms';
import { AlertsPage, PortfolioPage, RecordPage } from './Trading';

type Item = { page: Page; label: string; icon: string };
const MAIN: Item[] = [
  { page: 'front', label: 'Home', icon: 'M4 11l8-7 8 7v9h-6v-6h-4v6H4z' }, { page: 'shares', label: 'Shares', icon: 'M4 19V9m5 10V5m5 14v-7m5 7V8' }, { page: 'news', label: 'News', icon: 'M4 5h13v14H4zM17 9h3v10h-3M7 9h7M7 12h7M7 15h4' },
  { page: 'portfolio', label: 'Portfolio', icon: 'M4 8h16v11H4zM9 8V5h6v3M4 13h16' }, { page: 'more', label: 'More', icon: 'M5 7h14M5 12h14M5 17h14' }];
const TITLES: Record<Page, string> = { front: '', shares: 'Shares', news: 'News', more: 'More', share: '', portfolio: 'My portfolio', ...Object.fromEntries(PLACES.map(p => [p.page, p.title])) } as Record<Page, string>;
const IN_MORE = new Set<Page>(['more', 'alerts', ...PLACES.map(p => p.page)]);
const Icon = ({ d }: { d: string }) => <svg viewBox="0 0 24 24" aria-hidden="true"><path d={d} /></svg>;
const MAG = 'M10.5 4a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13zM15.5 15.5L20 20';

export function App() {
  const route = useRoute(), { version, live, quotes } = useLive();
  const got = useApi<Overview>('/api/overview', version);
  const o = useMemo(() => {
    const d = got.data;
    if (!d) return d;
    const shares = d.shares.map(s => withQuote(s, quotes[s.ticker]));
    const newest = shares.reduce<string | null>((a, s) => (s.moved && s.price_time && (!a || s.price_time > a) ? s.price_time : a), d.live?.prices_at ?? null);
    return { ...d, shares, indices: d.indices.map(i => withQuote(i, quotes[i.id])), live: d.live && { ...d.live, prices_at: newest } };
  }, [got.data, quotes]);
  const ov = { ...got, data: o };
  const main = useRef<HTMLElement>(null), first = useRef(true);
  const [msg, setMsg] = useState(''), [finding, setFinding] = useState(false);
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick(x => x + 1), 60000); return () => clearInterval(t); }, []);

  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null, typing = !!t?.closest?.('input, textarea, select, [contenteditable]');
      if ((e.key === '/' && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) || (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey))) { e.preventDefault(); setFinding(true); }
    };
    window.addEventListener('keydown', f);
    return () => window.removeEventListener('keydown', f);
  }, []);
  useEffect(() => { if (!msg || msg === 'Asking for new data...') return; const t = setTimeout(() => setMsg(''), 8000); return () => clearTimeout(t); }, [msg]);

  const place = `${route.page}/${route.page === 'share' ? route.ticker : route.page === 'algorithms' ? `${route.name ?? ''} ${route.version ?? ''}` : ''}`;
  useEffect(() => {
    const t = route.page === 'share' ? o?.shares.find(s => s.ticker === route.ticker)?.name ?? route.ticker : TITLES[route.page];
    document.title = `${DEMO ? 'DEMO: ' : ''}${t ? `${t} | ` : ''}The Stocker Ledger`;
  }, [place, !!o]);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    window.scrollTo(0, 0); main.current?.focus({ preventScroll: true });
  }, [place]);

  const refresh = async () => {
    setMsg('Asking for new data...');
    try { const r = await refreshAll(); setMsg(DEMO ? 'Demo mode: nothing to refresh.' : r.asked === false ? 'Every source was asked less than a minute ago. Try again shortly.' : 'Asking every price and news source now. The page updates by itself as answers arrive.'); }
    catch (e) { setMsg(e instanceof Error ? e.message : 'Refresh failed.'); }
  };
  const liveText = { demo: 'Demo mode', on: 'Live updates on', off: 'Live updates off, trying again', connecting: 'Connecting' }[live];
  const cats = o?.categories.filter(c => c.key && !['top', 'all'].includes(c.key)) ?? [];
  const here = (p: Page) => p === 'more' ? IN_MORE.has(route.page) : p === 'shares' ? route.page === 'shares' || route.page === 'share' : route.page === p;

  return (
    <>
      <a className="skip" href="#main" onClick={e => { e.preventDefault(); main.current?.focus(); }}>Skip to main content</a>
      {DEMO && <div className="demo" role="note"><strong>DEMO</strong><span>Every company, price, story and forecast on this page is made up.</span></div>}
      <header className="bar-top">
        <div className="bar-in">
          <a className={route.page === 'front' ? 'name on-front' : 'name'} href="#/">The Stocker Ledger</a>{route.page === 'front' && <p className="date">{mastDate(o?.now ?? null)}</p>}
          <nav className="nav" aria-label="Main">{MAIN.map(m => <a key={m.page} href={go({ page: m.page })} aria-current={here(m.page) ? 'page' : undefined}><Icon d={m.icon} /><span>{m.label}</span></a>)}</nav>
          <button type="button" className="find" onClick={() => setFinding(true)}><Icon d={MAG} /><span>Search shares</span><kbd aria-hidden="true">/</kbd></button>
          <a className="bell" href={go({ page: 'alerts' })} aria-current={route.page === 'alerts' ? 'page' : undefined}><Icon d="M6 17V11a6 6 0 0 1 12 0v6l1.5 2h-15zM10 21h4" /><span className="sr">Alerts</span>{o?.unseen_alerts ? <strong className="count">{o.unseen_alerts > 99 ? '99+' : o.unseen_alerts}<span className="sr"> new</span></strong> : null}</a>
        </div>
      </header>
      <div className={route.page === 'front' ? 'edition front-edition' : 'edition'}>
        {route.page === 'front' && <p className="title" aria-hidden="true">The Stocker Ledger</p>}
        <div className="edition-row">
          <ul className="idx" aria-label="Index moves today">
            {(o?.indices ?? []).map(i => <li key={i.id}><span>{i.name.replace(/ \(.*\)$/, '')}</span> <Change v={i.change_pct} reason={i.reason ?? 'No price received.'} />{i.stale && <span className="stale"> Stale</span>}</li>)}
            {!o && <li className="meta">{ov.error ? 'Index moves not available' : 'Loading index moves'}</li>}
          </ul>
          <p className="live"><span className={`live-status is-${live}`}>{liveText}</span><button type="button" className="link" onClick={refresh}>Get new data</button></p>
        </div>
      </div>
      <p className={msg ? 'toast' : 'sr'} role="status">{msg}</p>
      <Search shares={o?.shares ?? []} open={finding} close={() => setFinding(false)} />
      <main ref={main} id="main" tabIndex={-1}>
        {o?.offline_gap && route.page === 'front' && !o.since && <p className="notice">The app was closed for {plain(o.offline_gap.hours, o.offline_gap.hours % 1 ? 1 : 0)} hours. No forecasts were made in that time.</p>}
        {(o?.record_warnings?.length ?? 0) > 0 && <p className="notice red" role="alert">The {o!.record_warnings!.map(h => HORIZON_LABEL[h]).join(' and ')} forecasts have done worse than simple guesses, so Buy labels there are paused. <a href={go({ page: 'record' })}>See the track record</a></p>}
        <Outdated error={ov.error} at={ov.at} />
        <Boundary key={place}>
          {route.page === 'front' ? <Home ov={ov} version={version} search={() => setFinding(true)} />
            : route.page === 'shares' ? <SharesPage ov={ov} route={route} />
            : route.page === 'news' ? <NewsPage ov={o} route={route} version={version} />
            : route.page === 'more' ? <More />
            : route.page === 'share' ? <SharePage key={route.ticker} ticker={route.ticker!} tab={route.tab ?? 'overview'} version={version} ov={o} quote={quotes[route.ticker!]} />
            : route.page === 'log' ? <LogPage ticker={route.ticker} version={version} ov={o} />
            : route.page === 'sources' ? <SourcesPage version={version} />
            : route.page === 'about' ? <AboutPage />
            : route.page === 'portfolio' ? <PortfolioPage version={version} cats={new Map(cats.map(c => [c.key, c.label]))} />
            : route.page === 'record' ? <RecordPage version={version} />
            : route.page === 'claude' ? <ClaudePage version={version} />
            : route.page === 'algorithms' ? <AlgorithmsPage name={route.name} version={route.version} tick={version} />
            : route.page === 'alerts' ? <AlertsPage version={version} /> : <MethodsPage version={version} />}
        </Boundary>
      </main>
      <footer>Practice tool. Forecasts are often wrong. Not financial advice.</footer>
    </>
  );
}

const More = () => (
  <><header className="page-top"><h1 tabIndex={-1}>More</h1></header>
    <ul className="more-list">{PLACES.map(p => <li key={p.page}><a href={go({ page: p.page })}><strong>{p.title}</strong><span className="meta">{p.line}</span></a></li>)}</ul></>
);
