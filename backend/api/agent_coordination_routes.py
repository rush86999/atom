"""
Agent coordination API routes for atom-upstream.

Provides endpoints for:
- Adding/removing agents from canvases
- Agent handoffs
- Multi-agent coordination
- Agent presence tracking
"""

import logging
from typing import Any, Dict, List, Optional
from fastapi import Depends, Query, HTTPException
from sqlalchemy.orm import Session

from api.auth_routes import get_current_user
from core.base_routes import BaseAPIRouter
from core.auth import get_current_user, User
from core.database import get_db
from core.models import User, AgentRegistry, Canvas
from core.agent_coordination import AgentHandoffProtocol, MultiAgentCanvasService
from core.rbac_service import Permission
from core.security_dependencies import require_permission

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/agent-coordination", tags=["Agent Coordination"])


def _same_coordination_subject(user: User, current_user: User):
    if str(user.id) != str(current_user.id):
        raise HTTPException(status_code=403, detail='Coordination principal changed')


@router.post("/canvas/{canvas_id}/agents/{agent_id}/join")
async def add_agent_to_canvas(canvas_id: str, agent_id: str,
    role: str = Query("collaborator", description="Agent role on canvas"),
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    operation_id: Optional[str] = None):
    """Delegate to the shared current-authority presence decision."""
    from services.canvas_context_service import write_canvas_attachment_decision
    from api.canvas_routes import _canvas_attachment_response
    _same_coordination_subject(user,current_user)
    result=await write_canvas_attachment_decision(db,user_id=str(current_user.id),canvas_id=canvas_id,
        agent_id=agent_id,role=role,operation_id=operation_id,required_permission=Permission.AGENT_RUN)
    payload=_canvas_attachment_response(result,operation_id,db=db,actor_id=str(current_user.id))
    return router.success_response(data={**payload,'status':payload['join_status'],'role':role},
        message='Agent added to canvas')


@router.delete("/canvas/{canvas_id}/agents/{agent_id}")
async def remove_agent_from_canvas(canvas_id: str, agent_id: str,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    operation_id: Optional[str] = None):
    from services.canvas_context_service import write_canvas_attachment_decision
    from api.canvas_routes import _canvas_attachment_response
    _same_coordination_subject(user,current_user)
    result=await write_canvas_attachment_decision(db,user_id=str(current_user.id),canvas_id=canvas_id,
        agent_id=agent_id,operation_id=operation_id,detach=True,required_permission=Permission.AGENT_RUN)
    payload=_canvas_attachment_response(result,operation_id,'canvas-detach',db=db,actor_id=str(current_user.id))
    return router.success_response(data={**payload,'status':payload['join_status']},
        message='Agent removed from canvas')


@router.get("/canvas/{canvas_id}/agents")
async def get_canvas_agents(canvas_id: str,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from services.canvas_context_service import read_canvas_attached_agents
    _same_coordination_subject(user,current_user)
    result=read_canvas_attached_agents(db,user_id=str(current_user.id),canvas_id=canvas_id,
        required_permission=Permission.AGENT_VIEW)
    if result.get('status')!='verified':
        raise HTTPException(status_code=int(result.get('http_status') or 503),
            detail={'error':result.get('error_code'),'verification':result.get('verification')})
    items=[{'agent_id':agent['agent_id'],'name':agent['name'],'role':agent['presence_role'],
            'joined_at':agent['joined_at']} for agent in result['data']['agents']]
    return router.success_list_response(items=items,total=len(items),
        message=f'Retrieved {len(items)} agents on canvas')


@router.post("/canvas/{canvas_id}/handoffs")
async def initiate_agent_handoff(
    canvas_id: str,
    from_agent_id: str,
    to_agent_id: str,
    reason: str,
    context: Optional[Dict[str, Any]] = None,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Initiate a handoff from one agent to another on a canvas.
    """
    protocol = AgentHandoffProtocol(db)
    result = await protocol.initiate_handoff(
        from_agent_id=from_agent_id,
        to_agent_id=to_agent_id,
        canvas_id=canvas_id,
        tenant_id=user.tenant_id,
        context=context or {},
        reason=reason,
        initiated_by=user.id
    )

    return router.success_response(
        data=result,
        message="Agent handoff initiated"
    )


@router.post("/handoffs/{handoff_id}/accept")
async def accept_agent_handoff(
    handoff_id: str,
    agent_id: str,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Accept an agent handoff request."""
    # In upstream, we might need to verify the agent belongs to the tenant.
    protocol = AgentHandoffProtocol(db)
    result = await protocol.accept_handoff(
        handoff_id=handoff_id,
        agent_id=agent_id,
        tenant_id=user.tenant_id
    )

    return router.success_response(
        data=result,
        message="Handoff accepted"
    )


@router.post("/handoffs/{handoff_id}/reject")
async def reject_agent_handoff(
    handoff_id: str,
    agent_id: str,
    reason: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Reject an agent handoff request."""
    protocol = AgentHandoffProtocol(db)
    result = await protocol.reject_handoff(
        handoff_id=handoff_id,
        agent_id=agent_id,
        tenant_id=user.tenant_id,
        reason=reason
    )

    return router.success_response(
        data=result,
        message="Handoff rejected"
    )


@router.post("/handoffs/{handoff_id}/complete")
async def complete_agent_handoff(
    handoff_id: str,
    result_data: Dict[str, Any],
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """ Mark an agent handoff as completed with result. """
    protocol = AgentHandoffProtocol(db)
    result = await protocol.complete_handoff(
        handoff_id=handoff_id,
        result=result_data,
        tenant_id=user.tenant_id
    )

    return router.success_response(
        data=result,
        message="Handoff completed"
    )


@router.get("/canvas/{canvas_id}/handoffs")
async def get_canvas_handoffs(
    canvas_id: str,
    status: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all handoffs for a canvas."""
    from core.models import AgentHandoff
    
    query = db.query(AgentHandoff).filter(
        AgentHandoff.canvas_id == canvas_id,
        AgentHandoff.tenant_id == user.tenant_id
    )
    
    if status:
        query = query.filter(AgentHandoff.status == status)
        
    handoffs = query.all()

    handoff_list = [
        {
            "handoff_id": str(h.id),
            "from_agent_id": h.from_agent_id,
            "to_agent_id": h.to_agent_id,
            "status": h.status,
            "reason": h.reason,
            "initiated_at": h.initiated_at.isoformat() if h.initiated_at else None
        }
        for h in handoffs
    ]

    return router.success_list_response(
        items=handoff_list,
        total=len(handoff_list),
        message=f"Retrieved {len(handoff_list)} handoffs"
    )


@router.post("/canvas/{canvas_id}/coordinate")
async def coordinate_agents(
    canvas_id: str,
    task: str,
    required_agents: List[str],
    coordination_strategy: str = Query("sequential", description="Strategy: sequential, coordinated_strategy"),
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Coordinate multiple agents to complete a task together.
    """
    service = MultiAgentCanvasService(db)
    result = await service.coordinate_agents(
        canvas_id=canvas_id,
        tenant_id=user.tenant_id,
        task=task,
        required_agents=required_agents,
        coordination_strategy=coordination_strategy
    )

    return router.success_response(
        data=result,
        message="Coordination initiated"
    )
