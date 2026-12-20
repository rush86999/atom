import { apiClient } from './api-client';

// GoalRuns — role-scoped, multi-canvas, self-steering processes
// (docs/architecture/GOAL_RUN_ORCHESTRATION.md). A run is a long-lived,
// event-resumable execution of one goal: the plan is a familiar path, the
// router re-decides direction after every step, and every decision is
// logged with its rationale — the informal process made visible.

export type GoalRunStatus =
  | 'planning' | 'active' | 'waiting' | 'paused_hitl'
  | 'achieved' | 'failed' | 'cancelled';

export type SupervisionMode = 'training' | 'shadow' | 'autonomous';

// A GoalObjective — the WHAT a run pursues. Goals had no HTTP surface until
// 2026-09-10 (creatable only by the agent action `goals.create`), so the
// run-start journey could not name its own goal.
export type UtilityMetric =
  | 'human_interventions'
  | 'steps_executed'
  | 'replan_count';

export type UtilityDirection = 'maximize' | 'minimize';

/** The existing GOAL-02 target shape; the backend validates metric/direction/
 *  source. The UI never sends a caller-supplied or arbitrary metric. */
export interface UtilityTarget {
  metric: UtilityMetric;
  direction: UtilityDirection;
  source: 'goal_run';
  description?: string;
}

export interface UtilityRankingEntry {
  id: string;
  utility: number | null;
  rank: number | null;
  eligible: boolean;
  reason: string;
  evidence?: Record<string, unknown>;
}

export interface GoalUtility {
  goal_id: string;
  target: UtilityTarget | null;
  ranking: UtilityRankingEntry[];
  winner: string | null;
  eligible_count: number;
}

export interface Goal {
  id: string;
  title: string;
  description?: string | null;
  status: string;
  progress: number;
  criteria: Record<string, unknown>[];
  key_results: Record<string, unknown>[];
  owner_id?: string | null;
  source?: string | null;
  target_date?: string | null;
  utility_target?: UtilityTarget | null;
  created_at?: string | null;
}

export interface CreateGoalInput {
  title: string;
  description?: string;
  criteria?: Record<string, unknown>[];
  key_results?: Record<string, unknown>[];
  target_date?: string;
}

export interface InitialWaitInput {
  event: string;
  /** Non-empty exact field name → exact string value pairs. */
  match_exact: Record<string, string>;
}

export interface CreateGoalRunInput {
  goal_id: string;
  agent_id?: string;
  role?: string;
  supervision_mode?: SupervisionMode;
  parameters?: Record<string, unknown>;
  /** Supervisor-only: exact event wait prepended to the seeded plan. */
  initial_wait?: InitialWaitInput;
  /** false stages a dormant run (no first loop turn). Defaults to starting. */
  start?: boolean;
}

export interface StartResult {
  advanced?: boolean;
  decision?: string;
  held?: boolean;
  reason?: string;
  error?: string;
}

export interface GoalRunStep {
  id: string;
  kind: string; // canvas_work | integration_action | human_checkpoint | wait_for
  title: string;
  canvas_type?: string;
  done?: boolean;
}

export interface PolicyReview {
  reason?: string | null;
  rule_names?: string[];
}

export interface DecisionEntry {
  policy_review?: PolicyReview;
  ts: string;
  kind: string; // decision | wake | held_for_approval | override | approved | wake | goal_achieved | run_done | cancelled | checkpoint_created
  decision?: string;
  rationale?: string;
  /** Applied parameter changes recorded in the decision log. */
  parameter_diff?: Record<string, unknown>;
  /** Proposed parameter changes awaiting review, not yet applied. */
  proposed_parameter_diff?: Record<string, unknown>;
  /** Top-level parameter changes carried by a held native decision. */
  parameter_updates?: Record<string, unknown>;
  step_id?: string;
  canvas_id?: string;
  event?: string;
  model?: string;
  confidence?: number;
  hitl_id?: string;
  reviewer?: string;
  /** The scope the reviewer requested for an override correction, when the
   *  backend recorded one. Known values are 'goal' and 'global'; legacy
   *  entries omit it, and any other value is ignored rather than inferred. */
  guidance_scope?: string;
  /**
   * Exact reviewed pending-decision identity/binding. A public approval must
   * echo these; the backend refuses an unbound or stale approval rather than
   * applying it to whatever decision happens to be current.
   */
  decision_id?: string;
  decision_generation?: number;
  decision_binding?: string;
}

