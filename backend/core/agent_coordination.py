"""
Agent coordination service for multi-agent canvas collaboration.

Provides:
- Agent handoff protocols
- Multi-agent coordination (sequential, parallel, consensus)
- Agent presence management on canvases
"""

from typing import Dict, List, Optional
from datetime import datetime, timezone
import logging
from sqlalchemy.orm import Session
from core.models import AgentRegistry, Canvas, Tenant, User, AgentHandoff, AgentCanvasPresence
from core.coordinated_strategy_service import CoordinatedStrategyService

logger = logging.getLogger(__name__)


def active_canvas_agents(db: Session, canvas_id: str, *, scope: Optional[Dict] = None,
                         tenant_id: Optional[str] = None) -> List[Dict]:
    """The hires explicitly attached to a canvas (AgentCanvasPresence rows
    still ``active``), newest join first, joined to their AgentRegistry row.

    This is the authoritative "who works here" signal for everything that
    must refuse when a canvas has no hire — the data-load gate and the
    training-context resolution both read it. Created via the attach route
    (POST /api/canvas/{id}/agents) or join_canvas; presence written only by
    backend internals before those existed stays rare and legacy. Authenticated
    readers pass their authoritative scope and Canvas tenant; omitted keywords
    retain the existing internal caller contract.
    """
    query = (
        db.query(AgentCanvasPresence, AgentRegistry)
        .join(AgentRegistry, AgentRegistry.id == AgentCanvasPresence.agent_id)
        .filter(AgentCanvasPresence.canvas_id == canvas_id,
                AgentCanvasPresence.status == "active"))
    if scope is not None:
        from core.agent_access import agent_reader_condition
        query = query.filter(agent_reader_condition(scope))
    if tenant_id is not None:
        query = query.filter(AgentCanvasPresence.tenant_id == str(tenant_id))
    pairs = query.order_by(AgentCanvasPresence.joined_at.desc()).all()
    agents: List[Dict] = []
    for presence, agent in pairs:
        agents.append({
            "agent_id": agent.id,
            "canvas_id": canvas_id,
            "name": agent.display_name or agent.name,
            "description": agent.description,
            "category": agent.category,
            "maturity": agent.status,
            "confidence": agent.confidence_score,
            "presence_role": presence.role,
            "joined_at": presence.joined_at.isoformat() if presence.joined_at else None,
        })
    return agents


def current_canvas_agents(db: Session, canvas_id: str, user_id: str) -> List[Dict]:
    """Reuse the public current-principal reader for authenticated consumers.

    The local import avoids a module cycle; this adds no permission policy.
    A typed refusal must reach the API before ingestion or dispatch starts.
    """
    from services.canvas_context_service import read_canvas_attached_agents
    from core.canvas_authority import CanvasAuthorityError
    result = read_canvas_attached_agents(db, user_id=str(user_id), canvas_id=str(canvas_id))
    if result.get('status') != 'verified':
        raise CanvasAuthorityError('Canvas hire selection could not be verified',
            status_code=int(result.get('http_status') or 503),
            code=result.get('error_code') or 'READBACK_UNAVAILABLE')
    return result['data']['agents']


def canvas_load_role(db: Session, canvas_id: str, *, user_id: Optional[str] = None) -> Optional[str]:
    """Role tag for a canvas-scoped data load: the newest attached hire's
    category (feeds the ingestion pipeline's role-aware recall tag).

    Returns None when the canvas has NO attached hire — every canvas-scoped
    load path must refuse in that case (a canvas loads data only through its
    hire), with 409 NO_AGENT_ON_CANVAS at the API boundary.
    """
    agents = (current_canvas_agents(db, canvas_id, user_id) if user_id is not None
              else active_canvas_agents(db, canvas_id))
    if not agents:
        return None
    return agents[0].get("category")


