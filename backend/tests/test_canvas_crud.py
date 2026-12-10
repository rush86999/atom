"""
Tests for canvas CRUD and canvas-aware learning.

Verifies that agents can read, update, and delete canvases across all types,
and that canvas state flows into the episode/learning system.
"""

from __future__ import annotations

import pytest
from unittest.mock import Mock, patch, AsyncMock


class TestCanvasCrudTools:

    def test_read_canvas_tool_exists(self):
        from tools.canvas_crud_tool import read_canvas
        assert callable(read_canvas)

    def test_update_canvas_tool_exists(self):
        from tools.canvas_crud_tool import update_canvas_content
        assert callable(update_canvas_content)

    def test_delete_canvas_tool_exists(self):
        from tools.canvas_crud_tool import delete_canvas
        assert callable(delete_canvas)

    def test_list_canvases_tool_exists(self):
        from tools.canvas_crud_tool import list_canvases
        assert callable(list_canvases)

    @pytest.mark.asyncio
    async def test_read_canvas_not_found(self):
        """Reading a nonexistent canvas returns an error."""
        from tools.canvas_crud_tool import read_canvas
        with patch("core.database.get_db_session") as mock_db:
            mock_session = Mock()
            mock_query = Mock()
            mock_query.filter.return_value.order_by.return_value.first.return_value = None
            mock_session.query.return_value = mock_query
            mock_db.return_value.__enter__ = Mock(return_value=mock_session)
            mock_db.return_value.__exit__ = Mock(return_value=False)

            result = await read_canvas("user1", "nonexistent")
            assert result["success"] is False
            assert "not found" in result["error"]

    @pytest.mark.asyncio
    async def test_delete_canvas_not_found(self):
        """Deleting a nonexistent canvas returns an error."""
        from tools.canvas_crud_tool import delete_canvas
        with patch("core.database.get_db_session") as mock_db:
            mock_session = Mock()
            mock_query = Mock()
            mock_query.filter.return_value.order_by.return_value.first.return_value = None
            mock_session.query.return_value = mock_query
            mock_db.return_value.__enter__ = Mock(return_value=mock_session)
            mock_db.return_value.__exit__ = Mock(return_value=False)

            result = await delete_canvas("user1", "nonexistent")
            assert result["success"] is False
            assert "not found" in result["error"]


class TestCanvasHttpEndpoints:

    def test_read_endpoint_exists(self):
        """GET /api/canvas/{canvas_id} is registered."""
        from api.canvas_routes import router
        paths = {r.path for r in router.routes if hasattr(r, "path")}
        assert any("/{canvas_id}" in p for p in paths)

    def test_delete_endpoint_exists(self):
        """DELETE /api/canvas/{canvas_id} is registered."""
        from api.canvas_routes import router
        for r in router.routes:
            if hasattr(r, "methods") and hasattr(r, "path") and "/{canvas_id}" in r.path:
                if "DELETE" in r.methods:
                    return
        pytest.fail("No DELETE /{canvas_id} route found")

    def test_list_endpoint_exists(self):
        """GET / (list) is registered."""
        from api.canvas_routes import router
        paths = {r.path for r in router.routes if hasattr(r, "path")}
        assert "/" in paths or "/api/canvas/" in paths


class TestCanvasAwareLearning:

    def test_routing_feedback_has_canvas_type(self):
        """RoutingFeedback includes the canvas_type field."""
        from core.learning_llm_router import RoutingFeedback
        import inspect
        source = inspect.getsource(RoutingFeedback)
        assert "canvas_type" in source, \
            "RoutingFeedback should have a canvas_type field for canvas-aware learning"

    def test_routing_feedback_canvas_type_default_none(self):
        """canvas_type defaults to None when not provided."""
        from core.learning_llm_router import RoutingFeedback
        fb = RoutingFeedback(
            routing_result_id="test",
            tenant_id="t1",
            model_id="gpt-4o",
            task_type="code_generation",
            success=True,
            quality_satisfied=True,
            cost_within_budget=True,
        )
        assert fb.canvas_type is None


