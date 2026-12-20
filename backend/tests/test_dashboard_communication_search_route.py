"""HTTP tests for GET /api/memory/communications/search."""
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from api import memory_routes

SEARCH_URL = "/api/memory/communications/search"


@pytest.fixture
def env(monkeypatch):
    table = object()
    state = SimpleNamespace(
        table=table,
        service_calls=[],
        records=[],
        service_error=None,
        service_hook=None,
    )

    def search_dashboard_communications(
        table_arg, *, owner_user_id, query, limit, app_type, tag, vector=None
    ):
        state.service_calls.append(
            {
                "table": table_arg,
                "owner_user_id": owner_user_id,
                "query": query,
                "limit": limit,
                "app_type": app_type,
                "tag": tag,
            }
        )
        if state.service_error is not None:
            raise state.service_error
        if state.service_hook is not None:
            return state.service_hook(
                table_arg,
                owner_user_id=owner_user_id,
                query=query,
                limit=limit,
                app_type=app_type,
                tag=tag,
            )
        return state.records

    search_module = types.ModuleType("core.dashboard_communication_search")
    search_module.search_dashboard_communications = search_dashboard_communications
    monkeypatch.setitem(
        sys.modules, "core.dashboard_communication_search", search_module
    )
    return state


@pytest.fixture
def stub_cold_opener(env, monkeypatch):
    calls = []

    def open_cold_communication_table(workspace_id):
        calls.append(workspace_id)
        return env.table

    monkeypatch.setattr(
        memory_routes,
        "_open_cold_communication_table",
        open_cold_communication_table,
    )
    return calls


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(memory_routes.router)
    yield application
    application.dependency_overrides.clear()


