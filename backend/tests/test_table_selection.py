# -*- coding: utf-8 -*-
"""The shared table-selection boundary.

A request to list named columns for rows matching a condition is a
SELECTION: it must resolve the sheet's real headers and values, execute a
read-only selection, and render the validated rows. It is not an item lookup
and it does not assume quantity x price.

Regressions:
* the exact captured grants CSV (3 Submitted rows; Withdrawn excluded);
* a renamed schema and a different domain (helpdesk) through the same code;
* a model-written table cannot become the delivered factual result;
* a lookup receipt cannot satisfy a selection completion contract.
"""
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TESTING", "1")

from core.pending_file_task import classify_file_operation, is_aggregate_request
from core.table_selection import (
    deliver_selection,
    is_table_selection_request,
    render_selection,
    select_named_dataset,
    selection_receipt,
)


def _entry(tmp_path, df, sheet, file_name):
    path = tmp_path / f"{sheet}.parquet"
    df.to_parquet(path, index=False)
    return {
        "dataset_name": f"upload_{sheet.lower()}",
        "entity_name": sheet,
        "file_name": file_name,
        "parquet_path": str(path),
        "content_hash": f"hash-{sheet}",
        "columns": [c for c in df.columns if c != "__sheet_row"],
        "row_count": len(df),
        "source": "upload",
    }


def _grants(tmp_path):
    return _entry(tmp_path, pd.DataFrame([
        {"Application Ref": "GR-2026-014", "Applicant": "Northwind Literacy Trust",
         "Requested Amount": 12000, "Stage": "Submitted", "__sheet_row": 2},
        {"Application Ref": "GR-2026-021", "Applicant": "Harbour Youth Collective",
         "Requested Amount": 7000, "Stage": "Submitted", "__sheet_row": 3},
        {"Application Ref": "GR-2026-033", "Applicant": "Meadow Arts Network",
         "Requested Amount": 4800, "Stage": "Submitted", "__sheet_row": 4},
        {"Application Ref": "GR-2026-040", "Applicant": "Westgate Skills Co-op",
         "Requested Amount": 15000, "Stage": "Withdrawn", "__sheet_row": 5},
    ]), "grants_loop", "grants_loop.csv")


def test_selection_classifier_is_generic():
    positive = [
        "List Application Ref and Requested Amount for Submitted rows.",
        "show the Case Ref and Ask Amount for Open rows",
        "list the rows where Stage is Closed",
        "return Ticket and Hours for Open entries",
    ]
    negative = [
        "find GR-2026-014",
        "show ticket HD-88",
        "total the requested amount for submitted applications",
        "how many open tickets are there",
        "what does the applications sheet say about GR-2026-033",
    ]
    for ask in positive:
        assert is_table_selection_request(ask) is True, ask
        assert is_aggregate_request(ask) is False, ask
        assert classify_file_operation(ask) == "table_select", ask
    for ask in negative:
        assert is_table_selection_request(ask) is False, ask
    assert classify_file_operation("total the requested amount by stage") == "aggregate"
    assert classify_file_operation("find GR-2026-014") == "read"


def test_selection_classifier_ignores_negated_write_objects():
    false_positives = [
        "Give me one combined answer. Do not send anything or modify records.",
        "Give me a summary. Don't change records.",
        "Give me a summary. Don’t change records.",
        "Return a note. Never edit the rows.",
        "Give me the result without modifying records.",
        "Show ticket HD-88 without updating the columns.",
        "Show an answer. Do not return anything or change records.",
        "Show an answer. Never give anything or edit rows.",
    ]
    genuine = [
        "List the open records. Do not modify records.",
        "Do not modify records. Show the open rows.",
        "Show rows without changing records",
        "Show rows. Never change the columns.",
        "Give me the following columns: name and date",
        "List the open records. Show the columns: name and date.",
        "Do not edit rows; list the open rows and show columns.",
    ]
    for ask in false_positives:
        assert is_table_selection_request(ask) is False, ask
        assert classify_file_operation(ask) != "table_select", ask
    for ask in genuine:
        assert is_table_selection_request(ask) is True, ask
        assert classify_file_operation(ask) == "table_select", ask


