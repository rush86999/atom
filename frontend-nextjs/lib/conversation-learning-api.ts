import { apiClient } from "./api-client";
import type { EmailFactSuggestion } from "@/components/learning/EmailFactSuggestions";

export interface LearningReferenceCandidate {
  resource_id: string;
  dataset_name: string;
  original_file_name: string;
  sheet: string;
  source_version: string;
  status: string;
}

export type LearningCommercialTermKey =
  | "currency"
  | "freight"
  | "gross_margin"
  | "tax_rate"
  | "tax_amount"
  | "tax_basis"
  | "service_unit_price";

/**
 * One optional business term. Monetary terms (freight and tax_amount) may
 * carry their own currency. service_unit_price is a mentor-entered rate for
 * email-source-bound lessons and carries its own currency and unit. tax_rate
 * is the canonical decimal fraction from 0 to 1. gross_margin is a decimal
 * fraction below 1. tax_basis records a no-tax decision.
 */
export interface LearningCommercialTerm {
  value: string;
  currency?: string;
  unit?: string;
}

export type LearningCommercialTerms =
  Partial<Record<LearningCommercialTermKey, LearningCommercialTerm>>;

export interface LearningReview {
  candidate_id: string;
  status: string;
  revision: number;
  digest: string;
  review_ready: boolean;
  proposed_lesson: string;
  commercial_terms?: LearningCommercialTerms | null;
  email_source_binding?: EmailSourceBinding | null;
  evidence_screen?: Partial<Record<LearningCommercialTermKey,
    "matches_source" | "conflicts_with_source" | "unresolved">>;
  where_it_applies: {
    applies_to: string[];
    context: Record<string, unknown>;
  };
  artifact_and_protocol?: {
    format_spec: Record<string, unknown>;
    conditions: Record<string, unknown>;
    decision_options: string[];
  };
  referenced_data_and_versions: Array<{
    reference: string;
    relation: string;
    status: string;
    basis: string | null;
    resource_id: string | null;
    file_name: string | null;
    sheet: string | null;
    source_version: string | null;
    candidates: LearningReferenceCandidate[];
  }>;
  method_and_assumptions: {
    method_status: string;
    method: Record<string, any>;
  };
  exceptions: Array<Record<string, unknown>>;
  unresolved_questions: Array<{
    dependency_id: string;
    kind: string;
    status: string;
    question: string;
    resource_id: string | null;
  }>;
  supporting_messages: Array<{
    message_id: string;
    is_authority: boolean;
  }>;
  authority: {
    message_id: string;
    excerpt: string;
  };
  confirmed_by: string | null;
  confirmed_revision: number | null;
  rejected_by: string | null;
  rejected_reason: string;
  invalidated_reason: string;
  promoted_entry_id: string | null;
}

export interface LearningCandidatePayload {
  candidate: Record<string, any>;
  review: LearningReview;
  review_ready: boolean;
  blocking: Array<Record<string, any>>;
}

export interface LearningThread {
  thread_id: string;
  source_kind: string;
  subject: string;
  message_count: number;
  last_at: string;
}

export interface LearningEmployee {
  id: string;
  name: string;
  status: string;
  category: string;
  role: string;
}

export async function listLearningEmployees(): Promise<LearningEmployee[]> {
  const { data } = await apiClient.get(
    "/api/conversation-learning/employees"
  );
  return data?.employees || [];
}

export async function listLearningThreads(): Promise<LearningThread[]> {
  const { data } = await apiClient.get(
    "/api/conversation-learning/threads"
  );
  return data?.threads || [];
}

export interface ConversationEvidenceAuthoredSegment {
  text: string;
}

export interface ConversationEvidenceMessage {
  message_id: string;
  role: string;
  authored_segments?: Array<string | ConversationEvidenceAuthoredSegment>;
  [key: string]: any;
}

export interface ConversationEvidence {
  source_revision?: string;
  messages?: ConversationEvidenceMessage[];
  [key: string]: any;
}

export async function getConversationEvidence(
  threadId: string,
  sourceKind = "email"
): Promise<ConversationEvidence> {
  const { data } = await apiClient.post("/api/conversation-learning/evidence", {
    thread_id: threadId,
    source_kind: sourceKind,
  });
  return data;
}

export interface EmailFactSuggestionPreviewRequest {
  agent_id: string;
  thread_id: string;
  source_revision: string;
}

export interface EmailFactSuggestionPreviewResult {
  available: boolean;
  source_revision: string;
  suggestions: EmailFactSuggestion[];
}

export async function previewEmailFactSuggestions(
  payload: EmailFactSuggestionPreviewRequest
): Promise<EmailFactSuggestionPreviewResult> {
  const { data } = await apiClient.post(
    "/api/conversation-learning/email-fact-suggestions/preview",
    {
      agent_id: payload.agent_id,
      thread_id: payload.thread_id,
      source_revision: payload.source_revision,
    },
    { retry: false, timeout: 65_000 }
  );
  return data;
}

