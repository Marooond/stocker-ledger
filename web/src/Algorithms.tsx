import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { Horizon, LabData, LabDetail, LabJob, LabRow, LabScore, LabStatus, LabTest, Point } from './types';
import { DEMO, send, useApi } from './api';
import { chance, day, HORIZONS, HORIZON_LABEL, isNum, plain, signedPct, stamp } from './format';
import { ErrorBox, Loading, NA, Outdated, Tabs, Term } from './ui';
import { Block, Cell, Head, Table } from './Trading';
import { go } from './route';

const STATUS: Record<LabStatus, string> = {
  draft: 'Draft, not run yet', backtest: 'Being tested on the past', shadow: 'On live trial', active: 'In use', retired: 'Retired',
};
const Status = ({ s }: { s: LabStatus }) => <strong className={`st ${s}`}>{STATUS[s]}</strong>;
const PLAIN: Record<Point, string> = {
  news_scorer: 'Decides how good or bad each story is for a company', factor: 'Adds one more reason a share might do better or worse', volatility: 'Says how big the price moves are likely to be',
  combiner: 'Turns all the factors into one signal', probability: 'Turns the signal into a chance of rising', exit_rule: 'Decides when to sell a pretend holding early',
};
const PERIOD = { choosing: '2018 to 2023', final: 'January 2024 on' };
const frames = (x: Horizon[]) => x.map(h => HORIZON_LABEL[h]).join(', ');
const words = (s: string) => s.replace(/\b(1d|1w|1m)(?=:)/g, h => HORIZON_LABEL[h as Horizon]);
const link = (x: { name: string; version: string }) => go({ page: 'algorithms', name: x.name, version: x.version });

/** Sends one instruction and says what really came back. */
function useAct() {
  const [busy, setBusy] = useState(false), [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const run = async (action: string, body: object, done: string, wait?: number) => {
    setBusy(true); setMsg(null);
    try { const r = await send(`/api/lab/${action}`, body, wait); setMsg({ ok: true, text: DEMO ? 'Demo mode: nothing was changed.' : done }); return DEMO ? null : r as { name?: string; version?: string }; }
    catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : 'It did not work.' }); return null; }
    finally { setBusy(false); }
  };
  return { busy, run, note: <p className={msg ? `notice ${msg.ok ? '' : 'amber'}` : 'sr'} role={msg && !msg.ok ? 'alert' : 'status'}>{msg?.text}</p> };
}

/** Asks how a past test is getting on, and only while one is running. */
function useJob(first: LabJob | null | undefined, tick: number, finished: () => void): [LabJob | null, () => void] {
  const [n, setN] = useState(0), q = useApi<{ job: LabJob | null }>('/api/lab/job', tick + n), job = q.data ? q.data.job : first ?? null, was = useRef(false);
  const running = !!job?.running;
  useEffect(() => {
    if (was.current && !running) finished();
    was.current = running;
    if (!running || DEMO) return;
    const t = window.setTimeout(() => setN(x => x + 1), 1200);
    return () => clearTimeout(t);
  }, [running, q.at]);
  return [job, () => setN(x => x + 1)];
}

function Job({ job, title }: { job: LabJob | null; title?: string }) {
  const act = useAct();
  if (!job || (!job.running && !job.error)) return null;
  const share = job.total ? Math.min(1, job.done / job.total) : 0, who = title ?? job.name;
  return (
    <div className="trade" role="group" aria-label="Past test">
      <h3>{job.running ? `Testing ${who}, ${PERIOD[job.period]}` : `The past test of ${who} did not finish`}</h3>
      {job.running ? <>
        <p>{job.words}. {job.total ? `${chance(share)} done.` : ''} You can leave this page. Closing the app stops the test.</p>
        <div className="bar" role="progressbar" aria-label="Past test progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share * 100)}><i style={{ width: `${share * 100}%` }} /></div>
        <button type="button" className="btn" disabled={act.busy} onClick={() => act.run('stop', {}, 'Stopping.')}>Stop the test</button>{act.note}
      </> : <p>{job.error}.</p>}
    </div>
  );
}

