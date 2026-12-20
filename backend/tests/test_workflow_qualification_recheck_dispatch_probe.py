"""A valid recheck authorizes at most one model dispatch."""
import asyncio
import json

import pytest
from sqlalchemy import update

from core.database import get_async_db_session
from core.models import WorkflowExecution
from tests.test_workflow_public_approval_flow import public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews
from tests.test_workflow_qualification_disposition_probe import _fixture
from tests.test_workflow_qualification_recheck_claim_probe import PROOF


@pytest.mark.asyncio
async def test_dispatch_claim_requires_exact_proof_and_is_single_use(public_world):
    from core.workflow_qualification_recheck_dispatch import claim_recheck_dispatch

    manager, paused, review_id = await _fixture(public_world)
    run = paused["execution_id"]
    receipt = paused["context"]["_atom_qualification_review"]
    step_id = receipt["step_id"]
    digest = receipt["definition_digest"]
    marker_key = "_atom_qualification_active_recheck"
    marker = {
        **{key: value for key, value in PROOF.items() if key != "allowed"},
        "review_id": review_id, "step_id": step_id, "definition_digest": digest,
        "wait_generation": receipt["wait_generation"],
    }
    context = dict(paused["context"])
    del context["_atom_qualification_review"]
    context[marker_key] = marker
    steps = {**paused["steps"], step_id: {**paused["steps"][step_id], "status": "RUNNING"}}
    try:
        async with get_async_db_session() as db:
            await db.execute(
                update(WorkflowExecution).where(WorkflowExecution.execution_id == run).values(
                    context=json.dumps(context), steps=json.dumps(steps), status="RUNNING",
                    version=WorkflowExecution.version + 1,
                )
            )
        before = await manager.get_execution_state(run)

        async def claim(proof, version=before["version"]):
            async with get_async_db_session() as db:
                return await claim_recheck_dispatch(
                    db, execution_id=run, expected_version=version, step_id=step_id,
                    definition_digest=digest, selected_proof=proof,
                )

        assert not await claim({**PROOF, "policy_revision": "changed-policy"})
        assert not await claim({**PROOF, "model_build": "different-build"})
        assert await manager.get_execution_state(run) == before
        claims = await asyncio.gather(claim(PROOF), claim(PROOF))
        assert sorted(claims) == [False, True]
        after = await manager.get_execution_state(run)
        assert after["status"] == "RUNNING"
        assert after["version"] == before["version"] + 1
        assert after["steps"] == before["steps"]
        assert after["context"][marker_key] == {**marker, "dispatched": True}
        assert not await claim(PROOF, after["version"])
        assert await manager.get_execution_state(run) == after
    finally:
        _clean_reviews(public_world)
