import { useEffect, useState } from 'react';

export type Page = 'front' | 'share' | 'log' | 'sources' | 'about' | 'portfolio' | 'record' | 'lab' | 'algorithms' | 'alerts';
export interface Route { page: Page; ticker?: string; cat?: string; share?: string; story?: string; name?: string; version?: string }
const PAGES: Page[] = ['log', 'sources', 'about', 'portfolio', 'record', 'lab', 'algorithms', 'alerts'];

/** Hash links, so the server only ever has to serve one page. */
export function go(r: Route): string {
  if (r.page === 'share') return `#/share/${encodeURIComponent(r.ticker ?? '')}`;
  const q = new URLSearchParams();
  for (const k of ['cat', 'share', 'story', 'ticker', 'name', 'version'] as const) if (r[k]) q.set(k, r[k]!);
  return `#/${r.page === 'front' ? '' : r.page}${q.size ? `?${q}` : ''}`;
}
function read(): Route {
  const [path, query] = location.hash.slice(2).split('?');
  const q = new URLSearchParams(query), g = (k: string) => q.get(k) || undefined;
  const [a, b] = path.split('/');
  if (a === 'share' && b) { try { return { page: 'share', ticker: decodeURIComponent(b) }; } catch { return { page: 'front' }; } }
  if (PAGES.includes(a as Page)) return { page: a as Page, ticker: g('ticker'), name: g('name'), version: g('version') };
  return { page: 'front', cat: g('cat'), share: g('share'), story: g('story') };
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
