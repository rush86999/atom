import pytest
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
from sqlalchemy.orm import Session
from core.models import Canvas,CanvasAudit,CanvasContext,User
from services.canvas_context_service import CanvasContextService

@pytest.fixture
def recall_world(context_world):
 client,engine,user_id=context_world
 correction={'original':{'content':{'to':''}},'corrected':{'content':{'to':'recipient@example.invalid'}}}
 with Session(engine) as db:
  db.add_all([Canvas(id='recall-source',tenant_id='t-a',workspace_id='ws-a',created_by=user_id,name='Source',canvas_type='document',status='active'),CanvasAudit(id='recall-create',canvas_id='recall-source',tenant_id='t-a',user_id=user_id,canvas_type='document',action_type='create',details_json={}),CanvasContext(id='recall-context',canvas_id='recall-source',tenant_id='t-a',canvas_type='document',user_id=user_id,user_corrections=[correction,correction],current_state={'topic':'synthetic quote'})]);db.commit()
 return client,engine,user_id

@pytest.mark.parametrize('mode',['valid','revoked','deleted'])
def test_recall_respects_current_actor_and_source(recall_world,mode):
 _,engine,user_id=recall_world
 with Session(engine) as peer:
  if mode=='revoked':peer.get(User,user_id).is_active=False
  if mode=='deleted':peer.add(CanvasAudit(id='recall-delete',canvas_id='recall-source',tenant_id='t-a',user_id=user_id,canvas_type='document',action_type='delete',details_json={}))
  peer.commit()
 with Session(engine) as db:
  service=CanvasContextService(db,tenant_id='t-a')
  candidates=service.get_similar_canvas_candidates('own-canvas',user_id,'document')
  patterns=service.get_correction_patterns(user_id,current_canvas_id='own-canvas')
  if mode=='valid':assert len(candidates)==1 and patterns
  else:assert candidates==[] and patterns==[],(candidates,patterns)
