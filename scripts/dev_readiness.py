#!/usr/bin/env python3
"""Loopback readiness gate for scripts/dev.sh. Uses only the stdlib."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional

DEFAULT_DEADLINE = 180.0
POLL_INTERVAL = 0.25
REQUEST_TIMEOUT = 2.0
MAX_BODY = 1024 * 1024
LOOPBACK = "127.0.0.1"
PORT_MIN = 1
PORT_MAX = 65535
PREFLIGHT_TIMEOUT = 0.5
LOOPBACKS = ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1"))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _NoRedirect(),
)


@dataclass(frozen=True)
class Route:
    name: str
    port: int
    path: str
    valid: Callable[[Any], bool]


@dataclass(frozen=True)
class ReadinessResult:
    ok: bool
    route: str = ""
    reason: str = ""
    kind: str = ""


def _backend_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and payload.get("status") == "ready"


def _frontend_payload(payload: Any) -> bool:
    return (
        isinstance(payload, dict)
        and payload.get("service") == "atom-frontend"
        and payload.get("status") == "healthy"
    )


def _session_payload(payload: Any) -> bool:
    if payload is None:
        return True
    if not isinstance(payload, dict):
        return False
    return "error" not in payload and "detail" not in payload


def _routes(backend_port: int, frontend_port: int) -> tuple[Route, ...]:
    return (
        Route(
            f"backend http://{LOOPBACK}:{backend_port}/health/ready",
            backend_port,
            "/health/ready",
            _backend_payload,
        ),
        Route(
            f"frontend http://{LOOPBACK}:{frontend_port}/api/health",
            frontend_port,
            "/api/health",
            _frontend_payload,
        ),
        Route(
            f"frontend http://{LOOPBACK}:{frontend_port}/api/auth/session",
            frontend_port,
            "/api/auth/session",
            _session_payload,
        ),
    )


def fetch_json(port: int, path: str, timeout: float) -> tuple[Any, Optional[str]]:
    """Fetch JSON from loopback without redirects, proxies, or payload logging."""
    request = urllib.request.Request(
        f"http://{LOOPBACK}:{port}{path}",
        headers={"Accept": "application/json"},
    )
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            if response.status != 200:
                return None, f"HTTP {response.status}"
            body = response.read(MAX_BODY + 1)
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        return None, f"HTTP {code}"
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        return None, "unreachable"
    if len(body) > MAX_BODY:
        return None, "response too large"
    try:
        return json.loads(body), None
    except ValueError:
        return None, "invalid JSON"


def probe(route: Route, timeout: float = REQUEST_TIMEOUT) -> tuple[bool, str]:
    payload, error = fetch_json(route.port, route.path, timeout)
    if error:
        return False, error
    if not route.valid(payload):
        return False, "unexpected payload"
    return True, ""


def wait_for_route(
    route: Route,
    deadline: float,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    interval: float = POLL_INTERVAL,
    timeout: float = REQUEST_TIMEOUT,
    is_alive: Optional[Callable[[], bool]] = None,
) -> ReadinessResult:
    last_reason = "no response"
    while True:
        if is_alive is not None and not is_alive():
            return ReadinessResult(False, route.name, "child process exited", "child-exit")
        remaining = deadline - clock()
        if remaining <= 0:
            return ReadinessResult(False, route.name, last_reason, "timeout")
        ok, reason = probe(route, max(0.001, min(timeout, remaining)))
        if ok:
            return ReadinessResult(True)
        last_reason = reason
        pause = min(interval, deadline - clock())
        if pause <= 0:
            return ReadinessResult(False, route.name, last_reason, "timeout")
        sleep(pause)


def wait_until_ready(
    backend_port: int,
    frontend_port: int,
    deadline: float = DEFAULT_DEADLINE,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    interval: float = POLL_INTERVAL,
    timeout: float = REQUEST_TIMEOUT,
    is_alive: Optional[Callable[[], bool]] = None,
) -> ReadinessResult:
    deadline_at = clock() + deadline
    routes = _routes(backend_port, frontend_port)
    for route in routes:
        result = wait_for_route(
            route,
            deadline_at,
            clock=clock,
            sleep=sleep,
            interval=interval,
            timeout=timeout,
            is_alive=is_alive,
        )
        if not result.ok:
            return result
    if is_alive is not None and not is_alive():
        return ReadinessResult(False, routes[-1].name, "child process exited", "child-exit")
    return ReadinessResult(True)


def pid_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def validate_ports(backend_port: int, frontend_port: int) -> Optional[str]:
    for name, port in (("BACKEND_PORT", backend_port), ("FRONTEND_PORT", frontend_port)):
        if not PORT_MIN <= port <= PORT_MAX:
            return (
                f"{name} must be an integer between {PORT_MIN} and {PORT_MAX} "
                f"(got {port})."
            )
    if backend_port == frontend_port:
        return (
            "BACKEND_PORT and FRONTEND_PORT must be distinct "
            f"(both {backend_port})."
        )
    return None


def _has_loopback_listener(port: int, timeout: float = PREFLIGHT_TIMEOUT) -> bool:
    for family, host in LOOPBACKS:
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue  # IPv6 may be unavailable.
        try:
            sock.settimeout(timeout)
            try:
                if sock.connect_ex((host, port)) == 0:
                    return True
            except TimeoutError:
                return True
            except OSError:
                continue
        finally:
            sock.close()
    return False


def preflight(
    backend_port: int,
    frontend_port: int,
    timeout: float = PREFLIGHT_TIMEOUT,
) -> int:
    error = validate_ports(backend_port, frontend_port)
    if error:
        print(f"❌ {error}", file=sys.stderr)
        return 2

    conflicts = [
        (service, variable, port)
        for service, variable, port in (
            ("backend", "BACKEND_PORT", backend_port),
            ("frontend", "FRONTEND_PORT", frontend_port),
        )
        if _has_loopback_listener(port, timeout)
    ]
    if not conflicts:
        return 0

    for service, variable, port in conflicts:
        print(
            f"❌ {service} port {port} is already in use on loopback.",
            file=sys.stderr,
        )
        print(
            f"   Set {variable}=<a different port> and run again.",
            file=sys.stderr,
        )
    return 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Wait for Atom dev servers to become ready.")
    parser.add_argument("--backend-port", type=int, required=True)
    parser.add_argument("--frontend-port", type=int, required=True)
    parser.add_argument("--backend-pid", type=int)
    parser.add_argument("--frontend-pid", type=int)
    parser.add_argument("--deadline", type=float, default=DEFAULT_DEADLINE)
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="Only check that the configured ports are valid and free.",
    )
    args = parser.parse_args(argv)

    if args.preflight:
        return preflight(args.backend_port, args.frontend_port)

    pids = tuple(pid for pid in (args.backend_pid, args.frontend_pid) if pid)
    is_alive = (lambda: all(pid_is_alive(pid) for pid in pids)) if pids else None
    try:
        result = wait_until_ready(
            args.backend_port,
            args.frontend_port,
            args.deadline,
            is_alive=is_alive,
        )
    except KeyboardInterrupt:
        return 130

    if result.ok:
        return 0
    if result.kind == "child-exit":
        print(
            f"❌ Startup failed: {result.route} was not ready; a dev server exited.",
            file=sys.stderr,
        )
        return 3
    print(
        f"❌ Startup readiness timed out after {args.deadline:g}s: "
        f"{result.route} did not become ready ({result.reason}).",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
