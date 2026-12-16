"""GoalRun CRUD + lifecycle API (docs/architecture/GOAL_RUN_ORCHESTRATION.md
§5, §7 slice 5). RBAC mirrors playbook_routes: listing/reading is any
signed-in user OF THE RUN'S WORKSPACE (the service is workspace-bound — a
cross-workspace run id reads as 404, so decision logs and parameters are
not a cross-workspace read oracle); acts that spend resources, direct
agents, or change supervision are supervisor-grade (team_lead and up — the
shared hierarchy, not a hand-maintained allowlist), and even supervisors
may only act on runs inside their own workspace.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import List, Literal, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.auth import get_current_user, User
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.goal_run_decision_service import (
    cancel_goal_run as _cancel_goal_run,
    set_supervision_mode as _set_supervision_mode,
)
from core.models import HITLAction, HITLActionStatus, User as UserModel, UserRole
from core.security.rbac import user_meets_role
from core.personal_scope import resolve_tenant_id, resolve_workspace_id

router = BaseAPIRouter(prefix="/api/goal-runs", tags=["goal-runs"])

logger = logging.getLogger(__name__)

_SUPERVISOR_MIN = UserRole.TEAM_LEAD

# Terminal statuses accept no further loop turns. Kept beside the guarded
# transition table in goal_run_service so a reader can see both.
_TERMINAL_STATUSES = ("achieved", "failed", "cancelled")

# Role-based runs are everyday work: anyone who talks to people outside the
# org (a rep quoting a lead) must be able to start and work their own run.
# team_lead+ keeps the broader powers (arbitrary plans/goals, autonomous mode,
# mode changes, distillation, the workspace-wide event inbox). Viewers and
# guests read only.
MEMBER_MODES = ("training", "shadow")
_RUNNER_MIN = UserRole.MEMBER
# Governance knobs a run's worker must not tune for themselves.
_GOVERNANCE_PARAM_KEYS = ("replan_budget", "wait_ceiling_days")


def _is_supervisor(db: Session, current_user: User) -> bool:
    user = db.query(UserModel).filter(UserModel.id == current_user.id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user_meets_role(user, _SUPERVISOR_MIN)


def _require_runner(db: Session, current_user: User) -> None:
    """A viewer/guest may read runs but not start or drive one."""
    user = db.query(UserModel).filter(UserModel.id == current_user.id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not user_meets_role(user, _RUNNER_MIN):
        raise HTTPException(
            status_code=403,
            detail="Starting or working a goal run requires at least the "
                   "member role",
        )


def _require_supervisor(db: Session, current_user: User) -> None:
    if not _is_supervisor(db, current_user):
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions. Required role: team_lead or higher",
        )


def _raise_goal_decision(result: dict) -> None:
    status_value = str(result.get("status") or "")
    if status_value == "refused":
        raise HTTPException(
            status_code=int(result.get("http_status") or 403),
            detail={
                "error": {
                    "code": result.get("error_code") or "AUTHORITY_REQUIRED",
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
                    or "GOAL_RUN_TRANSACTION_ROLLED_BACK",
                    "message": result.get("error")
                    or "The goal-run decision did not apply.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
            },
        )
    if status_value in ("committed_unverified", "effect_unknown"):
        code = (
            "GOAL_RUN_EFFECT_UNKNOWN"
            if status_value == "effect_unknown"
            else "GOAL_RUN_COMMITTED_UNVERIFIED")
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": code,
                    "message": result.get("message")
                    or "The goal-run decision outcome is uncertain.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
                "target_id": result.get("target_id"),
            },
        )


def _require_run_access(db: Session, current_user: User, run: dict) -> None:
    """A run is worked by its OWNER (the person who started it) or any
    supervisor — not by every member. A member must not be able to drive,
    approve or cancel somebody else's run.

    Workspace scoping (IDOR fix 2026-09-13): the service is workspace-bound,
    so a cross-workspace run id already reads as 404 upstream; this guard
    additionally refuses any run dict that is NOT in the requester's own
    workspace (a team_lead of workspace A must not advance workspace B's
    runs even if a run dict reached this check). Cross-workspace reads
    404 — the run's existence is not confirmed to another workspace's
    supervisor."""
    if str(run.get("workspace_id") or "") != str(
            resolve_workspace_id(current_user)):
        raise router.not_found_error("GoalRun", str(run.get("id")))
    if _is_supervisor(db, current_user):
        return
    if str(run.get("created_by") or "") == str(current_user.id):
        return
    raise HTTPException(
        status_code=403,
        detail="Only the run's owner or a supervisor (team_lead or higher) "
               "can act on this run",
    )


def _service(current_user: User, db: Session):
    """GoalRunService bound to THIS request's session (each service call
    opens a `with` on the same session; get_db closes it at request end)."""

    @contextmanager
    def _session():
        yield db

    from core.goals.goal_run_service import GoalRunService
    return GoalRunService(
        # resolve_workspace_id inspects ATTRIBUTES on the sources it is
        # given. Passing the raw workspace string here made getattr() miss
        # and silently fall back to "default" — goals and runs could land in
        # different workspaces. Pass the user (2026-09-10).
        workspace_id=resolve_workspace_id(current_user),
        tenant_id=resolve_tenant_id(current_user),
        session_factory=_session,
    )


# ---------------------------------------------------------------- schemas

class InitialWait(BaseModel):
    event: object = ""
    match_exact: object = None


_INITIAL_WAIT_STEP_ID = "initial-event-wait"


def _initial_event_wait_spec(initial: InitialWait) -> dict:
    """Validate the supervisor's exact initial event wait.

    General wait shape is owned by validate_wait_spec; this only narrows it to
    a non-timer, non-wildcard event with a complete, non-empty exact mapping.
    """
    from core.goals.goal_plan_validation import validate_wait_spec

    raw_event = initial.event
    raw_match = initial.match_exact
    errors = list(validate_wait_spec({
        "event": raw_event,
        "match_exact": raw_match,
    }))

    event = raw_event.strip() if isinstance(raw_event, str) else ""
    normalized_event = event.lower()
    if normalized_event in ("timer", "any"):
        errors.append(
            f"initial_wait does not accept {normalized_event} events")
    if "*" in event or "?" in event:
        errors.append("initial_wait does not accept wildcard events")

    exact: dict[str, str] = {}
    if raw_match is None:
        errors.append("initial_wait.match_exact is required")
    elif isinstance(raw_match, dict):
        if not raw_match:
            errors.append(
                "initial_wait.match_exact requires at least one field")
        for key, value in raw_match.items():
            field = key.strip() if isinstance(key, str) else ""
            if not field:
                errors.append(
                    "initial_wait.match_exact field names must be non-empty")
            elif not isinstance(value, str) or not value.strip():
                errors.append(
                    f"initial_wait.match_exact.{field} must be a non-empty "
                    "exact string value")
            elif field in exact:
                errors.append(
                    f"initial_wait.match_exact has duplicate field "
                    f"{field!r}")
            else:
                exact[field] = value

    if errors:
        raise HTTPException(
            status_code=422,
            detail="; ".join(dict.fromkeys(errors)),
        )
    return {"event": event, "match_exact": exact}


class GoalRunCreate(BaseModel):
    goal_id: str = Field(min_length=1)
    agent_id: Optional[str] = None
    role: Optional[str] = None
    supervision_mode: str = "shadow"
    plan: Optional[List[dict]] = None   # omitted → seed from role playbooks
    parameters: Optional[dict] = None
    # Supervisor-only: prepend an exact event wait before the seeded plan.
    initial_wait: Optional[InitialWait] = None
    # Kick off the first loop turn on create (2026-09-10 journey fix): a
    # started run must actually start working — otherwise it sits `active`
    # with a cursor and does nothing until a human finds the Advance button.
    # False stages a dormant run for callers that want to schedule it.
    start: bool = True


class ResumeBody(BaseModel):
    approved: bool
    guidance: Optional[str] = None
    # Scope of the guidance when it becomes a lesson: "global" (default —
    # applies to all of this agent's work) or "goal" (true only for THIS run's
    # goal). A typo is refused rather than silently becoming global. See
    # core/student_learning_service lesson scope.
    guidance_scope: Optional[Literal["goal", "global"]] = None
    # The EXACT pending decision the human reviewed. Both fields are exposed
    # on the run's pending_decision. A legacy client that sends only
    # {"approved": true} is refused with refresh-required rather than
    # approving whichever decision happens to be current.
    decision_id: Optional[str] = None
    decision_binding: Optional[str] = None


class ModeBody(BaseModel):
    supervision_mode: str


class CheckpointBody(BaseModel):
    approved: bool
    guidance: Optional[str] = None


class EventBody(BaseModel):
    event: str = Field(min_length=1)
    from_email: Optional[str] = Field(default=None, alias="from")
    subject: Optional[str] = None
    summary: Optional[str] = None
    source: Optional[str] = None
    thread_id: Optional[str] = None
    payload: Optional[dict] = None


# ------------------------------------------------------------------ reads

@router.get("")
async def list_goal_runs(
    goal_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    role: Optional[str] = None,
    status: Optional[str] = None,
    include_terminal: bool = True,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    svc = _service(current_user, db)
    runs = svc.list_runs(goal_id=goal_id, agent_id=agent_id, role=role,
                         status=status, include_terminal=include_terminal)
    return {"runs": runs}


@router.get("/{run_id}")
async def get_goal_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    svc = _service(current_user, db)
    run = svc.get_run(run_id)
    if not run:
        raise router.not_found_error("GoalRun", run_id)
    return run


@router.get("/{run_id}/decisions")
async def get_goal_run_decisions(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    svc = _service(current_user, db)
    if not svc.get_run(run_id):
        raise router.not_found_error("GoalRun", run_id)
    return {"decisions": svc.get_decisions(run_id)}


@router.get("/{run_id}/canvases")
async def get_goal_run_canvases(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The run's touch-point canvases (goal-grouped gallery / timeline)."""
    svc = _service(current_user, db)
    if not svc.get_run(run_id):
        raise router.not_found_error("GoalRun", run_id)
    return {"canvases": svc.list_canvases(run_id)}


