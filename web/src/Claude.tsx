import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import type { ClaudeData, ClaudeOpinion, ClaudeRead, ClaudeScore, ClaudeSettings, ClaudeShare, Horizon, ViewWord } from './types';
import { DEMO, send, useApi } from './api';
import { chance, HORIZONS, HORIZON_LABEL, isNum, plain, stamp } from './format';
import { ErrorBox, Ext, Loading, NA, Outdated, Term } from './ui';
import { Block, Cell, Head, Table } from './Trading';
import { go } from './route';
import './claude.css';

const n0 = (v: number) => plain(v, 0);
const many = (n: number, one: string, more: string) => `${n0(n)} ${n === 1 ? one : more}`;
/** claude-haiku-5-5 becomes Haiku 5.5. Anything else is shown as it came. */
const modelName = (id: string) => { const m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/.exec(id); return m ? `${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}${m[3] ? `.${m[3]}` : ''}` : id; };

/** Sends one instruction and shows what came back, refusals included. */
function usePost(after: () => void) {
  const [busy, setBusy] = useState(false), [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const run = async (path: string, body: object, done: (r: { asked?: number }) => string) => {
    setBusy(true); setMsg(null);
    try { const r = await send(path, body) as { asked?: number }; setMsg({ ok: true, text: DEMO ? 'Demo mode: nothing was sent or changed.' : done(r) }); after(); return r; }
    catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : 'It did not work.' }); return null; }
    finally { setBusy(false); }
  };
  return { busy, run, setMsg, note: <p className={msg ? `notice ${msg.ok ? '' : 'amber'}` : 'sr'} role="status">{msg?.text}</p> };
}
function useEvery(ms: number | null, f: () => void) {
  useEffect(() => { if (DEMO || ms === null) return; const t = setInterval(f, ms); return () => clearInterval(t); }, [ms, f]);
}

const Lean = ({ word, children }: { word: ViewWord; children: ReactNode }) => {
  const up = word === 'up' || word === 'strong_up', down = word === 'down' || word === 'strong_down';
  return <span className={`cl-word ${up ? 'up' : down ? 'down' : ''}`}><span aria-hidden="true">{up ? '▲' : down ? '▼' : '●'} </span>{children}</span>;
};
function Reading({ x }: { x: { direction: number | null; reason: string | null; size?: string | null } }) {
  const v = x.direction, flat = !isNum(v) || Math.abs(v) < 0.05 || x.size === 'none';
  return <><Lean word={flat ? 'none' : v > 0 ? 'up' : 'down'}>{flat ? 'No effect' : v > 0 ? 'Good' : 'Bad'}</Lean>{!flat && x.size && <>, {x.size} effect</>}{x.reason && <span className="meta">{x.reason}</span>}</>;
}
const ClaudeSaid = ({ r }: { r: ClaudeRead }) => r.claude ? <Reading x={r.claude} /> : r.reject_reason ? <>Answer not used<span className="meta">{r.reject_reason}</span></> : <>Not read yet</>;
const RulesSaid = ({ r }: { r: ClaudeRead }) => r.rules ? <Reading x={r.rules} /> : <>Not scored<span className="meta">No rule fitted this headline</span></>;

