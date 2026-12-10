"""Auto-Dev review routes — the supervisor surface for the evolution
harness (Memento skills + AlphaEvolver tool mutations).

Journey gap closed (2026-09-02): the harness now auto-proposes fixes when a
hire's tool errors repeat (ReflectionEngine → AlphaEvolver/Memento), and
tool-error signals accumulate on executions — but there was no API and no UI
to SEE pending candidates or tool-error patterns, let alone approve them.
Pending candidates without a review surface are exactly the "silent
auto-deploy" risk the capability gate exists to prevent.

Lifecycle honored:
  - SkillCandidate: pending → validated (approve) / rejected → promoted via
    the existing skill promote flow (api/skill_routes /promote).
    ``POST /skills/{id}/apply`` applies the reviewed prompt skill; the
    separate ``POST /skills/{id}/apply-executable`` applies a benign reviewed
    deterministic computation whose registry rows stay bound to the exact
    review revision + workspace and execute only through the Docker sandbox.
  - Machine validation writes ``validated`` too (sandbox pass), so that status
    is NOT proof of human review. GET /candidates reports ``apply_eligible``
    from the recorded review binding (scope + material); the explicit
    /skills/{id}/apply route remains the authority.
  - ToolMutation: pending → approved / rejected (sandbox validation can run
    separately via AlphaEvolverEngine.sandbox_execute_mutation).
  - GET /tool-errors aggregates the structured tool_error entries recorded
    by the integration chokepoint, so a supervisor sees WHICH tool keeps
    failing for their hire before deciding on a candidate.
"""
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from core.agent_access import agent_reader_scope, execution_reader_condition, scoped_agent_for_scope
from core.audit_access import AuditAccessDenied, authoritative_actor
from core.auto_dev.models import SkillCandidate, ToolMutation
from core.auth import get_current_tenant, get_current_user
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.evolution_review_write_service import review_tool_mutation
from core.models import (
    AgentExecution,
    AgentFeedEvent,
    AgentRegistry,
    Tenant,
    User,
    UserRole,
)
from core.reviewed_improvement import (
    ReviewedSkillCommitUnknown,
    ReviewedSkillDecisionError,
    review_skill_candidate_decision,
    apply_reviewed_skill,
    claim_skill_review_snapshot,
    create_reviewed_skill_replacement,
    replacement_activation_context,
    replacement_eligibility,
    reviewed_instructions,
    skill_review_material_snapshot,
    skill_review_view_version,
    review_binding,
    review_eligibility,
    review_revision,
    review_revision_predicate,
)
from core.reviewed_executable import assess_benign_code
from core.rbac_service import Permission, RBACService
from core.security.rbac import require_role, role_level
from core.skill_retrieval_service import parse_reviewed_applicability

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/autodev", tags=["Auto-Dev Review"])


def _iso(dt: Any) -> Optional[str]:
    return dt.isoformat() if dt else None


def _applicability_summary(scope: Any) -> Dict[str, Any]:
    """Normalize a recorded scope for display without exposing its subject.

    Absence is handled by the caller (the summary key is omitted). A present
    payload that the canonical parser rejects is reported as ``unavailable`` so
    the UI cannot mistake malformed data for global applicability.
    """
    parsed = parse_reviewed_applicability(scope)
    if parsed is None:
        return {
            "state": "unavailable",
            "subject_required": False,
            "dimensions": {},
        }
    subject, dimensions = parsed
    return {
        "state": "usable",
        "subject_required": subject is not None,
        "dimensions": {
            name: sorted(values) for name, values in dimensions.items()
        },
    }




def _raise_tool_mutation_error(result: Dict[str, Any]) -> None:
    """Map the verified-write result to the existing HTTP error surface."""
    status = str(result.get("status") or "")
    if status == "refused":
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
    if status == "conflict":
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
    if status == "not_applied":
        raise HTTPException(
            status_code=int(result.get("http_status") or 409),
            detail={
                "error": {
                    "code": result.get("error_code")
                    or "TOOL_MUTATION_TRANSACTION_ROLLED_BACK",
                    "message": result.get("error")
                    or "The decision did not apply.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
            },
        )
    if status in ("committed_unverified", "effect_unknown"):
        code = (
            "TOOL_MUTATION_EFFECT_UNKNOWN"
            if status == "effect_unknown"
            else "TOOL_MUTATION_COMMITTED_UNVERIFIED")
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": code,
                    "message": result.get("message")
                    or "The decision outcome is uncertain.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
                "target_id": result.get("target_id"),
            },
        )


