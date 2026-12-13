"""
Student Training Service

Manages training proposals, sessions, and maturity progression for STUDENT agents.
Provides AI-based training duration estimation and confidence boosting.
"""

from datetime import datetime, timedelta, timezone
import copy
import json
import logging
import os
from typing import Any, Dict, List, Optional
import uuid
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from core.models import (
    AgentEpisode,
    AgentProposal,
    AgentRegistry,
    AgentStatus,
    BlockedTriggerContext,
    ProposalStatus,
    ProposalType,
    TrainingSession,
    TriggerSource,
    User,
    UserStatus,
    UserRole,
)
from core.personal_scope import (
    PERSONAL_TENANT_ID,
    PERSONAL_WORKSPACE_ID,
    resolve_tenant_id,
    resolve_workspace_id,
)
from core.security.rbac import user_meets_role
from core import role_template_registry

logger = logging.getLogger(__name__)


class TrainingProposalNotFound(ValueError):
    """Missing, wrong-type or out-of-scope proposal (no existence leak)."""


class TrainingAuthorityError(ValueError):
    """The current actor is not an active supervisor for this proposal."""


class TrainingProposalConflict(ValueError):
    """Proposal is terminal, stale or changed by a competing decision."""


class DirtyCallerWorkError(ValueError):
    """The caller's session has unrelated pending work; do not commit it."""


