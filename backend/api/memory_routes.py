"""
Memory Routes - API endpoints for scoped memory storage and retrieval.

The key/value and session-context mutations are durable and tenant/user/agent
scoped. They use the existing ``TenantSetting`` store and ``AuditLog`` ledger;
no process-global dictionaries are shared across callers.
"""
from collections.abc import Mapping
from datetime import datetime
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import unquote, urlparse

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.api_governance import ActionComplexity, require_governance
from core.auth import get_current_user, User
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.memory_write_service import (
    delete_memory as _delete_memory,
    read_context as _read_context,
    read_memory as _read_memory,
    search_memory as _search_memory,
    store_memory as _store_memory,
    update_context as _update_context,
)
from core.personal_scope import (
    DocumentScopeResolutionError,
    DocumentScopeUnavailable,
    resolve_document_workspace_id,
)

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/memory", tags=["Memory"])


# Pydantic Models
class MemoryStoreRequest(BaseModel):
    key: str = Field(..., min_length=1, description="Memory key")
    value: Any = Field(..., description="Memory value")
    metadata: Optional[Dict[str, Any]] = Field(
        None, description="Additional metadata")


class MemoryResponse(BaseModel):
    key: str
    value: Any
    metadata: Optional[Dict[str, Any]] = None
    timestamp: str
    verification: Optional[Dict[str, Any]] = None
    operation_id: Optional[str] = None
    audit_id: Optional[str] = None


class ContextResponse(BaseModel):
    session_id: str
    context: Dict[str, Any]
    timestamp: str
    verification: Optional[Dict[str, Any]] = None
    operation_id: Optional[str] = None
    audit_id: Optional[str] = None


def _raise_memory_write(result: Dict[str, Any]) -> None:
    """Map the verified-write envelope to a safe HTTP error."""
    status_value = str(result.get("status") or "")
    if status_value == "refused":
        raise HTTPException(
            status_code=int(result.get("http_status") or 409),
            detail={
                "error": {
                    "code": result.get("error_code") or "CONFLICT",
                    "message": result.get("error") or "Request refused",
                },
                "field": result.get("field"),
                "verification": result.get("verification"),
            },
        )
    if status_value == "conflict":
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": result.get("error_code") or "STALE_TARGET",
                    "message": result.get("error") or "Conflict",
                },
                "verification": result.get("verification"),
            },
        )
    if status_value == "not_applied":
        raise HTTPException(
            status_code=int(result.get("http_status") or 409),
            detail={
                "error": {
                    "code": result.get("error_code")
                    or "MEMORY_TRANSACTION_ROLLED_BACK",
                    "message": result.get("error")
                    or "The memory operation did not apply.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
            },
        )
    if status_value in ("committed_unverified", "effect_unknown"):
        code = (
            "MEMORY_EFFECT_UNKNOWN"
            if status_value == "effect_unknown"
            else "MEMORY_COMMITTED_UNVERIFIED")
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": code,
                    "message": result.get("message")
                    or "The memory operation outcome is uncertain.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
                "target_id": result.get("target_id"),
            },
        )


# Static routes MUST come before parameterized routes
@router.get("/stats")
async def get_memory_stats(
    workspace_id: str = "default",
    current_user: User = Depends(get_current_user),
):
    """
    Get memory statistics from LanceDB.

    Returns aggregated entity counts from all integrations, broken down by
    integration and entity type. This is a read-only statistics surface and is
    outside the scoped key/value memory contract.
    """
    try:
        try:
            from core.lancedb_handler import get_lancedb_handler

            lancedb = get_lancedb_handler(workspace_id)
            docs = lancedb.list_documents("documents", limit=10000)

            by_integration: Dict[str, int] = {}
            for doc in docs:
                integration = (doc.get("metadata") or {}).get(
                    "integration_id", "unknown")
                by_integration[integration] = (
                    by_integration.get(integration, 0) + 1)

            stats = {
                "total_entities": len(docs),
                "by_integration": by_integration,
                "by_entity_type": {},
                "last_updated": datetime.now().isoformat(),
            }
        except ImportError:
            stats = {
                "total_entities": 0,
                "by_integration": {},
                "by_entity_type": {},
                "last_updated": datetime.now().isoformat(),
                "error": "LanceDB not available",
            }

        return router.success_response(
            data=stats, message="Memory statistics retrieved")

    except Exception:
        logger.error("Failed to get memory stats")
        return router.success_response(
            data={
                "total_entities": 0,
                "by_integration": {},
                "by_entity_type": {},
                "error": "Failed to retrieve statistics",
            },
            message="Failed to retrieve statistics",
        )


