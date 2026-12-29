"""Synthetic tests for explicit Category evidence in reviewed formulas."""
import asyncio
import types

import pytest

from core import reviewed_formula_terms as rft

_SOURCE_SHEET = "Machine Quotes"
_SOURCE_FORMULA = "=SUM(B2:B10)"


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
                "cell": f"{_SOURCE_SHEET}!C5",
                "formula": _SOURCE_FORMULA,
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


def _guidance(category):
    return {
        "category": category,
        "cell": "C5",
        "sheet": _SOURCE_SHEET,
        "revision": "version-1",
        "resource_id": "resource-1",
        "formula": _SOURCE_FORMULA,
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
            "guidance": _guidance("Machinery"),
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
            "guidance": _guidance("Machinery"),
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
        assignment_routes,
        "_scoped_run",
        lambda run_id, user: {
            "workspace_id": actor.workspace_id,
            "tenant_id": actor.tenant_id,
        },
    )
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


class _FakeQuery:
    def __init__(self, rows, log, name):
        self._rows = list(rows)
        self._log = log
        self._name = name
        self._filters = []

    def filter(self, *criteria):
        self._filters.extend(criteria)
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        self._log.append((self._name, list(self._filters)))
        return list(self._rows)


class _FakeSession:
    def __init__(self, runs, log):
        self._runs = list(runs)
        self._log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def query(self, model):
        from core import models

        if model is models.AgentRegistry.id or model is models.AgentRegistry:
            return _FakeQuery([("agent-1",)], self._log, "agent")
        if model is models.GoalRun:
            return _FakeQuery(self._runs, self._log, "runs")
        raise AssertionError(f"unexpected query: {model}")


def _source_step(rows, *, step_id="source-step", cell=f"{_SOURCE_SHEET}!C5",
                 formula=_SOURCE_FORMULA, resource_id="resource-1",
                 version="version-1"):
    return {
        "step_id": step_id,
        "inputs": {
            "resource_binding": {
                "resource_id": resource_id,
                "source_version": version,
            },
        },
        "result": {
            "formula_proof": {
                "cell": cell,
                "formula": formula,
                "workbook_revision": version,
            },
            "verification": {
                "status": "verified",
                "resource_id": resource_id,
                "version": version,
            },
            "rows": rows,
        },
    }


def _source_run(step, *, run_id="run-source", workspace_id="ws-1",
                tenant_id="t-1", agent_id="agent-1"):
    return types.SimpleNamespace(
        id=run_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        parameters={
            "task_lifecycle": {
                "assignment": {
                    "provenance": {"agent_id": agent_id},
                    "steps": [step],
                },
            },
        },
    )


def _with_source(lesson, *, task="quote", category="Machinery", unit="kg",
                 run_id="run-source", step_id="source-step",
                 resource_id="resource-1", version="version-1", cell="C5",
                 sheet=_SOURCE_SHEET, formula=_SOURCE_FORMULA):
    lesson["provenance"].update({
        "source_run_id": run_id,
        "source_step_id": step_id,
        "resource_id": resource_id,
        "source_version": version,
        "guidance": {
            "task": task,
            "category": category,
            "unit": unit,
            "cell": cell,
            "sheet": sheet,
            "revision": version,
            "resource_id": resource_id,
            "formula": formula,
        },
    })
    return lesson


def _patch_current_db(monkeypatch, lessons, runs, log):
    from core import database, student_learning_service

    session = _FakeSession(runs, log)
    monkeypatch.setattr(database, "get_db_session", lambda: session)
    monkeypatch.setattr(
        student_learning_service, "get_agent_lessons",
        lambda db, agent_id, **kwargs: lessons,
    )


def _patch_current_fact(monkeypatch, rows, *, quantity=False):
    _patch_verified_step(monkeypatch, _verified_step(rows))
    monkeypatch.setattr(
        rft, "evaluate_guidance",
        lambda *args, **kwargs: "2" if quantity else "12.5")
    if quantity:
        class _Contract:
            def read(self, approval, guidance, value):
                return types.SimpleNamespace(amount="2", unit="case")

        class _FakeContract:
            @staticmethod
            def replenishment_quantity(approval, guidance):
                return _Contract()

        monkeypatch.setattr(rft, "FormulaOutputContract", _FakeContract)
    else:
        monkeypatch.setattr(
            rft, "resolve_accepted_term",
            lambda role, assignment: {
                "role": rft.ROLE_CURRENCY, "value": "USD"},
        )
        monkeypatch.setattr(
            rft, "validate_role_value", lambda role, value: value)


