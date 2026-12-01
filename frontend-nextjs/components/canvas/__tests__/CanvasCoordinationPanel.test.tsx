import React from 'react';
import {render,screen,fireEvent,waitFor,act} from '@testing-library/react';
import {apiClient} from '@/lib/api';
import {CanvasCoordinationPanel} from '@/components/canvas/CanvasCoordinationPanel';
import {beginCoordination,readCoordinationIntent,type CoordinationIntent} from '@/lib/canvas-coordination-intent';
jest.mock('@/lib/api',()=>({apiClient:{fetch:jest.fn()}}));
jest.mock('@/components/Agents/AgentJobWaitPanel',()=>({__esModule:true,default:({agentId,jobId}:any)=><div data-testid="original-wait">{agentId}:{jobId}</div>}));
const transportMock=apiClient.fetch as jest.Mock;
// Keep fault injection on the original operation. Fresh-context navigation is
// a separate pure GET, covered directly in CanvasCoordinationDiscovery tests.
const fetchMock=jest.fn();
const agents=[{agent_id:'a',canvas_id:'canvas',name:'Analyst'}];
const response=(i:CoordinationIntent,status='completed')=>({ok:true,json:async()=>({data:{operation_id:i.operationId,canvas_id:i.canvasId,status,success:status==='completed',agent_results:[{agent_id:'a',job_id:'original-job',status:status==='completed'?'success':status==='admitted'?'not_started':'waiting',...(status==='completed'?{output:'Actual specialist work'}:{})}],verification:{status:'verified',effect:'committed',completion_audit_id:'original-completion'}}})}) as Response;
beforeEach(()=>{sessionStorage.clear();jest.resetAllMocks();
 transportMock.mockImplementation((url,init)=>{
  const target=new URL(String(url),'http://localhost');
  if(target.pathname.endsWith('/coordination/operations'))return Promise.resolve({ok:true,json:async()=>({data:{
   actor_id:target.searchParams.get('expected_actor_id'),canvas_id:'canvas',items:[],
   requires_reconciliation:false,has_more:false,next_offset:0,limit:20}})});
  return fetchMock(url,init);
 });
});
test('starts only on user action and guards duplicate clicks',async()=>{
 fetchMock.mockImplementation(async()=>response(readCoordinationIntent('actor','canvas')!));
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 await screen.findByLabelText('Task for attached agents');expect(fetchMock).not.toHaveBeenCalled();fireEvent.change(screen.getByLabelText('Task for attached agents'),{target:{value:'Review the source'}});
 const button=screen.getByRole('button',{name:'Start task'});fireEvent.click(button);fireEvent.click(button);
 await screen.findByText('Actual specialist work');expect(fetchMock).toHaveBeenCalledTimes(1);expect(fetchMock.mock.calls[0][1].method).toBe('POST');
});
test('mount recovers original operation by GET without generation',async()=>{
 const i=beginCoordination('actor','canvas',['a']);fetchMock.mockResolvedValue(response(i));
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 await screen.findByText('Actual specialist work');expect(fetchMock.mock.calls.map(x=>x[1].method)).toEqual(['GET']);
});
test('lost confirmation then reload uses original GET',async()=>{
 fetchMock.mockRejectedValueOnce(new Error('lost'));const v=render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 await screen.findByLabelText('Task for attached agents');fireEvent.change(screen.getByLabelText('Task for attached agents'),{target:{value:'Task'}});fireEvent.click(screen.getByRole('button',{name:'Start task'}));
 await screen.findByRole('alert');const i=readCoordinationIntent('actor','canvas')!;expect(i).not.toBeNull();v.unmount();
 fetchMock.mockResolvedValue(response(i));render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 await screen.findByText('Actual specialist work');expect(fetchMock.mock.calls.map(x=>x[1].method)).toEqual(['POST','GET']);
});
test('account switch discards late original response',async()=>{
 const i=beginCoordination('actor','canvas',['a']);let resolve!:(value:Response)=>void;fetchMock.mockReturnValue(new Promise<Response>(r=>{resolve=r;}));
 const v=render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);await waitFor(()=>expect(fetchMock).toHaveBeenCalledTimes(1));
 v.rerender(<CanvasCoordinationPanel actorId="other" canvasId="canvas" agents={agents}/>);
 await act(async()=>{resolve(response(i));});expect(screen.queryByText('Actual specialist work')).not.toBeInTheDocument();expect(screen.getByLabelText('Task for attached agents')).toHaveValue('');
});
test('wait does not continue automatically; admitted continuation is explicit',async()=>{
 const i=beginCoordination('actor','canvas',['a']);fetchMock.mockResolvedValueOnce(response(i,'waiting'));
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);await screen.findByText('Task waiting');expect(screen.getByTestId('original-wait')).toHaveTextContent('a:original-job');
 expect(screen.queryByRole('button',{name:'Continue original task'})).not.toBeInTheDocument();expect(fetchMock).toHaveBeenCalledTimes(1);
 fetchMock.mockResolvedValueOnce(response(i,'admitted'));fireEvent.click(screen.getByRole('button',{name:'Check original status'}));
 await screen.findByRole('button',{name:'Continue original task'});expect(fetchMock.mock.calls.map(x=>x[1].method)).toEqual(['GET','GET']);
 fetchMock.mockResolvedValueOnce(response(i));fireEvent.click(screen.getByRole('button',{name:'Continue original task'}));await screen.findByText('Actual specialist work');
 expect(fetchMock.mock.calls[2][0]).toContain(encodeURIComponent(i.operationId)+'/continue');expect(fetchMock.mock.calls[2][1].method).toBe('POST');
});
test('failed fresh read hides earlier success and cannot clear original intent',async()=>{
 const i=beginCoordination('actor','canvas',['a']);fetchMock.mockResolvedValueOnce(response(i));
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);await screen.findByText('Actual specialist work');
 fetchMock.mockResolvedValueOnce({ok:false,json:async()=>({detail:'scope changed'})});
 fireEvent.click(screen.getByRole('button',{name:'Check original status'}));await screen.findByRole('alert');
 expect(screen.queryByText('Actual specialist work')).not.toBeInTheDocument();
 expect(screen.queryByRole('button',{name:'Start a new task'})).not.toBeInTheDocument();
 expect(readCoordinationIntent('actor','canvas')).toEqual(i);
});
test('confirmed fresh no-effect refusal releases only that unstarted intent',async()=>{
 fetchMock.mockImplementation(async()=>{const i=readCoordinationIntent('actor','canvas')!;return {ok:false,json:async()=>({detail:{operation_id:i.operationId,verification:{status:'not_attempted',effect:'none'}}})};});
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 await screen.findByLabelText('Task for attached agents');fireEvent.change(screen.getByLabelText('Task for attached agents'),{target:{value:'Unstarted task'}});fireEvent.click(screen.getByRole('button',{name:'Start task'}));
 await screen.findByRole('alert');expect(readCoordinationIntent('actor','canvas')).toBeNull();expect(screen.getByLabelText('Task for attached agents')).toHaveValue('Unstarted task');expect(fetchMock).toHaveBeenCalledTimes(1);
});


