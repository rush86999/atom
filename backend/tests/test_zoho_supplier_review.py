"""Contract tests for connected.books.review_supplier_bill."""

import copy

import pytest

import core.connected_actions as connected_actions  # registers the connected actions
from core.action_registry import action_registry

ACTION = "connected.books.review_supplier_bill"
ORG_ID = "123"
BILL_ID = "501"
PURCHASEORDER_ID = "601"
VENDOR_ID = "vendor-1"
ITEM_ID = "item-1"
RECEIVE_ID = "11"
ACCOUNT_ID = ORG_ID

pytestmark = pytest.mark.asyncio


def _context(*, organization_id=ORG_ID):
    return {
        "tenant_id": "tenant-123",
        "user_id": "user-456",
        "workspace_id": "workspace-789",
        "organization_id": organization_id,
    }


def _args(
    *,
    organization_id=ORG_ID,
    bill_id=BILL_ID,
    purchaseorder_id=PURCHASEORDER_ID,
    receive_ids=(RECEIVE_ID,),
):
    return {
        "organization_id": organization_id,
        "bill_id": bill_id,
        "purchaseorder_id": purchaseorder_id,
        "receive_ids": list(receive_ids),
    }


def _bill(**overrides):
    record = {
        "bill_id": BILL_ID,
        "organization_id": ORG_ID,
        "vendor_id": VENDOR_ID,
        "currency_code": "CAD",
        "purchaseorders": [{"purchaseorder_id": PURCHASEORDER_ID}],
        "shipping_charge": 5,
        "tax_total": 3,
        "total": 43,
        "is_inclusive_tax": False,
        "line_items": [
            {
                "item_id": ITEM_ID,
                "unit": "pcs",
                "quantity": 10,
                "rate": 3.5,
            }
        ],
    }
    record.update(overrides)
    return record


def _order(**overrides):
    record = {
        "purchaseorder_id": PURCHASEORDER_ID,
        "organization_id": ORG_ID,
        "vendor_id": VENDOR_ID,
        "currency_code": "CAD",
        "status": "open",
        "line_items": [
            {
                "item_id": ITEM_ID,
                "unit": "pcs",
                "quantity": 10,
                "rate": 3.5,
            }
        ],
    }
    record.update(overrides)
    return record


def _receipt(receive_id=RECEIVE_ID, quantity=10, **overrides):
    record = {
        "receive_id": receive_id,
        "purchaseorder_id": PURCHASEORDER_ID,
        "organization_id": ORG_ID,
        "status": "received",
        "line_items": [
            {
                "item_id": ITEM_ID,
                "unit": "pcs",
                "quantity": quantity,
            }
        ],
    }
    record.update(overrides)
    return record


def _read_result(record, resource_id, version):
    return {
        "status": "success",
        "data": copy.deepcopy(record),
        "read_receipt": {
            "account_id": ACCOUNT_ID,
            "resource_id": resource_id,
            "version": version,
        },
    }


def _patch_reads(monkeypatch, *, bill=None, order=None, receipts=None, calls=None):
    bill_record = _bill() if bill is None else bill
    order_record = _order() if order is None else order
    receipt_records = (
        {RECEIVE_ID: _receipt(RECEIVE_ID)}
        if receipts is None
        else receipts
    )
    recorded_calls = [] if calls is None else calls

    async def books_get_bill(args, context):
        recorded_calls.append(("bill", copy.deepcopy(args)))
        return _read_result(
            bill_record,
            bill_record["bill_id"],
            "bill-v1",
        )

    async def inventory_get_purchase_order(args, context):
        recorded_calls.append(("order", copy.deepcopy(args)))
        return _read_result(
            order_record,
            order_record["purchaseorder_id"],
            "order-v1",
        )

    async def inventory_get_purchase_receive(args, context):
        receive_id = args.get("receive_id", args.get("purchase_receive_id"))
        recorded_calls.append(("receipt", receive_id, copy.deepcopy(args)))
        record = receipt_records.get(receive_id)
        if record is None:
            raise AssertionError(f"unexpected receive read: {args!r}")
        return _read_result(
            record,
            record["receive_id"],
            f"receipt-v1-{receive_id}",
        )

    monkeypatch.setattr(connected_actions, "books_get_bill", books_get_bill)
    monkeypatch.setattr(
        connected_actions,
        "inventory_get_purchase_order",
        inventory_get_purchase_order,
    )
    monkeypatch.setattr(
        connected_actions,
        "inventory_get_purchase_receive",
        inventory_get_purchase_receive,
    )
    return recorded_calls


async def _execute(args, context):
    return await action_registry.execute_action(ACTION, args, context)


def _assert_success(result, receive_ids, expected_total="43.00"):
    assert result["status"] == "success"

    data = result["data"]
    assert data["total"] == expected_total
    if "currency" in data:
        assert data["currency"] == "CAD"
    else:
        assert data["currency_code"] == "CAD"
    assert "bill" not in data

    assert isinstance(data["line_items"], list)
    assert data["line_items"]
    assert any(item.get("item_id") == ITEM_ID for item in data["line_items"])

    assert isinstance(data["sources"], list)
    assert data["sources"]
    for source in data["sources"]:
        assert {"kind", "resource_id", "version"} <= set(source)
        assert isinstance(source["kind"], str) and source["kind"]
        assert source["resource_id"]

    source_ids = {source["resource_id"] for source in data["sources"]}
    assert {BILL_ID, PURCHASEORDER_ID} | set(receive_ids) <= source_ids


def _assert_review(result):
    assert result["status"] == "error"
    assert result["error_kind"] == "review_required"
    assert "read_receipt" not in result


def _assert_read_calls(calls, receive_ids):
    kinds = [call[0] for call in calls]
    assert kinds.count("bill") == 1
    assert kinds.count("order") == 1
    read_receive_ids = [call[1] for call in calls if call[0] == "receipt"]
    assert set(read_receive_ids) == set(receive_ids)


async def test_match_with_single_receipt(monkeypatch):
    calls = _patch_reads(
        monkeypatch,
        receipts={RECEIVE_ID: _receipt(RECEIVE_ID, 10)},
    )

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_success(result, [RECEIVE_ID])
    _assert_read_calls(calls, [RECEIVE_ID])


