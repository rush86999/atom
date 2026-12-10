"""Focused synthetic tests for exact Chat-linked execution affinity.

These cover the narrow production route:
* GenericAgent persists a Chat-linked run as a receipt with explicit session
  identity, but does not mint a second per-execution episode.
* Episode segmentation binds those receipts by persisted session identity,
  including completion-time rows, and never borrows another chat's run.
* Legacy rows with no persisted session identity keep the old time-window
  fallback, and proposal-owned runs remain untouched.
"""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import core.episode_segmentation_service as segmentation
import core.generic_agent as ga
from core.models import AgentExecution


class _FakeQuery:
    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return None

    def all(self):
        return []


class _FakeDB:
    def __init__(self):
        self.added = []
        self.commits = 0

    def query(self, _model):
        return _FakeQuery()

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.commits += 1


def _fake_db_session(db):
    @contextmanager
    def _session():
        yield db

    return _session


def _new_agent(agent_id="agent-1"):
    agent = ga.GenericAgent.__new__(ga.GenericAgent)
    agent.id = agent_id
    agent.workspace_id = "ws-1"
    agent.tenant_id = "tenant-1"
    agent.config = {}
    return agent


def _neutralize_admission(monkeypatch):
    import core.governance_tier as governance_tier

    monkeypatch.setattr(
        governance_tier, "admitted_coordination_declaration",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        governance_tier, "admitted_action_tier",
        lambda *args, **kwargs: (False, None),
    )


def _patch_provenance(monkeypatch):
    try:
        import core.llm.model_provenance as model_provenance
    except Exception:  # pragma: no cover - repository always ships this module
        return
    monkeypatch.setattr(
        model_provenance, "capture_model_provenance",
        lambda *args, **kwargs: {},
    )


def test_selection_uses_exact_persisted_session_identity():
    last_message = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    bound_current = SimpleNamespace(
        id="run-current",
        started_at=last_message + timedelta(minutes=5),  # completion-time row
        metadata_json={"session_id": "chat-A"},
    )
    bound_other = SimpleNamespace(
        id="run-other",
        started_at=last_message - timedelta(minutes=5),
        metadata_json={"session_id": "chat-B"},
    )
    legacy_inside = SimpleNamespace(
        id="run-legacy-inside",
        started_at=last_message - timedelta(minutes=1),
        metadata_json={},
    )
    legacy_after = SimpleNamespace(
        id="run-legacy-after",
        started_at=last_message + timedelta(minutes=1),
        metadata_json=None,
    )

    selected = segmentation._select_session_executions(
        [bound_current, bound_other, legacy_inside, legacy_after],
        "chat-A",
        last_message,
    )

    assert [execution.id for execution in selected] == [
        "run-current",
        "run-legacy-inside",
    ]


def test_legacy_unbound_executions_keep_time_window_behavior():
    last_message = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    inside = SimpleNamespace(
        id="legacy-inside",
        started_at=last_message - timedelta(seconds=30),
        metadata_json={},
    )
    outside = SimpleNamespace(
        id="legacy-outside",
        started_at=last_message + timedelta(seconds=30),
        metadata_json={},
    )

    selected = segmentation._select_session_executions(
        [inside, outside], "chat-A", last_message)

    assert [execution.id for execution in selected] == ["legacy-inside"]


def test_session_receipt_persists_identity_without_per_execution_episode(
        monkeypatch):
    db = _FakeDB()
    monkeypatch.setattr(ga, "get_db_session", _fake_db_session(db))
    _neutralize_admission(monkeypatch)
    _patch_provenance(monkeypatch)

    episode_calls = []

    class _EpisodeSpy:
        def __init__(self, *_args, **_kwargs):
            pass

        async def create_episode_from_execution(self, **kwargs):
            episode_calls.append(kwargs)

    import core.episode_service as episode_service
    monkeypatch.setattr(episode_service, "EpisodeService", _EpisodeSpy)

    agent = _new_agent()
    context = {
        "session_id": "chat-A",
        "run_id": "run-1",
        "user_id": "user-1",
    }

    ok = asyncio.run(agent._persist_execution_record(
        "hello",
        {"status": "success", "output": "done"},
        context,
        session_receipt=True,
        create_episode=False,
    ))

    assert ok is True
    assert len(db.added) == 1
    row = db.added[0]
    assert isinstance(row, AgentExecution)
    assert row.id == "run-1"
    assert row.metadata_json["session_id"] == "chat-A"
    assert episode_calls == []


def test_proposal_owned_session_run_is_not_persisted_here(monkeypatch):
    db = _FakeDB()
    monkeypatch.setattr(ga, "get_db_session", _fake_db_session(db))
    _neutralize_admission(monkeypatch)
    _patch_provenance(monkeypatch)

    agent = _new_agent()
    ok = asyncio.run(agent._persist_execution_record(
        "hello",
        {"status": "success", "output": "done"},
        {"session_id": "chat-A", "run_id": "run-1", "proposal_id": "proposal-1"},
        session_receipt=False,
    ))

    assert ok is True
    assert db.added == []


def test_non_session_run_keeps_its_per_execution_episode(monkeypatch):
    db = _FakeDB()
    monkeypatch.setattr(ga, "get_db_session", _fake_db_session(db))
    _neutralize_admission(monkeypatch)
    _patch_provenance(monkeypatch)

    episode_calls = []

    class _EpisodeSpy:
        def __init__(self, *_args, **_kwargs):
            pass

        async def create_episode_from_execution(self, **kwargs):
            episode_calls.append(kwargs)

    import core.episode_service as episode_service
    monkeypatch.setattr(episode_service, "EpisodeService", _EpisodeSpy)

    agent = _new_agent()
    ok = asyncio.run(agent._persist_execution_record(
        "scheduled task",
        {"status": "success", "output": "done"},
        {"run_id": "run-2"},
    ))

    assert ok is True
    assert len(db.added) == 1
    assert "session_id" not in (db.added[0].metadata_json or {})
    assert [call["execution_id"] for call in episode_calls] == ["run-2"]


@pytest.mark.parametrize(
    "context, expected_receipt, expected_episode",
    [
        ({"session_id": "chat-A"}, True, False),
        ({}, False, True),
        ({"session_id": "chat-A", "proposal_id": "p-1"}, False, True),
    ],
)
def test_record_execution_chooses_session_receipt_only_for_chat_runs(
        monkeypatch, context, expected_receipt, expected_episode):
    _neutralize_admission(monkeypatch)

    agent = _new_agent()
    captured = {}

    async def _record_experience(_experience):
        return None

    agent.world_model = SimpleNamespace(record_experience=_record_experience)

    async def _persist(_input_text, _result, _context=None, **kwargs):
        captured.update(kwargs)
        return True

    agent._persist_execution_record = _persist

    asyncio.run(agent._record_execution(
        "hello",
        {"status": "waiting", "output": ""},
        dict(context),
    ))

    assert captured["session_receipt"] is expected_receipt
    assert captured["create_episode"] is expected_episode
