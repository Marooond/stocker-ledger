import type { ReactNode } from 'react';
import type { LogData, Overview, SourcesData } from './types';
import { useApi } from './api';
import { chance, day, HORIZON_LABEL, isNum, londonDay, money, stamp } from './format';
import { Change, ErrorBox, Ext, Loading, NA, Outdated, Term } from './ui';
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
            <thead role="rowgroup"><tr role="row">{['Made', 'Share', 'Timeframe', 'Price then', 'Chance of rising', '80% range', 'Ends on', 'Result', 'Type'].map(x => <th role="columnheader" scope="col" key={x}>{x === 'Type' ? <Term k="official">Type</Term> : x === '80% range' ? <Term k="range">80% range</Term> : x}</th>)}</tr></thead>
            <tbody role="rowgroup">{items.map((x, i) => {
              if (x.g) return <tr role="row" className="gap" key={`g${i}`}><td role="cell" colSpan={9}><strong>{day(x.g.date)}: no forecasts.</strong> {x.g.reason}</td></tr>;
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
                  <td role="cell" data-l="Result" className="num">{!r.result ? 'Waiting' : r.result.status === 'no_price' ? <NA reason={r.result.reason} /> : <><Change v={100 * r.result.ret!} /><span className="meta">{money(r.result.price!, u)}, {r.result.in80 ? 'inside' : 'outside'} the 80% range</span></>}</td>
                  <td role="cell" data-l="Type">{r.official ? <strong>Official</strong> : 'Display only'}<span className="meta">{r.model_version ?? 'Version not given'}</span></td>
                </tr>
              );
            })}</tbody>
          </table>
        )}
      <p className="quiet">The scores are on the <a href={go({ page: 'record' })}>Track record</a> page.</p>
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
  ['Company quality and value', 'Profitability, debt and price, ranked against its sector', '0', '0.05', '0.20'],
];
// From research/volatility_results_51.json: the 2024 to 2026 test, which played no part in choosing the model.
const RANGE_TEST: [string, string, string, string, string][] = [
  ['Simple formula (exponentially weighted)', '78.4%', '74.8%', '74.0%', 'Starting point'],
  ['Log-HAR, one per share', '80.9%', '77.9%', '78.0%', 'Better'],
  ['Boosted trees (machine learning)', '80.1%', '77.3%', '78.2%', 'Better'],
  ['Average of Log-HAR with VIX and boosted trees', '80.3%', '77.5%', '78.3%', 'Used in this app'],
];
const DIRECTION_TEST = [
  ["Short-term reversal (last 5 days, against the sector)", '+0.026 (2.9)', '+0.025 (2.0)', '+0.014 (1.0)'],
  ["Trend (12 months ago to 1 month ago)", '+0.019 (1.7)', '+0.002 (0.1)', '-0.048 (-1.2)'],
  ["Trend (6 months ago to 1 month ago)", '+0.006 (0.6)', '-0.016 (-0.8)', '-0.095 (-2.6)'],
  ["Closeness to the 52-week high", '-0.006 (-0.6)', '-0.021 (-1.0)', '-0.067 (-1.8)'],
  ["Low volatility", '-0.018 (-1.7)', '-0.051 (-2.7)', '-0.091 (-2.7)'],
  ["This app's price factors", '+0.027 (2.9)', '+0.014 (0.8)', '-0.046 (-1.1)'],
  ["Ridge regression on all of these", '+0.024 (2.3)', '+0.043 (2.3)', '+0.080 (2.3)'],
  ["Boosted trees on all of these", '+0.034 (3.4)', '+0.042 (2.5)', '+0.060 (2.1)'],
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
          <p>Seven methods were tested on the first 20 shares. The choice used 2018 to 2023. The table shows a separate test on January 2024 to December 2026, for all 51 shares now in the app. A good 80% range should hold the real price about 80% of the time.</p>
          <div className="scroll" tabIndex={0} role="region" aria-label="Price range test"><table className="data weights"><caption>How often the 80% range held the real price, 2024 to 2026</caption>
            <thead><tr><th scope="col">Method</th><th scope="col">1 day</th><th scope="col">1 week</th><th scope="col">1 month</th></tr></thead>
            <tbody>{RANGE_TEST.map(w => <tr key={w[0]}><th scope="row">{w[0]}<small>{w[4]}</small></th><td>{w[1]}</td><td>{w[2]}</td><td>{w[3]}</td></tr>)}</tbody></table></div>
          <ul className="plain">
            <li>The average had the best overall score in the years used for choosing, and it beat the simple formula again in the later test. Its lead over plain Log-HAR is small.</li>
            <li>The 1-week and 1-month ranges are still a little too narrow.</li>
            <li>This improves how well the app judges the size of a move. It does not improve its guess about up or down.</li>
            <li>The shares were picked today, so companies that failed are missing from the test. Real results may be worse.</li>
          </ul>
        </section>
        <section className="block"><h2>Can any method guess up or down?</h2>
          <p>Eight methods were tested on 12 years of prices for the first 20 shares, for each timeframe. To pass, a method had to rank the shares well in 2018 to 2023 and again in 2024 to 2026. One of the 24 tests passed: this app's own price factors, at 1 day.</p>
          <div className="scroll" tabIndex={0} role="region" aria-label="Direction test"><table className="data weights"><caption>Ranking skill in 2024 to 2026, with its strength in brackets. Zero is pure luck, and a strength below 2 could easily be luck</caption>
            <thead><tr><th scope="col">Method</th><th scope="col">1 day</th><th scope="col">1 week</th><th scope="col">1 month</th></tr></thead>
            <tbody>{DIRECTION_TEST.map(w => <tr key={w[0]}><th scope="row">{w[0]}</th><td>{w[1]}</td><td>{w[2]}</td><td>{w[3]}</td></tr>)}</tbody></table></div>
          <ul className="plain">
            <li>The skill found was 0.027, close to the 0.03 this app assumes.</li>
            <li>It is too small to pay for trading. The four best-ranked shares rose about 0.10% a day, before a cost of 0.4% to 0.6% for buying and selling.</li>
            <li>Boosted trees and ridge regression look good in this table, but they did not pass in 2018 to 2023, so they were not used.</li>
            <li>The news factors could not be tested, because no free archive shows what the news labels would have been at the time.</li>
          </ul>
        </section>
        <section className="block"><h2>Does "good and cheap" work?</h2>
          <p>Each company is ranked against its sector on profitability, debt and price. Published studies found that profitable, cheaper companies did better, but over months and years, and the advantage of cheap shares was much smaller after 1991, although the figures jump about too much to be sure it has gone. Evidence: strong for profitability over long periods, mixed for cheapness, weak for a month or less.</p>
          <p><strong>Our own test did not support it.</strong> A simpler version was tested on the 31 US shares over 12 years, using only accounts already filed on each day. Shares with better scores did slightly worse in the next month: the ranking skill was -0.044, with a strength of -2.3. A likely reason is that these shares were picked today, so the list is full of companies that looked expensive on the way up. The test cannot show whether that is the whole story.</p>
          <p>The factor keeps the weight set in the original brief: nothing at 1 day, 5% at 1 week and 20% at 1 month. Turning it round because of one weak, biased test would be guessing. If the saved forecasts show that it hurts, it should be cut.</p>
          <ul className="plain">
            <li><Ext url="https://link.springer.com/10.1007/s11142-018-9470-2">Asness, Frazzini and Pedersen, Quality minus junk</Ext>: high-quality shares had better risk-adjusted returns in the US and 24 other countries.</li>
            <li><Ext url="https://www.nber.org/papers/w33601">Novy-Marx and Medhat, 2025 (abstract read)</Ext>: profitability explains most of what "quality" strategies earn.</li>
            <li><Ext url="https://ideas.repec.org/a/cup/jfinqa/v46y2012i06p1629-1650_00.html">Loughran and Wellman, 2011 (abstract read)</Ext>: shares cheap against profits, with debts included in the price, earned about 5% a year more.</li>
            <li><Ext url="https://ideas.repec.org/a/oup/rasset/v11y2021i1p105-121..html">Fama and French, 2021 (abstract read)</Ext>: the extra return from cheap shares was much lower in the second half of 1963 to 2019, but the difference is not certain.</li>
          </ul>
        </section>
        <section className="block"><h2>How well the AI reads news</h2>
          <p>The free AI model was tested on 16 real headlines it had not been tuned on, marked by hand beforehand. Of the 10 that mattered to a share or the market, it got the direction right on 6, missed 4 and got none backwards. Small changes to the wording of its instructions moved that between 6 and 8. It correctly gave little or no score to 5 of the 6 that did not matter. This is a small test, and the marks were made by the app&rsquo;s own author.</p>
          <p>The most credible and recent stories are read first. A news factor counts once at least 70% of its shortlist, by importance, has been read. Until then the forecast page says how much is waiting. Several headlines about one event count once.</p>
        </section>
        <section className="block"><h2>Pretend trades</h2>
          <ul className="plain">
            <li>An order fills at the first price stamped after it was placed.</li>
            <li>A holding is sold when its price reaches either edge of the 80% range saved when it was bought, when its timeframe ends, or when the signal turns to -0.5 or below.</li>
            <li>Dividends are left out of the portfolio and of the market line beside it.</li>
            <li>If the track record is worse than simple guesses, "Buy" is reduced to "Lean buy" and the app stops buying by itself.</li>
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
            <li>It has no free source for the date of a company's next results, so it cannot widen the range for them.</li>
            <li>It places no orders and has no link to a real-money account.</li>
          </ul>
          <p>Before sharing this app or using real money, check the data licences and FCA rules first.</p>
        </section>
      </div>
    </>
  );
}

export function PlannedPage() {
  return <><Head title="Algorithm Lab">Planned for Stage 4</Head><div className="prose"><p>A place to add new algorithms, test them on past data, run them beside the current one, and switch back if they do worse.</p><p>No other algorithms exist yet.</p></div></>;
}
