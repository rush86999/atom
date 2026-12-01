import { apiClient } from '@/lib/api';
import { beginCanvasAttachment, readCanvasAttachmentIntent, finishCanvasAttachment, submitCanvasAttachment, recoverCanvasAttachment, CanvasAttachmentError, type CanvasAttachmentIntent } from '@/lib/canvas-attachment-intent';
import { attachCanvasAgent } from '@/lib/canvas-api';
jest.mock('@/lib/api',()=>({apiClient:{fetch:jest.fn()}}));
const fetchMock=apiClient.fetch as jest.Mock;
const response=(body:any,status=200)=>({ok:status>=200&&status<300,status,json:async()=>body}) as Response;
function verified(i:CanvasAttachmentIntent){return {success:true,requested_role:i.role,actor_id:i.actorId,canvas_id:i.canvasId,agent_id:i.agentId,operation_id:i.operationId,audit_id:i.operationId,join_status:'joined',agents:[{agent_id:i.agentId,canvas_id:i.canvasId,name:'Actual hire'}],verification:{status:'verified',effect:'committed',audit_id:i.operationId}};}
beforeEach(()=>{sessionStorage.clear();jest.resetAllMocks();});
test('persists minimal identity before POST and prevents transport retries',async()=>{
 const i=beginCanvasAttachment('actor','canvas','hire');
 fetchMock.mockImplementation(async(_p,o)=>{expect(readCanvasAttachmentIntent('actor','canvas')).toEqual(i);expect(Object.keys(JSON.parse(sessionStorage.getItem(sessionStorage.key(0)!)!)).sort()).toEqual(['actorId','agentId','canvasId','operationId','role','version']);expect(JSON.parse(o.body)).toEqual({agent_id:'hire',role:'collaborator',operation_id:i.operationId,expected_actor_id:'actor'});expect(o.retry).toBe(false);return response(verified(i));});
 await expect(attachCanvasAgent('canvas','hire','collaborator',i,'unit-session')).resolves.toMatchObject({agent_id:'hire'});
 expect(fetchMock).toHaveBeenCalledTimes(1);expect(sessionStorage.getItem(sessionStorage.key(0)!)).not.toContain('unit-session');finishCanvasAttachment(i);expect(readCanvasAttachmentIntent('actor','canvas')).toBeNull();
});
test.each(['actor','canvas','agent','operation','audit','proof-audit','status','effect','missing-target','nested'])('rejects %s mismatch and preserves original',async(kind)=>{
 const i=beginCanvasAttachment('actor','canvas','hire');const b:any=verified(i);
 if(kind==='actor')b.actor_id='other';if(kind==='canvas')b.canvas_id='other';if(kind==='agent')b.agent_id='other';if(kind==='operation')b.operation_id='other';if(kind==='audit')b.audit_id='other';if(kind==='proof-audit')b.verification.audit_id='other';if(kind==='status')b.verification.status='unavailable';if(kind==='effect')b.verification.effect='none';if(kind==='missing-target')b.agents=[];
 fetchMock.mockResolvedValue(response(kind==='nested'?{success:true,data:b}:b));await expect(submitCanvasAttachment(i)).rejects.toMatchObject({effect:'unknown'});expect(readCanvasAttachmentIntent('actor','canvas')).toEqual(i);expect(fetchMock).toHaveBeenCalledTimes(1);
});
test('receiptless 200 remains unknown',async()=>{const i=beginCanvasAttachment('actor','canvas','hire');fetchMock.mockResolvedValue(response({success:true,agents:[{agent_id:'hire',canvas_id:'canvas'}]}));await expect(submitCanvasAttachment(i)).rejects.toMatchObject({effect:'unknown'});});
test('lost reply recovers with original GET only',async()=>{
 const i=beginCanvasAttachment('actor','canvas','hire');fetchMock.mockRejectedValueOnce(new Error('lost'));await expect(submitCanvasAttachment(i)).rejects.toMatchObject({effect:'unknown'});
 fetchMock.mockResolvedValueOnce(response({...verified(i),verification:{status:'already_applied',effect:'committed',audit_id:i.operationId,replay:'do_not_repeat'}}));await recoverCanvasAttachment(readCanvasAttachmentIntent('actor','canvas')!);
 expect(fetchMock).toHaveBeenCalledTimes(2);expect(fetchMock.mock.calls[0][1].method).toBe('POST');expect(fetchMock.mock.calls[1][1].method).toBe('GET');expect(fetchMock.mock.calls[1][0]).toContain(encodeURIComponent(i.operationId));expect(fetchMock.mock.calls[1][1].retry).toBe(false);expect(readCanvasAttachmentIntent('actor','canvas')).toEqual(i);
});
test.each([false,true])('distinguishes fresh refusal and bound original: %s',async(bound)=>{const i=beginCanvasAttachment('actor','canvas','hire');fetchMock.mockResolvedValue(response({detail:{operation_id:i.operationId,verification:{status:'refuted',effect:'none',...(bound?{replay:'do_not_repeat'}:{})}}},409));await expect(submitCanvasAttachment(i)).rejects.toMatchObject({effect:bound?'unknown':'none'});expect(readCanvasAttachmentIntent('actor','canvas')).toEqual(i);});
test('GET refusal never authorizes resubmission',async()=>{const i=beginCanvasAttachment('actor','canvas','hire');fetchMock.mockResolvedValue(response({detail:{operation_id:i.operationId,verification:{status:'refused',effect:'none'}}},403));await expect(recoverCanvasAttachment(i)).rejects.toMatchObject({effect:'unknown'});expect(fetchMock.mock.calls[0][1].method).toBe('GET');});
test('changed retained target cannot dispatch or erase original',async()=>{const i=beginCanvasAttachment('actor','canvas','hire');const changed={...i,agentId:'other'};await expect(submitCanvasAttachment(changed)).rejects.toMatchObject({effect:'none'});expect(fetchMock).not.toHaveBeenCalled();expect(()=>finishCanvasAttachment(changed)).toThrow();expect(readCanvasAttachmentIntent('actor','canvas')).toEqual(i);});
test('isolates actor and canvas namespaces and blocks another intent',()=>{const a=beginCanvasAttachment('actor','canvas','hire');const b=beginCanvasAttachment('other','canvas','other');const c=beginCanvasAttachment('actor','other','third');expect(readCanvasAttachmentIntent('actor','canvas')).toEqual(a);expect(readCanvasAttachmentIntent('other','canvas')).toEqual(b);expect(readCanvasAttachmentIntent('actor','other')).toEqual(c);expect(()=>beginCanvasAttachment('actor','canvas','again')).toThrow();});
test('storage failure prevents any dispatch',()=>{const spy=jest.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw new Error('unavailable');});expect(()=>beginCanvasAttachment('actor','canvas','hire')).toThrow();expect(fetchMock).not.toHaveBeenCalled();spy.mockRestore();});
test('unretained legacy wrapper refuses before sending',async()=>{await expect(attachCanvasAgent('canvas','hire')).rejects.toBeInstanceOf(CanvasAttachmentError);expect(fetchMock).not.toHaveBeenCalled();});

test('a different requested role cannot certify the retained original',async()=>{
 const i=beginCanvasAttachment('actor','canvas','hire');
 fetchMock.mockResolvedValue(response({...verified(i),requested_role:'reviewer'}));
 await expect(submitCanvasAttachment(i)).rejects.toBeInstanceOf(CanvasAttachmentError);
 expect(readCanvasAttachmentIntent('actor','canvas')).toEqual(i);
});