async def test_match_with_split_receipts(monkeypatch):
    receive_ids = ("11", "12", "13")
    receipts = {
        "11": _receipt("11", 3),
        "12": _receipt("12", 3),
        "13": _receipt("13", 4),
    }
    calls = _patch_reads(monkeypatch, receipts=receipts)

    result = await _execute(
        _args(receive_ids=receive_ids),
        _context(),
    )

    _assert_success(result, receive_ids)
    _assert_read_calls(calls, receive_ids)


@pytest.mark.parametrize("target", ["bill", "order", "receipt"])
async def test_wrong_returned_id_requires_review(monkeypatch, target):
    bill = _bill()
    order = _order()
    receipts = {RECEIVE_ID: _receipt(RECEIVE_ID, 10)}

    if target == "bill":
        bill["bill_id"] = "999"
    elif target == "order":
        order["purchaseorder_id"] = "999"
    else:
        receipts = {RECEIVE_ID: _receipt("999", 10)}

    calls = _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts=receipts,
    )

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


async def test_multiple_purchase_order_links_require_review(monkeypatch):
    bill = _bill(
        purchaseorders=[
            {"purchaseorder_id": PURCHASEORDER_ID},
            {"purchaseorder_id": "602"},
        ]
    )
    calls = _patch_reads(monkeypatch, bill=bill)

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


@pytest.mark.parametrize("target", ["organization", "vendor"])
async def test_organization_or_vendor_conflict_requires_review(monkeypatch, target):
    bill = _bill()
    order = _order()
    receipt = _receipt(RECEIVE_ID, 10)

    if target == "organization":
        bill["organization_id"] = "999"
        order["organization_id"] = "999"
        receipt["organization_id"] = "999"
    else:
        order["vendor_id"] = "vendor-2"

    calls = _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


async def test_purchase_order_currency_conflict_requires_review(monkeypatch):
    order = _order(currency_code="USD")
    calls = _patch_reads(monkeypatch, order=order)

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


@pytest.mark.parametrize("quantity", [9, 11])
async def test_quantity_mismatch_requires_review(monkeypatch, quantity):
    receipts = {RECEIVE_ID: _receipt(RECEIVE_ID, quantity)}
    calls = _patch_reads(monkeypatch, receipts=receipts)

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


@pytest.mark.parametrize(
    "line_fields",
    [
        {
            "tax_id": "tax-1",
            "tax_name": "GST",
            "tax_percentage": 5,
            "tax_amount": 1,
            "taxes": [{"tax_id": "tax-1", "tax_amount": 1}],
        },
        {
            "discount": 1,
            "discount_amount": 1,
            "discount_percentage": 1,
        },
    ],
    ids=["tax", "discount"],
)
async def test_nonzero_line_tax_or_discount_requires_review(
    monkeypatch,
    line_fields,
):
    bill = _bill()
    order = _order()
    receipt = _receipt(RECEIVE_ID, 10)

    for record in (bill, order, receipt):
        for line_item in record["line_items"]:
            line_item.update(line_fields)

    calls = _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


async def test_wrong_total_requires_review(monkeypatch):
    bill = _bill(total=44)
    calls = _patch_reads(monkeypatch, bill=bill)

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


@pytest.mark.parametrize(
    "target, overrides, expected",
    [
        ("bill", {"sub_total": 35}, "success"),
        ("order", {"sub_total": 35}, "success"),
        ("bill", {"subtotal": "35.00"}, "success"),
        ("order", {"subtotal": "35.00"}, "success"),
        ("bill", {"sub_total": 999}, "review"),
        ("order", {"sub_total": 999}, "review"),
        ("bill", {"subtotal": "35.001"}, "review"),
        ("order", {"subtotal": "35.001"}, "review"),
        ("bill", {"sub_total": "invalid"}, "review"),
        ("order", {"sub_total": "invalid"}, "review"),
        ("bill", {"sub_total": 35, "subtotal": 999}, "review"),
        ("order", {"sub_total": 35, "subtotal": 999}, "review"),
    ],
)
async def test_declared_item_subtotal_must_match_lines(
    monkeypatch, target, overrides, expected
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order).update(overrides)
    calls = _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    if expected == "success":
        _assert_success(result, [RECEIVE_ID])
    else:
        _assert_review(result)
    assert calls


@pytest.mark.parametrize("target", ["bill", "order"])
async def test_declared_item_subtotal_disagreement_fails_closed_when_inclusive(
    monkeypatch, target
):
    bill, order = _bill(total=40), _order()
    bill["is_inclusive_tax"] = True
    (bill if target == "bill" else order)["sub_total"] = 999
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)


async def test_transit_receipt_requires_review(monkeypatch):
    receipts = {
        RECEIVE_ID: _receipt(RECEIVE_ID, 10, status="transit"),
    }
    calls = _patch_reads(monkeypatch, receipts=receipts)

    result = await _execute(
        _args(receive_ids=(RECEIVE_ID,)),
        _context(),
    )

    _assert_review(result)
    assert calls


async def test_duplicate_receive_ids_are_rejected_without_reads(monkeypatch):
    calls = _patch_reads(monkeypatch)
    args = _args(receive_ids=(RECEIVE_ID, RECEIVE_ID))

    result = await _execute(args, _context())
    assert result["status"] == "error"
    assert not result.get("read_receipt")
    assert calls == []


@pytest.mark.parametrize("case", [
    "wrong_receipt_vendor", "conflicting_status", "receipt_rate",
    "receipt_units", "fractional_cent", "void_bill", "receipt_currency",
    "unit_price_conflict", "wrong_line_total", "nonfinite_rate",
])
async def test_conflicting_evidence_cannot_be_discarded(monkeypatch, case):
    bill, order, receipt = _bill(), _order(), _receipt()
    if case == "wrong_receipt_vendor":
        receipt["vendor_id"] = "other"
    elif case == "conflicting_status":
        receipt["received_status"] = "in_transit"
    elif case == "receipt_rate":
        receipt["line_items"][0]["rate"] = "5"
    elif case == "receipt_units":
        receipt["line_items"][0]["received_quantity"] = 9
    elif case == "fractional_cent":
        bill["total"] = "43.001"
    elif case == "void_bill":
        bill["status"] = "void"
    elif case == "receipt_currency":
        receipt["currency_code"] = "USD"
    elif case == "unit_price_conflict":
        order["line_items"][0]["unit_price"] = 9
    elif case == "wrong_line_total":
        bill["line_items"][0]["item_total"] = "35.001"
    elif case == "nonfinite_rate":
        order["line_items"][0]["rate"] = "NaN"
    _patch_reads(monkeypatch, bill=bill, order=order, receipts={RECEIVE_ID: receipt})
    _assert_review(await _execute(_args(receive_ids=(RECEIVE_ID,)), _context()))


