"""RED tests — issue #1515: /api/ontology was mounted without authentication.

``api/ontology_routes.py`` exposed all five endpoints with no
``get_current_user`` dependency and took ``tenant_id`` / ``workspace_id``
straight from the query string, so an unauthenticated client could read:

  * GET /export.jsonld?include_graph=true — tenant schema plus up to 500
    GraphNode and 1,000 GraphEdge rows (people, organizations, deals, ...)
  * GET /undeclared — the workspace's relation-type census
  * GET /            — the tenant's custom ontology schema

Wave 93–105 convention (tests/test_round80_integration_journey_auth.py):
data/action routes require ``Depends(get_current_user)``. The sibling routers
over the same graph — api/graphrag_routes.py and api/ontology_draft_routes.py
— already did; this one was never aligned.

The fix also binds each caller to its own tenant/workspace
(core.personal_scope resolvers). WORKSPACE_ADMIN and above may name another
one — the same floor api/ontology_draft_routes.py uses.

TDD: every anonymous assertion here was RED (200) before the fix.
"""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import ontology_routes as ont
from core.auth import get_current_user
from core.models import User, UserRole

VALIDATE_BODY = {"source_type": "Person", "relation": "OWNS", "target_type": "Project"}

# Roles below the admin floor are bound to their own scope; the floor and
# above may name another. Enumerated role by role — hand-maintained role
# lists kept inverting admin/owner out of WORKSPACE_ADMIN+ gates (see
# core/security/rbac.py).
BOUND_ROLES = [UserRole.GUEST, UserRole.VIEWER, UserRole.MEMBER, UserRole.TEAM_LEAD]
ADMIN_ROLES = [
    UserRole.WORKSPACE_ADMIN, UserRole.ADMIN, UserRole.OWNER, UserRole.SUPER_ADMIN,
]

ANONYMOUS_GETS = [
    "/api/ontology",
    "/api/ontology?tenant_id=other-tenant",
    "/api/ontology/export.jsonld",
    "/api/ontology/export.jsonld?include_graph=true",
    "/api/ontology/export.jsonld?include_graph=true&tenant_id=other-tenant&workspace_id=other-ws",
    "/api/ontology/undeclared",
    "/api/ontology/undeclared?workspace_id=other-ws",
]


def _user(role=UserRole.MEMBER, tenant_id="t-1", workspace_id="ws-1"):
    user = MagicMock(spec=User)
    user.id = "u-1"
    user.role = role
    user.tenant_id = tenant_id
    user.workspace_id = workspace_id
    return user


def _client(auth_user=None):
    """Bare app carrying only the ontology router. The real
    ``get_current_user`` stays in place unless a user is supplied."""
    app = FastAPI()
    app.include_router(ont.router, prefix="/api/ontology")
    if auth_user is not None:
        app.dependency_overrides[get_current_user] = lambda: auth_user
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_service(monkeypatch):
    """Recording stand-in for the per-tenant OntologyService: scope tests
    assert which ids the routes hand it, without any database."""
    service = MagicMock()
    service.get_schema.return_value = {"entity_types": [], "relations": []}
    service.to_jsonld.return_value = {"@graph": []}
    service.validate_relationship.return_value = SimpleNamespace(ok=True, declared=True, reason="")
    service.ensure_seeded.return_value = {"entity_types_created": 0, "relations_created": 0}
    service.undeclared_relations_in_use.return_value = []

    tenants = []

    def _ontology(tenant_id):
        tenants.append(tenant_id)
        return service

    monkeypatch.setattr(ont, "_ontology", _ontology)
    return service, tenants


@pytest.fixture
def graph_service(monkeypatch):
    """Real OntologyService over a private in-memory graph: two nodes and a
    named edge that an export must (authenticated) or must not (anonymous)
    surface. StaticPool keeps the one :memory: database across the
    TestClient's worker thread."""
    import core.ontology as ontology_pkg
    from core.models import (
        Base, EntityTypeDefinition, GraphEdge, GraphNode, RelationTypeDefinition,
    )
    from core.ontology.ontology_service import OntologyService

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine, tables=[
        EntityTypeDefinition.__table__, RelationTypeDefinition.__table__,
        GraphNode.__table__, GraphEdge.__table__,
    ])
    maker = sessionmaker(bind=engine)

    @contextmanager
    def factory():
        session = maker()
        try:
            yield session
        finally:
            session.close()

    service = OntologyService(tenant_id="default", session_factory=factory)
    service.ensure_seeded()
    with factory() as session:
        session.add_all([
            GraphNode(id="n-alice", workspace_id="default", name="Alice Example", type="Person"),
            GraphNode(id="n-acme", workspace_id="default", name="Acme Example", type="Organization"),
            GraphEdge(
                id="e-1", workspace_id="default", source_node_id="n-alice",
                target_node_id="n-acme", relationship_type="OWNS",
            ),
        ])
        session.commit()

    monkeypatch.setattr(
        ontology_pkg, "get_ontology_service", lambda tenant_id="default": service,
    )
    return service


