"""
Supervised Queue Routes

API endpoints for managing supervised execution queue.
"""

from datetime import datetime
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from pydantic import BaseModel

from core.database import get_db
from core.auth import get_current_user, User
from core.models import QueueStatus, UserRole
from core.security.rbac import user_meets_role
from core.security_dependencies import require_own_user_id
from core.supervised_queue_service import SupervisedQueueService
from sqlalchemy.orm import Session

router = APIRouter(prefix="/api/supervised-queue", tags=["supervised-queue"])


def _require_supervisor(db: Session, current_user: User) -> None:
    """TEAM_LEAD+ gate for queue mutations (2026-09-08 role-journey pass):
    processing/cancelling supervised executions drives AGENT actions —
    previously any authenticated member could."""
    user = db.query(User).filter(User.id == current_user.id).first()
    if not user or not user_meets_role(user, UserRole.TEAM_LEAD):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions. Required role: team_lead or higher",
        )


def _require_queue_owner(entry, current_user: User) -> None:
    """A queue entry is one user's own record (agent, trigger, status,
    attempts, execution id, last error). Looking one up by id previously
    skipped any ownership check, exposing exactly the fields
    ``GET /users/{user_id}`` returns for any user (VCCVD-03040)."""
    if str(getattr(entry, "user_id", "") or "") != str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not the owner of this queue entry",
        )


# ============================================================================
# Request/Response Models
# ============================================================================

class QueueEntryResponse(BaseModel):
    """Queue entry response"""
    id: str
    agent_id: str
    agent_name: Optional[str]
    user_id: str
    trigger_type: str
    status: str
    priority: int
    attempts: int
    expires_at: str
    execution_id: Optional[str]
    error_message: Optional[str]
    created_at: str
    updated_at: str


class QueueListResponse(BaseModel):
    """Queue list response"""
    entries: List[QueueEntryResponse]
    total_count: int


class QueueStatsResponse(BaseModel):
    """Queue statistics response"""
    pending: int
    executing: int
    completed: int
    failed: int
    cancelled: int
    total: int


class SuccessResponse(BaseModel):
    """Generic success response"""
    success: bool
    message: str


class QueueProcessResponse(BaseModel):
    """Queue processing response"""
    processed_count: int
    entries: List[QueueEntryResponse]


# ============================================================================
# API Endpoints
# ============================================================================

