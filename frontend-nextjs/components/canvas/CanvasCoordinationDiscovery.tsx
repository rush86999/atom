'use client';
import React,{useCallback,useEffect,useRef,useState} from 'react';
import {Button} from '@/components/ui/button';
import {readCoordinationIntent,retainRecoveredCoordination} from '@/lib/canvas-coordination-intent';
import {discoverCoordinations,loadDiscoveredCoordination,type DiscoveredCoordination} from '@/lib/canvas-coordination-discovery';

type View={identity:string;mode:'checking'|'ready'|'original'|'failed';items:DiscoveredCoordination[];
 offset:number;more:boolean;unresolved:boolean;busy:boolean;error:string};
type Props={actorId:string|null;canvasId:string;children:(onFinished:()=>void,onStarted:()=>void)=>React.ReactNode};
const terminal=new Set(['completed','partial','failed','cancelled']);
const initial=(identity:string):View=>({identity,mode:'checking',items:[],offset:0,more:false,unresolved:false,busy:true,error:''});
export function CanvasCoordinationDiscovery({actorId,canvasId,children}:Props) {
 const identity=JSON.stringify([actorId,canvasId]);
 const current=useRef(identity);current.current=identity;
 const epoch=useRef(0);const flight=useRef<symbol|null>(null);
 const [view,setView]=useState<View>(()=>initial(identity));
 const latest=useRef(view);latest.current=view;
 const visible=view.identity===identity?view:initial(identity);
 const inspect=useCallback(async(more=false)=>{
  if(more&&flight.current)return;
  const ticket=++epoch.current;const token=Symbol();flight.current=token;
  if(!actorId||!canvasId){setView({...initial(identity),mode:'ready',busy:false});flight.current=null;return;}
  try {
   if(!more&&readCoordinationIntent(actorId,canvasId)) {
    setView({...initial(identity),mode:'original',busy:false});return;
   }
   const offset=more&&latest.current.identity===identity?latest.current.offset:0;
   setView(v=>more&&v.identity===identity?{...v,busy:true,error:''}:initial(identity));
   const page=await discoverCoordinations(actorId,canvasId,offset);
   if(current.current!==identity||epoch.current!==ticket)return;
   setView(previous=>{
    const rows=more&&previous.identity===identity?[...previous.items,...page.items]:page.items;
    const items=[...new Map(rows.map(row=>[row.operation_id,row])).values()];
    return {identity,mode:'ready',items,offset:page.next_offset,more:page.has_more,
     unresolved:page.requires_reconciliation||(more&&previous.identity===identity&&previous.unresolved),busy:false,error:''};
   });
  } catch {
   if(current.current===identity&&epoch.current===ticket)setView(previous=>({
    ...(more&&previous.identity===identity?previous:initial(identity)),mode:more?'ready':'failed',busy:false,
    error:'Previous tasks could not be confirmed. Refresh to inspect the originals; no work was repeated.'}));
  } finally {if(flight.current===token)flight.current=null;}
 },[actorId,canvasId,identity]);
 useEffect(()=>{void inspect();return()=>{++epoch.current;flight.current=null;};},[inspect]);
 const finished=useCallback(()=>{void inspect();},[inspect]);
 const started=useCallback(()=>{if(current.current===identity)setView(v=>({...v,mode:'original'}));},[identity]);
 async function open(item:DiscoveredCoordination) {
  if(!actorId||visible.busy||flight.current||latest.current.mode==='original')return;
  const ticket=++epoch.current;const token=Symbol();flight.current=token;
  setView(v=>({...v,busy:true,error:''}));
  try {
   const result=await loadDiscoveredCoordination(actorId,canvasId,item.operation_id);
   if(current.current!==identity||epoch.current!==ticket)return;
   retainRecoveredCoordination(result.intent,result.report);
   setView(v=>({...v,mode:'original',busy:false}));
  } catch {
   if(current.current===identity&&epoch.current===ticket)setView(v=>({...v,busy:false,
    error:'This original task is unverified. Check it before repeating its work.'}));
  } finally {if(flight.current===token)flight.current=null;}
 }
 const blocked=visible.busy||visible.unresolved||visible.more||Boolean(visible.error)
   ||visible.items.some(item=>!terminal.has(item.status));
 return <section aria-label="Canvas team task">
  {visible.mode==='checking'&&<p role="status" className="mx-3 my-2">Checking your previous tasks…</p>}
  {visible.mode!=='checking'&&visible.mode!=='original'&&<>
    {visible.items.length>0&&<div className="mx-3 my-2 rounded border p-3">
     <h2 className="font-medium">Your canvas tasks</h2>
     <p>Open an original task to inspect its result or answer its question.</p>
     <ul>{visible.items.map(item=><li key={item.operation_id} className="mt-2">
      <p role="status">{item.status==='unverified'?'Task needs verification':`Task ${item.status}`}</p>
      {item.created_at&&<p className="text-sm text-muted-foreground">{Number.isNaN(Date.parse(item.created_at))?'Time unavailable':new Date(item.created_at).toLocaleString()}</p>}
      <Button variant="outline" disabled={visible.busy} onClick={()=>void open(item)}>Open task</Button>
     </li>)}</ul>
    </div>}
    {visible.unresolved&&<p className="mx-3 my-2">An original task needs reconciliation. Its work was not repeated.</p>}
    {visible.more&&<Button variant="outline" disabled={visible.busy} onClick={()=>void inspect(true)}>Load older tasks</Button>}
    {(visible.error||visible.mode==='failed')&&<p role="alert" className="mx-3 my-2">{visible.error}</p>}
    {(visible.mode==='failed'||visible.error)&&<Button variant="outline" disabled={visible.busy} onClick={()=>void inspect()}>Refresh tasks</Button>}
   </>}
  {(visible.mode==='original'||(visible.mode==='ready'&&!blocked))&&children(finished,started)}
 </section>;
}
