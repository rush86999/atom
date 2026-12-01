"""Real SQL/public boundary controls; notifications doubled, no execution."""
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from core.models import AgentRegistry,AgentHandoff,User
from core.database import get_db
from tests.test_canvas_coordination_scope_contract import coordination_world
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.fixture
def handoff_world(coordination_world,monkeypatch):
 client,engine,actor_id,events=coordination_world
 with Session(engine) as db:
  for identity,tenant,workspace in [('handoff-own2','t-a','ws-a'),('handoff-peer-from','t-b','ws-b'),('handoff-peer-to','t-b','ws-b')]:
   db.add(AgentRegistry(id=identity,name=identity,category='operations',module_path='test',class_name='Test',status='student',tenant_id=tenant,workspace_id=workspace))
  db.commit()
 async def broadcast(*args):events.append(args)
 monkeypatch.setattr('core.websockets.get_connection_manager',lambda:SimpleNamespace(broadcast_event=broadcast,AGENT_HANDOFF='handoff',AGENT_COORDINATION_RESPONSE='response',AGENT_ACTION_COMPLETE='complete'))
 return client,engine,actor_id,events

@pytest.mark.parametrize('foreign',[False,True])
def test_initiate_requires_scoped_target_agent(handoff_world,foreign):
 client,engine,_,events=handoff_world
 response=client.post('/api/agent-coordination/canvas/own-canvas/handoffs',params={'from_agent_id':'attach-own','to_agent_id':'attach-peer' if foreign else 'handoff-own2','reason':'Synthetic handoff'},json={'marker':'Synthetic context'})
 with Session(engine) as db:
  if foreign:
   assert response.status_code in (403,404),response.text
   assert db.query(AgentHandoff).count()==0
   assert events==[]
  else:
   assert response.status_code==200,response.text
   assert db.query(AgentHandoff).count()==1 and len(events)==1

@pytest.mark.parametrize('foreign',[False,True])
def test_complete_requires_current_canvas_and_handoff_scope(handoff_world,foreign):
 client,engine,_,events=handoff_world
 with Session(engine) as db:
  db.add(AgentHandoff(id='handoff-inbox',from_agent_id='handoff-peer-from' if foreign else 'attach-own',to_agent_id='handoff-peer-to' if foreign else 'handoff-own2',canvas_id='peer-canvas' if foreign else 'own-canvas',tenant_id='t-b' if foreign else 't-a',status='accepted',context={'source':'Synthetic prior context'}));db.commit()
 response=client.post('/api/agent-coordination/handoffs/handoff-inbox/complete',json={'result':'Synthetic result'})
 with Session(engine) as db:
  row=db.get(AgentHandoff,'handoff-inbox')
  if foreign:
   assert response.status_code in (403,404),response.text
   assert row.status=='accepted' and row.result is None and events==[]
  else:
   assert response.status_code==200,response.text
   assert row.status=='completed' and row.result=={'result':'Synthetic result'} and len(events)==1

def test_permission_grant_does_not_survive_current_role_loss(handoff_world,monkeypatch):
 from core.rbac_service import RBACService,Permission
 client,engine,actor_id,events=handoff_world
 with Session(engine) as db:
  db.add(AgentHandoff(id='handoff-inbox',from_agent_id='attach-own',to_agent_id='handoff-own2',canvas_id='own-canvas',tenant_id='t-a',status='accepted'));db.commit()
 original=RBACService.check_permission;changed=[]
 def grant_then_demote(user,permission):
  allowed=original(user,permission)
  if allowed and permission==Permission.AGENT_RUN and not changed:
   with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
   changed.append(True)
  return allowed
 monkeypatch.setattr(RBACService,'check_permission',staticmethod(grant_then_demote))
 response=client.post('/api/agent-coordination/handoffs/handoff-inbox/complete',json={'result':'Synthetic result'})
 with Session(engine) as db:
  assert db.get(User,actor_id).role=='viewer'
  assert response.status_code in (403,409),response.text
  assert db.get(AgentHandoff,'handoff-inbox').status=='accepted'
 assert events==[]


def seed_handoff(engine, *, status='pending', output_schema=None):
    with Session(engine) as db:
        db.add(AgentHandoff(id='handoff-inbox', from_agent_id='attach-own', to_agent_id='handoff-own2',
            canvas_id='own-canvas', tenant_id='t-a', status=status, context={'prior': 'Original'},
            output_schema=output_schema))
        db.commit()


