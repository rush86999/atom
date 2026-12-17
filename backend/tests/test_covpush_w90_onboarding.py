"""Coverage wave 90 — api/onboarding_routes.py (57% → 95%+).

Covers the Ollama TCP probe (both socket outcomes), the probe-ollama
endpoint (env parsing: default host/port, custom host+port, scheme
defaults http→80 / https→443, unparseable env fallback), the update
endpoint (step only / completed only / both / neither), status, and
401 on every endpoint.
"""
import os
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.onboarding_routes as or_
from core.auth import get_current_user


class FakeUser:
    id = "u-1"
    onboarding_step = "welcome"
    onboarding_completed = False


@pytest.fixture
def mock_user():
    return FakeUser()


@pytest.fixture
def mock_db():
    return MagicMock()


@pytest.fixture
def client(mock_user, mock_db):
    app = FastAPI()
    app.include_router(or_.router)
    app.dependency_overrides[get_current_user] = lambda: mock_user
    app.dependency_overrides[or_.get_db] = lambda: mock_db
    yield TestClient(app)
    app.dependency_overrides = {}


@pytest.fixture
def anon_client():
    app = FastAPI()
    app.include_router(or_.router)
    yield TestClient(app)
    app.dependency_overrides = {}


class TestAuth:
    def test_update_requires_auth(self, anon_client):
        assert anon_client.post("/api/onboarding/update", json={}).status_code == 401

    def test_status_requires_auth(self, anon_client):
        assert anon_client.get("/api/onboarding/status").status_code == 401

    def test_probe_requires_auth(self, anon_client):
        assert anon_client.get("/api/onboarding/probe-ollama").status_code == 401