def _exported_ids(resp):
    return {node["@id"] for node in resp.json()["@graph"]}


# ---------------------------------------------------------------------------
# Anonymous callers — 401 on every route, nothing read
# ---------------------------------------------------------------------------

class TestAnonymousDenied:
    @pytest.mark.parametrize("path", ANONYMOUS_GETS)
    def test_get_routes_401(self, fake_service, path):
        assert _client().get(path).status_code == 401

    def test_post_routes_401(self, fake_service):
        client = _client()
        assert client.post("/api/ontology/validate?tenant_id=t-1", json=VALIDATE_BODY).status_code == 401
        assert client.post("/api/ontology/seed?tenant_id=t-1").status_code == 401

    def test_no_ontology_read_reaches_the_service(self, fake_service):
        service, tenants = fake_service
        client = _client()
        for path in ANONYMOUS_GETS:
            client.get(path)
        client.post("/api/ontology/validate?tenant_id=t-1", json=VALIDATE_BODY)
        client.post("/api/ontology/seed?tenant_id=t-1")
        assert tenants == []
        assert service.to_jsonld.call_count == 0
        assert service.undeclared_relations_in_use.call_count == 0
        assert service.ensure_seeded.call_count == 0

    def test_anonymous_export_does_not_leak_graph(self, graph_service):
        resp = _client().get("/api/ontology/export.jsonld?include_graph=true")
        assert resp.status_code == 401
        assert "n-alice" not in resp.text

    def test_mounted_with_auth_in_main_app(self):
        """The mounted surface, not just the module: a request through the
        real app must be refused too."""
        from main_api_app import app

        client = TestClient(app, raise_server_exceptions=False)
        for path in ANONYMOUS_GETS:
            assert client.get(path).status_code == 401, path


# ---------------------------------------------------------------------------
# Authenticated callers — still served
# ---------------------------------------------------------------------------

class TestAuthenticatedStillServed:
    def test_all_five_routes_200_for_member(self, graph_service):
        client = _client(_user(tenant_id="default", workspace_id="default"))
        assert client.get("/api/ontology").status_code == 200
        assert client.get("/api/ontology/undeclared").status_code == 200
        assert client.post("/api/ontology/validate", json=VALIDATE_BODY).status_code == 200
        assert client.post("/api/ontology/seed").status_code == 200
        assert client.get("/api/ontology/export.jsonld").status_code == 200

    def test_export_still_carries_graph_entities(self, graph_service):
        client = _client(_user(tenant_id="default", workspace_id="default"))
        resp = client.get("/api/ontology/export.jsonld?include_graph=true")
        assert resp.status_code == 200
        ids = _exported_ids(resp)
        assert "https://atom.local/ontology/entity/n-alice" in ids
        assert "https://atom.local/ontology/entity/n-acme" in ids
        assert "https://atom.local/ontology/edge/e-1" in ids

    def test_mounted_in_main_app(self, graph_service):
        from main_api_app import app

        app.dependency_overrides[get_current_user] = lambda: _user(
            tenant_id="default", workspace_id="default",
        )
        try:
            resp = TestClient(app, raise_server_exceptions=False).get(
                "/api/ontology/export.jsonld?include_graph=true",
            )
        finally:
            app.dependency_overrides.pop(get_current_user, None)
        assert resp.status_code == 200
        assert "https://atom.local/ontology/entity/n-alice" in _exported_ids(resp)


# ---------------------------------------------------------------------------
# Scope — caller's own tenant/workspace unless admin
# ---------------------------------------------------------------------------

