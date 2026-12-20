"""Exercise exact durable reviewer intent with a fictional qualification proof."""
import asyncio

import pytest

from core.database import get_async_db_session
from tests.test_workflow_public_approval_flow import public_world
from tests.test_workflow_qualification_disposition_probe import _fixture, _record
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews

pytestmark = pytest.mark.asyncio

PROOF = {
    "allowed": True, "evidence_id": "fixture-proof", "provider": "fixture",
    "model": "classifier", "model_build": "classifier-2026-12-19",
    "served_route": "fixture/classifier", "policy_revision": "fixture-policy",
}


async def test_recheck_claim_requires_approval_and_current_proof(public_world):
    from core.workflow_qualification_recheck_claim import claim_workflow_recheck

    manager, paused, review = await _fixture(public_world)
    run = paused["execution_id"]
    digest = paused["context"]["_atom_qualification_review"]["definition_digest"]

    async def claim(version, proof, definition=digest):
        async with get_async_db_session() as db:
            return await claim_workflow_recheck(
                db, execution_id=run, review_id=review, expected_version=version,
                current_definition_digest=definition, current_evidence=proof,
            )

    try:
        assert (await claim(paused["version"], PROOF))["status"] == "stale"
        assert await _record(review, public_world["user"].id, "recheck")
        decided = await manager.get_execution_state(run)
        version = decided["version"]
        assert (await claim(version, None))["status"] == "pending_evidence"
        assert (await claim(version, PROOF, "b" * 64))["status"] == "stale"
        assert (await claim(version, {**PROOF, "served_route": "different/classifier"}))["status"] == "pending_evidence"
        assert await manager.get_execution_state(run) == decided
        attempts = await asyncio.gather(claim(version, PROOF), claim(version, PROOF))
        assert sum(result["status"] == "claimed" for result in attempts) == 1
        assert all(result["status"] in {"claimed", "already_claimed", "stale"} for result in attempts)
        after = await manager.get_execution_state(run)
        assert after["status"] == "PAUSED"
        assert after["steps"] == decided["steps"]
        assert after["version"] == version + 1
        marker = after["context"]["_atom_qualification_recheck_claim"]
        assert marker["evidence_id"] == PROOF["evidence_id"]
        assert marker["served_route"] == PROOF["served_route"]
        assert marker["review_id"] == review
        assert (await claim(after["version"], PROOF))["status"] == "already_claimed"
        assert await manager.get_execution_state(run) == after
    finally:
        _clean_reviews(public_world)
