import {apiClient} from '@/lib/api';
import {discoverCoordinations,loadDiscoveredCoordination} from '@/lib/canvas-coordination-discovery';
import {readCoordinationIntent,retainRecoveredCoordination,type CoordinationIntent} from '@/lib/canvas-coordination-intent';
jest.mock('@/lib/api',()=>({apiClient:{fetch:jest.fn()}}));
const fetchMock=apiClient.fetch as jest.Mock;
const op='agent:canvas-coordinate:original';
const page=()=>({actor_id:'actor',canvas_id:'canvas',items:[{operation_id:op,canvas_id:'canvas',status:'waiting',created_at:null}],requires_reconciliation:false,has_more:false,next_offset:1,limit:20});
const report=()=>({operation_id:op,canvas_id:'canvas',status:'waiting',success:false,agent_results:[{agent_id:'a',job_id:'original-job',status:'waiting'}],verification:{status:'verified',effect:'committed'}});
const response=(data:any,ok=true)=>({ok,json:async()=>({data})});
beforeEach(()=>{sessionStorage.clear();jest.resetAllMocks();});
test('navigation is a current-actor GET without storage or dispatch',async()=>{
 fetchMock.mockResolvedValue(response(page()));expect((await discoverCoordinations('actor','canvas')).items[0].operation_id).toBe(op);
 expect(fetchMock.mock.calls[0][0]).toContain('expected_actor_id=actor');expect(fetchMock.mock.calls[0][1]).toMatchObject({method:'GET',retry:false});expect(sessionStorage.length).toBe(0);
});
test.each(['actor','canvas','operation','duplicate','status','flags','page'])('unverified %s navigation cannot permit new work',async kind=>{
 const v:any=page();if(kind==='actor')v.actor_id='other';if(kind==='canvas')v.canvas_id='other';if(kind==='operation')v.items[0].operation_id='foreign';if(kind==='duplicate')v.items.push(v.items[0]);if(kind==='status')v.items[0].status='invented';if(kind==='flags')v.requires_reconciliation='false';if(kind==='page'){v.has_more=true;v.next_offset=0;}
 fetchMock.mockResolvedValue(response(v));await expect(discoverCoordinations('actor','canvas')).rejects.toThrow();expect(sessionStorage.length).toBe(0);
});
test('selected GET remains unpersisted until the owning UI adopts it',async()=>{
 fetchMock.mockResolvedValue(response(report()));const value=await loadDiscoveredCoordination('actor','canvas',op);
 expect(fetchMock.mock.calls[0][0]).toContain(encodeURIComponent(op)+'?expected_actor_id=actor');expect(sessionStorage.length).toBe(0);
 retainRecoveredCoordination(value.intent,value.report);expect(readCoordinationIntent('actor','canvas')).toEqual(value.intent);
});
test.each(['operation','canvas','roster','proof','failed-read'])('selected %s mismatch cannot save a locator',async kind=>{
 const v:any=report();if(kind==='operation')v.operation_id='agent:canvas-coordinate:other';if(kind==='canvas')v.canvas_id='other';if(kind==='roster')v.agent_results=[];if(kind==='proof')v.verification.effect='none';fetchMock.mockResolvedValue(response(v,kind!=='failed-read'));
 await expect(loadDiscoveredCoordination('actor','canvas',op)).rejects.toThrow();expect(sessionStorage.length).toBe(0);
});
test('an unexpected private field is refused before storage',()=>{
 const i:any={version:1,actorId:'actor',canvasId:'canvas',operationId:op,agentIds:['a'],task:'Do not store this'};
 expect(()=>retainRecoveredCoordination(i,report())).toThrow();expect(sessionStorage.length).toBe(0);
});
test('a saved unknown original cannot be replaced by discovery',async()=>{
 const i:CoordinationIntent={version:1,actorId:'actor',canvasId:'canvas',operationId:op,agentIds:['a']};retainRecoveredCoordination(i,report());
 await expect(loadDiscoveredCoordination('actor','canvas','agent:canvas-coordinate:another')).rejects.toThrow();expect(fetchMock).not.toHaveBeenCalled();expect(readCoordinationIntent('actor','canvas')).toEqual(i);
});
