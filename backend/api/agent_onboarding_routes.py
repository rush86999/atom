"""
Employee-friendly agent onboarding and automation suggestions.

Design goal (per Brennan Machinery product direction):
- ANY employee (not just admins) can create an agent by describing the job
  in plain language. The guided factory designs the agent; it always starts
  at STUDENT maturity so it is spoon-fed until it graduates.
- Workflow automation suggestions are mined from real workspace history.
- Autonomous agents can use the same endpoint on their own behalf,
  gated by their trust policy / maturity: if governance denies, an HITL
  approval is created (pause-and-ask, never silent failure).
"""

import logging
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.agent_decision_write_service import create_agent as _create_agent_decision
from core.auth import User, get_current_user
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.guided_automation_service import (
    GUIDED_CREATE_REVIEW_SCHEMA,
    get_automation_suggestion_service,
    get_guided_agent_factory,
    guided_create_review_digest,
)
from core.models import AgentRegistry, AgentStatus, UserRole
from core.personal_scope import resolve_tenant_id, resolve_workspace_id
from core.service_factory import ServiceFactory

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/agents", tags=["Agent Onboarding"])

# Students are ROLE-based by design: the role (template specialty or
# category) decides the curriculum topics the student starts mastering and
# which workspace events are relevant to observe. "general" is the fallback
# for generic students, who observe everything but start with no curriculum.
ROLE_CURRICULUM = {
    "finance_analyst": ["invoices", "reconciliation", "expense_analysis", "budget_tracking"],
    "sales_assistant": ["lead_scoring", "crm_sync", "email_outreach", "deal_management"],
    "ops_coordinator": ["inventory", "order_tracking", "vendor_management", "logistics"],
    "hr_assistant": ["onboarding", "policy_lookup", "leave_tracking"],
    "procurement_specialist": ["po_extraction", "draft_orders", "integration_sync"],
    "knowledge_analyst": ["knowledge_ingestion", "research", "summarization"],
    "marketing_analyst": ["campaign_tracking", "content_calendar", "social_media"],
}


def _role_for(blueprint: dict) -> str:
    """Template specialty if the blueprint used one, else category."""
    template = blueprint.get("template")
    if template and template != "custom":
        return template
    return (blueprint.get("category") or "general").lower()


class GuidedAgentRequest(BaseModel):
    """Plain-language agent creation request — one required field."""

    goal: str = Field(min_length=5, max_length=2000, description="What should this agent do, in plain language")
    context: Optional[str] = Field(None, max_length=4000, description="Optional extra context (tools, examples, constraints)")
    schedule_config: Optional[Dict[str, Any]] = None
    # Set when an AGENT (not a human employee) is creating on its own behalf.
    acting_agent_id: Optional[str] = None


class SuggestionCreateRequest(BaseModel):
    """Create a workflow/agent directly from a suggestion."""

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    trigger: Optional[str] = None
    steps: Optional[list] = None


