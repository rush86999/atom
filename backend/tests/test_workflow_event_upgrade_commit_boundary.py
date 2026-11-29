"""Real SQLite commit uncertainty at canonical activation, without native replay."""
import pytest
from sqlalchemy.orm import Session
from core import workflow_event_source_registration as registry
from core import workflow_event_source_upgrade as upgrade
from core import outbound_operation_claim as operations
from core.models import TaskOperationRecord, AuditLog, User
from tests.test_workflow_event_upgrade_creation_contract import deleted, create
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


@pytest.mark.parametrize('outcome',['rolled_back','confirmation_lost'])
def test_activation_commit_boundary_preserves_original_operation_and_never_recreates(http_world,monkeypatch,outcome):
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    real=Session.commit;injected=[]
    def commit(db):
        status=db.query(TaskOperationRecord.status).filter_by(operation_id=upgrade._id(old,'create')).scalar()
        if status==operations.SUCCEEDED and not injected:
            injected.append(outcome)
            if outcome=='rolled_back':db.rollback()
            else:real(db)
            raise RuntimeError('synthetic activation confirmation unavailable')
        return real(db)
    monkeypatch.setattr(Session,'commit',commit)
    response=create(factory,adapter,old)
    assert injected==[outcome]
    assert response['status']=='committed_unverified'
    assert response['do_not_repeat'] is True
    assert response['create_operation_id']==upgrade._id(old,'create')
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:
        row=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(row,c.name) for c in row.__table__.columns}==enrollment
        row=db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'create')).one()
        assert row.status==(operations.DISPATCHING if outcome=='rolled_back' else operations.SUCCEEDED)
        assert (db.get(AuditLog,upgrade._id(old,'create-audit')) is None)==(outcome=='rolled_back')
    if outcome=='rolled_back':
        assert current['enabled'] is False
        assert create(factory,adapter,old)['status']=='effect_unknown'
        sent=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
        assert create(factory,adapter,old,observed_subscription_id='canonical-subscription',observed_state=sent['clientState'])['status']=='registered'
    else:
        assert current['enabled'] is True
        assert create(factory,adapter,old)['status']=='already_applied'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1


def test_authority_loss_after_native_create_cannot_activate_or_repeat(http_world):
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    read=adapter.read
    async def deactivated(identifier,credentials):
        value=await read(identifier,credentials)
        if identifier=='canonical-subscription':
            with factory() as db:
                db.get(User,'owner').is_active=False;db.commit()
        return value
    adapter.read=deactivated
    result=create(factory,adapter,old)
    assert result['status']=='committed_unverified'
    assert result['do_not_repeat'] is True
    with factory() as db:
        assert db.get(User,'owner').is_active is False
        assert db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'create')).one().status==operations.DISPATCHING
        assert db.get(AuditLog,upgrade._id(old,'create-audit')) is None
    with pytest.raises(registry.SourceRegistrationError):create(factory,adapter,old)
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