class AgentHandoffProtocol:
    """
    Protocol for coordinating handoffs between agents on a canvas.

    Enables agents to:
    - Initiate handoffs to other agents
    - Accept/reject handoffs
    - Pass context between agents
    - Track handoff completion
    - Validate I/O schemas
    """

    def __init__(self, db: Session):
        self.db = db

    def validate_handoff_payload(self, payload: Dict, schema: Dict) -> bool:
        """
        Validate a handoff payload against a provided JSON schema.
        Reduces 'Coordination Tax' by catching errors early.
        """
        if schema is None:
            return True
        if not isinstance(schema, dict):
            return False
        if not schema:
            return True
            
        try:
            from jsonschema import validate
            validate(instance=payload, schema=schema)
            return True
        except ImportError:
            from core.canvas_authority import CanvasAuthorityError
            raise CanvasAuthorityError('Handoff schema validator unavailable',
                status_code=503, code='SCHEMA_VALIDATOR_UNAVAILABLE')
        except Exception as e:
            logger.error("Handoff schema validation error: error_class=%s", type(e).__name__)
            return False


    async def _decision(self, **kwargs):
        from core.canvas_handoff_write_service import write_handoff_decision, HandoffDecisionError
        outcome = await write_handoff_decision(self.db, **kwargs)
        if outcome.get('status') not in ('verified', 'already_applied'):
            from core.agent_decision_write_service import _operation_id, retain_original_refusal
            original = kwargs.get('operation_id')
            if original:
                try:
                    original = _operation_id('canvas-handoff', original)
                except ValueError:
                    original = None
            outcome = retain_original_refusal(self.db, outcome, operation_id=original,
                actor_id=kwargs.get('user_id'))
            raise HandoffDecisionError(outcome)
        return outcome['data']

    async def initiate_handoff(self, from_agent_id: str, to_agent_id: str,
            canvas_id: str, tenant_id: str, context: Dict, reason: str,
            initiated_by: Optional[str] = None, input_schema: Optional[Dict] = None,
            output_schema: Optional[Dict] = None, *, operation_id: Optional[str] = None) -> Dict:
        # tenant_id is a compatibility label, not authority. The active principal
        # and durable Canvas select the effective personal/account scope.
        return await self._decision(user_id=initiated_by, kind='create', canvas_id=canvas_id,
            from_agent_id=from_agent_id, to_agent_id=to_agent_id, context=context,
            reason=reason, input_schema=input_schema, output_schema=output_schema,
            operation_id=operation_id)

    async def accept_handoff(self, handoff_id: str, agent_id: str, tenant_id: str,
            *, user_id: Optional[str] = None, operation_id: Optional[str] = None) -> Dict:
        return await self._decision(user_id=user_id, kind='accept', handoff_id=handoff_id,
            agent_id=agent_id, operation_id=operation_id)

    async def reject_handoff(self, handoff_id: str, agent_id: str, tenant_id: str,
            reason: str = None, *, user_id: Optional[str] = None,
            operation_id: Optional[str] = None) -> Dict:
        return await self._decision(user_id=user_id, kind='reject', handoff_id=handoff_id,
            agent_id=agent_id, reason=reason, operation_id=operation_id)

    async def complete_handoff(self, handoff_id: str, result: Dict, tenant_id: str,
            *, user_id: Optional[str] = None, operation_id: Optional[str] = None) -> Dict:
        return await self._decision(user_id=user_id, kind='complete', handoff_id=handoff_id,
            result=result, operation_id=operation_id)