export interface GoalRun {
  id: string;
  goal_id: string;
  agent_id: string | null;
  role: string | null;
  status: GoalRunStatus;
  supervision_mode: SupervisionMode;
  plan: GoalRunStep[];
  cursor: string | null;
  parameters: Record<string, unknown>;
  waiting_on: Record<string, unknown> | null;
  pending_decision: DecisionEntry | null;
  decision_log: DecisionEntry[];
  replan_count: number;
  steps_executed: number;
  human_interventions: number;
  /** Who started the run — its owner, who may work and approve it. */
  created_by?: string | null;
  created_at: string | null;
}

/**
 * A task-lifecycle assignment owns its run. The plan is an inspection
 * projection; work and approvals continue in the assignment panel, never
 * through the native goal loop. Ownership requires the durable server-side
 * creation marker, not just a caller-shaped `task_lifecycle` parameter.
 */
export function isAssignmentOwnedRun(run: GoalRun | null | undefined): boolean {
  const parameters = run?.parameters as Record<string, unknown> | undefined;
  const lifecycle = parameters?.task_lifecycle;
  if (!lifecycle || typeof lifecycle !== 'object' || Array.isArray(lifecycle)) {
    return false;
  }
  const revision = (lifecycle as Record<string, unknown>).task_revision;
  if (!revision || typeof revision !== 'object' || Array.isArray(revision)) {
    return false;
  }
  return (run?.decision_log || []).some((entry) =>
    entry.kind === 'task_created' || entry.kind === 'assignment_attached');
}

export interface GoalRunCanvas {
  id: string;
  name: string;
  canvas_type: string;
  step_id: string | null;
  created_at: string | null;
}

export interface PromotionEvidence {
  agent_id: string;
  recommendation: SupervisionMode;
  evidence: Record<string, {
    runs: number;
    achieved: number;
    achieved_ratio: number;
    interventions_per_run: number;
  }>;
  note: string;
}

// apiClient.fetch exists at runtime (same accessor convention as playbook-api).
type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;
const rawFetch = apiClient as unknown as { fetch: FetchLike };
const fetchJson: FetchLike = (url, init) => rawFetch.fetch(url, init);

function runFromRow(row: Record<string, unknown>): GoalRun {
  return {
    id: String(row.id),
    goal_id: String(row.goal_id ?? ''),
    agent_id: (row.agent_id as string) ?? null,
    role: (row.role as string) ?? null,
    status: (row.status as GoalRun['status']) ?? 'planning',
    supervision_mode: (row.supervision_mode as GoalRun['supervision_mode']) ?? 'shadow',
    plan: Array.isArray(row.plan) ? (row.plan as GoalRunStep[]) : [],
    cursor: (row.cursor as string) ?? null,
    parameters: (row.parameters as Record<string, unknown>) ?? {},
    waiting_on: (row.waiting_on as Record<string, unknown>) ?? null,
    pending_decision: (row.pending_decision as GoalRun['pending_decision']) ?? null,
    decision_log: Array.isArray(row.decision_log) ? (row.decision_log as DecisionEntry[]) : [],
    replan_count: Number(row.replan_count ?? 0),
    steps_executed: Number(row.steps_executed ?? 0),
    human_interventions: Number(row.human_interventions ?? 0),
    created_by: (row.created_by as string) ?? null,
    created_at: (row.created_at as string) ?? null,
  };
}