class TestEpisodeCanvasCapture:
    """Execution action ids come only from this run's retained receipts.

    A same-session CanvasAudit edit is legitimate chat context, but it is not
    evidence that the execution presented anything. The old source-string
    checks could not prove that distinction, so these tests use the real ORM
    rows and the production segmentation reader.
    """

    @staticmethod
    def _service(db_session):
        from core.episode_segmentation_service import EpisodeSegmentationService

        # Only the DB-backed reader is under test; skip unrelated LLM/LanceDB
        # construction.
        service = EpisodeSegmentationService.__new__(EpisodeSegmentationService)
        service.db = db_session
        return service

    def _seed_execution(self, db_session, *, session_id, include_present=True):
        import uuid

        from core.models import AgentExecution, Canvas, CanvasAudit

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        execution_id = f"exec-{uuid.uuid4().hex[:8]}"
        present_id = f"present-{uuid.uuid4().hex[:8]}"
        edit_id = f"edit-{uuid.uuid4().hex[:8]}"

        db_session.add(Canvas(
            id=canvas_id,
            tenant_id="tenant-1",
            workspace_id="workspace-1",
            created_by="user-1",
            name="Receipt canvas",
            canvas_type="markdown",
            status="active",
        ))
        db_session.add(CanvasAudit(
            id=edit_id,
            canvas_id=canvas_id,
            tenant_id="tenant-1",
            session_id=session_id,
            action_type="update",
            canvas_type="markdown",
            user_id="user-1",
            agent_id="agent-1",
            details_json={
                "tenant_id": "tenant-1",
                "workspace_id": "workspace-1",
                "operation_id": "same-session-edit-op",
                "content": "edited in chat",
            },
        ))
        receipts = []
        if include_present:
            db_session.add(CanvasAudit(
                id=present_id,
                canvas_id=canvas_id,
                tenant_id="tenant-1",
                session_id=session_id,
                action_type="present",
                canvas_type="markdown",
                user_id="user-1",
                agent_id="agent-1",
                details_json={
                    "tenant_id": "tenant-1",
                    "workspace_id": "workspace-1",
                    "operation_id": "present-op-1",
                },
            ))
            receipts.append({
                "audit_id": present_id,
                "canvas_id": canvas_id,
                "operation_id": "present-op-1",
                "execution_id": execution_id,
                "validated": True,
            })

        db_session.add(AgentExecution(
            id=execution_id,
            agent_id="agent-1",
            tenant_id="tenant-1",
            workspace_id="workspace-1",
            status="completed",
            metadata_json={"canvas_presentation_receipts": receipts},
        ))
        db_session.commit()
        return db_session.get(AgentExecution, execution_id), present_id, edit_id

    def test_same_session_edit_is_excluded_from_execution_action_ids(
        self, db_session,
    ):
        session_id = "session-same-edit"
        execution, present_id, edit_id = self._seed_execution(
            db_session, session_id=session_id)

        context = self._service(db_session)._execution_canvas_context(execution)

        assert context["context_basis"] == "verified_presentation_receipt"
        assert context["canvas_action_ids"] == [present_id]
        assert edit_id not in context["canvas_action_ids"]

    @pytest.mark.asyncio
    async def test_chat_context_stays_separately_labelled(self, db_session):
        import uuid

        from core.models import ChatMessage, EpisodeSegment

        session_id = "session-chat-labelled"
        _execution, _present_id, _edit_id = self._seed_execution(
            db_session, session_id=session_id)
        episode_id = f"episode-{uuid.uuid4().hex[:8]}"
        message = ChatMessage(
            id=f"msg-{uuid.uuid4().hex[:8]}",
            conversation_id=session_id,
            tenant_id="tenant-1",
            role="user",
            content="please edit that canvas",
        )
        db_session.add(message)
        db_session.commit()

        service = self._service(db_session)
        await service._create_segments(
            {"id": episode_id},
            [message],
            [],
            {0},
            {
                "canvas_id": "same-session-canvas",
                "presentation_summary": "session-scoped canvas edit",
            },
        )

        segment = db_session.query(EpisodeSegment).filter(
            EpisodeSegment.episode_id == episode_id,
            EpisodeSegment.segment_type == "conversation",
        ).one()
        assert segment.canvas_context["context_basis"] == "chat_session"
        assert "canvas_action_ids" not in segment.canvas_context

    def test_legacy_explicit_canvas_id_is_advisory_without_action_ids(
        self, db_session,
    ):
        from core.models import CanvasAudit

        execution, _present_id, edit_id = self._seed_execution(
            db_session, session_id="session-legacy", include_present=False)
        canvas_id = db_session.get(CanvasAudit, edit_id).canvas_id
        execution.metadata_json = {"canvas_id": canvas_id}
        db_session.commit()
        db_session.refresh(execution)

        context = self._service(db_session)._execution_canvas_context(execution)

        assert context["canvas_id"] == canvas_id
        assert "canvas_action_ids" not in context
        assert context["context_basis"] == "legacy_explicit_metadata_advisory"






