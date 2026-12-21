"""Document-level tests for synthetic repair quote payment options."""

import docx
import pytest

from core.assignment_planner import plan_assignment
from tests.test_assignment_executor import (
    _run,
    _teaching,
    env,
    install_source_authority,
    step_by_id,
)


def row(code, quantity, unit, unit_price, category):
    return {
        "item_id": code,
        "quantity": quantity,
        "unit": unit,
        "unit_price": unit_price,
        "pack_size": "1",
        "price_basis": "rate" if category == "service" else "list",
        "currency": "CAD",
        "category": category,
    }


REPAIR_LINES = [
    row("Labour", "2.5", "hour", "120", "service"),
    row("Travel", "1", "trip", "80", "service"),
    row("Seal", "2", "each", "60", "parts"),
]
PARTS_LINES = [row("Seal kit", "1", "each", "900", "parts")]

SCENARIOS = [
    pytest.param(
        "mixed",
        REPAIR_LINES,
        ["parts"],
        "1000",
        "0.024",
        "0",
        "565.00",
        None,
        None,
        id="mixed",
    ),
    pytest.param(
        "repair",
        REPAIR_LINES,
        ["parts", "service"],
        "500",
        "0.01",
        "0",
        "565.00",
        "5.65",
        "570.65",
        id="repair",
    ),
    pytest.param(
        "freight",
        PARTS_LINES,
        ["parts"],
        "1000",
        "0.024",
        "25",
        "1042.00",
        "25.01",
        "1067.01",
        id="freight",
    ),
    pytest.param(
        "service",
        REPAIR_LINES[:2],
        ["service"],
        "400",
        "0.015",
        "0",
        "429.40",
        "6.44",
        "435.84",
        id="service",
    ),
]


def _document_text(path):
    document = docx.Document(str(path))
    paragraphs = [paragraph.text for paragraph in document.paragraphs]
    cells = [
        cell.text
        for table in document.tables
        for table_row in table.rows
        for cell in table_row.cells
    ]
    return " ".join(paragraphs + cells)


@pytest.mark.parametrize(
    (
        "case, lines, allowed_categories, threshold, rate, freight, "
        "base_total, fee_amount, final_total"
    ),
    SCENARIOS,
)
def test_repair_payment_option_in_generated_document(
    env,
    monkeypatch,
    case,
    lines,
    allowed_categories,
    threshold,
    rate,
    freight,
    base_total,
    fee_amount,
    final_total,
):
    tmp_path = env["tmp"]
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(tmp_path))
    install_source_authority(
        monkeypatch,
        tmp_path,
        user_id="user-1",
        workspace_id="ws_assign",
        tenant_id="tenant_assign",
    )

    scope_path = tmp_path / "repair.txt"
    scope_path.write_text("Synthetic quote " + case)

    policy = {
        "id": "policy-" + case,
        "revision": 1,
        "method": "credit_card",
        "currency": "CAD",
        "allowed_categories": allowed_categories,
        "max_total": "3000",
        "fee_from": threshold,
        "fee_rate": rate,
    }

    output_path = tmp_path / "quote.docx"
    plan = plan_assignment(
        objective="Prepare a repair estimate",
        sources=[
            {
                "kind": "document",
                "representation": "file",
                "resource_id": "repair-scope",
                "internal_fixture": True,
                "path": str(scope_path),
                "access_scope": {
                    "user_id": "user-1",
                    "workspace_id": "ws_assign",
                    "tenant_id": "tenant_assign",
                },
            }
        ],
        deliverables=[
            {
                "kind": "document",
                "path": str(output_path),
                "title": "Estimate",
            }
        ],
        calculation={
            "line_items": lines,
            "currency": "CAD",
            "freight": freight,
            "tax": {"basis": "rate", "rate": "0.13"},
            "payment_method": "credit_card",
        },
        teaching_snapshot=_teaching(
            output_requirements={
                "payment_policies": {"credit_card": policy},
            }
        ),
        authorized_actions=["retrieve", "calculate", "present"],
        employee_id="user-1",
        workspace_id="ws_assign",
        tenant_id="tenant_assign",
    )

    run_id = env["executor"].create_assignment(
        "conv-" + case,
        "Prepare a repair estimate",
        assignment=plan,
    )["run_id"]
    _run(env["executor"].execute(run_id))

    assignment = env["lifecycle"].get_assignment(run_id)
    calculation = step_by_id(assignment, "calculate")
    assert assignment["status"] == "completed", str(calculation)[:900]

    receipt = calculation["result"]["calculation_receipt"]
    assert receipt["total"] == base_total

    payment_option = receipt["payment_option"]
    assert payment_option["eligible"] == bool(final_total)

    document_text = _document_text(output_path)
    if final_total:
        assert payment_option["fee_amount"] == fee_amount
        assert payment_option["final_total"] == final_total
        assert final_total in document_text
        assert fee_amount in document_text
    else:
        assert "unavailable" in document_text.lower()
