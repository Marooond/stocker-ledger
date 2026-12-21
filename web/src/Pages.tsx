import type { ReactNode } from 'react';
import type { LogData, Overview, SourcesData } from './types';
import { useApi } from './api';
import { chance, day, HORIZON_LABEL, isNum, londonDay, money, stamp } from './format';
import { ErrorBox, Ext, Loading, NA, Outdated, Term } from './ui';
import { go } from './route';

const Head = ({ title, children }: { title: string; children: ReactNode }) => <header className="page-head"><h1 tabIndex={-1}>{title}</h1><p className="sentence">{children}</p></header>;

export function LogPage({ ticker, version, ov }: { ticker?: string; version: number; ov: Overview | null }) {
  const q = useApi<LogData>(`/api/log${ticker ? `?ticker=${encodeURIComponent(ticker)}` : ''}`, version);
  const unit = new Map((ov?.shares ?? []).map(s => [s.ticker, s]));
  const items = q.data ? [
    ...q.data.rows.map(r => ({ d: londonDay(new Date(r.made_at)), t: r.made_at, r, g: null })),
    ...q.data.gaps.map(g => ({ d: g.date.slice(0, 10), t: g.date.slice(0, 10), r: null, g })),
  ].sort((a, b) => (a.d === b.d ? (a.t < b.t ? 1 : -1) : a.d < b.d ? 1 : -1)) : [];
  return (
    <>
      <Head title="Forecast log">Every forecast is saved when it is made and never edited. Days with no forecast are shown as gaps, not hidden.</Head>
      <p className="fields"><label>Share<select value={ticker ?? ''} onChange={e => { location.hash = go({ page: 'log', ticker: e.target.value || undefined }).slice(1); }}>
        <option value="">All shares</option>
        {ticker && !unit.has(ticker) && <option value={ticker}>{ticker}</option>}
        {(ov?.shares ?? []).map(s => <option key={s.ticker} value={s.ticker}>{s.name}</option>)}
      </select></label></p>
      <Outdated error={q.error} at={q.at} />
      {!q.data ? (q.error ? <ErrorBox what="The forecast log" message={q.error} retry={q.reload} /> : <Loading what="forecast log" />)
        : !items.length ? <p>No forecasts have been saved yet.</p> : (
          <table className="log cards" role="table">
            <thead role="rowgroup"><tr role="row">{['Made', 'Share', 'Timeframe', 'Price then', 'Chance of rising', '80% range', 'Ends on', 'Type'].map(x => <th role="columnheader" scope="col" key={x}>{x === 'Type' ? <Term k="official">Type</Term> : x === '80% range' ? <Term k="range">80% range</Term> : x}</th>)}</tr></thead>
            <tbody role="rowgroup">{items.map((x, i) => {
              if (x.g) return <tr role="row" className="gap" key={`g${i}`}><td role="cell" colSpan={8}><strong>{day(x.g.date)}: no forecasts.</strong> {x.g.reason}</td></tr>;
              const r = x.r!, s = unit.get(r.ticker), u = r.unit ?? s?.unit;
              return (
                <tr role="row" key={r.id}>
                  <td role="cell" data-l="Made" className="num">{stamp(r.made_at, true)}</td>
                  <th role="rowheader" scope="row"><a href={go({ page: 'share', ticker: r.ticker })}>{s?.name ?? r.ticker}</a></th>
                  <td role="cell" data-l="Timeframe">{HORIZON_LABEL[r.horizon] ?? r.horizon}{r.horizon === '1d' && <span className="meta">Experimental</span>}</td>
                  <td role="cell" data-l="Price then" className="num">{isNum(r.base_price) ? <>{money(r.base_price, u)}{!u && <span className="meta">unit not given</span>}</> : <NA reason="Not saved." />}</td>
                  <td role="cell" data-l="Chance of rising" className="num">{isNum(r.p_up) ? chance(r.p_up) : <NA reason="Not saved." />}</td>
                  <td role="cell" data-l="80% range" className="num">{r.range80 ? `${money(r.range80[0], u)} to ${money(r.range80[1], u)}` : <NA reason="Not saved." />}</td>
                  <td role="cell" data-l="Ends on" className="num">{day(r.target_date) ?? <NA reason="Not saved." />}</td>
                  <td role="cell" data-l="Type">{r.official ? <strong>Official</strong> : 'Display only'}<span className="meta">{r.model_version ?? 'Version not given'}</span></td>
                </tr>
              );
            })}</tbody>
          </table>
        )}
      <p className="quiet">Results and scores are planned for Stage 2. See <a href={go({ page: 'record' })}>Track record</a>.</p>
    </>
  );
}

