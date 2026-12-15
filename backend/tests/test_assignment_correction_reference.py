import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import assignment_routes as routes


class _Lifecycle:
    def __init__(self, record):
        self.record = record

    def get_task(self, run_id):
        return self.record


class _Executor:
    def __init__(self, record=None):
        self.record = record or {}
        self.lifecycle = _Lifecycle(self.record)

    def status(self, run_id):
        return {"run_id": run_id}


def _user(user_id="user-1"):
    return SimpleNamespace(id=user_id, tenant_id="tenant-1", workspace_id="workspace-1")


def _run(created_by="user-1"):
    return {
        "tenant_id": "tenant-1",
        "workspace_id": "workspace-1",
        "created_by": created_by,
    }


def _hold_record(
    *,
    assignment_status="waiting",
    question_status="open",
    question_kind="missing_evidence",
    question_step_id="step-1",
    gap_ids=None,
    waiting_state="waiting_for_person",
    waiting_party="owner",
    waiting_resume_on="answer",
):
    return {
        "assignment": {
            "status": assignment_status,
            "steps": [{
                "step_id": "step-1",
                "status": "waiting",
                "waiting": {
                    "state": waiting_state,
                    "party": waiting_party,
                    "resume_on": waiting_resume_on,
                },
                "gap_ids": (
                    ["question-1"] if gap_ids is None else gap_ids),
            }],
        },
        "task_revision": {
            "unresolved": [{
                "question_id": "question-1",
                "step_id": question_step_id,
                "kind": question_kind,
                "status": question_status,
            }],
        },
    }


def test_corrects_run_id_is_trimmed_and_requires_completed_assignment(monkeypatch):
    calls = []
    record = {"assignment": {"status": "completed"}}
    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: calls.append(run_id) or _run())
    monkeypatch.setattr(routes, "_executor", lambda run: _Executor(record))

    assert routes._validate_corrects_run_id("  prior-run  ", _user()) == "prior-run"
    assert calls == ["prior-run"]


@pytest.mark.parametrize("value", ["", "   ", "x" * 129])
def test_blank_or_oversized_corrects_run_id_is_rejected_before_lookup(monkeypatch, value):
    monkeypatch.setattr(routes, "_scoped_run", lambda *args: pytest.fail("lookup should not run"))

    with pytest.raises(HTTPException) as exc:
        routes._validate_corrects_run_id(value, _user())

    assert exc.value.status_code == 422


def test_foreign_or_incomplete_corrects_run_id_is_rejected(monkeypatch):
    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: _run(created_by="someone-else"))
    with pytest.raises(HTTPException) as exc:
        routes._validate_corrects_run_id("prior-run", _user())
    assert exc.value.status_code == 404

    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: _run())
    monkeypatch.setattr(
        routes, "_executor", lambda run: _Executor({"assignment": {"status": "running"}})
    )
    with pytest.raises(HTTPException) as exc:
        routes._validate_corrects_run_id("prior-run", _user())
    assert exc.value.status_code == 422


@pytest.mark.parametrize(
    "requester, provenance_requester, expected",
    [
        ("user-1", "user-1", "prior-run"),
        ("other", "user-1", None),
        ("user-1", "other", None),
    ],
)
def test_status_only_exposes_persisted_corrects_run_id_to_requester(
    monkeypatch, requester, provenance_requester, expected
):
    record = {
        "task_version": 3,
        "corrects_run_id": "unrelated-record-field",
        "assignment": {
            "status": "completed",
            "provenance": {
                "corrects_run_id": "prior-run",
                "requester_id": provenance_requester,
            },
        },
        "plan": {"provenance": {"corrects_run_id": "unrelated-plan"}},
        "plan_provenance": {"corrects_run_id": "unrelated-plan-provenance"},
        "provenance": {"corrects_run_id": "unrelated-record-provenance"},
    }
    run = _run(created_by=requester)
    run.update(
        {
            "corrects_run_id": "unrelated-run-field",
            "plan": [{"provenance": {"corrects_run_id": "unrelated-run-plan"}}],
            "plan_provenance": {"corrects_run_id": "unrelated-run-plan-provenance"},
            "provenance": {"corrects_run_id": "unrelated-run-provenance"},
        }
    )
    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: run)
    monkeypatch.setattr(routes, "_executor", lambda run: _Executor(record))
    monkeypatch.setattr(routes, "_employee_route_decisions", lambda executor, run_id: [])
    monkeypatch.setattr(routes, "employee_job_view", lambda *args, **kwargs: {})

    status = asyncio.run(routes.assignment_status("run-1", current_user=_user()))

    assert status.get("corrects_run_id") == expected


