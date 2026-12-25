import asyncio
from typing import Any, Callable, Dict, Optional, Tuple

import httpx

from integrations.bridge.node_bridge_service import NodeBridgeService


def _service_with_transport(
    handler: Callable[[httpx.Request], httpx.Response],
) -> NodeBridgeService:
    """Create a service whose client uses the supplied mock transport.

    Args:
        handler: Mock transport callback for outgoing HTTP requests.

    Returns:
        A NodeBridgeService backed by the mock transport.
    """
    service = NodeBridgeService()
    service.client = httpx.AsyncClient(
        base_url="http://node-engine.test",
        transport=httpx.MockTransport(handler),
    )
    return service


def test_get_piece_details_quotes_scoped_package_into_one_segment() -> None:
    """Fetch scoped package details through one encoded path segment."""
    requests = []
    details = {
        "name": "@activepieces/piece-http",
        "actions": {"send_request": {"name": "send_request"}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        """Capture the request and return details for the encoded path.

        Args:
            request: Outgoing HTTP request.

        Returns:
            Details response for the scoped path, or a 404.
        """
        requests.append(request)
        if request.url.raw_path == b"/pieces/@activepieces%2Fpiece-http":
            return httpx.Response(200, json=details)
        return httpx.Response(404)

    async def run() -> Optional[Dict[str, Any]]:
        """Fetch scoped piece details and close the service.

        Returns:
            The bridge response for the scoped package.
        """
        service = _service_with_transport(handler)
        try:
            return await service.get_piece_details("@activepieces/piece-http")
        finally:
            await service.close()

    result = asyncio.run(run())

    assert result == details
    assert len(requests) == 1
    assert requests[0].url.raw_path == b"/pieces/@activepieces%2Fpiece-http"


def test_get_piece_details_keeps_unscoped_name_and_missing_behavior() -> None:
    """Fetch unscoped details and confirm missing pieces return None."""
    requests = []
    details = {"name": "http", "actions": {"send_request": {}}}

    def handler(request: httpx.Request) -> httpx.Response:
        """Capture requests and return details, missing, or server errors.

        Args:
            request: Outgoing HTTP request.

        Returns:
            Details for ``http``, a 404 for ``missing``, otherwise a 500.
        """
        requests.append(request)
        if request.url.raw_path == b"/pieces/http":
            return httpx.Response(200, json=details)
        if request.url.raw_path == b"/pieces/missing":
            return httpx.Response(404)
        return httpx.Response(500)

    async def run() -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Fetch unscoped and missing details, then close the service.

        Returns:
            The found details and the missing-piece result.
        """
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
