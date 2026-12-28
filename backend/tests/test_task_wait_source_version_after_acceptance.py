"""G2: a source changed after acceptance must not certify a stale value.

The invoice source is accepted/read while the task waits for the receiving
fact. The invoice file then changes on disk before the receiving answer lets
dependent reconciliation run. The current authorized version must either be
refused/re-resolved, or the result must use the new value; the old accepted
value must not silently certify the dependent artifact.

Public assignment routes, compiler/executor, lifecycle and scratch records are
real. Discovery/adaptation choices and auth use the existing controlled
fixtures. No provider, browser or live account action occurs.
"""
from __future__ import annotations

import asyncio
import hashlib
import json

import core.assignment_executor as assignment_executor_module
from core.assignment_executor import AssignmentExecutor
from core.assignment_plan import new_step
from tests.test_assignment_routes import route_env  # noqa: F401
from tests.test_task_wait_two_fact_events import (
    PO,
    _applied_artifacts,
    _fixtures,
    _install_transport,
    _questions,
    _reconciliations,
    _start,
)


def _invoice(quantity: str, unit_price: str, freight: str) -> dict:
    return {
        "po_id": PO,
        "invoice_id": "INV-TWO-1",
        "quantity": quantity,
        "unit_price": unit_price,
        "freight": freight,
        "currency": "USD",
    }


def test_source_change_after_acceptance_is_revalidated_before_consumption(
        route_env, tmp_path, monkeypatch):
    monkeypatch.setenv(
        "ATOM_ASSIGNMENT_OUTPUT_DIR", str(tmp_path / "artifacts"))
    po, invoice, receiving = _fixtures(tmp_path)
    _install_transport(monkeypatch)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]

    run_id = _start(client, po)
    first = _questions(lifecycle, run_id)
    assert len(first) == 1, first

    accepted = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(invoice)},
              "reason": "authorized invoice accepted before receiving"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["resolved_question_ids"] == [
        first[0]["question_id"]], accepted.json()

    # The accepted/read invoice changes before dependent consumption.
    invoice.write_text(json.dumps(_invoice("3", "50.00", "10.00")))

    second = _questions(lifecycle, run_id)
    assert len(second) == 1, second
    assert second[0]["inputs"]["missing"] == ["receiving"]

    answered = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(receiving)},
              "reason": "authorized receiving record"})
    assert answered.status_code == 200, answered.text

    final = lifecycle.get_assignment(run_id)
    reconciliations = _reconciliations(final)
    stale = [
        step for step in reconciliations
        if str((step.get("result") or {}).get("value") or "") == "130.00"]
    assert not stale, (
        "a changed source certified the old accepted value",
        final["status"], reconciliations)
    if final["status"] == "completed":
        assert reconciliations, (
            "completion must be backed by a reconciliation", final)
        assert str(reconciliations[0]["result"]["value"]) == "160.00", (
            "completion must use the current source value",
            reconciliations[0]["result"])
    else:
        # Refusal/re-resolution is acceptable; no stale final artifact may be
        # published while the source version is unresolved.
        assert _applied_artifacts(final) == [], (
            "a stale artifact was published", _applied_artifacts(final))


def test_explicitly_authorized_newer_version_replaces_cached_result(
        route_env, tmp_path, monkeypatch):
    """A caller-supplied newer version is allowed; stale bytes are not.

    Re-posting the same authorized source path after the bytes change is the
    explicit newer-version action. It must reuse/invalidate the existing
    source step and let dependent work use the new value, not the accepted
    cached 130.00.
    """
    monkeypatch.setenv(
        "ATOM_ASSIGNMENT_OUTPUT_DIR", str(tmp_path / "artifacts"))
    po, invoice, receiving = _fixtures(tmp_path)
    _install_transport(monkeypatch)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]

    run_id = _start(client, po)
    first = _questions(lifecycle, run_id)
    accepted = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(invoice)},
              "reason": "authorized invoice accepted before receiving"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["resolved_question_ids"] == [
        first[0]["question_id"]], accepted.json()

    # Keep the PO price at 40.00; only freight changes, 3 * 40 + 40 = 160.00.
    invoice.write_text(json.dumps(_invoice("3", "40.00", "40.00")))
    replaced = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(invoice)},
              "reason": "explicitly authorized newer invoice version"})
    assert replaced.status_code == 200, replaced.text

    second = _questions(lifecycle, run_id)
    assert len(second) == 1, second
    assert second[0]["inputs"]["missing"] == ["receiving"]
    answered = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(receiving)},
              "reason": "authorized receiving record"})
    assert answered.status_code == 200, answered.text

    final = lifecycle.get_assignment(run_id)
    reconciliations = _reconciliations(final)
    assert final["status"] == "completed", (
        final["status"], reconciliations,
        lifecycle.get_task(run_id).get("task_revision", {}).get("unresolved"))
    assert len(reconciliations) == 1, reconciliations
    assert str(reconciliations[0]["result"]["value"]) == "160.00", (
        reconciliations[0]["result"])
    assert not [
        step for step in reconciliations
        if str((step.get("result") or {}).get("value") or "") == "130.00"]