@pytest.mark.parametrize("key", ["account_id", "resource_id"])
async def test_mismatched_read_proof_is_held(monkeypatch, key):
    _patch_reads(monkeypatch)
    read = connected_actions.books_get_bill

    async def conflicting_proof(args, context):
        result = await read(args, context)
        result["read_receipt"][key] = "9999"
        return result

    monkeypatch.setattr(connected_actions, "books_get_bill", conflicting_proof)
    _assert_review(await _execute(_args(), _context()))


async def test_review_keeps_source_versions_and_splits(monkeypatch):
    _patch_reads(monkeypatch, receipts={"11": _receipt("11", 4), "12": _receipt("12", 6)})
    result = await _execute(_args(receive_ids=("11", "12")), _context())
    assert result["read_receipt"]["kind"] == "supplier_bill_review"
    assert result["read_receipt"]["account_id"] == ORG_ID
    data = result["data"]
    assert [s["version"] for s in data["sources"]] == [
        "bill-v1", "order-v1", "receipt-v1-11", "receipt-v1-12"]
    assert [s["receive_id"] for s in data["receipt_contributions"]] == ["11", "12"]


async def test_review_cannot_read_across_context_or_without_user(monkeypatch):
    calls = _patch_reads(monkeypatch)
    for context in [_context(organization_id="999"), dict(_context(), user_id="")]:
        result = await _execute(_args(), context)
        assert result["status"] == "error"
        assert not result.get("read_receipt")
    assert not calls


@pytest.mark.parametrize("case", ["nested_bill", "nested_order", "nested_receipt", "cancelled"])
async def test_review_only_compares_the_records_that_were_read(monkeypatch, case):
    bill, order, receipt = _bill(), _order(), _receipt()
    if case == "nested_bill":
        bill["data"] = _bill(bill_id="900")
    elif case == "nested_order":
        order["order"] = _order()
    elif case == "nested_receipt":
        receipt["result"] = _receipt("901")
    else:
        order["status"] = "cancelled"
    _patch_reads(monkeypatch, bill=bill, order=order, receipts={RECEIVE_ID: receipt})
    _assert_review(await _execute(_args(), _context()))


@pytest.mark.parametrize(
    "target, overrides, expected_code",
    [
        ("bill", {"total": 44}, "bill_total_mismatch"),
        ("bill", {"sub_total": 999}, "bill_subtotal_mismatch"),
        ("order", {"sub_total": 999}, "order_subtotal_mismatch"),
    ],
)
async def test_known_review_messages_set_review_code(
    monkeypatch, target, overrides, expected_code
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order).update(overrides)
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)
    assert result["review_code"] == expected_code


async def test_unrelated_review_has_no_review_code(monkeypatch):
    receipts = {RECEIVE_ID: _receipt(RECEIVE_ID, 9)}
    _patch_reads(monkeypatch, receipts=receipts)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)
    assert "review_code" not in result


@pytest.mark.parametrize(
    "overrides",
    [
        {"tax_total": 3},
        {"tax_amount": "3.00"},
        {"tax_total": 3, "tax_amount": "3"},
        {"is_inclusive_tax": False},
        {"is_inclusive_tax": "false"},
        {"shipping_charge": 5},
        {"freight": "5.00"},
        {"shipping_charge": 5, "freight": "5"},
        {"total": 43},
        {"total_amount": "43.00"},
        {"total": 43, "total_amount": "43.00"},
        {
            "tax_total": 3,
            "is_inclusive_tax": False,
            "shipping_charge": 5,
            "total": 43,
        },
    ],
)
async def test_order_financial_fields_match_bill(monkeypatch, overrides):
    order = _order(**overrides)
    _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(result, [RECEIVE_ID])


@pytest.mark.parametrize(
    "overrides",
    [
        {"tax_total": 9},
        {"tax_amount": "2.99"},
        {"is_inclusive_tax": True},
        {"shipping_charge": 6},
        {"freight": "4.99"},
        {"total": 35},
        {"total_amount": "43.01"},
    ],
)
async def test_order_financial_conflict_requires_review(
    monkeypatch, overrides
):
    order = _order(**overrides)
    _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


async def test_order_inclusive_tax_conflict_reported_by_runtime(monkeypatch):
    order = _order(tax_total=9, is_inclusive_tax=True, total=35)
    _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize(
    "bill_overrides, order_overrides",
    [
        ({"tax_total": 0, "total": 40}, {"tax_total": 0}),
        ({"tax_total": 0, "total": 40}, {"tax_amount": "0.00"}),
        ({"shipping_charge": 0, "total": 38}, {"shipping_charge": 0}),
        ({"shipping_charge": 0, "total": 38}, {"freight": "0"}),
    ],
)
async def test_zero_order_financial_fields_match_bill(
    monkeypatch, bill_overrides, order_overrides
):
    bill = _bill(**bill_overrides)
    order = _order(**order_overrides)
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(
        result,
        [RECEIVE_ID],
        expected_total=f"{bill_overrides['total']:.2f}",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"tax_total": "invalid"},
        {"tax_amount": -1},
        {"tax_total": True},
        {"is_inclusive_tax": "maybe"},
        {"shipping_charge": "NaN"},
        {"freight": "invalid"},
        {"total": "invalid"},
        {"total_amount": -1},
    ],
)
async def test_invalid_order_financial_fields_require_review(
    monkeypatch, overrides
):
    order = _order(**overrides)
    _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize(
    "overrides",
    [
        {"tax_total": 3, "tax_amount": 9},
        {"shipping_charge": 5, "freight": 6},
        {"total": 43, "total_amount": 44},
    ],
)
async def test_conflicting_order_financial_aliases_require_review(
    monkeypatch, overrides
):
    order = _order(**overrides)
    _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


