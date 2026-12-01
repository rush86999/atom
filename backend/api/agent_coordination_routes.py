"""
Agent coordination API routes for atom-upstream.

Provides endpoints for:
- Adding/removing agents from canvases
- Agent handoffs
- Multi-agent coordination
- Agent presence tracking
"""

import logging
from typing import Any, Dict, List, Optional, Union, Literal
from pydantic import BaseModel, ConfigDict, StrictStr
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


async def _handoff_boundary(db, current_user, operation_id, call):
    from core.canvas_handoff_write_service import HandoffDecisionError
    from api.canvas_routes import _canvas_attachment_response
    try:
        return await call
    except HandoffDecisionError as exc:
        return _canvas_attachment_response(exc.decision, operation_id, 'canvas-handoff',
            db=db, actor_id=str(current_user.id))


@router.post("/canvas/{canvas_id}/handoffs")
async def initiate_agent_handoff(canvas_id: str, from_agent_id: str, to_agent_id: str,
    reason: str, context: Optional[Dict[str, Any]] = None,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    operation_id: Optional[str] = None):
    _same_coordination_subject(user, current_user)
    result = await _handoff_boundary(db, current_user, operation_id,
        AgentHandoffProtocol(db).initiate_handoff(from_agent_id=from_agent_id,
            to_agent_id=to_agent_id, canvas_id=canvas_id, tenant_id=user.tenant_id,
            context=context if context is not None else {}, reason=reason,
            initiated_by=str(current_user.id), operation_id=operation_id))
    return router.success_response(data=result, message='Handoff initiated')


@router.post("/handoffs/{handoff_id}/accept")
async def accept_agent_handoff(handoff_id: str, agent_id: str,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    operation_id: Optional[str] = None):
    _same_coordination_subject(user, current_user)
    result = await _handoff_boundary(db, current_user, operation_id,
        AgentHandoffProtocol(db).accept_handoff(handoff_id=handoff_id, agent_id=agent_id,
            tenant_id=user.tenant_id, user_id=str(current_user.id), operation_id=operation_id))
    return router.success_response(data=result, message='Handoff accepted')


@router.post("/handoffs/{handoff_id}/reject")
async def reject_agent_handoff(handoff_id: str, agent_id: str, reason: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    operation_id: Optional[str] = None):
    _same_coordination_subject(user, current_user)
    result = await _handoff_boundary(db, current_user, operation_id,
        AgentHandoffProtocol(db).reject_handoff(handoff_id=handoff_id, agent_id=agent_id,
            tenant_id=user.tenant_id, reason=reason, user_id=str(current_user.id), operation_id=operation_id))
    return router.success_response(data=result, message='Handoff rejected')


@router.post("/handoffs/{handoff_id}/complete")
async def complete_agent_handoff(handoff_id: str, result_data: Dict[str, Any],
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    operation_id: Optional[str] = None):
    _same_coordination_subject(user, current_user)
    result = await _handoff_boundary(db, current_user, operation_id,
        AgentHandoffProtocol(db).complete_handoff(handoff_id=handoff_id, result=result_data,
            tenant_id=user.tenant_id, user_id=str(current_user.id), operation_id=operation_id))
    return router.success_response(data=result, message='Handoff completed')