class TestReadCanvasAfterEventRows:
    """Regression 2026-08-31: email_send / email_send_attempt rows append to
    the audit trail WITHOUT a content key. When such an event row became the
    latest row, read_canvas fell back to the stale canvases.content column
    and served the creation-era snapshot — the user's current draft "went
    missing" after every send attempt. The read must scan back to the latest
    content-bearing row before considering legacy fallbacks."""

    def _patch_session(self, db_session):
        from unittest.mock import Mock, patch

        ctx = Mock()
        ctx.__enter__ = Mock(return_value=db_session)
        ctx.__exit__ = Mock(return_value=False)
        return patch("core.database.get_db_session", return_value=ctx)

    def _seed(self, db_session, canvas_id, rows, canvas_content):
        from datetime import datetime, timedelta, timezone

        from core.models import Canvas, CanvasAudit

        db_session.add(Canvas(
            id=canvas_id, tenant_id="default", created_by="user-1",
            name="Ancient", canvas_type="email", status="active",
            content=canvas_content,
        ))
        now = datetime.now(timezone.utc)
        for offset, (action, details) in enumerate(rows):
            db_session.add(CanvasAudit(
                canvas_id=canvas_id, tenant_id="default", action_type=action,
                user_id="user-1", canvas_type="email", details_json=details,
                created_at=now - timedelta(minutes=30 - offset),
            ))
        db_session.commit()

    @pytest.mark.asyncio
    async def test_read_skips_trailing_send_event_row(self, db_session):
        import uuid

        from tools.canvas_crud_tool import read_canvas

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        draft = {"to": "mark@x.ca", "cc": "vipul@y.ca", "subject": "Re: Quote",
                 "body": "Hi Mark,"}
        self._seed(db_session, canvas_id, [
            ("update", {"content": draft, "title": "Quote draft"}),
            ("email_send_attempt", {
                "canvas_type": "email", "component_type": "compose_form",
                "send_status": "failed", "payload": {"to": ["mark@x.ca"]},
            }),
        ], canvas_content={"type": "doc", "content": "ANCIENT CREATION DOC"})

        with self._patch_session(db_session):
            result = await read_canvas("user-1", canvas_id)

        assert result["success"] is True
        # The DRAFT, not the ancient creation snapshot, and not the event row
        assert result["content"] == draft
        # provenance (title/type) comes from the content-bearing row too
        assert result["title"] == "Quote draft"
        assert result["canvas_type"] == "email"

    @pytest.mark.asyncio
    async def test_read_still_falls_back_for_legacy_canvas(self, db_session):
        """Legacy canvas whose audit rows never carry a body: the
        canvases.content fallback must keep working."""
        import uuid

        from tools.canvas_crud_tool import read_canvas

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        self._seed(db_session, canvas_id, [
            ("create", {"source": "chat", "title": "Legacy doc"}),
        ], canvas_content={"type": "doc", "content": "The real legacy body"})

        with self._patch_session(db_session):
            result = await read_canvas("user-1", canvas_id)

        assert result["success"] is True
        # the legacy body is served (coerce_email_canvas wraps doc-shaped
        # content into the email composer shape — pre-existing behavior)
        assert result["content"].get("body") == "The real legacy body"