export async function listGoalRuns(opts?: {
  goalId?: string;
  agentId?: string;
  role?: string;
  status?: string;
  includeTerminal?: boolean;
}): Promise<GoalRun[]> {
  const qs = new URLSearchParams();
  if (opts?.goalId) qs.set('goal_id', opts.goalId);
  if (opts?.agentId) qs.set('agent_id', opts.agentId);
  if (opts?.role) qs.set('role', opts.role);
  if (opts?.status) qs.set('status', opts.status);
  if (opts?.includeTerminal === false) qs.set('include_terminal', 'false');
  const res = await fetchJson(`/api/goal-runs${qs.size ? `?${qs.toString()}` : ''}`);
  if (!res.ok) throw new Error(`Failed to load goal runs (${res.status})`);
  const body = await res.json();
  if (!Array.isArray(body?.runs)) {
    throw new Error('Failed to load goal runs: unexpected response format');
  }
  return body.runs.map(runFromRow);
}

export async function getGoalRun(id: string): Promise<GoalRun> {
  const res = await fetchJson(`/api/goal-runs/${id}`);
  if (!res.ok) throw new Error(`Failed to load goal run (${res.status})`);
  return runFromRow(await res.json());
}

// ----------------------------------------------------------------- goals

export async function listGoals(opts?: {
  status?: string;
  includeTerminal?: boolean;
}): Promise<Goal[]> {
  const qs = new URLSearchParams();
  if (opts?.status) qs.set('status', opts.status);
  if (opts?.includeTerminal === false) qs.set('include_terminal', 'false');
  const res = await fetchJson(`/api/goals${qs.size ? `?${qs.toString()}` : ''}`);
  if (!res.ok) throw new Error(`Failed to load goals (${res.status})`);
  const body = await res.json();
  if (!Array.isArray(body?.goals)) {
    throw new Error('Failed to load goals: unexpected response format');
  }
  return body.goals as Goal[];
}

export async function getGoal(id: string): Promise<Goal> {
  const res = await fetchJson(`/api/goals/${id}`);
  if (!res.ok) throw new Error(`Failed to load goal (${res.status})`);
  return (await res.json()) as Goal;
}

/** Read the persisted GOAL-02 target and the deterministic ranking of the
 *  goal's completed runs. Read-only; does not change goal status/progress. */
export async function getGoalUtility(goalId: string): Promise<GoalUtility> {
  const res = await fetchJson(
    `/api/goals/${encodeURIComponent(goalId)}/utility`,
  );
  if (!res.ok) {
    const error = new Error(await readDetail(
      res, `Failed to load utility target (${res.status})`,
    )) as Error & { status?: number };
    error.status = res.status;
    throw error;
  }
  const body = await res.json();
  return {
    goal_id: String(body?.goal_id ?? goalId),
    target: (body?.target as UtilityTarget | null) ?? null,
    ranking: Array.isArray(body?.ranking)
      ? (body.ranking as UtilityRankingEntry[])
      : [],
    winner: (body?.winner as string | null) ?? null,
    eligible_count: Number(body?.eligible_count ?? 0),
  };
}

/** Supervisor-only: attach the existing validated utility target. */
export async function setGoalUtility(
  goalId: string,
  target: UtilityTarget,
  operationId?: string,
): Promise<{
  utility_target: UtilityTarget | null;
  verification?: Record<string, unknown>;
  operation_id?: string;
  audit_id?: string;
}> {
  const qs = operationId
    ? `?${new URLSearchParams({ operation_id: operationId }).toString()}`
    : '';
  const res = await fetchJson(
    `/api/goals/${encodeURIComponent(goalId)}/utility${qs}`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(target),
    },
  );
  if (!res.ok) {
    const error = new Error(await readDetail(
      res, `Failed to set utility target (${res.status})`,
    )) as Error & { status?: number };
    error.status = res.status;
    throw error;
  }
  return await res.json();
}

