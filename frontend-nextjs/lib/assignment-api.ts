import { apiClient } from "./api-client";

export interface AssignmentDisposition {
  decision: string;
  note: string;
  reviewer_id: string;
  operation_id: string;
  at: string;
}

export interface ManualFreightReceipt {
  manual: true;
  amount: string;
  currency: string;
  source_step_id: string;
  resource_id: string;
  workbook_revision: string;
  actor: string;
  question_id: string;
  price_cell: string;
  freight_cell: string;
  original_amount: string;
  amount_added: string;
  decision: "included" | "separate";
}

export interface AssignmentStep {
  step_id: string;
  title: string;
  operation_type: string;
  adapter: string;
  depends_on: string[];
  required: boolean;
  effect: string;
  status: string;
  recovery_class: string;
  operation_id: string | null;
  attempts: number;
  rechecks_remaining?: number;
  result_summary: string | null;
  result_value?: string | null;
  result_unit?: string | null;
  result_measure?: string | null;
  result_sources?: Array<{ kind: string; resource_id: string; version: string }>;
  result_breakdown?: { item_subtotal: string; freight: string; tax_amount: string; tax_treatment: "added" | "included" };
  quote_review_lines?: string[];
  row_scope?: { column: string; selected_count: number };
  aggregate_proof?: {
    operation: "sum" | "count";
    unit_column?: string;
    sources: { sheet: string; version: string; selected_count: number }[];
  };
  discount_dates?: {
    as_of: string;
    windows: Array<{ effective_from?: string; effective_to?: string }>;
  };
  price_proof?: {
    sheet: string;
    version: string;
    column: string;
    rows: number[];
    confirmed_price_currency?: string | null;
    evaluated_date?: string;
    row_dates?: Array<{
      row: number;
      valid_from?: string;
      valid_to?: string;
    }>;
  };
  formula_proof?: {
    cell: string;
    formula: string;
    computation: string;
    workbook_revision: string;
    cached_value: string;
    dependencies: Array<{
      sheet: string;
      cell: string;
      role: string;
      value: string;
      formula: string;
      source: string;
    }>;
    selected_for_question_id?: string;
    eligible_price_cells?: string[];
  };
  reviewed_freight?: {
    amount: string;
    currency: string;
    lesson_id: string;
    lesson_revision: string;
    source_step_id: string;
    resource_id: string;
    workbook_revision: string;
    freight_status?: "estimate";
    decision?: "included" | "separate";
    actor?: string;
    question_id?: string;
    price_cell?: string;
    freight_cell?: string;
    original_amount?: string;
    amount_added?: string;
  };
  manual_freight?: ManualFreightReceipt;
  reviewed_quantity?: {
    quantity?: string | number;
    unit?: string | number;
    output_quantity?: string | number;
    output_unit?: string | number;
    amount?: string | number;
    output_role?: string;
    lesson_id?: string;
    lesson_revision?: string | number;
    source_step_id?: string;
    resource_id?: string;
    workbook_revision?: string;
    [key: string]: unknown;
  };
  reviewed_service_price?: {
    value: string;
    currency: string;
    unit: string;
    lesson_id: string;
    lesson_revision: string;
    digest: string;
    source_revision: string;
  };
  prior_result_count?: number;
  historical_result?: boolean;
  artifact_revision: string | null;
  gap_ids: string[];
  waiting: Record<string, unknown>;
  verified_reply_source_bound?: boolean;
  approval_request: Record<string, unknown>;
  public_search_preview?: { query: string; publisher_domain: string | null };
  public_search_evidence?: QuestionResearchEvidence;
  standing_authority_receipt?: Record<string, any>;
  disposition?: AssignmentDisposition | null;
  failure: Record<string, unknown>;
}

export interface AssignmentMapping {
  concept: string;
  sheet: string;
  column: string;
  unit: string;
  unit_authority: string;
  required_unit: string;
  source_unit: string;
  source_unit_column: string;
  source_version: string;
  revision: number;
  lesson_id: string | null;
  lesson_revision: number | null;
  teaching_revision: string;
  source: string | null;
  dataset_name: string | null;
  external_id: string | null;
  available_columns: string[];
  numeric_columns: string[];
  correctable: boolean;
}