async def test_order_financial_matches_do_not_mutate_records(monkeypatch):
    bill = _bill()
    order = _order(
        tax_total=3,
        is_inclusive_tax=False,
        shipping_charge=5,
        total=43,
    )
    receipt = _receipt(RECEIVE_ID, 10)
    original = copy.deepcopy((bill, order, receipt))
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(result, [RECEIVE_ID])
    assert (bill, order, receipt) == original


async def test_mapper_preserves_originals_and_holds_subcent_freight():
    from core.zoho_supplier_review import normalize_supplier_evidence

    records = [_bill(), _order(), [_receipt()]]
    original = copy.deepcopy(records)
    mapped = normalize_supplier_evidence(*records, ORG_ID)
    assert records == original
    assert mapped["invoice"]["invoice_id"] == BILL_ID
    assert mapped["receiving"]["po_id"] == PURCHASEORDER_ID
    records[0].update(shipping_charge="5.001", tax_total="2.999")
    with pytest.raises(ValueError):
        normalize_supplier_evidence(*records, ORG_ID)


async def test_bill_taxes_multiple_decimal_success(monkeypatch):
    bill = _bill(
        taxes=[
            {"tax_name": "GST", "tax_amount": 2.5},
            {"tax_name": "PST", "tax_amount": "0.5"},
        ]
    )
    original = copy.deepcopy(bill)

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_success(result, [RECEIVE_ID])
    assert bill == original


async def test_bill_taxes_inclusive_alias_success(monkeypatch):
    bill = _bill(
        tax_total=None,
        tax_amount=3,
        total=40,
        is_inclusive_tax=True,
        taxes=[
            {"tax_name": "HST", "tax_amount": "1.25"},
            {"tax_name": "GST", "tax_amount": "1.75"},
        ],
    )
    original = copy.deepcopy(bill)

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_success(result, [RECEIVE_ID], expected_total="40.00")
    assert bill == original


async def test_bill_taxes_exact_decimal_sum_success(monkeypatch):
    bill = _bill(
        tax_total=0.3,
        total=40.3,
        taxes=[
            {"tax_name": "GST", "tax_amount": 0.1},
            {"tax_name": "PST", "tax_amount": 0.2},
        ],
    )
    original = copy.deepcopy(bill)

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_success(result, [RECEIVE_ID], expected_total="40.30")
    assert bill == original


@pytest.mark.parametrize("taxes", [None, []])
async def test_bill_taxes_none_or_empty_success(monkeypatch, taxes):
    bill = _bill(taxes=taxes)
    original = copy.deepcopy(bill)

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_success(result, [RECEIVE_ID])
    assert bill == original


async def test_bill_taxes_require_stated_total_review(monkeypatch):
    bill = _bill(
        tax_total=None,
        taxes=[{"tax_name": "GST", "tax_amount": 3}],
    )
    original = copy.deepcopy(bill)

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_review(result)
    assert bill == original


@pytest.mark.parametrize(
    "taxes",
    [
        [{"tax_name": "GST", "tax_amount": 2.5}],
        [
            {"tax_name": "GST", "tax_amount": 1.5},
            {"tax_name": " gst ", "tax_amount": 1.5},
        ],
        [{"tax_name": " ", "tax_amount": 3}],
        [{"tax_name": 7, "tax_amount": 3}],
        [{"tax_name": "GST", "tax_amount": 3, "tax_rate": 5}],
        [{"tax_name": "GST", "tax_amount": True}],
        [{"tax_name": "GST", "tax_amount": -3}],
        [{"tax_name": "GST", "tax_amount": "NaN"}],
        [{"tax_name": "GST", "tax_amount": 1.234}],
        [{"tax_name": "GST", "tax_amount": "1e1000000"}],
        {"tax_name": "GST", "tax_amount": 3},
        ({"tax_name": "GST", "tax_amount": 3},),
        "GST",
        [["GST", 3]],
    ],
)
async def test_bill_taxes_invalid_review(monkeypatch, taxes):
    bill = _bill(taxes=taxes)
    original = copy.deepcopy(bill)

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_review(result)
    assert bill == original


async def test_bill_taxes_do_not_relax_line_tax_rejection(monkeypatch):
    bill = _bill(taxes=[{"tax_name": "GST", "tax_amount": 3}])
    bill["line_items"][0]["tax_name"] = "GST"

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_review(result)


async def test_bill_taxes_do_not_relax_order_tax_rejection(monkeypatch):
    order = _order(taxes=[{"tax_name": "GST", "tax_amount": 3}])

    _patch_reads(monkeypatch, order=order)
    result = await _execute(_args(), _context())

    _assert_review(result)


async def test_bill_taxes_do_not_relax_receipt_tax_rejection(monkeypatch):
    receipts = {
        RECEIVE_ID: _receipt(
            taxes=[{"tax_name": "GST", "tax_amount": 3}]
        )
    }

    _patch_reads(monkeypatch, receipts=receipts)
    result = await _execute(_args(), _context())

    _assert_review(result)


async def test_bill_taxes_reject_mis_cased_summary(monkeypatch):
    bill = _bill(
        Taxes=[{"tax_name": "GST", "tax_amount": "3.01"}],
    )
    original = copy.deepcopy(bill)

    _patch_reads(monkeypatch, bill=bill)
    result = await _execute(_args(), _context())

    _assert_review(result)
    assert bill == original


@pytest.mark.parametrize(
    "second, allowed",
    [("ABC", False), ("DEF", True), (" ABC ", False)],
)
async def test_split_receipt_line_identifiers(monkeypatch, second, allowed):
    receipts = {"11": _receipt("11", 5), "12": _receipt("12", 5)}
    for receipt, line_id in zip(receipts.values(), ["ABC", second]):
        receipt["line_items"][0]["line_item_id"] = line_id
    _patch_reads(monkeypatch, receipts=receipts)

    result = await _execute(_args(receive_ids=("11", "12")), _context())

    if allowed:
        _assert_success(result, ["11", "12"])
    else:
        _assert_review(result)


