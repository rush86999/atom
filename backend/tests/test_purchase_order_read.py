"""Contract tests for the connected purchase-order read action."""

from unittest.mock import AsyncMock

import httpx
import pytest

import core.connected_actions  # noqa: F401 - registers the connected action
from core.action_registry import action_registry
from integrations.zoho_inventory_service import zoho_inventory_service

ACTION = "connected.inventory.get_purchase_order"
ORG_ID = "123"
PURCHASEORDER_ID = "789"
BASE_URL = "https://www.zohoapis.ca/inventory/v1"
EXPECTED_URL = (
    f"{BASE_URL}/purchaseorders/{PURCHASEORDER_ID}?organization_id={ORG_ID}"
)

pytestmark = pytest.mark.asyncio


def _context(*, organization_id=ORG_ID):
    return {
        "tenant_id": "tenant-123",
        "user_id": "user-456",
        "workspace_id": "workspace-789",
        "organization_id": organization_id,
    }


def _args(*, organization_id=ORG_ID, purchaseorder_id=PURCHASEORDER_ID):
    return {
        "organization_id": organization_id,
        "purchaseorder_id": purchaseorder_id,
    }


def _payload():
    return {
        "code": 0,
        "purchaseorder": {
            "purchaseorder_id": PURCHASEORDER_ID,
            "organization_id": ORG_ID,
            "vendor_id": "vendor-1",
            "status": "open",
            "line_items": [
                {
                    "line_item_id": "1",
                    "item_id": "item-1",
                    "quantity": 2,
                    "rate": 1234.56,
                    "unit": "pcs",
                }
            ],
        },
    }


def _variant(*, overrides=None, drop=()):
    payload = _payload()
    purchaseorder = payload["purchaseorder"]
    if overrides:
        purchaseorder.update(overrides)
    for key in drop:
        purchaseorder.pop(key, None)
    return payload


def _handler(payload, requests, *, status_code=200, forbid=False):
    def handle(request):
        requests.append(request)
        if forbid:
            raise AssertionError("provider must not be called")
        return httpx.Response(status_code, json=payload)

    return handle


def _patch_service(monkeypatch, handler, *, token="fake-token"):
    service = zoho_inventory_service
    monkeypatch.setattr(service, "_get_active_token", AsyncMock(return_value=token))
    monkeypatch.setattr(service, "_inventory_base", AsyncMock(return_value=BASE_URL))
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(service, "client", client)
    return client


async def _execute(args, context):
    return await action_registry.execute_action(ACTION, args, context)


async def test_action_effects_are_read_only():
    action = action_registry.get_action(ACTION)
    assert action.effects == [{"effect": "read"}]


async def test_success(monkeypatch):
    requests = []
    client = _patch_service(monkeypatch, _handler(_payload(), requests))
    try:
        result = await _execute(_args(), _context())
    finally:
        await client.aclose()

    assert len(requests) == 1
    request = requests[0]
    assert request.method == "GET"
    assert str(request.url) == EXPECTED_URL

    assert result.get("status") == "success"
    data = result.get("data")
    assert data["purchaseorder_id"] == PURCHASEORDER_ID
    assert data["vendor_id"] == "vendor-1"
    assert data["line_items"][0]["rate"] == "1234.56"

    receipt = result.get("read_receipt")
    assert receipt is not None
    assert receipt.get("resource_id") == PURCHASEORDER_ID
    assert receipt.get("account_id") == ORG_ID
    assert receipt.get("kind") == "purchase_order"


@pytest.mark.parametrize(
    ("case", "payload", "status_code"),
    [
        ("wrong_order_id", _variant(overrides={"purchaseorder_id": "999"}), 200),
        ("wrong_org", _variant(overrides={"organization_id": "999"}), 200),
        ("missing_vendor", _variant(drop=("vendor_id",)), 200),
        ("missing_line_items", _variant(drop=("line_items",)), 200),
        ("empty_line_items", _variant(overrides={"line_items": []}), 200),
        (
            "malformed_line_items",
            _variant(overrides={"line_items": ["not-an-object"]}),
            200,
        ),
        ("provider_error", {"code": 1001, "message": "provider failed"}, 200),
        ("http_error", {"code": 1001, "message": "bad gateway"}, 502),
    ],
)
async def test_provider_failures(monkeypatch, case, payload, status_code):
    requests = []
    client = _patch_service(monkeypatch, _handler(payload, requests, status_code=status_code))
    try:
        result = await _execute(_args(), _context())
    finally:
        await client.aclose()

    assert result.get("status") == "error", case
    assert result.get("read_receipt") is None, case


