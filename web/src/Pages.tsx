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
          <section className="block"><h2>News reader</h2>
            {!L ? <NA block reason="The app sent no labeller status." /> : <p><strong className={L.ok ? 'up' : 'stale'}>{L.ok ? 'Working' : 'Not working'}</strong>. {L.reader === 'rules' ? 'Written rules read each headline as it arrives.' : `AI model: ${L.model ?? 'none set'}.`} {L.note}{!L.ok && ' Stories are still shown but not scored.'}</p>}
            <p className="quiet">The reader runs on this computer. It reads and labels stories. It never gives a price or a probability. <a href={go({ page: 'about' })}>How well it reads news</a></p>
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
// From research/direction_results_51.json
const DIRECTION_TEST = [
  ["Short-term reversal (last 5 days, against the sector)", "+0.017 (2.5)", "+0.026 (2.5)", "+0.020 (1.6)"],
  ["Trend (12 months ago to 1 month ago)", "+0.023 (2.4)", "+0.017 (1.0)", "+0.005 (0.1)"],
  ["Trend (6 months ago to 1 month ago)", "+0.013 (1.3)", "+0.001 (0.1)", "-0.037 (-1.2)"],
  ["Closeness to the 52-week high", "-0.001 (-0.1)", "-0.011 (-0.7)", "-0.027 (-1.0)"],
  ["Low volatility", "-0.019 (-1.9)", "-0.044 (-2.4)", "-0.088 (-2.7)"],
  ["This app's price factors", "+0.023 (3.2)", "+0.030 (2.1)", "+0.010 (0.3)"],
  ["Snap-back against the sector (Avellaneda and Lee)", "+0.011 (1.6)", "+0.012 (1.2)", "-0.011 (-0.7)"],
  ["Neural network on all of these", "+0.022 (2.4)", "+0.040 (2.2)", "+0.070 (2.0)"],
  ["Ridge regression on all of these", "+0.024 (2.6)", "+0.036 (2.0)", "+0.070 (2.0)"],
  ["Boosted trees on all of these", "+0.023 (2.8)", "+0.035 (2.3)", "+0.060 (2.3)"],
];
// From research/news_results.json, "Company headlines, held out"
const READER_TEST = [["Written rules", "205", "39", "2", "8"], ["Score nothing", "174", "0", "0", "0"], ["Finance word list (Loughran and McDonald)", "121", "13", "4", "66"]];

