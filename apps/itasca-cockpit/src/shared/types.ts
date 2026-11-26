export type TabId = "pulse" | "cases" | "parity" | "fts" | "links";
export const ALL_TABS: readonly TabId[] = ["pulse", "cases", "parity", "fts", "links"];
export type DetailSubTab = "overview" | "log" | "plots";
export type ParitySortKey =
  | "case_id"
  | "peak_mpa"
  | "e_gpa"
  | "tension_pct"
  | "max_err_pct"
  | "plots"
  | "mtime";

export type CircuitState = "closed" | "open" | "half_open";

export type ResourceState<T> =
  | { status: "idle" }
  | { status: "loading"; prev?: T; fetchedAt?: number; tsLabel?: string }
  | { status: "ready"; data: T; fetchedAt: number; tsLabel: string }
  | { status: "stale_error"; data: T; fetchedAt: number; tsLabel: string; error: string }
  | { status: "fatal_error"; error: string };

export function getResourceData<T>(r: ResourceState<T>): T | null {
  if (r.status === "ready" || r.status === "stale_error") return r.data;
  if (r.status === "loading" && r.prev !== undefined) return r.prev;
  return null;
}

export function getResourceError<T>(r: ResourceState<T>): string {
  if (r.status === "stale_error" || r.status === "fatal_error") return r.error;
  return "";
}

export function getResourceTsLabel<T>(r: ResourceState<T>): string {
  if (r.status === "ready" || r.status === "stale_error") return r.tsLabel;
  if (r.status === "loading" && r.tsLabel) return r.tsLabel;
  return "";
}

export function isResourceLoading<T>(r: ResourceState<T>): boolean {
  return r.status === "loading";
}

export function toLoading<T>(r: ResourceState<T>): ResourceState<T> {
  if (r.status === "ready" || r.status === "stale_error") {
    return { status: "loading", prev: r.data, fetchedAt: r.fetchedAt, tsLabel: r.tsLabel };
  }
  if (r.status === "loading") return r;
  return { status: "loading" };
}

export function toReady<T>(data: T, tsLabel?: string): ResourceState<T> {
  const now = Date.now();
  return {
    status: "ready",
    data,
    fetchedAt: now,
    tsLabel: tsLabel || formatClock(now),
  };
}

export function toError<T>(prev: ResourceState<T>, error: string): ResourceState<T> {
  const data = getResourceData(prev);
  if (data !== null) {
    const fetchedAt =
      prev.status === "ready" || prev.status === "stale_error"
        ? prev.fetchedAt
        : prev.status === "loading" && prev.fetchedAt
          ? prev.fetchedAt
          : Date.now();
    const tsLabel = getResourceTsLabel(prev) || formatClock(fetchedAt);
    return { status: "stale_error", data, fetchedAt, tsLabel, error };
  }
  return { status: "fatal_error", error };
}

export interface AgentStepItem {
  title: string;
  status: "pending" | "in_progress" | "done" | "skipped" | "failed";
}

export interface AgentToolSummary {
  name: string;
  summary: string;
}

export interface SubagentProgress {
  id: string;
  short_id: string;
  parent_id?: string;
  depth?: number;
  role: string;
  type_name: string;
  model_opt: string;
  current_model?: string;
  current_effort?: string;
  state: "running" | "scheduled" | "idle";
  state_label: string;
  age_s: number;
  age_label: string;
  last_ts_sec: number;
  step_count: number;
  focus: string;
  latest_tool: AgentToolSummary | null;
}

export interface MainAgentProgress {
  id: string;
  short_id: string;
  title: string;
  current_model?: string;
  current_effort?: string;
  state: "running" | "scheduled" | "idle";
  state_label: string;
  age_s: number;
  age_label: string;
  last_ts_sec: number;
  step_count: number;
  matches_lock: boolean;
  focus: string;
  steps: AgentStepItem[];
  latest_tool: AgentToolSummary | null;
  subagents: SubagentProgress[];
}

export interface TraceTokenBreakdown {
  input_uncached: number;
  input_cached: number;
  output: number;
  thinking: number;
  total_out: number;
}

export interface TraceTurnMetric {
  turn_idx: number;
  last_step_index: number | null;
  model_label: string;
  model: string;
  effort: string;
  model_slug?: string;
  ttft_s: number;
  stream_s: number;
  llm_total_s: number;
  tokens: TraceTokenBreakdown;
  start_ts_ms: number;
  end_ts_ms: number;
}

export interface TraceStepSpan {
  span_id: string;
  call_id: string;
  step_idx: number;
  kind: string;
  tool_name: string;
  summary: string;
  status: number;
  start_ts_ms: number;
  end_ts_ms: number;
  duration_ms: number;
  model?: string;
  effort?: string;
  model_label?: string;
}