@pytest.mark.parametrize("target", ["bill", "order", "receipt"])
async def test_duplicate_line_identifiers_require_review(monkeypatch, target):
    bill, order, receipt = _bill(), _order(), _receipt()
    for role, record in (("bill", bill), ("order", order), ("receipt", receipt)):
        first = record["line_items"][0]
        first.update(quantity=5, line_item_id="10")
        record["line_items"].append(
            dict(
                first,
                item_id="item-2",
                line_item_id="10" if target == role else "20",
            )
        )
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(), _context())

    _assert_review(result)


async def test_line_identifier_namespaces_are_independent(monkeypatch):
    bill, order, receipt = _bill(), _order(), _receipt()
    for record in (bill, order, receipt):
        record["line_items"][0]["line_item_id"] = "shared-1"
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(), _context())

    _assert_success(result, [RECEIVE_ID])


async def test_distinct_split_receipt_line_identifiers_success(monkeypatch):
    receive_ids = ("11", "12", "13")
    receipts = {
        "11": _receipt("11", 3),
        "12": _receipt("12", 3),
        "13": _receipt("13", 4),
    }
    for index, receipt in enumerate(receipts.values(), 1):
        receipt["line_items"][0]["line_item_id"] = "receipt-line-%d" % index
    _patch_reads(monkeypatch, receipts=receipts)

    result = await _execute(_args(receive_ids=receive_ids), _context())

    _assert_success(result, receive_ids)


@pytest.mark.parametrize("target", ["bill", "order", "receipt"])
@pytest.mark.parametrize("value", [True, [], {}, "   ", None, "", 1.5, frozenset()])
async def test_malformed_line_identifiers_require_review(
    monkeypatch, target, value
):
    bill, order, receipt = _bill(), _order(), _receipt()
    records = {"bill": bill, "order": order, "receipt": receipt}
    records[target]["line_items"][0]["line_item_id"] = value
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(), _context())

    _assert_review(result)


@pytest.mark.parametrize("target", ["bill", "order", "receipt", "all"])
async def test_omitted_line_identifiers_remain_supported(monkeypatch, target):
    bill, order, receipt = _bill(), _order(), _receipt()
    records = {"bill": bill, "order": order, "receipt": receipt}
    targets = records.values() if target == "all" else [records[target]]
    for record in targets:
        for line in record["line_items"]:
            line.pop("line_item_id", None)
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(), _context())

    _assert_success(result, [RECEIVE_ID])


async def test_omitted_line_identifiers_can_mix_with_explicit_ones(monkeypatch):
    bill, order, receipt = _bill(), _order(), _receipt()
    for record in (bill, order, receipt):
        first = record["line_items"][0]
        first.update(quantity=5, line_item_id="explicit-1")
        second = dict(first, item_id="item-2", quantity=5)
        second.pop("line_item_id", None)
        record["line_items"].append(second)
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(), _context())

    _assert_success(result, [RECEIVE_ID])


def _linked_records():
    bill, order = _bill(), _order()
    bill_line = bill["line_items"][0]
    order_line = order["line_items"][0]
    bill_line.update(line_item_id="100", purchaseorder_item_id="200")
    order_line["line_item_id"] = "200"
    receipts = {"11": _receipt("11", 4), "12": _receipt("12", 6)}
    for receive_id, receipt in receipts.items():
        line = receipt["line_items"][0]
        line.update(
            line_item_id="3" + receive_id,
            bill_line_items=[
                {"bill_item_id": "100", "quantity": line["quantity"]}
            ],
        )
    return bill, order, receipts


@pytest.mark.parametrize(
    "case",
    [
        "good",
        "split",
        "wrong_po",
        "missing_po_target",
        "wrong_bill",
        "missing_bill_target",
        "over",
        "under",
        "malformed",
        "wrong_product",
        "cross",
    ],
)
async def test_bill_and_receipt_line_links(monkeypatch, case):
    bill, order, receipts = _linked_records()
    bill_line = bill["line_items"][0]
    order_line = order["line_items"][0]
    if case == "good":
        for receipt in receipts.values():
            receipt["line_items"][0].pop("bill_line_items")
    elif case == "wrong_po":
        bill_line["purchaseorder_item_id"] = "201"
    elif case == "missing_po_target":
        order_line.pop("line_item_id")
    elif case == "wrong_bill":
        receipts["12"]["line_items"][0]["bill_line_items"][0][
            "bill_item_id"
        ] = "101"
    elif case == "missing_bill_target":
        bill_line.pop("line_item_id")
    elif case == "over":
        receipts["12"]["line_items"][0]["bill_line_items"][0][
            "quantity"
        ] = 7
    elif case == "under":
        receipts["12"]["line_items"][0]["bill_line_items"][0][
            "quantity"
        ] = 5
    elif case == "malformed":
        receipts["12"]["line_items"][0]["bill_line_items"] = "100"
    elif case == "wrong_product":
        receipts["12"]["line_items"][0]["item_id"] = "item-2"
    elif case == "cross":
        bill_line["quantity"] = order_line["quantity"] = 4
        bill["line_items"].append(
            dict(
                bill_line,
                item_id="item-2",
                quantity=6,
                line_item_id="101",
                purchaseorder_item_id="201",
            )
        )
        order["line_items"].append(
            dict(order_line, item_id="item-2", quantity=6, line_item_id="201")
        )
        receipts["12"]["line_items"][0]["item_id"] = "item-2"

    _patch_reads(monkeypatch, bill=bill, order=order, receipts=receipts)
    result = await _execute(_args(receive_ids=list(receipts)), _context())

    if case in ("good", "split"):
        _assert_success(result, list(receipts))
    else:
        _assert_review(result)