export function AboutPage() {
  return (
    <>
      <Head title="About the model">The weights, half-lives, thresholds and starting IC are judgements, not proven values. Nobody has shown that this model can predict share prices.</Head>
      <div className="prose">
        <section className="block"><h2>What it does</h2>
          <p>Written rules on this computer read each headline as it arrives and label it: which shares it affects, whether it looks good or bad, and how much it matters. Ordinary code then turns those labels, past prices and economic data into a forecast. No AI model is needed, and the reader never gives a price or a probability.</p>
          <p>If you switch Claude on, it gives a second opinion through your own Claude plan. It is scored beside the app's own forecast and never changes the suggestions, the pretend trades or the official log.</p>
          <p>Most forecasts sit close to 50%. That is on purpose. Even with the strongest signals this model allows, the chance of rising only reaches about 58% to 59%. If you ever see 80% or 90% here, it is a fault.</p>
        </section>
        <section className="block"><h2>How the price range was chosen</h2>
          <p>The app averages four models: Log-HAR, boosted trees, GARCH and a small neural network. They were compared with three other methods on the 51 shares followed at the time, 20 of them from the UK. The choice used 2018 to 2023, and a separate test used January 2024 to December 2026. The average had the best score in both periods at all three timeframes, by a small margin. In the separate test its 80% range held the real price 80.1% of the time at 1 day, 77.3% at 1 week and 78.0% at 1 month. <a href={go({ page: 'lab' })}>See every method and its results</a></p>
          <ul className="plain">
            <li>Until 30 December 2026 the models also used the VIX, a measure of expected market moves. Its owner does not allow it to be stored without consent, so it was replaced by how rough the followed shares have been. On 114,000 past forecasts the ranges were about as good: the differences were small enough to be luck.</li>
            <li>The 1-week and 1-month ranges are still a little too narrow.</li>
            <li>This improves how well the app judges the size of a move. It does not improve its guess about up or down.</li>
            <li>The shares were picked today, so companies that failed are missing from the test. Real results may be worse.</li>
          </ul>
        </section>
        <section className="block"><h2>Can any method guess up or down?</h2>
          <p>Ten methods were tested on 12 years of prices for the 51 shares followed at the time, for each timeframe. To pass, a method had to rank the shares well in 2018 to 2023 and again in 2024 to 2026. One of the 30 tests passed: this app's own price factors, at 1 day.</p>
          <div className="scroll" tabIndex={0} role="region" aria-label="Direction test"><table className="data weights"><caption>Ranking skill in 2024 to 2026, with its strength in brackets. Zero is pure luck, and a strength below 2 could easily be luck</caption>
            <thead><tr><th scope="col">Method</th><th scope="col">1 day</th><th scope="col">1 week</th><th scope="col">1 month</th></tr></thead>
            <tbody>{DIRECTION_TEST.map(w => <tr key={w[0]}><th scope="row">{w[0]}</th><td>{w[1]}</td><td>{w[2]}</td><td>{w[3]}</td></tr>)}</tbody></table></div>
          <ul className="plain">
            <li>The skill found was 0.023, a little below the 0.03 this app assumes.</li>
            <li>It is too small to pay for trading. In an earlier test on the first 20 shares, the four best-ranked rose about 0.10% a day, before a cost of 0.4% to 0.6% for buying and selling.</li>
            <li>The three machine-learning methods look good in this table, but they did not pass in 2018 to 2023, so they were not used.</li>
            <li>The news factors could not be tested, because no free archive shows what the news labels would have been at the time.</li>
          </ul>
        </section>
        <section className="block"><h2>Does "good and cheap" work?</h2>
          <p>Each company is ranked against its sector on profitability, debt and price. Published studies found that profitable, cheaper companies did better, but over months and years, and the advantage of cheap shares was much smaller after 1991, although the figures jump about too much to be sure it has gone. Evidence: strong for profitability over long periods, mixed for cheapness, weak for a month or less.</p>
          <p><strong>Our own test did not support it.</strong> A simpler version was tested on 31 US shares over 12 years, using only accounts already filed on each day. Shares with better scores did slightly worse in the next month: the ranking skill was -0.044, with a strength of -2.3. A likely reason is that these shares were picked today, so the list is full of companies that looked expensive on the way up. The test cannot show whether that is the whole story.</p>
          <p>The factor keeps the weight set in the original brief: nothing at 1 day, 5% at 1 week and 20% at 1 month. Turning it round because of one weak, biased test would be guessing. If the saved forecasts show that it hurts, it should be cut.</p>
          <ul className="plain">
            <li><Ext url="https://link.springer.com/10.1007/s11142-018-9470-2">Asness, Frazzini and Pedersen, Quality minus junk</Ext>: high-quality shares had better risk-adjusted returns in the US and 24 other countries.</li>
            <li><Ext url="https://www.nber.org/papers/w33601">Novy-Marx and Medhat, 2025 (abstract read)</Ext>: profitability explains most of what "quality" strategies earn.</li>
            <li><Ext url="https://ideas.repec.org/a/cup/jfinqa/v46y2012i06p1629-1650_00.html">Loughran and Wellman, 2011 (abstract read)</Ext>: shares cheap against profits, with debts included in the price, earned about 5% a year more.</li>
            <li><Ext url="https://ideas.repec.org/a/oup/rasset/v11y2021i1p105-121..html">Fama and French, 2021 (abstract read)</Ext>: the extra return from cheap shares was much lower in the second half of 1963 to 2019, but the difference is not certain.</li>
          </ul>
        </section>
        <section className="block"><h2>How well the app reads news</h2>
          <p>Each headline is checked against written rules for events such as approvals, lawsuits, bans, contracts and results. A headline that fits no rule is shown but not scored. The rules were fixed first, then tested once on headlines that were not used to write them.</p>
          <div className="scroll" tabIndex={0} role="region" aria-label="News reading test"><table className="data weights"><caption>217 checks of whether a headline was good, bad or nothing for a company</caption>
            <thead><tr><th scope="col">Reader</th><th scope="col">Right</th><th scope="col">Important ones right, of 43</th><th scope="col">Backwards</th><th scope="col">Unimportant ones scored, of 174</th></tr></thead>
            <tbody>{READER_TEST.map(w => <tr key={w[0]}><th scope="row">{w[0]}</th>{w.slice(1).map((v, i) => <td key={i}>{v}</td>)}</tr>)}</tbody></table></div>
          <ul className="plain">
            <li>The rules&rsquo; author marked these headlines, so the result probably flatters the rules. Evidence: weak.</li>
            <li>On 57 stories marked by someone else, the rules got 51 right, scoring nothing 48, and a local AI model (qwen2.5:7b) 52. The rules caught 4 of the 9 important stories and the AI model 7, so the rules miss some news that matters.</li>
            <li>Reading a headline correctly is not the same as predicting a price. No test here shows that news predicts prices.</li>
          </ul>
          <p>The AI model is still there as an option, off unless it is asked for in the settings file. Several headlines about one event count once.</p>
        </section>
        <section className="block"><h2>Pretend trades</h2>
          <ul className="plain">
            <li>An order fills at the first price stamped after it was placed.</li>
            <li>A holding is sold when its price reaches either edge of the 80% range saved when it was bought, when its timeframe ends, or when the signal turns to -0.5 or below.</li>
            <li>Dividends are left out of the portfolio and of the market line beside it.</li>
            <li>If the track record is worse than simple guesses, "Buy" is reduced to "Leaning up" and the app stops buying by itself.</li>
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
            <li><strong>Suggestion thresholds.</strong> A combined <Term k="score">score</Term> of 0.5 or more is needed for "Buy" or "Leaning up", and -0.5 or less for "Leaning down". The saved log and the code call these "Lean buy" and "Lean sell".</li>
            <li><strong>Costs.</strong> 0.4% to buy and later sell a share, for the spread and for changing pounds into dollars.</li>
          </ul>
          <p className="quiet">These are the values the model starts with. The settings file can change them. "Show the maths" on each share page has the numbers used in that forecast.</p>
        </section>
        <section className="block"><h2>What it cannot do</h2>
          <ul className="plain">
            <li>It cannot tell whether a story caused a price move, only that they happened at the same time.</li>
            <li>It only updates while the app is open on your computer.</li>
            <li>It uses free data, which can be late, incomplete or wrong.</li>
            <li>It follows US shares only. No free official source of UK prices was found.</li>
            <li>It has no free source for the date of a company's next results, so it cannot widen the range for them.</li>
            <li>It places no orders and has no link to a real-money account.</li>
          </ul>
          <p>Before sharing this app or using real money, check the data licences and FCA rules first.</p>
        </section>
      </div>
    </>
  );
}
