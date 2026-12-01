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
        if not schema:
            return True
            
        try:
            from jsonschema import validate
            validate(instance=payload, schema=schema)
            return True
        except ImportError:
            # Fallback if jsonschema not installed: check keys at top level
            for key in schema.get("required", []):
                if key not in payload:
                    logger.error(f"Schema validation failed: missing required key '{key}'")
                    return False
            return True
        except Exception as e:
            logger.error(f"Handoff schema validation error: {e}")
            return False


    async def initiate_handoff(
        self,
        from_agent_id: str,
        to_agent_id: str,
        canvas_id: str,
        tenant_id: str,
        context: Dict,
        reason: str,
        initiated_by: Optional[str] = None,
        input_schema: Optional[Dict] = None,
        output_schema: Optional[Dict] = None
    ) -> Dict:
        """
        Initiate handoff from one agent to another.
        """
        # Verify agents exist
        from_agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == from_agent_id
        ).first()

        to_agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == to_agent_id
        ).first()

        if not from_agent or not to_agent:
            raise ValueError("Invalid agent IDs")

        # Verify canvas exists
        canvas = self.db.query(Canvas).filter(
            Canvas.id == canvas_id,
            Canvas.tenant_id == tenant_id
        ).first()

        if not canvas:
            raise ValueError("Invalid canvas ID")

        # Validate context against input_schema if provided
        if input_schema and not self.validate_handoff_payload(context, input_schema):
            raise ValueError("Handoff context does not match required input schema")

        # Create handoff record
        handoff = AgentHandoff(
            from_agent_id=from_agent_id,
            to_agent_id=to_agent_id,
            canvas_id=canvas_id,
            tenant_id=tenant_id,
            context=context,
            input_schema=input_schema,
            output_schema=output_schema,
            reason=reason,
            status="pending",
            initiated_at=datetime.now(timezone.utc)
        )

        self.db.add(handoff)
        self.db.commit()
        self.db.refresh(handoff)

        # Broadcast handoff to canvas room
        from core.websockets import get_connection_manager
        manager = get_connection_manager()

        await manager.broadcast_event(
            f"tenant:{tenant_id}:canvas:{canvas_id}",
            manager.AGENT_HANDOFF,
            {
                "handoff_id": str(handoff.id),
                "from_agent": {
                    "id": str(from_agent.id),
                    "name": from_agent.name,
                    "role": from_agent.category
                },
                "to_agent": {
                    "id": str(to_agent.id),
                    "name": to_agent.name,
                    "role": to_agent.category
                },
                "canvas_id": canvas_id,
                "reason": reason,
                "context": context,
                "status": "pending",
                "initiated_by": initiated_by,
                "timestamp": datetime.now(timezone.utc).isoformat()
            }
        )

        logger.info(
            f"Agent handoff initiated: {from_agent.name} -> {to_agent.name}",
            extra={
                "from_agent_id": from_agent_id,
                "to_agent_id": to_agent_id,
                "canvas_id": canvas_id,
                "tenant_id": tenant_id
            }
        )

        return {
            "handoff_id": str(handoff.id),
            "status": "pending",
            "message": f"Handoff initiated from {from_agent.name} to {to_agent.name}"
        }

    async def accept_handoff(
        self,
        handoff_id: str,
        agent_id: str,
        tenant_id: str
    ) -> Dict:
        """Accept handoff request."""
        handoff = self.db.query(AgentHandoff).filter(
            AgentHandoff.id == handoff_id
        ).first()

        if not handoff:
            raise ValueError("Handoff not found")

        if handoff.to_agent_id != agent_id:
            raise ValueError("Agent not authorized for this handoff")

        handoff.status = "accepted"
        handoff.responded_at = datetime.now(timezone.utc)

        self.db.commit()

        # Broadcast acceptance
        from core.websockets import get_connection_manager
        manager = get_connection_manager()

        await manager.broadcast_event(
            f"tenant:{tenant_id}:canvas:{handoff.canvas_id}",
            manager.AGENT_COORDINATION_RESPONSE,
            {
                "handoff_id": handoff_id,
                "status": "accepted",
                "agent_id": agent_id,
                "timestamp": datetime.now(timezone.utc).isoformat()
            }
        )

        return {"status": "accepted", "message": "Handoff accepted"}

    async def reject_handoff(
        self,
        handoff_id: str,
        agent_id: str,
        tenant_id: str,
        reason: str = None
    ) -> Dict:
        """Reject handoff request."""
        handoff = self.db.query(AgentHandoff).filter(
            AgentHandoff.id == handoff_id
        ).first()

        if not handoff:
            raise ValueError("Handoff not found")

        if handoff.to_agent_id != agent_id:
            raise ValueError("Agent not authorized for this handoff")

        handoff.status = "rejected"
        handoff.responded_at = datetime.now(timezone.utc)
        handoff.rejection_reason = reason

        self.db.commit()

        # Broadcast rejection
        from core.websockets import get_connection_manager
        manager = get_connection_manager()

        await manager.broadcast_event(
            f"tenant:{tenant_id}:canvas:{handoff.canvas_id}",
            manager.AGENT_COORDINATION_RESPONSE,
            {
                "handoff_id": handoff_id,
                "status": "rejected",
                "agent_id": agent_id,
                "reason": reason,
                "timestamp": datetime.now(timezone.utc).isoformat()
            }
        )

        return {"status": "rejected", "message": "Handoff rejected"}

    async def complete_handoff(
        self,
        handoff_id: str,
        result: Dict,
        tenant_id: str
    ) -> Dict:
        """Mark handoff as completed with result."""
        handoff = self.db.query(AgentHandoff).filter(
            AgentHandoff.id == handoff_id
        ).first()

        if not handoff:
            raise ValueError("Handoff not found")

        handoff.status = "completed"
        handoff.completed_at = datetime.now(timezone.utc)
        handoff.result = result

        self.db.commit()

        # Broadcast completion
        from core.websockets import get_connection_manager
        manager = get_connection_manager()

        await manager.broadcast_event(
            f"tenant:{tenant_id}:canvas:{handoff.canvas_id}",
            manager.AGENT_ACTION_COMPLETE,
            {
                "handoff_id": handoff_id,
                "status": "completed",
                "result": result,
                "timestamp": datetime.now(timezone.utc).isoformat()
            }
        )

        return {"status": "completed", "result": result}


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
            agent_id=agent_id,
            canvas_id=canvas_id,
            tenant_id=tenant_id,
            role=role,
            status="active",
            joined_at=datetime.now(timezone.utc)
        )

        self.db.add(presence)
        if commit:
            self.db.commit()
            await self.broadcast_agent_join_to_canvas(agent_id, canvas_id, tenant_id, role)
        else:
            self.db.flush()

        return {
            "status": "joined",
            "agent_id": agent_id,
            "canvas_id": canvas_id,
            "role": role
        }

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
        coordination_strategy: str = "sequential"
    ) -> Dict:
        """
        Coordinate multiple agents to complete a task together.
        """
        if coordination_strategy == "sequential":
            return await self._coordinate_sequential(canvas_id, tenant_id, task, required_agents)
        elif coordination_strategy == "coordinated_strategy":
            return await self._coordinate_diverse_strategy(canvas_id, tenant_id, task, required_agents)
        elif coordination_strategy == "dynamic":
            return await self._coordinate_dynamic(canvas_id, tenant_id, task, required_agents)
        else:
            raise ValueError(f"Coordination strategy {coordination_strategy} not supported yet in upstream.")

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

    async def _coordinate_diverse_strategy(
        self,
        canvas_id: str,
        tenant_id: str,
        task: str,
        required_specialties: List[str]
    ) -> Dict:
        """
        Initiates a coordinated strategy and recruits diverse specialty partners.
        """
        strategy_service = CoordinatedStrategyService(self.db)
        
        # 1. Identify initiator (system or first active agent)
        initiator_id = "system" # Default
        
        # 2. Initiate strategy
        strategy = strategy_service.initiate_strategy(
            tenant_id=tenant_id,
            title=f"Strategic Plan: {task[:50]}...",
            objective=task,
            initiator_agent_id=initiator_id
        )
        
        # 3. Recruit partners
        recruited = []
        for specialty in required_specialties:
            partner = strategy_service.recruit_diverse_partner(
                strategy.id, specialty
            )
            if partner:
                await self.add_agent_to_canvas(str(partner.id), canvas_id, tenant_id, role="strategic_partner")
                recruited.append({"agent_id": str(partner.id), "specialty": specialty})
                
        return {
            "strategy_id": strategy.id,
            "status": "negotiation_active",
            "recruited_partners": recruited
        }

    async def _coordinate_dynamic(
        self,
        canvas_id: str,
        tenant_id: str,
        task: str,
        required_agents: List[str],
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
            specialists = (
                self.db.query(AgentRegistry).filter(
                    AgentRegistry.id.in_(required_agents)
                ).all()
                if required_agents
                else []
            )

            llm = LLMService()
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
            initiated_by=user.id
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
