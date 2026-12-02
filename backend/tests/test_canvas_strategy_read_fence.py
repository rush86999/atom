"""Public strategy read-fence probe; execution is recorded in run artifacts."""
import json
import pytest
from core.models import StrategyContribution,CoordinatedStrategy
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_strategy_work import _setup_owned,strategy_notifications


@pytest.mark.parametrize("change",["contribution","strategy"])
def test_peer_strategy_change_after_first_snapshot_is_not_certified(real_env,monkeypatch,tmp_path,change):
 import core.coordinated_strategy_service as strategy
 task,calls,client=_setup_owned(real_env,monkeypatch)
 params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-read-fence'}
 completed=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['unique-first-specialty','finance'])
 assert completed.status_code==200 and completed.json()['data']['status']=='completed',completed.text
 original=strategy.strategy_state;changed=[]
 def snapshot_then_peer(db,plan):
  snapshot=original(db,plan)
  if not changed:
   with real_env.SessionLocal() as peer:
    if change=='contribution':peer.query(StrategyContribution).filter_by(agent_id='a1').one().content={'proposal':'peer-during-read'}
    else:peer.query(CoordinatedStrategy).one().status='peer-during-read'
    peer.commit()
   changed.append(True)
  return snapshot
 monkeypatch.setattr(strategy,'strategy_state',snapshot_then_peer)
 read=client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations/strategy-read-fence')
 assert changed==[True]
 with real_env.SessionLocal() as db:
  material=(db.query(StrategyContribution).filter_by(agent_id='a1').one().content if change=='contribution' else db.query(CoordinatedStrategy).one().status)
  assert material==({'proposal':'peer-during-read'} if change=='contribution' else 'peer-during-read')
 (tmp_path/'read-fence-capture.json').write_text(json.dumps({'http_status':read.status_code,'body':read.json(),'peer_contribution':material,'injected':changed,'calls':calls},indent=2)+'\n')
 assert read.status_code==503,read.text
 assert calls==['a1','coord-own2']
