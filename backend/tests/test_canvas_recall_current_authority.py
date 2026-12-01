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


def test_foreign_current_canvas_cannot_borrow_personal_recall(recall_world):
 _,engine,user_id=recall_world
 with Session(engine) as db:
  service=CanvasContextService(db,tenant_id='t-a')
  assert service.get_similar_canvas_candidates('peer-canvas',user_id,'document')==[]
  assert service.get_correction_patterns(user_id,current_canvas_id='peer-canvas')==[]


def test_foreign_candidate_source_is_not_adopted(recall_world):
 _,engine,user_id=recall_world
 with Session(engine) as peer:
  row=peer.get(Canvas,'recall-source');row.tenant_id='t-b';row.workspace_id='ws-b';row.created_by='peer-owner'
  peer.get(CanvasAudit,'recall-create').tenant_id='t-b';peer.get(CanvasAudit,'recall-create').user_id='peer-owner';peer.commit()
 with Session(engine) as db:
  service=CanvasContextService(db,tenant_id='t-a')
  assert service.get_similar_canvas_candidates('own-canvas',user_id,'document')==[]
  assert service.get_correction_patterns(user_id,current_canvas_id='own-canvas')==[]


def test_cached_actor_cannot_keep_recall_after_revocation(recall_world):
 _,engine,user_id=recall_world
 with Session(engine) as db:
  cached=db.get(User,user_id);assert cached.is_active
  with Session(engine) as peer:peer.get(User,user_id).is_active=False;peer.commit()
  service=CanvasContextService(db,tenant_id='t-a')
  assert service.get_similar_canvas_candidates('own-canvas',user_id,'document')==[]
  assert service.get_correction_patterns(user_id,current_canvas_id='own-canvas')==[]


def test_foreign_hire_hint_cannot_supply_patterns_or_candidates(recall_world):
 from core.models import AgentRegistry
 _,engine,user_id=recall_world
 with Session(engine) as peer:
  peer.add(AgentRegistry(id='foreign-recall-hire',name='Foreign',category='operations',module_path='test',class_name='Test',tenant_id='t-b',workspace_id='ws-b',status='student'))
  peer.get(CanvasContext,'recall-context').agent_id='foreign-recall-hire';peer.commit()
 with Session(engine) as db:
  service=CanvasContextService(db,tenant_id='t-a')
  assert service.get_similar_canvas_candidates('own-canvas',user_id,'document')==[]
  assert service.get_correction_patterns(user_id,agent_id='foreign-recall-hire',current_canvas_id='own-canvas')==[]