def test_status_ignores_unrelated_run_plan_list_and_record_fields(monkeypatch):
    record = {
        "task_version": 3,
        "corrects_run_id": "unrelated-record-field",
        "assignment": {"status": "completed"},
        "plan": {"provenance": {"corrects_run_id": "unrelated-plan"}},
        "plan_provenance": {"corrects_run_id": "unrelated-plan-provenance"},
        "provenance": {"corrects_run_id": "unrelated-record-provenance"},
    }
    run = _run()
    run.update(
        {
            "corrects_run_id": "unrelated-run-field",
            "plan": [{"provenance": {"corrects_run_id": "unrelated-run-plan"}}],
            "plan_provenance": {"corrects_run_id": "unrelated-run-plan-provenance"},
            "provenance": {"corrects_run_id": "unrelated-run-provenance"},
        }
    )
    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: run)
    monkeypatch.setattr(routes, "_executor", lambda run: _Executor(record))
    monkeypatch.setattr(routes, "_employee_route_decisions", lambda executor, run_id: [])
    monkeypatch.setattr(routes, "employee_job_view", lambda *args, **kwargs: {})

    status = asyncio.run(routes.assignment_status("run-1", current_user=_user()))

    assert "corrects_run_id" not in status


@pytest.mark.parametrize("corrects_run_id, present", [(None, False), ("prior-run", True)])
def test_original_launch_payload_keeps_legacy_shape(monkeypatch, corrects_run_id, present):
    captured = {}

    async def fake_admit(
        db, *, actor_user, key, payload, prepare, executor_factory, read_only,
        cancel_only, expected_scope,
    ):
        captured.update(payload)
        return {"status": "rejected", "http_status": 409}

    from core import assignment_launch_write_service

    monkeypatch.setattr(assignment_launch_write_service, "admit_original_launch", fake_admit)

    body = routes.AssignmentStart(objective="test", corrects_run_id=corrects_run_id)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes._original_assignment_launch(body, _user(), None))

    assert exc.value.status_code == 409
    assert ("corrects_run_id" in captured) is present
    if present:
        assert captured["corrects_run_id"] == corrects_run_id


@pytest.mark.parametrize(
    "question_kind", ["missing_evidence", "missing_prerequisite"])
def test_waiting_missing_evidence_hold_is_valid_correction(
    monkeypatch, question_kind
):
    record = _hold_record(question_kind=question_kind)
    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: _run())
    monkeypatch.setattr(routes, "_executor", lambda run: _Executor(record))

    assert routes._validate_corrects_run_id("prior-run", _user()) == "prior-run"


@pytest.mark.parametrize(
    "hold_kwargs",
    [
        {"question_status": "resolved"},
        {"question_step_id": "step-2"},
        {"waiting_state": "waiting_for_event"},
        {"waiting_party": "external"},
        {"waiting_resume_on": "event"},
        {"question_kind": "business_decision"},
        {"gap_ids": ["different-question"]},
        {"gap_ids": "question-1"},
        {"assignment_status": "running"},
    ],
)
def test_invalid_or_unrelated_waiting_hold_rejects_correction(
    monkeypatch, hold_kwargs
):
    record = _hold_record(**hold_kwargs)
    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: _run())
    monkeypatch.setattr(routes, "_executor", lambda run: _Executor(record))

    with pytest.raises(HTTPException) as exc:
        routes._validate_corrects_run_id("prior-run", _user())

    assert exc.value.status_code == 422


@pytest.mark.parametrize(
    "run_kwargs",
    [
        {"created_by": "different-user"},
        {"tenant_id": "tenant-2"},
        {"workspace_id": "workspace-2"},
    ],
)
def test_waiting_hold_requires_owned_scope_for_correction(
    monkeypatch, run_kwargs
):
    record = _hold_record()
    run = {**_run(), **run_kwargs}
    monkeypatch.setattr(routes, "_scoped_run", lambda run_id, user: run)
    monkeypatch.setattr(routes, "_executor", lambda run: _Executor(record))

    with pytest.raises(HTTPException) as exc:
        routes._validate_corrects_run_id("prior-run", _user())

    assert exc.value.status_code == 404
