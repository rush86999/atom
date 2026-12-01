"""Training panel resolves its Canvas and hire using current shared authority."""
import pytest
from sqlalchemy.orm import Session
from core.models import User
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.mark.parametrize('state',['inactive','foreign_hint','valid'])
def test_training_panel_resolves_current_principal_and_hire(attach_world,state):
    client,engine,actor_id,_=attach_world
    from api.agent_maturity_routes import router
    client.app.include_router(router)
    if state=='inactive':
        with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
    response=client.get('/api/maturity/training/context',params={'canvas_id':'own-canvas','agent_id':'attach-peer' if state=='foreign_hint' else 'attach-own'})
    if state=='inactive':assert response.status_code==403,response.text
    else:
        assert response.status_code==200,response.text
        if state=='foreign_hint':assert response.json()['agent'] is None,response.text
        else:assert response.json()['agent']['id']=='attach-own',response.text


def test_training_panel_excludes_foreign_session_and_proposal_for_visible_hire(attach_world):
    client,engine,actor_id,_=attach_world
    from api.agent_maturity_routes import router
    from core.models import AgentProposal,TrainingSession
    client.app.include_router(router)
    with Session(engine) as db:
        db.add(AgentProposal(id='foreign-proposal',tenant_id='t-b',user_id=actor_id,agent_id='attach-own',proposal_type='workflow',proposal_data={},status='pending_approval'))
        db.flush()
        db.add(TrainingSession(id='foreign-training',tenant_id='t-b',proposal_id='foreign-proposal',agent_id='attach-own',agent_name='Own hire',status='in_progress',supervisor_id=actor_id))
        db.commit()
    response=client.get('/api/maturity/training/context',params={'canvas_id':'own-canvas','agent_id':'attach-own'})
    assert response.status_code==200,response.text
    body=response.json();assert body['agent']['id']=='attach-own'
    assert body['linked_session'] is None and body['pending_proposal'] is None