export interface CommunicationSuggestionPrefill {
  proposed_lesson?: string;
  format_spec?: {
    greeting?: string;
    signature?: string;
    subject_prefix?: string;
  };
}

export interface CommunicationSuggestion {
  available?: boolean;
  prefill?: CommunicationSuggestionPrefill | null;
  source_provenance?: unknown;
}

export interface CommunicationSuggestionRequest {
  thread_id: string;
  source_kind: "native_chat";
  agent_id: string;
  message_id: string;
  excerpt: string;
  source_revision: string;
  audience: string;
}

export async function suggestCommunicationFromFeedback(
  payload: CommunicationSuggestionRequest
): Promise<CommunicationSuggestion> {
  const { data } = await apiClient.post(
    "/api/conversation-learning/communication-suggestions",
    payload,
    { retry: false }
  );
  return data;
}

export interface CommunicationHistoryPreviewReference {
  message_id: string;
  revision: string;
  thread_id: string;
  sent_at: string;
  greeting: string;
}

export interface CommunicationHistoryPreviewResult {
  available: boolean;
  reason?: string;
  format_spec?: {
    greeting: string;
  };
  recipient?: string;
  independent_count?: number;
  supporting_references?: CommunicationHistoryPreviewReference[];
  source_revision?: string;
}

export interface CommunicationHistoryPreviewRequest {
  agent_id: string;
  recipient: string;
}

export async function previewCommunicationHistory(
  payload: CommunicationHistoryPreviewRequest
): Promise<CommunicationHistoryPreviewResult> {
  const { data } = await apiClient.post(
    "/api/conversation-learning/history-preview",
    { agent_id: payload.agent_id, recipient: payload.recipient },
    { retry: false, timeout: 55_000 }
  );
  return data;
}

export async function listLearningCandidates(
  threadId: string,
  sourceKind = "email"
): Promise<LearningCandidatePayload[]> {
  const { data } = await apiClient.get(
    `/api/conversation-learning/threads/${encodeURIComponent(threadId)}/candidates`,
    { params: { source_kind: sourceKind } }
  );
  return data?.candidates || [];
}

export async function getLearningCandidate(
  threadId: string,
  candidateId: string,
  sourceKind = "email"
): Promise<LearningCandidatePayload> {
  const { data } = await apiClient.get(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}`,
    { params: { thread_id: threadId, source_kind: sourceKind } }
  );
  return data;
}

export async function getLearningProposalIntent(threadId: string, operationId: string,
  agentId: string, sourceKind = "email"): Promise<LearningCandidatePayload> {
  const { data } = await apiClient.get(
    `/api/conversation-learning/proposal-intents/${encodeURIComponent(operationId)}`,
    { params: { thread_id: threadId, agent_id: agentId, source_kind: sourceKind } }
  );
  return data;
}

export interface EmailSourceBindingCitation {
  message_id: string;
  revision: string;
  excerpt: string;
  sent_at?: string | null;
}

export interface EmailSourceBinding {
  source_revision: string;
  citations: EmailSourceBindingCitation[];
}

export async function createLearningCandidate(payload: {
  operation_id?: string;
  thread_id: string;
  source_kind?: string;
  agent_id: string;
  proposed_lesson: string;
  method?: Record<string, any>;
  method_status?: string;
  applies_to?: string[];
  context?: Record<string, any>;
  commercial_terms?: LearningCommercialTerms;
  format_spec?: Record<string, any>;
  conditions?: Record<string, any>;
  decision_options?: string[];
  references?: Array<Record<string, any>>;
  authority_message_id?: string;
  authority_excerpt?: string;
  email_source_binding?: EmailSourceBinding;
}): Promise<LearningCandidatePayload> {
  const { data } = await apiClient.post(
    "/api/conversation-learning/candidates",
    payload,
    { retry: false }
  );
  return data;
}

export interface LearningHistoryEvent {
  event_id: string;
  kind: string;
  recorded_at: string;
  revision: number;
  status: string;
  recorded_digest: string;
  actor: string | null;
  actor_role: string;
  reason: string | null;
  reason_recorded: boolean;
  changed_fields: string[];
  before: LearningHistorySnapshot | null;
  after: LearningHistorySnapshot | null;
}

export interface LearningHistorySnapshot {
  revision: number;
  status: string;
  recorded_digest: string;
  proposed_lesson: string;
  method_status: string;
  applies_to: string[];
  decision_options: string[];
  context: unknown;
  commercial_terms?: LearningCommercialTerms | null;
  format_spec: unknown;
  conditions: unknown;
  method: unknown;
}

export interface LearningCandidateHistory {
  thread_id: string;
  source_kind: string;
  candidate_id: string;
  events: LearningHistoryEvent[];
  coverage: {
    history_complete: boolean;
    scan_limit: number;
    scan_truncated: boolean;
    out_of_scope_events_excluded: number;
    total_events: number;
    returned: number;
    limit: number;
    offset: number;
    has_more: boolean;
  };
  signatures: { present: boolean; detail: string };
  read_only: boolean;
}

export async function getLearningCandidateHistory(
  threadId: string,
  candidateId: string,
  options: { limit?: number; offset?: number } = {},
  sourceKind = "email"
): Promise<LearningCandidateHistory> {
  const { data } = await apiClient.get(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/history`,
    {
      params: {
        thread_id: threadId,
        source_kind: sourceKind,
        ...(options.limit ? { limit: options.limit } : {}),
        ...(options.offset ? { offset: options.offset } : {}),
      },
    }
  );
  return data;
}

