import { apiClient } from './api-client';
import type { ApiFetchOptions } from './api-client';

// Types for the agent maturity journey API (/api/maturity/*, restored R81).
// Supervisor-facing: review STUDENT training proposals, complete training
// sessions (confidence boost -> promotion), and approve/reject INTERN
// action proposals.

// Self-directed STUDENT -> INTERN validation (GET
// /api/maturity/training/self-directed; backend core/self_directed_progress.py
// snapshot() is the payload source of truth).
export interface SelfDirectedEpisode {
  id: string;
  task: string;
  outcome: string;
  success: boolean;
  started_at: string | null;
  human_interventions: number;
  maturity_at_time: string | null;
  canvas_ids: string[];
}

export interface SelfDirectedGuidanceStep {
  label: string;
  done: boolean;
  detail?: string;
}

export interface SelfDirectedReadiness {
  ready: boolean;
  pathway?: string | null;
  reason?: string | null;
  required_training_sessions?: number | null;
  required_episodes?: number | null;
  success_ratio?: number | null;
}

export interface SelfDirectedEvidence {
  episodes: number;
  successes: number;
  success_ratio: number;
  required_episodes?: number;
}

export interface QualificationEvidenceBundle {
  bundle_id: string;
  /** Present for episode work; null for a scored campaign execution. */
  episode_id?: string | null;
  /** Present for a scored campaign execution bundle. */
  execution_id?: string;
  task_preview: string;
  output_preview: string;
  evidence_refs: Array<{ kind: string; id: string }>;
  source_revision: string;
}

export interface QualificationAssessment {
  allowed?: boolean;
  required?: boolean;
  state: string;
  message?: string;
  receipt_id?: string;
  review_action_id?: string;
  policy_revision?: string;
  policy_digest?: string;
  candidate_capability_qualified?: boolean;
  exception?: { kind?: string; reason?: string } | null;
  next_action?: {
    state?: string;
    code?: string;
    message?: string;
    next_action?: string;
    review_action_id?: string;
  } | null;
}

export interface SelfDirectedAgentProgress {
  agent_id: string;
  agent_name: string;
  category?: string | null;
  tier: string;
  confidence: number;
  episode_progress: number;
  ready_for_review: boolean;
  assessment?: QualificationAssessment;
  completed_sessions?: number;
  evidence: SelfDirectedEvidence;
  readiness: SelfDirectedReadiness;
  recent_episodes: SelfDirectedEpisode[];
  guidance: SelfDirectedGuidanceStep[];
}

export interface TrainingProposal {
  id: string;
  agent_id: string;
  agent_name: string | null;
  title: string | null;
  description: string | null;
  status: string | null;
  capability_gaps: string[];
  learning_objectives: string[];
  estimated_duration_hours: number | null;
  created_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  expires_at?: string | null;
  expired?: boolean;
  active_session_id?: string | null;
  session_status?: string | null;
  canvas_id?: string | null;
  canvas_url?: string | null;
}

export interface TrainingProposalDetail extends TrainingProposal {
  proposal_type?: string;
  duration_estimation_confidence?: number | null;
  duration_estimation_reasoning?: string | null;
  training_scenario_template?: string | null;
}

export interface TrainingSessionSummary {
  id: string;
  status: string | null;
  supervisor_id: string | null;
  started_at: string | null;
  completed_at: string | null;
  total_tasks: number | null;
  tasks_completed: number | null;
}

export interface TrainingCompletionResult {
  session_id: string;
  confidence_boost?: number;
  new_confidence?: number;
  promoted_to_intern?: boolean;
  [key: string]: unknown;
}

/** Linked work evidence for a training session (backend-derived). */
export interface SessionEvidence {
  episodes: number;
  successes: number;
  success_ratio: number;
  window_started_at: string | null;
  required_episodes: number;
}

export interface ActionProposal {
  id: string;
  tenant_id?: string | null;
  agent_id: string;
  agent_name: string | null;
  canvas_id?: string | null;
  session_id?: string | null;
  title: string | null;
  description: string | null;
  proposal_type: string | null;
  status: string | null;
  proposed_action: Record<string, unknown> | null;
  reasoning: string | null;
  reversible: boolean | null;
  created_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
}

