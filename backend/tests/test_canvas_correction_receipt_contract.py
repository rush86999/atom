"""Original-only manual correction recovery; real public handlers and scratch SQL."""
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
from sqlalchemy.orm import Session
from core.models import CanvasContext,AuditLog


def payload(operation='receipt-twin'):
    return {'operation_id':operation,'original_action':{'content':'Original'},'corrected_action':{'content':'Corrected'},'context_info':'Manual correction'}


def test_same_operation_correction_is_original_only(context_world):
    client,engine,_=context_world
    first=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    second=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    assert first.status_code==second.status_code==200,(first.text,second.text)
    with Session(engine) as fresh:
        assert len(fresh.get(CanvasContext,'own-context').user_corrections)==1
        assert fresh.query(AuditLog).filter(AuditLog.action=='canvas_context_corrected').count()==1
    assert first.json()['data']['operation_id']==second.json()['data']['operation_id']
    assert second.json()['data']['verification']['replay']=='do_not_repeat'


def test_same_operation_changed_correction_refused(context_world):
    client,engine,_=context_world
    first=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    changed=payload();changed['corrected_action']={'content':'Different teaching'}
    second=client.post('/api/canvas/own-canvas/context/correction',json=changed)
    assert first.status_code==200,first.text
    assert second.status_code==409,second.text
    with Session(engine) as fresh:
        assert len(fresh.get(CanvasContext,'own-context').user_corrections)==1


def recovery(client,operation):
    return client.get('/api/canvas/own-canvas/context/corrections/operations/'+operation)


def test_read_only_recovery_never_reteaches(context_world):
    client,engine,_=context_world
    first=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    operation=first.json()['data']['operation_id']
    for _ in range(2):
        response=recovery(client,operation)
        assert response.status_code==200,response.text
        assert response.json()['data']['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:
        assert len(fresh.get(CanvasContext,'own-context').user_corrections)==1
        assert fresh.query(AuditLog).count()==1


def test_confirmed_commit_rollback_has_no_teaching_or_receipt(context_world,monkeypatch):
    from core.database import get_db
    from sqlalchemy.exc import IntegrityError
    from core.models import IncidentEval,Playbook
    client,engine,_=context_world;db=client.app.dependency_overrides[get_db]()
    def fail():raise IntegrityError('controlled commit',{},Exception('controlled'))
    monkeypatch.setattr(db,'commit',fail)
    response=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').user_corrections==[]
        assert fresh.query(AuditLog).count()==fresh.query(IncidentEval).count()==fresh.query(Playbook).count()==0


def test_lost_commit_confirmation_recovers_only_original(context_world,monkeypatch):
    from core.database import get_db
    client,engine,_=context_world;db=client.app.dependency_overrides[get_db]();commit=db.commit
    def lost():commit();raise RuntimeError('private exception marker')
    monkeypatch.setattr(db,'commit',lost)
    response=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    assert response.status_code==503,response.text
    assert 'private exception marker' not in response.text
    detail=response.json()['detail'];assert detail['verification']['effect']=='unknown'
    operation=detail['operation_id'];monkeypatch.setattr(db,'commit',commit)
    recovered=recovery(client,operation)
    assert recovered.status_code==200,recovered.text
    again=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    assert again.status_code==200,again.text
    with Session(engine) as fresh:
        assert len(fresh.get(CanvasContext,'own-context').user_corrections)==1
        assert fresh.query(AuditLog).count()==1


def test_postcommit_audit_readback_failure_is_committed(context_world,monkeypatch):
    import core.agent_decision_write_service as decisions
    client,engine,_=context_world
    monkeypatch.setattr(decisions,'_verify_audit',lambda *a,**k:{'status':'unavailable'})
    response=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:
        assert len(fresh.get(CanvasContext,'own-context').user_corrections)==1
        assert fresh.query(AuditLog).count()==1


def test_later_context_change_refutes_original_without_overwrite(context_world):
    client,engine,_=context_world
    first=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    operation=first.json()['data']['operation_id']
    with Session(engine) as peer:
        peer.get(CanvasContext,'own-context').current_state={'peer':'winner'};peer.commit()
    for response in [recovery(client,operation),client.post('/api/canvas/own-canvas/context/correction',json=payload())]:
        assert response.status_code==503,response.text
        assert response.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        assert row.current_state=={'peer':'winner'} and len(row.user_corrections)==1
        assert fresh.query(AuditLog).count()==1


def test_changed_receipt_seal_cannot_certify_correction(context_world):
    import json
    client,engine,_=context_world
    first=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    operation=first.json()['data']['operation_id']
    with Session(engine) as peer:
        receipt=peer.get(AuditLog,operation);metadata=json.loads(receipt.metadata_json)
        metadata['result_digest']='unsealed replacement';receipt.metadata_json=json.dumps(metadata);peer.commit()
    response=recovery(client,operation)
    assert response.status_code==503,response.text
    with Session(engine) as fresh:assert len(fresh.get(CanvasContext,'own-context').user_corrections)==1


def test_recovery_rechecks_current_actor(context_world):
    from core.models import User
    client,engine,actor_id=context_world
    first=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    operation=first.json()['data']['operation_id']
    with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
    response=recovery(client,operation)
    assert response.status_code==403,response.text
    with Session(engine) as fresh:
        assert not fresh.get(User,actor_id).is_active
        assert len(fresh.get(CanvasContext,'own-context').user_corrections)==1


def test_manual_receipt_has_no_raw_teaching_material(context_world):
    client,engine,_=context_world
    first=client.post('/api/canvas/own-canvas/context/correction',json=payload())
    operation=first.json()['data']['operation_id']
    with Session(engine) as fresh:
        metadata=fresh.get(AuditLog,operation).metadata_json
        assert 'Original' not in metadata and 'Corrected' not in metadata and 'Manual correction' not in metadata
        assert 'manual_correction' in metadata and 'receipt_seal' in metadata
