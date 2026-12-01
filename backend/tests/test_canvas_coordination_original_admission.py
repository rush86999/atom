"""Original task admission; no agent execution claim."""
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from core.models import TaskOperationRecord,AuditLog,AgentJob,User
from core.database import get_db
from core.canvas_coordination_execution import admit_coordination_plan
from tests.test_canvas_handoff_write_contract import handoff_world,coordination_world,attach_world,context_world,scratch

def admit(world,**changes):
 client,engine,actor,_=world
 values=dict(user_id=actor,canvas_id='own-canvas',task='Opaque task \n with query?',requested_targets=['attach-own','handoff-own2'],agent_ids=['attach-own','handoff-own2'],operation_id='coordination-original')
 values.update(changes)
 return admit_coordination_plan(client.app.dependency_overrides[get_db](),**values)

def test_original_task_and_receipt_commit_once_without_dispatch(handoff_world):
 result=admit(handoff_world);assert result['status']=='verified',result
 replay=admit(handoff_world);assert replay['status']=='already_applied',replay
 with Session(handoff_world[1]) as db:
  assert db.query(TaskOperationRecord).count()==db.query(AuditLog).count()==1
  assert db.query(AgentJob).count()==0
  row=db.query(TaskOperationRecord).one();assert row.result_json['plan']['task']=='Opaque task \n with query?'
  assert len(row.result_json['plan']['children'])==2
  audit=db.query(AuditLog).one();assert 'Opaque task' not in audit.metadata_json
  assert 'receipt_seal' in audit.metadata_json

@pytest.mark.parametrize('change',['foreign_canvas','foreign_agent','demoted','changed_task','changed_roster'])
def test_current_scope_and_original_material_are_required(handoff_world,change):
 if change in ['changed_task','changed_roster']:assert admit(handoff_world)['status']=='verified'
 if change=='demoted':
  with Session(handoff_world[1]) as peer:peer.get(User,handoff_world[2]).role='viewer';peer.commit()
 values={'canvas_id':'peer-canvas'} if change=='foreign_canvas' else {'agent_ids':['attach-own','handoff-peer-to']} if change=='foreign_agent' else {'task':'changed'} if change=='changed_task' else {'agent_ids':['handoff-own2','attach-own']} if change=='changed_roster' else {}
 result=admit(handoff_world,**values);assert result['status'] not in ('verified','already_applied'),result
 with Session(handoff_world[1]) as db:
  assert db.query(AgentJob).count()==0
  assert db.query(TaskOperationRecord).count()==db.query(AuditLog).count()==(1 if change.startswith('changed_') else 0)


@pytest.mark.parametrize('flushed',[False,True])
def test_root_admission_does_not_commit_or_rollback_caller_work(handoff_world,flushed):
 client,engine,actor_id,_=handoff_world;db=client.app.dependency_overrides[get_db]()
 actor=db.get(User,actor_id);actor.first_name='Caller pending'
 if flushed:db.flush()
 result=admit(handoff_world);assert result['status']=='not_applied',result
 assert actor.first_name=='Caller pending'
 with Session(engine) as fresh:assert fresh.query(TaskOperationRecord).count()==fresh.query(AuditLog).count()==0
 db.commit()
 with Session(engine) as fresh:assert fresh.get(User,actor_id).first_name=='Caller pending'

@pytest.mark.parametrize('change',['source','actor','record'])
def test_replay_never_replaces_an_original_after_source_authority_or_target_loss(handoff_world,change):
 from core.models import Canvas
 assert admit(handoff_world)['status']=='verified'
 with Session(handoff_world[1]) as peer:
  if change=='source':peer.get(Canvas,'own-canvas').status='paused'
  elif change=='actor':peer.get(User,handoff_world[2]).role='viewer'
  else:peer.delete(peer.query(TaskOperationRecord).one())
  peer.commit()
 result=admit(handoff_world);assert result['status'] not in ('verified','already_applied'),result
 assert result['verification']['effect']!='none',result
 assert result['verification']['replay']=='do_not_repeat'
 with Session(handoff_world[1]) as db:
  assert db.query(AuditLog).count()==1
  assert db.query(TaskOperationRecord).count()==(0 if change=='record' else 1)
  assert db.query(AgentJob).count()==0

