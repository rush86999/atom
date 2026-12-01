"""Resource admission composes with the existing agent job/dispatch contract."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from core import agent_decision_write_service as decisions
from core.canvas_run_resource import canvas_run_guard
from core.database import get_db
from core.models import AgentJob, AgentRegistry, AuditLog, Canvas, User
from tests.test_canvas_handoff_write_contract import (
    handoff_world, coordination_world, attach_world, context_world, scratch,
)


def admit(world, *, canvas='own-canvas', agents=('attach-own', 'handoff-own2')):
    client, _, actor_id, _ = world
    db = client.app.dependency_overrides[get_db]()
    return decisions.admit_agent_run(db, actor=SimpleNamespace(id=actor_id),
        agent_id='attach-own', parameters={'task_input': 'Synthetic original task'},
        operation_id='bound-original', resource_guard=canvas_run_guard(canvas, agents))


def trusted(world, admitted):
    from api.agent_routes import _trusted_execution_context
    _, engine, actor_id, _ = world
    return _trusted_execution_context(engine, agent_id='attach-own',
        job_id=admitted['data']['job_id'], actor_id=actor_id,
        execution_id='synthetic-resource-read')


def test_owned_resource_admits_existing_job_and_current_context(handoff_world):
    result = admit(handoff_world)
    assert result['status'] == 'verified', result
    _, engine, _, events = handoff_world
    with Session(engine) as db:
        assert db.query(AgentJob).count() == db.query(AuditLog).count() == 1
        payload = json.loads(db.get(AgentJob, result['data']['job_id']).result_summary)
        assert payload['resource_binding']['canvas_id'] == 'own-canvas'
        assert 'content' not in json.dumps(payload['resource_binding'])
    assert trusted(handoff_world, result) is not None
    assert events == []  # Admission is not execution or notification.


@pytest.mark.parametrize('change', ['canvas', 'agent', 'role', 'configuration'])
def test_changed_resource_cannot_certify_original_dispatch(handoff_world, change):
    result = admit(handoff_world)
    assert result['status'] == 'verified', result
    _, engine, actor_id, _ = handoff_world
    with Session(engine) as peer:
        if change == 'canvas':
            peer.get(Canvas, 'own-canvas').status = 'paused'
        elif change == 'agent':
            peer.get(AgentRegistry, 'handoff-own2').workspace_id = 'ws-b'
        elif change == 'configuration':
            peer.get(AgentRegistry, 'handoff-own2').configuration = {'peer': 'winner'}
        else:
            peer.get(User, actor_id).role = 'viewer'
        peer.commit()
    assert trusted(handoff_world, result) is None
    with Session(engine) as db:
        assert db.query(AgentJob).count() == db.query(AuditLog).count() == 1


@pytest.mark.parametrize('target', ['canvas', 'agent'])
def test_foreign_resource_refuses_before_job_and_receipt(handoff_world, target):
    result = admit(handoff_world, canvas='peer-canvas' if target == 'canvas' else 'own-canvas',
        agents=('attach-own', 'handoff-peer-to') if target == 'agent' else ('attach-own', 'handoff-own2'))
    assert result['http_status'] in (403, 404), result
    assert result['verification']['effect'] == 'none'
    with Session(handoff_world[1]) as db:
        assert db.query(AgentJob).count() == db.query(AuditLog).count() == 0
        assert db.get(AgentRegistry, 'attach-own').status == 'student'


@pytest.mark.parametrize('flushed', [False, True])
def test_bound_admission_preserves_unrelated_caller_work(handoff_world, flushed):
    client, engine, actor_id, _ = handoff_world
    db = client.app.dependency_overrides[get_db]()
    actor = db.get(User, actor_id)
    actor.first_name = 'Caller owned'
    if flushed:
        db.flush()
    result = admit(handoff_world)
    assert result.get('error_code') == 'CALLER_TRANSACTION_OWNED', result
    assert actor.first_name == 'Caller owned'
    with Session(engine) as fresh:
        assert fresh.get(User, actor_id).first_name != 'Caller owned'
        assert fresh.query(AgentJob).count() == fresh.query(AuditLog).count() == 0
    db.commit()
    with Session(engine) as fresh:
        assert fresh.get(User, actor_id).first_name == 'Caller owned'


def test_peer_program_change_between_resolution_and_claim_wins(handoff_world, monkeypatch):
    from services.canvas_context_service import CanvasContextService
    original = CanvasContextService._guard_context_write
    engine = handoff_world[1]
    def changed_then_claim(service, *args, **kwargs):
        with Session(engine) as peer:
            peer.get(AgentRegistry, 'handoff-own2').configuration = {'peer': 'winner'}
            peer.commit()
        return original(service, *args, **kwargs)
    monkeypatch.setattr(CanvasContextService, '_guard_context_write', changed_then_claim)
    result = admit(handoff_world)
    assert result.get('error_code') == 'STALE_ROSTER', result
    with Session(engine) as db:
        assert db.get(AgentRegistry, 'handoff-own2').configuration == {'peer': 'winner'}
        assert db.query(AgentJob).count() == db.query(AuditLog).count() == 0


def test_tampered_private_binding_is_not_dispatch_authority(handoff_world):
    result = admit(handoff_world)
    assert result['status'] == 'verified', result
    with Session(handoff_world[1]) as peer:
        job = peer.get(AgentJob, result['data']['job_id'])
        payload = json.loads(job.result_summary)
        payload['resource_binding']['canvas_id'] = 'peer-canvas'
        job.result_summary = json.dumps(payload)
        peer.commit()
    assert trusted(handoff_world, result) is None