class TestRestoreDeletedCanvas:
    """Un-delete: the delete path is an append-only tombstone, so restore
    appends a 'restore' row carrying the pre-delete content forward. After
    restore, the canvas is listed again, readable, and writable."""

    def _seed_full_lifecycle(self, db_session, canvas_id, owner="user-1"):
        from datetime import datetime, timedelta, timezone

        from core.models import Canvas, CanvasAudit

        db_session.add(Canvas(
            id=canvas_id, tenant_id="default", created_by=owner,
            name="To delete", canvas_type="email", status="active",
            content={"to": "", "subject": "s", "body": "pre-delete body"},
        ))
        now = datetime.now(timezone.utc)
        rows = [
            ("create", {"content": {"to": "a@b.c", "subject": "s", "body": "draft one"}}),
            ("update", {"content": {"to": "a@b.c", "subject": "s", "body": "pre-delete body"}}),
            ("delete", {"deleted": True, "previous_action": "update"}),
        ]
        for offset, (action, details) in enumerate(rows):
            db_session.add(CanvasAudit(
                canvas_id=canvas_id, tenant_id="default", action_type=action,
                user_id=owner, canvas_type="email", details_json=details,
                created_at=now - timedelta(minutes=30 - offset),
            ))
        db_session.commit()

    def _patch_session(self, db_session):
        from unittest.mock import Mock, patch

        ctx = Mock()
        ctx.__enter__ = Mock(return_value=db_session)
        ctx.__exit__ = Mock(return_value=False)
        return patch("core.database.get_db_session", return_value=ctx)

    @pytest.mark.asyncio
    async def test_restore_appends_row_and_makes_canvas_listed_again(
        self, db_session,
    ):
        import uuid

        from tools.canvas_crud_tool import (
            list_canvases,
            restore_deleted_canvas,
        )

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        self._seed_full_lifecycle(db_session, canvas_id)

        with self._patch_session(db_session), \
             patch("tools.canvas_crud_tool._broadcast_canvas_update", new=AsyncMock()):
            # before: hidden from the default listing (latest row = delete)
            before = await list_canvases("user-1")
            assert all(c["canvas_id"] != canvas_id for c in before["canvases"])

            result = await restore_deleted_canvas("user-1", canvas_id)
            assert result["success"] is True

            after = await list_canvases("user-1")
            match = [c for c in after["canvases"] if c["canvas_id"] == canvas_id]
            assert match, "restored canvas must be listed again"
            assert match[0]["action_type"] != "delete"

    @pytest.mark.asyncio
    async def test_restore_carries_pre_delete_content(self, db_session):
        import uuid

        from tools.canvas_crud_tool import read_canvas, restore_deleted_canvas

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        self._seed_full_lifecycle(db_session, canvas_id)

        with self._patch_session(db_session), \
             patch("tools.canvas_crud_tool._broadcast_canvas_update", new=AsyncMock()):
            result = await restore_deleted_canvas("user-1", canvas_id)
            assert result["success"] is True
            read = await read_canvas("user-1", canvas_id)
            assert read.get("success") is not False
            content = read.get("content") or {}
            assert content.get("body") == "pre-delete body"

    @pytest.mark.asyncio
    async def test_restore_rejects_non_deleted_canvas(self, db_session):
        import uuid

        from tools.canvas_crud_tool import restore_deleted_canvas

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        self._seed_full_lifecycle(db_session, canvas_id)

        with self._patch_session(db_session):
            result = await restore_deleted_canvas("user-1", canvas_id)
            assert result["success"] is True
            # second restore: latest row is now "restore", not "delete"
            again = await restore_deleted_canvas("user-1", canvas_id)
            assert again["success"] is False
            assert "not deleted" in again["error"]

    @pytest.mark.asyncio
    async def test_restore_is_owner_only(self, db_session):
        import uuid

        from tools.canvas_crud_tool import restore_deleted_canvas

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        self._seed_full_lifecycle(db_session, canvas_id)

        with self._patch_session(db_session):
            result = await restore_deleted_canvas("someone-else", canvas_id)
            assert result["success"] is False
            assert "not found" in result["error"]


