import {apiClient} from '@/lib/api';
import {beginCoordination,readCoordinationIntent,submitCoordination,recoverCoordination,continueCoordination,finishCoordination,verifyCoordinationReport,releaseRefusedCoordination,CoordinationError,type CoordinationIntent} from '@/lib/canvas-coordination-intent';
jest.mock('@/lib/api',()=>({apiClient:{fetch:jest.fn()}}));
const fetchMock=apiClient.fetch as jest.Mock;
const response=(data:any,status=200)=>({ok:status>=200&&status<300,json:async()=>({data})}) as Response;
const result=(i:CoordinationIntent)=>({operation_id:i.operationId,canvas_id:i.canvasId,status:'completed',success:true,agent_results:i.agentIds.map(id=>({agent_id:id,status:'success',output:'Actual work '+id})),verification:{status:'verified',effect:'committed',completion_audit_id:'original-completion'}});
beforeEach(()=>{sessionStorage.clear();jest.resetAllMocks();});
test('retains identity before private JSON POST with retries disabled',async()=>{
 const i=beginCoordination('actor','canvas',['a','b']);
 fetchMock.mockImplementation(async(url,init)=>{expect(readCoordinationIntent('actor','canvas')).toEqual(i);expect(url).not.toContain('?');expect(JSON.parse(init.body)).toEqual({task:'Private task',required_agents:['a','b'],coordination_strategy:'sequential',operation_id:i.operationId,expected_actor_id:i.actorId});expect(init.retry).toBe(false);return response(result(i));});
 await submitCoordination(i,'Private task');expect(sessionStorage.getItem(sessionStorage.key(0)!)).not.toContain('Private task');expect(fetchMock).toHaveBeenCalledTimes(1);
});
test('lost confirmation recovers only the same GET',async()=>{
 const i=beginCoordination('actor','canvas',['a']);fetchMock.mockRejectedValueOnce(new Error('lost'));await expect(submitCoordination(i,'task')).rejects.toThrow('Confirmation');fetchMock.mockResolvedValue(response(result(i)));await recoverCoordination(i);expect(fetchMock.mock.calls.map(x=>x[1].method)).toEqual(['POST','GET']);expect(fetchMock.mock.calls[1][0]).toContain(encodeURIComponent(i.operationId));expect(readCoordinationIntent('actor','canvas')).toEqual(i);
});
test.each(['operation','canvas','roster','audit','status','row-status','row-output','effect'])('refuses mismatched %s proof',kind=>{
 const i=beginCoordination('actor','canvas',['a']);const v:any=result(i);if(kind==='operation')v.operation_id='other';if(kind==='canvas')v.canvas_id='other';if(kind==='roster')v.agent_results[0].agent_id='foreign';if(kind==='audit')delete v.verification.completion_audit_id;if(kind==='status')v.success=false;if(kind==='row-status')v.agent_results[0].status='failed';if(kind==='row-output')delete v.agent_results[0].output;if(kind==='effect')v.verification.effect='none';expect(()=>verifyCoordinationReport(v,i)).toThrow();expect(readCoordinationIntent('actor','canvas')).toEqual(i);
});
test('GET refusal never authorizes replacement work',async()=>{const i=beginCoordination('actor','canvas',['a']);fetchMock.mockResolvedValue(response({},404));await expect(recoverCoordination(i)).rejects.toThrow();expect(fetchMock.mock.calls[0][1].method).toBe('GET');expect(()=>beginCoordination('actor','canvas',['b'])).toThrow();});
test('explicit continuation uses original operation',async()=>{const i=beginCoordination('actor','canvas',['a']);fetchMock.mockResolvedValue(response(result(i)));await continueCoordination(i);expect(fetchMock.mock.calls[0][0]).toContain(encodeURIComponent(i.operationId)+'/continue');expect(fetchMock.mock.calls[0][1]).toMatchObject({method:'POST',retry:false});});
test('only verified terminal result permits another task',()=>{const i=beginCoordination('actor','canvas',['a']);expect(()=>finishCoordination(i,{...result(i),status:'waiting',success:false})).toThrow();finishCoordination(i,result(i));expect(readCoordinationIntent('actor','canvas')).toBeNull();});
test('changed retained target refuses before transport',async()=>{const i=beginCoordination('actor','canvas',['a']);await expect(submitCoordination({...i,agentIds:['other']},'task')).rejects.toThrow();expect(fetchMock).not.toHaveBeenCalled();});
test('storage failure cannot dispatch',()=>{const spy=jest.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw new Error('unavailable');});expect(()=>beginCoordination('actor','canvas',['a'])).toThrow();expect(fetchMock).not.toHaveBeenCalled();spy.mockRestore();});