test('starting beside completed history keeps the active component and hides old choices',async()=>{
 const old='agent:canvas-coordinate:history';
 transportMock.mockResolvedValueOnce({ok:true,json:async()=>({data:{actor_id:'actor',canvas_id:'canvas',items:[{operation_id:old,canvas_id:'canvas',status:'completed',created_at:null}],requires_reconciliation:false,has_more:false,next_offset:1,limit:20}})});
 let resolve!:(value:any)=>void;fetchMock.mockReturnValue(new Promise(r=>{resolve=r;}));
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 await screen.findByRole('button',{name:'Open task'});
 fireEvent.change(screen.getByLabelText('Task for attached agents'),{target:{value:'A different new task'}});
 fireEvent.click(screen.getByRole('button',{name:'Start task'}));
 await waitFor(()=>expect(fetchMock).toHaveBeenCalledTimes(1));
 expect(screen.queryByRole('button',{name:'Open task'})).not.toBeInTheDocument();
 const original=readCoordinationIntent('actor','canvas')!;
 await act(async()=>{resolve(response(original,'waiting'));});
 await screen.findByText('Task waiting');
 expect(fetchMock.mock.calls.map(x=>x[1].method)).toEqual(['POST']);
 expect(readCoordinationIntent('actor','canvas')?.operationId).toBe(original.operationId);
});


test('planning failure is visible without claiming specialist work or exposing planner output',async()=>{
 const i=beginCoordination('actor','canvas',['a']);
 fetchMock.mockResolvedValue({ok:true,json:async()=>({data:{operation_id:i.operationId,canvas_id:i.canvasId,status:'failed',success:false,execution_mode:'governed_dynamic',
  agent_results:[{agent_id:'a',status:'not_started'}],planning_results:[{agent_id:'a',phase:'descriptor',status:'failed',job_id:'original-plan',output:'PRIVATE PLANNER MATERIAL'},{agent_id:'a',phase:'topology',status:'not_started'}],
  verification:{status:'verified',effect:'committed'}}})});
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 await screen.findByText('Task failed');
 expect(screen.getByText('Planning: failed')).toBeInTheDocument();
 expect(screen.queryByText('PRIVATE PLANNER MATERIAL')).not.toBeInTheDocument();
 expect(screen.queryByText('Actual specialist work')).not.toBeInTheDocument();
 expect(fetchMock.mock.calls.map(x=>x[1].method)).toEqual(['GET']);
});
