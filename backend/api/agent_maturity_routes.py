"""Agent Maturity Journey Routes

REST endpoints for the STUDENT→INTERN→SUPERVISED journey:
- Training proposals + sessions (STUDENT agents routed to training by
  TriggerInterceptor)
- Action proposal review/execute (INTERN agents, via ProposalService)

These endpoints were originally exposed by ``api/maturity_routes.py``, which
was removed in the July 2026 dead-code cleanup with zero replacements —
severing the training-approval and completion links that feed confidence
boosts and STUDENT→INTERN promotion (StudentTrainingService was fully
implemented and tested but unreachable). This module restores the surface
with current conventions: role-gated mutations (R65 supervisor gate), token
identity (no client-supplied user ids), and generic error responses.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.auth import get_current_user, User
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.models import (
    AgentProposal,
    ProposalStatus,
    ProposalType,
    TrainingSession,
    User as UserModel,
    UserRole,
)
from core.security.rbac import user_meets_role
from core.proposal_service import ProposalNotFoundError, ProposalService
from core.student_training_service import (
    DirtyCallerWorkError,
    InsufficientTrainingEvidenceError,
    StudentTrainingService,
    TrainingAuthorityError,
    TrainingOutcome,
    TrainingProposalConflict,
    TrainingProposalNotFound,
)
from core.personal_scope import resolve_tenant_id
from core import role_template_registry

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/maturity", tags=["Agent Maturity"])

# Mutations here change agent confidence/maturity or execute proposals —
# supervisor-grade roles only (same gate as supervision routes, R65).
# 2026-09-08 role-journey pass: the old 3-role allowlist excluded
# admin/owner — a level-6 admin was denied what a level-4 team_lead
# may do (privilege inversion, the H1 class of bug). Compare against
# the shared hierarchy instead of a hand-maintained list.
_SUPERVISOR_MIN = UserRole.TEAM_LEAD

# Statuses under which a training session can still be worked (and completed
# by the supervisor). Historical values kept for rows created before the
# status vocabulary settled.
_ACTIVE_SESSION_STATUSES = ["scheduled", "active", "in_progress", "pending"]


def _require_supervisor(db, current_user: User) -> None:
    """Require a supervisor-grade role (TEAM_LEAD+), 403 otherwise."""
    user = db.query(UserModel).filter(UserModel.id == current_user.id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not user_meets_role(user, _SUPERVISOR_MIN):
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions. Required role: team_lead or higher",
        )


def _proposal_expired(proposal: AgentProposal) -> bool:
    expires_at = getattr(proposal, "expires_at", None)
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


def _raise_training_error(exc: Exception) -> None:
    """Map typed training refusals to truthful HTTP statuses."""
    if isinstance(exc, TrainingProposalNotFound):
        raise HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, TrainingAuthorityError):
        raise HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, TrainingProposalConflict):
        raise HTTPException(status_code=409, detail=str(exc))
    raise HTTPException(status_code=400, detail=str(exc))


# ============================================================================
# Request Models
# ============================================================================


class ApproveTrainingRequest(BaseModel):
    """Request to approve (or reject) a training proposal."""

    approve: bool = Field(..., description="Whether to approve the training")
    duration_override: Optional[Dict[str, Any]] = Field(
        None,
        description="Optional duration override (duration_override_hours, hours_per_day_limit)",
    )


class StartTrainingRequest(BaseModel):
    """Open a supervised training round for a STUDENT hire."""

    agent_id: str
    reason: str = Field(
        "supervisor-initiated training",
        description="Why this training round is being opened",
    )
    capability_gaps: List[str] = Field(default_factory=list)


class CompleteTrainingRequest(BaseModel):
    """Request to complete a training session.

    The recorded outcome is derived from the session's linked episode
    evidence; ``performance_score`` is an optional supervisor claim that the
    backend caps by that evidence, and the task counts here are ignored in
    favor of the ledger.
    """

    performance_score: Optional[float] = Field(None, ge=0.0, le=1.0)
    supervisor_feedback: str
    errors_count: int = Field(0, ge=0)
    tasks_completed: Optional[int] = Field(None, ge=0)
    total_tasks: Optional[int] = Field(None, gt=0)
    capabilities_developed: List[str] = Field(default_factory=list)
    capability_gaps_remaining: List[str] = Field(default_factory=list)


class ApproveActionProposalRequest(BaseModel):
    """Request to approve (and execute) an action proposal."""

    approve: bool
    modifications: Optional[Dict[str, Any]] = None


class RejectProposalRequest(BaseModel):
    reason: str


class TeachingPointUpdate(BaseModel):
    """Inline correction of ONE teaching point in the agent's learning log.

    ``text`` rewrites the lesson (a teacher lesson's ``lesson`` / an observed
    correction's ``summary``); ``topic`` retitles a teacher lesson only —
    an observation's type is its classification, not a topic, and changing it
    would silently change how the lesson is applied at work time.
    """

    text: Optional[str] = Field(None, min_length=1, max_length=2000)
    topic: Optional[str] = Field(None, min_length=1, max_length=200)
    applies_to: Optional[List[str]] = Field(None, max_length=8)
    format_spec: Optional[Dict[str, Any]] = None
    conditions: Optional[Dict[str, Any]] = None
    context: Optional[Dict[str, Any]] = None
    reason: Optional[str] = Field(None, max_length=500)
    expected_revision: Optional[int] = Field(None, ge=1)


class TeachingPointDelete(BaseModel):
    """Optional body for withdrawing one teaching point."""

    reason: Optional[str] = Field(None, max_length=500)
    expected_revision: Optional[int] = Field(None, ge=1)


# ============================================================================
# Training Proposals (STUDENT journey)
# ============================================================================


@router.post("/training/start")
async def start_training_round(
    request: StartTrainingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Open a supervised training PROPOSAL for a STUDENT agent.

    Product path for "start training": the proposal is persisted and then
    follows the normal supervisor approval → session → completion flow. No
    maturity is assigned here.
    """
    _require_supervisor(db, current_user)
    try:
        proposal = await StudentTrainingService(db).start_training(
            request.agent_id,
            str(current_user.id),
            reason=request.reason,
            capability_gaps=request.capability_gaps,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "message": "Training proposal created and awaiting approval",
        "proposal_id": proposal.id,
        "agent_id": proposal.agent_id,
        "status": proposal.status,
        "approval_required": True,
    }


@router.get("/training/proposals")
async def list_training_proposals(
    agent_id: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List training proposals in the current supervisor's agent scope."""
    try:
        proposals = StudentTrainingService(db).list_training_proposals(
            str(current_user.id),
            agent_id=agent_id,
            status_filter=status_filter,
            limit=limit,
        )
    except Exception as exc:  # typed refusal, no existence leak
        _raise_training_error(exc)

    def _training_fields(p: AgentProposal) -> Dict[str, Any]:
        # Learning fields live inside the proposal_data JSON column (there are
        # no capability_gaps/learning_objectives columns on the model).
        data: Dict[str, Any] = p.proposal_data if isinstance(p.proposal_data, dict) else {}
        fields = {
            "capability_gaps": data.get("capability_gaps", []),
            "learning_objectives": data.get("learning_objectives", []),
            "estimated_duration_hours": data.get("estimated_duration_hours"),
        }
        # Active training session, when this proposal was approved — the
        # supervisor completes the session (score + feedback) from the UI.
        from core.models import TrainingSession as _TS

        active = (
            db.query(_TS)
            .filter(
                _TS.proposal_id == p.id,
                _TS.status.in_(_ACTIVE_SESSION_STATUSES),
            )
            .order_by(_TS.started_at.desc())
            .first()
        )
        if active:
            fields["active_session_id"] = active.id
            fields["session_status"] = active.status
            guidance = active.supervisor_guidance if isinstance(active.supervisor_guidance, dict) else {}
            fields["lesson_plan"] = guidance.get("lesson_plan") or guidance
            if guidance.get("canvas_id"):
                fields["canvas_id"] = guidance["canvas_id"]
                fields["canvas_url"] = f"/canvas/{guidance['canvas_id']}"
        # Student identity + trust state — the supervisor must know WHO is
        # being trained and where they stand before scoring.
        from core.models import AgentRegistry as _AR

        agent_row = db.query(_AR).filter(_AR.id == p.agent_id).first()
        fields["agent_tier"] = agent_row.status if agent_row else None
        fields["agent_confidence"] = agent_row.confidence_score if agent_row else None
        fields["agent_domain"] = ((agent_row.category if agent_row else None) or "").lower()
        return fields

    return {
        "proposals": [
            {
                "id": p.id,
                "agent_id": p.agent_id,
                "agent_name": p.agent_name,
                "title": p.title,
                "description": p.description,
                "status": str(p.status) if p.status else None,
                **_training_fields(p),
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "expires_at": p.expires_at.isoformat() if p.expires_at else None,
                "expired": _proposal_expired(p),
                "approved_by": p.approved_by,
                "approved_at": p.approved_at.isoformat() if p.approved_at else None,
            }
            for p in proposals
        ]
    }


@router.get("/training/proposals/{proposal_id}")
async def get_training_proposal(
    proposal_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        proposal, _agent, _actor = StudentTrainingService(db).get_training_proposal(
            proposal_id, str(current_user.id))
    except Exception as exc:  # typed refusal, no existence leak
        _raise_training_error(exc)

    data: Dict[str, Any] = proposal.proposal_data if isinstance(proposal.proposal_data, dict) else {}
    return {
        "id": proposal.id,
        "agent_id": proposal.agent_id,
        "agent_name": proposal.agent_name,
        "title": proposal.title,
        "description": proposal.description,
        "proposal_type": str(proposal.proposal_type) if proposal.proposal_type else None,
        "capability_gaps": data.get("capability_gaps", []),
        "learning_objectives": data.get("learning_objectives", []),
        "estimated_duration_hours": data.get("estimated_duration_hours"),
        "duration_estimation_confidence": data.get("duration_estimation_confidence"),
        "duration_estimation_reasoning": data.get("duration_estimation_reasoning"),
        "training_scenario_template": data.get("training_scenario_template"),
        "lesson_plan": (
            (
                session_row.supervisor_guidance or {}
            ).get("lesson_plan")
            if (
                (session_row := db.query(TrainingSession).filter(TrainingSession.proposal_id == proposal.id).order_by(TrainingSession.started_at.desc()).first())
                and isinstance(session_row.supervisor_guidance, dict)
            ) else None
        ),
        "status": str(proposal.status) if proposal.status else None,
        "expires_at": proposal.expires_at.isoformat() if proposal.expires_at else None,
        "expired": _proposal_expired(proposal),
        "approved_by": proposal.approved_by,
        "approved_at": proposal.approved_at.isoformat() if proposal.approved_at else None,
        "created_at": proposal.created_at.isoformat() if proposal.created_at else None,
    }


@router.post("/training/proposals/{proposal_id}/approve")
async def approve_training_proposal(
    proposal_id: str,
    request: ApproveTrainingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Approve a training proposal (creates a TrainingSession) or reject it."""
    _require_supervisor(db, current_user)

    if not request.approve:
        try:
            StudentTrainingService(db).reject_training(
                proposal_id=proposal_id,
                user_id=str(current_user.id),
                reason="Rejected via approve=false",
            )
        except Exception as exc:  # typed refusal
            _raise_training_error(exc)
        return {"message": "Training proposal rejected", "proposal_id": proposal_id}

    try:
        session = await StudentTrainingService(db).approve_training(
            proposal_id=proposal_id,
            user_id=str(current_user.id),
            modifications=request.duration_override,
        )
    except Exception as e:  # typed authority/conflict/validation refusal
        _raise_training_error(e)

    logger.info(
        "Training approved: proposal=%s session=%s approved_by=%s",
        proposal_id, session.id, current_user.id,
    )
    return {
        "message": "Training approved and session created",
        "session_id": session.id,
        "proposal_id": proposal_id,
    }


@router.post("/training/proposals/{proposal_id}/reject")
async def reject_training_proposal(
    proposal_id: str,
    request: RejectProposalRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_supervisor(db, current_user)
    try:
        StudentTrainingService(db).reject_training(
            proposal_id=proposal_id,
            user_id=str(current_user.id),
            reason=request.reason,
        )
    except Exception as exc:  # typed refusal
        _raise_training_error(exc)
    return {"message": "Training proposal rejected", "proposal_id": proposal_id}


@router.post("/training/sessions/{session_id}/complete")
async def complete_training_session(
    session_id: str,
    request: CompleteTrainingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Complete a training session — boosts agent confidence and may promote
    STUDENT → INTERN (the promotion link severed when the old routes died)."""
    _require_supervisor(db, current_user)

    outcome = TrainingOutcome(
        performance_score=request.performance_score,
        supervisor_feedback=request.supervisor_feedback,
        errors_count=request.errors_count,
        tasks_completed=request.tasks_completed,
        total_tasks=request.total_tasks,
        capabilities_developed=request.capabilities_developed,
        capability_gaps_remaining=request.capability_gaps_remaining,
    )
    try:
        result = await StudentTrainingService(db).complete_training_session(
            session_id=session_id, outcome=outcome, actor_id=current_user.id
        )
    except DirtyCallerWorkError as e:
        raise HTTPException(status_code=409, detail={
            "code": "DIRTY_CALLER_WORK",
            "message": str(e),
        })
    except InsufficientTrainingEvidenceError as e:
        # 422 with the live counts so the panel can render "1/3 recorded
        # runs" instead of a generic failure.
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INSUFFICIENT_TRAINING_EVIDENCE",
                "message": str(e),
                "evidence": e.evidence,
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    logger.info("Training completed: session=%s result_keys=%s", session_id, sorted(result.keys()))
    return result


@router.get("/training/sessions/{session_id}/evidence")
async def get_training_session_evidence(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Live linked-evidence counts for a training session.

    Powers the supervisor panel: work runs the agent recorded since the
    session was approved, its success ratio, and the completion floor.
    """
    _require_supervisor(db, current_user)
    session = db.query(TrainingSession).filter(TrainingSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    service = StudentTrainingService(db)
    evidence = service.get_session_evidence(session)
    return {"session_id": session_id, **evidence}




@router.patch("/training/sessions/{session_id}/guidance")
async def update_training_guidance(
    session_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Supervisor edits the mentor-proposed lesson plan for the session.

    The lesson arrives as the mentor's concrete proposal (tasks anchored in
    the hire's real ingested data); the supervisor may modify or replace any
    part before running the supervised pass.
    """
    _require_supervisor(db, current_user)
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")

    has_lesson = "lesson_plan" in body
    has_note = "supervisor_note" in body
    has_append = "append_task" in body
    lesson = body.get("lesson_plan")
    note = body.get("supervisor_note")
    append_task = body.get("append_task")

    if has_lesson and not isinstance(lesson, dict):
        raise HTTPException(status_code=400, detail="lesson_plan must be an object")
    if has_note and not isinstance(note, str):
        raise HTTPException(status_code=400, detail="supervisor_note must be a string")
    if has_append and (not isinstance(append_task, str) or not append_task.strip()):
        raise HTTPException(status_code=400, detail="append_task must be a string")
    if has_lesson and has_append:
        raise HTTPException(
            status_code=400,
            detail="append_task cannot be combined with lesson_plan",
        )
    if not (has_lesson or has_note or has_append):
        raise HTTPException(status_code=400, detail="No guidance fields supplied")

    session = (
        db.query(TrainingSession)
        .filter(TrainingSession.id == session_id)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if not session:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    if session.supervisor_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the assigned supervisor can update this session",
        )
    if session.status not in _ACTIVE_SESSION_STATUSES:
        raise HTTPException(status_code=409, detail="Session is no longer active")

    stored = session.supervisor_guidance if isinstance(session.supervisor_guidance, dict) else {}
    guidance = dict(stored)
    if has_lesson:
        guidance["lesson_plan"] = lesson
    if has_append:
        current_plan = guidance.get("lesson_plan")
        current_tasks = current_plan.get("tasks") if isinstance(current_plan, dict) else None
        if not isinstance(current_tasks, list):
            raise HTTPException(
                status_code=400,
                detail="append_task requires an existing lesson_plan tasks list",
            )
        plan = dict(current_plan)
        plan["tasks"] = [*current_tasks, append_task]
        guidance["lesson_plan"] = plan
    if has_note:
        guidance["supervisor_note"] = note
    session.supervisor_guidance = guidance
    db.commit()
    return {"success": True, "lesson_plan": guidance.get("lesson_plan")}


@router.get("/training/sessions/{session_id}/canvases")
def get_training_session_canvases(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Role canvases spawned for a training session (visual cards on /approvals).

    Phase 2 role-template registry: approving a training proposal spawns the
    role's typed-canvas set (ChatSession + Canvas + CanvasAudit rows stamped
    with the session id). This surface lets the supervisor review the trainee's
    work as cards instead of chat text.
    """
    _require_supervisor(db, current_user)
    session = (
        db.query(TrainingSession)
        .filter(TrainingSession.id == session_id)
        .first()
    )
    if not session:
        raise HTTPException(
            status_code=404, detail=f"Training session {session_id} not found"
        )
    # Ownership gate (IDOR): the approving supervisor always sees their own
    # session; otherwise the caller must share the session's tenant. A
    # cross-tenant foreign UUID 404s (no existence leak). Tenant strings may
    # legitimately diverge (e.g. sessions created before proposal-tenant
    # inheritance stored "default"), so supervisor_id is authoritative.
    tenant_id = resolve_tenant_id(current_user)
    if (
        str(session.supervisor_id or "") != str(current_user.id)
        and session.tenant_id != tenant_id
    ):
        raise HTTPException(
            status_code=404, detail=f"Training session {session_id} not found"
        )
    # Audit rows are read under the SESSION's tenant (where spawn wrote
    # them), not the caller's — the two may differ for legacy sessions.
    canvases = role_template_registry.get_session_canvases(
        db, session_id, tenant_id=session.tenant_id
    )
    return {"session_id": session_id, "canvases": canvases}


@router.get("/training/context")
async def get_canvas_training_context(
    canvas_id: str = Query(..., description="Canvas the training panel is opened on"),
    agent_id: Optional[str] = Query(
        None, description="Optional agent hint (chat-expanded canvases carry ?agent_id=)"
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Training context for a canvas — powers the training panel on /canvas/{id}.

    The canvas IS a training surface (the supervisor edits the hire's draft
    ON the canvas; the edit-diff is the learning signal), so the panel needs
    to know WHO is being trained here and which session this canvas belongs
    to. Read-only: every mutation flows through the existing session
    endpoints above — this only resolves identity and linkage.

    Resolution order:
    - agent: client hint -> CanvasAudit.agent_id (canvas provenance) ->
      training-canvas content.student.id -> linked session's agent.
    - session: an audit session_id that keys a TrainingSession row (the
      training_session_started stamp / role-canvas spawn) -> a session whose
      mini-canvas IS this canvas (supervisor_guidance.canvas_id) -> the
      agent's most recent ACTIVE session (draft canvases still train).
    """
    from core.models import AgentRegistry, Canvas, CanvasAudit
    from core.audit_access import authoritative_actor, resolve_audit_scope, AuditAccessDenied
    from core.agent_access import agent_reader_condition
    from core.agent_coordination import current_canvas_agents
    from core.canvas_authority import CanvasAuthorityError
    try:
        current_user = authoritative_actor(db, current_user)
        scope = resolve_audit_scope(current_user)
    except (AuditAccessDenied, CanvasAuthorityError) as exc:
        raise HTTPException(status_code=exc.status_code, detail={'error': exc.code}) from exc


    # Role flag, not a gate: employees legitimately open this panel (teach +
    # progress only); the UI hides supervisor controls when False.
    viewer_is_supervisor = True
    try:
        _require_supervisor(db, current_user)
    except HTTPException:
        viewer_is_supervisor = False

    tenant_id = resolve_tenant_id(current_user)
    canvas = db.query(Canvas).filter(Canvas.id == canvas_id).first()
    # IDOR: a foreign-tenant canvas must 404 with no existence leak (same
    # guard as get_training_session_canvases).
    if not canvas or (canvas.tenant_id or "default") != tenant_id:
        raise HTTPException(status_code=404, detail=f"Canvas {canvas_id} not found")

    try:
        attached = current_canvas_agents(db, canvas_id, str(current_user.id))
    except CanvasAuthorityError as exc:
        raise HTTPException(status_code=exc.status_code, detail={'error': exc.code}) from exc

    content = canvas.content if isinstance(canvas.content, dict) else {}
    audit_rows = (
        db.query(CanvasAudit)
        .filter(CanvasAudit.canvas_id == canvas_id)
        .order_by(CanvasAudit.created_at.desc())
        .all()
    )

    # Linkage 1: audit rows on THIS canvas that reference a training session
    # (the mini-canvas stamp or a role-canvas spawn wrote them).
    linked: Optional[TrainingSession] = None
    seen_session_ids = set()
    for row in audit_rows:
        if row.session_id and row.session_id not in seen_session_ids:
            seen_session_ids.add(row.session_id)
            candidate = (
                db.query(TrainingSession)
                .filter(TrainingSession.id == row.session_id, TrainingSession.tenant_id == tenant_id)
                .first()
            )
            if candidate:
                linked = candidate
                break

    # Linkage 2: the session whose mini-canvas IS this canvas.
    if linked is None:
        candidates = (
            db.query(TrainingSession)
            .filter(TrainingSession.tenant_id == (canvas.tenant_id or "default"))
            .order_by(TrainingSession.started_at.desc())
            .limit(50)
            .all()
        )
        for candidate in candidates:
            guidance = (
                candidate.supervisor_guidance
                if isinstance(candidate.supervisor_guidance, dict)
                else {}
            )
            if guidance.get("canvas_id") == canvas_id:
                linked = candidate
                break

    # Agent identity — an explicit human attach (POST /canvas/{id}/agents)
    # outranks every heuristic: the supervisor put THIS hire on THIS canvas.
    # Then the client hint, then canvas provenance (audit rows); the
    # training-canvas content and the linked session carry it too.

    agent: Optional[AgentRegistry] = None
    attached_ids = [a["agent_id"] for a in attached]
    candidate_agent_ids = (
        attached_ids
        + [agent_id]
        + [row.agent_id for row in audit_rows if row.agent_id]
    )
    if content.get("type") == "training_session":
        student = content.get("student") if isinstance(content.get("student"), dict) else {}
        if student.get("id"):
            candidate_agent_ids.append(student["id"])
    if linked is not None:
        candidate_agent_ids.append(linked.agent_id)
    for candidate_id in candidate_agent_ids:
        if not candidate_id:
            continue
        row = db.query(AgentRegistry).filter(AgentRegistry.id == candidate_id, agent_reader_condition(scope)).populate_existing().first()
        if row is not None:
            agent = row
            break

    # Draft/role canvases carry no session stamp, and a canvas linked to a
    # COMPLETED round may coexist with a newer active one — the panel shows
    # the session currently being trained, falling back to the linked one.
    # The linked session is only valid for the RESOLVED agent: falling back
    # to another agent's session (hint/audit resolved hire A, linkage found
    # hire B's session) would let the supervisor edit and complete B's
    # session under A's name — shown data must match the shown agent.
    session = linked if agent is not None else None
    if session is not None and agent is not None and session.agent_id != agent.id:
        session = None
    if session is None or (session.status or "").lower() not in _ACTIVE_SESSION_STATUSES:
        active = None
        if agent is not None:
            active = (
                db.query(TrainingSession)
                .filter(
                    TrainingSession.agent_id == agent.id,
                    TrainingSession.tenant_id == tenant_id,
                    TrainingSession.status.in_(_ACTIVE_SESSION_STATUSES),
                )
                .order_by(TrainingSession.started_at.desc())
                .first()
            )
        session = active or (
            linked
            if linked is not None and agent is not None and linked.agent_id == agent.id
            else None
        )

    pending_proposal = None
    if agent is not None:
        pending_proposal = (
            db.query(AgentProposal)
            .filter(
                AgentProposal.agent_id == agent.id,
                AgentProposal.tenant_id == tenant_id,
                AgentProposal.proposal_type == ProposalType.WORKFLOW.value,
                AgentProposal.status == ProposalStatus.PENDING_APPROVAL.value,
            )
            .order_by(AgentProposal.created_at.desc())
            .first()
        )

    def _session_payload(s: TrainingSession) -> Dict[str, Any]:
        guidance = s.supervisor_guidance if isinstance(s.supervisor_guidance, dict) else {}
        payload = {
            "id": s.id,
            "agent_id": s.agent_id,
            "status": s.status,
            "started_at": s.started_at.isoformat() if s.started_at else None,
            "completed_at": s.completed_at.isoformat() if s.completed_at else None,
            "lesson_plan": guidance.get("lesson_plan") or None,
            "supervisor_note": guidance.get("supervisor_note"),
            "canvas_id": guidance.get("canvas_id"),
            "promoted_to_intern": bool(s.promoted_to_intern),
            "performance_score": s.performance_score,
            "evidence": StudentTrainingService(db).get_session_evidence(s),
        }
        feedback = s.supervisor_feedback
        if (
            viewer_is_supervisor
            and s.status == "completed"
            and s.supervisor_id
            and str(s.supervisor_id) == str(current_user.id)
            and isinstance(feedback, str)
            and feedback.strip()
        ):
            payload["supervisor_feedback"] = feedback
        return payload

    def _proposal_payload(p: AgentProposal) -> Dict[str, Any]:
        data: Dict[str, Any] = p.proposal_data if isinstance(p.proposal_data, dict) else {}
        return {
            "id": p.id,
            "agent_id": p.agent_id,
            "agent_name": p.agent_name,
            "title": p.title,
            "description": p.description,
            "status": str(p.status) if p.status else None,
            "capability_gaps": data.get("capability_gaps", []),
            "learning_objectives": data.get("learning_objectives", []),
            "estimated_duration_hours": data.get("estimated_duration_hours"),
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }

    def _teaching_points(a: AgentRegistry) -> List[Dict[str, Any]]:
        """The agent's learning journal — every teaching point it was given
        (mentor lessons + absorbed observations), newest first. This is the
        read side of POST /api/agents/{id}/teach, which previously had no
        surface: the Training tab could teach but never show what was taught.
        Each point carries an ``id`` (stored uuid, else the legacy positional
        handle) so the panel can edit or remove THAT point in place.
        """
        from core.student_learning_service import teaching_point_id
        from core.formula_output_contract import REVIEWED_FORMULA

        config = a.configuration if isinstance(a.configuration, dict) else {}
        learning = config.get("learning") if isinstance(config.get("learning"), dict) else {}
        log = learning.get("log") if isinstance(learning, dict) else None
        if not isinstance(log, list):
            return []
        points: List[Dict[str, Any]] = []
        for index, entry in enumerate(log):
            if not isinstance(entry, dict):
                continue
            source = str(entry.get("source") or "teacher")
            # The canvas the lesson was taught on (right panel passes
            # canvas_id) — the panel journal shows what each point referenced.
            canvas = entry.get("canvas") if isinstance(entry.get("canvas"), dict) else None
            canvas_payload = (
                {"canvas_id": canvas.get("canvas_id"),
                 "name": str(canvas.get("name") or ""),
                 "canvas_type": str(canvas.get("canvas_type") or ""),
                 "label": str(canvas.get("label") or "")}
                if canvas else None
            )
            point: Dict[str, Any] = {
                "id": teaching_point_id(entry, index),
                "learned_at": entry.get("learned_at"),
                "edited_at": entry.get("edited_at"),
                "canvas": canvas_payload,
                # Scope: "global" = all of the agent's work; "goal" = only
                # while working ``goal_id``. Absent (pre-scope rows) = global.
                "scope": entry.get("scope") or "global",
                "goal_id": entry.get("goal_id"),
                "applies_to": list(entry.get("applies_to") or []),
                "format_spec": dict(entry.get("format_spec") or {}),
                "conditions": dict(entry.get("conditions") or {}),
                "context": dict(entry.get("context") or {}),
                "revision": entry.get("revision") or 1,
                "workspace_id": entry.get("workspace_id"),
            }
            if source == "observation":
                point.update(
                    {
                        "source": "observation",
                        "topic": str(entry.get("observation_type") or "general"),
                        "text": str(entry.get("summary") or ""),
                    }
                )
            else:
                point.update(
                    {
                        "source": "teacher",
                        "topic": str(entry.get("topic") or "general"),
                        "text": str(entry.get("lesson") or ""),
                        "teacher_agent_id": entry.get("teacher_agent_id"),
                    }
                )
                provenance = entry.get("provenance")
                if (
                    source == "teacher"
                    and entry.get("teacher_agent_id") == "human_supervisor"
                    and isinstance(provenance, dict)
                    and provenance.get("kind") == REVIEWED_FORMULA
                ):
                    point["reviewed_formula"] = True
                    source_run_id = provenance.get("source_run_id")
                    entry_workspace = entry.get("workspace_id")
                    if (
                        isinstance(source_run_id, str)
                        and source_run_id.strip()
                        and provenance.get("agent_id") == a.id
                        and provenance.get("workspace_id") == a.workspace_id
                        and (entry_workspace in (None, "") or entry_workspace == a.workspace_id)
                    ):
                        point["reviewed_formula_source_run_id"] = source_run_id.strip()
            points.append(point)
        points.sort(key=lambda p: p.get("learned_at") or "", reverse=True)
        return points[:50]

    return {
        "canvas_id": canvas_id,
        "agent": (
            {
                "id": agent.id,
                "name": agent.name,
                # Normalized lowercase: the stored status may be uppercase
                # (API clients write "STUDENT"); tier drives tier badges and
                # next-tier lookups on the panel and the header hire badge.
                "tier": (agent.status or "student").lower(),
                "confidence": agent.confidence_score,
                "domain": (agent.category or "").lower(),
            }
            if agent is not None
            else None
        ),
        "linked_session": _session_payload(session) if session is not None else None,
        "pending_proposal": _proposal_payload(pending_proposal) if pending_proposal else None,
        "viewer_is_supervisor": viewer_is_supervisor,
        "teaching_points": _teaching_points(agent) if agent is not None else [],
    }


def _scoped_agent(db: Session, agent_id: str, current_user: User) -> Any:
    """Resolve an agent for teaching-point mutation under the same tenant IDOR
    guard the canvas-context read uses: a foreign-tenant (or missing) agent
    404s with no existence leak."""
    from core.models import AgentRegistry

    agent = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).first()
    if (
        agent is None
        or (agent.tenant_id or "default") != resolve_tenant_id(current_user)
        or (agent.workspace_id or "default")
        != (getattr(current_user, "workspace_id", None) or "default")
    ):
        raise HTTPException(status_code=404, detail=f"Agent {agent_id} not found")
    return agent


@router.get("/agents/{agent_id}/lessons")
async def list_agent_lessons_endpoint(
    agent_id: str,
    goal_id: Optional[str] = Query(
        None,
        description=(
            "Optional goal whose scoped lessons should be included. The "
            "agent's GLOBAL lessons are always returned; a lesson scoped to "
            "a DIFFERENT goal is not."
        ),
    ),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The agent's PERMANENT lessons, newest first, each with its scope.

    Powers the goal-run page's "what has it learned" list: a supervisor
    coaching a long run needs to see whether their overrides and taught rules
    actually landed, and on which scope. Read-only, tenant-scoped (same IDOR
    guard as the teaching-point mutations) — every WRITE stays on /teach, the
    goal-run override, and the canvas-correction paths.
    """
    agent = _scoped_agent(db, agent_id, current_user)
    from core.student_learning_service import list_agent_lessons

    return {
        "agent_id": agent.id,
        "agent_name": agent.name,
        "goal_id": goal_id,
        "lessons": list_agent_lessons(db, agent.id, goal_id=goal_id, limit=limit),
    }


@router.patch("/agents/{agent_id}/teaching-points/{point_id}")
async def update_agent_teaching_point(
    agent_id: str,
    point_id: str,
    request: TeachingPointUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Correct ONE teaching point in place (canvas Training tab journal).

    Any signed-in human may edit — that is the same channel that may teach
    (POST /api/agents/{id}/teach); a lesson once taught is injected into every
    later turn, so a wrong or superseded rule must be fixable, not just
    appendable. Deleting standing guidance is the supervisor-gated operation.
    """
    agent = _scoped_agent(db, agent_id, current_user)
    if (
        request.text is None and request.topic is None
        and request.applies_to is None and request.format_spec is None
        and request.conditions is None and request.context is None
    ):
        raise HTTPException(status_code=400, detail="Provide a teaching field to update")

    from core.student_learning_service import update_teaching_point

    result = update_teaching_point(
        db, agent.id, point_id, text=request.text, topic=request.topic,
        applies_to=request.applies_to, format_spec=request.format_spec,
        conditions=request.conditions, context=request.context,
        reason=request.reason, expected_revision=request.expected_revision,
        actor_id=str(current_user.id),
        tenant_id=resolve_tenant_id(current_user),
        workspace_id=getattr(current_user, "workspace_id", None) or "default",
    )
    if result.get("status") != "ok":
        reason = result.get("reason")
        if reason in {"point_not_found", "agent_not_found"}:
            if reason == "agent_not_found":
                raise HTTPException(status_code=404, detail=f"Agent {agent_id} not found")
            raise HTTPException(status_code=404, detail=f"Teaching point {point_id} not found")
        if reason == "stale_revision":
            raise HTTPException(
                status_code=409,
                detail="Teaching point changed; refresh and retry",
            )
        if reason == "topic_not_editable":
            raise HTTPException(
                status_code=400,
                detail="Observed teaching points keep their type — only their text can be edited",
            )
        if reason == "invalid_format_spec":
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "Unsupported or invalid format specification",
                    "errors": result.get("errors") or [],
                },
            )
        raise HTTPException(status_code=400, detail=reason or "Teaching point not updated")
    return {"status": "ok", "teaching_point": result["entry"]}


@router.delete("/agents/{agent_id}/teaching-points/{point_id}")
async def delete_agent_teaching_point(
    agent_id: str,
    point_id: str,
    request: Optional[TeachingPointDelete] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Remove ONE teaching point (supervisor-gated, TEAM_LEAD+).

    Removal is destructive — the lesson stops shaping the agent's work from
    the next turn on — so it carries the same gate as other training-state
    mutations (R65)."""
    _require_supervisor(db, current_user)
    agent = _scoped_agent(db, agent_id, current_user)

    from core.student_learning_service import delete_teaching_point

    result = delete_teaching_point(
        db, agent.id, point_id,
        reason=request.reason if request is not None else None,
        expected_revision=(
            request.expected_revision if request is not None else None
        ),
        actor_id=str(current_user.id),
        tenant_id=resolve_tenant_id(current_user),
        workspace_id=getattr(current_user, "workspace_id", None) or "default",
    )
    if result.get("status") != "ok":
        if result.get("reason") == "stale_revision":
            raise HTTPException(
                status_code=409,
                detail="Teaching point changed; refresh and retry",
            )
        raise HTTPException(status_code=404, detail=f"Teaching point {point_id} not found")
    return {"status": "ok", "point_id": result.get("point_id")}


@router.get("/agents/{agent_id}/teaching-history")
async def get_agent_teaching_history(
    agent_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Supervisor-only audit history of teaching-point corrections/withdrawals."""
    _require_supervisor(db, current_user)
    agent = _scoped_agent(db, agent_id, current_user)
    from core.student_learning_service import get_teaching_history

    return {
        "events": get_teaching_history(
            db, agent.id,
            tenant_id=agent.tenant_id,
            workspace_id=agent.workspace_id,
            limit=100,
        )
    }


@router.get("/agents/{agent_id}/training-history")
async def get_agent_training_history(
    agent_id: str,
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sessions = (
        db.query(TrainingSession)
        .filter(TrainingSession.agent_id == agent_id)
        .order_by(TrainingSession.started_at.desc())
        .limit(limit)
        .all()
    )
    return {
        "agent_id": agent_id,
        "training_history": [
            {
                "id": s.id,
                "status": s.status,
                "supervisor_id": s.supervisor_id,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
                "total_tasks": getattr(s, "total_tasks", None),
                "tasks_completed": getattr(s, "tasks_completed", None),
            }
            for s in sessions
        ],
    }


# ============================================================================
# Action Proposals (INTERN journey)
# ============================================================================


@router.get("/proposals")
async def list_action_proposals(
    agent_id: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List action proposals from INTERN agents."""
    query = db.query(AgentProposal).filter(
        AgentProposal.proposal_type.in_([ProposalType.ACTION.value, ProposalType.ANALYSIS.value]),
        AgentProposal.tenant_id == resolve_tenant_id(current_user),
    )
    if agent_id:
        query = query.filter(AgentProposal.agent_id == agent_id)
    if status_filter:
        query = query.filter(AgentProposal.status == status_filter)
    proposals = query.order_by(AgentProposal.created_at.desc()).limit(limit).all()

    return {
        "proposals": [
            {
                "id": p.id,
                "tenant_id": p.tenant_id,
                "agent_id": p.agent_id,
                "agent_name": p.agent_name,
                "canvas_id": p.canvas_id,
                "session_id": p.session_id,
                "title": p.title,
                "description": p.description,
                "proposal_type": p.proposal_type,
                "status": p.status,
                "proposed_action": p.proposed_action,
                "reasoning": p.reasoning,
                "reversible": p.reversible,
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "approved_by": p.approved_by,
                "approved_at": p.approved_at.isoformat() if p.approved_at else None,
            }
            for p in proposals
        ]
    }


@router.post("/proposals/{proposal_id}/approve")
async def approve_action_proposal(
    proposal_id: str,
    request: ApproveActionProposalRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Approve an action proposal and execute it (INTERN HITL loop)."""
    _require_supervisor(db, current_user)
    user_id: str = str(current_user.id)
    tenant_id = resolve_tenant_id(current_user)
    service = ProposalService(db)
    try:
        if not request.approve:
            await service.reject_proposal(
                proposal_id=proposal_id,
                user_id=user_id,
                reason="User rejected the proposal",
                tenant_id=tenant_id,
            )
            return {"message": "Proposal rejected", "proposal_id": proposal_id}

        execution_result = await service.approve_proposal(
            proposal_id=proposal_id,
            user_id=user_id,
            modifications=request.modifications,
            tenant_id=tenant_id,
        )
    except ProposalNotFoundError:
        raise HTTPException(status_code=404, detail=f"Proposal {proposal_id} not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("Proposal execution failed for %s", proposal_id)
        raise HTTPException(status_code=500, detail="Proposal execution failed")

    if not isinstance(execution_result, dict) or execution_result.get("success") is not True:
        raise HTTPException(status_code=500, detail="Proposal execution failed")

    return {
        "message": "Proposal approved and executed",
        "proposal_id": proposal_id,
        "execution_result": execution_result,
    }


@router.post("/proposals/{proposal_id}/reject")
async def reject_action_proposal(
    proposal_id: str,
    request: RejectProposalRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_supervisor(db, current_user)
    user_id: str = str(current_user.id)
    tenant_id = resolve_tenant_id(current_user)
    try:
        await ProposalService(db).reject_proposal(
            proposal_id=proposal_id,
            user_id=user_id,
            reason=request.reason,
            tenant_id=tenant_id,
        )
    except ProposalNotFoundError:
        raise HTTPException(status_code=404, detail=f"Proposal {proposal_id} not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {"message": "Proposal rejected", "proposal_id": proposal_id}


@router.get("/agents/{agent_id}/proposal-history")
async def get_agent_proposal_history(
    agent_id: str,
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    history = await ProposalService(db).get_proposal_history(
        agent_id=agent_id,
        limit=limit,
        tenant_id=resolve_tenant_id(current_user),
    )
    return {"agent_id": agent_id, "proposal_history": history}


@router.get("/training/self-directed")
async def self_directed_progress_queue(
    agent_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Self-directed STUDENT -> INTERN validation queue.

    Powers the Training panel's graduation card (and the approvals queue):
    for each STUDENT agent, the evidence vs the graduation floors
    (episodes, success ratio, confidence, supervised sessions), the
    multi-pathway readiness verdict, per-step guidance, and the recent
    outcome-tracked work the supervisor is validating. ``agent_id``
    narrows to one agent (the canvas panel's single-card view); omit it
    for the full queue.
    """
    from core.personal_scope import resolve_tenant_id
    from core.self_directed_progress import snapshot, student_agents

    # Tenant-scoped: the queue must not cross tenants (student_agents
    # deliberately still includes NULL/empty-tenant legacy rows).
    agents = student_agents(
        db, tenant_id=resolve_tenant_id(current_user), agent_id=agent_id
    )
    snapshots = [snapshot(db, a) for a in agents]
    return {"agents": snapshots, "count": len(snapshots)}