def test_selection_classifier_handles_coordinated_negative_restrictions():
    false_positives = [
        (
            "Show the original words and a proposed edit. Do not publish, "
            "submit a form, send, or change records."
        ),
        "Give me a summary. Do not publish, submit a form, send, or change rows.",
        "Give me a summary. Never edit, update, or delete the entries.",
        "Give me a summary. Don't change or delete records.",
        "Give me a summary. Do not change rows or columns.",
        "Give me a summary. Do not change rows or delete columns.",
        "Give me a summary. Do not change records, entries, or columns.",
        "Give me a summary without changing rows or updating columns.",
        "Show ticket HD-88 without updating rows or columns.",
        (
            "Show the original words. Do not publish, submit a form, send, "
            "or change records, entries, or columns."
        ),
    ]
    genuine = [
        (
            "Do not publish, submit a form, send, or change records. "
            "Show the original rows."
        ),
        (
            "Do not publish, submit a form, send, or change rows; "
            "list the open columns."
        ),
        (
            "Show the rows, but do not publish, submit a form, send, "
            "or change records."
        ),
        (
            "Show the columns and do not publish, submit a form, send, "
            "or change rows."
        ),
        "Do not modify records, but list the open columns.",
        "Do not change rows; show the open entries.",
        "Do not edit rows, and list the open columns.",
        "Do not change records and show the open rows.",
        (
            "Do not publish, submit a form, send, or change records, "
            "and show the open rows."
        ),
        "Show the rows without changing records or columns.",
    ]
    for ask in false_positives:
        assert is_table_selection_request(ask) is False, ask
        assert classify_file_operation(ask) != "table_select", ask
    for ask in genuine:
        assert is_table_selection_request(ask) is True, ask
        assert classify_file_operation(ask) == "table_select", ask


def test_selection_classifier_negated_lead_preserves_row_and_column_nouns():
    genuine = [
        "Show results. Do not share selected rows and update records.",
        "Show results. Do not share selected columns and update records.",
    ]
    unambiguous = [
        "Show results. Do not share selected rows and change records.",
        "Show results. Do not share selected columns and change records.",
    ]
    for ask in genuine:
        assert is_table_selection_request(ask) is True, ask
    for ask in unambiguous:
        assert is_table_selection_request(ask) is True, ask
        assert classify_file_operation(ask) == "table_select", ask


def _valid_selection_payload():
    return {
        "table_selection": {
            "status": "complete",
            "columns": ["name", "date"],
            "rows": [{"name": "A", "date": "2026-01-01"}],
            "source": {"file_name": "open.csv", "content_hash": "hash-1"},
        }
    }


def test_selection_response_ok_distinguishes_negated_write_from_selection():
    from core.table_selection import selection_response_ok

    false_positive = (
        "Give me one combined answer. Do not send anything or modify records."
    )
    assert is_table_selection_request(false_positive) is False
    assert selection_response_ok(false_positive, None) is True
    assert selection_response_ok(false_positive, _valid_selection_payload()) is True

    genuine = "List the open records. Do not modify records."
    assert is_table_selection_request(genuine) is True
    assert selection_response_ok(genuine, None) is False
    assert selection_response_ok(genuine, {}) is False
    assert selection_response_ok(genuine, _valid_selection_payload()) is True


def test_exact_grants_selection(tmp_path):
    entry = _grants(tmp_path)
    result = select_named_dataset(
        [entry],
        "List Application Ref and Requested Amount for Submitted rows.",
    )
    assert result["status"] == "complete"
    assert result["columns"] == ["Application Ref", "Requested Amount"]
    assert result["predicate"] == {
        "column": "Stage", "operator": "=", "value": "Submitted"}
    assert result["selected_count"] == 3
    assert [r["row"] for r in result["rows"]] == [2, 3, 4]
    assert result["rows"][0]["cells"] == {
        "Application Ref": "GR-2026-014", "Requested Amount": 12000}
    assert result["rows"][1]["cells"] == {
        "Application Ref": "GR-2026-021", "Requested Amount": 7000}
    assert result["rows"][2]["cells"] == {
        "Application Ref": "GR-2026-033", "Requested Amount": 4800}
    rendered = render_selection(result, result["source"])
    assert "GR-2026-014" in rendered
    assert "GR-2026-040" not in rendered
    assert "12000" in rendered and "7000" in rendered and "4800" in rendered


def test_renamed_schema_twin(tmp_path):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Case Ref": "C-101", "Ask Amount": 900, "Stage": "Open", "__sheet_row": 2},
        {"Case Ref": "C-102", "Ask Amount": 450, "Stage": "Closed", "__sheet_row": 3},
        {"Case Ref": "C-103", "Ask Amount": 1200, "Stage": "Open", "__sheet_row": 4},
    ]), "cases", "cases.csv")
    result = select_named_dataset(
        [entry], "show the Case Ref and Ask Amount for Open rows")
    assert result["status"] == "complete"
    assert result["columns"] == ["Case Ref", "Ask Amount"]
    assert result["predicate"]["column"] == "Stage"
    assert [r["cells"]["Case Ref"] for r in result["rows"]] == ["C-101", "C-103"]
    assert "C-102" not in render_selection(result, result["source"])