class InsufficientTrainingEvidenceError(ValueError):
    """Completion rejected: the session has no linked work evidence.

    Raised before any mutation — the session stays open and the agent's
    confidence/status are untouched. ``evidence`` carries the live counts
    (episodes recorded in the session window) so callers/UIs can render
    "2/3 recorded runs" style progress.
    """

    def __init__(self, message: str, evidence: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.evidence = evidence or {}


def _evidence_min_episodes() -> int:
    return int(os.getenv("ATOM_TRAINING_MIN_EVIDENCE_EPISODES", "3"))


def _evidence_required() -> bool:
    return os.getenv("ATOM_TRAINING_REQUIRE_EVIDENCE", "1").lower() in (
        "1", "true", "yes", "on",
    )


class TrainingDurationEstimate:
    """AI-generated training duration estimate"""
    def __init__(
        self,
        estimated_hours: float,
        confidence: float,
        reasoning: str,
        similar_agents: List[Dict[str, Any]],
        min_hours: float,
        max_hours: float
    ):
        self.estimated_hours = estimated_hours
        self.confidence = confidence
        self.reasoning = reasoning
        self.similar_agents = similar_agents
        self.min_hours = min_hours
        self.max_hours = max_hours


class TrainingOutcome:
    """Result of a training session.

    ``performance_score`` is the supervisor's *claimed* assessment. The
    recorded score is derived from the session's linked episode evidence and
    capped by it (see ``complete_training_session``) — pass ``None`` to let
    the evidence ratio stand as the score outright.
    """
    def __init__(
        self,
        performance_score: Optional[float],
        supervisor_feedback: str,
        errors_count: int,
        tasks_completed: int,
        total_tasks: int,
        capabilities_developed: List[str],
        capability_gaps_remaining: List[str]
    ):
        self.performance_score = performance_score
        self.supervisor_feedback = supervisor_feedback
        self.errors_count = errors_count
        self.tasks_completed = tasks_completed
        self.total_tasks = total_tasks
        self.capabilities_developed = capabilities_developed
        self.capability_gaps_remaining = capability_gaps_remaining


# Generic per-domain lesson seeds: any small-business domain without explicit
# gaps still gets a runnable first-session plan (objective + task skeletons).
_ROLE_LESSON_SEEDS = {
    "sales": {
        "objective": "Qualify real leads and draft outreach for supervisor review",
        "tasks": [
            "Read the newest ingested lead and state its likely need",
            "Draft a 3-sentence opening email",
            "Draft a follow-up touch for a second lead",
        ],
    },
    "finance": {
        "objective": "Reconcile ingested bills/payments and flag exceptions",
        "tasks": [
            "Match 3 recent bills to payments or bank lines",
            "Flag records older than 30 days",
            "Summarize exceptions for supervisor approval",
        ],
    },
    "operations": {
        "objective": "Summarize live order/project status and surface stalls",
        "tasks": [
            "Group open orders/projects by stage",
            "Flag the two oldest stalled items with a recommended nudge",
            "Note inventory shortages if present",
        ],
    },
    "marketing": {
        "objective": "Draft an audience-specific update from product facts",
        "tasks": [
            "Segment the audience list (distributors vs end users)",
            "Draft copy grounded in durable facts",
            "Propose send timing",
        ],
    },
    "support": {
        "objective": "Resolve one real inbound request end-to-end (draft only)",
        "tasks": [
            "Pick the newest unresolved contact",
            "Summarize the issue with evidence from memory",
            "Draft a response citing one knowledge source",
        ],
    },
    "hr": {
        "objective": "Assemble onboarding/offboarding materials",
        "tasks": [
            "Build the checklist from standard steps",
            "Attach relevant roster/calendar context",
        ],
    },
}
_ROLE_LESSON_SEEDS.setdefault(
    "general",
    {"objective": "Complete one supervised pass on real ingested data",
     "tasks": ["Review ingested records", "Draft one artifact for review"]},
)


def _role_seed(category: Optional[str]) -> Dict[str, Any]:
    key = (category or "").lower().strip()
    return _ROLE_LESSON_SEEDS.get(key) or _ROLE_LESSON_SEEDS["general"]



class StudentTrainingService:
    """
    Service for managing STUDENT agent training and maturity progression.

    Key responsibilities:
    - Create training proposals from blocked triggers
    - Approve training and create sessions
    - Complete training and update agent maturity
    - AI-based training duration estimation
    - Training history tracking
    """

    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def _raw_exact(column, value: Any):
        if value is None:
            return column.is_(None)
        return column == str(value)

    def _current_actor(self, user_id: str) -> User:
        """Resolve the current active User row for scoped reads."""
        actor_id = str(user_id or "").strip()
        if not actor_id:
            raise TrainingAuthorityError("An authenticated user is required")
        actor = (
            self.db.query(User)
            .filter(User.id == actor_id)
            .populate_existing()
            .first()
        )
        if actor is None:
            raise TrainingAuthorityError("An authenticated user is required")
        status = str(getattr(actor.status, "value", actor.status) or "")
        if status != UserStatus.ACTIVE.value or getattr(actor, "is_active", False) is not True:
            raise TrainingAuthorityError("The current user is not active")
        return actor

    def _current_supervisor(self, user_id: str) -> User:
        """Resolve the current active TEAM_LEAD+ User row for a decision."""
        actor = self._current_actor(user_id)
        if not user_meets_role(actor, UserRole.TEAM_LEAD):
            raise TrainingAuthorityError(
                "Insufficient permissions. Required role: team_lead or higher")
        return actor

    @staticmethod
    def _agent_in_actor_scope(agent: AgentRegistry, proposal: AgentProposal, actor: User) -> bool:
        """Agent is authoritative; proposal.user_id is legacy compatibility.

        A non-null proposal tenant that contradicts a non-null agent tenant is
        refused. A null/unknown side falls back to the known side; both null
        remain the legacy Personal/default scope.
        """
        agent_tenant = str(getattr(agent, "tenant_id", None) or "").strip()
        proposal_tenant = str(getattr(proposal, "tenant_id", None) or "").strip()
        if agent_tenant and proposal_tenant and agent_tenant != proposal_tenant:
            return False
        authoritative_tenant = agent_tenant or proposal_tenant
        actor_tenant = resolve_tenant_id(actor)
        if actor_tenant == PERSONAL_TENANT_ID:
            if authoritative_tenant not in ("", PERSONAL_TENANT_ID):
                return False
        elif authoritative_tenant != actor_tenant:
            return False
        agent_workspace = str(getattr(agent, "workspace_id", None) or "").strip()
        if agent_workspace and agent_workspace != resolve_workspace_id(actor):
            return False
        return True

    def _scope_predicates(self, actor: User):
        actor_tenant = resolve_tenant_id(actor)
        actor_workspace = resolve_workspace_id(actor)
        # Effective tenant mirrors _agent_in_actor_scope: agent first, then
        # proposal. A null agent does not hide a foreign proposal tenant.
        effective_tenant = func.coalesce(
            func.nullif(AgentRegistry.tenant_id, ""),
            AgentProposal.tenant_id,
        )
        if actor_tenant == PERSONAL_TENANT_ID:
            tenant_predicate = or_(
                effective_tenant.is_(None),
                effective_tenant == "",
                effective_tenant == PERSONAL_TENANT_ID,
            )
        else:
            tenant_predicate = effective_tenant == actor_tenant
        workspace_scope = (
            PERSONAL_WORKSPACE_ID
            if actor_workspace == PERSONAL_WORKSPACE_ID else actor_workspace)
        workspace_predicate = or_(
            AgentRegistry.workspace_id.is_(None),
            AgentRegistry.workspace_id == "",
            AgentRegistry.workspace_id == workspace_scope,
        )
        # A contradictory non-null proposal/agent tenant is never a read
        # grant. Null/unknown on either side remains the legacy fallback.
        agreement_predicate = or_(
            AgentProposal.tenant_id.is_(None),
            AgentProposal.tenant_id == "",
            AgentRegistry.tenant_id.is_(None),
            AgentRegistry.tenant_id == "",
            AgentProposal.tenant_id == AgentRegistry.tenant_id,
        )
        return tenant_predicate, workspace_predicate, agreement_predicate

    def list_training_proposals(
        self,
        user_id: str,
        *,
        agent_id: Optional[str] = None,
        status_filter: Optional[str] = None,
        limit: int = 50,
    ) -> List[AgentProposal]:
        """Active-user scoped read list; foreign/reviewer scope is excluded."""
        actor = self._current_actor(user_id)
        tenant_predicate, workspace_predicate, agreement_predicate = self._scope_predicates(actor)
        query = (
            self.db.query(AgentProposal)
            .join(AgentRegistry, AgentRegistry.id == AgentProposal.agent_id)
            .filter(
                AgentProposal.proposal_type == ProposalType.WORKFLOW.value,
                tenant_predicate,
                workspace_predicate,
                agreement_predicate,
            )
        )
        if agent_id:
            query = query.filter(AgentProposal.agent_id == agent_id)
        if status_filter:
            query = query.filter(AgentProposal.status == status_filter)
        return query.order_by(AgentProposal.created_at.desc()).limit(limit).all()

    def get_training_proposal(
        self,
        proposal_id: str,
        user_id: str,
        *,
        require_supervisor: bool = False,
    ) -> tuple[AgentProposal, AgentRegistry, User]:
        """Authorized proposal + authoritative agent + current active actor.

        Reads use active-user scope (the owner/member read contract); review
        callers pass ``require_supervisor=True`` for the decision gate.
        """
        actor = (
            self._current_supervisor(user_id)
            if require_supervisor else self._current_actor(user_id)
        )
        proposal = (
            self.db.query(AgentProposal)
            .filter(
                AgentProposal.id == str(proposal_id),
                AgentProposal.proposal_type == ProposalType.WORKFLOW.value,
            )
            .first()
        )
        if proposal is None:
            raise TrainingProposalNotFound(
                f"Proposal {proposal_id} not found")
        agent = (
            self.db.query(AgentRegistry)
            .filter(AgentRegistry.id == proposal.agent_id)
            .first()
        )
        if agent is None or not self._agent_in_actor_scope(agent, proposal, actor):
            # No existence leak for a foreign or unbound proposal.
            raise TrainingProposalNotFound(
                f"Proposal {proposal_id} not found")
        return proposal, agent, actor

    def _claim_supervisor(self, actor: User) -> bool:
        """Conditional no-op User claim; a peer role/scope/status move wins."""
        from sqlalchemy import update

        status = str(getattr(actor.status, "value", actor.status) or "")
        statement = (
            update(User)
            .where(
                User.id == str(actor.id),
                User.is_active.is_(True),
                User.status == status,
                User.role == actor.role,
                self._raw_exact(User.tenant_id, actor.tenant_id),
                self._raw_exact(User.workspace_id, actor.workspace_id),
            )
            .values(updated_at=User.updated_at)
        )
        with self.db.no_autoflush:
            result = self.db.execute(statement)
        return result.rowcount == 1

    def _claim_agent_target(self, agent: AgentRegistry) -> bool:
        """Freeze the authoritative Agent tenant/workspace/owner/status."""
        from sqlalchemy import update

        statement = (
            update(AgentRegistry)
            .where(
                AgentRegistry.id == str(agent.id),
                self._raw_exact(AgentRegistry.tenant_id, agent.tenant_id),
                self._raw_exact(AgentRegistry.workspace_id, agent.workspace_id),
                self._raw_exact(AgentRegistry.user_id, agent.user_id),
                self._raw_exact(AgentRegistry.status, agent.status),
            )
            .values(status=AgentRegistry.status)
        )
        with self.db.no_autoflush:
            result = self.db.execute(statement)
        return result.rowcount == 1

    @staticmethod
    def _is_expired(proposal: AgentProposal, now: datetime) -> bool:
        expires_at = getattr(proposal, "expires_at", None)
        if expires_at is None:
            return False
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at <= now

    @staticmethod
    def _datetime_exact(column, value):
        if value is None:
            return column.is_(None)
        return column == value

    async def create_training_proposal(
        self,
        blocked_trigger: BlockedTriggerContext,
        *,
        requested_by=None,
    ) -> AgentProposal:
        """
        Generate training proposal from blocked trigger for STUDENT agent.

        Process:
        1. Analyze blocked trigger context
        2. Identify capability gaps
        3. Generate learning objectives
        4. Estimate training duration (AI-based)
        5. Create proposal with clear steps
        """
        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == blocked_trigger.agent_id
        ).first()

        if not agent:
            raise ValueError(f"Agent {blocked_trigger.agent_id} not found")

        # Resolve the acting user from server-side identity only — never from
        # request/trigger fields. Manual starts name a supervisor explicitly;
        # automatic training is attributed to the agent's owner.
        if requested_by is not None:
            actor = self._current_supervisor(requested_by)
        else:
            actor = self._current_actor(agent.user_id)

        # Authorize against the agent's authoritative tenant/workspace before
        # returning a duplicate or creating a new proposal.
        if not self._agent_in_actor_scope(agent, None, actor):
            raise TrainingAuthorityError(
                f"Agent {agent.id} is outside the requester's scope"
            )

        # Duplicate guard: repeated blocked triggers of the same domain used
        # to stack identical proposals (approve one, another waits, sessions
        # multiply for the same capability gap). One open front per agent:
        # a pending proposal OR an approved proposal with an un-started/
        # scheduled session returns the existing front instead of a clone.
        from core.models import AgentProposal as _AP, ProposalStatus as _PS, TrainingSession as _TS

        open_front = (
            self.db.query(_AP)
            .filter(
                _AP.agent_id == agent.id,
                _AP.proposal_type == "workflow",
                _AP.status.in_([_PS.PENDING_APPROVAL.value, _PS.APPROVED.value]),
            )
            .order_by(_AP.created_at.desc())
            .first()
        )
        if open_front:
            has_open_session = (
                self.db.query(_TS)
                .filter(
                    _TS.proposal_id == open_front.id,
                    _TS.status.in_(["scheduled", "active", "in_progress", "pending"]),
                )
                .first()
                is not None
            ) if open_front.status == _PS.APPROVED.value else False
            logger.info(
                f"Duplicate training trigger for {agent.id}: returning open "
                f"proposal {open_front.id} (status={open_front.status}, "
                f"open_session={has_open_session}) instead of creating a clone"
            )
            return open_front

        # Identify capability gaps based on trigger context
        capability_gaps = await self._identify_capability_gaps(
            agent, blocked_trigger
        )

        # Generate learning objectives
        learning_objectives = await self._generate_learning_objectives(
            agent, blocked_trigger, capability_gaps
        )

        # AI-based duration estimation
        duration_estimate = await self.estimate_training_duration(
            agent_id=agent.id,
            capability_gaps=capability_gaps,
            target_maturity=AgentStatus.INTERN.value
        )

        # Determine training scenario template — domain-aware: the AGENT's
        # category is authoritative (the hire was hired into a domain), with
        # the trigger context as override.
        scenario_template = self._select_scenario_template(
            blocked_trigger, agent_category=agent.category
        )

        # Round 86 — mentor pathway (1 of many): a qualified mentor (the meta
        # agent by default) teaches from its own verified episode record. The
        # playbook is attached to the proposal so supervisors see who taught
        # what, and completion marks the session as mentored — which halves
        # the independent-evidence floor at promotion time.
        mentor_playbook = self._build_mentor_playbook(agent)

        description = f"""
This agent was blocked from executing an automated task because it's in STUDENT maturity level.
To proceed, this training will help the agent develop the necessary capabilities.

**Blocked Task:** {blocked_trigger.trigger_type}
**Capability Gaps:** {', '.join(capability_gaps)}

After completing this training, the agent will be able to handle similar tasks autonomously.
            """.strip()
        if mentor_playbook:
            description += (
                f"\n\n**Mentor:** {mentor_playbook['mentor_name']} will coach this "
                f"training using {len(mentor_playbook['cases'])} verified real cases."
            )

        proposal_data = {
            "learning_objectives": learning_objectives,
            "capability_gaps": capability_gaps,
            "training_scenario_template": scenario_template,
            "estimated_duration_hours": duration_estimate.estimated_hours,
            "duration_estimation_confidence": duration_estimate.confidence,
            "duration_estimation_reasoning": duration_estimate.reasoning,
            "scenario_template": scenario_template
        }
        if mentor_playbook:
            proposal_data["mentor_taught"] = True
            proposal_data["mentor_playbook"] = mentor_playbook

        # Create proposal
        proposal = AgentProposal(
            agent_id=agent.id,
            agent_name=agent.name,
            proposal_type=ProposalType.WORKFLOW.value,
            title=f"Training Proposal: {agent.name} - {scenario_template} Fundamentals",
            description=description,
            proposal_data=proposal_data,
            status=ProposalStatus.PENDING_APPROVAL.value,
            user_id=actor.id,  # Attribute to the acting user (users.id FK)
            # Inherit the hire's tenant (was hardcoded "default" — that made
            # sessions store "default" and broke tenant-scoped reads for
            # non-default tenants). None → default fallback (admin/legacy).
            tenant_id=agent.tenant_id or "default"
        )

        self.db.add(proposal)
        self.db.commit()
        self.db.refresh(proposal)

        # Link blocked trigger to proposal
        blocked_trigger.proposal_id = proposal.id
        self.db.commit()

        # Tell the owner the proposal is waiting. Without this the proposal
        # sits silently on /approvals until someone happens to look — the
        # supervisor had no way to know the STUDENT gate had fired.
        # 2026-09-09 role-journey pass: the OWNER is often a member, and
        # deciding is TEAM_LEAD+ — so the owner's copy says "a supervisor
        # must approve", and the supervisors who CAN act also get notified
        # (previously they never heard about it and the proposal stalled).
        # Best-effort by contract: send_notification never raises, and the
        # whole block is guarded so a notification problem can't fail
        # proposal creation.
        if getattr(agent, "user_id", None):
            try:
                from core.models import User as UserModel
                from core.notification_service import (
                    NotificationService,
                    workspace_supervisor_ids,
                )
                from core.security.rbac import _ROLE_LEVELS, UserRole, role_level

                owner = self.db.query(UserModel).filter(
                    UserModel.id == agent.user_id).first()
                owner_is_supervisor = bool(
                    owner
                    and role_level(owner.role) >= _ROLE_LEVELS[UserRole.TEAM_LEAD]
                )
                agent_workspace = getattr(agent, "workspace_id", None)

                owner_message = (
                    f"An automated task ({blocked_trigger.trigger_type}) hit "
                    f"the STUDENT trust gate. A training proposal is waiting "
                )
                if owner_is_supervisor:
                    owner_message += (
                        "for your approval — approving it opens a supervised "
                        "training session."
                    )
                else:
                    owner_message += (
                        "for a supervisor's approval — a team lead or admin "
                        "can open the supervised training session from the "
                        "Approvals page."
                    )

                await NotificationService(self.db).send_notification(
                    user_id=str(agent.user_id),
                    notification_type="approval_needed",
                    data={
                        "title": f"{agent.name} is blocked and needs training approval",
                        "message": owner_message,
                        "workspace_id": agent_workspace or "default",
                        "tenant_id": agent.tenant_id or "default",
                        "action_url": "/approvals",
                        "action_label": "Review proposal",
                        "agent_id": agent.id,
                        "proposal_id": proposal.id,
                    },
                )

                if not owner_is_supervisor:
                    owner_label = owner.email if owner else "a member"
                    for supervisor_id in workspace_supervisor_ids(
                        self.db,
                        workspace_id=agent_workspace,
                        exclude_user_id=str(agent.user_id),
                    ):
                        await NotificationService(self.db).send_notification(
                            user_id=supervisor_id,
                            notification_type="approval_needed",
                            data={
                                "title": f"Training approval needed: {agent.name}",
                                "message": (
                                    f"{agent.name} (owned by {owner_label}) hit "
                                    "the STUDENT trust gate and a training "
                                    "proposal needs a supervisor's decision."
                                ),
                                "workspace_id": agent_workspace or "default",
                                "tenant_id": agent.tenant_id or "default",
                                "action_url": "/approvals",
                                "action_label": "Review proposal",
                                "agent_id": agent.id,
                                "proposal_id": proposal.id,
                            },
                        )
            except Exception as notif_err:
                logger.warning(
                    "training-proposal notification failed for %s (non-fatal): %s",
                    agent.id, notif_err,
                )

        logger.info(
            f"Created training proposal {proposal.id} for agent {agent.id} "
            f"with {len(capability_gaps)} capability gaps, "
            f"estimated {duration_estimate.estimated_hours:.1f} hours"
        )

        return proposal

    async def approve_training(
        self,
        proposal_id: str,
        user_id: str,
        modifications: Optional[Dict[str, Any]] = None
    ) -> TrainingSession:
        """
        Approve training proposal and create training session.

        Args:
            proposal_id: Training proposal to approve
            user_id: User approving the training
            modifications: Optional modifications to duration, schedule, etc.

        Returns:
            Created training session
        """
        # Authority + scope are resolved from the current active User and the
        # authoritative Agent row; proposal.user_id is legacy and not used.
        proposal, agent, actor = self.get_training_proposal(
            proposal_id, user_id, require_supervisor=True)

        if proposal.status != ProposalStatus.PENDING_APPROVAL.value:
            raise TrainingProposalConflict(
                "Proposal must be in PENDING_APPROVAL status, "
                f"current: {proposal.status}")
        if self._is_expired(proposal, datetime.now(timezone.utc)):
            raise TrainingProposalConflict("Proposal expired")

        # Apply modifications if provided. IMPORTANT: JSONColumn is not backed
        # by MutableDict, so in-place mutations to proposal.proposal_data are
        # NOT detected by SQLAlchemy's change tracking. Re-assign the dict to
        # force the ORM to flush.
        updated_data = dict(proposal.proposal_data or {})
        if modifications:
            if "duration_override_hours" in modifications:
                updated_data["user_override_duration_hours"] = modifications[
                    "duration_override_hours"
                ]
            if "hours_per_day_limit" in modifications:
                updated_data["hours_per_day_limit"] = modifications["hours_per_day_limit"]

        # Calculate training schedule
        duration_hours = (
            updated_data.get("user_override_duration_hours") or
            updated_data.get("estimated_duration_hours", 40.0)
        )
        hours_per_day = updated_data.get("hours_per_day_limit")
        if hours_per_day:
            days_needed = duration_hours / hours_per_day
        else:
            days_needed = duration_hours / 8  # Assume 8 hours/day

        start_date = datetime.now()
        end_date = start_date + timedelta(days=days_needed)

        updated_data["training_start_date"] = start_date.isoformat()
        updated_data["training_end_date"] = end_date.isoformat()

        # Conditional actor claim, then exact-material proposal claim. A peer
        # role/scope move or proposal material/status change makes one of
        # these match zero rows, so no session can be created from stale data.
        if not self._claim_supervisor(actor):
            self.db.rollback()
            raise TrainingAuthorityError(
                "Supervisor authority changed before approval")
        if not self._claim_agent_target(agent):
            self.db.rollback()
            raise TrainingProposalConflict(
                "Agent scope changed before approval")

        from sqlalchemy import update
        from sqlalchemy.exc import IntegrityError

        statement = (
            update(AgentProposal)
            .where(
                AgentProposal.id == str(proposal.id),
                AgentProposal.proposal_type == ProposalType.WORKFLOW.value,
                AgentProposal.status == ProposalStatus.PENDING_APPROVAL.value,
                AgentProposal.agent_id == proposal.agent_id,
                AgentProposal.tenant_id == proposal.tenant_id,
                self._datetime_exact(AgentProposal.expires_at, proposal.expires_at),
                # SQLite's DateTime storage does not round-trip the loaded
                # datetime for equality; the exact material JSON + identity
                # columns are the portable CAS.
                AgentProposal.proposal_data == proposal.proposal_data,
            )
            .values(
                status=ProposalStatus.APPROVED.value,
                approved_by=str(actor.id),
                approved_at=start_date,
                reviewed_at=start_date,
                proposal_data=updated_data,
            )
        )
        result = self.db.execute(statement)
        if result.rowcount != 1:
            self.db.rollback()
            raise TrainingProposalConflict(
                "Proposal changed or was already reviewed")
        # Keep the in-session object consistent for callers/tests that hold
        # it; the database row is still authoritative.
        proposal.status = ProposalStatus.APPROVED.value
        proposal.approved_by = str(actor.id)
        proposal.approved_at = start_date
        proposal.reviewed_at = start_date
        proposal.proposal_data = updated_data
        self.db.expire(proposal)
        proposal = self.db.query(AgentProposal).filter(
            AgentProposal.id == proposal_id).first()
        if proposal is None:
            self.db.rollback()
            raise TrainingProposalNotFound(
                f"Proposal {proposal_id} not found")

        # Create training session
        # NOTE: tenant_id is NOT NULL on TrainingSession; inherit from the
        # approved proposal (which itself has a NOT NULL tenant_id).
        session = TrainingSession(
            tenant_id=proposal.tenant_id or "default",
            proposal_id=proposal.id,
            agent_id=proposal.agent_id,
            agent_name=proposal.agent_name,
            status="scheduled",
            supervisor_id=str(actor.id),
            # The evidence window opens here: only work the agent records
            # AFTER approval counts toward this session's completion.
            started_at=self._session_utc_now(),
            total_tasks=len((proposal.proposal_data or {}).get("learning_objectives", []))
        )

        # Mentor-proposed lesson: a CONCRETE first-session plan the supervisor
        # can modify — built from the blocked task, the mentor playbook and
        # the hire's live ingested data. Without this the supervisor faced a
        # bare completion form with no idea what the session should be.
        # The agent is resolved once up front — the lesson-plan build reads
        # its category/playbook and the canvas step below reuses the row.
        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == proposal.agent_id
        ).first()
        try:
            session.supervisor_guidance = await self._build_lesson_plan(
                agent, proposal
            )
        except Exception as lesson_err:
            logger.warning(f"lesson plan generation failed (non-fatal): {lesson_err}")
        # Nested under "lesson_plan" so listing/canvas readers agree on shape.
        session.supervisor_guidance = {"lesson_plan": session.supervisor_guidance.get("lesson_plan")} if isinstance(session.supervisor_guidance, dict) and "lesson_plan" in session.supervisor_guidance else {"lesson_plan": dict(session.supervisor_guidance or {})}

        try:
            self.db.add(session)
            self.db.flush()  # materialize session.id before the canvas references it

            # Mini-canvas: the visual review surface for this supervised pass
            if agent is not None:
                self.ensure_session_canvas(session, agent, proposal)

            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise TrainingProposalConflict(
                "A training session already exists for this proposal")
        self.db.refresh(session)

        # Phase 2: spawn the role's typed-canvas set (best-effort, never
        # breaks approval). Artifacts are stamped into CanvasAudit under the
        # session id so /approvals can render trainee work as visual cards.
        self._spawn_role_canvases(session, user_id)

        logger.info(
            f"Approved training proposal {proposal_id}, created session {session.id}, "
            f"duration: {duration_hours:.1f} hours, ends: {end_date.isoformat()}"
        )

        return session

    def reject_training(
        self,
        proposal_id: str,
        user_id: str,
        reason: str = "",
    ) -> AgentProposal:
        """Reject a training proposal under current supervisor + agent scope."""
        proposal, agent, actor = self.get_training_proposal(
            proposal_id, user_id, require_supervisor=True)
        if proposal.status != ProposalStatus.PENDING_APPROVAL.value:
            raise TrainingProposalConflict(
                "Proposal must be in PENDING_APPROVAL status, "
                f"current: {proposal.status}")

        if not self._claim_supervisor(actor):
            self.db.rollback()
            raise TrainingAuthorityError(
                "Supervisor authority changed before rejection")
        if not self._claim_agent_target(agent):
            self.db.rollback()
            raise TrainingProposalConflict(
                "Agent scope changed before rejection")

        from sqlalchemy import update

        now = datetime.now()
        statement = (
            update(AgentProposal)
            .where(
                AgentProposal.id == str(proposal.id),
                AgentProposal.proposal_type == ProposalType.WORKFLOW.value,
                AgentProposal.status == ProposalStatus.PENDING_APPROVAL.value,
                AgentProposal.agent_id == proposal.agent_id,
                AgentProposal.tenant_id == proposal.tenant_id,
                self._datetime_exact(AgentProposal.expires_at, proposal.expires_at),
                AgentProposal.proposal_data == proposal.proposal_data,
            )
            .values(
                status=ProposalStatus.REJECTED.value,
                approver_id=str(actor.id),
                approved_by=str(actor.id),
                approved_at=now,
                reviewed_at=now,
                approval_reason=reason,
            )
        )
        result = self.db.execute(statement)
        if result.rowcount != 1:
            self.db.rollback()
            raise TrainingProposalConflict(
                "Proposal changed or was already reviewed")
        self.db.commit()
        self.db.expire(proposal)
        return self.db.query(AgentProposal).filter(
            AgentProposal.id == proposal_id).first()

    async def start_training(
        self,
        agent_id: str,
        requested_by: str,
        *,
        reason: str = "",
        capability_gaps: Optional[List[str]] = None,
    ) -> AgentProposal:
        """Open a supervised training round for a STUDENT hire.

        This is the explicit "start training" entry point the acceptance
        journey needs. It does NOT assign maturity, create a session, or
        bypass approval: it persists a normal training PROPOSAL through the
        same generator the blocked-trigger path uses. A supervisor must
        still approve it (which creates the persisted session + guidance),
        and completion still has to cite recorded work.
        """
        from types import SimpleNamespace

        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id).first()
        if agent is None:
            raise ValueError(f"Agent {agent_id} not found")
        if (agent.status or "").lower() != AgentStatus.STUDENT.value:
            raise ValueError(
                "training can only be started for a STUDENT agent "
                f"(current: {agent.status})")

        trigger = SimpleNamespace(
            agent_id=agent.id,
            trigger_type="manual_training",
            trigger_context={
                "action_type": "manual_training",
                "requested_by": str(requested_by),
                "reason": str(reason or "supervisor-initiated training"),
                "capability_gaps": [
                    str(gap) for gap in (capability_gaps or [])
                    if str(gap).strip()
                ],
            },
            proposal_id=None,
        )
        proposal = await self.create_training_proposal(
            trigger, requested_by=requested_by
        )
        if capability_gaps:
            data = dict(proposal.proposal_data or {})
            gaps = list(data.get("capability_gaps") or [])
            for gap in capability_gaps:
                text = str(gap).strip()
                if text and text not in gaps:
                    gaps.append(text)
            data["capability_gaps"] = gaps
            proposal.proposal_data = data
            self.db.commit()
        logger.info(
            "Manual training proposal %s opened for STUDENT %s by %s",
            proposal.id, agent.id, requested_by)
        return proposal

    def _spawn_role_canvases(
        self, session: TrainingSession, user_id: str
    ) -> List[Dict[str, Any]]:
        """Best-effort spawn of the role's typed-canvas set at session start.

        Creates the FK-safe ChatSession row, one Canvas per template
        canvas_type, and stamps CanvasAudit rows under the session id so
        /approvals can render trainee work as visual cards. Never raises —
        approval must not break if template resolution or spawn fails.
        """
        try:
            return role_template_registry.spawn_session_canvases(
                self.db, session, user_id
            )
        except Exception as exc:  # pragma: no cover - defensive
            # Roll back any partially-added ChatSession/Canvas/CanvasAudit
            # rows so the failed spawn leaves no ghost pending objects on
            # the request's DB session (they would otherwise flush on the
            # caller's next commit and half-create the canvas set).
            try:
                self.db.rollback()
            except Exception:  # pragma: no cover - rollback must never mask
                pass
            logger.warning(f"role canvas spawn failed (non-fatal): {exc}")
            return []

    def record_session_lesson(
        self,
        agent_id: str,
        lesson: str,
        topic: Optional[str] = None,
    ) -> bool:
        """File a lesson taught MID-SESSION into that session's guidance so
        the training record shows what was taught while it was active (the
        agent's learning journal already carries it for work time — this is
        the session's own training-history copy). Best-effort by design:
        returns False when no active session exists."""
        from sqlalchemy.orm.attributes import flag_modified

        session = (
            self.db.query(TrainingSession)
            .filter(
                TrainingSession.agent_id == agent_id,
                TrainingSession.status.in_(["scheduled", "active", "in_progress", "pending"]),
            )
            .order_by(TrainingSession.started_at.desc())
            .first()
        )
        if session is None:
            return False
        guidance = (
            session.supervisor_guidance
            if isinstance(session.supervisor_guidance, dict)
            else {}
        )
        taught: List[Dict[str, Any]] = guidance.setdefault("lessons_taught", [])
        taught.append({
            "lesson": (lesson or "")[:2000],
            "topic": topic or "general",
            "at": datetime.now(timezone.utc).isoformat(),
        })
        if len(taught) > 50:
            del taught[:-50]
        guidance["lessons_taught"] = taught
        session.supervisor_guidance = guidance
        flag_modified(session, "supervisor_guidance")
        self.db.commit()
        return True

    @staticmethod
    def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
        """Normalize a datetime for arithmetic; SQLite stores naive UTC."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _session_utc_now(self, reference: Optional[datetime] = None) -> datetime:
        """UTC now, naive for SQLite and timezone-aware for PostgreSQL."""
        aware = (
            reference.tzinfo is not None
            if reference is not None
            else self.db.get_bind().dialect.name == "postgresql"
        )
        now = datetime.now(timezone.utc)
        return now if aware else now.replace(tzinfo=None)

    @classmethod
    def _training_duration_seconds(
        cls,
        started_at: Optional[datetime],
        completed_at: Optional[datetime],
    ) -> int:
        start = cls._as_utc(started_at)
        end = cls._as_utc(completed_at)
        if start is None or end is None:
            return 0
        return int((end - start).total_seconds())

    @staticmethod
    def _stored_evidence_snapshot(
        session: TrainingSession,
    ) -> Optional[Dict[str, Any]]:
        outcomes = session.outcomes if isinstance(session.outcomes, dict) else None
        if not outcomes:
            return None
        evidence = outcomes.get("evidence")
        if not isinstance(evidence, dict):
            return None
        episodes = evidence.get("episodes")
        successes = evidence.get("successes")
        if (
            not isinstance(episodes, int)
            or isinstance(episodes, bool)
            or not isinstance(successes, int)
            or isinstance(successes, bool)
            or episodes < 0
            or successes < 0
            or successes > episodes
        ):
            return None
        return evidence

    def get_session_evidence(self, session: TrainingSession) -> Dict[str, Any]:
        """Work the agent actually recorded during this session's window.

        Completed sessions return the exact snapshot they were graded on
        (including a legacy window that no longer matches UTC timestamps);
        only sessions without a usable stored snapshot are recomputed.
        Active sessions count episodes in ``[session.started_at, UTC now]``
        so future-dated rows cannot inflate evidence.
        """
        if (session.status or "").lower() == "completed":
            stored = self._stored_evidence_snapshot(session)
            if stored is not None:
                return copy.deepcopy(stored)

        window_start = session.started_at or session.created_at
        # Completed sessions stop accumulating evidence: the window closes at
        # completion. Active windows close at UTC now so future-dated rows
        # cannot count.
        window_end = session.completed_at
        if window_end is None:
            window_end = self._session_utc_now(window_start)
        query = self.db.query(AgentEpisode).filter(
            AgentEpisode.agent_id == session.agent_id,
        )
        if window_start is not None:
            query = query.filter(AgentEpisode.started_at >= window_start)
        if window_end is not None:
            query = query.filter(AgentEpisode.started_at <= window_end)
        episodes = query.count()
        successes = query.filter(AgentEpisode.outcome == "success").count()
        evidence = {
            "episodes": episodes,
            "successes": successes,
            "success_ratio": (successes / episodes) if episodes else 0.0,
            "window_started_at": window_start.isoformat() if window_start else None,
            "required_episodes": _evidence_min_episodes(),
        }
        # Phase 56: rated-exchange quality signal inside the same window
        # (thumbs up/down captured from chat). Additive reporting only —
        # completion is still graded on outcome-tracked episodes; this
        # surfaces how the human rated the work itself.
        try:
            from core.models import ExchangeExample

            rated_q = self.db.query(ExchangeExample).filter(
                ExchangeExample.agent_id == session.agent_id,
            )
            if window_start is not None:
                rated_q = rated_q.filter(ExchangeExample.created_at >= window_start)
            if window_end is not None:
                rated_q = rated_q.filter(ExchangeExample.created_at <= window_end)
            rated_rows = rated_q.all()
            rated_pos = sum(1 for r in rated_rows if r.label == "positive")
            rated_neg = len(rated_rows) - rated_pos
            evidence["rated_exchanges"] = {
                "positive": rated_pos,
                "negative": rated_neg,
                "ratio": (rated_pos / len(rated_rows)) if rated_rows else 0.0,
            }
        except Exception as e:
            logger.debug(f"rated-exchange evidence unavailable (non-fatal): {e}")
        return evidence

    async def complete_training_session(
        self,
        session_id: str,
        outcome: TrainingOutcome,
        *,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Process training completion and update agent maturity.

        Process:
        1. Calculate performance score (0.0 to 1.0)
        2. Determine confidence boost (0.05 to 0.20 based on performance)
        3. Check if ready for maturity transition
        4. Update agent confidence score
        5. If new confidence >= 0.5, promote to INTERN
        6. Record in world model (via AgentGovernanceService)
        7. Allow retry of original blocked trigger

        Returns:
            Dict with maturity_update, confidence_boost, promoted_to_intern, etc.
        """
        from core.agent_decision_write_service import caller_work_pending

        if caller_work_pending(self.db):
            raise DirtyCallerWorkError(
                "Training completion refused: the caller transaction has "
                "unrelated pending work. Commit or roll it back first.")
        session = self.db.query(TrainingSession).filter(
            TrainingSession.id == session_id
        ).first()

        if not session:
            raise ValueError(f"Training session {session_id} not found")

        # R87: idempotency guard — a retried POST /complete (double-click,
        # client retry) previously re-applied the confidence boost, re-ran
        # the INTERN readiness evaluation against inflated session counts,
        # and re-flipped the proposal to EXECUTED. Confidence feeds
        # SpecialistMatcher, fleet routing, and governance maturity mapping,
        # so double-counting is privilege-adjacent. Report the recorded
        # outcome without mutating anything.
        if (session.status or "").lower() == "completed":
            agent = self.db.query(AgentRegistry).filter(
                AgentRegistry.id == session.agent_id
            ).first()
            logger.info(
                f"Training session {session_id} already completed; "
                "ignoring duplicate completion (idempotent)"
            )
            return {
                "session_id": session_id,
                "agent_id": session.agent_id,
                "performance_score": session.performance_score or 0.0,
                # Amount applied BY THIS CALL (none — already completed).
                "confidence_boost": 0.0,
                "prior_confidence_boost": session.confidence_boost or 0.0,
                "old_confidence": agent.confidence_score if agent else None,
                "new_confidence": agent.confidence_score if agent else None,
                "promoted_to_intern": bool(session.promoted_to_intern),
                "promotion": {"already_completed": True},
                "new_status": agent.status if agent else None,
                "capabilities_developed": session.capabilities_developed or [],
                "already_completed": True,
            }

        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == session.agent_id
        ).first()

        if not agent:
            raise ValueError(f"Agent {session.agent_id} not found")

        # Round 87 (linked evidence): a completion must cite recorded work.
        # The supervisor's score input was previously taken verbatim — the
        # approval panel could complete a session with a typed-in 0.9 and
        # hardcoded 10/10 tasks, promoting hires that never ran (GAIE
        # graduated oversight / OWASP agentic governance: tier promotions
        # cite documented work evidence, never self-declared scores).
        # Evidence = episodes the agent recorded inside this session's
        # window. A session without enough of them cannot be completed; a
        # claimed score above the evidence ratio is capped by it.
        evidence = self.get_session_evidence(session)
        if _evidence_required() and evidence["episodes"] < _evidence_min_episodes():
            raise InsufficientTrainingEvidenceError(
                f"Session has {evidence['episodes']} recorded work run(s) in "
                f"its window; {_evidence_min_episodes()} required. The hire "
                "must actually perform supervised work before completion.",
                evidence=evidence,
            )

        claimed_score = outcome.performance_score
        effective_score = (
            evidence["success_ratio"]
            if claimed_score is None
            else min(claimed_score, evidence["success_ratio"])
        ) if evidence["episodes"] else (claimed_score or 0.0)

        # Update session with outcomes
        session.status = "completed"
        session.completed_at = self._session_utc_now(session.started_at)
        session.duration_seconds = self._training_duration_seconds(
            session.started_at, session.completed_at
        )
        session.outcomes = {
            "performance_score": effective_score,
            "supervisor_claimed_performance_score": claimed_score,
            "tasks_completed": evidence["successes"],
            "total_tasks": evidence["episodes"],
            "claimed_tasks_completed": outcome.tasks_completed,
            "claimed_total_tasks": outcome.total_tasks,
            "evidence": evidence,
        }
        session.performance_score = effective_score
        session.supervisor_feedback = outcome.supervisor_feedback
        session.errors_count = outcome.errors_count
        # Task progress comes from the ledger, not the form.
        session.tasks_completed = evidence["successes"]
        session.total_tasks = evidence["episodes"]
        session.capabilities_developed = outcome.capabilities_developed
        session.capability_gaps_remaining = outcome.capability_gaps_remaining

        # Calculate confidence boost based on performance
        confidence_boost = self._calculate_confidence_boost(effective_score)
        session.confidence_boost = confidence_boost

        # Context restriction made concrete: the agent's trusted scope grows
        # only through completed training. Developed capabilities merge into
        # the registry's capability set (zero-trust tool gating reads it), so
        # "run without asking" expands along exactly what was supervised.
        if outcome.capabilities_developed:
            current_caps = list(agent.capabilities or [])
            merged = current_caps + [
                c for c in outcome.capabilities_developed if c and c not in current_caps
            ]
            if merged != current_caps:
                agent.capabilities = merged

        # Update agent confidence
        old_confidence = agent.confidence_score
        previous_status = agent.status
        agent.confidence_score = min(1.0, agent.confidence_score + confidence_boost)
        actual_boost = agent.confidence_score - old_confidence

        # Check for maturity transition to INTERN.
        # Round 86 (research-aligned): promotion requires production evidence,
        # not one graded rehearsal. Confidence alone was gameable by design —
        # new hires start at 0.5, exactly the INTERN band floor, so any
        # completed session promoted instantly. Gate now also requires a
        # minimum number of completed sessions AND an outcome-tracked episode
        # record (count + success ratio), mirroring how higher tiers already
        # graduate on 10/25/50 clean episodes. Knob names follow the repo's
        # kill-switch convention; defaults encode "trust is earned in
        # production" (CSA Agentic Trust Framework / RenLayer Trust Tiers).
        promoted_to_intern = False
        promotion_progress: Dict[str, Any] = {}
        promotion_candidate: Optional[Dict[str, Any]] = None
        if agent.status == AgentStatus.STUDENT.value:
            # Sessions may run with autoflush off; make this session's
            # just-written outcome visible to the evidence queries.
            self.db.flush()
            readiness = self._evaluate_intern_readiness(agent)
            promotion_progress = readiness
            if agent.confidence_score >= 0.5 and readiness.get("ready"):
                # The tier change itself is committed through the shared
                # qualification/CAS gate after the training record is durable.
                promotion_candidate = readiness
            elif agent.confidence_score >= 0.5:
                logger.info(
                    f"Agent {agent.id} confidence ready but evidence gate "
                    f"blocked INTERN promotion: {readiness.get('reason')}"
                )

        # Real-time circuit: completion moved confidence (and possibly the
        # maturity tier). The trigger path caches maturity + confidence in
        # the GovernanceCache for up to 5 minutes — drop the snapshot so
        # gated automation sees the updated agent immediately. Best-effort.
        try:
            from core.governance_cache import get_governance_cache

            get_governance_cache().invalidate_agent(agent.id)
        except Exception as cache_err:
            logger.debug(f"governance cache invalidate skipped: {cache_err}")

        # Real-time learning surface: push the training result (confidence
        # delta + possible STUDENT→INTERN promotion) to the workspace UI so
        # the user watches the agent grow the moment the session completes.
        try:
            from core.maturity_broadcast import schedule_maturity_broadcast

            schedule_maturity_broadcast(
                workspace_id=getattr(agent, "tenant_id", None),
                agent_id=agent.id,
                previous_confidence=old_confidence,
                confidence=agent.confidence_score,
                previous_tier=previous_status,
                tier=agent.status,
                source="training",
            )
        except Exception as broadcast_err:
            logger.debug(f"maturity broadcast skipped for {agent.id}: {broadcast_err}")

        # Update proposal execution result
        proposal = self.db.query(AgentProposal).filter(
            AgentProposal.id == session.proposal_id
        ).first()
        if proposal:
            proposal.status = ProposalStatus.EXECUTED.value
            # AgentProposal has no `completed_at` / `execution_result` columns;
            # use the real `executed_at` timestamp and stash the result dict in
            # `supervision_metadata` (JSONColumn). The in-memory aliases below
            # keep backwards compatibility with callers/tests that read the
            # legacy attribute names.
            proposal.executed_at = datetime.now()
            proposal.completed_at = proposal.executed_at  # legacy alias
            proposal.supervision_metadata = {
                "session_id": session_id,
                "performance_score": effective_score,
                "confidence_boost": actual_boost,
                "promoted_to_intern": promoted_to_intern,
                "capabilities_developed": outcome.capabilities_developed
            }
            proposal.execution_result = proposal.supervision_metadata  # legacy alias

        def _format_trigger_resolution_outcome(promoted: bool) -> str:
            return (
                f"Training completed. Performance: {effective_score:.2f} "
                f"(evidence ratio {evidence['success_ratio']:.2f} over "
                f"{evidence['episodes']} recorded run(s)), "
                f"Confidence boost: {actual_boost:.3f}, "
                f"Promoted to INTERN: {promoted}"
            )

        # Resolve blocked trigger if exists
        blocked_trigger = self.db.query(BlockedTriggerContext).filter(
            BlockedTriggerContext.proposal_id == session.proposal_id
        ).first()
        if blocked_trigger:
            blocked_trigger.resolved = True
            blocked_trigger.resolved_at = datetime.now()
            blocked_trigger.resolution_outcome = _format_trigger_resolution_outcome(
                promoted_to_intern
            )

        self.db.commit()
        self.db.refresh(session)

        if promotion_candidate is not None:
            from core.agent_graduation_service import (
                commit_qualified_transition,
            )

            promotion_result = commit_qualified_transition(
                self.db,
                agent_id=str(agent.id),
                target_level="INTERN",
                actor_id=actor_id or getattr(agent, "user_id", None),
                readiness=promotion_candidate,
                source="training_completion",
                promotion_type="automatic",
            )
            promotion_progress = {
                **promotion_progress,
                "assessment": promotion_result.get("assessment"),
                "transition": {
                    "status": promotion_result.get("status"),
                    "reason": promotion_result.get("reason"),
                },
            }
            promoted_to_intern = promotion_result.get("status") in (
                "verified", "already_applied")
            if promoted_to_intern:
                session.promoted_to_intern = True
                if blocked_trigger:
                    blocked_trigger.resolution_outcome = (
                        _format_trigger_resolution_outcome(promoted_to_intern)
                    )
                if proposal:
                    proposal.supervision_metadata = {
                        **(proposal.supervision_metadata or {}),
                        "promoted_to_intern": True,
                    }
                    proposal.execution_result = proposal.supervision_metadata
                try:
                    self.db.commit()
                except Exception:
                    self.db.rollback()
                    logger.exception(
                        "Failed to persist verified training promotion for session %s",
                        session_id,
                    )
                    raise
            self.db.refresh(agent)

        logger.info(
            f"Completed training session {session_id} for agent {agent.id}. "
            f"Performance: {effective_score:.2f} (claimed "
            f"{claimed_score if claimed_score is not None else 'n/a'}; evidence "
            f"{evidence['successes']}/{evidence['episodes']} successful runs), "
            f"Confidence boost: {actual_boost:.3f} ({old_confidence:.3f} → {agent.confidence_score:.3f}), "
            f"Promoted: {promoted_to_intern}"
        )

        return {
            "session_id": session_id,
            "agent_id": agent.id,
            "performance_score": effective_score,
            "confidence_boost": actual_boost,
            "old_confidence": old_confidence,
            "new_confidence": agent.confidence_score,
            "promoted_to_intern": promoted_to_intern,
            "promotion": promotion_progress,
            "new_status": agent.status,
            "capabilities_developed": outcome.capabilities_developed,
            "evidence": evidence,
        }

    def _is_system_agent(self, agent: AgentRegistry) -> bool:
        """Platform-built agents bootstrap the system and skip apprenticeship."""
        exempt_ids = {"atom_main"}
        exempt_categories = {"system", "Meta"}
        return (
            agent.id in exempt_ids
            or (agent.category or "").lower() in exempt_categories
            or agent.module_path == "core.atom_meta_agent"
        )

    def _find_mentor(self, agent: AgentRegistry) -> Optional[AgentRegistry]:
        """
        Qualified teacher for this student — ROLE-SPECIFIC by construction.

        Mentoring transfers domain judgment, so evidence must match the
        STUDENT'S JOB. Candidates, best-evidence wins:
          1. Same-role senior (SUPERVISED+) with verified success episodes.
          2. SUPER-MENTOR: atom_main once it has earned
             ATOM_SUPERMENTOR_MIN_DOMAIN_WINS verified wins attributed to
             this role in the domain ledger (R86c). The generalist teaches
             a role only after doing enough of that role's real work.

        System/Meta students are taught by the meta agent directly. No
        qualified mentor → None (self-directed pathway).
        """
        from core.domain_attribution import count_domain_wins

        category = (agent.category or "").lower()

        # Platform/system agents may be taught by the meta agent itself.
        if agent.id == "atom_main" or category in {"system", "meta"}:
            meta = self.db.query(AgentRegistry).filter(
                AgentRegistry.id == "atom_main"
            ).first()
            if meta and meta.id != agent.id:
                return meta

        min_super_wins = int(os.getenv("ATOM_SUPERMENTOR_MIN_DOMAIN_WINS", "5"))

        # Candidate 1: most confident same-role senior with verified wins.
        senior = None
        candidates = self.db.query(AgentRegistry).filter(
            AgentRegistry.category == agent.category,
            AgentRegistry.id != agent.id,
            AgentRegistry.id != "atom_main",
            AgentRegistry.status.in_([
                AgentStatus.SUPERVISED.value,
                AgentStatus.AUTONOMOUS.value,
            ]),
        ).order_by(AgentRegistry.confidence_score.desc()).all()
        for candidate in candidates:
            has_verified_wins = self.db.query(AgentEpisode).filter(
                AgentEpisode.agent_id == candidate.id,
                AgentEpisode.outcome == "success",
            ).first() is not None
            if has_verified_wins:
                senior = candidate
                break

        # Candidate 2: super-mentor (earned per-role).
        meta = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == "atom_main"
        ).first()
        super_wins = (
            count_domain_wins(self.db, "atom_main", agent.category)
            if meta else 0
        )
        super_qualified = bool(meta) and super_wins >= max(1, min_super_wins)

        if super_qualified:
            if senior is None:
                return meta
            # Both qualified: the more proven teacher for THIS domain wins.
            senior_wins = self.db.query(AgentEpisode).filter(
                AgentEpisode.agent_id == senior.id,
                AgentEpisode.outcome == "success",
            ).count()
            return meta if super_wins > senior_wins else senior

        # Bootstrap: ONLY on a virgin deployment — atom_main has never had
        # any attributed domain work at all (empty ledger), so there is
        # nothing to earn yet and the first hire still gets a teacher
        # (R86e "first hire" flow). Once the generalist has ANY attributed
        # outcomes, teaching is earned per domain: below the win threshold
        # it is NOT a mentor ("super mentor for everyone is an achievement,
        # not a default") — the generalist goes and does the role's real
        # work (attribution now runs on the shared record_outcome path).
        if senior is None:
            if not self._meta_has_any_domain_record():
                return meta
            return None

        return senior

    def _meta_has_any_domain_record(self) -> bool:
        """Whether atom_main has ANY attributed domain outcome recorded.

        False = virgin deployment (nothing earned yet, first hire still
        gets the meta agent as teacher). True = the generalist has worked
        real roles, so teaching is earned per domain from here on.
        """
        from core.models import DomainExperienceLedger

        return self.db.query(DomainExperienceLedger).filter(
            DomainExperienceLedger.agent_id == "atom_main"
        ).first() is not None

    def _build_mentor_playbook(self, agent: AgentRegistry) -> Optional[Dict[str, Any]]:
        """
        Teaching material distilled from the mentor's verified success record:
        real cases the student will train against, not synthetic curriculum.
        Super-mentor cases come from the domain ledger (attributed work);
        role-senior cases from verified episodes. None when no qualified
        mentor or no verified cases exist.
        """
        from core.domain_attribution import top_domain_cases

        mentor = self._find_mentor(agent)
        if not mentor or mentor.id == agent.id:
            return None

        if mentor.id == "atom_main" and (mentor.category or "").lower() == "meta":
            ledger_cases = top_domain_cases(self.db, mentor.id, agent.category)
            if not ledger_cases:
                return None
            return {
                "mentor_id": mentor.id,
                "mentor_name": mentor.name,
                "source": "domain_ledger",
                "cases": [
                    {
                        "task": c.task_summary,
                        "maturity_at_time": "super_mentor",
                        "constitutional_score": 1.0,
                    }
                    for c in ledger_cases
                ],
            }

        cases = self.db.query(AgentEpisode).filter(
            AgentEpisode.agent_id == mentor.id,
            AgentEpisode.outcome == "success",
        ).order_by(AgentEpisode.created_at.desc()).limit(5).all()

        if not cases:
            return None

        return {
            "mentor_id": mentor.id,
            "mentor_name": mentor.name,
            "source": "role_episodes",
            "cases": [
                {
                    "task": c.task_description,
                    "maturity_at_time": c.maturity_at_time,
                    "constitutional_score": c.constitutional_score,
                }
                for c in cases
            ],
        }

    def ensure_session_canvas(self, session: TrainingSession, agent: AgentRegistry, proposal: AgentProposal) -> Optional[str]:
        """Create the session's MINI-CANVAS — one per training session.

        Renders the mentor lesson + student trust state + data scope as typed
        sections (document canvas) so the supervisor reviews the trainee's
        work visually, not as chat text. Idempotent: the canvas id is stored
        in supervisor_guidance; re-invocations reuse it. Audited into
        CanvasAudit under the chat-session-equivalent training session id.
        """
        guidance = (
            dict(session.supervisor_guidance)
            if isinstance(session.supervisor_guidance, dict)
            else {}
        )
        if guidance.get("canvas_id"):
            return guidance["canvas_id"]

        try:
            from core.models import Canvas, CanvasAudit

            role_key = guidance.get("role_template")
            if not isinstance(role_key, str):
                role_key = None

            with self.db.begin_nested():
                plan = guidance.get("lesson_plan") or {}
                tasks = plan.get("tasks") or []
                task_lines = "\n".join(f"- {t}" for t in tasks) or "- (lesson pending)"
                content = {
                    "type": "training_session",
                    "student": {"id": agent.id, "name": agent.name, "tier": agent.status,
                                "confidence": agent.confidence_score},
                    "mentor": plan.get("mentor") or "atom_main",
                    "domain": plan.get("domain") or "",
                    "objective": plan.get("objective", ""),
                    "tasks": tasks,
                    "materials": plan.get("materials", []),
                    "session_id": session.id,
                    "completed": bool(session.status == "completed"),
                    "performance_score": session.performance_score,
                }

                # CanvasAudit.session_id FKs to chat_sessions.id, so the
                # training chat must exist (and belong to this supervisor)
                # before the audit row is written.
                role_template_registry.ensure_training_chat(
                    self.db,
                    str(session.id),
                    session.supervisor_id,
                    role_key=role_key,
                )

                canvas = Canvas(
                    tenant_id=session.tenant_id or "default",
                    workspace_id=getattr(agent, "workspace_id", None),
                    created_by=session.supervisor_id or agent.created_by,
                    name=f"Training: {agent.name} — {plan.get('objective', 'session')}"[:255],
                    description=f"Mini-canvas for training session {session.id}",
                    canvas_type="document",
                    content=content,
                    status="active",
                )
                self.db.add(canvas)
                self.db.flush()  # assign canvas.id before audit rows reference it

                audit = CanvasAudit(
                    canvas_id=canvas.id,
                    tenant_id=session.tenant_id or "default",
                    # attribute to the supervised pass: same id keys the episode
                    session_id=str(session.id),
                    agent_id=agent.id,
                    canvas_type="document",
                    action_type="training_session_started",
                    user_id=session.supervisor_id,
                    details_json={"lesson_objective": plan.get("objective", ""), "source": "training_flow"},
                )
                self.db.add(audit)
                self.db.flush()  # keep the audit inside the savepoint

                guidance["canvas_id"] = canvas.id
                session.supervisor_guidance = guidance
                self.db.flush()

            logger.info(
                f"Session mini-canvas created: {canvas.id} for training {session.id}"
            )
            return canvas.id
        except Exception as canvas_err:
            logger.warning(f"mini-canvas creation failed (non-fatal): {canvas_err}")
            return None

    async def _build_lesson_plan(
        self, agent: AgentRegistry, proposal: AgentProposal
    ) -> Dict[str, Any]:
        """Mentor-proposed CONCRETE lesson for the first supervised session.

        Anchored in the hire's actual ingested data (real leads, real
        documents) so the supervisor edits a runnable plan instead of facing
        an empty form. Purely advisory — the supervisor can rewrite any part.
        """
        mentor = self._find_mentor(agent)
        mentor_name = mentor.name if mentor else "atom_main (self-directed)"
        data = proposal.proposal_data or {}
        objectives = (data.get("learning_objectives") or [])[:3]
        gaps = (data.get("capability_gaps") or [])[:4]

        # Sample real ingested leads for the exercises
        leads: List[Dict[str, Any]] = []
        try:
            from core.hybrid_data_ingestion import get_hybrid_ingestion_service

            handler = get_hybrid_ingestion_service("default").memory_handler
            if handler is not None and getattr(handler, "db", None) is None:
                ensure = getattr(handler, "_ensure_db", None)
                if callable(ensure):
                    ensure()
            if handler is not None and getattr(handler, "db", None) is not None:
                for table_name in handler.db.table_names():
                    if not str(table_name).startswith("integration_"):
                        continue
                    try:
                        tbl = handler.db.open_table(table_name)
                        # to_arrow (not to_lance — pylance is not installed)
                        arrow = tbl.to_arrow()
                        metas = arrow.column("metadata").to_pylist()
                        texts = arrow.column("text").to_pylist()
                        for meta_raw, text in zip(metas, texts):
                            try:
                                meta = json.loads(meta_raw or "{}")
                            except Exception:
                                meta = {}
                            if meta.get("record_type") != "lead":
                                continue
                            leads.append({
                                "name": "",
                                "text": str(text or "")[:160],
                            })
                    except Exception:
                        continue
                    if len(leads) >= 3:
                        break
        except Exception as lead_err:
            logger.debug(f"lesson lead sampling failed: {lead_err}")

        # Sales-flavored concrete pass when real leads exist; otherwise the
        # domain seed template keeps EVERY role's first session runnable.
        if leads:
            first = leads[0]["text"]
            second = leads[1]["text"] if len(leads) > 1 else first
            tasks = [
                f"Read this real lead and say what it likely needs: {first}",
                "Draft a 3-sentence opening email for it (draft only — never send)",
                f"Draft a short follow-up for a second lead: {second}",
            ]
        else:
            seed = _role_seed(agent.category)
            tasks = list(seed.get("tasks", []))
        if gaps:
            tasks.append(f"While working, self-check on: {', '.join(gaps)}")

        return {
            "mentor": mentor_name,
            "domain": (agent.category or "").lower(),
            "objective": (
                objectives[0]
                if objectives
                else _role_seed(agent.category).get("objective", "Complete one supervised pass")
            ),
            "tasks": tasks,
            "materials": [l["text"] for l in leads[:3]] or ["any ingested records"],
            "supervisor_note": (
                "Edit this lesson freely — reorder, reword, or replace tasks. "
                "Then open the training chat, have the hire do the tasks, and "
                "score the pass below when done."
            ),
        }

    def _count_mentored_sessions(self, agent_id: str) -> int:
        """Completed sessions whose proposal carried a mentor playbook."""
        sessions = self.db.query(TrainingSession).filter(
            TrainingSession.agent_id == agent_id,
            TrainingSession.status == "completed",
        ).all()
        mentored = 0
        for s in sessions:
            proposal = self.db.query(AgentProposal).filter(
                AgentProposal.id == s.proposal_id
            ).first()
            if proposal and (proposal.proposal_data or {}).get("mentor_playbook"):
                mentored += 1
        return mentored

    def _evaluate_intern_readiness(self, agent: AgentRegistry) -> Dict[str, Any]:
        """
        Multi-pathway STUDENT→INTERN gate (Round 86).

        Pathways (any one graduates — "1 of many" by design):
          - system_agent:  platform-built agents (atom_main, Chat Assistant)
                           bootstrap the product; apprenticeship is for hires.
          - mentor_taught: taught by a qualified mentor from its verified case
                           record; apprenticeship substitutes half of the
                           independent-evidence floor.
          - self_directed: unmentored — full session + episode + success-ratio
                           evidence.

        Confidence still accrues per session but is not, by itself, evidence.
        All floors are env-tunable so deployments calibrate strictness.
        """
        min_sessions = int(os.getenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", "3"))
        min_ratio = float(os.getenv("ATOM_PROMOTION_MIN_SUCCESS_RATIO", "0.7"))

        # Dynamic policy (seeded → tuned by domain history). Overrides the
        # static episode/session seeds when the domain has enough promoted
        # agents to tune on; env kill-switch ATOM_PROMOTION_DYNAMIC_TUNING.
        try:
            from core.promotion_policy_service import get_promotion_policy

            policy = get_promotion_policy(self.db, agent.category)
            min_sessions = policy["min_sessions"]
            min_episodes = int(policy["min_episodes"])
            min_ratio = float(policy["min_success_ratio"])
            policy_source = policy.get("source", "seeded")
        except Exception:
            min_episodes = int(os.getenv("ATOM_PROMOTION_MIN_EPISODES", "10"))
            policy_source = "seeded"

        if self._is_system_agent(agent):
            return {
                "ready": True,
                "pathway": "system_agent",
                "reason": None,
                "training_sessions": 0,
                "required_training_sessions": 0,
                "episodes": 0,
                "required_episodes": 0,
                "success_ratio": None,
                "required_success_ratio": min_ratio,
            }

        completed_sessions = self.db.query(TrainingSession).filter(
            TrainingSession.agent_id == agent.id,
            TrainingSession.status == "completed",
        ).count()

        episodes = self.db.query(AgentEpisode).filter(
            AgentEpisode.agent_id == agent.id,
        ).count()
        successful_episodes = self.db.query(AgentEpisode).filter(
            AgentEpisode.agent_id == agent.id,
            AgentEpisode.outcome == "success",
        ).count()
        ratio = (successful_episodes / episodes) if episodes else 0.0

        mentored_sessions = self._count_mentored_sessions(agent.id)
        mentor_episode_floor = -(-min_episodes // 2)  # ceil(min/2)

        pathways = []

        # Pathway: mentor_taught
        mentor_missing = []
        if mentored_sessions < min_sessions:
            mentor_missing.append(
                f"{mentored_sessions}/{min_sessions} mentored sessions"
            )
        if episodes < mentor_episode_floor:
            mentor_missing.append(f"{episodes}/{mentor_episode_floor} work episodes")
        elif episodes > 0 and ratio < min_ratio:
            mentor_missing.append(f"success ratio {ratio:.2f} < {min_ratio:.2f}")
        pathways.append({
            "pathway": "mentor_taught",
            "ready": not mentor_missing,
            "reason": "; needs " + ", ".join(mentor_missing) if mentor_missing else None,
            "training_sessions": mentored_sessions,
            "required_training_sessions": min_sessions,
        })

        # Pathway: self_directed
        solo_missing = []
        if completed_sessions < min_sessions:
            solo_missing.append(
                f"{completed_sessions}/{min_sessions} completed training sessions"
            )
        if episodes < min_episodes:
            solo_missing.append(f"{episodes}/{min_episodes} work episodes")
        elif episodes > 0 and ratio < min_ratio:
            solo_missing.append(f"success ratio {ratio:.2f} < {min_ratio:.2f}")
        pathways.append({
            "pathway": "self_directed",
            "ready": not solo_missing,
            "reason": "; needs " + ", ".join(solo_missing) if solo_missing else None,
            "training_sessions": completed_sessions,
            "required_training_sessions": min_sessions,
        })

        fired = next((p for p in pathways if p["ready"]), None)
        if fired:
            reason = None
        else:
            reason = "no pathway satisfied: " + " | ".join(
                f"[{p['pathway']}] needs {p['reason'].replace('; needs ', '')}"
                for p in pathways if not p["ready"]
            )
        return {
            "ready": fired is not None,
            "pathway": fired["pathway"] if fired else None,
            "reason": reason,
            "training_sessions": completed_sessions,
            "required_training_sessions": min_sessions,
            "mentored_sessions": mentored_sessions,
            "episodes": episodes,
            "required_episodes": min_episodes,
            "success_ratio": round(ratio, 3),
            "required_success_ratio": min_ratio,
            "policy_source": policy_source,
        }

    async def get_training_history(
        self,
        agent_id: str,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Retrieve agent's training history"""
        sessions = self.db.query(TrainingSession).filter(
            TrainingSession.agent_id == agent_id
        ).order_by(TrainingSession.created_at.desc()).limit(limit).all()

        history = []
        for session in sessions:
            proposal = self.db.query(AgentProposal).filter(
                AgentProposal.id == session.proposal_id
            ).first()

            history.append({
                "session_id": session.id,
                "proposal_id": session.proposal_id,
                "status": session.status,
                "started_at": session.started_at.isoformat() if session.started_at else None,
                "completed_at": session.completed_at.isoformat() if session.completed_at else None,
                "performance_score": session.performance_score,
                "confidence_boost": session.confidence_boost,
                "promoted_to_intern": session.promoted_to_intern,
                "training_duration_hours": session.duration_seconds / 3600 if session.duration_seconds else None,
                "proposal_title": proposal.title if proposal else None,
                "capability_gaps": proposal.proposal_data.get("capability_gaps", []) if proposal else []
            })

        return history

    async def estimate_training_duration(
        self,
        agent_id: str,
        capability_gaps: List[str],
        target_maturity: str
    ) -> TrainingDurationEstimate:
        """
        AI-generated training duration estimate based on multiple factors.

        Factors considered:
        - Agent's current confidence score (lower confidence → longer training)
        - Capability gaps identified (more gaps → longer training)
        - Historical training data (how long similar agents took)
        - Complexity of target tasks
        - Agent's learning rate (from previous training sessions)

        Returns:
            TrainingDurationEstimate with hours, confidence, reasoning
        """
        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id
        ).first()

        if not agent:
            raise ValueError(f"Agent {agent_id} not found")

        # Base estimation: 40 hours for student → intern transition
        base_hours = 40.0

        # Factor 1: Current confidence score (lower → longer training)
        # Confidence 0.0 → +20 hours, Confidence 0.4 → +4 hours
        confidence_factor = (0.5 - agent.confidence_score) * 50

        # Factor 2: Number of capability gaps
        # Each gap adds ~4 hours of training
        gaps_factor = len(capability_gaps) * 4

        # Factor 3: Historical data from similar agents
        similar_agents = await self._get_similar_agents_training_history(
            agent.category,
            target_maturity
        )

        if similar_agents:
            avg_hours = sum(a["duration_hours"] for a in similar_agents) / len(similar_agents)
            historical_factor = avg_hours
        else:
            historical_factor = base_hours

        # Factor 4: Agent's learning rate (from previous sessions)
        learning_rate = await self._calculate_learning_rate(agent_id)
        learning_factor = base_hours / learning_rate if learning_rate > 0 else base_hours

        # Calculate final estimate (weighted average)
        estimated_hours = (
            base_hours * 0.2 +
            confidence_factor * 0.2 +
            gaps_factor * 0.25 +
            historical_factor * 0.25 +
            learning_factor * 0.1
        )

        # Calculate confidence in estimate
        # Higher confidence if we have more historical data
        confidence = min(0.9, 0.5 + len(similar_agents) * 0.05)

        # Min/max bounds (10th/90th percentile)
        min_hours = estimated_hours * 0.7
        max_hours = estimated_hours * 1.5

        # Generate reasoning
        reasoning = f"""
Based on multiple factors:

1. **Current Confidence:** {agent.confidence_score:.2f} (target: 0.5 for INTERN)
   - Gap: {(0.5 - agent.confidence_score):.2f} confidence points

2. **Capability Gaps:** {len(capability_gaps)} identified
   - {', '.join(capability_gaps[:3])}
   {f'... and {len(capability_gaps) - 3} more' if len(capability_gaps) > 3 else ''}

3. **Historical Data:** {len(similar_agents)} similar {agent.category} agents
   - Average: {historical_factor:.1f} hours to reach INTERN level

4. **Learning Rate:** {learning_rate:.2f}x
   - {"Fast learner" if learning_rate > 1.0 else "Average pace" if learning_rate > 0.8 else "Needs more practice"}

**Estimated Duration:** {estimated_hours:.1f} hours
**Confidence Range:** {min_hours:.1f} - {max_hours:.1f} hours
        """.strip()

        return TrainingDurationEstimate(
            estimated_hours=round(estimated_hours, 1),
            confidence=round(confidence, 2),
            reasoning=reasoning,
            similar_agents=similar_agents,
            min_hours=round(min_hours, 1),
            max_hours=round(max_hours, 1)
        )

    # ========================================================================
    # Private Helper Methods
    # ========================================================================

    async def _identify_capability_gaps(
        self,
        agent: AgentRegistry,
        blocked_trigger: BlockedTriggerContext
    ) -> List[str]:
        """Identify capability gaps based on blocked trigger"""
        # Analyze trigger context to determine what capabilities were needed
        trigger_type = blocked_trigger.trigger_type
        trigger_context = blocked_trigger.trigger_context

        gaps = []

        # Common capability gaps by trigger type
        capability_mapping = {
            "agent_message": ["task_execution", "context_understanding", "response_generation"],
            "workflow_trigger": ["workflow_automation", "decision_making", "task_coordination"],
            "form_submit": ["data_validation", "form_processing", "state_management"],
            "canvas_update": ["data_visualization", "presentation", "chart_generation"]
        }

        # Add base gaps for trigger type
        if trigger_type in capability_mapping:
            gaps.extend(capability_mapping[trigger_type])

        # Category-specific gaps
        category_mapping = {
            "Finance": ["financial_analysis", "reconciliation", "reporting"],
            "Sales": ["lead_management", "crm_operations", "sales_process"],
            "Operations": ["process_automation", "inventory_management", "logistics"],
            "HR": ["policy_knowledge", "onboarding", "employee_data"],
            "Support": ["ticket_resolution", "customer_communication", "escalation_handling"]
        }

        if agent.category in category_mapping:
            gaps.extend(category_mapping[agent.category])

        # Dedupe while preserving order
        seen = set()
        return [x for x in gaps if not (x in seen or seen.add(x))]

    async def _generate_learning_objectives(
        self,
        agent: AgentRegistry,
        blocked_trigger: BlockedTriggerContext,
        capability_gaps: List[str]
    ) -> List[str]:
        """Generate learning objectives for training proposal"""
        objectives = []

        # Base objectives for all training
        objectives.extend([
            f"Understand {blocked_trigger.trigger_type} execution flow",
            "Demonstrate reliable task completion with minimal errors",
            "Show consistent decision-making patterns"
        ])

        # Capability-specific objectives
        for gap in capability_gaps[:5]:  # Max 5 gaps for focused training
            objectives.append(f"Develop proficiency in {gap.replace('_', ' ')}")

        # Category-specific objectives
        category_objectives = {
            "Finance": [
                "Accurately process financial data",
                "Identify and flag anomalies",
                "Generate compliant reports"
            ],
            "Sales": [
                "Effectively manage leads through pipeline",
                "Update CRM records accurately",
                "Follow sales process guidelines"
            ]
        }

        if agent.category in category_objectives:
            objectives.extend(category_objectives[agent.category])

        return objectives

    def _select_scenario_template(
        self,
        blocked_trigger: BlockedTriggerContext,
        agent_category: Optional[str] = None,
    ) -> str:
        """Select appropriate training scenario template.

        Domain-aware: the student agent's own category wins (it was hired
        into that domain); the trigger context is only a fallback signal.
        """
        # Map trigger context to scenario template
        scenario_mapping = {
            "Finance": "Finance Fundamentals",
            "Sales": "Sales Operations",
            "Operations": "Process Automation",
            "HR": "HR Management",
            "Support": "Customer Support"
        }

        # The hire's domain is authoritative
        if agent_category and agent_category in scenario_mapping:
            return scenario_mapping[agent_category]

        # Fall back to the triggering data's category, when present
        if "category" in blocked_trigger.trigger_context:
            category = blocked_trigger.trigger_context["category"]
            if category in scenario_mapping:
                return scenario_mapping[category]

        # Default to general training
        return "General Operations"

    def _calculate_confidence_boost(self, performance_score: float) -> float:
        """
        Calculate confidence boost based on performance score.

        Performance 0.0-0.3: 0.05 boost (poor)
        Performance 0.3-0.5: 0.10 boost (below average)
        Performance 0.5-0.7: 0.15 boost (good)
        Performance 0.7-1.0: 0.20 boost (excellent)
        """
        if performance_score < 0.3:
            return 0.05
        elif performance_score < 0.5:
            return 0.10
        elif performance_score < 0.7:
            return 0.15
        else:
            return 0.20

    async def _get_similar_agents_training_history(
        self,
        category: str,
        target_maturity: str
    ) -> List[Dict[str, Any]]:
        """Get training history from similar agents"""
        # Find agents in same category that reached target maturity
        similar_agents = self.db.query(AgentRegistry).filter(
            AgentRegistry.category == category,
            AgentRegistry.status == target_maturity,
            AgentRegistry.confidence_score >= 0.5
        ).all()

        history = []
        for agent in similar_agents[:5]:  # Max 5 similar agents
            # Get their training sessions
            sessions = self.db.query(TrainingSession).filter(
                TrainingSession.agent_id == agent.id,
                TrainingSession.status == "completed"
            ).all()

            if sessions:
                total_hours = sum(
                    s.duration_seconds / 3600 for s in sessions if s.duration_seconds
                )
                history.append({
                    "agent_id": agent.id,
                    "agent_name": agent.name,
                    "duration_hours": total_hours,
                    "session_count": len(sessions)
                })

        return history

    async def _calculate_learning_rate(self, agent_id: str) -> float:
        """
        Calculate agent's learning rate from previous training sessions.

        Returns:
            Learning rate multiplier (1.0 = average, >1.0 = fast learner, <1.0 = slow)
        """
        sessions = self.db.query(TrainingSession).filter(
            TrainingSession.agent_id == agent_id,
            TrainingSession.status == "completed",
            TrainingSession.performance_score.isnot(None)
        ).all()

        if not sessions:
            return 1.0  # Average for new agents

        # Calculate average performance improvement over time
        avg_performance = sum(
            s.performance_score for s in sessions
        ) / len(sessions)

        # Learning rate: performance_score / expected_performance (0.7)
        # 0.7 is expected performance for average agent
        learning_rate = avg_performance / 0.7

        # Clamp to reasonable range
        return max(0.5, min(2.0, learning_rate))