def _candidate_agent(
    db: Session, tenant: Tenant, current_user: User, candidate: Any,
) -> AgentRegistry:
    """Authorize the candidate's CURRENT employee and return it.

    Tenant filtering alone is not workspace authority. TEAM_LEAD and
    WORKSPACE_ADMIN may only review/apply employees in their own workspace;
    ADMIN+ may operate across the tenant (explicit tenant-admin policy).
    """
    if candidate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Candidate not found")
    if not candidate.agent_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="candidate has no target employee")
    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == candidate.agent_id).first()
    if agent is None or str(agent.tenant_id) != str(tenant.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidate target employee not found")
    if role_level(getattr(current_user, "role", None)) < role_level(UserRole.ADMIN):
        if str(getattr(current_user, "workspace_id", "") or "") != str(
                agent.workspace_id or ""):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Reviewer workspace does not own this employee; "
                    "cross-workspace review is not permitted"))
    return agent


def _apply_error_status(exc: ValueError) -> int:
    """Map reviewed-apply refusals to HTTP statuses."""
    message = str(exc)
    if message.startswith(
            ("applying_authority_changed", "workspace_mismatch",
             "reviewed_executable_workspace_mismatch")):
        return status.HTTP_403_FORBIDDEN
    if message.startswith("executable_policy_rejected"):
        return 422
    if message.startswith(
            ("reviewed_receipt_unverified", "candidate_not_reviewed", "stale_review",
             "candidate_state_conflict", "package_conflict",
             "reviewed_executable_not_approved",
             "reviewed_executable_artifact_changed",
             "reviewed_executable_scope_required")):
        return status.HTTP_409_CONFLICT
    return status.HTTP_400_BAD_REQUEST


