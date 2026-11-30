import { apiClient } from './api-client';

export type FeedbackIntentKind = 'agent' | 'canvas-clear';
export interface FeedbackVerification {
  status: string;
  effect: 'none' | 'committed' | 'unknown';
  replay?: string;
}
export interface FeedbackReceipt {
  operation_id: string;
  audit_id: string;
  verification: FeedbackVerification;
  feedback_id?: string;
  adjudication?: string;
  reasoning?: string | null;
  duplicate?: boolean;
  cleared?: boolean;
  changed?: boolean;
}
export interface AgentFeedbackInput {
  original_output: string;
  user_correction: string;
  input_context?: string;
}

/** Unknown means reconcile this intent; it never authorizes another POST. */
export class FeedbackOutcomeError extends Error {
  constructor(public readonly operationId: string,
              public readonly confirmedNoEffect: boolean) {
    super(confirmedNoEffect ? 'Feedback was refused; no change was made.'
      : 'Feedback confirmation is unavailable. Check the original operation.');
    Object.setPrototypeOf(this, new.target.prototype);
    this.name = 'FeedbackOutcomeError';
  }
}

export function feedbackOperationId(kind: FeedbackIntentKind): string {
  if (!globalThis.crypto?.randomUUID) throw new Error('Secure operation identity is unavailable.');
  return `agent:${kind === 'agent' ? 'feedback' : 'canvas-feedback'}:${globalThis.crypto.randomUUID()}`;
}

function expectedOperation(kind: FeedbackIntentKind, operationId: string): string {
  const prefix = `agent:${kind === 'agent' ? 'feedback' : 'canvas-feedback'}:`;
  return operationId.startsWith(prefix) ? operationId : prefix + operationId;
}

function receipt(body: unknown, kind: FeedbackIntentKind, operationId: string): FeedbackReceipt {
  const data = body as Partial<FeedbackReceipt> | null;
  const verification = data?.verification;
  const confirmed = verification?.status === 'verified' || verification?.status === 'already_applied';
  const validEffect = verification?.effect === 'committed' || verification?.effect === 'none';
  if (!data || data.operation_id !== expectedOperation(kind, operationId)
      || data.audit_id !== data.operation_id || !confirmed || !validEffect
      || (kind === 'agent' && (typeof data.feedback_id !== 'string' || !data.feedback_id))
      || (kind === 'canvas-clear' && (typeof data.cleared !== 'boolean' || typeof data.changed !== 'boolean'
        || data.cleared !== data.changed || (verification?.effect === 'none' && data.changed)))) {
    throw new FeedbackOutcomeError(operationId, false);
  }
  return data as FeedbackReceipt;
}

async function request(kind: FeedbackIntentKind, operationId: string,
  perform: () => Promise<{ data: any }>, readOnly = false): Promise<FeedbackReceipt> {
  try {
    const response = await perform();
    return receipt(kind === 'agent' ? response.data?.data : response.data, kind, operationId);
  } catch (error: any) {
    if (error instanceof FeedbackOutcomeError) throw error;
    const verification = error?.response?.data?.detail?.verification;
    const code = error?.response?.status;
    const none = !readOnly && code >= 400 && code < 500 && verification?.effect === 'none';
    throw new FeedbackOutcomeError(operationId, none);
  }
}

export function submitAgentFeedback(agentId: string, operationId: string, body: AgentFeedbackInput, viewerId?: string) {
  return request('agent', operationId, () => apiClient.post(
    `/api/agents/${encodeURIComponent(agentId)}/feedback`, body,
    { params: { operation_id: operationId, ...(viewerId ? { expected_actor_id: viewerId } : {}) }, retry: false, baseURL: '' }));
}

export function recoverAgentFeedback(agentId: string, operationId: string) {
  return request('agent', operationId, () => apiClient.get(
    `/api/agents/${encodeURIComponent(agentId)}/feedback/operations/${encodeURIComponent(operationId)}`,
    { retry: false, baseURL: '' }), true);
}

export function clearCanvasFeedback(canvasId: string, operationId: string, inputSummary: string, viewerId?: string) {
  return request('canvas-clear', operationId, () => apiClient.post(
    `/api/canvas/${encodeURIComponent(canvasId)}/chat-feedback/clear`, { input_summary: inputSummary },
    { params: { operation_id: operationId, ...(viewerId ? { expected_actor_id: viewerId } : {}) }, retry: false, baseURL: '' }));
}

export function recoverCanvasFeedback(canvasId: string, operationId: string) {
  return request('canvas-clear', operationId, () => apiClient.get(
    `/api/canvas/${encodeURIComponent(canvasId)}/chat-feedback/operations/${encodeURIComponent(operationId)}`,
    { retry: false, baseURL: '' }), true);
}


export function submitReasoningFeedback(operationId: string, body: Record<string, unknown>, viewerId?: string) {
  return request('agent', operationId, () => apiClient.post('/api/reasoning/feedback', body,
    { params: { operation_id: operationId, ...(viewerId ? { expected_actor_id: viewerId } : {}) }, retry: false, baseURL: '' }));
}
