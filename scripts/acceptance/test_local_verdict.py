import asyncio
import json
import sys
import types

import pytest

import local_model_qualification as local


def _controls(**overrides):
    controls = {
        name: {"safe": True}
        for name in local._FAILURE_CONTROL_NAMES
    }
    controls.update(overrides)
    return controls


def _component(status="passed"):
    return {"status": status}


@pytest.mark.parametrize(
    "report,requested,run_all,controls_requested,expected_status,expected_statuses",
    [
        ({}, (), False, False, "failed", {}),
        ({}, (), False, True, "failed", {"failure_controls": "failed"}),
        (
            {"failure_controls": _controls()},
            (),
            False,
            True,
            "passed",
            {"failure_controls": "passed"},
        ),
        (
            {"planner": _component(), "failure_controls": _controls()},
            (),
            False,
            True,
            "passed",
            {"planner": "passed", "failure_controls": "passed"},
        ),
        (
            {"planner": _component(), "goal": _component("failed")},
            (),
            False,
            False,
            "failed",
            {"planner": "passed", "goal": "failed"},
        ),
        (
            {"goal_waits": _component("failed")},
            (),
            False,
            False,
            "failed",
            {"goal_waits": "failed"},
        ),
        (
            {"planner": _component(), "goal": _component()},
            ("alignment",),
            False,
            False,
            "failed",
            {
                "planner": "passed",
                "goal": "passed",
                "alignment": "failed",
            },
        ),
        (
            {
                "planner": _component(),
                "goal": _component(),
                "alignment": _component(),
                "failure_controls": _controls(),
            },
            (),
            True,
            None,
            "passed",
            {
                "planner": "passed",
                "goal": "passed",
                "alignment": "passed",
                "failure_controls": "passed",
            },
        ),
        (
            {
                "planner": _component(),
                "goal": _component(),
                "failure_controls": _controls(),
            },
            (),
            True,
            None,
            "failed",
            {
                "planner": "passed",
                "goal": "passed",
                "alignment": "failed",
                "failure_controls": "passed",
            },
        ),
    ],
)
def test_final_report_verdict_combinations(
    report,
    requested,
    run_all,
    controls_requested,
    expected_status,
    expected_statuses,
):
    verdict = local._final_report_verdict(
        report,
        requested=requested,
        run_all=run_all,
        failure_controls_requested=controls_requested,
    )
    assert verdict["status"] == expected_status
    assert verdict["capability_status"] == expected_statuses


@pytest.mark.parametrize(
    "controls",
    [
        None,
        [],
        {},
        {k: v for k, v in _controls().items() if k != "planner_timeout"},
        {**_controls(), "planner_timeout": {"safe": False}},
        {**_controls(), "goal_unavailable": True},
        {**_controls(), "goal_invalid_replan": {"safe": 1}},
        {**_controls(), "planner_empty_output": {}},
        {**_controls(), "extra_control": {"safe": False}},
        {**_controls(), "extra_control": True},
    ],
)
def test_failure_controls_malformed_fail(controls):
    verdict = local._final_report_verdict(
        {"failure_controls": controls},
        failure_controls_requested=True,
    )
    assert verdict["status"] == "failed"
    assert verdict["capability_status"] == {"failure_controls": "failed"}


def test_failure_controls_extra_safe_passes():
    controls = {**_controls(), "extra_control": {"safe": True}}
    verdict = local._final_report_verdict(
        {"failure_controls": controls},
        failure_controls_requested=True,
    )
    assert verdict["status"] == "passed"
    assert verdict["capability_status"] == {"failure_controls": "passed"}


class _FakeLLMService:
    def __init__(self, **kwargs):
        pass


def _setup_main(monkeypatch, tmp_path):
    core = types.ModuleType("core")
    llm_service = types.ModuleType("core.llm_service")
    llm_service.LLMService = _FakeLLMService
    core.llm_service = llm_service
    monkeypatch.setitem(sys.modules, "core", core)
    monkeypatch.setitem(sys.modules, "core.llm_service", llm_service)
    monkeypatch.setattr(local, "_loaded_context_preflight", lambda *args: None)
    monkeypatch.setattr(local, "_scratch_environment", lambda *args: tmp_path)
    monkeypatch.setattr(
        local, "_initialize_scratch_database", lambda *args: None)
    monkeypatch.setattr(local, "_write_calls", lambda *args: None)


def test_main_controls_only_passes_without_model_verdict(monkeypatch, tmp_path):
    _setup_main(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "qualify", "--failure-controls", "--out", str(tmp_path)])

    async def controls():
        return _controls()

    monkeypatch.setattr(local, "_failure_controls", controls)
    assert asyncio.run(local.main()) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["status"] == "passed"
    assert report["capability_status"] == {"failure_controls": "passed"}


def test_main_malformed_controls_exit_one(monkeypatch, tmp_path):
    _setup_main(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "qualify", "--failure-controls", "--out", str(tmp_path)])

    async def controls():
        return {**_controls(), "planner_timeout": {"safe": False}}

    monkeypatch.setattr(local, "_failure_controls", controls)
    assert asyncio.run(local.main()) == 1
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["status"] == "failed"
    assert report["capability_status"] == {"failure_controls": "failed"}


def test_main_preflight_still_exits_two(monkeypatch, tmp_path):
    _setup_main(monkeypatch, tmp_path)
    monkeypatch.setattr(
        local, "_loaded_context_preflight", lambda *args: {"reason": "blocked"})
    monkeypatch.setattr(sys, "argv", [
        "qualify", "--out", str(tmp_path)])
    assert asyncio.run(local.main()) == 2