/** What the state means and what to do about it, in our own words. The app's words are used only for a fault. */
function Status({ d }: { d: ClaudeData }) {
  const s = d.status, until = stamp(s.resets_at ?? (s.state === 'cap' ? d.use.frees_at : null)), plan = s.plan && s.plan !== 'unknown' ? s.plan[0].toUpperCase() + s.plan.slice(1) : null;
  const signIn = <>Open a terminal, type <code>claude</code> and sign in with your Claude account.</>;
  const say: Record<string, [string, ReactNode]> = {
    ready: ['Ready', <>{plan ? <>Signed in. Your plan: {plan}.</> : 'Signed in. Claude did not say which plan you have.'}</>],
    off: ['Off', <>Nothing is sent to Claude. The rest of the app works as usual.{d.settings.on && <> It is switched off in the app&rsquo;s settings file, so the switch below has no effect.</>}</>],
    starting: ['Starting', <>Checking that Claude is installed and signed in.</>],
    missing: ['Not installed', <>This needs <Ext url="https://claude.com/claude-code">Claude Code</Ext> on this computer. {signIn}</>],
    signed_out: ['Signed out', signIn],
    api_key: ['Stopped', <>Claude Code on this computer is using an API key, which is billed for each use. This app only uses your Claude plan. Open a terminal, type <code>claude</code>, then <code>/login</code>, and choose your Claude account.</>],
    limit: ['Waiting', <>Your Claude plan has reached its limit{until ? <> until <strong className="num">{until}</strong></> : '. Claude did not say when it ends'}. The app never uses paid extra usage.</>],
    cap: ['Waiting', <>The app has reached your cap of {many(d.use.cap, 'call', 'calls')} in 5 hours{until ? <>. The next call is free at <strong className="num">{until}</strong></> : ''}. You can raise the cap below.</>],
  };
  const [head, body] = say[s.state] ?? ['Not working', s.words || 'The app gave no reason.'];
  return (
    <section className="cl-status" aria-label="Status">
      <p role="status"><strong className={s.state === 'ready' ? 'up' : s.state === 'off' || s.state === 'starting' ? '' : 'stale'}>{head}.</strong> {body}</p>
      {d.use.saving && s.state === 'ready' && <p className="notice amber">{isNum(d.use.plan_used) ? `${plain(d.use.plan_used * 100, 0)}%` : 'Most'} {PLAN.find(x => d.use.plan_kind?.startsWith(x[0]))?.[1] ?? 'of your plan'} is used, so the app has stopped asking Claude by itself. The rest is left for your chats. You can still press Ask.</p>}
      {s.busy ? <p>Now {s.busy.kind === 'read' ? `reading ${many(s.busy.items, 'headline', 'headlines')}` : `weighing up ${many(s.busy.items, 'share', 'shares')}`}.</p>
        : d.queue.stories + d.queue.shares > 0 && s.state !== 'off' && <p className="meta">Waiting: {many(d.queue.stories, 'headline', 'headlines')} and {many(d.queue.shares, 'share', 'shares')}.</p>}
      {s.version && <p className="meta">Claude Code version {s.version}</p>}
    </section>
  );
}

type Post = ReturnType<typeof usePost>;
function CapAndModel({ d, post }: { d: ClaudeData; post: Post }) {
  const [model, setModel] = useState(d.settings.model), [cap, setCap] = useState(String(d.settings.per_5h));
  const ok = /^\d+$/.test(cap.trim()) && Number(cap) >= 1 && Number(cap) <= 500;
  return (
    <form onSubmit={(e: FormEvent) => { e.preventDefault(); if (ok) post.run('/api/claude/settings', { model, per_5h: Number(cap) }, () => 'Saved.'); }}>
      <div className="fields">
        <label>Model<select value={model} aria-describedby="cl-model" onChange={e => setModel(e.target.value as ClaudeSettings['model'])}>{d.models.map(m => <option key={m.key} value={m.key}>{m.key === 'fast' ? 'Fast' : 'Stronger'}, {m.name}</option>)}</select></label>
        <label>Most calls in 5 hours<input inputMode="numeric" value={cap} aria-invalid={!ok} aria-describedby="cl-cap" onChange={e => setCap(e.target.value)} /></label>
        <button className="btn" disabled={post.busy || !ok}>Save</button>
      </div>
      <p className="quiet" id="cl-model">{d.models.find(m => m.key === model)?.line}</p>
      <p className={ok ? 'quiet' : 'notice amber'} id="cl-cap" role={ok ? undefined : 'alert'}>{ok ? 'The cap leaves room in your plan for your own chats and other apps, whose use it cannot count. One call covers several headlines or shares.' : 'Type a whole number from 1 to 500.'}</p>
    </form>
  );
}

function Settings({ d, reload }: { d: ClaudeData; reload: () => void }) {
  const post = usePost(reload), s = d.settings;
  const flip = (k: 'on' | 'auto', label: string) => <p><label className="tick"><input type="checkbox" checked={s[k]} disabled={post.busy} onChange={e => post.run('/api/claude/settings', { [k]: e.target.checked }, () => 'Saved.')} /> {label}</label></p>;
  return (
    <Block title="Settings"><div className="cl-set">
      {flip('on', 'Use Claude')}
      {flip('auto', 'Check news by itself as it arrives')}
      <CapAndModel key={`${s.model} ${s.per_5h}`} d={d} post={post} />
      {post.note}
    </div></Block>
  );
}