class TestScope:
    def test_bound_to_own_scope_by_default(self, fake_service):
        service, tenants = fake_service
        client = _client(_user())
        assert client.get("/api/ontology").status_code == 200
        assert client.get("/api/ontology/export.jsonld?include_graph=true").status_code == 200
        assert client.get("/api/ontology/undeclared").status_code == 200
        assert client.post("/api/ontology/validate", json=VALIDATE_BODY).status_code == 200
        assert client.post("/api/ontology/seed").status_code == 200
        assert tenants == ["t-1"] * 5
        assert service.to_jsonld.call_args.kwargs == {
            "include_graph": True, "workspace_id": "ws-1",
        }
        assert service.undeclared_relations_in_use.call_args.args == ("ws-1", 25)

    def test_caller_may_name_its_own_scope(self, fake_service):
        service, tenants = fake_service
        client = _client(_user())
        assert client.get("/api/ontology?tenant_id=t-1").status_code == 200
        assert client.get("/api/ontology/export.jsonld?tenant_id=t-1&workspace_id=ws-1").status_code == 200
        assert client.get("/api/ontology/undeclared?tenant_id=t-1&workspace_id=ws-1").status_code == 200
        assert tenants == ["t-1"] * 3
        assert service.undeclared_relations_in_use.call_args.args == ("ws-1", 25)

    def test_empty_ids_fall_back_to_own_scope(self, fake_service):
        _, tenants = fake_service
        client = _client(_user())
        assert client.get("/api/ontology?tenant_id=").status_code == 200
        assert client.get("/api/ontology/export.jsonld?tenant_id=&workspace_id=").status_code == 200
        assert tenants == ["t-1"] * 2

    @pytest.mark.parametrize("role", BOUND_ROLES)
    def test_non_admin_cannot_name_another_tenant(self, fake_service, role):
        service, tenants = fake_service
        client = _client(_user(role=role))
        assert client.get("/api/ontology?tenant_id=other-tenant").status_code == 403
        assert client.get(
            "/api/ontology/export.jsonld?include_graph=true&tenant_id=other-tenant",
        ).status_code == 403
        assert client.get("/api/ontology/undeclared?tenant_id=other-tenant").status_code == 403
        assert client.post(
            "/api/ontology/validate?tenant_id=other-tenant", json=VALIDATE_BODY,
        ).status_code == 403
        assert client.post("/api/ontology/seed?tenant_id=other-tenant").status_code == 403
        assert tenants == []
        assert service.to_jsonld.call_count == 0

    @pytest.mark.parametrize("role", BOUND_ROLES)
    def test_non_admin_cannot_name_another_workspace(self, fake_service, role):
        service, tenants = fake_service
        client = _client(_user(role=role))
        assert client.get(
            "/api/ontology/export.jsonld?include_graph=true&workspace_id=other-ws",
        ).status_code == 403
        assert client.get("/api/ontology/undeclared?workspace_id=other-ws").status_code == 403
        assert tenants == []
        assert service.to_jsonld.call_count == 0
        assert service.undeclared_relations_in_use.call_count == 0

    @pytest.mark.parametrize("role", ADMIN_ROLES)
    def test_admin_may_name_another_tenant_or_workspace(self, fake_service, role):
        service, tenants = fake_service
        client = _client(_user(role=role))
        assert client.get("/api/ontology?tenant_id=other-tenant").status_code == 200
        assert client.get(
            "/api/ontology/export.jsonld?include_graph=true&tenant_id=other-tenant&workspace_id=other-ws",
        ).status_code == 200
        assert client.get("/api/ontology/undeclared?tenant_id=other-tenant&workspace_id=other-ws").status_code == 200
        assert client.post(
            "/api/ontology/validate?tenant_id=other-tenant", json=VALIDATE_BODY,
        ).status_code == 200
        assert client.post("/api/ontology/seed?tenant_id=other-tenant").status_code == 200
        assert tenants == ["other-tenant"] * 5
        assert service.to_jsonld.call_args.kwargs == {
            "include_graph": True, "workspace_id": "other-ws",
        }
        assert service.undeclared_relations_in_use.call_args.args == ("other-ws", 25)

    def test_tenant_on_other_route_does_not_unlock_workspace(self, fake_service):
        """Scopes are checked independently: an admin-level tenant id on a
        workspace-scoped route must not carry a non-admin across."""
        service, tenants = fake_service
        client = _client(_user())
        resp = client.get("/api/ontology/undeclared?tenant_id=t-1&workspace_id=other-ws")
        assert resp.status_code == 403
        assert tenants == []

    def test_user_without_tenant_resolves_to_personal_scope(self, fake_service):
        """The admin_bootstrap user carries NULL tenant/workspace columns;
        the resolvers' Personal-Edition fallback is what scopes it."""
        service, tenants = fake_service
        client = _client(_user(role=UserRole.MEMBER, tenant_id=None, workspace_id=None))
        assert client.get("/api/ontology").status_code == 200
        assert client.get("/api/ontology?tenant_id=default").status_code == 200
        assert client.get("/api/ontology/export.jsonld?include_graph=true").status_code == 200
        assert client.get("/api/ontology/undeclared").status_code == 200
        assert tenants == ["default"] * 4
        assert service.to_jsonld.call_args.kwargs == {
            "include_graph": True, "workspace_id": "default",
        }