def test_current_freight_rejects_legacy_category_mislabel(monkeypatch):
    target = [{"__sheet_row": 5, "Category": "Machinery"}]
    _patch_current_fact(monkeypatch, target)
    lesson = _with_source(_freight_lesson(), category="Machinery")

    log = []
    _patch_current_db(
        monkeypatch, [lesson],
        [_source_run(_source_step(
            [{"__sheet_row": 5, "Category": "Parts"}]))],
        log,
    )
    assert rft.current_reviewed_freight(
        _base_assignment("Machinery")) is None
    assert [name for name, _ in log] == ["runs"]

    _patch_current_db(
        monkeypatch, [lesson],
        [_source_run(_source_step(
            [{"__sheet_row": 5, "Category": " Machinery "}]))],
        [],
    )
    fact = rft.current_reviewed_freight(_base_assignment("Machinery"))
    assert fact is not None and fact["value"] == "12.5"

    _patch_current_db(
        monkeypatch, [lesson],
        [_source_run(_source_step([{"__sheet_row": 5}]))],
        [],
    )
    fact = rft.current_reviewed_freight(_base_assignment("Machinery"))
    assert fact is not None and fact["value"] == "12.5"


def test_current_quantity_rejects_legacy_category_mislabel(monkeypatch):
    target = [{"__sheet_row": 5, "Category": "Machinery"}]
    _patch_current_fact(monkeypatch, target, quantity=True)
    lesson = _with_source(_quantity_lesson(), category="Machinery")

    log = []
    _patch_current_db(
        monkeypatch, [lesson],
        [_source_run(_source_step(
            [{"__sheet_row": 5, "Category": "Parts"}]))],
        log,
    )
    assert rft.current_reviewed_quantity(
        _base_assignment("Machinery")) is None
    assert [name for name, _ in log] == ["runs"]

    _patch_current_db(
        monkeypatch, [lesson],
        [_source_run(_source_step(
            [{"__sheet_row": 5, "Category": "Machinery"}]))],
        [],
    )
    fact = rft.current_reviewed_quantity(_base_assignment("Machinery"))
    assert fact is not None and fact["value"] == "2"

    _patch_current_db(
        monkeypatch, [lesson],
        [_source_run(_source_step([{"__sheet_row": 5}]))],
        [],
    )
    fact = rft.current_reviewed_quantity(_base_assignment("Machinery"))
    assert fact is not None and fact["value"] == "2"


def test_current_source_evidence_validation_and_batching():
    assignment = _base_assignment("Machinery")
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    step = _source_step(rows)
    run = _source_run(step)
    lesson = _with_source(_freight_lesson(), category="Machinery")

    log = []
    checked = rft._source_checked_lessons(
        _FakeSession([run], log), assignment, [lesson],
        role=rft.ROLE_FREIGHT_AMOUNT)
    assert checked == [lesson]

    invalid_runs = [
        [],
        [_source_run(step, workspace_id="other-ws")],
        [_source_run(step, tenant_id="other-tenant")],
        [_source_run(step, agent_id="other-agent")],
        [_source_run(_source_step(rows, step_id="other-step"))],
        [_source_run(_source_step(rows, resource_id="other-resource"))],
        [_source_run(_source_step(rows, version="other-version"))],
        [_source_run(_source_step(rows, cell=f"{_SOURCE_SHEET}!D5"))],
    ]
    for runs in invalid_runs:
        assert rft._source_checked_lessons(
            _FakeSession(runs, []), assignment, [lesson],
            role=rft.ROLE_FREIGHT_AMOUNT) == []

    bad_cell = _with_source(_freight_lesson(), cell="D5")
    assert rft._source_checked_lessons(
        _FakeSession([run], []), assignment, [bad_cell],
        role=rft.ROLE_FREIGHT_AMOUNT) == []

    missing_evidence = _freight_lesson()
    assert rft._source_checked_lessons(
        _FakeSession([run], []), assignment, [missing_evidence],
        role=rft.ROLE_FREIGHT_AMOUNT) == []

    unrelated = _with_source(
        _freight_lesson(), run_id="run-other", category="Machinery")
    unrelated["provenance"]["output_role"] = rft.ROLE_REPLENISHMENT_QUANTITY
    edited = _with_source(_freight_lesson(), category="Machinery")
    edited["edited_at"] = "2026-01-01"
    log = []
    checked = rft._source_checked_lessons(
        _FakeSession([run], log), assignment,
        [lesson, _with_source(_freight_lesson(), category="Machinery"),
         unrelated, edited],
        role=rft.ROLE_FREIGHT_AMOUNT)
    assert len(checked) == 2
    assert [name for name, _ in log] == ["runs"]
    source_scope = log[0][1]
    assert any(
        "workspace_id" in str(criteria) for criteria in source_scope)
    assert any("tenant_id" in str(criteria) for criteria in source_scope)


