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


def _record(run_id):
    return {
        "assignment": {
            "assignment_id": f"assignment-{run_id}",
            "objective": "Ship the change",
            "status": "running",
            "plan_revision": 7,
            "steps": [
                {"title": "Prepare", "status": "applied", "required": True},
                {"title": "Review", "status": "waiting", "required": True},
                {"title": "Optional", "status": "pending", "required": False},
            ],
        }
    }


def _add_run(run_id="run-1", created_at=_MISSING, status="running"):
    run = {"id": run_id, "status": status}
    if created_at is not _MISSING:
        run["created_at"] = created_at
    FakeGoalRunService.runs.append(run)
    FakeTaskLifecycle.records[run_id] = _record(run_id)
    return run


def _list_assignments(include_terminal=False):
    return asyncio.run(
        assignment_routes.list_assignments(
            include_terminal=include_terminal,
            current_user=SimpleNamespace(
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
