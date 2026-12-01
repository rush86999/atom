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
