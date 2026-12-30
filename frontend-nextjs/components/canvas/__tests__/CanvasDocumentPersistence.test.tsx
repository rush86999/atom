import React from 'react';
import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import '@testing-library/jest-dom';
import {rest} from 'msw';
import {server} from '@/tests/mocks/server';
import {CanvasPanel} from '../CanvasPanel';
import {CanvasHost} from '@/components/chat/canvas-host';
jest.mock('next/router',()=>({useRouter:()=>({push:jest.fn()})}));
jest.mock('@monaco-editor/react',()=>({__esModule:true,default:({value,onChange}:any)=><textarea aria-label="Document editor" value={value} onChange={e=>onChange?.(e.target.value)}/> }));

describe.each([['standalone page',CanvasPanel],['chat host',CanvasHost]] as const)('%s native text persistence',(_surface,Surface)=>{
 function openDocument(data:any, component="document", auditId?:string){return render(<Surface lastMessage={{type:'canvas:update',data:{action:'present',id:'ordinary-document',component,title:'Ordinary document',data,version:1,revision_audit_id:auditId}}}/>)}
 let puts:any[];let artifacts:any[];
 beforeEach(()=>{puts=[];artifacts=[];delete (window as any).atom;server.use(
  rest.put('*/api/canvas/:id',async(req,res,ctx)=>{puts.push({id:req.params.id,body:req.body});return res(ctx.json({success:true,canvas_id:req.params.id,verification:{status:'verified',effect:'committed'}}));}),
  rest.post('/api/artifacts/update',async(req,res,ctx)=>{artifacts.push(req.body);return res(ctx.json({id:'ordinary-document',version:2}));})
 );});
 it.each(['document','markdown','code'])('shows an empty %s body rather than its JSON storage envelope',(component)=>{
  openDocument({content:''},component);expect(screen.getByRole('textbox',{name:'Document editor'})).toHaveValue('');
 });
 it.each(['document','markdown','code'])('saves the exact %s body into the original canvas audit and preserves envelope metadata',async(component)=>{
  openDocument({content:'Original body',source_record:'retained-source',qualifiers:{reviewed:true}},component);
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Reviewed quantity remains 4.'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(puts).toHaveLength(1));
  expect(puts[0]).toEqual({id:'ordinary-document',body:{content:'Reviewed quantity remains 4.',source_record:'retained-source',qualifiers:{reviewed:true}}});
  expect(artifacts).toHaveLength(0);
 });
 it.each(['document','markdown','code'])('does not certify a refused native %s save via an unrelated legacy artifact',async(component)=>{
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{puts.push(req.body);return res(ctx.status(503),ctx.json({verification:{effect:'unknown'},replay:'do_not_repeat'}));}));
  openDocument({content:'Original'},component);
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Unconfirmed edit'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(puts).toHaveLength(1));
  expect(artifacts).toHaveLength(0);
  expect(screen.getByText('Save Changes')).toBeInTheDocument();
 });
 it.each(['document','markdown','code'])('preserves legacy plain-string %s audit content',async(component)=>{
  openDocument('Original legacy text',component);
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Confirmed plain text'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(puts).toHaveLength(1));
  expect(puts[0].body).toBe('Confirmed plain text');
  expect(artifacts).toHaveLength(0);
 });



 it.each([404,503])('blocks a refused or uncertain type write without a lifecycle resend (%s)',async(status)=>{
  let attempts=0;
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{attempts++;return res(ctx.status(status),ctx.json({replay:'do_not_repeat',verification:{effect:'unknown'}}));}));
  const view=openDocument({content:'Retained text'});
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));
  fireEvent.click(screen.getByRole('option',{name:'Markdown',exact:true}));
  await screen.findByText('Save not confirmed. Check version history before retrying.');
  expect(screen.getByRole('button',{name:'document',exact:true})).toBeDisabled();
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Still retained'}});
  fireEvent(window,new Event('beforeunload'));
  view.unmount();
  expect(attempts).toBe(1);
 });
 it('preserves newer local edits when the type receipt arrives late',async()=>{
  let release!:()=>void;const pending=new Promise<void>(resolve=>{release=resolve});let attempts=0;
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{attempts++;await pending;return res(ctx.json({success:true,canvas_id:req.params.id,verification:{status:'verified'}}));}));
  openDocument({content:'Retained text'});
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));
  fireEvent.click(screen.getByRole('option',{name:'Markdown',exact:true}));
  await waitFor(()=>expect(attempts).toBe(1));
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Typed during type request'}});
  release();
  await screen.findByText('Save not confirmed. Check version history before retrying.');
  expect(screen.getByRole('textbox',{name:'Document editor'})).toHaveValue('Typed during type request');
  expect(screen.getByRole('button',{name:'document',exact:true})).toBeDisabled();
  expect(attempts).toBe(1);
 });
 it('cannot replace another active canvas with a late type receipt',async()=>{
  let release!:()=>void;const pending=new Promise<void>(resolve=>{release=resolve});let attempts=0;
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{attempts++;await pending;return res(ctx.json({success:true,canvas_id:req.params.id,verification:{status:'verified'}}));}));
  const view=openDocument({content:'Retained text'});
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));
  fireEvent.click(screen.getByRole('option',{name:'Markdown',exact:true}));
  await waitFor(()=>expect(attempts).toBe(1));
  view.rerender(<Surface lastMessage={{type:'canvas:update',data:{action:'present',id:'another-document',component:'document',data:{content:'Another canvas'},version:1}}}/>);
  release();
  await waitFor(()=>expect(screen.getByRole('button',{name:'document',exact:true})).toBeEnabled());
  expect(screen.getByRole('textbox',{name:'Document editor'})).toHaveValue('Another canvas');
  expect(screen.queryByRole('button',{name:'markdown',exact:true})).not.toBeInTheDocument();
 });
 it('retains the original type when the type-write response is not verified',async()=>{
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>res(ctx.json({success:true,canvas_id:'different-canvas',verification:{status:'verified'}}))));
  openDocument({content:'Retained text'});
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));
  fireEvent.click(screen.getByRole('option',{name:'Markdown',exact:true}));
  await screen.findByText('Save not confirmed. Check version history before retrying.');
  expect(screen.getByRole('button',{name:'document',exact:true})).toBeDisabled();
  expect(screen.queryByRole('button',{name:'markdown',exact:true})).not.toBeInTheDocument();
 });
 it('flushes the latest pending text before persisting the new type',async()=>{
  const writes:any[]=[];
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{writes.push({url:req.url.toString(),body:req.body});return res(ctx.json({success:true,canvas_id:req.params.id,verification:{status:'verified'}}));}));
  openDocument({content:'Original'});
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Latest edit before conversion'}});
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));
  fireEvent.click(screen.getByRole('option',{name:'Markdown',exact:true}));
  await screen.findByRole('button',{name:'markdown',exact:true});
  expect(writes).toHaveLength(2);
  expect(writes[0].body).toEqual({content:'Latest edit before conversion'});
  expect(new URL(writes[0].url).searchParams.has('retype')).toBe(false);
  expect(writes[1].body).toBe('Latest edit before conversion');
  expect(new URL(writes[1].url).searchParams.get('retype')).toBe('true');
 });
 it('never downgrades a guarded canvas when a new content frame omits its revision',async()=>{
  let attempts=0;server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{attempts++;return res(ctx.json({success:true,canvas_id:req.params.id,audit_id:'unexpected',verification:{status:'verified'}}));}));
  const view=openDocument({content:'Initial'},'document','known-revision');
  view.rerender(<Surface lastMessage={{type:'canvas:update',data:{action:'present',id:'ordinary-document',component:'document',data:{content:'New unbound content'},version:2}}}/>);
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Cannot save unbound replacement'}});fireEvent.click(screen.getByText('Save Changes'));
  await screen.findByText('Save not confirmed. Check version history before retrying.');expect(attempts).toBe(0);
 });
 it('refuses an edit planned on an older revision without overwriting the peer',async()=>{
  let current='Peer content';let writes=0;
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{writes++;if(req.url.searchParams.has('expected_prior_audit_id') && req.url.searchParams.get('expected_prior_audit_id')!=='peer-current')return res(ctx.status(409),ctx.json({detail:'stale revision'}));current='Wrong overwrite';return res(ctx.json({success:true,canvas_id:req.params.id,audit_id:'bad',verification:{status:'verified'}}));}));
  openDocument({content:'Older content'},'document','loaded-old');
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Local stale edit'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await screen.findByText('Save not confirmed. Check version history before retrying.');
  expect(current).toBe('Peer content');expect(writes).toBe(1);expect(artifacts).toHaveLength(0);
 });
 it('uses the confirmed type receipt as the prior for the next edit',async()=>{
  const priors:(string|null)[]=[];
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{priors.push(req.url.searchParams.get('expected_prior_audit_id'));return res(ctx.json({success:true,canvas_id:req.params.id,audit_id:'accepted-'+priors.length,verification:{status:'verified'}}));}));
  openDocument({content:'Initial'},'document','loaded-exact');
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));fireEvent.click(screen.getByRole('option',{name:'Markdown',exact:true}));
  await screen.findByRole('button',{name:'markdown',exact:true});
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'After type change'}});fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(priors).toHaveLength(2));expect(priors).toEqual(['loaded-exact','accepted-1']);
 });
 it('binds consecutive native edits to the exact loaded and confirmed audit identities',async()=>{
  const priors:(string|null)[]=[];
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{priors.push(req.url.searchParams.get('expected_prior_audit_id'));return res(ctx.json({success:true,canvas_id:req.params.id,audit_id:'accepted-'+priors.length,verification:{status:'verified'}}));}));
  openDocument({content:'Initial'},'document','loaded-exact');
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'First edit'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(priors).toHaveLength(1));
  await screen.findByText('Saved',{exact:true});
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Second edit'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(priors).toHaveLength(2));
  expect(priors).toEqual(['loaded-exact','accepted-1']);
 });
 it('keeps an ordinary clean type change available without a duplicate save',async()=>{
  const requests:string[]=[];
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{requests.push(req.url.toString());return res(ctx.json({success:true,canvas_id:req.params.id,verification:{status:'verified',effect:'committed'}}));}));
  openDocument({content:'Retained text'});
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));
  fireEvent.click(screen.getByRole('option',{name:'Markdown',exact:true}));
  await waitFor(()=>expect(requests).toHaveLength(1));
  expect(new URL(requests[0]).searchParams.get('retype')).toBe('true');
  expect(await screen.findByRole('button',{name:'markdown',exact:true})).toBeEnabled();
 });
 it('cannot clear an uncertain save through an already-open type menu',async()=>{
  let attempts=0;
  server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{attempts++;return res(ctx.status(503),ctx.json({replay:'do_not_repeat',verification:{effect:'unknown'}}));}));
  openDocument({content:'Original'});
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Unconfirmed body'}});
  fireEvent.click(screen.getByRole('button',{name:'document',exact:true}));
  expect(screen.getByRole('listbox')).toBeInTheDocument();
  fireEvent.click(screen.getByText('Save Changes'));
  await screen.findByText('Save not confirmed. Check version history before retrying.');
  expect(screen.getByRole('button',{name:'document',exact:true})).toBeDisabled();
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  expect(attempts).toBe(1);
 });
 it.each(['docs','doc','generic','coding','rich_editor'])('uses the established %s registry alias for empty native text',async(component)=>{
  openDocument({content:''},component);
  expect(screen.getByRole('textbox',{name:'Document editor'})).toHaveValue('');
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Alias body'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(puts).toHaveLength(1));expect(puts[0].body).toEqual({content:'Alias body'});
 });

});

