import json
from contextlib import contextmanager
import pytest
from sqlalchemy.orm import Session
from core.models import Canvas
from tests.test_canvas_run_resource_binding import admit,trusted,handoff_world,coordination_world,attach_world,context_world,scratch

def test_canvas_change_during_readback_is_not_certified(handoff_world,monkeypatch,tmp_path):
 import core.canvas_run_resource as resource
 first=admit(handoff_world);assert first['status']=='verified',first
 engine=handoff_world[1];original=resource._material;changed=[]
 def change_then_read(db,identity):
  if not changed:
   with Session(engine) as peer:peer.get(Canvas,'own-canvas').status='paused';peer.commit()
   changed.append(True)
  return original(db,identity)
 monkeypatch.setattr(resource,'_material',change_then_read)
 context=trusted(handoff_world,first)
 with Session(engine) as db:status=db.get(Canvas,'own-canvas').status
 (tmp_path/'boundary-readback.json').write_text(json.dumps({'canvas_status':status,'context_certified':context is not None})+'\n')
 assert status=='paused'
 assert context is None

@pytest.mark.asyncio
@pytest.mark.parametrize('withdrawn',[False,True])
async def test_canonical_worker_rechecks_bound_canvas_after_namespace_capture(handoff_world,monkeypatch,tmp_path,withdrawn):
 import api.agent_routes as routes
 client,engine,_,_=handoff_world;first=admit(handoff_world);assert first['status']=='verified',first
 parameters={'task_input':'Synthetic original task'}
 assert routes._begin_job(first['data']['job_id'],engine,agent_id='attach-own',execution_id='synthetic-resource-read',parameters=parameters)
 context=trusted(handoff_world,first);assert context is not None
 if withdrawn:
  with Session(engine) as peer:peer.get(Canvas,'own-canvas').status='paused';peer.commit()
 calls=[]
 class ControlledAgent:
  def __init__(self,*args,**kwargs):pass
  async def execute(self,*args,**kwargs):
   calls.append('controlled specialist transport')
   return {'status':'success','output':'Synthetic actual transport result'}
 @contextmanager
 def sessions():
  with Session(engine) as db:yield db
 monkeypatch.setattr('core.generic_agent.GenericAgent',ControlledAgent)
 monkeypatch.setattr(routes,'get_db_session',sessions)
 result=await routes.execute_agent_task('attach-own',parameters,execution_context=context)
 (tmp_path/'boundary-readback.json').write_text(json.dumps({'withdrawn':withdrawn,'transport_calls':len(calls),'result':result},default=str)+'\n')
 if withdrawn:
  assert calls==[]
  assert result['status']=='blocked'
 else:
  assert calls==['controlled specialist transport']
  assert result['status']=='success',result