def create(client, operation='create-original'):
    return client.post('/api/agent-coordination/canvas/own-canvas/handoffs',
        params={'from_agent_id':'attach-own','to_agent_id':'handoff-own2',
                'reason':'Synthetic handoff','operation_id':operation},json={'marker':'Original context'})


def transition(client, kind, operation='transition-original', result=None):
    params={'operation_id':operation}
    if kind in ('accept','reject'):params['agent_id']='handoff-own2'
    if kind=='reject':params['reason']='Synthetic rejection'
    return client.post('/api/agent-coordination/handoffs/handoff-inbox/'+kind,
        params=params,json=result if kind=='complete' else None)


def test_create_commits_one_receipt_and_replays_without_notification(handoff_world):
    from core.models import AuditLog
    client,engine,_,events=handoff_world
    first=create(client);assert first.status_code==200,first.text
    repeated=create(client);assert repeated.status_code==200,repeated.text
    a,b=first.json()['data'],repeated.json()['data']
    assert a['handoff_id']==b['handoff_id'] and b['verification']['status']=='already_applied'
    recovered=client.get('/api/agent-coordination/handoffs/operations/create/'+a['operation_id'])
    assert recovered.status_code==200,recovered.text
    with Session(engine) as db:
        assert db.query(AgentHandoff).count()==db.query(AuditLog).count()==1
    assert len(events)==1
    assert events[0][2]['context']=={'marker':'Original context'}
    assert events[0][2]['from_agent']['id']=='attach-own'


@pytest.mark.parametrize('kind',['accept','reject','complete'])
def test_transition_original_is_verified_and_not_repeated(handoff_world,kind):
    from core.models import AuditLog
    client,engine,_,events=handoff_world
    seed_handoff(engine,status='accepted' if kind=='complete' else 'pending')
    first=transition(client,kind,result={'total':10});assert first.status_code==200,first.text
    repeated=transition(client,kind,result={'total':10});assert repeated.status_code==200,repeated.text
    assert repeated.json()['data']['verification']['status']=='already_applied'
    # Recovery binds the original receipt, without requiring new mutation inputs.
    original=first.json()['data']['operation_id']
    recovered=client.get('/api/agent-coordination/handoffs/operations/'+kind+'/'+original)
    assert recovered.status_code==200,recovered.text
    assert recovered.json()['data']['operation_id']==original
    assert recovered.json()['data']['verification']['status']=='already_applied'
    with Session(engine) as db:assert db.query(AuditLog).count()==1
    assert len(events)==1


def test_terminal_winner_cannot_be_rejected_or_recompleted(handoff_world):
    from core.models import AuditLog
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted')
    first=transition(client,'complete',operation='winner',result={'total':10});assert first.status_code==200,first.text
    assert transition(client,'reject',operation='late-reject').status_code==409
    assert transition(client,'complete',operation='loser',result={'total':20}).status_code==409
    assert transition(client,'complete',operation='winner',result={'total':10}).status_code==200
    with Session(engine) as db:
        row=db.get(AgentHandoff,'handoff-inbox');assert row.status=='completed' and row.result=={'total':10}
        assert db.query(AuditLog).count()==1
    assert len(events)==1


@pytest.mark.parametrize('field',['context','output_schema'])
def test_peer_material_change_wins_exact_handoff_claim(handoff_world,monkeypatch,field):
    from core.models import AuditLog
    from sqlalchemy import update
    import core.canvas_handoff_write_service as service
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted')
    original=service._scope;changed=[];winner={'peer':'Winner'} if field=='context' else {'type':'object'}
    def scope_then_claim(*args,**kwargs):
        if kwargs.get('claim') and not changed:
            with Session(engine) as peer:peer.execute(update(AgentHandoff).where(AgentHandoff.id=='handoff-inbox').values(**{field:winner}));peer.commit()
            changed.append(True)
        return original(*args,**kwargs)
    monkeypatch.setattr(service,'_scope',scope_then_claim)
    response=transition(client,'complete',result={'total':10});assert response.status_code==409,response.text
    with Session(engine) as db:
        assert getattr(db.get(AgentHandoff,'handoff-inbox'),field)==winner
        assert db.get(AgentHandoff,'handoff-inbox').status=='accepted'
        assert db.query(AuditLog).count()==0
    assert events==[]


