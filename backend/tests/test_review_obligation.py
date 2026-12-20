from core.chat_tool_planner import review_requested


def test_review_obligation_survives_bare_confirmation():
    task = {
        "status": "pending",
        "original_message": (
            "Using the uploaded orders.xlsx, review O-1001 against the "
            "policy. Cite the row and state process or escalate."),
    }

    assert review_requested(task, "go ahead") is True


def test_review_obligation_survives_recovery_text():
    task = {
        "status": "retrieved",
        "original_message": "Review O-1010 and explain the policy basis.",
    }

    assert review_requested(task, "go ahead") is True


def test_non_review_task_does_not_gain_review_obligation():
    task = {
        "status": "pending",
        "original_message": "Show me the values in orders.xlsx.",
    }

    assert review_requested(task, "go ahead") is False


def test_review_obligation_uses_current_message_when_task_has_none():
    assert review_requested(None, "Assess O-1001 and recommend a decision.") is True
    assert review_requested(None, "go ahead") is False


from core.turn_decision import pending_task_continuation_ready
from core.review_result import deterministic_read_fallback_allowed


def test_narration_failure_never_serves_raw_read_for_review():
    assert deterministic_read_fallback_allowed(
        review_required=True,
        deterministic_answer="O-1001 row: Status=On Hold ...") is False


def test_narration_failure_may_serve_verified_read_for_plain_lookup():
    assert deterministic_read_fallback_allowed(
        review_required=False,
        deterministic_answer="O-1001 row: Status=On Hold ...") is True
    assert deterministic_read_fallback_allowed(
        review_required=False, deterministic_answer="") is False



def test_pending_task_confirmation_fast_path_reuses_resolved_file():
    task = {
        "status": "pending",
        "original_message": "Review O-1001 against the policy.",
        "resolved_file": {"file_name": "orders.xlsx"},
    }

    ready = pending_task_continuation_ready("go ahead", task)

    assert ready is not None
    assert ready["reference"]["resolved_file"] == "orders.xlsx"
    assert ready["reference"]["state"] == "resolved"
    assert ready["fields"] == []
    assert ready["targets"] == ["O-1001"]
    assert task["requested_targets"] == ["O-1001"]


def test_pending_task_fast_path_rejects_non_confirmation_or_missing_file():
    task = {"status": "pending", "resolved_file": {"file_name": "orders.xlsx"}}
    assert pending_task_continuation_ready("review the workbook", task) is None
    assert pending_task_continuation_ready(
        "go ahead", {"status": "pending"}) is None


def test_review_contract_requires_a_real_decision_schema(monkeypatch):
    from integrations.chat_orchestrator import ChatOrchestrator

    orch = ChatOrchestrator.__new__(ChatOrchestrator)
    calls = []

    def _lessons_mock(lessons):
        def _mock(agent_id, text, limit=10, *, include_workspace):
            calls.append((agent_id, include_workspace))
            return lessons
        return _mock

    monkeypatch.setattr(
        orch, "_agent_lessons",
        _lessons_mock([{
            "lesson": "Review the workbook and report the lowest price.",
        }]))
    assert orch._review_contract_available(
        "agent", "Review the prices in orders.xlsx") is False
    assert calls == [("agent", False)]

    monkeypatch.setattr(
        orch, "_agent_lessons",
        _lessons_mock([{
            "lesson": "Recommend routine orders; escalate exceptions.",
            "decision_options": ["Process", "Escalate"],
        }]))
    assert orch._review_contract_available(
        "agent", "Review O-1001 against policy") is True
    assert calls == [("agent", False), ("agent", False)]


def test_final_response_fact_extraction_eligibility_accepts_success():
    from integrations.chat_orchestrator import (
        _final_response_fact_extraction_eligible,
    )

    response = {"success": True, "message": "The order is on hold."}

    assert _final_response_fact_extraction_eligible(
        response, response["message"]) is True
    assert _final_response_fact_extraction_eligible(
        {
            "success": True,
            "outcome": "success",
            "message": "The order is on hold.",
        },
        "The order is on hold.",
    ) is True


def test_final_response_fact_extraction_eligibility_rejects_reserved_errors():
    from integrations.chat_orchestrator import (
        _final_response_fact_extraction_eligible,
    )
    from integrations.chat_orchestrator import (
        _BUSY_STREAM_ERROR_TEXT,
        _PROVIDER_FAILURE_STREAM_ERROR_TEXT,
    )

    for reserved in (
        _BUSY_STREAM_ERROR_TEXT,
        _PROVIDER_FAILURE_STREAM_ERROR_TEXT,
    ):
        assert _final_response_fact_extraction_eligible(
            {"success": True, "message": reserved}, reserved) is False