export function AlgorithmsPage({ name, version, tick }: { name?: string; version?: string; tick: number }) {
  return name && version ? <One name={name} version={version} tick={tick} /> : <List tick={tick} />;
}

function List({ tick }: { tick: number }) {
  const q = useApi<LabData>('/api/lab', tick), d = q.data, [job] = useJob(d?.job, tick, q.reload);
  return (
    <>
      <Head title="Algorithm Lab">Add an algorithm, test it on past prices, then run it beside the app. It changes nothing you see elsewhere until it has met every condition and you switch it on.</Head>
      <Outdated error={q.error} at={q.at} />
      {!d ? (q.error ? <ErrorBox what="The Algorithm Lab" message={q.error} retry={q.reload} /> : <Loading what="the Algorithm Lab" />) : <>
        <Job job={job} title={d.algorithms.find(a => a.name === job?.name)?.title} />
        {d.bad.map(b => <p className="notice amber" key={b.folder}><strong>The folder "{b.folder}" could not be read.</strong> {b.why}.</p>)}
        <Block title="Your algorithms">
          {!d.algorithms.length ? <p>None yet. Add one below.</p> : (
            <Table label="Your algorithms" heads={['Algorithm', 'Step it changes', 'Status', 'Conditions met', 'Live results']}>
              {d.algorithms.map(a => <tr role="row" key={`${a.name} ${a.version}`}>
                <th role="rowheader" scope="row"><a href={link(a)}>{a.title}</a><small>Version {a.version}. {frames(a.timeframes)}</small></th>
                <td role="cell" data-l="Step it changes">{a.point_label}</td>
                <td role="cell" data-l="Status"><Status s={a.status} />{a.note && <span className="meta">{a.note}</span>}{a.changed && <span className="stale">The files have changed since you approved them. This page uses the approved copy.</span>}</td>
                <Cell l="Conditions met">{a.conditions ? `${a.met} of ${a.conditions}` : 'Not started'}</Cell>
                <Cell l="Live results">{a.status === 'draft' || a.status === 'backtest' ? 'Not started' : `${a.days} of ${d.needed_days} days`}</Cell>
              </tr>)}
            </Table>
          )}
        </Block>
        <Block title="What is in use now">
          <table className="data left"><thead><tr><th scope="col">Step</th><th scope="col">In use</th></tr></thead>
            <tbody>{d.points.map(p => <tr key={p.key}><th scope="row">{p.label}<small>{PLAIN[p.key]}</small></th><td>{p.in_use}</td></tr>)}</tbody></table>
        </Block>
        <Adding d={d} added={q.reload} />
        <Limits days={d.needed_days} />
        <Block title="What has happened">
          {!d.events.length ? <p>Nothing yet. Every approval, test, switch and failure is listed here and cannot be edited.</p>
            : <ul className="plain">{d.events.map((e, i) => <li key={i}><strong>{e.name} {e.version}.</strong> {e.what}.<span className="meta">{stamp(e.at, true)}</span></li>)}</ul>}
        </Block>
      </>}
    </>
  );
}

