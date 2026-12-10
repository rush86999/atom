"""Focused tests for exact-execution episode ledger identity.

These cover the optional ``execution_id`` path added to
``EpisodeSegmentationService.create_episode_from_session`` and its
propagation through ``core.episode_integration``.

The rest of the segmentation suite uses a mocked DB session; this file does
too so it stays independent of the test database configuration.
"""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
from sqlalchemy.orm import Session

from core.episode_integration import (
    _create_episode_after_execution,
    trigger_episode_creation,
)
from core.episode_segmentation_service import EpisodeSegmentationService
from core.models import (
    AgentEpisode,
    AgentExecution,
    AgentRegistry,
    AgentStatus,
    ChatMessage,
    ChatSession,
)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

def _sample_session() -> ChatSession:
    return ChatSession(
        id="session1",
        user_id="user1",
        created_at=datetime.now() - timedelta(minutes=20),
    )


def _sample_agent() -> AgentRegistry:
    return AgentRegistry(
        id="agent1",
        name="Test Agent",
        user_id="user1",
        tenant_id="tenant-a",
        workspace_id="ws-agent",
        status=AgentStatus.INTERN,
        confidence_score=0.8,
    )


def _sample_execution(
    *,
    execution_id: str = "exec1",
    agent_id: str = "agent1",
    session_id: str = "session1",
    user_id: str = "user1",
    tenant_id: str = "tenant-a",
    workspace_id: str = "ws-42",
) -> AgentExecution:
    now = datetime.now()
    return AgentExecution(
        id=execution_id,
        agent_id=agent_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        status="completed",
        input_summary="Do the work",
        result_summary="Work completed",
        started_at=now - timedelta(minutes=10),
        completed_at=now - timedelta(minutes=9),
        metadata_json={"session_id": session_id, "user_id": user_id},
    )


def _sample_messages() -> list:
    now = datetime.now()
    return [
        ChatMessage(
            id="m1",
            conversation_id="session1",
            role="user",
            content="Please process the report",
            created_at=now - timedelta(minutes=10),
        ),
        ChatMessage(
            id="m2",
            conversation_id="session1",
            role="assistant",
            content="The report is processed",
            created_at=now - timedelta(minutes=9),
        ),
    ]


def _make_db(
    *,
    session: ChatSession,
    agent: AgentRegistry,
    execution: AgentExecution = None,
    existing_episode: AgentEpisode = None,
    messages=None,
    executions=None,
) -> Mock:
    """Route ``db.query(Model)`` to per-model canned results."""
    db = Mock(spec=Session)
    db.add = Mock()
    db.commit = Mock()
    db.rollback = Mock()

    def _query(model):
        query = Mock()
        query.filter = Mock(return_value=query)
        query.order_by = Mock(return_value=query)
        query.first = Mock(return_value=None)
        query.all = Mock(return_value=[])

        if model is ChatSession:
            query.first = Mock(return_value=session)
        elif model is ChatMessage:
            query.all = Mock(return_value=messages or [])
        elif model is AgentExecution:
            query.first = Mock(return_value=execution)
            query.all = Mock(return_value=executions if executions is not None else [])
        elif model is AgentRegistry:
            query.first = Mock(return_value=agent)
        elif model is AgentEpisode:
            query.first = Mock(return_value=existing_episode)
        # CanvasAudit / AgentFeedback keep the empty defaults.

        return query

    db.query = Mock(side_effect=_query)
    return db


def _added_episode_rows(db: Mock) -> list:
    return [
        call.args[0]
        for call in db.add.call_args_list
        if call.args and isinstance(call.args[0], AgentEpisode)
    ]


@pytest.fixture
def service_factory():
    """Build a service with archive disabled; patches are scoped per call."""
    def _build(db: Mock) -> EpisodeSegmentationService:
        with patch(
            "core.episode_segmentation_service.get_lancedb_handler"
        ) as handler_patch:
            lancedb = Mock()
            lancedb.db = None  # skip LanceDB archival
            lancedb.embed_text = Mock(return_value=[1.0, 0.0, 0.0])
            handler_patch.return_value = lancedb
            with patch("core.episode_segmentation_service.CanvasSummaryService"):
                service = EpisodeSegmentationService(db=db, llm_service=Mock())
        service.lancedb = lancedb
        return service

    return _build