export interface ActionProposalExecutionResult {
  success: boolean;
  [key: string]: unknown;
}

export interface ActionProposalApprovalResult {
  message?: string;
  proposal_id?: string;
  execution_result: ActionProposalExecutionResult;
}

// apiClient.fetch exists at runtime (attached in lib/api.ts) but is not part
// of the axios type surface — route through one typed accessor instead of
// sprinkling casts at every call site.
type FetchLike = (url: string, init?: ApiFetchOptions) => Promise<Response>;
const rawFetch = apiClient as unknown as { fetch: FetchLike };
const fetchJson: FetchLike = (url, init) => rawFetch.fetch(url, init);

function query(params: Record<string, string | number | undefined>): string {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== '') qs.set(k, String(v));
  });
  const s = qs.toString();
  return s ? `?${s}` : '';
}

// ── Training proposals (STUDENT journey) ────────────────────────────────────

export async function listTrainingProposals(opts: {
  agentId?: string;
  statusFilter?: string;
  limit?: number;
} = {}): Promise<TrainingProposal[]> {
  const res = await fetchJson(
    `/api/maturity/training/proposals${query({
      agent_id: opts.agentId,
      status_filter: opts.statusFilter,
      limit: opts.limit,
    })}`
  );
  const body = await res.json();
  return body.proposals ?? [];
}

export async function getTrainingProposal(
  proposalId: string
): Promise<TrainingProposalDetail> {
  const res = await fetchJson(
    `/api/maturity/training/proposals/${proposalId}`
  );
  return res.json();
}

/** Approve a training proposal; returns the created session id. */
export async function approveTrainingProposal(
  proposalId: string,
  durationOverride?: Record<string, unknown>
): Promise<{ session_id: string; proposal_id: string }> {
  const res = await fetchJson(
    `/api/maturity/training/proposals/${proposalId}/approve`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approve: true, duration_override: durationOverride }),
    }
  );
  if (!res.ok) throw new Error(`Approve failed (${res.status})`);
  return res.json();
}

export async function rejectTrainingProposal(
  proposalId: string,
  reason: string
): Promise<void> {
  const res = await fetchJson(
    `/api/maturity/training/proposals/${proposalId}/reject`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    }
  );
  if (!res.ok) throw new Error(`Reject failed (${res.status})`);
}

/** Live linked-evidence counts for a training session. */
export async function getTrainingSessionEvidence(
  sessionId: string
): Promise<SessionEvidence> {
  const res = await fetchJson(
    `/api/maturity/training/sessions/${sessionId}/evidence`
  );
  if (!res.ok) throw new Error(`Evidence fetch failed (${res.status})`);
  return res.json();
}

export async function completeTrainingSession(
  sessionId: string,
  input: {
    /** Supervisor's claimed score — the backend caps it by linked evidence. */
    performance_score?: number;
    supervisor_feedback: string;
    errors_count?: number;
    /** Ignored by the backend: task progress comes from the episode ledger. */
    tasks_completed?: number;
    total_tasks?: number;
    capabilities_developed?: string[];
    capability_gaps_remaining?: string[];
  }
): Promise<TrainingCompletionResult> {
  const res = await fetchJson(
    `/api/maturity/training/sessions/${sessionId}/complete`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        capabilities_developed: [],
        capability_gaps_remaining: [],
        ...input,
      }),
    }
  );
  if (!res.ok) {
    // Surface the backend's structured reason (e.g. insufficient linked
    // evidence) instead of a bare status code.
    let message = `Complete failed (${res.status})`;
    try {
      const body = await res.json();
      const detail = body?.detail;
      if (typeof detail === 'string') message = detail;
      else if (detail?.message) message = detail.message;
    } catch {
      // non-JSON error body — keep the generic message
    }
    throw new Error(message);
  }
  return res.json();
}

export async function getTrainingHistory(
  agentId: string,
  limit = 50
): Promise<TrainingSessionSummary[]> {
  const res = await fetchJson(
    `/api/maturity/agents/${agentId}/training-history${query({ limit })}`
  );
  const body = await res.json();
  return body.training_history ?? [];
}

// ── Canvas training panel (/canvas/{id} training tab) ───────────────────────

