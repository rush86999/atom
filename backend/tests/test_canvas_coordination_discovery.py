"""Current-owner navigation to durable original canvas work; reads never run it."""
import json
from core.models import AuditLog, AgentJob, AgentExecution, TaskOperationRecord
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_canvas_coordination_public_work import _public_client


def test_current_owner_discovers_original_admission_without_browser_locator(real_env, monkeypatch, tmp_path):
    _, calls, _, original = _prepare(real_env, monkeypatch)
    client = _public_client(real_env)
    response = client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    with real_env.SessionLocal() as db:
        counts = {'jobs': db.query(AgentJob).count(), 'executions': db.query(AgentExecution).count(),
                  'groups': db.query(TaskOperationRecord).count(), 'audits': db.query(AuditLog).count()}
    (tmp_path/'discovery-public-read.json').write_text(json.dumps({
        'http_status':response.status_code, 'body':response.json(), 'counts':counts,
        'reasoning_calls':calls}, indent=2)+'\n')
    assert response.status_code == 200, response.text
    data = response.json()['data']
    assert data['actor_id'] == 'member-1' and data['canvas_id'] == 'work-canvas'
    assert [item['operation_id'] for item in data['items']] == [original['operation_id']]
    assert data['items'][0]['status'] == 'admitted'
    assert data['requires_reconciliation'] is False and data['has_more'] is False
    assert counts == {'jobs':0,'executions':0,'groups':1,'audits':1}
    assert calls == []

import pytest
from core.models import User, Canvas, CanvasAudit, Tenant, Workspace, AgentRegistry
from core.canvas_coordination_execution import admit_coordination_plan
from core.canvas_coordination_discovery import list_original_coordinations, _candidate_query
from tests.test_agent_run_outcome_join_contract import _client


def _admit(env, identity, *, actor='member-1', agents=None, task='Private original task'):
    agents = agents or ['a1']
    with env.db_session() as db:
        result = admit_coordination_plan(db, user_id=actor, canvas_id='work-canvas',
            task=task, requested_targets=agents, agent_ids=agents, operation_id=identity)
    assert result['status'] == 'verified', result
    return result['operation_id']


def _counts(env):
    with env.SessionLocal() as db:
        return tuple(db.query(model).count() for model in (AuditLog, TaskOperationRecord, AgentJob, AgentExecution, User, Tenant, Workspace, AgentRegistry))


def test_shared_canvas_discovery_does_not_become_a_supervisor_all_users_list(real_env, monkeypatch):
    _prepare(real_env, monkeypatch, admit=False)
    with real_env.SessionLocal() as db:
        other = User(id='nav-other', tenant_id='t1', workspace_id='ws1', email='nav@example.com',
                     first_name='Navigation', last_name='Peer',
                     role='team_lead', status='active', is_active=True)
        db.add(other)
        db.add(CanvasAudit(id='nav-coeditor', canvas_id='work-canvas', tenant_id='t1', user_id='nav-other',
                           canvas_type='document', action_type='update', details_json={'content':{'source_marker':'CONTEXT-SNAPSHOT'}}))
        db.commit()
        real_env.actors['nav-other'] = other
    owned = _admit(real_env, 'nav-owned')
    foreign = _admit(real_env, 'nav-foreign', actor='nav-other')
    client = _public_client(real_env)
    first = client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    assert first.status_code == 200, first.text
    assert [x['operation_id'] for x in first.json()['data']['items']] == [owned]
    assert foreign not in first.text
    other_client = _client(real_env, user_id='nav-other')
    second = other_client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    assert second.status_code == 200, second.text
    assert [x['operation_id'] for x in second.json()['data']['items']] == [foreign]
    assert owned not in second.text


