
import asyncio
import copy
import datetime
import json
from datetime import timezone
import logging
from typing import Any, Dict, List, Optional
import uuid
from advanced_workflow_orchestrator import AdvancedWorkflowOrchestrator
from fastapi import BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import JSON as SAJSON, and_, exists, func, or_, select, update
from sqlalchemy.orm import Session

from core.agent_access import (
    agent_reader_condition as _agent_reader_condition,
    agent_reader_scope as _reader_scope,
    execution_reader_condition as _execution_reader_condition,
)
from core.agent_governance_service import AgentGovernanceService
from core.agent_decision_write_service import (
    admit_agent_run as _admit_agent_run,
    create_agent as _create_agent_decision,
    delete_agent as _delete_agent_decision,
    promote_agent as _promote_agent_decision,
    replace_agent as _replace_agent_decision,
    stop_agent as _stop_agent_decision,
    update_agent as _update_agent_decision,
)
from core.auth import get_current_user, User
from core.agent_world_model import WorldModelService  # compatibility injection surface
from core.base_routes import BaseAPIRouter
from core.database import SessionLocal, get_db, get_db_session
from core.enterprise_security import AuditEvent, EventType, SecurityLevel, enterprise_security
from core.governance_tier import canonical_governance_tier
from core.intervention_service import intervention_service
from core.models import (
    AgentExecution,
    AgentFeedback,
    AgentJob,
    AgentJobStatus,
    AgentRegistry,
    AgentStatus,
    AuditLog,
    HITLAction,
    HITLActionStatus,
    NEW_AGENT_CONFIDENCE,
    User,
    UserRole,
    UserStatus,
)
from core.notification_manager import notification_manager
from core.personal_scope import (
    PERSONAL_TENANT_ID,
    PERSONAL_WORKSPACE_ID,
    resolve_tenant_id,
    resolve_workspace_id,
)
from core.rbac_service import Permission, RBACService
from core.security.rbac import require_role
from core.security_dependencies import require_permission
from core.websockets import manager as ws_manager

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/agents", tags=["Agents"])

# --- Data Models ---
class AgentRunRequest(BaseModel):
    agent_id: Optional[str] = None
    parameters: Dict[str, Any] = Field(default_factory=dict)
    # Owner-set absolute deadline (ISO-8601). Optional and additive: a run
    # without it keeps the exact legacy no-deadline behavior.
    deadline: Optional[str] = None

class AgentUpdateRequest(BaseModel):
    agent_id: Optional[str] = None
    name: Optional[str] = Field(None, min_length=1, max_length=100, description="Agent name")
    description: Optional[str] = None
    # P2: per-agent zero-trust tool scoping. Empty/['*'] = unrestricted (default).
    capabilities: Optional[List[str]] = None
    # USER-TUNABLE PROMOTION FLOOR (2026-09-23): minimum episodes before the
    # next promotion is considered. Null = use the per-level default.
    promotion_episode_floor: Optional[int] = Field(None, ge=1, description="Minimum episodes before next promotion (null = per-level default)")

    @field_validator('name')
    @classmethod
    def validate_name_not_whitespace(cls, v: Optional[str]) -> Optional[str]:
        """Reject whitespace-only names (mirrors the line-841 AgentUpdateRequest)."""
        if v is not None:
            if not v or not v.strip():
                raise ValueError('cannot be empty or whitespace-only')
            return v.strip()
        return v