def test_different_domain_twin(tmp_path):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Ticket": "HD-88", "State": "Open", "Hours": 1.5, "__sheet_row": 2},
        {"Ticket": "HD-91", "State": "Open", "Hours": 2.25, "__sheet_row": 3},
        {"Ticket": "HD-97", "State": "Closed", "Hours": 9, "__sheet_row": 4},
    ]), "tickets", "helpdesk.csv")
    result = select_named_dataset(
        [entry], "return Ticket and Hours for Open entries")
    assert result["status"] == "complete"
    assert result["columns"] == ["Ticket", "Hours"]
    assert [r["cells"]["Ticket"] for r in result["rows"]] == ["HD-88", "HD-91"]
    assert result["rows"][0]["cells"]["Hours"] == 1.5


def test_model_table_never_becomes_the_delivered_facts(tmp_path):
    entry = _grants(tmp_path)
    result = select_named_dataset(
        [entry],
        "List Application Ref and Requested Amount for Submitted rows.",
    )
    fabricated = (
        "| reference | amount |\n| Roper-011 | 12000 |\n| Tennsmith-001 | 5500 |\n"
        "| GL001 | 8000 |\n| GL002 | 12000 |"
    )
    delivered = deliver_selection(result, result["source"], model_text=fabricated)
    assert delivered["ok"] is True
    for bad in ("Roper-011", "Tennsmith-001", "GL001", "GL002"):
        assert bad not in delivered["message"]
    assert delivered["diagnostics"]["rejected_model_table"] == fabricated
    assert "GR-2026-014" in delivered["message"]


def test_completion_requires_bound_selection_and_delivery(tmp_path):
    entry = _grants(tmp_path)
    result = select_named_dataset(
        [entry],
        "List Application Ref and Requested Amount for Submitted rows.",
    )
    not_delivered = selection_receipt(result, result["source"], delivered=False)
    delivered = selection_receipt(result, result["source"], delivered=True)
    assert not_delivered["ok"] is False
    assert delivered["ok"] is True
    assert delivered["checks"] == {
        "source_bound": True, "columns_resolved": True,
        "predicate_resolved": True, "row_references": True,
        "delivered": True,
    }

    # An item-lookup-shaped receipt has none of the selection evidence.
    lookup_receipt = {
        "status": "complete", "columns": [], "predicate": None,
        "rows": [], "selected_count": 0,
    }
    assert selection_receipt(
        lookup_receipt, {"file_name": "grants_loop.csv",
                         "content_hash": "hash"},
        delivered=True)["ok"] is False


def test_ambiguous_predicate_is_a_clarification(tmp_path):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Ref": "A-1", "Stage": "Open", "Region": "North", "__sheet_row": 2},
        {"Ref": "A-2", "Stage": "Closed", "Region": "South", "__sheet_row": 3},
    ]), "amb", "amb.csv")
    result = select_named_dataset(
        [entry], "list the rows for Open in North")
    assert result["status"] == "clarification_required"
    assert result["reason"] in {"ambiguous_predicate", "ambiguous_value"}
    assert "CLARIFICATION" in result["block"]


@pytest.mark.asyncio
async def test_production_named_file_lane_selects_and_renders(tmp_path):
    """The planner's named-file lane dispatches to table_select, not items."""
    from types import SimpleNamespace
    from unittest.mock import patch

    from core.chat_tool_planner import _datasets_named_file_block

    entry = _grants(tmp_path)
    catalog = [entry]
    ask = ("List Application Ref and Requested Amount for Submitted rows "
           "in grants_loop.csv.")
    plan = SimpleNamespace(_result_meta={})
    with patch("core.sheet_dataset_service.sheet_datasets_enabled",
               return_value=True), \
         patch("core.sheet_dataset_service.find_entries_sync",
               return_value=list(catalog)), \
         patch("core.sheet_dataset_service.entries_for_file_sync",
               return_value=list(catalog)):
        block = await _datasets_named_file_block(
            "u1", "grants_loop.csv",
            {"message": ask, "workspace_id": "default"},
            plan=plan,
        )
    assert block
    assert "GR-2026-014" in block
    assert "GR-2026-021" in block
    assert "GR-2026-033" in block
    assert "GR-2026-040" not in block
    assert "Roper-011" not in block and "GL001" not in block
    storage = plan._result_meta["storage_read"]
    record = plan._result_meta["table_selection"]
    assert storage["completed"] is True
    assert storage["identity_verified"] is True
    assert storage["datasets_search"]["selection"] is True
    assert record["columns"] == ["Application Ref", "Requested Amount"]
    assert record["predicate"]["column"] == "Stage"
    assert record["predicate"]["value"] == "Submitted"
    assert [r["row"] for r in record["rows"]] == [2, 3, 4]
    assert "GR-2026-014" in storage["rendered_answer"]


