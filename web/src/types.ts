export type Horizon = '1d' | '1w' | '1m';
export type Range = [number, number];
export type Unit = 'pence' | 'pounds' | 'dollars' | 'index' | null | undefined;

export interface MiniForecast { p_up: number | null; range80: Range | null; mid: number | null }
export interface Suggestion { label: string; horizon: Horizon | null; reason: string | null; confidence?: string | null }
export interface Plan {
  label: string; reason: string; grade: string; p_beat_cost: number; confidence: { level: string; why: string };
  buy: { limit: number; valid_until: string } | null; sell: { lower: number; upper: number; by: string; signal: number };
}

export interface ShareRow {
  ticker: string; name: string; market: string; category: string;
  price: number | null; currency: string | null; unit: Unit; change_pct: number | null;
  price_time: string | null; delay_label: string | null; stale: boolean; grade: string | null; moved?: boolean;
  forecasts: Record<Horizon, MiniForecast | null> | null;
  suggestion: Suggestion | null;
  by_method?: Record<string, Partial<Record<Horizon, MiniForecast>>>;
  /** Up to 30 recent daily closes, oldest first. */
  spark?: number[];
  /** Optional: not in the contract yet. */
  price_reason?: string | null; forecast_reason?: string | null; source?: string | null;
}

export interface IndexRow {
  id: string; name: string; price: number | null; change_pct: number | null;
  price_time: string | null; delay_label: string | null; stale: boolean; reason?: string | null;
}

export interface Overview {
  app_name: string; now: string; categories: { key: string; label: string }[]; indices: IndexRow[];
  lead_ticker: string | null; offline_gap: { hours: number } | null; shares: ShareRow[]; unseen_alerts?: number; record_warnings?: Horizon[];
  since?: Since | null; live?: { prices_at: string | null; news_at: string | null; unread: number; models: boolean; models_why: string | null; reader?: 'rules' | 'ai'; price_key?: boolean } | null;
}
/** What changed between the end of the last visit and now. */
export interface Since {
  at: string; stories: number; scored: number; inside: number;
  shares: { ticker: string; name: string; unit: Unit; price_then: number; price_now: number; change_pct: number; p_then: number | null; p_now: number; label_then: string; label_now: string }[];
}

export interface StudyRow { in80?: number; in95?: number; gain?: number; t: number; ic?: number; passes?: boolean }
export interface MethodsData {
  default: string;
  methods: { key: string; changes: 'range' | 'direction' | null; study: Partial<Record<Horizon, StudyRow>>; live: Partial<Record<Horizon, { n: number; days: number; in80: number; brier: number; score: number }>> }[];
}
/** Day the range was set, day it was for, price then, low and high of the 80% range, real price at the end. */
export type ReplayRow = [string, string, number, number, number, number];
export interface PastData {
  unit: Unit; replay: Partial<Record<Horizon, Record<string, ReplayRow[]>>> | null | undefined; replay_why: string | null;
  /** by: method -> chance of rising, low and high of the 80% range */
  saved: { horizon: Horizon; made_at: string; base_price: number; target_date: string; status: 'scored' | 'no_price' | null; final_price: number | null; reason: string | null; by: Record<string, [number, number, number]> }[];
}

export interface Story {
  id: string; title: string; summary: string | null; url: string | null; source: string | null; domain: string | null;
  published_at: string | null; seen_at: string | null; tickers: string[]; affects?: string[] | null; categories: string[];
  direction: number | null; breaking: boolean; credibility: number | null; kind: string;
  scored: boolean; unscored_reason: string | null; copies: number; minor?: boolean; tone?: number | null;
}

export interface Factor {
  key: string; label: string; weight: number; z: number | null; contribution: number;
  available: boolean; reason: string | null; story_ids: string[];
}

export interface Forecast {
  horizon: Horizon; h: number; p_up: number; mid: number; ranges: Record<'50' | '80' | '95', Range>;
  mu: number; alpha: number; S: number; sigma_d: number; sigma_h: number; attention: number | null; ic: number; price: number;
  drift: number; factors: Factor[]; maths: { title: string; formula: string; filled: string; result: number | string | null }[];
  warnings: string[];
  by_method?: Record<string, Pick<Forecast, 'p_up' | 'mid' | 'ranges'> | null>;
  /** Optional: not in the contract yet. */
  target_date?: string | null;
  range_model?: { name: string; sigma_d: number; simple: number } | null;
}

export interface Move {
  start: string; end: string; return_pct: number | null; market_part_pct: number | null;
  own_part_pct: number | null; z: number | null; stories: Story[];
}
export interface Case { price: number | null; trigger: string | null }