it('blocks dependent co-editor work when the native document save is not confirmed',async()=>{
 const register=jest.fn();let writes=0;
 server.use(rest.put('*/api/canvas/:id',async(req,res,ctx)=>{writes++;return res(ctx.status(503),ctx.json({replay:'do_not_repeat',verification:{effect:'unknown'}}));}));
 render(<CanvasPanel registerFlushBeforeSend={register} lastMessage={{type:'canvas:update',data:{action:'present',id:'dependent-canvas',component:'document',data:{content:'Before'}}}}/>);
 fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Must be saved before agent plans'}});
 await expect(register.mock.calls[register.mock.calls.length-1][0]()).rejects.toThrow('save is not confirmed');
 expect(writes).toBe(1);expect(await screen.findByText('Save not confirmed. Check version history before retrying.')).toBeInTheDocument();
 expect(screen.getByText('Save Changes').closest('button')).toBeDisabled();
});


describe('hosted canvas first save after successful agent attach',()=>{
 const canvasId='hosted-document';
 const predecessor={audit_id:'loaded-exact',canvas_id:canvasId,user_id:'actor-1',action_type:'document_saved'};
 function attachedRow(overrides:any={}){return {audit_id:'attached-1',canvas_id:canvasId,user_id:'actor-1',action_type:'agent_attached',details:{agent_id:'agent-1',source:'canvas_agent_attach'},restorable:false,...overrides};}
 function hostedMessage(content='Initial',version=1,revision_audit_id='loaded-exact'){return {type:'canvas:update',data:{action:'present',id:canvasId,component:'document',title:'Hosted document',data:{content},version,revision_audit_id}};}
 function openHosted(attachmentRef:any,beforeAttachRef?:any,lastMessage:any=hostedMessage()){return render(<CanvasPanel attachmentRef={attachmentRef} beforeAttachRef={beforeAttachRef} lastMessage={lastMessage}/>);}
 function okPut(writes:any[]){return rest.put('*/api/canvas/:id',async(req,res,ctx)=>{writes.push({prior:req.url.searchParams.get('expected_prior_audit_id'),body:req.body});return res(ctx.json({success:true,canvas_id:req.params.id,audit_id:'accepted-1',verification:{status:'verified',effect:'committed'}}));});}
 function conflictPut(writes:any[]){return rest.put('*/api/canvas/:id',async(req,res,ctx)=>{writes.push({prior:req.url.searchParams.get('expected_prior_audit_id'),body:req.body});return res(ctx.status(409),ctx.json({success:false,error:'audit_conflict'}));});}

 it('awaits delayed attach history and saves the preserved draft with the attached prior',async()=>{
  let releaseHistory=()=>{};
  const historyGate=new Promise<void>(resolve=>{releaseHistory=resolve;});
  const historyRequests:string[]=[];const writes:any[]=[];
  server.use(
   rest.get('*/api/canvas/:id/history',async(req,res,ctx)=>{historyRequests.push(req.url.searchParams.get('limit')||'');await historyGate;return res(ctx.json({history:[attachedRow(),predecessor]}));}),
   okPut(writes)
  );
  const attachmentRef:{current:((canvasId:string,actorId:string,agentId:string)=>void)|null}={current:null};
  openHosted(attachmentRef);
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Draft preserved while attach history is delayed'}});
  attachmentRef.current?.(canvasId,'actor-1','agent-1');
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(historyRequests).toHaveLength(1));expect(historyRequests[0]).toBe('2');
  expect(writes).toHaveLength(0);
  releaseHistory();
  await waitFor(()=>expect(writes).toHaveLength(1));
  expect(writes[0].prior).toBe('attached-1');
  expect(JSON.stringify(writes[0].body)).toContain('Draft preserved while attach history is delayed');
 });

 const peerEdit={audit_id:'peer-edit-1',canvas_id:canvasId,user_id:'peer-actor',action_type:'document_saved',content:'Peer draft',restorable:true};
 const differentPredecessor={...predecessor,audit_id:'different-predecessor'};
 const peerHistoryCases:[string,any[]][]=[
  ['peer history intervenes',[peerEdit,predecessor]],
  ['latest valid attachment follows a different predecessor',[attachedRow(),differentPredecessor]],
  ['attachment details have an empty content key',[attachedRow({details:{agent_id:'agent-1',source:'canvas_agent_attach',content:''}}),predecessor]],
 ];
 it.each(peerHistoryCases)('refuses to advance when %s and does not retry',async(name,history)=>{
  const historyRequests:string[]=[];const writes:any[]=[];
  server.use(
   rest.get('*/api/canvas/:id/history',async(req,res,ctx)=>{historyRequests.push(req.url.searchParams.get('limit')||'');return res(ctx.json({history}));}),
   conflictPut(writes)
  );
  const attachmentRef:{current:((canvasId:string,actorId:string,agentId:string)=>void)|null}={current:null};
  openHosted(attachmentRef);
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Draft racing '+name}});
  attachmentRef.current?.(canvasId,'actor-1','agent-1');
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(writes).toHaveLength(1));
  expect(writes[0].prior).toBe('loaded-exact');
  await screen.findByText("Save not confirmed. Check version history before retrying.");
  expect(historyRequests).toHaveLength(1);
  expect(writes).toHaveLength(1);
 });

 it('refuses to advance for a wrong actor and does not retry',async()=>{
  const historyRequests:string[]=[];const writes:any[]=[];
  server.use(
   rest.get('*/api/canvas/:id/history',async(req,res,ctx)=>{historyRequests.push(req.url.searchParams.get('limit')||'');return res(ctx.json({history:[attachedRow(),predecessor]}));}),
   okPut(writes)
  );
  const attachmentRef:{current:((canvasId:string,actorId:string,agentId:string)=>void)|null}={current:null};
  openHosted(attachmentRef);
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Draft with unconfirmed actor'}});
  attachmentRef.current?.(canvasId,'wrong-actor','agent-1');
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(writes).toHaveLength(1));
  expect(writes[0].prior).toBe('loaded-exact');
  await new Promise(resolve=>setTimeout(resolve,25));
  expect(historyRequests).toHaveLength(1);
  expect(writes).toHaveLength(1);
 });

 it('waits for a pending attach POST before saving with the guarded attached prior',async()=>{
  let releaseHistory=()=>{};
  const historyGate=new Promise<void>(resolve=>{releaseHistory=resolve;});
  const historyRequests:string[]=[];const writes:any[]=[];
  server.use(
   rest.get('*/api/canvas/:id/history',async(req,res,ctx)=>{historyRequests.push(req.url.searchParams.get('limit')||'');await historyGate;return res(ctx.json({history:[attachedRow(),predecessor]}));}),
   okPut(writes)
  );
  const attachmentRef:{current:((canvasId:string,actorId:string,agentId:string)=>void)|null}={current:null};
  const beforeAttachRef:{current:(()=>()=>void)|null}={current:null};
  openHosted(attachmentRef,beforeAttachRef);
  const release=beforeAttachRef.current!();
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Draft while attach POST is pending'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await new Promise(resolve=>setTimeout(resolve,25));
  expect(writes).toHaveLength(0);
  attachmentRef.current?.(canvasId,'actor-1','agent-1');
  release();
  await waitFor(()=>expect(historyRequests).toHaveLength(1));
  expect(historyRequests[0]).toBe('2');
  expect(writes).toHaveLength(0);
  releaseHistory();
  await waitFor(()=>expect(writes).toHaveLength(1));
  expect(writes[0].prior).toBe('attached-1');
  expect(JSON.stringify(writes[0].body)).toContain('Draft while attach POST is pending');
 });

 it('preserves an unsaved draft across a same-canvas payload during delayed history and reports conflict',async()=>{
  let releaseHistory=()=>{};
  const historyGate=new Promise<void>(resolve=>{releaseHistory=resolve;});
  const historyRequests:string[]=[];const writes:any[]=[];
  server.use(
   rest.get('*/api/canvas/:id/history',async(req,res,ctx)=>{historyRequests.push(req.url.searchParams.get('limit')||'');await historyGate;return res(ctx.json({history:[peerEdit,predecessor]}));}),
   conflictPut(writes)
  );
  const attachmentRef:{current:((canvasId:string,actorId:string,agentId:string)=>void)|null}={current:null};
  const view=openHosted(attachmentRef);
  const draft='Original draft kept across the incoming payload';
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:draft}});
  attachmentRef.current?.(canvasId,'actor-1','agent-1');
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(()=>expect(historyRequests).toHaveLength(1));
  view.rerender(<CanvasPanel attachmentRef={attachmentRef} lastMessage={hostedMessage('Incoming payload content',2,'incoming-revision')}/>);
  expect(screen.getByRole('textbox',{name:'Document editor'})).toHaveValue(draft);
  releaseHistory();
  await waitFor(()=>expect(writes).toHaveLength(1));
  await screen.findByText("Save not confirmed. Check version history before retrying.");
  expect(screen.getByRole('textbox',{name:'Document editor'})).toHaveValue(draft);
  expect(writes).toHaveLength(1);
 });

 it('retains the original prior when a pending attach POST fails before release',async()=>{
  const historyRequests:string[]=[];const writes:any[]=[];
  server.use(
   rest.get('*/api/canvas/:id/history',async(req,res,ctx)=>{historyRequests.push(req.url.searchParams.get('limit')||'');return res(ctx.json({history:[attachedRow(),predecessor]}));}),
   okPut(writes)
  );
  const attachmentRef:{current:((canvasId:string,actorId:string,agentId:string)=>void)|null}={current:null};
  const beforeAttachRef:{current:(()=>()=>void)|null}={current:null};
  openHosted(attachmentRef,beforeAttachRef);
  const release=beforeAttachRef.current!();
  fireEvent.change(screen.getByRole('textbox',{name:'Document editor'}),{target:{value:'Draft after failed attach POST'}});
  fireEvent.click(screen.getByText('Save Changes'));
  await new Promise(resolve=>setTimeout(resolve,25));
  expect(writes).toHaveLength(0);
  release();
  await waitFor(()=>expect(writes).toHaveLength(1));
  expect(writes[0].prior).toBe('loaded-exact');
  expect(JSON.stringify(writes[0].body)).toContain('Draft after failed attach POST');
 });
});