export interface AssignmentDeliverable {
  deliverable_id: string;
  kind: string;
  description: string;
  required: boolean;
  step_id: string | null;
  status: string;
  artifact_revision: string | null;
  artifact_path: string | null;
  sha256: string | null;
}

export type ModelReviewState = "reported" | "unconfirmed" | "rejected";

export interface ModelReviewRecord {
  stage: string | null;
  profile: string | null;
  version: string | null;
  provider: string | null;
  model: string | null;
  attempt_id: string | null;
  generation_id: string | null;
  state: ModelReviewState;
}

export interface QuestionResearchEvidence {
  status: "sources_found" | "no_results" | "unavailable";
  attached_at?: string;
  sources: {
    url: string;
    title: string;
    publisher_host: string;
    excerpt: string;
    published_date?: string;
  }[];
}

export interface AssignmentDetail {
  run_id: string;
  corrects_run_id?: string | null;
  task_version?: number | null;
  model_planning_enabled?: boolean;
  model_review?: ModelReviewRecord[] | null;
  can_assign_question_recipient?: boolean;
  can_download_email_drafts?: boolean;
  can_review_formula?: boolean;
  can_research_questions?: boolean;
  assignment: {
    assignment_id: string;
    objective: string;
    employee_id: string | null;
    workspace_id: string | null;
    plan_revision: number;
    status: string;
    teaching_revision: string | null;
    teaching_fingerprint: string | null;
    effective_lesson_ids?: Array<{ id: string; revision: number }>;
    mappings: AssignmentMapping[];
    mapping_history: Record<string, unknown>[];
    deliverables: AssignmentDeliverable[];
    sources: Record<string, unknown>[];
    authorized_actions: string[];
    standing_authority?: Record<string, any> | null;
    budget: Record<string, unknown>;
    progress?: {
      total_steps: number;
      required_steps: number;
      completed_steps: number;
      waiting_steps: number;
      failed_steps: number;
      uncertain_steps: number;
      open_gap_count: number;
    };
    teaching_history?: Array<Record<string, unknown>>;
    steps: AssignmentStep[];
    created_at: string | null;
    updated_at: string | null;
    completed_at: string | null;
  };
  open_gaps: Array<Record<string, any> & {
    research_evidence?: QuestionResearchEvidence[];
  }>;
  operations: Array<Record<string, any>>;
  disposition?: AssignmentDisposition | null;
  employee_job?: {
    objective?: string | null;
    status?: string | null;
    business_outcome?: {
      state?: string;
      basis?: string;
      verdict?: boolean | null;
    } | null;
    steps?: Array<{
      step_id?: string;
      title?: string;
      status?: string;
      readiness?: {
        truth?: string;
        blockers?: Array<Record<string, any>>;
      } | null;
      readiness_blocker?: {
        truth?: string;
        blockers?: Array<Record<string, any>>;
      } | null;
    }>;
    open_obligations?: Array<Record<string, any>>;
    waiting?: Array<{
      step_id?: string;
      fact?: string;
      subject?: string;
      party?: string;
      detail?: string;
      blocks?: string;
      expected_answer_type?: string;
      correlation_id?: string;
      since?: string;
    }>;
    ready_work?: Array<{ operation?: string; label?: string }>;
    business_requirements?: Array<{
      requirement_id?: string;
      operation?: string;
      label?: string;
      subject?: string;
      fact?: string;
      status?: string;
      next_action?: string;
    }>;
    routing_notice?: {
      state?: string;
      code?: string;
      message?: string;
      next_action?: string;
    } | null;
  };
}

export interface AssignmentSummary {
  run_id: string;
  created_at?: string | null;
  status: string;
  can_link_correction?: boolean;
  corrects_run_id?: string;
  assignment: {
    assignment_id: string;
    objective: string;
    state: string;
    plan_revision: number;
    current_action: string | null;
    progress?: {
      completed_steps: number;
      required_steps: number;
      waiting_steps: number;
    };
  };
}

