import asyncio
import httpx

from integrations.bridge.node_bridge_service import NodeBridgeService


def _service_with_transport(handler):
    service = NodeBridgeService()
    service.client = httpx.AsyncClient(
        base_url="http://node-engine.test",
        transport=httpx.MockTransport(handler),
    )
    return service


def test_get_piece_details_quotes_scoped_package_into_one_segment():
    requests = []
    details = {
        "name": "@activepieces/piece-http",
        "actions": {"send_request": {"name": "send_request"}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.raw_path == b"/pieces/@activepieces%2Fpiece-http":
            return httpx.Response(200, json=details)
        return httpx.Response(404)

    async def run():
        service = _service_with_transport(handler)
        try:
            return await service.get_piece_details("@activepieces/piece-http")
        finally:
            await service.close()

    result = asyncio.run(run())

    assert result == details
    assert len(requests) == 1
    assert requests[0].url.raw_path == b"/pieces/@activepieces%2Fpiece-http"


def test_get_piece_details_keeps_unscoped_name_and_missing_behavior():
    requests = []
    details = {"name": "http", "actions": {"send_request": {}}}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.raw_path == b"/pieces/http":
            return httpx.Response(200, json=details)
        if request.url.raw_path == b"/pieces/missing":
            return httpx.Response(404)
        return httpx.Response(500)

    async def run():
        service = _service_with_transport(handler)
        try:
            found = await service.get_piece_details("http")
            missing = await service.get_piece_details("missing")
            return found, missing
        finally:
            await service.close()

    found, missing = asyncio.run(run())

    assert found == details
    assert missing is None
    assert [request.url.raw_path for request in requests] == [
        b"/pieces/http",
        b"/pieces/missing",
    ]
