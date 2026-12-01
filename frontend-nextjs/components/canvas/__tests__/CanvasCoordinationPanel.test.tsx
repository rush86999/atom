import React from 'react';
import {render,screen,fireEvent,waitFor,act} from '@testing-library/react';
import {apiClient} from '@/lib/api';
import {CanvasCoordinationPanel} from '@/components/canvas/CanvasCoordinationPanel';
import {beginCoordination,readCoordinationIntent,type CoordinationIntent} from '@/lib/canvas-coordination-intent';
jest.mock('@/lib/api',()=>({apiClient:{fetch:jest.fn()}}));
jest.mock('@/components/Agents/AgentJobWaitPanel',()=>({__esModule:true,default:({agentId,jobId}:any)=><div data-testid="original-wait">{agentId}:{jobId}</div>}));
const fetchMock=apiClient.fetch as jest.Mock;
const agents=[{agent_id:'a',canvas_id:'canvas',name:'Analyst'}];
const response=(i:CoordinationIntent,status='completed')=>({ok:true,json:async()=>({data:{operation_id:i.operationId,canvas_id:i.canvasId,status,success:status==='completed',agent_results:[{agent_id:'a',job_id:'original-job',status:status==='completed'?'success':status==='admitted'?'not_started':'waiting',...(status==='completed'?{output:'Actual specialist work'}:{})}],verification:{status:'verified',effect:'committed',completion_audit_id:'original-completion'}}})}) as Response;
beforeEach(()=>{sessionStorage.clear();jest.resetAllMocks();});
test('starts only on user action and guards duplicate clicks',async()=>{
 fetchMock.mockImplementation(async()=>response(readCoordinationIntent('actor','canvas')!));
 render(<CanvasCoordinationPanel actorId="actor" canvasId="canvas" agents={agents}/>);
 expect(fetchMock).not.toHaveBeenCalled();fireEvent.change(screen.getByLabelText('Task for attached agents'),{target:{value:'Review the source'}});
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
 fireEvent.change(screen.getByLabelText('Task for attached agents'),{target:{value:'Task'}});fireEvent.click(screen.getByRole('button',{name:'Start task'}));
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
 fireEvent.change(screen.getByLabelText('Task for attached agents'),{target:{value:'Unstarted task'}});fireEvent.click(screen.getByRole('button',{name:'Start task'}));
 await screen.findByRole('alert');expect(readCoordinationIntent('actor','canvas')).toBeNull();expect(screen.getByLabelText('Task for attached agents')).toHaveValue('Unstarted task');expect(fetchMock).toHaveBeenCalledTimes(1);
});
