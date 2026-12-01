"""Exact durable Canvas source must survive from context read to mutation."""
import pytest
from sqlalchemy.orm import Session
from core.models import Canvas,CanvasAudit,CanvasContext
from services.canvas_context_service import CanvasContextService
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.mark.parametrize('kind',['state','correction'])
@pytest.mark.parametrize('change',['content','audit_details','new_audit'])
def test_changed_source_preserves_peer_and_refuses_context(context_world,monkeypatch,kind,change):
    client,engine,actor_id=context_world
    original=CanvasContextService.get_context;changed=[]
    def read_then_peer(self,*args,**kwargs):
        context=original(self,*args,**kwargs)
        if not changed:
            with Session(engine) as peer:
                if change=='content':peer.get(Canvas,'own-canvas').content={'peer':'winner'}
                elif change=='audit_details':peer.get(CanvasAudit,'own-create').details_json={'content':{'peer':'winner'}}
                else:peer.add(CanvasAudit(id='new-peer-source',canvas_id='own-canvas',tenant_id='t-a',user_id=actor_id,canvas_type='document',action_type='update',details_json={'content':{'peer':'winner'}}))
                peer.commit()
            changed.append(True)
        return context
    monkeypatch.setattr(CanvasContextService,'get_context',read_then_peer)
    response=(client.put('/api/canvas/own-canvas/context/state',json={'state_update':{'value':'Must not replace'}}) if kind=='state'
        else client.post('/api/canvas/own-canvas/context/correction',json={'operation_id':'source-race','original_action':{'content':'Original'},'corrected_action':{'content':'Must not teach'}}))
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        assert row.current_state=={'value':'Original'} and row.user_corrections==[]
        if change=='content':assert fresh.get(Canvas,'own-canvas').content=={'peer':'winner'}
        elif change=='audit_details':assert fresh.get(CanvasAudit,'own-create').details_json=={'content':{'peer':'winner'}}
        else:assert fresh.get(CanvasAudit,'new-peer-source') is not None

@pytest.mark.parametrize('physical',['sql-null','json-null','empty-object'])
def test_unchanged_nullable_source_can_write_and_recover(context_world,physical):
    from sqlalchemy import null
    client,engine,_=context_world
    with Session(engine) as setup:
        canvas=setup.get(Canvas,'own-canvas')
        canvas.style=(null() if physical=='sql-null' else None if physical=='json-null' else {})
        setup.commit()
    response=client.post('/api/canvas/own-canvas/context/correction',json={'operation_id':'nullable-source','original_action':{'content':'Original'},'corrected_action':{'content':'Corrected'}})
    assert response.status_code==200,response.text
    operation=response.json()['data']['operation_id']
    recovered=client.get('/api/canvas/own-canvas/context/corrections/operations/'+operation)
    assert recovered.status_code==200,recovered.text
