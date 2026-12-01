import json
import pytest
from core.models import AgentExecution
from core.react_models import ReActStep
from tests.test_agent_run_outcome_join_contract import real_env,_run,_client

@pytest.mark.parametrize('long',[False,True])
def test_real_worker_job_readback_keeps_complete_answer(real_env,monkeypatch,tmp_path,long):
 expected=('Synthetic section: useful result.\n'*80+'FINAL-DELIVERABLE-MARKER') if long else 'Short synthetic result.'
 calls=[]
 async def reasoning(self,*args,**kwargs):
  calls.append(True)
  return ReActStep(thought='Synthetic output durability',final_answer=expected)
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
 first=_run(real_env,parameters={'sync':True,'task_input':'Synthetic complete deliverable'},operation_id='complete-output-original')
 assert first.status_code==200,first.text
 data=first.json()['data'];assert data['result']['output']==expected,first.text
 recovered=_client(real_env).get('/api/agents/a1/jobs/'+data['job_id'])
 with real_env.SessionLocal() as db:
  execution=db.get(AgentExecution,data['execution_id'])
  capture={'long':long,'post_status':first.status_code,'read_status':recovered.status_code,'expected_characters':len(expected),'summary_characters':len(execution.output_summary or ''),'metadata_keys':sorted((execution.metadata_json or {}).keys()),'returned':recovered.json(),'reasoning_calls':len(calls)}
 (tmp_path/'full-output-readback.json').write_text(json.dumps(capture,indent=2)+'\n')
 assert recovered.status_code==200,recovered.text
 assert recovered.json()['data']['result']['output']==expected,recovered.text
 assert len(calls)==1
