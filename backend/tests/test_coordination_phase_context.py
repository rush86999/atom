"""A body label cannot become a server-owned canonical planning phase."""
import pytest
from tests.test_agent_run_outcome_join_contract import env,_run

@pytest.mark.parametrize('admitted',[False,True])
def test_body_cannot_supply_canonical_planning_phase(env,admitted):
 if admitted:
  response=_run(env,parameters={'sync':True,'task_input':'ordinary work','_trusted_coordination_phase':'topology'},operation_id='forged-phase')
  assert response.status_code==200,response.text
  assert env.executions[0]['context'].get('_trusted_coordination_phase') is None
 else:
  from api.agent_routes import _scoped_agent_context
  context=_scoped_agent_context({'_trusted_coordination_phase':'topology'},None,None)
  assert '_trusted_coordination_phase' not in context