const PLAN: [string, string][] = [['five_hour', 'of the 5-hour limit'], ['seven_day', 'of the weekly limit']];
function Use({ u, full }: { u: ClaudeData['use']; full: boolean }) {
  const t = u.today, secs = (v: number | null) => (isNum(v) ? `${plain(v, 1)} s` : 'None yet');
  return (
    <Block title="What it has used">
      <div className="facts four">
        <div><span className="fl">Calls in the last 5 hours</span><span className="fv num">{n0(u.calls)} of {n0(u.cap)}</span><span className="meta">Your cap</span></div>
        <div><span className="fl">Share of your plan used</span>{full ? <><span className="fv">All of it</span><span className="meta">Until it resets</span></> : isNum(u.plan_used) ? <><span className="fv num">{plain(u.plan_used * 100, 0)}%</span><span className="meta">{PLAN.find(x => u.plan_kind?.startsWith(x[0]))?.[1] ?? 'as Claude reports it'}, your own chats included</span></> : <span className="meta">Claude has not reported it yet. To see it, type /usage in Claude Code.</span>}</div>
        <div><span className="fl">Tokens today</span><span className="fv num">{n0(t.input_tokens + t.output_tokens)}</span><span className="meta num">{n0(t.input_tokens)} sent, {n0(t.output_tokens)} received</span></div>
        <div><span className="fl">Typical time for a call</span><span className="fv num">{secs(u.seconds.read)}</span><span className="meta num">to read headlines. For views: {secs(u.seconds.view)}</span></div>
      </div>
      <p className="quiet">Today: {many(t.calls, 'call', 'calls')}, {many(t.stories, 'headline', 'headlines')} read and {many(t.shares, 'share', 'shares')} weighed up. Tokens are the pieces of text that a plan counts.</p>
    </Block>
  );
}

const FEW = 10;
const More = ({ n, all, set, what }: { n: number; all: boolean; set: (v: boolean) => void; what: string }) => n > FEW ? <button type="button" className="btn" onClick={() => set(!all)}>{all ? 'Show fewer' : `Show all ${n} ${what}`}</button> : null;

function Views({ views }: { views: ClaudeOpinion[] }) {
  const [all, setAll] = useState(false);
  return (
    <Block title="Latest views">
      {!views.length ? <p>Claude has not given a view yet. It is asked about a share once there is recent news about it.</p> : <div className="cl-views">
        <p className="quiet">Claude picks the word. The app turns it into the chance of rising shown below it. That chance includes the market&rsquo;s small usual rise, so "down" can still show a little over 50%.</p>
        <Table label="Latest views from Claude" heads={['Share', ...HORIZONS.map(h => HORIZON_LABEL[h]), 'Why', 'Strongest reason against']}>
          {(all ? views : views.slice(0, FEW)).map(v => (
            <tr role="row" key={v.ticker + v.made_at}>
              <th role="rowheader" scope="row"><a href={go({ page: 'share', ticker: v.ticker })}>{v.name}</a><small className="num">{stamp(v.made_at)}</small></th>
              {HORIZONS.map(h => { const x = v.views[h]; return <Cell key={h} l={HORIZON_LABEL[h]}>{x ? <><Lean word={x.word}>{x.words}</Lean>{isNum(x.p_up) && <span className="meta">{chance(x.p_up)}</span>}</> : 'None given'}</Cell>; })}
              <td role="cell" data-l="Why" className="wide">{v.why || 'None given'}</td>
              <td role="cell" data-l="Strongest reason against" className="wide">{v.against || 'None given'}</td>
            </tr>))}
        </Table>
        <More n={views.length} all={all} set={setAll} what="views" />
      </div>}
    </Block>
  );
}

