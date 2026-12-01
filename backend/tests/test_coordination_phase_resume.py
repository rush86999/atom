"""A resumed business job must not be mistaken for its same-agent planning job."""
import json
import pytest
from core.generic_agent import GenericAgent
from core.governance_tier import admitted_coordination_declaration
from core.react_models import ReActStep, InformationWaitRequest
from core.models import AgentJob, AgentExecution, AuditLog, TaskOperationRecord
from core.canvas_coordination_execution import read_original_coordination
from tests.test_agent_run_outcome_join_contract import real_env, _client
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_coordination_planning_composed import prepare_planning_world
from tests.test_canvas_coordination_public_work import _public_client


def _public_dynamic_wait(real_env,monkeypatch,waiting_agent):
 import core.dytopo_router as topology
 monkeypatch.setattr(topology,'DYTOPO_ROUTING_ENABLED',True)
 task,work,inputs,planning,snapshots,uncertain,outcomes,entries,audits=prepare_planning_world(real_env,monkeypatch)
 original=GenericAgent._react_step
 waits=[]
 async def reasoning(self,*args,**kwargs):
  context=args[3] if len(args)>3 else kwargs.get('context',{})
  if admitted_coordination_declaration(agent_id=self.id) is None and self.id==waiting_agent:
   if not context.get('information_wait_resume'):
    waits.append(self.id)
    return ReActStep(thought='One required fact is missing',information_wait=InformationWaitRequest(question='What is the required reference?',missing_fact='reference'))
   assert context.get('information_answer')=='Reference R42'
  return await original(self,*args,**kwargs)
 monkeypatch.setattr(GenericAgent,'_react_step',reasoning)
 client=_public_client(real_env)
 response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'dynamic','operation_id':'phase-resume-'+waiting_agent},json=['a1','coord-own2'])
 assert response.status_code==200,response.text
 report=response.json()['data'];assert report['status']=='waiting',report
 assert all(row['status']=='success' for row in report['planning_results'])
 row=next(row for row in report['agent_results'] if row['agent_id']==waiting_agent)
 with real_env.SessionLocal() as db:
  job=db.get(AgentJob,row['job_id']);payload=json.loads(job.result_summary);execution=payload['execution_id'];receipt=payload['wait_receipt']
  assert db.query(AgentJob).filter_by(agent_id=waiting_agent).count()>=2
 return report,row,execution,receipt,work,inputs,planning,outcomes,waits


@pytest.mark.parametrize('waiting_agent',['coord-own2','a1'])
@pytest.mark.parametrize('mismatch',[None,'wrong_execution','planning_execution','planning_job','foreign_agent'])
def test_public_dynamic_answer_joins_exact_business_execution(real_env,monkeypatch,tmp_path,waiting_agent,mismatch):
 report,row,execution,receipt,work,inputs,planning,outcomes,waits=_public_dynamic_wait(real_env,monkeypatch,waiting_agent)
 if mismatch:
  import asyncio
  from core.canvas_coordination_execution import continue_after_information_wait
  planned=next(x for x in report['planning_results'] if x['agent_id']==waiting_agent and x['phase']=='descriptor')
  def snapshot():
   with real_env.SessionLocal() as db:
    return json.dumps({'jobs':[(j.id,j.status,j.result_summary) for j in db.query(AgentJob).order_by(AgentJob.id)],
      'executions':[(e.id,e.status,e.metadata_json) for e in db.query(AgentExecution).order_by(AgentExecution.id)],
      'audits':[(a.id,a.action,a.metadata_json) for a in db.query(AuditLog).order_by(AuditLog.id)],
      'groups':[(g.id,g.status,g.result_json) for g in db.query(TaskOperationRecord).order_by(TaskOperationRecord.id)]},sort_keys=True)
  before=snapshot();before_work=list(work);before_planning=list(planning)
  result=asyncio.run(continue_after_information_wait(bind=real_env.engine,actor_id='member-1',
    agent_id='foreign-agent' if mismatch=='foreign_agent' else waiting_agent,
    job_id=planned['job_id'] if mismatch=='planning_job' else row['job_id'],
    execution_id='foreign-execution' if mismatch=='wrong_execution' else planned['execution_id'] if mismatch=='planning_execution' else execution))
  assert result['status']=='committed_unverified' and result['verification']['replay']=='do_not_repeat',result
  assert snapshot()==before and work==before_work and planning==before_planning
  return
 public=_client(real_env)
 answer={'answer':'Reference R42','correlation_id':receipt['correlation_id']}
 answered=public.post('/api/agents/'+waiting_agent+'/jobs/'+row['job_id']+'/answer',json=answer)
 with real_env.db_session() as db:
  final=read_original_coordination(db,user_id='member-1',operation_id=report['operation_id'])
 (tmp_path/'public-dynamic-answer.json').write_text(json.dumps({'initial':report,'answer_status':answered.status_code,'answer_body':answered.json(),'final':final,'planning_calls':planning,'work_calls':work,'waits':waits},indent=2)+'\n')
 assert answered.status_code==200,answered.text
 assert final['status']=='verified' and final['data']['status']=='completed',final
 assert work==['coord-own2','a1'] and outcomes==work
 assert len(planning)==4 and waits==[waiting_agent]
 assert inputs['a1']['prior_specialist_outputs']==[{'agent_id':'coord-own2','output':'Actual controlled output: coord-own2'}]
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==5
  assert json.loads(db.get(AgentJob,row['job_id']).result_summary)['execution_id']==execution
 replay=public.post('/api/agents/'+waiting_agent+'/jobs/'+row['job_id']+'/answer',json=answer)
 assert replay.status_code==200 and replay.json()['data'].get('already_resumed') is True,replay.text
 assert work==['coord-own2','a1'] and len(planning)==4