export async function exportLearningCandidateHistory(
  threadId: string,
  candidateId: string,
  sourceKind = "email",
): Promise<LearningCandidateHistory> {
  const { data } = await apiClient.get<LearningCandidateHistory>(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/history/export`,
    { params: { thread_id: threadId, source_kind: sourceKind }, retry: false },
  );
  return data;
}

export async function reviseLearningCandidate(
  threadId: string,
  candidateId: string,
  payload: Record<string, unknown> & {
    expected_revision: number;
    expected_status?: string;
    proposed_lesson?: string;
    method?: Record<string, any>;
    method_status?: string;
    applies_to?: string[];
    context?: Record<string, unknown>;
    commercial_terms?: LearningCommercialTerms;
    format_spec?: Record<string, unknown>;
    conditions?: Record<string, unknown>;
    decision_options?: string[];
    reason?: string;
  },
  sourceKind = "email"
): Promise<LearningCandidatePayload> {
  const { data } = await apiClient.post(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/revise`,
    { thread_id: threadId, source_kind: sourceKind, ...payload },
    { retry: false }
  );
  return data;
}

export async function resolveLearningDependency(
  threadId: string,
  candidateId: string,
  payload: {
    dependency_id: string;
    resource_id?: string;
    column?: string;
    unit?: string;
    value?: unknown;
    confirmed_by?: string;
    expected_revision?: number;
    expected_status?: string;
  },
  sourceKind = "email"
): Promise<LearningCandidatePayload> {
  const { data } = await apiClient.post(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/resolve`,
    { thread_id: threadId, source_kind: sourceKind, ...payload },
    { retry: false }
  );
  return data;
}

export async function confirmLearningCandidate(
  threadId: string,
  candidateId: string,
  reviewer: string,
  expectedRevision: number,
  sourceKind = "email",
  expectedStatus = ""
): Promise<LearningCandidatePayload> {
  const { data } = await apiClient.post(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/confirm`,
    {
      thread_id: threadId,
      source_kind: sourceKind,
      reviewer,
      expected_revision: expectedRevision,
      ...(expectedStatus ? { expected_status: expectedStatus } : {}),
    },
    { retry: false }
  );
  return data;
}

export async function promoteLearningCandidate(
  threadId: string,
  candidateId: string,
  reviewer: string,
  expectedRevision: number,
  expectedDigest: string,
  sourceKind = "email",
  expectedStatus = ""
): Promise<{ lesson_id: string; candidate: Record<string, any> }> {
  const { data } = await apiClient.post(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/promote`,
    {
      thread_id: threadId,
      source_kind: sourceKind,
      reviewer,
      expected_revision: expectedRevision,
      expected_digest: expectedDigest,
      ...(expectedStatus ? { expected_status: expectedStatus } : {}),
    },
    { retry: false }
  );
  return data;
}

export async function applyLearningCandidate(
  threadId: string,
  candidateId: string,
  rows: Array<Record<string, unknown>>,
  fieldMapping: Record<string, string> = {},
  context: Record<string, unknown> = {},
  sourceKind = "email"
): Promise<{ lesson_id: string; result: Record<string, any> }> {
  const { data } = await apiClient.post(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/apply`,
    {
      thread_id: threadId,
      source_kind: sourceKind,
      rows,
      field_mapping: fieldMapping,
      context,
    },
    { retry: false }
  );
  return data;
}

export async function rejectLearningCandidate(
  threadId: string,
  candidateId: string,
  reviewer: string,
  reason = "",
  sourceKind = "email",
  expectedRevision = 0,
  expectedStatus = ""
): Promise<LearningCandidatePayload> {
  const { data } = await apiClient.post(
    `/api/conversation-learning/candidates/${encodeURIComponent(candidateId)}/reject`,
    {
      thread_id: threadId,
      source_kind: sourceKind,
      reviewer,
      reason,
      ...(expectedRevision ? { expected_revision: expectedRevision } : {}),
      ...(expectedStatus ? { expected_status: expectedStatus } : {}),
    },
    { retry: false }
  );
  return data;
}
