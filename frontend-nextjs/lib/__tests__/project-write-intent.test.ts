import { beginProjectIntent, readProjectIntent, finishProjectIntent, runProjectIntent } from '../project-write-intent';
import { authFetch } from '../auth-headers';
jest.mock('../auth-headers', () => ({ authFetch: jest.fn() }));
const fetcher = authFetch as jest.Mock;
const scope = { actor_id:'owner', tenant_id:'tenant', workspace_id:'workspace' };
const quote = { id:'original', name:'Before', description:null, color:'#3182CE' };
const save = () => beginProjectIntent(scope,'create',null,{ name:'Original', description:'Private description', color:'#123456' });
function confirmed(intent: ReturnType<typeof save>) {
  return { success:true, operation_id:intent.operationId, audit_id:intent.operationId,
    verification:{ status:'already_applied', effect:'committed', audit_id:intent.operationId },
    project:{ id:'saved',name:'Original',description:'Private description',color:'#123456',tasks:[],progress:0 } };
}
beforeEach(() => { sessionStorage.clear(); fetcher.mockReset(); Object.defineProperty(globalThis.crypto,'randomUUID',{ configurable:true,value:require('crypto').randomUUID }); });
it('retains one frozen save through response loss and re-read', async () => {
  const intent=save(); fetcher.mockRejectedValueOnce(new Error('lost response'));
  await expect(runProjectIntent(intent)).rejects.toThrow('lost response');
  expect(readProjectIntent(scope)).toEqual(intent);
  expect(() => save()).toThrow('previous project save');
  expect(fetcher).toHaveBeenCalledTimes(1);
});
it('read-only inspection sends the original identity and material to reconciliation', async () => {
  const intent=save(); fetcher.mockResolvedValue({ok:true,json:async()=>confirmed(intent)});
  expect(await runProjectIntent(readProjectIntent(scope)!,true)).toMatchObject({id:'saved'});
  const [url,options]=fetcher.mock.calls[0];
  expect(url).toBe('/api/v1/projects/operations/'+encodeURIComponent(intent.operationId)+'/reconcile');
  expect(JSON.parse(options.body)).toEqual({ kind:'create',project_id:null,request:{...intent.request,operation_id:intent.operationId,expected_actor_id:'owner',expected_tenant_id:'tenant',expected_workspace_id:'workspace'} });
  expect(readProjectIntent(scope)).toEqual(intent);
  finishProjectIntent(intent); expect(readProjectIntent(scope)).toBeNull();
});
it('explicit retry uses the same operation and frozen request', async () => {
  const intent=save();fetcher.mockRejectedValueOnce(new Error('lost')).mockResolvedValueOnce({ok:true,json:async()=>confirmed(intent)});
  await expect(runProjectIntent(intent)).rejects.toThrow(); await runProjectIntent(readProjectIntent(scope)!);
  expect(fetcher.mock.calls[0]).toEqual(fetcher.mock.calls[1]);
});
it('a different account or workspace cannot select or submit the retained save', async () => {
  const intent=save();expect(readProjectIntent({...scope,actor_id:'peer'})).toBeNull();expect(readProjectIntent({...scope,workspace_id:'peer'})).toBeNull();
  await expect(runProjectIntent({...intent,scope:{...scope,actor_id:'peer'}})).rejects.toThrow();expect(fetcher).not.toHaveBeenCalled();
});
it.each(['operation','audit','project'])('rejects contradictory %s confirmation and retains the original', async field => {
  const intent=save();const body=confirmed(intent);
  if(field==='operation')body.operation_id='wrong';if(field==='audit')body.audit_id='wrong';if(field==='project')body.project.name='Wrong';
  fetcher.mockResolvedValue({ok:true,json:async()=>body});await expect(runProjectIntent(intent)).rejects.toThrow();expect(readProjectIntent(scope)).toEqual(intent);
});
it('storage failure stops submission before transport', () => {
  const set=jest.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw new Error('storage unavailable')});
  try { expect(()=>save()).toThrow();expect(fetcher).not.toHaveBeenCalled(); } finally {set.mockRestore();}
});
it('malformed retained state blocks a replacement save', () => {
  const intent=save();const storedKey=sessionStorage.key(0)!;sessionStorage.setItem(storedKey,JSON.stringify({...intent,request:{...intent.request,extra:'untrusted'}}));
  expect(()=>readProjectIntent(scope)).toThrow();expect(()=>save()).toThrow();expect(fetcher).not.toHaveBeenCalled();
});
it('update intent freezes the previously read project quote', () => {
  const intent=beginProjectIntent(scope,'update','original',{name:'After',expected_project:quote});
  expect(intent.request).toEqual({name:'After',expected_project:quote});quote.name='Peer later';expect(readProjectIntent(scope)!.request.expected_project).toMatchObject({name:'Before'});
});