function Adding({ d, added }: { d: LabData; added: () => void }) {
  const [point, setPoint] = useState<Point>('factor'), [open, setOpen] = useState(false), [text, setText] = useState(''), [copied, setCopied] = useState(''), act = useAct();
  const step = d.points.find(p => p.key === point);
  const add = async () => {
    const r = await act.run('add', { text }, 'Added as a draft.');
    if (r?.name && r.version) { added(); location.hash = link({ name: r.name, version: r.version }).slice(1); }
  };
  return (
    <Block title="Add an algorithm">
      <div className="two steps">
        <div>
          <h3>1. Ask Claude to write it</h3>
          <p>Choose the step to change. The app makes a full brief for you to paste into Claude. It holds nothing about you or your portfolio.</p>
          <div className="fields"><label>Step to change<select value={point} onChange={e => { setPoint(e.target.value as Point); setOpen(false); setCopied(''); }}>
            {d.points.map(p => <option key={p.key} value={p.key}>{p.label}</option>)}</select></label>
            <button type="button" className="btn" onClick={() => setOpen(true)}>Make the brief</button></div>
          {step && <p className="quiet">{PLAIN[step.key]}.</p>}
          {open && <Brief point={point} copied={copied} setCopied={setCopied} />}
        </div>
        <div>
          <h3>2. Paste the reply here</h3>
          <p>Paste the whole reply with its four files. The app only saves them. Nothing runs until you have read the code and approved it.</p>
          <label className="area">The reply from Claude<textarea rows={8} spellCheck={false} value={text} onChange={e => setText(e.target.value)} placeholder={'=== manifest.json ===\n...'} /></label>
          <p><button type="button" className="btn" disabled={act.busy || !text.trim()} onClick={add}>Add it as a draft</button></p>
          {act.note}
          <p className="quiet">You can also put a folder with the four files in <span className="fx">{d.folder}</span></p>
        </div>
      </div>
    </Block>
  );
}

function Brief({ point, copied, setCopied }: { point: Point; copied: string; setCopied: (s: string) => void }) {
  const q = useApi<{ text: string }>(`/api/lab/brief?point=${point}`, 0), box = useRef<HTMLTextAreaElement>(null);
  if (!q.data) return q.error ? <ErrorBox what="The brief" message={q.error} retry={q.reload} /> : <Loading what="the brief" />;
  const copy = async () => {
    try { await navigator.clipboard.writeText(q.data!.text); setCopied('Copied. Paste it into Claude and add your idea at the top.'); }
    catch { box.current?.select(); setCopied('The browser did not allow copying. The text is selected, so press Ctrl and C.'); }
  };
  return (
    <>
      <label className="area">The brief<textarea ref={box} rows={12} readOnly value={q.data.text} /></label>
      <p><button type="button" className="btn" onClick={copy}>Copy the brief</button></p>
      <p role="status" className="quiet">{copied}</p>
    </>
  );
}

const Limits = ({ days }: { days: number }) => (
  <Block title="What these tests can and cannot show">
    <ul className="plain">
      <li><strong>The past looks better than it was.</strong> Only companies that still trade today are followed, so those that failed or were taken over are missing.</li>
      <li><strong>Past news is not available.</strong> No free archive shows the news as it was seen at the time. Anything that uses news must prove itself live.</li>
      <li><strong>Claude may know what happened.</strong> An AI that writes an algorithm has read about these companies, so a good past result can be memory. The {days} trading days of live results are the fair test.</li>
      <li><strong>Every try raises the bar.</strong> The more versions you test, the more likely one looks good by luck. The app counts them and asks for more each time.</li>
      <li><strong>The <Term k="sandbox">sealed box</Term> is strong, not perfect.</strong> It could have a fault nobody has found yet, which is why you see the code before it runs.</li>
    </ul>
  </Block>
);

function One({ name, version, tick }: { name: string; version: string; tick: number }) {
  const q = useApi<LabDetail>(`/api/lab/algorithm?name=${encodeURIComponent(name)}&version=${encodeURIComponent(version)}`, tick), a = q.data;
  const [job, ask] = useJob(null, tick, q.reload), mine = job && job.name === name && job.version === version ? job : null;
  const back = <p className="more"><a href={go({ page: 'algorithms' })}>All algorithms</a></p>;
  if (!a) return <>{back}{q.error ? <ErrorBox what="This algorithm" message={q.error} retry={q.reload} /> : <Loading what="the algorithm" />}</>;
  return (
    <>
      {back}
      <Head title={a.title}>{a.idea}</Head>
      <Outdated error={q.error} at={q.at} />
      <div className="facts four">
        <div><span className="fl">Status</span><span className="fv small"><Status s={a.status} /></span>{a.note && <span className="meta">{a.note}</span>}</div>
        <div><span className="fl">Step it changes</span><span className="fv small">{a.point_label}</span>{a.weight != null && <span className="meta">Gets {chance(a.weight)} of the total weight</span>}</div>
        <div><span className="fl">Timeframes</span><span className="fv small">{frames(a.timeframes)}</span></div>
        <div><span className="fl">Version</span><span className="fv small">{a.version}</span><span className="meta">Written by: {a.author}</span></div>
      </div>
      <Job job={mine} title={a.title} />
      <Next a={a} busy={!!job?.running} reload={() => { q.reload(); ask(); }} />
      {a.gates.length > 0 && <Gates a={a} />}
      {a.status !== 'draft' && <Results a={a} />}
      {a.status !== 'draft' && <Compare a={a} tick={tick} />}
      <Code a={a} reload={q.reload} />
    </>
  );
}