@router.get("/candidates")
async def list_candidates(
    agent_id: Optional[str] = None,
    status: str = "pending",
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Status-scoped Auto-Dev proposals for the reviewer's scope.

    Skill items also report the review state so the UI cannot mistake machine
    validation (sandbox ``validated``) for human approval:
    ``reviewed`` says a human review binding exists; ``apply_eligible`` says
    that binding still matches the CURRENT scope and material. Machine-validated
    candidates keep ``reviewed=False`` and stay in the list so they can be sent
    through ``/skills/{id}/approve``; approving also refreshes a stale binding.
    The signal is advisory only — ``/apply`` re-checks and stays authoritative.

    ``reviewed_instructions`` returns the prompt text a reviewer saw, and
    ``replacement_eligible`` is true only for a promoted prompt whose review
    binding still matches and whose installed package is active in the target
    workspace. Both are presentation signals; ``/replacement`` re-checks.

    Optional ``applicability_summary`` is derived from ``failure_pattern`` when
    the worker recorded a scope. The raw scope is not returned: the summary
    carries only a display state, whether a subject is required, and the
    canonical validated dimension values. The field is omitted for legacy
    records so the UI can distinguish "never recorded" from a malformed or
    otherwise unavailable scope.
    """
    tenant_id = str(tenant.id)

    items: List[Dict[str, Any]] = []

    skill_q = db.query(SkillCandidate).filter(
        SkillCandidate.tenant_id == tenant_id,
        SkillCandidate.validation_status == status,
    )
    if agent_id:
        skill_q = skill_q.filter(SkillCandidate.agent_id == agent_id)
    if role_level(getattr(current_user, "role", None)) < role_level(UserRole.ADMIN):
        if not getattr(current_user, "workspace_id", None):
            skill_q = skill_q.filter(False)
        else:
            skill_q = skill_q.join(
                AgentRegistry, AgentRegistry.id == SkillCandidate.agent_id,
            ).filter(AgentRegistry.workspace_id == str(current_user.workspace_id))
    skill_rows = (
        skill_q.order_by(SkillCandidate.created_at.desc()).limit(50).all())

    # One lookup for the CURRENT target workspace. A moved or missing employee
    # makes an old review binding inapplicable (the apply route refuses it).
    agent_ids = {str(c.agent_id) for c in skill_rows if c.agent_id}
    agent_workspaces: Dict[str, str] = {}
    if agent_ids:
        agent_workspaces = {
            str(row.id): str(row.workspace_id or "")
            for row in db.query(
                AgentRegistry.id, AgentRegistry.workspace_id,
            ).filter(
                AgentRegistry.id.in_(agent_ids),
                AgentRegistry.tenant_id == tenant_id,
            )
        }

    replacement_context = replacement_activation_context(
        db, skill_rows, tenant_id=tenant_id)

    for c in skill_rows:
        workspace_id = agent_workspaces.get(str(c.agent_id or ""), "")
        eligibility = review_eligibility(
            c, tenant_id=tenant_id, workspace_id=workspace_id)
        executable = assess_benign_code(c.generated_code)
        failure_pattern = (
            c.failure_pattern if isinstance(c.failure_pattern, dict) else {})
        item = {
            "kind": "skill",
            "id": str(c.id),
            "agent_id": str(c.agent_id) if c.agent_id else None,
            "name": c.skill_name,
            "description": c.skill_description or "",
            "failure": failure_pattern.get("failure_summary") or "",
            "code": c.generated_code or "",
            "code_complete": True,
            "review_version": skill_review_view_version(c, tenant_id=tenant_id,
                workspace_id=workspace_id),
            "reviewed_instructions": reviewed_instructions(c),
            "status": c.validation_status,
            "created_at": _iso(c.created_at),
            "executable_eligibility": {
                "eligible": executable["eligible"],
                "reasons": executable["reasons"],
                "entrypoint": executable["entrypoint"],
            },
            **eligibility,
            **replacement_eligibility(
                c, tenant_id=tenant_id, workspace_id=workspace_id,
                activation=replacement_context),
        }
        # Optional reviewed scope comes from the worker contract. Keep a
        # present-but-unusable payload visible as an unavailable summary (the
        # UI must not treat it as globally applicable), while legacy records
        # simply omit the field. Never expose the raw scope or its subject.
        if "applicability" in failure_pattern:
            item["applicability_summary"] = _applicability_summary(
                failure_pattern.get("applicability"))
        items.append(item)

    # Tool mutations are tenant-scoped (no agent_id column) and never go
    # through the typed skill apply step, so they are not apply-eligible.
    mut_q = db.query(ToolMutation).filter(
        ToolMutation.tenant_id == tenant_id,
        ToolMutation.sandbox_status == status,
    )
    for m in mut_q.order_by(ToolMutation.created_at.desc()).limit(50):
        items.append({
            "kind": "mutation",
            "id": str(m.id),
            "agent_id": None,
            "name": m.tool_name,
            "description": f"Proposed fix for recurring tool failure in {m.tool_name}",
            "failure": (m.execution_error or "")[:300],
            "code": (m.mutated_code or "")[:2000],
            "status": m.sandbox_status,
            "created_at": _iso(m.created_at),
            "apply_eligible": False,
        })

    items.sort(key=lambda x: x["created_at"] or "", reverse=True)
    return router.success_response(data={"candidates": items, "count": len(items),
        "review_context": {"principal_id": str(current_user.id),
                           "tenant_id": tenant_id,
                           "workspace_id": getattr(current_user, "workspace_id", None)}})


def _rollback_skill_review_safely(db):
    """Cleanup cannot replace the original safe uncertainty/refusal response."""
    try:
        db.rollback()
    except Exception:
        pass


def _skill_review_entry(db, tenant, current_user, candidate_id):
    """Read the review snapshot without exposing DB diagnostics at the API."""
    try:
        actor_id = str(current_user.id)
        candidate = db.query(SkillCandidate).filter(
            SkillCandidate.id == candidate_id,
            SkillCandidate.tenant_id == str(tenant.id),
        ).populate_existing().first()
        observed = skill_review_material_snapshot(candidate, db)
        agent = _candidate_agent(db, tenant, current_user, candidate)
        return actor_id, candidate, observed, agent
    except HTTPException:
        raise
    except ValueError:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=409, detail="candidate changed during review snapshot") from None
    except Exception:
        try:
            _rollback_skill_review_safely(db)
        except Exception:
            pass
        raise HTTPException(status_code=503, detail={
            "error": {"code": "REVIEW_SNAPSHOT_UNAVAILABLE",
                      "message": "Refresh the current review before deciding."},
            "verification": {"effect": "none", "status": "unavailable"},
        }) from None


@router.post("/skills/{candidate_id}/approve")
async def approve_skill_candidate(
    candidate_id: str,
    operation_id: Optional[str] = None,
    expected_review_version: Optional[str] = None,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Reviewer approval binds the exact prompt material being reviewed.

    Approval does not apply anything. The binding is what ``apply`` later
    re-checks, so a material change after this point needs fresh review.
    """
    actor_id, candidate, observed_material, agent = _skill_review_entry(
        db, tenant, current_user, candidate_id)
    try:
        data = review_skill_candidate_decision(
            db, candidate, actor_id=actor_id, tenant_id=str(tenant.id),
            workspace_id=str(agent.workspace_id), observed_material=observed_material,
            decision="approve", operation_id=operation_id,
            expected_review_version=expected_review_version)
    except ReviewedSkillDecisionError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=exc.http_status, detail=exc.detail) from None
    except ValueError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=_apply_error_status(exc), detail=str(exc)) from None
    return router.success_response(data=data, message="Skill candidate reviewed and validated; application is a separate explicit step")