async def test_no_active_token_returns_error_without_receipt(monkeypatch):
    requests = []
    client = _patch_service(
        monkeypatch, _handler({}, requests, forbid=True), token=None
    )
    try:
        result = await _execute(_args(), _context())
    finally:
        await client.aclose()

    assert requests == []
    assert result.get("status") == "error"
    assert result.get("read_receipt") is None


async def test_org_context_mismatch_returns_error_without_receipt(monkeypatch):
    requests = []
    client = _patch_service(monkeypatch, _handler({}, requests, forbid=True))
    try:
        result = await _execute(_args(), _context(organization_id="999"))
    finally:
        await client.aclose()

    assert requests == []
    assert result.get("status") == "error"
    assert result.get("read_receipt") is None


async def test_malformed_order_id_makes_no_provider_request(monkeypatch):
    requests = []
    client = _patch_service(monkeypatch, _handler({}, requests, forbid=True))
    try:
        result = await _execute(_args(purchaseorder_id="invalid"), _context())
    finally:
        await client.aclose()

    assert requests == []
    assert result.get("status") == "error"
    assert result.get("read_receipt") is None


@pytest.mark.parametrize("wrong_org,provider_code", [(False, 0), (True, 0), (False, 1)])
async def test_inventory_dispatch_routes(monkeypatch, wrong_org, provider_code):
    from integrations.universal_integration_service import UniversalIntegrationService

    calls = []
    payload = dict(_payload(), code=provider_code)
    registry = AsyncMock()
    registry.get_service_instance.return_value = zoho_inventory_service
    context = dict(
        _context(organization_id="999" if wrong_org else ORG_ID),
        registry=registry,
        access_token="test-only",
    )
    async with _patch_service(monkeypatch, _handler(payload, calls)):
        direct = await zoho_inventory_service.execute_operation(
            "get_purchase_order", _args(), context
        )
        routed = await UniversalIntegrationService()._dispatch_execution(
            "zoho_inventory", "get_purchase_order", _args(), context
        )
    assert len(calls) == (0 if wrong_org else 2)
    if wrong_org or provider_code:
        assert direct["success"] is False
        assert routed["status"] == "error"
    else:
        assert direct["result"] == routed["data"]
        assert routed["data"]["purchaseorder_id"] == PURCHASEORDER_ID


async def test_order_and_receipt_keep_independent_quantity_evidence(monkeypatch):
    order = _payload()
    order["purchaseorder"]["line_items"][0]["quantity_received"] = 1
    receipt = {
        "code": 0,
        "purchase_receive": {
            "receive_id": "456", "purchaseorder_id": PURCHASEORDER_ID,
            "organization_id": ORG_ID, "status": "received",
            "line_items": [{"item_id": "item-1", "quantity": 1, "unit": "pcs"}],
        },
    }

    def respond(request):
        assert request.method == "GET"
        records = {
            "/inventory/v1/purchaseorders/789": order,
            "/inventory/v1/purchasereceives/456": receipt,
        }
        return httpx.Response(200, json=records[request.url.path])

    async with _patch_service(monkeypatch, respond):
        ordered = await _execute(_args(), _context())
        received = await action_registry.execute_action(
            "connected.inventory.get_purchase_receive",
            {"receive_id": "456", "organization_id": ORG_ID}, _context())
    assert ordered["data"]["line_items"][0]["quantity"] == 2
    assert received["data"]["line_items"][0]["quantity"] == 1
    assert ordered["read_receipt"]["resource_id"] == PURCHASEORDER_ID
    assert received["read_receipt"]["resource_id"] == "456"