# ---------------------------------------------------------------------------
# Exact execution identity
# ---------------------------------------------------------------------------

class TestExactExecutionEpisodeIdentity:

    @pytest.mark.asyncio
    async def test_persists_bound_execution_identity(self, service_factory):
        session = _sample_session()
        agent = _sample_agent()
        execution = _sample_execution()
        db = _make_db(
            session=session,
            agent=agent,
            execution=execution,
            messages=_sample_messages(),
            executions=[execution],
        )
        service = service_factory(db)

        episode = await service.create_episode_from_session(
            session_id="session1",
            agent_id="agent1",
            force_create=True,
            execution_id="exec1",
        )

        expected_id = service._deterministic_episode_id(
            "session1", "agent1", "exec1"
        )
        assert episode is not None
        assert episode["id"] == expected_id
        assert episode["execution_id"] == "exec1"
        # Real execution workspace/tenant, not the legacy defaults.
        assert episode["workspace_id"] == "ws-42"
        assert episode["tenant_id"] == "tenant-a"

        rows = _added_episode_rows(db)
        assert len(rows) == 1
        row = rows[0]
        assert row.id == expected_id
        assert row.session_id == "session1"
        assert row.execution_id == "exec1"
        assert row.workspace_id == "ws-42"
        assert row.tenant_id == "tenant-a"

    @pytest.mark.asyncio
    async def test_bound_execution_outside_legacy_window_is_still_used(
        self, service_factory
    ):
        """The exact run participates even if the time-window query missed it."""
        session = _sample_session()
        agent = _sample_agent()
        execution = _sample_execution()
        db = _make_db(
            session=session,
            agent=agent,
            execution=execution,
            messages=_sample_messages(),
            executions=[],  # legacy time-window query returned nothing
        )
        service = service_factory(db)

        episode = await service.create_episode_from_session(
            session_id="session1",
            agent_id="agent1",
            force_create=True,
            execution_id="exec1",
        )

        assert episode is not None
        assert episode["execution_id"] == "exec1"
        rows = _added_episode_rows(db)
        assert len(rows) == 1
        assert rows[0].execution_id == "exec1"
        assert rows[0].session_id == "session1"

    @pytest.mark.asyncio
    async def test_sequential_retry_reuses_completed_row_without_writes(
        self, service_factory
    ):
        session = _sample_session()
        agent = _sample_agent()
        execution = _sample_execution()
        deterministic_id = EpisodeSegmentationService._deterministic_episode_id(
            "session1", "agent1", "exec1"
        )
        existing = AgentEpisode(
            id=deterministic_id,
            agent_id="agent1",
            tenant_id="tenant-a",
            execution_id="exec1",
            workspace_id="ws-42",
            session_id="session1",
            task_description="Original task",
            maturity_at_time="INTERN",
            constitutional_score=None,
            human_intervention_count=0,
            confidence_score=0.8,
            outcome="success",
            success=True,
            status="completed",
            metadata_json={
                "session_id": "session1",
                "execution_id": "exec1",
                "title": "Original title",
                "topics": ["report"],
            },
        )
        db = _make_db(
            session=session,
            agent=agent,
            execution=execution,
            existing_episode=existing,
            messages=_sample_messages(),
            executions=[execution],
        )
        service = service_factory(db)

        episode = await service.create_episode_from_session(
            session_id="session1",
            agent_id="agent1",
            force_create=True,
            execution_id="exec1",
        )

        assert episode is not None
        assert episode["reused"] is True
        assert episode["id"] == deterministic_id
        assert episode["execution_id"] == "exec1"
        assert episode["workspace_id"] == "ws-42"
        # No second row, no segment/back-link writes, no commit.
        db.add.assert_not_called()
        db.commit.assert_not_called()
        assert existing.status == "completed"
        assert existing.task_description == "Original task"

    @pytest.mark.asyncio
    async def test_foreign_session_execution_is_refused_without_writes(
        self, service_factory
    ):
        session = _sample_session()
        agent = _sample_agent()
        # Execution claims a different chat session — exact lookup must refuse.
        execution = _sample_execution(session_id="some-other-session")
        db = _make_db(
            session=session,
            agent=agent,
            execution=execution,
            messages=_sample_messages(),
            executions=[execution],
        )
        service = service_factory(db)

        episode = await service.create_episode_from_session(
            session_id="session1",
            agent_id="agent1",
            force_create=True,
            execution_id="exec1",
        )

        assert episode is None
        db.add.assert_not_called()
        db.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_wrong_agent_execution_is_refused_without_writes(
        self, service_factory
    ):
        session = _sample_session()
        agent = _sample_agent()
        execution = _sample_execution(agent_id="different-agent")
        db = _make_db(
            session=session,
            agent=agent,
            execution=execution,
            messages=_sample_messages(),
            executions=[],
        )
        service = service_factory(db)

        episode = await service.create_episode_from_session(
            session_id="session1",
            agent_id="agent1",
            force_create=True,
            execution_id="exec1",
        )

        assert episode is None
        db.add.assert_not_called()
        db.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_missing_persisted_session_binding_is_refused_without_writes(
        self, service_factory
    ):
        session = _sample_session()
        agent = _sample_agent()
        execution = _sample_execution()
        # Simulate an execution whose persisted metadata lost its binding.
        execution.metadata_json = {"user_id": "user1"}
        db = _make_db(
            session=session,
            agent=agent,
            execution=execution,
            messages=_sample_messages(),
            executions=[execution],
        )
        service = service_factory(db)

        episode = await service.create_episode_from_session(
            session_id="session1",
            agent_id="agent1",
            force_create=True,
            execution_id="exec1",
        )

        assert episode is None
        db.add.assert_not_called()
        db.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_legacy_call_without_execution_id_is_unchanged(
        self, service_factory
    ):
        session = _sample_session()
        agent = _sample_agent()
        db = _make_db(
            session=session,
            agent=agent,
            messages=_sample_messages(),
            executions=[],
        )
        service = service_factory(db)

        episode = await service.create_episode_from_session(
            session_id="session1",
            agent_id="agent1",
            force_create=True,
        )

        assert episode is not None
        assert episode["execution_id"] is None
        assert episode["workspace_id"] == "default"
        assert episode["tenant_id"] == "default"
        # Legacy id is random, so it cannot equal the deterministic run id.
        assert episode["id"] != service._deterministic_episode_id(
            "session1", "agent1", "exec1"
        )

        rows = _added_episode_rows(db)
        assert len(rows) == 1
        assert rows[0].execution_id is None
        assert rows[0].session_id is None
        assert rows[0].workspace_id == "default"
        assert rows[0].tenant_id == "default"


