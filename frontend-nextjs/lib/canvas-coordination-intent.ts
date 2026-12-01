/** Browser identity/recovery for the existing durable coordination operation. */
import { apiClient } from './api';

export interface CoordinationIntent {
  version: 1; actorId: string; canvasId: string; operationId: string; agentIds: string[];
}
export interface CoordinationReport {
  operation_id: string; canvas_id: string; status: string; success: boolean;
  agent_results: { agent_id: string; status: string; job_id?: string; output?: string }[];
  execution_mode?: string;
  planning_results?: {agent_id:string;phase:'descriptor'|'topology';status:string;job_id?:string;output?:string}[];
  final_output?: string; requires_reconciliation?: boolean; do_not_repeat?: boolean;
  verification: { status: string; effect: string; completion_audit_id?: string };
}
export class CoordinationError extends Error {
  constructor(message: string) { super(message); this.name='CoordinationError'; Object.setPrototypeOf(this,new.target.prototype); }
}
const refusedStarts=new WeakMap<CoordinationError,string>();
const key=(actor:string,canvas:string)=>`atom.canvas.coordination.${encodeURIComponent(actor)}.${encodeURIComponent(canvas)}`;
const prefix='agent:canvas-coordinate:';
export const isCoordinationOperationId=(value:unknown):value is string=>typeof value==='string'&&value.startsWith(prefix)&&/^[A-Za-z0-9:_-]{1,180}$/.test(value);
const fields=['version','actorId','canvasId','operationId','agentIds'];
const states=['admitted','running','waiting','completed','partial','failed','cancelled','uncertain'];
const terminal=['completed','partial','failed','cancelled'];
const same=(a:CoordinationIntent|null,b:CoordinationIntent)=>a!==null && JSON.stringify(a)===JSON.stringify(b);
export function readCoordinationIntent(actorId:string,canvasId:string):CoordinationIntent|null {
  if(!actorId || !canvasId) throw new CoordinationError('Sign in before checking this task.');
  const raw=sessionStorage.getItem(key(actorId,canvasId)); if(raw===null) return null;
  const v=JSON.parse(raw);
  if(v?.version!==1 || v.actorId!==actorId || v.canvasId!==canvasId
    || !isCoordinationOperationId(v.operationId)
    || !Array.isArray(v.agentIds) || !v.agentIds.length
    || v.agentIds.some((x:unknown)=>typeof x!=='string'||!x)
    || new Set(v.agentIds).size!==v.agentIds.length
    || Object.keys(v).some(k=>!fields.includes(k)))
    throw new CoordinationError('The saved task cannot be verified. Do not submit another task.');
  return {version:1,actorId,canvasId,operationId:v.operationId,agentIds:[...v.agentIds]};
}
export function beginCoordination(actorId:string,canvasId:string,agentIds:string[]):CoordinationIntent {
  if(readCoordinationIntent(actorId,canvasId)) throw new CoordinationError('Check the original task first.');
  if(!agentIds.length || agentIds.some(x=>typeof x!=='string'||!x) || new Set(agentIds).size!==agentIds.length)
    throw new CoordinationError('Select the attached agents for this task.');
  const nonce=globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  const intent:CoordinationIntent={version:1,actorId,canvasId,operationId:prefix+nonce,agentIds:[...agentIds]};
  sessionStorage.setItem(key(actorId,canvasId),JSON.stringify(intent));
  if(!same(readCoordinationIntent(actorId,canvasId),intent)) throw new CoordinationError('Could not save the task identity. Nothing was submitted.');
  return intent;
}
function retained(intent:CoordinationIntent) {
  if(!same(readCoordinationIntent(intent.actorId,intent.canvasId),intent))
    throw new CoordinationError('The original task identity changed. Nothing was submitted.');
}
export function verifyCoordinationReport(value:any,intent:CoordinationIntent):CoordinationReport {
  const proof=value?.verification, rows=value?.agent_results;
  if(value?.operation_id!==intent.operationId || value.canvas_id!==intent.canvasId
    || !states.includes(value.status) || value.success!==(value.status==='completed')
    || !['verified','already_applied'].includes(proof?.status) || proof.effect!=='committed'
    || !Array.isArray(rows) || rows.length!==intent.agentIds.length
    || new Set(rows.map((x:any)=>x?.agent_id)).size!==rows.length
    || rows.some((x:any)=>!intent.agentIds.includes(x?.agent_id)||typeof x.status!=='string'
      || (x.output!==undefined && typeof x.output!=='string')
      || (x.job_id!==undefined && (typeof x.job_id!=='string'||!x.job_id))
      || (['waiting','awaiting_information','awaiting_input','awaiting_approval','paused'].includes(x.status)
        && (typeof x.job_id!=='string'||!x.job_id)))
    || (value.final_output!==undefined && typeof value.final_output!=='string')
    || (value.status==='completed' && (typeof proof.completion_audit_id!=='string'||!proof.completion_audit_id
      || value.do_not_repeat===true || value.requires_reconciliation===true
      || rows.some((x:any)=>!['success','completed','objective_satisfied'].includes(x.status)
        || typeof x.output!=='string'||!x.output.trim())))
    || (value.status==='uncertain' && (value.do_not_repeat!==true||value.requires_reconciliation!==true)))
    throw new CoordinationError('The original task result is unverified. Check its status; do not repeat it.');
  if(value.execution_mode==='governed_dynamic'||value.planning_results!==undefined) {
    const planning=value.planning_results;
    const successful=['success','completed','objective_satisfied'];
    const known=[...successful,'not_started','pending','running','waiting','awaiting_information','awaiting_input','awaiting_approval','paused','failed','cancelled','stopped','uncertain'];
    if(value.execution_mode!=='governed_dynamic'||!Array.isArray(planning)
      ||planning.length!==intent.agentIds.length+1
      ||planning.some((row:any)=>!intent.agentIds.includes(row?.agent_id)
        ||!['descriptor','topology'].includes(row?.phase)||!known.includes(row?.status)
        ||(row.status!=='not_started'&&(typeof row.job_id!=='string'||!row.job_id))
        ||(row.job_id!==undefined&&(typeof row.job_id!=='string'||!row.job_id))
        ||(row.output!==undefined&&typeof row.output!=='string'))
      ||intent.agentIds.some(id=>planning.filter((row:any)=>row.agent_id===id&&row.phase==='descriptor').length!==1)
      ||planning.filter((row:any)=>row.phase==='topology').length!==1
      ||new Set(planning.filter((row:any)=>row.job_id).map((row:any)=>row.job_id)).size!==planning.filter((row:any)=>row.job_id).length
      ||planning.some((row:any)=>row.job_id&&rows.some((work:any)=>work.job_id===row.job_id))
      ||(value.status==='completed'&&planning.some((row:any)=>!successful.includes(row.status))))
      throw new CoordinationError('The original planning result is unverified. Check its status; do not repeat it.');
  }
  return value;
}
async function request(intent:CoordinationIntent,method:'GET'|'POST',suffix:string,body?:object):Promise<CoordinationReport> {
  try {
    retained(intent);
    const response=await apiClient.fetch(`/api/agent-coordination/canvas/${encodeURIComponent(intent.canvasId)}${suffix}`,{
      method, retry:false, headers:{'Content-Type':'application/json'}, ...(body?{body:JSON.stringify(body)}:{})});
    const payload=await response.json();
    retained(intent);
    if(!response.ok) {
      const detail=payload?.detail, proof=detail?.verification;
      if(method==='POST' && suffix==='/coordinate' && detail?.operation_id===intent.operationId
        && proof?.effect==='none' && ['refused','not_applied','not_attempted','conflict','refuted'].includes(proof.status)
        && proof.replay!=='do_not_repeat' && proof.do_not_repeat!==true
        && proof.requires_reconciliation!==true && detail.do_not_repeat!==true && detail.requires_reconciliation!==true) {
        const error=new CoordinationError('The task was not started. Refresh your access and selection before trying again.');
        refusedStarts.set(error,JSON.stringify(intent));throw error;
      }
      throw new CoordinationError('The task is not confirmed. Check the original task before taking another action.');
    }
    return verifyCoordinationReport(payload?.data,intent);
  } catch(error) {
    if(error instanceof CoordinationError) throw error;
    throw new CoordinationError('Confirmation is unavailable. Check the original task; do not submit it again.');
  }
}
export function submitCoordination(intent:CoordinationIntent,task:string) {
  if(typeof task!=='string'||!task.trim()) return Promise.reject(new CoordinationError('Describe the task first.'));
  return request(intent,'POST','/coordinate',{task,required_agents:intent.agentIds,coordination_strategy:'sequential',operation_id:intent.operationId,expected_actor_id:intent.actorId});
}
export function recoverCoordination(intent:CoordinationIntent) {
  return request(intent,'GET',`/coordination/operations/${encodeURIComponent(intent.operationId)}`);
}
export function continueCoordination(intent:CoordinationIntent) {
  return request(intent,'POST',`/coordination/operations/${encodeURIComponent(intent.operationId)}/continue`);
}
export function finishCoordination(intent:CoordinationIntent,report:CoordinationReport) {
  retained(intent); verifyCoordinationReport(report,intent);
  if(!terminal.includes(report.status)||report.do_not_repeat||report.requires_reconciliation)
    throw new CoordinationError('The original task still needs attention.');
  sessionStorage.removeItem(key(intent.actorId,intent.canvasId));
  if(sessionStorage.getItem(key(intent.actorId,intent.canvasId))!==null)
    throw new CoordinationError('The result is verified but its saved identity could not be cleared.');
}

