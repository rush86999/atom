/** One retained attachment intent; only a verified original receipt ends it. */
import { apiClient } from './api';
import type { CanvasAgent } from './canvas-api';

export interface CanvasAttachmentIntent {
  version: 1; actorId: string; canvasId: string; agentId: string; role: string; operationId: string;
}
export interface CanvasAttachmentResult {
  success: true; requested_role: string; actor_id: string; canvas_id: string; agent_id: string;
  operation_id: string; audit_id: string; join_status: 'joined' | 'already_present'; agents: CanvasAgent[];
  verification: { status: 'verified' | 'already_applied'; effect: 'committed'; audit_id: string; replay?: string };
}
export class CanvasAttachmentError extends Error {
  constructor(message: string, readonly effect: 'none' | 'unknown' = 'unknown') {
    super(message); this.name = 'CanvasAttachmentError'; Object.setPrototypeOf(this, new.target.prototype);
  }
}
const prefix = 'agent:canvas-attach:';
const key = (actor: string, canvas: string) => `atom.canvas.attachment.${encodeURIComponent(actor)}.${encodeURIComponent(canvas)}`;
const validOperation = (value: unknown): value is string => typeof value === 'string'
  && value.startsWith(prefix) && /^[A-Za-z0-9:_-]{1,180}$/.test(value);
const fields = ['version', 'actorId', 'canvasId', 'agentId', 'role', 'operationId'] as const;
const same = (a: CanvasAttachmentIntent | null, b: CanvasAttachmentIntent) => a !== null && fields.every(field => a[field] === b[field]);

export function readCanvasAttachmentIntent(actorId: string, canvasId: string): CanvasAttachmentIntent | null {
  if (!actorId || !canvasId) throw new Error('Sign in before inspecting an attachment.');
  const raw = sessionStorage.getItem(key(actorId, canvasId));
  if (raw === null) return null;
  const value = JSON.parse(raw);
  if (value?.version !== 1 || value.actorId !== actorId || value.canvasId !== canvasId
      || typeof value.agentId !== 'string' || !value.agentId || typeof value.role !== 'string' || !value.role
      || !validOperation(value.operationId) || Object.keys(value).some(field => !fields.includes(field as any))) {
    throw new Error('The previous attachment cannot be inspected. Do not submit another attachment.');
  }
  return { version: 1, actorId, canvasId, agentId: value.agentId, role: value.role, operationId: value.operationId };
}
export function beginCanvasAttachment(actorId: string, canvasId: string, agentId: string, role = 'collaborator'): CanvasAttachmentIntent {
  if (!actorId || !canvasId || !agentId || !role || readCanvasAttachmentIntent(actorId, canvasId)) {
    throw new Error('Check the previous attachment before starting another.');
  }
  const nonce = globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  const intent: CanvasAttachmentIntent = { version: 1, actorId, canvasId, agentId, role, operationId: prefix + nonce };
  sessionStorage.setItem(key(actorId, canvasId), JSON.stringify(intent));
  if (!same(readCanvasAttachmentIntent(actorId, canvasId), intent)) throw new Error('Could not retain this attachment. Nothing was submitted.');
  return intent;
}
export function finishCanvasAttachment(intent: CanvasAttachmentIntent): void {
  if (!same(readCanvasAttachmentIntent(intent.actorId, intent.canvasId), intent)) {
    throw new Error('The retained attachment changed. Check the original operation.');
  }
  sessionStorage.removeItem(key(intent.actorId, intent.canvasId));
  if (sessionStorage.getItem(key(intent.actorId, intent.canvasId)) !== null) throw new Error('The attachment was verified, but its saved status could not be cleared.');
}
const headers = (token?: string): Record<string, string> => ({ 'Content-Type': 'application/json',
  ...(typeof token === 'string' && token && !/\s/.test(token) ? { Authorization: `Bearer ${token}` } : {}) });
function retained(intent: CanvasAttachmentIntent): void {
  if (!same(readCanvasAttachmentIntent(intent.actorId, intent.canvasId), intent)) {
    throw new CanvasAttachmentError('The retained attachment changed. Nothing was submitted.', 'none');
  }
}
export function verifyCanvasAttachment(body: any,intent: CanvasAttachmentIntent): CanvasAttachmentResult {
  const proof = body?.verification;
  const target = Array.isArray(body?.agents) && body.agents.find((item: any) => item?.agent_id === intent.agentId && item?.canvas_id === intent.canvasId);
  if (body?.success === true && body.actor_id === intent.actorId
      && body.requested_role === intent.role && body.canvas_id === intent.canvasId && body.agent_id === intent.agentId
      && body.operation_id === intent.operationId && body.audit_id === intent.operationId
      && ['joined', 'already_present'].includes(body.join_status) && target
      && ['verified', 'already_applied'].includes(proof?.status) && proof.effect === 'committed'
      && proof.audit_id === intent.operationId) return body as CanvasAttachmentResult;
  throw new CanvasAttachmentError('Attachment is not confirmed. Check the original attachment; do not attach again.');
}
async function inspect(response: Response, intent: CanvasAttachmentIntent, allowNone: boolean): Promise<CanvasAttachmentResult> {
  let body: any;
  try { body = await response.json(); } catch { throw new CanvasAttachmentError('The attachment response could not be verified. Check the original attachment.'); }
  if (response.ok) return verifyCanvasAttachment(body,intent);
  const detail = body?.detail;
  if (allowNone && !response.ok && detail?.operation_id === intent.operationId
      && detail?.verification?.effect === 'none' && detail.verification.replay !== 'do_not_repeat'
      && ['refused', 'not_applied', 'conflict', 'not_attempted', 'refuted'].includes(detail.verification.status)) {
    throw new CanvasAttachmentError('The agent was not attached. Refresh your access and selection before trying again.', 'none');
  }
  throw new CanvasAttachmentError('Attachment is not confirmed. Check the original attachment; do not attach again.');
}
export async function submitCanvasAttachment(intent: CanvasAttachmentIntent, token?: string): Promise<CanvasAttachmentResult> {
  try {
    retained(intent);
    const response = await apiClient.fetch(`/api/canvas/${encodeURIComponent(intent.canvasId)}/agents`, {
      method: 'POST', headers: headers(token), retry: false,
      body: JSON.stringify({ agent_id: intent.agentId, role: intent.role, operation_id: intent.operationId, expected_actor_id: intent.actorId }),
    });
    return await inspect(response, intent, true);
  } catch (error) {
    if (error instanceof CanvasAttachmentError) throw error;
    throw new CanvasAttachmentError('Confirmation was lost. Check the original attachment; do not submit it again.');
  }
}
export async function recoverCanvasAttachment(intent: CanvasAttachmentIntent, token?: string): Promise<CanvasAttachmentResult> {
  try {
    retained(intent);
    const response = await apiClient.fetch(`/api/canvas/${encodeURIComponent(intent.canvasId)}/agents/operations/${encodeURIComponent(intent.operationId)}?expected_actor_id=${encodeURIComponent(intent.actorId)}&expected_role=${encodeURIComponent(intent.role)}`, {
      method: 'GET', headers: headers(token), retry: false,
    });
    return await inspect(response, intent, false);
  } catch {
    throw new CanvasAttachmentError('The original attachment is still unverified. Nothing was submitted again.');
  }
}