def test_root_receipt_failure_rolls_back_reservation_and_audit(handoff_world,monkeypatch):
 from sqlalchemy.exc import IntegrityError
 client,engine,actor_id,_=handoff_world;db=client.app.dependency_overrides[get_db]()
 def failed():raise IntegrityError('synthetic commit',{},Exception('synthetic'))
 monkeypatch.setattr(db,'commit',failed)
 result=admit(handoff_world);assert result['status']=='not_applied',result
 assert result['verification']['effect']=='none'
 with Session(engine) as fresh:assert fresh.query(TaskOperationRecord).count()==fresh.query(AuditLog).count()==fresh.query(AgentJob).count()==0


def test_personal_null_scope_admits_without_tenant_provisioning(handoff_world):
 from core.models import Canvas,CanvasAudit,AgentRegistry
 with Session(handoff_world[1]) as db:
  actor=db.get(User,handoff_world[2]);actor.workspace_id=None;actor.tenant_id=None
  canvas=db.get(Canvas,'own-canvas');canvas.workspace_id=None;canvas.tenant_id='default'
  db.get(CanvasAudit,'own-create').tenant_id='default'
  for identity in ['attach-own','handoff-own2']:
   agent=db.get(AgentRegistry,identity);agent.workspace_id=None;agent.tenant_id=None;agent.user_id=None
  db.commit()
 result=admit(handoff_world);assert result['status']=='verified',result
 with Session(handoff_world[1]) as db:
  assert db.query(TaskOperationRecord).count()==db.query(AuditLog).count()==1
  assert db.query(AgentJob).count()==0

@pytest.mark.parametrize('change',['actor','roster'])
def test_peer_change_before_claim_preserves_peer_without_reservation(handoff_world,monkeypatch,change):
 from core.models import AgentRegistry
 from services.canvas_context_service import CanvasContextService
 original=CanvasContextService._guard_context_write
 def changed_then_claim(service,*args,**kwargs):
  with Session(handoff_world[1]) as peer:
   if change=='actor':peer.get(User,handoff_world[2]).role='viewer'
   else:peer.get(AgentRegistry,'handoff-own2').configuration={'peer':'winner'}
   peer.commit()
  return original(service,*args,**kwargs)
 monkeypatch.setattr(CanvasContextService,'_guard_context_write',changed_then_claim)
 result=admit(handoff_world);assert result['status'] not in ('verified','already_applied'),result
 assert result['verification']['effect']=='none',result
 with Session(handoff_world[1]) as db:
  assert db.query(TaskOperationRecord).count()==db.query(AuditLog).count()==db.query(AgentJob).count()==0
  if change=='actor':assert db.get(User,handoff_world[2]).role=='viewer'
  else:assert db.get(AgentRegistry,'handoff-own2').configuration=={'peer':'winner'}


def test_spliced_original_metadata_is_refused_by_existing_receipt_seal(handoff_world):
 import json
 from core.canvas_coordination_execution import read_original_coordination
 first=admit(handoff_world);second=admit(handoff_world,operation_id='other-original')
 assert first['status']==second['status']=='verified'
 with Session(handoff_world[1]) as peer:
  original=peer.get(AuditLog,first['operation_id']);other=peer.get(AuditLog,second['operation_id']);one=json.loads(original.metadata_json);two=json.loads(other.metadata_json)
  one['extra']['record_id']=two['extra']['record_id'];one['result_digest']=two['result_digest'];original.metadata_json=json.dumps(one);peer.commit()
 client,engine,actor_id,_=handoff_world
 read=read_original_coordination(client.app.dependency_overrides[get_db](),user_id=actor_id,operation_id=first['operation_id'])
 assert read['status']=='committed_unverified',read
 with Session(engine) as db:assert db.query(TaskOperationRecord).count()==db.query(AuditLog).count()==2