def test_selection_response_contract_rejects_model_tables():
    """The route guard: only a bound selection receipt satisfies the ask."""
    from core.table_selection import selection_response_ok

    ask = "List Application Ref and Requested Amount for Submitted rows."
    assert selection_response_ok(ask, {}) is False
    assert selection_response_ok(ask, {
        "table_selection": {
            "status": "complete", "columns": [], "rows": [],
        }
    }) is False
    # A lookup receipt is not a selection.
    assert selection_response_ok(ask, {
        "workbook_read": {"targets": ["GR-2026-014"]}
    }) is False
    good = {
        "status": "complete",
        "columns": ["Application Ref", "Requested Amount"],
        "predicate": {"column": "Stage", "operator": "=", "value": "Submitted"},
        "rows": [{"row": 2, "cells": {"Application Ref": "GR-2026-014"}}],
        "source": {"file_name": "grants_loop.csv", "content_hash": "abc"},
    }
    assert selection_response_ok(ask, {"table_selection": good}) is True
    # Non-selection asks are outside this contract.
    assert selection_response_ok("find GR-2026-014", {}) is True


def _artifact(tmp_path, ask="List Application Ref and Requested Amount for Submitted rows."):
    from core.table_selection import build_selection_review_artifact

    entry = _grants(tmp_path)
    selection = select_named_dataset([entry], ask + " in grants_loop.csv.")
    assert selection["status"] == "complete"
    artifact = build_selection_review_artifact(selection, execution_id="exec-1")
    return selection, artifact


def test_selection_review_artifact_maps_subjects_and_evidence(tmp_path):
    selection, artifact = _artifact(tmp_path)
    assert artifact["ok"] is True
    assert artifact["subject_column"] == "Application Ref"
    assert artifact["subjects"] == ["GR-2026-014", "GR-2026-021", "GR-2026-033"]
    structured = artifact["structured_result"]
    assert structured["source_identity"]["file_name"] == "grants_loop.csv"
    assert structured["source_identity"]["content_hash"] == "hash-grants_loop"
    assert structured["requested_sheets"] == ["grants_loop"]
    targets = {t["item"]: t for t in structured["targets"]}
    assert targets["GR-2026-014"]["identity"]["candidates"][0]["ref"] == (
        "grants_loop!R2")
    evidence_ids = [e["evidence_id"] for e in artifact["evidence_index"]]
    assert evidence_ids == [
        "ev:GR-2026-014:grants_loop!R2",
        "ev:GR-2026-021:grants_loop!R3",
        "ev:GR-2026-033:grants_loop!R4",
    ]
    assert all(e["source_identity"]["content_hash"] == "hash-grants_loop"
               for e in artifact["evidence_index"])
    assert artifact["table_selection"] is selection


def test_ambiguous_subject_mapping_requires_clarification(tmp_path):
    from core.table_selection import (
        build_selection_review_artifact,
        select_named_dataset,
    )

    entry = _entry(tmp_path, pd.DataFrame([
        {"Grant Ref": "GR-1", "Case Ref": "C-1", "Amount": 10,
         "__sheet_row": 2},
        {"Grant Ref": "GR-2", "Case Ref": "C-2", "Amount": 20,
         "__sheet_row": 3},
    ]), "amb", "amb.csv")
    selection = select_named_dataset(
        [entry], "list the rows for Approvals in amb.csv")
    if selection["status"] == "complete":
        artifact = build_selection_review_artifact(selection)
        assert artifact["ok"] is False
        assert artifact["reason"] == "ambiguous_subject_column"
        assert set(artifact["subject_candidates"]) == {"Grant Ref", "Case Ref"}


