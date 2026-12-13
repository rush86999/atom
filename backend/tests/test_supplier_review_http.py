"""Verify supplier review from registered action down to both HTTP clients."""
from unittest.mock import AsyncMock

import httpx
import pytest

import core.connected_actions  # noqa: F401
from core.action_registry import action_registry
from integrations import zoho_books_service as books
from integrations.zoho_inventory_service import zoho_inventory_service as inventory

_OMITTED = object()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "second_quantity, second_fields, expected_review_code, order_line_fields",
    [
        (1.25, {}, None, {}),
        (1, {}, None, {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99"}]}, None, {}),
        (1.25, {"is_billed": False, "bills": [],
                "line_items": [{"item_id": "21", "unit": "kg",
                                "quantity": 1.25, "rate": 17.5,
                                "line_item_id": "line-44"}]}, None, {}),
        (1.25, {"is_billed": False, "bills": []},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"is_billed": "", "bills": []},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"is_billed": None, "bills": []},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": "billed", "is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99"}]},
         None, {}),
        (1.25, {"billed_status": " BILLED ",
                "bills": [{"bill_id": "11", "organization_id": "99"}]},
         None, {}),
        (1.25, {"billed_status": "unbilled", "is_billed": False, "bills": [],
                "line_items": [{"item_id": "21", "unit": "kg",
                                "quantity": 1.25, "rate": 17.5,
                                "line_item_id": "line-44"}]}, None, {}),
        (1.25, {"billed_status": " UNBILLED ", "bills": [],
                "line_items": [{"item_id": "21", "unit": "kg",
                                "quantity": 1.25, "rate": 17.5,
                                "line_item_id": "line-44"}]}, None, {}),
        (1.25, {"billed_status": "partially_billed",
                "bills": [{"bill_id": "11", "organization_id": "99"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": "unknown"},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": ""}, "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": None}, "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": 1}, "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": "billed", "bills": []},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": "billed", "is_billed": False,
                "bills": [{"bill_id": "11", "organization_id": "99"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": "unbilled", "is_billed": True, "bills": []},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": "unbilled",
                "bills": [{"bill_id": "11", "organization_id": "99"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"billed_status": "unbilled", "bills": []},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"is_void": True}, "receipt_void", {}),
        (1.25, {"deleted": True}, "receipt_void", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "status": "void"}]}, "receipt_void", {}),
        (1.25, {"bills": [{"bill_id": "12", "organization_id": "99"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99"},
                          {"bill_id": "11", "organization_id": "99"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{}]}, "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": "not-a-list"}, "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "98"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"is_billed": True}, "receipt_bill_link_mismatch", {}),
        (1.25, {"is_billed": True, "bills": []},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": "38.00", "balance": 0}]}, None, {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": 38.01, "balance": 0}]},
         "receipt_bill_total_mismatch", {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": 37.99, "balance": 0}]},
         "receipt_bill_total_mismatch", {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": 0, "balance": 0}]},
         "receipt_bill_total_mismatch", {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": True, "balance": 0}]},
         "receipt_bill_total_mismatch", {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": None, "balance": 0}]},
         "receipt_bill_total_mismatch", {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": "invalid", "balance": 0}]},
         "receipt_bill_total_mismatch", {}),
        (1.25, {"is_billed": True,
                "bills": [{"bill_id": "11", "organization_id": "99",
                           "total": "38.001", "balance": 0}]},
         "receipt_bill_total_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "vendor_id": "42"}]}, None, {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "vendor_id": "43"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "currency_code": "CAD"}]}, None, {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "currency": "CAD"}]}, None, {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "currency_code": "USD"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "currency_code": "CAD", "currency": "USD"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "purchaseorder_id": "22"}]}, None, {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "purchaseorder_id": "23"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "purchaseorder_id": "22",
                           "purchase_order_id": "23"}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "purchaseorders": [{"purchaseorder_id": "22"}]}]},
         None, {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "purchaseorders": [{"purchaseorder_id": "23"}]}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"bills": [{"bill_id": "11", "organization_id": "99",
                           "purchaseorders": []}]},
         "receipt_bill_link_mismatch", {}),
        (1.25, {"total_quantity_received": "1.250"}, None, {}),
        (1.25, {"total_quantity_received": 2},
         "receipt_quantity_total_mismatch", {}),
        (1.25, {"total_quantity_received": "not-a-number"},
         "receipt_quantity_total_mismatch", {}),
        (1.25, {"total_quantity_received": None},
         "receipt_quantity_total_mismatch", {}),
        (1.25, {"total_quantity_received": True},
         "receipt_quantity_total_mismatch", {}),
        (1.25, {"total_quantity_received": 0},
         "receipt_quantity_total_mismatch", {}),
        (1.25, {"line_items": [{"item_id": "21", "unit": "kg",
                                "quantity": 1.25, "rate": 17.5,
                                "line_item_id": "line-44",
                                "bill_line_items": [{"bill_item_id": "999",
                                                     "quantity": 1.25}]}]},
         "receipt_bill_line_link", {}),
        (1.25, {"line_items": [{"item_id": "21", "unit": "kg",
                                "quantity": 1.25, "rate": 17.5,
                                "line_item_id": "line-33",
                                "bill_line_items": [{"bill_item_id": "line-11",
                                                     "quantity": 1.25}]}]},
         "receipt_line_identity", {}),
        (1.25, {"line_items": [{"item_id": "21", "unit": "kg",
                                "quantity": 1.25, "rate": 17.5,
                                "line_item_id": None,
                                "bill_line_items": [{"bill_item_id": "line-11",
                                                     "quantity": 1.25}]}]},
         "receipt_line_identity", {}),
        (1.25, {}, None, {"quantity_received": "2.00"}),
        (1.25, {}, None, {"quantity_received": 2}),
        (1.25, {}, "order_received_quantity_mismatch",
         {"quantity_received": 1}),
        (1.25, {}, "order_received_quantity_mismatch",
         {"quantity_received": 0}),
        (1.25, {}, "order_received_quantity_mismatch",
         {"quantity_received": 3}),
        (1.25, {}, "order_received_quantity_mismatch",
         {"quantity_received": True}),
        (1.25, {}, "order_received_quantity_mismatch",
         {"quantity_received": None}),
        (1.25, {}, "order_received_quantity_mismatch",
         {"quantity_received": "unknown"}),
    ],
)
async def test_supplier_review_reads_both_services(
        monkeypatch, second_quantity, second_fields, expected_review_code,
        order_line_fields):
    shared = {"vendor_id": "42", "currency_code": "CAD"}
    product = {"item_id": "21", "unit": "kg"}
    order_line_id = "line-22"
    bill_line_id = "line-11"
    order_lines = [dict(product, quantity=2, rate=17.50, item_total=35,
                        line_item_id=order_line_id)]
    order_lines[0].update(order_line_fields)
    bill_lines = [dict(product, quantity=2, rate=17.50, item_total=35,
                       line_item_id=bill_line_id,
                       purchaseorder_item_id=order_line_id)]
    bill = dict(shared, bill_id="11", purchaseorders=[{"purchaseorder_id": "22"}],
                line_items=bill_lines, tax_total=3, total=38,
                is_inclusive_tax=False)
    order = dict(shared, purchaseorder_id=22, line_items=order_lines)
    records = {
        "/books/v3/bills/11": {"bill": bill},
        "/inventory/v1/purchaseorders/22": {"purchaseorder": order},
    }
    for rid, qty in [("33", 0.75), ("44", second_quantity)]:
        receive = dict(
            receive_id=rid, purchaseorder_id="22", status="received",
            vendor_id="42", line_items=[dict(
                product, quantity=qty, rate=17.5,
                line_item_id="line-%s" % rid,
                bill_line_items=[dict(bill_item_id=bill_line_id,
                                      quantity=qty)])])
        if rid == "44":
            receive.update(second_fields)
        records[f"/inventory/v1/purchasereceives/{rid}"] = {
            "purchase_receive": receive}
    seen = []

    def respond(request):
        assert request.method == "GET"
        assert request.url.host == "www.zohoapis.ca"
        assert request.url.params["organization_id"] == "99"
        seen.append(request.url.path)
        return httpx.Response(200, json=dict(code=0, **records[request.url.path]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        service = object.__new__(books.ZohoBooksService)
        service.base_url = "https://www.zohoapis.ca/books/v3"
        service.client = client
        monkeypatch.setattr(service, "_get_active_token", AsyncMock(return_value="synthetic"))
        monkeypatch.setattr(books, "ZohoBooksService", lambda *a: service)
        monkeypatch.setattr(inventory, "_get_active_token", AsyncMock(return_value="synthetic"))
        monkeypatch.setattr(inventory, "_inventory_base", AsyncMock(
            return_value="https://www.zohoapis.ca/inventory/v1"))
        monkeypatch.setattr(inventory, "client", client)
        result = await action_registry.execute_action(
            "connected.books.review_supplier_bill",
            dict(organization_id="99", bill_id="11", purchaseorder_id="22",
                 receive_ids=["33", "44"]),
            dict(user_id="user", tenant_id="tenant", workspace_id="workspace",
                 organization_id="99"))
    assert sorted(seen) == sorted(records)
    if expected_review_code is not None:
        assert result["status"] == "error"
        assert result["error_kind"] == "review_required"
        assert result["review_code"] == expected_review_code
        assert not result.get("read_receipt")
    elif second_quantity == 1:
        assert result["status"] == "error"
        assert result["error_kind"] == "review_required"
        assert not result.get("read_receipt")
    else:
        assert result["status"] == "success", result
        assert result["data"]["total"] == "38.00"
        assert result["data"]["currency"] == "CAD"
        assert "bill" not in result["data"]
        assert {str(r["resource_id"]) for r in result["data"]["sources"]} == {
            "11", "22", "33", "44"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "books_bill_number, linked_bill_number, expected_review_code",
    [
        ("A-001", "A-001", None),
        ("00123", "00123", None),
        (" A-001 ", "A-001", None),
        ("A-001", _OMITTED, None),
        (_OMITTED, "A-002", None),
        ("A-001", "A-002", "receipt_bill_link_mismatch"),
        ("00123", "123", "receipt_bill_link_mismatch"),
        ("A-001", "a-001", "receipt_bill_link_mismatch"),
        ("A-001", True, "receipt_bill_link_mismatch"),
        (True, "A-001", "receipt_bill_link_mismatch"),
    ],
)
async def test_supplier_review_matches_optional_bill_number(
        monkeypatch, books_bill_number, linked_bill_number,
        expected_review_code):
    shared = {"vendor_id": "42", "currency_code": "CAD"}
    product = {"item_id": "21", "unit": "kg"}
    order_line_id = "line-22"
    bill_line_id = "line-11"
    order_lines = [dict(product, quantity=2, rate=17.50, item_total=35,
                        line_item_id=order_line_id)]
    bill_lines = [dict(product, quantity=2, rate=17.50, item_total=35,
                       line_item_id=bill_line_id,
                       purchaseorder_item_id=order_line_id)]
    bill = dict(shared, bill_id="11", purchaseorders=[{"purchaseorder_id": "22"}],
                line_items=bill_lines, tax_total=3, total=38,
                is_inclusive_tax=False)
    if books_bill_number is not _OMITTED:
        bill["bill_number"] = books_bill_number
    order = dict(shared, purchaseorder_id=22, line_items=order_lines)
    linked = {"bill_id": "11", "organization_id": "99"}
    if linked_bill_number is not _OMITTED:
        linked["bill_number"] = linked_bill_number
    receive = dict(
        receive_id="33", purchaseorder_id="22", status="received",
        vendor_id="42", is_billed=True, bills=[linked],
        line_items=[dict(
            product, quantity=2, rate=17.5, line_item_id="line-33",
            bill_line_items=[dict(bill_item_id=bill_line_id,
                                  quantity=2)])])
    records = {
        "/books/v3/bills/11": {"bill": bill},
        "/inventory/v1/purchaseorders/22": {"purchaseorder": order},
        "/inventory/v1/purchasereceives/33": {"purchase_receive": receive},
    }
    seen = []

    def respond(request):
        assert request.method == "GET"
        assert request.url.host == "www.zohoapis.ca"
        assert request.url.params["organization_id"] == "99"
        seen.append(request.url.path)
        return httpx.Response(200, json=dict(code=0, **records[request.url.path]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        service = object.__new__(books.ZohoBooksService)
        service.base_url = "https://www.zohoapis.ca/books/v3"
        service.client = client
        monkeypatch.setattr(service, "_get_active_token", AsyncMock(return_value="synthetic"))
        monkeypatch.setattr(books, "ZohoBooksService", lambda *a: service)
        monkeypatch.setattr(inventory, "_get_active_token", AsyncMock(return_value="synthetic"))
        monkeypatch.setattr(inventory, "_inventory_base", AsyncMock(
            return_value="https://www.zohoapis.ca/inventory/v1"))
        monkeypatch.setattr(inventory, "client", client)
        result = await action_registry.execute_action(
            "connected.books.review_supplier_bill",
            dict(organization_id="99", bill_id="11", purchaseorder_id="22",
                 receive_ids=["33"]),
            dict(user_id="user", tenant_id="tenant", workspace_id="workspace",
                 organization_id="99"))
    assert sorted(seen) == sorted(records)
    if expected_review_code is None:
        assert result["status"] == "success", result
        assert result["data"]["total"] == "38.00"
        assert result["data"]["currency"] == "CAD"
        assert "bill" not in result["data"]
        assert {str(r["resource_id"]) for r in result["data"]["sources"]} == {
            "11", "22", "33"}
    else:
        assert result["status"] == "error"
        assert result["error_kind"] == "review_required"
        assert result["review_code"] == expected_review_code
        assert not result.get("read_receipt")


async def _review_supplier_order_links(
        monkeypatch, order_bills, order_purchasereceives):
    shared = {"vendor_id": "42", "currency_code": "CAD"}
    product = {"item_id": "21", "unit": "kg"}
    order_line_id = "line-22"
    bill_line_id = "line-11"
    order_lines = [dict(product, quantity=2, rate=17.50, item_total=35,
                        line_item_id=order_line_id)]
    bill_lines = [dict(product, quantity=2, rate=17.50, item_total=35,
                       line_item_id=bill_line_id,
                       purchaseorder_item_id=order_line_id)]
    bill = dict(shared, bill_id="11",
                purchaseorders=[{"purchaseorder_id": "22"}],
                line_items=bill_lines, tax_total=3, total=38,
                is_inclusive_tax=False)
    order = dict(shared, purchaseorder_id=22, line_items=order_lines,
                 bills=order_bills, purchasereceives=order_purchasereceives)
    records = {
        "/books/v3/bills/11": {"bill": bill},
        "/inventory/v1/purchaseorders/22": {"purchaseorder": order},
    }
    for rid, qty in [("33", 0.75), ("44", 1.25)]:
        receive = dict(
            receive_id=rid, purchaseorder_id="22", status="received",
            vendor_id="42", line_items=[dict(
                product, quantity=qty, rate=17.5,
                line_item_id="line-%s" % rid,
                bill_line_items=[dict(bill_item_id=bill_line_id,
                                      quantity=qty)])])
        records[f"/inventory/v1/purchasereceives/{rid}"] = {
            "purchase_receive": receive}
    seen = []

    def respond(request):
        assert request.method == "GET"
        assert request.url.host == "www.zohoapis.ca"
        assert request.url.params["organization_id"] == "99"
        seen.append(request.url.path)
        return httpx.Response(200, json=dict(code=0, **records[request.url.path]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        service = object.__new__(books.ZohoBooksService)
        service.base_url = "https://www.zohoapis.ca/books/v3"
        service.client = client
        monkeypatch.setattr(service, "_get_active_token", AsyncMock(return_value="synthetic"))
        monkeypatch.setattr(books, "ZohoBooksService", lambda *a: service)
        monkeypatch.setattr(inventory, "_get_active_token", AsyncMock(return_value="synthetic"))
        monkeypatch.setattr(inventory, "_inventory_base", AsyncMock(
            return_value="https://www.zohoapis.ca/inventory/v1"))
        monkeypatch.setattr(inventory, "client", client)
        result = await action_registry.execute_action(
            "connected.books.review_supplier_bill",
            dict(organization_id="99", bill_id="11", purchaseorder_id="22",
                 receive_ids=["33", "44"]),
            dict(user_id="user", tenant_id="tenant", workspace_id="workspace",
                 organization_id="99"))
    return result, seen, records


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "order_bills, order_purchasereceives, expected_review_code",
    [
        ([{"bill_id": "11", "total": 38}],
         [{"receive_id": 44}, {"receive_id": 33}], None),
        ([{"bill_id": "12", "total": 38}],
         [{"receive_id": 44}, {"receive_id": 33}],
         "order_bill_link_mismatch"),
        ([{"bill_id": "11", "total": 39}],
         [{"receive_id": 44}, {"receive_id": 33}],
         "order_bill_link_mismatch"),
        ([{"bill_id": "11", "total": 38}],
         [{"receive_id": 44}], "order_receipt_link_mismatch"),
    ],
)
async def test_supplier_review_matches_order_links(
        monkeypatch, order_bills, order_purchasereceives, expected_review_code):
    result, seen, records = await _review_supplier_order_links(
        monkeypatch, order_bills, order_purchasereceives)
    assert sorted(seen) == sorted(records)
    if expected_review_code is None:
        assert result["status"] == "success", result
        assert result["data"]["total"] == "38.00"
        assert result["data"]["currency"] == "CAD"
        assert "bill" not in result["data"]
        assert {str(r["resource_id"]) for r in result["data"]["sources"]} == {
            "11", "22", "33", "44"}
    else:
        assert result["status"] == "error"
        assert result["error_kind"] == "review_required"
        assert result["review_code"] == expected_review_code
        assert not result.get("read_receipt")
