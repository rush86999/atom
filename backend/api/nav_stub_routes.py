"""
Sidebar navigation endpoint stubs for missing nav routes.

These endpoints provide the response shapes the frontend pages expect, so
every sidebar nav item resolves end-to-end. They query real data where models
exist (UserTask, SupportTicket) and return structured empty defaults where the
underlying data layer isn't wired yet (communication analytics).

Response shapes match what the consuming frontend components parse:
- TaskManagement.tsx expects { tasks: [...] }
- useLiveSupport.ts expects { tickets: [...] } or [...]
- CommunicationCommandCenter.tsx expects { success, analytics: {...} }
- IntegrationsPage expects per-provider health-check endpoints
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from fastapi import Body, Depends, HTTPException, Query
from sqlalchemy import Text, cast, update
from sqlalchemy.orm import Session

from core.auth import get_current_user, User
from core.models import UserTask
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.personal_scope import resolve_tenant_id, resolve_workspace_id
from core.user_task_service import (
    TaskAuthorityError,
    TaskCommitError,
    TaskCallerTransactionError,
    TaskNotFound,
    TaskProjectNotFound,
    TaskValidationError,
    claim_active_user,
    resolve_active_user,
    create_user_task,
    delete_user_task,
    list_user_tasks,
    update_user_task,
)

logger = logging.getLogger(__name__)

router = BaseAPIRouter(tags=["Nav Stubs"])

_DEFAULT_PROJECT_COLOR = "#3182CE"
_HEX_COLOR_RE = re.compile(
    r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$"
)
_MAX_PROJECT_NAME_LENGTH = 255


def _fail_validation(message: str) -> None:
    raise router.error_response(
        error_code="VALIDATION_ERROR",
        message=message,
        status_code=422,
    )


def _database_failure(message: str) -> None:
    raise router.error_response(
        error_code="DATABASE_ERROR",
        message=message,
        status_code=500,
    )


def _commit_or_fail(db: Session, message: str) -> None:
    try:
        db.commit()
    except Exception:
        logger.warning(message)
        try:
            db.rollback()
        except Exception:
            logger.warning("Rollback failed after: %s", message)
        _database_failure(message)


def _raise_task_service_error(exc: Exception, task_id: Optional[str] = None) -> None:
    if isinstance(exc, TaskCallerTransactionError):
        raise router.error_response(
            error_code="CALLER_TRANSACTION_PENDING",
            message="Finish the current transaction before changing a task",
            status_code=409,
        )
    if isinstance(exc, TaskValidationError):
        _fail_validation(str(exc))
    if isinstance(exc, TaskProjectNotFound):
        raise router.error_response(
            error_code="PROJECT_NOT_FOUND",
            message="Project not found in the current workspace",
            status_code=404,
        )
    if isinstance(exc, TaskAuthorityError):
        raise router.error_response(
            error_code="AUTHENTICATION_REQUIRED",
            message="An active authenticated user is required",
            status_code=403,
        )
    if isinstance(exc, TaskNotFound):
        raise router.not_found_error("Task", task_id or "")
    if isinstance(exc, TaskCommitError):
        _database_failure("Unable to confirm the task write")
    _database_failure("Unable to complete the task operation")


# ============================================================================
# Tasks — /api/v1/tasks (Tasks sidebar nav)
# ============================================================================

def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        return value.isoformat()
    except AttributeError:
        return str(value)


def _task_payload(task: Any) -> Dict[str, Any]:
    """The camelCase shape components/shared/TaskManagement.tsx consumes."""
    return {
        "id": str(task.id),
        "title": task.title,
        "description": task.description,
        "dueDate": _iso(UserTask.canonical_due_date(task.due_date)),
        "priority": task.priority,
        "status": task.status,
        "project": task.project_id,
        "tags": task.tags or [],
        "estimatedHours": task.estimated_hours or 0,
        "actualHours": task.actual_hours or 0,
        "color": task.color or "#3182CE",
        "metadata": task.metadata_json or {},
        "createdAt": _iso(task.created_at),
        "updatedAt": _iso(task.updated_at),
    }


def _owned_task(db: Session, task_id: str, user_id: str):
    """Compatibility helper for existing task-ownership callers/tests."""
    from core.models import UserTask

    return (
        db.query(UserTask)
        .filter(UserTask.id == task_id, UserTask.user_id == user_id)
        .first()
    )


def _current_workspace_id(db: Session, current_user: User) -> str:
    """Resolve personal defaults only within the authoritative workspace tenant."""
    from core.models import Workspace

    workspace_id = str(resolve_workspace_id(current_user))
    workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if workspace is None or resolve_tenant_id(workspace) != resolve_tenant_id(current_user):
        raise router.not_found_error("Workspace", workspace_id)
    return workspace_id


def _authorized_project(db: Session, project_id: Any, current_user: User):
    from service_delivery.models import Project

    found = (
        db.query(Project, cast(Project.metadata_json, Text))
        .filter(
            Project.id == str(project_id),
            Project.workspace_id == _current_workspace_id(db, current_user),
        )
        .populate_existing()
        .first()
    )
    if found is None:
        return None
    project, raw_metadata = found
    # Freeze editable values together with the physical nullable JSON. SQL NULL,
    # JSON null and {} are different material even when ORM decoding overlaps.
    project._web_write_prior = {
        "workspace_id": project.workspace_id,
        "name": project.name,
        "description": project.description,
        "raw_metadata": raw_metadata,
    }
    return project


def _project_actor(db: Session, actor: User) -> User:
    try:
        return resolve_active_user(db, actor)
    except TaskAuthorityError as exc:
        _raise_task_service_error(exc)


def _claim_project_authority(db: Session, actor: User, workspace_id: str) -> None:
    """Reuse task authority claims and bind the workspace's current tenant."""
    from core.models import Workspace

    workspace = db.query(Workspace).filter(Workspace.id == workspace_id).populate_existing().first()
    if workspace is None or resolve_tenant_id(workspace) != resolve_tenant_id(actor):
        db.rollback()
        raise router.not_found_error("Workspace", workspace_id)
    raw_tenant = workspace.tenant_id
    try:
        claim_active_user(db, actor)
    except TaskAuthorityError as exc:
        _raise_task_service_error(exc)
    tenant_match = Workspace.tenant_id.is_(None) if raw_tenant is None else Workspace.tenant_id == raw_tenant
    claim = db.execute(
        update(Workspace).where(Workspace.id == workspace_id, tenant_match)
        .values(updated_at=Workspace.updated_at)
        .execution_options(synchronize_session=False)
    )
    if claim.rowcount != 1:
        db.rollback()
        raise router.conflict_error("Workspace authority changed; no project was written")