def _valid_review(artifact, decisions):
    from core.review_result import build_policy_index, build_review_result

    evidence = artifact["evidence_index"]
    policy = build_policy_index([{
        "id": "L1", "topic": "thresholds", "lesson": "taught rule",
        "decision_options": ["FUND", "HOLD", "DECLINE"],
    }], ["FUND", "HOLD", "DECLINE"])
    assessments = []
    for index, subject in enumerate(artifact["subjects"]):
        assessments.append({
            "subject_id": subject,
            "decision": decisions[index],
            "evidence_ids": [evidence[index]["evidence_id"]],
            "policy_ids": ["L1"],
            "unresolved_requirements": [],
        })
    import json

    answer = (
        "Assessed from the bound rows.\n```review_result\n"
        + json.dumps({"assessments": assessments}) + "\n```")
    return build_review_result(
        execution_id="exec-1",
        requested_records=artifact["subjects"],
        answer=answer,
        allowed_decisions=["FUND", "HOLD", "DECLINE"],
        evidence_index=evidence,
        policy_index=policy,
    )


def test_assessment_table_joins_validated_decisions(tmp_path):
    from core.review_result import render_assessment_table

    _, artifact = _artifact(tmp_path)
    review = _valid_review(artifact, ["FUND", "HOLD", "DECLINE"])
    assert review["ok"] is True
    table = render_assessment_table(review, artifact["structured_result"])
    assert "| Application Ref | Requested Amount | Decision |" in table
    assert "| GR-2026-014 | 12000 | FUND |" in table
    assert "| GR-2026-021 | 7000 | HOLD |" in table
    assert "| GR-2026-033 | 4800 | DECLINE |" in table
    assert "GR-2026-040" not in table


@pytest.mark.parametrize("variant", [
    "missing_block", "wrong_subject", "swapped_evidence", "unknown_policy",
])
def test_invalid_assessment_variants_withhold_decisions(tmp_path, variant):
    import json

    from core.review_result import build_review_result, render_assessment_table

    selection, artifact = _artifact(tmp_path)
    evidence = artifact["evidence_index"]
    assessments = [
        {"subject_id": "GR-2026-014", "decision": "FUND",
         "evidence_ids": [evidence[0]["evidence_id"]],
         "policy_ids": ["L1"], "unresolved_requirements": []},
        {"subject_id": "GR-2026-021", "decision": "HOLD",
         "evidence_ids": [evidence[1]["evidence_id"]],
         "policy_ids": ["L1"], "unresolved_requirements": []},
        {"subject_id": "GR-2026-033", "decision": "DECLINE",
         "evidence_ids": [evidence[2]["evidence_id"]],
         "policy_ids": ["L1"], "unresolved_requirements": []},
    ]
    if variant == "wrong_subject":
        assessments[0]["subject_id"] = "Roper-011"
    elif variant == "swapped_evidence":
        assessments[0]["evidence_ids"] = [evidence[1]["evidence_id"]]
        assessments[1]["evidence_ids"] = [evidence[0]["evidence_id"]]
    elif variant == "unknown_policy":
        assessments[0]["policy_ids"] = ["policy-does-not-exist"]
    answer = "Assessment.\n"
    if variant != "missing_block":
        answer += ("```review_result\n"
                   + json.dumps({"assessments": assessments}) + "\n```")
    review = build_review_result(
        execution_id="exec-1",
        requested_records=artifact["subjects"],
        answer=answer,
        allowed_decisions=["FUND", "HOLD", "DECLINE"],
        evidence_index=evidence,
        policy_index=[{"policy_id": "L1", "topic": "thresholds",
                       "lesson": "taught rule"}],
    )
    assert review["ok"] is False
    assert render_assessment_table(review, artifact["structured_result"]) == ""
    # The deterministic source rows remain available independently.
    assert selection["rows"]


def test_changed_teaching_is_not_reused(tmp_path):
    from core.review_contract import same_contract_inputs

    old = {"subjects": ["A"], "requested_fields": ["Amount"],
           "source_version": "hash", "teaching_revision": "r1",
           "decision_schema": ["FUND", "HOLD", "DECLINE"],
           "required_actions": []}
    new = dict(old, teaching_revision="r2")
    assert same_contract_inputs(old, old) is True
    assert same_contract_inputs(old, new) is False


def _wide_rows(count):
    return pd.DataFrame([
        {"Product": f"P-{row}", "Amount": row * 10, "__sheet_row": row}
        for row in range(2, count + 2)
    ])


