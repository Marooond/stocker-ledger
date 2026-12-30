import { useEffect, useState } from 'react';

export type Page = 'front' | 'shares' | 'news' | 'more' | 'share' | 'log' | 'sources' | 'about' | 'portfolio' | 'record' | 'lab' | 'algorithms' | 'alerts' | 'claude';
export type ShareTab = 'overview' | 'news' | 'why' | 'past';
export interface Route { page: Page; ticker?: string; tab?: ShareTab; cat?: string; show?: string; name?: string; version?: string }
const PAGES: Page[] = ['shares', 'news', 'more', 'log', 'sources', 'about', 'portfolio', 'record', 'lab', 'algorithms', 'alerts', 'claude'];
const TABS: ShareTab[] = ['overview', 'news', 'why', 'past'];

/** Hash links, so the server only ever has to serve one page. */
export function go(r: Route): string {
  if (r.page === 'share') return `#/share/${encodeURIComponent(r.ticker ?? '')}${r.tab && r.tab !== 'overview' ? `/${r.tab}` : ''}`;
  const q = new URLSearchParams();
  for (const k of ['cat', 'show', 'ticker', 'name', 'version'] as const) if (r[k]) q.set(k, r[k]!);
  return `#/${r.page === 'front' ? '' : r.page}${q.size ? `?${q}` : ''}`;
}
function read(): Route {
  const [path, query] = location.hash.slice(2).split('?');
  const q = new URLSearchParams(query), g = (k: string) => q.get(k) || undefined;
  const [a, b, c] = path.split('/');
  if (a === 'share' && b) { try { return { page: 'share', ticker: decodeURIComponent(b), tab: TABS.find(t => t === c) ?? 'overview' }; } catch { return { page: 'front' }; } }
  if (PAGES.includes(a as Page)) return { page: a as Page, ticker: g('ticker'), cat: g('cat'), show: g('show'), name: g('name'), version: g('version') };
  return g('cat') ? { page: 'shares', cat: g('cat') } : { page: 'front' };  // older links kept categories on the front page
}
export function useRoute(): Route {
  const [r, set] = useState(read);
  useEffect(() => {
    const f = () => set(read());
    window.addEventListener('hashchange', f);
    return () => window.removeEventListener('hashchange', f);
  }, []);
  return r;
}
