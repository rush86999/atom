"""Teaching-point editing.

The canvas Training tab shows the agent's learning journal (see
``GET /api/maturity/training/context`` → ``teaching_points``). Lessons are
PERMANENT — ``get_agent_lessons`` injects them into every chat turn, canvas
edit plan, and task execution — so a bad, duplicated, or superseded point must
be correctable in place, not only appendable:

- ``PATCH  /api/maturity/agents/{agent_id}/teaching-points/{point_id}``
- ``DELETE /api/maturity/agents/{agent_id}/teaching-points/{point_id}``

Editing is the correction of a lesson any signed-in human may teach (parity
with ``POST /api/agents/{id}/teach``); deleting standing guidance is
destructive and stays supervisor-gated (TEAM_LEAD+, the R65 gate).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from api.agent_maturity_routes import router
from core.auth import get_current_user
from core.database import get_db as _get_db
from core.models import AgentRegistry, AgentStatus, AuditLog, Canvas, CanvasAudit, User, UserRole
from core.student_learning_service import (
    delete_teaching_point,
    get_agent_lessons,
    get_teaching_history,
    update_teaching_point,
)


# ============================================================================
# Fixtures / helpers
# ============================================================================


def _make_client(db, viewer_id: str) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: db.get(User, viewer_id)
    app.dependency_overrides[_get_db] = lambda: db
    return TestClient(app)


@pytest.fixture
def supervisor_client(db_session):
    db_session.add(User(
        id="tp-lead", email="tp-lead@example.com", first_name="Tp",
        last_name="Lead", role=UserRole.TEAM_LEAD.value, status="active",
        tenant_id="t-a", workspace_id="ws-a", is_active=True,
    ))
    db_session.commit()
    return _make_client(db_session, "tp-lead")


@pytest.fixture
def member_client(db_session):
    db_session.add(User(
        id="tp-member", email="tp-member@example.com", first_name="Tp",
        last_name="Member", role=UserRole.MEMBER.value, status="active",
        tenant_id="t-a", workspace_id="ws-a", is_active=True,
    ))
    db_session.commit()
    return _make_client(db_session, "tp-member")


LOG = [
    {"source": "teacher", "teacher_agent_id": "human_supervisor",
     "topic": "email tone", "lesson": "Keep refund emails short.",
     "learned_at": "2026-08-30T10:00:00+00:00"},
    {"source": "observation", "observation_type": "human_correction",
     "summary": "Supervisor fixed the greeting.",
     "learned_at": "2026-08-31T09:00:00+00:00"},
]


def _agent(db, agent_id="agent-1", log=None, tenant_id="t-a", confidence=0.3):
    agent = AgentRegistry(
        id=agent_id, name="Hire One", category="email",
        module_path="m", class_name="C", status=AgentStatus.STUDENT.value,
        confidence_score=confidence, tenant_id=tenant_id, workspace_id="ws-a",
        configuration={"learning": {"log": [dict(e) for e in (log if log is not None else LOG)]}},
    )
    db.add(agent)
    db.commit()
    return agent


def _canvas(db, canvas_id="cv-tp"):
    canvas = Canvas(
        id=canvas_id, tenant_id="t-a", workspace_id="ws-a",
        created_by="tp-lead", name="Canvas", canvas_type="document",
        content={"type": "doc"}, status="active",
    )
    db.add(canvas)
    db.add(CanvasAudit(id="create-"+canvas_id,canvas_id=canvas_id,tenant_id="t-a",user_id="tp-lead",canvas_type="document",action_type="create",details_json={"content":{"type":"doc"}}))
    db.commit()
    return canvas


def _read_context(client, agent, canvas_id="cv-tp", db=None):
    if db is not None:
        # Force a real SELECT: the edit must be persisted, not just mutated
        # on the session's identity-mapped instance.
        db.expire_all()
    resp = client.get(
        "/api/maturity/training/context",
        params={"canvas_id": canvas_id, "agent_id": agent.id},
    )
    assert resp.status_code == 200
    return resp.json()["teaching_points"]


def _log(db, agent_id="agent-1"):
    from core.models import AgentRegistry as _A

    db.expire_all()
    row = db.query(_A).filter(_A.id == agent_id).first()
    return row.configuration["learning"]["log"]


# ============================================================================
# Service layer
# ============================================================================


class TestTeachingPointService:
    def test_edit_teacher_lesson_text_and_topic(self, db_session):
        agent = _agent(db_session)

        result = update_teaching_point(
            db_session, agent.id, "log:0",
            text="Keep refund emails under three sentences.",
            topic="refund tone",
        )

        assert result["status"] == "ok"
        entry = _log(db_session)[0]
        assert entry["lesson"] == "Keep refund emails under three sentences."
        assert entry["topic"] == "refund tone"
        assert entry["learned_at"] == "2026-08-30T10:00:00+00:00"  # preserved
        assert entry["edited_at"]  # stamped
        assert entry["id"]  # a stable id is minted on first edit
        assert entry["revision"] == 2

    def test_edit_does_not_touch_other_entries_or_confidence(self, db_session):
        agent = _agent(db_session, confidence=0.3)

        update_teaching_point(db_session, agent.id, "log:0", text="Rewritten rule.")

        log = _log(db_session)
        assert log[0]["lesson"] == "Rewritten rule."
        assert log[1]["summary"] == "Supervisor fixed the greeting."
        assert log[1].get("edited_at") is None
        db_session.refresh(agent)
        assert agent.confidence_score == pytest.approx(0.3)

    def test_edit_observation_edits_the_summary(self, db_session):
        agent = _agent(db_session)

        result = update_teaching_point(
            db_session, agent.id, "log:1", text="Corrected: always greet by name.",
        )

        assert result["status"] == "ok"
        assert _log(db_session)[1]["summary"] == "Corrected: always greet by name."
        assert _log(db_session)[1]["revision"] == 2

    def test_topic_is_not_editable_on_observations(self, db_session):
        """observation_type classifies the entry (human_correction IS standing
        guidance) — retyping it via a topic edit would silently change how the
        lesson is applied at work time."""
        agent = _agent(db_session)

        result = update_teaching_point(
            db_session, agent.id, "log:1", text="x", topic="hitl_approval",
        )

        assert result["status"] == "error"
        assert result["reason"] == "topic_not_editable"
        assert _log(db_session)[1]["observation_type"] == "human_correction"

    def test_legacy_entry_resolves_by_position_then_by_minted_id(self, db_session):
        agent = _agent(db_session)

        first = update_teaching_point(db_session, agent.id, "log:0", text="One.")
        assert first["status"] == "ok"
        minted = _log(db_session)[0]["id"]

        second = update_teaching_point(db_session, agent.id, minted, text="Two.")

        assert second["status"] == "ok"
        assert _log(db_session)[0]["lesson"] == "Two."
        # The positional handle is spent once the row carries a real id.
        assert update_teaching_point(db_session, agent.id, "log:0", text="Three.")["status"] == "error"

    def test_unknown_point_and_unknown_agent_report_not_found(self, db_session):
        agent = _agent(db_session)

        assert update_teaching_point(db_session, agent.id, "nope", text="x")["reason"] == "point_not_found"
        assert update_teaching_point(db_session, "ghost", "log:0", text="x")["reason"] == "agent_not_found"
        assert delete_teaching_point(db_session, agent.id, "log:99")["status"] == "error"

    def test_edit_reaches_work_time_lesson_injection(self, db_session):
        """The point of the journal: get_agent_lessons feeds every chat turn /
        canvas edit / task execution, so an edit must be what the agent gets."""
        agent = _agent(db_session)

        update_teaching_point(
            db_session, agent.id, "log:0",
            text="Never quote a rounded list price.",
        )

        lessons = get_agent_lessons(db_session, agent.id)
        teacher = next(entry for entry in lessons if entry.get("source") == "teacher")
        assert teacher["lesson"] == "Never quote a rounded list price."

    def test_delete_removes_only_the_targeted_entry(self, db_session):
        agent = _agent(db_session)

        result = delete_teaching_point(db_session, agent.id, "log:0")

        assert result["status"] == "ok"
        log = _log(db_session)
        assert len(log) == 1
        assert log[0]["observation_type"] == "human_correction"

    def test_preflushed_caller_work_survives_edit(self, db_session):
        """Serialization must not roll back changes the caller already
        flushed in the same transaction before this service call."""
        agent = _agent(db_session)
        db_session.add(Canvas(
            id="cv-preflush", tenant_id="t-a", workspace_id="ws-a",
            created_by="tp-lead", name="Preflush", canvas_type="document",
            content={"type": "doc"}, status="active",
        ))
        db_session.flush()
        assert not db_session.new
        assert not db_session.dirty
        assert not db_session.deleted

        result = update_teaching_point(
            db_session, agent.id, "log:0",
            text="Edited after caller flush.",
        )

        assert result["status"] == "ok"
        db_session.expire_all()
        assert db_session.query(Canvas).filter_by(id="cv-preflush").first() is not None
        assert _log(db_session)[0]["lesson"] == "Edited after caller flush."

    def test_actor_scope_is_enforced_at_locked_read(self, db_session):
        agent = _agent(db_session)
        agent_id = agent.id

        assert update_teaching_point(
            db_session, agent_id, "log:0", text="Cross tenant.",
            tenant_id="other-tenant", workspace_id="ws-a",
        )["reason"] == "agent_not_found"
        assert update_teaching_point(
            db_session, agent_id, "log:0", text="Cross workspace.",
            tenant_id="t-a", workspace_id="ws-other",
        )["reason"] == "agent_not_found"
        assert delete_teaching_point(
            db_session, agent_id, "log:0",
            tenant_id="other-tenant", workspace_id="ws-a",
        )["reason"] == "agent_not_found"
        assert _log(db_session, agent_id)[0]["lesson"] == "Keep refund emails short."

    def test_history_captures_provenance_source_run_id_with_priority(self, db_session):
        log = [{
            "source": "teacher",
            "teacher_agent_id": "human_supervisor",
            "topic": "formula",
            "lesson": "Use the reviewed formula.",
            "provenance": {
                "kind": "reviewed_formula",
                "source_run_id": "run-provenance",
            },
            "source_run_id": "run-entry",
            "details": {"source_run_id": "run-details"},
        }]
        agent = _agent(db_session, log=log)

        updated = update_teaching_point(
            db_session, agent.id, "log:0",
            text="Use the corrected formula.",
            actor_id="tp-lead", reason="formula fix",
        )
        assert updated["status"] == "ok"
        withdrawn = delete_teaching_point(
            db_session, agent.id, updated["point_id"],
            actor_id="tp-lead", reason="withdraw formula",
        )
        assert withdrawn["status"] == "ok"

        events = get_teaching_history(
            db_session, agent.id, tenant_id="t-a", workspace_id="ws-a",
        )
        assert [event["action"] for event in events] == ["withdrawn", "corrected"]
        assert [event["source_run_id"] for event in events] == [
            "run-provenance", "run-provenance",
        ]


# ============================================================================
# API routes
# ============================================================================


class TestTeachingPointRoutes:
    def test_read_payload_exposes_stable_ids(self, supervisor_client, db_session):
        agent = _agent(db_session)
        _canvas(db_session)

        points = _read_context(supervisor_client, agent)

        assert [p["id"] for p in points] == ["log:1", "log:0"]

    def test_reviewed_formula_flag_survives_text_edit(self, supervisor_client, db_session):
        from core.formula_output_contract import REVIEWED_FORMULA

        log = [
            {"id": "tp-reviewed-formula", "source": "teacher",
             "teacher_agent_id": "human_supervisor", "topic": "formula",
             "lesson": "Use the reviewed formula.",
             "provenance": {"kind": REVIEWED_FORMULA, "formula_id": "formula-1"}},
            {"id": "tp-unrelated-provenance", "source": "teacher",
             "teacher_agent_id": "human_supervisor", "topic": "other",
             "lesson": "Unrelated provenance.",
             "provenance": {"kind": "manual_authoring", "formula_id": "formula-2"}},
            {"id": "tp-malformed-provenance", "source": "teacher",
             "teacher_agent_id": "human_supervisor", "topic": "other",
             "lesson": "Malformed provenance.", "provenance": "not-a-dict"},
        ]
        agent = _agent(db_session, log=log)
        _canvas(db_session)

        points = {p["id"]: p for p in _read_context(supervisor_client, agent)}
        assert set(points) == {
            "tp-reviewed-formula", "tp-unrelated-provenance", "tp-malformed-provenance",
        }
        assert points["tp-reviewed-formula"]["reviewed_formula"] is True
        assert "provenance" not in points["tp-reviewed-formula"]
        for point_id in ("tp-unrelated-provenance", "tp-malformed-provenance"):
            assert "reviewed_formula" not in points[point_id]
            assert "provenance" not in points[point_id]

        resp = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/tp-reviewed-formula",
            json={"text": "Keep refund emails short and clear."},
        )
        assert resp.status_code == 200

        points = {
            p["id"]: p
            for p in _read_context(supervisor_client, agent, db=db_session)
        }
        edited = points["tp-reviewed-formula"]
        assert edited["text"] == "Keep refund emails short and clear."
        assert edited["reviewed_formula"] is True
        assert edited["revision"] == 2
        assert edited["edited_at"]
        assert "provenance" not in edited
        for point_id in ("tp-unrelated-provenance", "tp-malformed-provenance"):
            assert "reviewed_formula" not in points[point_id]
            assert "provenance" not in points[point_id]

    def test_supervisor_edit_is_reflected_in_the_journal(self, supervisor_client, db_session):
        agent = _agent(db_session)
        _canvas(db_session)

        resp = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"text": "Always CC the team lead.", "topic": "cc policy"},
        )

        assert resp.status_code == 200
        points = _read_context(supervisor_client, agent, db=db_session)
        teacher = next(p for p in points if p["source"] == "teacher")
        assert teacher["text"] == "Always CC the team lead."
        assert teacher["topic"] == "cc policy"
        assert teacher["edited_at"]
        assert teacher["id"]
        assert teacher["revision"] == 2

    def test_sequential_text_only_then_topic_only_edits_advance_revision(
        self, db_session,
    ):
        agent = _agent(db_session)

        first = update_teaching_point(
            db_session, agent.id, "log:0",
            text="Keep refund emails under three sentences.",
        )

        assert first["status"] == "ok"
        first_entry = _log(db_session)[0]
        minted_id = first_entry["id"]
        assert minted_id
        assert first["point_id"] == minted_id
        assert first_entry["revision"] == 2
        assert first_entry["learned_at"] == "2026-08-30T10:00:00+00:00"

        second = update_teaching_point(
            db_session, agent.id, minted_id,
            topic="refund tone",
        )

        assert second["status"] == "ok"
        second_entry = _log(db_session)[0]
        assert second["point_id"] == minted_id
        assert second_entry["id"] == minted_id
        assert second_entry["revision"] == 3
        assert second_entry["learned_at"] == "2026-08-30T10:00:00+00:00"
        assert second_entry["lesson"] == "Keep refund emails under three sentences."
        assert second_entry["topic"] == "refund tone"

    def test_member_may_edit_but_not_delete(self, member_client, db_session):
        """Teaching is the guidance channel any signed-in human owns (parity
        with /teach); removing standing guidance stays supervisor-only."""
        agent = _agent(db_session)
        _canvas(db_session)

        edit = member_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"text": "Corrected wording."},
        )
        assert edit.status_code == 200

        delete = member_client.delete(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0"
        )
        assert delete.status_code == 403
        assert len(_log(db_session)) == 2

    def test_supervisor_delete_removes_the_point(self, supervisor_client, db_session):
        agent = _agent(db_session)
        _canvas(db_session)

        resp = supervisor_client.delete(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0"
        )

        assert resp.status_code == 200
        assert len(_log(db_session)) == 1

    def test_foreign_tenant_agent_404s(self, supervisor_client, db_session):
        agent = _agent(db_session, "agent-foreign", tenant_id="other-tenant")

        resp = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"text": "sneaky"},
        )

        assert resp.status_code == 404
        assert _log(db_session, "agent-foreign")[0]["lesson"] == "Keep refund emails short."

    def test_url_encoded_handle_resolves(self, supervisor_client, db_session):
        """The panel sends the handle URL-encoded (`log%3A0`); the route must
        decode it to the same positional handle."""
        agent = _agent(db_session)

        resp = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log%3A0",
            json={"text": "Encoded handle still edits the right lesson."},
        )

        assert resp.status_code == 200
        assert _log(db_session)[0]["lesson"] == "Encoded handle still edits the right lesson."

    def test_unknown_point_404s_and_empty_patch_400s(self, supervisor_client, db_session):
        agent = _agent(db_session)
        _canvas(db_session)

        missing = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:42",
            json={"text": "x"},
        )
        assert missing.status_code == 404

        empty = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0", json={},
        )
        assert empty.status_code == 400


class TestTeachingPointHistory:
    def _history(self, client, agent_id):
        resp = client.get(f"/api/maturity/agents/{agent_id}/teaching-history")
        assert resp.status_code == 200
        return resp.json()["events"]

    def test_two_corrections_newest_first(self, supervisor_client, db_session):
        agent = _agent(db_session)

        first = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"text": "First correction.", "reason": "clarify"},
        )
        assert first.status_code == 200
        point_id = first.json()["teaching_point"]["id"]
        second = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/{point_id}",
            json={
                "text": "Second correction.",
                "reason": "tighten",
                "expected_revision": 2,
            },
        )
        assert second.status_code == 200

        events = self._history(supervisor_client, agent.id)
        assert [e["action"] for e in events] == ["corrected", "corrected"]
        latest, earlier = events
        assert latest["point_id"] == point_id
        assert latest["actor_id"] == "tp-lead"
        assert latest["at"]
        assert latest["reason"] == "tighten"
        assert latest["from_revision"] == 2
        assert latest["to_revision"] == 3
        assert latest["before_text"] == "First correction."
        assert latest["after_text"] == "Second correction."
        assert latest["changed_fields"] == ["text"]
        assert latest["source_run_id"] is None
        assert earlier["point_id"] == point_id
        assert earlier["from_revision"] == 1
        assert earlier["to_revision"] == 2
        assert earlier["before_text"] == "Keep refund emails short."
        assert earlier["after_text"] == "First correction."
        assert earlier["reason"] == "clarify"
        assert earlier["changed_fields"] == ["text"]

    def test_withdrawal_persists_history_after_delete(self, supervisor_client, db_session):
        agent = _agent(db_session)

        resp = supervisor_client.request(
            "DELETE",
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"reason": "obsolete", "expected_revision": 1},
        )
        assert resp.status_code == 200
        assert len(_log(db_session)) == 1

        events = self._history(supervisor_client, agent.id)
        assert len(events) == 1
        event = events[0]
        assert event["action"] == "withdrawn"
        assert event["point_id"] == "log:0"
        assert event["actor_id"] == "tp-lead"
        assert event["reason"] == "obsolete"
        assert event["from_revision"] == 1
        assert event["to_revision"] is None
        assert event["before_text"] == "Keep refund emails short."
        assert event["after_text"] is None
        assert event["changed_fields"] == []
        main_agent = db_session.query(AgentRegistry).filter_by(id=agent.id).first()
        config_json = repr(main_agent.configuration)
        assert "obsolete" not in config_json

    def test_stale_edit_and_delete_conflict_without_commit(self, supervisor_client, db_session):
        agent = _agent(db_session)
        first = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"text": "Accepted correction.", "reason": "ok"},
        )
        assert first.status_code == 200
        point_id = first.json()["teaching_point"]["id"]

        stale_edit = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/{point_id}",
            json={"text": "Lost update.", "expected_revision": 1},
        )
        assert stale_edit.status_code == 409
        log = _log(db_session)
        assert log[0]["lesson"] == "Accepted correction."
        assert log[0]["revision"] == 2

        stale_delete = supervisor_client.request(
            "DELETE",
            f"/api/maturity/agents/{agent.id}/teaching-points/{point_id}",
            json={"expected_revision": 1},
        )
        assert stale_delete.status_code == 409
        assert len(_log(db_session)) == 2
        assert len(self._history(supervisor_client, agent.id)) == 1

    def test_history_role_and_workspace_scope(self, supervisor_client, member_client, db_session):
        agent = _agent(db_session)

        denied = member_client.get(
            f"/api/maturity/agents/{agent.id}/teaching-history"
        )
        assert denied.status_code == 403

        agent.workspace_id = "ws-b"
        db_session.commit()
        cross_edit = supervisor_client.patch(
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"text": "Cross-workspace edit."},
        )
        assert cross_edit.status_code == 404
        cross_delete = supervisor_client.request(
            "DELETE",
            f"/api/maturity/agents/{agent.id}/teaching-points/log:0",
            json={"reason": "cross"},
        )
        assert cross_delete.status_code == 404
        cross_history = supervisor_client.get(
            f"/api/maturity/agents/{agent.id}/teaching-history"
        )
        assert cross_history.status_code == 404
        assert _log(db_session)[0]["lesson"] == "Keep refund emails short."

    def test_failed_commit_rolls_back_edit_and_event(self, db_session, monkeypatch):
        import core.student_learning_service as service

        agent = _agent(db_session)
        seen_event_before_commit = []

        def failing_commit(db, target_agent, log):
            seen_event_before_commit.append(
                any(isinstance(obj, AuditLog) for obj in db.new)
            )
            raise RuntimeError("commit failed")

        monkeypatch.setattr(service, "_commit_log", failing_commit)
        with pytest.raises(RuntimeError):
            service.update_teaching_point(
                db_session, agent.id, "log:0",
                text="Must not persist.", reason="rollback",
                actor_id="tp-lead",
            )

        assert seen_event_before_commit == [True]
        db_session.expire_all()
        row = db_session.query(AgentRegistry).filter_by(id=agent.id).first()
        assert row.configuration["learning"]["log"][0]["lesson"] == (
            "Keep refund emails short."
        )
        assert db_session.query(AuditLog).count() == 0

        with pytest.raises(RuntimeError):
            service.delete_teaching_point(
                db_session, agent.id, "log:0",
                reason="rollback", actor_id="tp-lead",
            )
        db_session.expire_all()
        assert len(
            db_session.query(AgentRegistry).filter_by(id=agent.id).first()
            .configuration["learning"]["log"]
        ) == 2
        assert db_session.query(AuditLog).count() == 0