def test_explicit_single_row_beyond_broad_cap_scopes_execution_frame(tmp_path):
    df = _wide_rows(201)
    entry = _entry(tmp_path, df, "Dake", "synthetic.xlsx")
    result = select_named_dataset(
        [entry],
        "List Product and Amount in synthetic.xlsx Dake row 202 H202 R202",
    )
    assert result["status"] == "complete"
    assert result["selected_count"] == 1
    assert [r["row"] for r in result["rows"]] == [202]
    assert result["rows"][0]["cells"] == {"Product": "P-202", "Amount": 2020}
    assert result["source_row_count"] == 201
    assert result["not_selected_count"] == 200
    assert result["source"]["source_row_count"] == 201
    assert result["source"]["file_name"] == "synthetic.xlsx"
    assert result["source"]["sheet"] == "Dake"


def test_explicit_row_does_not_infer_predicate_from_equal_cell_values(tmp_path):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Price": 202, "Weight": 202, "__sheet_row": 202},
        {"Price": 303, "Weight": 303, "__sheet_row": 203},
    ]), "Values", "values.xlsx")
    result = select_named_dataset(
        [entry], "List Price and Weight for row 202")
    assert result["status"] == "complete"
    assert [r["row"] for r in result["rows"]] == [202]
    assert result["predicate"] is None

    filtered = select_named_dataset(
        [entry], "List Price and Weight for row 202 where Price = 202")
    assert filtered["status"] == "complete"
    assert [r["row"] for r in filtered["rows"]] == [202]
    assert filtered["predicate"] == {
        "column": "Price", "operator": "=", "value": 202}


def test_bare_a1_code_matches_product_value_not_original_row(tmp_path):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Product": "AX202", "Stage": "matched", "__sheet_row": 9},
        {"Product": "OTHER", "Stage": "other", "__sheet_row": 202},
    ]), "Products", "products.xlsx")
    for ask in (
        "List Product and Stage for rows for AX202",
        "List Product and Stage for row AX202",
    ):
        result = select_named_dataset([entry], ask)
        assert result["status"] == "complete", ask
        assert [r["row"] for r in result["rows"]] == [9], ask
        assert result["rows"][0]["cells"] == {
            "Product": "AX202", "Stage": "matched"}, ask
        assert result["predicate"] == {
            "column": "Product", "operator": "=", "value": "AX202"}, ask


def test_broad_selection_retains_existing_cap(tmp_path):
    entry = _entry(tmp_path, _wide_rows(201), "All", "all.xlsx")
    result = select_named_dataset(
        [entry], "List Product and Amount for all rows")
    assert result["status"] == "error"
    assert result["reason"] == "processing_limit"
    assert result["detail"] == "more than 200 rows"

    entry_200 = _entry(tmp_path, _wide_rows(200), "All200", "all200.xlsx")
    result_200 = select_named_dataset(
        [entry_200], "List Product and Amount for all rows")
    assert result_200["status"] == "complete"
    assert result_200["selected_count"] == 200


def test_row_ranges_and_multiple_row_expressions_are_exact(tmp_path):
    entry = _entry(tmp_path, _wide_rows(5), "Ranges", "ranges.xlsx")
    cases = (
        ("List Product and Amount for rows 3-5", [3, 4, 5]),
        ("List Product and Amount for row 3-5", [3, 4, 5]),
        ("List Product and Amount for rows 3 to 5", [3, 4, 5]),
        ("List Product and Amount for rows 3 and 4", [3, 4]),
        ("List Product and Amount for rows 3, 4, and 5", [3, 4, 5]),
        ("List Product and Amount for rows 3, 4 and 5", [3, 4, 5]),
        ("List Product and Amount for rows 3, 4, or 5", [3, 4, 5]),
        ("List Product and Amount for row 3, 4, and 5", [3, 4, 5]),
        ("List Product and Amount for rows 3, row 4, and row 5", [3, 4, 5]),
        ("List Product and Amount for row 3, row 4, and row 5", [3, 4, 5]),
        ("List Product and Amount for rows 3, 4, and row 5", [3, 4, 5]),
        ("List Product and Amount for rows 3, 4, and 5.", [3, 4, 5]),
        ("List Product and Amount for rows 3, 4, and 5 in sheet 2",
         [3, 4, 5]),
        ("List Product and Amount for rows 3 and 4", [3, 4]),
        ("List Product and Amount for row 3 and row 4", [3, 4]),
        ("List Product and Amount for row 3, 4", [3, 4]),
        ("List Product and Amount from row 3:5", [3, 4, 5]),
        ("List Product and Amount from row 3, 4", [3, 4]),
    )
    for ask, expected in cases:
        result = select_named_dataset([entry], ask)
        assert result["status"] == "complete", ask
        assert result["selected_count"] == len(expected), ask
        assert [r["row"] for r in result["rows"]] == expected, ask