export interface ShareDetail {
  share: ShareRow; forecasts: Forecast[] | null; made_at: string | null; model_version: string | null;
  sentence: Partial<Record<Horizon, string | null>> | null;
  cases: Partial<Record<Horizon, { bear: Case; base: Case; bull: Case } | null>> | null;
  strongest_objection: string | null; would_change: { text: string; date: string | null }[] | null;
  changed_since: string[] | null; history: { date: string; close: number }[] | null;
  moves: { day: Move[]; week: Move[]; month: Move[] } | null; stories: Story[] | null;
  costs: { round_trip_pct: number | null } | null;
  plan?: Partial<Record<Horizon, Plan>> | null; trade?: Trade | null; accounts?: Accounts | null;
}

export interface Accounts {
  bank: boolean; z: number | null; reason: string | null; fetched_at: string | null; market_value: number | null; market_value_currency: string | null; from_filings: boolean;
  measures: { key: string; name: string; title: string; value: number | null; z: number | null; rank: number | null; of: number | null; reason: string | null; higher_is_better: boolean }[];
  figures: { key: string; value: number; as_of: string; currency: string | null; filing: { form: string; filed: string; how: string; url: string } | null }[];
  peers: { ticker: string; name: string; values: Record<string, number | null> }[];
}

export interface LogRow {
  id: number; ticker: string; horizon: Horizon; made_at: string; official: boolean | number; base_price: number | null;
  p_up: number | null; range80: Range | null; target_date: string | null; model_version: string | null;
  currency?: string | null; unit?: Unit; label?: string | null;
  result?: { status: 'scored' | 'no_price'; reason: string | null; price: number | null; ret: number | null; in80: number | null } | null;
}
export interface LogData { rows: LogRow[]; gaps: { date: string; reason: string }[] }

export interface SourceRow {
  key: string; name: string; enabled: boolean; ok: boolean | null; last_ok_at: string | null; last_error: string | null;
  permissions: Record<string, unknown> | null; terms_url: string | null; date_checked: string | null; note: string | null;
}
export interface SourcesData { sources: SourceRow[]; labeller: { ok: boolean; model: string | null; note: string | null; reader?: 'rules' | 'ai' } | null }

export interface Trade {
  held: { horizon: Horizon; shares: number; price: number; filled_at: string; lower: number; upper: number; exit_by: string; value: number; gain: number } | null;
  waiting: { id: number; side: 'buy' | 'sell'; horizon: Horizon; amount: number | null; created_at: string; limit_price: number | null; valid_until: string | null } | null;
  room: Partial<Record<Horizon, { amount: number; limit: string } | null>>;
}
export interface PortfolioData {
  start: number; cash: number; equity: number; gain: number; gain_pct: number; costs_paid: number; auto_buy: boolean;
  costs: Record<'UK' | 'US', number>; cost_defaults: Record<'UK' | 'US', number>; limits: { share: number; category: number; loss: number }; categories: Record<string, number>;
  holdings: { ticker: string; name: string; category: string; horizon: Horizon; placed_by: string; shares: number; unit: Unit; bought_at: number; bought_on: string; price: number; price_time: string | null;
    stale: boolean; value: number; weight: number; gain: number; lower: number; upper: number; exit_by: string; selling: boolean; followed?: boolean }[];
  orders: { id: number; ticker: string; name: string; side: 'buy' | 'sell'; horizon: Horizon; placed_by: string; created_at: string; amount: number | null; limit_price: number | null; valid_until: string | null; reason: string; unit: Unit }[];
  closed: { ticker: string; name: string; horizon: Horizon; placed_by: string; unit: Unit; bought_at: number; bought_on: string; sold_at: number; sold_on: string; why_bought: string; why_sold: string; costs: number; gain: number; gain_pct: number }[];
  cancelled: { id: number; ticker: string; name: string; side: string; created_at: string; note: string | null }[];
  history: { date: string; portfolio: number; tracker: number | null }[];
}
export interface Versus { brier: number | null; gap: number; se: number | null; t: number | null; recent_gap: number; days: number }
export interface CalBin { from: number; to: number; n: number; said: number | null; rose: number | null; likely: [number, number] | null }
export interface RecordRow {
  n: number; days: number; needed: number; n_effective: number; progress: number; ic: number | null; ic_se: number | null; ic_t: number | null; ic_days: number; ic_used: number;
  warning: boolean; level: string; waiting: number; no_price: number;
  rose?: number; hits?: number; misses?: number; brier?: number; coin?: Versus | null; own_rate?: Versus | null; coverage?: Record<'50' | '80' | '95', number>;
  calibration?: CalBin[]; strong?: { n: number; share_after_cost: number | null; index_after_cost: number | null };
}
export interface RecordData { horizons: Record<Horizon, RecordRow>; saved: number; first: string | null; prior: number }
export type ClaudeState = 'off' | 'starting' | 'missing' | 'signed_out' | 'api_key' | 'limit' | 'cap' | 'error' | 'ready';
export type ViewWord = 'strong_up' | 'up' | 'none' | 'down' | 'strong_down';
export interface ClaudeSettings { on: boolean; auto: boolean; model: 'fast' | 'strong'; per_5h: number }
/** One story as Claude and the rules read it. Direction runs from -1 (very bad) to 1 (very good). */
export interface ClaudeRead {
  id: string; title: string; url: string | null; source: string | null; tickers: string[]; /** When Claude read it. */ at: string | null;
  claude: { direction: number | null; size: 'none' | 'small' | 'medium' | 'large' | null; reason: string | null } | null; reject_reason: string | null;
  rules: { direction: number | null; reason: string | null } | null; same: boolean | null;
}
export interface ClaudeOpinion {
  ticker: string; name: string; made_at: string; model: string; why: string | null; against: string | null;
  views: Partial<Record<Horizon, { word: ViewWord; words: string; p_up: number | null }>>;
}
export interface ClaudeScore { n: number; days: number; needed: number; verdict: 'early' | 'better' | 'worse' | 'no_difference'; brier: number | null; app_brier: number | null; gap: number | null; t: number | null }
export interface ClaudeData {
  status: { state: ClaudeState; words: string | null; plan: string | null; version: string | null; resets_at: string | null; busy: { kind: 'read' | 'view'; items: number } | null };
  settings: ClaudeSettings; models: { key: ClaudeSettings['model']; name: string; id: string; line: string }[];
  use: {
    calls: number; cap: number; frees_at: string | null; plan_used: number | null; plan_kind: string | null; saving?: boolean;
    today: { calls: number; stories: number; shares: number; input_tokens: number; output_tokens: number }; seconds: { read: number | null; view: number | null };
  };
  queue: { stories: number; shares: number }; reads: ClaudeRead[]; agreement: { both: number; same: number }; views: ClaudeOpinion[];
  record: Partial<Record<'claude' | 'claude_news', Partial<Record<Horizon, ClaudeScore>>>>;
}
export interface ClaudeShare { state: ClaudeState; words: string | null; view: ClaudeOpinion | null; why_none: string | null; stories: ClaudeRead[]; can_ask: boolean }
export interface AlertsData { alerts: { id: number; created_at: string; kind: string; ticker: string | null; text: string; seen: boolean }[]; unseen: number }

