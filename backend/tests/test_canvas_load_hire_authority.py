"""Connector load gates must resolve the current principal and scoped hire."""
import importlib
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session
from core.models import User,AgentCanvasPresence
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
MODULES=['integrations.gdrive_journey_routes','integrations.onedrive_journey_routes','api.zoho_workdrive_routes']

@pytest.mark.parametrize('module',MODULES)
@pytest.mark.parametrize('state',['inactive','foreign','valid'])
def test_connector_load_uses_current_actor_and_scoped_presence(attach_world,module,state):
    _,engine,actor_id,_=attach_world
    gate=importlib.import_module(module)._canvas_load_role_or_409
    with Session(engine) as db:
        actor=db.get(User,actor_id)
        db.add(AgentCanvasPresence(id='load-presence',agent_id='attach-peer' if state=='foreign' else 'attach-own',canvas_id='own-canvas',tenant_id='t-a',status='active'))
        db.commit()
        if state=='inactive':
            with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
        if state=='valid':assert gate(db,'own-canvas',actor)=='operations'
        else:
            with pytest.raises(HTTPException) as refusal:gate(db,'own-canvas',actor)
            assert refusal.value.status_code==(403 if state=='inactive' else 409)

@pytest.mark.parametrize('state',['inactive','foreign'])
def test_public_upload_refuses_unverified_hire_before_ingestion(attach_world,state):
    client,engine,actor_id,_=attach_world
    with Session(engine) as db:
        db.add(AgentCanvasPresence(id='upload-presence',agent_id='attach-peer' if state=='foreign' else 'attach-own',canvas_id='own-canvas',tenant_id='t-a',status='active'))
        if state=='inactive':db.get(User,actor_id).is_active=False
        db.commit()
    response=client.post('/api/canvas/own-canvas/data/upload',files={'file':('scope.txt',b'Controlled source','text/plain')})
    assert response.status_code==(403 if state=='inactive' else 409),response.text
