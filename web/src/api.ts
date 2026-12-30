import { useCallback, useEffect, useRef, useState } from 'react';
import { isNum } from './format';

export const DEMO = new URLSearchParams(location.search).get('demo') === '1';

export class ApiError extends Error {}

async function request(path: string, init?: RequestInit, wait = 30000): Promise<unknown> {
  if (DEMO) return (await import('./fixtures/demo')).respond(path, init?.method);
  let r: Response;
  try {
    r = await fetch(path, { ...init, headers: { Accept: 'application/json', ...init?.headers }, signal: AbortSignal.timeout(wait) });
  } catch {
    throw new ApiError('The app on this computer did not answer. Check that it is still running.');
  }
  if (r.status === 409 || r.status === 422) {
    const why = await r.json().then(x => x?.detail, () => null);
    throw new ApiError(typeof why === 'string' ? `${why}.` : 'The app did not accept that.');
  }
  if (!r.ok) throw new ApiError(r.status === 404 ? 'The app has no record of this page (error 404).' : `The app answered with error ${r.status}.`);
  try { return await r.json(); } catch { throw new ApiError('The app sent an answer this page could not read.'); }
}

export interface Loaded<T> { data: T | null; error: string | null; busy: boolean; at: Date | null; reload: () => void }

/** Fetch, hold the last good answer on screen during a refetch, and never substitute anything on failure. */
export function useApi<T>(path: string, version: number): Loaded<T> {
  const [st, set] = useState<{ path: string; data: T | null; error: string | null; busy: boolean; at: Date | null }>(
    { path, data: null, error: null, busy: true, at: null });
  const [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    set(s => ({ ...s, busy: true }));
    request(path).then(
      d => {
        if (!live) return;
        if (!d || typeof d !== 'object') set(s => ({ ...s, path, data: null, error: 'The app sent an empty answer.', busy: false }));
        else set({ path, data: d as T, error: null, busy: false, at: new Date() });
      },
      e => live && set(s => ({ path, data: s.path === path ? s.data : null, error: e instanceof Error ? e.message : String(e), busy: false, at: s.path === path ? s.at : null })),
    );
    return () => { live = false; };
  }, [path, version, n]);
  return { ...st, reload: useCallback(() => setN(x => x + 1), []) };
}

/** `wait` is longer for the few instructions that run code before they answer. */
export const send = (path: string, body: object, wait?: number) => request(path, { method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } }, wait);
export const refreshAll = () => request('/api/refresh', { method: 'POST' }) as Promise<{ asked?: boolean }>;

export type Live = 'demo' | 'on' | 'off' | 'connecting';

export interface Quote { price: number; change_pct: number | null; price_time: string }
export type Quotes = Record<string, Quote>;

/** The row with its newest price, when that is later than the one the page was built with. */
export function withQuote<T extends { price: number | null; change_pct: number | null; price_time: string | null; moved?: boolean }>(row: T, q: Quote | undefined): T {
  return q && isNum(q.price) && row.price_time && q.price_time > row.price_time ? { ...row, ...q, moved: true } : row;
}

/** New prices arrive by themselves and are shown at once. {"type":"updated"} means the forecasts or news changed, so every screen refetches. */
export function useLive(): { version: number; live: Live; quotes: Quotes } {
  const [version, setVersion] = useState(0), [quotes, setQuotes] = useState<Quotes>({});
  const [live, setLive] = useState<Live>(DEMO ? 'demo' : 'connecting');
  const dropped = useRef(false);
  useEffect(() => {
    if (DEMO) return;
    let ws: WebSocket | null = null, timer = 0, wait = 2000, stop = false;
    const open = () => {
      ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
      ws.onopen = () => {
        wait = 2000; setLive('on');
        if (dropped.current) setVersion(v => v + 1);
      };
      ws.onmessage = e => {
        try {
          const m = JSON.parse(e.data);
          if (m?.type === 'updated') setVersion(v => v + 1);
          else if (m?.type === 'prices' && m.quotes && typeof m.quotes === 'object') setQuotes(q => ({ ...q, ...m.quotes }));
        } catch { /* ignore anything unexpected */ }
      };
      ws.onclose = () => {
        if (stop) return;
        dropped.current = true; setLive('off');
        timer = window.setTimeout(open, wait); wait = Math.min(wait * 2, 60000);
      };
    };
    open();
    return () => { stop = true; clearTimeout(timer); ws?.close(); };
  }, []);
  return { version, live, quotes };
}
