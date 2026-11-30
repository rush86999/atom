/** Verified creation and original-receipt recovery; never retry publication. */
import { apiClient } from './api';

export interface SkillCreationIntent {
  version: 1;
  actorId: string;
  operationId: string;
  requestedName: string;
}
export type SkillCreationPayload = {
  name: string; description: string; instructions: string;
  capabilities: string[]; scripts: Record<string, string>;
};
export class SkillCreationError extends Error {
  constructor(message: string, readonly effect: 'none' | 'unknown' = 'unknown') {
    super(message); this.name = 'SkillCreationError'; Object.setPrototypeOf(this, new.target.prototype);
  }
}
const prefix = 'skill-package:create:';
const key = (actor: string) => `atom.skill-package.create.${encodeURIComponent(actor)}`;
const validOperation = (value: unknown): value is string =>
  typeof value === 'string' && value.startsWith(prefix) && /^[A-Za-z0-9:_-]{1,180}$/.test(value);

export function readSkillCreationIntent(actorId: string): SkillCreationIntent | null {
  const text = sessionStorage.getItem(key(actorId));
  if (text === null) return null;
  const value = JSON.parse(text);
  if (value?.version !== 1 || value.actorId !== actorId || !validOperation(value.operationId)
      || typeof value.requestedName !== 'string' || !value.requestedName) {
    throw new Error('The previous creation could not be inspected. Do not submit it again.');
  }
  return { version: 1, actorId, operationId: value.operationId, requestedName: value.requestedName };
}

export function beginSkillCreation(actorId: string, requestedName: string): SkillCreationIntent {
  if (!actorId || !requestedName || readSkillCreationIntent(actorId)) {
    throw new Error('Check the previous creation before starting another.');
  }
  const nonce = globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  const intent: SkillCreationIntent = { version: 1, actorId, requestedName, operationId: prefix + nonce };
  sessionStorage.setItem(key(actorId), JSON.stringify(intent));
  if (readSkillCreationIntent(actorId)?.operationId !== intent.operationId) {
    throw new Error('Could not retain this creation. Nothing was submitted.');
  }
  return intent;
}

export function finishSkillCreation(intent: SkillCreationIntent): void {
  if (readSkillCreationIntent(intent.actorId)?.operationId !== intent.operationId) {
    throw new Error('The retained creation changed. Check the original operation.');
  }
  sessionStorage.removeItem(key(intent.actorId));
  if (sessionStorage.getItem(key(intent.actorId)) !== null) {
    throw new Error('Creation status was confirmed, but its pending record could not be cleared.');
  }
}

const headers = (token?: string): Record<string, string> => ({
  'Content-Type': 'application/json',
  ...(typeof token === 'string' && token && !/\s/.test(token) ? { Authorization: `Bearer ${token}` } : {}),
});

async function inspect(response: Response, intent: SkillCreationIntent, allowNone: boolean): Promise<any> {
  let body: any;
  try { body = await response.json(); }
  catch { throw new SkillCreationError('The creation response could not be verified. Check the original operation.'); }
  const data = body?.data;
  const metadata = body?.metadata;
  const proof = data?.verification;
  if (response.ok && body?.success === true && data?.success === true
      && data.actor_id === intent.actorId && data.requested_name === intent.requestedName
      && typeof data.name === 'string' && data.name
      && data.operation_id === intent.operationId && data.audit_id === intent.operationId
      && metadata?.operation_id === intent.operationId && metadata?.audit_id === intent.operationId
      && ['verified', 'already_applied'].includes(proof?.status) && proof?.effect === 'committed'
      && proof.audit_id === intent.operationId
      && metadata?.verification?.status === proof.status && metadata?.verification?.effect === proof.effect
      && metadata?.verification?.audit_id === proof.audit_id) return data;
  const detail = body?.detail;
  if (allowNone && !response.ok && detail?.operation_id === intent.operationId
      && detail?.verification?.effect === 'none'
      && ['refused', 'not_applied', 'conflict', 'not_attempted'].includes(detail.verification.status)) {
    const messages: Record<string, string> = {
      PERMISSION_DENIED: 'Security review refused this package. Review its instructions and scripts.',
      TARGET_EXISTS: 'A package with this name already exists. Review it or choose another name.',
      AUTHORITY_CHANGED: 'Your access changed. Refresh before trying again.',
      ACTOR_CHANGED: 'The signed-in account changed. Refresh before trying again.',
    };
    throw new SkillCreationError(messages[detail?.error?.code] || 'The package was not created. Review the request before trying again.', 'none');
  }
  throw new SkillCreationError('Creation is not confirmed. Check the original operation; do not submit another creation.');
}

export async function submitSkillCreation(intent: SkillCreationIntent, payload: SkillCreationPayload, token?: string): Promise<any> {
  try {
    const response = await apiClient.fetch(`/api/admin/skills/?operation_id=${encodeURIComponent(intent.operationId)}`, {
      method: 'POST', headers: headers(token), retry: false,
      body: JSON.stringify({ ...payload, expected_actor_id: intent.actorId }),
    });
    return await inspect(response, intent, true);
  } catch (error) {
    if (error instanceof SkillCreationError) throw error;
    throw new SkillCreationError('Confirmation was lost. Check the original operation; do not submit it again.');
  }
}

export async function recoverSkillCreation(intent: SkillCreationIntent, token?: string): Promise<any> {
  try {
    const path = `/api/admin/skills/operations/${encodeURIComponent(intent.operationId)}`;
    const scope = `?expected_actor_id=${encodeURIComponent(intent.actorId)}`;
    let response = await apiClient.fetch(path + scope, { method: 'GET', headers: headers(token), retry: false });
    // Inspecting a pending, proven publication may offer receipt-only settlement.
    // This never calls the creation endpoint or resends scripts.
    const body = await response.clone().json().catch((): null => null);
    if (response.status === 503 && body?.detail?.can_reconcile === true
        && body.detail.operation_id === intent.operationId
        && body.detail.audit_id === intent.operationId
        && body.detail.verification?.audit_id === intent.operationId
        && body.detail.verification?.status === 'committed_unverified'
        && body.detail.verification?.effect === 'committed') {
      response = await apiClient.fetch(path + '/reconcile' + scope, { method: 'POST', headers: headers(token), retry: false });
    }
    return await inspect(response, intent, false);
  } catch (error) {
    if (error instanceof SkillCreationError) throw error;
    throw new SkillCreationError('The original creation is still unverified. Nothing was submitted again.');
  }
}