def _project_name(value: Any) -> str:
    if not isinstance(value, str):
        _fail_validation("name must be a non-empty string")
    name = value.strip()
    if not name:
        _fail_validation("name must be a non-empty string")
    if len(name) > _MAX_PROJECT_NAME_LENGTH:
        _fail_validation(f"name must be at most {_MAX_PROJECT_NAME_LENGTH} characters")
    return name


def _project_description(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        _fail_validation("description must be a string or null")
    return value


def _normalize_project_color(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        _fail_validation("color must be a hex color string or null")
    color = value.strip()
    if not color or not _HEX_COLOR_RE.fullmatch(color):
        _fail_validation("color must be a bounded hex color such as #3182CE")
    return color


def _project_metadata(project: Any) -> Dict[str, Any]:
    metadata = getattr(project, "metadata_json", None)
    return dict(metadata) if isinstance(metadata, dict) else {}


def _project_payload(project: Any, tasks: Optional[List[Any]] = None) -> Dict[str, Any]:
    task_rows = list(tasks or [])
    metadata = _project_metadata(project)
    color = metadata.get("color")
    if not isinstance(color, str) or not _HEX_COLOR_RE.fullmatch(color.strip()):
        color = _DEFAULT_PROJECT_COLOR
    else:
        color = color.strip()

    completed = sum(
        1
        for task in task_rows
        if str(getattr(task, "status", "")).lower() in ("completed", "done")
    )
    progress = int(round((completed / len(task_rows)) * 100)) if task_rows else 0

    return {
        "id": str(project.id),
        "name": project.name,
        "description": getattr(project, "description", None),
        "color": color,
        "tasks": [_task_payload(task) for task in task_rows],
        "progress": progress,
    }


@router.get("/api/v1/tasks")
async def list_tasks(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """List tasks for the current user."""
    try:
        tasks = list_user_tasks(
            db, current_user, limit=limit, offset=offset)
        return {"tasks": [_task_payload(t) for t in tasks]}
    except TaskAuthorityError as exc:
        _raise_task_service_error(exc)
    except Exception:
        logger.warning("Task list query failed")
        try:
            db.rollback()
        except Exception:
            logger.warning("Rollback failed after task list query")
        _database_failure("Unable to load tasks")


def _task_operation_response(result):
    from fastapi.responses import JSONResponse
    if result.get("status") in ("verified", "already_applied", "no_change"):
        return {"success": True, **result["data"]}
    if result.get("status") == "cancelled":
        status = result.get("http_status", 409)
        return JSONResponse(status_code=status, content={"success": status < 400, **result})
    return JSONResponse(status_code=result.get("http_status", 503), content=result)


def _write_task(db, current_user, payload, kind, task_id=None, read_only=False, cancel_only=False):
    from core.task_write_service import write_task_operation
    try:
        return _task_operation_response(write_task_operation(
            db, actor_user=current_user, payload=payload, kind=kind,
            task_id=task_id, serialize=_task_payload, read_only=read_only, cancel_only=cancel_only))
    except Exception as exc:
        _raise_task_service_error(exc, task_id)


@router.post("/api/v1/tasks")
async def create_task(
    payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return _write_task(db, current_user, payload, "create")


@router.put("/api/v1/tasks/{task_id}")
async def update_task(
    task_id: str,
    payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return _write_task(db, current_user, payload, "update", task_id)


@router.delete("/api/v1/tasks/{task_id}")
async def delete_task(
    task_id: str,
    payload: Optional[Dict[str, Any]] = Body(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return _write_task(db, current_user, payload or {}, "delete", task_id)


def _original_task_request(operation_id, payload, current_user, db, *, cancel_only=False):
    kind, request, task_id = payload.get("kind"), payload.get("request"), payload.get("task_id")
    if (kind not in ("create", "update", "delete") or not isinstance(request, dict)
            or (kind != "create" and (not isinstance(task_id, str) or not task_id))
            or request.get("operation_id") not in (None, operation_id)):
        _fail_validation("Original task operation material is required")
    return _write_task(db, current_user, {**request, "operation_id": operation_id},
                       kind, task_id, read_only=not cancel_only, cancel_only=cancel_only)


@router.post("/api/v1/tasks/operations/{operation_id}/reconcile")
async def reconcile_task_operation(
    operation_id: str, payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return _original_task_request(operation_id, payload, current_user, db)


@router.post("/api/v1/tasks/operations/{operation_id}/cancel")
async def cancel_task_request(
    operation_id: str, payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Cancel only this original request; never delete/undo a committed task."""
    return _original_task_request(operation_id, payload, current_user, db, cancel_only=True)


def _tasks_for_project(db: Session, user_id: str, project_id: Any) -> List[Any]:
    from core.models import UserTask

    return (
        db.query(UserTask)
        .filter(
            UserTask.user_id == user_id,
            UserTask.project_id == str(project_id),
        )
        .order_by(UserTask.created_at.desc(), UserTask.id.desc())
        .all()
    )


@router.get("/api/v1/projects")
async def list_projects(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """List projects in the caller's current workspace."""
    try:
        from core.models import UserTask
        from service_delivery.models import Project

        current_user = _project_actor(db, current_user)
        workspace_id = _current_workspace_id(db, current_user)
        projects = (
            db.query(Project)
            .filter(Project.workspace_id == workspace_id)
            .order_by(Project.created_at.desc())
            .all()
        )
        project_ids = {str(project.id) for project in projects}
        tasks = (
            db.query(UserTask)
            .filter(UserTask.user_id == str(current_user.id))
            .order_by(UserTask.created_at.desc(), UserTask.id.desc())
            .all()
        )
        tasks_by_project: Dict[str, List[Any]] = {}
        for task in tasks:
            if task.project_id and str(task.project_id) in project_ids:
                tasks_by_project.setdefault(str(task.project_id), []).append(task)

        return {
            "scope": {"actor_id": str(current_user.id), "tenant_id": str(resolve_tenant_id(current_user)), "workspace_id": workspace_id},
            "projects": [
                _project_payload(
                    project, tasks_by_project.get(str(project.id), [])
                )
                for project in projects
            ]
        }
    except HTTPException:
        raise
    except Exception:
        logger.warning("Project list query failed")
        try:
            db.rollback()
        except Exception:
            logger.warning("Rollback failed after project list query")
        _database_failure("Unable to load projects")


async def _prepare_project_create(
    identity: str,
    payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Create a workspace-scoped Project owned by the existing service model."""
    from service_delivery.models import Project

    current_user = _project_actor(db, current_user)
    name = _project_name(payload.get("name"))
    description = _project_description(payload.get("description"))
    color = (
        _normalize_project_color(payload.get("color"))
        if "color" in payload
        else None
    )
    metadata = {"color": color} if color else None

    workspace_id = _current_workspace_id(db, current_user)
    _claim_project_authority(db, current_user, workspace_id)
    project = Project(
        id=identity,
        workspace_id=workspace_id,
        name=name,
        description=description,
        metadata_json=metadata,
    )
    db.add(project)
    return project, None


async def _prepare_project_update(
    project_id: str,
    payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Update editable Project fields without touching financial/status data."""
    current_user = _project_actor(db, current_user)
    try:
        project = _authorized_project(db, project_id, current_user)
    except HTTPException:
        raise
    except Exception:
        logger.warning("Project lookup failed")
        try:
            db.rollback()
        except Exception:
            logger.warning("Rollback failed after project lookup")
        _database_failure("Unable to load project")

    if project is None:
        raise router.not_found_error("Project", project_id)

    if "expected_project" in payload:
        current = _project_payload(project)
        quote = {key: current[key] for key in ("id", "name", "description", "color")}
        if not isinstance(payload["expected_project"], dict) or payload["expected_project"] != quote:
            db.rollback()
            raise router.conflict_error("Project changed since it was opened; refresh before editing")

    name = _project_name(payload.get("name")) if "name" in payload else None
    description = (
        _project_description(payload.get("description"))
        if "description" in payload
        else None
    )
    color = (
        _normalize_project_color(payload.get("color"))
        if "color" in payload
        else None
    )

    values = {}
    if name is not None and name != project.name:
        values["name"] = name
    if "description" in payload and description != project.description:
        values["description"] = description
    if "color" in payload:
        metadata = _project_metadata(project)
        if color is None:
            metadata.pop("color", None)
        else:
            metadata["color"] = color
        if (metadata or None) != project.metadata_json:
            values["metadata_json"] = metadata or None

    try:
        tasks = _tasks_for_project(db, str(current_user.id), project.id)
    except Exception:
        logger.warning("Project task lookup failed")
        try:
            db.rollback()
        except Exception:
            logger.warning("Rollback failed after project task lookup")
        _database_failure("Unable to update project")

    from service_delivery.models import Project
    prior = project._web_write_prior
    _claim_project_authority(db, current_user, prior["workspace_id"])
    raw_metadata = prior["raw_metadata"]
    metadata_match = (Project.metadata_json.is_(None) if raw_metadata is None
                      else cast(Project.metadata_json, Text) == raw_metadata)
    description_match = (Project.description.is_(None) if prior["description"] is None
                         else Project.description == prior["description"])
    # An empty patch still claims prior material but preserves the timestamp.
    claimed = db.execute(
        update(Project).where(
            Project.id == project.id,
            Project.workspace_id == prior["workspace_id"],
            Project.name == prior["name"], description_match, metadata_match,
        ).values(**(values or {"updated_at": Project.updated_at}))
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise router.conflict_error("Project changed; no edit was applied")
    db.expire(project)
    db.refresh(project)
    project._web_write_no_change = not values
    return project, prior


def _project_operation_response(result):
    from fastapi.responses import JSONResponse
    if result.get("status") in ("verified", "already_applied", "no_change"):
        return {"success": True, **result["data"]}
    return JSONResponse(status_code=result.get("http_status", 503), content=result)


def _project_operation_data(db, project, user_id):
    return {"project": _project_payload(project, _tasks_for_project(db, user_id, project.id))}


@router.post("/api/v1/projects")
async def create_project(
    payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from core.project_write_service import write_project_operation
    async def prepare(identity):
        return await _prepare_project_create(identity, payload, current_user, db)
    return _project_operation_response(await write_project_operation(
        db, actor_user=current_user, payload=payload, kind="create",
        prepare=prepare, serialize=_project_operation_data))


@router.put("/api/v1/projects/{project_id}")
async def update_project(
    project_id: str,
    payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from core.project_write_service import write_project_operation
    async def prepare(identity):
        return await _prepare_project_update(identity, payload, current_user, db)
    return _project_operation_response(await write_project_operation(
        db, actor_user=current_user, payload=payload, kind="update", project_id=project_id,
        prepare=prepare, serialize=_project_operation_data))


@router.post("/api/v1/projects/operations/{operation_id}/reconcile")
async def reconcile_project_operation(
    operation_id: str,
    payload: Dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Read the exact original receipt/target without submitting a target write."""
    from core.project_write_service import write_project_operation
    kind = payload.get("kind")
    request = payload.get("request")
    project_id = payload.get("project_id")
    if (kind not in ("create", "update") or not isinstance(request, dict)
            or (kind == "update" and (not isinstance(project_id, str) or not project_id))
            or (request.get("operation_id") not in (None, operation_id))):
        _fail_validation("Original project operation material is required")
    async def forbidden(identity):
        raise AssertionError("Read-only project reconciliation cannot prepare a write")
    return _project_operation_response(await write_project_operation(
        db, actor_user=current_user, payload={**request, "operation_id": operation_id},
        kind=kind, project_id=project_id, prepare=forbidden,
        serialize=_project_operation_data, read_only=True))


# ============================================================================
# Support Tickets — /api/atom/communication/live/support/tickets
# ============================================================================

@router.get("/api/atom/communication/live/support/tickets")
async def list_support_tickets(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """List support tickets."""
    try:
        from core.models import SupportTicket
        tickets = (
            db.query(SupportTicket)
            .filter(SupportTicket.user_id == str(current_user.id))
            .order_by(SupportTicket.created_at.desc())
            .limit(50)
            .all()
        )
        return {
            "tickets": [
                {
                    "id": str(t.id),
                    "subject": getattr(t, "subject", ""),
                    "status": getattr(t, "status", "open"),
                    "priority": getattr(t, "priority", "medium"),
                    "created_at": t.created_at.isoformat() if hasattr(t, "created_at") and t.created_at else None,
                }
                for t in tickets
            ]
        }
    except Exception as e:
        logger.warning(f"Support ticket query failed, returning empty: {e}")
        return {"tickets": []}


# ============================================================================
# Communication Analytics — /api/atom/communication/memory/analytics
# ============================================================================

@router.get("/api/atom/communication/memory/analytics")
async def communication_analytics(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Communication memory analytics for the Communication Command Center."""
    return {
        "success": True,
        "analytics": {
            "status_distribution": {
                "unread": 0,
                "read": 0,
                "responded": 0,
            },
            "summary": {
                "unique_apps": 0,
                "total_messages": 0,
            },
            "performance": {
                "response_rate": 0.0,
                "avg_response_time": "0m",
            },
        },
    }


@router.get("/api/atom/communication/memory/apps")
async def communication_apps(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """List configured communication apps."""
    return {"apps": []}


# ============================================================================
# Integration Health — /api/integrations/{provider}/health
# ============================================================================

@router.get("/api/integrations/{provider}/health")
async def integration_health(
    provider: str,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Health check for a specific integration provider."""
    return {
        "provider": provider,
        "status": "not_configured",
        "health": "unknown",
        "message": f"{provider} integration is not configured",
    }