@router.post("/skills/{candidate_id}/apply")
async def apply_skill_candidate(
    candidate_id: str,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Explicitly apply a REVIEWED candidate as a typed prompt skill.

    Pending candidates are refused. Generated executable code is not applied;
    only the typed skill metadata/instructions are written and registered.
    """
    candidate = db.query(SkillCandidate).filter(
        SkillCandidate.id == candidate_id,
        SkillCandidate.tenant_id == str(tenant.id),
    ).first()
    agent = _candidate_agent(db, tenant, current_user, candidate)
    workspace_id = str(agent.workspace_id or "")
    if not workspace_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="target employee has no workspace")
    try:
        result = await apply_reviewed_skill(
            db, candidate, tenant_id=str(tenant.id),
            workspace_id=workspace_id, reviewer_id=str(current_user.id))
    except ReviewedSkillCommitUnknown as exc:
        raise HTTPException(status_code=503, detail=exc.detail) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=_apply_error_status(exc), detail=str(exc)) from exc
    return router.success_response(
        data=result,
        message=(
            "Reviewed skill applied as a typed prompt skill"
            if not result.get("already_applied")
            else "Reviewed skill was already applied"),
    )


@router.post("/skills/{candidate_id}/apply-executable")
async def apply_executable_skill_candidate(
    candidate_id: str,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Explicitly apply a REVIEWED candidate as a benign executable skill.

    Separate from ``/apply`` so the prompt-only flow stays the default and the
    regression control.  This route refuses pending/unreviewed candidates,
    refuses code outside the benign deterministic policy, and binds the exact
    reviewed revision/digests and reviewed tenant/workspace/employee into the
    registry package.  Execution is still the ordinary ``POST /api/skills/
    execute`` path backed by the Docker sandbox.
    """
    candidate = db.query(SkillCandidate).filter(
        SkillCandidate.id == candidate_id,
        SkillCandidate.tenant_id == str(tenant.id),
    ).first()
    agent = _candidate_agent(db, tenant, current_user, candidate)
    workspace_id = str(agent.workspace_id or "")
    if not workspace_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="target employee has no workspace")
    try:
        result = await apply_reviewed_skill(
            db, candidate, tenant_id=str(tenant.id),
            workspace_id=workspace_id, reviewer_id=str(current_user.id),
            executable=True)
    except ReviewedSkillCommitUnknown as exc:
        raise HTTPException(status_code=503, detail=exc.detail) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=_apply_error_status(exc), detail=str(exc)) from exc
    return router.success_response(
        data=result,
        message=(
            "Reviewed candidate applied as a bound executable skill"
            if not result.get("already_applied")
            else "Reviewed executable skill was already applied"),
    )


