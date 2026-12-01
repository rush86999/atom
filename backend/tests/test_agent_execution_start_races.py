"""Controlled real public-worker interleavings around canonical execution start."""
import json
import copy
import pytest
from core.models import AgentExecution, AgentJob
from core.generic_agent import GenericAgent
from core.react_models import ReActStep
from tests.test_agent_run_outcome_join_contract import real_env, _run
from tests.test_agent_complete_output_readback import no_network_transport

@pytest.mark.parametrize('peer_scope', ['foreign', 'same'])
def test_peer_execution_before_start_is_preserved_without_reasoning(real_env, monkeypatch, peer_scope):
    original = GenericAgent._persist_execution_record
    peers = []; calls = []; snapshots = {}
    async def persist(self, input_text, result, context=None, **kwargs):
        if kwargs.get('starting'):
            identity = context['execution_id']
            with real_env.SessionLocal() as db:
                row = AgentExecution(id=identity, agent_id=self.id, workspace_id=self.workspace_id,
                    tenant_id='foreign' if peer_scope=='foreign' else self.tenant_id,
                    status='completed', output_summary='PEER-WINNER', metadata_json={'peer':'preserve'})
                db.add(row); db.commit(); peers.append(identity)
                snapshots[identity] = copy.deepcopy(row.metadata_json)
        return await original(self, input_text, result, context, **kwargs)
    async def reasoning(self, *args, **kwargs):
        calls.append(True)
        return ReActStep(thought='must not execute', final_answer='UNAUTHORIZED')
    monkeypatch.setattr(GenericAgent, '_persist_execution_record', persist)
    monkeypatch.setattr(GenericAgent, '_react_step', reasoning)
    response = _run(real_env, parameters={'sync':True,'task_input':'Controlled start race'}, operation_id='start-peer')
    assert len(peers)==1, response.text
    assert calls==[]
    with real_env.SessionLocal() as db:
        row=db.get(AgentExecution, peers[0])
        assert row.status=='completed' and row.output_summary=='PEER-WINNER'
        assert row.metadata_json==snapshots[peers[0]]
        assert row.metadata_json['peer']=='preserve'
        assert db.query(AgentExecution).count()==1


def test_deleted_owned_execution_is_not_recreated_by_final_writer(real_env, monkeypatch):
    calls=[]; ids=[]
    async def reasoning(self, *args, **kwargs):
        with real_env.SessionLocal() as db:
            row=db.query(AgentExecution).one()
            assert row.status=='running'
            identity=row.id; ids.append(identity)
            job=db.query(AgentJob).one()
            assert json.loads(job.result_summary)['execution_start_recorded']==identity
            db.delete(row); db.commit()
        calls.append(True)
        return ReActStep(thought='controlled disappearing execution',final_answer='MUST-NOT-CERTIFY')
    monkeypatch.setattr(GenericAgent, '_react_step', reasoning)
    response=_run(real_env, parameters={'sync':True,'task_input':'Controlled missing row'}, operation_id='start-delete')
    assert len(calls)==1, response.text
    with real_env.SessionLocal() as db:
        assert db.get(AgentExecution,ids[0]) is None
        assert db.query(AgentJob).count()==1
        assert db.query(AgentJob).one().status != 'success'
    assert response.status_code != 200 or response.json().get('data',{}).get('result',{}).get('status') not in ('success','completed')
