"""Synthetic tests for explicit Category evidence in reviewed formulas."""
import asyncio
import types

import pytest

from core import reviewed_formula_terms as rft


def test_category_helper_requires_explicit_matching_text():
    assert rft.formula_category_conflict({"Amount": 12}, "Freight") is None
    assert rft.formula_category_conflict(
        {"Category": "  Ocean   FREIGHT "}, "ocean freight") is None
    assert rft.formula_category_conflict(
        [{"Category": "Freight"}, {"category": " freight "}], "FREIGHT") is None

    mismatch = rft.formula_category_conflict(
        {"Category": "Expense"}, "Freight")
    assert mismatch and "Expense" in mismatch and "Freight" in mismatch
    for blank in ("", "   ", None, 7, ["Freight"]):
        assert rft.formula_category_conflict(
            {"Category": blank}, "Freight") is not None


def test_category_helper_rejects_inconsistent_or_ambiguous_evidence():
    assert rft.formula_category_conflict(
        {"Category": "Freight", "category": "Expense"}, "Freight") is not None
    assert rft.formula_category_conflict(
        [{"Category": "Freight"}, {"Category": "Expense"}],
        "Freight") is not None


def test_category_helper_accepts_numbered_duplicates_with_same_row_base():
    assert rft.formula_category_conflict(
        {"Category": "Freight", "Category_2": " freight ", "Category_3": "FREIGHT"},
        "freight",
    ) is None
    assert rft.formula_category_conflict(
        {"Category_2": "Freight", "Category": "Freight", "Category_10": "Freight"},
        "Freight",
    ) is None
    assert rft.formula_category_conflict(
        {" category ": "Freight", "category_2": "FREIGHT"}, " freight "
    ) is None


def test_category_helper_rejects_blank_or_differing_numbered_duplicates():
    for row in (
        {"Category": "Freight", "Category_2": "Expense"},
        {"Category": "Freight", "Category_2": "Freight", "Category_3": "Expense"},
        {"Category_2": "Expense", "Category": "Freight"},
        {"Category": "Freight", "Category_2": "  "},
        {"Category": "Freight", "Category_2": None},
        {"Category": "Freight", "Category_10": 7},
        {"Category": "", "Category_2": "Freight"},
    ):
        assert rft.formula_category_conflict(row, "Freight") is not None


def test_category_helper_keeps_unrelated_similar_headers_unrelated():
    assert rft.formula_category_conflict(
        {"Product Category": "Expense", "Category_1": "Other",
         "Category_0": "Zero", "Category_02": "Padded",
         "Category_2_extra": "Suffix"},
        "Freight",
    ) is None
    assert rft.formula_category_conflict(
        {"Category_2": "Expense", "Category_3": "", "Category_10": None},
        "Freight",
    ) is None
    assert rft.formula_category_conflict(
        [{"Category_2": "Expense"}, {"Category": "Freight"}], "Freight"
    ) is None
    assert rft.formula_category_conflict(
        [{"Category": "Freight"}, {"Category_2": "Expense"}], "Freight"
    ) is None


def test_category_error_messages_bound_workbook_evidence():
    long_value = "Expense-" + "x" * 5000
    long_proposed = "Freight-" + "y" * 5000
    conflict = rft.formula_category_conflict(
        {"Category": long_value, "Category_2": long_value + "-different"},
        long_proposed,
    )
    assert conflict is not None
    assert len(conflict) < 500
    assert "x" * 100 not in conflict
    assert "y" * 100 not in conflict

    mismatch = rft.formula_category_conflict(
        {"Category": long_value}, long_proposed)
    assert mismatch is not None
    assert len(mismatch) < 500
    assert "x" * 100 not in mismatch
    assert "y" * 100 not in mismatch

    many_rows = [
        {"Category": f"Value-{index}-" + "z" * 2000}
        for index in range(40)
    ]
    message = rft.formula_category_conflict(many_rows, "Freight")
    assert message is not None
    assert len(message) < 500
    assert "z" * 100 not in message
    assert "Value-39" not in message


