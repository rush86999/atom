import json
import pytest
from core.models import User,UserRole
from tests.test_agent_run_outcome_join_contract import real_env,_client
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_coordination_phase_resume import _public_dynamic_wait

@pytest.mark.parametrize('lose_join',[False,True])
def test_proxy_answer_does_not_bypass_owner_only_group_read(real_env,monkeypatch,tmp_path,lose_join):
 import core.canvas_coordination_execution as controller
 report,row,execution,receipt,work,inputs,planning,outcomes,waits=_public_dynamic_wait(real_env,monkeypatch,'coord-own2')
 with real_env.SessionLocal() as db:
  proxy=User(id='proxy-admin',email='proxy@example.com',first_name='Proxy',last_name='Admin',role=UserRole.ADMIN.value,status='active',is_active=True,tenant_id='t1',workspace_id='ws1')
  db.add(proxy);db.commit();real_env.actors['proxy-admin']=proxy
 client=_client(real_env,user_id='proxy-admin')
 denied=client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations/'+report['operation_id'])
 assert denied.status_code!=200,denied.text
 original=controller.continue_after_information_wait
 if lose_join:
  async def interrupt(**kwargs):raise RuntimeError('Controlled parent interruption')
  monkeypatch.setattr(controller,'continue_after_information_wait',interrupt)
 answer={'answer':'Reference R42','correlation_id':receipt['correlation_id']}
 url='/api/agents/coord-own2/jobs/'+row['job_id']+'/answer'
 response=client.post(url,json=answer)
 if lose_join:
  monkeypatch.setattr(controller,'continue_after_information_wait',original)
  response=client.post(url,json=answer)
 (tmp_path/'proxy-parent-response.json').write_text(json.dumps({'direct_group_read':denied.status_code,'answer_http':response.status_code,'answer':response.json()},indent=2)+'\n')
 assert response.status_code==200,response.text
 parent=response.json()['data'].get('coordination') or {}
 assert 'data' not in parent and 'operation_id' not in parent,'Proxy received owner-only group material through answer route'
 assert work==['coord-own2','a1']