def test_final_response_fact_extraction_eligibility_rejects_failures():
    from integrations.chat_orchestrator import (
        _final_response_fact_extraction_eligible,
    )

    assert _final_response_fact_extraction_eligible(
        {"success": False, "message": "Not delivered."},
        "Not delivered.",
    ) is False
    assert _final_response_fact_extraction_eligible(
        {"success": 1, "message": "Not explicitly successful."},
        "Not explicitly successful.",
    ) is False
    assert _final_response_fact_extraction_eligible(
        {"success": True, "cancelled": True, "message": "Cancelled."},
        "Cancelled.",
    ) is False
    assert _final_response_fact_extraction_eligible(
        {
            "success": True,
            "error_code": "turn_objective_not_met",
            "message": "Review failed.",
        },
        "Review failed.",
    ) is False
    for outcome in ("failed", "incomplete"):
        assert _final_response_fact_extraction_eligible(
            {"success": True, "outcome": outcome, "message": "Not done."},
            "Not done.",
        ) is False
    for message in ("", "   ", None):
        assert _final_response_fact_extraction_eligible(
            {"success": True, "message": message}, message) is False


def test_nominal_review_heading_before_quote_reply_is_not_a_review():
    message = (
        "Fictional quote review. No tools or external actions. "
        "Use only supplied facts. SKU AB-71 has approved price CAD 10.50. "
        "Draft a two-line customer reply showing the SKU and total."
    )

    assert review_requested(None, message) is False


def test_explicit_markdown_supplier_heading_before_drafting_is_not_a_review():
    message = (
        "# Supplier performance review\n\n"
        "Draft a reply with the supplied delivery date."
    )

    assert review_requested(None, message) is False


def test_unmarked_imperative_or_ambiguous_plain_headings_stay_reviews():
    for message in (
        "Undertake invoice review. Draft a reply.",
        "Initiate supplier review. Draft a reply.",
        "Supplier performance review: Draft a reply with the supplied "
        "delivery date.",
    ):
        assert review_requested(None, message) is True


def test_later_review_after_heading_and_facts_stays_a_review():
    message = (
        "Quote review. No tools or external actions. Use only supplied facts. "
        "Draft the reply. Review the prices."
    )

    assert review_requested(None, message) is True


def test_imperative_review_before_drafting_command_stays_a_review():
    for message in (
        "Do a review. Draft a reply.",
        "Please quickly review. Draft a reply.",
        "Read and review. Draft a reply.",
        "Evaluate quote review. Draft a reply.",
    ):
        assert review_requested(None, message) is True


def test_complete_or_finish_review_before_drafting_command_stays_a_review():
    for message in (
        "Complete the review. Draft a reply.",
        "Finish invoice review. Draft a reply.",
    ):
        assert review_requested(None, message) is True


def test_plain_review_requests_stay_reviews():
    for message in (
        "Review O-17",
        "Can you read and review the supplier report",
        "Draft a review of supplier performance",
    ):
        assert review_requested(None, message) is True


def test_draft_requesting_review_of_remaining_items_is_not_a_review():
    for message in (
        "Write a two-sentence internal update. Marigold accepted 13 of 15 "
        "items, and the other two need review. State both counts and clearly "
        "ask for review. Do not use tools or send anything.",
        "Draft a short update. Two of the items require further review. "
        "Request a review.",
        "Compose an update noting the two pending items, and ask the "
        "recipient to review them.",
        "Prepare an internal update. The remaining items are pending review, "
        "and the review is required. Ask for review.",
    ):
        assert review_requested(None, message) is False


def test_direct_assessment_with_drafting_stays_a_review():
    for message in (
        "Review the supplied evidence, then draft a two-sentence update.",
        "Assess the supplied evidence and draft a two-sentence update.",
        "Write a two-sentence update after you review the supplied evidence.",
        "Draft an update. Two items need review; review them against the "
        "supplied policy.",
    ):
        assert review_requested(None, message) is True


def test_pending_accepted_review_stays_review_on_draft_only_turn():
    task = {
        "status": "pending",
        "original_message": (
            "Review the supplied evidence, then draft a two-sentence update."
        ),
    }

    assert review_requested(
        task,
        "Write a two-sentence update. Two items need review. "
        "Clearly ask for review.",
    ) is True
