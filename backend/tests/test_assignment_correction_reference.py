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


@pytest.mark.parametrize("idempotency_key", [None, "launch-key"])
@pytest.mark.parametrize("corrects_run_id", [None, "  prior-run  "])
def test_employee_objective_persists_validated_corrects_run_id(
    monkeypatch, idempotency_key, corrects_run_id
):
    user = _user()
    validation_calls = []
    captured = {}

    def fake_validate(value, current_user):
        validation_calls.append((value, current_user))
        return value.strip() if isinstance(value, str) else None

    monkeypatch.setattr(routes, "_validate_corrects_run_id", fake_validate)
    monkeypatch.setattr(routes, "_employee_action_views", lambda actions: [])
    monkeypatch.setattr(
        routes, "_resolve_objective_sources", lambda *args, **kwargs: [{"source": "one"}]
    )
    monkeypatch.setattr(
        routes, "_teaching_snapshot_for_start",
        lambda *args, **kwargs: {"revision": "untrained"},
    )
    monkeypatch.setattr(
        routes, "_resolve_employee_teaching_terms",
        lambda teaching, **kwargs: teaching,
    )
    monkeypatch.setattr(routes, "build_employee_context", lambda **kwargs: {})
    monkeypatch.setattr(routes, "_employee_llm", lambda *args: object())
    monkeypatch.setattr(routes, "_employee_provider_model", lambda: None)

    async def fake_propose(*args, **kwargs):
        return {
            "proposal": {"proposal_kind": "work"},
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(routes, "propose_employee_work", fake_propose)
    monkeypatch.setattr(
        routes, "validate_employee_proposal",
        lambda proposal, context: {"valid": True, "proposal": proposal},
    )
    monkeypatch.setattr(
        routes, "compile_employee_proposal",
        lambda proposal, context, **kwargs: {
            "valid": True,
            "plan_kwargs": {"sources": [], "actions": [], "facts": []},
        },
    )
    monkeypatch.setattr(routes, "source_fingerprint", lambda sources: "source-fp")
    monkeypatch.setattr(routes, "objective_identity_hints", lambda objective: [])
    monkeypatch.setattr(routes, "_registered_workload_scope", lambda *args: None)
    monkeypatch.setattr(routes, "_bind_compiled_workload", lambda *args: None)

    def fake_plan_assignment(**kwargs):
        captured["provenance"] = kwargs["provenance"]
        return {
            "provenance": dict(kwargs["provenance"]),
            "deliverables": [],
            "completion_criteria": [],
            "workload_scope": None,
        }

    monkeypatch.setattr(routes, "plan_assignment", fake_plan_assignment)
    body = routes.EmployeeObjectiveStart(
        objective="test",
        idempotency_key=idempotency_key,
        corrects_run_id=corrects_run_id,
        sources=[{"dataset_name": "dataset", "sheet": "sheet"}],
    )

    prepared = asyncio.run(routes._prepare_employee_objective(body, user, None))

    assert validation_calls == [(corrects_run_id, user)]
    assert body.corrects_run_id == corrects_run_id
    provenance = prepared["plan"]["provenance"]
    assert provenance["requester_id"] == user.id
    if corrects_run_id is None:
        assert "corrects_run_id" not in provenance
    else:
        assert provenance["corrects_run_id"] == "prior-run"


def test_employee_objective_rejects_foreign_correction_before_model_call(monkeypatch):
    user = _user()
    monkeypatch.setattr(
        routes, "_scoped_run",
        lambda run_id, current_user: _run(created_by="someone-else"),
    )
    monkeypatch.setattr(
        routes, "_employee_llm",
        lambda *args: pytest.fail("model should not be built for an invalid link"),
    )
    monkeypatch.setattr(
        routes, "_resolve_objective_sources",
        lambda *args, **kwargs: pytest.fail(
            "sources should not be resolved for an invalid link"),
    )

    async def fail_propose(*args, **kwargs):
        pytest.fail("model should not be called for an invalid link")

    monkeypatch.setattr(routes, "propose_employee_work", fail_propose)
    body = routes.EmployeeObjectiveStart(
        objective="test",
        corrects_run_id="foreign-run",
        sources=[{"dataset_name": "dataset", "sheet": "sheet"}],
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes._prepare_employee_objective(body, user, None))

    assert exc.value.status_code == 404
    assert body.corrects_run_id == "foreign-run"


def test_employee_original_payload_omits_null_corrects_run_id_and_binds_explicit_target(
    monkeypatch,
):
    captured = []

    async def fake_admit(
        db, *, actor_user, key, payload, prepare, executor_factory, read_only,
        cancel_only, expected_scope,
    ):
        captured.append(dict(payload))
        return {"status": "rejected", "http_status": 409}

    from core import assignment_launch_write_service

    monkeypatch.setattr(assignment_launch_write_service, "admit_original_launch", fake_admit)
    bodies = [
        routes.EmployeeObjectiveStart(objective="test", idempotency_key="key-1"),
        routes.EmployeeObjectiveStart(
            objective="test", idempotency_key="key-1", corrects_run_id=None
        ),
        routes.EmployeeObjectiveStart(
            objective="test", idempotency_key="key-1", corrects_run_id="prior-run"
        ),
    ]
    for body in bodies:
        with pytest.raises(HTTPException) as exc:
            asyncio.run(routes._original_employee_objective(body, _user(), None))
        assert exc.value.status_code == 409

    assert "corrects_run_id" not in captured[0]
    assert "corrects_run_id" not in captured[1]
    assert captured[0] == captured[1]
    assert captured[2]["corrects_run_id"] == "prior-run"
    assert captured[2] != captured[0]


@pytest.mark.parametrize(
    "read_only, cancel_only, expected_flag",
    [(True, False, "read_only"), (False, True, "cancel_only")],
)
def test_employee_reconcile_and_cancel_keep_legacy_payload_and_flags(
    monkeypatch, read_only, cancel_only, expected_flag
):
    captured = []

    async def fake_admit(
        db, *, actor_user, key, payload, prepare, executor_factory, read_only,
        cancel_only, expected_scope,
    ):
        captured.append({
            "payload": dict(payload),
            "read_only": read_only,
            "cancel_only": cancel_only,
        })
        return {"status": "rejected", "http_status": 409}

    from core import assignment_launch_write_service

    monkeypatch.setattr(assignment_launch_write_service, "admit_original_launch", fake_admit)
    body = routes.EmployeeObjectiveStart(
        objective="test", idempotency_key="key-1", corrects_run_id=None
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes._original_employee_objective(
            body, _user(), None, read_only=read_only, cancel_only=cancel_only
        ))

    assert exc.value.status_code == 409
    assert captured[0][expected_flag] is True
    assert "corrects_run_id" not in captured[0]["payload"]