function Next({ a, busy, reload }: { a: LabDetail; busy: boolean; reload: () => void }) {
  const act = useAct(), [sure, setSure] = useState(false), me = { name: a.name, version: a.version };
  const go = async (action: string, body: object, done: string) => { await act.run(action, { ...me, ...body }, done); setSure(false); reload(); };
  const past = a.tests.choosing, final = a.tests.final, live = !!past?.untestable, unmet = a.gates.filter(g => g.ok !== true).length;
  const Btn = ({ on, no, children }: { on: () => void; no?: boolean; children: ReactNode }) => <button type="button" className="btn" disabled={act.busy || no} onClick={on}>{children}</button>;
  const trial = <Btn on={() => go('shadow', {}, 'The live trial has started.')}>Start the live trial</Btn>;
  return (
    <section className="trade" aria-labelledby="next-h">
      <h2 id="next-h">What to do next</h2>
      {a.status === 'draft' && <p>Read the code below, then approve it at the bottom of the page. Nothing has run yet.</p>}
      {a.status === 'backtest' && !past && <><p>Test it on past prices from {PERIOD.choosing}. It is run once for each version and usually takes a few minutes.</p><Btn no={busy} on={() => go('test', { period: 'choosing' }, 'The test has started.')}>Run the past test</Btn></>}
      {a.status === 'backtest' && past && (live ? <><p>{past.untestable} The live trial is the only fair test, and the bar there is higher.</p>{trial}</> : <>
        {!final && <><p>The period from January 2024 is kept shut so that it stays a fair check. It can be opened once for this version. If you open it, see the result and then change the algorithm, it is no longer a fair check.</p>
          <p><label className="tick"><input type="checkbox" checked={sure} onChange={e => setSure(e.target.checked)} /> I am happy with this version and want to open the final period</label></p>
          <Btn no={!sure || busy} on={() => go('test', { period: 'final' }, 'The final test has started.')}>Open the final period</Btn></>}
        {final && <p>{a.gates.some(g => g.ok === false) ? 'It has failed at least one condition, so this version cannot be switched on. You can still watch it live, or write a better one.' : 'It has passed so far. Next, let it run live beside the app.'}</p>}
        {trial}</>)}
      {a.status === 'shadow' && <><p>It has been making forecasts beside the app since {stamp(a.shadow_from, true)}. They are saved, scored and never used for suggestions.</p>
        <p>{a.gates.some(g => g.ok === false) ? 'It has failed at least one condition below, so this version cannot be switched on as things stand. The trial can still show you how it does.' : unmet ? `The switch opens when every condition below is met. ${unmet} of ${a.gates.length} are not met yet.` : 'Every condition is met. The choice is yours.'}</p>
        <Btn no={unmet > 0} on={() => go('activate', {}, 'It is switched on. New forecasts use it, and old ones keep the version that made them.')}>Switch it on</Btn> <Btn on={() => go('retire', {}, 'The trial has ended.')}>End the trial</Btn></>}
      {a.status === 'active' && <><p>It is making the app's own forecasts at this step. Switching it off brings back the version before it. Old forecasts keep the version that made them.</p>
        <Btn on={() => go('retire', {}, 'It is switched off, and the version before it is back in use.')}>Switch it off and go back</Btn></>}
      {a.status === 'retired' && <><p>It is not running. A new trial starts its {a.point === 'news_scorer' ? 'count of days' : 'live count'} from zero.</p>{past && trial}</>}
      {busy && a.status === 'backtest' && !final && <p className="quiet">Only one past test can run at a time, so the test button waits.</p>}
      {act.note}
    </section>
  );
}

