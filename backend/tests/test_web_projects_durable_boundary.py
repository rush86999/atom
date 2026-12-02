"""Ordinary web Tasks/Projects boundary, isolated SQLite and real public router."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from core.database import Base, get_db
from core.auth import get_current_user
from core.models import Tenant, User, Workspace
from api.nav_stub_routes import router
import service_delivery.models

@pytest.fixture
def world():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions() as db:
        db.add(Tenant(id='web-tenant', name='Web tenant', subdomain='web-test', plan_type='free', edition='personal'))
        db.add(Workspace(id='web-workspace', name='Web workspace', tenant_id='web-tenant'))
        db.add(User(id='web-owner', email='web-owner@example.invalid', hashed_password='controlled', first_name='Web', last_name='Owner', role='member', status='active', is_active=True, tenant_id='web-tenant', workspace_id='web-workspace'))
        db.commit()
    def database():
        with sessions() as db:
            yield db
    def actor():
        with sessions() as db:
            return db.get(User, 'web-owner')
    app = FastAPI(); app.include_router(router)
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = actor
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, sessions
    engine.dispose()

def test_project_create_edit_reload_uses_existing_durable_project(world):
    client, sessions = world
    created = client.post('/api/v1/projects', json={'name': 'Ordinary project', 'description': 'Reviewed work', 'color': '#123456'})
    assert created.status_code in (200, 201), created.text
    project = created.json()['project']
    assert project['name'] == 'Ordinary project'
    assert project['color'] == '#123456'
    assert client.put(f"/api/v1/projects/{project['id']}", json={'name': 'Revised project'}).status_code == 200
    rows = client.get('/api/v1/projects').json()['projects']
    assert [(p['id'], p['name']) for p in rows] == [(project['id'], 'Revised project')]
    with sessions() as db:
        from service_delivery.models import Project
        assert db.get(Project, project['id']).name == 'Revised project'

def test_task_rejects_foreign_or_unknown_project_reference(world):
    client, _ = world
    response = client.post('/api/v1/tasks', json={'title': 'Cannot bind foreign project', 'project': 'not-authorized-project'})
    assert response.status_code in (404, 422), response.text
    assert client.get('/api/v1/tasks').json()['tasks'] == []

def test_foreign_workspace_project_is_neither_listed_nor_editable(world):
    client, sessions = world
    with sessions() as db:
        from service_delivery.models import Project
        db.add(Workspace(id='other-web-workspace', name='Other workspace', tenant_id='web-tenant'))
        db.add(Project(id='foreign-project', name='Peer original', workspace_id='other-web-workspace'))
        db.commit()
    assert all(row['id'] != 'foreign-project' for row in client.get('/api/v1/projects').json()['projects'])
    result = client.put('/api/v1/projects/foreign-project', json={'name': 'Unauthorized change'})
    assert result.status_code == 404, result.text
    with sessions() as db:
        from service_delivery.models import Project
        assert db.get(Project, 'foreign-project').name == 'Peer original'

def test_anonymous_backend_task_and_project_access_is_refused(world):
    client, _ = world
    client.app.dependency_overrides.pop(get_current_user)
    for route in ['/api/v1/tasks', '/api/v1/projects']:
        assert client.get(route).status_code == 401

def test_project_identity_and_workspace_come_from_server_not_body(world):
    client, sessions = world
    response = client.post('/api/v1/projects', json={'name': 'Server-owned', 'id': 'forged-id', 'workspace_id': 'forged-workspace', 'tenant_id': 'forged-tenant', 'metadata': {'privileged': True}})
    assert response.status_code in (200, 201), response.text
    row = response.json()['project']
    assert row['id'] != 'forged-id'
    with sessions() as db:
        from service_delivery.models import Project
        stored = db.get(Project, row['id'])
        assert stored.workspace_id == 'web-workspace'
        assert not (stored.metadata_json or {}).get('privileged')

def test_project_edit_preserves_existing_financial_status_and_metadata(world):
    client, sessions = world
    with sessions() as db:
        from service_delivery.models import Project, ProjectStatus
        db.add(Project(id='preserved-project', workspace_id='web-workspace', name='Existing', status=ProjectStatus.ACTIVE, budget_amount=123.5, metadata_json={'color': '#000000', 'retained': 'existing data'}))
        db.commit()
    response = client.put('/api/v1/projects/preserved-project', json={'color': '#abcdef', 'budget_amount': 0, 'status': 'completed', 'metadata': {'retained': 'overwritten'}})
    assert response.status_code == 200, response.text
    with sessions() as db:
        from service_delivery.models import Project, ProjectStatus
        stored = db.get(Project, 'preserved-project')
        assert stored.budget_amount == 123.5
        assert stored.status == ProjectStatus.ACTIVE
        assert stored.metadata_json == {'color': '#abcdef', 'retained': 'existing data'}

def test_task_links_real_project_and_can_explicitly_unlink(world):
    client, _ = world
    project = client.post('/api/v1/projects', json={'name': 'Linked project'}).json()['project']
    response = client.post('/api/v1/tasks', json={'title': 'Linked task', 'project': project['id']})
    assert response.status_code == 200, response.text
    task = response.json()['task']; assert task['project'] == project['id']
    assert client.put(f"/api/v1/tasks/{task['id']}", json={'project': None}).json()['task']['project'] is None

@pytest.mark.parametrize('payload', [{'name': ''}, {'name': True}, {'name': 'Valid', 'color': 'url(unsafe)'}, {'name': 'Valid', 'description': []}])
def test_invalid_project_material_has_no_created_row(world, payload):
    client, _ = world
    assert client.post('/api/v1/projects', json=payload).status_code == 422
    assert client.get('/api/v1/projects').json()['projects'] == []

def test_database_failure_is_not_an_empty_success_or_raw_error(world, caplog):
    client, _ = world
    class BrokenDatabase:
        def query(self, *args, **kwargs): raise RuntimeError('controlled-sensitive-parameter')
        def rollback(self): pass
    client.app.dependency_overrides[get_db] = BrokenDatabase
    for route in ['/api/v1/tasks', '/api/v1/projects']:
        result = client.get(route)
        assert result.status_code == 500
        assert 'controlled-sensitive-parameter' not in result.text
    assert 'controlled-sensitive-parameter' not in caplog.text

@pytest.mark.parametrize('workspace', [None, 'default'])
def test_real_tenant_cannot_borrow_another_tenants_default_workspace(world, workspace):
    client, sessions = world
    with sessions() as db:
        from service_delivery.models import Project
        db.add(Tenant(id='default', name='Other default tenant', subdomain='other-default', plan_type='free', edition='personal'))
        db.add(Workspace(id='default', name='Other default workspace', tenant_id='default'))
        db.add(Project(id='default-private-project', workspace_id='default', name='Other tenant private project'))
        actor = db.get(User, 'web-owner'); actor.workspace_id = workspace
        db.commit()
    listed = client.get('/api/v1/projects')
    assert listed.status_code in (403, 404), listed.text
    assert 'Other tenant private project' not in listed.text

def test_missing_workspace_cannot_create_inside_foreign_default_tenant(world):
    client, sessions = world
    with sessions() as db:
        db.add(Tenant(id='default', name='Other tenant', subdomain='default-other', plan_type='free', edition='personal'))
        db.add(Workspace(id='default', name='Other workspace', tenant_id='default'))
        db.get(User, 'web-owner').workspace_id = None
        db.commit()
    response = client.post('/api/v1/projects', json={'name': 'Must not appear'})
    assert response.status_code in (403, 404), response.text
    with sessions() as db:
        from service_delivery.models import Project
        assert db.query(Project).count() == 0

@pytest.mark.parametrize('target_tenant', ['default', None])
def test_legacy_personal_null_scopes_still_resolve_to_matching_default(world, target_tenant):
    client, sessions = world
    with sessions() as db:
        db.add(Tenant(id='default', name='Personal default', subdomain='personal-default', plan_type='free', edition='personal'))
        db.add(Workspace(id='default', name='Personal workspace', tenant_id=target_tenant))
        actor = db.get(User, 'web-owner'); actor.tenant_id = None; actor.workspace_id = None
        db.commit()
    created = client.post('/api/v1/projects', json={'name': 'Legitimate personal project'})
    assert created.status_code in (200, 201), created.text
    assert [row['id'] for row in client.get('/api/v1/projects').json()['projects']] == [created.json()['project']['id']]

@pytest.mark.parametrize('operation', ['project_update', 'task_create', 'task_update'])
def test_inconsistent_workspace_scope_cannot_mutate_or_link_foreign_project(world, operation):
    client, sessions = world
    own_task = client.post('/api/v1/tasks', json={'title': 'Retained own task'}).json()['task']
    with sessions() as db:
        from service_delivery.models import Project
        db.add(Tenant(id='default', name='Foreign tenant', subdomain='foreign-default', plan_type='free', edition='personal'))
        db.add(Workspace(id='default', name='Foreign workspace', tenant_id='default'))
        db.add(Project(id='foreign-default-project', workspace_id='default', name='Retained peer project'))
        db.get(User, 'web-owner').workspace_id = None
        db.commit()
    if operation == 'project_update':
        response = client.put('/api/v1/projects/foreign-default-project', json={'name': 'Must not apply'})
    elif operation == 'task_create':
        response = client.post('/api/v1/tasks', json={'title': 'Must not create', 'project': 'foreign-default-project'})
    else:
        response = client.put(f"/api/v1/tasks/{own_task['id']}", json={'project': 'foreign-default-project'})
    assert response.status_code == 404, response.text
    with sessions() as db:
        from service_delivery.models import Project
        from core.models import UserTask
        assert db.get(Project, 'foreign-default-project').name == 'Retained peer project'
        assert db.query(UserTask).count() == 1
        assert db.get(UserTask, own_task['id']).project_id is None


# Project writes reuse current authority claims and exact editable material.
from sqlalchemy import null
from service_delivery.models import Project, ProjectStatus
import api.nav_stub_routes as routes

def test_unchanged_actor_can_create(world):
 client,sessions=world
 result=client.post('/api/v1/projects',json={'name':'Allowed'})
 assert result.status_code in (200,201),result.text
 with sessions() as db: assert db.query(Project).count()==1

@pytest.mark.parametrize('operation',['create','update'])
def test_actor_deactivated_after_resolution_cannot_write(world,monkeypatch,operation):
 client,sessions=world
 if operation=='update':
  with sessions() as db: db.add(Project(id='race-project',workspace_id='web-workspace',name='Peer original'));db.commit()
 original=routes._current_workspace_id
 def deactivate(db,actor):
  workspace=original(db,actor)
  with sessions() as peer:
   user=peer.get(User,'web-owner');user.is_active=False;user.status='inactive';peer.commit()
  return workspace
 monkeypatch.setattr(routes,'_current_workspace_id',deactivate)
 if operation=='create': result=client.post('/api/v1/projects',json={'name':'Forbidden'})
 else: result=client.put('/api/v1/projects/race-project',json={'name':'Forbidden'})
 with sessions() as db:
  rows=db.query(Project).all();state=[(r.id,r.name) for r in rows]
 assert result.status_code in (403,404,409),f'HTTP {result.status_code}; durable rows={state}'
 assert state==([] if operation=='create' else [('race-project','Peer original')])

def test_peer_project_change_after_lookup_is_preserved(world,monkeypatch):
 client,sessions=world
 with sessions() as db:db.add(Project(id='race-project',workspace_id='web-workspace',name='Original'));db.commit()
 original=routes._authorized_project
 def peer_update(db,project_id,actor):
  row=original(db,project_id,actor)
  with sessions() as peer:
   peer.get(Project,'race-project').name='Peer winner';peer.commit()
  return row
 monkeypatch.setattr(routes,'_authorized_project',peer_update)
 result=client.put('/api/v1/projects/race-project',json={'name':'Stale overwrite'})
 with sessions() as db: actual=db.get(Project,'race-project').name
 assert result.status_code==409 and actual=='Peer winner',f'HTTP {result.status_code}; durable name={actual}'

@pytest.mark.parametrize('operation', ['create', 'update'])
@pytest.mark.parametrize('field,value', [('status','inactive'),('role','guest'),('workspace_id','moved-workspace'),('tenant_id','moved-tenant')])
def test_actor_material_change_before_claim_is_refused(world,monkeypatch,operation,field,value):
    client,sessions=world
    if operation=='update':
        with sessions() as db:
            db.add(Project(id='material-project',workspace_id='web-workspace',name='Original'));db.commit()
    original=routes._current_workspace_id
    def change(db,actor):
        workspace=original(db,actor)
        with sessions() as peer:
            setattr(peer.get(User,'web-owner'),field,value);peer.commit()
        return workspace
    monkeypatch.setattr(routes,'_current_workspace_id',change)
    result=(client.post('/api/v1/projects',json={'name':'Forbidden'}) if operation=='create' else client.put('/api/v1/projects/material-project',json={'name':'Forbidden'}))
    assert result.status_code in (403,404,409),result.text
    with sessions() as db:
        rows=db.query(Project).all()
        assert [(r.id,r.name) for r in rows]==([] if operation=='create' else [('material-project','Original')])
        assert getattr(db.get(User,'web-owner'),field)==value

@pytest.mark.parametrize('metadata',[None,{}, {'retained':'value'}])
def test_unchanged_nullable_metadata_is_editable(world,metadata):
    client,sessions=world
    with sessions() as db:
        db.add(Project(id='nullable-project',workspace_id='web-workspace',name='Original',metadata_json=metadata));db.commit()
    result=client.put('/api/v1/projects/nullable-project',json={'name':'Updated'})
    assert result.status_code==200,result.text
    with sessions() as db:
        row=db.get(Project,'nullable-project');assert row.name=='Updated' and row.metadata_json==metadata

def test_physical_sql_null_metadata_is_editable(world):
    client,sessions=world
    with sessions() as db:
        db.add(Project(id='sql-null-project',workspace_id='web-workspace',name='Original',metadata_json=null()));db.commit()
    result=client.put('/api/v1/projects/sql-null-project',json={'description':'New description'})
    assert result.status_code==200,result.text
    with sessions() as db:
        row=db.get(Project,'sql-null-project');assert row.description=='New description' and row.metadata_json is None

def test_peer_financial_writer_is_preserved(world,monkeypatch):
    client,sessions=world
    with sessions() as db:
        db.add(Project(id='financial-project',workspace_id='web-workspace',name='Original',budget_amount=1,status=ProjectStatus.ACTIVE));db.commit()
    original=routes._authorized_project
    def change(db,project_id,actor):
        row=original(db,project_id,actor)
        with sessions() as peer:
            peer.get(Project,'financial-project').budget_amount=99;peer.commit()
        return row
    monkeypatch.setattr(routes,'_authorized_project',change)
    result=client.put('/api/v1/projects/financial-project',json={'name':'Updated'})
    assert result.status_code==200,result.text
    with sessions() as db:
        row=db.get(Project,'financial-project');assert row.budget_amount==99 and row.status==ProjectStatus.ACTIVE and row.name=='Updated'

@pytest.mark.parametrize('metadata',[None,{}, {'peer':'winner'}])
def test_peer_metadata_material_cannot_be_overwritten(world,monkeypatch,metadata):
    client,sessions=world
    with sessions() as db:
        db.add(Project(id='metadata-race',workspace_id='web-workspace',name='Original',metadata_json={'original':True}));db.commit()
    original=routes._authorized_project
    def change(db,project_id,actor):
        row=original(db,project_id,actor)
        with sessions() as peer:
            peer.get(Project,'metadata-race').metadata_json=metadata;peer.commit()
        return row
    monkeypatch.setattr(routes,'_authorized_project',change)
    result=client.put('/api/v1/projects/metadata-race',json={'color':'#abcdef'})
    assert result.status_code==409,result.text
    with sessions() as db:
        row=db.get(Project,'metadata-race');assert row.metadata_json==metadata and row.name=='Original'

def test_workspace_move_before_claim_preserves_peer_and_refuses_write(world,monkeypatch):
    from core.models import Workspace, Tenant
    client,sessions=world
    with sessions() as db:
        db.add(Tenant(id='peer-tenant',name='Peer',subdomain='peer-project-race',plan_type='free',edition='personal'));db.commit()
    original=routes.claim_active_user
    def move(db,actor):
        result=original(db,actor)
        with sessions() as peer:
            peer.get(Workspace,'web-workspace').tenant_id='peer-tenant';peer.commit()
        return result
    monkeypatch.setattr(routes,'claim_active_user',move)
    result=client.post('/api/v1/projects',json={'name':'Forbidden'})
    assert result.status_code==409,result.text
    with sessions() as db:
        assert db.query(Project).count()==0
        assert db.get(Workspace,'web-workspace').tenant_id=='peer-tenant'


# Exact operation framing: original effect and a retry's new effect are distinct.
from core.models import AuditLog
from core import agent_decision_write_service as project_decisions


def _project_operation_counts(sessions):
    with sessions() as db:
        return db.query(Project).count(), db.query(AuditLog).filter(AuditLog.action.in_(['project_create','project_update'])).count()


def test_project_create_replay_has_one_target_and_one_receipt(world):
    client,sessions=world
    payload={'name':'Replay project','description':'Private project description','operation_id':'create-replay'}
    first=client.post('/api/v1/projects',json=payload)
    again=client.post('/api/v1/projects',json=payload)
    assert first.status_code==again.status_code==200,(first.text,again.text)
    assert first.json()['project']['id']==again.json()['project']['id']
    assert again.json()['verification']['status']=='already_applied'
    assert again.json()['verification']['effect']=='committed'
    assert first.json()['operation_id']==again.json()['operation_id']
    assert _project_operation_counts(sessions)==(1,1)
    with sessions() as db:
        receipt=db.get(AuditLog,first.json()['audit_id'])
        assert receipt.resource=='project:'+first.json()['project']['id']
        assert 'Private project description' not in receipt.metadata_json
        assert 'Replay project' not in receipt.metadata_json


def test_changed_project_request_cannot_reuse_operation(world):
    client,sessions=world
    assert client.post('/api/v1/projects',json={'name':'Original','operation_id':'bound-request'}).status_code==200
    result=client.post('/api/v1/projects',json={'name':'Changed','operation_id':'bound-request'})
    assert result.status_code==409,result.text
    assert result.json()['verification']['effect']=='none'
    assert _project_operation_counts(sessions)==(1,1)


@pytest.mark.parametrize('peer_action',['change','delete'])
def test_replay_never_recreates_or_overwrites_changed_project(world,peer_action):
    client,sessions=world;payload={'name':'Original','operation_id':'peer-after-commit'}
    first=client.post('/api/v1/projects',json=payload);identity=first.json()['project']['id']
    with sessions() as db:
        row=db.get(Project,identity)
        if peer_action=='change': row.name='Peer winner'
        else: db.delete(row)
        db.commit()
    replay=client.post('/api/v1/projects',json=payload)
    assert replay.status_code==503,replay.text
    assert replay.json()['status']=='committed_unverified'
    assert replay.json()['verification']['effect']=='committed'
    with sessions() as db:
        row=db.get(Project,identity)
        assert row.name=='Peer winner' if peer_action=='change' else row is None
    assert _project_operation_counts(sessions)==((1 if peer_action=='change' else 0),1)


def test_project_update_replay_preserves_unrelated_financial_writer(world):
    client,sessions=world
    identity=client.post('/api/v1/projects',json={'name':'Original'}).json()['project']['id']
    payload={'name':'Updated','operation_id':'update-replay'}
    first=client.put('/api/v1/projects/'+identity,json=payload)
    with sessions() as db:db.get(Project,identity).budget_amount=123;db.commit()
    replay=client.put('/api/v1/projects/'+identity,json=payload)
    assert first.status_code==replay.status_code==200,(first.text,replay.text)
    assert replay.json()['verification']['status']=='already_applied'
    assert _project_operation_counts(sessions)==(1,2)
    with sessions() as db:assert db.get(Project,identity).budget_amount==123


def test_project_audit_integrity_failure_rolls_back_target(world,monkeypatch):
    from sqlalchemy.exc import IntegrityError
    client,sessions=world
    def fail(self):raise IntegrityError('controlled-statement',{},Exception('private-details'))
    with monkeypatch.context() as patch:
        patch.setattr(sessions.class_,'commit',fail)
        result=client.post('/api/v1/projects',json={'name':'Rolled back','operation_id':'rollback'})
    assert result.status_code==409,result.text
    assert result.json()['verification']['effect']=='none'
    assert 'private-details' not in result.text
    assert _project_operation_counts(sessions)==(0,0)


def test_project_lost_commit_confirmation_reconciles_same_operation(world,monkeypatch):
    client,sessions=world;payload={'name':'Committed once','operation_id':'lost-confirmation'}
    original=sessions.class_.commit
    def lose(self):original(self);raise RuntimeError('private-confirmation-error')
    with monkeypatch.context() as patch:
        patch.setattr(sessions.class_,'commit',lose)
        result=client.post('/api/v1/projects',json=payload)
    assert result.status_code==503,result.text
    assert result.json()['verification']['effect']=='unknown'
    assert result.json()['verification']['replay']=='do_not_repeat'
    assert 'private-confirmation-error' not in result.text
    assert _project_operation_counts(sessions)==(1,1)
    replay=client.post('/api/v1/projects',json=payload)
    assert replay.status_code==200 and replay.json()['verification']['status']=='already_applied',replay.text
    assert _project_operation_counts(sessions)==(1,1)


def test_project_postcommit_audit_readback_failure_is_committed(world,monkeypatch):
    client,sessions=world;payload={'name':'Readable later','operation_id':'readback-loss'}
    with monkeypatch.context() as patch:
        patch.setattr(project_decisions,'_verify_audit',lambda *a,**k:{'status':'unavailable'})
        result=client.post('/api/v1/projects',json=payload)
    assert result.status_code==503,result.text
    assert result.json()['status']=='committed_unverified'
    assert result.json()['verification']['effect']=='committed'
    assert _project_operation_counts(sessions)==(1,1)
    assert client.post('/api/v1/projects',json=payload).status_code==200
    assert _project_operation_counts(sessions)==(1,1)


def test_project_replay_requires_current_active_principal(world):
    client,sessions=world;payload={'name':'Private original','operation_id':'revoked-replay'}
    assert client.post('/api/v1/projects',json=payload).status_code==200
    with sessions() as db:db.get(User,'web-owner').is_active=False;db.commit()
    replay=client.post('/api/v1/projects',json=payload)
    assert replay.status_code==403,replay.text
    assert 'Private original' not in replay.text
    assert _project_operation_counts(sessions)==(1,1)


@pytest.mark.parametrize('flushed',[False,True])
def test_project_writer_does_not_commit_or_rollback_caller_work(world,flushed):
    import asyncio
    from core.project_write_service import write_project_operation
    client,sessions=world
    with sessions() as db:
        actor=db.get(User,'web-owner')
        actor.first_name='Caller retained'
        if flushed:db.flush()
        async def forbidden(identity):raise AssertionError('caller transaction was touched')
        result=asyncio.run(write_project_operation(db,actor_user=actor,payload={'name':'Forbidden'},kind='create',prepare=forbidden,serialize=lambda *a:None))
        assert result['status']=='not_applied' and result['verification']['effect']=='none'
        assert actor.first_name=='Caller retained'
        db.commit()
    with sessions() as db:assert db.get(User,'web-owner').first_name=='Caller retained'
    assert _project_operation_counts(sessions)==(0,0)


@pytest.mark.parametrize('patch',[{}, {'name':'Original'}, {'description':None}, {'color':None}])
def test_project_no_change_creates_no_update_receipt(world,patch):
    client,sessions=world
    identity=client.post('/api/v1/projects',json={'name':'Original'}).json()['project']['id']
    result=client.put('/api/v1/projects/'+identity,json={**patch,'operation_id':'no-change'})
    assert result.status_code==200,result.text
    assert result.json()['verification']['status']=='no_change'
    assert result.json()['verification']['effect']=='none'
    assert _project_operation_counts(sessions)==(1,1)


@pytest.mark.parametrize('operation_id',[False,123,[],{}])
def test_non_string_project_operation_is_a_pre_effect_refusal(world,operation_id):
    client,sessions=world
    result=client.post('/api/v1/projects',json={'name':'Forbidden','operation_id':operation_id})
    assert result.status_code==422,result.text
    assert result.json()['verification']['effect']=='none'
    assert _project_operation_counts(sessions)==(0,0)


@pytest.mark.parametrize('kind',['create','update'])
def test_project_receipt_visible_after_initial_lookup_reconciles(world,monkeypatch,kind):
    client,sessions=world
    identity=client.post('/api/v1/projects',json={'name':'Original'}).json()['project']['id'] if kind=='update' else None
    path='/api/v1/projects'+('/'+identity if identity else '')
    payload={'name':'Winner','operation_id':'late-winner'}
    call=client.post if kind=='create' else client.put
    first=call(path,json=payload);assert first.status_code==200,first.text
    counts=_project_operation_counts(sessions)
    original=project_decisions._replay;seen=[]
    def missed_first(*args,**kwargs):
        seen.append(1)
        return None if len(seen)==1 else original(*args,**kwargs)
    monkeypatch.setattr(project_decisions,'_replay',missed_first)
    retry=call(path,json=payload)
    assert retry.status_code==200,retry.text
    assert retry.json()['verification']['status']=='already_applied'
    assert _project_operation_counts(sessions)==counts


@pytest.mark.parametrize('tamper',['metadata','resource','result'])
def test_project_replay_refuses_tampered_receipt(world,tamper):
    import json
    client,sessions=world;payload={'name':'Original','operation_id':'tampered-receipt'}
    first=client.post('/api/v1/projects',json=payload);assert first.status_code==200,first.text
    with sessions() as db:
        receipt=db.get(AuditLog,first.json()['audit_id'])
        if tamper=='metadata':receipt.metadata_json='not-json'
        elif tamper=='resource':receipt.resource='project:wrong'
        else:
            metadata=json.loads(receipt.metadata_json);metadata['result_digest']='not-original';receipt.metadata_json=json.dumps(metadata)
        db.commit()
    retry=client.post('/api/v1/projects',json=payload)
    assert retry.status_code==503,retry.text
    assert retry.json()['verification']['effect']=='committed'
    assert _project_operation_counts(sessions)==(1,1)


def test_project_list_declares_authoritative_personal_scope(world):
    client,_=world
    assert client.get('/api/v1/projects').json()['scope']=={'actor_id':'web-owner','workspace_id':'web-workspace','tenant_id':'web-tenant'}


@pytest.mark.parametrize('field', ['expected_actor_id','expected_workspace_id','expected_tenant_id'])
def test_project_intent_foreign_scope_is_a_pre_effect_refusal(world,field):
    client,sessions=world
    result=client.post('/api/v1/projects',json={'name':'Forbidden','operation_id':'foreign-intent',field:'foreign'})
    assert result.status_code==403,result.text
    assert result.json()['verification']['effect']=='none'
    assert _project_operation_counts(sessions)==(0,0)


def test_read_only_project_reconciliation_never_creates_missing_original(world,monkeypatch):
    client,sessions=world
    def forbidden(*a,**k):raise AssertionError('Read-only recovery tried a write claim')
    monkeypatch.setattr(project_decisions,'_claim_actor',forbidden)
    result=client.post('/api/v1/projects/operations/missing-original/reconcile',json={'kind':'create','request':{'name':'Never submitted'}})
    assert result.status_code==503,result.text
    assert result.json()['verification']['effect']=='unknown'
    assert _project_operation_counts(sessions)==(0,0)


def test_read_only_project_reconciliation_returns_exact_original(world,monkeypatch):
    client,sessions=world
    request={'name':'Original','operation_id':'inspect-original','expected_actor_id':'web-owner','expected_workspace_id':'web-workspace','expected_tenant_id':'web-tenant'}
    first=client.post('/api/v1/projects',json=request);assert first.status_code==200,first.text
    def forbidden(*a,**k):raise AssertionError('Read-only recovery tried a write claim')
    monkeypatch.setattr(project_decisions,'_claim_actor',forbidden)
    result=client.post('/api/v1/projects/operations/'+first.json()['operation_id']+'/reconcile',json={'kind':'create','request':{**request,'operation_id':first.json()['operation_id']}})
    assert result.status_code==200,result.text
    assert result.json()['project']['id']==first.json()['project']['id']
    assert result.json()['verification']['status']=='already_applied'
    assert _project_operation_counts(sessions)==(1,1)


@pytest.mark.parametrize('prior_no_change',[False,True])
def test_delayed_project_intent_preserves_peer_change_since_open(world,prior_no_change):
    client,sessions=world
    original=client.post('/api/v1/projects',json={'name':'Original'}).json()['project']
    quote={key:original[key] for key in ['id','name','description','color']}
    payload={'name':'Original' if prior_no_change else 'Requested','operation_id':'delayed-quote','expected_project':quote}
    if prior_no_change:
        first=client.put('/api/v1/projects/'+original['id'],json=payload)
        assert first.status_code==200 and first.json()['verification']['effect']=='none',first.text
    with sessions() as db:db.get(Project,original['id']).name='Peer winner';db.commit()
    retry=client.put('/api/v1/projects/'+original['id'],json=payload)
    assert retry.status_code==409,retry.text
    with sessions() as db:assert db.get(Project,original['id']).name=='Peer winner'
    assert _project_operation_counts(sessions)==(1,1)


def test_read_only_project_update_recovery_matches_original_request(world,monkeypatch):
    client,sessions=world
    original=client.post('/api/v1/projects',json={'name':'Original'}).json()['project']
    quote={key:original[key] for key in ['id','name','description','color']}
    payload={'name':'Updated','operation_id':'quoted-update','expected_project':quote}
    first=client.put('/api/v1/projects/'+original['id'],json=payload);assert first.status_code==200,first.text
    def forbidden(*a,**k):raise AssertionError('Read-only recovery claimed a write')
    monkeypatch.setattr(project_decisions,'_claim_actor',forbidden)
    result=client.post('/api/v1/projects/operations/'+first.json()['operation_id']+'/reconcile',json={'kind':'update','project_id':original['id'],'request':{**payload,'operation_id':first.json()['operation_id']}})
    assert result.status_code==200,result.text
    assert result.json()['verification']['status']=='already_applied'
    assert result.json()['project']['name']=='Updated'
    assert _project_operation_counts(sessions)==(1,2)
