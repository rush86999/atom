import React from 'react';
import {act,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {getSession} from 'next-auth/react';
import AgentJobWaitPanel from '../AgentJobWaitPanel';

jest.mock('next-auth/react',()=>({getSession:jest.fn()}));
const fetchMock=jest.fn();
const session={user:{id:'member-1'},backendToken:'cookie-backed-test-session'};
const waiting={agent_id:'a1',job_id:'original-job',job_status:'waiting',wait:{
 id:'question-1',status:'pending',kind:'information_request',question:'What is the reference?',
 correlation_id:'original-question',can_answer:true,
}};
const response=(data:any)=>({ok:true,status:200,json:async()=>({data})});
beforeEach(()=>{
 localStorage.clear();sessionStorage.clear();jest.clearAllMocks();global.fetch=fetchMock;
 (getSession as jest.Mock).mockResolvedValue(session);
 fetchMock.mockResolvedValue(response(waiting));
});
test('cookie-backed session authorizes original job read without a local token',async()=>{
 render(<AgentJobWaitPanel agentId="a1" jobId="original-job"/>);
 await waitFor(()=>expect(fetchMock).toHaveBeenCalled());
 expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('Authorization'))
  .toBe('Bearer cookie-backed-test-session');
 expect(localStorage.getItem('auth_token')).toBeNull();
});
test('cookie-backed answer preserves the original job and question identity',async()=>{
 render(<AgentJobWaitPanel agentId="a1" jobId="original-job"/>);
 const input=await screen.findByTestId('agent-job-answer-input');
 fireEvent.change(input,{target:{value:'Reference R42'}});
 fireEvent.click(screen.getByTestId('agent-job-answer-submit'));
 await waitFor(()=>expect(fetchMock.mock.calls.some(([,init])=>init?.method==='POST')).toBe(true));
 const [url,init]=fetchMock.mock.calls.find(([,init])=>init?.method==='POST')!;
 expect(url).toContain('/a1/jobs/original-job/answer');
 expect(new Headers(init.headers).get('Authorization')).toBe('Bearer cookie-backed-test-session');
 expect(JSON.parse(init.body)).toEqual({answer:'Reference R42',correlation_id:'original-question'});
});
test('unmount while session lookup is pending sends no original job request',async()=>{
 let resolve!: (value:any)=>void;
 (getSession as jest.Mock).mockImplementation(()=>new Promise(r=>{resolve=r;}));
 const view=render(<AgentJobWaitPanel agentId="a1" jobId="original-job"/>);
 await waitFor(()=>expect(getSession).toHaveBeenCalled());
 view.unmount();
 await act(async()=>{resolve(session);});
 expect(fetchMock).not.toHaveBeenCalled();
});
test('unmount during answer credential lookup sends no late answer',async()=>{
 const view=render(<AgentJobWaitPanel agentId="a1" jobId="original-job"/>);
 const input=await screen.findByTestId('agent-job-answer-input');
 let resolve!: (value:any)=>void;
 (getSession as jest.Mock).mockImplementation(()=>new Promise(r=>{resolve=r;}));
 fireEvent.change(input,{target:{value:'Reference R42'}});
 fireEvent.click(screen.getByTestId('agent-job-answer-submit'));
 await waitFor(()=>expect(getSession).toHaveBeenCalledTimes(2));
 // Unmounting invalidates this particular panel generation before credentials arrive.
 view.unmount();
 await act(async()=>{resolve(session);});
 expect(fetchMock.mock.calls.filter(([,init])=>init?.method==='POST')).toHaveLength(0);
});

test('cookie-backed session also authorizes the existing source picker',async()=>{
 render(<AgentJobWaitPanel agentId="a1" jobId="original-job"/>);
 await screen.findByTestId('agent-job-answer-input');
 fireEvent.click(screen.getByText('Attach an authorized source'));
 await waitFor(()=>expect(fetchMock.mock.calls.some(([url])=>String(url).includes('/assignments/sources'))).toBe(true));
 const [,init]=fetchMock.mock.calls.find(([url])=>String(url).includes('/assignments/sources'))!;
 expect(new Headers(init.headers).get('Authorization')).toBe('Bearer cookie-backed-test-session');
});
test('missing session sends no empty bearer credential',async()=>{
 (getSession as jest.Mock).mockResolvedValue(null);
 render(<AgentJobWaitPanel agentId="a1" jobId="original-job"/>);
 await waitFor(()=>expect(fetchMock).toHaveBeenCalled());
 expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has('Authorization')).toBe(false);
});

test('switching jobs during source credential lookup restores the new source picker',async()=>{
 const view=render(<AgentJobWaitPanel agentId="a1" jobId="original-job"/>);
 await screen.findByTestId('agent-job-answer-input');
 let resolve!: (value:any)=>void;
 (getSession as jest.Mock).mockImplementationOnce(()=>new Promise(r=>{resolve=r;}));
 fireEvent.click(screen.getByText('Attach an authorized source'));
 await waitFor(()=>expect(getSession).toHaveBeenCalledTimes(2));
 view.rerender(<AgentJobWaitPanel agentId="a1" jobId="next-job"/>);
 await waitFor(()=>expect(fetchMock.mock.calls.some(([url])=>String(url).includes('/jobs/next-job'))).toBe(true));
 await act(async()=>{resolve(session);});
 const button=screen.getByText('Attach an authorized source').closest('button');
 expect(button).not.toBeDisabled();
 fireEvent.click(button!);
 await waitFor(()=>expect(fetchMock.mock.calls.some(([url])=>String(url).includes('/assignments/sources'))).toBe(true));
});