@pytest.mark.parametrize('damage', ['audit', 'record', 'material', 'seal', 'malformed_receipt'])
def test_owned_integrity_gap_is_not_hidden_and_does_not_hide_healthy_navigation(real_env, monkeypatch, damage):
    _prepare(real_env, monkeypatch, admit=False)
    damaged = _admit(real_env, 'nav-damaged', task='PRIVATE-TASK-MUST-NOT-LEAK')
    healthy = _admit(real_env, 'nav-healthy', agents=['coord-own2'])
    with real_env.SessionLocal() as peer:
        audit = peer.get(AuditLog, damaged)
        record = peer.query(TaskOperationRecord).filter_by(operation_id=damaged).one()
        if damage == 'audit': peer.delete(audit)
        elif damage == 'record': peer.delete(record)
        elif damage == 'material':
            value = dict(record.result_json);value['plan'] = {**value['plan'], 'task':'TAMPERED-PRIVATE-MATERIAL'}
            record.result_json = value
        elif damage == 'seal':
            value = json.loads(audit.metadata_json);value['receipt_seal'] = 'not-a-receipt'
            audit.metadata_json = json.dumps(value)
        else: audit.metadata_json = 'not-json'
        peer.commit()
    before = _counts(real_env)
    response = _public_client(real_env).get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    assert response.status_code == 200, response.text
    data = response.json()['data']
    assert data['requires_reconciliation'] is True
    assert next(x for x in data['items'] if x['operation_id'] == healthy)['status'] == 'admitted'
    if damage in ('audit', 'seal', 'malformed_receipt'):
        assert damaged not in response.text  # No id from unsigned plan JSON.
    else:
        assert next(x for x in data['items'] if x['operation_id'] == damaged)['status'] == 'unverified'
    assert 'PRIVATE-TASK' not in response.text and 'TAMPERED-PRIVATE' not in response.text
    assert _counts(real_env) == before


def test_discovery_pages_are_bounded_stable_and_never_duplicate_a_locator(real_env, monkeypatch):
    _prepare(real_env, monkeypatch, admit=False)
    identities = {_admit(real_env, 'nav-page-'+str(n)) for n in range(3)}
    client = _public_client(real_env)
    seen = []
    for offset in range(3):
        response = client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations', params={'limit':1,'offset':offset})
        assert response.status_code == 200, response.text
        data = response.json()['data'];assert len(data['items']) == 1
        assert data['has_more'] is (offset < 2) and data['next_offset'] == offset+1
        seen.append(data['items'][0]['operation_id'])
    assert set(seen) == identities and len(set(seen)) == 3
    for params in ({'limit':0},{'limit':51},{'offset':-1}):
        assert client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations',params=params).status_code == 422


@pytest.mark.parametrize('boundary', ['foreign_canvas','foreign_actor','inactive','changed_session'])
def test_discovery_refuses_foreign_current_authority_without_locator_disclosure(real_env, monkeypatch, boundary):
    _prepare(real_env, monkeypatch, admit=False)
    original = _admit(real_env, 'nav-private-owner')
    client = _public_client(real_env)
    path = '/api/agent-coordination/canvas/work-canvas/coordination/operations'
    params = {}
    if boundary == 'foreign_canvas':
        with real_env.SessionLocal() as db:
            db.add(Canvas(id='foreign-nav',tenant_id='t2',workspace_id='ws3',created_by='admin-2',
                          name='Foreign',canvas_type='document',status='active',content={}))
            db.commit()
        path = path.replace('work-canvas','foreign-nav')
    elif boundary == 'foreign_actor': client = _client(real_env,user_id='admin-2')
    elif boundary == 'inactive':
        with real_env.SessionLocal() as peer:peer.get(User,'member-1').is_active=False;peer.commit()
    else: params = {'expected_actor_id':'another-user'}
    response = client.get(path,params=params)
    assert response.status_code in (403,404), response.text
    assert original not in response.text and 'Private original task' not in response.text


@pytest.mark.parametrize('change', ['deactivate','move_canvas'])
def test_authority_or_canvas_change_during_discovery_preserves_peer_and_withholds_results(real_env, monkeypatch, change):
    from services.canvas_context_service import CanvasContextService
    _prepare(real_env, monkeypatch, admit=False)
    original = _admit(real_env,'nav-mid-read')
    read = CanvasContextService._read_context_authority
    changed = []
    def change_after_scope(self,*args,**kwargs):
        result = read(self,*args,**kwargs)
        if not changed:
            with real_env.SessionLocal() as peer:
                if change == 'deactivate': peer.get(User,'member-1').is_active=False
                else:
                    canvas = peer.get(Canvas,'work-canvas');canvas.tenant_id='t2';canvas.workspace_id='ws3';canvas.created_by='admin-2'
                peer.commit()
            changed.append(True)
        return result
    monkeypatch.setattr(CanvasContextService,'_read_context_authority',change_after_scope)
    before = _counts(real_env)
    response = _public_client(real_env).get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    assert response.status_code in (403,404,409),response.text
    assert original not in response.text and _counts(real_env) == before
    with real_env.SessionLocal() as db:
        if change == 'deactivate':assert db.get(User,'member-1').is_active is False
        else:assert db.get(Canvas,'work-canvas').tenant_id == 't2' and db.get(Canvas,'work-canvas').created_by == 'admin-2'


