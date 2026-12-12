"""Contract tests for the connected purchase-receive read action."""

from unittest.mock import AsyncMock

import httpx
import pytest

import core.connected_actions  # noqa: F401 - registers the connected action
from core.action_registry import action_registry
from integrations.zoho_inventory_service import zoho_inventory_service

ACTION = "connected.inventory.get_purchase_receive"
ORG_ID = "123"
RECEIVE_ID = "456"
BASE_URL = "https://www.zohoapis.ca/inventory/v1"
EXPECTED_URL = f"{BASE_URL}/purchasereceives/{RECEIVE_ID}?organization_id={ORG_ID}"

pytestmark = pytest.mark.asyncio


def _context(*, organization_id=ORG_ID):
    return {
        "tenant_id": "tenant-123",
        "user_id": "user-456",
        "workspace_id": "workspace-789",
        "organization_id": organization_id,
    }


def _args(*, organization_id=ORG_ID, receive_id=RECEIVE_ID):
    return {"organization_id": organization_id, "receive_id": receive_id}


def _payload():
    return {
        "code": 0,
        "purchase_receive": {
            "receive_id": RECEIVE_ID,
            "purchaseorder_id": "789",
            "organization_id": ORG_ID,
            "status": "received",
            "line_items": [
                {
                    "line_item_id": "1",
                    "item_id": "item-1",
                    "quantity": 1.25,
                    "unit": "pcs",
                }
            ],
        },
    }


def _variant(*, overrides=None, drop=()):
    payload = _payload()
    purchase_receive = payload["purchase_receive"]
    if overrides:
        purchase_receive.update(overrides)
    for key in drop:
        purchase_receive.pop(key, None)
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
    assert data["line_items"][0]["quantity"] == "1.25"

    receipt = result.get("read_receipt")
    assert receipt is not None
    assert receipt.get("resource_id") == RECEIVE_ID
    assert receipt.get("account_id") == ORG_ID
    assert receipt.get("kind") == "purchase_receive"


@pytest.mark.parametrize(
    ("case", "payload", "status_code"),
    [
        ("wrong_receive_id", _variant(overrides={"receive_id": "999"}), 200),
        ("wrong_org", _variant(overrides={"organization_id": "999"}), 200),
        ("missing_po", _variant(drop=("purchaseorder_id",)), 200),
        ("empty_line_items", _variant(overrides={"line_items": []}), 200),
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


@pytest.mark.parametrize("wrong_org,provider_code", [(False, 0), (True, 0), (False, 1)])
async def test_inventory_dispatch_routes(monkeypatch, wrong_org, provider_code):
    from integrations.universal_integration_service import UniversalIntegrationService

    calls = []
    payload = dict(_payload(), code=provider_code)
    registry = AsyncMock()
    registry.get_service_instance.return_value = zoho_inventory_service
    context = dict(_context(organization_id="999" if wrong_org else ORG_ID),
                   registry=registry, access_token="test-only")
    async with _patch_service(monkeypatch, _handler(payload, calls)):
        direct = await zoho_inventory_service.execute_operation(
            "get_purchase_receive", _args(), context)
        routed = await UniversalIntegrationService()._dispatch_execution(
            "zoho_inventory", "get_purchase_receive", _args(), context)
    assert len(calls) == (0 if wrong_org else 2)
    if wrong_org or provider_code:
        assert direct["success"] is False
        assert routed["status"] == "error"
    else:
        assert direct["result"] == routed["data"]
        assert routed["data"]["receive_id"] == RECEIVE_ID