export interface AssignmentSource {
  document_id?: string | null;
  source_document_id?: string | null;
  dataset_name: string;
  sheet: string;
  file_name: string;
  source: string;
  external_id: string;
  source_version: string;
  kind: string;
  columns: string[];
  numeric_columns: string[];
  quote_price_columns?: string[];
  row_count: number;
  coverage: Record<string, unknown>;
  ingested_at?: string | null;
}

export interface AssignmentAgent {
  id: string;
  name: string;
  status?: string;
  category?: string;
}

export async function uploadAssignmentSource(
  file: File
): Promise<Record<string, unknown>> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await apiClient.post<Record<string, unknown>>(
    "/api/documents/upload", form,
    { headers: { "Content-Type": "multipart/form-data" }, timeout: 120000 }
  );
  return data;
}

export async function listAssignmentSources(
  query = "",
  documentIds?: string[],
): Promise<AssignmentSource[]> {
  if (documentIds && documentIds.length > 0) {
    const params = new URLSearchParams();
    for (const documentId of documentIds) {
      params.append("document_id", documentId);
    }
    const { data } = await apiClient.get<AssignmentSource[]>(
      `/api/assignments/sources?${params.toString()}`
    );
    return data;
  }
  const { data } = await apiClient.get<AssignmentSource[]>(
    "/api/assignments/sources",
    { params: query ? { query } : undefined }
  );
  return data;
}

export async function listAssignmentAgents(): Promise<AssignmentAgent[]> {
  const { data } = await apiClient.get("/api/agents/", {
    params: { assignable_only: true },
  });
  const rows = Array.isArray(data) ? data : data?.data || [];
  return rows.map((row: Record<string, unknown>) => ({
    id: String(row.id || ""),
    name: String(row.name || row.id || "Employee"),
    status: row.status ? String(row.status) : undefined,
    category: row.category ? String(row.category) : undefined,
  })).filter((row: AssignmentAgent) => row.id);
}

export async function listAssignments(): Promise<AssignmentSummary[]> {
  const { data } = await apiClient.get<AssignmentSummary[]>(
    "/api/assignments?include_terminal=true"
  );
  return data;
}

export async function createAssignment(payload: {
  objective: string;
  conversation_id?: string;
  agent_id?: string;
  sources: Record<string, unknown>[];
  source_scope?: Record<string, unknown>;
  discover?: boolean;
  deliverables: Record<string, unknown>[];
  calculation?: Record<string, unknown>;
  outbound?: Record<string, unknown>;
  actions?: Record<string, unknown>[];
  authorized_actions?: string[];
  wait?: Record<string, unknown>;
  task_context?: Record<string, unknown>;
  transport?: string;
  standing_authority?: Record<string, unknown>;
  corrects_run_id?: string;
}): Promise<Record<string, any>> {
  // Creation is not idempotent on the server. The shared client retries
  // timeouts, and a cold first request can exceed the default 10s while the
  // run is already created — the retry then creates a second assignment.
  // Give creation its own longer budget and never auto-retry it.
  const { data } = await apiClient.post("/api/assignments", payload, {
    timeout: 60000,
    retry: false,
  });
  return data;
}

export async function createEmployeeAssignment(payload: {
  idempotency_key?: string;
  original_scope?: { actor_id: string; tenant_id: string; workspace_id: string };
  objective: string;
  conversation_id?: string;
  agent_id?: string;
  employee_id?: string;
  sources?: Record<string, unknown>[];
  source_scope?: Record<string, unknown>;
  task_context?: Record<string, unknown>;
  authorized_actions?: string[];
  budget?: Record<string, unknown>;
  teaching_terms?: Record<string, unknown>;
  corrects_run_id?: string;
  requested_output?: string;
  use_model?: boolean;
  use_reviewed_service_price?: boolean;
  quote_lines?: Array<{
    item_id: string;
    quantity: string;
    unit: string;
    pack_size: string;
    price_basis: string;
    currency: string;
  }>;
}): Promise<Record<string, any>> {
  // Objective-only start: the employee proposes read-only evidence work or
  // one targeted business question. Never retry creation on timeout.
  const { data } = await apiClient.post(
    "/api/assignments/from-objective",
    payload,
    // The objective start may run the model's discovery and one bounded
    // typed-work follow-up on the local 8B; both are bounded server-side.
    { timeout: 300000, retry: false },
  );
  return data;
}