const MARK = { true: ['✓', 'Met', 'up'], false: ['✗', 'Not met', 'down'], null: ['○', 'Not known yet', ''] } as const;
const Gates = ({ a }: { a: LabDetail }) => (
  <Block title="Conditions for the switch">
    <Table label="Conditions for the switch" heads={['Condition', 'Met?', 'Result']}>
      {a.gates.map(g => { const [m, w, c] = MARK[`${g.ok}` as keyof typeof MARK]; return (
        <tr role="row" key={g.label}><th role="rowheader" scope="row">{g.label}</th><td role="cell" data-l="Met?"><strong className={c}><span aria-hidden="true">{m} </span>{w}</strong></td><td role="cell" data-l="Result" className="wide">{words(g.detail)}</td></tr>); })}
    </Table>
    <p className="quiet"><Term k="tval">Strength</Term> says how sure we can be that a result is not luck. {a.tried > 0 && `Versions tested at this step so far: ${a.tried}.`}</p>
  </Block>
);

const f4 = (v: number | null | undefined) => (isNum(v) ? plain(v, 4) : <NA reason="Too few results." />);
const pc = (v: number | null | undefined, dp = 2) => (isNum(v) ? signedPct(v, dp) : <NA reason="Too few results." />);
const t1 = (v: number | null | undefined) => (isNum(v) ? plain(v, 1) : <NA reason="Too few results." />);
/** Rows of one step's scores: label, this version, the version in use, strength (above 0 means this version is ahead). */
function lines(point: Point, r: LabScore): [ReactNode, ReactNode, ReactNode, ReactNode][] {
  const flip = (v: number | null | undefined) => (isNum(v) ? -v : v);
  if (point === 'volatility') return [
    ['How often the price ended inside the 80% range', chance(r.in80_new!), chance(r.in80_old!), ''],
    [<><Term k="rscore">Range score</Term>, compared</>, isNum(r.range_gap_pct) ? `${plain(Math.abs(r.range_gap_pct), 2)}% ${r.range_gap_pct < 0 ? 'better' : 'worse'}` : <NA reason="Too few results." />, 'Baseline', t1(flip(r.range_t))]];
  if (point === 'exit_rule') return [['Return for each trade, compared', pc(r.gap_pct, 3), 'Baseline', t1(r.gap_t)], ['Trades it changed', chance(r.changed ?? 0), '', '']];
  const own: [ReactNode, ReactNode, ReactNode, ReactNode][] = isNum(r.raw_ic) ? [['Its own score, on its own', f4(r.raw_ic), '', t1(r.raw_t)]] : [];
  return [...own, [<Term k="icm">Ranking skill</Term>, f4(r.ic_new), f4(r.ic_old), t1(r.ic_gap_t)], [<Term k="brier">Brier score</Term>, f4(r.brier_new), f4(r.brier_old), t1(flip(r.brier_t))],
    [<Term k="cal">Calibration</Term>, `off by ${chance(r.cal_new ?? 0)}`, `off by ${chance(r.cal_old ?? 0)}`, '']];
}

