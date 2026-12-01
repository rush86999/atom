"""Public Canvas attach must receipt its presence/context/audit as one decision."""
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from core.models import AgentRegistry,AgentCanvasPresence,CanvasContext,CanvasAudit,AuditLog,User
from core.database import get_db
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.fixture
def attach_world(context_world,monkeypatch):
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    db.add_all([AgentRegistry(id='attach-own',name='Own hire',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a'),
        AgentRegistry(id='attach-peer',name='Peer hire',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-b')]);db.commit()
    events=[]
    async def broadcast(*args):events.append(args)
    monkeypatch.setattr('core.websockets.get_connection_manager',lambda:SimpleNamespace(broadcast_event=broadcast,AGENT_JOIN_CANVAS='join'))
    return client,engine,actor_id,events


def request(client,agent='attach-own',operation='attach-original'):
    return client.post('/api/canvas/own-canvas/agents',json={'agent_id':agent,'operation_id':operation,'role':'collaborator'})


def test_valid_owned_attachment_retains_ordinary_response(attach_world):
    client,engine,_,events=attach_world;response=request(client)
    assert response.status_code==200,response.text
    body=response.json();assert body['success'] and body['agent_id']=='attach-own' and body['join_status']=='joined'
    assert any(a['agent_id']=='attach-own' for a in body['agents'])
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).count()==1
        assert fresh.get(CanvasContext,'own-context').agent_id=='attach-own'
    assert len(events)==1


def test_inactive_current_actor_cannot_attach(attach_world):
    client,engine,actor_id,events=attach_world
    with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
    response=request(client)
    assert response.status_code==403,response.text
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).count()==0
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.query(CanvasAudit).filter(CanvasAudit.action_type=='agent_attached').count()==0
    assert events==[]


def test_foreign_workspace_hire_cannot_be_attached(attach_world):
    client,engine,_,events=attach_world;response=request(client,agent='attach-peer')
    assert response.status_code==404,response.text
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).count()==0
        assert fresh.get(CanvasContext,'own-context').agent_id is None
    assert events==[]


def test_presence_context_audit_and_receipt_commit_once(attach_world):
    from sqlalchemy import event
    client,engine,_,events=attach_world;db=client.app.dependency_overrides[get_db]();snapshots=[]
    def committed(session):
        with Session(engine) as fresh:
            snapshots.append((fresh.query(AgentCanvasPresence).count(),fresh.get(CanvasContext,'own-context').agent_id,
                fresh.query(CanvasAudit).filter(CanvasAudit.action_type=='agent_attached').count(),
                fresh.query(AuditLog).filter(AuditLog.action=='canvas_agent_attached').count()))
    event.listen(db,'after_commit',committed)
    try:response=request(client)
    finally:event.remove(db,'after_commit',committed)
    assert response.status_code==200,response.text
    assert snapshots==[(1,'attach-own',1,1)],snapshots
    assert len(events)==1


def test_original_attachment_replay_never_rejoins_or_announces(attach_world):
    client,engine,_,events=attach_world
    first=request(client);second=request(client)
    assert first.status_code==second.status_code==200,(first.text,second.text)
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).count()==1
        assert fresh.query(CanvasAudit).filter(CanvasAudit.action_type=='agent_attached').count()==1
        assert fresh.query(AuditLog).filter(AuditLog.action=='canvas_agent_attached').count()==1
    assert len(events)==1
    assert first.json()['operation_id']==second.json()['operation_id']

@pytest.mark.parametrize('absent',[False,True])
def test_changed_canvas_source_cannot_be_adopted_after_context_read(attach_world,monkeypatch,absent):
    from core.models import Canvas
    from services.canvas_context_service import CanvasContextService
    client,engine,_,events=attach_world;db=client.app.dependency_overrides[get_db]()
    if absent:db.delete(db.get(CanvasContext,'own-context'));db.commit()
    original=CanvasContextService.get_context;changed=[]
    def read_then_peer(self,*args,**kwargs):
        result=original(self,*args,**kwargs)
        if not changed:
            with Session(engine) as peer:peer.get(Canvas,'own-canvas').content={'peer':'winner'};peer.commit()
            changed.append(True)
        return result
    monkeypatch.setattr(CanvasContextService,'get_context',read_then_peer)
    response=request(client)
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:
        assert fresh.get(Canvas,'own-canvas').content=={'peer':'winner'}
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==0
        context=fresh.get(CanvasContext,'own-context')
        assert (context is None) if absent else context.agent_id is None
    assert events==[]