export async function getAssignment(runId: string): Promise<AssignmentDetail> {
  const { data } = await apiClient.get<AssignmentDetail>(
    `/api/assignments/${encodeURIComponent(runId)}`
  );
  return data;
}

export type ModelReviewAction = "flag" | "withdraw";

export interface ModelReviewHistoryEntry {
  reviewer_id: string;
  at: string;
  reason: string;
  action: ModelReviewAction;
  revision: number;
}

export interface ModelReviewResponse {
  revision: number;
  history: ModelReviewHistoryEntry[];
}

export interface SubmitModelReviewInput {
  attempt_id: string;
  generation_id: string;
  expected_revision: number;
  action: ModelReviewAction;
  reason: string;
}

export async function getModelReview(
  runId: string,
  attemptId: string,
  generationId: string,
): Promise<ModelReviewResponse> {
  const { data } = await apiClient.get<ModelReviewResponse>(
    `/api/assignments/${encodeURIComponent(runId)}/model-review`,
    {
      params: { attempt_id: attemptId, generation_id: generationId },
      retry: false,
    },
  );
  return data;
}

export async function submitModelReview(
  runId: string,
  input: SubmitModelReviewInput,
): Promise<ModelReviewResponse> {
  const { data } = await apiClient.post<ModelReviewResponse>(
    `/api/assignments/${encodeURIComponent(runId)}/model-review`,
    input,
    { retry: false },
  );
  return data;
}

export async function recheckAssignmentRead(
  runId: string,
  stepId: string,
  operationId: string,
  correctionNote?: string
): Promise<AssignmentDetail> {
  const note = correctionNote?.trim();
  const { data } = await apiClient.post<AssignmentDetail>(
    `/api/assignments/${encodeURIComponent(runId)}/retry/${encodeURIComponent(stepId)}`,
    {
      expected_operation_id: operationId,
      reason: 'Recheck requested',
      ...(note ? { correction_note: note } : {})
    },
    { timeout: 300000, retry: false }
  );
  return data;
}

export interface AssignmentDispositionResult extends AssignmentDetail {
  disposition: AssignmentDisposition;
  status: "recorded" | "already_recorded";
}

export type AssignmentReviewDecision = "accept_failure" | "charge_outside_po";

export async function recordAssignmentDisposition(
  runId: string,
  stepId: string,
  operationId: string,
  note: string,
  disposition: AssignmentReviewDecision = "accept_failure"
): Promise<AssignmentDispositionResult> {
  const plainNote = typeof note === "string" ? note.trim() : "";
  if (!plainNote) {
    throw new Error("Enter a review note.");
  }
  if (plainNote.length > 300) {
    throw new Error("Review note must be 300 characters or fewer.");
  }
  const { data } = await apiClient.post<AssignmentDispositionResult>(
    `/api/assignments/${encodeURIComponent(runId)}/disposition/${encodeURIComponent(stepId)}`,
    {
      expected_operation_id: operationId,
      disposition,
      note: plainNote,
    },
    { retry: false }
  );
  return data;
}

export async function resumeAssignment(runId: string): Promise<AssignmentDetail> {
  const { data } = await apiClient.post<AssignmentDetail>(
    `/api/assignments/${encodeURIComponent(runId)}/resume`
  );
  return data;
}

export async function addAssignmentSource(
  runId: string,
  source: Record<string, unknown>,
  reason = "authorized source added to answer the employee question",
): Promise<Record<string, any>> {
  const { data } = await apiClient.post(
    `/api/assignments/${encodeURIComponent(runId)}/sources`,
    { source, reason },
    // A targeted answer now includes the bounded server-side continuation
    // (up to 180s), just like advance. Never retry a timed-out mutation.
    { timeout: 300000, retry: false },
  );
  return data;
}

export async function advanceAssignment(
  runId: string,
  payload: { use_model?: boolean; max_adaptations?: number;
    deadline_seconds?: number } = {},
): Promise<Record<string, any>> {
  const { data } = await apiClient.post(
    `/api/assignments/${encodeURIComponent(runId)}/advance`,
    payload,
    { timeout: 300000, retry: false },
  );
  return data;
}

