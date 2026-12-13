"""RED tests — issue #1515: /api/ontology was mounted without authentication.

``api/ontology_routes.py`` exposed all five endpoints with no
``get_current_user`` dependency, so an unauthenticated client could read:

  * GET /export.jsonld?include_graph=true — the ontology schema plus up to
    500 GraphNode and 1,000 GraphEdge rows (people, organizations, deals, ...)
  * GET /undeclared — the relation types in use
  * GET /            — the ontology schema

This is a single-tenant app: the fix is authentication, and tenant_id /
workspace_id keep their long-standing defaults untouched.

Wave 93–105 convention (tests/test_round80_integration_journey_auth.py):
data/action routes require ``Depends(get_current_user)``. The sibling routers
over the same graph — api/graphrag_routes.py and api/ontology_draft_routes.py
— already did; this one was never aligned.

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

ANONYMOUS_GETS = [
    "/api/ontology",
    "/api/ontology/export.jsonld",
    "/api/ontology/export.jsonld?include_graph=true",
    "/api/ontology/undeclared",
]


def _user(role=UserRole.MEMBER):
    user = MagicMock(spec=User)
    user.id = "u-1"
    user.role = role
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
    """Recording stand-in for the OntologyService: the route tests assert
    whether and with which ids it is consulted, without any database."""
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
        assert client.post("/api/ontology/validate", json=VALIDATE_BODY).status_code == 401
        assert client.post("/api/ontology/seed").status_code == 401

    def test_no_ontology_read_reaches_the_service(self, fake_service):
        service, tenants = fake_service
        client = _client()
        for path in ANONYMOUS_GETS:
            client.get(path)
        client.post("/api/ontology/validate", json=VALIDATE_BODY)
        client.post("/api/ontology/seed")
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
# Authenticated callers — still served, exactly as before the fix
# ---------------------------------------------------------------------------

class TestAuthenticatedStillServed:
    def test_all_five_routes_200_for_member(self, graph_service):
        client = _client(_user())
        assert client.get("/api/ontology").status_code == 200
        assert client.get("/api/ontology/undeclared").status_code == 200
        assert client.post("/api/ontology/validate", json=VALIDATE_BODY).status_code == 200
        assert client.post("/api/ontology/seed").status_code == 200
        assert client.get("/api/ontology/export.jsonld").status_code == 200

    def test_signed_in_caller_is_served_without_naming_ids(self, fake_service):
        """Single-tenant app: tenant_id / workspace_id keep their long-standing
        defaults, so a caller that names nothing is served as it always was."""
        service, tenants = fake_service
        client = _client(_user())
        assert client.get("/api/ontology").status_code == 200
        assert client.get("/api/ontology/export.jsonld?include_graph=true").status_code == 200
        assert client.get("/api/ontology/undeclared").status_code == 200
        assert tenants == ["default"] * 3
        assert service.to_jsonld.call_args.kwargs == {
            "include_graph": True, "workspace_id": "default",
        }
        assert service.undeclared_relations_in_use.call_args.args == ("default", 25)

    def test_export_still_carries_graph_entities(self, graph_service):
        client = _client(_user())
        resp = client.get("/api/ontology/export.jsonld?include_graph=true")
        assert resp.status_code == 200
        ids = _exported_ids(resp)
        assert "https://atom.local/ontology/entity/n-alice" in ids
        assert "https://atom.local/ontology/entity/n-acme" in ids
        assert "https://atom.local/ontology/edge/e-1" in ids

    def test_mounted_in_main_app(self, graph_service):
        from main_api_app import app

        app.dependency_overrides[get_current_user] = lambda: _user()
        try:
            resp = TestClient(app, raise_server_exceptions=False).get(
                "/api/ontology/export.jsonld?include_graph=true",
            )
        finally:
            app.dependency_overrides.pop(get_current_user, None)
        assert resp.status_code == 200
        assert "https://atom.local/ontology/entity/n-alice" in _exported_ids(resp)
