"""A real new source version lets the reasoner choose the next work again.

The initial employee quote is derived from version 1. A new active catalog
version changes a real unit price; adding that version to the completed job
persists its identity/version, then the same adaptation contract is asked
what the changed evidence supports. A previous unrelated read keeps its
operation id and result.
"""
from __future__ import annotations

import json

import pytest

from tests.test_assignment_routes import _scotch_catalog, route_env  # noqa: F401


@pytest.mark.parametrize(
    "version_mode", ["in_place", "new_row"],
    ids=["in_place", "new_row"])
@pytest.mark.parametrize(
    "reassessment_failure", [False, True],
    ids=["completed_reassessment", "failed_reassessment"])
def test_new_source_version_triggers_model_chosen_reassessment(
        route_env, tmp_path, monkeypatch, reassessment_failure, version_mode):
    import docx
    import pandas as pd

    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        MoneyTerm, QuoteCalculationRequest, QuoteColumns, TaxTerm,
    )

    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv("ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)

    def next_source_version(version_id, parquet):
        nonlocal entry
        if version_mode == "new_row":
            original = entry
            original.status = "superseded"
            entry = type(original)(**{
                col.key: getattr(original, col.key)
                for col in original.__table__.columns
                if col.key not in ("id", "parquet_path")
            })
            entry.id = version_id
            entry.status = "active"
            parquet = parquet.parent / f"{version_id}.parquet"
            entry.parquet_path = str(parquet)
            route_env["db"].add(entry)
        return entry, parquet

    async def fake_work(context, **_kwargs):
        source = next(
            (item for item in context["sources"]
             if str(item.get("representation") or "") == "parquet_frame"),
            context["sources"][0])
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "read the authorized price list",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the authorized price list",
                    "source_id": source["source_id"],
                }],
            },
            "source": "model", "technical_fallback": False, "errors": [],
        }

    async def fake_adaptation(context, observations, **_kwargs):
        assert context["work_request_schemas"]
        latest = observations[-1]
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason=(
                    "derive the quote from the newest accepted price rows"),
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=QuoteCalculationRequest(
                    operation="quote_calculation",
                    source_step_id=str(latest["step_id"]),
                    columns=QuoteColumns(
                        item_id="Item Number",
                        description="Description",
                        quantity="Quantity",
                        unit_price="Unit Price",
                        currency="Currency"),
                    currency="USD",
                    freight=MoneyTerm(
                        value="20.00", authority_ref="freight"),
                    tax=TaxTerm(
                        basis="none", authority_ref="tax_basis"),
                )).model_dump(),
            "source": "model", "technical_fallback": False, "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", fake_work)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", fake_adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": (
                "Prepare the customer quote document from the authorized "
                "price list"),
            "sources": [{
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            }],
            "authorized_actions": ["retrieve", "calculate"],
            "teaching_terms": {
                "currency": "USD", "freight": "20.00",
                "tax_basis": "none"},
            "requested_output": "document",
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]

    def view_assignment():
        view_response = route_env["client"].get(
            f"/api/assignments/{run_id}")
        assert view_response.status_code == 200, view_response.text
        view_assignment = view_response.json()["assignment"]
        for view_step in view_assignment["steps"]:
            assert {
                "adapter", "step_id", "result_value", "status",
            } <= set(view_step), view_step
            if "historical_result" in view_step:
                assert view_step["historical_result"] is True, view_step
        return view_assignment

    before = route_env["lifecycle"].get_assignment(run_id)
    assert before["status"] == "completed", before["status"]
    first_calc = next(
        step for step in before["steps"]
        if step["adapter"] == "quote.calculate")
    assert first_calc["result"]["value"] == "105.00"
    first_operation = first_calc["operation_id"]
    deliverable = (before.get("deliverables") or [{}])[0]
    first_sha = deliverable["sha256"]

    if reassessment_failure:
        async def fail_reassessment(*_args, **_kwargs):
            raise RuntimeError("simulated reassessment failure")

        monkeypatch.setattr(
            "api.assignment_routes.propose_adaptation", fail_reassessment)

    # A real active version changes the first unit price 10 -> 40. The
    # materialized frame and the catalog version move together.
    parquet = tmp_path / "sheet_datasets" / "scotch-parts.parquet"
    frame = pd.read_parquet(parquet)
    frame.loc[0, "Unit Price"] = 40.0
    frame.loc[0, "Total"] = 80.0
    entry, parquet = next_source_version("revision-c", parquet)
    frame.to_parquet(parquet, index=False)
    entry.content_hash = "c" * 40
    route_env["db"].commit()

    added = route_env["client"].post(
        f"/api/assignments/{run_id}/sources",
        json={
            "source": {
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            },
            "reason": "supplier published a revised price version",
        })
    assert added.status_code == 200, added.text
    body = added.json()
    rounds = body.get("reassessment_rounds") or []
    assert rounds, body
    if reassessment_failure:
        assert any(
            "simulated reassessment failure" in json.dumps(item)
            for item in rounds), body
        after = route_env["lifecycle"].get_assignment(run_id)
        outdated = next(
            (item for item in after.get("deliverables") or []
             if item.get("deliverable_id") == deliverable["deliverable_id"]),
            None)
        assert outdated is not None, after
        assert outdated["status"] == "outdated", outdated
        download = route_env["client"].get(
            f"/api/assignments/{run_id}/deliverables/"
            f"{deliverable['deliverable_id']}/download")
        assert download.status_code == 409, download.text
        detail = download.json()["detail"].lower()
        assert "outdated" in detail, download.text
        assert "reassessment" in detail, download.text

        failed_view = view_assignment()
        failed_quote = next(
            step for step in failed_view["steps"]
            if step["step_id"] == first_calc["step_id"])
        assert failed_quote["adapter"] == "quote.calculate"
        assert failed_quote["result_value"] == "105.00"
        assert failed_quote["status"] == "applied"
        assert failed_quote["historical_result"] is True
        failed_deliverable = next(
            (item for item in failed_view.get("deliverables") or []
             if item.get("deliverable_id") == deliverable["deliverable_id"]),
            None)
        assert failed_deliverable is not None, failed_view
        assert failed_deliverable["status"] == "outdated", failed_deliverable
        return
    assert rounds[0]["source"] == "model", rounds
    assert rounds[0]["technical_fallback"] is False, rounds
    assert rounds[0]["work_request_operation"] == "quote_calculation", rounds

    after = route_env["lifecycle"].get_assignment(run_id)
    assert after["status"] == "completed", after["status"]
    versioned_read = next(
        step for step in after["steps"]
        if step["step_id"] == "source-2")
    assert versioned_read["status"] == "applied"
    assert versioned_read["inputs"]["resource_binding"][
        "source_version"] == "c" * 40
    assert versioned_read["result"]["source_version"] == "c" * 40
    first_after = next(
        step for step in after["steps"]
        if step["step_id"] == first_calc["step_id"])
    assert first_after["operation_id"] == first_operation
    assert first_after["result"]["value"] == "105.00"
    second_calc = next(
        step for step in after["steps"]
        if step["adapter"] == "quote.calculate"
        and step["step_id"] != first_calc["step_id"])
    assert second_calc["result"]["value"] == "165.00"
    assert second_calc["prior_results"] == []

    completed_view = view_assignment()
    completed_first = next(
        step for step in completed_view["steps"]
        if step["step_id"] == first_calc["step_id"])
    assert completed_first["adapter"] == "quote.calculate"
    assert completed_first["result_value"] == "105.00"
    assert completed_first["status"] == "applied"
    assert completed_first["historical_result"] is True
    completed_second = next(
        step for step in completed_view["steps"]
        if step["step_id"] == second_calc["step_id"])
    assert completed_second["adapter"] == "quote.calculate"
    assert completed_second["result_value"] == "165.00"
    assert completed_second["status"] == "applied"
    assert "historical_result" not in completed_second

    deliverable_after = (after.get("deliverables") or [{}])[0]
    assert deliverable_after["artifact_revision"] != first_sha
    text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            deliverable_after["artifact_path"]).paragraphs)
    for table in docx.Document(deliverable_after["artifact_path"]).tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "165.00" in text, text
    assert "80.00" in text and "60.00" in text, text
    # The superseded version's total stays in durable history, not in the
    # current customer artifact.
    assert "105.00" not in text, text

    source_one = next(
        step for step in after["steps"] if step["step_id"] == "source-1")
    assert source_one["status"] == "superseded"
    assert source_one["required"] is False
    assert source_one["historical_source_replaced_by"] == "source-2"

    # A subsequent advance replays durable receipts. The old applied read
    # must not reactivate the explicitly replaced source.
    advanced = route_env["client"].post(
        f"/api/assignments/{run_id}/advance", json={})
    assert advanced.status_code == 200, advanced.text
    restarted = route_env["lifecycle"].get_assignment(run_id)
    restarted_source_one = next(
        step for step in restarted["steps"]
        if step["step_id"] == "source-1")
    assert restarted_source_one["status"] == "superseded"
    assert restarted_source_one["historical_source_replaced_by"] == "source-2"

    # Re-adding the same source version cannot create duplicate work.
    steps_before_duplicate = {
        step["step_id"]: step.get("operation_id")
        for step in restarted["steps"]}
    duplicate = route_env["client"].post(
        f"/api/assignments/{run_id}/sources",
        json={
            "source": {
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            },
            "reason": "duplicate submission of the same price version",
        })
    assert duplicate.status_code == 200, duplicate.text
    final = route_env["lifecycle"].get_assignment(run_id)
    assert {
        step["step_id"]: step.get("operation_id")
        for step in final["steps"]} == steps_before_duplicate
    final_source_one = next(
        step for step in final["steps"] if step["step_id"] == "source-1")
    assert final_source_one["status"] == "superseded"
    assert final_source_one["historical_source_replaced_by"] == "source-2"
    quote_steps = [
        step for step in final["steps"] if step["adapter"] == "quote.calculate"]
    assert len(quote_steps) == 2, quote_steps

    # A third active version changes the first unit price 40 -> 50. The
    # completed job must retire source-2, not the already superseded
    # source-1, and derive a fresh quote from source-3.
    frame = pd.read_parquet(parquet)
    frame.loc[0, "Unit Price"] = 50.0
    frame.loc[0, "Total"] = 100.0
    entry, parquet = next_source_version("revision-d", parquet)
    frame.to_parquet(parquet, index=False)
    entry.content_hash = "d" * 40
    route_env["db"].commit()

    # The fixture budget is exhausted by the third source read. The synthetic
    # owner raises the durable step budget before submitting that version.
    budget_extension_reason = (
        "allow reassessment of the third supplier price version")
    budget_extension = route_env["client"].post(
        f"/api/assignments/{run_id}/budget",
        json={
            "max_steps": 16,
            "reason": budget_extension_reason,
        })
    assert budget_extension.status_code == 200, budget_extension.text
    budget_extension_body = budget_extension.json()
    extended_budget = budget_extension_body["budget"]
    assert extended_budget["max_steps"] == 16, budget_extension_body
    assert extended_budget["budget_extended_by"], budget_extension_body
    assert extended_budget["budget_extended_at"], budget_extension_body
    assert (extended_budget["budget_extension_reason"]
            == budget_extension_reason), budget_extension_body
    extended_assignment = route_env["lifecycle"].get_assignment(run_id)
    assert extended_assignment["budget"]["max_steps"] == 16
    assert (extended_assignment["budget"]["budget_extended_by"]
            == extended_budget["budget_extended_by"])
    assert (extended_assignment["budget"]["budget_extension_reason"]
            == budget_extension_reason)
    assert (extended_assignment["budget"]["budget_extended_at"]
            == extended_budget["budget_extended_at"])

    third = route_env["client"].post(
        f"/api/assignments/{run_id}/sources",
        json={
            "source": {
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            },
            "reason": "supplier published a third price version",
        })
    assert third.status_code == 200, third.text
    third_body = third.json()
    third_rounds = third_body.get("reassessment_rounds") or []
    assert third_rounds, third_body
    assert third_rounds[0]["source"] == "model", third_rounds
    assert third_rounds[0]["technical_fallback"] is False, third_rounds
    assert (third_rounds[0]["work_request_operation"]
            == "quote_calculation"), third_rounds

    after_third = route_env["lifecycle"].get_assignment(run_id)
    assert after_third["status"] == "completed", after_third["status"]
    source_three = next(
        step for step in after_third["steps"]
        if step["step_id"] == "source-3")
    assert source_three["status"] == "applied"
    assert source_three["inputs"]["resource_binding"][
        "source_version"] == "d" * 40
    assert source_three["result"]["source_version"] == "d" * 40

    # Supersession forms a chain; the first replacement pointer is unchanged.
    source_one_after_third = next(
        step for step in after_third["steps"]
        if step["step_id"] == "source-1")
    assert source_one_after_third["status"] == "superseded"
    assert source_one_after_third[
        "historical_source_replaced_by"] == "source-2"
    source_two = next(
        step for step in after_third["steps"]
        if step["step_id"] == "source-2")
    assert source_two["status"] == "superseded"
    assert source_two["required"] is False
    assert source_two["historical_source_replaced_by"] == "source-3"

    # Earlier quote operations and their durable results stay untouched.
    first_after_third = next(
        step for step in after_third["steps"]
        if step["step_id"] == first_calc["step_id"])
    assert first_after_third["operation_id"] == first_operation
    assert first_after_third["result"]["value"] == "105.00"
    second_after_third = next(
        step for step in after_third["steps"]
        if step["step_id"] == second_calc["step_id"])
    assert second_after_third["operation_id"] == second_calc["operation_id"]
    assert second_after_third["result"]["value"] == "165.00"

    third_calc = next(
        step for step in after_third["steps"]
        if step["adapter"] == "quote.calculate"
        and step["step_id"] not in (
            first_calc["step_id"], second_calc["step_id"]))
    assert third_calc["result"]["value"] == "185.00"
    assert third_calc["prior_results"] == []

    third_view = view_assignment()
    for historical_step_id, historical_value in (
            (first_calc["step_id"], "105.00"),
            (second_calc["step_id"], "165.00")):
        historical_step = next(
            step for step in third_view["steps"]
            if step["step_id"] == historical_step_id)
        assert historical_step["adapter"] == "quote.calculate"
        assert historical_step["result_value"] == historical_value
        assert historical_step["status"] == "applied"
        assert historical_step["historical_result"] is True
    current_step = next(
        step for step in third_view["steps"]
        if step["step_id"] == third_calc["step_id"])
    assert current_step["adapter"] == "quote.calculate"
    assert current_step["result_value"] == "185.00"
    assert current_step["status"] == "applied"
    assert "historical_result" not in current_step

    deliverable_third = (after_third.get("deliverables") or [{}])[0]
    assert deliverable_third["artifact_revision"] != deliverable_after[
        "artifact_revision"]
    third_text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            deliverable_third["artifact_path"]).paragraphs)
    for table in docx.Document(deliverable_third["artifact_path"]).tables:
        for row in table.rows:
            third_text += "\n" + " | ".join(
                cell.text for cell in row.cells)
    third_lines = third_text.splitlines()
    assert "185.00" in third_text, third_text
    assert "100.00" in third_text and "60.00" in third_text, third_text
    assert third_lines.count("Subtotal | 165.00 USD") == 1, third_text
    assert third_lines.count("Total | 185.00 USD") == 1, third_text
    assert third_lines.count("Freight | 20.00 USD") == 1, third_text
    assert third_lines.count("Tax amount | 0.00 USD") == 1, third_text
    assert sum(
        line.endswith("= 185.00 USD") for line in third_lines) == 1, third_text
    assert third_text.count("165.00") == 1, third_text
    assert "105.00" not in third_text, third_text

    # Re-adding the third version is still idempotent: same steps/operations
    # and the same supersession chain.
    steps_before_third_duplicate = {
        step["step_id"]: step.get("operation_id")
        for step in after_third["steps"]}
    third_duplicate = route_env["client"].post(
        f"/api/assignments/{run_id}/sources",
        json={
            "source": {
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            },
            "reason": "duplicate submission of the third price version",
        })
    assert third_duplicate.status_code == 200, third_duplicate.text
    final_third = route_env["lifecycle"].get_assignment(run_id)
    assert {
        step["step_id"]: step.get("operation_id")
        for step in final_third["steps"]} == steps_before_third_duplicate
    final_source_one = next(
        step for step in final_third["steps"]
        if step["step_id"] == "source-1")
    assert final_source_one["status"] == "superseded"
    assert final_source_one["historical_source_replaced_by"] == "source-2"
    final_source_two = next(
        step for step in final_third["steps"]
        if step["step_id"] == "source-2")
    assert final_source_two["status"] == "superseded"
    assert final_source_two["historical_source_replaced_by"] == "source-3"
    final_source_three = next(
        step for step in final_third["steps"]
        if step["step_id"] == "source-3")
    assert final_source_three["status"] == "applied"
    final_quote_steps = [
        step for step in final_third["steps"]
        if step["adapter"] == "quote.calculate"]
    assert len(final_quote_steps) == 3, final_quote_steps
    final_deliverable = (final_third.get("deliverables") or [{}])[0]
    assert final_deliverable["sha256"] == deliverable_third["sha256"]
