import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core.workflow_endpoints import _db_execution_row_to_dict


def _row(**overrides):
    values = {
        "execution_id": "exec_1",
        "workflow_id": "wf_1",
        "input_data": '{"topic": "x"}',
        "outputs": '{"answer": "ok"}',
        "error": None,
        "status": "COMPLETED",
        "created_at": datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
        "completed_at": datetime(2026, 1, 1, 12, 0, 1, 500000, tzinfo=timezone.utc),
        "steps": None,
        "context": "{}",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_maps_completed_step_keys_and_duration_while_preserving_fields():
    steps = {
        "fetch": {"status": "COMPLETED"},
        "draft": {"status": "completed"},
        "review": {"status": "Completed"},
        "notify": {"status": "WAITING"},
        "publish": {"status": "FAILED"},
        "archive": {"status": "SKIPPED"},
    }
    result = _db_execution_row_to_dict(_row(steps=json.dumps(steps)))

    assert result["actions_executed"] == ["fetch", "draft", "review"]
    assert result["duration_ms"] == 1500.0
    assert result["execution_id"] == "exec_1"
    assert result["workflow_id"] == "wf_1"
    assert result["trigger_data"] == {"topic": "x"}
    assert result["start_time"] == "2026-01-01T12:00:00+00:00"
    assert result["end_time"] == "2026-01-01T12:00:01.500000+00:00"
    assert result["status"] == "completed"
    assert result["errors"] == []
    assert result["results"] == {"answer": "ok"}
    assert "receipt_kind" not in result


@pytest.mark.parametrize(
    "step",
    [
        {"status": "WAITING"},
        {"status": "FAILED"},
        {"status": "SKIPPED"},
        {"status": None},
        {},
        "COMPLETED",
        None,
    ],
)
def test_non_completed_and_malformed_step_entries_are_excluded(step):
    result = _db_execution_row_to_dict(
        _row(steps=json.dumps({"step": step, "done": {"status": "COMPLETED"}}))
    )

    assert result["actions_executed"] == ["done"]


@pytest.mark.parametrize(
    "steps",
    [
        None,
        "",
        "{not-json",
        "[]",
        '"text"',
        '{"fetch": "not-a-mapping"}',
        '{"fetch": null}',
    ],
)
def test_malformed_or_absent_steps_do_not_infer_actions_from_outputs(steps):
    outputs = json.dumps({"steps": {"fetch": {"status": "COMPLETED"}}})
    result = _db_execution_row_to_dict(_row(steps=steps, outputs=outputs))

    assert result["actions_executed"] == []


def test_absent_steps_attribute_does_not_infer_actions_from_outputs():
    row = _row()
    del row.steps

    result = _db_execution_row_to_dict(row)

    assert result["actions_executed"] == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"created_at": None},
        {"completed_at": None},
        {"created_at": None, "completed_at": None},
        {
            "created_at": datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            "completed_at": datetime(2026, 1, 1, 11, 59, 59, tzinfo=timezone.utc),
        },
        {
            "created_at": datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            "completed_at": datetime(2026, 1, 1, 12, 0, 1),
        },
        {
            "created_at": datetime(2026, 1, 1, 12, 0, 0),
            "completed_at": datetime(2026, 1, 1, 12, 0, 1, tzinfo=timezone.utc),
        },
    ],
)
def test_unavailable_negative_or_incompatible_duration_is_zero(overrides):
    result = _db_execution_row_to_dict(_row(**overrides))

    assert result["duration_ms"] == 0.0


def test_completed_millisecond_duration_from_delta():
    created = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    result = _db_execution_row_to_dict(
        _row(created_at=created, completed_at=created + timedelta(milliseconds=250))
    )

    assert result["duration_ms"] == 250.0