/** Supervisor-only: clear the persisted target; ranking becomes unavailable. */
export async function clearGoalUtility(
  goalId: string,
  operationId?: string,
): Promise<{
  utility_target: UtilityTarget | null;
  verification?: Record<string, unknown>;
  operation_id?: string;
  audit_id?: string;
}> {
  const qs = operationId
    ? `?${new URLSearchParams({ operation_id: operationId }).toString()}`
    : '';
  const res = await fetchJson(
    `/api/goals/${encodeURIComponent(goalId)}/utility${qs}`,
    { method: 'DELETE' },
  );
  if (!res.ok) {
    const error = new Error(await readDetail(
      res, `Failed to clear utility target (${res.status})`,
    )) as Error & { status?: number };
    error.status = res.status;
    throw error;
  }
  return await res.json();
}

export async function createGoal(input: CreateGoalInput): Promise<Goal> {
  const res = await fetchJson('/api/goals', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  });
  if (!res.ok) {
    const detail = await readDetail(res, `Failed to create goal (${res.status})`);
    throw new Error(detail);
  }
  const body = await res.json();
  return body.goal as Goal;
}

/** Start a run. The backend kicks off the first loop turn, so the returned
    run is already working (or already held for approval in training mode). */
export async function createGoalRun(input: CreateGoalRunInput): Promise<{
  id: string;
  run: GoalRun;
  started: StartResult | null;
  seed_source: string | null;
}> {
  const res = await fetchJson('/api/goal-runs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  });
  if (!res.ok) {
    const detail = await readDetail(res, `Failed to start goal run (${res.status})`);
    throw new Error(detail);
  }
  const body = await res.json();
  return {
    id: String(body.id),
    run: runFromRow(body.run ?? {}),
    started: (body.started as StartResult) ?? null,
    seed_source: (body.seed_source as string) ?? null,
  };
}

/** Pull a user-safe `detail` string out of an error body (FastAPI may send a
    bare string or a structured object). Falls back to `fallback`. */
/** A human message from a string or an `{ code, message }` envelope. Returns
 *  `null` for anything else — a non-string message is not human-readable, so
 *  the caller falls back rather than dumping JSON at the user. */
function messageFrom(value: unknown): string | null {
  if (typeof value === 'string' && value) return value;
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const message = (value as Record<string, unknown>).message;
    if (typeof message === 'string' && message) return message;
  }
  return null;
}

/** Pull a user-safe message out of an error body. Falls back to `fallback`.
 *
 *  FastAPI refuses in two wire shapes for the same `HTTPException.detail`:
 *  production installs `core.error_handler.http_exception_handler`, which
 *  returns a dict detail DIRECTLY as the body — a structured refusal is
 *  `{ error: { code, message }, ... }` at the top level; a bare FastAPI app
 *  (no handler, e.g. TestClient) nests it as `{ detail: { error: {...} } }`.
 *  Both must surface the same human message. Legacy string forms
 *  (`detail`, `detail.error`, `detail.message`, top-level `message`) are
 *  unchanged. */
async function readDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    if (!body || typeof body !== 'object' || Array.isArray(body)) {
      return fallback;
    }
    const record = body as Record<string, unknown>;
    const detail = record.detail;

    if (typeof detail === 'string' && detail) return detail;

    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const detailRecord = detail as Record<string, unknown>;
      const detailMessage = messageFrom(detailRecord.error);
      if (detailMessage) return detailMessage;
      if (typeof detailRecord.message === 'string' && detailRecord.message) {
        return detailRecord.message;
      }
    }

    // Production shape: the handler returned the dict detail unwrapped.
    const topLevelMessage = messageFrom(record.error);
    if (topLevelMessage) return topLevelMessage;
    if (typeof record.message === 'string' && record.message) {
      return record.message;
    }
  } catch {
    /* best-effort */
  }
  return fallback;
}

