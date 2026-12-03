"""Actual public read isolation probes; existing auth/SQLite fixture, no model."""
import pytest
from core.models import AgentExecution, AgentRegistry, Tenant, Workspace
from tests.test_autodev_review_routes import env


def _peer(Session, *, foreign_tenant):
    with Session() as db:
        tenant = 'tenant-peer' if foreign_tenant else 'tenant-1'
        if foreign_tenant:
            db.add(Tenant(id=tenant, name='Synthetic Peer', subdomain='synthetic-peer'))
            db.flush()
        db.add(Workspace(id='workspace-peer', tenant_id=tenant, name='Synthetic Peer'))
        db.flush()
        db.add(AgentRegistry(id='peer-agent', tenant_id=tenant, workspace_id='workspace-peer',
            name='Synthetic Peer Agent', category='Operations', module_path='agents.peer', class_name='Peer'))
        db.flush()
        db.add(AgentExecution(id='peer-execution', agent_id='peer-agent', tenant_id=tenant,
            workspace_id='workspace-peer', status='completed', metadata_json={'tool_errors':[
                {'signature':'synthetic.private_tool', 'error':'synthetic peer-only diagnostic',
                 'at':'2026-12-03T00:00:00'}]}))
        db.commit()


@pytest.mark.parametrize('foreign_tenant',[False,True],ids=['foreign-workspace','foreign-tenant'])
def test_public_tool_error_history_refuses_foreign_agent(env, foreign_tenant):
    Session,client=env
    _peer(Session,foreign_tenant=foreign_tenant)
    response=client.get('/api/autodev/tool-errors',params={'agent_id':'peer-agent'})
    assert response.status_code in (403,404), {'status':response.status_code,'body':response.json()}
    assert 'synthetic peer-only diagnostic' not in response.text
    with Session() as db:
        assert db.get(AgentExecution,'peer-execution').metadata_json['tool_errors'][0]['error']=='synthetic peer-only diagnostic'


def test_public_tool_error_history_filters_frozen_foreign_execution(env):
    Session,client=env
    _peer(Session,foreign_tenant=False)
    with Session() as db:
        # The current agent is visible, but an execution retains its original
        # foreign workspace after relocation/shared-agent use. Current registry
        # visibility must not relabel that execution's historical scope.
        db.get(AgentExecution,'peer-execution').agent_id='agent-1'
        for identity in ('exec-1','exec-2'):
            db.get(AgentExecution,identity).workspace_id='workspace-1'
        db.commit()
    response=client.get('/api/autodev/tool-errors',params={'agent_id':'agent-1'})
    assert response.status_code==200,response.text
    body=response.json()['data']
    assert 'synthetic peer-only diagnostic' not in response.text,body
    assert body['count']==1 and body['tool_errors'][0]['count']==2,body


def test_public_tool_error_history_keeps_authorized_aggregation(env):
    Session,client=env
    with Session() as db:
        for identity in ('exec-1','exec-2'):
            db.get(AgentExecution,identity).workspace_id='workspace-1'
        db.commit()
    response=client.get('/api/autodev/tool-errors',params={'agent_id':'agent-1'})
    assert response.status_code==200,response.text
    body=response.json()['data']
    assert body['count']==1 and body['tool_errors'][0]['count']==2,body
    assert body['tool_errors'][0]['signature']=='outlook.search_emails'
    assert body['tool_errors'][0]['last_error']=="400 '@' again"