def test_role_change_after_receipt_preparation_rolls_back_attachment(attach_world,monkeypatch):
    import core.agent_decision_write_service as decisions
    client,engine,actor_id,events=attach_world
    original=decisions._resolve_actor;changed=[]
    def resolve_then_demote(*args,**kwargs):
        actor=original(*args,**kwargs)
        if not changed:
            with Session(engine) as peer:peer.get(User,actor_id).role='member';peer.commit()
            changed.append(True)
        return actor
    monkeypatch.setattr(decisions,'_resolve_actor',resolve_then_demote)
    response=request(client)
    assert response.status_code==409,response.text
    with Session(engine) as fresh:
        assert fresh.get(User,actor_id).role=='member'
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==0
    assert events==[]


def test_confirmed_rollback_does_not_announce_or_leave_any_attachment(attach_world,monkeypatch):
    from sqlalchemy.exc import IntegrityError
    client,engine,_,events=attach_world;db=client.app.dependency_overrides[get_db]()
    def fail():raise IntegrityError('controlled commit',{},Exception('controlled'))
    monkeypatch.setattr(db,'commit',fail)
    response=request(client)
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==0
        assert fresh.query(CanvasAudit).filter(CanvasAudit.action_type=='agent_attached').count()==0
    assert events==[]


def test_lost_confirmation_recovers_original_without_announcing_twice(attach_world,monkeypatch):
    client,engine,_,events=attach_world;db=client.app.dependency_overrides[get_db]();commit=db.commit
    def lose():commit();raise RuntimeError('private confirmation marker')
    monkeypatch.setattr(db,'commit',lose)
    response=request(client)
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='unknown'
    assert 'private confirmation marker' not in response.text
    assert events==[]
    operation=response.json()['detail']['operation_id'];monkeypatch.setattr(db,'commit',commit)
    recovered=client.get('/api/canvas/own-canvas/agents/operations/'+operation)
    repeated=request(client)
    assert recovered.status_code==repeated.status_code==200,(recovered.text,repeated.text)
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id=='attach-own'
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==1
        assert fresh.query(CanvasAudit).filter(CanvasAudit.action_type=='agent_attached').count()==1
    assert events==[]


def test_postcommit_audit_readback_failure_is_committed_and_unannounced(attach_world,monkeypatch):
    import core.agent_decision_write_service as decisions
    client,engine,_,events=attach_world
    monkeypatch.setattr(decisions,'_verify_audit',lambda *a,**k:{'status':'unavailable'})
    response=request(client)
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id=='attach-own'
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==1
    assert events==[]


def test_peer_departure_refutes_replay_without_resurrecting_presence(attach_world):
    client,engine,_,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    with Session(engine) as peer:peer.query(AgentCanvasPresence).one().status='left';peer.commit()
    response=request(client)
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).one().status=='left'
        assert fresh.query(AuditLog).count()==1
    assert len(events)==1


def test_changed_role_is_not_the_same_original_attachment(attach_world):
    client,engine,_,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    changed=client.post('/api/canvas/own-canvas/agents',json={'agent_id':'attach-own','role':'reviewer','operation_id':'attach-original'})
    assert changed.status_code==409,changed.text
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).one().role=='collaborator'
        assert fresh.query(AuditLog).count()==1
    assert len(events)==1


def test_agent_scope_change_wins_the_exact_attachment_claim(attach_world,monkeypatch):
    import core.agent_access as access
    client,engine,_,events=attach_world;original=access.scoped_agent_for_scope;changed=[]
    def resolve_then_move(*args,**kwargs):
        result=original(*args,**kwargs)
        if result is not None and not changed:
            with Session(engine) as peer:peer.get(AgentRegistry,'attach-own').workspace_id='ws-b';peer.commit()
            changed.append(True)
        return result
    monkeypatch.setattr(access,'scoped_agent_for_scope',resolve_then_move)
    response=request(client)
    assert response.status_code==409,response.text
    with Session(engine) as fresh:
        assert fresh.get(AgentRegistry,'attach-own').workspace_id=='ws-b'
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==0
    assert events==[]


def test_lost_target_readback_is_committed_and_unannounced(attach_world,monkeypatch):
    import services.canvas_context_service as context_service
    client,engine,_,events=attach_world;original=context_service._attachment_result_material;reads=[]
    def lost(*args,**kwargs):
        reads.append(True)
        return original(*args,**kwargs) if len(reads)==1 else None
    monkeypatch.setattr(context_service,'_attachment_result_material',lost)
    response=request(client)
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id=='attach-own'
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==1
    assert events==[]