export interface CanvasTrainingAgent {
  id: string;
  name: string | null;
  tier: string | null;
  confidence: number | null;
  domain: string | null;
}

export interface CanvasTrainingSession {
  id: string;
  agent_id: string;
  status: string | null;
  started_at: string | null;
  completed_at: string | null;
  lesson_plan: Record<string, unknown> | null;
  supervisor_note?: string | null;
  supervisor_feedback?: string | null;
  canvas_id?: string | null;
  promoted_to_intern?: boolean;
  performance_score?: number | null;
  evidence: SessionEvidence;
}

/** One entry of the agent's learning journal (mentor lesson or observation). */
export interface TeachingPoint {
  /** Stable handle for editing/removing THIS point (stored uuid, or the
   * legacy positional `log:<index>` handle for rows written before ids). */
  id: string;
  source: string; // "teacher" | "observation"
  topic: string;
  text: string;
  learned_at: string | null;
  /** Set when a human corrected this point in place (learned_at is preserved). */
  edited_at?: string | null;
  /** Indicates formula origin only. */
  reviewed_formula?: boolean;
  /** Source assignment run for this reviewed formula, when provenance matches
   * this agent and workspace. Never any other provenance fields. */
  reviewed_formula_source_run_id?: string | null;
  teacher_agent_id?: string | null;
  /** The canvas the lesson was taught on (right-panel teaches), when captured. */
  canvas?: { canvas_id: string; name: string; canvas_type: string; label: string } | null;
  scope?: string;
  goal_id?: string | null;
  applies_to?: string[];
  format_spec?: Record<string, unknown>;
  conditions?: Record<string, unknown>;
  context?: Record<string, unknown>;
  revision?: number;
  workspace_id?: string | null;
}

export interface CanvasTrainingContext {
  canvas_id: string;
  agent: CanvasTrainingAgent | null;
  linked_session: CanvasTrainingSession | null;
  pending_proposal: TrainingProposal | null;
  viewer_is_supervisor: boolean;
  /** All teaching points given to the agent, newest first. */
  teaching_points?: TeachingPoint[];
}

/**
 * Everything the canvas training panel needs in one read: which agent is
 * being trained on this canvas, the linked training session (with live
 * evidence), any pending training proposal, and whether the viewer may use
 * the supervisor controls.
 */
export async function getCanvasTrainingContext(
  canvasId: string,
  agentIdHint?: string
): Promise<CanvasTrainingContext> {
  const res = await fetchJson(
    `/api/maturity/training/context${query({
      canvas_id: canvasId,
      agent_id: agentIdHint,
    })}`
  );
  if (!res.ok) throw new Error(`Context fetch failed (${res.status})`);
  return res.json();
}

export interface TeachAgentOptions {
  asPlaybook?: boolean;
  playbookCanvasType?: string;
  appliesTo?: string[];
  formatSpec?: Record<string, unknown>;
  conditions?: Record<string, unknown>;
  context?: Record<string, unknown>;
  /** Explicit lesson scope. 'goal' requires a non-blank goalId. */
  scope?: 'global' | 'goal';
  /** Goal the lesson is limited to when scope is 'goal'. */
  goalId?: string;
  /** Wire-name alias accepted for callers that mirror the backend field. */
  goal_id?: string;
}

/** Deliver a mentor lesson to a STUDENT agent (the learning channel).
 * canvasId (the canvas the panel is teaching from) is snapshotted into the
 * lesson so retrieval later knows what the lesson was about. */