def test_current_source_evidence_requires_real_guidance_schema():
    assignment = _base_assignment("Machinery")
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    run = _source_run(_source_step(rows))
    lesson = _with_source(_freight_lesson(), category="Machinery")

    def checked(candidate):
        return rft._source_checked_lessons(
            _FakeSession([run], []), assignment, [candidate],
            role=rft.ROLE_FREIGHT_AMOUNT)

    assert checked(lesson) == [lesson]

    measured = _with_source(_freight_lesson(), category="Machinery")
    measured["provenance"]["guidance"]["measurement_cell"] = "P12"
    assert checked(measured) == [measured]

    for field, value in (
        ("cell", "P12"), ("cell", None), ("sheet", "Other Sheet"),
        ("sheet", ""), ("revision", "other-version"),
        ("resource_id", "other-resource"), ("formula", "=SUM(C1:C9)"),
        ("formula", None),
    ):
        mutated = _with_source(_freight_lesson(), category="Machinery")
        mutated["provenance"]["guidance"][field] = value
        assert checked(mutated) == []

    old_schema = _with_source(_freight_lesson(), category="Machinery")
    old_schema["provenance"]["guidance"] = {"measurement_cell": "C5"}
    assert checked(old_schema) == []

    quoted = _with_source(_freight_lesson(), category="Machinery")
    quoted["provenance"]["guidance"]["sheet"] = f"'{_SOURCE_SHEET}'"
    assert checked(quoted) == [quoted]


def test_current_source_evidence_rejects_missing_or_unverified_proof():
    assignment = _base_assignment("Machinery")
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    lesson = _with_source(_freight_lesson(), category="Machinery")

    def checked(step):
        return rft._source_checked_lessons(
            _FakeSession([_source_run(step)], []), assignment, [lesson],
            role=rft.ROLE_FREIGHT_AMOUNT)

    no_revision = _source_step(rows)
    del no_revision["result"]["formula_proof"]["workbook_revision"]
    assert checked(no_revision) == []

    no_formula = _source_step(rows)
    del no_formula["result"]["formula_proof"]["formula"]
    assert checked(no_formula) == []

    no_verification = _source_step(rows)
    del no_verification["result"]["verification"]
    assert checked(no_verification) == []

    for verification in (
        None, "verified",
        {"status": "failed", "resource_id": "resource-1",
         "version": "version-1"},
        {"status": "verified", "resource_id": "other",
         "version": "version-1"},
        {"status": "verified", "resource_id": "resource-1",
         "version": "other"},
    ):
        step = _source_step(rows)
        step["result"]["verification"] = verification
        assert checked(step) == []

    non_mapping = types.SimpleNamespace(
        __sheet_row=5, Category="Machinery")
    row_step = _source_step([non_mapping])
    row_step["result"]["row_numbers"] = [5]
    assert checked(row_step) == []

    for bad_rows in ([], rows * 2, None):
        step = _source_step(rows)
        step["result"]["rows"] = bad_rows
        assert checked(step) == []

    fallback = _source_step([{"Category": "Machinery"}])
    fallback["result"]["row_numbers"] = [5]
    assert checked(fallback) == [lesson]


