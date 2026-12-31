import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import type { ShareRow } from './types';
import { isNum, money } from './format';
import { Change } from './ui';
import { find, recent, sym, watch } from './lib';
import { go, type Page } from './route';

export const PLACES: { page: Page; title: string; line: string }[] = [
  { page: 'record', title: 'Track record', line: 'How the forecasts have done, hits and misses alike' },
  { page: 'alerts', title: 'Alerts', line: 'Pretend trades, results and breaking news' },
  { page: 'lab', title: 'Forecasting methods', line: 'Twelve ways to forecast, explained and compared' },
  { page: 'claude', title: 'Claude', line: 'What Claude thinks, through your own plan, and how much it uses' },
  { page: 'algorithms', title: 'Algorithm Lab', line: 'Add, test and switch to an algorithm of your own' },
  { page: 'log', title: 'Forecast log', line: 'Every saved forecast, none of them edited' },
  { page: 'sources', title: 'Sources', line: 'Where prices and news come from, and whether each is working' },
  { page: 'about', title: 'About the model', line: 'How it works, what was tested and what is a judgement' },
];
interface Hit { key: string; href: string; share?: ShareRow; title: string; line: string }

/** Finds a share by name or ticker from any page. Opens with "/", moves with the arrow keys. */
export function Search({ shares, open, close }: { shares: ShareRow[]; open: boolean; close: () => void }) {
  const box = useRef<HTMLDialogElement>(null), input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState(''), [at, setAt] = useState(0);
  const seen = recent.use(), mine = watch.use();
  useEffect(() => {
    const d = box.current!;
    if (open && !d.open) { setText(''); setAt(0); d.showModal(); input.current?.focus(); }
    if (!open && d.open) d.close();
  }, [open]);
  const hits = useMemo<Hit[]>(() => {
    const by = new Map(shares.map(s => [s.ticker, s])), hit = (s: ShareRow): Hit => ({ key: s.ticker, href: go({ page: 'share', ticker: s.ticker }), share: s, title: s.name, line: `${sym(s.ticker)}, ${s.market}` });
    if (!text.trim()) return [...new Set([...seen, ...mine])].flatMap(t => by.get(t) ?? []).slice(0, 8).map(hit);
    const q = text.trim().toLowerCase();
    return [...find(shares, text).slice(0, 8).map(hit), ...PLACES.filter(p => p.title.toLowerCase().includes(q)).map(p => ({ key: p.page, href: go({ page: p.page }), title: p.title, line: p.line }))];
  }, [shares, text, seen, mine]);
  const pick = (h: Hit) => { close(); location.hash = h.href.slice(1); };
  const key = (e: KeyboardEvent) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (hits.length) setAt((at + (e.key === 'ArrowDown' ? 1 : hits.length - 1)) % hits.length); }
    else if (e.key === 'Enter' && hits[at]) { e.preventDefault(); pick(hits[at]); }
  };
  return (
    <dialog ref={box} className="search" aria-label="Search" onClose={close} onClick={e => e.target === box.current && close()}>
      <div className="search-in">
        <div className="search-top">
          <input ref={input} type="text" role="combobox" aria-expanded={hits.length > 0} aria-controls="hits" aria-activedescendant={hits[at] ? `hit-${at}` : undefined} aria-label="Company name or ticker"
            autoComplete="off" spellCheck={false} placeholder="Company name or ticker" value={text} onChange={e => { setText(e.target.value); setAt(0); }} onKeyDown={key} />
          <button type="button" className="link" onClick={close}>Close</button>
        </div>
        {!text.trim() && hits.length > 0 && <p className="meta search-h">Recently viewed, then your watchlist</p>}
        <ul id="hits" role="listbox" aria-label="Results">
          {hits.map((h, i) => (
            <li key={h.key} id={`hit-${i}`} role="option" aria-selected={i === at} onMouseMove={() => setAt(i)} onClick={() => pick(h)}>
              <span><strong>{h.title}</strong><span className="meta">{h.line}</span></span>
              {h.share && isNum(h.share.price) && <span className="hit-n num">{money(h.share.price, h.share.unit)}{isNum(h.share.change_pct) && <Change v={h.share.change_pct} />}</span>}
            </li>))}
        </ul>
        <p className="search-none" role="status">{hits.length ? '' : text.trim() ? `No share the app follows matches "${text.trim()}".` : 'Type a company name or its ticker.'}</p>
      </div>
    </dialog>
  );
}
