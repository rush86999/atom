import os,json
from pathlib import Path
from core.models import AgentJob,AgentExecution
from tests.test_agent_run_outcome_join_contract import real_env,_client
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_coordination_phase_resume import _public_dynamic_wait

def test_hard_exit_after_child_commit(real_env,monkeypatch):
 import core.canvas_coordination_execution as controller
 report,row,execution,receipt,work,inputs,planning,outcomes,waits=_public_dynamic_wait(real_env,monkeypatch,'coord-own2')
 async def hard_exit(**kwargs):
  with real_env.SessionLocal() as db:
   assert db.get(AgentJob,row['job_id']).status=='success'
   assert db.query(AgentJob).count()==db.query(AgentExecution).count()==4
  Path(os.environ['CRASH_RECORD']).write_text(json.dumps({'database':str(real_env.engine.url.database),'operation_id':report['operation_id'],'job_id':row['job_id'],'execution_id':execution,'original_work':work,'planning_calls':planning,'job_status':'success','expected_exit':79})+'\n')
  os._exit(79)
 monkeypatch.setattr(controller,'continue_after_information_wait',hard_exit)
 _client(real_env).post('/api/agents/coord-own2/jobs/'+row['job_id']+'/answer',json={'answer':'Reference R42','correlation_id':receipt['correlation_id']})
 raise AssertionError('Hard exit hook did not run')