export type Point = 'factor' | 'volatility' | 'combiner' | 'probability' | 'news_scorer' | 'exit_rule';
export type LabStatus = 'draft' | 'backtest' | 'shadow' | 'active' | 'retired';
export interface LabRow {
  name: string; version: string; title: string; author: string; idea: string; point: Point; point_label: string; timeframes: Horizon[]; weight: number | null;
  status: LabStatus; note: string | null; days: number; met: number; conditions: number; changed: boolean;
}
export interface LabJob { name: string; version: string; period: 'choosing' | 'final'; running: boolean; done: number; total: number; words: string; error: string | null }
export interface LabData {
  algorithms: LabRow[]; bad: { folder: string; why: string }[]; folder: string; job: LabJob | null; needed_days: number;
  points: { key: Point; label: string; returns: string; in_use: string }[]; events: { at: string; name: string; version: string; what: string }[];
}
type N = number | null;
/** One timeframe of one test. Which fields are present depends on the step. */
export interface LabScore {
  days: number; n: number; answered?: number;
  ic_new?: N; ic_old?: N; ic_gap?: N; ic_gap_t?: N; brier_new?: number; brier_old?: number; brier_gap?: N; brier_t?: N; cal_new?: number; cal_old?: number; raw_ic?: N; raw_t?: N; top_pct?: N;
  in80_new?: number; in80_old?: number; range_gap_pct?: number; range_t?: N;
  gap_pct?: N; gap_t?: N; changed?: number;
  deflated?: { sharpe: number; bar: number; dsr: number; periods: number; trials: number } | null; years?: [number, N, N][];
}
export type LabTest = Partial<Record<Horizon, LabScore>> & { untestable?: string; made_at?: string; about?: { from: string; to: string; every: number; shares: number; runs: number } };
export interface LabDetail extends Omit<LabRow, 'days' | 'met' | 'conditions' | 'changed'> {
  sha: string; files: Record<string, string>; inputs: string[]; settings: Record<string, unknown>; history_days: number; returns: string; approved_at: string | null;
  own_tests: { name: string; ok: boolean; why: string | null }[]; tests: Partial<Record<'choosing' | 'final', LabTest>>; live: Partial<Record<Horizon, LabScore>>;
  gates: { label: string; ok: boolean | null; detail: string }[]; shadow_from: string | null; tried: number;
}