/** Only the exact fresh response observed above may release an unstarted intent. */
export function releaseRefusedCoordination(intent:CoordinationIntent,error:unknown) {
  if(!(error instanceof CoordinationError)||refusedStarts.get(error)!==JSON.stringify(intent))
    throw new CoordinationError('The original task remains unverified.');
  retained(intent);
  sessionStorage.removeItem(key(intent.actorId,intent.canvasId));
  if(sessionStorage.getItem(key(intent.actorId,intent.canvasId))!==null)
    throw new CoordinationError('The unstarted task identity could not be cleared.');
  refusedStarts.delete(error);
}

/** Adopt a verified original only after the owning UI has checked its identity. */
export function retainRecoveredCoordination(intent:CoordinationIntent,report:CoordinationReport) {
  verifyCoordinationReport(report,intent);
  if(!isCoordinationOperationId(intent.operationId)||intent.version!==1
    ||typeof intent.actorId!=='string'||!intent.actorId||typeof intent.canvasId!=='string'||!intent.canvasId
    ||Object.keys(intent).some(k=>!fields.includes(k))||!Array.isArray(intent.agentIds)||!intent.agentIds.length
    ||intent.agentIds.some(x=>typeof x!=='string'||!x)||new Set(intent.agentIds).size!==intent.agentIds.length)
    throw new CoordinationError('The original task identity is unverified.');
  if(readCoordinationIntent(intent.actorId,intent.canvasId)!==null)
    throw new CoordinationError('Check the already saved original task first.');
  sessionStorage.setItem(key(intent.actorId,intent.canvasId),JSON.stringify(intent));
  if(!same(readCoordinationIntent(intent.actorId,intent.canvasId),intent))
    throw new CoordinationError('Could not retain the original task identity.');
}
