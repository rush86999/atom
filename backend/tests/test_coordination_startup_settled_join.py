"""Startup must reconcile the original team after a settled child loses its join."""
import asyncio
import json
import pytest
from core.models import AgentJob, AgentExecution, AuditLog, User, Canvas
from core.canvas_coordination_execution import read_original_coordination, FINAL_ACTION
from tests.test_agent_run_outcome_join_contract import real_env, _client
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_coordination_phase_resume import _public_dynamic_wait

@pytest.mark.parametrize('waiting_agent', ['coord-own2', 'a1'])
@pytest.mark.parametrize('peer_change', [None, 'actor', 'canvas', 'execution', 'proxy_demoted', 'proxy_inactive', 'proxy_valid'])
def test_startup_recovers_settled_child_without_answer_replay(real_env, monkeypatch, tmp_path, waiting_agent, peer_change):
 import core.canvas_coordination_execution as controller
 import core.database as database
 from core.information_wait import drain_accepted_information_waits
 report,row,execution,receipt,work,inputs,planning,outcomes,waits = _public_dynamic_wait(real_env,monkeypatch,waiting_agent)
 real_join = controller.continue_after_information_wait
 async def interrupted(**kwargs):
  raise RuntimeError('Controlled loss after child settlement, before parent join')
 monkeypatch.setattr(controller,'continue_after_information_wait',interrupted)
 answerer = 'member-1'
 if peer_change and peer_change.startswith('proxy_'):
  with real_env.SessionLocal() as db:
   proxy=User(id='startup-proxy',email='startup-proxy@example.com',first_name='Startup',last_name='Proxy',role='admin',status='active',is_active=True,tenant_id='t1',workspace_id='ws1')
   db.add(proxy);db.commit();real_env.actors[proxy.id]=proxy
  answerer='startup-proxy'
 answered = _client(real_env,user_id=answerer).post('/api/agents/'+waiting_agent+'/jobs/'+row['job_id']+'/answer',json={'answer':'Reference R42','correlation_id':receipt['correlation_id']})
 assert answered.status_code == 200, answered.text
 with real_env.SessionLocal() as db:
  assert db.get(AgentJob,row['job_id']).status == 'success'
  before = read_original_coordination(db,user_id='member-1',operation_id=report['operation_id'])
  assert before.get('data',{}).get('status') != 'completed', before
 monkeypatch.setattr(controller,'continue_after_information_wait',real_join)
 monkeypatch.setattr(database,'engine',real_env.engine)
 monkeypatch.setattr(database,'SessionLocal',real_env.SessionLocal)
 before_work, before_planning = list(work), list(planning)
 with real_env.SessionLocal() as peer:
  if peer_change == 'actor': peer.get(User,'member-1').status = 'inactive'
  elif peer_change == 'canvas': peer.get(Canvas,'work-canvas').content = {'peer':'changed after settlement'}
  elif peer_change == 'proxy_demoted': peer.get(User,'startup-proxy').role='member'
  elif peer_change == 'proxy_inactive': peer.get(User,'startup-proxy').is_active=False
  elif peer_change == 'execution':
   job = peer.get(AgentJob,row['job_id'])
   material = json.loads(job.result_summary)
   material['execution_id'] = 'foreign-execution'
   job.result_summary = json.dumps(material)
  peer.commit()
  before_jobs = peer.query(AgentJob).count()
 import api.agent_routes as routes
 def forbidden_wait_claim(*args,**kwargs):
  raise AssertionError('Settled validation must not claim or redispatch the child')
 monkeypatch.setattr(routes,'_claim_waiting_job_for_resume',forbidden_wait_claim)
 recovered = asyncio.run(drain_accepted_information_waits(batch_size=1))
 with real_env.SessionLocal() as db:
  final = read_original_coordination(db,user_id='member-1',operation_id=report['operation_id'])
  counts = {'jobs':db.query(AgentJob).count(),'executions':db.query(AgentExecution).count(),'receipts':db.query(AuditLog).filter_by(action=FINAL_ACTION).count()}
 (tmp_path/'startup-original-team.json').write_text(json.dumps({'before':before,'recovery':recovered,'final':final,'counts':counts,'work':work},indent=2)+'\n')
 if peer_change and peer_change != 'proxy_valid':
  assert (final.get('data') or {}).get('status') != 'completed', final
  assert work == before_work and planning == before_planning
  assert counts == {'jobs':before_jobs,'executions':before_jobs,'receipts':0}
  with real_env.SessionLocal() as peer:
   if peer_change == 'actor': assert peer.get(User,'member-1').status == 'inactive'
   elif peer_change == 'canvas': assert peer.get(Canvas,'work-canvas').content == {'peer':'changed after settlement'}
   elif peer_change == 'proxy_demoted': assert peer.get(User,'startup-proxy').role=='member'
   elif peer_change == 'proxy_inactive': assert peer.get(User,'startup-proxy').is_active is False
   else: assert json.loads(peer.get(AgentJob,row['job_id']).result_summary)['execution_id'] == 'foreign-execution'
  return
 assert final['status'] == 'verified' and final['data']['status'] == 'completed', final
 assert counts == {'jobs':5,'executions':5,'receipts':1}
 assert work == outcomes == ['coord-own2','a1'] and len(planning)==4
 assert asyncio.run(drain_accepted_information_waits(batch_size=1))['resumed'] == 0
 assert work == ['coord-own2','a1'] and len(planning)==4