@router.get("/search")
async def search_memory(
    q: str,
    limit: int = 10,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    agent_id: Optional[str] = None,
):
    """Search only the caller's scoped memory entries."""
    results = _search_memory(
        db, actor=current_user, q=q, limit=limit, agent_id=agent_id)
    return router.success_response(
        data=results,
        metadata={"query": q, "count": len(results)},
    )


_COMMUNICATION_RESULT_FIELDS = (
    "id", "content", "sender", "timestamp", "app_type", "subject")
_COMMUNICATION_QUERY_MAX_LENGTH = 500
_COMMUNICATION_TABLE_NAME = "atom_communications"
_COMMUNICATION_TABLE_DIRECTORY = f"{_COMMUNICATION_TABLE_NAME}.lance"
_DEFAULT_COMMUNICATION_LANCEDB_ROOT = (
    Path(__file__).resolve().parents[1] / "data" / "atom_memory"
)
_COMMUNICATION_DEPENDENCY_UNSET = object()
# Overridable seam for the separately authored search service module.
# It is imported lazily when unset so missing dependencies fail closed.
search_dashboard_communications: Any = _COMMUNICATION_DEPENDENCY_UNSET


def _communication_search_service() -> Any:
    if search_dashboard_communications is not _COMMUNICATION_DEPENDENCY_UNSET:
        return search_dashboard_communications
    from core.dashboard_communication_search import (
        search_dashboard_communications as service,
    )
    return service


def _configured_communication_lancedb_root() -> Path:
    configured = os.environ.get("LANCEDB_URI_BASE")
    if configured is None or not configured.strip():
        return _DEFAULT_COMMUNICATION_LANCEDB_ROOT
    configured = configured.strip()
    if configured.startswith("file://"):
        parsed = urlparse(configured)
        if parsed.netloc not in ("", "localhost"):
            raise ValueError("Unsupported communication store base URI")
        return Path(unquote(parsed.path))
    return Path(configured)


def _existing_communication_workspace_path(workspace_id: str) -> Optional[Path]:
    """Return the exact existing workspace path, without creating anything."""
    if not isinstance(workspace_id, str) or not workspace_id:
        return None
    if workspace_id in (".", "..") or "\x00" in workspace_id:
        return None
    if "/" in workspace_id or "\\" in workspace_id:
        return None

    try:
        root_path = _configured_communication_lancedb_root().expanduser()
        resolved_root = root_path.resolve(strict=False)
        workspace_path = root_path / workspace_id
        resolved_workspace = workspace_path.resolve(strict=False)
        if resolved_workspace == resolved_root:
            return None
        if not resolved_workspace.is_relative_to(resolved_root):
            return None
        if (
            resolved_workspace.parent != resolved_root
            or resolved_workspace.name != workspace_id
        ):
            return None
        resolved_table = (
            workspace_path / _COMMUNICATION_TABLE_DIRECTORY
        ).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None

    if resolved_table.parent != resolved_workspace:
        return None
    if resolved_table.name != _COMMUNICATION_TABLE_DIRECTORY:
        return None
    if not resolved_table.is_dir():
        return None
    return workspace_path


def _open_cold_communication_table(workspace_id: str) -> Any:
    """Open an already-published workspace table without creating storage."""
    workspace_path = _existing_communication_workspace_path(workspace_id)
    if workspace_path is None:
        raise FileNotFoundError(
            "No existing communication table for the requested workspace.")
    import lancedb

    return lancedb.connect(str(workspace_path)).open_table(
        _COMMUNICATION_TABLE_NAME)


def _resolve_communication_scope(current_user: User) -> Tuple[str, str]:
    try:
        workspace_id = resolve_document_workspace_id(current_user)
    except DocumentScopeUnavailable as exc:
        logger.warning(
            "Communication search refused: no eligible scope; error_class=%s",
            type(exc).__name__)
        raise HTTPException(
            status_code=403,
            detail=(
                "This account has no document workspace binding, so "
                "communication search was refused."),
        ) from exc
    except DocumentScopeResolutionError as exc:
        logger.warning(
            "Communication search refused: scope resolution failed; "
            "error_class=%s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail=(
                "The document workspace binding could not be resolved, so "
                "communication search was refused."),
        ) from exc
    if not workspace_id:
        raise HTTPException(
            status_code=403,
            detail=(
                "This account has no document workspace binding, so "
                "communication search was refused."),
        )
    owner_user_id = str(getattr(current_user, "id", "") or "").strip()
    if not owner_user_id:
        raise HTTPException(
            status_code=403,
            detail=(
                "This account has no owner identity, so communication search "
                "was refused."),
        )
    return str(workspace_id), owner_user_id


