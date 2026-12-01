"""Enabled topology planning must enter the existing durable execution boundary."""
import json
from core.models import AgentJob,AgentExecution,TaskOperationRecord
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_canvas_coordination_public_work import _public_client


def test_enabled_embedding_planning_has_original_durable_execution(real_env,monkeypatch,tmp_path):
 import core.dytopo_router as topology
 from core.llm_service import LLMService
 monkeypatch.setattr(topology,'DYTOPO_ROUTING_ENABLED',True)
 task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
 observations=[]
 # Keep the real service and its mandatory structured-response signature.
 # Only the physical embedding work is controlled: no provider is contacted.
 async def embeddings(self,texts,model='text-embedding-3-small',workspace_id=None,tenant_id=None):
  with real_env.SessionLocal() as db:
   observations.append({'batch_size':len(texts),'jobs':db.query(AgentJob).count(),
    'executions':db.query(AgentExecution).count(),'plans':db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').count()})
  return [[1.0,0.0] for _ in texts]
 monkeypatch.setattr(LLMService,'generate_embeddings_batch',embeddings)
 response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
  params={'task':task,'coordination_strategy':'dynamic','operation_id':'dynamic-admitted-embeddings'},
  json=['a1','coord-own2'])
 evidence={'http':response.status_code,'body':response.json(),'observations':observations,'specialist_calls':calls}
 (tmp_path/'dynamic-planning-admission.json').write_text(json.dumps(evidence,indent=2)+'\n')
 assert observations,evidence
 assert all(x['jobs'] and x['executions'] and x['plans'] for x in observations),evidence