export async function getGoalRunCanvases(id: string): Promise<GoalRunCanvas[]> {
  const res = await fetchJson(`/api/goal-runs/${id}/canvases`);
  if (!res.ok) throw new Error(`Failed to load run canvases (${res.status})`);
  const body = await res.json();
  return (body.canvases ?? []) as GoalRunCanvas[];
}

export interface PendingDecisionBinding {
  decision_id?: string;
  decision_generation?: number;
  decision_binding?: string;
}

export async function resumeGoalRun(
  id: string,
  approved: boolean,
  guidance?: string,
  guidanceScope?: 'global' | 'goal',
  reviewed?: PendingDecisionBinding | null,
): Promise<void> {
  const res = await fetchJson(`/api/goal-runs/${id}/resume`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      approved,
      guidance,
      // Scope of the correction when it becomes a lesson: this goal only, or
      // all of this agent's work. Omitted = the backend default (global).
      ...(guidanceScope ? { guidance_scope: guidanceScope } : {}),
      // The exact pending decision this page reviewed. A stale/missing
      // binding is a 409 refresh-required refusal, never approval of a newer
      // unreviewed decision.
      ...(reviewed?.decision_id
        ? { decision_id: reviewed.decision_id }
        : {}),
      ...(reviewed?.decision_binding
        ? { decision_binding: reviewed.decision_binding }
        : {}),
    }),
  });
  if (!res.ok) {
    let message = `Failed to resume goal run (${res.status})`;
    let code: string | undefined;
    try {
      const body = await res.json();
      const detail = body?.detail;
      if (detail && typeof detail === 'object') {
        if (typeof detail.error === 'string') code = detail.error;
        if (detail.error === 'stale_decision_review') {
          message = 'The pending decision changed after it was reviewed. Refresh the run and review the current decision.';
        } else if (detail.error === 'decision_review_required') {
          message = 'Refresh the run and review the current pending decision before approving it.';
        } else if (typeof detail.message === 'string') {
          message = detail.message;
        }
      }
    } catch {
      /* keep the status fallback */
    }
    const error = new Error(message) as Error & {
      status?: number;
      code?: string;
    };
    error.status = res.status;
    error.code = code;
    throw error;
  }
}

/**
 * One permanent lesson for an agent, with its scope.
 *
 * `scope: 'goal'` means it applies only while working `goal_id` (a
 * deal-specific instruction taught from the run page); `'global'` is standing
 * guidance for all of that agent's work.
 */
export interface AgentLesson {
  id: string | null;
  text: string;
  scope: 'global' | 'goal';
  goal_id?: string | null;
  source?: string | null;
  topic?: string | null;
  learned_at?: string | null;
}

/**
 * What this agent has permanently learned (newest first).
 *
 * The run page's coaching panel: a supervisor needs to see whether their
 * overrides and taught rules actually landed. Pass `goalId` to also include
 * that goal's scoped lessons — a lesson scoped to a DIFFERENT goal stays out,
 * and global lessons always come back.
 */
export async function listAgentLessons(
  agentId: string,
  goalId?: string,
  limit = 20,
): Promise<AgentLesson[]> {
  const params = new URLSearchParams();
  if (goalId) params.set('goal_id', goalId);
  params.set('limit', String(limit));
  const res = await fetchJson(
    `/api/maturity/agents/${encodeURIComponent(agentId)}/lessons?${params.toString()}`,
  );
  if (!res.ok) throw new Error(`Failed to load lessons (${res.status})`);
  const body = await res.json();
  return body?.lessons ?? [];
}

/**
 * Teach a permanent rule to the agent working this run.
 *
 * `scope: 'goal'` keeps it to this goal (deal-specific coaching); `'global'`
 * makes it standing guidance for all of the agent's work. Goes through the
 * same /teach channel as the canvas Training tab and chat.
 */
