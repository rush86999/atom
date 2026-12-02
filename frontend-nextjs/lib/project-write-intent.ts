/** A retained, account-scoped project save. Recovery never invents a new request. */
import { authFetch } from './auth-headers';
export interface ProjectScope { actor_id: string; tenant_id: string; workspace_id: string }
export interface ProjectQuote { id: string; name: string; description: string | null; color: string }
export interface ProjectIntent {
  version: 1; scope: ProjectScope; kind: 'create' | 'update'; projectId: string | null;
  operationId: string; request: Record<string, unknown>;
}
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const fields = ['version', 'scope', 'kind', 'projectId', 'operationId', 'request'];
export function projectScope(value: any): ProjectScope {
  if (!value || !['actor_id','tenant_id','workspace_id'].every(key => typeof value[key] === 'string' && value[key])) {
    throw new Error('Current project access could not be confirmed.');
  }
  return { actor_id: value.actor_id, tenant_id: value.tenant_id, workspace_id: value.workspace_id };
}
export function projectQuote(value: any): ProjectQuote {
  if (!value || typeof value.id !== 'string' || !value.id || typeof value.name !== 'string'
      || !(value.description === null || typeof value.description === 'string') || typeof value.color !== 'string') {
    throw new Error('The current project could not be confirmed.');
  }
  return { id: value.id, name: value.name, description: value.description, color: value.color };
}
const key = (scope: ProjectScope) => `atom.project.write.${[scope.actor_id,scope.tenant_id,scope.workspace_id].map(encodeURIComponent).join('.')}`;
function requestMaterial(value: any, kind: ProjectIntent['kind']): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Project details are required.');
  const result: Record<string, unknown> = {};
  for (const field of ['name','description','color']) {
    if (Object.prototype.hasOwnProperty.call(value, field)) {
      if (!(typeof value[field] === 'string' || (field !== 'name' && value[field] === null))) throw new Error('Invalid project details.');
      result[field] = value[field];
    }
  }
  if (kind === 'create' && (typeof result.name !== 'string' || !result.name.trim())) throw new Error('Project name is required.');
  if (kind === 'update') result.expected_project = projectQuote(value.expected_project);
  return result;
}
export function readProjectIntent(scopeValue: ProjectScope): ProjectIntent | null {
  const scope = projectScope(scopeValue); const raw = sessionStorage.getItem(key(scope));
  if (raw === null) return null;
  const value = JSON.parse(raw);
  if (!value || value.version !== 1 || !same(projectScope(value.scope), scope)
      || !['create','update'].includes(value.kind) || Object.keys(value).some(field => !fields.includes(field))
      || (value.kind === 'create' ? value.projectId !== null : typeof value.projectId !== 'string' || !value.projectId)
      || typeof value.operationId !== 'string' || !value.operationId.startsWith(`agent:project-${value.kind}:`)
      || !/^[A-Za-z0-9:_-]{1,180}$/.test(value.operationId)
      || !same(requestMaterial(value.request, value.kind), value.request)) {
    throw new Error('The previous project save cannot be inspected. Do not start another save.');
  }
  return { version: 1, scope, kind: value.kind, projectId: value.projectId, operationId: value.operationId, request: value.request };
}
export function beginProjectIntent(scopeValue: ProjectScope, kind: ProjectIntent['kind'], projectId: string | null, value: unknown): ProjectIntent {
  const scope = projectScope(scopeValue);
  if (readProjectIntent(scope)) throw new Error('Check the previous project save before starting another.');
  if (kind === 'update' && !projectId) throw new Error('The original project is required.');
  const nonce = globalThis.crypto?.randomUUID?.();
  if (!nonce) throw new Error('A project save identity could not be retained. Nothing was submitted.');
  const intent: ProjectIntent = { version: 1, scope, kind, projectId, operationId: `agent:project-${kind}:${nonce}`, request: requestMaterial(value,kind) };
  sessionStorage.setItem(key(scope),JSON.stringify(intent));
  if (!same(readProjectIntent(scope),intent)) throw new Error('The project request was not retained. Nothing was submitted.');
  return intent;
}
function retained(intent: ProjectIntent): void {
  if (!same(readProjectIntent(intent.scope), intent)) throw new Error('The original project save changed. Nothing was submitted.');
}
export function finishProjectIntent(intent: ProjectIntent): void {
  retained(intent); sessionStorage.removeItem(key(intent.scope));
  if (sessionStorage.getItem(key(intent.scope)) !== null) throw new Error('The save was confirmed but recovery state could not be cleared.');
}
export async function runProjectIntent(intent: ProjectIntent, inspectOnly = false): Promise<any> {
  retained(intent);
  const request = { ...intent.request, operation_id: intent.operationId,
    expected_actor_id: intent.scope.actor_id, expected_tenant_id: intent.scope.tenant_id, expected_workspace_id: intent.scope.workspace_id };
  const url = inspectOnly ? `/api/v1/projects/operations/${encodeURIComponent(intent.operationId)}/reconcile`
    : '/api/v1/projects' + (intent.kind === 'update' ? `/${encodeURIComponent(intent.projectId!)}` : '');
  const response = await authFetch(url, { method: inspectOnly || intent.kind === 'create' ? 'POST' : 'PUT',
    headers: { 'Content-Type':'application/json' }, body: JSON.stringify(inspectOnly ? { kind:intent.kind, project_id:intent.projectId, request } : request) });
  const body = await response.json(); const proof = body?.verification;
  const committed = ['verified','already_applied'].includes(proof?.status) && proof.effect === 'committed'
    && body.audit_id === intent.operationId && proof.audit_id === intent.operationId;
  const unchanged = !inspectOnly && proof?.status === 'no_change' && proof.effect === 'none' && body.audit_id === null;
  const saved = projectQuote(body?.project);
  if (!response.ok || body.success !== true || body.operation_id !== intent.operationId || !(committed || unchanged)
      || (intent.projectId !== null && saved.id !== intent.projectId)
      || (typeof intent.request.name === 'string' && saved.name !== intent.request.name.trim())
      || ('description' in intent.request && saved.description !== intent.request.description)
      || (typeof intent.request.color === 'string' && saved.color !== intent.request.color.trim())) {
    throw new Error('The original project save is not confirmed. Check it before starting another.');
  }
  retained(intent);
  return body.project;
}
