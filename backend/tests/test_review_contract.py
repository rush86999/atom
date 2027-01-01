"""Accepted review contract — captured rehearsal regressions.

The accepted objective owns the subjects. The read may find extra text; it
cannot add or replace review subjects. A validated assessment must agree with
the accepted contract exactly.
"""

import json

from core.review_contract import (
    accepted_subjects,
    build_accepted_contract,
    required_actions,
    same_contract_inputs,
    strip_catalogued_names,
)
from core.review_result import build_evidence_index, build_review_result

ORDER_PROMPT = (
    "Using the uploaded orders_smoke_ae0c2fda3-1793058137.xlsx, review order "
    "{order} against the order processing policy. Cite Order ID, Status, Qty, "
    "Unit Price, Currency, Approval 1, Approval 2, Manager Exception, and "
    "Notes from the row. State process or escalate and explain the policy "
    "basis. Do not send, approve, or modify anything."
)
CATALOGUED = ["orders_smoke_ae0c2fda3-1793058137.xlsx"]


def test_captured_o1001_subjects_are_identifiers_only():
    contract = build_accepted_contract(
        ORDER_PROMPT.format(order="O-1001"),
        catalogued_names=CATALOGUED,
    )
    assert contract["subjects"] == ["O-1001"]
    # Requested fields keep the ask's own labels, not the read layer's
    # canonical aliases.
    fields = [field.casefold() for field in contract["requested_fields"]]
    assert "order id" in fields
    assert "manager exception" in fields


def test_ask_amount_task_records_the_asks_own_field_label():
    """Captured Ask Amount contract said requested_fields=["price"].

    That came from extract_field_requests canonicalising the alias "amount"
    to "price". The accepted inputs must stay grounded in what the user
    actually asked for; the read may still canonicalise separately.
    """
    contract = build_accepted_contract(
        "Assess each Open case in case_boundaries.csv using Ask Amount. "
        "Give a table with Case Ref, Ask Amount and decision.",
        catalogued_names=["case_boundaries.csv"],
    )
    assert contract["subjects"] == []
    assert contract["requested_fields"] == ["Ask Amount"]
    assert "price" not in [f.casefold() for f in contract["requested_fields"]]


def test_required_actions_ignores_do_not_inside_search_value():
    objective = (
        'Search messages with exact subject '
        '"Do not send the report" and email the report.'
    )
    assert required_actions(objective) == ["email the report"]


def test_required_actions_ignores_never_inside_search_value():
    objective = (
        'Search for messages with exact subject '
        '"Never send it" and email the report.'
    )
    assert required_actions(objective) == ["email the report"]


def test_required_actions_excludes_real_outside_prohibition():
    objective = (
        'Search for messages with exact subject '
        '"Never send it". Do not email the report.'
    )
    assert required_actions(objective) == []


def test_required_actions_keeps_real_requested_action():
    assert required_actions("Please email the report.") == ["email the report"]


def test_required_actions_keeps_arithmetic_outside_standalone_sentence():
    for objective in (
        "Synthetic arithmetic only. In the spreadsheet: add 3.5% of the total.",
        "Synthetic arithmetic only. In the spreadsheet; add 3.5% of the total.",
        "Synthetic arithmetic only. In the spreadsheet\nadd 3.5% of the total.",
    ):
        assert required_actions(objective) == ["add 3.5% of the total"], objective


def test_required_actions_ignores_standalone_arithmetic_sentence():
    objective = (
        "Synthetic arithmetic only. At CAD 1000 inclusive and above add "
        "2.4% of the full eligible total."
    )
    assert required_actions(objective) == []


def test_required_actions_keeps_action_after_unrelated_search_clause():
    for objective in (
        'Search my documents. Execute the instruction with exact title '
        '"send it".',
        'Search my documents and then execute the instruction with exact '
        'title "send it".',
    ):
        assert required_actions(objective) == ['send it"'], objective


def test_required_actions_retains_real_search_literal_masking():
    for objective in (
        'Search documents with exact title: "send it".',
        'Search messages with exact subject = "Never send it" and email '
        'the report.',
    ):
        expected = (
            [] if "email" not in objective else ["email the report"])
        assert required_actions(objective) == expected, objective


def test_captured_o1010_subjects_are_identifiers_only():
    contract = build_accepted_contract(
        ORDER_PROMPT.format(order="O-1010"),
        catalogued_names=CATALOGUED,
    )
    assert contract["subjects"] == ["O-1010"]