@router.get("/handoffs/operations/{kind}/{operation_id}")
async def recover_agent_handoff(kind: str, operation_id: str,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _same_coordination_subject(user, current_user)
    result = await _handoff_boundary(db, current_user, operation_id,
        AgentHandoffProtocol(db)._decision(user_id=str(current_user.id), kind=kind,
            operation_id=operation_id, read_only=True))
    return router.success_response(data=result, message='Original handoff verified')


@router.get("/canvas/{canvas_id}/handoffs")
async def get_canvas_handoffs(
    canvas_id: str,
    status: Optional[str] = None,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from core.canvas_handoff_write_service import read_handoffs
    _same_coordination_subject(user, current_user)
    decision = read_handoffs(db, user_id=str(current_user.id), canvas_id=canvas_id, status=status)
    if decision.get('status') != 'verified':
        raise HTTPException(int(decision.get('http_status') or 503), detail={
            'error': decision.get('error_code'), 'verification': decision.get('verification')})
    items = decision['data']
    return router.success_list_response(items=items, total=len(items),
        message=f'Retrieved {len(items)} handoffs')


class CanvasCoordinationInput(BaseModel):
    """Additive private JSON transport; identity still comes from authentication."""
    model_config = ConfigDict(extra="forbid")
    task: StrictStr
    required_agents: List[StrictStr]
    coordination_strategy: Literal["sequential", "coordinated_strategy", "dynamic"] = "sequential"
    operation_id: Optional[StrictStr] = None
    expected_actor_id: Optional[StrictStr] = None


@router.post("/canvas/{canvas_id}/coordinate")
async def coordinate_agents(
    canvas_id: str,
    required_agents: Union[List[str], CanvasCoordinationInput],
    task: Optional[str] = None,
    coordination_strategy: Optional[str] = Query(None, description="Strategy: sequential, coordinated_strategy, dynamic"),
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    operation_id: Optional[str] = None,
):
    """
    Coordinate multiple agents to complete a task together.
    """
    from core.canvas_coordination_execution import CoordinationDecisionError
    from core.canvas_authority import CanvasAuthorityError
    from core import agent_decision_write_service as decisions
    from api.canvas_routes import _canvas_attachment_response
    _same_coordination_subject(user, current_user)
    if isinstance(required_agents, CanvasCoordinationInput):
        body = required_agents
        if body.expected_actor_id is not None and body.expected_actor_id != str(current_user.id):
            raise HTTPException(status_code=403, detail="Authenticated user changed")
        if any(query is not None and query != value for query, value in (
                (task, body.task), (coordination_strategy, body.coordination_strategy),
                (operation_id, body.operation_id))):
            raise HTTPException(status_code=422, detail="Conflicting coordination input")
        task, coordination_strategy, operation_id = (
            body.task, body.coordination_strategy, body.operation_id)
        required_agents = body.required_agents
    if task is None:
        raise HTTPException(status_code=422, detail="Task is required")
    if coordination_strategy is None:
        coordination_strategy = "sequential"
    try:
        result = await MultiAgentCanvasService(db).coordinate_agents(
            canvas_id=canvas_id, tenant_id=user.tenant_id, task=task,
            required_agents=required_agents, coordination_strategy=coordination_strategy,
            user_id=str(current_user.id), operation_id=operation_id)
    except (CoordinationDecisionError, CanvasAuthorityError) as exc:
        decision = (exc.decision if isinstance(exc, CoordinationDecisionError)
            else decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code))
        return _canvas_attachment_response(decision, operation_id, "canvas-coordinate",
            db=db, actor_id=str(current_user.id))

    return router.success_response(
        data=result,
        message="Coordination state"
    )


def _original_coordination_for_canvas(db, *, user_id, canvas_id, operation_id):
    from core.canvas_coordination_execution import read_original_coordination
    from core import agent_decision_write_service as decisions
    try:
        identity = decisions._operation_id("canvas-coordinate", operation_id)
    except ValueError:
        return decisions._refused("Malformed operation id", http_status=422,
                                  error_code="VALIDATION_ERROR")
    result = read_original_coordination(db, user_id=user_id, operation_id=identity)
    if result.get("status") in ("verified", "already_applied"):
        if result.get("canvas_id") != canvas_id:
            raise HTTPException(status_code=404, detail="Coordination not found")
    return result


def _coordination_response(db, user_id, operation_id, result):
    from core.canvas_coordination_execution import coordination_data
    from api.canvas_routes import _canvas_attachment_response
    if result.get("status") not in ("verified", "already_applied"):
        return _canvas_attachment_response(result, operation_id, "canvas-coordinate",
            db=db, actor_id=user_id)
    return router.success_response(data=coordination_data(result), message="Original coordination state")


@router.get("/canvas/{canvas_id}/coordination/operations")
async def discover_coordination_operations(canvas_id: str,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    expected_actor_id: Optional[str] = None, limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0, le=10000)):
    """Navigation only: never admit, finalize, dispatch or answer a task."""
    from core.canvas_coordination_discovery import list_original_coordinations
    _same_coordination_subject(user, current_user)
    if expected_actor_id is not None and expected_actor_id != str(current_user.id):
        raise HTTPException(status_code=403, detail="Authenticated user changed")
    result = list_original_coordinations(db, user_id=str(current_user.id),
        canvas_id=canvas_id, limit=limit, offset=offset)
    if result.get('status') != 'verified':
        raise HTTPException(status_code=int(result.get('http_status') or 503),
            detail={'error': result.get('error_code'), 'verification': result.get('verification')})
    return router.success_response(data=result['data'], message="Original canvas tasks")


@router.get("/canvas/{canvas_id}/coordination/operations/{operation_id}")
async def read_coordination_operation(canvas_id: str, operation_id: str,
    user: User = Depends(require_permission(Permission.AGENT_VIEW)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    expected_actor_id: Optional[str] = None):
    """Read the original durable group; never admit, finalize or dispatch."""
    _same_coordination_subject(user, current_user)
    if expected_actor_id is not None and expected_actor_id != str(current_user.id):
        raise HTTPException(status_code=403, detail="Authenticated user changed")
    result = _original_coordination_for_canvas(db, user_id=str(current_user.id),
        canvas_id=canvas_id, operation_id=operation_id)
    return _coordination_response(db, str(current_user.id), operation_id, result)


@router.post("/canvas/{canvas_id}/coordination/operations/{operation_id}/continue")
async def continue_coordination_operation(canvas_id: str, operation_id: str,
    user: User = Depends(require_permission(Permission.AGENT_RUN)),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Explicitly advance only the original group's trusted unstarted work."""
    from core.canvas_coordination_execution import execute_original_sequential
    _same_coordination_subject(user, current_user)
    result = _original_coordination_for_canvas(db, user_id=str(current_user.id),
        canvas_id=canvas_id, operation_id=operation_id)
    if result.get("status") == "verified":
        bind = db.get_bind()
        result = await execute_original_sequential(user_id=str(current_user.id),
            operation_id=operation_id, db_factory=lambda: Session(bind=bind))
    return _coordination_response(db, str(current_user.id), operation_id, result)
