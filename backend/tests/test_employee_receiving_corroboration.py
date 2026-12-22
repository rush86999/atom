import copy
import pytest
from core.employee_proposal import operation_capabilities

CORRELATION, REVISION = "receipt-reply-1", "v1"
INVOICE = {
    "invoice_id": "I1",
    "po_id": "P1",
    "quantity": "3",
    "unit_price": "42.50",
    "freight": "12.75",
    "currency": "USD",
    "version": "invoice-v1",
}
PO = {"po_id": "P1", "vendor_id": "V1", "version": "po-v1"}
RECEIVING = {"po_id": "P1", "received_quantity": "3", "version": "rec-v1"}


def _doc(step_id, data):
    version = f"digest-{step_id}"
    return {
        "adapter": "document.read",
        "step_id": step_id,
        "status": "applied",
        "inputs": {"resource_binding": {"source_version": version}},
        "result": {
            "verification": {"status": "verified", "version": version},
            "data": copy.deepcopy(data),
        },
    }


def _wait():
    rid = f"external-reply:{CORRELATION}"
    return {
        "adapter": "assignment.wait",
        "step_id": "receipt-reply",
        "status": "applied",
        "inputs": {"correlation_id": CORRELATION},
        "external_response": {
            "correlation_id": CORRELATION,
            "material_sha256": REVISION,
            "receiving_record": {
                "po_id": "P1",
                "received_quantity": "3",
                "version": REVISION,
            },
        },
        "result": {
            "data": {
                "po_id": "P1",
                "received_quantity": "3",
                "fact": "receiving",
                "subject": "P1",
                "value": "3",
                "version": REVISION,
            },
            "verification": {
                "status": "verified",
                "version": REVISION,
                "resource_id": rid,
            },
            "resource_id": rid,
        },
    }


def _steps(invoice=None, po=None, receipt=None):
    docs = [
        INVOICE if invoice is None else invoice,
        PO if po is None else po,
        RECEIVING if receipt is None else receipt,
    ]
    return [
        _doc(sid, data) for sid, data in zip(("invoice", "po", "receipt"), docs)
    ] + [_wait()]


def _cap(caps):
    return next(c for c in caps if c["operation"] == "invoice_reconciliation")


def test_invoice_reconciliation_ready():
    steps = _steps()
    before = copy.deepcopy(steps)
    cap = _cap(operation_capabilities({"steps": steps}))
    assert cap["status"] == "ready"
    assert cap["roles"]["receiving"] == ["receipt"]
    assert {e["step_id"] for e in cap["evidence"]} == {
        "invoice",
        "po",
        "receipt",
        "receipt-reply",
    }
    assert steps == before


def _mut_receipt_qty(s):
    s[2]["result"]["data"]["received_quantity"] = "2"


def _mut_invoice_qty(s):
    s[0]["result"]["data"]["quantity"] = "4"


def _mut_receipt_lines(s):
    s[2]["result"]["data"]["lines"] = [{"received_quantity": "3"}]


def _mut_receipt_id(s):
    s[2]["result"]["data"]["receipt_id"] = "other-receipt"


def _mut_source_version(s):
    rb = s[2]["inputs"]["resource_binding"]
    rb["source_version"] += "-tampered"


def _mut_unverified(s):
    s[2]["result"]["verification"]["status"] = "unverified"


def _mut_extra_receipt(s):
    s.append(_doc("other", RECEIVING))


@pytest.mark.parametrize(
    "mutate",
    [
        _mut_receipt_qty,
        _mut_invoice_qty,
        _mut_receipt_lines,
        _mut_receipt_id,
        _mut_source_version,
        _mut_unverified,
        _mut_extra_receipt,
    ],
)
def test_invoice_reconciliation_ambiguous(mutate):
    steps = _steps()
    mutate(steps)
    cap = _cap(operation_capabilities({"steps": steps}))
    assert cap["status"] == "ambiguous"
