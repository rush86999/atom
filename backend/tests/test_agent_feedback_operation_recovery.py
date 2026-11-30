"""Original feedback intent is inspected without issuing a second mutation."""
from sqlalchemy import event
from tests.test_agent_feedback_authority_contract import feedback_world
from tests.test_agent_feedback_transaction_contract import world, post, state


def test_original_operation_has_a_read_only_recovery_boundary(world):
    response = post(world)
    assert response.status_code == 200, response.text
    before = state(world)
    writes = []
    with world.Session() as db:
        engine = db.get_bind()
    def observe(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().split(None, 1)[0].upper() in {"UPDATE", "INSERT", "DELETE", "REPLACE"}:
            writes.append(statement.split(None, 1)[0])
    event.listen(engine, "before_cursor_execute", observe)
    try:
        recovered = world.client.get("/api/agents/own-agent/feedback/operations/one")
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["data"]["verification"]["status"] == "already_applied"
    assert recovered.json()["data"]["feedback_id"] == response.json()["data"]["feedback_id"]
    assert writes == []
    assert state(world) == before


import json
import pytest
from sqlalchemy import update, delete
from core.models import AgentFeedback, AgentRegistry, AuditLog, User
import core.agent_decision_write_service as decisions


def recover(world, agent="own-agent", operation="one"):
    return world.client.get(f"/api/agents/{agent}/feedback/operations/{operation}")


def test_missing_receipt_is_unknown_not_confirmed_no_effect(world):
    response = recover(world)
    assert response.status_code == 503, response.text
    verification = response.json()["detail"]["verification"]
    assert verification["effect"] == "unknown"
    assert verification["replay"] == "do_not_repeat"
    assert state(world)["feedback"] == 0


@pytest.mark.parametrize("target", ["foreign-agent", "missing-agent"])
def test_foreign_or_missing_target_cannot_probe_unknown_operation(world, target):
    assert recover(world, agent=target).status_code == 404


def test_other_actor_cannot_read_original_receipt(world):
    assert post(world).status_code == 200
    with world.Session() as db:
        db.execute(update(AuditLog).values(user_id="someone-else"))
        db.commit()
    assert recover(world).status_code == 404


@pytest.mark.parametrize("change,expected_status", [
    ({"is_active": False}, 403), ({"tenant_id": "moved-account"}, 404),
    ({"workspace_id": "moved-workspace"}, 503), ({"role": "member"}, 503),
])
def test_current_authority_is_required_for_original_intent(world, change, expected_status):
    assert post(world).status_code == 200
    with world.Session() as db:
        db.execute(update(User).where(User.id == "reviewer").values(**change))
        db.commit()
    response = recover(world)
    assert response.status_code == expected_status, response.text
    assert state(world)["feedback"] == 1


@pytest.mark.parametrize("tamper", ["request", "extra", "delete_feedback", "delete_agent"])
def test_altered_or_deleted_result_is_committed_unverified(world, tamper):
    assert post(world).status_code == 200
    with world.Session() as db:
        if tamper in {"request", "extra"}:
            audit = db.query(AuditLog).one()
            metadata = json.loads(audit.metadata_json)
            if tamper == "request": metadata["request_digest"] = "forged"
            else: metadata["extra"]["new_feedback"] = False
            audit.metadata_json = json.dumps(metadata)
        elif tamper == "delete_feedback": db.execute(delete(AgentFeedback))
        else: db.execute(delete(AgentRegistry).where(AgentRegistry.id == "own-agent"))
        db.commit()
    response = recover(world)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"


def test_recovery_preserves_unflushed_caller_objects(world):
    assert post(world).status_code == 200
    with world.Session() as db:
        user = db.get(User, "reviewer")
        user.first_name = "Caller pending edit"
        result = decisions.recover_feedback_decision(db, actor=user,
            agent_id="own-agent", operation_id="one")
        assert result["status"] == "already_applied"
        assert user in db.dirty
        with world.Session() as peer:
            assert peer.get(User, "reviewer").first_name != "Caller pending edit"
        db.commit()
    with world.Session() as db:
        assert db.get(User, "reviewer").first_name == "Caller pending edit"


def test_lost_confirmation_recovers_by_get_without_second_adjudication(world, monkeypatch):
    from sqlalchemy.orm import Session
    original = Session.commit
    def lose_confirmation(db):
        pending_receipt = any(isinstance(row, AuditLog) for row in db.new)
        original(db)
        if pending_receipt:
            raise RuntimeError("Synthetic private lost confirmation")
    with monkeypatch.context() as scope:
        scope.setattr(Session, "commit", lose_confirmation)
        response = post(world)
    assert response.status_code == 503, response.text
    operation = response.json()["detail"]["operation_id"]
    before = state(world)
    assert not world.effects
    recovered = recover(world, operation=operation)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["data"]["verification"]["status"] == "already_applied"
    assert state(world) == before
    assert not world.effects


def test_failed_result_readback_does_not_claim_original_effect_unknown(world, monkeypatch):
    assert post(world).status_code == 200
    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic private readback failure")
    monkeypatch.setattr(decisions, "_feedback_readback", fail)
    response = recover(world)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"
    assert "Synthetic private" not in response.text


def test_authority_changed_during_readback_cannot_certify_recovery(world, monkeypatch):
    assert post(world).status_code == 200
    original = decisions._feedback_readback
    def changed(db, expected, authority):
        with world.Session() as peer:
            peer.execute(update(User).where(User.id == "reviewer").values(is_active=False))
            peer.commit()
        return original(db, expected, authority)
    monkeypatch.setattr(decisions, "_feedback_readback", changed)
    response = recover(world)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"
