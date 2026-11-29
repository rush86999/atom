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


def test_missing_source_catalogue_is_unverified_when_prior_intent_is_retained(http_world):
    client,factory,provider,_,_=http_world
    setup_source(client,provider)
    with factory() as db:
        db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).delete()
        db.commit()
    calls=len(provider['calls'])
    response=client.get('/api/v1/workflows/event-sources')
    assert response.status_code==200,response.text
    row=response.json()['sources'][0]['registration']
    assert row['phase']=='unverified' and row['setup_repeat_allowed'] is False
    assert len(provider['calls'])==calls


def test_indexed_birth_proof_survives_moved_audit_scope_and_no_new_intent_is_allocated(http_world):
    from core.models import AuditLog, TaskOperationRecord
    client,factory,provider,_,_=http_world
    setup_source(client,provider)
    with factory() as db:
        birth=db.get(AuditLog,registry.source_birth_audit_id('connection','outlook'))
        assert birth is not None
        db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).delete()
        for row in db.query(AuditLog).all():
            row.resource='peer';row.tenant_id='peer';row.workspace_id='peer'
            row.event_type='peer';row.action='peer'
        db.commit()
        old_count=db.query(TaskOperationRecord).count()
    calls=len(provider['calls'])
    result=client.post('/api/v1/workflows/event-sources/connection/enroll',json={})
    assert result.status_code==503 and result.json()['detail']['do_not_repeat'] is True
    assert len(provider['calls'])==calls
    with factory() as db:
        assert db.query(TaskOperationRecord).count()==old_count
        assert db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).count()==0
        assert db.get(AuditLog,registry.source_birth_audit_id('connection','outlook')).resource=='peer'
