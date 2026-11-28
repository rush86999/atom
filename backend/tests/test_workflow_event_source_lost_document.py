"""Retained source history cannot be mistaken for a never-started setup."""
from core.models import TenantSetting
from core import workflow_event_source_registration as registry
from tests.test_workflow_event_source_http import http_world,setup_source
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def test_missing_source_document_does_not_create_another_provider_subscription(http_world):
    client,factory,provider,_,_=http_world
    setup_source(client,provider)
    with factory() as db:
        db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).delete()
        db.commit()
    assert sum(call[0]=='POST' for call in provider['calls'])==1
    response=client.post('/api/v1/workflows/event-sources/connection/enroll',json={})
    assert sum(call[0]=='POST' for call in provider['calls'])==1, 'lost local proof caused a second provider write'
    assert response.status_code==503
