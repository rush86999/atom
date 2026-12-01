from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
from core.models import CanvasContext,AuditLog
from sqlalchemy.orm import Session

def test_original_state_operation_cannot_overwrite_peer(context_world):
    client,engine,_=context_world
    body={'operation_id':'state-original','state_update':{'value':'First'}}
    first=client.put('/api/canvas/own-canvas/context/state',json=body)
    assert first.status_code==200,first.text
    with Session(engine) as peer:
        row=peer.get(CanvasContext,'own-context');row.current_state={'value':'Peer winner'};peer.commit()
    replay=client.put('/api/canvas/own-canvas/context/state',json=body)
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'Peer winner'},replay.text

def test_original_state_operation_has_one_receipt(context_world):
    client,engine,_=context_world
    body={'operation_id':'state-receipt','state_update':{'value':'First'}}
    first=client.put('/api/canvas/own-canvas/context/state',json=body)
    again=client.put('/api/canvas/own-canvas/context/state',json=body)
    assert first.status_code==again.status_code==200
    with Session(engine) as fresh:
        assert fresh.query(AuditLog).count()==1
    assert first.json()['data']['operation_id']==again.json()['data']['operation_id']


def body(value="First"):
    return {"operation_id":"state-contract", "state_update":{"value":value}}

def recover(client, operation):
    return client.get("/api/canvas/own-canvas/context/operations/state/"+operation)

def test_matching_state_replay_and_read_only_recovery(context_world):
    client,engine,_=context_world
    first=client.put('/api/canvas/own-canvas/context/state',json=body())
    operation=first.json()['data']['operation_id']
    for response in [client.put('/api/canvas/own-canvas/context/state',json=body()),recover(client,operation)]:
        assert response.status_code==200,response.text
        assert response.json()['data']['operation_id']==operation
        assert response.json()['data']['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1

def test_changed_state_material_same_identity_is_refused(context_world):
    client,engine,_=context_world
    assert client.put('/api/canvas/own-canvas/context/state',json=body()).status_code==200
    response=client.put('/api/canvas/own-canvas/context/state',json=body('Changed'))
    assert response.status_code==409,response.text
    with Session(engine) as fresh:assert fresh.get(CanvasContext,'own-context').current_state=={'value':'First'}

def test_state_commit_rollback_is_none(context_world,monkeypatch):
    from core.database import get_db
    from sqlalchemy.exc import IntegrityError
    client,engine,_=context_world;db=client.app.dependency_overrides[get_db]()
    def fail():raise IntegrityError('controlled',{},Exception('private marker'))
    monkeypatch.setattr(db,'commit',fail)
    response=client.put('/api/canvas/own-canvas/context/state',json=body())
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    assert 'private marker' not in response.text
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'Original'}
        assert fresh.query(AuditLog).count()==0

def test_lost_state_confirmation_recovers_original(context_world,monkeypatch):
    from core.database import get_db
    client,engine,_=context_world;db=client.app.dependency_overrides[get_db]();commit=db.commit
    def lost():commit();raise RuntimeError('private marker')
    monkeypatch.setattr(db,'commit',lost)
    response=client.put('/api/canvas/own-canvas/context/state',json=body())
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='unknown'
    assert 'private marker' not in response.text
    monkeypatch.setattr(db,'commit',commit)
    response=recover(client,response.json()['detail']['operation_id'])
    assert response.status_code==200,response.text
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1

def test_state_readback_failure_is_committed(context_world,monkeypatch):
    import core.agent_decision_write_service as decisions
    client,engine,_=context_world
    monkeypatch.setattr(decisions,'_verify_audit',lambda *a,**k:{'status':'unavailable'})
    response=client.put('/api/canvas/own-canvas/context/state',json=body())
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'First'}
        assert fresh.query(AuditLog).count()==1

def test_state_recovery_does_not_create_operation(context_world):
    client,engine,_=context_world
    response=recover(client,'never-created')
    assert response.status_code==503,response.text
    with Session(engine) as fresh:
        assert fresh.query(AuditLog).count()==0
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'Original'}