@router.post("/skills/{candidate_id}/replacement")
async def create_skill_replacement_draft(
    candidate_id: str,
    payload: Dict[str, Any] = Body(...),
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Draft a pending, prompt-only replacement for an applied prompt skill.

    The request carries the reviewer's corrected instructions plus the exact
    ``review_version`` observed on the promoted candidate. This route creates
    only a new pending candidate; review and application remain the existing
    explicit ``/approve`` and ``/apply`` steps.
    """
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "INVALID_REPLACEMENT_REQUEST",
                              "message": "A replacement request body is required."}})
    instructions = payload.get("instructions")
    expected_review_version = payload.get("expected_review_version")
    operation_id = payload.get("operation_id")
    if (not isinstance(instructions, str) or not instructions.strip()
            or not isinstance(expected_review_version, str)
            or not isinstance(operation_id, str) or not operation_id):
        raise HTTPException(
            status_code=422,
            detail={"error": {
                "code": "INVALID_REPLACEMENT_REQUEST",
                "message": ("instructions, expected_review_version and "
                            "operation_id are required strings."),
            }})

    actor_id, candidate, observed, agent = _skill_review_entry(
        db, tenant, current_user, candidate_id)
    try:
        data = create_reviewed_skill_replacement(
            db, candidate, actor_id=actor_id, tenant_id=str(tenant.id),
            workspace_id=str(agent.workspace_id), observed_material=observed,
            instructions=instructions,
            expected_review_version=expected_review_version,
            operation_id=operation_id)
    except ReviewedSkillDecisionError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=exc.http_status, detail=exc.detail) from None
    except ValueError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(
            status_code=_apply_error_status(exc), detail=str(exc)) from None
    return router.success_response(
        data=data,
        message=("Replacement draft created; approval and application remain "
                 "separate explicit steps"))


@router.post("/skills/{candidate_id}/reject")
async def reject_skill_candidate(
    candidate_id: str,
    operation_id: Optional[str] = None,
    expected_review_version: Optional[str] = None,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    actor_id, candidate, observed_material, agent = _skill_review_entry(
        db, tenant, current_user, candidate_id)
    try:
        data = review_skill_candidate_decision(
            db, candidate, actor_id=actor_id, tenant_id=str(tenant.id),
            workspace_id=str(agent.workspace_id), observed_material=observed_material,
            decision="reject", operation_id=operation_id,
            expected_review_version=expected_review_version)
    except ReviewedSkillDecisionError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=exc.http_status, detail=exc.detail) from None
    except ValueError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=_apply_error_status(exc), detail=str(exc)) from None
    return router.success_response(data=data, message="Skill candidate rejected")


@router.put("/skills/{candidate_id}/applicability")
async def revise_skill_applicability(
    candidate_id: str,
    applicability: Dict[str, Any] = Body(...),
    operation_id: str = Query(...),
    expected_review_version: str = Query(...),
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Correct a pending/validated lesson's reviewed scope only.

    The canonical payload is validated by retrieval's parser and committed as
    one decision receipt. The candidate returns to ``pending`` while retaining
    its revision counter, so apply stays unavailable until a fresh explicit
    approval binds the corrected material as the next revision.
    """
    actor_id, candidate, observed_material, agent = _skill_review_entry(
        db, tenant, current_user, candidate_id)
    try:
        data = review_skill_candidate_decision(
            db, candidate, actor_id=actor_id, tenant_id=str(tenant.id),
            workspace_id=str(agent.workspace_id), observed_material=observed_material,
            decision="revise_applicability", operation_id=operation_id,
            expected_review_version=expected_review_version,
            applicability=applicability)
    except ReviewedSkillDecisionError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=exc.http_status, detail=exc.detail) from None
    except ValueError as exc:
        _rollback_skill_review_safely(db)
        raise HTTPException(status_code=_apply_error_status(exc), detail=str(exc)) from None
    return router.success_response(
        data=data,
        message=("Reviewed applicability corrected; approval is a separate "
                 "explicit step"))