# ------------------------------------------------------------------ writes

@router.post("")
async def create_goal_run(
    payload: GoalRunCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from core.models import GoalObjective
    from core.goals.goal_run_learning import seed_plan_for_run

    supervisor = _is_supervisor(db, current_user)
    if not supervisor:
        _require_runner(db, current_user)
        if payload.initial_wait is not None:
            raise HTTPException(
                status_code=403,
                detail="initial_wait requires a supervisor (team_lead or "
                       "higher)")
    svc = _service(current_user, db)
    goal = db.query(GoalObjective).filter(
        GoalObjective.id == payload.goal_id).first()
    if not goal:
        raise router.not_found_error("Goal", payload.goal_id)

    # Role-based access (2026-09-10, generalized to ANY business): a member
    # who works with people outside the org starts their OWN role-based run.
    # The role is the business function, derived from the business's OWN data
    # (the selected agent's specialty/category) when not given — never a
    # hardcoded industry. Members get: role from the agent, a plan seeded
    # from that role's approved playbooks (never hand-authored), no
    # self-promotion to `autonomous`, and no tuning the governance knobs.
    # team_lead+ keeps the broader powers.
    role = (payload.role or "").strip() or None
    if not role and payload.agent_id:
        from core.models import AgentRegistry
        agent = db.query(AgentRegistry).filter(
            AgentRegistry.id == payload.agent_id).first()
        if agent:
            role = (getattr(agent, "specialty", None)
                    or getattr(agent, "category", None) or "").strip() or None
    mode = payload.supervision_mode
    parameters = payload.parameters
    if not supervisor:
        if not role:
            raise HTTPException(
                status_code=422,
                detail="role is required to start a role-based run — bind a "
                       "role agent (its specialty defines the role) or pass "
                       "an explicit role")
        if payload.plan:
            raise HTTPException(
                status_code=403,
                detail="A custom plan requires a supervisor (team_lead or "
                       "higher) — role-based runs are seeded from the role's "
                       "approved playbooks")
        if mode not in MEMBER_MODES:
            raise HTTPException(
                status_code=403,
                detail=f"supervision_mode '{mode}' requires a supervisor; "
                       f"members may use {list(MEMBER_MODES)}")
        parameters = {k: v for k, v in (parameters or {}).items()
                      if k not in _GOVERNANCE_PARAM_KEYS}

    initial_wait_step = None
    if payload.initial_wait is not None:
        if payload.plan:
            raise HTTPException(
                status_code=422,
                detail="initial_wait cannot be combined with a custom plan")
        wait_spec = _initial_event_wait_spec(payload.initial_wait)
        initial_wait_step = {
            "id": _INITIAL_WAIT_STEP_ID,
            "kind": "wait_for",
            "title": f"Wait for {wait_spec['event']}",
            "wait_spec": wait_spec,
        }

    plan = payload.plan
    seed_source = None
    if not plan:
        seeded = seed_plan_for_run(
            goal.title, role=role, agent_id=payload.agent_id,
            tenant_id=resolve_tenant_id(current_user))
        plan = seeded["plan"]
        seed_source = seeded["source"]
    if initial_wait_step is not None:
        if any(
            isinstance(step, dict)
            and str(step.get("id") or "").strip() == _INITIAL_WAIT_STEP_ID
            for step in plan
        ):
            raise HTTPException(
                status_code=422,
                detail=f"seeded plan already contains step id "
                       f"'{_INITIAL_WAIT_STEP_ID}'")
        plan = [initial_wait_step, *plan]
    try:
        run = svc.create_run(payload.goal_id, agent_id=payload.agent_id,
                             role=role,
                             supervision_mode=mode,
                             plan=plan, parameters=parameters,
                             created_by=str(current_user.id))
        svc.transition(run["id"], "active")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    # Kick off the first loop turn so "start" means started. A supervisor's
    # explicit wait is armed directly — no model turn may decline it — while
    # ordinary kickoff still runs the first loop turn. Fault-isolated: a
    # router/executor hiccup still returns the created run, and an exception
    # here must never lose the run row.
    started = None
    if payload.start:
        try:
            if initial_wait_step is not None:
                svc.set_wait(
                    run["id"], initial_wait_step["wait_spec"],
                    planned_wait_id=_INITIAL_WAIT_STEP_ID)
                started = {"advanced": True, "decision": "WAIT"}
            else:
                started = await svc.advance(run["id"])
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning(f"goal run {run['id']}: kickoff failed: {exc}")
            started = {"advanced": False, "error": "kickoff failed"}
    return {"success": True, "id": run["id"], "seed_source": seed_source,
            "started": started, "run": svc.get_run(run["id"])}


@router.post("/{run_id}/advance")
async def advance_goal_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Manual loop turn (owner or supervisor nudge)."""
    svc = _service(current_user, db)
    run = svc.get_run(run_id)
    if not run:
        raise router.not_found_error("GoalRun", run_id)
    _require_run_access(db, current_user, run)
    if run["status"] in _TERMINAL_STATUSES:
        # Was a 200 no-op the UI reported as success ("Advanced one decision
        # cycle" while nothing moved). Terminal is terminal.
        raise HTTPException(
            status_code=409,
            detail=f"run is {run['status']} — a finished goal run takes no "
                   f"further loop turns")
    result = await svc.advance(run_id)
    if not result.get("advanced") and result.get("reason") == "run not found":
        raise router.not_found_error("GoalRun", run_id)
    return result


@router.post("/{run_id}/resume")
async def resume_goal_run(
    run_id: str,
    payload: ResumeBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Resolve a held decision: approve → execute; reject → the guidance is
    a correction (instant lesson for the agent). Owner or supervisor."""
    svc = _service(current_user, db)
    run = svc.get_run(run_id)
    if not run:
        raise router.not_found_error("GoalRun", run_id)
    _require_run_access(db, current_user, run)

    if not payload.decision_id or not payload.decision_binding:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "decision_review_required",
                "message": (
                    "Refresh the run and review the current pending decision "
                    "before approving it."),
            },
        )

    if run["status"] in _TERMINAL_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "run_terminal",
                "message": (
                    "This run is finished or cancelled; the held decision "
                    "cannot be dispatched."),
            },
        )

    # Snapshot the exact approval rows this decision owns BEFORE the loop
    # turn runs. Closing "all pending rows for this run" afterwards could
    # close a NEW checkpoint row created by the executed step; a different
    # decision's row must remain pending with its own reviewer/history.
    pending_hitl_ids = [
        action.id for action in (
            db.query(HITLAction)
            .filter(
                HITLAction.status == HITLActionStatus.PENDING.value,
                HITLAction.action_type == "goal_run_decision",
            )
            .all())
        if (action.params or {}).get("run_id") == run_id
        and (
            ((action.params or {}).get("decision") or {})
            if isinstance((action.params or {}).get("decision"), dict)
            else {}
        ).get("decision_id") == payload.decision_id
    ]

    try:
        result = await svc.resume(
            run_id, approved=payload.approved,
            reviewer=str(current_user.id),
            guidance=payload.guidance,
            guidance_scope=payload.guidance_scope,
            expected_decision_id=payload.decision_id,
            expected_decision_binding=payload.decision_binding)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if result.get("stale_review"):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "stale_decision_review",
                "message": (
                    "The pending decision changed after it was reviewed. "
                    "Refresh the run and review the current decision."),
                "current_decision_id": result.get("current_decision_id"),
            },
        )

    # Close only those exact rows, and only after the service won the
    # pending-generation claim. A duplicate resume gets resumed=False and
    # must not rewrite the winner's reviewer/feedback; a stale request must
    # not close a newer decision's row.
    if result.get("resumed") and pending_hitl_ids:
        from datetime import datetime, timezone

        decision_status = (HITLActionStatus.APPROVED.value if payload.approved
                           else HITLActionStatus.REJECTED.value)
        db.query(HITLAction).filter(
            HITLAction.id.in_(pending_hitl_ids),
            HITLAction.status == HITLActionStatus.PENDING.value,
        ).update({
            HITLAction.status: decision_status,
            HITLAction.reviewed_by: str(current_user.id),
            HITLAction.reviewed_at: datetime.now(timezone.utc),
            HITLAction.user_feedback: payload.guidance,
        }, synchronize_session=False)
        db.commit()
    return result