class MultiAgentCanvasService:
    """
    Coordinate multiple agents working on the same canvas.
    """

    def __init__(self, db: Session):
        self.db = db
        self.handoff_protocol = AgentHandoffProtocol(db)

    async def add_agent_to_canvas(
        self,
        agent_id: str,
        canvas_id: str,
        tenant_id: str,
        role: str = "collaborator",
        *, commit: bool = True,
    ) -> Dict:
        """
        Add an agent to a canvas collaboration session.

        commit=False prepares SQL only; the caller commits/rolls back and may
        invoke broadcast_agent_join_to_canvas after verified durable readback.
        """
        result = self.prepare_agent_presence(agent_id, canvas_id, tenant_id, role=role)
        if result["status"] == "joined" and commit:
            self.db.commit()
            await self.broadcast_agent_join_to_canvas(agent_id, canvas_id, tenant_id, role)
        return result

    def prepare_agent_presence(self, agent_id: str, canvas_id: str, tenant_id: str,
                               role: str = "collaborator", *, presence_id=None):
        """Existing presence preparation; never commits or emits a notification."""
        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id
        ).first()

        canvas = self.db.query(Canvas).filter(
            Canvas.id == canvas_id,
            Canvas.tenant_id == tenant_id
        ).first()

        if not agent or not canvas:
            raise ValueError("Invalid agent or canvas ID")

        # Check existing presence
        existing = self.db.query(AgentCanvasPresence).filter(
            AgentCanvasPresence.agent_id == agent_id,
            AgentCanvasPresence.canvas_id == canvas_id,
            AgentCanvasPresence.status == "active"
        ).first()

        if existing:
            return {"status": "already_present", "message": "Agent already on canvas"}

        # Add presence
        presence = AgentCanvasPresence(
            **({"id": presence_id} if presence_id is not None else {}),
            agent_id=agent_id,
            canvas_id=canvas_id,
            tenant_id=tenant_id,
            role=role,
            status="active",
            joined_at=datetime.now(timezone.utc)
        )

        self.db.add(presence)
        self.db.flush()
        return {"status": "joined", "agent_id": agent_id,
                "canvas_id": canvas_id, "role": role}

    async def broadcast_agent_join_to_canvas(
        self, agent_id: str, canvas_id: str, tenant_id: str, role: str,
    ) -> bool:
        """Notify only a durably present hire; preparation cannot emit a join.

        Source names/roles come from fresh SQL, not an ORM identity captured
        before commit. This is a notification helper, not an authority grant.
        """
        from core.agent_decision_write_service import _fresh_session
        from core.orm_transaction_ownership import caller_has_orm_writes
        # A shared-connection in-memory store can echo uncommitted rows into a
        # second Session. Refuse pending caller SQL before any readback so a
        # notification cannot mistake that echo for a committed join.
        if caller_has_orm_writes(self.db):
            return False
        with _fresh_session(self.db) as fresh:
            presence = fresh.query(AgentCanvasPresence).filter(
                AgentCanvasPresence.agent_id == str(agent_id),
                AgentCanvasPresence.canvas_id == str(canvas_id),
                AgentCanvasPresence.tenant_id == str(tenant_id),
                AgentCanvasPresence.status == "active",
                AgentCanvasPresence.role == role).first()
            canvas = fresh.query(Canvas.id).filter(Canvas.id == str(canvas_id),
                                                  Canvas.tenant_id == str(tenant_id)).first()
            agent = fresh.get(AgentRegistry, str(agent_id))
            if presence is None or canvas is None or agent is None:
                return False
            agent_name, agent_category = agent.name, agent.category
        # Broadcast only after independent durable presence readback.
        from core.websockets import get_connection_manager
        manager = get_connection_manager()

        await manager.broadcast_event(
            f"tenant:{tenant_id}:canvas:{canvas_id}",
            manager.AGENT_JOIN_CANVAS,
            {
                "agent_id": agent_id,
                "agent_name": agent_name,
                "agent_role": agent_category,
                "canvas_role": role,
                "status": "active",
                "timestamp": datetime.now(timezone.utc).isoformat()
            }
        )

        return True

    async def remove_agent_from_canvas(
        self,
        agent_id: str,
        canvas_id: str,
        tenant_id: str,
        *, commit: bool = True
    ) -> Dict:
        """Remove an agent from a canvas collaboration session."""
        presence = self.db.query(AgentCanvasPresence).filter(
            AgentCanvasPresence.agent_id == agent_id,
            AgentCanvasPresence.canvas_id == canvas_id,
            AgentCanvasPresence.tenant_id == tenant_id,
            AgentCanvasPresence.status == "active"
        ).first()

        if not presence:
            return {"status": "not_present", "message": "Agent not on canvas"}

        presence.status = "left"
        presence.left_at = datetime.now(timezone.utc)

        if commit:
            self.db.commit()
            await self.broadcast_agent_leave_from_canvas(agent_id, canvas_id, tenant_id)
        else:
            self.db.flush()
        return {"status": "removed", "agent_id": agent_id}

    async def broadcast_agent_leave_from_canvas(self, agent_id: str, canvas_id: str, tenant_id: str):
        """Best-effort delivery only after durable leave; never a permission grant."""
        from core.orm_transaction_ownership import caller_has_orm_writes
        from core.agent_decision_write_service import caller_work_pending, _fresh_session
        if caller_work_pending(self.db) or caller_has_orm_writes(self.db):
            return False
        with _fresh_session(self.db) as fresh:
            remaining = fresh.query(AgentCanvasPresence).filter(
                AgentCanvasPresence.agent_id == agent_id,
                AgentCanvasPresence.canvas_id == canvas_id,
                AgentCanvasPresence.tenant_id == tenant_id,
                AgentCanvasPresence.status == 'active').first()
            if remaining is not None:
                return False
        # Broadcast leave
        from core.websockets import get_connection_manager
        manager = get_connection_manager()

        await manager.broadcast_event(
            f"tenant:{tenant_id}:canvas:{canvas_id}",
            manager.AGENT_LEAVE_CANVAS,
            {
                "agent_id": agent_id,
                "canvas_id": canvas_id,
                "timestamp": datetime.now(timezone.utc).isoformat()
            }
        )

        return True

    async def coordinate_agents(
        self,
        canvas_id: str,
        tenant_id: str,
        task: str,
        required_agents: List[str],
        coordination_strategy: str = "sequential",
        *, user_id: Optional[str] = None, operation_id: Optional[str] = None,
    ) -> Dict:
        """Coordinate for a current authenticated actor, including direct callers."""
        from types import SimpleNamespace
        from core import agent_decision_write_service as decisions
        from core.canvas_authority import CanvasAuthorityError
        from core.canvas_coordination_execution import (
            CoordinationDecisionError, admit_coordination_plan, coordination_data,
            execute_original_sequential, read_original_coordination)
        from services.canvas_context_service import CanvasContextService
        from core.models import UserRole
        from core.rbac_service import RBACService, Permission
        from core.orm_transaction_ownership import caller_has_orm_writes
        if decisions.caller_work_pending(self.db) or caller_has_orm_writes(self.db):
            raise CoordinationDecisionError(decisions._not_applied(
                "Finish caller-owned work before coordination"))
        actor = decisions._resolve_actor(self.db, SimpleNamespace(id=str(user_id or "")),
            minimum_role=UserRole.MEMBER, authority_label="Canvas coordination")
        if not actor.get("ok"):
            raise CoordinationDecisionError(decisions._actor_refusal(actor))
        if not RBACService.check_permission(SimpleNamespace(role=actor["role"]), Permission.AGENT_RUN):
            raise CoordinationDecisionError(decisions._refused(
                "Current role cannot run agents", http_status=403, error_code="PERMISSION_DENIED"))
        # Read the real Canvas authority before planning, specialty recruitment,
        # presence writes or model dispatch. tenant_id is a compatibility hint.
        authority = CanvasContextService(self.db, tenant_id=actor["tenant_id"])._read_context_authority(
            str(canvas_id), actor["id"])
        if tenant_id is not None and str(tenant_id) not in (
                str(actor["raw_tenant_id"]), str(actor["tenant_id"])):
            raise CanvasAuthorityError("Coordination scope changed", status_code=403,
                                       code="AUTHORITY_CHANGED")
        execution_mode = None
        if coordination_strategy == "dynamic":
            try:
                from core.dytopo_router import DYTOPO_ROUTING_ENABLED
                enabled = bool(DYTOPO_ROUTING_ENABLED)
            except Exception as exc:
                logger.warning("Dynamic router unavailable: error_class=%s", type(exc).__name__)
                enabled = False
            if enabled:
                # A flag change never turns replay of original fallback work
                # into permission for another planner/model call.
                original = admit_coordination_plan(self.db, user_id=actor["id"],
                    canvas_id=canvas_id, task=task, requested_targets=required_agents,
                    agent_ids=required_agents, strategy="dynamic", operation_id=operation_id,
                    read_only=True)
                if original.get("status") in ("verified", "already_applied"):
                    return coordination_data(read_original_coordination(self.db,
                        user_id=actor["id"], operation_id=original["operation_id"]))
                if (original.get("error_code") != "NOT_FOUND"
                        or original.get("verification", {}).get("effect") != "none"):
                    raise CoordinationDecisionError(original)
                from core.agent_access import scoped_agent_for_scope
                specialists = [scoped_agent_for_scope(self.db, authority["agent_scope"], identity)
                               for identity in required_agents]
                if any(agent is None for agent in specialists):
                    raise CanvasAuthorityError("Agent not found", status_code=404, code="NOT_FOUND")
                # Enabled planning is still an explicit unqualified path;
                # scope validation does not certify budgeted canonical work.
                return await self._coordinate_dynamic(canvas_id, tenant_id, task, required_agents,
                    specialists=specialists, actor=actor)
            execution_mode = "sequential_fallback"
        if coordination_strategy in ("sequential", "coordinated_strategy", "dynamic"):
            decision = admit_coordination_plan(self.db, user_id=actor["id"],
                canvas_id=canvas_id, task=task, requested_targets=required_agents,
                agent_ids=(None if coordination_strategy == "coordinated_strategy" else required_agents),
                strategy=coordination_strategy, operation_id=operation_id,
                execution_mode=execution_mode)
            if decision.get("status") not in ("verified", "already_applied"):
                raise CoordinationDecisionError(decision)
            identity = decision["operation_id"]
            if decision["status"] == "already_applied":
                return coordination_data(read_original_coordination(self.db,
                    user_id=actor["id"], operation_id=identity))
            if coordination_strategy == "coordinated_strategy":
                from core.coordinated_strategy_service import notify_strategy_joins
                try:
                    await notify_strategy_joins(self.db, user_id=actor["id"], operation_id=identity)
                except Exception as exc:
                    logger.warning("Committed strategy join notification unavailable: error_class=%s", type(exc).__name__)
            bind = self.db.get_bind()
            return coordination_data(await execute_original_sequential(user_id=actor["id"],
                operation_id=identity, db_factory=lambda: Session(bind=bind)))
        else:
            raise CoordinationDecisionError(decisions._refused(
                "Unsupported coordination strategy", http_status=422, error_code="VALIDATION_ERROR"))

    async def _coordinate_sequential(
        self,
        canvas_id: str,
        tenant_id: str,
        task: str,
        required_agents: List[str]
    ) -> Dict:
        """Sequential coordination: Agent 1 -> Agent 2 -> Agent 3."""
        # This is a simplified version for the first wave
        context = {"task": task}
        return {
            "coordination_type": "sequential",
            "task": task,
            "status": "initiated",
            "required_agents": required_agents
        }

    async def _coordinate_diverse_strategy(self, canvas_id: str, tenant_id: str,
        task: str, required_specialties: List[str], *, user_id=None, operation_id=None) -> Dict:
        """Compatibility wrapper over the same authenticated original-plan entry."""
        return await self.coordinate_agents(canvas_id, tenant_id, task, required_specialties,
            coordination_strategy="coordinated_strategy", user_id=user_id, operation_id=operation_id)

    async def _coordinate_dynamic(
        self,
        canvas_id: str,
        tenant_id: str,
        task: str,
        required_agents: List[str],
        *, specialists, actor,
    ) -> Dict:
        """DyTopo-guided coordination (single-tenant port).

        Flag-gated via ``DYTOPO_ROUTING_ENABLED``. Falls back to sequential on
        any error or when the flag is off.
        """
        try:
            from core.dytopo_router import DYTOPO_ROUTING_ENABLED, DyTopoRouter
            from core.llm_service import LLMService
        except Exception as exc:
            logger.debug("dytopo imports failed; falling back to sequential: %s", exc)
            return await self._coordinate_sequential(canvas_id, tenant_id, task, required_agents)

        if not DYTOPO_ROUTING_ENABLED:
            return await self._coordinate_sequential(canvas_id, tenant_id, task, required_agents)

        try:
            llm = LLMService(workspace_id=actor["workspace_id"], tenant_id=actor["tenant_id"])
            router = DyTopoRouter(db=self.db, llm=llm)
            topology = await router.compute_round_topology(
                execution_id=f"canvas:{canvas_id}",
                specialists=specialists,
                prior_state=None,
            )

            return {
                "coordination_type": "dynamic",
                "task": task,
                "status": "initiated",
                "topology": topology,
                "required_agents": required_agents,
            }
        except Exception as exc:
            logger.debug("dytopo _coordinate_dynamic failed; falling back: %s", exc)
            return await self._coordinate_sequential(canvas_id, tenant_id, task, required_agents)