def test_current_source_evidence_uses_only_string_run_ids_and_batches():
    assignment = _base_assignment("Machinery")
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    step = _source_step(rows)

    for bad in (7, None, "", "   ", ["run-source"], {"id": "run-source"}):
        candidate = _with_source(_freight_lesson(), category="Machinery")
        candidate["provenance"]["source_run_id"] = bad
        log = []
        run = _source_run(
            step, run_id=bad if isinstance(bad, str) else str(bad))
        assert rft._source_checked_lessons(
            _FakeSession([run], log), assignment, [candidate],
            role=rft.ROLE_FREIGHT_AMOUNT) == []
        assert log == []

    numeric = _with_source(_freight_lesson(), category="Machinery")
    numeric["provenance"]["source_run_id"] = 123
    assert not rft._valid_source_evidence(
        _source_run(step, run_id=123), assignment, numeric["provenance"])

    lessons = [
        _with_source(_freight_lesson(), category="Machinery", run_id="run-a"),
        _with_source(_freight_lesson(), category="Machinery", run_id="run-b"),
        _with_source(_freight_lesson(), category="Machinery", run_id="run-a"),
    ]
    log = []
    runs = [
        _source_run(step, run_id="run-a"),
        _source_run(step, run_id="run-b"),
    ]
    checked = rft._source_checked_lessons(
        _FakeSession(runs, log), assignment, lessons,
        role=rft.ROLE_FREIGHT_AMOUNT)
    assert checked == lessons
    assert [name for name, _ in log] == ["runs"]


def _column_lesson(**kwargs):
    lesson_id = kwargs.pop("lesson_id", "lesson-freight")
    revision = kwargs.pop("revision", 2)
    lesson = _with_source(_freight_lesson(), **kwargs)
    lesson["id"] = lesson_id
    lesson["revision"] = revision
    return lesson


def _launch_source(**overrides):
    source = {
        "resource_id": "resource-1",
        "source_version": "version-1",
        "sheet": _SOURCE_SHEET,
    }
    source.update(overrides)
    return source


def _journal_db(monkeypatch, lessons, runs, log=None):
    from core import student_learning_service

    monkeypatch.setattr(
        student_learning_service, "get_agent_lessons",
        lambda db, agent_id, **kwargs: lessons,
    )
    return _FakeSession(runs, [] if log is None else log)


def test_approved_freight_column_uses_original_receipt_without_current_proof(
    monkeypatch,
):
    rows = [{"__sheet_row": 5, "Category": " Machinery "}]
    lesson = _column_lesson(sheet="'Machine Quotes'", cell="$C$5")
    log = []
    db = _journal_db(
        monkeypatch, [lesson], [_source_run(_source_step(rows))], log)
    monkeypatch.setattr(
        rft, "_verified_receipts",
        lambda assignment: pytest.fail("must not read current proof receipts"),
    )
    monkeypatch.setattr(
        rft, "assignment_projection",
        lambda assignment: pytest.fail("must not project launch steps"),
    )
    monkeypatch.setattr(
        rft, "evaluate_guidance",
        lambda *args, **kwargs: pytest.fail("must not read an amount"),
    )

    assignment = _base_assignment("machinery")
    assert "steps" not in assignment
    columns = ["Machine", "Notes", "Freight  Total", "Unit Price"]
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db,
    ) == "Freight  Total"
    assert [name for name, _ in log] == ["runs"]


def test_approved_freight_column_keeps_positions_with_unrelated_bad_columns(
    monkeypatch,
):
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    lesson = _column_lesson()
    db = _journal_db(monkeypatch, [lesson], [_source_run(_source_step(rows))])
    assignment = _base_assignment("Machinery")

    columns = [
        "", "__sheet_row", "Freight  Total", "Notes", "Notes",
        " Freight  Total",
    ]
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db,
    ) == "Freight  Total"

    columns = ["Notes", "notes", "Freight Total", "   "]
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db,
    ) == "Freight Total"