def test_row_range_endpoints_do_not_become_value_filters(tmp_path):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Product": "P-20", "Amount": 20, "Stage": "Open",
         "__sheet_row": 20},
        {"Product": "P-21", "Amount": 30, "Stage": "Closed",
         "__sheet_row": 21},
        {"Product": "P-30", "Amount": 40, "Stage": "Open",
         "__sheet_row": 30},
    ]), "Endpoints", "endpoints.xlsx")

    result = select_named_dataset(
        [entry], "List Product and Amount for rows 20 to 30")
    assert result["status"] == "complete"
    assert result["predicate"] is None
    assert result["selected_count"] == 3
    assert [r["row"] for r in result["rows"]] == [20, 21, 30]

    filtered = select_named_dataset(
        [entry], "List Product and Amount for Open rows 20 to 30")
    assert filtered["status"] == "complete"
    assert filtered["predicate"] == {
        "column": "Stage", "operator": "=", "value": "Open"}
    assert filtered["selected_count"] == 2
    assert [r["row"] for r in filtered["rows"]] == [20, 30]


def test_bounded_row_ranges_and_lists_select_exact_sheet_row_identities(
    tmp_path,
):
    entry = _entry(tmp_path, _wide_rows(201), "Wide", "wide.xlsx")
    cases = (
        ("List Product and Amount for rows 20 to 30",
         list(range(20, 31))),
        ("List Product and Amount for row 3:5", [3, 4, 5]),
        ("List Product and Amount for row 3, 4", [3, 4]),
        ("List Product and Amount for rows 3 through 5", [3, 4, 5]),
    )
    for ask, expected in cases:
        result = select_named_dataset([entry], ask)
        assert result["status"] == "complete", ask
        assert result["predicate"] is None, ask
        assert result["selected_count"] == len(expected), ask
        assert result["source_row_count"] == 201, ask
        assert result["not_selected_count"] == 201 - len(expected), ask
        assert [r["row"] for r in result["rows"]] == expected, ask
        assert all(
            r["cells"] == {
                "Product": f"P-{r['row']}",
                "Amount": r["row"] * 10,
            }
            for r in result["rows"]
        ), ask


def test_bounded_row_scope_intersects_separate_value_predicates(tmp_path):
    wide = _entry(tmp_path, _wide_rows(201), "Wide", "wide.xlsx")
    explicit = select_named_dataset(
        [wide],
        "List Product and Amount for row 3:5 where Amount > 30",
    )
    assert explicit["status"] == "complete"
    assert explicit["predicate"] == {
        "column": "Amount", "operator": ">", "value": 30}
    assert [r["row"] for r in explicit["rows"]] == [4, 5]

    oxford = select_named_dataset(
        [wide],
        "List Product and Amount for rows 3, 4, and 5 where Amount > 30",
    )
    assert oxford["status"] == "complete"
    assert oxford["predicate"] == {
        "column": "Amount", "operator": ">", "value": 30}
    assert [r["row"] for r in oxford["rows"]] == [4, 5]

    scoped = _entry(tmp_path, pd.DataFrame([
        {"Product": "P-20", "Stage": "Open", "__sheet_row": 20},
        {"Product": "P-21", "Stage": "Closed", "__sheet_row": 21},
        {"Product": "P-22", "Stage": "Open", "__sheet_row": 22},
        {"Product": "P-30", "Stage": "Open", "__sheet_row": 30},
    ]), "Scoped", "scoped.xlsx")
    inferred = select_named_dataset(
        [scoped], "List Product for Open rows 20 to 30")
    assert inferred["status"] == "complete"
    assert inferred["predicate"] == {
        "column": "Stage", "operator": "=", "value": "Open"}
    assert [r["row"] for r in inferred["rows"]] == [20, 22, 30]


def test_bounded_row_scope_retains_existing_result_cap(tmp_path):
    entry = _entry(tmp_path, _wide_rows(201), "Wide", "wide.xlsx")
    over = select_named_dataset(
        [entry], "List Product and Amount for rows 2 to 202")
    assert over["status"] == "error"
    assert over["reason"] == "processing_limit"
    assert over["detail"] == "more than 200 rows"

    at_cap = select_named_dataset(
        [entry], "List Product and Amount for rows 2 to 201")
    assert at_cap["status"] == "complete"
    assert at_cap["selected_count"] == 200
    assert [r["row"] for r in at_cap["rows"]] == list(range(2, 202))


