"""A recorded recheck can advance only against the current definition and proof."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from tests.test_workflow_public_approval_flow import foreign_world, public_world
from tests.test_workflow_qualification_recheck_claim_probe import PROOF

pytestmark = pytest.mark.asyncio

STATE = {
    "execution_id": "fixture-run", "review_id": "fixture-review",
    "workflow_id": "fixture-workflow", "definition_digest": "a" * 64,
    "step_id": "classifier", "status": "PAUSED", "version": 12, "has_claim": False,
}
CLAIMED = {**STATE, "version": 13, "has_claim": True}
PLAN = {
    "workflow": {"id": "fixture-workflow", "steps": [{"id": "classifier"}]},
    "definition_digest": STATE["definition_digest"], "step_id": STATE["step_id"],
}


async def test_coordinator_rechecks_plan_and_proof_after_recording_claim():
    from core.workflow_qualification_recheck_coordinator import advance_approved_recheck

    for plan, proof in [
        ({**PLAN, "definition_digest": "b" * 64}, PROOF),
        (PLAN, {**PROOF, "evidence_id": "superseding-proof"}),
    ]:
        activate = AsyncMock()
        launch = AsyncMock()
        claim = AsyncMock(return_value={"status": "claimed"})
        await advance_approved_recheck(
            approval_id=STATE["review_id"],
            read_approved=AsyncMock(side_effect=[STATE, CLAIMED]),
            resolve_plan=AsyncMock(side_effect=[PLAN, plan]),
            current_proof=AsyncMock(side_effect=[PROOF, proof]),
            claim=claim, activate=activate, launch=launch,
        )
        claim.assert_awaited_once()
        activate.assert_not_awaited()
        launch.assert_not_awaited()


async def test_coordinator_only_launches_activation_winner():
    from core.workflow_qualification_recheck_coordinator import advance_approved_recheck

    activate_entered = asyncio.Event()
    attempts = 0

    async def activate(state, proof):
        nonlocal attempts
        assert state == CLAIMED and proof == PROOF
        attempts += 1
        winner = attempts == 1
        if not winner:
            activate_entered.set()
        await activate_entered.wait()
        return winner

    launch = AsyncMock(return_value=True)
    await asyncio.wait_for(asyncio.gather(*[
        advance_approved_recheck(
            approval_id=STATE["review_id"], read_approved=AsyncMock(return_value=CLAIMED),
            resolve_plan=AsyncMock(return_value=PLAN), current_proof=AsyncMock(return_value=PROOF),
            claim=AsyncMock(return_value={"status": "already_claimed"}),
            activate=activate, launch=launch,
        )
        for _ in range(2)
    ]), timeout=5)
    launch.assert_awaited_once_with(STATE["execution_id"], PLAN["workflow"])


async def test_entry_reads_exact_durable_reviewer_and_current_scope(public_world, foreign_world):
    from core.database import get_db_session
    from core.models import User
    from core.workflow_qualification_recheck_entry import read_approved_recheck
    from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews
    from tests.test_workflow_qualification_disposition_probe import _fixture, _record

    manager, paused, review_id = await _fixture(public_world)
    reviewer = public_world["user"].id
    try:
        assert await read_approved_recheck(review_id, reviewer) is None
        assert await _record(review_id, reviewer, "recheck")
        assert await read_approved_recheck(review_id, foreign_world["user"].id) is None
        state = await read_approved_recheck(review_id, reviewer)
        current = await manager.get_execution_state(paused["execution_id"])
        assert state["execution_id"] == paused["execution_id"]
        assert state["definition_digest"] == paused["context"]["_atom_definition_binding"]["definition_digest"]
        assert state["version"] == current["version"] and state["has_claim"] is False
        with get_db_session() as db:
            db.get(User, reviewer).role = "member"
            db.commit()
        assert await read_approved_recheck(review_id, reviewer) is None
        assert await manager.get_execution_state(paused["execution_id"]) == current
    finally:
        _clean_reviews(public_world)


@pytest.mark.parametrize("launch_failure", [False, RuntimeError("fixture launch failed")])
async def test_interrupted_launch_does_not_reactivate_on_retry(launch_failure):
    from core.workflow_qualification_recheck_coordinator import advance_approved_recheck

    read = AsyncMock(side_effect=[STATE, CLAIMED, None])
    activate = AsyncMock(return_value=True)
    if isinstance(launch_failure, Exception):
        launch = AsyncMock(side_effect=launch_failure)
    else:
        launch = AsyncMock(return_value=launch_failure)
    arguments = dict(
        approval_id=STATE["review_id"], read_approved=read,
        resolve_plan=AsyncMock(return_value=PLAN), current_proof=AsyncMock(return_value=PROOF),
        claim=AsyncMock(return_value={"status": "claimed"}),
        activate=activate, launch=launch,
    )
    assert (await advance_approved_recheck(**arguments))["status"] == "activation_interrupted"
    assert (await advance_approved_recheck(**arguments))["status"] == "stale"
    activate.assert_awaited_once()
    launch.assert_awaited_once()
