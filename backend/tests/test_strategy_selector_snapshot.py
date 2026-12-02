"""Existing diversity preference/fallback over scoped snapshots, without SQL effects."""
from types import SimpleNamespace
import pytest
from core.coordinated_strategy_service import select_diverse_partner

@pytest.mark.parametrize('profiles,excluded,seen,trait,winner',[
 ([None,{'risk_profile':'new'}],[],[],'risk_profile',1),
 ([{'risk_profile':'seen'},{'risk_profile':'seen'}],[],['seen'],'risk_profile',0),
 ([{'risk_profile':0},{'risk_profile':'new'}],[],[],'risk_profile',1),
 ([{},None],[],[],'risk_profile',0),
 ([{'risk_profile':'new'},None],['agent-0'],[],'risk_profile',1),
 ([{'risk_profile':'new'}],['agent-0'],[],'risk_profile',None),
 ([],[],[],'risk_profile',None),
 ([{'style':'seen'},{'style':'new'}],[],['seen'],'style',1),
])
def test_scoped_snapshot_preserves_diversity_exclusion_and_fallback(profiles,excluded,seen,trait,winner):
 agents=[SimpleNamespace(id='agent-'+str(i),diversity_profile=p) for i,p in enumerate(profiles)]
 selected=select_diverse_partner(iter(agents),excluded,seen,trait)
 assert selected is (None if winner is None else agents[winner])
