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
  price_time: string | null; delay_label: string | null; stale: boolean; grade: string | null;
  forecasts: Record<Horizon, MiniForecast | null> | null;
  suggestion: Suggestion | null;
  /** Optional: not in the contract yet. */
  price_reason?: string | null; forecast_reason?: string | null; source?: string | null;
}

export interface IndexRow {
  id: string; name: string; price: number | null; change_pct: number | null;
  price_time: string | null; delay_label: string | null; stale: boolean; reason?: string | null;
}

export interface Overview {
  app_name: string; now: string; categories: { key: string; label: string }[]; indices: IndexRow[];
  lead_ticker: string | null; offline_gap: { hours: number } | null; shares: ShareRow[];
}

export interface Story {
  id: string; title: string; summary: string | null; url: string | null; source: string | null; domain: string | null;
  published_at: string | null; seen_at: string | null; tickers: string[]; categories: string[];
  direction: number | null; breaking: boolean; credibility: number | null; kind: string;
  scored: boolean; unscored_reason: string | null; copies: number;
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
  plan?: Partial<Record<Horizon, Plan>> | null;
}

export interface LogRow {
  id: number; ticker: string; horizon: Horizon; made_at: string; official: boolean | number; base_price: number | null;
  p_up: number | null; range80: Range | null; target_date: string | null; model_version: string | null;
  currency?: string | null; unit?: Unit;
}
export interface LogData { rows: LogRow[]; gaps: { date: string; reason: string }[] }

export interface SourceRow {
  key: string; name: string; enabled: boolean; ok: boolean | null; last_ok_at: string | null; last_error: string | null;
  permissions: Record<string, unknown> | null; terms_url: string | null; date_checked: string | null; note: string | null;
}
export interface SourcesData { sources: SourceRow[]; labeller: { ok: boolean; model: string | null; note: string | null } | null }
