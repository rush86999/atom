"""A source event before server activation cannot start new work."""
from datetime import datetime
from core.models import WorkflowExecution
from core import workflow_endpoints as workflows
from tests.test_workflow_event_source_http import http_world,setup_source,save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db

def test_known_pre_activation_delivery_cannot_create_new_work(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    rule=workflows.load_workflows_strict()[0]
    cutoff=next(iter(rule['event_activation'].values()))['active_since']
    assert datetime.fromisoformat(cutoff)>datetime.fromisoformat('2026-11-23T12:00:00+00:00')
    response=client.post(callback,json={'value':[item]})
    assert response.status_code==200 and response.json()['admitted']==0,response.text
    with factory() as db:assert db.query(WorkflowExecution).count()==0