def test_approved_freight_column_requires_prelaunch_scope_and_identity(
    monkeypatch,
):
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    lesson = _column_lesson()
    db = _journal_db(monkeypatch, [lesson], [_source_run(_source_step(rows))])
    source = _launch_source()
    columns = ["Machine", "Notes", "Freight Total"]
    assert rft.approved_freight_column(
        _base_assignment("Machinery"), source, columns, db=db,
    ) == "Freight Total"

    for field, value in (
        ("task", "replenish"),
        ("task", ""),
        ("category", "Parts"),
        ("category", "  "),
        ("unit", ""),
        ("unit", "lb"),
    ):
        wrong = _base_assignment("Machinery")
        wrong["provenance"]["formula_scope"][field] = value
        assert rft.approved_freight_column(
            wrong, source, columns, db=db) is None

    for field, value in (
        ("workspace_id", "other-ws"),
        ("tenant_id", "other-tenant"),
    ):
        wrong = _base_assignment("Machinery")
        wrong[field] = value
        assert rft.approved_freight_column(
            wrong, source, columns, db=db) is None

    wrong = _base_assignment("Machinery")
    wrong["provenance"]["agent_id"] = "other-agent"
    assert rft.approved_freight_column(
        wrong, source, columns, db=db) is None

    missing_scope = _base_assignment("Machinery")
    del missing_scope["provenance"]["formula_scope"]
    assert rft.approved_freight_column(
        missing_scope, source, columns, db=db) is None
    assert rft.approved_freight_column(
        None, source, columns, db=db) is None


def test_approved_freight_column_requires_guidance_scope_and_selected_source(
    monkeypatch,
):
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    assignment = _base_assignment("Machinery")
    columns = ["Machine", "Notes", "Freight Total"]
    db = _journal_db(monkeypatch, [_column_lesson()], [
        _source_run(_source_step(rows))])
    assert rft.approved_freight_column(
        assignment, _launch_source(sheet=f"'{_SOURCE_SHEET}'"), columns, db=db,
    ) == "Freight Total"

    for task in ("replenish", "", None):
        lesson = _column_lesson(task=task)
        db = _journal_db(monkeypatch, [lesson], [
            _source_run(_source_step(rows))])
        assert rft.approved_freight_column(
            assignment, _launch_source(), columns, db=db) is None

    missing_task = _column_lesson()
    del missing_task["provenance"]["guidance"]["task"]
    db = _journal_db(monkeypatch, [missing_task], [
        _source_run(_source_step(rows))])
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db) is None

    parts_rows = [{"__sheet_row": 5, "Category": "Parts"}]
    parts_lesson = _column_lesson(category="Parts")
    db = _journal_db(monkeypatch, [parts_lesson], [
        _source_run(_source_step(parts_rows))])
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db) is None

    categoryless_lesson = _column_lesson(category=None)
    db = _journal_db(monkeypatch, [categoryless_lesson], [
        _source_run(_source_step([{"__sheet_row": 5}]))])
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db) is None

    for unit in ("lb", "", None):
        lesson = _column_lesson(unit=unit)
        db = _journal_db(monkeypatch, [lesson], [
            _source_run(_source_step(rows))])
        assert rft.approved_freight_column(
            assignment, _launch_source(), columns, db=db) is None

    missing_unit = _column_lesson()
    del missing_unit["provenance"]["guidance"]["unit"]
    db = _journal_db(monkeypatch, [missing_unit], [
        _source_run(_source_step(rows))])
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db) is None

    lesson = _column_lesson()
    run = _source_run(_source_step(rows))
    for stale in (
        {"resource_id": "resource-2"},
        {"source_version": "version-2"},
        {"sheet": "Other Sheet"},
    ):
        db = _journal_db(monkeypatch, [lesson], [run])
        assert rft.approved_freight_column(
            assignment, _launch_source(**stale), columns, db=db) is None