@pytest.mark.parametrize(
    "case, expected",
    [
        ("empty_list", "success"),
        ("null", "success"),
        ("empty_po", "success"),
        ("malformed", "review"),
        ("repeated", "review"),
        ("ambiguous", "review"),
        ("missing_target", "review"),
        ("wrong_quantity", "review"),
    ],
)
async def test_bill_line_link_validation(monkeypatch, case, expected):
    bill, order, receipts = _linked_records()
    line = receipts["11"]["line_items"][0]
    bill_line = bill["line_items"][0]
    if case == "empty_list":
        line["bill_line_items"] = []
    elif case == "null":
        line["bill_line_items"] = None
    elif case == "empty_po":
        bill_line["purchaseorder_item_id"] = ""
    elif case == "malformed":
        line["bill_line_items"] = [{"bill_item_id": "100"}]
    elif case == "repeated":
        line["bill_line_items"] = [
            {"bill_item_id": "100", "quantity": 4},
            {"bill_item_id": "100", "quantity": 4},
        ]
    elif case == "ambiguous":
        bill_line["quantity"] = 4
        order["line_items"][0]["quantity"] = 4
        bill["line_items"].append(
            dict(
                bill_line,
                quantity=6,
                line_item_id="101",
                purchaseorder_item_id="201",
            )
        )
        order["line_items"].append(
            dict(order["line_items"][0], quantity=6, line_item_id="201")
        )
        line["bill_line_items"] = [
            {"bill_item_id": "100", "quantity": 4},
            {"bill_item_id": "101", "quantity": 4},
        ]
    elif case == "missing_target":
        line["bill_line_items"] = [{"bill_item_id": "999", "quantity": 4}]
    elif case == "wrong_quantity":
        line["bill_line_items"] = [{"bill_item_id": "100", "quantity": 5}]

    _patch_reads(monkeypatch, bill=bill, order=order, receipts=receipts)
    result = await _execute(_args(receive_ids=list(receipts)), _context())

    if expected == "success":
        _assert_success(result, list(receipts))
    else:
        _assert_review(result)


async def test_line_link_failures_use_exact_review_messages():
    from core.zoho_supplier_review import normalize_supplier_evidence

    bill, order, receipts = _linked_records()
    order["line_items"][0]["line_item_id"] = "201"
    records = (bill, order, list(receipts.values()))
    original = copy.deepcopy(records)
    with pytest.raises(ValueError) as exc:
        normalize_supplier_evidence(*records, ORG_ID)
    assert str(exc.value) == "bill purchase order line link requires review"
    assert "200" not in str(exc.value)
    assert records == original

    bill, order, receipts = _linked_records()
    receipts["11"]["line_items"][0]["bill_line_items"][0][
        "bill_item_id"
    ] = "missing-line"
    records = (bill, order, list(receipts.values()))
    original = copy.deepcopy(records)
    with pytest.raises(ValueError) as exc:
        normalize_supplier_evidence(*records, ORG_ID)
    assert str(exc.value) == "receipt bill line link requires review"
    assert "missing-line" not in str(exc.value)
    assert records == original


@pytest.mark.parametrize(
    "order_overrides",
    [
        {"bills": [{"bill_id": "999"}]},
        {"purchasereceives": [{"receive_id": "999"}]},
    ],
    ids=["bills", "purchasereceives"],
)
async def test_order_linked_id_set_mismatch_requires_review(
    monkeypatch, order_overrides
):
    order = _order(**order_overrides)
    calls = _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)
    assert calls


async def test_order_bills_matching_numeric_ids_success(monkeypatch):
    bill = _bill(bill_number=501, total="43.00")
    order = _order(
        billed_status=1,
        bills=[
            {
                "bill_id": 501,
                "bill_number": 501,
                "organization_id": 123,
                "vendor_id": VENDOR_ID,
                "currency_code": "CAD",
                "purchaseorder_id": 601,
                "total": "43.00",
            }
        ],
    )
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(result, [RECEIVE_ID])


@pytest.mark.parametrize(
    "bills",
    [
        [],
        None,
        "501",
        [{"bill_id": "501"}, {"bill_id": "501"}],
        [{"bill_id": "501", "status": "void"}],
        [{}],
        [{"bill_id": True}],
        [{"bill_id": "501"}, {"bill_id": "999"}],
    ],
    ids=[
        "empty", "null", "malformed", "duplicate", "void", "missing-id",
        "boolean-id", "extra-id",
    ],
)
async def test_order_bills_invalid_require_review(monkeypatch, bills):
    order = _order(bills=bills)
    _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize(
    "linked",
    [
        {"bill_number": "B-2"},
        {"total": 44},
        {"total": "invalid"},
    ],
    ids=["number", "total", "malformed-total"],
)
async def test_order_bill_number_or_total_mismatch_requires_review(
    monkeypatch, linked
):
    bill = _bill(bill_number="B-1")
    order = _order(bills=[dict({"bill_id": BILL_ID}, **linked)])
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


async def test_order_purchasereceives_match_split_receipts_numeric_ids(
    monkeypatch,
):
    receive_ids = ("11", "12", "13")
    receipts = {
        "11": _receipt("11", 3),
        "12": _receipt("12", 3),
        "13": _receipt("13", 4),
    }
    order = _order(
        purchasereceives=[
            {"receive_id": 13},
            {"receipt_id": 11},
            {"purchase_receive_id": "12"},
        ]
    )
    _patch_reads(monkeypatch, order=order, receipts=receipts)

    result = await _execute(_args(receive_ids=receive_ids), _context())

    _assert_success(result, list(receive_ids))


