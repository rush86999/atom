"""An identical accepted answer reconciles a lost parent join, never repeats work."""
import json
import pytest
from core.models import AgentJob, AgentExecution, User, Canvas, AuditLog
from core.canvas_coordination_execution import read_original_coordination, FINAL_ACTION
from tests.test_agent_run_outcome_join_contract import real_env, _client
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_coordination_phase_resume import _public_dynamic_wait


@pytest.mark.parametrize('waiting_agent',['coord-own2','a1'])
@pytest.mark.parametrize('peer_change',[None,'actor','canvas'])
def test_public_answer_replay_recovers_lost_original_join(real_env,monkeypatch,tmp_path,waiting_agent,peer_change):
 import core.canvas_coordination_execution as controller
 report,row,execution,receipt,work,inputs,planning,outcomes,waits=_public_dynamic_wait(real_env,monkeypatch,waiting_agent)
 real_join=controller.continue_after_information_wait
 async def lost_join(**kwargs):raise RuntimeError('Controlled parent join interruption')
 monkeypatch.setattr(controller,'continue_after_information_wait',lost_join)
 client=_client(real_env);url='/api/agents/'+waiting_agent+'/jobs/'+row['job_id']+'/answer'
 answer={'answer':'Reference R42','correlation_id':receipt['correlation_id']}
 first=client.post(url,json=answer)
 assert first.status_code==200 and first.json()['data']['already_resumed'] is True,first.text
 assert first.json()['data']['coordination']['requires_reconciliation'] is True
 assert first.json()['data']['coordination']['status']=='unavailable'
 before_work=list(work);before_planning=list(planning)
 with real_env.SessionLocal() as db:before_count=db.query(AgentJob).count()
 if peer_change:
  with real_env.SessionLocal() as peer:
   if peer_change=='actor':peer.get(User,'member-1').status='inactive'
   else:peer.get(Canvas,'work-canvas').content={'peer_source':'changed after settled child'}
   peer.commit()
 joined=[]
 async def restored_join(**kwargs):
  joined.append(kwargs);return await real_join(**kwargs)
 monkeypatch.setattr(controller,'continue_after_information_wait',restored_join)
 replay=client.post(url,json=answer)
 with real_env.db_session() as db:final=read_original_coordination(db,user_id='member-1',operation_id=report['operation_id'])
 (tmp_path/'accepted-answer-parent-replay.json').write_text(json.dumps({'first':first.json(),'replay_http':replay.status_code,'replay':replay.json(),'final':final,'work':work,'planning':planning,'peer_change':peer_change},indent=2)+'\n')
 if peer_change:
  assert final['status']!='verified',final
  assert work==before_work and planning==before_planning
  if replay.status_code==200:
   assert replay.json()['data']['coordination']['status']!='verified'
  else:assert replay.status_code in (403,404,409),replay.text
  with real_env.SessionLocal() as db:
   assert db.query(AgentJob).count()==db.query(AgentExecution).count()==before_count
   if peer_change=='actor':assert db.get(User,'member-1').status=='inactive'
   else:assert db.get(Canvas,'work-canvas').content=={'peer_source':'changed after settled child'}
  return
 assert replay.status_code==200,replay.text
 assert replay.json()['data']['coordination']['status']=='verified',replay.text
 assert final['status']=='verified' and final['data']['status']=='completed',final
 assert work==outcomes==['coord-own2','a1'] and len(planning)==4 and waits==[waiting_agent]
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==5
  assert json.loads(db.get(AgentJob,row['job_id']).result_summary)['execution_id']==execution
  assert db.query(AuditLog).filter_by(action=FINAL_ACTION).count()==1
 again=client.post(url,json=answer);assert again.status_code==200 and again.json()['data']['already_resumed'] is True
 changed=client.post(url,json=dict(answer,answer='Different late fact'));assert changed.status_code==409
 assert work==['coord-own2','a1'] and len(planning)==4
