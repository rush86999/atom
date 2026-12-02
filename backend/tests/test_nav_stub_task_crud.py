"""Tasks sidebar CRUD must persist (2026-10-27 whole-app pass).

The Tasks page POSTed/PUT/DELETEd /api/v1/tasks against a GET-only nav stub:
create returned 405 while the UI optimistically showed "Task created", and
the row disappeared on reload. These tests lock the durable UserTask CRUD.
"""
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.auth import get_current_user as auth_get_current_user
from core.database import Base, get_db
from core.models import Tenant, User


@pytest.fixture()
def task_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(Tenant(id="default", name="Default Tenant", subdomain="default",
                  plan_type="free", edition="personal"))
    db.add(User(
        id="member-1", email="member@example.com", hashed_password="x",
        first_name="M", last_name="User", role="member", status="active",
        is_active=True, tenant_id="default",
    ))
    db.commit()
    user = db.query(User).filter(User.id == "member-1").first()

    from api.nav_stub_routes import router as nav_router

    app = FastAPI()
    app.include_router(nav_router)
    app.dependency_overrides[auth_get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app, raise_server_exceptions=False)
    yield client, db
    db.close()


def test_task_crud_round_trip(task_client):
    client, db = task_client

    created = client.post("/api/v1/tasks", json={
        "title": "Whole-app durable task",
        "description": "created by the browser contract",
        "dueDate": "2026-11-01T00:00:00",
        "priority": "high",
        "status": "todo",
        "tags": ["whole-app"],
        "estimatedHours": 2,
    })
    assert created.status_code == 200, created.text
    task = created.json()["task"]
    assert task["title"] == "Whole-app durable task"
    assert task["dueDate"].startswith("2026-11-01")

    listed = client.get("/api/v1/tasks")
    assert listed.status_code == 200, listed.text
    assert [t["id"] for t in listed.json()["tasks"]] == [task["id"]]

    updated = client.put(f"/api/v1/tasks/{task['id']}", json={
        "status": "completed", "priority": "low",
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["task"]["status"] == "completed"
    assert updated.json()["task"]["priority"] == "low"

    # A new request/session sees the same row — the durability claim.
    db.expire_all()
    again = client.get("/api/v1/tasks").json()["tasks"]
    assert again[0]["status"] == "completed"

    deleted = client.delete(f"/api/v1/tasks/{task['id']}")
    assert deleted.status_code == 200, deleted.text
    assert client.get("/api/v1/tasks").json()["tasks"] == []


def test_task_create_requires_title(task_client):
    client, _ = task_client
    resp = client.post("/api/v1/tasks", json={"description": "no title"})
    assert resp.status_code == 422, resp.text


def test_cannot_touch_another_users_task(task_client):
    client, db = task_client
    db.add(User(
        id="other-1", email="other@example.com", hashed_password="x",
        first_name="O", last_name="User", role="member", status="active",
        is_active=True, tenant_id="default",
    ))
    db.commit()
    created = client.post("/api/v1/tasks", json={
        "title": "mine", "dueDate": datetime.utcnow().isoformat(),
    }).json()["task"]
    # The override still resolves member-1; another user's id must 404, not
    # leak the row. Simulate by filtering on ownership in the helper.
    from api.nav_stub_routes import _owned_task
    assert _owned_task(db, created["id"], "other-1") is None


@pytest.mark.parametrize('action', ['create', 'update', 'delete'])
@pytest.mark.parametrize('pending', ['dirty', 'flushed', 'new', 'deleted', 'bulk', 'text'])
def test_task_write_preserves_caller_transaction(task_client, action, pending):
    from sqlalchemy import event, text, update
    from core.models import UserTask

    client, db = task_client
    created = client.post('/api/v1/tasks', json={'title': 'Original task'})
    assert created.status_code == 200
    task_id = created.json()['task']['id']
    peer = User(id='pending-peer', email='pending-peer@example.com',
                hashed_password='x', first_name='Peer', last_name='User',
                role='member', status='active', is_active=True, tenant_id='default')
    db.add(peer)
    db.commit()
    user = db.get(User, 'member-1')
    if pending in ('dirty', 'flushed'):
        user.first_name = 'Caller chooses when'
        if pending == 'flushed':
            db.flush()
    elif pending == 'new':
        db.add(User(id='pending-new', email='pending-new@example.com',
                    hashed_password='x', first_name='New', last_name='User',
                    role='member', status='active', is_active=True, tenant_id='default'))
    elif pending == 'deleted':
        db.delete(peer)
    elif pending == 'bulk':
        db.execute(update(User).where(User.id == 'pending-peer').values(first_name='Bulk edit'))
    else:
        db.execute(text("UPDATE users SET first_name = :name WHERE id = :id"),
                   {'name': 'Text edit', 'id': 'pending-peer'})

    transitions = []
    event.listen(db, 'after_commit', lambda session: transitions.append('commit'))
    event.listen(db, 'after_rollback', lambda session: transitions.append('rollback'))
    if action == 'create':
        response = client.post('/api/v1/tasks', json={'title': 'Unchosen new task'})
    elif action == 'update':
        response = client.put('/api/v1/tasks/' + task_id, json={'title': 'Unchosen update'})
    else:
        response = client.delete('/api/v1/tasks/' + task_id)
    assert response.status_code == 409, response.text
    assert 'CALLER_TRANSACTION_PENDING' in response.text
    assert transitions == [], 'Task refusal must not commit or roll back caller work'
    assert db.in_transaction()
    if pending == 'dirty':
        assert user in db.dirty and user.first_name == 'Caller chooses when'
    if pending == 'new':
        assert any(obj.id == 'pending-new' for obj in db.new)
    if pending == 'deleted':
        assert peer in db.deleted
    db.commit()  # Only the caller decides to persist its own work.
    assert transitions == ['commit']
    db.expire_all()
    assert db.query(UserTask).count() == 1
    assert db.get(UserTask, task_id).title == 'Original task'
    if pending in ('dirty', 'flushed'):
        assert db.get(User, 'member-1').first_name == 'Caller chooses when'
    elif pending == 'new':
        assert db.get(User, 'pending-new') is not None
    elif pending == 'deleted':
        assert db.get(User, 'pending-peer') is None
    else:
        assert db.get(User, 'pending-peer').first_name == ('Bulk edit' if pending == 'bulk' else 'Text edit')


def _operation(client, kind, operation, task_id=None, request=None):
    body = {**(request or {}), 'operation_id': operation}
    url = '/api/v1/tasks' + ('/' + task_id if task_id else '')
    return client.request({'create': 'POST', 'update': 'PUT', 'delete': 'DELETE'}[kind], url, json=body)


@pytest.mark.parametrize('kind', ['create', 'update', 'delete'])
def test_task_original_receipt_replay(task_client, kind):
    from core.models import AuditLog, UserTask
    client, db = task_client
    seed = client.post('/api/v1/tasks', json={'title': 'Original'})
    identity = seed.json()['task']['id']
    request = {'title': 'One operation'} if kind != 'delete' else {}
    before = db.query(AuditLog).count()
    first = _operation(client, kind, 'same-original', None if kind == 'create' else identity, request)
    assert first.status_code == 200, first.text
    second = _operation(client, kind, 'same-original', None if kind == 'create' else identity, request)
    assert second.status_code == 200, second.text
    assert first.json()['operation_id'] == second.json()['operation_id']
    assert second.json()['verification']['status'] == 'already_applied'
    assert db.query(AuditLog).count() == before + 1
    assert db.query(UserTask).count() == (2 if kind == 'create' else 0 if kind == 'delete' else 1)


def test_task_changed_original_request_is_conflict(task_client):
    client, db = task_client
    first = _operation(client, 'create', 'conflicting-original', request={'title': 'Original'})
    assert first.status_code == 200
    other = _operation(client, 'create', 'conflicting-original', request={'title': 'Different'})
    assert other.status_code == 409 and other.json()['error_code'] == 'OPERATION_CONFLICT'
    from core.models import UserTask, AuditLog
    assert db.query(UserTask).count() == db.query(AuditLog).count() == 1


@pytest.mark.parametrize('kind', ['update', 'delete'])
def test_task_stale_visible_prior_preserves_peer(task_client, kind):
    from core.task_write_service import task_quote
    from core.models import UserTask, AuditLog
    client, db = task_client
    first = client.post('/api/v1/tasks', json={'title': 'Original'}).json()['task']
    identity = first['id']
    assert client.put('/api/v1/tasks/' + identity, json={'title': 'Peer winner'}).status_code == 200
    before = db.query(AuditLog).count()
    response = _operation(client, kind, 'stale-visible', identity,
                          {'title': 'Stale overwrite', 'expected_task': task_quote(first)})
    assert response.status_code == 409 and response.json()['error_code'] == 'STALE_TARGET'
    db.expire_all()
    assert db.get(UserTask, identity).title == 'Peer winner'
    assert db.query(AuditLog).count() == before


@pytest.mark.parametrize('change', ['edit', 'delete'])
def test_task_replay_never_recreates_or_overwrites_changed_original(task_client, change):
    from core.models import UserTask, AuditLog
    client, db = task_client
    body = {'title': 'Original'}
    first = _operation(client, 'create', 'changed-original', request=body).json()
    identity = first['task']['id']
    if change == 'edit':
        client.put('/api/v1/tasks/' + identity, json={'title': 'Peer winner'})
    else:
        client.delete('/api/v1/tasks/' + identity)
    before = db.query(AuditLog).count()
    replay = _operation(client, 'create', 'changed-original', request=body)
    assert replay.status_code == 503 and replay.json()['status'] == 'committed_unverified'
    db.expire_all();row = db.get(UserTask, identity)
    assert (row.title == 'Peer winner') if change == 'edit' else row is None
    assert db.query(AuditLog).count() == before


def test_missing_original_task_inspection_is_read_only(task_client):
    from core.models import UserTask, AuditLog
    client, db = task_client
    response = client.post('/api/v1/tasks/operations/missing-original/reconcile', json={
        'kind': 'create', 'request': {'title': 'Must not be created'}})
    assert response.status_code == 503 and response.json()['status'] == 'effect_unknown'
    assert db.query(UserTask).count() == db.query(AuditLog).count() == 0


def test_task_no_change_has_no_second_receipt(task_client):
    from core.models import AuditLog
    client, db = task_client
    identity = client.post('/api/v1/tasks', json={'title': 'Same'}).json()['task']['id']
    before = db.query(AuditLog).count()
    response = _operation(client, 'update', 'no-change', identity, {'title': 'Same'})
    assert response.status_code == 200 and response.json()['verification']['effect'] == 'none'
    assert response.json()['audit_id'] is None and response.json()['operation_id'].endswith(':no-change')
    assert db.query(AuditLog).count() == before


@pytest.mark.parametrize('fault', ['rollback', 'lost_confirmation', 'readback'])
def test_task_commit_effect_classification(task_client, monkeypatch, fault):
    from sqlalchemy.exc import IntegrityError
    from core.models import UserTask, AuditLog
    from core import task_write_service as service
    client, db = task_client
    commit = db.commit
    if fault == 'rollback':
        def fail():
            raise IntegrityError('synthetic', {}, Exception('synthetic'))
        monkeypatch.setattr(db, 'commit', fail)
    elif fault == 'lost_confirmation':
        def lost():
            commit()
            raise RuntimeError('private detail must not escape')
        monkeypatch.setattr(db, 'commit', lost)
    else:
        snapshot = service._snapshot
        monkeypatch.setattr(service, '_snapshot', lambda session, identity, actor:
                            snapshot(session, identity, actor) if session is db else (None, None))
    response = _operation(client, 'create', 'effect-case', request={'title': 'One task'})
    assert response.status_code == (409 if fault == 'rollback' else 503), response.text
    body = response.json()
    assert body['verification']['effect'] == {'rollback': 'none', 'lost_confirmation': 'unknown', 'readback': 'committed'}[fault]
    assert 'private detail' not in response.text
    assert db.query(UserTask).count() == db.query(AuditLog).count() == (0 if fault == 'rollback' else 1)
    if fault == 'lost_confirmation':
        monkeypatch.setattr(db, 'commit', commit)
        replay = _operation(client, 'create', 'effect-case', request={'title': 'One task'})
        assert replay.status_code == 200
        assert replay.json()['operation_id'] == body['operation_id']
        assert db.query(UserTask).count() == db.query(AuditLog).count() == 1


@pytest.mark.parametrize('column,raw', [('tags','NULL'),('tags',"'null'"),('tags',"'[]'"),
                                      ('metadata_json','NULL'),('metadata_json',"'null'"),('metadata_json',"'{}'")])
def test_task_physical_nullable_material_is_preserved(task_client, column, raw):
    from sqlalchemy import text, Text, cast
    from core.models import UserTask
    client, db = task_client
    identity = client.post('/api/v1/tasks', json={'title': 'Nullable original'}).json()['task']['id']
    db.execute(text('UPDATE tasks SET '+column+' = '+raw+' WHERE id = :id'), {'id': identity})
    db.commit()
    before = db.query(cast(getattr(UserTask,column),Text)).filter(UserTask.id==identity).scalar()
    response = _operation(client,'update','nullable-material',identity,{'title':'Updated'})
    assert response.status_code==200, response.text
    after = db.query(cast(getattr(UserTask,column),Text)).filter(UserTask.id==identity).scalar()
    assert before==after


@pytest.mark.parametrize('field', ['tenant_id','user_id','project_id','title','description','status','priority',
                                   'due_date','estimated_hours','actual_hours','color','raw_tags','raw_metadata'])
def test_task_cas_binds_each_exact_material_field(task_client, field):
    from datetime import datetime
    from core.task_write_service import _snapshot, _claim_target
    from core.models import UserTask
    client, db = task_client
    identity = client.post('/api/v1/tasks',json={'title':'Exact original'}).json()['task']['id']
    row,state=_snapshot(db,identity,{'id':'member-1','tenant_id':'default'})
    assert row is not None
    changed=dict(state)
    changed[field]=datetime(2040,1,1) if field=='due_date' else 99.0 if field in ('estimated_hours','actual_hours') else 'different'
    assert _claim_target(db,changed) is False
    db.rollback();assert db.get(UserTask,identity).title=='Exact original'


@pytest.mark.parametrize('field,value', [('status','inactive'),('is_active',False),('role','guest'),('workspace_id','changed-workspace')])
def test_task_replay_rechecks_current_principal(task_client, field, value):
    from core.models import User, UserTask, AuditLog
    client, db = task_client
    body={'title':'Original principal'}
    first=_operation(client,'create','principal-original',request=body)
    assert first.status_code==200
    user=db.get(User,'member-1');setattr(user,field,value);db.commit()
    replay=_operation(client,'create','principal-original',request=body)
    assert replay.status_code in (403,409), replay.text
    assert db.query(UserTask).count()==db.query(AuditLog).count()==1


def test_task_delete_replay_never_deletes_recreated_identity(task_client):
    from core.models import UserTask, AuditLog
    client,db=task_client
    identity=client.post('/api/v1/tasks',json={'title':'Original'}).json()['task']['id']
    assert _operation(client,'delete','delete-original',identity).status_code==200
    db.add(UserTask(id=identity,tenant_id='default',user_id='member-1',title='Peer replacement'))
    db.commit();before=db.query(AuditLog).count()
    replay=_operation(client,'delete','delete-original',identity)
    assert replay.status_code==503 and replay.json()['status']=='committed_unverified'
    assert db.get(UserTask,identity).title=='Peer replacement'
    assert db.query(AuditLog).count()==before


@pytest.mark.parametrize('given', ['2031-05-06T00:00:00Z','2031-05-06T03:00:00+03:00',
                                  '2031-05-05T20:00:00-04:00','2031-05-06T00:00:00'])
def test_task_due_date_is_one_explicit_utc_instant(task_client, given):
    from datetime import datetime, timezone
    from core.models import UserTask
    client,db=task_client
    result=client.post('/api/v1/tasks',json={'title':'UTC task','dueDate':given})
    assert result.status_code==200, result.text
    task=result.json()['task'];wire=datetime.fromisoformat(task['dueDate'])
    expected=datetime(2031,5,6,tzinfo=timezone.utc)
    assert wire.tzinfo is not None and wire==expected
    row=db.get(UserTask,task['id'])
    assert row.canonical_due_date(row.due_date)==expected
    assert row.as_dict()['dueDate']==expected