class AgentInfo(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    status: str # idle, running, failed, success
    last_run: Optional[str] = None
    category: Optional[str] = None

# --- Registry (Mock for MVP, real app would scan or register classes) ---
class AgentFeedbackRequest(BaseModel):
    user_correction: str
    input_context: Optional[str] = None
    original_output: str

class HITLApprovalRequest(BaseModel):
    decision: str # approved | rejected
    feedback: Optional[str] = None
    # Supervisor MODIFIES the action before approving: the agent resumes with
    # these params instead of its original ones (e.g. rewrite the draft
    # email, retarget the recipient). Applied only on approve.
    modified_params: Optional[Dict[str, Any]] = None

# --- Endpoints ---

def _safe_decision_observation(
    result: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Project only established, public-safe outcome fields for error responses.

    Service envelopes may carry structured data for several operations. A 503
    must preserve the known stop observation without dumping raw job
    parameters, configuration, schedules, exception text or credentials.
    """
    data = result.get("data")
    if not isinstance(data, dict):
        return None
    safe: Dict[str, Any] = {}
    agent_id = data.get("agent_id")
    if isinstance(agent_id, str) and agent_id.strip():
        safe["agent_id"] = agent_id
    cancelled_tasks = data.get("cancelled_tasks")
    if type(cancelled_tasks) is int and cancelled_tasks >= 0:
        safe["cancelled_tasks"] = cancelled_tasks
    return safe or None


def _raise_agent_decision(result: Dict[str, Any]) -> None:
    """Map the verified agent-decision envelope to a safe HTTP error."""
    from fastapi.encoders import jsonable_encoder

    status_value = str(result.get("status") or "")
    if status_value == "unresolved":
        raise HTTPException(
            status_code=409,
            detail={
                "success": False,
                "error": {
                    "code": "QUALIFICATION_REQUIRED",
                    "message": result.get("error")
                    or "Capability qualification is unresolved.",
                },
                "assessment": jsonable_encoder(result.get("assessment")),
                "verification": result.get("verification"),
            },
        )
    if status_value == "refused":
        raise HTTPException(
            status_code=int(result.get("http_status") or 403),
            detail={
                "success": False,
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
                "success": False,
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
                "success": False,
                "error": {
                    "code": result.get("error_code")
                    or "AGENT_TRANSACTION_ROLLED_BACK",
                    "message": result.get("error")
                    or "The agent decision did not apply.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
            },
        )
    if status_value == "state_unavailable":
        raise HTTPException(
            status_code=int(result.get("http_status") or 503),
            detail={
                "success": False,
                "error": {
                    "code": result.get("error_code")
                    or "AGENT_TASK_STATE_UNAVAILABLE",
                    "message": result.get("error")
                    or "The agent task state is unavailable.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "target_id": result.get("target_id"),
            },
        )
    if status_value in ("committed_unverified", "effect_unknown"):
        code = (
            "AGENT_EFFECT_UNKNOWN"
            if status_value == "effect_unknown"
            else "AGENT_COMMITTED_UNVERIFIED")
        detail = {
            "success": False,
            "error": {
                "code": code,
                "message": result.get("message")
                or "The agent decision outcome is uncertain.",
            },
            "verification": result.get("verification"),
            "operation_id": result.get("operation_id"),
            "audit_id": result.get("audit_id"),
            "target_id": result.get("target_id"),
        }
        observation = _safe_decision_observation(result)
        if observation is not None:
            detail["data"] = observation
        raise HTTPException(status_code=503, detail=detail)


def _authoritative_reader(
    db: Session,
    current_user: User,
) -> User:
    """Return the active User row for a read, re-read from the database.

    Token age must not preserve a role, workspace or active flag that has
    since changed. The caller's body is never consulted: only the persisted
    User row is authority for the read scope.
    """
    actor_id = str(getattr(current_user, "id", "") or "")
    if not actor_id:
        raise router.unauthorized_error("Authentication required")
    try:
        actor = (
            db.query(User)
            .filter(User.id == actor_id)
            .populate_existing()
            .first()
        )
    except Exception as exc:  # noqa: BLE001 — unreadable authority fails closed
        logger.warning(
            "Agent read authority unavailable: stage=actor error_class=%s",
            type(exc).__name__)
        raise router.error_response(
            error_code="AGENT_READ_AUTHORITY_UNAVAILABLE",
            message="Agent data is temporarily unavailable; retry.",
            status_code=503,
        ) from exc

    if actor is None:
        raise router.unauthorized_error("Authentication required")
    if (
        str(getattr(actor, "status", "") or "") != UserStatus.ACTIVE.value
        or getattr(actor, "is_active", None) is False
    ):
        raise router.permission_denied_error("read agent data", "Agent")
    if not RBACService.check_permission(actor, Permission.AGENT_VIEW):
        raise router.permission_denied_error("read agent data", "Agent")
    return actor


def _scoped_agent(
    db: Session,
    actor: User,
    agent_id: str,
) -> Optional[AgentRegistry]:
    """Load one AgentRegistry row inside the actor's read scope."""
    return (
        db.query(AgentRegistry)
        .filter(
            AgentRegistry.id == str(agent_id),
            _agent_reader_condition(_reader_scope(actor)),
        )
        .populate_existing()
        .first()
    )


def _scoped_last_run_times(db: Session, scope: Dict[str, Any], agent_condition):
    """Use frozen execution scope for the last-run summary."""
    return dict(
        db.query(AgentExecution.agent_id, func.max(AgentExecution.started_at))
        .filter(agent_condition, _execution_reader_condition(scope))
        .group_by(AgentExecution.agent_id)
        .all()
    )


@router.get("/history")
async def get_agent_execution_history(
    limit: int = Query(50, ge=1, le=100, description="Max results (capped at 100)"),
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get recent agent execution history (for the Agents page history panel)."""
    try:
        actor = _authoritative_reader(db, current_user)
        executions = db.query(AgentExecution).filter(
            _execution_reader_condition(_reader_scope(actor))
        ).order_by(
            AgentExecution.started_at.desc()
        ).limit(limit).all()
        return [
            {
                "id": str(e.id),
                "agent_id": e.agent_id,
                "status": e.status,
                "started_at": e.started_at.isoformat() if e.started_at else None,
                "completed_at": e.completed_at.isoformat() if e.completed_at else None,
                "duration_seconds": e.duration_seconds,
                "result_summary": (e.result_summary or "")[:200],
                "error_message": (e.error_message or "")[:200],
                "triggered_by": e.triggered_by,
            }
            for e in executions
        ]
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — unavailable is not empty
        logger.error(
            "Agent history read unavailable: stage=query error_class=%s",
            type(exc).__name__)
        raise router.error_response(
            error_code="AGENT_HISTORY_UNAVAILABLE",
            message="Agent history is temporarily unavailable; retry.",
            status_code=503,
        ) from exc


@router.get("/")
async def list_agents(
    category: Optional[str] = None,
    assignable_only: bool = Query(
        False,
        description=(
            "Opt-in roster filter: intersect the reader scope with the exact "
            "workspace and tenant required by assignment start."
        ),
    ),
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all available Computer Use Agents from Registry"""
    # W45 (Agent Control Center crash): the endpoint previously had NO error
    # handling — any DB hiccup (schema drift, missing table, permission-layer
    # failure) surfaced as a raw 500 with an empty body, which the frontend
    # rendered as the useless "Failed to load agents: Internal Server Error".
    # Catch, log the real cause server-side, and return a structured error so
    # the page can show what actually went wrong.
    try:
        actor = _authoritative_reader(db, current_user)
        scope = _reader_scope(actor)
        query = db.query(AgentRegistry).filter(_agent_reader_condition(scope))
        if assignable_only:
            # Assignment start admits an employee agent only when its
            # workspace and tenant exactly equal the actor's effective values
            # (NULL/empty fall back to "default"). Intersect that check with
            # the existing reader scope; never widen either predicate.
            workspace_id = actor.workspace_id or "default"
            tenant_id = actor.tenant_id or "default"
            query = query.filter(
                AgentRegistry.workspace_id == workspace_id,
                AgentRegistry.tenant_id == tenant_id,
            )
        if category:
            query = query.filter(AgentRegistry.category == category)
        agents_db = query.with_entities(
            AgentRegistry.id,
            AgentRegistry.name,
            AgentRegistry.description,
            AgentRegistry.status,
            AgentRegistry.category,
        ).all()

        visible_ids = query.with_entities(AgentRegistry.id).statement
        last_runs = _scoped_last_run_times(
            db, scope, AgentExecution.agent_id.in_(visible_ids))

        agents_list = [
            AgentInfo(
                id=a.id,
                name=a.name,
                description=a.description,
                status=a.status,
                last_run=last_runs[a.id].isoformat() if last_runs.get(a.id) else None,
                category=a.category
            ) for a in agents_db
        ]

        return router.success_response(
            data=agents_list,
            message=f"Retrieved {len(agents_list)} agents"
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — keep internals out of the reply
        logger.error(
            "Failed to list agents: stage=list error_class=%s",
            type(exc).__name__)
        raise router.error_response(
            error_code="AGENT_LIST_FAILED",
            message="Failed to load agents; retry.",
            status_code=500,
        ) from exc

# --- Endpoints ---


@router.get("/{agent_id}")
async def get_agent(
    agent_id: str,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get a specific agent by ID"""
    actor = _authoritative_reader(db, current_user)
    agent = _scoped_agent(db, actor, agent_id)
    if not agent:
        raise router.not_found_error("Agent", agent_id)

    latest_run = _scoped_last_run_times(
        db, _reader_scope(actor), AgentExecution.agent_id == agent_id).get(agent_id)

    return router.success_response(
        data={
            "id": agent.id,
            "name": agent.name,
            "description": agent.description,
            "category": agent.category,
            "status": agent.status,
            "confidence_score": agent.confidence_score,
            "module_path": agent.module_path,
            "class_name": agent.class_name,
            "configuration": _safe_configuration_view(agent),
            "schedule_config": agent.schedule_config,
            "version": agent.version,
            "last_run": latest_run.isoformat() if latest_run else None
        },
        message="Agent retrieved successfully"
    )


def _safe_configuration_view(agent: AgentRegistry) -> dict:
    """
    Buyer-safe configuration view. Marketplace-managed agents store only a
    reference (template_id/version/capabilities/tunables) — never publisher
    prompts or memory.
    """
    config = agent.configuration or {}
    if config.get("marketplace_managed"):
        return {
            "marketplace_managed": True,
            "template_id": config.get("template_id"),
            "managed_version": config.get("managed_version"),
            "capabilities": config.get("capabilities", []),
            "tunables": config.get("tunables", {}),
        }
    return config


@router.get("/{agent_id}/status")
async def get_agent_status(
    agent_id: str,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get the current status of an agent"""
    actor = _authoritative_reader(db, current_user)
    agent = _scoped_agent(db, actor, agent_id)
    if not agent:
        raise router.not_found_error("Agent", agent_id)

    # Check for running tasks (BUG-050: get_active_tasks never existed; the
    # real sync method is get_agent_tasks. The old call raised AttributeError
    # which was silently swallowed, defeating the running-task guard.)
    from core.agent_task_registry import agent_task_registry
    try:
        running_tasks = agent_task_registry.get_agent_tasks(agent_id)
    except Exception:
        running_tasks = []

    return router.success_response(
        data={
            "agent_id": agent.id,
            "name": agent.name,
            "status": agent.status,
            "confidence_score": agent.confidence_score,
            "is_running": len(running_tasks) > 0,
            "active_tasks": len(running_tasks)
        },
        message="Agent status retrieved successfully"
    )


# P3.1 — graduation progress surface. Drives the tier badge + progress bar on
# AgentCard and the dashboard. Returns the agent's current tier, raw episode
# count, intervention count, and the next-tier threshold so the UI can render
# "8/10 episodes to INTERN" without re-implementing the criteria.
@router.get("/{agent_id}/graduation-progress")
async def get_agent_graduation_progress(
    agent_id: str,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get tier + episode progress for an agent."""
    actor = _authoritative_reader(db, current_user)
    agent = _scoped_agent(db, actor, agent_id)
    if not agent:
        raise router.not_found_error("Agent", agent_id)

    # Pull the canonical thresholds. Importing locally keeps the route file
    # import-cost low and avoids potential circular-import pitfalls.
    try:
        from core.agent_graduation_service import AgentGraduationService
        criteria = AgentGraduationService.CRITERIA
    except Exception:
        criteria = {}

    # Order of tiers from lowest to highest. The criteria dict only contains
    # INTERN/SUPERVISED/AUTONOMOUS (STUDENT has no minimum because it's the
    # starting tier); we synthesize the STUDENT entry.
    tier_order = ["student", "intern", "supervised", "autonomous"]
    current_tier = (agent.status or "student").lower()
    if current_tier not in tier_order:
        current_tier = "student"
    current_idx = tier_order.index(current_tier)

    next_tier = tier_order[current_idx + 1] if current_idx < len(tier_order) - 1 else None
    next_tier_upper = next_tier.upper() if next_tier else None
    episodes_to_next = None
    next_threshold = None
    # Real episode count (R82): count successful episodes so the UI progress
    # bar reflects actual progress, not the bare threshold. The old
    # placeholder claimed "X episodes to next tier" regardless of progress —
    # the AgentCard badge and dashboard bar both render this live.
    episode_count = 0
    try:
        from core.models import AgentEpisode
        raw_count = (
            db.query(AgentEpisode)
            .filter(
                AgentEpisode.agent_id == agent_id,
                AgentEpisode.outcome == "success",
            )
            .count()
        )
        if isinstance(raw_count, int) and raw_count >= 0:
            episode_count = raw_count
    except Exception:
        episode_count = 0

    if next_tier_upper and next_tier_upper in criteria:
        next_threshold = criteria[next_tier_upper].get("min_episodes")
        if isinstance(next_threshold, int):
            episodes_to_next = max(0, next_threshold - episode_count)

    return router.success_response(
        data={
            "agent_id": agent.id,
            "current_tier": current_tier,
            "next_tier": next_tier,
            "next_threshold_episodes": next_threshold,
            "episodes_to_next": episodes_to_next,
            "episode_count": episode_count,
            "criteria": criteria,
        },
        message="Graduation progress retrieved successfully"
    )


@router.delete("/{agent_id}")
async def delete_agent(
    agent_id: str,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_MANAGE)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete an agent and every dependent row in the caller's scope.

    The verified decision binds current authority and exact prior material,
    performs the existing dynamic dependent-row cleanup and demo tombstone in
    one transaction, and writes one AuditLog receipt. A foreign tenant or
    workspace target resolves as not found; stale material refuses without
    deleting anything.
    """
    result = _delete_agent_decision(
        db,
        actor=current_user,
        agent_id=agent_id,
        operation_id=operation_id,
    )
    _raise_agent_decision(result)
    data = result.get("data") or {}
    if result.get("status") in ("verified", "already_applied"):
        message = (
            f"Agent {data.get('agent_name') or agent_id} "
            "deleted successfully")
    else:
        message = result.get("message") or "Agent deleted successfully"
    return router.success_response(data=data, message=message)




@router.post("/{agent_id}/run")
async def run_agent(
    agent_id: str,
    run_req: AgentRunRequest,
    background_tasks: BackgroundTasks,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Admit and dispatch one agent execution in the caller's scope.

    The verified admission binds current authority, exact agent material and a
    durable AgentJob/receipt before dispatch. The existing execution task is
    dispatched only after that transaction commits; tests stub the execution.
    """
    result = _admit_agent_run(
        db,
        actor=current_user,
        agent_id=agent_id,
        parameters=run_req.parameters,
        operation_id=operation_id,
        deadline=run_req.deadline,
    )
    _raise_agent_decision(result)
    data = result.get("data") or {}
    if result.get("status") == "already_applied":
        # A replay/continued read must expose the existing durable outcome
        # (including any peer-terminal state) and must not dispatch again.
        replay_job_id = data.get("job_id")
        if replay_job_id:
            durable = _job_outcome_projection(
                replay_job_id, db.get_bind())
            if durable is not None:
                data = dict(data)
                data.update({
                    "execution_id": durable.get("execution_id"),
                    "job_status": durable["job_status"],
                    "outcome": durable["outcome"],
                    "reason": durable["reason"],
                    "next_action": durable["next_action"],
                    "requires_reconciliation": durable[
                        "requires_reconciliation"],
                })
                if durable.get("wait_receipt") is not None:
                    data["wait_receipt"] = durable["wait_receipt"]
                    if _wait_is_action_approval(durable):
                        data["pending_action_approval"] = True
                if durable["job_status"] in _JOB_WAITING_STATUSES:
                    return JSONResponse(
                        status_code=202,
                        content=router.success_response(
                            data=data,
                            message=_public_waiting_message(
                                durable, label="Agent run"),
                        ),
                    )
        return router.success_response(
            data=data, message="Agent run already admitted")
    job_id = data.get("job_id")
    if not job_id:
        raise HTTPException(
            status_code=503,
            detail={
                "success": False,
                "error": {
                    "code": "AGENT_RUN_JOB_MISSING",
                    "message": "The run was admitted without a job identity.",
                },
                "verification": data.get("verification"),
            },
        )
    prior_status = data.get("prior_status")
    if run_req.parameters.get("sync", False):
        execution = await _dispatch_admitted_run(
            agent_id, run_req.parameters, job_id, prior_status,
            db.get_bind(), actor_id=current_user.id)
        if execution is None:
            # The durable claim refused a second dispatch (or the job is no
            # longer active). Never report a new execution as completed.
            raise HTTPException(
                status_code=409,
                detail={
                    "success": False,
                    "error": {
                        "code": "AGENT_RUN_NOT_DISPATCHED",
                        "message": (
                            "This run was already dispatched or is no longer "
                            "active; refresh the job state instead of "
                            "dispatching it again."),
                    },
                    "data": {
                        "agent_id": agent_id,
                        "job_id": job_id,
                    },
                },
            )
        job_outcome = _job_outcome_projection(job_id, db.get_bind())
        if job_outcome is None:
            raise HTTPException(
                status_code=503,
                detail={
                    "success": False,
                    "error": {
                        "code": "AGENT_EXECUTION_UNCERTAIN",
                        "message": (
                            "The execution finished but its durable job "
                            "state could not be read back. Reconcile the "
                            "original operation; do not retry blindly."),
                    },
                    "data": {
                        "agent_id": agent_id,
                        "job_id": job_id,
                    },
                },
            )
        execution_data = {
            "agent_id": agent_id,
            "job_id": job_id,
            "execution_id": job_outcome.get("execution_id"),
            "job_status": job_outcome["job_status"],
            "outcome": job_outcome["outcome"],
            "reason": job_outcome["reason"],
            "next_action": job_outcome["next_action"],
            "requires_reconciliation": job_outcome[
                "requires_reconciliation"],
            "verification": data.get("verification"),
        }
        if job_outcome["job_status"] in _JOB_WAITING_STATUSES:
            # A durable wait is neither success nor failure. The same task
            # retains its question/receipt and resumes through the existing
            # continuation owner when authorized input arrives.
            execution_data["wait_receipt"] = job_outcome.get(
                "wait_receipt")
            if _wait_is_action_approval(job_outcome):
                execution_data["pending_action_approval"] = True
            return JSONResponse(
                status_code=202,
                content=router.success_response(
                    data=execution_data,
                    message=_public_waiting_message(job_outcome),
                ),
            )
        if job_outcome["job_status"] == AgentJobStatus.SUCCESS.value:
            execution_data["result"] = _public_execution_result(execution)
            return router.success_response(
                data=execution_data,
                message="Agent execution completed",
            )
        detail = {
            "success": False,
            "error": {
                "code": (
                    "AGENT_EXECUTION_UNCERTAIN"
                    if job_outcome["requires_reconciliation"]
                    else "AGENT_EXECUTION_NOT_SUCCESSFUL"),
                "message": _public_outcome_message(job_outcome),
            },
            "data": execution_data,
        }
        return _execution_error_response(
            status_code=(
                503 if job_outcome["requires_reconciliation"] else 409),
            code=detail["error"]["code"],
            message=detail["error"]["message"],
            data=execution_data,
        )
    background_tasks.add_task(
        _dispatch_admitted_run, agent_id, run_req.parameters, job_id,
        prior_status, db.get_bind(), actor_id=current_user.id)
    return router.success_response(
        data={
            "agent_id": agent_id,
            "job_id": job_id,
            "verification": data.get("verification"),
        },
        message="Agent execution started",
    )




@router.patch("/{agent_id}")
async def update_agent(
    agent_id: str,
    update_data: AgentUpdateRequest,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_MANAGE)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update agent details in the caller's tenant/workspace scope."""
    result = _update_agent_decision(
        db,
        actor=current_user,
        agent_id=agent_id,
        changes=update_data.model_dump(exclude_none=True),
        operation_id=operation_id,
    )
    _raise_agent_decision(result)
    return router.success_response(
        data=result.get("data"),
        message=(
            result.get("message")
            if result.get("status") == "no_change"
            else "Agent updated successfully"),
    )

@router.get("/{agent_id}/feedback/operations/{operation_id}")
async def recover_agent_feedback(
    agent_id: str, operation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Read the original feedback outcome; never resubmit uncertain work."""
    from core.agent_decision_write_service import recover_feedback_decision
    result = recover_feedback_decision(db, actor=current_user, agent_id=agent_id,
                                       operation_id=operation_id)
    _raise_agent_decision(result)
    return router.success_response(data=result.get("data"),
                                   message="Original feedback operation reconciled")


@router.post("/{agent_id}/feedback")
async def submit_agent_feedback(
    agent_id: str,
    feedback: AgentFeedbackRequest,
    operation_id: Optional[str] = None,
    expected_actor_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_RUN)), # Members can submit feedback
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Submit feedback/corrections for an agent"""
    service = AgentGovernanceService(db)
    result = await service.submit_feedback(
        agent_id=agent_id,
        user_id=user.id,
        original_output=feedback.original_output,
        user_correction=feedback.user_correction,
        input_context=feedback.input_context,
        operation_id=operation_id,
        expected_actor_id=expected_actor_id,
    )
    return router.success_response(
        data={
            "feedback_id": result.id,
            "adjudication": result.status,
            "reasoning": result.ai_reasoning,
            **getattr(result, "decision_verification", {}),
        },
        message="Feedback submitted successfully"
    )

@router.post("/{agent_id}/promote")
async def promote_agent(
    agent_id: str,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_MANAGE)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Promote agent to Autonomous mode in the caller's tenant/workspace scope.

    Manual promotion skips the episode-readiness calculation. The shared
    capability qualification policy still governs the transition.
    """
    result = _promote_agent_decision(
        db,
        actor=current_user,
        agent_id=agent_id,
        operation_id=operation_id,
    )
    _raise_agent_decision(result)
    data = result.get("data") or {}
    return router.success_response(
        data=data,
        message=(
            result.get("message")
            if result.get("status") == "no_change"
            else f"Agent {agent_id} promoted to autonomous successfully"),
    )

@router.get("/approvals/pending", response_model=List[Dict[str, Any]])
async def list_pending_approvals(
    limit: int = 100,
    user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List actions waiting for human approval.

    SECURITY: the queue is scoped to the CURRENT durable actor's exact
    canonical tenant/workspace (re-read from the DB inside the service), not
    to the optional request object's raw values. NULL/""/"default" is the one
    Personal/default scope, never an unscoped wildcard. Capped at 1000 rows to
    prevent DoS via pending-action flooding.
    """
    # Clamp limit server-side regardless of caller input
    if limit < 1 or limit > 1000:
        limit = 100
    result = intervention_service.get_pending_interventions_for_actor(
        actor_id=current_user.id, db=db, limit=limit)
    if not result.get("success"):
        raise HTTPException(
            status_code=int(result.get("http_status") or 503),
            detail={
                "error": {
                    "code": result.get("error_code")
                    or "PENDING_APPROVALS_UNAVAILABLE",
                    "message": result.get(
                        "message", "Pending approvals unavailable"),
                },
            },
        )
    return [{
        "id": a["id"],
        "agent_id": a["agent_id"],
        "action_type": a["action_type"],
        "params": a["params"],
        "reason": a["reason"],
        "created_at": a.get("created_at"),
        **({"task_job": a["task_job"]} if a.get("task_job") else {}),
    } for a in result.get("pending", [])]

@router.post("/approvals/{action_id}")
async def decide_hitl_action(
    action_id: str,
    req: HITLApprovalRequest,
    user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Approve or Reject a paused agent action.

    SECURITY: uses SELECT ... FOR UPDATE to prevent race condition
    where two concurrent approvals both succeed (double-spend).
    SQLite ignores with_for_update() so this is a no-op there;
    PostgreSQL acquires a row lock for the duration of the transaction.
    """
    # SELECT FOR UPDATE — concurrent approvals block until this commits
    action_query = db.query(HITLAction).filter(HITLAction.id == action_id)
    if current_user.workspace_id:
        action_query = action_query.filter(
            HITLAction.workspace_id == current_user.workspace_id)
    if current_user.tenant_id:
        action_query = action_query.filter(
            HITLAction.tenant_id == current_user.tenant_id)

    # A human checkpoint is a decision AND a wake over the run's exact
    # current wait. Probe its type BEFORE taking the FOR UPDATE lock or
    # writing the row: the shared claim is itself the atomic guard and must
    # not be preceded by this surface's status write (a cancelled/stale
    # request would otherwise leave an approved row with no resume).
    checkpoint_type = action_query.with_entities(
        HITLAction.action_type).limit(1).scalar()
    if checkpoint_type == "goal_run_checkpoint":
        if req.modified_params:
            raise router.error_response(
                "CHECKPOINT_REVIEW_IMMUTABLE",
                "A checkpoint's reviewed scope cannot be rewritten during "
                "approval; refresh the run and decide the current checkpoint.",
                status_code=409,
            )
        from core.hitl_resume import resolve_goal_run_checkpoint

        approved = req.decision.strip().lower() == "approved"
        outcome = await resolve_goal_run_checkpoint(
            action_id,
            approved=approved,
            reviewer_id=str(user.id),
            guidance=req.feedback,
            db=db,
        )
        if not outcome.get("resumed"):
            raise router.error_response(
                str(outcome.get("error_code") or "CHECKPOINT_STALE"),
                outcome.get("message") or (
                    "This checkpoint is no longer current; refresh the run."),
                status_code=int(outcome.get("http_status") or 409),
            )
        decision_status = str(
            (outcome.get("checkpoint") or {}).get("status")
            or (HITLActionStatus.APPROVED.value if approved
                else HITLActionStatus.REJECTED.value))
        await ws_manager.broadcast("workspace:default", {
            "type": "hitl_decision",
            "action_id": action_id,
            "decision": decision_status,
            "resume": outcome,
        })
        return router.success_response(
            data={"decision": decision_status, "action_id": action_id,
                  "resume": outcome},
            message=f"Checkpoint {decision_status} successfully",
        )

    action = action_query.with_for_update().first()
    if not action:
        raise router.not_found_error("HITLAction", action_id)
    from api.approvals_routes import _validate_assignment_approval_payload

    _validate_assignment_approval_payload(action, req.modified_params)

    # A never-autonomous task admission is a human decision for ONE exact
    # task execution. Check the CURRENT reviewer's scope/owner/supervisor and
    # both persisted required_role locations, and refuse any rewrite of the
    # server-owned task/rule binding, BEFORE the row can move. The same
    # authority is fenced again immediately before the status write below.
    task_admission_authority = None
    if str(action.action_type or "") == "never_autonomous_task":
        from core.review_decision_authority import (
            authorize_task_admission_decision,
        )

        check = authorize_task_admission_decision(
            db, action, str(user.id),
            modified_params=req.modified_params)
        if not check.get("ok"):
            raise router.error_response(
                check["error_code"], check["message"],
                status_code=int(check["http_status"]))
        task_admission_authority = check["authority"]

    # Idempotent: already-resolved actions return current state, don't double-apply
    already_resolved = action.status in (
        HITLActionStatus.APPROVED.value,
        HITLActionStatus.REJECTED.value,
        HITLActionStatus.EXPIRED.value,
    )
    if already_resolved:
        _is_info_wait = str(action.action_type or "") in (
            _INFORMATION_WAIT_ACTIONS)
        _is_qualification = (
            str(action.action_type or "") == "agent_qualification_review")
        from core.autonomy_policy import NEVER_TASK_ADMISSION_ACTION
        _is_task_admission = action.action_type == NEVER_TASK_ADMISSION_ACTION
        if _is_info_wait or _is_qualification or _is_task_admission:
            if _is_info_wait and (
                action.status == HITLActionStatus.APPROVED.value
                and action.user_feedback is not None
                and req.feedback is not None
                and str(action.user_feedback).strip()
                != str(req.feedback).strip()
            ):
                raise router.error_response(
                    "INFORMATION_ANSWER_CONFLICT",
                    "A different answer was already accepted for this wait.",
                    status_code=409,
                )
            # Idempotent replay: resume only if the SAME job is still waiting
            # for this exact receipt. A completed/cancelled job is untouched.
            resume = {"handled": True, "resumed": False,
                      "reason": "already_decided"}
            if action.status == HITLActionStatus.APPROVED.value:
                try:
                    from core.hitl_resume import resume_after_hitl_decision

                    review_guidance = (
                        req.feedback
                        if req.feedback is not None
                        else action.user_feedback)
                    resume = await resume_after_hitl_decision(
                        action_id,
                        approved=True,
                        reviewer_id=str(user.id),
                        guidance=review_guidance,
                        bind=db.get_bind(),
                        wait_for_task_completion=False,
                    )
                except Exception as resume_err:  # noqa: BLE001
                    logger.exception(
                        "HITL %s replay resume failed: %s",
                        action_id, resume_err)
                    resume = {"handled": True, "resumed": False,
                              "error": str(resume_err)}
            return router.success_response(
                data={
                    "decision": action.status,
                    "action_id": action_id,
                    "already_resolved": True,
                    "resume": resume,
                },
                message=f"Action {action_id} already resolved as {action.status}",
            )
        return router.success_response(
            data={"decision": action.status, "action_id": action_id, "already_resolved": True},
            message=f"Action {action_id} already resolved as {action.status}"
        )

    # Validate the exact reviewed goal decision BEFORE this route mutates the
    # HITL row. A stale approval must not mark a newer decision's row (or its
    # own row) approved without executing the reviewed material.
    from core.hitl_resume import preflight_hitl_decision

    preflight = preflight_hitl_decision(
        action_id, req.modified_params, action=action, db=db)
    if not preflight.get("valid", True):
        reason = preflight.get("reason") or "stale_decision_review"
        raise router.error_response(
            "DECISION_REVIEW_REQUIRED" if reason == "decision_review_required"
            else "STALE_DECISION_REVIEW",
            preflight.get("message") or (
                "Refresh the run and review the current pending decision "
                "before approving it."),
            details={
                "reason": reason,
                "current_decision_id": preflight.get("current_decision_id"),
            },
            status_code=409,
        )

    # An owner-set absolute deadline is terminal. Expire before writing any
    # approval/rejection so a late decision cannot resurrect the wait, and an
    # already-EXPIRED row is never overwritten as approved.
    from core.information_wait import (
        expire_information_wait_if_due,
        is_information_wait_action,
    )

    from core.autonomy_policy import NEVER_TASK_ADMISSION_ACTION
    from core.agent_task_admission_resume import expire_task_admission_if_due

    if is_information_wait_action(action.action_type) or action.action_type == NEVER_TASK_ADMISSION_ACTION:
        expiry = (expire_information_wait_if_due(action, db_session=db)
            if is_information_wait_action(action.action_type)
            else expire_task_admission_if_due(action, db_session=db))
        if (
            expiry.get("expired")
            or str(action.status or "") == HITLActionStatus.EXPIRED.value
        ):
            raise router.error_response(
                ("TASK_ADMISSION_EXPIRED" if action.action_type == NEVER_TASK_ADMISSION_ACTION
                    else "INFORMATION_WAIT_EXPIRED"),
                "The owner-set deadline for this job passed. No decision "
                "was applied; review the deadline or start a new authorized "
                "run.",
                details={
                    "deadline": expiry.get("deadline"),
                    "action_id": action_id,
                },
                status_code=409,
            )

    if task_admission_authority is not None:
        from core.review_decision_authority import (
            claim_task_admission_reviewer,
        )

        if not claim_task_admission_reviewer(db, task_admission_authority):
            db.rollback()
            raise router.error_response(
                "AUTHORITY_CHANGED",
                "Reviewer authority changed; refresh and retry.",
                status_code=409,
            )

        # The decision itself is a second, independent claim: the row must
        # still be pending AND its immutable execution/task/owner/rule/
        # profile binding must equal the one this reviewer's authority was
        # checked against. A peer rejection/approval or binding rewrite
        # committed after the load makes the UPDATE miss, so one decision
        # wins and this stale one answers 409 without touching the row.
        from core.review_decision_authority import (
            claim_task_admission_decision,
        )

        decision_status = (
            HITLActionStatus.APPROVED.value
            if req.decision.lower() == "approved"
            else HITLActionStatus.REJECTED.value)
        if not claim_task_admission_decision(
                db, action, status=decision_status,
                reviewer_id=str(user.id),
                user_feedback=req.feedback):
            db.rollback()
            raise router.error_response(
                "TASK_ADMISSION_DECISION_CONFLICT",
                "This task admission was decided or its reviewed task "
                "binding changed; refresh and retry.",
                status_code=409,
            )
        db.commit()
        db.refresh(action)
    else:
        # Both mounted approval surfaces (this legacy handler and
        # InterventionService) share ONE atomic decision claim. The reviewer's
        # CURRENT active role/scope/required_role is resolved from a fresh
        # read, fenced in this transaction, and the status/effective params/
        # reviewer/history are committed only if the row is STILL pending and
        # still the exact reviewed row. A peer decision or a role/scope/payload
        # change after the load gets an honest 409 instead of overwriting the
        # winner. This surface keeps its historical MERGE semantics for
        # modified_params; the alias/service surface keeps REPLACE.
        from core.intervention_service import (
            claim_pending_decision,
            resolve_decision_reviewer,
        )

        authority = resolve_decision_reviewer(db, action, str(user.id))
        if not authority.get("ok"):
            raise router.error_response(
                authority["error_code"], authority["message"],
                status_code=int(authority["http_status"]))

        from core.goal_run_decision_service import claim_fresh_reviewer

        if not claim_fresh_reviewer(db, authority["authority"]):
            db.rollback()
            raise router.error_response(
                "AUTHORITY_CHANGED",
                "Reviewer authority changed; refresh and retry.",
                status_code=409,
            )

        approved = req.decision.lower() == "approved"
        claim_kwargs: Dict[str, Any] = {
            "status": (
                HITLActionStatus.APPROVED.value if approved
                else HITLActionStatus.REJECTED.value),
            "reviewer_id": str(user.id),
            "user_feedback": req.feedback,
            "reason": req.feedback,
            "record_history": approved,
        }
        if approved and req.modified_params:
            # Supervisor modification: the resumed action runs with the merged
            # params instead of the agent's originals (real-world training
            # loop: edit, approve, and the agent learns from the diff).
            try:
                merged = dict(action.params or {})
                merged.update(req.modified_params)
                claim_kwargs["effective_params"] = merged
            except Exception as params_err:
                logger.warning(
                    f"HITL modified_params merge failed, keeping originals: "
                    f"{params_err}")

        if not claim_pending_decision(db, action, **claim_kwargs):
            conflict = db.info.pop("decision_conflict", None)
            db.rollback()
            if (
                isinstance(conflict, dict)
                and conflict.get("error_code")
                and conflict.get("message")
            ):
                raise router.error_response(
                    conflict["error_code"],
                    conflict["message"],
                    status_code=409,
                    details=conflict.get("details"),
                )
            raise router.error_response(
                "DECISION_CONFLICT",
                "This approval was already decided, or its reviewed "
                "payload/authority changed; refresh and retry.",
                status_code=409,
            )

        db.commit()

    # A decision is not the end of the journey: goal runs and workflows are
    # waiting on this row. A task admission acknowledges the winning durable
    # claim/registered owner, not model completion; other consumers retain
    # their existing semantics. Never hold a browser decision open for work
    # that can continue for days.
    resume: Dict[str, Any] = {"handled": False}
    try:
        from core.hitl_resume import resume_after_hitl_decision

        resume = await resume_after_hitl_decision(
            action_id,
            approved=req.decision.lower() == "approved",
            reviewer_id=str(user.id),
            guidance=req.feedback,
            bind=db.get_bind(),
            wait_for_task_completion=False,
        )
    except Exception as resume_err:  # noqa: BLE001 — decision already committed
        logger.exception("HITL %s decided but resume bridge failed: %s", action_id, resume_err)
        resume = {"handled": True, "resumed": False, "error": str(resume_err)}

    # An information answer that cannot resume (late after cancellation, or a
    # stale/foreign job binding) is not a successful decision outcome.
    if (
        req.decision.lower() == "approved"
        and str(action.action_type or "") in _INFORMATION_WAIT_ACTIONS
        and not resume.get("resumed")
    ):
        _snapshot = (
            action.context_snapshot
            if isinstance(action.context_snapshot, dict) else {})
        _job_id = str(_snapshot.get("job_id") or "")
        _current = (
            _job_outcome_projection(_job_id, db.get_bind())
            if _job_id else None)
        if (
            _current is None
            or _current["job_status"] != AgentJobStatus.SUCCESS.value
        ):
            raise router.error_response(
                "INFORMATION_WAIT_NOT_RESUMED",
                "The information wait could not resume its original job "
                "(it was cancelled, superseded, or is no longer waiting).",
                details={"resume": resume},
                status_code=409,
            )

    # Broadcast update to UI via WebSocket
    await ws_manager.broadcast("workspace:default", {
        "type": "hitl_decision",
        "action_id": action_id,
        "decision": action.status,
        "resume": resume,
    })
    
    return router.success_response(
        data={"decision": action.status, "action_id": action_id, "resume": resume},
        message=f"Action {action_id} {action.status} successfully"
    )

async def execute_agent_task(
    agent_id: str,
    params: Dict[str, Any],
    execution_context: Optional[Dict[str, Any]] = None,
):
    """Background task to run the agent logic.

    ``execution_context`` is the server-owned admission namespace. When it
    carries a durable ``job_id`` the wrapper is an admitted run: the actual
    workspace/tenant/actor/job/execution identity comes from the admission
    record and the ``AgentRegistry`` row, never from the request body. The
    business parameters remain available under their own keys.
    """
    trusted = dict(execution_context or {})
    admitted = bool(trusted.get("job_id"))
    # Use context manager for background task
    with get_db_session() as db:
        result = None
        agent = None
        try:
            agent = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).first()
            if not agent:
                logger.error(f"Agent {agent_id} not found in background task")
                return

            if admitted:
                # A Canvas can change after the dispatcher captures its
                # namespace. Re-check bound jobs at the worker boundary too,
                # including direct/continued calls through this shared worker.
                bound_job = db.get(AgentJob, str(trusted['job_id']), populate_existing=True)
                try:
                    bound_payload = json.loads(bound_job.result_summary or '{}') if bound_job else {}
                except (TypeError, ValueError):
                    bound_payload = {}
                if not isinstance(bound_payload, dict):
                    bound_payload = {}
                bound_receipt = _admission_receipt_metadata(db.get_bind(),
                    job_id=str(trusted['job_id']), agent_id=agent_id,
                    actor_id=trusted.get('actor_id'),
                    operation_id=str(bound_payload.get('operation_id') or ''), db=db)
                has_resource = (bound_payload.get('resource_binding') is not None
                    or ((bound_receipt or {}).get('extra') or {}).get('resource_binding_digest') is not None)
                if has_resource:
                    current = _trusted_execution_context(db.get_bind(), agent_id=agent_id,
                        job_id=str(trusted['job_id']), actor_id=trusted.get('actor_id'),
                        execution_id=str(trusted.get('execution_id') or ''), db=db)
                    if current is None or current.get('_governance_tier_error'):
                        return {'status': 'blocked', 'terminal_authority_denial': True,
                            'reason': 'admitted_resource_changed'}

            logger.info(f"Starting agent {agent.name} (ID: {agent_id})...")

            namespace = _execution_namespace(agent, trusted)
            scoped_params = _scoped_agent_context(params, trusted, agent)
            workspace_id = namespace["workspace_id"]

            # GenericAgent owns scoped memory/learning after task admission.
            # An unused preflight recall here bypassed that gate and doubled
            # retrieval; do not query or write experiences in this wrapper.

            # Dynamic Import
            # Unified Execution Logic using GenericAgent ReAct Loop
            from core.generic_agent import GenericAgent

            result = None
            try:
                # 1. Determine Tools based on Agent ID/Type (Migration compatibility)
                # If the agent is legacy and doesn't have tools configured, we inject them here.
                override_config = {}
                if agent.id == "competitive_intel":
                     override_config["tools"] = ["track_competitor_pricing"]
                     override_config["system_prompt"] = "You are a Competitive Intelligence Agent. Use the 'track_competitor_pricing' tool to gather market data."
                elif agent.id == "inventory_reconcile":
                     override_config["tools"] = ["reconcile_inventory"]
                     override_config["system_prompt"] = "You are an Inventory Manager. Use 'reconcile_inventory' to check for variance."
                elif agent.id == "payroll_guardian":
                     override_config["tools"] = ["reconcile_payroll"]
                     override_config["system_prompt"] = "You are a Payroll Guardian. Use 'reconcile_payroll' to verify accuracy."

                # 2. Instantiate Runtime
                if override_config:
                    if not agent.configuration:
                        agent.configuration = {}
                    # Merge defaults if not present
                    for k, v in override_config.items():
                        if k not in agent.configuration:
                            agent.configuration[k] = v

                # Marketplace managed agents: resolve prompts/tools/guidance
                # from the template manifest (raises if a kill switch tripped).
                from core.marketplace_runtime import (
                    ManagedAgentBlockedError,
                    resolve_managed_agent,
                )

                try:
                    managed_overrides = resolve_managed_agent(db, agent)
                except ManagedAgentBlockedError as blocked:
                    return router.error_response(
                        message=f"This marketplace agent is unavailable: {blocked.reason}",
                        status_code=403,
                    )

                runner = GenericAgent(
                    agent,
                    workspace_id=workspace_id,
                    managed_overrides=managed_overrides,
                )
                # The server namespace includes an authoritative null for
                # personal admissions. Preserve it through runtime attribution
                # instead of retaining the registry row's fallback tenant.
                runner.tenant_id = namespace["tenant_id"]

                # 3. Determine Input
                # ReAct loop needs a natural language instruction.
                task_input = scoped_params.get("task_input") or scoped_params.get("request")

                # If input is missing but we have params, we construct a prompt
                if not task_input:
                    if agent.id == "competitive_intel":
                        task_input = f"Track pricing for {scoped_params.get('product', 'configured products')} against {scoped_params.get('competitors', 'competitors')}."
                    elif agent.id == "inventory_reconcile":
                        task_input = f"Reconcile inventory for {scoped_params.get('skus', 'all SKUs')}."
                    elif agent.id == "payroll_guardian":
                        task_input = f"Reconcile payroll for period {scoped_params.get('period', 'current')}."
                    else:
                         task_input = f"Execute task with params: {scoped_params}"

                # GenericAgent's instruction protocol is text. Preserve JSON
                # business input as JSON text instead of passing an object to
                # string-only execution/logging code. Original request types
                # remain bound by the admitted parameters digest.
                if not isinstance(task_input, str):
                    task_input = json.dumps(task_input, ensure_ascii=False,
                                            sort_keys=True, allow_nan=False)

                if admitted:
                    frozen_input = trusted.get('_task_admission_input')
                    if '_task_admission_input' in trusted:
                        task_input = frozen_input
                    if not _remember_admitted_task_input(
                        db.get_bind(), trusted.get('job_id'), trusted.get('execution_id'), task_input):
                        return {'status': 'blocked', 'reason': 'task_material_unavailable'}

                # 4. Execute ReAct Loop with step streaming
                logger.info("Executing ReAct loop: agent=%s input_characters=%s",
                    agent_id, len(task_input))

                async def streaming_callback(step_record):
                    await _broadcast_agent_step(
                        agent_id, step_record, namespace)

                preflight_refused = False
                if admitted:
                    from core.governance_tier import admitted_action_boundary
                    verifier = _admitted_action_verifier(db.get_bind(), trusted, agent_id)
                    if verifier(db) is None:
                        preflight_refused = True
                        result_obj = {'status': 'blocked',
                            'terminal_authority_denial': True,
                            'reason': 'admitted_authority_changed'}
                    else:
                        # Store access is supplied by this verified worker, never body context.
                        runner._coordination_bind = db.get_bind()
                        with admitted_action_boundary(agent_id=agent_id,
                                workspace_id=namespace.get('workspace_id'),
                                tenant_id=namespace.get('tenant_id'), verify=verifier,
                                coordination_phase=namespace.get('_trusted_coordination_phase')):
                            result_obj = await runner.execute(task_input, context=scoped_params,
                                step_callback=streaming_callback)
                else:
                    result_obj = await runner.execute(task_input, context=scoped_params, step_callback=streaming_callback)

                # 5. Process Result
                result = result_obj
                outcome = _execution_outcome(
                    result,
                    bind=db.get_bind(),
                    agent_id=agent_id,
                    namespace=namespace,
                    actor_id=trusted.get("actor_id"),
                )

                # --- [NEW] External Bridge Response Routing ---
                source_platform = scoped_params.get("source_platform")
                recipient_id = (
                    scoped_params.get("recipient_id")
                    or scoped_params.get("channel_id"))

                if source_platform and recipient_id and not preflight_refused:
                    try:
                        from core.agent_integration_gateway import (
                            ActionType,
                            agent_integration_gateway,
                        )
                        if outcome["job_status"] == AgentJobStatus.SUCCESS.value:
                            final_output = (
                                result.get("final_output")
                                or result.get("output")
                                if isinstance(result, dict)
                                else str(result))
                            content = (
                                f"✅ *{agent.name}* finished task:\n{final_output}"
                                if final_output else None)
                        else:
                            content = (
                                f"⚠️ *{agent.name}* did not complete the task. "
                                f"{_public_outcome_message(outcome)}")

                        if content:
                            logger.info(f"Routing async agent result back to {source_platform}")
                            routing_params = {
                                "recipient_id": recipient_id,
                                "channel": scoped_params.get("channel_id") or recipient_id,
                                "content": content,
                                "thread_ts": scoped_params.get("thread_ts")
                            }

                            # Phase 105: Include original sender for Agent-to-Agent loopback
                            if source_platform == "agent":
                                routing_params["sender_agent_id"] = scoped_params.get("agent_id") or scoped_params.get("sender_id")

                            await agent_integration_gateway.execute_action(
                                ActionType.SEND_MESSAGE,
                                source_platform,
                                routing_params
                            )
                    except Exception as route_err:
                        logger.error(f"Failed to route async agent result back to {source_platform}: {route_err}")

                # 6. Record Experience happens inside GenericAgent.execute() now.

                # Direct (non-admitted) callers have no dispatch wrapper to
                # emit the terminal event. Admitted runs leave the conditional
                # terminal job write + event to _dispatch_admitted_run so a
                # peer cancellation can never be followed by a stale success.
                if not admitted:
                    await _broadcast_agent_outcome(
                        agent_id, outcome, namespace, result)

            except Exception as e:
                logger.error("Agent logic failed: agent=%s error_class=%s",
                    agent_id, type(e).__name__)
                raise

        except Exception as e:
            logger.error("Agent execution wrapper failed: agent=%s error_class=%s",
                agent_id, type(e).__name__)

            # Safe stage/type diagnostics retain observability without raw
            # provider text, private task material or SQL parameters.
            try:
                await notification_manager.send_urgent_notification(
                    message="An agent execution failed. Review the agent run before retrying.",
                    workspace_id=(
                        locals().get("namespace", {}).get("workspace_id")
                        or "default"),
                    channel="slack"
                )
            except Exception as notice_error:
                logger.warning("Agent failure notice unavailable: agent=%s error_class=%s",
                    agent_id, type(notice_error).__name__)

            if admitted:
                # The unexpected failure may have happened after a transport
                # or effect. Absence of a returned result is not proof of none.
                return {"status": "uncertain", "requires_reconciliation": True,
                    "execution_id": trusted.get("execution_id"),
                    "error_class": type(e).__name__}
            if not admitted:
                await _broadcast_agent_outcome(
                    agent_id,
                    _execution_outcome({"status": "failed"}),
                    _execution_namespace(agent, trusted),
                )

        return result


_JOB_ACTIVE_STATUSES = (
    AgentJobStatus.PENDING.value,
    AgentJobStatus.RUNNING.value,
)

_RESULT_SUCCESS_STATUSES = frozenset(
    {"success", "objective_satisfied", "completed"})
_RESULT_CANCELLED_STATUSES = frozenset(
    {"cancelled", "canceled", "stopped"})
_RESULT_WAIT_STATUSES = frozenset({
    "waiting", "awaiting_information", "awaiting_input",
    "awaiting_approval", "paused", "pending",
})
_JOB_WAITING_STATUSES = frozenset({
    "waiting", "awaiting_information", "awaiting_input",
    "awaiting_approval",
})
_RESULT_RECONCILIATION_STATUSES = frozenset({"uncertain"})
from core.information_wait import (  # noqa: E402 — shared wait vocabulary
    INFORMATION_WAIT_ACTION_TYPES as _INFORMATION_WAIT_ACTIONS,
    WAITING_SINCE_FIELD as _WAITING_SINCE_FIELD,
    canonical_deadline,
    deadline_passed as _deadline_passed,
    waiting_age_seconds as _waiting_age_seconds,
)


def _wait_receipt_is_action_approval(wait_receipt: Any) -> bool:
    """Whether the receipt itself is a verified non-information approval."""
    if not isinstance(wait_receipt, dict):
        return False
    if wait_receipt.get("verified") is not True:
        return False
    kind = str(wait_receipt.get("kind") or "")
    action_type = str(wait_receipt.get("action_type") or "")
    if (
        kind == "information_request"
        or action_type in _INFORMATION_WAIT_ACTIONS
    ):
        return False
    return kind == "hitl_review" or bool(action_type)


def _wait_is_action_approval(outcome: Any) -> bool:
    """Classify an action-approval wait from the explicit producer outcome.

    Approval waiting requires BOTH the producer's explicit
    ``awaiting_approval`` outcome AND a verified non-information HITL receipt.
    A legacy raw ``waiting`` status (even with a review receipt) keeps the
    established information-wait continuation instead of being relabelled as
    an approval.
    """
    if not isinstance(outcome, dict):
        return False
    if _safe_outcome_token(outcome.get("outcome"), default="") != (
            "awaiting_approval"):
        return False
    return _wait_receipt_is_action_approval(outcome.get("wait_receipt"))


def _wait_receipt_next_action(
    wait_receipt: Any, *, outcome: Any = None,
) -> str:
    """Name the exact continuation for the durable wait kind."""
    return (
        "await_approval"
        if _wait_is_action_approval({
            "outcome": outcome,
            "wait_receipt": wait_receipt,
        })
        else "await_information"
    )


def _public_waiting_message(
    outcome: Dict[str, Any], *, label: str = "Agent execution",
) -> str:
    """Public message for a durable wait, preserving its exact kind."""
    if _wait_is_action_approval(outcome):
        return f"{label} is waiting for action approval"
    return f"{label} is waiting for required information"


# Namespace keys the admission owns. Business parameters keep every other
# key, but these can never be supplied (or overridden) by the request body.
_TRUSTED_CONTEXT_KEYS = (
    "workspace_id",
    "tenant_id",
    "user_id",
    "actor_id",
    "job_id",
    "execution_id",
    "run_id",
    "operation_id",
    "operation_slot",
    "intent_id",
    "authorization_id",
    # Execution relationship/provenance fields are also server-owned: a body
    # cannot attach this run to another chat session/proposal/goal or claim a
    # different trigger origin.
    "session_id",
    "proposal_id",
    "goal_id",
    "trigger",
    # Governance maturity/provenance are server-owned. A request body cannot
    # raise the sandbox tier, relabel where a run came from, or bind the BPE
    # namespace. Dispatch rebuilds these from the durable admission.
    "tier",
    "tier_at_issuance",
    "governance_tier",
    "governance_tier_source",
    "_trusted_governance_tier",
    "provenance",
    "canvas_provenance",
    "_bpe_principal_scope",
    # Missing-information continuation material is also server-owned. The
    # same reservation strips it from initial business parameters and their
    # durable replay snapshot; actual resume loads it from trusted rows.
    "information_answer",
    "answered_wait",
    "resume_history",
    "resume_steps",
    "information_wait_resume",
    "information_source",
    "reviewer_id",
    # The canonical owner-set deadline is re-derived from the durable job
    # payload for each dispatch; a request body can neither supply nor
    # override it.
    "_trusted_job_deadline",
    "_task_admission_input",
    "_trusted_coordination_phase",
)


def _safe_outcome_token(value: Any, default: str = "unknown") -> str:
    """Bound an outcome/status token to a safe public code."""
    token = str(value or "").strip().lower().replace(" ", "_")
    if not token or len(token) > 64:
        return default
    if not all(ch.isalnum() or ch in "_-" for ch in token):
        return default
    return token


def _verified_hitl_wait(
    result: Any,
    *,
    bind,
    agent_id: str,
    namespace: Dict[str, Any],
    actor_id: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Resolve a returned wait reference to an existing pending review row.

    A returned label/dict is not proof. Only an existing ``HITLAction`` in
    pending/pending_2fa state, bound to this agent and the frozen
    workspace/tenant (and to the actor when the row names one), is a durable
    wait. Invented/foreign/settled references resolve to ``None``.
    """
    if bind is None:
        return None
    candidates = []
    nested = result.get("wait_receipt")
    if isinstance(nested, dict):
        for key in ("hitl_action_id", "action_id", "id"):
            value = nested.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                candidates.append(str(value).strip())
    for key in (
        "hitl_action_id", "approval_action_id", "pending_action_id",
    ):
        value = result.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            candidates.append(str(value).strip())
    if not candidates:
        return None

    workspace = str(namespace.get("workspace_id") or "default")
    tenant = namespace.get("tenant_id")
    seen = set()
    for action_id in candidates:
        if action_id in seen:
            continue
        seen.add(action_id)
        row = _safe_get(bind, HITLAction, action_id)
        if row is None:
            continue
        if str(getattr(row, "status", "") or "") not in {
            HITLActionStatus.PENDING.value,
            HITLActionStatus.PENDING_2FA.value,
        }:
            continue
        if str(getattr(row, "agent_id", "") or "") != str(agent_id):
            continue
        row_workspace = getattr(row, "workspace_id", None)
        if row_workspace is None or str(row_workspace) != workspace:
            continue
        row_tenant = getattr(row, "tenant_id", None)
        if (None if row_tenant is None else str(row_tenant)) != tenant:
            continue
        row_user = getattr(row, "user_id", None)
        if actor_id is not None:
            if row_user is None or str(row_user) != str(actor_id):
                continue
        # A new admitted task needs the complete server-owned task/execution
        # binding from the existing producer's snapshot. Business action
        # params are never wait authority: they may legitimately target a
        # different business run/entity. Legacy rows stay readable/listable
        # but cannot certify this task's wait.
        snapshot = getattr(row, "context_snapshot", None)
        if not isinstance(snapshot, dict):
            continue
        material_job = snapshot.get("job_id")
        material_execution = (
            snapshot.get("execution_id") or snapshot.get("run_id"))
        expected_job = namespace.get("job_id")
        expected_execution = namespace.get("execution_id")
        if not material_job or not material_execution:
            continue
        if not expected_job or not expected_execution:
            continue
        if str(material_job) != str(expected_job):
            continue
        if str(material_execution) != str(expected_execution):
            continue
        snapshot_workspace = snapshot.get("workspace_id")
        if (
            snapshot_workspace is not None
            and str(snapshot_workspace) != workspace
        ):
            continue
        snapshot_tenant = snapshot.get("tenant_id")
        if (
            snapshot_tenant is not None
            and str(snapshot_tenant) != tenant
        ):
            continue
        snapshot_actor = (
            snapshot.get("actor_id") or snapshot.get("user_id"))
        if (
            snapshot_actor is not None
            and actor_id is not None
            and str(snapshot_actor) != str(actor_id)
        ):
            continue
        snapshot_agent = snapshot.get("agent_id")
        if (
            snapshot_agent is not None
            and str(snapshot_agent) != str(agent_id)
        ):
            continue
        _action_type = str(getattr(row, "action_type", "") or "")
        _receipt = {
            "hitl_action_id": str(row.id),
            "kind": "hitl_review",
            "status": str(row.status),
            "action_type": _safe_outcome_token(
                _action_type, default="review"),
            "required_role": _safe_outcome_token(
                getattr(row, "required_role", ""), default=""),
            "verified": True,
        }
        # A missing-information wait is NOT an effect approval.  Keep it
        # distinguishable so an approval review cannot be relabelled as a
        # fact wait (and vice versa).
        if _action_type in _INFORMATION_WAIT_ACTIONS:
            _params = getattr(row, "params", None)
            _params = _params if isinstance(_params, dict) else {}
            _snapshot = snapshot
            _receipt.update({
                "kind": "information_request",
                "question": str(
                    _snapshot.get("question")
                    or _params.get("question") or "")[:400] or None,
                "missing_fact": (
                    str(_params.get("missing_fact") or "")[:200] or None),
                "correlation_id": str(
                    _snapshot.get("correlation_id")
                    or _params.get("correlation_id") or "")[:120] or None,
                "channel": str(
                    _snapshot.get("channel")
                    or _params.get("channel") or "")[:200] or None,
                "subject": dict(
                    _snapshot.get("subject")
                    if isinstance(_snapshot.get("subject"), dict)
                    else (_params.get("subject")
                          if isinstance(_params.get("subject"), dict)
                          else {})),
            })
        return _receipt
    return None


def _execution_outcome(
    result: Any,
    *,
    bind=None,
    agent_id: Optional[str] = None,
    namespace: Optional[Dict[str, Any]] = None,
    actor_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Map an execution result to a truthful durable job outcome.

    Result-object presence is not business success. Only an explicit
    supported success status completes the job; uncertain, failed, blocked,
    cancelled, waiting, empty, invalid and contradictory outcomes are
    preserved as a failed aggregate with their exact reason and next action.
    """

    def failed(outcome, reason, next_action, *, requires=False):
        return {
            "job_status": AgentJobStatus.FAILED.value,
            "outcome": outcome,
            "reason": reason,
            "next_action": next_action,
            "requires_reconciliation": bool(requires),
        }

    if not isinstance(result, dict):
        return failed(
            "invalid_result", "execution_result_missing", "review_execution")

    raw = _safe_outcome_token(result.get("status"), default="")
    requires_reconciliation = bool(result.get("requires_reconciliation"))
    contradictory = bool(
        raw in _RESULT_SUCCESS_STATUSES
        and (
            result.get("success") is False
            or _safe_outcome_token(
                result.get("action_result"), default="") in {
                    "failed", "not_applied", "rejected"}))
    if requires_reconciliation or raw in _RESULT_RECONCILIATION_STATUSES:
        return failed(
            raw or "uncertain", "execution_uncertain",
            "reconcile_operation", requires=True)
    # A producer-owned terminal actor/scope denial is a proven no-effect
    # refusal for that operation. Earlier uncertain effects still require
    # reconciliation and must not be hidden by a later authority denial.
    if result.get("terminal_authority_denial") is True:
        return failed(
            "blocked", "execution_authority_denied", "review_authority")
    if raw == "expired":
        trusted_deadline = (
            namespace.get("_trusted_job_deadline")
            if isinstance(namespace, dict) else None)
        deadline_payload = (
            trusted_deadline
            if isinstance(trusted_deadline, dict)
            else {"deadline": trusted_deadline})
        if (
            isinstance(namespace, dict)
            and "_trusted_job_deadline" in namespace
            and _deadline_passed(deadline_payload)
        ):
            return failed(
                "expired", "wait_deadline_exceeded", "review_deadline")
    if contradictory:
        return failed(
            "contradictory", "execution_contradictory",
            "reconcile_operation", requires=True)
    if raw in _RESULT_SUCCESS_STATUSES:
        return {
            "job_status": AgentJobStatus.SUCCESS.value,
            "outcome": raw,
            "reason": "execution_succeeded",
            "next_action": "none",
            "requires_reconciliation": False,
        }
    if not raw:
        return failed(
            "unknown", "execution_result_missing", "review_execution")
    if raw in _RESULT_WAIT_STATUSES:
        receipt = _verified_hitl_wait(
            result,
            bind=bind,
            agent_id=str(agent_id or ""),
            namespace=dict(namespace or {}),
            actor_id=actor_id,
        )
        if receipt:
            waiting_for = result.get("waiting_for")
            if isinstance(waiting_for, str) and waiting_for.strip():
                receipt["waiting_for"] = waiting_for.strip()[:400]
            return {
                "job_status": "waiting",
                "outcome": raw,
                "reason": "execution_waiting",
                "next_action": _wait_receipt_next_action(
                    receipt, outcome=raw),
                "requires_reconciliation": False,
                "wait_receipt": receipt,
            }
        # A bare model/body waiting string has no verified durable owner. Do
        # not invent a wait or trust an invented/foreign/settled reference.
        return failed(
            raw, "execution_waiting_unbacked", "review_execution")
    if raw in _RESULT_CANCELLED_STATUSES:
        return failed(raw, "execution_cancelled", "none")
    if raw == "blocked":
        return failed(raw, "execution_blocked", "resolve_blocker")
    if raw in {
        "failed", "timeout", "stuck", "max_steps_exceeded",
        "budget_exceeded", "error",
    }:
        return failed(raw, "execution_failed", "review_failure")
    return failed(raw, "execution_not_successful", "review_failure")


def _public_outcome_message(outcome: Dict[str, Any]) -> str:
    """Safe, original-action-preserving public explanation."""
    reason = str(outcome.get("reason") or "")
    if reason == "execution_uncertain":
        return (
            "The agent run outcome is uncertain. Reconcile the original "
            "operation before retrying; do not repeat it blindly.")
    if reason == "execution_contradictory":
        return (
            "The agent run returned contradictory success information. "
            "Reconcile the original operation before retrying.")
    if reason == "execution_cancelled":
        return "The agent run was cancelled. No retry was started."
    if reason == "execution_waiting":
        if _wait_is_action_approval(outcome):
            return (
                "The agent run is waiting for human action approval; the "
                "same task continues only if the approval is accepted.")
        return (
            "The agent run is waiting for required information; the same "
            "task continues when the authorized input arrives.")
    if reason == "execution_waiting_unbacked":
        return (
            "The agent reported waiting without a durable wait record. "
            "Review the execution before retrying.")
    if reason == "execution_blocked":
        return (
            "The agent run is blocked by a missing prerequisite. Resolve "
            "it before retrying.")
    if reason == "execution_authority_denied":
        return (
            "The run stopped because the admitted actor or workspace "
            "authority is no longer valid. The refused operation applied no "
            "effect. Review earlier results and refresh authority before "
            "retrying.")
    if reason == "execution_result_missing":
        return (
            "The agent run did not report a usable outcome. Review the "
            "execution before retrying.")
    return "The agent run failed. Review the execution before retrying."


def _execution_namespace(
    agent: Optional[AgentRegistry],
    trusted: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Resolve the server-owned namespace for a run.

    The admitted namespace wins; the agent row is the fallback for direct
    callers. Request-body values are never consulted here.
    """
    trusted = dict(trusted or {})
    agent_workspace = (
        None if agent is None else getattr(agent, "workspace_id", None))
    agent_tenant = (
        None if agent is None else getattr(agent, "tenant_id", None))
    workspace = trusted.get("workspace_id") or agent_workspace or "default"
    # Explicit null is frozen admission material, not a missing hint.
    tenant = trusted["tenant_id"] if "tenant_id" in trusted else agent_tenant
    namespace = dict(trusted)
    namespace["workspace_id"] = str(workspace)
    namespace["tenant_id"] = None if tenant is None else str(tenant)
    return namespace


def _scoped_agent_context(
    params: Optional[Dict[str, Any]],
    trusted: Optional[Dict[str, Any]],
    agent: Optional[AgentRegistry],
) -> Dict[str, Any]:
    """Business params plus the frozen server namespace.

    Without an admission context the legacy direct-call behavior is kept.
    With one, every namespace key is overwritten (including with ``None``),
    so a forged body value cannot become execution/authority scope.
    """
    context = dict(params or {})
    if not trusted:
        context.pop("_trusted_job_deadline", None)
        context.pop("_trusted_coordination_phase", None)
        return context
    namespace = _execution_namespace(agent, trusted)
    for key in _TRUSTED_CONTEXT_KEYS:
        context[key] = namespace.get(key)
    return context


def _ws_channels(namespace: Dict[str, Any]) -> List[str]:
    """Channels for a run event.

    The real workspace channel carries the scoped event. The admitted
    actor's existing authenticated ``user:{id}`` channel is included so the
    ordinary UI still receives its own updates without spraying private
    output onto the shared ``workspace:default`` channel. Only an actually
    default/unscoped principal stays on the default workspace channel.
    """
    workspace = str(namespace.get("workspace_id") or "default")
    channels = [f"workspace:{workspace}"]
    actor = str(
        namespace.get("actor_id") or namespace.get("user_id") or "")
    if actor:
        channels.append(f"user:{actor}")
    return channels


def _safe_ws_payload(namespace: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    for key in (
        "job_id", "execution_id", "workspace_id", "tenant_id",
    ):
        value = namespace.get(key)
        if value:
            payload[key] = str(value)
    return payload


async def _broadcast_agent_step(
    agent_id: str,
    step_record: Any,
    namespace: Dict[str, Any],
) -> None:
    payload = {
        "type": "agent_step_update",
        "agent_id": agent_id,
        "step": step_record,
    }
    payload.update(_safe_ws_payload(namespace))
    for channel in _ws_channels(namespace):
        try:
            await ws_manager.broadcast(channel, payload)
        except Exception as exc:  # noqa: BLE001 — UI delivery must not kill a run
            logger.warning(
                "Agent step broadcast failed: agent=%s channel=%s "
                "error_class=%s", agent_id, channel, type(exc).__name__)


async def _broadcast_agent_outcome(
    agent_id: str,
    outcome: Dict[str, Any],
    namespace: Dict[str, Any],
    result: Any = None,
) -> None:
    """Emit the truthful terminal event for a run (no raw internals)."""
    payload = {
        "type": "agent_status_change",
        "agent_id": agent_id,
        "status": outcome["job_status"],
        "job_status": outcome["job_status"],
        "outcome": outcome["outcome"],
        "reason": outcome["reason"],
        "next_action": outcome["next_action"],
        "requires_reconciliation": bool(
            outcome.get("requires_reconciliation")),
    }
    payload.update(_safe_ws_payload(namespace))
    if outcome["job_status"] == AgentJobStatus.SUCCESS.value:
        output = None
        if isinstance(result, dict):
            output = result.get("output")
            if output is None:
                output = result.get("final_output")
        if output is not None:
            payload["result"] = {
                "status": "success",
                "output": str(output)[:20000],
            }
    elif outcome["job_status"] in _JOB_WAITING_STATUSES:
        if outcome.get("wait_receipt"):
            payload["wait_receipt"] = outcome["wait_receipt"]
        payload["message"] = _public_outcome_message(outcome)
    else:
        payload["error"] = _public_outcome_message(outcome)

    for channel in _ws_channels(namespace):
        try:
            await ws_manager.broadcast(channel, payload)
        except Exception as exc:  # noqa: BLE001 — UI delivery must not kill a run
            logger.warning(
                "Agent outcome broadcast failed: agent=%s channel=%s "
                "error_class=%s", agent_id, channel, type(exc).__name__)


def _execution_error_response(
    status_code: int,
    *,
    code: str,
    message: str,
    data: Dict[str, Any],
) -> JSONResponse:
    """Truthful non-success execution envelope (top-level data preserved)."""
    return JSONResponse(
        status_code=status_code,
        content={
            "success": False,
            "error": {"code": code, "message": message},
            "data": data,
        },
    )


def _public_execution_result(result: Any) -> Any:
    """Whitelist the sync run result for public output.

    Internal scores, audit reports and raw uncertainty payloads stay on the
    server; the user-facing output, trace steps and reconciliation flag are
    preserved.
    """
    if not isinstance(result, dict):
        return result
    public: Dict[str, Any] = {}
    for key in (
        "output", "final_output", "status", "requires_reconciliation",
        "timestamp",
    ):
        if key in result:
            public[key] = result[key]
    if isinstance(result.get("steps"), list):
        public["steps"] = result["steps"]
    return public


def _safe_get(bind, model, primary_key):
    """Read one row without letting a missing/unreadable table kill dispatch."""
    session = Session(bind=bind)
    try:
        return session.get(model, primary_key)
    except Exception:  # noqa: BLE001 — lookup failure is handled by callers
        return None
    finally:
        session.close()


def _admission_receipt_metadata(
    bind,
    *,
    job_id: str,
    agent_id: str,
    actor_id: Optional[str],
    operation_id: str,
    db=None,
) -> Optional[Dict[str, Any]]:
    """Authenticate the original admission receipt for this job.

    The current AgentRegistry/actor arg alone is not authority for another
    admitted run: the durable audit receipt must name the same operation,
    agent, job and (when supplied) admission actor.
    """
    if not operation_id:
        # Legacy/probe jobs predate the receipt payload; the route always
        # supplies one. Admission authority is still enforced upstream.
        return {}
    receipt = (db.get(AuditLog, operation_id, populate_existing=True)
        if db is not None else _safe_get(bind, AuditLog, operation_id))
    if receipt is None or getattr(receipt, "success", None) is not True:
        return None
    try:
        metadata = json.loads(getattr(receipt, "metadata_json", "") or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(metadata, dict):
        return None
    if str(metadata.get("action") or "") != "agent_run_admitted":
        return None
    if str(metadata.get("target_id") or "") != str(agent_id):
        return None
    extra = metadata.get("extra") or {}
    if not isinstance(extra, dict):
        return None
    if str(extra.get("job_id") or "") != str(job_id):
        return None
    receipt_actor = str(metadata.get("actor_id") or "")
    if str(getattr(receipt, "user_id", "") or "") != receipt_actor:
        return None
    if actor_id is not None and receipt_actor != str(actor_id):
        return None
    # Current admissions bind the exact effective/raw execution scope in the
    # existing keyed result digest. Legacy receipts keep their original digest
    # formula; stripping the new scope cannot turn a new receipt into that one.
    from core.agent_decision_write_service import _run_result_digest, _state_digest, _state_material, REVIEW_SCHEMA
    if metadata.get('schema') == REVIEW_SCHEMA:
        job = db.get(AgentJob, job_id, populate_existing=True) if db is not None else _safe_get(bind, AgentJob, job_id)
        try:
            payload = json.loads(job.result_summary or '{}') if job else {}
            if not isinstance(payload, dict):
                return None
            if 'execution_scope' in extra or 'execution_scope' in payload:
                if extra.get('execution_scope') != payload.get('execution_scope'):
                    return None
                if (any(extra.get(key) != payload.get(key) for key in (
                        'governance_tier', 'governance_tier_source', 'prior_status'))
                        or metadata.get('prior_status') != payload.get('prior_status')):
                    return None
            else:
                # Legacy maturity was committed inside the exact prior-agent
                # digest. Reconstruct that proof, never trust matching editable
                # strings merely because both rows say autonomous.
                agent = db.get(AgentRegistry, agent_id, populate_existing=True) if db is not None else _safe_get(bind, AgentRegistry, agent_id)
                if (agent is None or metadata.get('prior_digest') != _state_digest(
                        _state_material(agent, status=metadata.get('prior_status')))):
                    return None
            if metadata.get('result_digest') != _run_result_digest(agent_id=agent_id,
                    job_id=job_id, prior_digest=metadata.get('prior_digest'), payload=payload,
                    actor_id=receipt_actor, operation_id=operation_id):
                return None
        except (TypeError, ValueError, AttributeError):
            return None
    return metadata


def _remember_admitted_task_input(bind, job_id, execution_id, task_input):
    """Keep the exact server-computed input, including legacy fallback text.

    Review previews and execution summaries are truncated; neither may become
    the input of a cold continuation. Preserve the first value only, under the
    existing owned job/execution claim, without changing business parameters.
    """
    with Session(bind=bind) as session:
        job = session.get(AgentJob, str(job_id))
        if job is None or str(job.status) != AgentJobStatus.RUNNING.value:
            return False
        try:
            payload = json.loads(job.result_summary or '{}')
        except (TypeError, ValueError):
            return False
        if not isinstance(payload, dict) or str(payload.get('dispatch_execution_id') or '') != str(execution_id):
            return False
        if 'task_input_material' in payload:
            return True
        summary = job.result_summary
        payload['task_input_material'] = json.loads(json.dumps(task_input))
        changed = session.execute(update(AgentJob).where(
            AgentJob.id == str(job_id), AgentJob.status == AgentJobStatus.RUNNING.value,
            AgentJob.result_summary == summary).values(result_summary=json.dumps(payload, sort_keys=True)))
        session.commit()
        return changed.rowcount == 1


def _admitted_parameters_match(
    bind,
    *,
    job_id: str,
    parameters: Dict[str, Any],
    db=None,
) -> bool:
    """The dispatch material must match the admitted parameters digest.

    The active job row alone is not authority for newly changed body
    parameters; compare against the digest frozen at admission.
    """
    job = (db.get(AgentJob, job_id, populate_existing=True)
        if db is not None else _safe_get(bind, AgentJob, job_id))
    if job is None:
        return False
    try:
        payload = json.loads(job.result_summary or "{}")
    except (TypeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    expected = str(payload.get("parameters_digest") or "")
    if not expected:
        return True
    from core.agent_decision_write_service import (
        _canonical as _admission_canonical,
        _fingerprint as _admission_fingerprint,
    )

    actual = _admission_fingerprint(
        "agent-run-parameters", _admission_canonical(dict(parameters or {})))
    return actual == expected


def _admitted_governance_tier(
    payload: Dict[str, Any],
    receipt: Dict[str, Any],
    *,
    current_status: Any,
    current_enabled: bool,
) -> tuple[Optional[str], str, Optional[str]]:
    """Reconcile the durable admission's governance maturity.

    New admissions persist ``governance_tier`` in BOTH the job material and
    the admission receipt.  Old jobs have no such key; their receipt's
    existing canonical ``prior_status`` is trustworthy, and a canonical
    current row is the only remaining fallback.  Runtime labels
    (``running``/``idle``/``success``) never become a maturity tier.

    Returns ``(tier, source, error)``.  ``error`` is a truthful refusal code;
    a missing tier with no error is an explicit restricted legacy ceiling.
    """
    payload = payload if isinstance(payload, dict) else {}
    receipt = receipt if isinstance(receipt, dict) else {}
    extra = receipt.get("extra") if isinstance(
        receipt.get("extra"), dict) else {}
    receipt_prior = canonical_governance_tier(receipt.get("prior_status"))
    current = canonical_governance_tier(current_status)

    if "governance_tier" in payload:
        raw_job_tier = payload.get("governance_tier")
        job_tier = canonical_governance_tier(raw_job_tier)
        job_source = str(payload.get("governance_tier_source") or "")
        job_prior = canonical_governance_tier(payload.get("prior_status"))
        if raw_job_tier is not None and job_tier is None:
            return None, "", "governance_tier_unverified"
        if job_tier is None:
            # Explicit new admission under the restricted legacy ceiling.
            if job_source != "legacy_unverified" or job_prior is not None:
                return None, "", "governance_tier_unverified"
            if "governance_tier" in extra:
                if (
                    extra.get("governance_tier") is not None
                    or str(extra.get("governance_tier_source") or "")
                    != job_source
                ):
                    return None, "", "governance_tier_unverified"
            elif receipt and receipt_prior is not None:
                return None, "", "governance_tier_unverified"
            return None, "legacy_unverified", None

        if job_source not in (
            "admission", "legacy_receipt", "legacy_current",
        ):
            return None, "", "governance_tier_unverified"
        if job_prior is not None and job_prior != job_tier:
            return None, "", "governance_tier_unverified"
        if not receipt:
            # A canonical job tier with no admission receipt is not verified.
            return None, "", "governance_tier_unverified"
        if "governance_tier" in extra:
            if canonical_governance_tier(extra.get("governance_tier")) != job_tier:
                return None, "", "governance_tier_unverified"
            receipt_source = str(extra.get("governance_tier_source") or "")
            if receipt_source and receipt_source != job_source:
                return None, "", "governance_tier_unverified"
        elif receipt_prior is not None:
            if receipt_prior != job_tier:
                return None, "", "governance_tier_unverified"
        else:
            return None, "", "governance_tier_unverified"
        return job_tier, job_source, None

    # Legacy job material: no governed tier was persisted. Reconcile only an
    # existing receipt/current canonical maturity; never infer from runtime.
    if receipt_prior is not None:
        return receipt_prior, "legacy_receipt", None
    if current is not None and current_enabled:
        return current, "legacy_current", None
    return None, "legacy_unverified", None


def _admitted_execution_scope(agent, actor, job, receipt):
    """Project frozen scope without dispatch-phase resource validation."""
    namespace = _execution_namespace(agent, {})
    job_id = job.id
    try:
        payload = json.loads(job.result_summary or '{}')
    except (TypeError, ValueError):
        return None
    extra = receipt.get('extra') or {}
    if not isinstance(payload, dict) or not isinstance(extra, dict):
        return None
    if 'execution_scope' in payload or 'execution_scope' in extra:
        from core.agent_access import admitted_agent_scope
        from core.agent_decision_write_service import _run_result_digest
        if actor is None or agent is None:
            return None
        from types import SimpleNamespace
        frozen = payload.get('execution_scope')
        if (not isinstance(frozen, dict)
                or actor.workspace_id != frozen.get('actor_workspace_id')
                or actor.tenant_id != frozen.get('actor_tenant_id')):
            return None
        # A historical receipt keeps its original namespace when its agent moves.
        # Current dispatch authority is checked separately before reasoning/actions.
        scope = admitted_agent_scope(
            actor_workspace_id=frozen.get('actor_workspace_id'),
            actor_tenant_id=frozen.get('actor_tenant_id'),
            agent=SimpleNamespace(workspace_id=frozen.get('agent_workspace_id'),
                tenant_id=frozen.get('agent_tenant_id')))
        if (frozen != scope or extra.get('execution_scope') != scope
                or job.tenant_id != scope['tenant_id']
                or receipt.get('result_digest') != _run_result_digest(agent_id=agent.id,
                    job_id=job.id, prior_digest=receipt.get('prior_digest'), payload=payload,
                    actor_id=receipt.get('actor_id'), operation_id=receipt.get('operation_id'))):
            return None
        namespace.update(workspace_id=scope['workspace_id'], tenant_id=scope['tenant_id'])
        return namespace
    # Freeze the accepted admission scope; never let a moved agent or a
    # different current owner relabel this already-admitted run.
    resolved_workspace = None
    if receipt:
        receipt_workspace = receipt.get("target_workspace_id")
        if receipt_workspace not in (None, ""):
            resolved_workspace = str(receipt_workspace)
        receipt_tenant = (
            receipt.get("target_tenant_id")
            if receipt.get("target_tenant_id") is not None
            else receipt.get("tenant_id"))
        if receipt_tenant is not None:
            namespace["tenant_id"] = str(receipt_tenant)
        receipt_actor_tenant = (
            None if actor is None else getattr(actor, "tenant_id", None))
        if (
            receipt_actor_tenant is not None
            and receipt.get("tenant_id") is not None
            and str(receipt_actor_tenant) != str(receipt.get("tenant_id"))
        ):
            logger.debug(
                "trusted context refused: receipt actor tenant "
                "mismatch job=%s", job_id)
            return None
    if resolved_workspace is None and agent is not None:
        agent_workspace = getattr(agent, "workspace_id", None)
        if agent_workspace not in (None, ""):
            resolved_workspace = str(agent_workspace)
    if resolved_workspace is None and actor is not None:
        actor_workspace = getattr(actor, "workspace_id", None)
        if actor_workspace is not None:
            resolved_workspace = str(actor_workspace)
    namespace["workspace_id"] = resolved_workspace or "default"
    job_tenant = getattr(job, "tenant_id", None)
    if job_tenant is not None:
        if actor is not None and getattr(actor, "tenant_id", None) is not None:
            if str(actor.tenant_id) != str(job_tenant):
                logger.debug(
                    "trusted context refused: job actor tenant mismatch "
                    "job=%s", job_id)
                return None
        if namespace.get("tenant_id") is None:
            namespace["tenant_id"] = str(job_tenant)
    if namespace.get("tenant_id") is None and actor is not None:
        actor_tenant = getattr(actor, "tenant_id", None)
        namespace["tenant_id"] = (
            None if actor_tenant is None else str(actor_tenant))

    return namespace


def _trusted_execution_context(
    bind,
    *,
    agent_id: str,
    job_id: str,
    actor_id: Optional[str],
    execution_id: str,
    db=None,
) -> Optional[Dict[str, Any]]:
    """Build the frozen run namespace from durable server-owned rows."""
    def get_row(model, identity):
        return (db.get(model, identity, populate_existing=True)
            if db is not None else _safe_get(bind, model, identity))

    job = get_row(AgentJob, job_id)
    if job is None or str(job.agent_id or "") != str(agent_id):
        logger.debug(
            "trusted context refused: job missing/mismatch job=%s", job_id)
        return None
    agent = get_row(AgentRegistry, agent_id)
    actor = get_row(User, actor_id) if actor_id else None
    if actor_id and (
        actor is None
        or not bool(getattr(actor, "is_active", False))
        or str(getattr(actor, "status", "")) != "active"
    ):
        logger.debug(
            "trusted context refused: actor unavailable actor=%s", actor_id)
        return None

    operation_id = ""
    payload: Dict[str, Any] = {}
    try:
        parsed_payload = json.loads(job.result_summary or "{}")
        if isinstance(parsed_payload, dict):
            payload = parsed_payload
            operation_id = str(payload.get("operation_id") or "")
    except (TypeError, ValueError):
        operation_id = ""
    receipt = _admission_receipt_metadata(
        bind,
        job_id=job_id,
        agent_id=agent_id,
        actor_id=actor_id,
        operation_id=operation_id,
        db=db,
    )
    if receipt is None:
        logger.debug(
            "trusted context refused: admission receipt invalid job=%s "
            "operation=%s actor=%s", job_id, operation_id, actor_id)
        return None

    governance_tier, tier_source, tier_error = _admitted_governance_tier(
        payload,
        receipt,
        current_status=(None if agent is None else agent.status),
        current_enabled=bool(
            True if agent is None else getattr(agent, "enabled", True)),
    )
    if tier_error:
        logger.warning(
            "trusted context refused: %s job=%s agent=%s",
            tier_error, job_id, agent_id)
        return {
            "_governance_tier_error": tier_error,
            "job_id": job_id,
            "execution_id": execution_id,
        }

    namespace = _execution_namespace(agent, {
        "job_id": job_id,
        "execution_id": execution_id,
        "run_id": execution_id,
        "actor_id": actor_id,
        "user_id": actor_id,
    })
    # Freeze the verified admission maturity. A legacy job with no canonical
    # receipt/current source carries an explicit restricted marker; the agent
    # runner then applies the student ceiling without inventing an issued tier.
    namespace["governance_tier"] = governance_tier
    namespace["governance_tier_source"] = tier_source
    namespace["_trusted_governance_tier"] = governance_tier
    if governance_tier is not None:
        namespace["tier_at_issuance"] = governance_tier
    else:
        namespace["governance_tier_restricted"] = True
        namespace["governance_tier_next_action"] = "review_agent_maturity"
    scope = _admitted_execution_scope(agent, actor, job, receipt)
    if scope is None:
        return None
    namespace.update(scope)

    # Freezing the admitted namespace is not enough: the original actor must
    # still hold current authority for that exact scope. A moved/deactivated
    # actor or a revoked AGENT_RUN permission refuses before descendants run.
    if actor_id and actor is not None:
        from core.information_wait import actor_authority_reason

        authority_reason = actor_authority_reason(
            actor,
            workspace_id=namespace.get("workspace_id"),
            tenant_id=namespace.get("tenant_id"),
        )
        if authority_reason:
            logger.debug(
                "trusted context refused: current actor authority %s "
                "job=%s actor=%s", authority_reason, job_id, actor_id)
            return None

    namespace["_trusted_coordination_phase"] = None
    binding = payload.get('resource_binding')
    resource_commitment = (receipt.get('extra') or {}).get('resource_binding_digest')
    if binding is not None or resource_commitment is not None:
        from core.agent_decision_write_service import _state_digest
        from core.canvas_run_resource import admitted_canvas_matches
        if binding is None or _state_digest(binding) != resource_commitment:
            return None
        if binding.get("coordination_operation_id"):
            planned = binding.get("coordination_execution_id")
            if (not planned or execution_id != planned
                    or any(payload.get(key) not in (None, planned)
                           for key in ("execution_id", "dispatch_execution_id"))):
                return None
        # Apply the same current-resource check on dispatch and existing wait
        # continuation; a frozen namespace does not preserve Canvas authority.
        with Session(bind=bind) as resource_db:
            if binding.get("coordination_operation_id"):
                from core.canvas_coordination_execution import coordination_binding_matches
                if not coordination_binding_matches(resource_db, binding,
                        agent_id=agent_id, job_id=job_id, actor_id=actor_id):
                    return None
                namespace["_trusted_coordination_phase"] = binding.get("coordination_phase")
            elif not admitted_canvas_matches(resource_db, binding,
                    agent_id=agent_id, job_payload=payload):
                return None

    namespace["operation_id"] = operation_id or None
    namespace["trigger"] = "agent_run_route"
    return namespace


def _admitted_action_verifier(bind, trusted, agent_id):
    """Reconcile this runner's original claim for nested governance consumers.

    This is the same receipt/current actor/resource verifier used by dispatch,
    plus the exact active job/execution claim. A fresh session prevents a caller's
    identity map from certifying authority that another transaction revoked.
    """
    from core.agent_access import scoped_agent_for_scope
    from core.governance_tier import effective_governance_tier

    expected = {key: trusted.get(key) for key in (
        'job_id', 'execution_id', 'actor_id', 'workspace_id', 'tenant_id')}
    original_tier = trusted.get('_trusted_governance_tier') or 'student'
    from core.execution_ownership import current_owner
    local_owner = current_owner()
    with Session(bind=bind) as proof:
        original = proof.get(AgentJob, str(expected['job_id']))
        try:
            original_payload = json.loads(original.result_summary or '{}') if original else {}
            claim = {key: copy.deepcopy(original_payload.get(key)) for key in (
                'dispatch_execution_id', 'dispatch_owner', 'resume_claim', 'execution_scope')}
            active_owner = ((claim.get('resume_claim') or {}).get('claim_owner')
                if claim.get('resume_claim') else claim.get('dispatch_owner'))
            if (not isinstance(active_owner, dict) or any(
                    active_owner.get(key) != local_owner.get(key)
                    for key in ('pid', 'token', 'host'))):
                claim = None
        except (TypeError, ValueError, AttributeError):
            claim = None

    def verify(db):
        if not claim or (db is not None and db.get_bind() is not bind):
            return None
        with Session(bind=bind) as proof:
            job = proof.get(AgentJob, str(expected['job_id']))
            if (job is None or job.agent_id != agent_id
                    or str(job.status) != AgentJobStatus.RUNNING.value):
                return None
            payload = json.loads(job.result_summary or '{}')
            if (not isinstance(payload, dict) or not payload.get('operation_id')
                    or str(payload.get('dispatch_execution_id') or '') != str(expected['execution_id'])
                    or any(payload.get(key) != value for key, value in claim.items())):
                return None
            current = _trusted_execution_context(bind, agent_id=agent_id,
                job_id=str(expected['job_id']), actor_id=expected['actor_id'],
                execution_id=str(expected['execution_id']), db=proof)
            if (not current or current.get('_governance_tier_error')
                    or any(current.get(key) != value for key, value in expected.items())):
                return None
            actor = proof.get(User, expected['actor_id']) if expected['actor_id'] else None
            if actor is None:
                return None
            agent = scoped_agent_for_scope(proof, _reader_scope(actor), agent_id)
            if agent is None or not agent.enabled:
                return None
            scope = claim.get('execution_scope')
            if isinstance(scope, dict) and (
                    agent.workspace_id != scope.get('agent_workspace_id')
                    or agent.tenant_id != scope.get('agent_tenant_id')):
                return None
            execution = proof.get(AgentExecution, str(expected['execution_id']))
            if payload.get('execution_start_recorded') and execution is None:
                return None
            if execution is not None and (
                    execution.agent_id != agent_id
                    or execution.workspace_id != expected['workspace_id']
                    or execution.tenant_id != expected['tenant_id']
                    or str(execution.status) not in ('running', 'pending', 'waiting')):
                return None
            tier, source = effective_governance_tier(current.get('_trusted_governance_tier'),
                agent.status, current_enabled=agent.enabled)
            if source in ('revoked', 'current_unverified'):
                return None
            return effective_governance_tier(original_tier, tier)[0]
    return verify


def _job_outcome_projection(job_id: str, bind) -> Optional[Dict[str, Any]]:
    """Read the durable job's truthful outcome in a fresh session."""
    session = Session(bind=bind)
    try:
        job = session.get(AgentJob, job_id)
        if job is None:
            return None
        status = str(job.status or "")
        try:
            payload = json.loads(job.result_summary or "{}")
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        if status in _JOB_WAITING_STATUSES:
            wait_receipt = payload.get("wait_receipt")
            if not (
                isinstance(wait_receipt, dict)
                and wait_receipt.get("verified") is True
            ):
                projection = _execution_outcome({"status": status})
                projection["job_status"] = AgentJobStatus.FAILED.value
                projection["reason"] = "execution_waiting_unbacked"
                projection["next_action"] = "review_execution"
                projection["requires_reconciliation"] = False
                execution_id = (
                    payload.get("execution_id")
                    or payload.get("dispatch_execution_id"))
                projection["execution_id"] = (
                    None if not execution_id else str(execution_id))
                return projection
            outcome_token = _safe_outcome_token(
                payload.get("outcome"), default="waiting")
            projection = {
                "job_status": status,
                "outcome": outcome_token,
                "reason": "execution_waiting",
                "next_action": _wait_receipt_next_action(
                    wait_receipt, outcome=outcome_token),
                "requires_reconciliation": False,
                "wait_receipt": wait_receipt,
            }
            execution_id = (
                payload.get("execution_id")
                or payload.get("dispatch_execution_id"))
            projection["execution_id"] = (
                None if not execution_id else str(execution_id))
            if payload.get("deadline") is not None:
                projection["deadline"] = str(payload.get("deadline"))
                projection["deadline_passed"] = _deadline_passed(payload)
            if payload.get(_WAITING_SINCE_FIELD) is not None:
                projection["waiting_since"] = str(
                    payload.get(_WAITING_SINCE_FIELD))
                projection["waiting_age_seconds"] = _waiting_age_seconds(
                    payload)
            return projection
        if status in _JOB_ACTIVE_STATUSES:
            # A continued/cold read must preserve the live state, not invent
            # a failed outcome for work that is still in flight.
            projection = {
                "job_status": status,
                "outcome": "in_progress",
                "reason": "execution_in_progress",
                "next_action": "await_completion",
                "requires_reconciliation": False,
            }
            execution_id = (
                payload.get("execution_id")
                or payload.get("dispatch_execution_id"))
            projection["execution_id"] = (
                None if not execution_id else str(execution_id))
            if payload.get("deadline") is not None:
                projection["deadline"] = str(payload.get("deadline"))
                projection["deadline_passed"] = _deadline_passed(payload)
            if payload.get(_WAITING_SINCE_FIELD) is not None:
                projection["waiting_since"] = str(
                    payload.get(_WAITING_SINCE_FIELD))
                projection["waiting_age_seconds"] = _waiting_age_seconds(
                    payload)
            return projection
        projection = _execution_outcome({"status": status})
        projection["job_status"] = status or projection["job_status"]
        outcome = _safe_outcome_token(payload.get("outcome"), default="")
        if outcome:
            projection["outcome"] = outcome
        reason = _safe_outcome_token(payload.get("reason"), default="")
        if reason:
            projection["reason"] = reason
        next_action = _safe_outcome_token(
            payload.get("next_action"), default="")
        if next_action:
            projection["next_action"] = next_action
        if "requires_reconciliation" in payload:
            projection["requires_reconciliation"] = bool(
                payload.get("requires_reconciliation"))
        # Contradictory durable state: never let a status/detail mismatch
        # turn into a success claim. The exact mismatch is preserved.
        if (
            projection["job_status"] == AgentJobStatus.SUCCESS.value
            and outcome and outcome not in _RESULT_SUCCESS_STATUSES
        ):
            projection["job_status"] = AgentJobStatus.FAILED.value
            projection["reason"] = "execution_contradictory"
            projection["next_action"] = "reconcile_operation"
            projection["requires_reconciliation"] = True
        elif (
            projection["job_status"] != AgentJobStatus.SUCCESS.value
            and outcome in _RESULT_SUCCESS_STATUSES
            and not (
                projection["requires_reconciliation"]
                and reason in {
                    "execution_uncertain",
                    "execution_contradictory",
                }
            )
        ):
            projection["outcome"] = "contradictory"
            projection["reason"] = "execution_contradictory"
            projection["next_action"] = "reconcile_operation"
            projection["requires_reconciliation"] = True
        execution_id = (
            payload.get("execution_id")
            or payload.get("dispatch_execution_id"))
        projection["execution_id"] = (
            None if not execution_id else str(execution_id))
        if payload.get("deadline") is not None:
            projection["deadline"] = str(payload.get("deadline"))
            projection["deadline_passed"] = _deadline_passed(payload)
        if payload.get(_WAITING_SINCE_FIELD) is not None:
            projection["waiting_since"] = str(
                payload.get(_WAITING_SINCE_FIELD))
            projection["waiting_age_seconds"] = _waiting_age_seconds(payload)
        return projection
    finally:
        session.close()


def _job_read_scope_allows(user: User, namespace: Dict[str, Any]) -> bool:
    """Current principal must still match the admitted job scope.

    Personal deployments intentionally carry nullable workspace/tenant values;
    a null on either side cannot invent scope, but two concrete values must be
    equal.  The admitted actor is checked separately against the durable
    admission receipt, so this is a compatibility check, not the authority.
    """
    user_workspace = getattr(user, "workspace_id", None)
    job_workspace = namespace.get("workspace_id")
    if (
        user_workspace is not None
        and job_workspace is not None
        and str(user_workspace) != str(job_workspace)
    ):
        return False
    user_tenant = getattr(user, "tenant_id", None)
    job_tenant = namespace.get("tenant_id")
    if (
        user_tenant is not None
        and job_tenant is not None
        and str(user_tenant) != str(job_tenant)
    ):
        return False
    return True


def _has_pending_action_approval(
    *,
    bind,
    job_id: str,
    agent_id: str,
    execution_id: str,
    namespace: Dict[str, Any],
    actor_id: str,
    action_id: Optional[str] = None,
) -> bool:
    """Return whether this job has one verified pending approval.

    Only a durable ``HITLAction`` scoped to the exact job, execution, agent,
    persisted actor and admitted tenant/workspace, in a pending state and not
    an information request, is reported. A waiting job also names its exact
    receipt action, so a different pending row cannot certify this wait. No
    row material is read: the scoped query returns an existence scalar only.
    """
    if not bind or not str(execution_id or "").strip() or not str(
            actor_id or "").strip():
        return False
    workspace = namespace.get("workspace_id")
    if workspace is None:
        return False
    tenant = namespace.get("tenant_id")
    snapshot = HITLAction.context_snapshot
    conditions = [
        HITLAction.status.in_((
            HITLActionStatus.PENDING.value,
            HITLActionStatus.PENDING_2FA.value,
        )),
        HITLAction.agent_id == str(agent_id),
        HITLAction.user_id == str(actor_id),
        HITLAction.workspace_id == str(workspace),
        (
            HITLAction.tenant_id.is_(None)
            if tenant is None
            else HITLAction.tenant_id == str(tenant)
        ),
        HITLAction.action_type.isnot(None),
        HITLAction.action_type != "",
        ~HITLAction.action_type.in_(tuple(_INFORMATION_WAIT_ACTIONS)),
        snapshot["job_id"].as_string() == str(job_id),
        snapshot["execution_id"].as_string() == str(execution_id),
    ]
    if action_id:
        conditions.append(HITLAction.id == str(action_id))
    session = Session(bind=bind)
    try:
        found = (
            session.query(HITLAction.id)
            .filter(*conditions)
            .limit(1)
            .scalar()
        )
    except Exception as exc:  # noqa: BLE001 — read failure is not an approval
        logger.warning(
            "Pending approval read unavailable: stage=query error_class=%s",
            type(exc).__name__)
        return False
    finally:
        session.close()
    return found is not None


def _public_information_wait(
    payload: Dict[str, Any],
    *,
    bind,
    job_id: str,
    agent_id: str,
    execution_id: str,
    namespace: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Project the exact current wait, re-verified against its durable row.

    The job receipt alone is not read authority: the referenced HITLAction must
    still exist, still be an information wait, and still name this same
    job/agent/execution in the same admitted workspace/tenant/actor.  Only the
    question, what it blocks, the opaque correlation and the wait state leave
    the server.  Resume history, claim tokens, raw parameters and the context
    snapshot stay private.
    """
    from core.information_wait import is_information_wait_action

    action_id = _wait_receipt_action_id(payload)
    if not action_id or not execution_id:
        return None
    action = _safe_get(bind, HITLAction, action_id)
    if action is None or not is_information_wait_action(action.action_type):
        return None
    snapshot = getattr(action, "context_snapshot", None)
    snapshot = dict(snapshot) if isinstance(snapshot, dict) else {}
    params = getattr(action, "params", None)
    params = dict(params) if isinstance(params, dict) else {}
    action_execution = str(
        snapshot.get("execution_id") or snapshot.get("run_id") or "")
    if (
        str(snapshot.get("job_id") or "") != str(job_id)
        or str(snapshot.get("agent_id") or "") != str(agent_id)
        or action_execution != str(execution_id)
    ):
        return None
    # The durable wait must also live in the same admitted scope. Nullable
    # personal/legacy values stay compatible; two concrete values must match.
    ns_workspace = namespace.get("workspace_id")
    action_workspace = getattr(action, "workspace_id", None)
    if (
        action_workspace is not None
        and ns_workspace is not None
        and str(action_workspace) != str(ns_workspace)
    ):
        return None
    ns_tenant = namespace.get("tenant_id")
    action_tenant = getattr(action, "tenant_id", None)
    if (
        action_tenant is not None
        and ns_tenant is not None
        and str(action_tenant) != str(ns_tenant)
    ):
        return None
    ns_actor = str(
        namespace.get("actor_id") or namespace.get("user_id") or "")
    action_actor = getattr(action, "user_id", None)
    if (
        action_actor is not None
        and ns_actor
        and str(action_actor) != ns_actor
    ):
        return None
    question = str(
        snapshot.get("question") or params.get("question")
        or getattr(action, "reason", "") or "").strip()
    correlation_id = str(
        snapshot.get("correlation_id") or params.get("correlation_id")
        or "").strip()
    if not question or not correlation_id:
        return None
    subject = snapshot.get("subject")
    if not isinstance(subject, dict):
        subject = params.get("subject")
    subject_label = str(params.get("requested_subject") or "").strip()
    if not subject_label and isinstance(subject, dict):
        subject_label = str(subject.get("label") or "").strip()
    subject_label = subject_label[:200] or None
    status = str(getattr(action, "status", "") or "")
    missing_fact = str(params.get("missing_fact") or "").strip()[:200] or None
    deadline_value = payload.get("deadline")
    waiting_since = payload.get(_WAITING_SINCE_FIELD)
    deadline_due = _deadline_passed(payload)
    return {
        "id": str(action.id),
        "kind": "information_request",
        "status": status,
        "question": question[:400],
        "missing_fact": missing_fact,
        "subject": {"label": subject_label} if subject_label else None,
        "correlation_id": correlation_id[:120],
        # A read is pure: it never expires or mutates. It does expose the
        # owner-set absolute deadline, the current wait age and whether the
        # deadline has already passed so the UI can stop offering an answer.
        "deadline": (
            str(deadline_value) if deadline_value is not None else None),
        "waiting_since": (
            str(waiting_since) if waiting_since is not None else None),
        "waiting_age_seconds": _waiting_age_seconds(payload),
        "deadline_passed": deadline_due,
        "can_answer": (
            status == HITLActionStatus.PENDING.value and not deadline_due),
    }


def _durable_public_result(
    bind,
    execution_id: str,
    *,
    agent_id: str,
    namespace: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Return the durable, public-facing output of a completed execution.

    The admitted job row carries status/outcome truth; the execution row owns
    the public text. Its display summary is not a complete deliverable. It must still belong to
    the same agent and admitted scope.  Internal scores, audit payloads and
    resume material are never projected.
    """
    from core.models import AgentExecution

    if not execution_id:
        return None
    execution = _safe_get(bind, AgentExecution, execution_id)
    if execution is None or str(execution.agent_id or "") != str(agent_id):
        return None
    if str(execution.status or "") not in _RESULT_SUCCESS_STATUSES:
        return None
    ns_workspace = namespace.get("workspace_id")
    execution_workspace = getattr(execution, "workspace_id", None)
    if (None if execution_workspace is None else str(execution_workspace)) != (
            None if ns_workspace is None else str(ns_workspace)):
        return None
    ns_tenant = namespace.get("tenant_id")
    execution_tenant = getattr(execution, "tenant_id", None)
    if (None if execution_tenant is None else str(execution_tenant)) != (
            None if ns_tenant is None else str(ns_tenant)):
        return None
    metadata = getattr(execution, "metadata_json", None)
    if not isinstance(metadata, dict):
        metadata = {}
    if "public_output" in metadata:
        public = metadata["public_output"]
        if (not isinstance(public, dict) or type(public.get("schema")) is not int
                or public.get("schema") != 1
                or public.get("execution_id") != str(execution_id)
                or public.get("status") not in _RESULT_SUCCESS_STATUSES
                or not isinstance(public.get("output"), str)
                or not public["output"].strip()):
            return None
        return {"status": "success", "output": public["output"]}
    output = str(getattr(execution, "output_summary", "") or "").strip()
    if not output:
        return None
    # Historical rows cannot recover text that was never stored. Expose the
    # retained excerpt honestly without another model/worker invocation.
    return {"status": "success", "output": output,
        "output_complete": False, "reason": "complete_output_unavailable"}


def _begin_job(
    job_id: str,
    bind,
    *,
    agent_id: str,
    execution_id: str,
    parameters: Optional[Dict[str, Any]] = None,
) -> bool:
    """CAS the admitted job into its run slot.

    Returns ``True`` only for the dispatch that won the conditional write.
    A replay, a peer-terminal job, or a racing dispatcher returns ``False``
    and must not execute the agent a second time.  The admitted business
    parameters are retained explicitly so the SAME job can be resumed after
    an information wait without inventing a new request.
    """
    from core.execution_ownership import current_owner

    session = Session(bind=bind)
    try:
        job = session.get(AgentJob, job_id)
        if job is None or str(job.agent_id or "") != str(agent_id):
            return False
        if str(job.status or "") not in _JOB_ACTIVE_STATUSES:
            return False
        try:
            payload = json.loads(job.result_summary or "{}")
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        binding = payload.get("resource_binding")
        if isinstance(binding, dict) and binding.get("coordination_operation_id"):
            if (binding.get("coordination_execution_id") != execution_id
                    or session.get(AgentExecution, execution_id) is not None):
                return False
        claimed_execution = str(
            payload.get("dispatch_execution_id") or "")
        # Stable server-bound execution IDs cannot authorize a second initial
        # dispatch. Information waits have their separate same-job resume claim.
        if claimed_execution or payload.get("dispatch_started"):
            return False
        current_summary = job.result_summary
        payload["dispatch_execution_id"] = execution_id
        payload["dispatch_owner"] = current_owner()
        payload["dispatch_started"] = True
        if parameters is not None:
            try:
                # Retain only BUSINESS parameters. Server-owned namespace
                # (job/execution/actor/scope and oracle expectations) is
                # re-derived from the durable admission on every pass; it is
                # never copied from the request body into the job record.
                _business_parameters = {
                    key: value
                    for key, value in dict(parameters).items()
                    if key not in _TRUSTED_CONTEXT_KEYS
                    and not str(key).startswith("_oracle_expected_")
                }
                _resume_parameters = json.loads(json.dumps(
                    _business_parameters, sort_keys=True, default=str))
                if len(json.dumps(_resume_parameters)) <= 65536:
                    payload["resume_parameters"] = _resume_parameters
            except Exception:  # noqa: BLE001 — retain the executed request only
                payload.pop("resume_parameters", None)
        new_summary = json.dumps(payload, sort_keys=True)
        conditions = [
            AgentJob.id == job_id,
            AgentJob.agent_id == agent_id,
            AgentJob.status.in_(_JOB_ACTIVE_STATUSES),
        ]
        if current_summary is None:
            conditions.append(AgentJob.result_summary.is_(None))
        else:
            conditions.append(AgentJob.result_summary == current_summary)
        claimed = session.execute(
            update(AgentJob)
            .where(*conditions)
            .values(
                status=AgentJobStatus.RUNNING.value,
                result_summary=new_summary,
            ))
        session.commit()
        return claimed.rowcount == 1
    finally:
        session.close()


def _finish_job(
    job_id: str,
    outcome: Dict[str, Any],
    bind,
    *,
    execution_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    db_session: Optional[Session] = None,
) -> Optional[str]:
    """Conditionally finish an active job and return the durable status.

    The write is bound to the active expected status, the admitted agent and
    the exact dispatch execution id. A peer cancellation, a stale dispatcher
    or a changed material snapshot can never be overwritten by a late
    success.
    """
    owns_session = db_session is None
    session = db_session or Session(bind=bind)
    try:
        job = session.get(AgentJob, job_id)
        if job is None:
            return None
        if agent_id is not None and str(job.agent_id or "") != str(agent_id):
            return None
        try:
            payload = json.loads(job.result_summary or "{}")
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        if execution_id:
            claimed_execution = str(
                payload.get("dispatch_execution_id") or "")
            if claimed_execution != str(execution_id):
                # Preserve the existing live-peer projection contract, but
                # never certify another execution's terminal result as ours.
                return str(job.status) if job.status in _JOB_ACTIVE_STATUSES else None
        now = datetime.datetime.now(timezone.utc)
        outcome = dict(outcome)
        expired_wait_action = ""
        # An absolute deadline is never extended by a wait/restart. If the run
        # reaches a wait after the deadline, record the expired terminal truth
        # instead of publishing a fresh live question.
        if (
            outcome["job_status"] in _JOB_WAITING_STATUSES
            and _deadline_passed(payload)
        ):
            receipt = outcome.get("wait_receipt")
            receipt = receipt if isinstance(receipt, dict) else {}
            expired_wait_action = str(
                receipt.get("hitl_action_id") or receipt.get("id")
                or _wait_receipt_action_id(payload) or "")
            outcome.update({
                "job_status": AgentJobStatus.FAILED.value,
                "outcome": "expired",
                "reason": "wait_deadline_exceeded",
                "next_action": "review_deadline",
                "requires_reconciliation": False,
            })
        waiting = outcome["job_status"] in _JOB_WAITING_STATUSES
        payload["finished"] = not waiting
        payload["waiting"] = waiting
        payload["status"] = outcome["job_status"]
        payload["outcome"] = outcome["outcome"]
        payload["reason"] = outcome["reason"]
        payload["next_action"] = outcome["next_action"]
        payload["requires_reconciliation"] = bool(
            outcome.get("requires_reconciliation"))
        if waiting:
            # Age is displayed from this server-written ISO value (the wait
            # row's DB CURRENT_TIMESTAMP is not controlled-clock friendly).
            payload[_WAITING_SINCE_FIELD] = now.isoformat()
        elif outcome.get("reason") != "wait_deadline_exceeded":
            payload.pop(_WAITING_SINCE_FIELD, None)
        if outcome.get("wait_receipt"):
            payload["wait_receipt"] = outcome["wait_receipt"]
        if execution_id:
            payload["execution_id"] = execution_id
        new_summary = json.dumps(payload, sort_keys=True)
        conditions = [
            AgentJob.id == job_id,
            AgentJob.status.in_(_JOB_ACTIVE_STATUSES),
        ]
        if agent_id is not None:
            conditions.append(AgentJob.agent_id == agent_id)
        conditions.append(AgentJob.tenant_id.is_(None) if job.tenant_id is None
            else AgentJob.tenant_id == job.tenant_id)
        if job.result_summary is None:
            conditions.append(AgentJob.result_summary.is_(None))
        else:
            conditions.append(
                AgentJob.result_summary == job.result_summary)
        values: Dict[str, Any] = {
            "status": outcome["job_status"],
            "result_summary": new_summary,
        }
        if not waiting:
            values["end_time"] = now
        finished = session.execute(
            update(AgentJob)
            .where(*conditions)
            .values(**values)
            .execution_options(synchronize_session=False))
        if (finished.rowcount == 1 and execution_id
                and (outcome.get("requires_reconciliation") or expired_wait_action)):
            row = session.get(AgentExecution, str(execution_id))
            if row is not None:
                admitted_agent_id = agent_id or job.agent_id
                receipt = _admission_receipt_metadata(bind, job_id=str(job_id),
                    agent_id=str(admitted_agent_id), actor_id=None,
                    operation_id=str(payload.get("operation_id") or ""), db=session)
                agent = session.get(AgentRegistry, admitted_agent_id)
                actor = (session.get(User, receipt.get("actor_id"))
                    if receipt and receipt.get("actor_id") else None)
                namespace = (_admitted_execution_scope(agent, actor, job, receipt)
                    if receipt is not None else None)
                if (namespace is None or row.agent_id != admitted_agent_id
                        or row.workspace_id != namespace["workspace_id"]
                        or row.tenant_id != namespace["tenant_id"]):
                    session.rollback()
                    return None
                if outcome.get("requires_reconciliation") and row.status in ("waiting", "running"):
                    metadata = dict(row.metadata_json or {})
                    metadata["outcome_uncertainty"] = {
                        "job_id": str(job_id), "execution_id": str(execution_id),
                        "reason": "execution_uncertain", "do_not_repeat": True}
                    changed_execution = session.execute(update(AgentExecution).where(
                        AgentExecution.id == str(execution_id),
                        AgentExecution.agent_id == row.agent_id,
                        AgentExecution.status == row.status,
                        AgentExecution.workspace_id == row.workspace_id,
                        AgentExecution.tenant_id == row.tenant_id,
                        AgentExecution.metadata_json == row.metadata_json,
                    ).values(status=("cancelled" if outcome["job_status"] == "cancelled" else "failed"),
                        completed_at=now, metadata_json=metadata,
                        error_message="The run outcome is unverified; reconcile the original operation before retrying."))
                    if changed_execution.rowcount != 1:
                        session.rollback()
                        return None
        if finished.rowcount == 1 and expired_wait_action:
            # Same transaction: a wait that became due while the run was
            # finishing must not leave a live pending question or a durable
            # "waiting" execution behind the failed job.
            session.execute(
                update(HITLAction)
                .where(
                    HITLAction.id == expired_wait_action,
                    HITLAction.status.in_((
                        HITLActionStatus.PENDING.value,
                        HITLActionStatus.APPROVED.value,
                    )),
                )
                .values(status=HITLActionStatus.EXPIRED.value))
            if execution_id and row is not None:
                session.execute(
                    update(AgentExecution)
                    .where(
                        AgentExecution.id == str(execution_id),
                        AgentExecution.agent_id == (agent_id or job.agent_id),
                        AgentExecution.workspace_id == namespace["workspace_id"],
                        AgentExecution.tenant_id == namespace["tenant_id"],
                        AgentExecution.status == "waiting",
                    )
                    .values(
                        status="failed",
                        error_message=(
                            "The owner-set absolute deadline for this job "
                            "passed while it was finishing a wait."),
                        completed_at=now,
                    ))
        if owns_session:
            session.commit()
        if finished.rowcount == 1:
            return outcome["job_status"]
        # A losing CAS must read the durable peer winner. ORM evaluate-sync
        # can otherwise make a stale identity object look like our requested
        # terminal status even when the SQL statement changed zero rows.
        current = session.execute(select(AgentJob.status, AgentJob.agent_id,
            AgentJob.tenant_id, AgentJob.result_summary).where(AgentJob.id == job_id)).first()
        if current is None or (agent_id is not None and str(current.agent_id or "") != str(agent_id)):
            return None
        if current.tenant_id != job.tenant_id:
            return None
        if execution_id:
            try:
                current_payload = json.loads(current.result_summary or "{}")
            except (TypeError, ValueError):
                return None
            if not isinstance(current_payload, dict):
                return None
            if str(current_payload.get("dispatch_execution_id") or "") != str(execution_id):
                return str(current.status) if current.status in _JOB_ACTIVE_STATUSES else None
        return str(current.status or "") or None
    finally:
        if owns_session:
            session.close()


def _restore_agent_status(
    agent_id: str, prior_status: Optional[str], bind,
) -> None:
    if not prior_status:
        return
    session = Session(bind=bind)
    try:
        session.execute(
            update(AgentRegistry)
            .where(
                AgentRegistry.id == agent_id,
                AgentRegistry.status == "running",
            )
            .values(status=prior_status))
        session.commit()
    finally:
        session.close()


async def _dispatch_admitted_run(
    agent_id: str, parameters: Dict[str, Any], job_id: str,
    prior_status: Optional[str], bind, *, actor_id: Optional[str] = None,
):
    """Run an admitted job and keep its durable status truthful.

    The execution itself is the existing ``execute_agent_task``. Admission,
    the job row and the receipt already committed before this function runs.
    A second dispatcher is refused by the conditional run-slot claim.
    """
    execution_id = str(uuid.uuid4())
    # An absolute deadline is enforced before the first model/effect pass. A
    # queued dispatch that starts after expiry records the terminal truth and
    # never runs the agent.
    admitted_payload: Dict[str, Any] = {}
    admitted_job = _safe_get(bind, AgentJob, job_id)
    if admitted_job is not None:
        try:
            admitted_payload = json.loads(
                admitted_job.result_summary or "{}")
        except (TypeError, ValueError):
            admitted_payload = {}
        binding = admitted_payload.get("resource_binding") if isinstance(admitted_payload, dict) else None
        if isinstance(binding, dict) and binding.get("coordination_operation_id"):
            planned = binding.get("coordination_execution_id")
            try:
                if not isinstance(planned, str) or str(uuid.UUID(planned)) != planned:
                    raise ValueError("Invalid original execution identity")
            except (ValueError, TypeError, AttributeError):
                logger.warning("Coordinated dispatch refused: original execution identity unavailable")
                return None
            execution_id = planned
        if (
            isinstance(admitted_payload, dict)
            and _deadline_passed(admitted_payload)
        ):
            expired = _execution_outcome({"status": "failed"})
            expired.update({
                "outcome": "expired",
                "reason": "wait_deadline_exceeded",
                "next_action": "review_deadline",
                "requires_reconciliation": False,
            })
            _finish_job(
                job_id, expired, bind, agent_id=agent_id)
            await _broadcast_agent_outcome(
                agent_id, expired,
                _execution_namespace(
                    _safe_get(bind, AgentRegistry, agent_id),
                    {"job_id": job_id, "execution_id": execution_id,
                     "actor_id": actor_id, "user_id": actor_id}))
            _restore_agent_status(agent_id, prior_status, bind)
            return None
    if not _begin_job(
        job_id, bind, agent_id=agent_id, execution_id=execution_id,
        parameters=parameters,
    ):
        logger.warning(
            "Admitted agent run not dispatched (already claimed or "
            "terminal): agent=%s job=%s", agent_id, job_id)
        return None

    if not _admitted_parameters_match(
        bind, job_id=job_id, parameters=parameters,
    ):
        logger.warning(
            "Admitted agent run not dispatched (admitted parameters "
            "changed): agent=%s job=%s", agent_id, job_id)
        outcome = _execution_outcome({
            "status": "failed",
            "requires_reconciliation": True,
        })
        outcome["reason"] = "admission_material_changed"
        outcome["next_action"] = "refresh_required_state"
        _finish_job(
            job_id, outcome, bind,
            execution_id=execution_id, agent_id=agent_id)
        await _broadcast_agent_outcome(
            agent_id, outcome,
            _execution_namespace(
                _safe_get(bind, AgentRegistry, agent_id),
                {"job_id": job_id, "execution_id": execution_id,
                 "actor_id": actor_id, "user_id": actor_id}))
        _restore_agent_status(agent_id, prior_status, bind)
        return None

    trusted = _trusted_execution_context(
        bind,
        agent_id=agent_id,
        job_id=job_id,
        actor_id=actor_id,
        execution_id=execution_id,
    )
    if trusted is None:
        logger.warning(
            "Admitted agent run not dispatched (admission receipt or "
            "authority unavailable): agent=%s job=%s", agent_id, job_id)
        outcome = _execution_outcome({
            "status": "failed",
            "requires_reconciliation": True,
        })
        outcome["reason"] = "execution_authority_unavailable"
        outcome["next_action"] = "refresh_required_state"
        _finish_job(
            job_id, outcome, bind,
            execution_id=execution_id, agent_id=agent_id)
        await _broadcast_agent_outcome(
            agent_id, outcome,
            _execution_namespace(
                _safe_get(bind, AgentRegistry, agent_id),
                {"job_id": job_id, "execution_id": execution_id}))
        _restore_agent_status(agent_id, prior_status, bind)
        return None

    tier_error = str(trusted.get("_governance_tier_error") or "")
    if tier_error:
        logger.warning(
            "Admitted agent run not dispatched (%s): agent=%s job=%s",
            tier_error, agent_id, job_id)
        outcome = _execution_outcome({"status": "failed"})
        outcome["reason"] = tier_error
        outcome["next_action"] = "refresh_required_state"
        _finish_job(
            job_id, outcome, bind,
            execution_id=execution_id, agent_id=agent_id)
        await _broadcast_agent_outcome(
            agent_id, outcome,
            _execution_namespace(
                _safe_get(bind, AgentRegistry, agent_id),
                {"job_id": job_id, "execution_id": execution_id,
                 "actor_id": actor_id, "user_id": actor_id}))
        _restore_agent_status(agent_id, prior_status, bind)
        return None

    admitted_deadline = canonical_deadline(
        admitted_payload.get("deadline")
        if isinstance(admitted_payload, dict) else None)
    if admitted_deadline:
        trusted["_trusted_job_deadline"] = admitted_deadline
    try:
        result = await execute_agent_task(
            agent_id, parameters, execution_context=trusted)
        outcome = _execution_outcome(
            result,
            bind=bind,
            agent_id=agent_id,
            namespace=trusted,
            actor_id=actor_id,
        )
        durable_status = _finish_job(
            job_id, outcome, bind,
            execution_id=execution_id, agent_id=agent_id)
        effective = outcome
        if durable_status is None:
            effective = _execution_outcome({
                "status": "failed",
                "requires_reconciliation": True,
            })
            effective["reason"] = "execution_durable_state_unavailable"
            effective["next_action"] = "refresh_required_state"
        elif durable_status != outcome["job_status"]:
            # A peer made the job terminal first. Report that truth, never
            # the late result the losing writer wanted to record.
            effective = _execution_outcome({"status": durable_status})
        await _broadcast_agent_outcome(
            agent_id, effective,
            _execution_namespace(None, trusted), result)
        return result
    except Exception as exc:  # noqa: BLE001 — job status records the failure
        outcome = _execution_outcome({"status": "failed"})
        outcome["reason"] = "execution_error"
        durable_status = _finish_job(
            job_id, outcome, bind,
            execution_id=execution_id, agent_id=agent_id)
        effective = outcome
        if durable_status is None:
            effective = _execution_outcome({
                "status": "failed",
                "requires_reconciliation": True,
            })
            effective["reason"] = "execution_durable_state_unavailable"
            effective["next_action"] = "refresh_required_state"
        elif durable_status != outcome["job_status"]:
            effective = _execution_outcome({"status": durable_status})
        await _broadcast_agent_outcome(
            agent_id, effective,
            _execution_namespace(None, trusted))
        logger.error(
            "Admitted agent run failed: agent=%s job=%s error_class=%s",
            agent_id, job_id, type(exc).__name__)
        raise
    finally:
        _restore_agent_status(agent_id, prior_status, bind)


def _wait_receipt_action_id(payload: Dict[str, Any]) -> str:
    receipt = payload.get("wait_receipt")
    if not isinstance(receipt, dict):
        return ""
    return str(
        receipt.get("hitl_action_id")
        or receipt.get("id") or "").strip()


def _claim_waiting_job_for_resume(
    job_id: str,
    bind,
    *,
    agent_id: str,
    execution_id: str,
    action_id: str,
    actor_id: Optional[str],
    workspace_id: Optional[str],
    tenant_id: Optional[str],
    reviewer_id: Optional[str] = None,
    reviewer_authority: Optional[Dict[str, Any]] = None,
    resume_guard=None,
    resume_owner=None,
    registry_task_id=None,
) -> bool:
    """CAS the SAME waiting job into a resumed run slot.

    Exactly one answer/replay wins.  A late reply after cancellation, a
    foreign execution id, or a wait receipt that is not the job's current
    receipt is refused before any model work.

    The same conditional UPDATE also carries the current-authority predicate
    for the admitted actor.  A move/deactivation committed before this claim
    is therefore observed by the write statement itself; a preceding read is
    never the authority for resuming the run.  A change committed after the
    successful claim is honestly in flight and is not physically cancelled.

    ``actor_id``/``workspace_id``/``tenant_id`` are required: the one
    production claim site supplies the frozen snapshot, and a missing actor
    makes the authority predicate unsatisfiable instead of acting as a
    wildcard.
    """
    if reviewer_id and not reviewer_authority:
        return False
    session = Session(bind=bind)
    try:
        job = session.get(AgentJob, job_id)
        if job is None or str(job.agent_id or "") != str(agent_id):
            return False
        if str(job.status or "") not in _JOB_WAITING_STATUSES:
            return False
        try:
            payload = json.loads(job.result_summary or "{}")
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        claimed_execution = str(
            payload.get("execution_id")
            or payload.get("dispatch_execution_id") or "")
        if not claimed_execution or claimed_execution != str(execution_id):
            return False
        if _wait_receipt_action_id(payload) != str(action_id):
            return False
        if resume_guard is not None and not resume_guard(session, job, payload):
            session.rollback()
            return False
        current_summary = job.result_summary
        payload["waiting"] = False
        payload["finished"] = False
        payload["status"] = AgentJobStatus.RUNNING.value
        from core.execution_ownership import current_owner

        payload["resume_claim"] = {
            "action_id": str(action_id),
            "execution_id": str(execution_id),
            "claimed_at": datetime.datetime.now(timezone.utc).isoformat(),
            # A concurrent startup must be able to tell an actively resuming
            # process from a claim left behind by a crash.
            "claim_owner": copy.deepcopy(resume_owner) if resume_owner is not None else current_owner(),
        }
        if registry_task_id is not None:
            payload["resume_claim"]["registry_task_id"] = str(registry_task_id)
        new_summary = json.dumps(payload, sort_keys=True)
        conditions = [
            AgentJob.id == job_id,
            AgentJob.agent_id == agent_id,
            AgentJob.status.in_(tuple(_JOB_WAITING_STATUSES)),
        ]
        if current_summary is None:
            conditions.append(AgentJob.result_summary.is_(None))
        else:
            conditions.append(AgentJob.result_summary == current_summary)
        from sqlalchemy import exists, select

        from core.information_wait import actor_authority_conditions

        # The wait row and the job claim are one decision: a wait expired by
        # the deadline sweep (or otherwise settled) between the caller's read
        # and this UPDATE must leave the job untouched.
        conditions.append(exists(
            select(HITLAction.id).where(
                HITLAction.id == str(action_id),
                HITLAction.status.in_((
                    HITLActionStatus.PENDING.value,
                    HITLActionStatus.APPROVED.value,
                )),
            )))
        authority_conditions = actor_authority_conditions(
            actor_id=actor_id,
            workspace_id=workspace_id,
            tenant_id=tenant_id,
        )
        if authority_conditions:
            conditions.append(
                exists(select(User.id).where(*authority_conditions)))
        if reviewer_authority:
            from core.information_wait import reviewer_authority_conditions

            conditions.append(exists(
                select(User.id).where(
                    *reviewer_authority_conditions(reviewer_authority))))
        claimed = session.execute(
            update(AgentJob)
            .where(*conditions)
            .values(
                status=AgentJobStatus.RUNNING.value,
                result_summary=new_summary,
            ))
        if claimed.rowcount != 1:
            session.rollback()
            return False
        session.commit()
        return True
    finally:
        session.close()


def _finish_waiting_job(
    job_id: str,
    outcome: Dict[str, Any],
    bind,
    *,
    execution_id: str,
    action_id: str,
    settlement_guard=None,
) -> Optional[str]:
    """Terminally refuse one waiting job (e.g. rejected/cancelled answer)."""
    session = Session(bind=bind)
    try:
        job = session.get(AgentJob, job_id)
        if job is None or str(job.status or "") not in _JOB_WAITING_STATUSES:
            return None
        try:
            payload = json.loads(job.result_summary or "{}")
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        claimed_execution = str(
            payload.get("execution_id")
            or payload.get("dispatch_execution_id") or "")
        if claimed_execution != str(execution_id):
            return None
        if _wait_receipt_action_id(payload) != str(action_id):
            return None
        if settlement_guard is not None and not settlement_guard(session, job, payload):
            session.rollback()
            return None
        payload.update({
            "finished": True,
            "waiting": False,
            "status": outcome["job_status"],
            "outcome": outcome["outcome"],
            "reason": outcome["reason"],
            "next_action": outcome["next_action"],
            "requires_reconciliation": bool(
                outcome.get("requires_reconciliation")),
        })
        current_summary = job.result_summary
        conditions = [
            AgentJob.id == job_id,
            AgentJob.status.in_(tuple(_JOB_WAITING_STATUSES)),
        ]
        if current_summary is None:
            conditions.append(AgentJob.result_summary.is_(None))
        else:
            conditions.append(AgentJob.result_summary == current_summary)
        finished = session.execute(
            update(AgentJob)
            .where(*conditions)
            .values(
                status=outcome["job_status"],
                result_summary=json.dumps(payload, sort_keys=True),
                end_time=datetime.datetime.now(timezone.utc),
            ))
        if finished.rowcount != 1:
            session.rollback()
            return None
        session.commit()
        return outcome["job_status"]
    finally:
        session.close()


def _resume_state_for_execution(bind, execution_id: str) -> Dict[str, Any]:
    """Load useful prior work retained on the SAME AgentExecution row."""
    from core.models import AgentExecution

    session = Session(bind=bind)
    try:
        row = session.get(AgentExecution, str(execution_id))
        if row is None:
            return {}
        metadata = row.metadata_json
        if not isinstance(metadata, dict):
            return {}
        state = metadata.get("resume_state")
        if not isinstance(state, dict):
            return {}
        history = str(state.get("history") or "")[:20000]
        raw_steps = state.get("steps")
        steps = [
            dict(step) for step in (raw_steps or [])[-20:]
            if isinstance(step, dict)
        ] if isinstance(raw_steps, list) else []
        return {"history": history, "steps": steps}
    finally:
        session.close()


async def resume_information_wait_action(
    action_id: str,
    *,
    approved: bool,
    answer: Optional[str] = None,
    reviewer_id: Optional[str] = None,
    bind=None,
    correlation_id: Optional[str] = None,
    settled_probe_only: bool = False,
) -> Dict[str, Any]:
    """Answer one durable information wait and continue the SAME job.

    A fact answer is not effect approval: the resumed run still goes through
    the normal governance/claim/oracle path for any later action.  The job,
    execution, agent, wait row, subject and correlation are all rechecked
    from the server-owned snapshot before dispatch. ``settled_probe_only``
    is an internal validation mode: it reuses reviewer/source/deadline checks
    but returns before any child claim or dispatch, even if the row changed.
    """
    from core.information_wait import (
        current_actor_authority,
        current_reviewer_authority,
        is_information_wait_action,
    )

    if settled_probe_only and not approved:
        return {"handled": True, "resumed": False, "status": "refused",
                "reason": "settled_probe_requires_accepted_answer"}
    if bind is None:
        return {"handled": False, "reason": "wait store unavailable"}
    session = Session(bind=bind)
    try:
        action = session.get(HITLAction, str(action_id))
        if action is None:
            return {"handled": False, "reason": "wait not found"}
        action_type = str(getattr(action, "action_type", "") or "")
        if not is_information_wait_action(action_type):
            return {"handled": False, "reason": "not an information wait"}
        snapshot = getattr(action, "context_snapshot", None)
        snapshot = dict(snapshot) if isinstance(snapshot, dict) else {}
        params = getattr(action, "params", None)
        params = dict(params) if isinstance(params, dict) else {}
        action_status = str(getattr(action, "status", "") or "")
        if approved and action_status not in (
            HITLActionStatus.PENDING.value,
            HITLActionStatus.APPROVED.value,
        ):
            expired = action_status == HITLActionStatus.EXPIRED.value
            return {
                "handled": True,
                "resumed": False,
                "reason": (
                    "information_wait_expired" if expired
                    else "wait_not_current"),
                "status": "refused",
            }
        job_id = str(snapshot.get("job_id") or "")
        execution_id = str(
            snapshot.get("execution_id") or snapshot.get("run_id") or "")
        agent_id = str(snapshot.get("agent_id") or "")
        actor_id = str(
            snapshot.get("actor_id") or snapshot.get("user_id") or "")
        target_workspace = str(snapshot.get("workspace_id") or "")
        target_tenant = snapshot.get("tenant_id")
        expected_correlation = str(
            snapshot.get("correlation_id")
            or params.get("correlation_id") or "")
        if correlation_id is not None:
            if not expected_correlation or str(
                    correlation_id) != expected_correlation:
                return {
                    "handled": True,
                    "resumed": False,
                    "reason": "wrong_correlation",
                    "status": "refused",
                }
        if not (job_id and execution_id and agent_id):
            return {
                "handled": True,
                "resumed": False,
                "reason": "wait_binding_incomplete",
                "status": "refused",
            }
        _job_row = (
            session.query(AgentJob)
            .filter(AgentJob.id == job_id)
            .populate_existing()
            .first())
        try:
            _job_payload = json.loads(
                (_job_row.result_summary if _job_row is not None else "")
                or "{}")
        except (TypeError, ValueError):
            _job_payload = {}
        if not isinstance(_job_payload, dict):
            _job_payload = {}
        if approved and _deadline_passed(_job_payload):
            # Deadlines are absolute and are revalidated before any source
            # read, model call or effect. The caller's atomic expiry pass owns
            # the durable transition; this consumer refuses to spend work.
            return {
                "handled": True,
                "resumed": False,
                "reason": "information_wait_expired",
                "status": "refused",
                "job_id": job_id,
                "execution_id": execution_id,
                "deadline": _job_payload.get("deadline"),
            }
        effective_answer = str(
            answer
            if answer is not None
            else (getattr(action, "user_feedback", None) or "")).strip()
        if not approved:
            outcome = _execution_outcome({"status": "failed"})
            outcome["reason"] = "information_wait_rejected"
            outcome["next_action"] = "review_failure"
            _finish_waiting_job(
                job_id, outcome, bind,
                execution_id=execution_id, action_id=action_id)
            return {
                "handled": True,
                "resumed": False,
                "status": "rejected",
                "job_id": job_id,
                "execution_id": execution_id,
                "outcome": outcome,
            }
        if not effective_answer:
            return {
                "handled": True,
                "resumed": False,
                "reason": "information_answer_missing",
                "status": "refused",
            }

        # The original admitted actor remains the execution authority; a
        # proxy answerer does not replace it. The actual proxy reviewer is a
        # second authority: freeze its current SQL state before any source
        # await and bind it into the same job claim below. A same-actor answer
        # is already bound by the admitted-owner authority condition and keeps
        # its established refusal semantics.
        proxy_reviewer = bool(actor_id) and bool(reviewer_id) and (
            str(reviewer_id) != str(actor_id))
        reviewer_state = None
        if proxy_reviewer:
            reviewer_state, reviewer_reason = current_reviewer_authority(
                session,
                reviewer_id=reviewer_id,
                admitted_actor_id=actor_id,
                workspace_id=target_workspace,
                tenant_id=target_tenant,
                proxy_permission=Permission.AGENT_MANAGE,
            )
            if reviewer_reason:
                return {
                    "handled": True,
                    "resumed": False,
                    "reason": reviewer_reason,
                    "status": "refused",
                    "job_id": job_id,
                    "execution_id": execution_id,
                }

        # Accepted input is not perpetual authority: the same current User
        # scope/status/RBAC check that guards startup recovery also guards the
        # normal answer path.
        _actor, authority_reason = current_actor_authority(
            session,
            actor_id=actor_id,
            workspace_id=target_workspace,
            tenant_id=target_tenant,
        )
        if authority_reason:
            return {
                "handled": True,
                "resumed": False,
                "reason": authority_reason,
                "status": "refused",
                "job_id": job_id,
                "execution_id": execution_id,
            }

        source_snapshot = snapshot.get("information_source")
        source_snapshot = (
            dict(source_snapshot)
            if isinstance(source_snapshot, dict) else None)
        revalidated_source = None
        if source_snapshot:
            if _actor is None:
                return {
                    "handled": True,
                    "resumed": False,
                    "reason": "source_actor_unavailable",
                    "status": "refused",
                    "job_id": job_id,
                    "execution_id": execution_id,
                }
            try:
                revalidated_source = await _load_generic_source_payload(
                    session,
                    _actor,
                    dict(source_snapshot.get("reference") or {}),
                    target_workspace=target_workspace,
                    target_tenant=str(target_tenant or ""),
                )
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, dict) else {}
                return {
                    "handled": True,
                    "resumed": False,
                    "reason": str(
                        detail.get("code") or "source_revalidation_failed"),
                    "status": "refused",
                    "job_id": job_id,
                    "execution_id": execution_id,
                }
            if (
                str(revalidated_source.get("resource_id") or "")
                != str(source_snapshot.get("resource_id") or "")
                or str(revalidated_source.get("source_version") or "")
                != str(source_snapshot.get("source_version") or "")
                or str(revalidated_source.get("content_sha256") or "")
                != str(source_snapshot.get("content_sha256") or "")
            ):
                return {
                    "handled": True,
                    "resumed": False,
                    "reason": "source_answer_material_changed",
                    "status": "refused",
                    "job_id": job_id,
                    "execution_id": execution_id,
                }

        # A source read is an await: the wait row or the absolute deadline may
        # have changed while it ran. Re-read both immediately before the claim;
        # the claim UPDATE repeats the wait-status predicate atomically.
        session.expire_all()
        current_action = (
            session.query(HITLAction)
            .filter(HITLAction.id == str(action_id))
            .populate_existing()
            .first())
        current_action_status = str(
            getattr(current_action, "status", "") or "")
        if approved and current_action_status not in (
            HITLActionStatus.PENDING.value,
            HITLActionStatus.APPROVED.value,
        ):
            return {
                "handled": True,
                "resumed": False,
                "reason": (
                    "information_wait_expired"
                    if current_action_status == HITLActionStatus.EXPIRED.value
                    else "wait_not_current"),
                "status": "refused",
                "job_id": job_id,
                "execution_id": execution_id,
            }
        current_job = (
            session.query(AgentJob)
            .filter(AgentJob.id == job_id)
            .populate_existing()
            .first())
        try:
            current_payload = json.loads(
                (current_job.result_summary if current_job is not None else "")
                or "{}")
        except (TypeError, ValueError):
            current_payload = {}
        if not isinstance(current_payload, dict):
            current_payload = {}
        if approved and _deadline_passed(current_payload):
            return {
                "handled": True,
                "resumed": False,
                "reason": "information_wait_expired",
                "status": "refused",
                "job_id": job_id,
                "execution_id": execution_id,
                "deadline": current_payload.get("deadline"),
            }

        if settled_probe_only:
            # Startup may need to reconcile the parent of a settled child.
            # Reuse all answer/reviewer/source/deadline checks above, but
            # NEVER claim or dispatch a child through this internal probe.
            # Source validation can await, so refresh current authority too.
            _actor, reason = current_actor_authority(
                session, actor_id=actor_id, workspace_id=target_workspace,
                tenant_id=target_tenant)
            if not reason and proxy_reviewer:
                _reviewer, reason = current_reviewer_authority(
                    session, reviewer_id=reviewer_id,
                    admitted_actor_id=actor_id, workspace_id=target_workspace,
                    tenant_id=target_tenant,
                    proxy_permission=Permission.AGENT_MANAGE)
            if reason:
                return {"handled": True, "resumed": False, "status": "refused",
                        "reason": reason, "job_id": job_id,
                        "execution_id": execution_id}
            current_execution = str(current_payload.get("execution_id")
                                    or current_payload.get("dispatch_execution_id") or "")
            if (current_job is None
                    or str(current_job.status or "") != AgentJobStatus.SUCCESS.value
                    or current_execution != str(execution_id)
                    or _wait_receipt_action_id(current_payload) != str(action_id)):
                return {"handled": True, "resumed": False, "status": "refused",
                        "reason": "settled_job_changed", "job_id": job_id,
                        "execution_id": execution_id}
            return {"handled": True, "resumed": False,
                    "reason": "job_not_waiting_for_this_answer",
                    "job_id": job_id, "execution_id": execution_id}

        if not _claim_waiting_job_for_resume(
            job_id, bind,
            agent_id=agent_id,
            execution_id=execution_id,
            action_id=action_id,
            actor_id=actor_id or None,
            workspace_id=target_workspace,
            tenant_id=target_tenant,
            reviewer_id=reviewer_id if proxy_reviewer else None,
            reviewer_authority=reviewer_state,
        ):
            # The claim itself just refused. Explain authority drift if that
            # is the cause; otherwise the job/receipt changed concurrently.
            _actor, authority_reason = current_actor_authority(
                session,
                actor_id=actor_id,
                workspace_id=target_workspace,
                tenant_id=target_tenant,
            )
            if authority_reason:
                return {
                    "handled": True,
                    "resumed": False,
                    "reason": authority_reason,
                    "status": "refused",
                    "job_id": job_id,
                    "execution_id": execution_id,
                }
            if proxy_reviewer:
                _reviewer, reviewer_reason = current_reviewer_authority(
                    session,
                    reviewer_id=reviewer_id,
                    admitted_actor_id=actor_id,
                    workspace_id=target_workspace,
                    tenant_id=target_tenant,
                    proxy_permission=Permission.AGENT_MANAGE,
                )
                if reviewer_reason:
                    return {
                        "handled": True,
                        "resumed": False,
                        "reason": reviewer_reason,
                        "status": "refused",
                        "job_id": job_id,
                        "execution_id": execution_id,
                    }
            current = _job_outcome_projection(job_id, bind)
            return {
                "handled": True,
                "resumed": False,
                "reason": "job_not_waiting_for_this_answer",
                "status": "refused",
                "job": current,
            }

        trusted = _trusted_execution_context(
            bind,
            agent_id=agent_id,
            job_id=job_id,
            actor_id=actor_id or None,
            execution_id=execution_id,
        )
        if trusted is None:
            outcome = _execution_outcome({
                "status": "failed",
                "requires_reconciliation": True,
            })
            outcome["reason"] = "execution_authority_unavailable"
            outcome["next_action"] = "refresh_required_state"
            _finish_job(
                job_id, outcome, bind,
                execution_id=execution_id, agent_id=agent_id)
            return {
                "handled": True,
                "resumed": False,
                "status": "authority_unavailable",
                "job_id": job_id,
                "execution_id": execution_id,
            }

        tier_error = str(trusted.get("_governance_tier_error") or "")
        if tier_error:
            outcome = _execution_outcome({"status": "failed"})
            outcome["reason"] = tier_error
            outcome["next_action"] = "refresh_required_state"
            _finish_job(
                job_id, outcome, bind,
                execution_id=execution_id, agent_id=agent_id)
            return {
                "handled": True,
                "resumed": False,
                "status": "tier_unavailable",
                "reason": tier_error,
                "job_id": job_id,
                "execution_id": execution_id,
            }

        job = _safe_get(bind, AgentJob, job_id)
        try:
            payload = json.loads(
                (job.result_summary if job is not None else "") or "{}")
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        parameters = payload.get("resume_parameters")
        if not isinstance(parameters, dict):
            parameters = {}
        prior = _resume_state_for_execution(bind, execution_id)
        trusted.update({
            "information_answer": effective_answer[:8000],
            "answered_wait": {
                "action_id": str(action_id),
                "question": str(
                    snapshot.get("question")
                    or params.get("question") or "")[:400] or None,
                "correlation_id": expected_correlation or None,
                "subject": (
                    snapshot.get("subject")
                    if isinstance(snapshot.get("subject"), dict)
                    else {}),
            },
            "resume_history": prior.get("history") or "",
            "resume_steps": prior.get("steps") or [],
            "information_wait_resume": True,
            "reviewer_id": None if reviewer_id is None else str(reviewer_id),
        })
        if revalidated_source is not None:
            trusted["information_source"] = {
                "content": str(revalidated_source.get("content") or "")[:12000],
                "display_label": str(
                    revalidated_source.get("display_label") or "")[:400],
                "resource_id": str(
                    revalidated_source.get("resource_id") or ""),
                "source_version": str(
                    revalidated_source.get("source_version") or ""),
                "content_sha256": str(
                    revalidated_source.get("content_sha256") or ""),
                "reader": str(revalidated_source.get("reader") or ""),
                "receipt": revalidated_source.get("receipt") or {},
            }

        resumed_deadline = canonical_deadline(payload.get("deadline"))
        if resumed_deadline:
            trusted["_trusted_job_deadline"] = resumed_deadline

        result = await execute_agent_task(
            agent_id, parameters, execution_context=trusted)
        outcome = _execution_outcome(
            result,
            bind=bind,
            agent_id=agent_id,
            namespace=trusted,
            actor_id=actor_id or None,
        )
        durable_status = _finish_job(
            job_id, outcome, bind,
            execution_id=execution_id, agent_id=agent_id)
        effective = outcome
        if durable_status is None:
            effective = _execution_outcome({
                "status": "failed",
                "requires_reconciliation": True,
            })
            effective["reason"] = "execution_durable_state_unavailable"
            effective["next_action"] = "refresh_required_state"
        elif durable_status != outcome["job_status"]:
            effective = _execution_outcome({"status": durable_status})
        await _broadcast_agent_outcome(
            agent_id, effective,
            _execution_namespace(None, trusted), result)
        from core.canvas_coordination_execution import (
            continue_after_information_wait, coordination_result_for_viewer)
        coordination = await continue_after_information_wait(bind=bind, actor_id=actor_id,
            agent_id=agent_id, job_id=job_id, execution_id=execution_id)
        coordination = coordination_result_for_viewer(
            coordination, actor_id=actor_id, viewer_id=reviewer_id)
        response = {
            "handled": True,
            "resumed": True,
            "status": "resumed",
            "job_id": job_id,
            "execution_id": execution_id,
            "job_status": durable_status or effective["job_status"],
            "outcome": effective,
            "result": result,
        }
        if coordination is not None:
            response["coordination"] = coordination
        return response
    except Exception as exc:  # noqa: BLE001 — answer already durable
        logger.error(
            "Information wait resume failed: wait=%s error_class=%s",
            action_id, type(exc).__name__)
        return {
            "handled": True,
            "resumed": False,
            "status": "resume_failed",
            "error": type(exc).__name__,
        }
    finally:
        session.close()


# ==================== ATOM META-AGENT ENDPOINTS ====================

class AtomExecuteRequest(BaseModel):
    request: str
    context: Optional[Dict[str, Any]] = None

class AtomSpawnRequest(BaseModel):
    template: str  # e.g., "finance_analyst", "sales_assistant", "custom"
    custom_params: Optional[Dict[str, Any]] = None
    persist: bool = False

class AtomTriggerRequest(BaseModel):
    event_type: str
    data: Dict[str, Any]

@router.post("/atom/execute")
async def execute_atom(
    req: AtomExecuteRequest,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
):
    """
    Execute the Atom Meta-Agent with a natural language request.
    Atom will analyze the request and spawn specialty agents as needed.
    """
    from core.atom_meta_agent import handle_manual_trigger

    # Determine workspace from user context
    workspace_id = "default"

    result = await handle_manual_trigger(
        request=req.request,
        user=user,
        workspace_id=workspace_id
    )

    return router.success_response(
        data=result,
        message="Atom meta-agent executed successfully"
    )


@router.post("/spawn")
async def spawn_agent(
    req: AtomSpawnRequest,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_MANAGE)),
    db: Session = Depends(get_db),
):
    """Spawn a specialty agent on-demand from a template.

    Durable spawn uses the authenticated caller's workspace/tenant and the
    shared create decision writer: distinct operation ids create distinct
    STUDENT agents with exact template/config/capabilities material, one
    AuditLog receipt, and replay. Ephemeral spawn stays in memory and is
    reported honestly as non-persisted.
    """
    from core.atom_meta_agent import get_scoped_atom_agent

    workspace_id = resolve_workspace_id(user)
    tenant_id = resolve_tenant_id(user)
    atom = get_scoped_atom_agent(workspace_id, tenant_id, user)

    try:
        if req.persist:
            result = await atom.spawn_agent_decision(
                template_name=req.template,
                custom_params=req.custom_params,
                actor=user,
                db=db,
                operation_id=operation_id,
            )
            _raise_agent_decision(result)
            data = dict(result.get("data") or {})
            return router.success_response(
                data={
                    "agent_id": data["agent_id"],
                    "agent_name": data.get("agent_name") or "",
                    "category": data.get("category") or "",
                    "persisted": True,
                    "template": req.template,
                    "operation_id": data.get("operation_id"),
                    "audit_id": data.get("audit_id"),
                    "verification": data.get("verification"),
                    "tenant_id": data.get("tenant_id"),
                    "workspace_id": data.get("workspace_id"),
                },
                message=(
                    f"Agent {data.get('agent_name') or ''} spawned "
                    "successfully"),
            )
        agent = await atom.spawn_agent(
            template_name=req.template,
            custom_params=req.custom_params,
            persist=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return router.success_response(
        data={
            "agent_id": agent.id,
            "agent_name": agent.name,
            "category": agent.category,
            "persisted": False,
            "template": req.template,
            "verification": {"status": "not_persisted", "effect": "none"},
        },
        message=f"Agent {agent.name} spawned successfully",
    )


@router.post("/atom/trigger")
async def trigger_atom_with_data(
    req: AtomTriggerRequest,
    # This endpoint may not require user auth if called by webhooks/internal systems
    # For now, require basic auth
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
):
    """
    Trigger Atom with new data (event-driven execution).
    Used for webhooks, ingestion events, integration callbacks.
    """
    from core.atom_meta_agent import handle_data_event_trigger
    
    result = await handle_data_event_trigger(
        event_type=req.event_type,
        data=req.data,
        workspace_id="default"
    )
    
    return router.success_response(
        data=result,
        message="Atom triggered with data event successfully"
    )

class CustomAgentRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100, description="Agent name (1-100 characters)")
    description: Optional[str] = "Custom Agent"
    category: str = Field(min_length=1, max_length=50, description="Agent category (1-50 characters)")
    configuration: Optional[Dict[str, Any]] = None
    schedule_config: Optional[Dict[str, Any]] = None

    @field_validator('name', 'category')
    @classmethod
    def validate_not_whitespace(cls, v: str) -> str:
        """Validate that name and category are not empty or whitespace-only."""
        if not v or not v.strip():
            raise ValueError('cannot be empty or whitespace-only')
        return v.strip()


class AgentUpdateRequest(BaseModel):
    """Request model for partial agent updates (Bug #4 fix)."""
    name: Optional[str] = Field(None, min_length=1, max_length=100, description="Agent name")
    description: Optional[str] = None
    category: Optional[str] = Field(None, min_length=1, max_length=50, description="Agent category")
    configuration: Optional[Dict[str, Any]] = None
    schedule_config: Optional[Dict[str, Any]] = None
    # P2: per-agent zero-trust tool scoping. Empty/['*'] = unrestricted (default).
    capabilities: Optional[List[str]] = None

    @field_validator('name', 'category')
    @classmethod
    def validate_not_whitespace(cls, v: Optional[str]) -> Optional[str]:
        """Validate that name and category are not empty or whitespace-only."""
        if v is not None:
            if not v or not v.strip():
                raise ValueError('cannot be empty or whitespace-only')
            return v.strip()
        return v


class AgentReplaceRequest(BaseModel):
    """Request model for PUT /api/agents/{id} - full agent replacement.

    Per RFC 9110 Section 4.3.4 (PUT), this endpoint validates all required fields
    and performs a full replacement of the agent resource. For partial updates,
    use PATCH /api/agents/{id} instead.

    Required fields:
        name: Agent name (1-100 characters, not whitespace-only)
        category: Agent category (1-50 characters, not whitespace-only)

    Optional fields:
        description: Agent description
        configuration: Agent configuration dictionary
        schedule_config: Agent schedule configuration dictionary

    See: docs/testing/PUT_SEMANTICS_DECISION.md
    """
    name: str = Field(min_length=1, max_length=100, description="Agent name (required)")
    description: Optional[str] = None
    category: str = Field(min_length=1, max_length=50, description="Agent category (required)")
    configuration: Optional[Dict[str, Any]] = None
    schedule_config: Optional[Dict[str, Any]] = None

    @field_validator('name', 'category')
    @classmethod
    def validate_not_whitespace(cls, v: str) -> str:
        """Validate that name and category are not empty or whitespace-only."""
        if not v or not v.strip():
            raise ValueError('cannot be empty or whitespace-only')
        return v.strip()

@router.post("/custom", status_code=201)
async def create_custom_agent(
    req: CustomAgentRequest,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_MANAGE)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a fully custom agent with configuration and schedule.

    The verified decision binds the current actor/scope, forces STUDENT, writes
    one durable audit receipt, replays idempotently, and refuses a concurrent
    actor change. Create remains create: no name-based upsert or uniqueness
    policy is introduced.
    """
    result = _create_agent_decision(
        db,
        actor=current_user,
        name=req.name,
        category=req.category,
        description=req.description,
        configuration=req.configuration,
        schedule_config=req.schedule_config,
        operation_id=operation_id,
    )
    _raise_agent_decision(result)
    data = dict(result.get("data") or {})

    # Schedule only on the first verified create; a replay must not schedule
    # a second time.
    if (result.get("status") == "verified"
            and req.schedule_config and req.schedule_config.get("active")):
        from core.scheduler import AgentScheduler
        scheduler = AgentScheduler.get_instance()
        scheduler.schedule_agent(data["agent_id"], req.schedule_config)

    return router.success_response(
        data=data,
        message=f"Custom agent {req.name} created successfully"
    )

@router.put("/{agent_id}")
async def replace_agent(
    agent_id: str,
    req: AgentReplaceRequest,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_MANAGE)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Replace an entire agent resource (RESTful PUT semantics).

    The verified decision binds current authority/scope and exact prior agent
    material, writes one AuditLog receipt, replays idempotently and refuses
    stale or foreign material. The scheduler is updated only after a verified
    commit and only once.
    """
    changes = {
        "name": req.name,
        "description": req.description,
        "category": req.category,
    }
    if req.configuration is not None:
        changes["configuration"] = req.configuration
    if req.schedule_config is not None:
        changes["schedule_config"] = req.schedule_config
    result = _replace_agent_decision(
        db,
        actor=current_user,
        agent_id=agent_id,
        changes=changes,
        operation_id=operation_id,
    )
    _raise_agent_decision(result)
    data = dict(result.get("data") or {})
    data.setdefault("agent_id", agent_id)
    if result.get("status") == "verified" and data.get("schedule_active"):
        try:
            from core.scheduler import AgentScheduler
            scheduler = AgentScheduler.get_instance()
            scheduler.schedule_agent(agent_id, req.schedule_config)
        except Exception as exc:  # noqa: BLE001 — DB replacement committed
            logger.error(
                "Agent replacement committed but scheduler update failed: "
                "agent=%s error_class=%s", agent_id, type(exc).__name__)
    return router.success_response(
        data=data,
        message=f"Agent {req.name} replaced successfully",
    )




@router.post("/{agent_id}/stop")
async def stop_agent(
    agent_id: str,
    operation_id: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Cancel an agent's active tasks in the caller's scope.

    The verified decision binds current authority, exact agent material and a
    durable AuditLog receipt. A replay does not cancel newly started tasks.
    """
    result = await _stop_agent_decision(
        db,
        actor=current_user,
        agent_id=agent_id,
        operation_id=operation_id,
    )
    _raise_agent_decision(result)
    data = result.get("data") or {}
    data.setdefault("agent_id", agent_id)
    return router.success_response(
        data=data,
        message=result.get("message") or "Agent stopped",
    )


def _answer_material_digest(
    answer: Any,
    source: Optional[Dict[str, Any]],
) -> str:
    """Stable digest of the meaningful text plus accepted source material."""
    material = {
        "answer": str(answer or "").strip(),
        "source": source if isinstance(source, dict) and source else None,
    }
    return __import__("hashlib").sha256(
        json.dumps(material, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _frozen_answer_digest(
    snapshot: Dict[str, Any],
    prior_answer: Any = "",
    prior_source: Optional[Dict[str, Any]] = None,
) -> str:
    stored = str(snapshot.get("accepted_answer_sha256") or "")
    if stored:
        return stored
    answer = snapshot.get("accepted_answer")
    if answer is None:
        answer = prior_answer
    source = snapshot.get("information_source")
    if not isinstance(source, dict):
        source = prior_source
    return _answer_material_digest(answer, source)


# ------------------------------------------------ durable wait record CAS
#
# A wait row carries authority in more than its JSON snapshot: workspace,
# tenant, owner, action type and params are all consumed by the answer route
# and the resume bridge. The answer claim therefore compares the physical
# record material, not just ``context_snapshot``. Physical SQL NULL and a
# stored JSON null deserialize to the same Python ``None``, so the null kind
# is selected beside the ORM row and carried into the CAS predicate (the same
# canonical raw-JSON pattern used by the goal write service). This keeps a
# valid Personal/default/null row claimable without treating the two null
# kinds as interchangeable.

_WAIT_SNAPSHOT_BINDING_FIELDS = (
    "job_id",
    "execution_id",
    "run_id",
    "agent_id",
    "workspace_id",
    "tenant_id",
    "actor_id",
    "user_id",
    "correlation_id",
    "question",
    "subject",
)


def _wait_json_material(value: Any, *, sql_null: bool) -> Dict[str, Any]:
    """Freeze one JSON column with its exact physical null kind."""
    if sql_null:
        return {"present": False, "null_kind": "sql_null"}
    if value is None:
        return {"present": False, "null_kind": "json_null"}
    return {"present": True, "value": copy.deepcopy(value)}


def _wait_json_condition(column, material: Dict[str, Any]):
    """The exact prior JSON material, including both null kinds."""
    if material.get("present"):
        return column == material["value"]
    if material.get("null_kind") == "sql_null":
        return column.is_(None)
    # A stored JSON null is JSON text, not SQL NULL. ``IS NULL`` would match
    # zero rows and falsely report a changed wait for unchanged material.
    return column == SAJSON.NULL


def _wait_scalar_condition(column, value: Any):
    return column.is_(None) if value is None else column == value


def _load_wait_record(db: Session, action_id: str):
    """Load the wait row and both JSON null flags in one SELECT.

    The flags are selected with the row so the CAS compares one physical
    snapshot; a second statement could observe a peer transition between the
    value read and the flag read.
    """
    row = db.execute(
        select(
            HITLAction,
            HITLAction.context_snapshot.is_(None).label(
                "context_snapshot_sql_null"),
            HITLAction.params.is_(None).label("params_sql_null"),
        )
        .where(HITLAction.id == str(action_id))
        .execution_options(populate_existing=True)
    ).first()
    if row is None:
        return None
    return row[0], bool(row[1]), bool(row[2])


def _wait_record_material(
    action: HITLAction,
    *,
    context_snapshot_sql_null: bool,
    params_sql_null: bool,
) -> Dict[str, Any]:
    """Every immutable field the answer route/resume consumes, frozen once."""
    return {
        "id": str(action.id or ""),
        "status": str(action.status or ""),
        "action_type": str(action.action_type or ""),
        "agent_id": action.agent_id,
        "workspace_id": action.workspace_id,
        "tenant_id": action.tenant_id,
        "user_id": action.user_id,
        "params": _wait_json_material(
            action.params, sql_null=params_sql_null),
        "context_snapshot": _wait_json_material(
            action.context_snapshot, sql_null=context_snapshot_sql_null),
    }


def _wait_snapshot_binding(snapshot: Any) -> Dict[str, Any]:
    """The server-owned identity inside a wait snapshot.

    Accepted-answer and information-source additions are deliberately absent:
    they are the mutable result of answering, not part of the binding a lost
    CAS may reuse for an idempotent replay.
    """
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    return {
        field: copy.deepcopy(snapshot.get(field))
        for field in _WAIT_SNAPSHOT_BINDING_FIELDS
    }


def _wait_binding_material(
    action: HITLAction,
    *,
    context_snapshot_sql_null: bool,
    params_sql_null: bool,
) -> Dict[str, Any]:
    """Binding-only material for a lost-CAS replay recheck.

    Unlike :func:`_wait_record_material`, this ignores the accepted answer and
    source receipt written by a concurrent exact winner, but keeps every
    scope/owner/job/execution/correlation field an answer must still match.
    """
    snapshot = action.context_snapshot if isinstance(
        action.context_snapshot, dict) else {}
    if context_snapshot_sql_null:
        snapshot_kind = "sql_null"
    elif action.context_snapshot is None:
        snapshot_kind = "json_null"
    else:
        snapshot_kind = "object"
    return {
        "action_type": str(action.action_type or ""),
        "agent_id": action.agent_id,
        "workspace_id": action.workspace_id,
        "tenant_id": action.tenant_id,
        "user_id": action.user_id,
        "params": _wait_json_material(
            action.params, sql_null=params_sql_null),
        "context_snapshot_kind": snapshot_kind,
        "snapshot_binding": _wait_snapshot_binding(snapshot),
    }


def _wait_record_cas_conditions(material: Dict[str, Any]) -> List[Any]:
    """The same conditional UPDATE predicate for the full wait record."""
    return [
        HITLAction.id == material["id"],
        HITLAction.status == HITLActionStatus.PENDING.value,
        HITLAction.action_type == material["action_type"],
        _wait_scalar_condition(HITLAction.agent_id, material["agent_id"]),
        _wait_scalar_condition(
            HITLAction.workspace_id, material["workspace_id"]),
        _wait_scalar_condition(HITLAction.tenant_id, material["tenant_id"]),
        _wait_scalar_condition(HITLAction.user_id, material["user_id"]),
        _wait_json_condition(HITLAction.params, material["params"]),
        _wait_json_condition(
            HITLAction.context_snapshot, material["context_snapshot"]),
    ]


def _wait_actor_authority_condition(snapshot: Any):
    """Current authority for the admitted actor, in the same UPDATE."""
    from core.information_wait import actor_authority_conditions

    snapshot = snapshot if isinstance(snapshot, dict) else {}
    conditions = actor_authority_conditions(
        actor_id=(
            snapshot.get("actor_id") or snapshot.get("user_id") or ""),
        workspace_id=snapshot.get("workspace_id") or "",
        tenant_id=snapshot.get("tenant_id"),
    )
    if not conditions:
        return None
    return exists(select(User.id).where(*conditions))


async def _load_generic_source_payload(
    db: Session,
    user: User,
    reference: Dict[str, Any],
    *,
    target_workspace: str,
    target_tenant: str,
) -> Dict[str, Any]:
    """Resolve and read one already-authorized generic answer source.

    The caller never supplies a filesystem path. Resolution and reading reuse
    the assignment source/authority contract and the existing document/dataset
    readers. The returned content is bounded and provenance is frozen for the
    durable answer snapshot; model prose is never source authority.
    """
    from core.assignment_executor import (
        NeedsContext,
        _dataset_read,
        _document_text_read,
    )
    from core.assignment_resources import (
        AssignmentResourceError,
        resolve_assignment_source,
        resource_binding,
    )

    allowed = {
        "document_id", "ingested_document_id", "dataset_name", "source",
        "external_id", "sheet", "source_version", "kind",
    }
    ref = {key: value for key, value in dict(reference or {}).items()
           if key in allowed and value not in (None, "")}
    if not ref:
        raise HTTPException(
            status_code=422,
            detail={"code": "source_reference_required",
                    "message": "Select an authorized document or dataset."})
    try:
        resolved = resolve_assignment_source(
            db, user, ref, allow_internal=False)
    except AssignmentResourceError as exc:
        raise HTTPException(
            status_code=int(getattr(exc, "status", 409) or 409),
            detail={"code": str(getattr(exc, "code", "source_unavailable")),
                    "message": str(exc)[:500]}) from exc

    resolved_workspace = str(resolved.get("workspace_id") or "")
    resolved_tenant = str(resolved.get("tenant_id") or "")
    expected_workspace = str(target_workspace or "")
    expected_tenant = str(target_tenant or "")
    if (expected_workspace and resolved_workspace
            and resolved_workspace != expected_workspace):
        raise HTTPException(
            status_code=403,
            detail={"code": "source_scope_mismatch",
                    "message": "The selected source is outside this job's "
                               "workspace."})
    if (expected_tenant and resolved_tenant
            and resolved_tenant != expected_tenant):
        raise HTTPException(
            status_code=403,
            detail={"code": "source_scope_mismatch",
                    "message": "The selected source is outside this job's "
                               "tenant scope."})

    binding = resource_binding(resolved)
    context = {
        "workspace_id": expected_workspace or resolved_workspace,
        "tenant_id": expected_tenant or resolved_tenant,
        "employee_id": str(getattr(user, "id", "") or ""),
    }
    kind = str(resolved.get("kind") or "")
    representation = str(resolved.get("representation") or "")
    try:
        if representation == "parquet_frame" or (
                kind == "workbook" and resolved.get("dataset_name")):
            result = await _dataset_read(
                {"resource_binding": binding, "max_rows": 100}, context)
            rows = result.get("rows") or []
            if not rows:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "source_empty",
                            "message": "The selected dataset has no usable rows."})
            content = json.dumps(rows, sort_keys=True, default=str)
            reader = "dataset.read"
        else:
            result = await _document_text_read(
                {"resource_binding": binding,
                 "source_version": str(resolved.get("source_version") or "")},
                context)
            content = str(result.get("text") or "")
            if not content.strip():
                content = json.dumps(
                    result.get("data") or {}, sort_keys=True, default=str)
            reader = "document.text"
    except NeedsContext as exc:
        gap = dict(getattr(exc, "gap", {}) or {})
        raise HTTPException(
            status_code=422,
            detail={"code": str(gap.get("concept") or "source_unavailable"),
                    "message": str(
                        gap.get("question") or exc)[:500]}) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - source read is not model work
        raise HTTPException(
            status_code=422,
            detail={"code": "source_read_failed",
                    "message": f"The selected source could not be read safely: "
                               f"{type(exc).__name__}"}) from exc

    if not content.strip():
        raise HTTPException(
            status_code=422,
            detail={"code": "source_empty",
                    "message": "The selected source has no usable content."})
    if result.get("truncated"):
        raise HTTPException(
            status_code=413,
            detail={"code": "source_too_large",
                    "message": "The selected source is too large for one "
                               "answer. Select a smaller document or a "
                               "specific dataset view."})
    if len(content) > 12000:
        raise HTTPException(
            status_code=413,
            detail={"code": "source_too_large",
                    "message": "The selected source exceeds the bounded "
                               "answer-evidence size. Select a smaller or "
                               "narrower source."})
    verification = result.get("verification") or {}
    if str(verification.get("status") or "") != "verified":
        raise HTTPException(
            status_code=409,
            detail={"code": "source_unverified",
                    "message": "The selected source did not produce a "
                               "verified read receipt."})
    version = str(
        result.get("source_version") or resolved.get("source_version") or "")
    label = str(
        resolved.get("original_file_name") or resolved.get("file_name")
        or resolved.get("dataset_name") or resolved.get("resource_id")
        or "authorized source")
    sheet = str(resolved.get("sheet") or "")
    if sheet:
        label = f"{label} / {sheet}"
    content_hash = __import__("hashlib").sha256(
        content.encode("utf-8")).hexdigest()
    return {
        "reference": ref,
        "resource_id": str(resolved.get("resource_id") or ""),
        "source_version": version,
        "kind": kind or "document",
        "reader": reader,
        "display_label": label[:400],
        "content": content[:12000],
        "content_sha256": content_hash,
        "receipt": {
            "reader": reader,
            "status": "verified",
            "verification": verification,
            "resource_id": str(resolved.get("resource_id") or ""),
            "source_version": version,
            "coverage": dict(result.get("coverage") or {}),
        },
    }


class AgentInformationAnswer(BaseModel):
    answer: str = Field(default="", max_length=8000)
    # Optional typed source answer. Public callers cannot supply paths; the
    # route resolves this through the existing authorized source contract.
    source: Optional[Dict[str, Any]] = None
    # Server-owned wait identity. A job id alone is not enough once a job can
    # wait more than once: an omitted correlation would otherwise answer
    # whichever prerequisite happens to be current, including a NEW one that
    # the same caller has never seen. The job-scoped answer route has no
    # legacy ambiguity obligation; the shared HITL/approvals surface already
    # names its exact action in the path.
    correlation_id: str = Field(..., min_length=1)


@router.post("/{agent_id}/jobs/{job_id}/answer")
async def answer_agent_job_information_wait(
    agent_id: str,
    job_id: str,
    body: AgentInformationAnswer,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Answer one information wait and continue the SAME admitted job.

    The normal HITL approval surface also resumes these waits; this route is
    the actor-scoped input path (members have AGENT_RUN, not AGENT_MANAGE).
    The answer is a fact, never effect approval.
    """
    from core.information_wait import (
        current_reviewer_authority,
        expire_information_wait_if_due,
        is_information_wait_action,
        reviewer_authority_conditions,
    )

    job = db.get(AgentJob, str(job_id))
    if job is None or str(job.agent_id or "") != str(agent_id):
        raise HTTPException(status_code=404, detail="Agent job not found")
    try:
        payload = json.loads(job.result_summary or "{}")
    except (TypeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    action_id = _wait_receipt_action_id(payload)
    if not action_id:
        raise HTTPException(
            status_code=409,
            detail="This agent job is not waiting for information")
    loaded_wait = _load_wait_record(db, action_id)
    if loaded_wait is None:
        raise HTTPException(status_code=404, detail="Information wait not found")
    action, snapshot_sql_null, params_sql_null = loaded_wait
    if not is_information_wait_action(action.action_type):
        raise HTTPException(status_code=404, detail="Information wait not found")
    # Freeze the complete authoritative wait record before any await/read.
    # The answer may resolve a source (an awaited operation); a peer transition
    # during that window must be observed by the claim below, not overwritten
    # from this earlier read.
    frozen_wait = _wait_record_material(
        action,
        context_snapshot_sql_null=snapshot_sql_null,
        params_sql_null=params_sql_null,
    )
    frozen_binding = _wait_binding_material(
        action,
        context_snapshot_sql_null=snapshot_sql_null,
        params_sql_null=params_sql_null,
    )
    snapshot = action.context_snapshot if isinstance(
        action.context_snapshot, dict) else {}
    if (
        str(snapshot.get("job_id") or "") != str(job_id)
        or str(snapshot.get("agent_id") or "") != str(agent_id)
        or str(snapshot.get("execution_id")
               or snapshot.get("run_id") or "")
        != str(payload.get("execution_id")
               or payload.get("dispatch_execution_id") or "")
    ):
        raise HTTPException(
            status_code=409,
            detail="The answer does not match this job's current wait")
    # Bootstrap users may store NULL/empty while admitted waits use the
    # effective Personal Edition default. Real workspace IDs stay exact.
    if resolve_workspace_id(action) != resolve_workspace_id(current_user):
        raise HTTPException(status_code=404, detail="Information wait not found")
    if (
        action.tenant_id is not None
        and getattr(current_user, "tenant_id", None) is not None
        and str(action.tenant_id) != str(current_user.tenant_id)
    ):
        raise HTTPException(status_code=404, detail="Information wait not found")
    wait_actor = str(
        snapshot.get("actor_id") or snapshot.get("user_id")
        or action.user_id or "")
    # A real proxy (answerer != admitted owner) must currently be an admin.
    # The same-actor case keeps the established admitted-owner actor authority
    # path, including its existing 409 refusal semantics.
    proxy_reviewer = bool(wait_actor) and wait_actor != str(current_user.id)
    if proxy_reviewer:
        from core.security.rbac import user_meets_role

        if not user_meets_role(current_user, UserRole.ADMIN):
            raise HTTPException(
                status_code=403,
                detail="Only the waiting actor or an admin may answer this wait")
    # Re-read the ACTUAL proxy reviewer from SQL before any source await. The
    # dependency object may be stale, and the approved answer must remain a
    # decision by a currently authorized reviewer, not only by the admitted
    # owner. The raw fields are frozen for the same UPDATE as the wait claim.
    # The admitted owner is already bound by the actor-authority condition.
    reviewer_state = None
    if proxy_reviewer:
        reviewer_state, reviewer_reason = current_reviewer_authority(
            db,
            reviewer_id=current_user.id,
            admitted_actor_id=wait_actor,
            workspace_id=str(snapshot.get("workspace_id") or ""),
            tenant_id=snapshot.get("tenant_id"),
            proxy_role=UserRole.ADMIN,
        )
        if reviewer_reason:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": reviewer_reason,
                    "message": "Reviewer authority is no longer valid.",
                })
    expected_correlation = str(
        snapshot.get("correlation_id")
        or (action.params or {}).get("correlation_id") or "")
    if body.correlation_id is not None and (
        not expected_correlation
        or str(body.correlation_id) != expected_correlation
    ):
        raise HTTPException(
            status_code=409,
            detail="The answer correlation does not match this wait")

    # The absolute deadline is enforced BEFORE any source read, wait-row
    # approval or model dispatch. A late reply is a truthful 409 expiry, not
    # "changed concurrently", and an already-expired row is never resurrected.
    deadline_due = _deadline_passed(payload)
    action_expired = (
        str(action.status or "") == HITLActionStatus.EXPIRED.value)
    if deadline_due or action_expired:
        expire_information_wait_if_due(action, db_session=db)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "information_wait_expired",
                "message": (
                    "The owner-set deadline for this job passed before the "
                    "information arrived. No further work was started; "
                    "review the deadline or start a new authorized run."),
                "deadline": payload.get("deadline"),
            },
        )

    if str(action.status or "") == HITLActionStatus.REJECTED.value:
        raise HTTPException(status_code=409, detail="This information wait was rejected")

    accepted_source: Optional[Dict[str, Any]] = None
    if body.source:
        accepted_source = await _load_generic_source_payload(
            db,
            current_user,
            dict(body.source),
            target_workspace=str(snapshot.get("workspace_id") or ""),
            target_tenant=str(snapshot.get("tenant_id") or ""),
        )
    effective_answer = body.answer.strip() or (
        str(accepted_source.get("display_label") or "")
        if accepted_source else "")
    if not effective_answer:
        raise HTTPException(
            status_code=422,
            detail={"code": "answer_or_source_required",
                    "message": "Provide a text answer or select an authorized "
                               "source."})

    # The source read above is an await. Revalidate the absolute deadline
    # before recording consent so an answer accepted across the boundary is
    # never stored as accepted.
    if _deadline_passed(payload):
        expire_information_wait_if_due(action, db_session=db)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "information_wait_expired",
                "message": (
                    "The owner-set deadline for this job passed while the "
                    "answer was being prepared. No consent was recorded and "
                    "no further work was started."),
                "deadline": payload.get("deadline"),
            },
        )

    incoming_digest = _answer_material_digest(
        effective_answer, accepted_source)
    if str(action.status or "") == HITLActionStatus.APPROVED.value:
        # An exact replay is idempotent only while the complete authoritative
        # record is unchanged. Digest equality alone would let a foreign or
        # retargeted wait reuse an earlier accepted review.
        reloaded = _load_wait_record(db, action_id)
        if reloaded is None:
            raise HTTPException(
                status_code=409,
                detail="This information wait was already decided")
        current, current_snapshot_sql_null, current_params_sql_null = reloaded
        if _wait_record_material(
                current,
                context_snapshot_sql_null=current_snapshot_sql_null,
                params_sql_null=current_params_sql_null) != frozen_wait:
            raise HTTPException(
                status_code=409,
                detail="This information wait changed concurrently; "
                       "reload the authoritative state")
        if proxy_reviewer:
            _current_reviewer, current_reviewer_reason = (
                current_reviewer_authority(
                    db,
                    reviewer_id=current_user.id,
                    admitted_actor_id=wait_actor,
                    workspace_id=str(snapshot.get("workspace_id") or ""),
                    tenant_id=snapshot.get("tenant_id"),
                    proxy_role=UserRole.ADMIN,
                ))
            if current_reviewer_reason:
                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": current_reviewer_reason,
                        "message": "Reviewer authority is no longer valid.",
                    })
        current_snapshot = (
            current.context_snapshot
            if isinstance(current.context_snapshot, dict) else {})
        current_source = current_snapshot.get("information_source") if (
            isinstance(current_snapshot.get("information_source"), dict)
        ) else None
        prior_digest = _frozen_answer_digest(
            current_snapshot, str(current.user_feedback or ""), current_source)
        if prior_digest != incoming_digest:
            raise HTTPException(
                status_code=409,
                detail="A different answer material was already accepted "
                       "for this wait")
    else:
        frozen_snapshot = dict(snapshot)
        frozen_snapshot["accepted_answer"] = effective_answer
        frozen_snapshot["accepted_answer_sha256"] = incoming_digest
        if accepted_source is not None:
            frozen_snapshot["information_source"] = accepted_source
        update_values: Dict[str, Any] = {
            "status": HITLActionStatus.APPROVED.value,
            "user_feedback": effective_answer,
            "reviewed_by": str(current_user.id),
            "reviewed_at": datetime.datetime.now(),
            "context_snapshot": frozen_snapshot,
        }
        # CAS on the complete observed authoritative wait record, not just
        # id/status/snapshot. A peer scope/owner/params change between the
        # read and this claim must leave the peer row intact and create zero
        # effects. The admitted actor's current authority is part of the same
        # UPDATE, so a move/deactivation committed before the claim is
        # observed by the write statement itself.
        conditions = _wait_record_cas_conditions(frozen_wait)
        authority_condition = _wait_actor_authority_condition(snapshot)
        if authority_condition is not None:
            conditions.append(authority_condition)
        if reviewer_state is not None:
            conditions.append(exists(
                select(User.id).where(
                    *reviewer_authority_conditions(reviewer_state))))
        claimed = db.execute(
            update(HITLAction)
            .where(*conditions)
            .values(**update_values))
        if claimed.rowcount != 1:
            db.rollback()
            reloaded = _load_wait_record(db, action_id)
            if reloaded is None:
                raise HTTPException(
                    status_code=409,
                    detail="This information wait was already decided")
            current, current_snapshot_sql_null, current_params_sql_null = (
                reloaded)
            current_binding = _wait_binding_material(
                current,
                context_snapshot_sql_null=current_snapshot_sql_null,
                params_sql_null=current_params_sql_null,
            )
            if current_binding != frozen_binding:
                raise HTTPException(
                    status_code=409,
                    detail="This information wait changed concurrently; "
                           "reload the authoritative state")
            if proxy_reviewer:
                _current_reviewer, current_reviewer_reason = (
                    current_reviewer_authority(
                        db,
                        reviewer_id=current_user.id,
                        admitted_actor_id=wait_actor,
                        workspace_id=str(snapshot.get("workspace_id") or ""),
                        tenant_id=snapshot.get("tenant_id"),
                        proxy_role=UserRole.ADMIN,
                    ))
                if current_reviewer_reason:
                    raise HTTPException(
                        status_code=403,
                        detail={
                            "code": current_reviewer_reason,
                            "message": "Reviewer authority is no longer valid.",
                        })
            current_snapshot = (
                current.context_snapshot
                if isinstance(current.context_snapshot, dict) else {})
            current_digest = _frozen_answer_digest(
                current_snapshot,
                str(current.user_feedback or ""),
                current_snapshot.get("information_source")
                if isinstance(current_snapshot.get("information_source"), dict)
                else None,
            )
            if str(current.status or "") != (
                    HITLActionStatus.APPROVED.value):
                if str(current.status or "") == (
                        HITLActionStatus.EXPIRED.value):
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "code": "information_wait_expired",
                            "message": (
                                "The owner-set deadline for this job passed "
                                "before the answer could be accepted."),
                            "deadline": payload.get("deadline"),
                        },
                    )
                raise HTTPException(
                    status_code=409,
                    detail="This information wait changed concurrently; "
                           "reload the authoritative state")
            if current_digest != incoming_digest:
                raise HTTPException(
                    status_code=409,
                    detail="A different answer material was already accepted "
                           "for this wait")
        else:
            db.commit()

    resume = await resume_information_wait_action(
        action_id,
        approved=True,
        answer=effective_answer,
        reviewer_id=str(current_user.id),
        bind=db.get_bind(),
        correlation_id=body.correlation_id,
    )
    if not resume.get("resumed"):
        current = _job_outcome_projection(job_id, db.get_bind())
        if (
            resume.get("reason") == "information_wait_expired"
            or (
                current is not None
                and current.get("reason") == "wait_deadline_exceeded"
            )
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "information_wait_expired",
                    "message": (
                        "The owner-set deadline for this job passed before "
                        "the answer could be accepted. No further work was "
                        "started."),
                    "deadline": payload.get("deadline"),
                },
            )
        if resume.get("reason") == "wrong_correlation":
            raise HTTPException(
                status_code=409,
                detail="The answer correlation does not match this wait")
        if (
            current is not None
            and current["job_status"] == AgentJobStatus.SUCCESS.value
        ):
            replay_data = {
                "agent_id": agent_id,
                "job_id": job_id,
                "execution_id": current.get("execution_id"),
                "job_status": current["job_status"],
                "already_resumed": True,
            }
            resource = payload.get("resource_binding")
            if isinstance(resource, dict) and resource.get("coordination_operation_id"):
                from core.canvas_coordination_execution import coordination_result_for_viewer
                # The child may have settled before its parent join was lost.
                # Exact accepted-answer replay reconciles only that original
                # group, never the settled child or caller-supplied work.
                coordination = {"status": "unavailable", "do_not_repeat": True,
                                "requires_reconciliation": True}
                if resume.get("reason") == "job_not_waiting_for_this_answer":
                    try:
                        from core.canvas_coordination_execution import continue_after_information_wait
                        joined = await continue_after_information_wait(
                            bind=db.get_bind(), actor_id=wait_actor,
                            agent_id=agent_id, job_id=job_id,
                            execution_id=current.get("execution_id"))
                        if joined is not None:
                            coordination = joined
                    except Exception as exc:
                        logger.warning("Original coordination replay unavailable: error_class=%s",
                                       type(exc).__name__)
                public_coordination = coordination_result_for_viewer(
                    coordination, actor_id=wait_actor, viewer_id=current_user.id)
                if public_coordination is not None:
                    replay_data["coordination"] = public_coordination
            return router.success_response(
                data=replay_data,
                message="This information wait was already resumed",
            )
        raise HTTPException(
            status_code=409,
            detail=(
                resume.get("reason")
                or resume.get("status")
                or "The job is no longer waiting for this answer"),
        )

    current = _job_outcome_projection(job_id, db.get_bind()) or {}
    data = {
        "agent_id": agent_id,
        "job_id": job_id,
        "execution_id": current.get("execution_id")
        or resume.get("execution_id"),
        "job_status": current.get("job_status")
        or resume.get("job_status"),
        "outcome": current.get("outcome"),
        "reason": current.get("reason"),
        "next_action": current.get("next_action"),
        "requires_reconciliation": current.get(
            "requires_reconciliation", False),
        "resumed": True,
    }
    if resume.get("coordination") is not None:
        data["coordination"] = resume["coordination"]
    if current.get("wait_receipt") is not None:
        data["wait_receipt"] = current["wait_receipt"]
    if data["job_status"] in _JOB_WAITING_STATUSES:
        return JSONResponse(
            status_code=202,
            content=router.success_response(
                data=data,
                message="The agent is waiting for another required fact"),
        )
    if data["job_status"] == AgentJobStatus.SUCCESS.value:
        data["result"] = _public_execution_result(
            resume.get("result"))
        return router.success_response(
            data=data, message="Agent execution completed")
    return _execution_error_response(
        status_code=(
            503 if data["requires_reconciliation"] else 409),
        code=(
            "AGENT_EXECUTION_UNCERTAIN"
            if data["requires_reconciliation"]
            else "AGENT_EXECUTION_NOT_SUCCESSFUL"),
        message=_public_outcome_message(current) if current else (
            "The resumed agent run did not succeed"),
        data=data,
    )


def _load_owned_agent_job(db: Session, current_user: User, agent_id: str, job_id: str):
    """Resolve the exact job and its current admitted owner."""
    bind = db.get_bind()
    job = db.get(AgentJob, str(job_id))
    if job is None or str(job.agent_id or "") != str(agent_id):
        raise HTTPException(status_code=404, detail="Agent job not found")
    # Re-read the principal: a token must not preserve a role, workspace or
    # active flag that changed since issuance. The persisted row is authority.
    persisted = (
        db.query(User)
        .filter(User.id == str(current_user.id))
        .populate_existing()
        .first()
    )
    if (
        persisted is None
        or str(getattr(persisted, "status", "") or "") != UserStatus.ACTIVE.value
        or getattr(persisted, "is_active", None) is False
        or not RBACService.check_permission(persisted, Permission.AGENT_VIEW)
        or not RBACService.check_permission(persisted, Permission.AGENT_RUN)
    ):
        raise HTTPException(
            status_code=403, detail="Not authorized to read this agent job")
    actor_id = str(persisted.id)
    try:
        payload = json.loads(job.result_summary or "{}")
    except (TypeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    operation_id = str(payload.get("operation_id") or "").strip()
    execution_id = str(
        payload.get("execution_id")
        or payload.get("dispatch_execution_id") or "").strip()
    # The current authenticated user is not authority for an admitted run.
    # Require the original admission receipt to name this exact job/agent and
    # this caller; legacy jobs without a receipt are not readable here.
    if not operation_id:
        raise HTTPException(status_code=404, detail="Agent job not found")
    receipt = _admission_receipt_metadata(
        bind,
        job_id=job_id,
        agent_id=agent_id,
        actor_id=actor_id,
        operation_id=operation_id,
    )
    if receipt is None:
        raise HTTPException(status_code=404, detail="Agent job not found")
    namespace = _trusted_execution_context(
        bind,
        agent_id=agent_id,
        job_id=job_id,
        actor_id=actor_id,
        execution_id=execution_id,
    )
    if namespace is None or not _job_read_scope_allows(
            persisted, namespace):
        raise HTTPException(status_code=404, detail="Agent job not found")
    return job, persisted, payload, namespace, execution_id


class AgentInformationCancellation(BaseModel):
    correlation_id: str = Field(min_length=1, max_length=120)


@router.post("/{agent_id}/jobs/{job_id}/cancel")
async def cancel_agent_job_information_wait(
    agent_id: str,
    job_id: str,
    cancellation: AgentInformationCancellation,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Cancel exactly the admitted actor's unanswered information wait."""
    from core.models import AgentExecution

    job, actor, payload, namespace, execution_id = _load_owned_agent_job(
        db, current_user, agent_id, job_id)
    response = {"agent_id": agent_id, "job_id": job_id, "job_status": "cancelled"}
    if (
        job.status == "cancelled"
        and payload.get("cancelled_wait_correlation_id") == cancellation.correlation_id
    ):
        return router.success_response(data=response)

    wait = _public_information_wait(
        payload, bind=db.get_bind(), job_id=job_id, agent_id=agent_id,
        execution_id=execution_id, namespace=namespace)
    if (job.status not in _JOB_WAITING_STATUSES or not wait or not wait["can_answer"]
            or wait["correlation_id"] != cancellation.correlation_id):
        raise HTTPException(status_code=409, detail="This information wait changed")

    loaded = _load_wait_record(db, wait["id"])
    if loaded is None:
        raise HTTPException(status_code=409, detail="This information wait changed")
    action, snapshot_sql_null, params_sql_null = loaded
    snapshot = action.context_snapshot if isinstance(action.context_snapshot, dict) else {}
    binding = _wait_snapshot_binding(snapshot)
    if any(str(binding.get(key) or "") != value for key, value in (
        ("job_id", job_id), ("agent_id", agent_id), ("execution_id", execution_id),
        ("actor_id", str(actor.id)), ("correlation_id", cancellation.correlation_id),
        ("workspace_id", str(namespace.get("workspace_id") or "")),
        ("tenant_id", str(namespace.get("tenant_id") or "")),
    )) or any(
        value is not None and str(value) != str(expected)
        for value, expected in (
            (action.workspace_id, namespace.get("workspace_id")),
            (action.tenant_id, namespace.get("tenant_id")),
            (action.user_id, actor.id),
        )
    ):
        raise HTTPException(status_code=409, detail="This information wait changed")
    authority = _wait_actor_authority_condition(snapshot)
    if authority is None:
        raise HTTPException(status_code=403, detail="Not authorized to cancel this wait")
    material = _wait_record_material(
        action, context_snapshot_sql_null=snapshot_sql_null, params_sql_null=params_sql_null)
    ended_at = datetime.datetime.now(timezone.utc)
    raw_summary = job.result_summary
    raw_status = job.status
    payload.update({
        "finished": True,
        "waiting": False,
        "status": "cancelled",
        "outcome": "cancelled",
        "reason": "information_wait_cancelled",
        "next_action": "none",
        "requires_reconciliation": False,
        "cancelled_wait_correlation_id": cancellation.correlation_id,
    })
    try:
        decision = db.execute(
            update(HITLAction)
            .where(*_wait_record_cas_conditions(material), authority)
            .values(status=HITLActionStatus.REJECTED.value, reviewed_by=str(actor.id),
                    reviewed_at=ended_at, user_feedback="Information wait cancelled"))
        if decision.rowcount != 1:
            raise HTTPException(status_code=409, detail="This information wait changed")
        cancelled = db.execute(
            update(AgentJob)
            .where(AgentJob.id == job_id, AgentJob.agent_id == agent_id,
                   AgentJob.status == raw_status, AgentJob.result_summary == raw_summary,
                   authority)
            .values(status="cancelled", end_time=ended_at,
                    result_summary=json.dumps(payload, sort_keys=True)))
        if cancelled.rowcount != 1:
            raise HTTPException(status_code=409, detail="This information wait changed")
        execution = db.execute(
            update(AgentExecution)
            .where(AgentExecution.id == execution_id, AgentExecution.agent_id == agent_id,
                   AgentExecution.workspace_id == namespace["workspace_id"],
                   AgentExecution.tenant_id == namespace["tenant_id"],
                   AgentExecution.status == "waiting", authority)
            .values(status="cancelled", completed_at=ended_at))
        if execution.rowcount != 1:
            raise HTTPException(status_code=409, detail="This information wait changed")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return router.success_response(data=response)


@router.get("/{agent_id}/jobs/{job_id}")
async def read_agent_job(
    agent_id: str,
    job_id: str,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Read one admitted job's current state for its own actor.

    This is a pure read: it never claims the job, settles a wait, dispatches a
    continuation or invokes a model.  The exact admitted actor, job, agent,
    execution and frozen workspace/tenant are re-verified from durable rows;
    a peer, a wrong scope or a forged/legacy identity resolves as not found.
    Only status/outcome/next action, the exact currently-open question, a
    pending action-approval presence flag and the public result are projected.
    """
    job, persisted, payload, namespace, execution_id = _load_owned_agent_job(
        db, current_user, agent_id, job_id)
    bind = db.get_bind()
    actor_id = str(persisted.id)

    projection = _job_outcome_projection(job_id, bind)
    if projection is None:
        raise HTTPException(status_code=404, detail="Agent job not found")
    job_status = str(projection.get("job_status") or "")
    data: Dict[str, Any] = {
        "agent_id": agent_id,
        "job_id": str(job_id),
        "execution_id": (
            str(projection.get("execution_id"))
            if projection.get("execution_id") else None),
        "job_status": job_status,
        "outcome": projection.get("outcome"),
        "reason": projection.get("reason"),
        "next_action": projection.get("next_action"),
        "requires_reconciliation": bool(
            projection.get("requires_reconciliation")),
    }
    if payload.get("deadline") is not None:
        data["deadline"] = str(payload.get("deadline"))
    if payload.get(_WAITING_SINCE_FIELD) is not None:
        data["waiting_since"] = str(payload.get(_WAITING_SINCE_FIELD))
        data["waiting_age_seconds"] = _waiting_age_seconds(payload)
    if payload.get("deadline") is not None:
        data["deadline_passed"] = _deadline_passed(payload)
    if job_status in _JOB_WAITING_STATUSES:
        wait = _public_information_wait(
            payload,
            bind=bind,
            job_id=str(job_id),
            agent_id=str(agent_id),
            execution_id=execution_id,
            namespace=namespace,
        )
        action_approval_wait = _wait_is_action_approval(projection)
        if wait is not None:
            data["wait"] = wait
        if action_approval_wait:
            if _has_pending_action_approval(
                bind=bind,
                job_id=str(job_id),
                agent_id=str(agent_id),
                execution_id=execution_id,
                namespace=namespace,
                actor_id=actor_id,
                action_id=_wait_receipt_action_id(payload) or None,
            ):
                # A durable action approval is not a question. It keeps the
                # same waiting lifecycle and is reviewed through the existing
                # Approvals surface; no answer form is exposed for it.
                data["pending_action_approval"] = True
                data["can_review_pending_action_approval"] = (
                    RBACService.check_permission(
                        persisted, Permission.AGENT_MANAGE))
                data["next_action"] = "await_approval"
            else:
                # A stale/settled/foreign approval is not an open question.
                data["next_action"] = "review_execution"
                data["wait_unavailable"] = True
        elif wait is not None:
            data["next_action"] = "await_information"
        else:
            # A legacy verified wait without the explicit producer
            # ``awaiting_approval`` outcome is not an action approval. When
            # the information question is missing or cannot be verified,
            # keep the durable status truthful, do not expose a question,
            # and fall back to reviewing the execution.
            data["next_action"] = "review_execution"
            data["wait_unavailable"] = True
    elif job_status == AgentJobStatus.SUCCESS.value:
        result = _durable_public_result(
            bind,
            str(data.get("execution_id") or ""),
            agent_id=str(agent_id),
            namespace=namespace,
        )
        if result is not None:
            data["result"] = result
            if result.get('output_complete') is False:
                data.update(result_status='summary_only', requires_reconciliation=True,
                    next_action='review_original_result', do_not_repeat=True)
        else:
            data.update(result_status='unavailable', requires_reconciliation=True,
                next_action='reconcile_original_result', do_not_repeat=True)
    elif job_status == AgentJobStatus.RUNNING.value:
        # A running job may also have one durable human decision pending.
        # This is a read-only presence flag; the job status and lifecycle
        # ownership stay unchanged.
        if _has_pending_action_approval(
            bind=bind,
            job_id=str(job_id),
            agent_id=str(agent_id),
            execution_id=execution_id,
            namespace=namespace,
            actor_id=actor_id,
        ):
            data["pending_action_approval"] = True
            data["can_review_pending_action_approval"] = (
                RBACService.check_permission(
                    persisted, Permission.AGENT_MANAGE))
    return router.success_response(
        data=data,
        message="Agent job state retrieved",
    )
