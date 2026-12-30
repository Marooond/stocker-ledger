import { Component, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import type { Story } from './types';
import { age, isNum, safeUrl, signedPct, stamp } from './format';

/** Missing data. Always says so, always gives the reason we were given. */
export function NA({ reason, block }: { reason?: string | null; block?: boolean }) {
  return (
    <span className={block ? 'na na-block' : 'na'}>
      Not available<span className="na-why">{block ? '. ' : ' '}{reason || 'No reason was given.'}</span>
    </span>
  );
}

export function Change({ v, dp = 2, reason }: { v: number | null | undefined; dp?: number; reason?: string }) {
  if (!isNum(v)) return <NA reason={reason ?? 'No change figure was received.'} />;
  const zero = Number(v.toFixed(dp)) === 0;
  return (
    <span className={`num chg ${zero ? '' : v > 0 ? 'up' : 'down'}`}>
      <span aria-hidden="true">{zero ? '●' : v > 0 ? '▲' : '▼'} </span>
      <span className="sr">{zero ? 'unchanged ' : v > 0 ? 'up ' : 'down '}</span>{signedPct(v, dp)}
    </span>
  );
}

const TERMS: Record<string, string> = {
  chance: 'How often the price should end higher than it is now, if the model is right. 50% is a coin toss.',
  mid: 'The middle of the forecast. The model gives equal chances of ending above or below it.',
  range: 'If the model is right, the price should end inside the 80% range about 8 times in 10. The 50% and 95% ranges work the same way.',
  grade: 'A is the most complete data and D the least. Missing or old inputs lower the grade.',
  market: 'The part of the move you would expect from the whole market moving, given how closely this share usually follows it.',
  own: 'What is left after taking out the market part.',
  z: 'How unusual a move was for this share. Above 2 or below -2 is unusual.',
  edge: 'The gain the model expects from its signals, before costs. It leaves out the usual market drift.',
  roundtrip: 'The cost of buying and later selling, as a share of the amount. For US shares it covers the spread and changing pounds into dollars.',
  drift: 'A small daily rise the model assumes for all shares. It is a judgement, not a measured value.',
  weight: 'How much each factor counts in the model.',
  score: 'A scale from -3 to +3. 0 is neutral.',
  logreturn: 'A way of measuring percentage moves so that they add up exactly. For small moves it is almost the same as a normal percentage.',
  official: 'One forecast per trading day is the official one that will be scored. Other forecasts are display only.',
  experimental: 'One day is very noisy. Treat this forecast as a test.',
  ic: 'The model\'s assumed forecasting skill, from 0 to 1. It starts at 0.03, which is very low on purpose.',
  icm: 'Whether shares the app scored higher went on to do better than those it scored lower. 0 is no skill. 0.05 would be very good.',
  brier: 'The average squared gap between the chance given and what happened. Always saying 50% scores 0.25.',
  cal: 'Whether the chances mean what they say. Of all forecasts near 55%, about 55% should rise.',
  tval: 'How sure we can be that a result is not luck. 0 is no evidence. 2 is fair, 3 is strong. A minus sign means the evidence points the other way.',
  dsr: 'How sure we can be that the result is not just the best of several lucky tries. It is a form of the Sharpe ratio, which compares gains with how much they jump about. 95% or more is needed.',
  rscore: 'Marks a price range for being narrow, and takes marks off when the price ends outside it.',
  sandbox: 'A small, separate program that runs the algorithm. It cannot reach the internet, your files, your keys or other programs, and is stopped if it takes too long or uses too much memory.',
  bbb: 'The 10%, 50% and 90% points of the 80% range: one weak outcome, the middle, and one strong outcome.',
};

/** A dotted-underlined term with a tooltip that works by hover, focus and touch. Escape closes it. */
export function Term({ k, children }: { k: string; children: ReactNode }) {
  const id = useId(), ref = useRef<HTMLButtonElement>(null), tip = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  useLayoutEffect(() => {
    if (!open || !ref.current || !tip.current) return;
    const place = () => {
      const a = ref.current!.getBoundingClientRect(), t = tip.current!;
      const w = t.offsetWidth, h = t.offsetHeight;
      t.style.left = `${Math.max(8, Math.min(a.left, document.documentElement.clientWidth - w - 8))}px`;
      t.style.top = `${a.top - h - 6 > 0 ? a.top - h - 6 : a.bottom + 6}px`;
    };
    const esc = (e: globalThis.KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    place();
    window.addEventListener('scroll', place, true);
    window.addEventListener('keydown', esc);
    return () => { window.removeEventListener('scroll', place, true); window.removeEventListener('keydown', esc); };
  }, [open]);
  return (
    <span className="term" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
      <button type="button" ref={ref} aria-describedby={id} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onClick={() => setOpen(true)}>{children}</button>
      <span role="tooltip" id={id} ref={tip} className={open ? 'tip open' : 'tip'}>{TERMS[k]}</span>
    </span>
  );
}

export function Tabs<K extends string>({ label, items, value, onChange, panel }: {
  label: string; items: { key: K; label: ReactNode }[]; value: K; onChange: (k: K) => void; panel: string;
}) {
  const refs = useRef<Partial<Record<K, HTMLButtonElement | null>>>({});
  const key = (e: KeyboardEvent) => {
    const i = items.findIndex(x => x.key === value), n = items.length;
    const j = e.key === 'ArrowRight' ? (i + 1) % n : e.key === 'ArrowLeft' ? (i + n - 1) % n : e.key === 'Home' ? 0 : e.key === 'End' ? n - 1 : -1;
    if (j < 0) return;
    e.preventDefault(); onChange(items[j].key); refs.current[items[j].key]?.focus();
  };
  return (
    <div role="tablist" aria-label={label} className="tabs" onKeyDown={key}>
      {items.map(t => (
        <button key={t.key} ref={el => { refs.current[t.key] = el; }} role="tab" type="button" id={`${panel}-${t.key}`} aria-controls={panel}
          aria-selected={t.key === value} tabIndex={t.key === value ? 0 : -1} onClick={() => onChange(t.key)}>{t.label}</button>
      ))}
    </div>
  );
}

export const Ext = ({ url, children }: { url: string | null | undefined; children: ReactNode }) => {
  const u = safeUrl(url);
  return u ? <a href={u} target="_blank" rel="noopener noreferrer">{children}<span className="sr"> (opens in a new tab)</span></a> : <>{children}</>;
};

/** Who published the story, not the index that found it. */
export const publisher = (s: Story) => s.domain?.replace(/^www\./, '') || s.source || 'the source';

export function DirectionMark({ s }: { s: Story }) {
  if (!s.scored || !isNum(s.direction)) return <span className="dir">Not scored: {s.unscored_reason || 'no reason was given'}</span>;
  if (Math.abs(s.direction) < 0.05) return <span className="dir"><span aria-hidden="true">● </span>Neutral for the shares</span>;
  return s.direction > 0
    ? <span className="dir up"><span aria-hidden="true">▲ </span>Good for the shares</span>
    : <span className="dir down"><span aria-hidden="true">▼ </span>Bad for the shares</span>;
}

export const isBreaking = (s: Story) => {
  const t = Date.parse(s.published_at ?? '');
  return s.breaking && Date.now() - t < 2 * 3600e3;
};

/** One-line stories used under charts and moves. Feed text is only ever rendered as text. */
export function StoryLine({ s, id }: { s: Story; id?: string }) {
  return (
    <li id={id} className="storyline">
      <span className="hl"><Ext url={s.url}>{s.title}</Ext></span>
      <span className="meta">{publisher(s)}, {stamp(s.published_at, true) ?? 'time not given'}. <DirectionMark s={s} /></span>
    </li>
  );
}

export const storyAge = (s: Story) => age(s.published_at) ?? 'Time not given';

export function ErrorBox({ message, retry, what }: { message: string; retry?: () => void; what: string }) {
  return (
    <div className="error" role="alert">
      <h2>{what} could not be loaded</h2>
      <p>{message}</p>
      <p>Nothing is shown in its place, because this app never fills gaps with made-up figures.</p>
      {retry && <button type="button" className="btn" onClick={retry}>Try again</button>}
    </div>
  );
}

export const Loading = ({ what }: { what: string }) => <p className="loading" role="status">Loading {what}...</p>;

/** Shown above data that is still on screen after a failed refetch. */
export const Outdated = ({ error, at }: { error: string | null; at: Date | null }) =>
  error && at ? <p className="notice amber" role="status"><strong>Could not update.</strong> {error} You are looking at data loaded at {stamp(at.toISOString())}.</p> : null;

export class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed
      ? <ErrorBox what="This page" message="The data was not in the form this page expects. Reload the page to try again." />
      : this.props.children;
  }
}

export function usePersist(key: string, start: string): [string, (v: string) => void] {
  const [v, set] = useState(() => { try { return localStorage.getItem(key) ?? start; } catch { return start; } });
  useEffect(() => { try { localStorage.setItem(key, v); } catch { /* private mode: keep it for this visit only */ } }, [key, v]);
  return [v, set];
}