@pytest.mark.parametrize('flushed',[False,True])
def test_unrelated_caller_work_survives_refusal(handoff_world,flushed):
    from core.models import AuditLog
    client,engine,actor_id,events=handoff_world;seed_handoff(engine,status='accepted')
    db=client.app.dependency_overrides[get_db]();actor=db.get(User,actor_id);actor.first_name='Caller owned'
    if flushed:db.flush()
    response=transition(client,'complete',result={'total':10});assert response.status_code==409,response.text
    assert actor.first_name=='Caller owned'
    with Session(engine) as fresh:
        assert fresh.get(User,actor_id).first_name=='Ada'
        assert fresh.get(AgentHandoff,'handoff-inbox').status=='accepted'
        assert fresh.query(AuditLog).count()==0
    db.commit()
    with Session(engine) as fresh:assert fresh.get(User,actor_id).first_name=='Caller owned'
    assert events==[]


def test_declared_completion_schema_has_valid_and_invalid_twins(handoff_world,caplog):
    from core.models import AuditLog
    client,engine,_,events=handoff_world
    seed_handoff(engine,status='accepted',output_schema={'type':'object','required':['total'],'properties':{'total':{'type':'number'}}})
    response=transition(client,'complete',result={'missing':'private-result-marker'});assert response.status_code==422,response.text
    with Session(engine) as db:assert db.get(AgentHandoff,'handoff-inbox').status=='accepted' and db.query(AuditLog).count()==0
    assert events==[] and 'private-result-marker' not in caplog.text
    good=transition(client,'complete',result={'total':10});assert good.status_code==200,good.text
    assert len(events)==1


@pytest.mark.parametrize('physical',['SQL_NULL','JSON_NULL','EMPTY_OBJECT'])
def test_nullable_context_material_is_preserved(handoff_world,physical):
    client,engine,_,_=handoff_world;seed_handoff(engine,status='accepted')
    value={'SQL_NULL':None,'JSON_NULL':'null','EMPTY_OBJECT':'{}'}[physical]
    with engine.begin() as connection:connection.exec_driver_sql('UPDATE agent_handoffs SET context=? WHERE id=?',(value,'handoff-inbox'))
    response=transition(client,'complete',result={'total':10});assert response.status_code==200,response.text
    with engine.connect() as connection:assert connection.exec_driver_sql('SELECT context FROM agent_handoffs WHERE id=?',('handoff-inbox',)).scalar()==value


def test_confirmed_rollback_has_no_target_or_receipt_effect(handoff_world,monkeypatch):
    from core.models import AuditLog
    from sqlalchemy.exc import IntegrityError
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted')
    db=client.app.dependency_overrides[get_db]()
    def rejected_commit():raise IntegrityError('synthetic rollback',{},Exception('private rollback marker'))
    monkeypatch.setattr(db,'commit',rejected_commit)
    response=transition(client,'complete',result={'total':10});assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none' and 'private rollback marker' not in response.text
    with Session(engine) as fresh:
        assert fresh.get(AgentHandoff,'handoff-inbox').status=='accepted' and fresh.query(AuditLog).count()==0
    assert events==[]


def test_lost_commit_confirmation_recovers_original_without_repeating(handoff_world,monkeypatch):
    from core.models import AuditLog
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted')
    db=client.app.dependency_overrides[get_db]();original=db.commit
    def lost_confirmation():original();raise RuntimeError('private lost marker')
    monkeypatch.setattr(db,'commit',lost_confirmation)
    response=transition(client,'complete',result={'total':10});assert response.status_code==503,response.text
    detail=response.json()['detail'];assert detail['verification']['effect']=='unknown' and detail['verification']['replay']=='do_not_repeat'
    assert 'private lost marker' not in response.text
    recovered=client.get('/api/agent-coordination/handoffs/operations/complete/'+detail['operation_id'])
    assert recovered.status_code==200,recovered.text
    with Session(engine) as fresh:
        assert fresh.get(AgentHandoff,'handoff-inbox').status=='completed' and fresh.query(AuditLog).count()==1
    assert events==[]


def test_audit_readback_failure_stays_committed_unverified(handoff_world,monkeypatch):
    from core.models import AuditLog
    import core.agent_decision_write_service as decisions
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted')
    monkeypatch.setattr(decisions,'_verify_audit',lambda *args,**kwargs:{'status':'unavailable'})
    response=transition(client,'complete',result={'total':10});assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:assert fresh.get(AgentHandoff,'handoff-inbox').status=='completed' and fresh.query(AuditLog).count()==1
    assert events==[]


