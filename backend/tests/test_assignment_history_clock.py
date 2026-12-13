import asyncio
from types import SimpleNamespace

import pytest

from api import assignment_routes


_MISSING = object()


class FakeGoalRunService:
    runs = []
    init_kwargs = None
    query = None

    def __init__(self, **kwargs):
        type(self).init_kwargs = kwargs

    def list_runs(self, include_terminal, limit):
        type(self).query = {
            "include_terminal": include_terminal,
            "limit": limit,
        }
        return self.runs


class FakeTaskLifecycle:
    records = {}

    def __init__(self, svc):
        self.svc = svc

    def get_task(self, run_id):
        return self.records.get(run_id)


def _record(run_id, *, assignment_status="running", provenance=None):
    assignment = {
        "assignment_id": f"assignment-{run_id}",
        "objective": "Ship the change",
        "status": assignment_status,
        "plan_revision": 7,
        "steps": [
            {"title": "Prepare", "status": "applied", "required": True},
            {"title": "Review", "status": "waiting", "required": True},
            {"title": "Optional", "status": "pending", "required": False},
        ],
    }
    if provenance is not None:
        assignment["provenance"] = provenance
    return {"assignment": assignment}


def _add_run(
    run_id="run-1",
    created_at=_MISSING,
    status="running",
    *,
    assignment_status="running",
    provenance=None,
    created_by="user-1",
    tenant_id="tenant-1",
    workspace_id="workspace-1",
):
    run = {
        "id": run_id,
        "status": status,
        "created_by": created_by,
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
    }
    if created_at is not _MISSING:
        run["created_at"] = created_at
    FakeGoalRunService.runs.append(run)
    FakeTaskLifecycle.records[run_id] = _record(
        run_id,
        assignment_status=assignment_status,
        provenance=provenance,
    )
    return run


