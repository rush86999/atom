"""Pure migration/schema controls; these do not certify dynamic execution."""
import pytest
from pydantic import ValidationError
from core.coordination_planning import DynamicDescriptor,coordination_children

ROOT='agent:canvas-coordinate:phase-root'
ROSTER=['agent one','peer:opaque']
LEGACY=[{'agent_id':'agent one','operation_id':'0119e7e9-78d6-53f6-8e67-e7f67f71d058','execution_id':'3bdd04ef-f3f4-510e-8b54-9e225cc9cbb1'},
 {'agent_id':'peer:opaque','operation_id':'87f0165e-51e7-50d3-a4ab-b401ae7de942','execution_id':'b877d5f6-5918-52f4-a9d9-7327d6ba97f6'}]

def test_legacy_child_identity_material_is_unchanged():
 assert coordination_children(ROOT,ROSTER)==LEGACY

def test_dynamic_prefix_is_stable_distinct_and_preserves_original_work():
 children=coordination_children(ROOT,ROSTER,dynamic=True)
 assert [x.get('phase','work') for x in children]==['descriptor','descriptor','topology','work','work']
 assert children[-2:]==LEGACY and [x['agent_id'] for x in children[:2]]==ROSTER
 assert children[2]['agent_id']==ROSTER[0]
 ids=[x[k] for x in children for k in ['operation_id','execution_id']]
 assert len(ids)==len(set(ids))
 assert coordination_children(ROOT,ROSTER,dynamic=True)==children
 children[0]['agent_id']='changed-local-copy'
 assert coordination_children(ROOT,ROSTER,dynamic=True)[0]['agent_id']==ROSTER[0]

def test_single_agent_needs_no_topology_phase_and_opaque_ids_are_not_trimmed():
 assert coordination_children(ROOT,[' a '],dynamic=True)==coordination_children(ROOT,[' a '])
 assert coordination_children(ROOT,[' a ','a'],dynamic=True)[0]['agent_id']==' a '

@pytest.mark.parametrize('root,roster,dynamic',[(None,ROSTER,False),('',ROSTER,False),(ROOT,[],False),(ROOT,'agent',False),(ROOT,[None],False),(ROOT,[''],False),(ROOT,['a','a'],False),(ROOT,ROSTER,'false'),(ROOT,ROSTER,1)])
def test_malformed_phase_material_is_refused(root,roster,dynamic):
 with pytest.raises(ValueError):coordination_children(root,roster,dynamic=dynamic)

def test_descriptor_is_typed_data_with_outer_whitespace_normalization():
 value=DynamicDescriptor.model_validate({'query_need':'  need: source  ','key_offer':' offer: evidence '})
 assert value.model_dump()=={'query_need':'need: source','key_offer':'offer: evidence'}

@pytest.mark.parametrize('bad',['','  ','x'*2001,1,True,None])
def test_descriptor_refuses_empty_oversized_and_coerced_text(bad):
 with pytest.raises(ValidationError):DynamicDescriptor(query_need=bad,key_offer='evidence')

def test_model_output_cannot_supply_extra_authority_material():
 with pytest.raises(ValidationError):DynamicDescriptor(query_need='source',key_offer='evidence',actor_id='forged')

@pytest.mark.parametrize('phase',['descriptor','topology'])
def test_phase_is_bound_to_the_original_child(phase):
 from core.coordination_planning import coordination_phase_for_child
 assert coordination_phase_for_child({'phase':phase},{'coordination_phase':phase})==phase
 with pytest.raises(ValueError):coordination_phase_for_child({'phase':phase},{'coordination_phase':'forged'})
 with pytest.raises(ValueError):coordination_phase_for_child({'phase':phase},{})

@pytest.mark.parametrize('binding',[{'coordination_phase':'topology'},{'coordination_phase':None}])
def test_ordinary_child_cannot_be_relabelled_as_planning(binding):
 from core.coordination_planning import coordination_phase_for_child
 assert coordination_phase_for_child({}, {}) is None
 with pytest.raises(ValueError):coordination_phase_for_child({},binding)
