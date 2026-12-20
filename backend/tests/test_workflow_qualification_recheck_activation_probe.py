"""Recheck activation must preserve completed work and the review trail."""
from copy import deepcopy

import pytest

from core.database import get_async_db_session, get_db_session
from core.models import HITLAction
from core.workflow_qualification_atomic_pause import create_pause
from core.workflow_qualification_recheck_dispatch import claim_recheck_dispatch
from core.workflow_qualification_recheck_claim import claim_workflow_recheck
from tests.test_workflow_public_approval_flow import public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews
from tests.test_workflow_qualification_disposition_probe import _fixture, _record
from tests.test_workflow_qualification_recheck_claim_probe import PROOF


@pytest.mark.asyncio
@pytest.mark.parametrize("pause_again", [False, True])
async def test_recheck_activation_preserves_completed_work_and_consumes_once(public_world, pause_again):
    from core.workflow_qualification_recheck_activation import activate_recheck

    manager, paused, review_id = await _fixture(public_world)
    run = paused["execution_id"]
    receipt = paused["context"]["_atom_qualification_review"]
    digest = receipt["definition_digest"]
    try:
        await manager.update_step_status(
            run, "independent-sibling", "COMPLETED",
            output={"status": "success", "result": {"fixture": "retained"}},
        )
        assert await _record(review_id, public_world["user"].id, "recheck")
        decided = await manager.get_execution_state(run)
        async with get_async_db_session() as db:
            assert (await claim_workflow_recheck(
                db, execution_id=run, review_id=review_id, expected_version=decided["version"],
                current_definition_digest=digest, current_evidence=PROOF,
            ))["status"] == "claimed"
        claimed = await manager.get_execution_state(run)

        async def activate(proof):
            async with get_async_db_session() as db:
                return await activate_recheck(
                    db, execution_id=run, review_id=review_id, expected_version=claimed["version"],
                    current_definition_digest=digest, current_evidence=proof,
                )

        assert not await activate({**PROOF, "evidence_id": "superseding-proof"})
        assert await manager.get_execution_state(run) == claimed
        assert await activate(PROOF)
        assert not await activate(PROOF)
        active = await manager.get_execution_state(run)
        assert active["status"] == "RUNNING"
        assert active["version"] == claimed["version"] + 1
        assert active["steps"][receipt["step_id"]]["status"] == "PENDING"
        assert active["steps"]["independent-sibling"] == claimed["steps"]["independent-sibling"]
        assert active["outputs"] == claimed["outputs"]
        context = active["context"]
        assert "_atom_qualification_review" not in context
        assert "_atom_qualification_decision" not in context
        assert "_atom_qualification_recheck_claim" not in context
        assert context["_atom_definition_binding"] == claimed["context"]["_atom_definition_binding"]
        assert receipt["review_id"] in str(context)
        assert PROOF["evidence_id"] in str(context)
        if not pause_again:
            return
        step_id = receipt["step_id"]
        await manager.update_step_status(run, step_id, "RUNNING")
        running = await manager.get_execution_state(run)
        async with get_async_db_session() as db:
            assert await claim_recheck_dispatch(
                db, execution_id=run, expected_version=running["version"], step_id=step_id,
                definition_digest=digest, selected_proof=PROOF,
            )
        sent = await manager.get_execution_state(run)
        prior_history = deepcopy(sent["context"]["_atom_qualification_history"])
        async with get_async_db_session() as db:
            assert await create_pause(
                db, execution_id=run, expected_version=sent["version"], step_id=step_id,
                definition_digest=digest, generation=receipt["wait_generation"], reason="model_revoked",
            ) is None
        assert await manager.get_execution_state(run) == sent
        async with get_async_db_session() as db:
            next_review = await create_pause(
                db, execution_id=run, expected_version=sent["version"], step_id=step_id,
                definition_digest=digest, generation=receipt["wait_generation"] + 1, reason="model_revoked",
            )
        assert next_review and next_review != review_id
        after = await manager.get_execution_state(run)
        assert after["status"] == "PAUSED"
        assert "_atom_qualification_active_recheck" not in after["context"]
        history = after["context"]["_atom_qualification_history"]
        assert history[:-1] == prior_history[:-1]
        for key, value in prior_history[-1].items():
            assert history[-1][key] == value
        assert after["steps"]["independent-sibling"] == sent["steps"]["independent-sibling"]
        with get_db_session() as db:
            assert db.get(HITLAction, review_id).status == "approved"
            assert db.get(HITLAction, next_review).status == "pending"
    finally:
        _clean_reviews(public_world)