@router.post("/{run_id}/checkpoints/{hitl_id}/resolve")
async def resolve_checkpoint(
    run_id: str,
    hitl_id: str,
    payload: CheckpointBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Resolve a PROCESS-INTRINSIC checkpoint (a human sign-off step the
    role's process defines): the HITL row closes and the wake drives the next
    loop turn. Owner or supervisor."""
    svc = _service(current_user, db)
    run = svc.get_run(run_id)
    if not run:
        raise router.not_found_error("GoalRun", run_id)
    _require_run_access(db, current_user, run)

    result = svc.claim_checkpoint_resolution(
        run_id=run_id,
        hitl_id=hitl_id,
        approved=payload.approved,
        reviewer=str(current_user.id),
        guidance=payload.guidance,
    )
    if result.get("status") != "verified":
        raise HTTPException(
            status_code=int(result.get("http_status") or 409),
            detail={
                "error": {
                    "code": result.get("error_code") or "CHECKPOINT_STALE",
                    "message": result.get("message")
                    or "This checkpoint is no longer current; refresh the run.",
                },
            },
        )

    loop = await svc.advance(
        run_id, event={"event": "human_checkpoint",
                       "approved": payload.approved,
                       "guidance": payload.guidance,
                       "summary": payload.guidance or
                                  ("checkpoint approved" if payload.approved
                                   else "checkpoint rejected")})
    return {
        "success": True,
        "resumed": True,
        "checkpoint": result.get("checkpoint"),
        "run": loop.get("run") or result.get("run"),
        "loop": loop,
    }


@router.post("/{run_id}/distill")
async def distill_goal_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Distill a completed run's decision log into a playbook DRAFT
    (source=learned) in the existing approval queue (§3.6). 409 when the
    run is too thin or a draft for this process already exists (fingerprint
    dedup)."""
    _require_supervisor(db, current_user)
    svc = _service(current_user, db)
    run = svc.get_run(run_id)
    if not run:
        raise router.not_found_error("GoalRun", run_id)
    if run["status"] not in ("achieved", "failed", "cancelled"):
        raise HTTPException(
            status_code=409,
            detail={"success": False,
                    "error": "Only a finished run can be distilled — "
                            "this one is still "
                            f"{run['status']}"})
    from core.models import GoalObjective
    from core.goals.goal_run_learning import distill_run_to_playbook_draft
    goal = db.query(GoalObjective).filter(
        GoalObjective.id == run["goal_id"]).first()
    draft = distill_run_to_playbook_draft(
        run, tenant_id=resolve_tenant_id(current_user),
        workspace_id=resolve_workspace_id(current_user),
        goal_title=goal.title if goal else "")
    if draft is None:
        raise HTTPException(
            status_code=409,
            detail={"success": False,
                    "error": "Nothing new to distill — the run's decision "
                             "log is too thin, or a draft for this process "
                             "already exists in the approval queue"})
    return {"success": True, "draft": draft}


@router.post("/{run_id}/mode")
async def set_supervision_mode(
    run_id: str,
    payload: ModeBody,
    operation_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_supervisor(db, current_user)
    workspace_id = resolve_workspace_id(current_user)
    result = _set_supervision_mode(
        db,
        actor=current_user,
        workspace_id=workspace_id,
        run_id=run_id,
        mode=payload.supervision_mode,
        operation_id=operation_id,
    )
    _raise_goal_decision(result)
    svc = _service(current_user, db)
    run = svc.get_run(run_id) or result.get("data")
    result_data = result.get("data") or {}
    return {
        "success": True,
        "run": run,
        "verification": result_data.get("verification"),
        "operation_id": result.get("operation_id"),
        "audit_id": result.get("audit_id"),
    }


@router.post("/{run_id}/cancel")
async def cancel_goal_run(
    run_id: str,
    operation_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    svc = _service(current_user, db)
    existing = svc.get_run(run_id)
    if not existing:
        raise router.not_found_error("GoalRun", run_id)
    _require_run_access(db, current_user, existing)
    result = _cancel_goal_run(
        db,
        actor=current_user,
        workspace_id=resolve_workspace_id(current_user),
        run_id=run_id,
        operation_id=operation_id,
    )
    _raise_goal_decision(result)
    run = svc.get_run(run_id) or result.get("data")
    if result.get("status") == "verified" and run is not None:
        try:
            svc._on_terminal(run)
        except Exception:  # noqa: BLE001 — terminal side effects are best effort
            logger.warning("goal run %s: terminal side effects failed", run_id)
    result_data = result.get("data") or {}
    return {
        "success": True,
        "run": run,
        "verification": result_data.get("verification"),
        "operation_id": result.get("operation_id"),
        "audit_id": result.get("audit_id"),
    }


# ----------------------------------------------------------------- events

@router.post("/events")
async def ingest_goal_run_event(
    payload: EventBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Integration inbox for waiting runs (inbound email replies, webhook
    events, human input). Matching runs wake and advance one loop turn.

    Supervisor-gated: an event wakes a run and drives the router (and, in
    shadow/autonomous, the executors) — a member must not be able to inject
    one. Consistent with every other run-mutating route here.
    """
    _require_supervisor(db, current_user)
    event = {"event": payload.event,
             "from": payload.from_email, "subject": payload.subject,
             "summary": payload.summary, "source": payload.source,
             "thread_id": payload.thread_id, **(payload.payload or {})}
    from core.goals.goal_run_events import ingest_event

    @contextmanager
    def _session():
        yield db

    out = await ingest_event(event,
                             workspace_id=resolve_workspace_id(current_user),
                             tenant_id=resolve_tenant_id(current_user),
                             session_factory=_session)
    return {"success": True, **out}


@router.get("/promotion/{agent_id}")
async def promotion_evidence(
    agent_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Advisory training→shadow→autonomous promotion evidence (§3.7B)."""
    _require_supervisor(db, current_user)
    from core.goals.goal_run_learning import evaluate_mode_promotion

    @contextmanager
    def _session():
        yield db

    return evaluate_mode_promotion(
        agent_id,
        workspace_id=resolve_workspace_id(current_user),
        tenant_id=resolve_tenant_id(current_user),
        session_factory=_session)
