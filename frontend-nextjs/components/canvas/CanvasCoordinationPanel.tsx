'use client';
import React,{useEffect,useRef,useState} from 'react';
import {Button} from '@/components/ui/button';
import {Textarea} from '@/components/ui/textarea';
import type {CanvasAgent} from '@/lib/canvas-api';
import AgentJobWaitPanel from '@/components/Agents/AgentJobWaitPanel';
import {CanvasCoordinationDiscovery} from './CanvasCoordinationDiscovery';
import {beginCoordination,readCoordinationIntent,submitCoordination,recoverCoordination,
 continueCoordination,finishCoordination,releaseRefusedCoordination,type CoordinationIntent,type CoordinationReport} from '@/lib/canvas-coordination-intent';

type View={identity:string;task:string;intent:CoordinationIntent|null;report:CoordinationReport|null;busy:boolean;error:string};
type Props={actorId:string|null;canvasId:string;agents:CanvasAgent[]};
export function CanvasCoordinationPanel(props:Props) {
 return <CanvasCoordinationDiscovery actorId={props.actorId} canvasId={props.canvasId}>{(onFinished,onStarted)=><CanvasCoordinationTask {...props} onFinished={onFinished} onStarted={onStarted}/>}</CanvasCoordinationDiscovery>;
}
function CanvasCoordinationTask({actorId,canvasId,agents,onFinished,onStarted}:Props&{onFinished:()=>void;onStarted:()=>void}) {
 const identity=JSON.stringify([actorId,canvasId]);
 const current=useRef(identity);current.current=identity;
 const epoch=useRef(0);
 const flight=useRef<symbol|null>(null);
 const [view,setView]=useState<View>({identity,task:'',intent:null,report:null,busy:false,error:''});
 const visible=view.identity===identity?view:null;
 useEffect(()=>{
  const ticket=++epoch.current; flight.current=null;
  setView({identity,task:'',intent:null,report:null,busy:false,error:''});
  if(actorId&&canvasId) {
   try {
    const intent=readCoordinationIntent(actorId,canvasId);
    if(intent) {
     setView(v=>({...v,intent,busy:true}));
     recoverCoordination(intent).then(report=>{
      if(current.current===identity&&epoch.current===ticket)setView(v=>({...v,report,busy:false}));
     }).catch(()=>{
      if(current.current===identity&&epoch.current===ticket)setView(v=>({...v,busy:false,error:'The original task is unverified. Check its status; do not submit it again.'}));
     });
    }
   } catch {setView(v=>({...v,error:'The saved task cannot be inspected. Nothing was submitted.'}));}
  }
  return ()=>{++epoch.current;};
 },[actorId,canvasId,identity]);
 async function act(kind:'start'|'check'|'continue') {
  if(!visible||visible.busy||flight.current||!actorId||!canvasId)return;
  const ticket=++epoch.current; const token=Symbol();flight.current=token;
  let intent=visible.intent;
  try {
   if(kind==='start') {
    if(intent||!visible.task.trim()||!agents.length)return;
    intent=beginCoordination(actorId,canvasId,agents.map(a=>a.agent_id));
    onStarted();
   }
   if(!intent)return;
   setView(v=>({...v,intent,report:null,busy:true,error:''}));
   const report=await (kind==='start'?submitCoordination(intent,visible.task)
    :kind==='continue'?continueCoordination(intent):recoverCoordination(intent));
   if(current.current===identity&&epoch.current===ticket)setView(v=>({...v,report,busy:false}));
  } catch(error) {
   if(current.current===identity&&epoch.current===ticket) {
    if(kind==='start'&&intent) {
     try {
      releaseRefusedCoordination(intent,error);
      setView(v=>({...v,intent:null,report:null,busy:false,error:'The task was not started. Refresh your access or agent selection before trying again.'}));
      return;
     } catch { /* Unverified responses retain the original identity. */ }
    }
    setView(v=>({...v,intent,busy:false,error:'The task is not confirmed. Check the original task; do not submit another copy.'}));
   }
  } finally {if(flight.current===token)flight.current=null;}
 }
 function newTask() {
  if(!visible?.intent||!visible.report||visible.busy)return;
  try {finishCoordination(visible.intent,visible.report);setView({identity,task:'',intent:null,report:null,busy:false,error:''});onFinished();}
  catch {setView(v=>({...v,error:'The original task still needs attention.'}));}
 }
 const report=visible?.report;
 const canFinish=report&&['completed','partial','failed','cancelled'].includes(report.status)&&!report.do_not_repeat&&!report.requires_reconciliation;
 return <div className="mx-3 my-2 rounded border p-3">
  <h2 className="font-medium">Give your agents a task</h2>
  <p className="text-sm text-muted-foreground">Uses the attached agents in sequence. Reviews or missing information can pause the original task.</p>
  {!visible?.intent?<><label className="sr-only" htmlFor="canvas-team-task">Task for attached agents</label>
   <Textarea id="canvas-team-task" value={visible?.task||''} onChange={e=>setView(v=>({...v,task:e.target.value}))} disabled={!actorId||!agents.length||visible?.busy} placeholder="Describe the result you need" />
   <Button onClick={()=>void act('start')} disabled={!actorId||!agents.length||!visible?.task.trim()||visible?.busy}>Start task</Button>
   {!agents.length&&<p className="text-sm">Attach an agent before starting a task.</p>}
  </>:<div>
   <p role="status">{visible.busy?'Checking the original task…':report?`Task ${report.status}`:'Original task needs confirmation'}</p>
   <Button variant="outline" disabled={visible.busy} onClick={()=>void act('check')}>Check original status</Button>
   {report?.status==='admitted'&&!report.do_not_repeat&&!report.requires_reconciliation&&<Button disabled={visible.busy} onClick={()=>void act('continue')}>Continue original task</Button>}
   {report?.status==='waiting'&&<p>Respond to the original request below, then check this task’s status.</p>}
   {report?.requires_reconciliation&&<p>Reconcile this original task before repeating any work.</p>}
   {report?.planning_results&&<div aria-label="Task planning" className="mt-2">
    <p>Planning prepares the team. It is separate from the agents’ completed work.</p>
    {report.planning_results.map(row=><div key={`${row.phase}:${row.agent_id}`}>
     <h3>{row.phase==='topology'?'Team plan':`Planning for ${agents.find(a=>a.agent_id===row.agent_id)?.name||'Agent'}`}</h3>
     <p>{`Planning: ${row.status}`}</p>
     {row.job_id&&['waiting','awaiting_information','awaiting_input','awaiting_approval','paused'].includes(row.status)&&<AgentJobWaitPanel key={`planning:${row.job_id}`} agentId={row.agent_id} jobId={row.job_id}/>}
    </div>)}
   </div>}
   {report?.agent_results.map(row=><div key={row.agent_id} className="mt-2"><h3>{agents.find(a=>a.agent_id===row.agent_id)?.name||'Agent'}: {row.status}</h3>{row.output&&<pre className="whitespace-pre-wrap text-sm">{row.output}</pre>}{row.job_id&&['waiting','awaiting_information','awaiting_input','awaiting_approval','paused'].includes(row.status)&&<AgentJobWaitPanel key={`${row.agent_id}:${row.job_id}`} agentId={row.agent_id} jobId={row.job_id}/>}</div>)}
   {canFinish&&<Button variant="outline" disabled={visible.busy} onClick={newTask}>Start a new task</Button>}
  </div>}
  {visible?.error&&<p role="alert">{visible.error}</p>}
 </div>;
}
