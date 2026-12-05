"""
Real MCP Client — P6 (Cloudflare OS G6).

A real MCP client transport that speaks JSON-RPC 2.0 (initialize / tools/list /
tools/call) over HTTP+SSE, mirroring the wire format the hand-rolled SERVER at
``core/mcp_server/handler.py`` produces. Hand-rolled over ``httpx`` (no new SDK
dependency), consistent with the existing hand-rolled server.

Revives the dead-but-sandbox-aware ``core/mcp_service.py`` as the real hub: its
``register_server`` (never called today) now actually connects via this client,
and the ``# Placeholder for real MCP protocol handshake`` in ``refresh_tools``
becomes a real handshake.

Stdio transport is stubbed (subprocess-based) for parity with the config schema;
HTTP+SSE is the primary transport for this phase.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import socket
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# JSON-RPC 2.0 error codes (mirror core/mcp_server/handler.py).
_JSONRPC_PARSE_ERROR = -32700
_JSONRPC_METHOD_NOT_FOUND = -32601
_JSONRPC_INTERNAL_ERROR = -32603

# Cap on a single JSON-RPC response body — a broken or malicious server must
# not be able to push an unbounded payload into agent context.
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024

_ALLOWED_TRANSPORTS = {"http", "sse", "stdio"}


class MCPClientError(Exception):
    """Raised when an MCP client operation fails."""


def _allowed_mcp_hosts() -> set[str]:
    raw = os.getenv("ATOM_MCP_ALLOWED_HOSTS", "").strip()
    if not raw:
        return set()
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def validate_server_config(server_id: str, config: Dict[str, Any]) -> str:
    """Validate transport + egress target BEFORE any network/process setup.

    Scope-safe defaults:
      * only http/https/sse URLs (no file://, ftp://, credentials in URL);
      * with ATOM_MCP_ALLOWED_HOSTS set, only those hosts (or subdomains) are
        permitted — the harness uses this to allow its bounded local server;
      * without an allowlist, private, loopback, link-local, reserved and
        multicast destinations are refused after DNS resolution (SSRF guard).
    A stdio server must name a command; it is still admin-gated by the route.
    """
    transport = str((config or {}).get("transport") or "http").strip().lower()
    if transport not in _ALLOWED_TRANSPORTS:
        raise MCPClientError(
            f"{server_id}: unsupported MCP transport {transport!r}")

    if transport == "stdio":
        if not str((config or {}).get("command") or "").strip():
            raise MCPClientError(
                f"{server_id}: stdio transport requires a command")
        return "stdio"

    url = str((config or {}).get("url") or "").strip()
    if not url:
        raise MCPClientError(f"{server_id}: {transport} transport requires a url")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise MCPClientError(
            f"{server_id}: MCP URL scheme must be http/https, got {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise MCPClientError(f"{server_id}: credentials in MCP URL are not allowed")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise MCPClientError(f"{server_id}: MCP URL has no host")

    allowed = _allowed_mcp_hosts()
    if allowed:
        if not any(host == entry or host.endswith("." + entry) for entry in allowed):
            raise MCPClientError(
                f"{server_id}: host {host!r} is outside ATOM_MCP_ALLOWED_HOSTS")
        return url

    # Default-deny local/private destinations. Resolve so a public-looking
    # hostname pointing at 127.0.0.1 cannot bypass the literal-IP check.
    try:
        infos = socket.getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise MCPClientError(
            f"{server_id}: MCP host {host!r} cannot be resolved: {exc}") from exc
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise MCPClientError(
                f"{server_id}: MCP destination {host!r} resolves to a blocked "
                f"address {ip}; set ATOM_MCP_ALLOWED_HOSTS to permit a local "
                f"test server explicitly")
    return url


class MCPClient:
    """JSON-RPC 2.0 client for an external MCP server (HTTP+SSE primary).

    Usage::

        client = MCPClient("my-server", {"transport": "http", "url": "http://..."})
        await client.initialize()
        tools = await client.list_tools()
        result = await client.call_tool("search", {"q": "x"})
    """

    def __init__(self, server_id: str, config: Dict[str, Any]) -> None:
        self.server_id = server_id
        self.config = config or {}
        self.transport = str(self.config.get("transport", "http")).lower()
        self.url = self.config.get("url")
        self.headers = self.config.get("headers") or {}
        # Fail before any socket/process is created. This is the shared
        # registration/get-tools/call boundary, so every caller gets the same
        # scheme/host policy rather than a route-only special case.
        validate_server_config(server_id, self.config)
        # Lazily-created transport objects.
        self._http_client: Any = None
        self._stdio_proc: Optional[asyncio.subprocess.Process] = None
        self._stdio_writer: Optional[asyncio.StreamWriter] = None
        self._stdio_reader: Optional[asyncio.StreamReader] = None
        self._next_id = 1
        self._initialized = False

    # ------------------------------------------------------------------------
    # Transport setup
    # ------------------------------------------------------------------------

    async def _ensure_http(self) -> Any:
        if self._http_client is None:
            import httpx
            self._http_client = httpx.AsyncClient(
                base_url=self.url or "",
                headers={"Content-Type": "application/json", **self.headers},
                timeout=30.0,
            )
        return self._http_client

    async def _ensure_stdio(self) -> None:
        if self._stdio_proc is not None:
            return
        command = self.config.get("command")
        args = self.config.get("args", [])
        env = self.config.get("env") or {}
        if not command:
            raise MCPClientError("stdio transport requires a 'command' in config")
        import os
        full_env = {**os.environ, **env}
        self._stdio_proc = await asyncio.create_subprocess_exec(
            command, *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=full_env,
        )
        self._stdio_reader = self._stdio_proc.stdout
        self._stdio_writer = self._stdio_proc.stdin

    async def close(self) -> None:
        """Release transport resources."""
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None
        if self._stdio_proc is not None and self._stdio_proc.returncode is None:
            self._stdio_proc.terminate()
            try:
                await asyncio.wait_for(self._stdio_proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self._stdio_proc.kill()
        self._stdio_proc = None
        self._stdio_writer = None
        self._stdio_reader = None

    # ------------------------------------------------------------------------
    # JSON-RPC core
    # ------------------------------------------------------------------------

    async def _rpc(self, method: str, params: Optional[Dict[str, Any]] = Any) -> Any:
        """Send a JSON-RPC 2.0 request and return the ``result`` field.

        Subclasses / tests monkeypatch THIS method to avoid real network I/O.
        """
        request = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": method,
        }
        if params is not None:
            request["params"] = params
        self._next_id += 1

        if self.transport == "stdio":
            return await self._rpc_stdio(request)
        return await self._rpc_http(request)

    async def _rpc_http(self, request: Dict[str, Any]) -> Any:
        client = await self._ensure_http()
        try:
            async with client.stream("POST", "", json=request) as resp:
                resp.raise_for_status()
                chunks: List[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > _MAX_RESPONSE_BYTES:
                        raise MCPClientError(
                            f"{self.server_id}: HTTP response exceeded "
                            f"{_MAX_RESPONSE_BYTES} bytes"
                        )
                    chunks.append(chunk)
                envelope = json.loads(b"".join(chunks))
        except MCPClientError:
            raise
        except Exception as e:
            raise MCPClientError(f"{self.server_id}: HTTP RPC failed ({e})") from e

        if "error" in envelope and envelope["error"]:
            err = envelope["error"]
            raise MCPClientError(
                f"{self.server_id}: JSON-RPC error {err.get('code')}: {err.get('message')}"
            )
        return envelope.get("result")

    async def _rpc_stdio(self, request: Dict[str, Any]) -> Any:
        await self._ensure_stdio()
        if self._stdio_writer is None or self._stdio_reader is None:
            raise MCPClientError(f"{self.server_id}: stdio transport not ready")
        payload = json.dumps(request) + "\n"
        self._stdio_writer.write(payload.encode())
        await self._stdio_writer.drain()
        try:
            line = await asyncio.wait_for(self._stdio_reader.readline(), timeout=30.0)
        except asyncio.TimeoutError as e:
            raise MCPClientError(f"{self.server_id}: stdio RPC timed out") from e
        if not line:
            raise MCPClientError(f"{self.server_id}: stdio server closed connection")
        try:
            envelope = json.loads(line)
        except json.JSONDecodeError as e:
            raise MCPClientError(f"{self.server_id}: invalid stdio JSON") from e
        if "error" in envelope and envelope["error"]:
            err = envelope["error"]
            raise MCPClientError(
                f"{self.server_id}: JSON-RPC error {err.get('code')}: {err.get('message')}"
            )
        return envelope.get("result")

    # ------------------------------------------------------------------------
    # MCP protocol methods
    # ------------------------------------------------------------------------

    async def initialize(self) -> Dict[str, Any]:
        """Perform the MCP initialize handshake. Idempotent."""
        if self._initialized:
            return {"protocolVersion": "cached", "capabilities": {}}
        result = await self._rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "atom-mcp-client", "version": "1.0"},
        })
        self._initialized = True
        return result or {"protocolVersion": "2024-11-05", "capabilities": {}}

    async def list_tools(self, max_pages: int = 50) -> List[Dict[str, Any]]:
        """Return the server's tool definitions (``tools/list``), ALL pages.

        The MCP spec paginates ``tools/list`` with an opaque ``nextCursor``
        and says a missing cursor means end-of-results. Fetching only the
        first page (the previous behavior) silently hid every tool past the
        provider's page size — the same first-page-truncation bug we fixed
        on the provider side, one layer out: an external server exposing
        400 tools would look like it had 50, and the agent would report a
        capability as missing while it sat on page two.

        ``max_pages`` bounds the walk, and a non-advancing cursor stops it,
        so a misbehaving server cannot spin us forever.
        """
        tools: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        seen_cursors = set()
        for _ in range(max(1, max_pages)):
            params: Dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            result = await self._rpc("tools/list", params)
            result = result or {}
            tools.extend(result.get("tools", []) or [])
            cursor = result.get("nextCursor")
            if not cursor or cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
        # Normalize: MCP servers may expose inputSchema (camel) or parameters.
        for t in tools:
            if "inputSchema" in t and "parameters" not in t:
                t["parameters"] = t["inputSchema"]
        return tools

    async def call_tool(
        self, name: str, arguments: Dict[str, Any], *, raise_on_tool_error: bool = False,
    ) -> str:
        """Return text, optionally raising when the server marks the result as an error."""
        result = await self._rpc("tools/call", {"name": name, "arguments": arguments})
        result = result or {}
        is_error = bool(result.get("isError"))
        if is_error and raise_on_tool_error:
            raise MCPClientError("External MCP tool reported failure")
        # Flatten content blocks to text.
        blocks = result.get("content", [])
        text_parts: List[str] = []
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "text":
                text_parts.append(b.get("text", ""))
            elif isinstance(b, str):
                text_parts.append(b)
        text = "\n".join(text_parts)
        if is_error:
            return f"Error: {text}"
        return text