export async function teachAgentFromRun(
  agentId: string,
  lesson: string,
  opts: { scope: 'global' | 'goal'; goalId?: string; topic?: string } = { scope: 'global' },
): Promise<{ status: string; scope?: string; teaching_point_id?: string | null }> {
  const res = await fetchJson(`/api/agents/${encodeURIComponent(agentId)}/teach`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      lesson,
      ...(opts.topic ? { topic: opts.topic } : {}),
      scope: opts.scope,
      ...(opts.scope === 'goal' && opts.goalId ? { goal_id: opts.goalId } : {}),
    }),
  });
  if (!res.ok) {
    let message = `Teach failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === 'string') message = body.detail;
    } catch {
      // non-JSON error body — keep the generic message
    }
    throw new Error(message);
  }
  const body = await res.json();
  return body?.data ?? body;
}

export interface CheckpointResolution {
  success: true;
  resumed: true;
  checkpoint?: { id: string; status: string };
  run?: GoalRun;
  loop?: Record<string, unknown>;
}

export async function resolveCheckpoint(
  runId: string,
  hitlId: string,
  approved: boolean,
  guidance?: string,
): Promise<CheckpointResolution> {
  const res = await fetchJson(`/api/goal-runs/${runId}/checkpoints/${hitlId}/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved, guidance }),
  });
  if (!res.ok) {
    const error = new Error(await readDetail(
      res, `Failed to resolve checkpoint (${res.status})`,
    )) as Error & { status?: number };
    error.status = res.status;
    throw error;
  }
  const body = await res.json();
  if (body?.resumed !== true) {
    // A 200 with resumed:false is not a decision outcome. It means the run
    // was no longer waiting on this checkpoint; treat it as stale so the page
    // refreshes instead of announcing a resume that never happened.
    const error = new Error(
      body?.reason || 'This checkpoint is no longer current. Refresh the run.',
    ) as Error & { status?: number };
    error.status = 409;
    throw error;
  }
  return body as CheckpointResolution;
}

export async function advanceGoalRun(id: string): Promise<void> {
  const res = await fetchJson(`/api/goal-runs/${id}/advance`, { method: 'POST' });
  if (!res.ok) throw new Error(`Failed to advance goal run (${res.status})`);
}

export async function cancelGoalRun(id: string): Promise<void> {
  const res = await fetchJson(`/api/goal-runs/${id}/cancel`, { method: 'POST' });
  if (!res.ok) throw new Error(`Failed to cancel goal run (${res.status})`);
}

export async function setSupervisionMode(id: string, mode: SupervisionMode): Promise<void> {
  const res = await fetchJson(`/api/goal-runs/${id}/mode`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ supervision_mode: mode }),
  });
  if (!res.ok) throw new Error(`Failed to set supervision mode (${res.status})`);
}

export async function getPromotionEvidence(agentId: string): Promise<PromotionEvidence> {
  const res = await fetchJson(`/api/goal-runs/promotion/${agentId}`);
  if (!res.ok) throw new Error(`Failed to load promotion evidence (${res.status})`);
  return res.json();
}

export interface DistillResult {
  id: string;
  name: string;
  approval_state: string;
  steps: string[];
}

/** Distill a finished run's decision log into a playbook DRAFT in the
    Training panel's approval queue. Throws a user-safe message on 409
    (too thin / already drafted). */
export async function distillGoalRun(id: string): Promise<DistillResult> {
  const res = await fetchJson(`/api/goal-runs/${id}/distill`, { method: 'POST' });
  if (!res.ok) {
    if (res.status === 409) {
      let detail = '';
      try { detail = (await res.json())?.detail?.error ?? ''; } catch { /* best-effort */ }
      throw new Error(detail || 'Nothing new to distill from this run.');
    }
    throw new Error(`Failed to distill goal run (${res.status})`);
  }
  const body = await res.json();
  return body.draft as DistillResult;
}
