import { useEffect, useState } from 'react';
import type { Forecast, Story } from './types';
import { HORIZON_LABEL, isNum, plain, signedPct } from './format';
import { StoryLine, Term } from './ui';

export function Waterfall({ f, stories }: { f: Forecast; stories: Story[] }) {
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => setOpen(null), [f.horizon]);
  let run = f.drift;
  const rows = f.factors.map(x => { const from = run; run += x.contribution; return { x, from, to: run }; });
  const all = [0, f.drift, f.mu, ...rows.flatMap(r => [r.from, r.to])];
  const lo = Math.min(...all), hi = Math.max(...all), span = hi - lo || 1;
  const X = (v: number) => 2 + ((v - lo) / span) * 96;
  const pct = (v: number) => signedPct(v * 100, 3);
  const Bar = ({ a, b, total }: { a: number; b: number; total?: boolean }) => (
    <span className="wf-track" aria-hidden="true">
      <i className="wf-zero" style={{ left: `${X(0)}%` }} />
      <i className={`wf-bar ${total ? 'total' : b >= a ? 'up' : 'down'}`} style={{ left: `${X(Math.min(a, b))}%`, width: `max(2px, ${Math.abs(X(b) - X(a))}%)` }} />
      <i className="wf-join" style={{ left: `${X(b)}%` }} />
    </span>
  );
  const Val = ({ v }: { v: number }) => <span className="wf-val num">{v !== 0 && <span aria-hidden="true">{v > 0 ? '▲ ' : '▼ '}</span>}{pct(v)}</span>;
  return (
    <figure className="wf">
      <p className="quiet">Bars start where the last one ended. The market's usual <Term k="drift">drift</Term> plus the seven factors equals the total exactly. Figures are expected moves over {HORIZON_LABEL[f.horizon]}, as <Term k="logreturn">log returns</Term>.</p>
      <ul className="wf-rows">
        <li><div className="wf-row"><span className="wf-name">Usual market drift<small>Same for every share</small></span><Bar a={0} b={f.drift} /><Val v={f.drift} /></div></li>
        {rows.map(({ x, from, to }) => {
          if (!x.available) return (
            <li key={x.key}><div className="wf-row off"><span className="wf-name">{x.label}<small>{x.reason || 'No reason was given.'}</small></span><span className="wf-track"><span className="wf-na">Not available, counted as 0</span><i className="wf-join thru" style={{ left: `${X(to)}%` }} /></span><span className="wf-val num">{pct(0)}</span></div></li>
          );
          const used = x.story_ids.map(id => stories.find(s => s.id === id)).filter((s): s is Story => !!s);
          const gone = x.story_ids.length - used.length, n = x.story_ids.length, isOpen = open === x.key;
          const note = n ? `${n} ${n === 1 ? 'story' : 'stories'}` : /news|geo/.test(x.key) ? 'No stories counted' : 'From prices, not stories';
          const inner = <><span className="wf-name">{x.label}<small className={n ? 'lk' : ''}>{n ? `${isOpen ? 'Hide' : 'Show'} ${note}` : note}</small></span><Bar a={from} b={to} /><Val v={x.contribution} /></>;
          return (
            <li key={x.key}>
              {n ? <button type="button" className="wf-row" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : x.key)}>{inner}</button> : <div className="wf-row">{inner}</div>}
              {isOpen && <div className="wf-stories"><ul>{used.map(s => <StoryLine key={s.id} s={s} />)}</ul>{gone > 0 && <p className="quiet">{gone} more {gone === 1 ? 'story was' : 'stories were'} counted but not included in the data sent to this page.</p>}</div>}
            </li>
          );
        })}
        <li><div className="wf-row sum"><span className="wf-name">Total expected move</span><Bar a={0} b={f.mu} total /><Val v={f.mu} /></div></li>
      </ul>
      <details>
        <summary>View chart as a table</summary>
        <div className="scroll" tabIndex={0} role="region" aria-label="Factor table">
          <table className="data">
            <thead><tr><th scope="col">Factor</th><th scope="col">Weight</th><th scope="col">Score, -3 to +3</th><th scope="col">Adds to forecast</th></tr></thead>
            <tbody>
              <tr><th scope="row">Usual market drift</th><td>None</td><td>None</td><td>{pct(f.drift)}</td></tr>
              {f.factors.map(x => <tr key={x.key}><th scope="row">{x.label}</th><td>{plain(x.weight)}</td><td>{x.available && isNum(x.z) ? plain(x.z, 3) : `Not available. ${x.reason ?? ''}`}</td><td>{pct(x.contribution)}</td></tr>)}
              <tr><th scope="row">Total</th><td></td><td></td><td>{pct(f.mu)}</td></tr>
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