export async function teachAgent(
  agentId: string,
  lesson: string,
  topic?: string,
  canvasId?: string,
  opts?: TeachAgentOptions
): Promise<{ status: string; playbook_id?: string | null; [key: string]: unknown }> {
  const scope = opts?.scope;
  const hasCamelGoalId = opts?.goalId !== undefined && opts?.goalId !== null;
  const hasSnakeGoalId = opts?.goal_id !== undefined && opts?.goal_id !== null;
  if (
    hasCamelGoalId && hasSnakeGoalId
    && opts?.goalId !== opts?.goal_id
  ) {
    throw new Error('Conflicting goal ids');
  }
  const rawGoalId = hasCamelGoalId ? opts?.goalId : opts?.goal_id;
  const goalId = typeof rawGoalId === 'string' ? rawGoalId.trim() : '';
  const hasGoalIdArg = hasCamelGoalId || hasSnakeGoalId;
  if (scope !== undefined && scope !== 'global' && scope !== 'goal') {
    throw new Error('Invalid teaching scope');
  }
  if (scope === 'goal') {
    if (!goalId) throw new Error('Goal scope requires a goal id');
  } else if (hasGoalIdArg) {
    // A goal id without explicit goal scope is contradictory: never let it
    // fall through as a legacy global lesson.
    throw new Error("A goal id requires scope 'goal'");
  }
  const res = await fetchJson(`/api/agents/${agentId}/teach`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      lesson,
      topic,
      canvas_id: canvasId,
      // Explicit scope and goal id are TOP-LEVEL TeachRequest fields. Legacy
      // global calls omit both so their payload is unchanged.
      ...(opts?.scope ? { scope: opts.scope } : {}),
      ...(scope === 'goal' ? { goal_id: goalId } : {}),
      // Playbook Journey P2: opt-in structured capture — the lesson ALSO
      // becomes a playbook draft in the Training tab's review queue.
      ...(opts?.asPlaybook ? { as_playbook: true } : {}),
      ...(opts?.playbookCanvasType ? { playbook_canvas_type: opts.playbookCanvasType } : {}),
      ...(opts?.appliesTo ? { applies_to: opts.appliesTo } : {}),
      ...(opts?.formatSpec ? { format_spec: opts.formatSpec } : {}),
      ...(opts?.conditions ? { conditions: opts.conditions } : {}),
      ...(opts?.context ? { context: opts.context } : {}),
    }),
  });
  if (!res.ok) throw new Error(`Teach failed (${res.status})`);
  const body = await res.json();
  // /api/agents/{id}/teach answers through BaseAPIRouter.success_response,
  // i.e. {success, data: {status, playbook_id, ...}, message, timestamp}
  // (backend/tests/api/test_chat_assistant_and_teaching.py asserts
  // resp.json()["data"]["status"]). Callers read `status`/`playbook_id` off
  // the return value, so unwrap `data` — with a bare-payload fallback for
  // direct/test mocks and any future unwrapping proxy.
  if (body && typeof body === 'object' && body.data && typeof body.data === 'object') {
    return body.data as {
      status: string;
      playbook_id?: string | null;
      [key: string]: unknown;
    };
  }
  return body;
}

export interface TeachingHistoryEvent {
  id: string;
  point_id: string;
  action: "corrected" | "withdrawn";
  actor_id: string;
  at: string;
  reason: string | null;
  from_revision: number;
  to_revision: number | null;
  before_text: string;
  after_text: string | null;
  source_run_id: string | null;
  changed_fields: string[];
}

export interface TeachingPointMutationOptions {
  /** Optional human reason, capped at 500 characters by the backend. */
  reason?: string;
  /** Optimistic concurrency guard: rejects with 409 when stale. */
  expected_revision?: number;
}

const STALE_TEACHING_POINT_MESSAGE =
  "This teaching point changed since it was loaded. Refresh and try again.";

function teachingPointErrorDetail(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const record = body as Record<string, unknown>;
  const detail = record.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object") {
    const detailRecord = detail as Record<string, unknown>;
    if (typeof detailRecord.message === "string" && detailRecord.message.trim()) {
      return detailRecord.message;
    }
    const nested = detailRecord.error;
    if (
      nested && typeof nested === "object"
      && typeof (nested as Record<string, unknown>).message === "string"
      && String((nested as Record<string, unknown>).message).trim()
    ) {
      return String((nested as Record<string, unknown>).message);
    }
  }
  if (typeof record.message === "string" && record.message.trim()) return record.message;
  return null;
}

function teachingPointError(message: string, status: number): Error {
  return Object.assign(new Error(message), {
    status,
    stale: status === 409,
  });
}

/** Supervisor-only audit trail for an agent's teaching journal, newest first. */
export async function getTeachingHistory(
  agentId: string
): Promise<TeachingHistoryEvent[]> {
  const res = await fetchJson(
    `/api/maturity/agents/${encodeURIComponent(agentId)}/teaching-history`
  );
  if (!res.ok) {
    if (res.status === 403) {
      throw teachingPointError("Only supervisors can view teaching history", 403);
    }
    throw teachingPointError(`Teaching history fetch failed (${res.status})`, res.status);
  }
  const body = await res.json();
  return Array.isArray(body?.events) ? (body.events as TeachingHistoryEvent[]) : [];
}

