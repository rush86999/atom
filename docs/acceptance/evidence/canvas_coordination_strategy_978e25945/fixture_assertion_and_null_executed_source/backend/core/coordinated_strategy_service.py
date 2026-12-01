import logging
import uuid
from typing import Dict, List, Optional
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from core.models import CoordinatedStrategy, StrategyContribution, AgentRegistry

logger = logging.getLogger(__name__)

def select_diverse_partner(candidates, contributor_ids, existing_traits,
                           complementary_trait="risk_profile"):
    """Select from an already scoped snapshot; this function grants no access."""
    eligible = [agent for agent in candidates if agent.id not in contributor_ids]
    for agent in eligible:
        if agent.diversity_profile:
            trait_val = agent.diversity_profile.get(complementary_trait)
            if trait_val and trait_val not in existing_traits:
                return agent
    return eligible[0] if eligible else None


class CoordinatedStrategyService:
    """Manages collaboration among diverse specialty agents for coordinated strategies."""

    def __init__(self, db: Session):
        self.db = db

    def initiate_strategy(
        self, 
        tenant_id: str, 
        title: str, 
        objective: str, 
        initiator_agent_id: str,
        *, commit: bool = True, strategy_id: Optional[str] = None,
        add_initial_contribution: bool = True,
    ) -> CoordinatedStrategy:
        """Create a new strategic plan and add the first contribution."""
        strategy_id = strategy_id or str(uuid.uuid4())
        strategy = CoordinatedStrategy(
            id=strategy_id,
            tenant_id=tenant_id,
            title=title,
            objective=objective,
            status="negotiating"
        )
        self.db.add(strategy)
        
        # Add initiator's contribution
        agent = self.db.query(AgentRegistry).filter(AgentRegistry.id == initiator_agent_id).first()
        if agent and add_initial_contribution:
            contribution = StrategyContribution(
                id=str(uuid.uuid4()),
                strategy_id=strategy_id,
                agent_id=initiator_agent_id,
                specialty=agent.category or "general",
                content={"proposal": f"Initial strategy for {objective}"},
                status="proposed"
            )
            self.db.add(contribution)
        
        if commit:
            self.db.commit()
            self.db.refresh(strategy)
        else:
            self.db.flush()
        logger.info(f"Initiated coordinated strategy {strategy_id} by agent {initiator_agent_id}")
        return strategy

    def recruit_diverse_partner(
        self, 
        strategy_id: str, 
        target_specialty: str,
        complementary_trait: str = "risk_profile"
    ) -> Optional[AgentRegistry]:
        """Recruit an agent with a specific specialty and a DIFFERENT diversity profile."""
        strategy = self.db.query(CoordinatedStrategy).filter(CoordinatedStrategy.id == strategy_id).first()
        if not strategy:
            return None

        # Get existing contributors' traits
        existing_traits = []
        for c in strategy.contributions:
            if c.agent and c.agent.diversity_profile:
                val = c.agent.diversity_profile.get(complementary_trait)
                if val:
                    existing_traits.append(val)

        # Search for an agent with target specialty who has a NEW trait value.
        # Exclude agents who already contributed (including the initiator) —
        # recruiting a strategy's own participant as its "diverse partner"
        # defeats the purpose (and the fallback used to return the initiator).
        contributor_ids = [c.agent_id for c in strategy.contributions]
        query = self.db.query(AgentRegistry).filter(AgentRegistry.category == target_specialty)
        if contributor_ids:
            query = query.filter(~AgentRegistry.id.in_(contributor_ids))
        
        partner = select_diverse_partner(query.all(), contributor_ids,
            existing_traits, complementary_trait)
        if partner is not None:
            logger.info("Selected specialty partner %s for strategy %s", partner.id, strategy_id)
        return partner

    def add_contribution(
        self, 
        strategy_id: str, 
        agent_id: str, 
        content: Dict
    ) -> StrategyContribution:
        """Add a specialty contribution or critique to the strategy."""
        agent = self.db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).first()
        if not agent:
            raise ValueError("Agent not found")

        contribution = StrategyContribution(
            id=str(uuid.uuid4()),
            strategy_id=strategy_id,
            agent_id=agent_id,
            specialty=agent.category or "general",
            content=content,
            status="proposed"
        )
        self.db.add(contribution)
        self.db.commit()
        return contribution

    def finalize_strategy(self, strategy_id: str) -> bool:
        """Move strategy to approved status."""
        strategy = self.db.query(CoordinatedStrategy).filter(CoordinatedStrategy.id == strategy_id).first()
        if strategy:
            strategy.status = "approved"
            strategy.approved_at = datetime.now(timezone.utc)
            self.db.commit()
            return True
        return False


def _selection_material(db, identity):
    from services.canvas_context_service import _attachment_physical_row
    row = _attachment_physical_row(db, AgentRegistry, identity)
    return None if row is None else {key: row[key] for key in ("id", "category", "diversity_profile")}