def test_restored_same_version_source_resumes_same_job(
        route_env, tmp_path, monkeypatch):
    """A durable source gap clears on a normal retry of the same version."""
    monkeypatch.setenv(
        "ATOM_ASSIGNMENT_OUTPUT_DIR", str(tmp_path / "artifacts"))
    po, invoice, receiving = _fixtures(tmp_path)
    original = invoice.read_bytes()
    _install_transport(monkeypatch)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]

    run_id = _start(client, po)
    first = _questions(lifecycle, run_id)
    accepted = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(invoice)},
              "reason": "authorized invoice accepted before receiving"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["resolved_question_ids"] == [
        first[0]["question_id"]], accepted.json()

    invoice.unlink()
    blocked = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(receiving)},
              "reason": "authorized receiving record while invoice is gone"})
    assert blocked.status_code == 200, blocked.text
    blocked_state = lifecycle.get_assignment(run_id)
    assert blocked_state["status"] != "completed", blocked_state["status"]
    assert _reconciliations(blocked_state) == []

    invoice.write_bytes(original)
    retried = client.post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"path": str(receiving)},
              "reason": "retry after restoring the accepted source version"})
    assert retried.status_code == 200, retried.text
    final = lifecycle.get_assignment(run_id)
    assert final["status"] == "completed", (
        final["status"], _reconciliations(final),
        lifecycle.get_task(run_id).get("task_revision", {}).get("unresolved"))
    reconciliations = _reconciliations(final)
    assert len(reconciliations) == 1, reconciliations
    assert str(reconciliations[0]["result"]["value"]) == "130.00"


def test_unapplied_dataset_row_provenance_gap_is_not_restored_by_pinned_bytes(
        route_env, tmp_path, monkeypatch):
    """Pinned bytes cannot turn a first-read row_provenance gap into evidence."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    lifecycle = route_env["lifecycle"]
    dataset = tmp_path / "rows_without_original_sheet_row.parquet"
    pq.write_table(
        pa.table({"item_id": ["item-1"], "quantity": [2]}),
        dataset,
    )
    version = hashlib.sha256(dataset.read_bytes()).hexdigest()
    binding = {
        "internal_fixture": True,
        "source": "fixture",
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "path": str(dataset),
        "source_version": version,
        "sheet": "FixtureSheet",
        "dataset_name": "rows_without_original_sheet_row",
        "coverage": {"known": True, "source_row_count": 1},
    }

    def _controlled_recheck(candidate, context):
        resolved = dict(candidate)
        resolved["path"] = str(dataset)
        resolved["source_version"] = version
        return resolved

    monkeypatch.setattr(
        assignment_executor_module, "_recheck_binding", _controlled_recheck)

    executor = AssignmentExecutor(lifecycle)
    created = executor.create_assignment(
        conversation_id="row-provenance-regression",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        objective_text="Read the authorized dataset rows",
        steps=[new_step(
            step_id="read_rows",
            adapter="dataset.read",
            title="Read dataset rows",
            operation_type="retrieve",
            effect="read_only",
            required=True,
            requires=[],
            inputs={
                "resource_binding": binding,
                "path": str(dataset),
                "columns": ["item_id", "quantity"],
            },
        )],
        sources=[{"source_id": "fixture_dataset", "binding": binding}],
        authorized_actions=["retrieve"],
    )
    run_id = created["run_id"]

    # The real dataset.read adapter refuses to invent original sheet rows.
    asyncio.run(executor.execute(run_id))
    first = lifecycle.get_task(run_id)
    step = next(
        item for item in first["assignment"]["steps"]
        if item["step_id"] == "read_rows")
    assert step["status"] == "waiting", step
    assert not step.get("result"), step
    assert step.get("gap_ids"), step
    question_id = step["gap_ids"][0]
    question = next(
        item for item in first["task_revision"]["unresolved"]
        if item["question_id"] == question_id)
    assert question["status"] == "open", question
    assert question["concept"] == "row_provenance", question
    operation_id = step["operation_id"]
    operation = next(
        item for item in first["operations"]
        if item["operation_id"] == operation_id)
    assert operation["status"] == "waiting", operation

    # A follow-up execute with the same pinned bytes must not auto-restore
    # the unapplied read or resolve the evidence question.
    asyncio.run(executor.execute(run_id))
    retried = lifecycle.get_task(run_id)
    retried_step = next(
        item for item in retried["assignment"]["steps"]
        if item["step_id"] == "read_rows")
    assert retried_step["status"] == "waiting", retried_step
    assert not retried_step.get("result"), retried_step
    assert retried_step.get("gap_ids") == [question_id], retried_step
    retried_question = next(
        item for item in retried["task_revision"]["unresolved"]
        if item["question_id"] == question_id)
    assert retried_question["status"] == "open", retried_question
    assert retried_question["concept"] == "row_provenance", retried_question
    retried_operation = next(
        item for item in retried["operations"]
        if item["operation_id"] == operation_id)
    assert retried_operation["status"] == "waiting", retried_operation
    assert not (retried_operation.get("execution") or {}).get("rows")
    assert retried["assignment"]["status"] != "completed", retried["assignment"]