export interface TraceSpanLink {
  kind: string;
  from_lane_id: string;
  to_lane_id?: string;
  call_id?: string;
  step_idx?: number;
  ts_ms: number;
  summary: string;
  meta?: Record<string, unknown>;
}

export interface TraceModelBreakdown {
  model_label: string;
  model: string;
  effort: string;
  turns: number;
  ttft_s: number;
  stream_s: number;
  llm_total_s: number;
  input_uncached: number;
  input_cached: number;
  output: number;
  thinking: number;
  total_out: number;
}

export interface TraceNarrativeRawStep {
  step_idx: number | null;
  tool_name: string;
  call_id: string;
  summary: string;
  duration_ms: number;
  start_ts_ms: number;
  end_ts_ms: number;
  status: number | null;
}

export interface TraceNarrativeGroup {
  group_id: string;
  category: string;
  base_title?: string;
  title_zh: string;
  badge_zh: string;
  step_count: number;
  start_ts_ms: number;
  end_ts_ms: number;
  duration_ms: number;
  raw_steps: TraceNarrativeRawStep[];
}

export interface TraceAgentLane {
  id: string;
  short_id: string;
  parent_id: string;
  root_id: string;
  depth: number;
  is_sub: boolean;
  is_guardian?: boolean;
  track_role?: "main" | "guardian" | "worker";
  title: string;
  role: string;
  type_name: string;
  model_opt: string;
  current_model: string;
  current_effort: string;
  current_model_label: string;
  state: "running" | "scheduled" | "idle";
  focus: string;
  init_action_zh?: string;
  latest_action?: string;
  latest_action_zh?: string;
  narrative_groups?: TraceNarrativeGroup[];
  step_count: number;
  model_switches: number;
  model_breakdown: TraceModelBreakdown[];
  turns: TraceTurnMetric[];
  spans: TraceStepSpan[];
}

export interface TraceRemoteSpan {
  span_id: string;
  job_id?: string;
  case_id?: string;
  phase: string;
  status: string;
  duration_ms: number;
  start_epoch_ms?: number | null;
  end_epoch_ms?: number | null;
  calibrated_start_ms?: number | null;
  calibrated_end_ms?: number | null;
  clock_calibrated?: boolean;
  parent_span_id?: string | null;
  agent_id?: string | null;
  geolab_module?: string | null;
  module_stage?: string | null;
  threads?: number | null;
  trace_id?: string | null;
  error_code?: string;
  error_message?: string;
  exit_code?: number | null;
  fail_fast_elapsed_s?: number | null;
  log_tail?: string;
}

export interface LineageMarker {
  event_id: string;
  event_type: string;
  ts_ms: number;
  calibrated_ts_ms: number;
  calibrated?: boolean;
  is_backjump: boolean;
  from_stage: string;
  to_stage: string;
  badge: string;
  summary: string;
  job_id?: string;
  trace_id?: string;
  error_code?: string;
  error_message?: string;
  exit_code?: number | null;
  fail_fast_elapsed_s?: number | null;
  log_tail?: string;
  product?: string;
}

export interface TraceTimelinePayload {
  ok: boolean;
  observed_at: number;
  probe_ms: number;
  root_id: string;
  skipped_wal_no_shm: number;
  t_min_ms: number;
  t_max_ms: number;
  total_wall_s: number;
  total_turns: number;
  total_model_switches: number;
  clock_calibration?: {
    server_epoch_ms?: number | null;
    clock_offset_ms?: number | null;
    rtt_ms?: number;
    calibrated_at?: number;
  };
  tree?: any;
  lanes: TraceAgentLane[];
  span_links: TraceSpanLink[];
  remote_spans?: TraceRemoteSpan[];
  lineage_markers?: LineageMarker[];
  remote_spans_err?: string;
  error?: string;
}

export type ModuleStageId =
  | "prompt"
  | "theory"
  | "code"
  | "monitor"
  | "plot"
  | "history"
  | "post_processing";

export type ModuleLineageStatus = "idle" | "active" | "done" | "stale" | "rework";

export interface ModuleArtifactRef {
  path: string;
  mtime_ms: number;
  kb: number;
}

export interface ModuleLineageNode {
  id: ModuleStageId;
  geolab_module?: string;
  label: string;
  status: ModuleLineageStatus;
  is_rework: boolean;
  latest_mtime_ms: number;
  updated_hms: string;
  artifact_count: number;
  artifacts: ModuleArtifactRef[];
  stale_by: string;
  stale_reason: string;
  note: string;
  agent_role: string;
  agent_model: string;
  agent_effort: string;
}

export interface ReworkEdge {
  from: ModuleStageId;
  to: ModuleStageId;
  reason: string;
  at_ms: number;
}

export interface ClosedLoopStatus {
  id: "D1->M6->M3" | "M7->M2" | string;
  label: string;
  status: "idle" | "active" | "done" | string;
  count: number;
  detail: string;
}