@router.get("/users/{user_id}", response_model=QueueListResponse)
async def get_user_queue(
    user_id: str,
    status: Optional[str] = Query(None, description="Filter by status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get all queue entries for a user.

    Optionally filter by status (pending, executing, completed, failed, cancelled).

    The path ``user_id`` is bound to the signed-in caller. It used to be passed
    straight through, so any user could list any other user's queue
    (VCCVD-03040); the sibling ``/stats`` route already clamped its own.
    """
    # Authorize before any DB work or input validation.
    user_id = require_own_user_id(user_id, current_user)
    service = SupervisedQueueService(db)

    try:
        # The `status` query param shadows the `fastapi.status` module within
        # this function — alias it once so both the 400 raise below and the
        # error handlers reference the real module.
        from fastapi import status as http_status

        # Parse status if provided
        status_filter = None
        if status:
            try:
                status_filter = QueueStatus(status)
            except ValueError:
                raise HTTPException(
                    status_code=http_status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid status: {status}"
                )

        entries = await service.get_user_queue(user_id, status_filter)

        entry_responses = []
        for entry in entries:
            # Get agent name. The old nested `db.query(service.db.query(...))`
            # double-query crashed (UnmappedInstanceError) whenever an agent
            # row was found — resolving the name now uses the service's own
            # session directly, and degrades to None on any lookup failure.
            agent = None
            agent_db = getattr(service, 'db', None)
            if agent_db is not None:
                try:
                    agent = agent_db.query(
                        __import__('core.models', fromlist=['AgentRegistry']).AgentRegistry
                    ).filter(
                        __import__('core.models', fromlist=['AgentRegistry']).AgentRegistry.id == entry.agent_id
                    ).first()
                except Exception:
                    agent = None

            entry_responses.append(QueueEntryResponse(
                id=entry.id,
                agent_id=entry.agent_id,
                agent_name=agent.name if agent else None,
                user_id=entry.user_id,
                trigger_type=entry.trigger_type,
                status=entry.status.value,
                priority=entry.priority,
                attempts=entry.attempts,
                expires_at=entry.expires_at.isoformat(),
                execution_id=(entry.execution_result or {}).get("execution_id"),
                error_message=entry.last_error,
                created_at=entry.created_at.isoformat(),
                updated_at=entry.updated_at.isoformat()
            ))

        return QueueListResponse(
            entries=entry_responses,
            total_count=len(entry_responses)
        )

    except HTTPException:
        raise
    except Exception as e:
        # The `status` query param shadows the `fastapi.status` module here —
        # reference it via an alias so error responses stay 500 instead of
        # crashing with AttributeError inside the handler.
        from fastapi import status as http_status
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal error"
        )


@router.delete("/{queue_id}", response_model=SuccessResponse)
async def cancel_queue_entry(
    queue_id: str,
    user_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Cancel a queued execution.

    User must own the queue entry to cancel it.
    Only pending entries can be cancelled.
    """
    _require_supervisor(db, current_user)
    # The service checks ownership against this id. Binding it to the caller
    # makes that check real; taking the query value as given let any
    # team_lead cancel any other user's entry by naming them (VCCVD-03040).
    user_id = require_own_user_id(user_id, current_user)
    service = SupervisedQueueService(db)

    try:
        success = await service.cancel_queue_entry(queue_id, user_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Queue entry not found or cannot be cancelled: {queue_id}"
            )

        return SuccessResponse(
            success=True,
            message=f"Queue entry {queue_id} cancelled"
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal error"
        )


@router.post("/process", response_model=QueueProcessResponse)
async def process_queue_manually(
    limit: int = Query(10, ge=1, le=100, description="Max entries to process"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Manually trigger queue processing (for testing).

    Processes pending queue entries for available users.
    """
    _require_supervisor(db, current_user)
    service = SupervisedQueueService(db)

    try:
        processed = await service.process_pending_queues(limit=limit)

        entry_responses = []
        for entry in processed:
            entry_responses.append(QueueEntryResponse(
                id=entry.id,
                agent_id=entry.agent_id,
                agent_name=None,
                user_id=entry.user_id,
                trigger_type=entry.trigger_type,
                status=entry.status.value,
                priority=entry.priority,
                attempts=entry.attempts,
                expires_at=entry.expires_at.isoformat(),
                execution_id=(entry.execution_result or {}).get("execution_id"),
                error_message=entry.last_error,
                created_at=entry.created_at.isoformat(),
                updated_at=entry.updated_at.isoformat()
            ))

        return QueueProcessResponse(
            processed_count=len(entry_responses),
            entries=entry_responses
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal error"
        )


@router.get("/stats", response_model=QueueStatsResponse)
async def get_queue_stats(
    user_id: Optional[str] = Query(None, description="Filter by user"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get queue statistics.

    Optionally filter by user ID (clamped to the authenticated user).
    """
    service = SupervisedQueueService(db)

    try:
        if user_id and user_id != current_user.id:
            user_id = current_user.id
        stats = await service.get_queue_stats(user_id)

        return QueueStatsResponse(**stats)

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal error"
        )


@router.post("/mark-expired", response_model=SuccessResponse)
async def mark_expired_entries(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Mark expired queue entries as failed (for testing).

    Normally called by background worker.
    """
    _require_supervisor(db, current_user)
    service = SupervisedQueueService(db)

    try:
        count = await service.mark_expired_queues()

        return SuccessResponse(
            success=True,
            message=f"Marked {count} expired entries as failed"
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal error"
        )


@router.get("/{queue_id}", response_model=QueueEntryResponse)
async def get_queue_entry(
    queue_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get details of a specific queue entry."""
    from core.models import SupervisedExecutionQueue

    entry = db.query(SupervisedExecutionQueue).filter(
        SupervisedExecutionQueue.id == queue_id
    ).first()

    if not entry:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Queue entry not found: {queue_id}"
        )

    _require_queue_owner(entry, current_user)

    # Get agent name
    from core.models import AgentRegistry
    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == entry.agent_id
    ).first()

    return QueueEntryResponse(
        id=entry.id,
        agent_id=entry.agent_id,
        agent_name=agent.name if agent else None,
        user_id=entry.user_id,
        trigger_type=entry.trigger_type,
        status=entry.status.value,
        priority=entry.priority,
        attempts=entry.attempts,
        expires_at=entry.expires_at.isoformat(),
        execution_id=(entry.execution_result or {}).get("execution_id"),
        error_message=entry.last_error,
        created_at=entry.created_at.isoformat(),
        updated_at=entry.updated_at.isoformat()
    )