/** Correct ONE teaching point in the agent's journal, in place.
 *
 * Learning grows the log; this fixes it. The lesson is permanent guidance
 * injected at work time, so a wrong/duplicated rule must be correctable —
 * same channel that may teach (`teachAgent`), i.e. any signed-in human. */
export async function updateTeachingPoint(
  agentId: string,
  pointId: string,
  patch: {
    text?: string;
    topic?: string;
    applies_to?: string[];
    format_spec?: Record<string, unknown>;
    conditions?: Record<string, unknown>;
    context?: Record<string, unknown>;
    reason?: string;
    expected_revision?: number;
  }
): Promise<void> {
  const res = await fetchJson(
    `/api/maturity/agents/${agentId}/teaching-points/${encodeURIComponent(pointId)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }
  );
  if (!res.ok) {
    let detail: string | null = null;
    try {
      detail = teachingPointErrorDetail(await res.json());
    } catch {
      // non-JSON error body — keep the fallback message
    }
    const message = detail
      ?? (res.status === 409
        ? STALE_TEACHING_POINT_MESSAGE
        : `Teaching point update failed (${res.status})`);
    throw teachingPointError(message, res.status);
  }
}

/** Remove one teaching point (supervisor-only on the backend). */
export async function deleteTeachingPoint(
  agentId: string,
  pointId: string,
  options?: TeachingPointMutationOptions
): Promise<void> {
  const body: TeachingPointMutationOptions = {};
  const reason = typeof options?.reason === 'string' ? options.reason.trim() : '';
  if (reason) body.reason = reason;
  if (
    typeof options?.expected_revision === 'number'
    && Number.isInteger(options.expected_revision)
    && options.expected_revision >= 1
  ) {
    body.expected_revision = options.expected_revision;
  }
  const hasBody = Object.keys(body).length > 0;
  const res = await fetchJson(
    `/api/maturity/agents/${agentId}/teaching-points/${encodeURIComponent(pointId)}`,
    {
      method: 'DELETE',
      ...(hasBody
        ? {
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }
        : {}),
    }
  );
  if (!res.ok) {
    if (res.status === 403) {
      throw teachingPointError('Only supervisors can delete a teaching point', 403);
    }
    let detail: string | null = null;
    if (res.status === 409) {
      try {
        detail = teachingPointErrorDetail(await res.json());
      } catch {
        // non-JSON error body — keep the stale fallback message
      }
    }
    const message = res.status === 409
      ? (detail ?? STALE_TEACHING_POINT_MESSAGE)
      : `Teaching point delete failed (${res.status})`;
    throw teachingPointError(message, res.status);
  }
}

/** Supervisor edits the mentor-proposed lesson plan for a session. */
export async function updateTrainingGuidance(
  sessionId: string,
  lessonPlan: Record<string, unknown>,
  supervisorNote?: string
): Promise<{ success: boolean; lesson_plan: Record<string, unknown> | null }> {
  const res = await fetchJson(
    `/api/maturity/training/sessions/${sessionId}/guidance`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(
        supervisorNote !== undefined
          ? { lesson_plan: lessonPlan, supervisor_note: supervisorNote }
          : { lesson_plan: lessonPlan }
      ),
    }
  );
  if (!res.ok) throw new Error(`Guidance save failed (${res.status})`);
  return res.json();
}

export async function appendTrainingTask(
  sessionId: string,
  task: string,
  supervisorNote: string
): Promise<{ success: boolean; lesson_plan: Record<string, unknown> | null }> {
  const res = await fetchJson(
    `/api/maturity/training/sessions/${sessionId}/guidance`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ append_task: task, supervisor_note: supervisorNote }),
    }
  );
  if (!res.ok) throw new Error(`Training task save failed (${res.status})`);
  const data = (await res.json()) as {
    success?: boolean;
    lesson_plan?: Record<string, unknown> | null;
  };
  const plan = data.lesson_plan ?? null;
  const tasks = plan && Array.isArray(plan.tasks) ? plan.tasks : [];
  if (data.success !== true || !tasks.includes(task)) {
    throw new Error('Training task was not saved to the lesson plan');
  }
  return data as { success: boolean; lesson_plan: Record<string, unknown> | null };
}

export interface GraduationReadiness {
  ready?: boolean;
  score?: number;
  episode_count?: number;
  intervention_rate?: number;
  recommendation?: string;
  gaps?: string[];
  current_maturity?: string;
  target_maturity?: string;
  assessment?: QualificationAssessment;
  assessment_evidence?: QualificationEvidenceBundle[];
  [key: string]: unknown;
}

export function qualificationStateLabel(state?: string): string {
  const labels: Record<string, string> = {
    valid: 'Qualified',
    unresolved_missing: 'Review needed',
    unresolved_failed: 'Review did not pass',
    unresolved_stale: 'Review needs refresh',
    unresolved_scope: 'Review scope changed',
    unresolved_evaluator_unqualified: 'Evaluator not qualified',
    unresolved_no_suitable: 'No suitable evaluator',
    configuration_required: 'Configuration required',
    legacy_unassessed: 'Owner exception (unassessed)',
    manual_override: 'Owner override (unassessed)',
    system_exempt: 'System exception (unassessed)',
    not_required: 'Not required',
    unknown: 'Status unavailable',
  };
  if (!state) return labels.unknown;
  return labels[state] || state.replace(/_/g, ' ');
}

export function isQualificationReviewPending(
  assessment?: {
    review_action_id?: string;
    allowed?: boolean;
    state?: string;
  } | null
): boolean {
  if (!assessment?.review_action_id || assessment.allowed === true) return false;
  return assessment.state === 'unresolved_missing'
    || assessment.state === 'unresolved_failed';
}

export async function requestQualificationReview(
  agentId: string,
  targetMaturity: string,
  evidenceRefs: Array<{ kind: string; id: string }>,
  rubricVersion?: string
): Promise<{ action_id?: string; state?: string; [key: string]: unknown }> {
  const res = await fetchJson('/api/episodes/graduation/qualification/request', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      agent_id: agentId,
      target_maturity: targetMaturity,
      evidence_refs: evidenceRefs,
      rubric_version: rubricVersion,
    }),
  });
  const body: any = await res.json().catch((): null => null);
  if (!res.ok) {
    const detail = body?.detail;
    const message = detail?.message || detail?.error?.message
      || `Qualification review request failed (${res.status})`;
    throw new Error(message);
  }
  return body;
}

export async function getGraduationReadiness(
  agentId: string,
  targetMaturity = 'INTERN'
): Promise<GraduationReadiness> {
  const res = await fetchJson(
    `/api/episodes/graduation/readiness/${agentId}${query({
      target_maturity: targetMaturity,
    })}`
  );
  if (!res.ok) throw new Error(`Readiness fetch failed (${res.status})`);
  return res.json();
}

export interface GraduationPromotionResult {
  agent_id: string;
  new_maturity: string;
  promoted: true;
  operation_id?: string;
  audit_id?: string;
  verification?: Record<string, unknown>;
}

const promotionRecord = (value: unknown): Record<string, unknown> | undefined =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : undefined;

/** One response boundary for fetch and API-client graduation consumers. */
export async function readGraduationPromotionResponse(
  res: Response, agentId: string, newMaturity: string
): Promise<GraduationPromotionResult> {
  let raw: unknown;
  try { raw = await res.json(); } catch { /* Unreadable is never confirmation. */ }
  const body = promotionRecord(raw);
  const data = body && 'data' in body ? promotionRecord(body.data) : body;
  const detail = promotionRecord(body?.detail) ?? body;
  const verification = promotionRecord(data?.verification) ?? promotionRecord(detail?.verification);
  const receiptConfirmed = verification === undefined || (
    ['verified', 'already_applied'].includes(String(verification.status)) &&
    verification.effect === 'committed'
  );
  const uncertain = res.status === 503 || (
    verification !== undefined && verification.effect !== 'none' && !receiptConfirmed
  );
  const target = newMaturity.toUpperCase();
  const confirmed = res.ok && body?.success !== false && data?.promoted === true &&
    data.agent_id === agentId && typeof data.new_maturity === 'string' &&
    ['INTERN', 'SUPERVISED', 'AUTONOMOUS'].includes(target) &&
    data.new_maturity.toUpperCase() === target && receiptConfirmed && !uncertain;
  if (!confirmed) {
    const denied = data?.promoted === false || (res.status >= 400 && res.status < 500);
    const message = uncertain || !denied
      ? 'Promotion could not be confirmed. Refresh the agent status before trying again; do not repeat the request.'
      : 'Promotion was not applied. Review the current readiness and refresh the agent status.';
    // Preserve the original opaque identity for reconciliation without showing
    // raw server/provider errors or automatically sending another request.
    const operationId = detail?.operation_id ?? data?.operation_id;
    throw Object.assign(new Error(message), {
      operationId: typeof operationId === 'string' ? operationId : undefined,
      verification,
    });
  }
  return data as unknown as GraduationPromotionResult;
}

/** Promote an agent to the next tier (graduation). Supervisor-only backend. */
export async function promoteAgent(
  agentId: string,
  newMaturity: string
): Promise<GraduationPromotionResult> {
  const res = await fetchJson(
    `/api/episodes/graduation/promote${query({
      agent_id: agentId,
      new_maturity: newMaturity,
    })}`,
    { method: 'POST', retry: false }
  );
  return readGraduationPromotionResponse(res, agentId, newMaturity);
}

export interface GraduationProgress {
  current_tier?: string;
  next_tier?: string | null;
  episodes_to_next?: number | null;
  next_threshold_episodes?: number | null;
  episode_count?: number;
  [key: string]: unknown;
}

/** Tier progress from the shared /api/agents surface (AgentCard badge data). */
export async function getAgentGraduationProgress(
  agentId: string
): Promise<GraduationProgress> {
  const res = await fetchJson(`/api/agents/${agentId}/graduation-progress`);
  if (!res.ok) throw new Error(`Progress fetch failed (${res.status})`);
  return res.json();
}

// ── Self-directed STUDENT -> INTERN validation ──────────────────────────────
// GET /api/maturity/training/self-directed — evidence vs graduation floors
// for one agent (canvas panel card) or the whole STUDENT queue.

export async function fetchSelfDirectedProgress(
  agentId: string
): Promise<SelfDirectedAgentProgress> {
  const res = await fetchJson(
    `/api/maturity/training/self-directed${query({ agent_id: agentId })}`
  );
  if (!res.ok) throw new Error(`Self-directed progress fetch failed (${res.status})`);
  const payload = await res.json();
  const agents: SelfDirectedAgentProgress[] = payload?.agents ?? [];
  if (!agents.length) {
    throw new Error("No self-directed progress recorded for this agent");
  }
  return agents[0];
}

// ── Action proposals (INTERN journey) ───────────────────────────────────────

export async function listActionProposals(opts: {
  agentId?: string;
  statusFilter?: string;
  limit?: number;
  signal?: AbortSignal;
} = {}): Promise<ActionProposal[]> {
  const res = await fetchJson(
    `/api/maturity/proposals${query({
      agent_id: opts.agentId,
      status_filter: opts.statusFilter,
      limit: opts.limit,
    })}`,
    { signal: opts.signal }
  );
  if (!res.ok) throw new Error(`Action proposal list failed (${res.status})`);
  const body = await res.json();
  if (!Array.isArray(body?.proposals)) {
    throw new Error('Action proposal list returned an invalid payload');
  }
  return body.proposals;
}

export async function approveActionProposal(
  proposalId: string,
  modifications?: Record<string, unknown>
): Promise<ActionProposalApprovalResult> {
  const res = await fetchJson(
    `/api/maturity/proposals/${encodeURIComponent(proposalId)}/approve`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approve: true, modifications }),
    }
  );
  if (!res.ok) throw new Error(`Approve failed (${res.status})`);
  return res.json();
}

export async function rejectActionProposal(
  proposalId: string,
  reason: string
): Promise<void> {
  const res = await fetchJson(
    `/api/maturity/proposals/${encodeURIComponent(proposalId)}/reject`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    }
  );
  if (!res.ok) throw new Error(`Reject failed (${res.status})`);
}