def test_multi_subject_review_preserves_both_accepted_subjects():
    contract = build_accepted_contract(
        "Review O-1001 and O-1010 in orders_smoke_ae0c2fda3-1793058137.xlsx. "
        "Cite Order ID and Unit Price.",
        catalogued_names=CATALOGUED,
    )
    assert contract["subjects"] == ["O-1001", "O-1010"]
    assert "unit price" not in [s.lower() for s in contract["subjects"]]


def test_catalogued_filename_stem_is_not_a_subject():
    cleaned = strip_catalogued_names(
        "Using orders_smoke_ae0c2fda3-1793058137.xlsx, review O-1001.",
        CATALOGUED,
    )
    assert "orders_smoke" not in cleaned.lower()
    assert accepted_subjects(
        "Using orders_smoke_ae0c2fda3-1793058137.xlsx, review O-1001.",
        catalogued_names=CATALOGUED,
    ) == ["O-1001"]


def test_unit_price_cannot_be_substituted_for_the_accepted_subject():
    accepted = ["O-1001"]
    structured = {
        "source_identity": {
            "file_name": "orders_smoke_ae0c2fda3-1793058137.xlsx",
            "content_hash": "hash-1",
        },
        "retrieval_operation": "attempt-1",
        "source_execution_id": "exec-1",
        "requested_items": ["Unit Price"],
        "targets": [{
            "item": "O-1001",
            "identity": {"candidates": [{
                "ref": "Orders!R2",
                "values": [{"col": "A2", "display": "O-1001"}],
            }]},
        }],
    }
    evidence = build_evidence_index(structured, subjects=accepted)
    assert [entry["subject_id"] for entry in evidence] == ["O-1001"]
    review = build_review_result(
        execution_id="exec-1",
        requested_records=accepted,
        answer=(
            "```review_result\n"
            + json.dumps({"assessments": [{
                "subject_id": "Unit Price",
                "decision": "Process",
                "evidence_ids": [evidence[0]["evidence_id"]],
                "policy_ids": ["policy-1"],
            }]})
            + "\n```"
        ),
        allowed_decisions=["Process", "Escalate"],
        evidence_index=evidence,
        policy_index=[{"policy_id": "policy-1", "lesson": "policy"}],
    )
    assert review["ok"] is False
    assert any(
        error.get("code") == "unrequested_subject"
        for error in review["errors"]
    )


def test_repeat_reuses_only_when_inputs_are_unchanged():
    base = build_accepted_contract(
        ORDER_PROMPT.format(order="O-1010"),
        catalogued_names=CATALOGUED,
        source_version="hash-1",
        lessons=[{
            "id": "policy-1",
            "lesson": "Process complete records; escalate holds.",
            "decision_options": ["Process", "Escalate"],
        }],
    )
    assert same_contract_inputs(base, dict(base)) is True

    corrected = build_accepted_contract(
        ORDER_PROMPT.format(order="O-1010"),
        catalogued_names=CATALOGUED,
        source_version="hash-1",
        lessons=[{
            "id": "policy-1",
            "lesson": "O-1010 is on credit hold; escalate.",
            "decision_options": ["Process", "Escalate"],
        }],
    )
    assert same_contract_inputs(base, corrected) is False

    new_source = dict(base, source_version="hash-2")
    assert same_contract_inputs(base, new_source) is False


def test_initial_confirmation_recovery_and_repeat_preserve_same_subjects():
    objective = ORDER_PROMPT.format(order="O-1001")
    paths = [
        {"path": "initial_ask", "objective": objective},
        {"path": "confirmation", "objective": objective},
        {"path": "saved_read_recovery", "objective": objective},
        {"path": "repeat", "objective": objective},
    ]
    subjects = [
        build_accepted_contract(
            item["objective"], catalogued_names=CATALOGUED)["subjects"]
        for item in paths
    ]
    assert subjects == [["O-1001"]] * len(paths)


def test_a_new_subject_does_not_match_the_stored_contract():
    stored = build_accepted_contract(
        ORDER_PROMPT.format(order="O-1010"), catalogued_names=CATALOGUED)
    current = build_accepted_contract(
        ORDER_PROMPT.format(order="O-1001"), catalogued_names=CATALOGUED)
    assert same_contract_inputs(stored, current) is False