def test_recovery_of_missing_original_never_starts_an_attachment(attach_world):
    client,engine,_,events=attach_world
    response=client.get('/api/canvas/own-canvas/agents/operations/missing-original')
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='unknown'
    assert response.json()['detail']['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==0
    assert events==[]


def test_changed_receipt_cannot_certify_or_reannounce_attachment(attach_world):
    import json
    client,engine,_,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    operation=first.json()['operation_id']
    with Session(engine) as peer:
        row=peer.get(AuditLog,operation);material=json.loads(row.metadata_json)
        material['extra']['locator']['presence_id']='forged-presence';row.metadata_json=json.dumps(material);peer.commit()
    recovered=client.get('/api/canvas/own-canvas/agents/operations/'+operation)
    assert recovered.status_code==503,recovered.text
    assert len(events)==1
    with Session(engine) as fresh:assert fresh.query(AgentCanvasPresence).count()==1

@pytest.mark.parametrize('flushed',[False,True])
def test_attachment_refusal_preserves_caller_sql(attach_world,flushed):
    client,engine,actor_id,events=attach_world;db=client.app.dependency_overrides[get_db]()
    db.get(User,actor_id).first_name='Caller attachment work'
    if flushed:db.flush()
    response=request(client)
    assert response.status_code==409,response.text
    assert db.get(User,actor_id).first_name=='Caller attachment work'
    with Session(engine) as fresh:assert fresh.get(User,actor_id).first_name=='Ada'
    db.commit()
    with Session(engine) as fresh:
        assert fresh.get(User,actor_id).first_name=='Caller attachment work'
        assert fresh.query(AgentCanvasPresence).count()==0
    assert events==[]


def test_shared_personal_agent_uses_existing_reader_scope(attach_world):
    client,engine,_,events=attach_world
    with Session(engine) as setup:
        setup.add(AgentRegistry(id='attach-shared',name='Shared hire',category='operations',module_path='test',class_name='Test',status='student',tenant_id=None,workspace_id=None));setup.commit()
    response=request(client,agent='attach-shared')
    assert response.status_code==200,response.text
    assert any(row['agent_id']=='attach-shared' for row in response.json()['agents'])
    assert len(events)==1


def test_new_operation_on_existing_presence_preserves_ordinary_no_rejoin(attach_world):
    client,engine,_,events=attach_world
    first=request(client);second=request(client,operation='second-intent')
    assert first.status_code==second.status_code==200,(first.text,second.text)
    assert second.json()['join_status']=='already_present'
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).count()==1
        assert fresh.query(AuditLog).count()==2
    assert len(events)==1


def test_ambiguous_legacy_presence_refuses_without_collapsing_peer_rows(attach_world):
    client,engine,_,events=attach_world
    with Session(engine) as setup:
        setup.add_all([AgentCanvasPresence(id=key,agent_id='attach-own',canvas_id='own-canvas',tenant_id='t-a',status='active',role='collaborator') for key in ['peer-presence-a','peer-presence-b']]);setup.commit()
    response=request(client)
    assert response.status_code==409,response.text
    with Session(engine) as fresh:
        assert {p.id for p in fresh.query(AgentCanvasPresence).all()}=={'peer-presence-a','peer-presence-b'}
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.query(AuditLog).count()==0
    assert events==[]


def test_nullable_canvas_workspace_receipt_preserves_exact_raw_target(attach_world):
    import json
    from core.models import Canvas
    client,engine,_,events=attach_world
    with Session(engine) as setup:setup.get(Canvas,'own-canvas').workspace_id=None;setup.commit()
    response=request(client)
    assert response.status_code==200,response.text
    with Session(engine) as fresh:
        receipt=fresh.get(AuditLog,response.json()['operation_id']);metadata=json.loads(receipt.metadata_json)
        assert metadata['target_workspace_id'] is None,metadata['target_workspace_id']
        assert metadata['extra']['actor_workspace_id']=='ws-a'
    assert len(events)==1


def test_expected_actor_mismatch_refuses_before_any_attachment(attach_world):
    client,engine,_,events=attach_world
    operation='agent:canvas-attach:viewer-mismatch'
    response=client.post('/api/canvas/own-canvas/agents',json={'agent_id':'attach-own','operation_id':operation,'expected_actor_id':'another-viewer'})
    assert response.status_code==403,response.text
    assert response.json()['detail']['operation_id']==operation
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==0
    assert events==[]


