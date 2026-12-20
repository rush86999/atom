"""Scratch-only qualification decisions through mounted public Approvals."""
import httpx
import pytest

from tests.test_workflow_public_approval_flow import _app, foreign_world, public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews
from tests.test_workflow_qualification_disposition_probe import _fixture


@pytest.mark.asyncio
async def test_review_requires_explicit_decision_route(public_world, foreign_world):
    manager, before, action = await _fixture(public_world)
    generic = f"/api/agents/approvals/{action}"
    qualified = f"{generic}/qualification-decision"
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(foreign_world)), base_url="http://test",
        ) as foreign:
            response = await foreign.post(qualified, json={"decision": "recheck"})
            assert response.status_code in (403, 404, 409)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(public_world)), base_url="http://test",
        ) as client:
            response = await client.post(qualified, json={"decision": "recheck", "modified_params": {}})
            assert response.status_code == 422
            for decision in ("approved", "rejected"):
                response = await client.post(generic, json={"decision": decision})
                assert response.status_code == 409
            assert await manager.get_execution_state(before["execution_id"]) == before

            response = await client.post(qualified, json={"decision": "recheck"})
            assert response.status_code == 200, response.text
            current = await manager.get_execution_state(before["execution_id"])
            assert current["status"] == "PAUSED"
            assert current["context"]["_atom_qualification_decision"]["decision"] == "recheck"
            replay = await client.post(qualified, json={"decision": "recheck"})
            assert replay.status_code == 200
            assert replay.json() == response.json()
    finally:
        _clean_reviews(public_world)


@pytest.mark.asyncio
async def test_route_publishes_saved_recheck_state_after_commit(public_world, monkeypatch):
    from unittest.mock import AsyncMock

    from core import workflow_qualification_recheck_service as service
    from core.database import get_db_session
    from core.models import HITLAction

    manager, before, review_id = await _fixture(public_world)
    reviewer_id = str(public_world["user"].id)

    async def advance(action, reviewer):
        assert (action, reviewer) == (review_id, reviewer_id)
        with get_db_session() as db:
            stored = db.get(HITLAction, action)
            assert stored.status == "approved" and stored.reviewed_by == reviewer
        state = await manager.get_execution_state(before["execution_id"])
        assert state["context"]["_atom_qualification_decision"]["pending_intent"] == "recheck"
        return {"status": "pending_evidence"}

    continuation = AsyncMock(side_effect=advance)
    monkeypatch.setattr(service, "request_workflow_recheck", continuation)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(public_world)), base_url="http://test",
        ) as client:
            endpoint = f"/api/agents/approvals/{review_id}/qualification-decision"
            result = await client.post(endpoint, json={"decision": "recheck"})
            assert result.status_code == 200, result.text
            assert result.json()["recheck"] == {"status": "pending_evidence"}
            continuation.assert_awaited_once_with(review_id, reviewer_id)
        assert (await manager.get_execution_state(before["execution_id"]))["status"] == "PAUSED"
    finally:
        _clean_reviews(public_world)


@pytest.mark.asyncio
async def test_stop_stays_terminal_through_public_route(public_world):
    manager, before, review_id = await _fixture(public_world)
    endpoint = f"/api/agents/approvals/{review_id}/qualification-decision"
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(public_world)), base_url="http://test",
        ) as client:
            stopped = await client.post(endpoint, json={"decision": "stop"})
            assert stopped.status_code == 200, stopped.text
            assert "recheck" not in stopped.json()
            assert stopped.json()["receipt"]["status"] == "CANCELLED"
            denied = await client.post(endpoint, json={"decision": "recheck"})
            assert denied.status_code == 409
        state = await manager.get_execution_state(before["execution_id"])
        assert state["status"] == "CANCELLED"
        assert state["context"]["_atom_qualification_decision"]["decision"] == "stop"
    finally:
        _clean_reviews(public_world)


@pytest.mark.asyncio
async def test_recent_approval_shows_only_current_reviewers_waiting_recheck(public_world, foreign_world):
    from tests.test_workflow_qualification_disposition_probe import _record

    manager, before, review_id = await _fixture(public_world)
    try:
        assert await _record(review_id, public_world["user"].id, "recheck")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(public_world)), base_url="http://test",
        ) as client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(foreign_world)), base_url="http://test",
        ) as foreign:
            local = await client.get("/api/agents/approvals/recent")
            assert local.status_code == 200, local.text
            row = next(item for item in local.json() if item["id"] == review_id)
            assert row["recheck_pending"] is True and "params" not in row
            other = await foreign.get("/api/agents/approvals/recent")
            assert not any(item["id"] == review_id for item in other.json())
            assert await manager.update_execution_status(before["execution_id"], "CANCELLED")
            ended = await client.get("/api/agents/approvals/recent")
            ended_row = next(item for item in ended.json() if item["id"] == review_id)
            assert "recheck_pending" not in ended_row
    finally:
        _clean_reviews(public_world)