def test_later_actor_refusal_keeps_original_receipt_identity(handoff_world):
    from core.models import AuditLog
    client,engine,actor_id,events=handoff_world;seed_handoff(engine,status='accepted')
    first=transition(client,'complete',result={'total':10});assert first.status_code==200,first.text
    with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
    response=transition(client,'complete',result={'total':10});assert response.status_code==403,response.text
    detail=response.json()['detail'];assert detail['operation_id']==first.json()['data']['operation_id']
    assert detail['verification']['effect']=='unknown' and detail['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
    assert len(events)==1


@pytest.mark.asyncio
async def test_direct_protocol_requires_a_current_principal(handoff_world):
    from core.agent_coordination import AgentHandoffProtocol
    from core.canvas_handoff_write_service import HandoffDecisionError
    from core.models import AuditLog
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted')
    db=client.app.dependency_overrides[get_db]()
    with pytest.raises(HandoffDecisionError):await AgentHandoffProtocol(db).complete_handoff('handoff-inbox',{'total':10},'t-a')
    with Session(engine) as fresh:assert fresh.get(AgentHandoff,'handoff-inbox').status=='accepted' and fresh.query(AuditLog).count()==0
    assert events==[]


@pytest.mark.asyncio
@pytest.mark.parametrize('foreign',[False,True])
async def test_websocket_adapter_uses_the_same_scoped_original(handoff_world,foreign):
    from core.agent_coordination import handle_agent_handoff
    from core.models import AuditLog
    client,engine,actor_id,events=handoff_world;db=client.app.dependency_overrides[get_db]()
    actor=db.get(User,actor_id);payload={'from_agent':'attach-own','to_agent':'attach-peer' if foreign else 'handoff-own2',
        'canvas_id':'own-canvas','context':{'marker':'Original'},'operation_id':'ws-original'}
    for _ in range(2):await handle_agent_handoff('synthetic-room',payload,actor,'t-a',db)
    with Session(engine) as fresh:
        assert fresh.query(AgentHandoff).count()==fresh.query(AuditLog).count()==(0 if foreign else 1)
    assert len(events)==(0 if foreign else 1)


def test_read_refuses_foreign_canvas_and_filters_foreign_agents(handoff_world):
    from core.models import Canvas,CanvasAudit
    client,engine,_,_=handoff_world
    with Session(engine) as db:
        db.add_all([Canvas(id='same-account-peer',tenant_id='t-a',workspace_id='ws-b',created_by='u-admin-b',name='Peer',canvas_type='document',status='active',content={}),
            CanvasAudit(id='same-account-peer-created',canvas_id='same-account-peer',tenant_id='t-a',user_id='u-admin-b',canvas_type='document',action_type='create',details_json={'content':{}})])
        db.add(AgentHandoff(id='private-peer-handoff',from_agent_id='attach-peer',to_agent_id='attach-peer',canvas_id='same-account-peer',tenant_id='t-a',status='pending',reason='Private peer reason'))
        db.add(AgentHandoff(id='legacy-foreign-agent',from_agent_id='attach-own',to_agent_id='attach-peer',canvas_id='own-canvas',tenant_id='t-a',status='pending',reason='Foreign agent reason'))
        db.commit()
    response=client.get('/api/agent-coordination/canvas/same-account-peer/handoffs')
    assert response.status_code in (403,404),response.text
    assert 'Private peer reason' not in response.text
    own=client.get('/api/agent-coordination/canvas/own-canvas/handoffs')
    assert own.status_code==200 and own.json()['data']==[],own.text


@pytest.mark.parametrize('raw_tenant',[None,'default'])
def test_personal_principal_can_handoff_shared_legacy_agents(handoff_world,raw_tenant):
    from core.models import Canvas,CanvasAudit,AuditLog
    client,engine,actor_id,events=handoff_world
    with Session(engine) as db:
        actor=db.get(User,actor_id);actor.tenant_id=raw_tenant;actor.workspace_id=None
        canvas=db.get(Canvas,'own-canvas');canvas.tenant_id='default';canvas.workspace_id=None
        db.get(CanvasAudit,'own-create').tenant_id='default'
        for identity in ['attach-own','handoff-own2']:
            agent=db.get(AgentRegistry,identity);agent.tenant_id=None;agent.workspace_id=None;agent.user_id=None
        db.commit()
    response=create(client);assert response.status_code==200,response.text
    with Session(engine) as db:assert db.query(AgentHandoff).count()==db.query(AuditLog).count()==1
    assert len(events)==1


def test_tampered_receipt_cannot_certify_original_result(handoff_world):
    import json
    from core.models import AuditLog
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted')
    first=transition(client,'complete',result={'total':10});assert first.status_code==200,first.text
    with Session(engine) as peer:
        audit=peer.query(AuditLog).one();metadata=json.loads(audit.metadata_json)
        metadata['result_status']='accepted';audit.metadata_json=json.dumps(metadata);peer.commit()
    response=transition(client,'complete',result={'total':10});assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as db:assert db.get(AgentHandoff,'handoff-inbox').result=={'total':10} and db.query(AuditLog).count()==1
    assert len(events)==1


def test_role_loss_between_replay_check_and_response_cannot_certify(handoff_world,monkeypatch):
 from core.models import AuditLog
 import core.canvas_handoff_write_service as service
 client,engine,actor_id,events=handoff_world;seed_handoff(engine,status='accepted')
 first=transition(client,'complete',result={'total':10});assert first.status_code==200,first.text
 original=service._result_material;calls=[]
 def material_then_revoke(*args,**kwargs):
  calls.append(True)
  if len(calls)==2:
   with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
  return original(*args,**kwargs)
 monkeypatch.setattr(service,'_result_material',material_then_revoke)
 response=transition(client,'complete',result={'total':10})
 with Session(engine) as fresh:
  assert fresh.get(User,actor_id).role=='viewer' and fresh.query(AuditLog).count()==1
 assert response.status_code==503,response.text
 assert len(events)==1


def test_missing_schema_engine_cannot_certify_wrong_typed_completion(handoff_world,monkeypatch):
 import sys
 from core.models import AuditLog
 client,engine,_,events=handoff_world
 seed_handoff(engine,status='accepted',output_schema={'type':'object','required':['total'],'properties':{'total':{'type':'number'}}})
 monkeypatch.setitem(sys.modules,'jsonschema',None)
 response=transition(client,'complete',result={'total':'not-a-number'})
 assert response.status_code==503,response.text
 with Session(engine) as fresh:
  assert fresh.get(AgentHandoff,'handoff-inbox').status=='accepted' and fresh.query(AuditLog).count()==0
 assert events==[]


def test_unsupported_schema_value_does_not_become_no_schema(handoff_world):
    from core.models import AuditLog
    client,engine,_,events=handoff_world;seed_handoff(engine,status='accepted',output_schema=False)
    response=transition(client,'complete',result={'total':10});assert response.status_code==422,response.text
    with Session(engine) as db:assert db.get(AgentHandoff,'handoff-inbox').status=='accepted' and db.query(AuditLog).count()==0
    assert events==[]


def test_recovery_requires_available_declared_schema_validation(handoff_world,monkeypatch):
    import sys
    from core.models import AuditLog
    client,engine,_,events=handoff_world
    seed_handoff(engine,status='accepted',output_schema={'type':'object','required':['total'],'properties':{'total':{'type':'number'}}})
    first=transition(client,'complete',result={'total':10});assert first.status_code==200,first.text
    monkeypatch.setitem(sys.modules,'jsonschema',None)
    response=client.get('/api/agent-coordination/handoffs/operations/complete/'+first.json()['data']['operation_id'])
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as db:assert db.get(AgentHandoff,'handoff-inbox').result=={'total':10} and db.query(AuditLog).count()==1
    assert len(events)==1


@pytest.mark.asyncio
async def test_missing_input_schema_engine_refuses_before_create(handoff_world,monkeypatch):
    import sys
    from core.models import AuditLog
    from core.agent_coordination import AgentHandoffProtocol
    from core.canvas_handoff_write_service import HandoffDecisionError
    client,engine,actor_id,events=handoff_world;db=client.app.dependency_overrides[get_db]()
    monkeypatch.setitem(sys.modules,'jsonschema',None)
    with pytest.raises(HandoffDecisionError) as caught:
        await AgentHandoffProtocol(db).initiate_handoff('attach-own','handoff-own2','own-canvas','t-a',
            {'total':'not-a-number'},'Synthetic input',initiated_by=actor_id,
            input_schema={'type':'object','required':['total'],'properties':{'total':{'type':'number'}}})
    assert caught.value.decision['http_status']==503
    assert caught.value.decision['verification']['effect']=='none'
    with Session(engine) as fresh:assert fresh.query(AgentHandoff).count()==fresh.query(AuditLog).count()==0
    assert events==[]