def test_approved_freight_column_rejects_stale_or_malformed_original_receipt(
    monkeypatch,
):
    assignment = _base_assignment("Machinery")
    source = _launch_source()
    columns = ["Machine", "Notes", "Freight Total"]
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    lesson = _column_lesson()

    stale_rows = [{"__sheet_row": 5, "Category": "Parts"}]
    db = _journal_db(monkeypatch, [lesson], [
        _source_run(_source_step(stale_rows))])
    assert rft.approved_freight_column(
        assignment, source, columns, db=db) is None

    for mutate_step in (
        lambda step: step["result"]["formula_proof"].pop("workbook_revision"),
        lambda step: step["result"].pop("verification"),
        lambda step: step["result"]["verification"].update(status="failed"),
    ):
        bad_step = _source_step(rows)
        mutate_step(bad_step)
        db = _journal_db(monkeypatch, [lesson], [_source_run(bad_step)])
        assert rft.approved_freight_column(
            assignment, source, columns, db=db) is None

    for field, value in (
        ("cell", "D5"),
        ("sheet", "Other Sheet"),
        ("revision", "version-2"),
        ("resource_id", "resource-2"),
        ("formula", "=SUM(C1:C9)"),
    ):
        bad_lesson = _column_lesson()
        bad_lesson["provenance"]["guidance"][field] = value
        db = _journal_db(monkeypatch, [bad_lesson], [
            _source_run(_source_step(rows))])
        assert rft.approved_freight_column(
            assignment, source, columns, db=db) is None

    no_guidance = _column_lesson()
    del no_guidance["provenance"]["guidance"]
    db = _journal_db(monkeypatch, [no_guidance], [
        _source_run(_source_step(rows))])
    assert rft.approved_freight_column(
        assignment, source, columns, db=db) is None

    db = _journal_db(monkeypatch, [lesson], [])
    assert rft.approved_freight_column(
        assignment, source, columns, db=db) is None


def test_approved_freight_column_requires_single_approval_and_unique_header(
    monkeypatch,
):
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    assignment = _base_assignment("Machinery")
    valid = _column_lesson()
    duplicate = _column_lesson(lesson_id="lesson-duplicate")
    db = _journal_db(monkeypatch, [valid, duplicate], [
        _source_run(_source_step(rows))])
    assert rft.approved_freight_column(
        assignment, _launch_source(),
        ["Machine", "Notes", "Freight Total", "Insurance"], db=db) is None

    unrelated = _column_lesson(lesson_id="lesson-parts", category="Parts")
    db = _journal_db(monkeypatch, [valid, unrelated], [
        _source_run(_source_step(rows))])
    assert rft.approved_freight_column(
        assignment, _launch_source(),
        ["Machine", "Notes", "Freight Total"], db=db,
    ) == "Freight Total"

    step_c = _source_step(rows)
    run_c = _source_run(step_c, run_id="run-c")
    step_d = _source_step(
        rows, step_id="source-step-d", cell=f"{_SOURCE_SHEET}!D5")
    run_d = _source_run(step_d, run_id="run-d")
    lesson_c = _column_lesson(
        lesson_id="lesson-c", run_id="run-c", step_id="source-step",
        cell="C5")
    lesson_d = _column_lesson(
        lesson_id="lesson-d", run_id="run-d", step_id="source-step-d",
        cell="D5")
    db = _journal_db(monkeypatch, [lesson_c, lesson_d], [run_c, run_d])
    assert rft.approved_freight_column(
        assignment, _launch_source(),
        ["Machine", "Notes", "Freight Total", "Insurance"], db=db) is None

    for columns in (
        ["Machine", "Notes", "Freight Total", "Freight  Total"],
        ["Machine", "Notes", "Freight Total", "freight total"],
        ["Freight Total", "Notes", "Freight Total"],
    ):
        db = _journal_db(monkeypatch, [valid], [
            _source_run(_source_step(rows))])
        assert rft.approved_freight_column(
            assignment, _launch_source(), columns, db=db) is None