test('a paused result without its original job cannot be confirmed',()=>{const i=beginCoordination('actor','canvas',['a']);const v:any=result(i);v.status='waiting';v.success=false;v.agent_results[0]={agent_id:'a',status:'waiting'};expect(()=>verifyCoordinationReport(v,i)).toThrow();v.agent_results[0].job_id='original-job';expect(verifyCoordinationReport(v,i).status).toBe('waiting');});


test.each(['get','continue','do_not_repeat','other_operation','unknown','reconciliation','contradictory_status'])('cannot release retained intent after %s refusal',async kind=>{
 const i=beginCoordination('actor','canvas',['a']);const proof:any={effect:'none',status:'refused'};
 if(kind==='do_not_repeat')proof.replay='do_not_repeat';if(kind==='unknown')proof.effect='unknown';
 if(kind==='reconciliation')proof.requires_reconciliation=true;if(kind==='contradictory_status')proof.status='verified';
 fetchMock.mockResolvedValue({ok:false,json:async()=>({detail:{operation_id:kind==='other_operation'?'other':i.operationId,verification:proof}})});
 let failure:unknown;try{await(kind==='get'?recoverCoordination(i):kind==='continue'?continueCoordination(i):submitCoordination(i,'task'));}catch(e){failure=e;}
 expect(failure).toBeDefined();expect(()=>releaseRefusedCoordination(i,failure)).toThrow();expect(readCoordinationIntent('actor','canvas')).toEqual(i);
});
test('a locally constructed error cannot certify a fresh refusal',()=>{const i=beginCoordination('actor','canvas',['a']);expect(()=>releaseRefusedCoordination(i,new CoordinationError('The task was not started'))).toThrow();expect(readCoordinationIntent('actor','canvas')).toEqual(i);});


test.each(['failed','waiting','not_started'])('completed business rows cannot hide %s planning',status=>{
 const i=beginCoordination('actor','canvas',['a']);const v:any=result(i);v.execution_mode='governed_dynamic';
 v.planning_results=[{agent_id:'a',phase:'descriptor',status,job_id:'plan-original'},{agent_id:'a',phase:'topology',status:'success',job_id:'topology-original'}];
 expect(()=>verifyCoordinationReport(v,i)).toThrow();
 expect(readCoordinationIntent('actor','canvas')).toEqual(i);
});

const planningResult=(i:CoordinationIntent):any=>({...result(i),execution_mode:'governed_dynamic',planning_results:[...i.agentIds.map(id=>({agent_id:id,phase:'descriptor',status:'success',job_id:'descriptor-'+id,output:'private descriptor'})),{agent_id:i.agentIds[0],phase:'topology',status:'success',job_id:'topology-job',output:'private topology'}]});
test('valid completed governed planning keeps original business roster and minimal intent',()=>{
 const i=beginCoordination('actor','canvas',['b','a']);const v=planningResult(i);
 expect(verifyCoordinationReport(v,i)).toBe(v);
 expect(JSON.stringify(readCoordinationIntent('actor','canvas'))).not.toContain('private');
 finishCoordination(i,v);expect(readCoordinationIntent('actor','canvas')).toBeNull();
});
test.each(['missing','wrong_mode','foreign_agent','duplicate_descriptor','unknown_phase','missing_job','duplicate_job','business_job'])('rejects %s planning material without clearing original',kind=>{
 const i=beginCoordination('actor','canvas',['a','b']);const v=planningResult(i);
 if(kind==='missing')delete v.planning_results;
 if(kind==='wrong_mode')v.execution_mode='sequential';
 if(kind==='foreign_agent')v.planning_results[0].agent_id='foreign';
 if(kind==='duplicate_descriptor')v.planning_results[1].agent_id='a';
 if(kind==='unknown_phase')v.planning_results[0].phase='arbitrary';
 if(kind==='missing_job')delete v.planning_results[0].job_id;
 if(kind==='duplicate_job')v.planning_results[0].job_id=v.planning_results[1].job_id;
 if(kind==='business_job')v.agent_results[0].job_id=v.planning_results[0].job_id;
 expect(()=>verifyCoordinationReport(v,i)).toThrow();expect(readCoordinationIntent('actor','canvas')).toEqual(i);
});
