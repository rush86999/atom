/** Discovery is navigation only. A selected original needs its authoritative GET. */
import {apiClient} from './api';
import {CoordinationError,isCoordinationOperationId,readCoordinationIntent,
 verifyCoordinationReport,type CoordinationIntent,type CoordinationReport} from './canvas-coordination-intent';

export interface DiscoveredCoordination {
 operation_id:string;canvas_id:string;status:string;created_at:string|null;
}
export interface CoordinationPage {
 actor_id:string;canvas_id:string;items:DiscoveredCoordination[];
 requires_reconciliation:boolean;has_more:boolean;next_offset:number;limit:number;
}
const states=['admitted','running','waiting','completed','partial','failed','cancelled','uncertain','unverified'];
const base=(canvas:string)=>`/api/agent-coordination/canvas/${encodeURIComponent(canvas)}/coordination/operations`;
async function readData(path:string) {
 try {
  const response=await apiClient.fetch(path,{method:'GET',retry:false,headers:{'Content-Type':'application/json'}});
  const body=await response.json();
  if(!response.ok)throw new CoordinationError('The previous tasks could not be confirmed.');
  return body?.data;
 } catch(error) {
  if(error instanceof CoordinationError)throw error;
  throw new CoordinationError('The previous tasks could not be confirmed.');
 }
}
export async function discoverCoordinations(actor:string,canvas:string,offset=0):Promise<CoordinationPage> {
 if(!actor||!canvas||!Number.isSafeInteger(offset)||offset<0)
  throw new CoordinationError('The task discovery scope is unavailable.');
 const query=new URLSearchParams({expected_actor_id:actor,limit:'20',offset:String(offset)});
 const value=await readData(`${base(canvas)}?${query}`);
 if(value?.actor_id!==actor||value?.canvas_id!==canvas||!Array.isArray(value.items)||value.items.length>20
   ||typeof value.requires_reconciliation!=='boolean'||typeof value.has_more!=='boolean'
   ||value.limit!==20||!Number.isSafeInteger(value.next_offset)||value.next_offset<offset||value.next_offset>offset+20
   ||(value.has_more&&value.next_offset<=offset)
   ||new Set(value.items.map((x:any)=>x?.operation_id)).size!==value.items.length
   ||value.items.some((x:any)=>!isCoordinationOperationId(x?.operation_id)||x.canvas_id!==canvas
      ||!states.includes(x.status)||(x.created_at!==null&&typeof x.created_at!=='string')))
  throw new CoordinationError('The previous task list is unverified.');
 return value;
}
export async function loadDiscoveredCoordination(actor:string,canvas:string,operation:string):Promise<{intent:CoordinationIntent;report:CoordinationReport}> {
 if(!actor||!canvas||!isCoordinationOperationId(operation))
  throw new CoordinationError('The original task identity is unavailable.');
 if(readCoordinationIntent(actor,canvas)!==null)
  throw new CoordinationError('Check the already saved original task first.');
 const query=new URLSearchParams({expected_actor_id:actor});
 const report=await readData(`${base(canvas)}/${encodeURIComponent(operation)}?${query}`);
 if(!Array.isArray(report?.agent_results)||!report.agent_results.length
   ||report.agent_results.some((row:any)=>typeof row?.agent_id!=='string'||!row.agent_id))
  throw new CoordinationError('The original task roster is unverified.');
 const intent:CoordinationIntent={version:1,actorId:actor,canvasId:canvas,operationId:operation,
   agentIds:report.agent_results.map((row:any)=>row.agent_id)};
 verifyCoordinationReport(report,intent);
 // Do not write storage here: the awaiting component must reject stale identity
 // responses before it adopts this locator.
 return {intent,report};
}
