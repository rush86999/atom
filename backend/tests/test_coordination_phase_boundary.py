"""Private phase declaration requires fresh original proof, not body data."""
from contextvars import copy_context
import pytest
from core.governance_tier import admitted_action_boundary,admitted_coordination_phase


def phase(**overrides):
 values={'agent_id':'a','workspace_id':'ws','tenant_id':None,**overrides}
 return admitted_coordination_phase(None,**values)

def test_no_phase_without_private_admission_boundary():
 assert phase()==(False,None,None)

@pytest.mark.parametrize('kind',['descriptor','topology'])
def test_original_phase_is_independent_of_mutable_context_and_refreshes_proof(kind):
 state={'tier':'intern'}
 context={'_trusted_coordination_phase':kind}
 with admitted_action_boundary(agent_id='a',workspace_id='ws',tenant_id=None,verify=lambda db:state['tier'],coordination_phase=context['_trusted_coordination_phase']):
  context['_trusted_coordination_phase']='forged'
  assert phase()==(True,kind,'intern')
  state['tier']=None
  assert phase()==(True,kind,None)

@pytest.mark.parametrize('changes',[{'workspace_id':'other'},{'tenant_id':'other'}])
def test_phase_declaration_cannot_be_used_under_a_different_scope(changes):
 with admitted_action_boundary(agent_id='a',workspace_id='ws',tenant_id=None,verify=lambda db:'intern',coordination_phase='descriptor'):
  assert phase(**changes)==(True,'descriptor',None)
  assert phase(agent_id='other')==(False,None,None)

def test_copied_context_cannot_keep_live_phase_proof_after_runner_exit():
 with admitted_action_boundary(agent_id='a',workspace_id='ws',tenant_id=None,verify=lambda db:'intern',coordination_phase='topology'):
  copied=copy_context()
  assert copied.run(phase)==(True,'topology','intern')
 assert copied.run(phase)==(True,'topology',None)
 assert phase()==(False,None,None)

def test_legacy_boundary_has_no_planning_phase_or_implicit_maturity_grant():
 with admitted_action_boundary(agent_id='a',workspace_id='ws',tenant_id=None,verify=lambda db:'student'):
  assert phase()==(True,None,'student')

@pytest.mark.parametrize('kind',['work','unknown',False,{}])
def test_unknown_server_phase_is_refused(kind):
 with pytest.raises(ValueError):
  with admitted_action_boundary(agent_id='a',workspace_id='ws',tenant_id=None,verify=lambda db:'intern',coordination_phase=kind):pass