function Reads({ d }: { d: ClaudeData }) {
  const [only, setOnly] = useState(false), [all, setAll] = useState(false);
  const diff = d.reads.filter(r => r.same === false), list = only ? diff : d.reads, a = d.agreement;
  return (
    <Block title="What Claude read, beside the rules">
      {!d.reads.length ? <p>Claude has not read a headline yet.</p> : <div className="cl-reads">
        <div className="cl-top"><p>{a.both ? <>They agreed on <strong className="num">{n0(a.same)} of {n0(a.both)}</strong> headlines that both have scored.</> : 'No headline has been scored by both yet.'}</p>
          <div className="seg" role="group" aria-label="Which headlines to show">
            <button type="button" aria-pressed={!only} onClick={() => setOnly(false)}>All headlines</button><button type="button" aria-pressed={only} onClick={() => setOnly(true)}>Where they differ ({diff.length})</button></div></div>
        {!list.length ? <p className="quiet">None of the latest headlines were read differently.</p> : <Table label="Headlines as Claude and the rules read them" heads={['Headline', 'Claude', 'The rules', 'Result']}>
          {(all ? list : list.slice(0, FEW)).map(r => (
            <tr role="row" key={r.id} className={r.same === false ? 'cl-diff' : ''}>
              <th role="rowheader" scope="row"><Ext url={r.url}>{r.title}</Ext><small>{r.source || 'Source not given'}, {r.at ? `read ${stamp(r.at)}` : 'time not given'}{r.tickers.length > 0 && `. ${r.tickers.join(', ')}`}</small></th>
              <td role="cell" data-l="Claude"><ClaudeSaid r={r} /></td>
              <td role="cell" data-l="The rules"><RulesSaid r={r} /></td>
              <td role="cell" data-l="Result">{r.same === false ? <span className="cl-differ">They differ</span> : r.same ? 'The same' : 'Not compared'}</td>
            </tr>))}
        </Table>}
        <More n={list.length} all={all} set={setAll} what="headlines" />
      </div>}
    </Block>
  );
}

const VERDICT: Record<ClaudeScore['verdict'], string> = { early: 'Too early to tell', better: 'Claude did better than the app', worse: 'The app did better than Claude', no_difference: 'No clear difference' };
const NEEDED: Record<Horizon, number> = { '1d': 60, '1w': 60, '1m': 210 };
function Against({ record }: { record: ClaudeData['record'] }) {
  return (
    <Block title="Has Claude done better than the app?">
      <p className="quiet">Both are marked on the same saved forecasts, once the real price is known. Lower <Term k="brier">chance scores</Term> are better. A verdict needs 60 days of results, or 210 at 1 month because those forecasts overlap, and a gap at least 3 times its likely error.</p>
      <Table label="Claude's record against the app" heads={['Method', 'Timeframe', 'Forecasts checked', 'Days', "Claude's score", "The app's score", 'Verdict']}>
        {([['claude', "Claude's view"], ['claude_news', 'Claude reads the news']] as const).flatMap(([k, name]) => HORIZONS.map(h => {
          const r = record[k]?.[h], got = r && r.n > 0 ? r : null, score = (v: number | null | undefined) => (isNum(v) ? plain(v, 4) : 'None yet');
          return (
            <tr role="row" key={k + h}>
              <th role="rowheader" scope="row">{name}</th><Cell l="Timeframe">{HORIZON_LABEL[h]}</Cell><Cell l="Forecasts checked">{n0(got?.n ?? 0)}</Cell><Cell l="Days">{n0(got?.days ?? 0)} of {n0(got?.needed ?? NEEDED[h])}</Cell>
              <Cell l="Claude's score">{score(got?.brier)}</Cell><Cell l="The app's score">{score(got?.app_brier)}</Cell><Cell l="Verdict"><strong>{VERDICT[got?.verdict ?? 'early']}</strong></Cell>
            </tr>);
        }))}
      </Table>
    </Block>
  );
}

const asked = (r: { asked?: number }) => r.asked ? 'Asked. The answer appears here by itself.' : 'Asked. No share is due, so Claude reads the waiting headlines.';

