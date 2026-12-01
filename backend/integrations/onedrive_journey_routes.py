"""
OneDrive journey routes (Round 83 — severed link repair).

frontend-nextjs/components/integrations/OneDriveIntegration.tsx calls
``/api/onedrive/{connection-status,list-files,ingest-document}`` and
``/api/auth/onedrive/{authorize,disconnect}``. No real backend ever served
these paths (only a dev mock in scripts/start_main_app_simple.py), so the
panel's entire journey 404'd. These routes bind the REAL OneDriveService
(Graph API) to the paths the frontend already calls, plus a ``/sync``
full-ingestion trigger.

Auth: session user via get_current_user; the Graph token is resolved
server-side from stored connections (ConnectionService auto-refreshes).
"""

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core import ingest_jobs
from core.auth import get_current_user
from core.database import get_db
from core.ingestion_feedback import record_ingestion_feedback
from core.models import User
from integrations.onedrive_service import OneDriveService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/onedrive", tags=["onedrive-journey"])

# Shared ingest-job read routes (recent-jobs list, status, ingested-ids) —
# the POST ingest endpoints below start jobs in the shared registry instead
# of running the pipeline synchronously (a folder subtree takes minutes; the
# Next dev proxy aborts sync requests at 30s and the UI saw phantom 500s).
ingest_jobs.register_ingest_job_routes(router, "onedrive")
ingest_jobs.register_ingested_ids_route(router, source="onedrive")

# Separate bare router for the auth pair the panel calls.
auth_router = APIRouter(prefix="/api/auth/onedrive", tags=["onedrive-journey"])

_service = OneDriveService()


class IngestDocumentRequest(BaseModel):
    file_id: str = Field(..., description="Graph drive item id")
    metadata: Optional[Dict[str, Any]] = None
    canvas_id: Optional[str] = Field(
        None,
        description="Load into this canvas's world (gated: the canvas must have an attached agent; content is role-tagged to its hire)",
    )


class FolderRef(BaseModel):
    id: str = Field(..., description="Graph drive folder item id")
    name: Optional[str] = Field(None, description="Folder name (display only)")


class IngestFoldersRequest(BaseModel):
    folders: List[FolderRef] = Field(
        ..., min_length=1, description="Folders to ingest — each subtree is walked recursively"
    )
    canvas_id: Optional[str] = Field(
        None,
        description="Load into this canvas's world (gated: the canvas must have an attached agent; content is role-tagged to its hire)",
    )


def _canvas_load_role_or_409(
    db: Session, canvas_id: Optional[str], current_user: User
) -> Optional[str]:
    """Gate for canvas-scoped loads (a canvas loads data only through its
    hire): canvas absent → None (plain user-scoped ingest, unchanged);
    canvas present → ownership check + hire requirement, returning the
    hire's role tag. 409 NO_AGENT_ON_CANVAS when no hire is attached."""
    if not canvas_id:
        return None
    from core.agent_coordination import canvas_load_role
    from tools.canvas_crud_tool import _verify_canvas_owner

    if not _verify_canvas_owner(db, canvas_id, str(current_user.id)):
        raise HTTPException(status_code=404, detail=f"Canvas {canvas_id} not found")
    from core.canvas_authority import CanvasAuthorityError
    try:
        role = canvas_load_role(db, canvas_id, user_id=str(current_user.id))
    except CanvasAuthorityError as exc:
        raise HTTPException(status_code=exc.status_code, detail={'error': exc.code}) from exc
    if not role:
        # Same structured body BaseAPIRouter.error_response produces, so the
        # UI handles one error shape across every gate.
        raise HTTPException(
            status_code=409,
            detail={
                "success": False,
                "error": {
                    "code": "NO_AGENT_ON_CANVAS",
                    "message": "This canvas has no agent attached — add an agent before loading data.",
                },
            },
        )
    return role