class TestUpdate:
    def test_update_step(self, client, mock_user, mock_db):
        resp = client.post("/api/onboarding/update", json={"step": "models"})
        assert resp.status_code == 200
        assert mock_user.onboarding_step == "models"
        assert mock_user.onboarding_completed is False
        mock_db.commit.assert_called_once()
        mock_db.refresh.assert_called_once_with(mock_user)
        data = resp.json()["data"]
        assert data["onboarding_step"] == "models"

    def test_update_completed(self, client, mock_user):
        resp = client.post("/api/onboarding/update", json={"completed": True})
        assert resp.status_code == 200
        assert mock_user.onboarding_step == "welcome"
        assert mock_user.onboarding_completed is True

    def test_update_both(self, client, mock_user):
        resp = client.post(
            "/api/onboarding/update",
            json={"step": "done", "completed": True},
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["onboarding_step"] == "done"
        assert data["onboarding_completed"] is True

    def test_update_neither_is_noop_but_commits(self, client, mock_user, mock_db):
        resp = client.post("/api/onboarding/update", json={})
        assert resp.status_code == 200
        assert mock_user.onboarding_step == "welcome"
        mock_db.commit.assert_called_once()

    def test_update_invalid_body_422(self, client):
        resp = client.post("/api/onboarding/update", json={"step": 123})
        assert resp.status_code == 422


class TestStatus:
    def test_status_returns_current_progress(self, client, mock_user):
        mock_user.onboarding_step = "agents"
        resp = client.get("/api/onboarding/status")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["onboarding_step"] == "agents"
        assert data["onboarding_completed"] is False


class TestProbe:
    def test_probe_ollama_reachable_default(self, client):
        with patch.object(or_, "_probe_ollama", return_value=True) as p:
            resp = client.get("/api/onboarding/probe-ollama")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["reachable"] is True
        assert data["host"] == "localhost"
        assert data["port"] == 11434
        p.assert_called_once_with("localhost", 11434)

    def test_probe_ollama_unreachable(self, client):
        with patch.object(or_, "_probe_ollama", return_value=False):
            resp = client.get("/api/onboarding/probe-ollama")
        assert resp.json()["data"]["reachable"] is False
        assert resp.json()["message"] == "Ollama not detected"

    def test_probe_ollama_custom_env_host_port(self, client):
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": "http://10.0.0.5:1234"}), \
             patch.object(or_, "_probe_ollama", return_value=True) as p:
            resp = client.get("/api/onboarding/probe-ollama")
        assert resp.json()["data"]["host"] == "10.0.0.5"
        assert resp.json()["data"]["port"] == 1234
        p.assert_called_once_with("10.0.0.5", 1234)

    def test_probe_ollama_http_default_port_80(self, client):
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": "http://ollama.local"}), \
             patch.object(or_, "_probe_ollama", return_value=True) as p:
            resp = client.get("/api/onboarding/probe-ollama")
        assert resp.json()["data"]["port"] == 80
        p.assert_called_once_with("ollama.local", 80)

    def test_probe_ollama_https_default_port_443(self, client):
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": "https://ollama.local"}), \
             patch.object(or_, "_probe_ollama", return_value=True) as p:
            resp = client.get("/api/onboarding/probe-ollama")
        assert resp.json()["data"]["port"] == 443
        p.assert_called_once_with("ollama.local", 443)

    def test_probe_ollama_unparseable_env_falls_back(self, client):
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": "not a url://%%"}), \
             patch.object(or_, "_probe_ollama", return_value=True) as p:
            resp = client.get("/api/onboarding/probe-ollama")
        assert resp.status_code == 200
        p.assert_called_once_with("localhost", 11434)

    def test_probe_ollama_urlparse_exception_tolerated(self, client):
        """urlparse raising is caught; defaults survive (logs a warning)."""
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": "http://evil:99"}), \
             patch("urllib.parse.urlparse", side_effect=ValueError("boom")), \
             patch.object(or_, "_probe_ollama", return_value=True) as p:
            resp = client.get("/api/onboarding/probe-ollama")
        assert resp.status_code == 200
        assert resp.json()["data"]["host"] == "localhost"
        assert resp.json()["data"]["port"] == 11434
        p.assert_called_once_with("localhost", 11434)


class TestProbeHelper:
    def test_socket_connect_success_returns_true(self):
        with patch("api.onboarding_routes.socket.create_connection") as conn:
            resp = or_._probe_ollama("localhost", 11434)
        assert resp is True
        conn.assert_called_once_with(("localhost", 11434), timeout=1.5)

    def test_socket_connect_oserror_returns_false(self):
        with patch(
            "api.onboarding_routes.socket.create_connection",
            side_effect=OSError("refused"),
        ):
            assert or_._probe_ollama("localhost", 11434) is False


class _FakeProbeResponse:
    def __init__(self, status_code=200, payload=None, json_exc=None):
        self.status_code = status_code
        self._payload = payload
        self._json_exc = json_exc

    def json(self):
        if self._json_exc is not None:
            raise self._json_exc
        return self._payload


def _fake_async_client(response):
    class FakeAsyncClient:
        instances = []

        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.calls = []
            FakeAsyncClient.instances.append(self)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return False

        async def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return response

    return FakeAsyncClient


class TestProbeModels:
    def _get(self, client, response, base_url="http://localhost:11434"):
        FakeAsyncClient = _fake_async_client(response)
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": base_url}), \
             patch.object(or_, "_probe_ollama", return_value=True), \
             patch.object(or_.httpx, "AsyncClient", FakeAsyncClient):
            resp = client.get("/api/onboarding/probe-ollama?include_models=true")
        return resp, FakeAsyncClient

    @staticmethod
    def _run(
        client,
        ps=None,
        tags=None,
        base_url="http://localhost:11434/v1/",
        query="include_models=true&include_runtime=true",
        reachable=True,
    ):
        FakeAsyncClient = _fake_async_client(None)
        urls = []
        async def async_get(self, url, **kwargs):
            urls.append(url)
            if url.endswith("/api/tags"):
                return _FakeProbeResponse(
                    payload=tags if tags is not None else {"models": [{"name": "listed-secret:7b"}]}
                )
            if url.endswith("/api/ps") and ps is not None:
                return ps
            raise AssertionError(url)
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": base_url}), \
             patch.object(or_, "_probe_ollama", return_value=reachable), \
             patch.object(FakeAsyncClient, "get", new=async_get), \
             patch.object(or_.httpx, "AsyncClient", FakeAsyncClient):
            resp = client.get(f"/api/onboarding/probe-ollama?{query}")
        return resp, FakeAsyncClient, urls

    @pytest.mark.parametrize(
        "ps,expected",
        [
            (_FakeProbeResponse(payload={"models": [{"name": "running-secret:7b", "model": "running-secret:7b", "size": 123}]}), "running"),
            (_FakeProbeResponse(payload={"models": []}), "idle"),
            (_FakeProbeResponse(payload={"models": [{"name": "nomic-embed-text:latest"}]}), "idle"),
            (_FakeProbeResponse(status_code=500, payload={"models": [{"name": "error-secret:1"}]}), "unknown"),
            (_FakeProbeResponse(json_exc=ValueError("bad json")), "unknown"),
            (_FakeProbeResponse(payload={"models": "not-a-list"}), "unknown"),
            (_FakeProbeResponse(payload={"models": [{"name": ""}]}), "unknown"),
            (_FakeProbeResponse(payload={"models": [{"name": 123}]}), "unknown"),
            (_FakeProbeResponse(payload={"models": [{"name": "a-secret:1", "model": "b-secret:2"}]}), "unknown"),
        ],
        ids=["running", "empty", "nonchat", "http-error", "invalid-json", "invalid-list", "blank", "non-string", "ambiguous"],
    )
    def test_runtime_status(self, client, ps, expected):
        resp, FakeAsyncClient, urls = self._run(client, ps=ps)
        data = resp.json()["data"]
        assert resp.status_code == 200
        assert (data["model_status"], data["runtime_status"]) == ("available", expected)
        assert urls == ["http://localhost:11434/api/tags", "http://localhost:11434/api/ps"]
        assert FakeAsyncClient.instances[1].kwargs == {"timeout": 1.5, "follow_redirects": False}
        assert all(n not in resp.text for n in ("listed-secret:7b", "running-secret:7b", "error-secret", "nomic-embed-text:latest", "a-secret", "b-secret"))

    @pytest.mark.parametrize(
        "kwargs,expected_urls,expected_data",
        [
            ({"reachable": False}, [], {"reachable": False, "model_status": "unavailable"}),
            ({"tags": {"models": []}}, ["http://localhost:11434/api/tags"], {"model_status": "empty"}),
            ({"query": "include_models=true"}, ["http://localhost:11434/api/tags"], {"model_status": "available"}),
            ({"query": "include_runtime=true"}, [], {}),
        ],
        ids=["unavailable", "empty", "old-caller", "runtime-only"],
    )
    def test_skip_ps(self, client, kwargs, expected_urls, expected_data):
        resp, FakeAsyncClient, urls = self._run(
            client,
            ps=_FakeProbeResponse(payload={"models": [{"name": "should-not-run:1"}]}),
            **kwargs,
        )
        data = resp.json()["data"]
        assert resp.status_code == 200
        assert urls == expected_urls
        for key, value in expected_data.items():
            assert data[key] == value
        if not expected_data:
            assert "model_status" not in data
        assert "runtime_status" not in data
        assert len(FakeAsyncClient.instances) == (1 if expected_urls else 0)
        assert all(n not in resp.text for n in ("listed-secret:7b", "should-not-run:1"))

    def test_models_available_uses_tags_path_and_no_redirects(self, client):
        resp, FakeAsyncClient = self._get(
            client,
            _FakeProbeResponse(payload={"models": [{"name": "llama3:latest"}]}),
            base_url="http://10.0.0.5:1234/v1/",
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["model_status"] == "available"
        seen = FakeAsyncClient.instances[0]
        assert seen.calls == [("http://10.0.0.5:1234/api/tags", {})]
        assert seen.kwargs["follow_redirects"] is False
        assert seen.kwargs["timeout"] == 1.5

    def test_models_empty(self, client):
        resp, _ = self._get(client, _FakeProbeResponse(payload={"models": []}))
        assert resp.json()["data"]["model_status"] == "empty"

    def test_models_embedding_only_is_empty(self, client):
        resp, _ = self._get(
            client,
            _FakeProbeResponse(
                payload={
                    "models": [
                        {"name": "qwen3-embedding:4b"},
                        {"name": "all-minilm:latest"},
                        {"name": "BAAI/bge-m3"},
                    ]
                }
            ),
        )
        assert resp.json()["data"]["model_status"] == "empty"

    def test_models_embedding_and_chat_is_available(self, client):
        resp, _ = self._get(
            client,
            _FakeProbeResponse(
                payload={
                    "models": [
                        {"name": "qwen3-embedding:4b"},
                        {"name": "all-minilm:latest"},
                        {"name": "BAAI/bge-m3"},
                        {"name": "qwen3:4b"},
                        {"name": "acme-private-chat"},
                    ]
                }
            ),
        )
        assert resp.json()["data"]["model_status"] == "available"

    def test_models_http_error_is_unreadable(self, client):
        resp, _ = self._get(client, _FakeProbeResponse(status_code=500))
        assert resp.json()["data"]["model_status"] == "unreadable"

    def test_models_invalid_json_is_unreadable(self, client):
        resp, _ = self._get(
            client,
            _FakeProbeResponse(json_exc=ValueError("not json")),
        )
        assert resp.json()["data"]["model_status"] == "unreadable"

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            [],
            {"models": None},
            {"models": "not-a-list"},
            {"models": [{}]},
            {"models": [{"name": ""}]},
            {"models": [{"name": "   "}]},
            {"models": [{"name": 123}]},
        ],
    )
    def test_malformed_payload_is_unreadable(self, client, payload):
        resp, _ = self._get(client, _FakeProbeResponse(payload=payload))
        assert resp.json()["data"]["model_status"] == "unreadable"

    def test_models_available_if_any_named_model(self, client):
        resp, _ = self._get(
            client,
            _FakeProbeResponse(
                payload={"models": [{"name": ""}, {"name": "llama3"}]}
            ),
        )
        assert resp.json()["data"]["model_status"] == "available"

    def test_unreachable_skips_http_and_reports_unavailable(self, client):
        FakeAsyncClient = _fake_async_client(None)
        with patch.object(or_, "_probe_ollama", return_value=False), \
             patch.object(or_.httpx, "AsyncClient", FakeAsyncClient):
            resp = client.get("/api/onboarding/probe-ollama?include_models=true")
        data = resp.json()["data"]
        assert data["reachable"] is False
        assert data["model_status"] == "unavailable"
        assert FakeAsyncClient.instances == []
        assert resp.json()["message"] == "Ollama not detected"

    @pytest.mark.parametrize("query", ["", "?include_models=false"])
    def test_old_callers_get_original_response_and_no_http(self, client, query):
        with patch.object(or_, "_probe_ollama", return_value=True), \
             patch.object(
                 or_.httpx,
                 "AsyncClient",
                 side_effect=AssertionError("old callers must not fetch models"),
             ):
            resp = client.get(f"/api/onboarding/probe-ollama{query}")
        assert resp.status_code == 200
        assert resp.json()["data"] == {
            "reachable": True,
            "host": "localhost",
            "port": 11434,
            "install_url": "https://ollama.com/download",
        }
        assert resp.json()["message"] == "Ollama reachable"
