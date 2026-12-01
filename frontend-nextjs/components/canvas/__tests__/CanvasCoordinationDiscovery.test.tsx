import React from 'react';
import {render,screen,fireEvent,waitFor,act} from '@testing-library/react';
import {apiClient} from '@/lib/api';
import {CanvasCoordinationDiscovery} from '../CanvasCoordinationDiscovery';
import {readCoordinationIntent,beginCoordination} from '@/lib/canvas-coordination-intent';
jest.mock('@/lib/api',()=>({apiClient:{fetch:jest.fn()}}));
const fetchMock=apiClient.fetch as jest.Mock;
const op='agent:canvas-coordinate:original';
const item=(id=op,status='waiting')=>({operation_id:id,canvas_id:'canvas',status,created_at:null});
const page=(items:any[]=[],extra:any={})=>({actor_id:'actor',canvas_id:'canvas',items,requires_reconciliation:false,has_more:false,next_offset:items.length,limit:20,...extra});
const report=()=>({operation_id:op,canvas_id:'canvas',status:'waiting',success:false,agent_results:[{agent_id:'a',status:'waiting',job_id:'original-job'}],verification:{status:'verified',effect:'committed'}});
const response=(data:any,ok=true)=>({ok,json:async()=>({data})});
const child=()=><div>Task form or saved original</div>;
beforeEach(()=>{sessionStorage.clear();jest.resetAllMocks();});
test('fresh view discovers original work before permitting another task',async()=>{
 fetchMock.mockResolvedValueOnce(response(page([item()]))).mockResolvedValueOnce(response(report()));
 render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);
 await screen.findByText('Task waiting');expect(screen.queryByText('Task form or saved original')).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'Open task'}));await screen.findByText('Task form or saved original');expect(readCoordinationIntent('actor','canvas')?.operationId).toBe(op);expect(fetchMock.mock.calls.every(([,init])=>init.method==='GET')).toBe(true);
});
test('multiple originals require choice without an automatic selected read',async()=>{
 fetchMock.mockResolvedValue(response(page([item(),item('agent:canvas-coordinate:second')])));render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);
 expect(await screen.findAllByRole('button',{name:'Open task'})).toHaveLength(2);expect(fetchMock).toHaveBeenCalledTimes(1);expect(sessionStorage.length).toBe(0);
});
test('empty verified list permits new work; failed lookup does not',async()=>{
 fetchMock.mockResolvedValueOnce(response(page()));const view=render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);await screen.findByText('Task form or saved original');view.unmount();fetchMock.mockRejectedValueOnce(new Error('lost'));
 render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);await screen.findByRole('alert');expect(screen.queryByText('Task form or saved original')).not.toBeInTheDocument();
});
test('opaque gap preserves healthy navigation without a new-task form',async()=>{
 fetchMock.mockResolvedValue(response(page([item()],{requires_reconciliation:true})));render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);
 await screen.findByText('An original task needs reconciliation. Its work was not repeated.');expect(screen.getByRole('button',{name:'Open task'})).toBeEnabled();expect(screen.queryByText('Task form or saved original')).not.toBeInTheDocument();
});
test('cached unknown original takes priority over discovery',async()=>{
 beginCoordination('actor','canvas',['a']);render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);await screen.findByText('Task form or saved original');expect(fetchMock).not.toHaveBeenCalled();
});
test('late selection after account switch persists under neither account',async()=>{
 let resolve!:(value:any)=>void;fetchMock.mockResolvedValueOnce(response(page([item()]))).mockImplementationOnce(()=>new Promise(r=>{resolve=r;}));
 const view=render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);fireEvent.click(await screen.findByRole('button',{name:'Open task'}));await waitFor(()=>expect(fetchMock).toHaveBeenCalledTimes(2));
 fetchMock.mockResolvedValueOnce(response({...page(),actor_id:'other'}));view.rerender(<CanvasCoordinationDiscovery actorId="other" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);await act(async()=>{resolve(response(report()));});await screen.findByText('Task form or saved original');expect(readCoordinationIntent('actor','canvas')).toBeNull();expect(readCoordinationIntent('other','canvas')).toBeNull();
});
test('older pages remain reads and keep unknown history from enabling submission',async()=>{
 fetchMock.mockResolvedValueOnce(response(page([item(op,'completed')],{has_more:true,next_offset:20}))).mockResolvedValueOnce(response(page([item('agent:canvas-coordinate:older')],{next_offset:21})));
 render(<CanvasCoordinationDiscovery actorId="actor" canvasId="canvas">{child}</CanvasCoordinationDiscovery>);fireEvent.click(await screen.findByRole('button',{name:'Load older tasks'}));await screen.findByText('Task waiting');expect(fetchMock.mock.calls[1][0]).toContain('offset=20');expect(screen.queryByText('Task form or saved original')).not.toBeInTheDocument();expect(sessionStorage.length).toBe(0);
});