export async function reassessAssignment(
  runId: string,
  reason = "explicit reassessment"
): Promise<Record<string, any>> {
  const { data } = await apiClient.post(
    `/api/assignments/${encodeURIComponent(runId)}/reassess`,
    { reason }
  );
  return data;
}

export async function cancelAssignment(
  runId: string,
  reason: string
): Promise<AssignmentDetail> {
  const { data } = await apiClient.post<AssignmentDetail>(
    `/api/assignments/${encodeURIComponent(runId)}/cancel`,
    { reason }
  );
  return data;
}

export async function assignQuestionRecipient(
  runId: string,
  questionId: string,
  recipientEmail: string,
  expectedTaskVersion: number,
) {
  const { data } = await apiClient.post<{ status: "assigned" | "already_assigned" }>(
    `/api/assignments/${encodeURIComponent(runId)}/gaps/${encodeURIComponent(questionId)}/recipient`,
    { recipient_email: recipientEmail, expected_task_version: expectedTaskVersion },
  );
  return data;
}

export async function submitQuestionResearch(
  runId: string,
  questionId: string,
  publicQuery: string,
  expectedTaskVersion: number,
  publisherDomain?: string,
): Promise<QuestionResearchEvidence> {
  const trimmedPublisherDomain = publisherDomain?.trim();
  const { data } = await apiClient.post<QuestionResearchEvidence>(
    `/api/assignments/${encodeURIComponent(runId)}/gaps/${encodeURIComponent(questionId)}/research`,
    {
      public_query: publicQuery,
      expected_task_version: expectedTaskVersion,
      ...(trimmedPublisherDomain
        ? { publisher_domain: trimmedPublisherDomain }
        : {}),
    },
    { timeout: 30000, retry: false },
  );
  return data;
}

export async function resolveAssignmentGap(
  runId: string,
  questionId: string,
  resolution: string,
  evidence = "",
  itemIds?: Record<string, string>
): Promise<AssignmentDetail> {
  const payload: Record<string, unknown> = { resolution, evidence };
  if (itemIds && Object.keys(itemIds).length > 0) {
    payload.item_ids = itemIds;
  }
  const { data } = await apiClient.post<AssignmentDetail>(
    `/api/assignments/${encodeURIComponent(runId)}/gaps/${encodeURIComponent(questionId)}/resolve`,
    payload,
    // Resolution may run the bounded server-side model continuation. Never
    // retry a timed-out mutation; a duplicate POST can report already_resolved.
    { timeout: 300000, retry: false },
  );
  return data;
}

export async function correctAssignmentMapping(
  runId: string,
  payload: {
    concept: string;
    expected_revision: number;
    column: string;
    unit?: string;
    evidence?: string;
    sheet?: string;
    source_version?: string;
  }
): Promise<AssignmentDetail> {
  const { data } = await apiClient.post<AssignmentDetail>(
    `/api/assignments/${encodeURIComponent(runId)}/mappings/correct`,
    payload
  );
  return data;
}

export async function recordAssignmentResponse(
  runId: string,
  correlationId: string,
  response: string,
  evidence = "",
  value?: unknown,
  source = ""
): Promise<Record<string, any>> {
  const { data } = await apiClient.post(
    `/api/assignments/${encodeURIComponent(runId)}/responses/${encodeURIComponent(correlationId)}`,
    { response, evidence, value, source }
  );
  return data;
}

export async function approveAssignmentStep(
  runId: string,
  stepId: string,
  note = ""
): Promise<Record<string, any>> {
  const { data } = await apiClient.post(
    `/api/assignments/${encodeURIComponent(runId)}/approve/${encodeURIComponent(stepId)}`,
    { note }
  );
  return data;
}

type FormulaGuidanceCommon = {
  source_step_id: string;
  task: string;
  category: string;
  measurement_cell: string;
  unit: string;
  maximum: string;
  expected_task_version: number;
};

export type FormulaPriceTreatment = "included" | "separate";

