"""Fictional reviewer decisions through actual persistence."""
import pytest

from core.database import get_async_db_session, get_db_session
from core.models import HITLAction, User
from tests.test_workflow_public_approval_flow import foreign_world, public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews, _pause, _running

pytestmark = pytest.mark.asyncio


async def _record(review_id, reviewer_id, decision):
    from core.workflow_qualification_disposition import record_disposition

    async with get_async_db_session() as db:
        return await record_disposition(
            db, review_id=review_id, reviewer_id=reviewer_id, decision=decision,
        )


async def _fixture(world):
    manager, before = await _running(world)
    async with get_async_db_session() as db:
        review_id = await _pause(db, before)
    state = await manager.get_execution_state(before["execution_id"])
    assert review_id and state["status"] == "PAUSED"
    return manager, state, review_id


async def test_recheck_is_durable_and_does_not_resume(public_world, foreign_world):
    manager, before, review = await _fixture(public_world)
    owner = public_world["user"].id
    try:
        assert not await _record(review, foreign_world["user"].id, "recheck")
        assert await manager.get_execution_state(before["execution_id"]) == before
        result = await _record(review, owner, "recheck")
        assert result
        after = await manager.get_execution_state(before["execution_id"])
        assert after["status"] == "PAUSED"
        context = after["context"]
        assert context["_atom_qualification_review"] == before["context"]["_atom_qualification_review"]
        assert context["_atom_qualification_decision"]["decision"] == "recheck"
        assert await _record(review, owner, "recheck") == result
        assert not await _record(review, owner, "stop")
        assert await manager.get_execution_state(before["execution_id"]) == after
        with get_db_session() as db:
            item = db.get(HITLAction, review)
            assert item.reviewed_by == owner
            assert item.status == "approved"
            assert item.reviewed_at is not None
    finally:
        _clean_reviews(public_world)


async def test_stop_terminal_and_requires_current_reviewer_role(public_world):
    manager, before, review = await _fixture(public_world)
    owner = public_world["user"].id
    try:
        with get_db_session() as db:
            db.get(User, owner).role = "member"
            db.commit()
        assert not await _record(review, owner, "stop")
        with get_db_session() as db:
            db.get(User, owner).role = "team_lead"
            db.commit()

        result = await _record(review, owner, "stop")
        assert result
        after = await manager.get_execution_state(before["execution_id"])
        assert after["status"] == "CANCELLED"
        assert after["context"]["_atom_qualification_decision"]["decision"] == "stop"
        assert await _record(review, owner, "stop") == result
        assert not await _record(review, owner, "recheck")
        with get_db_session() as db:
            item = db.get(HITLAction, review)
            assert item.status == "rejected" and item.reviewed_by == owner
    finally:
        _clean_reviews(public_world)


async def test_cancelled_execution_cannot_acquire_recheck_intent(public_world):
    manager, before, review = await _fixture(public_world)
    try:
        assert await manager.update_execution_status(before["execution_id"], "CANCELLED")
        assert not await _record(review, public_world["user"].id, "recheck")
        after = await manager.get_execution_state(before["execution_id"])
        assert after["status"] == "CANCELLED"
        assert "_atom_qualification_decision" not in after["context"]
    finally:
        _clean_reviews(public_world)


async def test_unrelated_sibling_finish_does_not_invalidate_exact_review(public_world):
    manager, before, review = await _fixture(public_world)
    try:
        await manager.update_step_status(
            before["execution_id"], "independent-sibling", "COMPLETED",
            output={"status": "success", "result": {"no_effect": True}},
        )
        after = await manager.get_execution_state(before["execution_id"])
        assert after["status"] == "PAUSED"
        assert after["version"] > before["version"]
        assert after["context"]["_atom_qualification_review"] == before["context"]["_atom_qualification_review"]
        assert await _record(review, public_world["user"].id, "recheck")
    finally:
        _clean_reviews(public_world)