function Scores({ a, t, live }: { a: LabDetail; t: LabTest; live?: boolean }) {
  return (
    <>
      {HORIZONS.filter(h => t[h]).map(h => { const r = t[h]!; return (
        <div key={h} className="scroll-x" tabIndex={0} role="group" aria-label={`${HORIZON_LABEL[h]} scores`}>
          <table className="data">
            <caption>{HORIZON_LABEL[h]}, from {r.n.toLocaleString('en-GB')} forecasts on {r.days.toLocaleString('en-GB')} days</caption>
            <thead><tr><th scope="col">Measure</th><th scope="col">This version</th><th scope="col">In use</th><th scope="col">Strength</th></tr></thead>
            <tbody>
              {lines(a.point, r).map(([l, x, y, s], i) => <tr key={i}><th scope="row">{l}</th><td>{x}</td><td>{y}</td><td>{s}</td></tr>)}
              {!live && isNum(r.top_pct) && <tr><th scope="row">Best-ranked fifth against the average share, after costs, for each {HORIZON_LABEL[h].replace('1 ', '')}</th><td>{pc(r.top_pct)}</td><td /><td /></tr>}
              {!live && r.deflated && <tr><th scope="row"><Term k="dsr">Sure it is not the best of several lucky tries</Term></th><td>{chance(r.deflated.dsr)}</td><td /><td /></tr>}
            </tbody>
          </table>
          {!!r.years?.length && <details><summary>Ranking skill year by year, {HORIZON_LABEL[h]}</summary><table className="data"><thead><tr><th scope="col">Year</th><th scope="col">This version</th><th scope="col">In use</th></tr></thead>
            <tbody>{r.years.map(([y, n, o]) => <tr key={y}><th scope="row">{y}</th><td>{f4(n)}</td><td>{f4(o)}</td></tr>)}</tbody></table></details>}
        </div>); })}
    </>
  );
}

function Results({ a }: { a: LabDetail }) {
  const [tab, setTab] = useState<'choosing' | 'final' | 'live'>(a.status === 'shadow' || a.status === 'active' ? 'live' : a.tests.final ? 'final' : 'choosing');
  const t = tab === 'live' ? null : a.tests[tab], has = Object.keys(a.live).length > 0;
  return (
    <Block title="Results against the version in use">
      <Tabs label="Which results" panel="lab-results" value={tab} onChange={setTab} items={[{ key: 'choosing', label: PERIOD.choosing }, { key: 'final', label: 'From 2024' }, { key: 'live', label: 'Live' }]} />
      <div role="tabpanel" id="lab-results" aria-labelledby={`lab-results-${tab}`}>
        {tab === 'live' ? (has ? <Scores a={a} t={a.live} live /> : <p>{a.shadow_from ? 'No live forecast has finished yet. The first 1 day result comes after the next trading day.' : 'The live trial has not started.'}</p>)
          : !t ? <p>{tab === 'final' ? 'Still shut. It can be opened once, after the first past test.' : 'Not run yet.'}</p>
          : t.untestable ? <p>{t.untestable}</p> : <Scores a={a} t={t} />}
        {t?.about && <p className="quiet">{day(t.about.from)} to {day(t.about.to)}, {t.about.shares} shares, {t.about.runs.toLocaleString('en-GB')} runs, each using only prices from before that day. Companies that no longer trade are missing. Run on {stamp(t.made_at, true)}.</p>}
      </div>
    </Block>
  );
}

function Compare({ a, tick }: { a: LabDetail; tick: number }) {
  const q = useApi<LabData>('/api/lab', tick), [pick, setPick] = useState('');
  const others: LabRow[] = (q.data?.algorithms ?? []).filter(x => x.point === a.point && x.status !== 'draft' && (x.name !== a.name || x.version !== a.version));
  const b = others.find(x => `${x.name} ${x.version}` === pick);
  return (
    <Block title="Compare two versions">
      {!others.length ? <p>There is no other tested algorithm at this step yet. The results above already compare it with the version in use.</p> : <>
        <div className="fields"><label>Compare with<select value={pick} onChange={e => setPick(e.target.value)}><option value="">Choose one</option>
          {others.map(x => <option key={`${x.name} ${x.version}`} value={`${x.name} ${x.version}`}>{x.title}, version {x.version}</option>)}</select></label></div>
        {b && <Beside a={a} b={b} tick={tick} />}
      </>}
    </Block>
  );
}