def _normalize_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Graph drive item → the OneDriveFile shape the panel renders."""
    file_meta = item.get("file") or {}
    fs = item.get("fileSystemInfo") or {}
    is_folder = "folder" in item or item.get("is_folder", False)
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "mime_type": file_meta.get("mimeType"),
        "created_time": fs.get("createdDateTime") or item.get("createdDateTime"),
        "modified_time": fs.get("lastModifiedDateTime") or item.get("lastModifiedDateTime"),
        "web_url": item.get("webUrl"),
        "parent_reference": item.get("parentReference"),
        "size": item.get("size"),
        "is_folder": is_folder,
        "icon": "folder" if is_folder else "file",
    }


@router.get("/connection-status")
async def connection_status(current_user: User = Depends(get_current_user)):
    """Report whether a usable OneDrive connection exists for the user.

    ``scope`` is the OAuth grant actually present in the token store, not a
    client-declared scope. It is display metadata only; every read still
    resolves and checks the token server-side.
    """
    token, resolution = await _service.get_access_token_resolution(
        str(current_user.id))
    scope = None
    token_provider = None
    if token:
        try:
            from core.database import SessionLocal
            from core.models import IntegrationToken

            with SessionLocal() as db:
                row = (
                    db.query(IntegrationToken)
                    .filter(
                        IntegrationToken.user_id == str(current_user.id),
                        IntegrationToken.provider.in_(
                            ["onedrive", "microsoft", "outlook", "microsoft365"]
                        ),
                        IntegrationToken.status == "active",
                    )
                    .order_by(IntegrationToken.updated_at.desc())
                    .first()
                )
                if row is not None:
                    scope = row.scope
                    token_provider = row.provider
        except Exception:  # noqa: BLE001 — status must not fail the page
            scope = None

    from core.oauth_config_preflight import microsoft_client_config_state

    config_state = microsoft_client_config_state()
    state = str(resolution.get("state") or "unknown")
    if token:
        reason = None
    elif state == "invalid_grant":
        reason = "Microsoft consent expired or was revoked; reconnect is required."
    elif state == "invalid_client":
        reason = (
            "Microsoft rejected the refresh client configuration. This is not "
            "a revoked user grant; restore the configured client credentials."
        )
    elif state == "transient":
        reason = "Microsoft refresh failed temporarily; retry before reconnecting."
    elif state == "refresh_unavailable":
        reason = "No usable refresh token is stored; reconnect is required."
    elif state == "refresh_rejected":
        reason = (
            "Microsoft rejected the refresh request. Verify the configured "
            "client/scope before reconnecting."
        )
    elif state == "no_grant":
        reason = "No OneDrive/Microsoft connection found. Connect the integration first."
    else:
        reason = "No OneDrive/Microsoft connection found. Connect the integration first."

    return {
        "is_connected": bool(token),
        "reason": reason,
        "user_id": str(current_user.id),
        "email": current_user.email if token else None,
        "scope": scope,
        "token_provider": token_provider,
        "token_state": state,
        "refresh_attempted": bool(resolution.get("refresh_attempted")),
        "refresh_succeeded": bool(resolution.get("refresh_succeeded")),
        "refresh_token_replaced": bool(resolution.get("refresh_token_replaced")),
        "requires_reconnect": bool(resolution.get("requires_reconnect")),
        "retryable": bool(resolution.get("retryable")),
        "legacy_connection": bool(resolution.get("legacy_connection")),
        "client_config_state": config_state,
        "admin_action_required": bool(
            not config_state.get("configured")
            or state == "invalid_client"
        ),
    }


@router.get("/list-files")
async def list_files(
    folder_id: Optional[str] = Query(None),
    page_token: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
):
    """List files in a folder, normalized to the panel's OneDriveFile shape."""
    token = await _service.get_access_token(str(current_user.id))
    if not token:
        return {"files": [], "next_page_token": None, "error": "not_connected"}

    result = await _service.list_files(
        token, folder_id=folder_id or None, page_token=page_token or None
    )
    if result.get("status") != "success":
        return {"files": [], "next_page_token": None, "error": result.get("message")}

    data = result.get("data", {})
    files: List[Dict[str, Any]] = [
        _normalize_item(i) for i in data.get("value", []) if i.get("id")
    ]
    next_link = data.get("nextLink")
    next_token = next_link.split("$skiptoken=")[-1].split("&")[0] if next_link and "$skiptoken=" in next_link else None
    return {"files": files, "next_page_token": next_token}


