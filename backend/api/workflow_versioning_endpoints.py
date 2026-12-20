"""
Workflow Versioning API Endpoints

RESTful API endpoints for workflow versioning and rollback functionality.
Provides comprehensive version control capabilities including:
- Version creation and management
- Rollback operations
- Version comparison and diff
- Branch management
- Version history and metrics
- Conflict resolution
"""

import copy
from datetime import datetime, timezone
import logging
import os
from typing import Any, Dict, List, Optional, Tuple
import uuid
from fastapi import Depends, Header, HTTPException, Path, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.database import get_db
from core.workflow_versioning_system import (
    Branch,
    ChangeType,
    VersionDiff,
    VersionType,
    WorkflowVersion,
    WorkflowVersioningSystem,
    WorkflowVersionManager,
)
from core.auth import get_current_user
from core.base_routes import BaseAPIRouter
from core.models import User
from core.security_dependencies import require_permission
from core.rbac_service import Permission

logger = logging.getLogger(__name__)

# Initialize router
router = BaseAPIRouter(prefix="/api/v1/workflows", tags=["workflow-versioning"])

# Initialize versioning systems (one history system shared by both façades)
versioning_system = WorkflowVersioningSystem()
version_manager = WorkflowVersionManager(versioning_system)

# Pydantic models for API requests/responses
class VersionCreateRequest(BaseModel):
    """Request model for creating a new version"""
    version_type: str = Field(..., description="Type of version change", pattern="^(major|minor|patch|hotfix|auto)$")
    commit_message: str = Field(..., description="Commit message for the version")
    tags: Optional[List[str]] = Field(None, description="Optional tags for the version")
    branch_name: str = Field("main", description="Branch name (default: main)")

class VersionResponse(BaseModel):
    """Response model for workflow version"""
    workflow_id: str
    version: str
    version_type: str
    change_type: str
    created_at: str
    created_by: str
    commit_message: str
    tags: List[str]
    parent_version: Optional[str]
    branch_name: str
    checksum: Optional[str]
    is_active: bool

class VersionDiffResponse(BaseModel):
    """Response model for version comparison"""
    workflow_id: str
    from_version: str
    to_version: str
    impact_level: str
    added_steps_count: int
    removed_steps_count: int
    modified_steps_count: int
    structural_changes: List[str]
    dependency_changes: List[Dict[str, Any]]
    parametric_changes: Dict[str, Any]
    metadata_changes: Dict[str, Any]

class RollbackRequest(BaseModel):
    """Request model for rollback operation.

    ``expected_revision`` is the active workflow revision (the GET ETag value)
    the caller observed. When omitted, the rollback still enforces the revision
    read at request preflight as an optimistic precondition; any concurrent
    active change is refused as stale instead of being overwritten.
    """
    target_version: str = Field(..., description="Version to rollback to")
    rollback_reason: str = Field(..., description="Reason for the rollback")
    expected_revision: Optional[str] = Field(
        None,
        description="Optional active workflow revision (ETag) for optimistic concurrency",
    )

class BranchCreateRequest(BaseModel):
    """Request model for creating a branch"""
    branch_name: str = Field(..., description="Name of the new branch")
    base_version: str = Field(..., description="Base version for the branch")
    merge_strategy: str = Field("merge_commit", description="Merge strategy")

class BranchResponse(BaseModel):
    """Response model for branch information"""
    branch_name: str
    workflow_id: str
    base_version: str
    current_version: str
    created_at: str
    created_by: str
    is_protected: bool
    merge_strategy: str

class MergeRequest(BaseModel):
    """Request model for branch merging"""
    source_branch: str = Field(..., description="Source branch to merge")
    target_branch: str = Field(..., description="Target branch to merge into")
    merge_message: str = Field(..., description="Message for the merge commit")

# Utility functions
# get_current_user is now imported from core.security_dependencies as get_current_active_user


async def get_workflow_data(workflow_id: str) -> Dict[str, Any]:
    """Get current workflow data from workflows.json"""
    try:
        # Load workflows from JSON file
        from core.workflow_catalog_path import workflow_catalog_path
        workflows_file = workflow_catalog_path()

        if not os.path.exists(workflows_file):
            logger.warning(f"Workflows file not found: {workflows_file}")
            return {
                "steps": [],
                "parameters": {},
                "dependencies": [],
                "metadata": {}
            }

        import json
        with open(workflows_file, 'r') as f:
            workflows = json.load(f)

        # Find the workflow by ID
        workflow = next(
            (w for w in workflows
             if w.get('id') == workflow_id
             or w.get('workflow_id') == workflow_id), None)

        if not workflow:
            logger.warning(f"Workflow {workflow_id} not found in workflows.json")
            return {
                "steps": [],
                "parameters": {},
                "dependencies": [],
                "metadata": {}
            }

        # Extract workflow data
        steps = workflow.get("steps", [])
        nodes = workflow.get("nodes", [])
        connections = workflow.get("connections", [])

        # Convert nodes to steps if needed
        if not steps and nodes:
            steps = []
            for i, node in enumerate(nodes):
                config = node.get("config", {})
                step = {
                    "id": node["id"],
                    "name": node.get("title", node["id"]),
                    "sequence_order": i + 1,
                    "service": config.get("service", "default"),
                    "action": config.get("action", "default"),
                    "parameters": config.get("parameters", {}),
                    "type": node.get("type", "action")
                }
                steps.append(step)

        # Capture the full restorable definition alongside the legacy
        # envelope. Server-owned owner/activation/audit fields are deliberately
        # not copied into history snapshots; rollback revalidates event
        # bindings against current authority and recomputes activation.
        snapshot = {
            "steps": copy.deepcopy(steps),
            "parameters": copy.deepcopy(workflow.get("parameters", {})),
            "dependencies": [],
            "metadata": {
                "name": workflow.get("name", ""),
                "description": workflow.get("description", ""),
                "category": workflow.get("category", ""),
                "nodes": copy.deepcopy(nodes),
                "connections": copy.deepcopy(connections),
                "enabled": workflow.get("enabled", True),
                "version": workflow.get("version", "1"),
                "triggers": copy.deepcopy(workflow.get("triggers", [])),
                "created_at": workflow.get("created_at", ""),
                "updated_at": workflow.get("updated_at", "")
            },
            "name": workflow.get("name", ""),
            "description": workflow.get("description", ""),
            "version": workflow.get("version", "1"),
            "nodes": copy.deepcopy(nodes),
            "connections": copy.deepcopy(connections),
            "triggers": copy.deepcopy(workflow.get("triggers", [])),
            "enabled": workflow.get("enabled", True),
        }
        try:
            from core.workflow_endpoints import _graph_event_subscriptions
            graph_subscriptions = _graph_event_subscriptions(workflow)
        except Exception:
            graph_subscriptions = None
        if graph_subscriptions is not None:
            snapshot["event_subscriptions"] = copy.deepcopy(graph_subscriptions)
        elif workflow.get("event_subscriptions") is not None:
            snapshot["event_subscriptions"] = copy.deepcopy(
                workflow.get("event_subscriptions"))
        return snapshot

    except Exception as e:
        logger.error(f"Error loading workflow data for {workflow_id}: {e}")
        return {
            "steps": [],
            "parameters": {},
            "dependencies": [],
            "metadata": {}
        }

