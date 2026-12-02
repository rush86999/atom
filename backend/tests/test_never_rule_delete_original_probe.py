"""Two-case hosted-only probe; no product changes or model/provider calls."""
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from core import autonomy_policy as policy
from core.models import Base, ActionAutonomyRule

@pytest.fixture
def store(tmp_path):
    engine = create_engine('sqlite:///' + str(tmp_path/'policy.db'))
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    db = sessions()
    try:
        yield engine, sessions, db
    finally:
        db.close()
        engine.dispose()


def test_unchanged_owned_rule_delete_remains_supported(store):
    engine, sessions, db = store
    rule = policy.create_never_rule(db, 'probe-owner', name='Policy', match={'domain':['finance']})
    assert policy.delete_never_rule(db, 'probe-owner', rule['id']) is True
    with sessions() as fresh:
        assert fresh.get(ActionAutonomyRule, rule['id']) is None


def test_stale_delete_preserves_peer_newer_enabled_policy(store):
    engine, sessions, db = store
    rule = policy.create_never_rule(db, 'probe-owner', name='Initial disabled policy', match={'domain':['finance']}, enabled=False)
    fired = []
    def peer_before_delete(conn, cursor, statement, parameters, context, executemany):
        if fired or not statement.lstrip().upper().startswith('DELETE FROM ACTION_AUTONOMY_RULES'):
            return
        fired.append(True)
        with sessions() as peer:
            current = peer.get(ActionAutonomyRule, rule['id'])
            current.enabled = True
            current.name = 'Peer requires human approval'
            current.revision = 2
            peer.commit()
    event.listen(engine, 'before_cursor_execute', peer_before_delete)
    refused = False
    try:
        try:
            policy.delete_never_rule(db, 'probe-owner', rule['id'])
        except policy.NeverRuleConflict:
            refused = True
    finally:
        event.remove(engine, 'before_cursor_execute', peer_before_delete)
    assert fired == [True], 'Probe did not reach independent-peer interleaving'
    with sessions() as fresh:
        winner = fresh.get(ActionAutonomyRule, rule['id'])
        assert winner is not None, 'Stale delete removed peer newer enabled policy'
        assert winner.enabled is True and winner.revision == 2
        assert winner.name == 'Peer requires human approval'
    assert refused, 'Stale delete must report revision conflict'