def test_personal_null_scope_discovery_is_exact_and_does_not_provision_rows(real_env, monkeypatch):
    with real_env.SessionLocal() as db:
        db.add(Tenant(id='default',name='Personal',subdomain='nav-personal'))
        db.add(Workspace(id='default',name='Personal',tenant_id='default'))
        actor=db.get(User,'member-1');actor.tenant_id=None;actor.workspace_id=None
        agent=db.get(AgentRegistry,'a1');agent.tenant_id=None;agent.workspace_id=None;db.commit()
        real_env.actors['member-1']=actor
    _prepare(real_env,monkeypatch,scope=('default','default'),admit=False)
    original=_admit(real_env,'nav-personal')
    before=_counts(real_env)
    response=_public_client(real_env).get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    assert response.status_code==200,response.text
    assert [x['operation_id'] for x in response.json()['data']['items']]==[original]
    assert response.json()['data']['requires_reconciliation'] is False and _counts(real_env)==before


def test_discovery_emits_no_dml_and_preserves_unrelated_dirty_caller_edit(real_env, monkeypatch):
    from sqlalchemy import event
    _prepare(real_env,monkeypatch,admit=False);_admit(real_env,'nav-pure')
    statements=[]
    def capture(conn,cursor,statement,*args):statements.append(statement.strip().split()[0].lower())
    with real_env.SessionLocal() as caller:
        actor=caller.get(User,'member-1');actor.first_name='Caller-owned edit'
        event.listen(real_env.engine,'before_cursor_execute',capture)
        try:result=list_original_coordinations(caller,user_id='member-1',canvas_id='work-canvas')
        finally:event.remove(real_env.engine,'before_cursor_execute',capture)
        assert result['status']=='verified',result
        assert actor in caller.dirty and actor.first_name=='Caller-owned edit'
        assert not {'insert','update','delete','replace'} & set(statements),statements
        with real_env.SessionLocal() as fresh:assert fresh.get(User,'member-1').first_name!='Caller-owned edit'
        caller.commit()
    with real_env.SessionLocal() as fresh:assert fresh.get(User,'member-1').first_name=='Caller-owned edit'


def test_selected_read_refuses_changed_expected_user_before_original_disclosure(real_env,monkeypatch):
    _prepare(real_env,monkeypatch,admit=False);original=_admit(real_env,'nav-selected')
    response=_public_client(real_env).get('/api/agent-coordination/canvas/work-canvas/coordination/operations/'+original,
                                        params={'expected_actor_id':'another-user'})
    assert response.status_code==403,response.text
    assert 'Private original task' not in response.text


def test_discovery_query_uses_existing_json_mechanism_for_both_supported_dialects():
    from sqlalchemy import create_mock_engine
    from sqlalchemy.orm import Session
    actor={'id':'member-1','tenant_id':'t1','workspace_id':'ws1','raw_tenant_id':'t1','raw_workspace_id':'ws1'}
    for dialect in ('sqlite','postgresql'):
        engine=create_mock_engine(dialect+'://',lambda *args,**kwargs:None)
        with Session(bind=engine) as db:
            sql=str(_candidate_query(db,actor,'work-canvas').statement.compile(dialect=engine.dialect))
        if dialect=='sqlite':assert 'json_valid' in sql and 'json_extract(' in sql and 'AS JSON' not in sql
        else:assert 'jsonb_extract_path_text' in sql and 'AS JSON' in sql and 'AS JSONB' in sql and 'json_valid' not in sql


def test_pending_finalization_is_unverified_navigation_not_permission_for_a_new_copy(real_env,monkeypatch):
    import core.canvas_coordination_discovery as discovery
    _prepare(real_env,monkeypatch,admit=False);original=_admit(real_env,'nav-unfinalized')
    def waiting_for_receipt(db,**kwargs):
        return {'status':'verified','canvas_id':'work-canvas','data':{
            'status':'pending_finalization','success':False,
            'do_not_repeat':True,'requires_reconciliation':True}}
    monkeypatch.setattr(discovery,'read_original_coordination',waiting_for_receipt)
    response=_public_client(real_env).get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    assert response.status_code==200,response.text
    data=response.json()['data']
    assert data['items'][0]['operation_id']==original
    assert data['items'][0]['status']=='unverified'
    assert data['requires_reconciliation'] is True
