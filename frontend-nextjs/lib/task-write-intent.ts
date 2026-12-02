/** One account-scoped original task operation, retained before transport. */
import { authFetch } from './auth-headers';
import { projectScope, ProjectScope } from './project-write-intent';
export type TaskScope = ProjectScope;
export interface TaskIntent {
  version: 1; scope: TaskScope; kind: 'create' | 'update' | 'delete'; taskId: string | null;
  operationId: string; request: Record<string, unknown>;
}
const quoteFields = ['id','title','description','dueDate','priority','status','project','tags','estimatedHours','actualHours','color','metadata'];
const editable = ['title','description','dueDate','priority','status','project','tags','estimatedHours','actualHours','color','metadata'];
const same = (a: unknown,b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const clone = (value: unknown) => JSON.parse(JSON.stringify(value));
const key = (scope: TaskScope) => `atom.task.write.${[scope.actor_id,scope.tenant_id,scope.workspace_id].map(encodeURIComponent).join('.')}`;
export function taskQuote(value: any): Record<string, unknown> {
  if (!value || typeof value.id !== 'string' || !value.id || typeof value.title !== 'string'
      || !quoteFields.every(field => Object.prototype.hasOwnProperty.call(value,field))) {
    throw new Error('The current task could not be confirmed. Refresh before editing.');
  }
  return clone(Object.fromEntries(quoteFields.map(field => [field,value[field]])));
}
function material(value: any, kind: TaskIntent['kind']): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Task details are required.');
  const result: Record<string, unknown> = {};
  if (kind !== 'delete') for (const field of editable) {
    if (Object.prototype.hasOwnProperty.call(value,field)) {
      if (value[field] === undefined) { if (field === 'project') result[field]=null; else if (field === 'tags') result[field]=[]; }
      else result[field] = clone(value[field]);
    }
  }
  if (kind === 'create' && (typeof result.title !== 'string' || !result.title.trim())) throw new Error('Task title is required.');
  if (kind !== 'create') result.expected_task = taskQuote(value.expected_task);
  return result;
}
export function readTaskIntent(scopeValue: TaskScope): TaskIntent | null {
  const scope = projectScope(scopeValue); const raw = sessionStorage.getItem(key(scope));
  if (raw === null) return null;
  const value = JSON.parse(raw);
  if (!value || value.version !== 1 || !same(projectScope(value.scope),scope)
      || !['create','update','delete'].includes(value.kind)
      || Object.keys(value).some(field => !['version','scope','kind','taskId','operationId','request'].includes(field))
      || (value.kind === 'create' ? value.taskId !== null : typeof value.taskId !== 'string' || !value.taskId)
      || typeof value.operationId !== 'string' || !value.operationId.startsWith(`agent:task-${value.kind}:`)
      || !/^[A-Za-z0-9:_-]{1,180}$/.test(value.operationId)
      || !same(material(value.request,value.kind),value.request)
      || (value.kind !== 'create' && value.request.expected_task.id !== value.taskId)) {
    throw new Error('The previous task operation cannot be inspected. Do not submit a replacement.');
  }
  return {version:1,scope,kind:value.kind,taskId:value.taskId,operationId:value.operationId,request:value.request};
}
export function beginTaskIntent(scopeValue: TaskScope, kind: TaskIntent['kind'], taskId: string | null, value: unknown): TaskIntent {
  const scope = projectScope(scopeValue);
  if (readTaskIntent(scope)) throw new Error('Check the previous task operation before starting another.');
  if (kind !== 'create' && !taskId) throw new Error('The original task is required.');
  const nonce = globalThis.crypto?.randomUUID?.();
  if (!nonce) throw new Error('A task operation identity could not be retained. Nothing was submitted.');
  const intent: TaskIntent = {version:1,scope,kind,taskId,operationId:`agent:task-${kind}:${nonce}`,request:material(value,kind)};
  sessionStorage.setItem(key(scope),JSON.stringify(intent));
  if (!same(readTaskIntent(scope),intent)) throw new Error('The original task request was not retained. Nothing was submitted.');
  return intent;
}
function retained(intent: TaskIntent): void {
  if (!same(readTaskIntent(intent.scope),intent)) throw new Error('The original task operation changed. Nothing was submitted.');
}
export function finishTaskIntent(intent: TaskIntent): void {
  retained(intent);sessionStorage.removeItem(key(intent.scope));
  if (sessionStorage.getItem(key(intent.scope)) !== null) throw new Error('The operation was confirmed but recovery state could not be cleared.');
}
function originalRequest(intent: TaskIntent) {
  return {...intent.request,operation_id:intent.operationId,
    expected_actor_id:intent.scope.actor_id,expected_tenant_id:intent.scope.tenant_id,expected_workspace_id:intent.scope.workspace_id};
}
function confirmedTaskResponse(intent: TaskIntent, response: any, body: any, inspectOnly: boolean): any {
  const proof=body?.verification;
  if (body?.cancelled===true || body?.status==='cancelled') {
    if (!(response.ok || response.status===409) || body.cancelled!==true || body.status!=='cancelled'
        || body.operation_id!==intent.operationId || body.audit_id!==intent.operationId || proof?.audit_id!==intent.operationId
        || !['verified','already_applied'].includes(proof?.status) || proof.effect!=='committed'
        || proof.effect_scope!=='request_cancellation' || body.original_effect!=='none' || body.original_kind!==intent.kind
        || typeof body.task_id!=='string' || !body.task_id || (intent.taskId!==null && body.task_id!==intent.taskId)) {
      throw new Error('The request cancellation is not confirmed. Keep the original request.');
    }
    retained(intent);return body;
  }
  const committed = ['verified','already_applied'].includes(proof?.status) && proof.effect === 'committed'
    && body.audit_id === intent.operationId && proof.audit_id === intent.operationId;
  const unchanged = !inspectOnly && proof?.status === 'no_change' && proof.effect === 'none' && body.audit_id === null;
  if (!response.ok || body.success !== true || body.operation_id !== intent.operationId || !(committed || unchanged)) {
    throw new Error('The original task operation is not confirmed. Check it before starting another.');
  }
  if (intent.kind === 'delete') {
    if (!committed || body.deleted !== intent.taskId) throw new Error('The original task deletion is not confirmed.');
  } else {
    const saved=taskQuote(body.task);
    if (![body.task.createdAt,body.task.updatedAt].every(value=>typeof value==='string' && Number.isFinite(new Date(value).getTime()))) throw new Error('The task result is incomplete. Keep the original request.');
    if (intent.taskId !== null && saved.id !== intent.taskId) throw new Error('Task result does not match the original.');
    for (const [field,value] of Object.entries(intent.request)) {
      if (field === 'expected_task') continue;
      const expected = field === 'title' && typeof value === 'string' ? value.trim() : value;
      const equal = field === 'dueDate' && typeof expected === 'string' && typeof saved[field] === 'string'
        ? new Date(expected).getTime() === new Date(saved[field] as string).getTime() : same(saved[field],expected);
      if (!equal) throw new Error('The task result does not match the retained request.');
    }
  }
  retained(intent);return body;
}
export async function runTaskIntent(intent: TaskIntent, inspectOnly = false): Promise<any> {
  retained(intent);const request=originalRequest(intent);
  const url=inspectOnly ? `/api/v1/tasks/operations/${encodeURIComponent(intent.operationId)}/reconcile`
    : '/api/v1/tasks'+(intent.taskId===null?'':`/${encodeURIComponent(intent.taskId)}`);
  const response=await authFetch(url,{method:inspectOnly || intent.kind==='create'?'POST':intent.kind==='delete'?'DELETE':'PUT',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(inspectOnly?{kind:intent.kind,task_id:intent.taskId,request}:request)});
  return confirmedTaskResponse(intent,response,await response.json(),inspectOnly);
}
export async function cancelTaskIntent(intent: TaskIntent): Promise<any> {
  retained(intent);
  const response=await authFetch(`/api/v1/tasks/operations/${encodeURIComponent(intent.operationId)}/cancel`,{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind:intent.kind,task_id:intent.taskId,request:originalRequest(intent)})});
  // Only a verified cancellation or verified original commit can release the
  // retained request. A missing receipt or unknown outcome never suffices.
  return confirmedTaskResponse(intent,response,await response.json(),true);
}