const words = (k: string) => { const s = k.replace(/_/g, ' ').replace(/\bai\b/gi, 'AI'); return s[0].toUpperCase() + s.slice(1); };
const answer = (v: unknown) => (v === true ? 'Yes' : v === false ? 'No' : v === null || v === undefined || v === '' ? 'Not stated, so treated as no' : typeof v === 'object' ? JSON.stringify(v) : String(v));

export function SourcesPage({ version }: { version: number }) {
  const q = useApi<SourcesData>('/api/sources', version);
  const L = q.data?.labeller;
  return (
    <>
      <Head title="Sources and permissions">Where every price and story comes from, whether it is working, and what each source allows this app to do.</Head>
      <Outdated error={q.error} at={q.at} />
      {!q.data ? (q.error ? <ErrorBox what="Sources" message={q.error} retry={q.reload} /> : <Loading what="sources" />) : (
        <>
          <section className="block"><h2>News labeller</h2>
            {!L ? <NA block reason="The app sent no labeller status." /> : <p><strong className={L.ok ? 'up' : 'stale'}>{L.ok ? 'Working' : 'Not working'}</strong>. Model: {L.model ?? 'none set'}. {L.note}{!L.ok && ' Stories are still shown but not scored.'}</p>}
            <p className="quiet">The labeller runs on this computer. It reads and labels stories. It never gives a price or a probability.</p>
          </section>
          <section className="block"><h2>Data sources</h2>
            {!q.data.sources.length && <p>No sources are set up.</p>}
            <ul className="sources">{q.data.sources.map(s => (
              <li key={s.key}>
                <div><h3>{s.name}</h3>
                  <p><strong className={!s.enabled ? '' : s.ok ? 'up' : 'stale'}>{!s.enabled ? 'Switched off' : s.ok ? 'Working' : s.ok === null ? 'Not tried yet' : 'Not working'}</strong></p>
                  <p className="meta num">Last worked: {stamp(s.last_ok_at, true) ?? 'never'}</p>
                  {s.last_error && <p className="err">Last error: {s.last_error}</p>}
                  {s.note && <p>{s.note}</p>}
                  <p className="meta num"><Ext url={s.terms_url}>{s.terms_url ? 'Terms' : 'No terms link given'}</Ext>, checked {day(s.date_checked) ?? 'date not given'}</p>
                </div>
                {s.permissions && Object.keys(s.permissions).length
                  ? <dl>{Object.entries(s.permissions).map(([k, v]) => <div key={k}><dt>{words(k)}</dt><dd>{answer(v)}</dd></div>)}</dl>
                  : <NA block reason="No permissions recorded, so nothing is allowed." />}
              </li>))}
            </ul>
          </section>
        </>
      )}
    </>
  );
}