def _user(**overrides):
    values = {
        "id": "user-123",
        "workspace_id": "workspace-abc",
        "tenant_id": "tenant-xyz",
        "email": "member@example.com",
        "workspaces": [],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _client_for(app, user):
    app.dependency_overrides[memory_routes.get_current_user] = lambda: user
    return TestClient(app)


@pytest.fixture
def lancedb_root(tmp_path, monkeypatch):
    root = tmp_path / "atom_memory"
    monkeypatch.setenv("LANCEDB_URI_BASE", str(root))
    return root


def _create_synthetic_communications_table(workspace_dir):
    lancedb = pytest.importorskip("lancedb")
    workspace_dir.mkdir(parents=True, exist_ok=True)
    db = lancedb.connect(str(workspace_dir))
    table = db.create_table(
        "atom_communications",
        data=[
            {
                "id": "comm-1",
                "content": "Quarterly planning notes",
                "sender": "alice@example.com",
                "timestamp": "2026-01-02T03:04:05Z",
                "app_type": "slack",
                "subject": "Planning",
                "owner_user_id": "user-123",
                "workspace_id": "workspace-abc",
            }
        ],
    )
    table.create_fts_index("content")


def _snapshot_files(root):
    return {
        path.relative_to(root): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _fts_search_hits(
    table, *, owner_user_id, query, limit, app_type, tag
):
    return table.search(query, query_type="fts").limit(limit).to_list()


def test_signed_scope_source_projection_and_filters(
    app, env, stub_cold_opener
):
    env.records = [
        {
            "id": "comm-1",
            "content": "Quarterly plan",
            "sender": "alice@example.com",
            "timestamp": "2026-01-02T03:04:05Z",
            "app_type": "slack",
            "subject": "Planning",
            "workspace_id": "from-record-workspace",
            "owner_user_id": "someone-else",
            "hidden": "must-not-leak",
        }
    ]
    client = _client_for(app, _user())
    response = client.get(
        SEARCH_URL,
        params={
            "query": "quarterly",
            "limit": 7,
            "tag": "planning",
            "app_id": "slack",
            "workspace_id": "attacker-workspace",
            "owner_user_id": "attacker",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "results": [
            {
                "id": "comm-1",
                "content": "Quarterly plan",
                "sender": "alice@example.com",
                "timestamp": "2026-01-02T03:04:05Z",
                "app_type": "slack",
                "subject": "Planning",
            }
        ],
    }
    assert stub_cold_opener == ["workspace-abc"]
    assert env.service_calls == [
        {
            "table": env.table,
            "owner_user_id": "user-123",
            "query": "quarterly",
            "limit": 7,
            "app_type": "slack",
            "tag": "planning",
        }
    ]


def test_scope_uses_authoritative_relationship_binding(
    app, env, stub_cold_opener
):
    user = _user(
        workspace_id=None,
        workspaces=[SimpleNamespace(id="workspace-relationship")],
    )
    client = _client_for(app, user)
    response = client.get(SEARCH_URL, params={"query": "hello"})

    assert response.status_code == 200
    assert stub_cold_opener == ["workspace-relationship"]


def test_successful_empty_result_is_explicit(app, env, stub_cold_opener):
    env.records = []
    client = _client_for(app, _user())
    response = client.get(SEARCH_URL, params={"query": "nothing"})

    assert response.status_code == 200
    assert response.json() == {"success": True, "results": []}
    assert env.service_calls == [
        {
            "table": env.table,
            "owner_user_id": "user-123",
            "query": "nothing",
            "limit": 20,
            "app_type": None,
            "tag": None,
        }
    ]


def test_limit_bounds_are_inclusive(app, env, stub_cold_opener):
    client = _client_for(app, _user())
    for limit in (1, 100):
        response = client.get(
            SEARCH_URL, params={"query": "hello", "limit": limit}
        )
        assert response.status_code == 200
    assert [call["limit"] for call in env.service_calls] == [1, 100]


def test_service_error_is_controlled_and_leaks_nothing(
    app, env, stub_cold_opener
):
    env.service_error = RuntimeError("boom secret-token raw-row")
    client = _client_for(app, _user())
    response = client.get(SEARCH_URL, params={"query": "explode"})

    assert response.status_code == 500
    assert response.json() == {"detail": "Communication search failed."}
    assert "boom" not in response.text
    assert "secret-token" not in response.text
    assert "raw-row" not in response.text
    assert "results" not in response.json()


def test_store_unavailable_returns_503_not_empty_success(
    app, env, tmp_path, monkeypatch
):
    missing_root = tmp_path / "missing-store"
    monkeypatch.setenv("LANCEDB_URI_BASE", str(missing_root))
    client = _client_for(app, _user())
    response = client.get(SEARCH_URL, params={"query": "hello"})

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Communication search store is unavailable."
    }
    assert env.service_calls == []
    assert not missing_root.exists()


def test_cold_existing_table_opens_without_initializing_storage(
    app, env, lancedb_root
):
    _create_synthetic_communications_table(lancedb_root / "workspace-abc")
    env.service_hook = _fts_search_hits
    client = _client_for(app, _user())
    response = client.get(
        SEARCH_URL,
        params={
            "query": "quarterly",
            "limit": 7,
            "tag": "planning",
            "app_id": "slack",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert [result["id"] for result in payload["results"]] == ["comm-1"]
    assert len(env.service_calls) == 1
    call = env.service_calls[0]
    assert call["table"] is not None
    assert call["owner_user_id"] == "user-123"
    assert call["query"] == "quarterly"
    assert call["limit"] == 7
    assert call["app_type"] == "slack"
    assert call["tag"] == "planning"


def test_cold_absent_table_returns_503_without_creating_or_falling_back(
    app, env, lancedb_root
):
    workspace_dir = lancedb_root / "workspace-abc"
    workspace_dir.mkdir(parents=True)
    _create_synthetic_communications_table(lancedb_root / "workspace-other")
    before = sorted(
        path.relative_to(lancedb_root)
        for path in lancedb_root.rglob("*")
    )
    client = _client_for(app, _user())
    response = client.get(SEARCH_URL, params={"query": "hello"})

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Communication search store is unavailable."
    }
    assert not (workspace_dir / "atom_communications.lance").exists()
    after = sorted(
        path.relative_to(lancedb_root)
        for path in lancedb_root.rglob("*")
    )
    assert after == before
    assert env.service_calls == []


def test_cold_missing_root_returns_503_without_creating_storage(
    app, env, lancedb_root
):
    assert not lancedb_root.exists()
    client = _client_for(app, _user())
    response = client.get(SEARCH_URL, params={"query": "hello"})

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Communication search store is unavailable."
    }
    assert not lancedb_root.exists()
    assert env.service_calls == []


def test_cold_workspace_outside_configured_root_is_refused(
    app, env, lancedb_root, tmp_path
):
    outside_dir = tmp_path / "workspace-outside"
    _create_synthetic_communications_table(outside_dir)
    before = _snapshot_files(outside_dir)
    client = _client_for(
        app, _user(workspace_id="../workspace-outside")
    )
    response = client.get(SEARCH_URL, params={"query": "hello"})

    assert response.status_code == 503
    assert env.service_calls == []
    assert _snapshot_files(outside_dir) == before


def test_cold_search_leaves_existing_store_files_byte_identical(
    app, env, lancedb_root
):
    workspace_dir = lancedb_root / "workspace-abc"
    _create_synthetic_communications_table(workspace_dir)
    before = _snapshot_files(workspace_dir)
    assert before

    def search_and_return_empty(
        table, *, owner_user_id, query, limit, app_type, tag
    ):
        hits = table.search(query, query_type="fts").limit(limit).to_list()
        assert hits
        return []

    env.service_hook = search_and_return_empty
    client = _client_for(app, _user())
    response = client.get(SEARCH_URL, params={"query": "quarterly"})

    assert response.status_code == 200
    assert response.json() == {"success": True, "results": []}
    assert env.service_calls[0]["owner_user_id"] == "user-123"
    after = _snapshot_files(workspace_dir)
    assert after == before


def test_unbound_user_is_rejected_without_default_fallback(
    app, env, stub_cold_opener
):
    unbound = _user(
        id="user-unbound",
        workspace_id=None,
        tenant_id=None,
        email="unbound@example.com",
    )
    client = _client_for(app, unbound)
    response = client.get(
        SEARCH_URL,
        params={
            "query": "hello",
            "workspace_id": "default",
            "owner_user_id": "admin",
        },
    )

    assert response.status_code == 403
    assert "results" not in response.json()
    assert stub_cold_opener == []
    assert env.service_calls == []


def test_missing_owner_is_rejected_before_store(app, env, stub_cold_opener):
    client = _client_for(app, _user(id="   "))
    response = client.get(SEARCH_URL, params={"query": "hello"})

    assert response.status_code == 403
    assert "results" not in response.json()
    assert stub_cold_opener == []
    assert env.service_calls == []


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"query": ""},
        {"query": "x" * 5001},
        {"query": "hello", "limit": "0"},
        {"query": "hello", "limit": "101"},
        {"query": "hello", "limit": "not-an-int"},
    ],
)
def test_typed_query_validation_rejects_bad_input(
    app, env, stub_cold_opener, params
):
    client = _client_for(app, _user())
    response = client.get(SEARCH_URL, params=params)

    assert response.status_code == 422
    assert stub_cold_opener == []
    assert env.service_calls == []


def test_unauthenticated_request_is_rejected(app, env, stub_cold_opener):
    def deny():
        raise HTTPException(status_code=401, detail="Not authenticated")

    app.dependency_overrides[memory_routes.get_current_user] = deny
    response = TestClient(app).get(SEARCH_URL, params={"query": "hello"})

    assert response.status_code == 401
    assert stub_cold_opener == []
    assert env.service_calls == []