def _project_communication_record(record: Any) -> Dict[str, Any]:
    if isinstance(record, Mapping):
        return {
            field: record.get(field) for field in _COMMUNICATION_RESULT_FIELDS}
    return {
        field: getattr(record, field, None)
        for field in _COMMUNICATION_RESULT_FIELDS
    }


@router.get("/communications/search")
def search_communications(
    query: str = Query(
        ..., min_length=1, max_length=_COMMUNICATION_QUERY_MAX_LENGTH),
    limit: int = Query(20, ge=1, le=100),
    tag: Optional[str] = Query(None),
    app_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Search the signed-in user's communications in their own workspace."""
    workspace_id, owner_user_id = _resolve_communication_scope(current_user)

    try:
        service = _communication_search_service()
        if not callable(service):
            raise TypeError("communication search dependency unavailable")
    except Exception:
        logger.error("Communication search dependencies unavailable")
        raise HTTPException(
            status_code=503, detail="Communication search is unavailable.")

    try:
        table = _open_cold_communication_table(workspace_id)
    except Exception:
        logger.error(
            "Communication search store unavailable: no existing table")
        raise HTTPException(
            status_code=503,
            detail="Communication search store is unavailable.",
        )
    if table is None:
        logger.error(
            "Communication search store unavailable: no connections table")
        raise HTTPException(
            status_code=503,
            detail="Communication search store is unavailable.",
        )

    try:
        records = service(
            table,
            owner_user_id=owner_user_id,
            query=query,
            limit=limit,
            app_type=app_id,
            tag=tag,
        )
        results = [_project_communication_record(record) for record in records]
    except Exception:
        logger.error("Communication search failed")
        raise HTTPException(
            status_code=500, detail="Communication search failed.")

    return {"success": True, "results": results}


@router.get(
    "/context/{session_id}", response_model=ContextResponse,
    response_model_exclude_none=True)
async def get_context(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    agent_id: Optional[str] = None,
):
    """Get context for a session in the caller's scope."""
    context = _read_context(
        db, actor=current_user, session_id=session_id, agent_id=agent_id)
    if context is None:
        return ContextResponse(
            session_id=session_id,
            context={},
            timestamp=datetime.now().isoformat(),
        )
    return ContextResponse(**context)


@router.post("/context/{session_id}")
@require_governance(
    action_complexity=ActionComplexity.MODERATE,
    action_name="update_context",
    feature="memory",
)
async def update_context(
    session_id: str,
    context: Dict[str, Any],
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    agent_id: Optional[str] = None,
    operation_id: Optional[str] = None,
):
    """
    Merge context for a session in the caller's scope.

    **Governance**: Requires INTERN+ maturity (MODERATE complexity).
    """
    result = _update_context(
        db,
        actor=current_user,
        session_id=session_id,
        context=context,
        agent_id=agent_id,
        operation_id=operation_id,
    )
    _raise_memory_write(result)
    return router.success_response(
        data=result.get("data"), message="Context updated")


@router.post("", response_model=MemoryResponse)
@require_governance(
    action_complexity=ActionComplexity.MODERATE,
    action_name="store_memory",
    feature="memory",
)
async def store_memory(
    request: MemoryStoreRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    agent_id: Optional[str] = None,
    operation_id: Optional[str] = None,
):
    """
    Store a memory entry in the caller's scope.

    **Governance**: Requires INTERN+ maturity (MODERATE complexity).
    """
    result = _store_memory(
        db,
        actor=current_user,
        key=request.key,
        value=request.value,
        metadata=request.metadata,
        agent_id=agent_id,
        operation_id=operation_id,
    )
    _raise_memory_write(result)
    return MemoryResponse(**result["data"])


# Parameterized routes MUST come after static routes
@router.get(
    "/{key}", response_model=MemoryResponse,
    response_model_exclude_none=True)
async def retrieve_memory(
    key: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    agent_id: Optional[str] = None,
):
    """Retrieve a memory entry by key in the caller's scope."""
    entry = _read_memory(
        db, actor=current_user, key=key, agent_id=agent_id)
    if entry is None:
        raise router.not_found_error("Memory key", key)
    return MemoryResponse(**entry)


@router.delete("/{key}")
@require_governance(
    action_complexity=ActionComplexity.HIGH,
    action_name="delete_memory",
    feature="memory",
)
async def delete_memory(
    key: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    agent_id: Optional[str] = None,
    operation_id: Optional[str] = None,
):
    """
    Delete a memory entry in the caller's scope.

    **Governance**: Requires SUPERVISED+ maturity (HIGH complexity).
    """
    result = _delete_memory(
        db,
        actor=current_user,
        key=key,
        agent_id=agent_id,
        operation_id=operation_id,
    )
    _raise_memory_write(result)
    return router.success_response(
        data=result.get("data"),
        message=f"Memory key '{key}' deleted",
    )
