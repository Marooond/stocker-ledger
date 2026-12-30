import { useEffect, useMemo, useRef, useState } from 'react';
import type { Overview } from './types';
import { DEMO, refreshAll, useApi, useLive, withQuote } from './api';
import { HORIZON_LABEL, mastDate, plain } from './format';
import { Boundary, Change, Outdated } from './ui';
import { go, useRoute, type Page } from './route';
import { Front } from './Front';
import { SharePage } from './Share';
import { AboutPage, LogPage, SourcesPage } from './Pages';
import { MethodsPage } from './Methods';
import { AlgorithmsPage } from './Algorithms';
import { AlertsPage, PortfolioPage, RecordPage } from './Trading';

const LATER: [Page, string][] = [['portfolio', 'My portfolio'], ['record', 'Track record'], ['lab', 'Forecasting methods'], ['algorithms', 'Algorithm Lab']];
const UTIL: [Page, string][] = [['log', 'Forecast log'], ['sources', 'Sources'], ['about', 'About the model']];
const TITLES: Record<Page, string> = { front: '', share: '', log: 'Forecast log', sources: 'Sources', about: 'About the model', portfolio: 'My portfolio', record: 'Track record', lab: 'Forecasting methods', algorithms: 'Algorithm Lab', alerts: 'Alerts' };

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
  const [msg, setMsg] = useState('');
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick(x => x + 1), 60000); return () => clearInterval(t); }, []);

  const place = `${route.page}/${route.page === 'share' ? route.ticker : route.page === 'algorithms' ? `${route.name ?? ''} ${route.version ?? ''}` : ''}`;
  useEffect(() => {
    const t = route.page === 'share' ? route.ticker : TITLES[route.page];
    document.title = `${DEMO ? 'DEMO: ' : ''}${t ? `${t} | ` : ''}The Stocker Ledger`;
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

  return (
    <>
      <a className="skip" href="#main" onClick={e => { e.preventDefault(); main.current?.focus(); }}>Skip to main content</a>
      {DEMO && <div className="demo" role="note"><strong>DEMO</strong><span>Every company, price, story and forecast on this page is made up.</span></div>}
      <header>
        <div className="util">
          <nav aria-label="Reference pages">{UTIL.map(([p, l]) => <a key={p} href={go({ page: p })} aria-current={route.page === p ? 'page' : undefined}>{l}</a>)}<a href={go({ page: 'alerts' })} aria-current={route.page === 'alerts' ? 'page' : undefined}>Alerts{o?.unseen_alerts ? <strong className="count">{o.unseen_alerts}<span className="sr"> new</span></strong> : null}</a></nav>
          <p><span className="live-status">{liveText}</span><button type="button" className="link" onClick={refresh}>Get new data</button></p>
        </div>
        <p className="util-msg" role="status">{msg}</p>
        <div className="mast">
          <p className="date">{mastDate(o?.now ?? null)}</p>
          <p className="title"><a href="#/">The Stocker Ledger</a></p>
          <ul className="idx" aria-label="Index moves today">
            {(o?.indices ?? []).map(i => <li key={i.id}><span>{i.name.replace(/ \(.*\)$/, '')}</span> <Change v={i.change_pct} reason={i.reason ?? 'No price received.'} />{i.stale && <span className="stale"> Stale</span>}</li>)}
            {!o && <li className="meta">{ov.error ? 'Index moves not available' : 'Loading index moves'}</li>}
          </ul>
        </div>
        <nav className="cats" aria-label="Categories">
          <ul>
            <li><a href="#/" aria-current={route.page === 'front' && !route.cat ? 'page' : undefined}>Top stories</a></li>
            {cats.map(c => <li key={c.key}><a href={go({ page: 'front', cat: c.key })} aria-current={route.page === 'front' && route.cat === c.key ? 'page' : undefined}>{c.label}</a></li>)}
            {LATER.map(([p, l], i) => <li key={p} className={i ? '' : 'brk'}><a href={go({ page: p })} aria-current={route.page === p ? 'page' : undefined}>{l}</a></li>)}
          </ul>
        </nav>
        <div className="rule" />
      </header>
      <main ref={main} id="main" tabIndex={-1}>
        {o?.offline_gap && <p className="notice">The app was closed for {plain(o.offline_gap.hours, o.offline_gap.hours % 1 ? 1 : 0)} hours. No forecasts were made in that time.</p>}
        {(o?.record_warnings?.length ?? 0) > 0 && <p className="notice red" role="alert">The {o!.record_warnings!.map(h => HORIZON_LABEL[h]).join(' and ')} forecasts have done worse than simple guesses, so Buy labels there are paused. <a href={go({ page: 'record' })}>See the track record</a></p>}
        <Outdated error={ov.error} at={ov.at} />
        <Boundary key={place}>
          {route.page === 'front' ? <Front ov={ov} route={route} version={version} />
            : route.page === 'share' ? <SharePage key={route.ticker} ticker={route.ticker!} version={version} ov={o} quote={quotes[route.ticker!]} />
            : route.page === 'log' ? <LogPage ticker={route.ticker} version={version} ov={o} />
            : route.page === 'sources' ? <SourcesPage version={version} />
            : route.page === 'about' ? <AboutPage />
            : route.page === 'portfolio' ? <PortfolioPage version={version} cats={new Map(cats.map(c => [c.key, c.label]))} />
            : route.page === 'record' ? <RecordPage version={version} />
            : route.page === 'algorithms' ? <AlgorithmsPage name={route.name} version={route.version} tick={version} />
            : route.page === 'alerts' ? <AlertsPage version={version} /> : <MethodsPage version={version} />}
        </Boundary>
      </main>
      <footer>Practice tool. Forecasts are often wrong. Not financial advice.</footer>
    </>
  );
}