@router.post("/mutations/{mutation_id}/approve")
async def approve_tool_mutation(
    mutation_id: str,
    operation_id: Optional[str] = None,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    result = review_tool_mutation(
        db,
        actor=current_user,
        tenant_id=str(tenant.id),
        mutation_id=mutation_id,
        decision="approved",
        operation_id=operation_id,
    )
    _raise_tool_mutation_error(result)
    return router.success_response(
        data=result.get("data"),
        message=result.get("message") or "Tool mutation approved",
    )


@router.post("/mutations/{mutation_id}/reject")
async def reject_tool_mutation(
    mutation_id: str,
    operation_id: Optional[str] = None,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(require_role(UserRole.TEAM_LEAD)),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    result = review_tool_mutation(
        db,
        actor=current_user,
        tenant_id=str(tenant.id),
        mutation_id=mutation_id,
        decision="rejected",
        operation_id=operation_id,
    )
    _raise_tool_mutation_error(result)
    return router.success_response(
        data=result.get("data"),
        message=result.get("message") or "Tool mutation rejected",
    )


@router.get("/guidance")
async def list_guidance(
    limit: int = 10,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Latest Auto-Dev guidance for the tenant: tool-error patterns and
    pending-fix proposals (the durable copy of the websocket pings)."""
    from core.auto_dev.guidance import EVENT_TYPE

    events = (
        db.query(AgentFeedEvent)
        .filter(
            AgentFeedEvent.tenant_id == str(tenant.id),
            AgentFeedEvent.event_type == EVENT_TYPE,
        )
        .order_by(AgentFeedEvent.timestamp.desc())
        .limit(max(1, min(limit, 50)))
        .all()
    )
    items = [
        {
            "id": str(e.id),
            "agent_id": str(e.agent_id),
            "kind": ((e.data or {}).get("kind") or "info"),
            "title": e.message,
            "detail": ((e.data or {}).get("detail") or ""),
            "importance": e.importance,
            "timestamp": _iso(e.timestamp),
        }
        for e in events
    ]
    return router.success_response(data={"guidance": items, "count": len(items)})


@router.get("/tool-errors")
async def list_tool_errors(
    agent_id: str,
    limit: int = 20,
    tenant: Tenant = Depends(get_current_tenant),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Recent tool-error patterns for one agent — aggregated from the
    structured entries the integration chokepoint records on executions.
    This is what tells a supervisor WHICH tool keeps failing before they
    review a proposed fix."""
    with db.no_autoflush:
        try:
            actor = authoritative_actor(db, current_user)
        except AuditAccessDenied as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
        if not RBACService.check_permission(actor, Permission.AGENT_VIEW):
            raise HTTPException(status_code=403, detail="Agent view permission required")
        scope = agent_reader_scope(actor)
        if scoped_agent_for_scope(db, scope, agent_id) is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        executions = (
            db.query(AgentExecution)
            .filter(
                AgentExecution.agent_id == agent_id,
                execution_reader_condition(scope),
            )
            .order_by(AgentExecution.started_at.desc())
            .limit(max(1, min(limit, 100)))
            .all()
        )
    agg: Dict[str, Dict[str, Any]] = {}
    for ex in executions:
        for err in (ex.metadata_json or {}).get("tool_errors") or []:
            if not isinstance(err, dict):
                continue
            sig = str(err.get("signature") or f"{err.get('service')}.{err.get('action')}")
            entry = agg.setdefault(
                sig,
                {"signature": sig, "count": 0, "last_error": "", "last_seen": ""},
            )
            entry["count"] += 1
            if entry["last_seen"] < str(err.get("at") or ""):
                entry["last_seen"] = str(err.get("at") or "")
                entry["last_error"] = str(err.get("error") or "")[:300]

    items = sorted(agg.values(), key=lambda x: (x["count"], x["last_seen"]), reverse=True)
    return router.success_response(data={"tool_errors": items, "count": len(items)})

