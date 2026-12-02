"""A revoked admitted actor cannot turn an in-flight answer into success."""
import json
import pytest
from core.models import AgentJob,User
from core.react_models import ReActStep
from tests.test_agent_run_outcome_join_contract import real_env,_run
from tests.test_agent_complete_output_readback import no_network_transport

@pytest.mark.parametrize('revoke',[False,True])
def test_inflight_final_answer_rechecks_original_actor(real_env,monkeypatch,tmp_path,revoke):
    calls=[]
    async def reasoning(self,*args,**kwargs):
        calls.append(self.id)
        if revoke:
            with real_env.SessionLocal() as db:
                db.get(User,'member-1').is_active=False
                db.commit()
        return ReActStep(thought='Controlled in-flight answer',final_answer='Controlled answer')
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
    response=_run(real_env,parameters={'sync':True,'task_input':'Controlled final answer'},operation_id='inflight-final-'+str(revoke))
    with real_env.SessionLocal() as db:
        jobs=[j.status for j in db.query(AgentJob).all()]
        active=db.get(User,'member-1').is_active
    evidence={'revoke':revoke,'http':response.status_code,'body':response.json(),'calls':calls,'jobs':jobs,'actor_active':active}
    (tmp_path/'reasoning-boundary.json').write_text(json.dumps(evidence,indent=2)+'\n')
    assert calls==['a1'],evidence
    assert active is (not revoke),evidence
    if revoke:
        assert response.status_code!=200 and jobs==['failed'],evidence
        assert response.json().get('data',{}).get('outcome')!='success',evidence
    else:
        assert response.status_code==200 and jobs==['success'],evidence
