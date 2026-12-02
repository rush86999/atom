import {beginTaskIntent,readTaskIntent,runTaskIntent,finishTaskIntent,taskQuote,cancelTaskIntent} from '../task-write-intent';
import {authFetch} from '../auth-headers';
jest.mock('../auth-headers',()=>({authFetch:jest.fn()}));
const fetcher=authFetch as jest.Mock;
const scope={actor_id:'owner',tenant_id:'tenant',workspace_id:'workspace'};
const task={createdAt:'2026-12-02T00:00:00Z',updatedAt:'2026-12-02T00:00:00Z',id:'original',title:'Task',description:null,dueDate:null,priority:'medium',status:'todo',project:null,tags:[],estimatedHours:0,actualHours:0,color:'#3182CE',metadata:{}};
const save=()=>beginTaskIntent(scope,'create',null,{title:'Task'});
const proof=(intent:ReturnType<typeof save>,changed={})=>({success:true,operation_id:intent.operationId,audit_id:intent.operationId,verification:{status:'already_applied',effect:'committed',audit_id:intent.operationId},task,...changed});
beforeEach(()=>{sessionStorage.clear();fetcher.mockReset();Object.defineProperty(globalThis.crypto,'randomUUID',{configurable:true,value:require('crypto').randomUUID});});
it('retains the original through response loss and blocks replacement',async()=>{
 const intent=save();fetcher.mockRejectedValue(new Error('lost'));
 await expect(runTaskIntent(intent)).rejects.toThrow();expect(readTaskIntent(scope)).toEqual(intent);
 expect(()=>save()).toThrow('previous task');expect(fetcher).toHaveBeenCalledTimes(1);
});
it('inspection is read-only and explicit retry uses the same original material',async()=>{
 const intent=save();fetcher.mockResolvedValue({ok:true,json:async()=>proof(intent)});
 await runTaskIntent(intent,true);const inspection=JSON.parse(fetcher.mock.calls[0][1].body);
 expect(inspection).toEqual({kind:'create',task_id:null,request:{title:'Task',operation_id:intent.operationId,expected_actor_id:'owner',expected_tenant_id:'tenant',expected_workspace_id:'workspace'}});
 expect(fetcher.mock.calls[0][0]).toContain('/operations/');
 await runTaskIntent(intent);await runTaskIntent(readTaskIntent(scope)!);
 expect(fetcher.mock.calls[1]).toEqual(fetcher.mock.calls[2]);
 finishTaskIntent(intent);expect(readTaskIntent(scope)).toBeNull();
});
it.each(['operation_id','audit_id','task'])('contradictory %s confirmation retains the original',async field=>{
 const intent=save();const body:any=proof(intent);body[field]=field==='task'?{...task,title:'Wrong'}:'wrong';
 fetcher.mockResolvedValue({ok:true,json:async()=>body});await expect(runTaskIntent(intent)).rejects.toThrow();expect(readTaskIntent(scope)).toEqual(intent);
});
it.each(['update','delete'] as const)('freezes complete visible prior for %s',async kind=>{
 const original=taskQuote(task);const intent=beginTaskIntent(scope,kind,'original',{title:'After',expected_task:original});
 original.title='Peer';expect((readTaskIntent(scope)!.request.expected_task as any).title).toBe('Task');
 fetcher.mockResolvedValue({ok:true,json:async()=>proof(intent,kind==='delete'?{deleted:'original'}:{task:{...task,title:'After'}})});
 await runTaskIntent(intent);expect(fetcher.mock.calls[0][1].method).toBe(kind==='delete'?'DELETE':'PUT');
});
it('a different account cannot select or submit the retained operation',async()=>{
 const intent=save();expect(readTaskIntent({...scope,actor_id:'peer'})).toBeNull();
 await expect(runTaskIntent({...intent,scope:{...scope,actor_id:'peer'}})).rejects.toThrow();expect(fetcher).not.toHaveBeenCalled();
});
it('failed persistence refuses before transport',()=>{
 const spy=jest.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw Error('full')});
 try{expect(()=>save()).toThrow();expect(fetcher).not.toHaveBeenCalled();}finally{spy.mockRestore();}
});
it('malformed retained material cannot be replaced',()=>{
 const intent=save();sessionStorage.setItem(sessionStorage.key(0)!,JSON.stringify({...intent,request:{title:'Task',unknown:'changed'}}));
 expect(()=>save()).toThrow();expect(fetcher).not.toHaveBeenCalled();
});
it('normalizes explicit empty project/tags from the real form before retention',()=>{
 const intent=beginTaskIntent(scope,'create',null,{title:'Task',project:undefined,tags:undefined});
 expect(intent.request).toEqual({title:'Task',project:null,tags:[]});
});

const cancellation=(intent:ReturnType<typeof save>)=>({status:'cancelled',cancelled:true,operation_id:intent.operationId,audit_id:intent.operationId,original_effect:'none',original_kind:intent.kind,task_id:'original',verification:{status:'verified',effect:'committed',effect_scope:'request_cancellation',audit_id:intent.operationId}});
it('cancels the exact retained request once without automatically clearing recovery state',async()=>{
 const intent=save();fetcher.mockResolvedValue({ok:true,json:async()=>cancellation(intent)});
 await cancelTaskIntent(intent);expect(fetcher).toHaveBeenCalledTimes(1);
 expect(fetcher.mock.calls[0][0]).toBe(`/api/v1/tasks/operations/${encodeURIComponent(intent.operationId)}/cancel`);
 expect(JSON.parse(fetcher.mock.calls[0][1].body).request.operation_id).toBe(intent.operationId);
 expect(readTaskIntent(scope)).toEqual(intent);finishTaskIntent(intent);expect(readTaskIntent(scope)).toBeNull();
});
it.each(['operation','scope','effect','original','kind','audit','status'])('rejects a contradictory cancellation %s proof',async field=>{
 const intent=save();const body:any=cancellation(intent);
 if(field==='operation')body.operation_id='other';
 if(field==='scope')body.verification.effect_scope='task';
 if(field==='effect')body.verification.effect='none';
 if(field==='original')body.original_effect='unknown';
 if(field==='kind')body.original_kind='delete';
 if(field==='audit')body.verification.audit_id='other';
 if(field==='status')body.verification.status='committed_unverified';
 fetcher.mockResolvedValue({ok:true,json:async()=>body});
 await expect(cancelTaskIntent(intent)).rejects.toThrow();expect(readTaskIntent(scope)).toEqual(intent);
});
it('keeps the original after lost cancellation confirmation',async()=>{
 const intent=save();fetcher.mockRejectedValue(new Error('lost'));
 await expect(cancelTaskIntent(intent)).rejects.toThrow();expect(readTaskIntent(scope)).toEqual(intent);
});
it('reconciles an already committed original instead of pretending it was cancelled',async()=>{
 const intent=save();fetcher.mockResolvedValue({ok:true,json:async()=>proof(intent)});
 const body=await cancelTaskIntent(intent);expect(body.cancelled).not.toBe(true);expect(body.task.id).toBe('original');
});
it.each(['createdAt','updatedAt'])('retains the original when committed result has malformed %s',async field=>{
 const intent=save();fetcher.mockResolvedValue({ok:true,json:async()=>proof(intent,{task:{...task,[field]:'invalid'}})});
 await expect(cancelTaskIntent(intent)).rejects.toThrow('incomplete');expect(readTaskIntent(scope)).toEqual(intent);
});