def test_ambiguous_mixed_row_ranges_and_lists_require_clarification(tmp_path):
    entry = _entry(tmp_path, _wide_rows(201), "Wide", "wide.xlsx")
    for ask in (
        "List Product and Amount for rows 3-5, 8-10",
        "List Product and Amount for rows 3, 5 to 7",
        "List Product and Amount for rows 3-5 and 7",
        "List Product and Amount for rows 3 to 5, and 8",
        "List Product and Amount for rows 3, 4, and 5-6",
        "List Product and Amount for rows 3, 4, and 5/6",
        "List Product and Amount for rows 3, 4, and 5.5",
        "List Product and Amount for rows 3, 4, and 5a",
    ):
        result = select_named_dataset([entry], ask)
        assert result["status"] == "clarification_required", ask
        assert result["reason"] == "ambiguous_row_scope", ask
        assert result.get("rows") is None, ask
        assert "CLARIFICATION" in result["block"], ask


def test_bounded_row_scope_keeps_exclusion_and_open_ended_safety(tmp_path):
    entry = _entry(tmp_path, _wide_rows(5), "Safety", "safety.xlsx")
    excluded = select_named_dataset(
        [entry],
        "List Product and Amount for rows 3 to 5 except row 4",
    )
    assert excluded["status"] == "clarification_required"
    assert excluded["reason"] == "unsupported_row_exclusion"
    assert excluded.get("rows") is None
    open_ended = select_named_dataset(
        [entry],
        "List Product and Amount for rows 3 to the end",
    )
    assert open_ended["status"] == "clarification_required"
    assert open_ended["reason"] == "unsupported_open_ended_range"
    assert open_ended.get("rows") is None


def test_row_exclusion_requires_clarification_not_excluded_row(tmp_path):
    entry = _entry(tmp_path, _wide_rows(5), "Exclude", "exclude.xlsx")
    result = select_named_dataset(
        [entry], "List Product and Amount for all rows except row 3")
    assert result["status"] == "clarification_required"
    assert result["reason"] == "unsupported_row_exclusion"
    assert "CLARIFICATION" in result["block"]
    assert result.get("rows") is None
    assert "P-3" not in result["block"]


def test_open_ended_row_range_requires_clarification_not_single_row(tmp_path):
    entry = _entry(tmp_path, _wide_rows(5), "OpenEnd", "openend.xlsx")
    result = select_named_dataset(
        [entry], "List Product and Amount from row 3 to the end")
    assert result["status"] == "clarification_required"
    assert result["reason"] == "unsupported_open_ended_range"
    assert "CLARIFICATION" in result["block"]
    assert result.get("rows") is None


def test_explicit_row_resolves_value_condition_against_original_frame(tmp_path):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Product": "P-201", "Amount": 2010, "Stage": "Open",
         "__sheet_row": 201},
        {"Product": "P-202", "Amount": 2020, "Stage": "Closed",
         "__sheet_row": 202},
        {"Product": "P-203", "Amount": 2030, "Stage": "Open",
         "__sheet_row": 203},
    ]), "Status", "status.xlsx")

    closed = select_named_dataset(
        [entry], "List Product and Amount for Open rows in row 202")
    assert closed["status"] == "no_rows"
    assert closed["result"]["selected_count"] == 0
    assert closed["result"]["rows"] == []
    assert closed["result"]["predicate"] == {
        "column": "Stage", "operator": "=", "value": "Open"}
    assert closed["source"]["file_name"] == "status.xlsx"

    opened = select_named_dataset(
        [entry], "List Product and Amount for Open rows in row 201")
    assert opened["status"] == "complete"
    assert opened["predicate"] == {
        "column": "Stage", "operator": "=", "value": "Open"}
    assert [r["row"] for r in opened["rows"]] == [201]


def test_same_row_twice_in_combined_query_and_wording_stays_single_row(
    tmp_path,
):
    entry = _entry(tmp_path, pd.DataFrame([
        {"Product": "P-202", "Amount": 2020, "Price": 202, "Weight": 202,
         "__sheet_row": 202},
        {"Product": "P-203", "Amount": 2030, "Price": 303, "Weight": 303,
         "__sheet_row": 203},
    ]), "Twice", "twice.xlsx")
    ask = (
        "List Product and Amount in twice.xlsx Twice row 202 H202 R202; "
        "user wording: List Product and Amount for row 202"
    )
    result = select_named_dataset([entry], ask)
    assert result["status"] == "complete"
    assert result["predicate"] is None
    assert result["selected_count"] == 1
    assert [r["row"] for r in result["rows"]] == [202]
    assert result["rows"][0]["cells"] == {
        "Product": "P-202", "Amount": 2020}
