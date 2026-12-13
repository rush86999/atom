"""Ontology API routes — schema inspection, validation, JSON-LD export (A9).

GET  /api/ontology                 — full schema (entity types + relations)
GET  /api/ontology/export.jsonld   — RDF interchange serialization (JSON-LD 1.1)
POST /api/ontology/validate        — test a (source, relation, target) triple
POST /api/ontology/seed            — idempotent system-ontology seeding
GET  /api/ontology/undeclared      — relation types in use but not declared

Every route requires an authenticated user. #1515: the router was mounted
with none, so export.jsonld?include_graph=true handed the workspace graph to
anonymous callers. tenant_id / workspace_id are caller-supplied overrides —
each caller is bound to its own scope and only WORKSPACE_ADMIN and above may
name another.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from core.auth import User, get_current_user
from core.models import UserRole
from core.personal_scope import resolve_tenant_id, resolve_workspace_id
from core.security.rbac import user_meets_role

logger = logging.getLogger(__name__)

router = APIRouter()

_ADMIN_MIN = UserRole.WORKSPACE_ADMIN


def _ontology(tenant_id: str):
    from core.ontology import get_ontology_service
    return get_ontology_service(tenant_id)


def _scoped_id(current_user: User, requested: Optional[str], resolve, label: str) -> str:
    """The caller's own id, or the requested one when the caller may cross scopes."""
    own = resolve(current_user)
    if requested and requested != own and not user_meets_role(current_user, _ADMIN_MIN):
        raise HTTPException(status_code=403, detail=f"Cross-{label} ontology access denied")
    return requested or own


def _scoped_tenant_id(current_user: User, requested: Optional[str]) -> str:
    return _scoped_id(current_user, requested, resolve_tenant_id, "tenant")


def _scoped_workspace_id(current_user: User, requested: Optional[str]) -> str:
    return _scoped_id(current_user, requested, resolve_workspace_id, "workspace")


@router.get("")
def get_ontology_schema(
    tenant_id: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    scoped_tenant = _scoped_tenant_id(current_user, tenant_id)
    try:
        return _ontology(scoped_tenant).get_schema()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/export.jsonld")
def export_jsonld(
    tenant_id: Optional[str] = Query(default=None),
    include_graph: bool = Query(default=False),
    workspace_id: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    scoped_tenant = _scoped_tenant_id(current_user, tenant_id)
    scoped_workspace = _scoped_workspace_id(current_user, workspace_id)
    try:
        return _ontology(scoped_tenant).to_jsonld(
            include_graph=include_graph, workspace_id=scoped_workspace)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/validate")
def validate_triple(
    body: Dict[str, Any],
    tenant_id: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    scoped_tenant = _scoped_tenant_id(current_user, tenant_id)
    source_type = body.get("source_type")
    relation = body.get("relation")
    target_type = body.get("target_type")
    if not (source_type and relation and target_type):
        raise HTTPException(status_code=422, detail="source_type, relation, target_type required")
    result = _ontology(scoped_tenant).validate_relationship(source_type, relation, target_type)
    return {"ok": result.ok, "declared": result.declared, "reason": result.reason}


@router.post("/seed")
def seed_ontology(
    tenant_id: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    scoped_tenant = _scoped_tenant_id(current_user, tenant_id)
    try:
        return _ontology(scoped_tenant).ensure_seeded()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/undeclared")
def undeclared_relations(
    workspace_id: Optional[str] = Query(default=None),
    tenant_id: Optional[str] = Query(default=None),
    limit: int = Query(default=25, le=200),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    scoped_tenant = _scoped_tenant_id(current_user, tenant_id)
    scoped_workspace = _scoped_workspace_id(current_user, workspace_id)
    return {"undeclared": _ontology(scoped_tenant).undeclared_relations_in_use(scoped_workspace, limit)}