def test_reply_and_recovery_bind_exact_actor_without_allowing_hint_override(attach_world):
    client,engine,actor_id,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    body=first.json();assert body['actor_id']==actor_id
    denied=client.get('/api/canvas/own-canvas/agents/operations/'+body['operation_id'],params={'expected_actor_id':'another-viewer'})
    assert denied.status_code==403,denied.text
    recovered=client.get('/api/canvas/own-canvas/agents/operations/'+body['operation_id'],params={'expected_actor_id':actor_id})
    assert recovered.status_code==200,recovered.text
    assert recovered.json()['actor_id']==actor_id
    with Session(engine) as fresh:assert fresh.query(AgentCanvasPresence).count()==fresh.query(AuditLog).count()==1
    assert len(events)==1


def test_bound_original_conflict_cannot_be_mistaken_for_unused_intent(attach_world):
    client,engine,_,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    changed=client.post('/api/canvas/own-canvas/agents',json={'agent_id':'attach-own','role':'reviewer','operation_id':'attach-original'})
    assert changed.status_code==409,changed.text
    assert changed.json()['detail']['operation_id']==first.json()['operation_id']
    assert changed.json()['detail']['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
    assert len(events)==1


def test_pre_effect_refusal_keeps_original_identity_for_ui(attach_world):
    client,engine,_,events=attach_world
    operation='agent:canvas-attach:foreign-ui'
    response=request(client,agent='attach-peer',operation=operation)
    assert response.status_code==404,response.text
    assert response.json()['detail']['operation_id']==operation
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==0
    assert events==[]


def test_recovery_proves_requested_role_without_repeating_attachment(attach_world):
    client,engine,_,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    assert first.json()['requested_role']=='collaborator'
    url='/api/canvas/own-canvas/agents/operations/'+first.json()['operation_id']
    wrong=client.get(url,params={'expected_role':'reviewer'})
    assert wrong.status_code==409,wrong.text
    assert wrong.json()['detail']['verification']['replay']=='do_not_repeat'
    recovered=client.get(url,params={'expected_role':'collaborator'})
    assert recovered.status_code==200,recovered.text
    assert recovered.json()['requested_role']=='collaborator'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
    assert len(events)==1


@pytest.mark.parametrize('change',[{'is_active':False},{'status':'suspended'}])
def test_original_receipt_survives_later_actor_refusal(attach_world,change):
    client,engine,user_id,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    with Session(engine) as peer:
        actor=peer.get(User,user_id)
        for name,value in change.items():setattr(actor,name,value)
        peer.commit()
    replay=request(client);assert replay.status_code==403,replay.text
    detail=replay.json()['detail']
    assert detail['operation_id']==first.json()['operation_id']
    assert detail['verification']['effect']=='unknown'
    assert detail['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
    assert len(events)==1
    with Session(engine) as peer:
        actor=peer.get(User,user_id);actor.is_active=True;actor.status='active';peer.commit()
    recovered=client.get('/api/canvas/own-canvas/agents/operations/'+first.json()['operation_id'],
        params={'expected_actor_id':user_id,'expected_role':'collaborator'})
    assert recovered.status_code==200,recovered.text
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
    assert len(events)==1


def test_initial_actor_refusal_without_receipt_remains_no_effect(attach_world):
    client,engine,user_id,events=attach_world
    with Session(engine) as peer:
        peer.get(User,user_id).is_active=False;peer.commit()
    response=request(client);assert response.status_code==403,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==0
    assert events==[]


def test_authority_refusal_does_not_inspect_another_actors_receipt(attach_world):
    from core.auth import get_current_user
    client,engine,user_id,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    with Session(engine) as peer:
        other=peer.query(User).filter(User.id!=user_id).first()
        other_id=str(other.id);other.is_active=False;peer.commit()
    client.app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id=other_id)
    response=request(client);assert response.status_code==403,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    assert response.json()['detail']['verification'].get('replay')!='do_not_repeat'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
    assert len(events)==1


def test_unavailable_original_receipt_lookup_is_not_a_no_effect_proof(attach_world,monkeypatch):
    import core.agent_decision_write_service as decisions
    client,engine,_,events=attach_world
    first=request(client);assert first.status_code==200,first.text
    def unavailable(*args,**kwargs):raise RuntimeError('private receipt read marker')
    monkeypatch.setattr(decisions,'_fresh_session',unavailable)
    response=request(client);assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='unknown'
    assert response.json()['detail']['verification']['replay']=='do_not_repeat'
    assert 'private receipt read marker' not in response.text
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
    assert len(events)==1