@router.post("/ingest-document")
async def ingest_document(
    body: IngestDocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Start a background job ingesting a single OneDrive file into Atom
    memory (all file types attempted). Returns {job_id} immediately — poll
    GET /ingest/jobs/{job_id}; a repeat call while the job runs coalesces.
    body.canvas_id: load into a canvas's world — 409 NO_AGENT_ON_CANVAS
    unless the canvas has an attached hire."""
    token = await _service.get_access_token(str(current_user.id))
    if not token:
        return {"success": False, "error": "not_connected"}

    role = _canvas_load_role_or_409(db, body.canvas_id, current_user)

    existing = ingest_jobs.find_running("onedrive", str(current_user.id), "file", [body.file_id])
    if existing:
        return ingest_jobs.started_payload(existing, coalesced=True, file_id=body.file_id)

    extra_meta = {k: v for k, v in (body.metadata or {}).items() if k in ("name", "mime_type", "web_url")}
    if body.canvas_id:
        extra_meta["canvas_id"] = body.canvas_id
    job = ingest_jobs.create_job(
        "onedrive", str(current_user.id), "file", [body.file_id],
        extra={"file_id": body.file_id},
    )

    async def _run():
        role_kwargs = {"role": role} if role else {}
        result = await _service.ingest_file_to_memory(
            token, body.file_id, extra_metadata=extra_meta or None, **role_kwargs
        )
        record_ingestion_feedback(
            current_user, "onedrive", 1 if result.get("success") else 0,
            bool(result.get("success")),
        )
        return result

    ingest_jobs.start_job(job, _run)
    return ingest_jobs.started_payload(job, file_id=body.file_id)


@router.post("/ingest-folders")
async def ingest_folders(
    body: IngestFoldersRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Start a background job ingesting multiple folders — every selected
    folder's subtree is walked and ingested (same pipeline as /sync, scoped
    per folder). Returns {job_id} immediately; poll GET /ingest/jobs/{job_id}.
    A repeat call for the same folder set while the job runs coalesces.
    body.canvas_id: load into a canvas's world — 409 NO_AGENT_ON_CANVAS
    unless the canvas has an attached hire (content is role-tagged to it).
    """
    token = await _service.get_access_token(str(current_user.id))
    if not token:
        return {"success": False, "error": "not_connected"}

    role = _canvas_load_role_or_409(db, body.canvas_id, current_user)

    folder_ids = [f.id for f in body.folders]
    existing = ingest_jobs.find_running("onedrive", str(current_user.id), "folder", folder_ids)
    if existing:
        return ingest_jobs.started_payload(existing, coalesced=True, folder_ids=folder_ids)

    job = ingest_jobs.create_job(
        "onedrive", str(current_user.id), "folder", folder_ids,
        extra={"folder_ids": folder_ids},
    )

    async def _run():
        results: List[Dict[str, Any]] = []
        total_ingested = 0
        # Plain user-scoped ingest keeps the OLD call shape byte-for-byte —
        # canvas-scoped loads are the only callers that add role.
        role_kwargs = {"role": role} if role else {}
        for folder in body.folders:
            try:
                res = await _service.ingest_folder_to_memory(
                    token, folder.id, folder_name=folder.name, **role_kwargs
                )
            except Exception as e:
                logger.error(
                    f"OneDrive folder ingestion failed for {folder.name or folder.id}: {e}"
                )
                res = {
                    "success": False,
                    "folder_id": folder.id,
                    "folder_name": folder.name,
                    "error": str(e),
                }
            if res.get("success"):
                total_ingested += res.get("files_ingested", 0) or 0
            results.append(res)

        # Per-app feedback: the user just ingested from THIS integration, so
        # its card's "Records ingested / Last ingested" must reflect it.
        record_ingestion_feedback(
            current_user, "onedrive", total_ingested,
            any(r.get("success") for r in results),
        )
        return {
            "success": any(r.get("success") for r in results),
            "folders_requested": len(body.folders),
            "folders_succeeded": sum(1 for r in results if r.get("success")),
            "files_ingested": total_ingested,
            "results": results,
        }

    ingest_jobs.start_job(job, _run)
    return ingest_jobs.started_payload(job, folder_ids=folder_ids)


@router.post("/sync")
async def full_sync(current_user: User = Depends(get_current_user)):
    """Full-tree ingestion sync: every subfolder, every file type, paginated.

    Long-running for large drives — returns when complete.
    """
    token = await _service.get_access_token(str(current_user.id))
    if not token:
        return {"success": False, "error": "not_connected"}
    result = await _service.full_sync(str(current_user.id), token)
    record_ingestion_feedback(
        current_user, "onedrive",
        int((result or {}).get("files_ingested") or 0),
        bool(isinstance(result, dict) and result.get("success")),
    )
    return result


@auth_router.get("/authorize")
async def authorize(current_user: User = Depends(get_current_user)):
    """Start the Microsoft OAuth flow via the unified authorize endpoint."""
    from fastapi.responses import RedirectResponse

    return RedirectResponse(
        url=f"/api/v1/auth/oauth/microsoft/authorize?user_id={current_user.id}"
    )


@auth_router.post("/disconnect")
async def disconnect(current_user: User = Depends(get_current_user)):
    """Drop the stored OneDrive/Microsoft connections for the user.

    Removes the legacy ConnectionService rows AND revokes the unified
    IntegrationToken grant rows. The token resolver (get_access_token) reads
    and refreshes those IntegrationToken rows — deleting only the legacy
    connections left the grant active and OneDrive still usable after the
    user clicked Disconnect.
    """
    from core.connection_service import connection_service

    removed = 0
    for integration_id in ("onedrive", "microsoft365"):
        try:
            for conn in connection_service.get_connections(str(current_user.id), integration_id):
                connection_service.delete_connection(conn["id"], str(current_user.id))
                removed += 1
        except Exception as e:
            logger.warning(f"OneDrive disconnect failed for {integration_id}: {e}")

    # Revoke the unified grant rows — the same microsoft family the callback
    # fans out to (microsoft/outlook/onedrive/microsoft365, in sync with
    # _TOKEN_FANOUT in api/oauth_routes.py). A revocation failure must NOT be
    # masked: the resolver reads these rows, so returning success here while
    # they stay active would leave OneDrive usable after "Disconnect" and the
    # UI would report a disconnect that never happened.
    try:
        from core.integrations.token_store import revoke_integration_tokens

        revoke_integration_tokens(
            current_user.id, ("onedrive", "microsoft", "outlook", "microsoft365")
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"OneDrive IntegrationToken revocation failed: {e}")
        raise HTTPException(
            status_code=500,
            detail=(
                "Could not revoke the OneDrive Microsoft grant — connection "
                "partially removed, please try again"
            ),
        )

    return {"success": True, "removed_connections": removed}