def test_approved_freight_column_rejects_malformed_source_and_sheet_inputs(
    monkeypatch,
):
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    assignment = _base_assignment("Machinery")
    lesson = _column_lesson()
    run = _source_run(_source_step(rows))
    db = _journal_db(monkeypatch, [lesson], [run])
    columns = ["Machine", "Notes", "Freight Total"]

    for bad_source in (
        None,
        "Machine Quotes",
        {},
        {"resource_id": "resource-1", "source_version": "version-1"},
        {"resource_id": "resource-1", "source_version": "version-1",
         "sheet": ""},
        {"resource_id": " ", "source_version": "version-1",
         "sheet": _SOURCE_SHEET},
        {"resource_id": "resource-1", "source_version": 7,
         "sheet": _SOURCE_SHEET},
        {"resource_id": "resource-1", "source_version": "version-1",
         "sheet": None},
    ):
        assert rft.approved_freight_column(
            assignment, bad_source, columns, db=db) is None

    for bad_columns in (
        None,
        "Machine Notes Freight Total",
        {},
        [],
        ["Machine", "Notes"],
        ["Machine", "Notes", None],
        ["Machine", "Notes", ""],
        ["Machine", "Notes", "   "],
        ["Machine", "Notes", " Freight Total"],
        ["Machine", "Notes", 7],
        ["Machine", "Notes", "Freight\nTotal"],
        ["Machine", "Notes", "__sheet_row"],
    ):
        assert rft.approved_freight_column(
            assignment, _launch_source(), bad_columns, db=db) is None

    step_d = _source_step(rows, cell=f"{_SOURCE_SHEET}!D5")
    lesson_d = _column_lesson(cell="D5")
    db = _journal_db(monkeypatch, [lesson_d], [_source_run(step_d)])
    assert rft.approved_freight_column(
        assignment, _launch_source(),
        ["Machine", "Notes", "Freight Total"], db=db) is None


def test_approved_freight_column_reuses_copied_equivalent_approvals(monkeypatch):
    rows = [{"__sheet_row": 5, "Category": "Machinery"}]
    first_formula = "=SUM($E$2*B5)"
    second_formula = "=SUM($E$2*B7)"
    first = _column_lesson(formula=first_formula)
    second = _column_lesson(
        lesson_id="second", run_id="run-second", cell="C7",
        formula=second_formula)
    for lesson in (first, second):
        lesson["provenance"]["freight_status"] = "estimate"
        lesson["provenance"]["guidance"].update(
            maximum="500", measurement_column="B",
            fixed_reference_values={"E2": "0.60"},
        )
    runs = [
        _source_run(_source_step(rows, formula=first_formula)),
        _source_run(_source_step(
            [{"__sheet_row": 7, "Category": "Machinery"}],
            cell=f"{_SOURCE_SHEET}!C7", formula=second_formula),
            run_id="run-second"),
    ]
    assignment = _base_assignment("Machinery")
    columns = ["Machine", "Weight", "Freight Total"]
    db = _journal_db(monkeypatch, [first, second], runs)
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db) == "Freight Total"

    second["provenance"]["guidance"]["maximum"] = "400"
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db) is None

    second["provenance"]["guidance"]["maximum"] = "500"
    second["provenance"].pop("freight_status")
    assert rft.approved_freight_column(
        assignment, _launch_source(), columns, db=db) is None


def test_reviewed_freight_reuses_copied_approvals_with_a_real_receipt(monkeypatch):
    proof_step = _verified_step([{"__sheet_row": 9, "Category": "Machinery"}])
    proof_step["result"]["formula_proof"].update(
        cell=f"{_SOURCE_SHEET}!C9",
        formula="=SUM($E$2*B9)",
        computation="99",
        dependencies=[
            {"sheet": _SOURCE_SHEET, "cell": "B9", "role": "input", "value": "165"},
            {"sheet": _SOURCE_SHEET, "cell": "E2", "role": "reference", "value": "0.60"},
        ],
    )
    _patch_verified_step(monkeypatch, proof_step)
    monkeypatch.setattr(
        rft, "resolve_accepted_term",
        lambda role, assignment: {"role": rft.ROLE_CURRENCY, "value": "USD"},
    )
    first = _column_lesson(formula="=SUM($E$2*B5)")
    second = _column_lesson(
        lesson_id="second", cell="C7", formula="=SUM($E$2*B7)")
    for lesson in (first, second):
        lesson["provenance"]["freight_status"] = "estimate"
        lesson["provenance"]["guidance"].update(
            maximum="500", measurement_column="B",
            fixed_reference_values={"E2": "0.60"},
        )
    assignment = _base_assignment("Machinery")
    fact = rft.reviewed_freight_fact(assignment, [second, first])
    assert fact["value"] == "99"
    assert fact["source_refs"][0]["id"] in {first["id"], second["id"]}
    assert fact["source_refs"][0]["sha256"] == "proof-sha"

    first["provenance"]["guidance"]["maximum"] = "400"
    assert rft.reviewed_freight_fact(assignment, [second, first]) is None