@pytest.mark.parametrize(
    "receives",
    [
        [],
        None,
        "11",
        [{"receive_id": "11"}, {"receive_id": "11"}],
        [{"receive_id": "11", "status": "void"}],
        [{}],
        [{"receive_id": "11"}, {"receive_id": "12"}],
    ],
    ids=[
        "empty", "null", "malformed", "duplicate", "void", "missing-id",
        "extra-id",
    ],
)
async def test_order_purchasereceives_invalid_require_review(
    monkeypatch, receives
):
    order = _order(purchasereceives=receives)
    _patch_reads(monkeypatch, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize(
    "receives, expected",
    [
        ([{"receive_id": "11"}], "review"),
        ([{"receive_id": "11"}, {"receive_id": "12"}], "review"),
        (
            [
                {"receive_id": "12"},
                {"receive_id": "11"},
                {"receive_id": "13"},
            ],
            "success",
        ),
        (
            [
                {"receive_id": "11"},
                {"receive_id": "12"},
                {"receive_id": "14"},
            ],
            "review",
        ),
    ],
    ids=["missing", "subset", "shuffled-match", "wrong-extra"],
)
async def test_order_purchasereceive_set_must_match_split_receipts(
    monkeypatch, receives, expected
):
    receive_ids = ("11", "12", "13")
    receipts = {
        "11": _receipt("11", 3),
        "12": _receipt("12", 3),
        "13": _receipt("13", 4),
    }
    order = _order(purchasereceives=receives)
    _patch_reads(monkeypatch, order=order, receipts=receipts)

    result = await _execute(_args(receive_ids=receive_ids), _context())

    if expected == "success":
        _assert_success(result, list(receive_ids))
    else:
        _assert_review(result)


@pytest.mark.parametrize("target", ["bill", "order"])
@pytest.mark.parametrize(
    "key, value",
    [
        ("discount_setting", "flat"),
        ("tds_calculation_type", "tds_item_level"),
        ("tax_rounding", "entity_level"),
        ("track_discount_in_account", True),
        ("track_discount_in_account", False),
        ("adjustment_description", "Allocated freight adjustment"),
        ("adjustment_description", ""),
        ("is_discount_before_tax", True),
        ("is_discount_before_tax", False),
        ("tax_override_preference", "no_override"),
    ],
)
async def test_bill_order_header_nonfinancial_metadata_supported(
    monkeypatch, target, key, value
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order)[key] = value
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(result, [RECEIVE_ID])


@pytest.mark.parametrize("target", ["bill", "order"])
@pytest.mark.parametrize(
    "key, value",
    [
        ("discount_setting", "percentage"),
        ("discount_setting", "flat "),
        ("discount_setting", 0),
        ("discount_setting", True),
        ("tds_calculation_type", "based_on_item"),
        ("tds_calculation_type", "based_on_entity"),
        ("tds_calculation_type", "entity_level"),
        ("tds_calculation_type", "item_level"),
        ("tds_calculation_type", "manual"),
        ("tds_calculation_type", "TDS_ITEM_LEVEL"),
        ("tds_calculation_type", " tds_item_level"),
        ("tds_calculation_type", 0),
        ("tds_calculation_type", 1),
        ("tds_calculation_type", True),
        ("tds_calculation_type", ["tds_item_level"]),
        ("tax_rounding", "item_level"),
        ("track_discount_in_account", 1),
        ("track_discount_in_account", "true"),
        ("adjustment_description", 5),
        ("adjustment_description", True),
        ("adjustment_description", ["freight"]),
        ("is_discount_before_tax", 1),
        ("is_discount_before_tax", "false"),
        ("tax_override_preference", "override"),
        ("tax_override_preference", "No_Override"),
        ("tax_override_preference", False),
    ],
)
async def test_bill_order_header_malformed_nonfinancial_metadata_requires_review(
    monkeypatch, target, key, value
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order)[key] = value
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize("target", ["bill", "order"])
@pytest.mark.parametrize(
    "key, value",
    [
        ("tax_type", "tax"),
        ("product_tax_category", {}),
        ("product_tax_category", {"description": "Standard supplies"}),
        ("product_tax_category", {"tax_category_code": "STD"}),
        ("product_tax_category", {"tax_category_name": "Standard"}),
        (
            "product_tax_category",
            {
                "description": "Standard supplies",
                "tax_category_code": "STD",
                "tax_category_name": "Standard",
            },
        ),
        (
            "product_tax_category",
            {
                "description": "",
                "tax_category_code": "",
                "tax_category_name": "",
            },
        ),
    ],
)
async def test_bill_order_line_nonfinancial_metadata_supported(
    monkeypatch, target, key, value
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order)["line_items"][0][key] = value
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(result, [RECEIVE_ID])


@pytest.mark.parametrize("target", ["bill", "order"])
@pytest.mark.parametrize(
    "key, value",
    [
        ("tax_type", "invalid"),
        ("tax_type", "tds"),
        ("tax_type", "Tax"),
        ("tax_type", " tax"),
        ("tax_type", 0),
        ("tax_type", 1),
        ("tax_type", True),
        ("tax_type", ["tax"]),
        ("product_tax_category", "cat"),
        ("product_tax_category", ["cat"]),
        ("product_tax_category", {"id": "cat-1"}),
        ("product_tax_category", {"name": "Standard"}),
        ("product_tax_category", {"id": "cat-1", "name": "Standard"}),
        ("product_tax_category", {"id": 123, "name": "Standard"}),
        ("product_tax_category", {"description": "x", "extra": "x"}),
        ("product_tax_category", {"tax_id": "cat-1"}),
        ("product_tax_category", {"description": {"nested": "x"}}),
        ("product_tax_category", {"tax_category_name": ["Standard"]}),
        ("product_tax_category", {"description": True}),
        ("product_tax_category", {"tax_category_code": -1}),
        ("product_tax_category", {"tax_category_name": 5}),
        ("product_tax_category", {"tax_category_code": float("nan")}),
        ("product_tax_category", {"tax_category_code": None}),
        ("product_tax_category", {1: "Standard"}),
        (
            "product_tax_category",
            {"tax_category_code": "cat-1", "tax_amount": 0},
        ),
    ],
)
async def test_bill_order_line_malformed_nonfinancial_metadata_requires_review(
    monkeypatch, target, key, value
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order)["line_items"][0][key] = value
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize("target", ["bill", "order"])
@pytest.mark.parametrize(
    "key",
    [
        "discount_setting",
        "tds_calculation_type",
        "tax_rounding",
        "track_discount_in_account",
        "adjustment_description",
        "is_discount_before_tax",
        "tax_override_preference",
    ],
)
@pytest.mark.parametrize(
    "value",
    [None, "", "   ", [], {}],
    ids=["null", "empty-string", "blank-string", "empty-list", "empty-dict"],
)
async def test_bill_order_header_blank_null_or_empty_metadata_is_benign(
    monkeypatch, target, key, value
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order)[key] = value
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(result, [RECEIVE_ID])


@pytest.mark.parametrize("target", ["bill", "order"])
@pytest.mark.parametrize("key", ["tax_type", "product_tax_category"])
@pytest.mark.parametrize(
    "value",
    [None, "", "   ", [], {}],
    ids=["null", "empty-string", "blank-string", "empty-list", "empty-dict"],
)
async def test_bill_order_line_blank_null_or_empty_metadata_is_benign(
    monkeypatch, target, key, value
):
    bill, order = _bill(), _order()
    (bill if target == "bill" else order)["line_items"][0][key] = value
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_success(result, [RECEIVE_ID])


@pytest.mark.parametrize(
    "target",
    [
        "receipt_header",
        "receipt_line",
        "bill_header_line_metadata",
        "order_header_line_metadata",
        "bill_line_header_metadata",
        "order_line_header_metadata",
    ],
)
async def test_metadata_only_supported_in_exact_bill_order_scope(
    monkeypatch, target
):
    bill, order, receipt = _bill(), _order(), _receipt()
    header_metadata = {
        "discount_setting": "flat",
        "tds_calculation_type": "tds_item_level",
        "tax_rounding": "entity_level",
        "track_discount_in_account": False,
        "adjustment_description": "",
        "is_discount_before_tax": False,
        "tax_override_preference": "no_override",
    }
    line_metadata = {
        "tax_type": "tax",
        "product_tax_category": {"tax_category_code": "cat-1"},
    }
    if target == "receipt_header":
        receipt.update(header_metadata)
    elif target == "receipt_line":
        receipt["line_items"][0].update(line_metadata)
    elif target == "bill_header_line_metadata":
        bill.update(line_metadata)
    elif target == "order_header_line_metadata":
        order.update(line_metadata)
    elif target == "bill_line_header_metadata":
        bill["line_items"][0].update(header_metadata)
    else:
        order["line_items"][0].update(header_metadata)
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize(
    "target, key",
    [
        ("receipt_header", "tds_calculation_type"),
        ("receipt_line", "tax_type"),
        ("bill_header_line_metadata", "tax_type"),
        ("order_header_line_metadata", "product_tax_category"),
        ("bill_line_header_metadata", "tds_calculation_type"),
        ("order_line_header_metadata", "discount_setting"),
    ],
)
@pytest.mark.parametrize(
    "value",
    [None, "", "   ", [], {}],
    ids=["null", "empty-string", "blank-string", "empty-list", "empty-dict"],
)
async def test_blank_null_or_empty_metadata_still_rejected_outside_scope(
    monkeypatch, target, key, value
):
    bill, order, receipt = _bill(), _order(), _receipt()
    if target == "receipt_header":
        receipt[key] = value
    elif target == "receipt_line":
        receipt["line_items"][0][key] = value
    elif target == "bill_header_line_metadata":
        bill[key] = value
    elif target == "order_header_line_metadata":
        order[key] = value
    elif target == "bill_line_header_metadata":
        bill["line_items"][0][key] = value
    else:
        order["line_items"][0][key] = value
    _patch_reads(
        monkeypatch,
        bill=bill,
        order=order,
        receipts={RECEIVE_ID: receipt},
    )

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize(
    "target, key, value",
    [
        ("header", "Discount_Setting", "flat"),
        ("header", "TDS_Calculation_Type", "tds_item_level"),
        ("header", "Tax_Rounding", "entity_level"),
        ("header", "Track_Discount_In_Account", False),
        ("header", "Adjustment_Description", "x"),
        ("header", "Is_Discount_Before_Tax", False),
        ("header", "Tax_Override_Preference", "no_override"),
        ("line", "Tax_Type", "tax"),
        ("line", "Product_Tax_Category", {}),
    ],
)
async def test_miscased_metadata_requires_review(
    monkeypatch, target, key, value
):
    bill = _bill()
    if target == "header":
        bill[key] = value
    else:
        bill["line_items"][0][key] = value
    _patch_reads(monkeypatch, bill=bill)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)