export function ClaudePage({ version }: { version: number }) {
  const q = useApi<ClaudeData>('/api/claude', version), d = q.data, ask = usePost(q.reload);
  const [quick, setQuick] = useState(false);  // just after an ask, so the answer shows soon
  useEffect(() => { if (!quick) return; const t = setTimeout(() => setQuick(false), 90000); return () => clearTimeout(t); }, [quick]);
  useEvery(quick || d && (d.status.busy || d.status.state === 'starting') ? 4000 : 60000, q.reload);
  return (
    <>
      <Head title="Claude">A second opinion on the news and the shares, from Claude, through your own Claude plan.</Head>
      <Outdated error={q.error} at={q.at} />
      {!d ? (q.error ? <ErrorBox what="The Claude page" message={q.error} retry={q.reload} /> : <Loading what="Claude" />) : (
        <>
          <Status d={d} />
          <div className="cl-ask"><button type="button" className="btn" disabled={ask.busy} onClick={async () => { if (await ask.run('/api/claude/ask', {}, asked)) setQuick(true); }}>Ask Claude now</button><span className="meta">Counts towards your cap.</span></div>
          {ask.note}
          <div className="notice cl-sent">
            <p><strong>This uses your own Claude plan, shared with your chats.</strong> Headlines and the app&rsquo;s own scores are sent to Anthropic. Prices and your pretend portfolio are never sent.</p>
            <p>Claude&rsquo;s views do not change the suggestions, the pretend trades or the official log.</p>
          </div>
          <Settings d={d} reload={q.reload} />
          <Use u={d.use} full={d.status.state === 'limit'} />
          <Views views={d.views} />
          <Reads d={d} />
          <Against record={d.record} />
        </>
      )}
    </>
  );
}

/** The block on a share page. */
export function ClaudeView({ ticker, version, h }: { ticker: string; version: number; h: Horizon }) {
  const q = useApi<ClaudeShare>(`/api/claude/share/${encodeURIComponent(ticker)}`, version), d = q.data, ask = usePost(q.reload);
  const [wait, setWait] = useState<{ since: string | null; until: number } | null>(null), made = d?.view?.made_at ?? null;
  useEvery(wait ? 4000 : null, q.reload);
  useEffect(() => {
    if (!wait) return;
    if (made !== wait.since) { setWait(null); ask.setMsg({ ok: true, text: 'A new view has arrived.' }); }
    else if (Date.now() > wait.until) { setWait(null); ask.setMsg({ ok: false, text: 'No new view has arrived yet. The Claude page shows what it is doing.' }); }
  }, [q.at, made, wait]);
  const v = d?.view, x = v?.views[h];
  return (
    <Block title={`Claude's view, ${HORIZON_LABEL[h]}`}>
      <Outdated error={q.error} at={q.at} />
      {!d ? (q.error ? <ErrorBox what="Claude's view" message={q.error} retry={q.reload} /> : <Loading what="Claude's view" />) : (
        <>
          {!v || !x ? <NA block reason={d.why_none || (v ? 'Claude gave no view for this timeframe.' : d.words)} /> : <>
            <div className="three cl-one">
              <article><h3>Which way it leans</h3><p className="pmid"><Lean word={x.word}>{x.words}</Lean></p><p>{isNum(x.p_up) ? <>The app turns that into a <strong className="num">{chance(x.p_up)}</strong> chance of rising{x.p_up > 0.5 && x.word.endsWith('down') ? ', which includes the market’s small usual rise' : ''}.</> : 'No chance has been worked out from it.'}</p></article>
              <article><h3>Why</h3><p>{v.why || 'None given.'}</p></article>
              <article><h3>Strongest reason against</h3><p>{v.against || 'None given.'}</p></article>
            </div>
            <p className="quiet">Made {stamp(v.made_at, true)} by {modelName(v.model)}. It does not change the suggestion above.</p>
          </>}
          {d.stories.length > 0 && <details><summary>{many(d.stories.length, 'recent headline', 'recent headlines')}, and how Claude read {d.stories.length === 1 ? 'it' : 'them'}</summary><ul>{d.stories.map(r => (
            <li key={r.id} className="storyline"><span className="hl"><Ext url={r.url}>{r.title}</Ext></span><span className="meta">{r.source || 'Source not given'}, {r.at ? `read ${stamp(r.at, true)}` : 'time not given'}</span><div><ClaudeSaid r={r} /></div></li>))}</ul></details>}
          {v && x && !d.can_ask && !wait && <p className="quiet">{d.state === 'ready' ? 'Claude is already looking at this share, or there is no recent news for it to weigh up.' : d.words}</p>}
          <div className="cl-ask"><button type="button" className="btn" disabled={ask.busy || !!wait || !d.can_ask} onClick={async () => { const r = await ask.run('/api/claude/ask', { ticker }, asked); if (r?.asked && !DEMO) setWait({ since: made, until: Date.now() + 90000 }); }}>Ask Claude about this share</button><a href="#/claude">See all of Claude&rsquo;s views</a></div>
          {ask.note}
        </>
      )}
    </Block>
  );
}