# WebSocket handler function for agent handoffs
async def handle_agent_handoff(
    room_id: str,
    data: Dict,
    user: User,
    tenant_id: str,
    db: Session
):
    """
    Handle agent handoff message from WebSocket.
    """
    from_agent = data.get("from_agent")
    to_agent = data.get("to_agent")
    canvas_id = data.get("canvas_id")
    context = data.get("context", {})
    reason = data.get("reason", "User initiated")

    if not all([from_agent, to_agent, canvas_id]):
        logger.error("Invalid agent_handoff message: missing required fields")
        return

    protocol = AgentHandoffProtocol(db)

    try:
        result = await protocol.initiate_handoff(
            from_agent_id=from_agent,
            to_agent_id=to_agent,
            canvas_id=canvas_id,
            tenant_id=tenant_id,
            context=context,
            reason=reason,
            initiated_by=user.id,
            operation_id=data.get("operation_id")
        )

        logger.info(f"Agent handoff successful: {result}")

    except Exception as e:
        logger.error(f"Agent handoff failed: {e}", 
                     extra={
                         "room_id": room_id, 
                         "tenant_id": tenant_id,
                         "canvas_id": canvas_id,
                         "from_agent": from_agent,
                         "to_agent": to_agent
                     },
                     exc_info=True)