def _base_assignment(category):
    return {
        "workspace_id": "ws-1",
        "tenant_id": "t-1",
        "provenance": {
            "agent_id": "agent-1",
            "formula_scope": {
                "task": "quote",
                "category": category,
                "unit": "kg",
            },
        },
    }


def _patch_verified_step(monkeypatch, step):
    visible = {"step_id": "step-1", "formula_proof": True}
    monkeypatch.setattr(
        rft, "assignment_projection",
        lambda assignment: {"steps": [visible]})
    monkeypatch.setattr(
        rft, "step_by_id",
        lambda assignment, step_id: step if step_id == "step-1" else None)
    monkeypatch.setattr(rft, "canonical_sha256", lambda value: "proof-sha")


def _verified_step(rows):
    return {
        "step_id": "step-1",
        "inputs": {
            "resource_binding": {
                "resource_id": "resource-1",
                "source_version": "version-1",
            },
        },
        "result": {
            "formula_proof": {
                "cell": "Sheet1!C5",
                "workbook_revision": "version-1",
            },
            "verification": {
                "status": "verified",
                "resource_id": "resource-1",
                "version": "version-1",
            },
            "rows": rows,
        },
    }


def _freight_lesson():
    return {
        "id": "lesson-freight",
        "revision": 2,
        "source": "teacher",
        "teacher_agent_id": "human_supervisor",
        "provenance": {
            "kind": rft.REVIEWED_FORMULA,
            "output_role": rft.ROLE_FREIGHT_AMOUNT,
            "output_currency": "USD",
            "agent_id": "agent-1",
            "workspace_id": "ws-1",
            "tenant_id": "t-1",
            "guidance": {},
        },
    }


def _quantity_lesson():
    return {
        "id": "lesson-quantity",
        "revision": 3,
        "source": "teacher",
        "teacher_agent_id": "human_supervisor",
        "provenance": {
            "kind": rft.REVIEWED_FORMULA,
            "output_role": rft.ROLE_REPLENISHMENT_QUANTITY,
            "resource_id": "resource-1",
            "source_version": "version-1",
            "agent_id": "agent-1",
            "workspace_id": "ws-1",
            "tenant_id": "t-1",
            "guidance": {},
        },
    }


def test_reviewed_freight_withholds_on_category_conflict(monkeypatch):
    _patch_verified_step(monkeypatch, _verified_step([
        {"__sheet_row": 5, "Category": "  Ocean   FREIGHT "},
    ]))
    monkeypatch.setattr(
        rft, "resolve_accepted_term",
        lambda role, assignment: {
            "role": rft.ROLE_CURRENCY, "value": "USD"})
    monkeypatch.setattr(rft, "validate_role_value", lambda role, value: value)
    monkeypatch.setattr(
        rft, "evaluate_guidance", lambda *args, **kwargs: "12.5")

    matching = _base_assignment("ocean freight")
    fact = rft.reviewed_freight_fact(matching, [_freight_lesson()])
    assert fact is not None and fact["value"] == "12.5"

    _patch_verified_step(monkeypatch, _verified_step([
        {"__sheet_row": 5, "Category": "Expense"},
    ]))
    assert rft.reviewed_freight_fact(matching, [_freight_lesson()]) is None

    _patch_verified_step(monkeypatch, _verified_step([
        {"__sheet_row": 5, "Category": "Freight", "category": "Expense"},
    ]))
    assert rft.reviewed_freight_fact(
        _base_assignment("Freight"), [_freight_lesson()]) is None

    _patch_verified_step(monkeypatch, _verified_step([{"__sheet_row": 5}]))
    assert rft.reviewed_freight_fact(
        matching, [_freight_lesson()]) is not None