class TestSameSecondStrictRecency:
    """Legacy audit rows carry SECOND-precision timestamps: a delete and a
    restore fired in the same second TIED on created_at and the uuid
    tiebreak let the older action win — deletes "came back" (observed live
    2026-09-01, canvas 640ec9a9). Supersede rows must always sort strictly
    after the row they replace."""

    def _seed_tombstone_same_second(self, db_session, canvas_id):
        from datetime import datetime, timedelta, timezone

        from core.models import Canvas, CanvasAudit

        db_session.add(Canvas(
            id=canvas_id, tenant_id="default", created_by="user-1",
            name="Raced", canvas_type="email", status="active",
            content={"body": "the draft that must survive"},
        ))
        # LEGACY precision: whole-second created_at, delete + restore tied.
        base = datetime.now(timezone.utc).replace(microsecond=0)
        db_session.add(CanvasAudit(
            canvas_id=canvas_id, tenant_id="default", action_type="create",
            user_id="user-1", canvas_type="email",
            details_json={"content": {"body": "the draft that must survive"}},
            created_at=base,
        ))
        db_session.add(CanvasAudit(
            canvas_id=canvas_id, tenant_id="default", action_type="delete",
            user_id="user-1", canvas_type="email",
            details_json={"deleted": True}, created_at=base + timedelta(seconds=1),
        ))
        db_session.commit()
        return base

    def _patch_session(self, db_session):
        from unittest.mock import Mock, patch

        ctx = Mock()
        ctx.__enter__ = Mock(return_value=db_session)
        ctx.__exit__ = Mock(return_value=False)
        return patch("core.database.get_db_session", return_value=ctx)

    @pytest.mark.asyncio
    async def test_restore_beats_same_second_tombstone(self, db_session):
        import uuid

        from tools.canvas_crud_tool import (
            list_canvases,
            restore_deleted_canvas,
        )

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        base = self._seed_tombstone_same_second(db_session, canvas_id)

        with self._patch_session(db_session), \
             patch("tools.canvas_crud_tool._broadcast_canvas_update", new=AsyncMock()):
            before = await list_canvases("user-1")
            # same-second tie + uuid tiebreak must not hide the canvas
            # permanently — restore explicitly sorts past the tombstone.
            res = await restore_deleted_canvas("user-1", canvas_id)
            assert res["success"] is True

            after = await list_canvases("user-1")
            match = [c for c in after["canvases"] if c["canvas_id"] == canvas_id]
            assert match, "restored canvas must be listed"
            assert match[0]["action_type"] == "restore"

    @pytest.mark.asyncio
    async def test_delete_beats_same_second_restore(self, db_session):
        import uuid

        from tools.canvas_crud_tool import (
            delete_canvas,
            list_canvases,
            restore_deleted_canvas,
        )

        canvas_id = f"cv-{uuid.uuid4().hex[:8]}"
        base = self._seed_tombstone_same_second(db_session, canvas_id)

        with self._patch_session(db_session), \
             patch("tools.canvas_crud_tool._broadcast_canvas_update", new=AsyncMock()):
            # bring it back first (legacy tie: restore wins by id)
            await restore_deleted_canvas("user-1", canvas_id)
            # then delete — must strictly sort past the same-second restore
            res = await delete_canvas("user-1", canvas_id)
            assert res["success"] is True

            after = await list_canvases("user-1")
            assert all(c["canvas_id"] != canvas_id for c in after["canvases"])