@pytest.mark.parametrize(
    "target, field, value",
    [
        ("bill_header", "discount", 1),
        ("bill_header", "discount_amount", 1),
        ("bill_header", "adjustment", 1),
        ("bill_header", "adjustment_amount", 1),
        ("bill_header", "tds_amount", 1),
        ("bill_header", "tax_rounding_amount", 1),
        ("order_header", "discount", 1),
        ("order_header", "adjustment_amount", 1),
        ("order_header", "tds_amount", 1),
        ("order_header", "tax_override_extra", 1),
        ("bill_line", "discount", 1),
        ("bill_line", "discount_amount", 1),
        ("bill_line", "adjustment", 1),
        ("bill_line", "tax_amount", 1),
        ("bill_line", "tax_percentage", 5),
        ("bill_line", "tds_amount", 1),
        ("bill_line", "tax_type_code", "tax"),
        ("order_line", "discount", 1),
        ("order_line", "adjustment_amount", 1),
        ("order_line", "tax_amount", 1),
        ("order_line", "tax_type_code", "tax"),
    ],
)
async def test_metadata_does_not_relax_financial_or_unknown_field_rejection(
    monkeypatch, target, field, value
):
    bill, order = _bill(), _order()
    header_metadata = {
        "discount_setting": "flat",
        "tds_calculation_type": "tds_item_level",
        "tax_rounding": "entity_level",
        "track_discount_in_account": False,
        "adjustment_description": "adjustment",
        "is_discount_before_tax": False,
        "tax_override_preference": "no_override",
    }
    line_metadata = {
        "tax_type": "tax",
        "product_tax_category": {
            "description": "Standard supplies",
            "tax_category_code": "cat-1",
            "tax_category_name": "Standard",
        },
    }
    if target == "bill_header":
        bill.update(header_metadata)
        bill[field] = value
    elif target == "order_header":
        order.update(header_metadata)
        order[field] = value
    elif target == "bill_line":
        bill["line_items"][0].update(line_metadata)
        bill["line_items"][0][field] = value
    else:
        order["line_items"][0].update(line_metadata)
        order["line_items"][0][field] = value
    _patch_reads(monkeypatch, bill=bill, order=order)

    result = await _execute(_args(receive_ids=(RECEIVE_ID,)), _context())

    _assert_review(result)