def _add_hold_run(
    run_id="run-1",
    *,
    assignment_status="waiting",
    question_status="open",
    question_kind="missing_evidence",
    question_step_id="step-1",
    step_id="step-1",
    waiting_state="waiting_for_person",
    waiting_party="owner",
    waiting_resume_on="answer",
    gap_ids=None,
    steps=_MISSING,
    created_by="user-1",
    tenant_id="tenant-1",
    workspace_id="workspace-1",
    status="waiting",
):
    run = {
        "id": run_id,
        "status": status,
        "created_by": created_by,
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
    }
    FakeGoalRunService.runs.append(run)
    hold_step = {
        "step_id": step_id,
        "title": "Await owner's answer",
        "status": "waiting",
        "required": True,
        "waiting": {
            "state": waiting_state,
            "party": waiting_party,
            "resume_on": waiting_resume_on,
        },
        "gap_ids": ["question-1"] if gap_ids is None else gap_ids,
    }
    FakeTaskLifecycle.records[run_id] = {
        "assignment": {
            "assignment_id": f"assignment-{run_id}",
            "objective": "Ship the change",
            "status": assignment_status,
            "plan_revision": 7,
            "steps": [hold_step] if steps is _MISSING else steps,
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
    return run


def _list_assignments(include_terminal=False, current_user=None):
    return asyncio.run(
        assignment_routes.list_assignments(
            include_terminal=include_terminal,
            current_user=current_user or SimpleNamespace(
                id="user-1",
                workspace_id="workspace-1",
                tenant_id="tenant-1",
            ),
        )
    )


@pytest.fixture(autouse=True)
def _fake_services(monkeypatch):
    monkeypatch.setattr(
        assignment_routes, "GoalRunService", FakeGoalRunService)
    monkeypatch.setattr(
        assignment_routes, "TaskLifecycle", FakeTaskLifecycle)
    FakeGoalRunService.runs = []
    FakeGoalRunService.init_kwargs = None
    FakeGoalRunService.query = None
    FakeTaskLifecycle.records = {}


@pytest.mark.parametrize(
    ("raw_created_at", "expected"),
    [
        (_MISSING, None),
        (None, None),
        ("", None),
        (123, None),
        ("not-a-timestamp", None),
        ("2026-01-02T03:04:05", "2026-01-02T03:04:05+00:00"),
        ("2026-01-02T03:04:05.123456", "2026-01-02T03:04:05.123456+00:00"),
        ("2026-01-02T03:04:05+05:30", "2026-01-01T21:34:05+00:00"),
    ],
)
def test_created_at_normalized_to_utc(raw_created_at, expected):
    _add_run(created_at=raw_created_at)

    item = _list_assignments()[0]

    assert item["created_at"] == expected


def test_preserves_existing_response_fields():
    _add_run(status="waiting")

    assert _list_assignments() == [{
        "run_id": "run-1",
        "created_at": None,
        "status": "waiting",
        "assignment": {
            "assignment_id": "assignment-run-1",
            "objective": "Ship the change",
            "state": "running",
            "plan_revision": 7,
            "current_action": "Review",
            "progress": {
                "completed_steps": 1,
                "required_steps": 2,
                "waiting_steps": 1,
            },
        },
    }]


def test_preserves_query_boundaries_and_skips_runs_without_assignments():
    FakeGoalRunService.runs = [
        {"id": "missing-record"},
        {"id": "missing-assignment"},
        {"id": "kept", "status": "running"},
    ]
    FakeTaskLifecycle.records = {
        "missing-assignment": {"assignment": None},
        "kept": _record("kept"),
    }

    result = _list_assignments(include_terminal=True)

    assert [item["run_id"] for item in result] == ["kept"]
    assert FakeGoalRunService.init_kwargs == {
        "workspace_id": "workspace-1",
        "tenant_id": "tenant-1",
    }
    assert FakeGoalRunService.query == {
        "include_terminal": True,
        "limit": 100,
    }


def test_completed_owned_assignment_can_link_correction():
    _add_run(status="completed", assignment_status="completed")

    item = _list_assignments()[0]

    assert item["can_link_correction"] is True


def test_completed_assignment_can_link_even_when_run_status_differs():
    _add_run(status="waiting", assignment_status="completed")

    item = _list_assignments()[0]

    assert item["can_link_correction"] is True


@pytest.mark.parametrize(
    "run_kwargs",
    [
        {"created_by": "different-user", "assignment_status": "completed"},
        {"assignment_status": "running"},
        {"assignment_status": "waiting"},
        {"assignment_status": "failed"},
        {"tenant_id": "tenant-2", "assignment_status": "completed"},
        {"workspace_id": "workspace-2", "assignment_status": "completed"},
    ],
)
def test_can_link_correction_requires_own_scoped_completed_assignment(
    run_kwargs,
):
    _add_run(status="completed", **run_kwargs)

    item = _list_assignments()[0]

    assert "can_link_correction" not in item


def test_can_link_correction_requires_nonempty_current_user_id():
    _add_run(status="completed", assignment_status="completed")

    item = _list_assignments(
        current_user=SimpleNamespace(
            id="",
            workspace_id="workspace-1",
            tenant_id="tenant-1",
        )
    )[0]

    assert "can_link_correction" not in item


@pytest.mark.parametrize("requester_id", ["user-1", None])
def test_corrects_run_id_exposed_for_owned_in_progress_assignment(
    requester_id,
):
    _add_run(
        assignment_status="running",
        provenance={
            "corrects_run_id": "prior-run",
            "requester_id": requester_id,
        },
    )

    item = _list_assignments()[0]

    assert item["corrects_run_id"] == "prior-run"
    assert "can_link_correction" not in item
    assert "requester_id" not in item
    assert "provenance" not in item["assignment"]


@pytest.mark.parametrize(
    ("run_kwargs", "provenance"),
    [
        (
            {"created_by": "different-user"},
            {"corrects_run_id": "prior-run", "requester_id": "user-1"},
        ),
        (
            {},
            {"corrects_run_id": "prior-run", "requester_id": "different-user"},
        ),
        (
            {"tenant_id": "tenant-2"},
            {"corrects_run_id": "prior-run", "requester_id": "user-1"},
        ),
        (
            {"workspace_id": "workspace-2"},
            {"corrects_run_id": "prior-run", "requester_id": "user-1"},
        ),
        ({}, {"corrects_run_id": None, "requester_id": "user-1"}),
        ({}, {"corrects_run_id": "", "requester_id": "user-1"}),
        ({}, {"corrects_run_id": "   ", "requester_id": "user-1"}),
        ({}, {"corrects_run_id": 123, "requester_id": "user-1"}),
        ({}, {"corrects_run_id": "x" * 129, "requester_id": "user-1"}),
    ],
)
def test_corrects_run_id_requires_owned_scoped_nonempty_valid_string(
    run_kwargs, provenance,
):
    _add_run(provenance=provenance, **run_kwargs)

    item = _list_assignments()[0]

    assert "corrects_run_id" not in item


def test_corrects_run_id_ignores_record_level_fields():
    run = _add_run()
    record = FakeTaskLifecycle.records[run["id"]]
    record["corrects_run_id"] = "record-level"
    record["provenance"] = {"corrects_run_id": "record-provenance"}
    record["plan_provenance"] = {"corrects_run_id": "plan-provenance"}

    item = _list_assignments()[0]

    assert "corrects_run_id" not in item


def test_completed_run_with_waiting_assignment_is_not_correctable():
    _add_run(
        status="completed",
        assignment_status="waiting",
        provenance={
            "corrects_run_id": "prior-run",
            "requester_id": "user-1",
        },
    )

    item = _list_assignments()[0]

    assert "can_link_correction" not in item
    assert item["corrects_run_id"] == "prior-run"


@pytest.mark.parametrize(
    "question_kind", ["missing_evidence", "missing_prerequisite"])
def test_waiting_missing_evidence_hold_can_link_correction(question_kind):
    _add_hold_run(question_kind=question_kind)

    item = _list_assignments()[0]

    assert item["can_link_correction"] is True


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
def test_waiting_hold_requires_open_owner_answer_on_same_step(hold_kwargs):
    _add_hold_run(**hold_kwargs)

    item = _list_assignments()[0]

    assert "can_link_correction" not in item


@pytest.mark.parametrize(
    "steps",
    [
        None,
        [{
            "step_id": "step-1",
            "status": "waiting",
            "waiting": {
                "state": "waiting_for_person",
                "party": "owner",
                "resume_on": "answer",
            },
            "gap_ids": {"question-1": True},
        }],
        [{
            "step_id": "step-1",
            "status": "waiting",
            "waiting": "waiting_for_person",
            "gap_ids": ["question-1"],
        }],
    ],
)
def test_waiting_hold_rejects_malformed_shapes(steps):
    _add_hold_run(steps=steps)

    item = _list_assignments()[0]

    assert "can_link_correction" not in item


@pytest.mark.parametrize(
    "run_kwargs",
    [
        {"created_by": "different-user"},
        {"tenant_id": "tenant-2"},
        {"workspace_id": "workspace-2"},
    ],
)
def test_waiting_hold_still_requires_owned_scope(run_kwargs):
    _add_hold_run(**run_kwargs)

    item = _list_assignments()[0]

    assert "can_link_correction" not in item