export type FormulaGuidancePayload =
  | (FormulaGuidanceCommon & {
      output_role: "freight_amount";
      output_currency: string;
      freight_status?: "estimate";
      price_cell?: string;
      price_treatment?: FormulaPriceTreatment;
    })
  | (FormulaGuidanceCommon & {
      output_role: "replenishment_quantity";
      output_unit: string;
    });

export async function approveFormulaGuidance(
  runId: string,
  payload: FormulaGuidancePayload
): Promise<Record<string, any>> {
  const { data } = await apiClient.post(
    `/api/assignments/${encodeURIComponent(runId)}/formula-guidance`,
    payload
  );
  return data;
}

export type FormulaCandidateSelectionPayload = {
  question_id: string;
  source_step_id: string;
  cell: string;
  expected_task_version: number;
};

export async function selectFormulaCandidate(
  runId: string,
  payload: FormulaCandidateSelectionPayload
): Promise<Record<string, any>> {
  const { data } = await apiClient.post<Record<string, any>>(
    `/api/assignments/${encodeURIComponent(runId)}/formula-candidate`,
    payload,
    { timeout: 300000, retry: false }
  );
  return data;
}

export async function reconcileAssignmentStep(
  runId: string,
  stepId: string,
  verdict: "applied" | "not_applied" | "insufficient" | "verify_outlook",
  evidence: string,
  evidenceRef?: string,
  providerRef?: string
): Promise<Record<string, any>> {
  const { data } = await apiClient.post(
    `/api/assignments/${encodeURIComponent(runId)}/reconcile/${encodeURIComponent(stepId)}`,
    {
      verdict,
      evidence,
      evidence_ref: evidenceRef || undefined,
      provider_ref: providerRef || undefined,
    }
  );
  return data;
}

export async function downloadAssignmentDeliverable(
  runId: string,
  deliverableId: string
): Promise<{ blob: Blob; filename: string }> {
  const response = await apiClient.get(
    `/api/assignments/${encodeURIComponent(runId)}/deliverables/${encodeURIComponent(deliverableId)}/download`,
    { responseType: "blob" }
  );
  const disposition = String(response.headers?.["content-disposition"] || "");
  const plain = /(?:^|;)\s*filename\s*=\s*"?([^";]+)"?/i.exec(disposition);
  const encoded = /(?:^|;)\s*filename\*\s*=\s*utf-8'[^']*'([^;]+)/i.exec(disposition);
  let filename = plain?.[1].trim() || "assignment-artifact";
  if (encoded) {
    try {
      filename = decodeURIComponent(encoded[1].trim()) || filename;
    } catch {
      // Keep the plain filename when the encoded alternative is malformed.
    }
  }
  return { blob: response.data as Blob, filename };
}

export interface AssignmentReplySourceInput {
  connection_id: string;
  registration_id: string;
  expected_sender: string;
  expires_at: string;
  expected_task_version: number;
  answer_kind: string;
}

export async function listAssignmentReplySources() {
  const { data } = await apiClient.get<{
    sources: Array<{
      connection_id: string;
      name: string;
      registration?: {
        phase: string;
        enabled: boolean;
        operation_id: string;
        event_types: string[];
      } | null;
    }>;
  }>("/api/v1/workflows/event-sources");

  return data.sources.flatMap(({ connection_id, name, registration }) =>
    registration?.phase === "registered" && registration.enabled &&
    registration.operation_id && registration.event_types?.includes("message.created")
      ? [{ connection_id, name, registration_id: registration.operation_id }]
      : [],
  );
}

export async function bindAssignmentReplySource(
  runId: string,
  questionId: string,
  input: AssignmentReplySourceInput,
) {
  const { data } = await apiClient.post<{ correlation_token: string; expires_at: string }>(
    `/api/assignments/${encodeURIComponent(runId)}/questions/${encodeURIComponent(questionId)}/reply-source`,
    input,
  );
  return data;
}

export async function recoverAssignmentReplySource(runId: string, questionId: string) {
  const { data } = await apiClient.get<{
    correlation_token: string;
    expires_at: string;
    answer_kind: string;
  }>(
    `/api/assignments/${encodeURIComponent(runId)}/questions/${encodeURIComponent(questionId)}/reply-source`,
  );
  return data;
}