export interface WritebackReceipt {
  module_id: string;
  substore?: string;
  target_pool?: string;
  status: string;
  tier?: string;
  record_id?: string;
  record_ids?: string[];
  sha256?: string;
  fts_synced?: boolean | null;
  skip_reason?: string | null;
}

export interface AssetLineagePayload {
  case_id: string;
  active_module: ModuleStageId;
  active_module_label: string;
  active_agent: {
    role: string;
    state: string;
    model: string;
    effort: string;
    model_label: string;
    inferred_module: string;
  } | null;
  rework_count: number;
  has_stale: boolean;
  files_truncated?: boolean;
  lineage_source?: "v2_events" | "v1_mtime_approx" | string;
  lineage_source_label?: string;
  lineage_corrupt_lines?: number;
  rework_edges: ReworkEdge[];
  closed_loops?: ClosedLoopStatus[];
  causal_chain?: {
    lineage_source?: string;
    lineage_source_label?: string;
    prov_used: string[];
    loop_events: Array<{
      event_id?: string;
      event_type: string;
      ts_ms: number;
      from: string;
      to: string;
      is_backjump?: boolean;
      summary: string;
      job_id?: string;
      trace_id?: string;
    }>;
    writeback_receipts: WritebackReceipt[];
    prov_was_derived_from: string[];
  };
  modules: ModuleLineageNode[];
}

export interface AssetPoolSummary {
  id: "M1" | "M2" | "M3" | "M4" | "M5" | "M6" | "M7" | string;
  label: string;
  host: "win" | "mac" | string;
  count: number;
  subpools: Record<string, number>;
  promo_counts: Record<PromotionGateState, number>;
  intake_hits: number;
  latest_mtime_ms: number;
  top_items: Array<{
    id: string;
    subpool: string;
    title: string;
    tier: string;
    evidence_tier?: string;
    case_id?: string;
    hits?: number;
    mtime_ms?: number;
  }>;
}

export interface AssetCatalogSummary {
  total_assets: number;
  total_intake_hits: number;
  promo_counts: Record<PromotionGateState, number>;
  latest_delta: {
    case_id: string;
    ts_ms: number;
    added_count: number;
    items: string[];
  };
  pools: AssetPoolSummary[];
}

export type PromotionGateState = "PROMOTED" | "HELD" | "WATCH" | "DEMOTED";

export interface PromotionGateItem {
  id: string;
  source: "rsi" | "bricks" | "ledger" | "errata" | "presets" | "contrast" | string;
  evidence_tier?: string;
  severity?: string;
  title: string;
  state: PromotionGateState;
  reason: string;
  gap: string;
  case_id: string;
}

export interface PromotionGatePayload {
  counts: Record<PromotionGateState, number>;
  total: number;
  items: PromotionGateItem[];
}

export interface RunComparisonDiff {
  case_id: string;
  run_n: string;
  run_prev: string | null;
  baseline_only: boolean;
  efficiency: {
    first_pass_rate: number | null;
    rework_count: number;
    effective_solve_pct: number | null;
    lint_intercept_rate: number | null;
    avg_ttft_s: number | null;
    avg_tokens_per_turn: number | null;
    wall_union_s: number | null;
    first_pass_delta: number | null;
    rework_delta: number | null;
    effective_solve_delta: number | null;
    lint_delta: number | null;
    ttft_delta: number | null;
    tokens_delta: number | null;
  };
  scale: {
    complexity: string;
    particles_or_zones: number;
    solve_sec: number | null;
    threads: number | null;
    groups_count: number;
    particles_delta: number | null;
    solve_sec_delta: number | null;
    comparable_scale_note: string;
  };
}

export interface StratifiedModelRow {
  module: ModuleStageId | string;
  complexity: string;
  model: string;
  effort: string;
  samples: number;
  case_count: number;
  avg_ttft_s: number | null;
  avg_llm_total_s: number | null;
  avg_tokens: number | null;
  wall_union_s: number | null;
  first_pass_rate: number | null;
  rework_rate: number | null;
  pairing: "Paired" | "Unpaired";
  confound_warning: string;
}

export interface ProvenanceSummaryPayload {
  total_runs: number;
  total_cases: number;
  latest_diff: RunComparisonDiff | null;
  case_diffs: RunComparisonDiff[];
  stratified_matrix: StratifiedModelRow[];
  paired_count: number;
  unpaired_count: number;
}

export interface RoadmapManifest {
  available: boolean;
  ir_hash?: string;
  png?: string;
  svg?: string;
  nodes?: number;
  edges?: number;
  back_edges?: number;
  crossings?: number;
  overlaps?: number;
  generated_at?: string;
  template?: string;
}

export interface LocalAgentsPayload {
  ok: boolean;
  observed_at: number;
  probe_ms: number;
  active_count: number;
  default_root_id: string;
  roots: MainAgentProgress[];
  error?: string;
}

export function formatClock(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
