"""Synthetic tests of pause and Approvals transactional persistence."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from core.database import get_async_db_session, get_db_session
from core.execution_state_manager import ExecutionStateManager
from core.models import HITLAction
from core.workflow_qualification_atomic_pause import create_pause
from tests.test_workflow_public_approval_flow import public_world

pytestmark = pytest.mark.asyncio
digest = "a" * 64


def identity(world):
    return {
        "user_id": world["user"].id,
        "tenant_id": world["tenant_id"],
        "workspace_id": world["workspace_id"],
    }


async def _running(public_world):
    manager = ExecutionStateManager()
    execution = await manager.create_execution(
        public_world["workflow_id"], {}, identity=identity(public_world),
        definition_digest=digest,
    )
    await manager.update_execution_status(execution, "RUNNING")
    return manager, await manager.get_execution_state(execution)


async def _pause(db, state, *, definition=digest):
    return await create_pause(
        db, execution_id=state["execution_id"], expected_version=state["version"],
        step_id="classifier", definition_digest=definition, generation=1,
        reason="evidence_expired",
    )


def _review_rows(public_world):
    with get_db_session() as db:
        return db.query(HITLAction).filter_by(
            user_id=public_world["user"].id, action_type="workflow_qualification_review",
        ).count()


def _clean_reviews(public_world):
    with get_db_session() as db:
        db.query(HITLAction).filter_by(
            user_id=public_world["user"].id, action_type="workflow_qualification_review",
        ).delete()
        db.commit()


async def test_review_row_failure_leaves_running_execution(public_world):
    manager, before = await _running(public_world)
    with get_db_session() as db:
        db.execute(text("""
            CREATE TRIGGER synthetic_review_write_failure
            BEFORE INSERT ON hitl_actions
            WHEN NEW.action_type = 'workflow_qualification_review'
            BEGIN SELECT RAISE(ABORT, 'synthetic reviewer queue write failure'); END
        """))
        db.commit()
    try:
        async with get_async_db_session() as db:
            try:
                result = await _pause(db, before)
            except IntegrityError:
                await db.rollback()
            else:
                assert not result
        assert await manager.get_execution_state(before["execution_id"]) == before
        assert _review_rows(public_world) == 0
    finally:
        with get_db_session() as db:
            db.execute(text("DROP TRIGGER synthetic_review_write_failure"))
            db.commit()


async def test_outer_rollback_undoes_pause_and_review_item(public_world):
    manager, before = await _running(public_world)
    try:
        async with get_async_db_session() as db:
            assert await _pause(db, before)
            await db.rollback()
        assert await manager.get_execution_state(before["execution_id"]) == before
        assert _review_rows(public_world) == 0
    finally:
        _clean_reviews(public_world)


async def test_commit_preserves_one_review_and_rejects_wrong_definition(public_world):
    manager, before = await _running(public_world)
    try:
        async with get_async_db_session() as db:
            assert not await _pause(db, before, definition="b" * 64)
        assert await manager.get_execution_state(before["execution_id"]) == before
        assert _review_rows(public_world) == 0

        async with get_async_db_session() as db:
            assert await _pause(db, before)
        current = await manager.get_execution_state(before["execution_id"])
        assert current["status"] == "PAUSED"
        assert current["version"] == before["version"] + 1
        assert _review_rows(public_world) == 1

        async with get_async_db_session() as db:
            assert await _pause(db, before)
        assert await manager.get_execution_state(before["execution_id"]) == current
        assert _review_rows(public_world) == 1
    finally:
        _clean_reviews(public_world)


async def test_parallel_pause_workers_commit_only_one_review(public_world):
    import asyncio

    manager, before = await _running(public_world)
    try:
        gate = asyncio.Event()

        async def request_pause():
            await gate.wait()
            async with get_async_db_session() as db:
                return await _pause(db, before)

        first = asyncio.create_task(request_pause())
        second = asyncio.create_task(request_pause())
        gate.set()
        results = await asyncio.gather(first, second)
        committed = {value for value in results if value}
        assert len(committed) == 1
        assert _review_rows(public_world) == 1
        saved = await manager.get_execution_state(before["execution_id"])
        assert saved["status"] == "PAUSED"
        assert saved["version"] == before["version"] + 1
        async with get_async_db_session() as db:
            assert await _pause(db, before) in committed
        assert await manager.get_execution_state(before["execution_id"]) == saved
    finally:
        _clean_reviews(public_world)
