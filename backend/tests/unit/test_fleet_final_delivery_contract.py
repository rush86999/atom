"""Completed fleet results must reach the turn answer, not the fast reply."""
from __future__ import annotations

import ast
import os
from pathlib import Path

os.environ.setdefault("TESTING", "1")

import pytest

import integrations.chat_orchestrator as co

A = "DIRECT_FAST_ANSWER_A"
B = "FLEET_SYNTHESIS_ANSWER_B"


def _agent(**overrides):
    base = {"success": True, "handled": True, "terminal": True,
            "message": B, "model": "fleet-core", "provider": "atom"}
    base.update(overrides)
    return base


def test_completed_fleet_answer_wins_over_direct_fast_reply():
    assert A != B
    chosen = co.ChatOrchestrator._completed_agent_message(
        {co.FeatureType.AGENT: _agent()})
    assert chosen["message"] == B


@pytest.mark.parametrize("overrides", [
    {"success": False},
    {"handled": False},
    {"terminal": False},
    {"message": ""},
    {"message": " \t\n "},
])
def test_noncompleted_or_unadmitted_agent_does_not_override(overrides):
    assert co.ChatOrchestrator._completed_agent_message(
        {co.FeatureType.AGENT: _agent(**overrides)}) is None


def test_no_agent_response_keeps_fast_path():
    assert co.ChatOrchestrator._completed_agent_message({}) is None


def test_full_long_result_is_not_truncated_to_db_summary_bound():
    long_b = B + ":" + ("x" * 900)
    chosen = co.ChatOrchestrator._completed_agent_message(
        {co.FeatureType.AGENT: _agent(message=long_b)})
    assert chosen["message"] == long_b
    assert len(chosen["message"]) > 500


def test_fleet_answer_provenance_is_only_actual_reported_identity():
    chosen = co.ChatOrchestrator._completed_agent_message(
        {co.FeatureType.AGENT: _agent()})
    assert chosen.get("model") == "fleet-core"
    assert chosen.get("provider") == "atom"
    unknown = co.ChatOrchestrator._completed_agent_message(
        {co.FeatureType.AGENT: _agent(model=None, provider=None)})
    assert unknown.get("model") is None
    assert unknown.get("provider") is None


def test_inline_consumer_calls_actual_carrier_and_guards_later_direct_route():
    src = Path(__file__).resolve().parents[2] / "integrations/chat_orchestrator.py"
    tree = ast.parse(src.read_text())
    carrier_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_initial_turn_carrier"
    ]
    assert len(carrier_calls) == 1
    guarded = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name)
                and test.left.id == "_agent_done"
                and any(isinstance(op, ast.Is) for op in test.ops)):
            for child in ast.walk(node):
                if (isinstance(child, ast.Assign)
                        and any(isinstance(t, ast.Name)
                                and t.id == "used_model" for t in child.targets)):
                    guarded = True
    assert guarded, "later direct model assignment must be guarded"


def test_actual_initial_carrier_replaces_direct_metadata_and_unknown_route():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    direct = {"content": A, "model": "direct-model",
              "provider": "direct-provider", "review_summary": "old"}
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        direct, {co.FeatureType.AGENT: _agent(model=None, provider=None)})
    assert main == B
    assert carrier == {"content": B, "success": True}
    assert "review_summary" not in carrier
    assert model is None and provider is None
    assert done["message"] == B


def test_actual_initial_carrier_forwards_reported_fleet_identity():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    main, carrier, model, provider, _done = orch._initial_turn_carrier(
        {"content": A, "model": "direct-model", "provider": "direct-provider"},
        {co.FeatureType.AGENT: _agent()})
    assert main == B and carrier["content"] == B
    assert model == "fleet-core" and provider == "atom"


def test_actual_initial_carrier_keeps_fast_reply_without_completed_agent():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        {"content": A, "model": "direct-model", "provider": "direct-provider"},
        {})
    assert main == A and carrier["content"] == A
    assert model is None and provider is None and done is None


BAD_PROTOCOL = (
    'thought: {"next": "lookup"}\n'
    'action: {"tool": "search_read"}'
)


def _deadline_partial(orchestrator):
    session = {"_agent_attempts": {"turn-1": {"execution_id": "exec-1"}}}
    return orchestrator._admitted_agent_deadline_response(session, "turn-1")


def _direct_draft():
    return {
        "content": A, "success": True, "model": "direct-model",
        "provider": "direct-provider", "agent_id": "specialist-1",
        "reasoning": "the specialist finished the work",
    }


def _main_message(orchestrator, response):
    return orchestrator._generate_main_message(
        "ignored", {"primary_intent": "agent"},
        {co.FeatureType.AGENT: response})


def test_actual_deadline_interruption_replaces_fake_success_draft_both_carriers():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    response = _deadline_partial(orch)
    assert response["success"] is False
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        _direct_draft(), {co.FeatureType.AGENT: response})
    assert main == response["message"]
    assert carrier == {"content": response["message"], "success": False}
    assert model is None and provider is None and done is None
    assert main != A
    for forbidden in ("direct-model", "direct-provider", "specialist-1",
                      "specialist finished"):
        assert forbidden not in main
        assert forbidden not in str(carrier)
    assert _main_message(orch, response) == response["message"]


def test_raw_protocol_interruption_falls_back_to_neutral_message_both_carriers():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    response = _deadline_partial(orch)
    response["message"] = BAD_PROTOCOL
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        _direct_draft(), {co.FeatureType.AGENT: response})
    assert main and main != A and BAD_PROTOCOL not in main
    assert carrier == {"content": main, "success": False}
    assert model is None and provider is None and done is None
    assert _main_message(orch, response) == main