@router.post("/guided", status_code=201)
async def create_guided_agent(
    req: GuidedAgentRequest,
    operation_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create an agent from a plain-language goal. Available to any employee.

    No AGENT_MANAGE permission required — this is the self-serve on-ramp.
    The generated agent always starts at STUDENT maturity (guided/HITL-gated)
    regardless of who created it.

    When `acting_agent_id` is set, an agent is creating this helper itself:
    its trust policy decides create-now vs. HITL approval. AUTONOMOUS agents
    create directly; lower maturities get a pending approval instead.
    """
    workspace_id = getattr(current_user, "workspace_id", None) or "default"
    tenant_id = getattr(current_user, "tenant_id", None) or "default"

    # --- Design the agent from the goal ---
    factory = get_guided_agent_factory()
    blueprint = await factory.design_agent(goal=req.goal, context=req.context)

    configuration = blueprint.get("configuration") or {}
    if not isinstance(configuration, dict):
        configuration = {}
    # Role-based student: the role drives curriculum and observation
    # relevance; learning contract declares both pathways (teacher +
    # observation), and the Atom meta agent is the designated teacher.
    role = _role_for(blueprint)
    configuration["role"] = role
    configuration["learning"] = {
        "teacher_agent_id": "atom_main",
        "pathways": ["teacher", "observation"],
        "curriculum": ROLE_CURRICULUM.get(role, []),
    }

    # --- Trust/maturity gate for agent-initiated creation ---
    if req.acting_agent_id:
        governance = ServiceFactory.get_governance_service(db, workspace_id=workspace_id, tenant_id=tenant_id)
        visible_agents = {
            agent.id: agent for agent in governance.list_agents()
        }
        acting_agent = visible_agents.get(req.acting_agent_id)
        if (
            acting_agent is None
            or resolve_tenant_id(acting_agent) != str(tenant_id)
        ):
            raise HTTPException(
                status_code=404, detail="Acting agent not found")
        decision = await governance.can_perform_action_async(
            agent_id=req.acting_agent_id,
            action_type="create_agent",
        )
        allowed = decision.get("allowed", False) if isinstance(decision, dict) else bool(decision)
        if not allowed:
            reason = (decision.get("reason") if isinstance(decision, dict) else None) or "Trust policy requires human approval for agent creation"
            created_by = str(getattr(current_user, "id", "unknown"))
            review_params = {
                "schema": GUIDED_CREATE_REVIEW_SCHEMA,
                "goal": req.goal,
                "context": req.context,
                "name": blueprint["name"],
                "description": blueprint.get("description"),
                "category": blueprint["category"],
                "capabilities": blueprint.get("capabilities"),
                "configuration": configuration,
                "template": blueprint.get("template"),
                "schedule_config": req.schedule_config,
                "acting_agent_id": req.acting_agent_id,
                "created_by_user": created_by,
                "tenant_id": tenant_id,
                "workspace_id": workspace_id,
            }
            review_params["review_digest"] = guided_create_review_digest(
                review_params)
            hitl_action_id = None
            try:
                hitl_action_id = governance.request_approval(
                    agent_id=req.acting_agent_id,
                    action_type="create_agent",
                    params=review_params,
                    reason=reason,
                    execution_context={
                        "workspace_id": workspace_id,
                        "tenant_id": tenant_id,
                        "actor_id": created_by,
                        "user_id": created_by,
                    },
                    user_id=created_by,
                )
            except Exception as e:
                logger.error(f"Failed to create HITL action for guided agent creation: {e}")
            # 202 Accepted: creation is queued behind human review, not done.
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=202,
                content=router.success_response(
                    data={
                        "status": "pending_approval",
                        "hitl_action_id": hitl_action_id,
                        "reason": reason,
                    },
                    message="Agent creation requires human approval — request queued for review",
                ),
            )

    parent_authority = None
    if req.acting_agent_id:
        # Generation may await. Read the exact acting-agent material after it
        # returns; the create transaction conditionally claims this snapshot,
        # so a peer move/demote/delete after this read loses the claim instead
        # of creating a child with stale authority.
        parent_row = (
            db.query(AgentRegistry)
            .filter(AgentRegistry.id == req.acting_agent_id)
            .populate_existing()
            .first()
        )
        if parent_row is None:
            raise HTTPException(
                status_code=404, detail="Acting agent not found")
        expected_workspace = (
            "default" if str(workspace_id) == "default"
            else str(workspace_id))
        if (
            str(resolve_workspace_id(parent_row)) != expected_workspace
            or resolve_tenant_id(parent_row) != str(tenant_id)
        ):
            raise HTTPException(
                status_code=404, detail="Acting agent not found")
        parent_authority = {
            "id": str(parent_row.id),
            "tenant_id": parent_row.tenant_id,
            "workspace_id": parent_row.workspace_id,
            "status": parent_row.status,
            "confidence_score": parent_row.confidence_score,
            "enabled": parent_row.enabled,
            "last_exam_id": parent_row.last_exam_id,
            "configuration": parent_row.configuration,
            "capabilities": parent_row.capabilities,
        }

    result = _create_agent_decision(
        db,
        actor=current_user,
        name=blueprint["name"],
        category=blueprint["category"],
        description=blueprint.get("description"),
        configuration=configuration,
        schedule_config=req.schedule_config,
        # Server-owned student qualification contract: the caller cannot
        # submit status/confidence/user/scope, and the generated blueprint
        # cannot choose them either.
        confidence_score=0.1,
        user_id=str(getattr(current_user, "id", "unknown")),
        parent_agent_id=req.acting_agent_id,
        parent_authority=parent_authority,
        capabilities=blueprint.get("capabilities"),
        minimum_role=UserRole.GUEST,
        authority_label="GUIDED_CREATE",
        operation_id=operation_id,
    )
    from api.agent_routes import _raise_agent_decision

    _raise_agent_decision(result)
    data = dict(result.get("data") or {})

    # A followup effect only after the first verified create; replay must not
    # schedule the same agent a second time.
    if (
        result.get("status") == "verified"
        and req.schedule_config
        and req.schedule_config.get("active")
    ):
        try:
            from core.scheduler import AgentScheduler
            AgentScheduler.get_instance().schedule_agent(
                data["agent_id"], req.schedule_config)
        except Exception as e:
            logger.warning(
                f"Failed to schedule guided agent {data['agent_id']}: {e}")

    return router.success_response(
        data={
            "agent_id": data["agent_id"],
            "name": data.get("agent_name") or blueprint["name"],
            "category": data.get("category") or blueprint["category"],
            "template": blueprint.get("template"),
            "maturity": data.get("agent_status") or AgentStatus.STUDENT.value,
            "created_by": "agent" if req.acting_agent_id else "employee",
            "operation_id": data.get("operation_id"),
            "audit_id": data.get("audit_id"),
            "verification": data.get("verification"),
        },
        message=(
            f"Agent '{data.get('agent_name') or blueprint['name']}' created "
            "— it starts as a STUDENT and learns with guidance"),
    )


@router.get("/automation-suggestions")
async def get_automation_suggestions(
    limit: int = Query(5, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Suggest workflow automations based on this workspace's real history.

    Mines frequent manual agent runs, frequently human-approved actions, and
    existing workflow volume, then proposes automations ranked by evidence.
    """
    workspace_id = getattr(current_user, "workspace_id", None) or "default"
    tenant_id = getattr(current_user, "tenant_id", None) or "default"

    service = get_automation_suggestion_service()
    result = await service.generate_suggestions(db, workspace_id=workspace_id, tenant_id=tenant_id, limit=limit)
    return router.success_response(
        data=result,
        message=f"{len(result.get('suggestions', []))} automation suggestions generated from workspace history",
    )


# ---------------------------------------------------------------------------
# Maturity guidance: users need to know when an agent will be useful
# ---------------------------------------------------------------------------

MATURITY_LEVELS_USER_GUIDE = [
    {
        "level": "student",
        "title": "Student — learning the ropes",
        "what_it_can_do": "Watch, search, read, and summarize. It learns from every task: the Atom meta agent teaches it and it observes what gets approved in your workspace.",
        "what_it_cannot_do": "Nothing that changes anything — no sending, creating, or updating. Expect to spoon-feed it.",
        "useful_for": "Not directly useful yet — it is building context. Days, not weeks, if you give it feedback.",
    },
    {
        "level": "intern",
        "title": "Intern — drafts and suggests",
        "what_it_can_do": "Analyze, draft, recommend, and propose. It can prepare emails, reports, and workflow suggestions for your review.",
        "what_it_cannot_do": "Execute anything on its own — every draft needs your click.",
        "useful_for": "Useful as a preparation assistant: saves drafting time immediately.",
    },
    {
        "level": "supervised",
        "title": "Supervised — executes with your approval",
        "what_it_can_do": "Create, update, send, and schedule — but each consequential action pauses for your approval (one tap to approve or reject).",
        "what_it_cannot_do": "Act unattended; destructive actions still require review.",
        "useful_for": "Genuinely useful day-to-day: it does the work, you keep the keys.",
    },
    {
        "level": "autonomous",
        "title": "Autonomous — runs on its own",
        "what_it_can_do": "Full execution including workflows, on a schedule or triggered by events, with full audit logging.",
        "what_it_cannot_do": "Nothing is hidden — every action remains auditable, and guardrails can restrict it any time.",
        "useful_for": "Set-and-forget automation; this is when the agent pays for itself.",
    },
]

_LEVEL_ORDER = ["student", "intern", "supervised", "autonomous"]
_ADVANCEMENT = {
    "student": "Complete training sessions, then request a scoped capability qualification review. A human-reviewed held-out work receipt is required before INTERN; confidence alone never promotes.",
    "intern": "25+ quality episodes with <20% human intervention, constitutional score ≥ 0.85, and a scoped capability qualification review for the next tier.",
    "supervised": "50+ quality episodes with very low intervention rate, plus a scoped capability qualification review for AUTONOMOUS.",
}


@router.get("/maturity-guide")
async def get_maturity_guide(
    current_user: User = Depends(get_current_user),
):
    """Plain-language guide to agent maturity levels so users know what to
    expect and when an agent becomes useful."""
    return router.success_response(
        data={"levels": MATURITY_LEVELS_USER_GUIDE},
        message="Agent maturity guide",
    )


@router.get("/{agent_id}/maturity-guide")
async def get_agent_maturity_guide(
    agent_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Personalized readiness report for one agent: where it is, what it can
    do today, and exactly what advances it to the next level."""
    # Reuse the ordinary agent-read authority and scope. The module is imported
    # lazily to avoid a router import cycle; the helpers themselves remain the
    # single source of current-principal/tenant/workspace policy.
    from api.agent_routes import _authoritative_reader, _scoped_agent

    actor = _authoritative_reader(db, current_user)
    agent = _scoped_agent(db, actor, agent_id)
    if agent is None:
        raise router.error_response(
            error_code="AGENT_NOT_FOUND",
            message=f"Agent {agent_id} not found",
            status_code=404,
        )

    status = (agent.status or "student").lower()
    config = agent.configuration if isinstance(agent.configuration, dict) else {}
    learning = config.get("learning", {}) if isinstance(config.get("learning"), dict) else {}
    log = learning.get("log", []) or []
    confidence = float(agent.confidence_score or 0.0)

    # Example capabilities per complexity band, drawn from the governance
    # ladder so the guide never drifts from actual enforcement.
    from core.agent_governance_service import AgentGovernanceService
    bands = {1: [], 2: [], 3: [], 4: []}
    for action, complexity in AgentGovernanceService.ACTION_COMPLEXITY.items():
        if len(bands[complexity]) < 5:
            bands[complexity].append(action)
    maturity_idx = _LEVEL_ORDER.index(status) if status in _LEVEL_ORDER else 0

    # Mastery progress from the pedagogy framework (safe on missing config)
    from core.agent_pedagogy import PedagogicalFramework
    mastery = PedagogicalFramework(db).get_mastery_report(agent)

    next_level = _LEVEL_ORDER[maturity_idx + 1] if maturity_idx + 1 < len(_LEVEL_ORDER) else None
    learning_ceiling = 0.45
    at_ceiling = confidence >= learning_ceiling

    readiness = {
        "ready_for_graduation_review": at_ceiling,
        "confidence": round(confidence, 3),
        "confidence_needed_for_training_review": learning_ceiling,
        "note": (
            "Learning is capped here on purpose — a training session and a "
            "scoped capability qualification review confer maturity; learning "
            "alone never does."
        ) if at_ceiling else (
            f"{round((learning_ceiling - confidence) / 0.01)} more observations "
            f"(or {round((learning_ceiling - confidence) / 0.05)} lessons) roughly reach the review threshold."
        ),
    }

    assessment = None
    if next_level:
        try:
            from core.agent_graduation_service import (
                evaluate_qualification_gate,
            )

            assessment = evaluate_qualification_gate(db, agent, next_level)
        except Exception as exc:  # pragma: no cover — never 500 the guide
            assessment = {
                "allowed": False, "required": True,
                "state": "configuration_required",
                "message": str(exc)[:500],
            }

    # Scoped runtime ceiling: an agent-wide career tier stays intact; these
    # never-autonomous baskets only force human review for matching tasks.
    try:
        from core.autonomy_policy import never_autonomous_diagnostics

        runtime_ceiling = never_autonomous_diagnostics(
            db,
            str(current_user.id),
            tenant_id=getattr(current_user, "tenant_id", None),
            workspace_id=getattr(current_user, "workspace_id", None),
        )
        runtime_ceiling["career_level"] = status
    except Exception as exc:  # pragma: no cover — never 500 the guide
        runtime_ceiling = {
            "career_level": status,
            "scope": "user",
            "never_autonomous_rules": [],
            "note": (
                "Task-basket policy could not be read; existing maturity "
                f"behavior is unchanged ({str(exc)[:120]})."),
        }

    return router.success_response(
        data={
            "agent_id": agent.id,
            "agent_name": agent.name,
            "current_level": status,
            "level_guide": next(g for g in MATURITY_LEVELS_USER_GUIDE if g["level"] == status),
            "what_it_can_do_today": {
                "complexity_band": maturity_idx + 1,
                "example_actions": bands.get(maturity_idx + 1, []),
            },
            "learning_progress": {
                "role": config.get("role", "general"),
                "curriculum": learning.get("curriculum", []),
                "lessons_from_teacher": sum(1 for e in log if e.get("source") == "teacher"),
                "observations": sum(1 for e in log if e.get("source") == "observation"),
                "pathways_used": learning.get("pathways_used", []),
            },
            "mastery": mastery,
            "readiness": readiness,
            "assessment": assessment,
            "runtime_ceiling": runtime_ceiling,
            "next_level": next_level,
            "how_to_advance": _ADVANCEMENT.get(status, "Top maturity level reached."),
        },
        message=f"{agent.name} is a {status.upper()} — see readiness for what comes next",
    )


class TeachRequest(BaseModel):
    """A mentor lesson delivered to a STUDENT agent."""

    lesson: str = Field(min_length=5, max_length=4000, description="The lesson, correction, or worked example")
    topic: Optional[str] = Field(None, max_length=200)
    # TASK-DEFINED REVIEW SCHEMA (2026-10-26): the task's policy supplies the
    # decision choices its assessments may use. The platform never hardcodes a
    # business vocabulary; a review is certified against THESE choices.
    decision_options: Optional[List[str]] = Field(
        None, max_length=20,
        description="Task-defined decision labels (e.g. approve/deny/request-more-info)",
    )
    applies_to: Optional[List[str]] = Field(
        None, max_length=8,
        description="Artifact outputs this lesson governs: email/document/presentation/spreadsheet",
    )
    format_spec: Optional[Dict[str, Any]] = Field(
        None,
        description="Validated output-specific formatting requirements (not inferred from references)",
    )
    conditions: Optional[Dict[str, Any]] = Field(
        None,
        description="Optional recipient/task_scope conditions for an artifact-specific exception",
    )
    context: Optional[Dict[str, Any]] = Field(
        None,
        description="Declared task context for applicability (topic, location, population, source version, ...)",
    )
    # The canvas the lesson was taught from (TrainingPanel on /canvas/{id}).
    # When present the endpoint snapshots the canvas (name, app, content
    # digest) into the lesson entry, so every later retrieval — chat turn,
    # canvas edit plan, task execution — knows what the lesson is about.
    canvas_id: Optional[str] = Field(None, max_length=64)
    # When an AGENT delivers the lesson (vs a human supervisor). The agent
    # must pass the teach_student governance check and be a qualified mentor
    # for the student's role (same-category senior, or atom_main for
    # system/Meta students).
    acting_agent_id: Optional[str] = None
    # Installation Adaptation Plan (Phase 3): also capture the lesson as a
    # structured PLAYBOOK draft (process steps + question templates) —
    # opt-in so ordinary style lessons don't spawn process objects. Drafts
    # wait for supervisor approval via /api/playbooks/{id}/approve.
    as_playbook: bool = False
    playbook_canvas_type: Optional[str] = None
    # SCOPE. "global" (default) = standing guidance for ALL of this agent's
    # work — chat, canvas edits, every task and goal. "goal" = true only while
    # working ``goal_id`` (a deal-specific instruction taught from the goal-run
    # page): it rides that goal's decisions, never leaks into unrelated work.
    # Entries written before scope existed read as global.
    scope: Optional[str] = Field(None, description='"global" (default) or "goal"')
    goal_id: Optional[str] = Field(
        None, max_length=64,
        description="Required when scope='goal' — the goal this lesson is true for",
    )


@router.post("/{agent_id}/teach")
async def teach_agent(
    agent_id: str,
    req: TeachRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Deliver a mentor lesson to a STUDENT agent (the spoon-feeding channel).

    Humans (supervisors/employees) can always teach — that IS the guidance.
    Agents must pass governance (teach_student is level-1: any active
    maturity) AND be a qualified mentor for the student's role, mirroring
    StudentTrainingService._find_mentor: a same-category SUPERVISED+ senior
    with verified success episodes, or atom_main for system/Meta students.
    """
    workspace_id = getattr(current_user, "workspace_id", None) or "default"
    tenant_id = getattr(current_user, "tenant_id", None) or "default"

    if req.acting_agent_id:
        governance = ServiceFactory.get_governance_service(db, workspace_id=workspace_id, tenant_id=tenant_id)
        decision = await governance.can_perform_action_async(
            agent_id=req.acting_agent_id,
            action_type="teach_student",
        )
        allowed = decision.get("allowed", False) if isinstance(decision, dict) else bool(decision)
        if not allowed:
            reason = (decision.get("reason") if isinstance(decision, dict) else None) or "Teaching not permitted"
            raise router.error_response(
                error_code="TEACH_NOT_PERMITTED",
                message=reason,
                status_code=403,
            )

        # Role-specific mentorship: a mentor must have done the student's job.
        from core.student_training_service import StudentTrainingService
        student = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).first()
        if not student:
            raise router.error_response(
                error_code="AGENT_NOT_FOUND", message=f"Agent {agent_id} not found", status_code=404
            )
        mentor = StudentTrainingService(db)._find_mentor(student)
        if not mentor or mentor.id != req.acting_agent_id:
            raise router.error_response(
                error_code="NOT_A_QUALIFIED_MENTOR",
                message=(
                    f"Agent {req.acting_agent_id} is not a qualified mentor for a "
                    f"{student.category or 'general'} student — mentors must be "
                    "same-category seniors with verified success episodes "
                    "(atom_main mentors system/Meta students)."
                ),
                status_code=403,
            )

    if req.format_spec is not None and "payment_policies" in req.format_spec:
        from core.artifact_teaching import normalize_artifact_teaching
        _normalized = normalize_artifact_teaching(
            req.applies_to, req.format_spec, req.conditions or {})
        _errors, _unsupported = _normalized["errors"], _normalized["unsupported"]
        _policies = (_normalized["format_spec"] or {}).get("payment_policies")
        if _errors or _unsupported or not _policies:
            _issues = ([f"errors: {_errors}"] if _errors else []) + (
                [f"unsupported: {_unsupported}"] if _unsupported else []) + (
                [] if _policies else ["payment_policies missing after normalization"])
            raise router.error_response(error_code="INVALID_PAYMENT_POLICIES", status_code=422,
                message="Invalid payment_policies format specification — " + "; ".join(_issues))

    from core.student_learning_service import deliver_teacher_lesson

    # Best-effort capture of the canvas the lesson was taught on (right
    # panel) — None when the canvas is missing; never blocks the teach.
    def _capture_playbook_draft():
        """Playbook Journey P2: turn the lesson into a structured playbook
        draft (source=taught). Fault-isolated — a capture failure never
        fails the teach; returns the row id or None."""
        try:
            from core.playbook_service import PlaybookService

            row = PlaybookService(db, tenant_id=tenant_id, workspace_id=workspace_id).create_from_teach(
                req.lesson, agent_id=str(current_user.id),
                trigger_canvas_type=req.playbook_canvas_type,
            )
            return row.id
        except Exception as pb_err:
            logger.debug(f"teach playbook capture skipped: {pb_err}")
            return None

    # One shared composite for every teaching surface (this endpoint and the
    # chat teaching channel in core/chat_teaching.py), so a lesson means the
    # same thing wherever it was taught: student pedagogy + training-session
    # filing, or the status-independent standing journal for everyone else.
    delivery = deliver_teacher_lesson(
        db, agent_id, req.lesson,
        topic=req.topic,
        canvas_id=req.canvas_id,
        teacher_agent_id=req.acting_agent_id or "human_supervisor",
        scope="goal" if req.scope == "goal" and req.goal_id else "global",
        goal_id=req.goal_id,
        decision_options=req.decision_options,
        applies_to=req.applies_to,
        format_spec=req.format_spec,
        conditions=req.conditions,
        context=req.context,
        workspace_id=workspace_id,
    )
    delivery_status = delivery.get("status")

    if delivery_status == "agent_not_found":
        raise router.error_response(
            error_code="AGENT_NOT_FOUND", message=f"Agent {agent_id} not found", status_code=404
        )

    # The teaching-point handle lets the caller address the lesson it just
    # created (the Training tab's journal, and the chat confirmation card's
    # inline Undo). ``entry`` is the appended log row, whose ``id`` is the
    # stable handle ``delete_teaching_point`` resolves.
    _entry = delivery.get("entry")
    _point_id = _entry.get("id") if isinstance(_entry, dict) else None
    # Echo the scope that was actually stored so the caller can confirm
    # "this goal only" vs "all of this agent's work" honestly.
    _scope_payload = (
        {"scope": (_entry.get("scope") or "global"),
         "goal_id": _entry.get("goal_id")}
        if isinstance(_entry, dict) else {}
    )
    _format_payload = (
        {
            "applies_to": list(_entry.get("applies_to") or []),
            "format_spec": dict(_entry.get("format_spec") or {}),
            "conditions": dict(_entry.get("conditions") or {}),
            "context": dict(_entry.get("context") or {}),
            "teaching_revision": _entry.get("revision") or 1,
            "unsupported_format_keys": list(
                _entry.get("unsupported_format_keys") or []),
            "format_errors": list(_entry.get("format_errors") or []),
        }
        if isinstance(_entry, dict) else {}
    )

    if delivery_status == "ok" and delivery.get("mode") == "standing_guidance":
        # Human supervisor teaching their own hire at ANY tier: the lesson
        # lands as permanent standing guidance (same status-independent
        # journal the canvas-correction path uses) — only the STUDENT-only
        # confidence/pedagogy circuit is skipped. The playbook capture rides
        # this path too, or the UI toggle would silently do nothing for
        # mature hires.
        playbook_id = _capture_playbook_draft() if req.as_playbook else None
        _scope_copy = (
            f" — it applies only to goal {_scope_payload['goal_id']}"
            if _scope_payload.get("scope") == "goal" and _scope_payload.get("goal_id")
            else " — it applies to all their work"
        )
        return router.success_response(
            data={**delivery["data"],
                  **({"playbook_id": playbook_id} if playbook_id else {}),
                  **({"teaching_point_id": _point_id} if _point_id else {}),
                  **(_format_payload if req.format_spec is not None else {}),
                  **_scope_payload},
            message=(f"Lesson recorded as standing guidance for {delivery['agent_name']} "
                     f"({(delivery.get('agent_status') or '').upper()}){_scope_copy}")
                    + (" (playbook draft created — approve it in Playbooks)" if playbook_id else ""),
        )

    if delivery_status == "ok":
        playbook_id = _capture_playbook_draft() if req.as_playbook else None
        return router.success_response(
            data={**delivery["data"],
                  **({"playbook_id": playbook_id} if playbook_id else {}),
                  **({"teaching_point_id": _point_id} if _point_id else {}),
                  **(_format_payload if req.format_spec is not None else {}),
                  **_scope_payload},
            message="Lesson recorded — the student's confidence grew"
                    + (" (playbook draft created — approve it in Playbooks)" if playbook_id else ""),
        )

    # Empty / duplicate / journal failure on a non-student: nothing landed.
    # Keep the legacy response shape (status=skipped) so existing callers and
    # the Training panel's notice contract are unchanged.
    return router.success_response(
        data={"status": "skipped", "reason": "student_not_found",
              "agent_status": delivery.get("agent_status")},
        message=f"{delivery.get('agent_name')} is a {(delivery.get('agent_status') or '').upper()} "
                "— teaching applies to STUDENT agents",
    )