const WEIGHTS: [string, string, string, string, string][] = [
  ['Company news', 'Stories about the share', '0.40', '0.35', '0.25'], ['Sector news', 'Stories about its category, without its own', '0.15', '0.15', '0.10'],
  ['Geopolitics', 'Conflict, sanctions, tariffs and energy events', '0.15', '0.15', '0.10'], ['Economy', 'Rates, oil, metals and sterling', '0.10', '0.10', '0.10'],
  ['Recent price move', 'Last 5 days against the sector, sign reversed', '0.15', '0.10', '0.05'], ['Trend', '12 months ago to 1 month ago, against the market', '0.05', '0.10', '0.20'],
  ['Company quality and value', 'Not available in Stage 1', '0', '0.05', '0.20'],
];
// From research/volatility_results.json: the 2024 to 2026 test, which played no part in choosing the model.
const RANGE_TEST: [string, string, string, string, string][] = [
  ['Simple formula (exponentially weighted)', '78.2%', '74.4%', '73.3%', 'Starting point'],
  ['Log-HAR, one per share', '80.6%', '77.0%', '76.7%', 'Better'],
  ['Boosted trees (machine learning)', '80.1%', '76.6%', '77.3%', 'Better'],
  ['Average of Log-HAR with VIX and boosted trees', '80.4%', '76.9%', '77.4%', 'Used in this app'],
];
export function AboutPage() {
  return (
    <>
      <Head title="About the model">The weights, half-lives, thresholds and starting IC are judgements, not proven values. Nobody has shown that this model can predict share prices.</Head>
      <div className="prose">
        <section className="block"><h2>What it does</h2>
          <p>A small AI model on this computer reads each story and labels it: which shares it affects, whether it looks good or bad, and how much it matters. Ordinary code then turns those labels, past prices and economic data into a forecast. The AI never gives a price or a probability.</p>
          <p>Most forecasts sit close to 50%. That is on purpose. Even with the strongest signals this model allows, the chance of rising only reaches about 58% to 59%. If you ever see 80% or 90% here, it is a fault.</p>
        </section>
        <section className="block"><h2>How the price range was chosen</h2>
          <p>Seven methods were tested on these 20 shares. The choice used 2018 to 2023. The table shows a separate test on January 2024 to December 2026. A good 80% range should hold the real price about 80% of the time.</p>
          <div className="scroll" tabIndex={0} role="region" aria-label="Price range test"><table className="data weights"><caption>How often the 80% range held the real price, 2024 to 2026</caption>
            <thead><tr><th scope="col">Method</th><th scope="col">1 day</th><th scope="col">1 week</th><th scope="col">1 month</th></tr></thead>
            <tbody>{RANGE_TEST.map(w => <tr key={w[0]}><th scope="row">{w[0]}<small>{w[4]}</small></th><td>{w[1]}</td><td>{w[2]}</td><td>{w[3]}</td></tr>)}</tbody></table></div>
          <ul className="plain">
            <li>The average had the best overall score in the years used for choosing, and it beat the simple formula again in the later test. Its lead over plain Log-HAR is small.</li>
            <li>The 1-week and 1-month ranges are still a little too narrow.</li>
            <li>This improves how well the app judges the size of a move. It does not improve its guess about up or down.</li>
            <li>The 20 shares were picked today, so companies that failed are missing from the test. Real results may be worse.</li>
          </ul>
        </section>
        <section className="block"><h2>Starting numbers that are judgements</h2>
          <div className="scroll" tabIndex={0} role="region" aria-label="Factor weights"><table className="data weights"><caption><Term k="weight">Weights</Term> of the seven factors</caption>
            <thead><tr><th scope="col">Factor</th><th scope="col">1 day</th><th scope="col">1 week</th><th scope="col">1 month</th></tr></thead>
            <tbody>{WEIGHTS.map(w => <tr key={w[0]}><th scope="row">{w[0]}<small>{w[1]}</small></th><td>{w[2]}</td><td>{w[3]}</td><td>{w[4]}</td></tr>)}</tbody></table></div>
          <ul className="plain">
            <li><strong>Half-lives.</strong> A story counts half as much after 1 trading day in the 1-day view, 3 in the 1-week view and 10 in the 1-month view.</li>
            <li><strong>Skill (IC).</strong> Starts at 0.03 and can never go above 0.05.</li>
            <li><strong>Market drift.</strong> 0.02% a day for every share.</li>
            <li><strong>Suggestion thresholds.</strong> A combined <Term k="score">score</Term> of 0.5 or more is needed for "Buy" or "Lean buy", and -0.5 or less for "Lean sell".</li>
            <li><strong>Costs.</strong> 0.6% to buy and sell a UK share, including stamp duty, and 0.4% for a US share.</li>
          </ul>
          <p className="quiet">These are the values the model starts with. The settings file can change them. "Show the maths" on each share page has the numbers used in that forecast.</p>
        </section>
        <section className="block"><h2>What it cannot do</h2>
          <ul className="plain">
            <li>It cannot tell whether a story caused a price move, only that they happened at the same time.</li>
            <li>It only updates while the app is open on your computer.</li>
            <li>It uses free data, which can be late, incomplete or wrong.</li>
            <li>Company quality and value is not available yet, so every forecast is missing one factor.</li>
            <li>It places no orders and has no link to a real-money account.</li>
          </ul>
          <p>Before sharing this app or using real money, check the data licences and FCA rules first.</p>
        </section>
      </div>
    </>
  );
}

const PLANNED = {
  portfolio: ['My portfolio', 'Stage 2', 'A pretend portfolio that starts with £10,000, charges realistic costs, and limits how much goes into one share or category.', 'There is no portfolio yet, so there is nothing to show.'],
  record: ['Track record', 'Stage 2', 'Every official forecast scored against what happened, compared with a coin toss, the share\'s own past, and an index tracker. Hits and misses will be shown equally.', 'Forecasts are already being saved, but none has been scored. The model has not proved any skill.'],
  lab: ['Algorithm Lab', 'Stage 4', 'A place to add new algorithms, test them on past data, run them beside the current one, and switch back if they do worse.', 'No other algorithms exist yet.'],
} as const;
export function PlannedPage({ which }: { which: keyof typeof PLANNED }) {
  const [t, stage, what, now] = PLANNED[which];
  return <><Head title={t}>Planned for {stage}</Head><div className="prose"><p>{what}</p><p>{now}</p>{which !== 'lab' && <p><a href={go({ page: 'log' })}>See the forecast log</a></p>}</div></>;
}
