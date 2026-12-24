import type { Accounts, ShareDetail } from './types';
import { chance, day, isNum, plain } from './format';
import { NA, Term } from './ui';
import { BLUE } from './PriceChart';
import { go } from './route';

const NAMES: Record<string, string> = {
  revenue: 'Sales', operating_profit: 'Operating profit', net_profit: 'Profit for shareholders', reported_profit: 'Yearly profit', total_assets: 'Total assets',
  equity: "Shareholders' money", all_equity: "Shareholders' money", debt: 'Debt', cash: 'Cash and short-term investments', minorities: 'Owned by outside investors in its subsidiaries', shares: 'Number of shares',
};
const SIGN: Record<string, string> = { USD: '$', GBP: '£', EUR: '€' };

function big(v: number, currency: string | null): string {
  const a = Math.abs(v), [n, word] = a >= 1e12 ? [a / 1e12, ' trillion'] : a >= 1e9 ? [a / 1e9, ' billion'] : [a / 1e6, ' million'];
  return `${v < 0 ? '-' : ''}${currency ? SIGN[currency] ?? `${currency} ` : ''}${plain(n, 1)}${word}`;
}
const place = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] ?? 'th'}`;

/** Every company in the sector on one line, better to the right. The table of figures below holds the same numbers. */
function Dots({ m, me, peers }: { m: Accounts['measures'][number]; me: string; peers: Accounts['peers'] }) {
  const pts = peers.flatMap(p => (isNum(p.values[m.key]) ? [{ t: p.ticker, v: p.values[m.key]! * (m.higher_is_better ? 1 : -1) }] : []));
  if (pts.length < 2) return null;
  const lo = Math.min(...pts.map(p => p.v)), hi = Math.max(...pts.map(p => p.v)), X = (v: number) => 9 + ((v - lo) / (hi - lo || 1)) * 182;
  return (
    <svg className="dots" viewBox="0 0 200 22" aria-hidden="true">
      <line x1="4" x2="196" y1="11" y2="11" stroke="#c9c9c9" />
      {pts.filter(p => p.t !== me).map(p => <circle key={p.t} cx={X(p.v)} cy="11" r="4.5" fill="#fff" stroke="#5a5a5a" strokeWidth="1.5" />)}
      {pts.filter(p => p.t === me).map(p => <circle key={p.t} cx={X(p.v)} cy="11" r="7" fill={BLUE} stroke="#fff" strokeWidth="2" />)}
    </svg>
  );
}

export function AccountsBlock({ d, sector }: { d: ShareDetail; sector: string }) {
  const a = d.accounts, f = d.forecasts?.[0]?.factors.find(x => x.key === 'quality'), name = d.share.name;
  if (!a) return <NA block reason={f?.reason ?? 'The company accounts have not arrived yet.'} />;
  const best = (m: Accounts['measures'][number]) => (isNum(m.rank) && isNum(m.of) ? Math.round(m.of - m.rank + 1) : null);
  const level = !isNum(a.z) ? null : a.z > 0.5 ? 'stronger than most of' : a.z < -0.5 ? 'weaker than most of' : 'around the middle of';
  return (
    <>
      <p>{level ? <>Taken together, {name}'s profitability, {a.bank ? 'safety cushion' : 'debt'} and price put it <strong>{level}</strong> its group ({sector}). Its <Term k="z">score</Term> is <span className="num">{plain(a.z!, 2)}</span>.</>
        : <NA block reason={a.reason ?? 'Too few figures to give a score.'} />}</p>
      {level && a.reason && <p className="notice amber">{a.reason}</p>}
      <table className="data quality">
        <caption>How {name} compares with the {a.peers.length - 1} other companies followed in this group</caption>
        <thead><tr><th scope="col">Measure</th><th scope="col">{name}</th><th scope="col">Place</th><th scope="col">Worse to better</th></tr></thead>
        <tbody>{a.measures.map(m => (
          <tr key={m.key}><th scope="row">{m.name}<small>{m.title}{m.higher_is_better ? '' : '. Lower is better, and below zero means more cash than debt'}</small></th>
            <td className="num">{isNum(m.value) ? chance(m.value) : <NA reason={m.reason ?? 'Not in the accounts.'} />}</td>
            <td className="num">{best(m) ? `${place(best(m)!)} of ${m.of}` : <NA reason={m.reason ?? 'Not ranked.'} />}</td>
            <td><Dots m={m} me={d.share.ticker} peers={a.peers} /></td></tr>))}</tbody>
      </table>
      <p className="quiet">The blue dot is {name}. This is about the business, not about next week: it has no weight in the 1-day forecast, 5% at 1 week and 20% at 1 month. In our own test on the US shares it did not work. <a href={go({ page: 'about' })}>See the test</a></p>
      <details className="maths"><summary>See the figures, every company compared, and the check against official filings</summary>
        <div className="scroll" tabIndex={0} role="region" aria-label="Every company compared"><table className="data"><caption>Every company in the group</caption>
          <thead><tr><th scope="col">Company</th>{a.measures.map(m => <th scope="col" key={m.key}>{m.name}</th>)}</tr></thead>
          <tbody>{a.peers.map(p => <tr key={p.ticker}><th scope="row">{p.ticker === d.share.ticker ? <strong>{p.name}</strong> : <a href={go({ page: 'share', ticker: p.ticker })}>{p.name}</a>}</th>
            {a.measures.map(m => <td key={m.key} className="num">{isNum(p.values[m.key]) ? chance(p.values[m.key]!) : 'Not available'}</td>)}</tr>)}</tbody></table></div>
        <table className="data"><caption>Figures from the latest accounts. Profit and sales cover twelve months.</caption>
          <thead><tr><th scope="col">Figure</th><th scope="col">Amount</th><th scope="col">Up to</th></tr></thead>
          <tbody>{a.figures.map(x => <tr key={x.key}><th scope="row">{NAMES[x.key] ?? x.key}</th><td className="num">{big(x.value, x.currency)}</td><td className="num">{day(x.as_of)}</td></tr>)}
            {isNum(a.market_value) && <tr><th scope="row">Market value now<small>Price multiplied by the number of shares</small></th><td className="num">{big(a.market_value, a.market_value_currency)}</td><td>Now</td></tr>}</tbody></table>
        <h3>Check against official filings</h3>
        {a.checks.length ? <ul className="plain">{a.checks.map(c => <li key={c.item}><strong>{c.ok ? 'Matches.' : 'Does not match, so it is not used.'}</strong> {NAMES[c.item]} to {day(c.as_of)}: {big(c.ours, c.currency)} here, {big(c.official, c.currency)} in the <a href={c.url} target="_blank" rel="noopener noreferrer">{c.form} filed on {day(c.filed)}</a>.</li>)}</ul>
          : <p>Not checked. {a.files_in_us ? 'The US regulator has no matching figure from the last 15 months.' : 'This company does not file its accounts with the US regulator, which is the only free official source the app can read.'}</p>}
        <p className="quiet">The figures come from Yahoo Finance, which is not an official source{a.fetched_at ? `, and were fetched on ${day(a.fetched_at.slice(0, 10))}` : ''}. Only yearly profit, shareholders' money and total assets can be checked. Companies follow different accounting rules in the UK and the US, so small gaps between them mean little.</p>
      </details>
    </>
  );
}
