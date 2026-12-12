#!/usr/bin/env python3
"""Deterministic tests for the dev readiness gate."""

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dev_readiness as dr


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.server.paths.append(self.path)
        status, payload = self.server.respond(self.path)
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class _Server:
    def __init__(self, respond):
        for _ in range(5):
            self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            self.port = self.httpd.server_address[1]
            if self.port not in (8001, 3001):
                break
            self.httpd.server_close()
        self.httpd.daemon_threads = True
        self.httpd.respond = respond
        self.httpd.paths = []
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def paths(self):
        return self.httpd.paths

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _backend_ok(_path):
    return 200, {"status": "ready"}


def _frontend_ok(path):
    if path == "/api/health":
        return 200, {"service": "atom-frontend", "status": "healthy"}
    if path == "/api/auth/session":
        return 200, None
    return 404, {"error": "not found"}


class ReadinessTests(unittest.TestCase):
    def server(self, respond):
        server = _Server(respond)
        self.addCleanup(server.close)
        return server

    def wait(self, backend, frontend, clock=None, **kwargs):
        options = {"deadline": 0.05, "interval": 0.01, "timeout": 0.5}
        if clock is not None:
            options.update(clock=clock, sleep=clock.sleep)
        options.update(kwargs)
        return dr.wait_until_ready(backend, frontend, **options)

    def test_unavailable_then_ready(self):
        hits = {"health": 0}

        def backend(_path):
            hits["health"] += 1
            if hits["health"] == 1:
                return 503, {"status": "starting"}
            return 200, {"status": "ready"}

        backend_server = self.server(backend)
        frontend_server = self.server(_frontend_ok)
        result = self.wait(
            backend_server.port,
            frontend_server.port,
            deadline=2.0,
        )
        self.assertTrue(result.ok)
        self.assertGreaterEqual(hits["health"], 2)

    def test_nondefault_ports_and_object_session(self):
        def frontend(path):
            if path == "/api/auth/session":
                return 200, {"user": None}
            return _frontend_ok(path)

        backend_server = self.server(_backend_ok)
        frontend_server = self.server(frontend)
        self.assertNotIn(backend_server.port, (8001, 3001))
        self.assertNotIn(frontend_server.port, (8001, 3001))
        result = self.wait(backend_server.port, frontend_server.port, deadline=2.0)
        self.assertTrue(result.ok)
        self.assertEqual(frontend_server.paths, ["/api/health", "/api/auth/session"])

    def test_session_404(self):
        def frontend(path):
            if path == "/api/health":
                return 200, {"service": "atom-frontend", "status": "healthy"}
            return 404, {"error": "not found"}

        backend_server = self.server(_backend_ok)
        frontend_server = self.server(frontend)
        result = self.wait(
            backend_server.port,
            frontend_server.port,
            clock=_Clock(),
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "timeout")
        self.assertIn("/api/auth/session", result.route)
        self.assertEqual(result.reason, "HTTP 404")

    def test_session_error_object_rejected(self):
        def frontend(path):
            if path == "/api/health":
                return 200, {"service": "atom-frontend", "status": "healthy"}
            return 200, {"error": "unauthenticated"}

        backend_server = self.server(_backend_ok)
        frontend_server = self.server(frontend)
        result = self.wait(
            backend_server.port,
            frontend_server.port,
            clock=_Clock(),
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "timeout")
        self.assertIn("/api/auth/session", result.route)
        self.assertEqual(result.reason, "unexpected payload")

    def test_wrong_payload(self):
        def frontend(path):
            if path == "/api/health":
                return 200, {"service": "atom-frontend", "status": "degraded"}
            return 200, None

        backend_server = self.server(_backend_ok)
        frontend_server = self.server(frontend)
        result = self.wait(
            backend_server.port,
            frontend_server.port,
            clock=_Clock(),
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "timeout")
        self.assertIn("/api/health", result.route)
        self.assertEqual(result.reason, "unexpected payload")

    def test_timeout_names_unready_route(self):
        backend_server = self.server(lambda _path: (503, {"status": "starting"}))
        frontend_server = self.server(_frontend_ok)
        result = self.wait(
            backend_server.port,
            frontend_server.port,
            clock=_Clock(),
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "timeout")
        self.assertIn("/health/ready", result.route)
        self.assertEqual(result.reason, "HTTP 503")

    def test_child_exit_is_reported_promptly(self):
        clock = _Clock()
        result = dr.wait_until_ready(
            8001,
            3001,
            deadline=60.0,
            clock=clock,
            sleep=clock.sleep,
            is_alive=lambda: False,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "child-exit")
        self.assertEqual(clock.now, 0.0)


if __name__ == "__main__":
    unittest.main()
