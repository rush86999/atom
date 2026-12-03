/** Retain either exact task submission before transport; uncertainty never permits replacement. */
import { apiClient } from './api-client';

export interface LaunchScope { actor_id: string; tenant_id: string; workspace_id: string }
export interface LaunchIntent {
  kind?: 'employee_objective';
  version: 1; scope: LaunchScope; requestId: string; request: Record<string, unknown>;
}
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
export function launchScope(value: any): LaunchScope {
  if (!value || !['actor_id', 'tenant_id', 'workspace_id'].every(k => typeof value[k] === 'string' && value[k])) {
    throw new Error('Current assignment access could not be confirmed.');
  }
  return { actor_id: value.actor_id, tenant_id: value.tenant_id, workspace_id: value.workspace_id };
}
const storageKey = (scope: LaunchScope) => 'atom.assignment.launch.' +
  [scope.actor_id, scope.tenant_id, scope.workspace_id].map(encodeURIComponent).join('.');
const message = 'Check the original submission before starting another task.';
function requestMaterial(value: any): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)
      || typeof value.objective !== 'string' || !value.objective.trim()
      || 'idempotency_key' in value || 'original_scope' in value) throw new Error(message);
  const serialized = JSON.stringify(value);
  const copy = JSON.parse(serialized);
  if (!same(copy, value)) throw new Error('The task request could not be retained exactly.');
  return copy;
}
export function readLaunchIntent(scopeValue: LaunchScope): LaunchIntent | null {
  const scope = launchScope(scopeValue);
  const raw = sessionStorage.getItem(storageKey(scope));
  if (raw === null) return null;
  const value = JSON.parse(raw);
  if (!value || value.version !== 1 || !same(launchScope(value.scope), scope)
      || (Object.keys(value).sort().join(',') !== 'request,requestId,scope,version'
          && !(Object.keys(value).sort().join(',') === 'kind,request,requestId,scope,version' && value.kind === 'employee_objective'))
      || typeof value.requestId !== 'string' || !/^assignment:[a-f0-9-]{36}$/.test(value.requestId)
      || !same(requestMaterial(value.request), value.request)) throw new Error(message);
  return value;
}
export function beginLaunchIntent(scopeValue: LaunchScope, request: Record<string, unknown>, kind: 'guided' | 'employee_objective' = 'guided'): LaunchIntent {
  const scope = launchScope(scopeValue);
  if (kind !== 'guided' && kind !== 'employee_objective') throw new Error(message);
  if (readLaunchIntent(scope)) throw new Error(message);
  const nonce = globalThis.crypto?.randomUUID?.();
  if (!nonce) throw new Error('A task request identity could not be retained. Nothing was submitted.');
  const intent: LaunchIntent = { version: 1, scope, requestId: `assignment:${nonce}`, request: requestMaterial(request), ...(kind === 'employee_objective' ? { kind } : {}) };
  sessionStorage.setItem(storageKey(scope), JSON.stringify(intent));
  if (!same(readLaunchIntent(scope), intent)) throw new Error('The task request was not retained. Nothing was submitted.');
  return intent;
}
function retained(intent: LaunchIntent) {
  if (!same(readLaunchIntent(intent.scope), intent)) throw new Error(message);
}
export async function currentLaunchScope(): Promise<LaunchScope> {
  const { data } = await apiClient.get('/api/assignments/launch-scope');
  return launchScope(data?.scope);
}
export async function runLaunchIntent(intent: LaunchIntent, action: 'submit' | 'inspect' | 'discard'): Promise<any> {
  retained(intent);
  const path = action === 'submit' ? '' : action === 'inspect' ? '/reconcile-launch' : '/cancel-launch';
  const employee = intent.kind === 'employee_objective';
  const { data } = await apiClient.post('/api/assignments' + (employee ? '/from-objective' : '') + path,
    { ...intent.request, idempotency_key: intent.requestId, original_scope: intent.scope },
    { timeout: employee && action === 'submit' ? 300000 : 60000, retry: false });
  if (employee && data?.launch_kind !== 'employee_objective') throw new Error(message);
  if (!employee && data?.launch_kind === 'employee_objective') throw new Error(message);
  const proof = data?.launch_verification;
  const identity = data?.launch_identity;
  if (!identity || identity.request_id !== intent.requestId || !same(launchScope(identity), intent.scope)
      || !['verified', 'already_applied'].includes(proof?.status) || proof.effect !== 'committed'
      || typeof data.launch_operation_id !== 'string' || !data.launch_operation_id.startsWith('assignment-launch:')
      || proof.audit_id !== data.launch_operation_id) throw new Error(message);
  if (data.cancelled === true) {
    if (data.status !== 'cancelled' || data.original_effect !== 'none' || data.run_id !== null
        || proof.effect_scope !== 'request_cancellation') throw new Error(message);
  } else if (typeof data.run_id !== 'string' || !data.run_id || !data.assignment) throw new Error(message);
  retained(intent);
  return data;
}
/** Call only after runLaunchIntent returned its verified result. */
export function finishLaunchIntent(intent: LaunchIntent): void {
  retained(intent);
  sessionStorage.removeItem(storageKey(intent.scope));
  if (sessionStorage.getItem(storageKey(intent.scope)) !== null) throw new Error('The original result was confirmed, but recovery state could not be cleared.');
}
