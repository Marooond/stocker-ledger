import { useSyncExternalStore } from 'react';
import { DEMO } from './api';
import type { Forecast, Horizon, ShareDetail, ShareRow } from './types';
import { isNum } from './format';

/** A short list of tickers kept in this browser. Every part of the page that shows it changes together. */
function listStore(name: string, most: number) {
  const key = DEMO ? `${name}.demo` : name, subs = new Set<() => void>();
  let now: string[] = [];
  const read = () => {
    try { const v: unknown = JSON.parse(localStorage.getItem(key) ?? '[]'); now = Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []; }
    catch { /* private mode or damaged: keep what this visit has */ }
  };
  const tell = () => subs.forEach(f => f());
  read();
  window.addEventListener('storage', e => { if (e.key === key) { read(); tell(); } });
  const set = (v: string[]) => { now = v.slice(0, most); try { localStorage.setItem(key, JSON.stringify(now)); } catch { /* lasts for this visit only */ } tell(); };
  const sub = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };
  return { use: () => useSyncExternalStore(sub, () => now), get: () => now, set };
}
export const watch = listStore('ledger.watch', 500);
export const recent = listStore('ledger.recent', 6);
export const toggleWatch = (t: string) => watch.set(watch.get().includes(t) ? watch.get().filter(x => x !== t) : [...watch.get(), t]);
export const visited = (t: string) => { if (recent.get()[0] !== t) recent.set([t, ...recent.get().filter(x => x !== t)]); };

/** The saved labels say "Lean buy" even when the app expects the costs to eat the gain. These words say what is meant. The rule and the saved log are unchanged. */
const WORDS: Record<string, [string, string]> = { 'Lean buy': ['Leaning up', 'Not worth the cost'], 'Lean sell': ['Leaning down', 'Avoid buying'] };
export const labelWord = (l: string) => WORDS[l]?.[0] ?? l;
export const labelNote = (l: string) => WORDS[l]?.[1] ?? null;
export const reword = (text: string) => text.replace(/Lean (buy|sell)/g, x => labelWord(x));
export const SIGNALS = ['Buy', 'Lean buy', 'No clear edge', 'Lean sell', 'Sell', 'Hold', 'No view'];

/** Student-t with 5 degrees of freedom, the curve the model uses. */
export const cdf5 = (t: number) => { const a = Math.atan(t / Math.sqrt(5)), c = Math.cos(a), s = Math.sin(a); return 0.5 + (a + s * (c + (2 / 3) * c ** 3)) / Math.PI; };
export function inv5(p: number): number {
  let lo = -60, hi = 60;
  for (let i = 0; i < 80; i++) { const m = (lo + hi) / 2; if (cdf5(m) < p) lo = m; else hi = m; }
  return (lo + hi) / 2;
}
const K = Math.sqrt(3 / 5), near = (a: number, b: number, by: number) => Math.abs(a - b) <= by;

/** Twenty equally likely end prices, read off the forecast's own curve. Null when an algorithm has given the ranges another shape. */
export function outcomes(f: Pick<Forecast, 'mid' | 'ranges'>): number[] | null {
  const w = Math.log(f.ranges['80'][1] / f.mid) / inv5(0.9);
  if (!(w > 0) || !(['50', '95'] as const).every((q, i) => near(f.mid * Math.exp(w * inv5([0.75, 0.975][i])), f.ranges[q][1], f.mid * 0.002) && near(f.mid * Math.exp(-w * inv5([0.75, 0.975][i])), f.ranges[q][0], f.mid * 0.002))) return null;
  return Array.from({ length: 20 }, (_, i) => f.mid * Math.exp(w * inv5((i + 0.5) / 20)));
}
/** The chance of rising with no signal at all, only the drift the model assumes for every share. Null when it can't be worked back exactly. */
export function driftOnly(f: Forecast): number | null {
  const s = f.sigma_h * K;
  return s > 0 && near(cdf5(f.mu / s), f.p_up, 0.0006) ? cdf5(f.drift / s) : null;
}
/** The signal a full Buy would need, on the scale that stops at 3. */
export function buyNeeds(f: Forecast, d: ShareDetail): number | null {
  const c = d.costs?.round_trip_pct;
  return isNum(c) && f.ic > 0 && f.sigma_h > 0 ? Math.max(0.5, c / 100 / (f.ic * f.sigma_h)) : null;
}

/** The 80% range as a move from the price now, in percent. */
export function rangePct(s: ShareRow, h: Horizon): [number, number] | null {
  const r = s.forecasts?.[h]?.range80;
  return r && isNum(s.price) && s.price > 0 ? [100 * (r[0] / s.price - 1), 100 * (r[1] / s.price - 1)] : null;
}

/** Shares that match what was typed, best first: ticker, start of a name, start of a word, anywhere. */
/** Two US tickers are also used in London, so the app stores them as BA.US and TSCO.US. People know them as BA and TSCO. */
export const sym = (ticker: string) => ticker.replace(/\.US$/, '');

export function find(shares: ShareRow[], text: string): ShareRow[] {
  const q = text.trim().toLowerCase();
  if (!q) return shares;
  const rank = (s: ShareRow) => {
    const t = sym(s.ticker).toLowerCase(), n = s.name.toLowerCase();
    return t === q ? 0 : n.startsWith(q) ? 1 : t.startsWith(q) ? 2 : n.split(/[^a-z0-9]+/).some(w => w.startsWith(q)) ? 3 : n.includes(q) || (q.length > 1 && t.includes(q)) ? 4 : 9;
  };
  return shares.map(s => [rank(s), s] as const).filter(x => x[0] < 9).sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name)).map(x => x[1]);
}