# Version Management Endpoints

@router.post(
    "/{workflow_id}/versions",
    response_model=VersionResponse,
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def create_workflow_version(
    workflow_id: str = Path(..., description="ID of the workflow"),
    request: VersionCreateRequest = ...,
    user: User = Depends(get_current_user)
):
    """
    Create a new version of a workflow

    This endpoint creates a new version with automatic version bumping
    based on the change type and workflow analysis.
    """
    try:
        # Get current workflow data
        workflow_data = await get_workflow_data(workflow_id)

        # Create version using version manager
        version_result = await version_manager.create_workflow_version(
            workflow_id=workflow_id,
            workflow_data=workflow_data,
            user_id=user.id,
            change_description=request.commit_message,
            version_type=request.version_type
        )

        # Get full version details
        version = await versioning_system.get_version(workflow_id, version_result['version'])
        if not version:
            raise router.internal_error("Failed to retrieve created version", details={"workflow_id": workflow_id})

        return VersionResponse(
            workflow_id=version.workflow_id,
            version=version.version,
            version_type=version.version_type.value,
            change_type=version.change_type.value,
            created_at=version.created_at.isoformat(),
            created_by=version.created_by,
            commit_message=version.commit_message,
            tags=version.tags,
            parent_version=version.parent_version,
            branch_name=version.branch_name,
            checksum=version.checksum,
            is_active=version.is_active
        )

    except Exception as e:
        logger.error(f"Error creating version for workflow {workflow_id}: {str(e)}")
        raise router.internal_error("Internal error")

@router.get(
    "/{workflow_id}/versions",
    response_model=List[VersionResponse],
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_workflow_versions(
    workflow_id: str = Path(..., description="ID of the workflow"),
    branch_name: str = Query("main", description="Branch name"),
    limit: int = Query(50, ge=1, le=200, description="Maximum number of versions to return"),
    user: User = Depends(get_current_user)
):
    """
    Get version history for a workflow

    Returns a list of versions for the specified workflow and branch,
    ordered by creation date (newest first).
    """
    try:
        versions = await versioning_system.get_version_history(
            workflow_id=workflow_id,
            branch_name=branch_name,
            limit=limit
        )

        return [
            VersionResponse(
                workflow_id=v.workflow_id,
                version=v.version,
                version_type=v.version_type.value,
                change_type=v.change_type.value,
                created_at=v.created_at.isoformat(),
                created_by=v.created_by,
                commit_message=v.commit_message,
                tags=v.tags,
                parent_version=v.parent_version,
                branch_name=v.branch_name,
                checksum=v.checksum,
                is_active=v.is_active
            )
            for v in versions
        ]

    except Exception as e:
        logger.error(f"Error getting versions for workflow {workflow_id}: {str(e)}")
        raise router.internal_error("Internal error")

@router.get(
    "/{workflow_id}/versions/compare",
    response_model=VersionDiffResponse,
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def compare_workflow_versions(
    workflow_id: str = Path(..., description="ID of the workflow"),
    from_version: str = Query(..., description="Source version"),
    to_version: str = Query(..., description="Target version"),
    user: User = Depends(get_current_user)
):
    """
    Compare two versions of a workflow

    Returns detailed differences between two versions including
    structural changes, parameter changes, and impact assessment.
    """
    try:
        # Verify both versions exist
        from_version_obj = await versioning_system.get_version(workflow_id, from_version)
        to_version_obj = await versioning_system.get_version(workflow_id, to_version)

        if not from_version_obj:
            raise router.not_found_error("Source version", from_version)
        if not to_version_obj:
            raise router.not_found_error("Target version", to_version)

        # Compare versions
        changes = await version_manager.get_workflow_changes(
            workflow_id=workflow_id,
            from_version=from_version,
            to_version=to_version
        )

        return VersionDiffResponse(
            workflow_id=workflow_id,
            from_version=changes['from_version'],
            to_version=changes['to_version'],
            impact_level=changes['impact_level'],
            added_steps_count=changes['added_steps_count'],
            removed_steps_count=changes['removed_steps_count'],
            modified_steps_count=changes['modified_steps_count'],
            structural_changes=changes['structural_changes'],
            dependency_changes=changes['dependency_changes'],
            parametric_changes=changes['parametric_changes'],
            metadata_changes=changes['metadata_changes']
        )

    except Exception as e:
        logger.error(f"Error comparing versions for workflow {workflow_id}: {str(e)}")
        if "not found" in str(e).lower():
            raise
        raise router.internal_error("Internal error")

@router.get(
    "/{workflow_id}/versions/latest",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_latest_version(
    workflow_id: str = Path(..., description="ID of the workflow"),
    branch_name: str = Query("main", description="Branch name"),
    user: User = Depends(get_current_user)
):
    """Get the latest version of a workflow"""
    try:
        versions = await versioning_system.get_version_history(
            workflow_id=workflow_id,
            branch_name=branch_name,
            limit=1
        )

        if not versions:
            raise router.not_found_error("Version", "latest")

        latest_version = versions[0]

        return VersionResponse(
            workflow_id=latest_version.workflow_id,
            version=latest_version.version,
            version_type=latest_version.version_type.value,
            change_type=latest_version.change_type.value,
            created_at=latest_version.created_at.isoformat(),
            created_by=latest_version.created_by,
            commit_message=latest_version.commit_message,
            tags=latest_version.tags,
            parent_version=latest_version.parent_version,
            branch_name=latest_version.branch_name,
            checksum=latest_version.checksum,
            is_active=latest_version.is_active
        )

    except Exception as e:
        logger.error(f"Error getting latest version for workflow {workflow_id}: {str(e)}")
        if "not found" in str(e).lower():
            raise
        raise router.internal_error("Internal error")

@router.get(
    "/{workflow_id}/versions/summary",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_version_summary(
    workflow_id: str = Path(..., description="ID of the workflow"),
    branch_name: str = Query("main", description="Branch name"),
    user: User = Depends(get_current_user)
):
    """Get a summary of all versions for a workflow"""
    try:
        versions = await versioning_system.get_version_history(
            workflow_id=workflow_id,
            branch_name=branch_name,
            limit=100
        )

        # Calculate summary statistics
        total_versions = len(versions)
        version_types = {}
        change_types = {}
        creators = set()

        for version in versions:
            # Count version types
            vtype = version.version_type.value
            version_types[vtype] = version_types.get(vtype, 0) + 1

            # Count change types
            ctype = version.change_type.value
            change_types[ctype] = change_types.get(ctype, 0) + 1

            # Track unique creators
            creators.add(version.created_by)

        return router.success_response(
            data={
                "workflow_id": workflow_id,
                "branch_name": branch_name,
                "total_versions": total_versions,
                "version_types": version_types,
                "change_types": change_types,
                "unique_contributors": len(creators),
                "latest_version": versions[0].version if versions else None,
                "oldest_version": versions[-1].version if versions else None,
                "date_range": {
                    "first_created": versions[-1].created_at.isoformat() if versions else None,
                    "last_created": versions[0].created_at.isoformat() if versions else None
                }
            }
        )

    except Exception as e:
        logger.error(f"Error getting version summary for workflow {workflow_id}: {str(e)}")
        raise router.internal_error("Internal error")

@router.get(
    "/{workflow_id}/versions/{version}",
    response_model=VersionResponse,
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_workflow_version(
    workflow_id: str = Path(..., description="ID of the workflow"),
    version: str = Path(..., description="Version number"),
    user: User = Depends(get_current_user)
):
    """Get a specific version of a workflow"""
    try:
        version_obj = await versioning_system.get_version(workflow_id, version)
        if not version_obj:
            raise router.not_found_error("Version", version)

        return VersionResponse(
            workflow_id=version_obj.workflow_id,
            version=version_obj.version,
            version_type=version_obj.version_type.value,
            change_type=version_obj.change_type.value,
            created_at=version_obj.created_at.isoformat(),
            created_by=version_obj.created_by,
            commit_message=version_obj.commit_message,
            tags=version_obj.tags,
            parent_version=version_obj.parent_version,
            branch_name=version_obj.branch_name,
            checksum=version_obj.checksum,
            is_active=version_obj.is_active
        )

    except Exception as e:
        logger.error(f"Error getting version {version} for workflow {workflow_id}: {str(e)}")
        if "not found" in str(e).lower():
            raise router.not_found_error("Version", version)
        raise router.internal_error("Internal error")

@router.get(
    "/{workflow_id}/versions/{version}/data",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_workflow_version_data(
    workflow_id: str = Path(..., description="ID of the workflow"),
    version: str = Path(..., description="Version number"),
    user: User = Depends(get_current_user)
):
    """Get the workflow data for a specific version"""
    try:
        version_obj = await versioning_system.get_version(workflow_id, version)
        if not version_obj:
            raise router.not_found_error("Version", version)

        return router.success_response(
            data={
                "workflow_id": version_obj.workflow_id,
                "version": version_obj.version,
                "workflow_data": version_obj.workflow_data,
                "metadata": version_obj.metadata,
                "checksum": version_obj.checksum
            }
        )

    except Exception as e:
        logger.error(f"Error getting version data {version} for workflow {workflow_id}: {str(e)}")
        if "not found" in str(e).lower():
            raise
        raise router.internal_error("Internal error")

def _normalize_active_etag(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("W/"):
        text = text[2:].strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1]
    return text.strip()


def _rollback_stale_exception(
    provided_revision: str,
    current_revision: str,
    **extra: Any,
) -> HTTPException:
    detail = {
        "error": "workflow_revision_conflict",
        "code": "stale_revision",
        "status": "stale",
        "reason": "stale_revision",
        "message": "Workflow changed while the rollback was being prepared; "
                   "no active definition was overwritten. Reload the workflow "
                   "and retry with its current revision.",
        "provided_revision": provided_revision,
        "current_revision": current_revision,
        "active_restored": False,
        "possible_effect": False,
    }
    detail.update(extra)
    return HTTPException(status_code=409, detail=detail)


def _rollback_history_system():
    return getattr(version_manager, "versioning_system", versioning_system)


async def _list_rollback_versions(
    history_system: Any,
    workflow_id: str,
    target_version: str,
) -> List[WorkflowVersion]:
    try:
        lister = getattr(history_system, "list_rollback_versions", None)
        if callable(lister):
            return list(await lister(
                workflow_id, target_version=target_version))
    except Exception as exc:
        logger.warning(
            "Could not list rollback versions for %s: %s", workflow_id, exc)
        return []
    # Compatibility fallback for an older history object in a test/dep.
    try:
        history = await history_system.get_version_history(
            workflow_id, branch_name="main", limit=200)
    except Exception:
        return []
    matches = []
    for version in history:
        metadata = getattr(version, "metadata", None)
        operation = (
            metadata.get("rollback_operation")
            if isinstance(metadata, dict) else None
        )
        if (isinstance(operation, dict)
                and str(operation.get("target_version")) == str(target_version)):
            matches.append(version)
    return matches


async def _set_rollback_operation(
    history_system: Any,
    workflow_id: str,
    version: str,
    operation: Dict[str, Any],
    *,
    status: str,
    active_restored: Optional[bool],
    extra: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, Dict[str, Any]]:
    now = datetime.now(timezone.utc).isoformat()
    updated = dict(operation or {})
    if extra:
        updated.update(extra)
    updated["status"] = status
    updated["active_restored"] = active_restored
    updated["updated_at"] = now
    ok = False
    try:
        updater = getattr(history_system, "update_version_metadata", None)
        if callable(updater):
            ok = bool(updater(
                workflow_id, version, {"rollback_operation": updated}))
    except Exception as exc:
        logger.error(
            "Rollback metadata update failed for %s@%s: %s",
            workflow_id, version, exc)
        ok = False
    if not ok:
        try:
            stored = await history_system.get_version(workflow_id, version)
            metadata = getattr(stored, "metadata", None)
            stored_op = (
                metadata.get("rollback_operation")
                if isinstance(metadata, dict) else None
            )
            if (isinstance(stored_op, dict)
                    and stored_op.get("status") == status
                    and stored_op.get("active_restored") is active_restored):
                ok = True
                updated = stored_op
        except Exception:
            pass
    return ok, updated


def _rollback_history_failure_detail(
    *, status: str, message: str, history_recorded: Optional[bool],
    possible_effect: bool, operation_id: str,
    rollback_version: Optional[str] = None,
    error: Optional[str] = None,
    **extra: Any,
) -> Dict[str, Any]:
    detail = {
        "error": "workflow_rollback_incomplete",
        "status": status,
        "message": message,
        "active_restored": False,
        "history_recorded": history_recorded,
        "history_finalized": False,
        "possible_effect": possible_effect,
        "operation_id": operation_id,
    }
    if rollback_version is not None:
        detail["rollback_version"] = rollback_version
    if error:
        detail["reason"] = error
    detail.update(extra)
    return detail


@router.post(
    "/{workflow_id}/rollback",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def rollback_workflow(
    workflow_id: str = Path(..., description="ID of the workflow"),
    request: RollbackRequest = ...,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    """
    Roll back a workflow to a previous version.

    History-only callers of ``WorkflowVersioningSystem.rollback_to_version``
    and ``WorkflowVersionManager.rollback_workflow`` keep their existing
    revision-creation contract. This HTTP route additionally restores the
    authoritative active catalog row through the active mutation/validation/
    audit authority:

    1. History is recorded first as a pending rollback operation, so the
       scheduler never observes a new active definition while a separate
       historical write could still fail.
    2. The active row is restored under the shared catalog RMW with exact
       baseline/revision preconditions, validation, canonical generated-row
       refusal and an active correction audit record.
    3. The history operation metadata is finalized to ``active_restored``.
       Partial failure returns non-success effect status instead of claiming
       success; retry reconciles the durable history metadata and active
       correction record without duplicating the transition.

    Event-bound material is prepared and validated against the current acting
    owner's scoped connections before history is recorded, then revalidated
    against the exact active row under the catalog lock before the active
    restore commits. Historical subscription projections are treated only as
    snapshot input; activation is recomputed from the current baseline after
    validation succeeds.
    """
    if type(if_match).__name__ == "Header":
        # A direct call omitted the FastAPI Header dependency.
        if_match = None
    if isinstance(db, str):
        # Direct-call compatibility for older positional If-Match callers.
        if if_match is None:
            if_match = db
        db = None
    if type(db).__name__ == "Depends":
        # A direct call omitted the FastAPI dependency; treat it as no session.
        db = None
    try:
        import core.workflow_endpoints as active_wf
        history_system = _rollback_history_system()

        target_version = await versioning_system.get_version(
            workflow_id, request.target_version)
        if not target_version:
            raise HTTPException(status_code=404, detail={
                "error": "target_version_not_found",
                "message": f"Target version {request.target_version} not found",
            })
        snapshot = target_version.workflow_data
        if not isinstance(snapshot, dict):
            raise HTTPException(status_code=422, detail={
                "error": "invalid_version_snapshot",
                "message": "Target version does not contain a workflow definition",
                "active_restored": False,
                "possible_effect": False,
            })

        try:
            rows = active_wf.load_workflows_strict()
        except active_wf.WorkflowStoreUnreadable as exc:
            raise HTTPException(status_code=503, detail={
                "error": "workflow_store_unreadable",
                "message": "the workflow catalog is unreadable; no write was "
                           "attempted and existing bytes were preserved",
                "active_restored": False,
                "possible_effect": False,
            }) from exc
        baseline = next(
            (row for row in rows
             if row.get("id") == workflow_id
             or row.get("workflow_id") == workflow_id),
            None,
        )
        if baseline is None or not active_wf._is_visible_to_user(baseline, user):
            raise HTTPException(status_code=404, detail="Workflow not found")
        if active_wf._is_canonical_generated_workflow(baseline):
            raise HTTPException(status_code=409, detail={
                "error": "canonical_workflow",
                "code": "canonical_workflow",
                "status": "canonical",
                "reason": "generated_canonical_owner",
                "message": "Generated workflows keep their canonical design; "
                           "rollback cannot overwrite their catalog "
                           "projection. Nothing was overwritten.",
                "active_restored": False,
                "possible_effect": False,
            })

        current_revision = active_wf._workflow_revision(baseline)
        provided_revision = str(request.expected_revision or "").strip()
        header_revision = _normalize_active_etag(if_match)
        if (provided_revision and header_revision
                and provided_revision != header_revision):
            raise HTTPException(status_code=400, detail={
                "error": "conflicting_revision_preconditions",
                "message": "expected_revision and If-Match disagree",
                "active_restored": False,
                "possible_effect": False,
            })
        expected_revision = provided_revision or header_revision

        rollback_versions = await _list_rollback_versions(
            history_system, workflow_id, request.target_version)
        pending_operations: List[Tuple[WorkflowVersion, Dict[str, Any]]] = []
        latest_completed: Optional[WorkflowVersion] = None
        for version in rollback_versions:
            metadata = getattr(version, "metadata", None)
            operation = (
                metadata.get("rollback_operation")
                if isinstance(metadata, dict) else None
            )
            if not isinstance(operation, dict):
                continue
            if (str(operation.get("target_version"))
                    != str(request.target_version)):
                continue
            op_status = str(operation.get("status") or "")
            if (op_status == "active_restored"
                    and operation.get("active_restored") is True):
                if latest_completed is None:
                    latest_completed = version
                continue
            # Failed/not-applied attempts remain recoverable so a retry reuses
            # their historical rollback revision instead of tripping the
            # history contract's "same as current tip" duplicate rejection.
            if op_status in ("superseded", "abandoned"):
                continue
            pending_operations.append((version, operation))

        # Reconcile a previously committed active transition whose history
        # finalization did not complete (including after a process restart).
        for version, operation in pending_operations:
            operation_id = str(operation.get("operation_id") or "")
            if not operation_id or not active_wf.workflow_row_has_rollback_operation(
                    baseline, operation_id):
                continue
            before_revision = str(
                operation.get("active_before_revision") or "")
            if (expected_revision
                    and expected_revision not in (before_revision, current_revision)):
                raise _rollback_stale_exception(
                    expected_revision, current_revision)
            final_ok, _ = await _set_rollback_operation(
                history_system, workflow_id, version.version, operation,
                status="active_restored",
                active_restored=True,
                extra={
                    "active_after_revision": current_revision,
                    "history_version": version.version,
                    "finalized_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            if not final_ok:
                raise HTTPException(status_code=503, detail={
                    "error": "workflow_rollback_history_unfinalized",
                    "status": "active_restored_history_unfinalized",
                    "message": "The active definition is restored and durably "
                               "audited, but the history operation marker "
                               "could not be finalized. Retry to reconcile; "
                               "do not assume no effect.",
                    "active_restored": True,
                    "history_recorded": True,
                    "history_finalized": False,
                    "possible_effect": True,
                    "rollback_version": version.version,
                    "target_version": request.target_version,
                    "revision": current_revision,
                    "operation_id": operation_id,
                })
            return router.success_response(
                data={
                    "workflow_id": workflow_id,
                    "rollback_version": version.version,
                    "target_version": request.target_version,
                    "created_at": version.created_at.isoformat(),
                    "status": "active_restored",
                    "already_restored": True,
                    "active_restored": True,
                    "history_recorded": True,
                    "history_finalized": True,
                    "possible_effect": True,
                    "revision": current_revision,
                    "active_revision": current_revision,
                    "operation_id": operation_id,
                },
                message="Active definition was already restored by this "
                        "rollback operation; history marker reconciled",
            )

        if expected_revision and expected_revision != current_revision:
            raise _rollback_stale_exception(
                expected_revision, current_revision)

        reused_operation: Optional[Tuple[WorkflowVersion, Dict[str, Any]]] = None
        if pending_operations:
            # Reuse the newest existing rollback revision for this target and
            # re-pin its active preconditions to the current row. This keeps
            # the historical revision durable across failed attempts without
            # hitting the history contract's duplicate-tip rejection.
            reused_operation = pending_operations[0]
            reused_version = reused_operation[0].version
            for version, operation in pending_operations[1:]:
                if version.version == reused_version:
                    continue
                await _set_rollback_operation(
                    history_system, workflow_id, version.version, operation,
                    status="superseded",
                    active_restored=False,
                    extra={
                        "superseded_at": datetime.now(timezone.utc).isoformat(),
                        "superseded_reason":
                            "active_revision_changed_or_newer_operation",
                    },
                )

        requires_event_prep = False
        detector = getattr(
            active_wf, "_rollback_requires_event_preparation", None)
        if callable(detector):
            requires_event_prep = bool(detector(baseline, snapshot))
        try:
            if requires_event_prep:
                preview = active_wf.preview_workflow_rollback(
                    baseline, snapshot, user=user, db=db)
            else:
                preview = active_wf.preview_workflow_rollback(baseline, snapshot)
        except HTTPException as exc:
            if getattr(exc, "_event_binding_refusal", False):
                raise
            if isinstance(exc.detail, dict):
                exc.detail.setdefault("active_restored", False)
                exc.detail.setdefault("history_recorded", False)
                exc.detail.setdefault("possible_effect", False)
                raise
            raise HTTPException(status_code=exc.status_code, detail={
                "error": "invalid_rollback_definition",
                "message": str(exc.detail),
                "active_restored": False,
                "history_recorded": False,
                "possible_effect": False,
            }) from exc
        if preview.get("status") == "canonical":
            raise HTTPException(status_code=409, detail={
                "error": "canonical_workflow",
                "code": "canonical_workflow",
                "status": "canonical",
                "reason": "generated_canonical_owner",
                "message": "Generated workflows keep their canonical design; "
                           "rollback cannot overwrite their catalog projection.",
                "active_restored": False,
                "possible_effect": False,
            })
        if preview.get("status") == "event_bound":
            raise HTTPException(status_code=409, detail={
                "error": "event_workflow_rollback_unsupported",
                "status": "event_bound",
                "message": "Event-bound workflow definitions require current "
                           "owner/connection binding through the "
                           "revision-bound structured save.",
                "active_restored": False,
                "possible_effect": False,
            })
        if preview.get("status") == "already_current":
            if reused_operation is not None:
                version_obj, operation = reused_operation
                operation_id = str(
                    operation.get("operation_id") or uuid.uuid4().hex)
                final_ok, _ = await _set_rollback_operation(
                    history_system, workflow_id, version_obj.version, operation,
                    status="active_restored",
                    active_restored=True,
                    extra={
                        "operation_id": operation_id,
                        "history_version": version_obj.version,
                        "active_before_revision": str(
                            operation.get("active_before_revision") or ""),
                        "active_after_revision": current_revision,
                        "active_already_matched_target": True,
                        "finalized_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                if not final_ok:
                    raise HTTPException(status_code=503, detail={
                        "error": "workflow_rollback_history_unfinalized",
                        "status": "active_restored_history_unfinalized",
                        "message": "The active definition already matches the "
                                   "target version, but the history marker "
                                   "could not be finalized. Retry to reconcile.",
                        "active_restored": True,
                        "history_recorded": True,
                        "history_finalized": False,
                        "possible_effect": True,
                        "rollback_version": version_obj.version,
                        "target_version": request.target_version,
                        "revision": current_revision,
                        "operation_id": operation_id,
                    })
                return router.success_response(
                    data={
                        "workflow_id": workflow_id,
                        "rollback_version": version_obj.version,
                        "target_version": request.target_version,
                        "created_at": version_obj.created_at.isoformat(),
                        "status": "active_restored",
                        "already_restored": True,
                        "active_restored": True,
                        "history_recorded": True,
                        "history_finalized": True,
                        "possible_effect": True,
                        "revision": current_revision,
                        "active_revision": current_revision,
                        "operation_id": operation_id,
                    },
                    message="Active definition already matched the target "
                            "version; pending history marker finalized",
                )
            rollback_version = (
                latest_completed.version if latest_completed is not None
                else None)
            created_at = (
                latest_completed.created_at.isoformat()
                if latest_completed is not None
                else datetime.now(timezone.utc).isoformat()
            )
            return router.success_response(
                data={
                    "workflow_id": workflow_id,
                    "rollback_version": rollback_version,
                    "target_version": request.target_version,
                    "created_at": created_at,
                    "status": "active_restored",
                    "already_restored": True,
                    "active_restored": True,
                    "history_recorded": latest_completed is not None,
                    "history_finalized": latest_completed is not None,
                    "possible_effect": False,
                    "revision": current_revision,
                    "active_revision": current_revision,
                },
                message="Active definition already matches the target version; "
                        "no new historical revision or active correction was "
                        "created",
            )

        now = datetime.now(timezone.utc).isoformat()
        if reused_operation is not None:
            version_obj, operation = reused_operation
            rollback_version = version_obj.version
            created_at = version_obj.created_at.isoformat()
            operation_id = str(operation.get("operation_id") or uuid.uuid4().hex)
            operation_meta = dict(operation)
            attempts = int(operation.get("attempts") or 0) + 1
            updated_ok, operation_meta = await _set_rollback_operation(
                history_system, workflow_id, rollback_version, operation,
                status="pending_active_commit",
                active_restored=False,
                extra={
                    "schema": "workflow-rollback-operation-1",
                    "operation_id": operation_id,
                    "workflow_id": workflow_id,
                    "target_version": request.target_version,
                    "history_version": rollback_version,
                    "actor_id": str(getattr(user, "id", "") or ""),
                    "reason": request.rollback_reason,
                    "active_before_revision": current_revision,
                    "active_after_revision": None,
                    "attempts": attempts,
                    "last_requested_at": now,
                },
            )
            if not updated_ok:
                raise HTTPException(status_code=503, detail=_rollback_history_failure_detail(
                    status="history_write_failed",
                    message="The existing pending rollback history marker "
                            "could not be updated; the active definition was "
                            "not changed.",
                    history_recorded=True,
                    possible_effect=True,
                    operation_id=operation_id,
                    rollback_version=rollback_version,
                    error="rollback_history_metadata_update_failed",
                    target_version=request.target_version,
                    active_restored=False,
                ))
        else:
            operation_id = uuid.uuid4().hex
            operation_meta = {
                "schema": "workflow-rollback-operation-1",
                "operation_id": operation_id,
                "workflow_id": workflow_id,
                "target_version": request.target_version,
                "history_version": None,
                "actor_id": str(getattr(user, "id", "") or ""),
                "reason": request.rollback_reason,
                "active_before_revision": current_revision,
                "active_after_revision": None,
                "attempts": 1,
                "requested_at": now,
            }
            try:
                history_result = await version_manager.rollback_workflow(
                    workflow_id=workflow_id,
                    target_version=request.target_version,
                    user_id=user.id,
                    reason=request.rollback_reason,
                    extra_metadata={
                        "rollback_operation": dict(
                            operation_meta,
                            status="pending_active_commit",
                            active_restored=False,
                            updated_at=now,
                        )
                    },
                )
                rollback_version = history_result["rollback_version"]
                created_at = history_result.get("created_at") or now
                operation_meta["history_version"] = rollback_version
            except Exception as exc:
                logger.error(
                    "Historical rollback version write failed for %s: %s",
                    workflow_id, exc)
                recorded_version: Optional[WorkflowVersion] = None
                try:
                    versions_after = await _list_rollback_versions(
                        history_system, workflow_id, request.target_version)
                    for version in versions_after:
                        metadata = getattr(version, "metadata", None)
                        operation = (
                            metadata.get("rollback_operation")
                            if isinstance(metadata, dict) else None
                        )
                        if (isinstance(operation, dict)
                                and operation.get("operation_id")
                                == operation_id):
                            recorded_version = version
                            if isinstance(operation, dict):
                                operation_meta.update(operation)
                            break
                except Exception:
                    recorded_version = None
                if recorded_version is not None:
                    await _set_rollback_operation(
                        history_system, workflow_id, recorded_version.version,
                        operation_meta,
                        status="active_restore_failed",
                        active_restored=False,
                        extra={
                            "history_version": recorded_version.version,
                            "last_error": str(exc),
                        },
                    )
                    raise HTTPException(status_code=503, detail=_rollback_history_failure_detail(
                        status="history_recorded_active_not_restored",
                        message="The historical rollback revision was recorded, "
                                "but its write raised before the active restore "
                                "was attempted. The active definition was NOT "
                                "changed; retry will reconcile the recorded "
                                "operation.",
                        history_recorded=True,
                        possible_effect=True,
                        operation_id=operation_id,
                        rollback_version=recorded_version.version,
                        error=str(exc),
                        target_version=request.target_version,
                    )) from exc
                raise HTTPException(status_code=503, detail=_rollback_history_failure_detail(
                    status="history_write_failed",
                    message="The historical rollback revision could not be "
                            "written, so the active definition was NOT changed.",
                    history_recorded=False,
                    possible_effect=False,
                    operation_id=operation_id,
                    error=str(exc),
                    target_version=request.target_version,
                )) from exc

        try:
            commit_kwargs: Dict[str, Any] = {}
            if requires_event_prep:
                commit_kwargs["db"] = db
            commit_result = active_wf.commit_workflow_rollback(
                workflow_id,
                baseline,
                snapshot,
                user=user,
                expected_revision=expected_revision or current_revision,
                actor_id=str(getattr(user, "id", "") or ""),
                reason=request.rollback_reason,
                target_version=request.target_version,
                history_version=rollback_version,
                operation_id=operation_id,
                **commit_kwargs,
            )
        except HTTPException as exc:
            await _set_rollback_operation(
                history_system, workflow_id, rollback_version, operation_meta,
                status="not_applied_validation",
                active_restored=False,
                extra={
                    "history_version": rollback_version,
                    "last_error": str(getattr(exc, "detail", exc)),
                },
            )
            if isinstance(exc.detail, dict):
                exc.detail.setdefault("active_restored", False)
                exc.detail.setdefault("history_recorded", True)
                exc.detail.setdefault("possible_effect", True)
                exc.detail.setdefault("rollback_version", rollback_version)
                exc.detail.setdefault("target_version", request.target_version)
                exc.detail.setdefault("operation_id", operation_id)
            raise
        except Exception as exc:
            logger.error(
                "Active rollback commit raised unexpectedly for %s: %s",
                workflow_id, exc)
            commit_result = {"status": "write_error", "error": str(exc)}

        status = commit_result.get("status")

        async def _reload_active_row() -> Optional[Dict[str, Any]]:
            try:
                rows_after = active_wf.load_workflows_strict()
            except Exception:
                return None
            return next(
                (row for row in rows_after
                 if row.get("id") == workflow_id
                 or row.get("workflow_id") == workflow_id),
                None,
            )

        if status == "committed":
            revision_after = commit_result.get("revision")
            before_revision = commit_result.get(
                "before_revision", current_revision)
            row_after = await _reload_active_row()
            verified = False
            if row_after is not None:
                try:
                    verified = (
                        active_wf._workflow_revision(row_after)
                        == revision_after
                        and active_wf.workflow_row_has_rollback_operation(
                            row_after, operation_id)
                    )
                except Exception:
                    verified = False
            final_ok, _ = await _set_rollback_operation(
                history_system, workflow_id, rollback_version, operation_meta,
                status="active_restored",
                active_restored=True,
                extra={
                    "history_version": rollback_version,
                    "active_before_revision": before_revision,
                    "active_after_revision": revision_after,
                    "finalized_at": datetime.now(timezone.utc).isoformat(),
                    "correction_when": (
                        commit_result.get("correction") or {}).get("when"),
                },
            )
            if not verified:
                raise HTTPException(status_code=503, detail={
                    "error": "workflow_rollback_readback_unverified",
                    "status": "committed_unverified",
                    "message": "The catalog write returned committed but its "
                               "exact readback did not verify. Reconcile "
                               "before retrying; this is not a claim of no "
                               "effect.",
                    "active_restored": True,
                    "history_recorded": True,
                    "history_finalized": final_ok,
                    "possible_effect": True,
                    "rollback_version": rollback_version,
                    "target_version": request.target_version,
                    "revision": revision_after,
                    "before_revision": before_revision,
                    "operation_id": operation_id,
                })
            if not final_ok:
                raise HTTPException(status_code=503, detail={
                    "error": "workflow_rollback_history_unfinalized",
                    "status": "active_restored_history_unfinalized",
                    "message": "The active definition was restored and its "
                               "correction record is durable, but the history "
                               "operation marker could not be finalized. Retry "
                               "to reconcile; do not assume no effect.",
                    "active_restored": True,
                    "history_recorded": True,
                    "history_finalized": False,
                    "possible_effect": True,
                    "rollback_version": rollback_version,
                    "target_version": request.target_version,
                    "revision": revision_after,
                    "before_revision": before_revision,
                    "operation_id": operation_id,
                })
            return router.success_response(
                data={
                    "workflow_id": workflow_id,
                    "rollback_version": rollback_version,
                    "target_version": request.target_version,
                    "created_at": created_at,
                    "status": "active_restored",
                    "active_restored": True,
                    "history_recorded": True,
                    "history_finalized": True,
                    "possible_effect": True,
                    "revision": revision_after,
                    "active_revision": revision_after,
                    "before_revision": before_revision,
                    "correction": commit_result.get("correction"),
                    "operation_id": operation_id,
                },
                message=f"Successfully rolled back to version "
                        f"{request.target_version} and restored the active "
                        f"definition",
            )

        if status == "write_error":
            error_text = str(commit_result.get("error") or "catalog write error")
            revision_after = commit_result.get("revision")
            row_after = await _reload_active_row()
            if (row_after is not None and revision_after
                    and active_wf.workflow_row_has_rollback_operation(
                        row_after, operation_id)):
                try:
                    verified = (
                        active_wf._workflow_revision(row_after)
                        == revision_after)
                except Exception:
                    verified = False
                if verified:
                    final_ok, _ = await _set_rollback_operation(
                        history_system, workflow_id, rollback_version,
                        operation_meta,
                        status="active_restored",
                        active_restored=True,
                        extra={
                            "history_version": rollback_version,
                            "active_before_revision": commit_result.get(
                                "before_revision", current_revision),
                            "active_after_revision": revision_after,
                            "finalized_at": datetime.now(
                                timezone.utc).isoformat(),
                            "catalog_write_reported_error": error_text,
                        },
                    )
                    if not final_ok:
                        raise HTTPException(status_code=503, detail={
                            "error": "workflow_rollback_history_unfinalized",
                            "status": "active_restored_history_unfinalized",
                            "message": "The active restore was verified after "
                                       "a reported catalog write error, but "
                                       "the history marker is unfinalized. "
                                       "Retry to reconcile.",
                            "active_restored": True,
                            "history_recorded": True,
                            "history_finalized": False,
                            "possible_effect": True,
                            "rollback_version": rollback_version,
                            "target_version": request.target_version,
                            "revision": revision_after,
                            "operation_id": operation_id,
                        })
                    return router.success_response(
                        data={
                            "workflow_id": workflow_id,
                            "rollback_version": rollback_version,
                            "target_version": request.target_version,
                            "created_at": created_at,
                            "status": "active_restored",
                            "active_restored": True,
                            "history_recorded": True,
                            "history_finalized": True,
                            "possible_effect": True,
                            "revision": revision_after,
                            "active_revision": revision_after,
                            "operation_id": operation_id,
                            "write_error_recovered": error_text,
                        },
                        message=f"Rolled back to version "
                                f"{request.target_version}; the active restore "
                                f"was verified after a reported write error",
                    )
            if row_after is None:
                await _set_rollback_operation(
                    history_system, workflow_id, rollback_version,
                    operation_meta,
                    status="active_restore_uncertain",
                    active_restored=None,
                    extra={
                        "history_version": rollback_version,
                        "last_error": error_text,
                    },
                )
                raise HTTPException(status_code=503, detail={
                    "error": "workflow_rollback_effect_unknown",
                    "status": "active_restore_unknown",
                    "message": "The historical rollback revision exists and "
                               "the active catalog write raised; its exact "
                               "state could not be read back. Reconcile before "
                               "retrying; do not assume no effect.",
                    "active_restored": None,
                    "history_recorded": True,
                    "history_finalized": False,
                    "possible_effect": True,
                    "rollback_version": rollback_version,
                    "target_version": request.target_version,
                    "operation_id": operation_id,
                    "reason": error_text,
                })
            final_ok, _ = await _set_rollback_operation(
                history_system, workflow_id, rollback_version, operation_meta,
                status="active_restore_failed",
                active_restored=False,
                extra={
                    "history_version": rollback_version,
                    "last_error": error_text,
                    "active_before_revision": current_revision,
                },
            )
            raise HTTPException(status_code=503, detail=_rollback_history_failure_detail(
                status="active_restore_failed",
                message="The historical rollback revision was recorded, but "
                        "the active definition was NOT restored. Its active "
                        "correction audit is unchanged; retry will reuse the "
                        "recorded history operation.",
                history_recorded=True,
                possible_effect=True,
                operation_id=operation_id,
                rollback_version=rollback_version,
                error=error_text,
                target_version=request.target_version,
                history_finalized=final_ok,
                active_possible_effect=False,
                revision=current_revision,
            ))

        # Every other status happened before the catalog replace, but history
        # was already written. Persist the truthful non-applied outcome.
        if status == "stale":
            await _set_rollback_operation(
                history_system, workflow_id, rollback_version, operation_meta,
                status="not_applied_stale",
                active_restored=False,
                extra={
                    "history_version": rollback_version,
                    "not_applied_reason": "stale_revision",
                },
            )
            raise _rollback_stale_exception(
                expected_revision or current_revision,
                str(commit_result.get("current_revision") or current_revision),
                history_recorded=True,
                history_version=rollback_version,
                history_finalized=True,
                possible_effect=True,
                active_possible_effect=False,
                operation_id=operation_id,
            )
        if status == "already_current":
            final_ok, _ = await _set_rollback_operation(
                history_system, workflow_id, rollback_version, operation_meta,
                status="active_restored",
                active_restored=True,
                extra={
                    "history_version": rollback_version,
                    "active_before_revision": current_revision,
                    "active_after_revision": current_revision,
                    "active_already_matched_target": True,
                    "finalized_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            if not final_ok:
                raise HTTPException(status_code=503, detail={
                    "error": "workflow_rollback_history_unfinalized",
                    "status": "active_restored_history_unfinalized",
                    "message": "The active definition already matches the "
                               "target version, but the history marker could "
                               "not be finalized. Retry to reconcile.",
                    "active_restored": True,
                    "history_recorded": True,
                    "history_finalized": False,
                    "possible_effect": True,
                    "rollback_version": rollback_version,
                    "target_version": request.target_version,
                    "revision": current_revision,
                    "operation_id": operation_id,
                })
            return router.success_response(
                data={
                    "workflow_id": workflow_id,
                    "rollback_version": rollback_version,
                    "target_version": request.target_version,
                    "created_at": created_at,
                    "status": "active_restored",
                    "active_restored": True,
                    "history_recorded": True,
                    "history_finalized": True,
                    "possible_effect": True,
                    "revision": current_revision,
                    "active_revision": current_revision,
                    "operation_id": operation_id,
                },
                message="Active definition already matched the target version; "
                        "historical rollback revision recorded",
            )

        not_applied_status = f"not_applied_{status or 'unknown'}"
        await _set_rollback_operation(
            history_system, workflow_id, rollback_version, operation_meta,
            status=not_applied_status,
            active_restored=False,
            extra={
                "history_version": rollback_version,
                "not_applied_reason": status or "unknown",
            },
        )
        if status == "unreadable":
            raise HTTPException(status_code=503, detail=_rollback_history_failure_detail(
                status="active_restore_failed",
                message="The historical rollback revision was recorded, but "
                        "the workflow catalog is unreadable; the active "
                        "definition was NOT changed and existing bytes were "
                        "preserved.",
                history_recorded=True,
                possible_effect=True,
                operation_id=operation_id,
                rollback_version=rollback_version,
                error="workflow_store_unreadable",
                target_version=request.target_version,
                history_finalized=True,
                active_possible_effect=False,
            ))
        if status == "locked":
            raise HTTPException(status_code=503, detail=_rollback_history_failure_detail(
                status="active_restore_failed",
                message="The historical rollback revision was recorded, but "
                        "the workflow catalog lock is unavailable; the active "
                        "definition was NOT changed.",
                history_recorded=True,
                possible_effect=True,
                operation_id=operation_id,
                rollback_version=rollback_version,
                error="workflow_store_lock_unavailable",
                target_version=request.target_version,
                history_finalized=True,
                active_possible_effect=False,
            ))
        if status == "canonical":
            raise HTTPException(status_code=409, detail={
                "error": "canonical_workflow",
                "code": "canonical_workflow",
                "status": "canonical",
                "reason": "generated_canonical_owner",
                "message": "Generated workflows keep their canonical design; "
                           "the active projection was NOT overwritten.",
                "active_restored": False,
                "history_recorded": True,
                "history_finalized": True,
                "history_version": rollback_version,
                "possible_effect": True,
                "target_version": request.target_version,
                "operation_id": operation_id,
            })
        if status == "event_bound":
            raise HTTPException(status_code=409, detail={
                "error": "event_workflow_rollback_unsupported",
                "status": "event_bound",
                "message": "Event-bound workflow definitions require current "
                           "owner/connection binding; the active definition "
                           "was NOT changed.",
                "active_restored": False,
                "history_recorded": True,
                "history_finalized": True,
                "history_version": rollback_version,
                "possible_effect": True,
                "target_version": request.target_version,
                "operation_id": operation_id,
            })
        if status == "missing":
            raise HTTPException(status_code=404, detail={
                "error": "workflow_not_found",
                "message": "Workflow disappeared before the active restore; "
                           "the active definition was NOT changed.",
                "active_restored": False,
                "history_recorded": True,
                "history_finalized": True,
                "history_version": rollback_version,
                "possible_effect": True,
                "target_version": request.target_version,
                "operation_id": operation_id,
            })
        raise HTTPException(status_code=503, detail=_rollback_history_failure_detail(
            status="active_restore_failed",
            message="The historical rollback revision was recorded, but the "
                    "active restore did not commit. The active definition was "
                    "NOT changed.",
            history_recorded=True,
            possible_effect=True,
            operation_id=operation_id,
            rollback_version=rollback_version,
            error=status or "unknown_active_status",
            target_version=request.target_version,
            history_finalized=True,
            active_possible_effect=False,
        ))

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error rolling back workflow {workflow_id}: {str(e)}")
        if "not found" in str(e).lower():
            raise
        raise router.internal_error("Internal error")


@router.delete(
    "/{workflow_id}/versions/{version}",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def delete_workflow_version(
    workflow_id: str = Path(..., description="ID of the workflow"),
    version: str = Path(..., description="Version to delete"),
    delete_reason: str = Query(..., description="Reason for deletion"),
    user: User = Depends(get_current_user)
):
    """
    Delete a workflow version (soft delete)

    Marks a version as inactive rather than permanently deleting it.
    Versions currently in use cannot be deleted.
    """
    try:
        success = await versioning_system.delete_version(
            workflow_id=workflow_id,
            version=version,
            deleted_by=user.id,
            delete_reason=delete_reason
        )

        if not success:
            raise router.validation_error("version", "Failed to delete version")

        return router.success_response(
            data={"deleted_at": datetime.now().isoformat()},
            message=f"Version {version} marked as deleted"
        )

    except Exception as e:
        logger.error(f"Error deleting version {version} for workflow {workflow_id}: {str(e)}")
        if "validation" in str(e).lower():
            raise
        raise router.internal_error("Internal error")

# Branch Management Endpoints

@router.post(
    "/{workflow_id}/branches",
    response_model=BranchResponse,
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def create_workflow_branch(
    workflow_id: str = Path(..., description="ID of the workflow"),
    request: BranchCreateRequest = ...,
    user: User = Depends(get_current_user)
):
    """Create a new branch for a workflow"""
    try:
        branch = await versioning_system.create_branch(
            workflow_id=workflow_id,
            branch_name=request.branch_name,
            base_version=request.base_version,
            created_by=user.id,
            merge_strategy=request.merge_strategy
        )

        return BranchResponse(
            branch_name=branch.branch_name,
            workflow_id=branch.workflow_id,
            base_version=branch.base_version,
            current_version=branch.current_version,
            created_at=branch.created_at.isoformat(),
            created_by=branch.created_by,
            is_protected=branch.is_protected,
            merge_strategy=branch.merge_strategy
        )

    except Exception as e:
        logger.error(f"Error creating branch for workflow {workflow_id}: {str(e)}")
        raise router.internal_error("Internal error")

@router.get(
    "/{workflow_id}/branches",
    response_model=List[BranchResponse],
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_workflow_branches(
    workflow_id: str = Path(..., description="ID of the workflow"),
    user: User = Depends(get_current_user)
):
    """Get all branches for a workflow"""
    try:
        branches = await versioning_system.get_branches(workflow_id)

        return [
            BranchResponse(
                branch_name=branch.branch_name,
                workflow_id=branch.workflow_id,
                base_version=branch.base_version,
                current_version=branch.current_version,
                created_at=branch.created_at.isoformat(),
                created_by=branch.created_by,
                is_protected=branch.is_protected,
                merge_strategy=branch.merge_strategy
            )
            for branch in branches
        ]

    except Exception as e:
        logger.error(f"Error getting branches for workflow {workflow_id}: {str(e)}")
        raise router.internal_error("Internal error")

@router.post(
    "/{workflow_id}/branches/merge",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def merge_workflow_branch(
    workflow_id: str = Path(..., description="ID of the workflow"),
    request: MergeRequest = ...,
    user: User = Depends(get_current_user)
):
    """
    Merge a branch into another branch

    Performs a branch merge operation with conflict detection
    and resolution capabilities.
    """
    try:
        merged_version = await versioning_system.merge_branch(
            workflow_id=workflow_id,
            source_branch=request.source_branch,
            target_branch=request.target_branch,
            merge_by=user.id,
            merge_message=request.merge_message
        )

        return router.success_response(
            data={
                "merged_version": merged_version.version,
                "merge_timestamp": merged_version.created_at.isoformat()
            },
            message=f"Successfully merged {request.source_branch} into {request.target_branch}"
        )

    except Exception as e:
        logger.error(f"Error merging branches for workflow {workflow_id}: {str(e)}")
        raise router.internal_error("Internal error")

# Version Metrics and Analytics Endpoints

@router.get(
    "/{workflow_id}/versions/{version}/metrics",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_version_metrics(
    workflow_id: str = Path(..., description="ID of the workflow"),
    version: str = Path(..., description="Version number"),
    user: User = Depends(get_current_user)
):
    """Get performance metrics for a specific version"""
    try:
        metrics = await versioning_system.get_version_metrics(workflow_id, version)
        if not metrics:
            return router.success_response(
                data={
                    "workflow_id": workflow_id,
                    "version": version,
                    "metrics": {}
                },
                message="No metrics available for this version"
            )

        return router.success_response(
            data={
                "workflow_id": workflow_id,
                "version": version,
                "metrics": metrics
            }
        )

    except Exception as e:
        logger.error(f"Error getting metrics for version {version}: {str(e)}")
        raise router.internal_error("Internal error")

@router.post(
    "/{workflow_id}/versions/{version}/metrics",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def update_version_metrics(
    workflow_id: str = Path(..., description="ID of the workflow"),
    version: str = Path(..., description="Version number"),
    execution_result: Dict[str, Any] = ...,
    user: User = Depends(get_current_user)
):
    """
    Update performance metrics for a version

    This endpoint is typically called automatically after workflow execution
    to track performance trends over time.
    """
    try:
        success = await versioning_system.update_version_metrics(
            workflow_id=workflow_id,
            version=version,
            execution_result=execution_result
        )

        if success:
            return router.success_response(message="Metrics updated successfully")
        else:
            return router.success_response(message="Failed to update metrics")

    except Exception as e:
        logger.error(f"Error updating metrics for version {version}: {str(e)}")
        raise router.internal_error("Internal error")

# Utility Endpoints


# Health check endpoint
@router.get("/versioning/health")
async def health_check():
    """Health check for the versioning system"""
    try:
        # Test database connection
        # This is a simple health check - in production, you might want more comprehensive checks
        return router.success_response(
            data={
                "versioning_system": "operational"
            },
            message="Versioning system is healthy"
        )
    except Exception as e:
        logger.error(f"Health check failed: {str(e)}")
        raise router.error_response(
            error_code="VERSIONING_UNAVAILABLE",
            message="Versioning system unavailable",
            status_code=503
        )

# Export router for inclusion in main app
__all__ = ["router"]