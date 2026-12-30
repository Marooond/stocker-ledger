import type { Horizon, Unit } from './types';

const LONDON = 'Europe/London';
export const HORIZONS: Horizon[] = ['1d', '1w', '1m'];
export const HORIZON_LABEL: Record<Horizon, string> = { '1d': '1 day', '1w': '1 week', '1m': '1 month' };

export const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

const nf = (dp: number) => new Intl.NumberFormat('en-GB', { minimumFractionDigits: dp, maximumFractionDigits: dp });
const two = nf(2), one = nf(1);

/** Prices arrive in their quoted unit. Pence stay pence; nothing is converted. */
export function money(v: number, unit: Unit): string {
  const n = two.format(Math.abs(v)), sign = v < 0 ? '-' : '';
  if (unit === 'pence') return `${sign}${Math.abs(v) >= 1000 ? one.format(Math.abs(v)) : n}p`;
  if (unit === 'dollars') return `${sign}$${n}`;
  if (unit === 'pounds') return `${sign}£${n}`;
  return `${sign}${n}`;
}
export const pounds = (v: number) => money(v, 'pounds');
export const unitWords = (unit: Unit) =>
  unit === 'pence' ? 'pence (p)' : unit === 'dollars' ? 'US dollars ($)' : unit === 'pounds' ? 'pounds (£)' : unit === 'index' ? 'index points' : 'unit not given';

export function signedPct(v: number, dp = 2): string {
  const s = nf(dp).format(Math.abs(v));
  return Number(s) === 0 ? `${s}%` : `${v > 0 ? '+' : '-'}${s}%`;
}
/** Probability 0 to 1 as "51.3%". */
export const chance = (p: number) => `${one.format(p * 100)}%`;
export const plain = (v: number, dp = 2) => (Number(v.toFixed(dp)) < 0 ? '-' : '') + nf(dp).format(Math.abs(v));
export const sig = (v: number) => (v === 0 ? '0' : Math.abs(v) < 1e-4 ? v.toExponential(4) : String(Number(v.toPrecision(6))));

const make = (o: Intl.DateTimeFormatOptions, timeZone = LONDON) => new Intl.DateTimeFormat('en-GB', { timeZone, ...o });
const fTime = make({ hour: '2-digit', minute: '2-digit', hour12: false });
const fSecond = make({ hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
const fDayTime = make({ day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
const fFull = make({ day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
const fMast = make({ weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
const fKey = new Intl.DateTimeFormat('en-CA', { timeZone: LONDON, year: 'numeric', month: '2-digit', day: '2-digit' });
// Calendar dates (YYYY-MM-DD) have no time zone, so they are read and printed in UTC.
const fDate = make({ day: 'numeric', month: 'short', year: 'numeric' }, 'UTC');

export function parse(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}
export const londonDay = (d: Date) => fKey.format(d);
export const mastDate = (iso: string | null) => fMast.format(parse(iso) ?? new Date());
/** 14:32:05, for prices that are seconds old. */
export const toSecond = (iso: string | null | undefined) => { const d = parse(iso); return d ? fSecond.format(d) : null; };
export const clock = (d: Date) => fTime.format(d);
export function stamp(iso: string | null | undefined, full = false): string | null {
  const d = parse(iso);
  if (!d) return null;
  if (!full && londonDay(d) === londonDay(new Date())) return `${fTime.format(d)} UK time`;
  return `${(full ? fFull : fDayTime).format(d)} UK time`;
}
export function day(date: string | null | undefined): string | null {
  const d = parse(date);
  return d ? fDate.format(d) : null;
}
export function age(iso: string | null | undefined): string | null {
  const d = parse(iso);
  if (!d) return null;
  const m = Math.max(0, Math.round((Date.now() - d.getTime()) / 60000));
  if (m < 1) return 'just now';
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h} hour${h === 1 ? '' : 's'} ago`;
  return `${Math.round(h / 24)} days ago`;
}
export const addDays = (date: string, n: number) => new Date(Date.parse(date.slice(0, 10)) + n * 864e5).toISOString().slice(0, 10);
/** Weekdays only. Bank holidays are not known here, and the page says so. */
export function weekdaysAfter(date: string, n: number): string[] {
  const out: string[] = [];
  for (let d = addDays(date, 1); out.length < n; d = addDays(d, 1)) {
    const w = new Date(d).getUTCDay();
    if (w !== 0 && w !== 6) out.push(d);
  }
  return out;
}

/** Only plain web links are allowed. Anything else becomes unlinked text. */
export function safeUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null;
  } catch { return null; }
}

/** Headline wording for a chance of rising. A description of the number, not a new number. */
export function lean(p: number, h: Horizon): string {
  const over = { '1d': 'the next day', '1w': 'the next week', '1m': 'the next month' }[h];
  const d = Number((p - 0.5).toFixed(3));
  if (Math.abs(d) < 0.005) return `about as likely to rise as fall over ${over}`;
  const much = Math.abs(d) < 0.05 ? 'slightly more likely' : 'more likely';
  return `${much} to ${d > 0 ? 'rise than fall' : 'fall than rise'} over ${over}`;
}
