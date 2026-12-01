"""Real public Canvas hire-list consumer must use current principal and scope."""
from sqlalchemy.orm import Session
from core.models import AgentRegistry,AgentCanvasPresence,User
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch


def test_inactive_current_actor_cannot_read_attached_hires(attach_world):
    client,engine,actor_id,_=attach_world
    with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
    response=client.get('/api/canvas/own-canvas/agents')
    assert response.status_code==403,response.text


def test_corrupt_legacy_foreign_workspace_presence_is_not_exposed(attach_world):
    client,engine,_,_=attach_world
    with Session(engine) as setup:
        setup.add_all([AgentCanvasPresence(id='own-presence',agent_id='attach-own',canvas_id='own-canvas',tenant_id='t-a',status='active'),
            AgentCanvasPresence(id='peer-presence',agent_id='attach-peer',canvas_id='own-canvas',tenant_id='t-a',status='active')]);setup.commit()
    response=client.get('/api/canvas/own-canvas/agents')
    assert response.status_code==200,response.text
    assert [item['agent_id'] for item in response.json()['agents']]==['attach-own']


def test_presence_must_match_the_authorized_canvas_tenant(attach_world):
    client,engine,_,_=attach_world
    with Session(engine) as setup:
        setup.add(AgentCanvasPresence(id='moved-presence',agent_id='attach-own',canvas_id='own-canvas',tenant_id='t-b',status='active'));setup.commit()
    response=client.get('/api/canvas/own-canvas/agents')
    assert response.status_code==200,response.text
    assert response.json()['agents']==[]


def test_owned_and_shared_hires_remain_visible(attach_world):
    client,engine,_,_=attach_world
    with Session(engine) as setup:
        setup.add(AgentRegistry(id='shared-hire',name='Shared',category='operations',module_path='test',class_name='Test',status='student',tenant_id=None,workspace_id=None));setup.flush()
        setup.add_all([AgentCanvasPresence(id='own-presence',agent_id='attach-own',canvas_id='own-canvas',tenant_id='t-a',status='active'),
            AgentCanvasPresence(id='shared-presence',agent_id='shared-hire',canvas_id='own-canvas',tenant_id='t-a',status='active')]);setup.commit()
    response=client.get('/api/canvas/own-canvas/agents')
    assert response.status_code==200,response.text
    assert {item['agent_id'] for item in response.json()['agents']}=={'attach-own','shared-hire'}
