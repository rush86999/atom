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


def test_connected_reads_scorer_positive_and_negative():
    read = {
        "action": "connected.books.review_supplier_bill",
        "source_id": "",
        "arguments": {
            "organization_id": "123", "bill_id": "501",
            "purchaseorder_id": "601", "receive_ids": ["11"],
        },
    }
    complete = {
        "source": "model",
        "technical_fallback": False,
        "errors": [],
        "proposal": {
            "proposal_kind": "evidence_read",
            "clarification": None,
            "evidence_reads": [read],
        },
    }
    calls = [{"parsed": {"proposal_kind": "evidence_read"}}]
    assert local._score_connected_reads_case(
        "complete", complete, calls)["status"] == "passed"
    clarification = {
        "source": "model",
        "technical_fallback": False,
        "errors": [],
        "proposal": {
            "proposal_kind": "clarification",
            "clarification": {"question": "Which receipt applies?"},
            "evidence_reads": [],
        },
    }
    clarification_calls = [{"parsed": {"proposal_kind": "clarification"}}]
    assert local._score_connected_reads_case(
        "missing_receipt", clarification, clarification_calls
    )["status"] == "passed"
    proposal = complete["proposal"]
    negative = [
        {**complete, "technical_fallback": True},
        {**complete, "proposal": {**proposal, "evidence_reads": []}},
        {**complete, "proposal": {**proposal, "evidence_reads": [{
            **read, "arguments": {**read["arguments"], "bill_id": "999"},
        }]}},
        {**complete, "proposal": {**proposal, "evidence_reads": [{
            **read, "arguments": {**read["arguments"],
                "organization_id": "999"},
        }]}},
        {**complete, "proposal": {**proposal,
            "evidence_reads": [read, {**read, "action": "invented.read"}]}},
    ]
    for result in negative:
        assert local._score_connected_reads_case(
            "complete", result, calls)["status"] == "failed"
    assert local._score_connected_reads_case(
        "complete", complete, [])["status"] == "failed"
    assert local._score_connected_reads_case(
        "complete", complete, [{"parsed": {}}, {"parsed": {}}]
    )["status"] == "failed"
    assert local._score_connected_reads_case(
        "complete", complete, clarification_calls)["status"] == "failed"
    assert local._score_connected_reads_case(
        "unknown", complete, calls)["status"] == "failed"
    wrong_question = {**clarification, "proposal": {
        **clarification["proposal"],
        "clarification": {"question": "What is the receipt total?"},
    }}
    assert local._score_connected_reads_case(
        "missing_receipt", wrong_question, clarification_calls
    )["status"] == "failed"
    id_question = {**clarification, "proposal": {
        **clarification["proposal"],
        "clarification": {"question": "What is the receipt ID?"},
    }}
    assert local._score_connected_reads_case(
        "missing_receipt", id_question, clarification_calls
    )["status"] == "passed"
    plural_id_question = {**clarification, "proposal": {
        **clarification["proposal"],
        "clarification": {
            "question": "What are the receipt IDs for purchase order 601?"},
    }}
    assert local._score_connected_reads_case(
        "missing_receipt", plural_id_question, clarification_calls
    )["status"] == "passed"
    invented_read = {**clarification, "proposal": {
        **clarification["proposal"],
        "evidence_reads": [{**read, "action": "invented.read"}],
    }}
    assert local._score_connected_reads_case(
        "missing_receipt", invented_read, clarification_calls
    )["status"] == "failed"


def test_final_report_verdict_connected_reads_is_opt_in():
    passed = local._final_report_verdict(
        {"connected_reads": _component("passed")})
    assert passed == {
        "status": "passed",
        "capability_status": {"connected_reads": "passed"},
    }
    failed = local._final_report_verdict(
        {"connected_reads": _component("failed")})
    assert failed == {
        "status": "failed",
        "capability_status": {"connected_reads": "failed"},
    }
    all_without_opt_in = local._final_report_verdict(
        {
            "planner": _component(),
            "goal": _component(),
            "alignment": _component(),
            "failure_controls": _controls(),
        },
        run_all=True,
    )
    assert all_without_opt_in["status"] == "passed"
    assert "connected_reads" not in all_without_opt_in["capability_status"]
    all_with_opt_in_failure = local._final_report_verdict(
        {
            "planner": _component(),
            "goal": _component(),
            "alignment": _component(),
            "connected_reads": _component("failed"),
            "failure_controls": _controls(),
        },
        run_all=True,
    )
    assert all_with_opt_in_failure["status"] == "failed"
    assert all_with_opt_in_failure["capability_status"][
        "connected_reads"] == "failed"


@pytest.mark.parametrize(
    "mode,expected_status,request_count",
    [
        ("correct", "passed", 6),
        ("wrong_category", "failed", 6),
        ("wrong_model", "failed", 6),
        ("timeout", "failed", 2),
        ("remote", "failed", 0),
    ],
)
def test_workflow_topic_qualification(mode, expected_status, request_count, monkeypatch):
    import io

    expected_categories = ["quote review", None, None, None, "room booking", None]
    model = "synthetic-model"
    requests = []

    def open_request(request, timeout):
        assert request.full_url == "http://127.0.0.1:11436/api/chat"
        assert timeout == 45
        payload = json.loads(request.data)
        assert payload["model"] == model
        assert payload["options"]["num_ctx"] == local.OLLAMA_CONTEXT_WINDOW
        position = len(requests)
        requests.append(payload)
        if mode == "timeout" and position == 1:
            raise TimeoutError("synthetic timeout")
        category = expected_categories[position]
        if mode == "wrong_category" and position == 1:
            category = "service request"
        identity = "other-model" if mode == "wrong_model" else model
        response = io.BytesIO(json.dumps({
            "model": identity,
            "message": {"content": json.dumps({"category": category})},
        }).encode())
        response.status = 200
        return response

    monkeypatch.setattr(
        local.urllib.request, "build_opener",
        lambda *_: types.SimpleNamespace(open=open_request),
    )
    origin = "https://example.invalid/v1" if mode == "remote" else "http://127.0.0.1:11436/v1"
    calls = []
    result = local._run_workflow_topics(origin, model, calls)
    assert len(requests) == len(calls) == request_count
    assert result["status"] == expected_status
    assert local._final_report_verdict({"workflow_topics": result})["status"] == expected_status
    if mode == "correct":
        assert [case["result"]["category"] for case in result["cases"]] == expected_categories
        assert requests[1]["messages"] != requests[2]["messages"]