def resolve_scoped_specialties(db, scope, specialties):
    """Resolve all targets before effects using the shared registry scope/selector."""
    from core.agent_access import agent_reader_condition
    from core.canvas_authority import CanvasAuthorityError
    import json
    selected, basis, traits = [], [], []
    for specialty in specialties:
        candidates = db.query(AgentRegistry).filter(agent_reader_condition(scope),
            AgentRegistry.category == specialty, AgentRegistry.enabled.is_(True),
            AgentRegistry.status.notin_(("running", "paused", "deprecated"))).populate_existing().all()
        partner = select_diverse_partner(candidates, selected, traits)
        if partner is None:
            raise CanvasAuthorityError("Requested specialty is unavailable", status_code=404, code="NOT_FOUND")
        material = _selection_material(db, partner.id)
        profile = None if material["diversity_profile"] is None else json.loads(material["diversity_profile"])
        if material["category"] != specialty or profile != partner.diversity_profile:
            raise CanvasAuthorityError("Specialty selection changed", status_code=409, code="STALE_ROSTER")
        selected.append(partner.id);basis.append(material)
        value = (partner.diversity_profile or {}).get("risk_profile")
        if value: traits.append(value)
    return selected, basis


def strategy_selection_matches(db, plan, *, claim=False):
    from core.canvas_run_resource import _claim_agent
    for material in plan.get("strategy_record", {}).get("selection", []):
        if _selection_material(db, material["id"]) != material:
            return False
        if claim and not _claim_agent(db, material):
            return False
    return True


def prepare_coordination_strategy(db, *, operation_id, actor, canvas_id, task, agent_ids, selection):
    """Prepare existing strategy/presence rows inside the original parent transaction."""
    from core.agent_coordination import MultiAgentCanvasService
    from core.models import AgentCanvasPresence
    from services.canvas_context_service import _attachment_physical_row
    identity = str(uuid.uuid5(uuid.NAMESPACE_URL, operation_id + ":strategy"))
    CoordinatedStrategyService(db).initiate_strategy(actor["tenant_id"],
        "Strategic Plan: " + task[:50] + "...", task, agent_ids[0],
        commit=False, strategy_id=identity, add_initial_contribution=False)
    presences, new_presences = [], []
    for agent_id in agent_ids:
        prepared = MultiAgentCanvasService(db).prepare_agent_presence(agent_id, canvas_id,
            actor["tenant_id"], role="strategic_partner",
            presence_id=str(uuid.uuid5(uuid.NAMESPACE_URL, operation_id + ":presence:" + agent_id)))
        presence = db.query(AgentCanvasPresence).filter_by(agent_id=agent_id,
            canvas_id=canvas_id, status="active").one()
        if presence.tenant_id != actor["tenant_id"]:
            raise ValueError("Original presence scope changed")
        presences.append(presence.id)
        if prepared["status"] == "joined": new_presences.append(presence.id)
    return {"id": identity, "selection": selection, "presence_ids": presences,
            "new_presence_ids": new_presences}


def strategy_intent_material(db, plan):
    from core.models import AgentCanvasPresence
    from services.canvas_context_service import _attachment_physical_row
    binding = plan["strategy_record"]
    row = _attachment_physical_row(db, CoordinatedStrategy, binding["id"])
    presence = []
    for identity in binding["presence_ids"]:
        material = _attachment_physical_row(db, AgentCanvasPresence, identity)
        presence.append(None if material is None else {key: material[key] for key in
            ("id", "agent_id", "canvas_id", "tenant_id", "role", "status", "joined_at", "left_at")})
    return {"strategy": None if row is None else {key: row[key] for key in
        ("id", "tenant_id", "title", "objective", "created_at")}, "presences": presence}


def strategy_state(db, plan):
    from services.canvas_context_service import _attachment_physical_row
    identity = plan["strategy_record"]["id"]
    contributions = db.query(StrategyContribution.id).filter_by(strategy_id=identity).order_by(StrategyContribution.id).all()
    return {"strategy": _attachment_physical_row(db, CoordinatedStrategy, identity),
        "contributions": [_attachment_physical_row(db, StrategyContribution, entry[0]) for entry in contributions]}


def prepare_actual_contributions(db, plan, report, operation_id):
    """Join truthful original outputs; no initial/fabricated contribution is emitted."""
    row = db.get(CoordinatedStrategy, plan["strategy_record"]["id"], populate_existing=True)
    if row is None or row.status != "negotiating":
        raise ValueError("Original strategy changed before finalization")
    for result in report["agent_results"]:
        if "output" not in result:
            continue
        agent = db.get(AgentRegistry, result["agent_id"], populate_existing=True)
        db.add(StrategyContribution(id=str(uuid.uuid5(uuid.NAMESPACE_URL,
            operation_id + ":contribution:" + result["agent_id"])), strategy_id=row.id,
            agent_id=result["agent_id"], specialty=agent.category,
            content={"proposal": result["output"], "execution_id": result["execution_id"],
                     "coordination_operation_id": operation_id, "model_provenance": result["model_provenance"]},
            status="final"))
    row.status = "executed" if report["status"] == "completed" else report["status"]
    db.flush()


async def notify_strategy_joins(db, *, user_id, operation_id):
    """Notify newly committed original joins only; replay never calls this."""
    from core.canvas_coordination_execution import _load_original
    from core.agent_decision_write_service import _fresh_session
    from core.agent_coordination import MultiAgentCanvasService
    from core.models import AgentCanvasPresence
    with _fresh_session(db) as fresh:
        plan, actor = _load_original(fresh, user_id=user_id, operation_id=operation_id)
        original = plan.get("strategy_record") or {}
        agents = [fresh.get(AgentCanvasPresence, identity).agent_id
                  for identity in original.get("new_presence_ids", [])]
    for agent_id in agents:
        await MultiAgentCanvasService(db).broadcast_agent_join_to_canvas(
            agent_id, plan["canvas_id"], actor["tenant_id"], "strategic_partner")