def test_reviewed_quantity_withholds_on_category_conflict(monkeypatch):
    class _Contract:
        def read(self, approval, guidance, value):
            return types.SimpleNamespace(amount="2", unit="case")

    class _FakeContract:
        @staticmethod
        def replenishment_quantity(approval, guidance):
            return _Contract()

    monkeypatch.setattr(rft, "FormulaOutputContract", _FakeContract)
    monkeypatch.setattr(rft, "evaluate_guidance", lambda *args, **kwargs: "2")

    _patch_verified_step(monkeypatch, _verified_step([
        {"__sheet_row": 5, "Category": "  Replenish   CASES "},
    ]))
    matching = _base_assignment("replenish cases")
    fact = rft.reviewed_quantity_fact(matching, [_quantity_lesson()])
    assert fact is not None and fact["value"] == "2"

    _patch_verified_step(monkeypatch, _verified_step([
        {"__sheet_row": 5, "Category": "Expense"},
    ]))
    assert rft.reviewed_quantity_fact(matching, [_quantity_lesson()]) is None

    _patch_verified_step(monkeypatch, _verified_step([
        {"__sheet_row": 5, "Category": "Replenish cases",
         "category": "Expense"},
    ]))
    assert rft.reviewed_quantity_fact(
        matching, [_quantity_lesson()]) is None

    _patch_verified_step(monkeypatch, _verified_step([{"__sheet_row": 5}]))
    assert rft.reviewed_quantity_fact(
        matching, [_quantity_lesson()]) is not None


def test_approval_refuses_category_conflict_before_writing(monkeypatch):
    from fastapi import HTTPException
    import core.assignment_plan as assignment_plan
    import core.audit_access as audit_access
    import core.student_learning_service as learning_service
    from api import assignment_routes

    step = {
        "step_id": "step-1",
        "inputs": {
            "resource_binding": {
                "resource_id": "resource-1",
                "source_version": "version-1",
            },
        },
        "result": {
            "formula_proof": {
                "cell": "Sheet1!C5",
                "workbook_revision": "version-1",
            },
            "rows": [{"__sheet_row": 5, "Category": "Expense"}],
        },
    }
    visible = {"step_id": "step-1", "formula_proof": {"cell": "Sheet1!C5"}}
    projection_marker = object()
    record = {
        "task_version": 7,
        "assignment": {
            "status": "running",
            "steps": [step],
            "provenance": {"agent_id": "agent-1"},
        },
    }

    class _Lifecycle:
        def get_task(self, run_id):
            return record

    fake_executor = types.SimpleNamespace(lifecycle=_Lifecycle())
    actor = types.SimpleNamespace(
        id="actor-1", workspace_id="ws-1", tenant_id="t-1")

    monkeypatch.setattr(
        assignment_routes, "_scoped_run", lambda run_id, user: {})
    monkeypatch.setattr(
        assignment_routes, "_executor", lambda run: fake_executor)
    monkeypatch.setattr(
        assignment_routes, "user_meets_role", lambda user, role: True)
    monkeypatch.setattr(
        audit_access, "authoritative_actor", lambda db, user: actor)
    monkeypatch.setattr(
        assignment_plan, "assignment_projection",
        lambda assignment: projection_marker)
    monkeypatch.setattr(
        assignment_plan, "step_by_id",
        lambda assignment, step_id: (
            visible if assignment is projection_marker else step))
    writes = []
    monkeypatch.setattr(
        learning_service, "deliver_teacher_lesson",
        lambda *args, **kwargs: writes.append((args, kwargs)))

    body = assignment_routes.AssignmentFormulaGuidance(
        source_step_id="step-1",
        task="quote",
        category="Freight",
        measurement_cell="C5",
        unit="kg",
        output_currency="USD",
        output_role="freight_amount",
        maximum="1000",
        expected_task_version=7,
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(assignment_routes.approve_formula_guidance(
            "run-1", body, current_user=object(), db=object()))
    assert exc.value.status_code == 409
    assert "Expense" in str(exc.value.detail)
    assert "Freight" in str(exc.value.detail)
    assert writes == []