# ---------------------------------------------------------------------------
# Integration propagation
# ---------------------------------------------------------------------------

class TestEpisodeIntegrationPropagation:

    @pytest.mark.asyncio
    async def test_background_helper_forwards_execution_id(self):
        db = Mock()
        context = Mock()
        context.__enter__ = Mock(return_value=db)
        context.__exit__ = Mock(return_value=False)

        with patch(
            "core.database.get_db_session", return_value=context
        ), patch(
            "core.episode_segmentation_service.EpisodeSegmentationService"
        ) as service_cls:
            service = service_cls.return_value
            service.create_episode_from_session = AsyncMock(return_value=None)

            await _create_episode_after_execution(
                "session1", "agent1", "Title", execution_id="exec1"
            )

            service.create_episode_from_session.assert_awaited_once_with(
                session_id="session1",
                agent_id="agent1",
                title="Title",
                force_create=False,
                execution_id="exec1",
            )

    def test_trigger_accepts_legacy_positional_arguments(self):
        with patch(
            "core.episode_integration._create_episode_after_execution"
        ) as create, patch(
            "core.episode_integration.asyncio.create_task"
        ) as create_task:
            create.return_value = Mock()

            # Old five-positional-argument call site.
            trigger_episode_creation(
                "session1", "agent1", "Title", "user1", "workspace1"
            )

            create.assert_called_once_with(
                "session1", "agent1", "Title", execution_id=None
            )
            create_task.assert_called_once()

    def test_trigger_forwards_execution_id(self):
        with patch(
            "core.episode_integration._create_episode_after_execution"
        ) as create, patch(
            "core.episode_integration.asyncio.create_task"
        ) as create_task:
            create.return_value = Mock()

            trigger_episode_creation(
                "session1", "agent1", "Title", "user1", "workspace1",
                execution_id="exec1",
            )

            create.assert_called_once_with(
                "session1", "agent1", "Title", execution_id="exec1"
            )
            create_task.assert_called_once()
