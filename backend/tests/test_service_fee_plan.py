"""Focused planner tests for explicit service fees on line-item plans."""

import pytest

from core.assignment_planner import AssignmentPlanError, plan_assignment


CARD_FEES = [{
    "name": "processing",
    "rate": "0.025",
    "amount": "0.25",
    "basis": "post_tax",
    "taxable": False,
}]


def _line_items():
    return [
        {
            "item_id": "consulting-hours",
            "quantity": "4",
            "unit": "hour",
            "pack_size": "1",
            "unit_price": "120.00",
            "price_basis": "rate",
            "currency": "CAD",
            "category": "service",
        },
        {
            "item_id": "travel",
            "quantity": "2",
            "unit": "trip",
            "pack_size": "1",
            "unit_price": "75.00",
            "price_basis": "rate",
            "currency": "CAD",
            "category": "service",
        },
    ]


def _service_calculation(**extra):
    return {
        "line_items": _line_items(),
        "currency": "CAD",
        "freight": "0",
        "tax": {"basis": "none"},
        "rounding": "half_up",
        "scale": 2,
        **extra,
    }


def _plan(tmp_path, calculation, *, sources=None, deliverables=None):
    scope = tmp_path / "service-scope.txt"
    scope.write_text("Service scope: four consulting hours and two trips.\n")
    return plan_assignment(
        objective="Prepare a service proposal",
        sources=sources if sources is not None else [{
            "kind": "document",
            "representation": "file",
            "resource_id": "service-scope",
            "internal_fixture": True,
            "path": str(scope),
            "access_scope": {
                "user_id": "user-1",
                "workspace_id": "ws_assign",
                "tenant_id": "tenant_assign",
            },
        }],
        deliverables=deliverables if deliverables is not None else [{
            "kind": "document",
            "path": str(tmp_path / "service-proposal.docx"),
            "title": "Service proposal",
        }],
        calculation=calculation,
        authorized_actions=["retrieve", "calculate", "present"],
        employee_id="user-1",
        workspace_id="ws_assign",
        tenant_id="tenant_assign",
        provenance={"profile": "service"},
    )


def _calculation_inputs(plan):
    step = next(
        item for item in plan["steps"] if item["step_id"] == "calculate")
    return step["inputs"]


def test_service_plan_passes_explicit_card_fee_percent_and_flat_unchanged(
        tmp_path):
    fees = [dict(CARD_FEES[0])]
    plan = _plan(tmp_path, _service_calculation(fees=fees))
    assert _calculation_inputs(plan)["fees"] == fees


def test_service_plan_omits_fees_when_field_not_supplied(tmp_path):
    plan = _plan(tmp_path, _service_calculation())
    inputs = _calculation_inputs(plan)
    assert "fees" not in inputs
    assert inputs["line_items"] == _line_items()


@pytest.mark.parametrize(
    "calculation",
    [
        pytest.param(
            {"expression": "1 + 1", "fees": CARD_FEES},
            id="expression",
        ),
        pytest.param(
            {
                "aggregate": {"operation": "sum", "value_column": "amount"},
                "fees": CARD_FEES,
            },
            id="aggregate",
        ),
    ],
)
def test_service_plan_rejects_fees_on_non_line_item_calculation(
        tmp_path, calculation):
    with pytest.raises(AssignmentPlanError, match="fees.*line-item"):
        _plan(tmp_path, calculation)


def test_service_plan_rejects_fees_with_price_lookup(tmp_path):
    calculation = {
        "line_items": [{
            "item_id": "consulting-hours",
            "quantity": "4",
            "unit": "hour",
            "pack_size": "1",
            "price_basis": "rate",
            "currency": "CAD",
        }],
        "currency": "CAD",
        "price_lookup": {
            "item_column": "Item",
            "price_column": "Price",
            "currency_column": "Currency",
        },
        "fees": CARD_FEES,
    }
    with pytest.raises(AssignmentPlanError, match="fees.*price_lookup"):
        _plan(
            tmp_path,
            calculation,
            sources=[{
                "kind": "dataset",
                "representation": "parquet_frame",
                "resource_id": "verified-price-list",
                "source_version": "v1",
                "columns": ["Item", "Price", "Currency"],
            }],
            deliverables=[
                {
                    "kind": "email_draft",
                    "reply_from_total": True,
                },
                {
                    "kind": "document",
                    "path": str(tmp_path / "service-proposal.docx"),
                    "title": "Service proposal",
                },
            ],
        )