function Beside({ a, b, tick }: { a: LabDetail; b: LabRow; tick: number }) {
  const q = useApi<LabDetail>(`/api/lab/algorithm?name=${encodeURIComponent(b.name)}&version=${encodeURIComponent(b.version)}`, tick), o = q.data;
  if (!o) return q.error ? <ErrorBox what="The other version" message={q.error} retry={q.reload} /> : <Loading what="the other version" />;
  const sets: [string, LabTest | undefined, LabTest | undefined][] = [[PERIOD.choosing, a.tests.choosing, o.tests.choosing], [PERIOD.final, a.tests.final, o.tests.final], ['Live', a.live, o.live]];
  const cell = (r: LabScore | undefined, i: number) => { const l = r && lines(a.point, { ...r, raw_ic: null })[i]; return l ? <>{l[1]}{l[3] !== '' && <small>strength {l[3]}</small>}</> : <span className="quiet">No result</span>; };
  const rows = sets.flatMap(([w, x, y]) => HORIZONS.filter(h => x?.[h] || y?.[h]).flatMap(h => lines(a.point, { ...(x?.[h] ?? y![h]!), raw_ic: null }).map((l, i) => (
    <tr key={`${w}${h}${i}`}><th scope="row">{l[0]}<small>{w}, {HORIZON_LABEL[h]}</small></th><td>{cell(x?.[h], i)}</td><td>{cell(y?.[h], i)}</td></tr>))));
  return (
    <>
      <div className="scroll-x" tabIndex={0} role="group" aria-label="Two versions side by side"><table className="data">
        <thead><tr><th scope="col">Measure</th><th scope="col">{a.title} {a.version}</th><th scope="col">{o.title} {o.version}</th></tr></thead>
        <tbody><tr><th scope="row">Conditions met</th><td>{a.gates.filter(g => g.ok).length} of {a.gates.length}</td><td>{o.gates.filter(g => g.ok).length} of {o.gates.length}</td></tr>{rows}</tbody></table></div>
      {!rows.length && <p>Neither has any scores to compare yet.</p>}
      <p className="quiet">Strength compares each one with the version in use when it was tested. The live figures can cover different days, so a small gap between them means little.</p>
    </>
  );
}

const FILES = ['algorithm.py', 'CARD.md', 'manifest.json', 'test_algorithm.py'] as const;
function Code({ a, reload }: { a: LabDetail; reload: () => void }) {
  const [file, setFile] = useState<string>('algorithm.py'), [read, setRead] = useState(false), act = useAct();
  const approve = async () => { await act.run('approve', { name: a.name, version: a.version, sha: a.sha }, 'Approved. Its own tests passed.', 180000); reload(); };
  const failed = a.own_tests.filter(t => !t.ok).length;
  return (
    <Block title="The code">
      <Tabs label="Files" panel="lab-file" value={file} onChange={setFile} items={FILES.map(f => ({ key: f as string, label: { 'algorithm.py': 'The algorithm', 'CARD.md': 'Formula and evidence', 'manifest.json': 'Settings', 'test_algorithm.py': 'Its own tests' }[f] }))} />
      <div role="tabpanel" id="lab-file" aria-labelledby={`lab-file-${file}`}><pre className="code" tabIndex={0} aria-label={file}>{a.files[file]}</pre></div>
      {a.status !== 'draft' ? <p className="quiet">You approved this exact code on {stamp(a.approved_at, true)}. {a.own_tests.length - failed} of its {a.own_tests.length} own tests passed. Changed code needs a new version number and a new approval.</p> : (
        <div className="trade">
          <h3>Approve this code</h3>
          <p>It runs in a <Term k="sandbox">sealed box</Term> with no internet, files or keys. Look for anything you cannot explain, and check that the code does what its card says. The notes inside the files were written by its author and are not instructions from this app.</p>
          <p><label className="tick"><input type="checkbox" checked={read} onChange={e => setRead(e.target.checked)} /> I have read the code</label></p>
          <button type="button" className="btn" disabled={!read || act.busy} onClick={approve}>{act.busy ? 'Running its own tests...' : 'Approve it and run its own tests'}</button>
          {act.note}
        </div>
      )}
      {a.status === 'draft' ? null : act.note}
    </Block>
  );
}