def test_interruption_accepts_either_failure_marker_both_carriers():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    for kept in ("failure_reason", "error_code"):
        response = _deadline_partial(orch)
        response.pop("failure_reason" if kept == "error_code"
                     else "error_code")
        main, carrier, model, provider, done = orch._initial_turn_carrier(
            _direct_draft(), {co.FeatureType.AGENT: response})
        assert main == response["message"]
        assert carrier == {"content": main, "success": False}
        assert model is None and provider is None and done is None
        assert _main_message(orch, response) == main


def test_missing_interruption_markers_and_unrelated_failure_preserve_behavior():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    variants = []
    for key in ("handled", "terminal", "outcome", "success"):
        response = _deadline_partial(orch)
        response.pop(key)
        variants.append(response)
    for key in ("handled", "terminal"):
        response = _deadline_partial(orch)
        response[key] = False
        variants.append(response)
    response = _deadline_partial(orch)
    response["outcome"] = "full"
    variants.append(response)
    response = _deadline_partial(orch)
    response.pop("failure_reason")
    response.pop("error_code")
    variants.append(response)
    response = _deadline_partial(orch)
    response["failure_reason"] = "agent_timeout"
    response["error_code"] = "agent_timeout"
    variants.append(response)

    for response in variants:
        draft = _direct_draft()
        main, carrier, model, provider, done = orch._initial_turn_carrier(
            draft, {co.FeatureType.AGENT: response})
        assert main == A and carrier is draft
        assert model is None and provider is None and done is None
        based = dict(response)
        based["message"] = B
        assert _main_message(orch, based) == B


def test_valid_completion_still_wins_both_carriers():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    response = _agent()
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        _direct_draft(), {co.FeatureType.AGENT: response})
    assert main == B and carrier == {"content": B, "success": True}
    assert model == "fleet-core" and provider == "atom"
    assert done is not None and done.get("message") == B
    assert _main_message(orch, response) == B


def test_bad_fleet_protocol_fails_the_existing_shared_validation():
    _normalized, reject = co._normalize_final_text(BAD_PROTOCOL)
    assert reject is not None
    assert not co._validate_response_payload(
        BAD_PROTOCOL, channel="final_text", content_type="text/markdown").valid


def test_completed_fleet_with_bad_protocol_is_not_a_final_text_carrier():
    assert co.ChatOrchestrator._completed_agent_message(
        {co.FeatureType.AGENT: _agent(message=BAD_PROTOCOL)}) is None


def test_completed_fleet_with_bad_protocol_does_not_replace_clean_reply():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    direct = {"content": A, "model": "local-llama",
              "provider": "local", "review_summary": "old"}
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        direct, {co.FeatureType.AGENT: _agent(message=BAD_PROTOCOL)})
    assert main == A
    assert carrier["content"] == A
    assert BAD_PROTOCOL not in carrier["content"]
    assert "review_summary" in carrier
    assert done is None
    assert model is None and provider is None


def test_bad_fleet_narration_does_not_turn_a_busy_direct_leg_into_failure():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    direct = {"content": co._BUSY_STREAM_ERROR_TEXT,
              "model": "direct-model", "provider": "direct-provider",
              "model_busy": True}
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        direct, {co.FeatureType.AGENT: _agent(message=BAD_PROTOCOL)})
    assert main != co._BUSY_STREAM_ERROR_TEXT
    assert "completed" in main.lower()
    assert carrier == {"content": main, "success": True}
    assert done is not None
    assert model == "fleet-core" and provider == "atom"


def test_empty_fleet_narration_does_not_turn_a_busy_direct_leg_into_failure():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    direct = {"content": co._BUSY_STREAM_ERROR_TEXT,
              "model": "direct-model", "provider": "direct-provider",
              "model_busy": True}
    main, carrier, model, provider, done = orch._initial_turn_carrier(
        direct, {co.FeatureType.AGENT: _agent(message="")})
    assert main.strip()
    assert main != co._BUSY_STREAM_ERROR_TEXT
    assert "completed" in main.lower()
    assert carrier == {"content": main, "success": True}
    assert done is not None
    assert model == "fleet-core" and provider == "atom"


def test_completed_fleet_with_empty_narration_keeps_completion_in_template_seam():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    text = orch._generate_main_message(
        "summarize the job",
        {"primary_intent": co.ChatIntent.AGENT_REQUEST},
        {co.FeatureType.AGENT: _agent(message="")})
    assert text.strip()
    _normalized, reject = co._normalize_final_text(text)
    assert reject is None
    assert "completed" in text.lower()
    assert "fail" not in text.lower()


def test_completed_fleet_with_bad_protocol_keeps_completion_in_template_seam():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    text = orch._generate_main_message(
        "summarize the job",
        {"primary_intent": co.ChatIntent.AGENT_REQUEST},
        {co.FeatureType.AGENT: _agent(message=BAD_PROTOCOL)})
    assert BAD_PROTOCOL not in text
    _normalized, reject = co._normalize_final_text(text)
    assert reject is None
    assert "completed" in text.lower()
    assert "fail" not in text.lower()


def test_valid_fleet_prose_survives_the_template_seam():
    orch = co.ChatOrchestrator.__new__(co.ChatOrchestrator)
    text = orch._generate_main_message(
        "summarize the job",
        {"primary_intent": co.ChatIntent.AGENT_REQUEST},
        {co.FeatureType.AGENT: _agent()})
    assert text == B
    _normalized, reject = co._normalize_final_text(text)
    assert reject is None
