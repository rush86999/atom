from datetime import datetime
import json
import logging
import os
from typing import Any, Dict, List, Optional
import uuid
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.auth import get_current_user
from core.database import get_db
from core.models import IntegrationToken, User, WorkflowTemplate
from core.personal_scope import (
    PERSONAL_TENANT_ID,
    is_bootstrap_identity,
    resolve_execution_scope,
)
from core.rbac_service import Permission
from core.security_dependencies import require_permission
from core.workflow_security import require_workflow_executor_orchestrator

logger = logging.getLogger(__name__)

# Feature flags
WORKFLOW_MOCK_ENABLED = os.getenv("WORKFLOW_MOCK_ENABLED", "false").lower() == "true"

router = APIRouter(tags=["workflow_ui"])

# --- Models matching Frontend Interfaces ---

class WorkflowStep(BaseModel):
    id: str
    type: str
    service: Optional[str] = None
    action: Optional[str] = None
    parameters: Dict[str, Any] = {}
    name: str

class WorkflowTemplateResponse(BaseModel):
    id: str
    name: str
    description: str
    category: str
    icon: str
    steps: List[WorkflowStep]
    input_schema: Dict[str, Any]

class WorkflowDefinition(BaseModel):
    id: str
    name: str
    description: str
    steps: List[WorkflowStep]
    input_schema: Dict[str, Any]
    created_at: str
    updated_at: str
    steps_count: int

class WorkflowExecution(BaseModel):
    execution_id: str
    workflow_id: str
    status: str  # "pending" | "running" | "completed" | "failed" | "cancelled"
    start_time: str
    end_time: Optional[str] = None
    current_step: int
    total_steps: int
    trigger_data: Optional[Dict[str, Any]] = None
    results: Optional[Dict[str, Any]] = None
    errors: Optional[List[str]] = None
    has_errors: bool = False
    # Explicit backend-supplied receipt type for non-event runs (currently
    # "manual_graph"). Never inferred by the client.
    receipt_kind: Optional[str] = None
    requires_reconciliation: Optional[bool] = None

class ServiceInfo(BaseModel):
    name: str
    actions: List[str]
    description: str

# --- Mock Data for UI ---

MOCK_TEMPLATES = [
    WorkflowTemplateResponse(
        id="tpl_marketing_campaign",
        name="Marketing Campaign",
        description="Generate and schedule a multi-channel marketing campaign",
        category="business",
        icon="campaign",
        steps=[
            WorkflowStep(id="s1", type="action", service="ai", action="generate_content", name="Generate Copy", parameters={"prompt": "Write a marketing post about {product}"}),
            WorkflowStep(id="s2", type="action", service="slack", action="send_message", name="Notify Team", parameters={"channel": "#marketing"}),
            WorkflowStep(id="s3", type="action", service="twitter", action="post_tweet", name="Post to Twitter", parameters={}),
        ],
        input_schema={
            "type": "object",
            "properties": {
                "product": {"type": "string", "title": "Product Name"},
                "target_audience": {"type": "string", "title": "Target Audience"}
            },
            "required": ["product"]
        }
    ),
    WorkflowTemplateResponse(
        id="tpl_daily_standup",
        name="Daily Standup Summary",
        description="Collect updates and post summary to Slack",
        category="productivity",
        icon="group",
        steps=[
            WorkflowStep(id="s1", type="action", service="asana", action="get_tasks", name="Fetch Tasks", parameters={}),
            WorkflowStep(id="s2", type="action", service="ai", action="summarize", name="Summarize Updates", parameters={}),
            WorkflowStep(id="s3", type="action", service="slack", action="send_message", name="Post Summary", parameters={}),
        ],
        input_schema={
            "type": "object",
            "properties": {
                "team_channel": {"type": "string", "title": "Slack Channel"}
            },
            "required": ["team_channel"]
        }
    ),
    WorkflowTemplateResponse(
        id="tpl_o365_finance",
        name="O365 Financial Reporting",
        description=" OneDrive ingestion -> Excel processing -> Power BI refresh -> Teams notification",
        category="business",
        icon="finance",
        steps=[
            WorkflowStep(id="s1", type="action", service="onedrive", action="get_file", name="Get Statement", parameters={"file_path": "/Finances/Monthly.xlsx"}),
            WorkflowStep(id="s2", type="action", service="excel", action="update_range", name="Process Data", parameters={"range": "A1:G100"}),
            WorkflowStep(id="s3", type="action", service="powerbi", action="refresh_dataset", name="Refresh Dashboard", parameters={"dataset_id": "sales_dashboard"}),
            WorkflowStep(id="s4", type="action", service="msteams", action="send_message", name="Notify Finance Team", parameters={"channel_id": "finance_channel"}),
        ],
        input_schema={
            "type": "object",
            "properties": {
                "month": {"type": "string", "title": "Reporting Month"},
                "dataset": {"type": "string", "title": "Power BI Dataset ID"}
            },
            "required": ["month"]
        }
    ),
    WorkflowTemplateResponse(
        id="tpl_o365_project",
        name="Project Inception",
        description="Setup Project Tracker (Excel) and Tasks (Planner)",
        category="productivity",
        icon="assignment",
        steps=[
            WorkflowStep(id="s1", type="action", service="excel", action="create_workbook", name="Create Tracker", parameters={"name": "{project_name}_Tracker"}),
            WorkflowStep(id="s2", type="action", service="planner", action="create_task", name="Create Launch Task", parameters={"title": "Launch {project_name}"}),
            WorkflowStep(id="s3", type="action", service="msteams", action="send_message", name="Notify PMO", parameters={"message": "Project {project_name} initialized."}),
        ],
        input_schema={
            "type": "object",
            "properties": {
                "project_name": {"type": "string", "title": "Project Name"},
                "pmo_channel": {"type": "string", "title": "PMO Channel ID"}
            },
            "required": ["project_name"]
        }
    )
]

MOCK_WORKFLOWS = [
    WorkflowDefinition(
        id="wf_1",
        name="Weekly Report",
        description="Generate weekly progress report",
        steps=[],
        input_schema={},
        created_at=datetime.now().isoformat(),
        updated_at=datetime.now().isoformat(),
        steps_count=3
    )
]

MOCK_EXECUTIONS = [
    WorkflowExecution(
        execution_id="exec_1",
        workflow_id="wf_1",
        status="completed",
        start_time=datetime.now().isoformat(),
        end_time=datetime.now().isoformat(),
        current_step=3,
        total_steps=3,
        results={"summary": "All good"}
    )
]

MOCK_SERVICES = {
    "asana": ServiceInfo(name="Asana", actions=["get_tasks", "create_task"], description="Project management"),
    "slack": ServiceInfo(name="Slack", actions=["send_message", "create_channel"], description="Team communication"),
    "gmail": ServiceInfo(name="Gmail", actions=["send_email", "read_email"], description="Email service"),
    "ai": ServiceInfo(name="Atom AI", actions=["generate_content", "summarize", "analyze", "classify_text"], description="AI text generation, summarization, and classification"),
    "onedrive": ServiceInfo(name="OneDrive", actions=["list_files", "get_content"], description="File storage"),
    "excel": ServiceInfo(name="Excel", actions=["update_range", "append_row"], description="Spreadsheet automation"),
    "powerbi": ServiceInfo(name="Power BI", actions=["refresh_dataset"], description="Business intelligence"),
    "teams": ServiceInfo(name="Microsoft Teams", actions=["send_message", "create_channel"], description="Team collaboration"),
    "outlook": ServiceInfo(name="Outlook", actions=["send_email", "create_event"], description="Email and calendar"),
    "planner": ServiceInfo(name="Planner", actions=["create_task"], description="Task management")
}

# --- Endpoints ---

@router.get(
    "/templates",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_templates(
    category: Optional[str] = None,
    complexity: Optional[str] = None,
    is_public: bool = True,
    db: Session = Depends(get_db)
):
    """
    Get workflow templates from database.

    Args:
        category: Filter by category (automation, data_processing, ai_ml, etc.)
        complexity: Filter by complexity (beginner, intermediate, advanced, expert)
        is_public: Only show public templates
        db: Database session
    """
    # Use mock data if feature flag is enabled (for migration/testing)
    if WORKFLOW_MOCK_ENABLED:
        logger.warning("Using mock workflow templates (WORKFLOW_MOCK_ENABLED=true)")
        return {"success": True, "templates": [t.dict() for t in MOCK_TEMPLATES], "count": len(MOCK_TEMPLATES)}

    # Query database for templates
    query = db.query(WorkflowTemplate).filter(WorkflowTemplate.is_public == is_public)

    if category:
        query = query.filter(WorkflowTemplate.category == category)

    # complexity filter: the WorkflowTemplate model has no `complexity` column,
    # so skip the filter rather than crash. (The richer template system in
    # core/workflow_template_system.py tracks complexity, but the ORM model
    # here does not.)
    # if complexity: query = query.filter(WorkflowTemplate.complexity == complexity)

    # Sort by rating then usage. The model has no `is_featured` column, so
    # order by rating and usage_count only.
    templates = query.order_by(
        WorkflowTemplate.rating.desc(),
        WorkflowTemplate.usage_count.desc()
    ).limit(50).all()

    # Transform to match expected format — use only columns that exist on the
    # WorkflowTemplate ORM model (core/models.py). Attributes like template_id,
    # complexity, tags, steps_schema, is_featured are on the in-memory template
    # system, NOT on this ORM model.
    result = []
    for template in templates:
        result.append({
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "category": template.category,
            "icon": template.icon or "workflow",
            "steps": template.steps or [],
            "input_schema": template.input_schema or {},
            "rating": template.rating,
            "usage_count": template.usage_count,
            "author_id": template.author_id,
            "version": template.version,
        })

    return {
        "success": True,
        "templates": result,
        "count": len(result)
    }

@router.post(
    "/templates/{template_id}/import",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def import_template(template_id: str, db: Session = Depends(get_db)):
    """Import a template as a private copy"""
    # Use mock if feature flag is enabled
    if WORKFLOW_MOCK_ENABLED:
        found = next((t for t in MOCK_TEMPLATES if t.id == template_id), None)
        if not found:
             raise HTTPException(status_code=404, detail="Template not found")
        return {"success": True, "workflow_id": f"imported_{template_id}"}

    # Fetch source template (ORM PK is `id` — the WorkflowTemplate model has
    # no `template_id` column, so the old filter crashed on every DB-mode
    # import).
    source = db.query(WorkflowTemplate).filter(
        WorkflowTemplate.id == template_id
    ).first()

    if not source:
        raise HTTPException(status_code=404, detail="Template not found")

    # Create private copy (ORM columns only — the model has no
    # complexity/tags/steps_schema/inputs_schema/output_schema/etc.)
    new_id = f"wf_{uuid.uuid4().hex[:8]}"
    new_template = WorkflowTemplate(
        id=new_id,
        tenant_id=source.tenant_id,
        author_id=None,  # In real app, would be current user
        name=f"Copy of {source.name}",
        description=source.description,
        category=source.category,
        icon=source.icon,
        steps=source.steps or [],
        input_schema=source.input_schema,
        is_public=False,  # Private by default
        is_approved=False,
        version="1.0.0",
        usage_count=0,
        rating=0.0,
        rating_count=0
    )

    db.add(new_template)
    
    # Increment usage count on source
    source.usage_count += 1
    
    db.commit()
    db.refresh(new_template)

    return {
        "success": True,
        "workflow_id": new_template.id,
        "message": "Template imported successfully"
    }

# Provider aliases: users think "Gmail", tokens may be stored under the
# Google OAuth provider name. Kept small and explicit.
_PROVIDER_ALIASES: Dict[str, set] = {
    "gmail": {"gmail", "google", "google_workspace"},
    "google_calendar": {"google_calendar", "google"},
}


def _compute_readiness(dependencies: List[str], connected_providers: set) -> Dict[str, Any]:
    """Pure readiness mapping: which template dependencies are connected?"""
    def _connected(dep: str) -> bool:
        names = {dep.lower()} | _PROVIDER_ALIASES.get(dep.lower(), set())
        return bool(connected_providers & names)

    missing = [d for d in dependencies if not _connected(d)]
    return {
        "ready": not missing,
        "connected": [d for d in dependencies if _connected(d)],
        "missing": missing,
        # Deep link into the Integrations Hub, which handles ?connect=<id>
        # by highlighting and prompting that provider's card.
        "connect_urls": [
            f"/integrations?connect={m}" for m in missing
        ],
    }


@router.get(
    "/templates/{template_id}/readiness",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_template_readiness(
    template_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """First-run friction killer: is this starter template runnable *right now*?

    Returns per-dependency connection status so the UI can show a single
    "Connect Gmail" CTA instead of failing mid-workflow. Personal starters
    declare their integrations in ``input_schema.dependencies``.
    """
    try:
        template = db.query(WorkflowTemplate).filter(
            WorkflowTemplate.id == template_id
        ).first()
        if not template:
            raise HTTPException(status_code=404, detail="Template not found")

        schema = template.input_schema or {}
        dependencies = list(schema.get("dependencies") or [])
        if not dependencies:
            return {"success": True, **_compute_readiness([], set())}

        tenant_id = current_user.tenant_id if hasattr(current_user, "tenant_id") else None
        token_query = db.query(IntegrationToken.provider).filter(
            IntegrationToken.user_id == current_user.id
        )
        if tenant_id:
            token_query = token_query.filter(IntegrationToken.tenant_id == str(tenant_id))
        connected = {p.lower() for (p,) in token_query.distinct().all()}

        return {"success": True, **_compute_readiness(dependencies, connected)}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - never leak internals (repo error policy)
        logger.error(f"Readiness check failed for {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Unable to compute template readiness")


@router.get(
    "/services",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_services():
    return {"success": True, "services": [s.dict() for s in MOCK_SERVICES.values()]}

@router.get(
    "/definitions",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_workflows(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """Get workflow definitions (legacy endpoint, uses templates)"""
    # Use mock data if feature flag is enabled
    if WORKFLOW_MOCK_ENABLED:
        logger.warning("Using mock workflow definitions (WORKFLOW_MOCK_ENABLED=true)")
        return {"success": True, "workflows": [w.dict() for w in MOCK_WORKFLOWS]}

    # Query database for templates (workflows are now templates)
    templates = db.query(WorkflowTemplate).filter(
        WorkflowTemplate.is_public == True
    ).order_by(
        WorkflowTemplate.created_at.desc()
    ).limit(limit).offset(offset).all()

    result = []
    for template in templates:
        steps = template.steps or []
        result.append({
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "steps": steps,
            "input_schema": template.input_schema or {},
            "created_at": template.created_at.isoformat() if template.created_at else None,
            "updated_at": template.updated_at.isoformat() if template.updated_at else None,
            "steps_count": len(steps),
            "category": template.category,
            "icon": template.icon,
            "rating": template.rating,
            "usage_count": template.usage_count
        })

    return {
        "success": True,
        "workflows": result,
        "count": len(result)
    }

# Alias for /workflows to match common API patterns
@router.get(
    "/workflows",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def list_workflows(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """List all workflows (alias for /definitions)"""
    return await get_workflows(limit=limit, offset=offset, db=db)

@router.get(
    "/workflows/{workflow_id}",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_workflow_by_id(workflow_id: str, db: Session = Depends(get_db)):
    """Get a specific workflow by ID"""
    # Use mock data if feature flag is enabled
    if WORKFLOW_MOCK_ENABLED:
        for w in MOCK_WORKFLOWS:
            if w.id == workflow_id:
                return {"success": True, "workflow": w.dict()}
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found")

    # Query database — use .id (the ORM PK), not template_id.
    template = db.query(WorkflowTemplate).filter(
        WorkflowTemplate.id == workflow_id
    ).first()

    if not template:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found")

    return {
        "success": True,
        "workflow": {
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "steps": template.steps or [],
            "input_schema": template.input_schema or {},
            "created_at": template.created_at.isoformat() if template.created_at else None,
            "updated_at": template.updated_at.isoformat() if template.updated_at else None,
            "steps_count": len(template.steps) if template.steps else 0,
            "category": template.category,
            "rating": template.rating,
            "usage_count": template.usage_count,
            "version": template.version,
            "author_id": template.author_id
        }
    }

@router.post(
    "/workflows",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def create_workflow(
    payload: Dict[str, Any],
    author_id: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """Create a new workflow template"""
    # Use mock if feature flag is enabled
    if WORKFLOW_MOCK_ENABLED:
        new_id = f"wf_{uuid.uuid4().hex[:8]}"
        new_workflow = WorkflowDefinition(
            id=new_id,
            name=payload.get("name", "New Workflow"),
            description=payload.get("description", ""),
            steps=[],
            input_schema={},
            created_at=datetime.now().isoformat(),
            updated_at=datetime.now().isoformat(),
            steps_count=len(payload.get("steps", []))
        )
        MOCK_WORKFLOWS.insert(0, new_workflow)
        return {"success": True, "workflow": new_workflow.dict()}

    # Create database record (ORM columns only)
    template_id = f"tpl_{uuid.uuid4().hex[:8]}"
    template = WorkflowTemplate(
        id=template_id,
        author_id=author_id,
        name=payload.get("name", "New Workflow"),
        description=payload.get("description", ""),
        category=payload.get("category", "automation"),
        icon=payload.get("icon", "workflow"),
        is_public=payload.get("is_public", False),
        is_approved=False,
        steps=payload.get("steps", []),
        input_schema=payload.get("input_schema", {}),
        version="1.0.0"
    )

    db.add(template)
    db.commit()
    db.refresh(template)

    return {
        "success": True,
        "workflow": {
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "category": template.category,
            "icon": template.icon,
            "author_id": template.author_id,
            "is_public": template.is_public,
            "steps": template.steps or [],
            "input_schema": template.input_schema or {},
            "created_at": template.created_at.isoformat() if template.created_at else None,
            "updated_at": template.updated_at.isoformat() if template.updated_at else None,
            "steps_count": len(template.steps or []),
            "version": template.version
        }
    }

@router.put(
    "/workflows/{workflow_id}",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def update_workflow(
    workflow_id: str,
    payload: Dict[str, Any],
    db: Session = Depends(get_db)
):
    """Update an existing workflow"""
    # Use mock if feature flag is enabled
    if WORKFLOW_MOCK_ENABLED:
        for i, w in enumerate(MOCK_WORKFLOWS):
            if w.id == workflow_id:
                MOCK_WORKFLOWS[i] = WorkflowDefinition(
                    id=workflow_id,
                    name=payload.get("name", w.name),
                    description=payload.get("description", w.description),
                    steps=w.steps,
                    input_schema=w.input_schema,
                    created_at=w.created_at,
                    updated_at=datetime.now().isoformat(),
                    steps_count=w.steps_count
                )
                return {"success": True, "workflow": MOCK_WORKFLOWS[i].dict()}
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found")

    # Update database record (ORM PK is `id`)
    template = db.query(WorkflowTemplate).filter(
        WorkflowTemplate.id == workflow_id
    ).first()

    if not template:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found")

    # Update fields (ORM columns only)
    if "name" in payload:
        template.name = payload["name"]
    if "description" in payload:
        template.description = payload["description"]
    if "category" in payload:
        template.category = payload["category"]
    if "icon" in payload:
        template.icon = payload["icon"]
    if "input_schema" in payload:
        template.input_schema = payload["input_schema"]
    if "steps" in payload:
        template.steps = payload["steps"]
    if "is_public" in payload:
        template.is_public = payload["is_public"]

    db.commit()
    db.refresh(template)

    return {
        "success": True,
        "workflow": {
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "category": template.category,
            "icon": template.icon,
            "is_public": template.is_public,
            "steps": template.steps or [],
            "input_schema": template.input_schema or {},
            "created_at": template.created_at.isoformat() if template.created_at else None,
            "updated_at": template.updated_at.isoformat() if template.updated_at else None,
            "steps_count": len(template.steps or []),
            "version": template.version
        }
    }

@router.delete(
    "/workflows/{workflow_id}",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_MANAGE))],
)
async def delete_workflow(workflow_id: str, db: Session = Depends(get_db)):
    """Delete a workflow"""
    # Use mock if feature flag is enabled
    if WORKFLOW_MOCK_ENABLED:
        for i, w in enumerate(MOCK_WORKFLOWS):
            if w.id == workflow_id:
                del MOCK_WORKFLOWS[i]
                return {"success": True, "message": f"Workflow '{workflow_id}' deleted"}
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found")

    # Delete from database (ORM PK is `id`)
    template = db.query(WorkflowTemplate).filter(
        WorkflowTemplate.id == workflow_id
    ).first()

    if not template:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found")

    db.delete(template)
    db.commit()

    return {
        "success": True,
        "message": f"Workflow '{workflow_id}' deleted"
    }

@router.post(
    "/workflows/{workflow_id}/execute",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_RUN))],
)
async def execute_workflow_by_id(
    workflow_id: str,
    background_tasks: BackgroundTasks,
    payload: Dict[str, Any] = None,
    current_user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
):
    """Execute a workflow by ID"""
    from advanced_workflow_orchestrator import get_orchestrator
    orchestrator = get_orchestrator()

    # R68: same critical-step gate as every other trigger path.
    await require_workflow_executor_orchestrator(current_user, orchestrator, workflow_id)

    execution_id = f"exec_{uuid.uuid4().hex[:8]}"
    input_data = payload or {}
    input_data["_ui_workflow_id"] = workflow_id
    execution_context = _caller_execution_context(current_user)
    
    async def _run_orchestration():
        await orchestrator.execute_workflow(
            workflow_id,
            input_data,
            execution_id=execution_id,
            execution_context=execution_context,
        )
    
    try:
        background_tasks.add_task(_run_orchestration)
    except Exception as e:
        logger.error(f"Failed to schedule workflow execution: {e}", exc_info=True)
        # Orchestrator may not be available

    return {"success": True, "execution_id": execution_id, "workflow_id": workflow_id}

@router.get("/workflows/{workflow_id}/history")
async def get_workflow_history(workflow_id: str):
    """Get execution history for a workflow"""
    history = [e.dict() for e in MOCK_EXECUTIONS if e.workflow_id == workflow_id]
    return {"success": True, "workflow_id": workflow_id, "history": history}

@router.post("/definitions")
async def create_workflow_definition(payload: Dict[str, Any]):
    new_id = f"wf_{uuid.uuid4().hex[:8]}"
    # Simple conversion from builder data to backend model (mock)
    new_workflow = WorkflowDefinition(
        id=new_id,
        name=payload.get("name", "New Visual Workflow"),
        description=payload.get("description", "Created via Visual Builder"),
        steps=[], # In real app, we'd parse visual nodes to steps
        input_schema={},
        created_at=datetime.now().isoformat(),
        updated_at=datetime.now().isoformat(),
        steps_count=len(payload.get("definition", {}).get("nodes", []))
    )
    MOCK_WORKFLOWS.insert(0, new_workflow)
    return {"success": True, "workflow": new_workflow.dict()}

_TERMINAL_EXECUTION_STATUSES = {
    "cancelled",
    "canceled",
    "completed",
    "error",
    "failed",
    "partial",
    "success",
    "succeeded",
    "terminated",
}

_CANCELLATION_CONFLICT_DETAIL = "Execution is already finalized"
_CANCELLATION_NOT_CONFIRMED_DETAIL = "Cancellation could not be confirmed"


def _caller_scope(current_user: Any):
    """Return the authenticated actor's id and tenant as strings/None."""
    user_id = getattr(current_user, "id", None)
    tenant_id = getattr(current_user, "tenant_id", None)
    return (
        str(user_id) if user_id is not None else None,
        str(tenant_id) if tenant_id is not None else None,
    )


def _caller_execution_context(current_user: Any) -> Dict[str, Any]:
    """Execution identity passed to the orchestrator separately from payload.

    Explicit/partial/absent bindings are preserved for ordinary users. The
    intentionally unbound bootstrap account is stamped with the deployed
    Personal tenant/workspace so its first manual run lands in its own scope.
    """
    scope = resolve_execution_scope(current_user)
    return {
        "user_id": (
            str(scope["user_id"]) if scope["user_id"] is not None else None
        ),
        "tenant_id": (
            str(scope["tenant_id"]) if scope["tenant_id"] is not None else None
        ),
        "workspace_id": (
            str(scope["workspace_id"])
            if scope["workspace_id"] is not None else None
        ),
    }


def _tenant_visible_to_user(row_tenant: Any, current_user: Any) -> bool:
    """Match a persisted/in-memory tenant to the caller.

    Ordinary callers keep the existing exact raw comparison. The bootstrap
    identity may see both newly stamped Personal rows and its older rows that
    were persisted before the stamp (NULL tenant); it never matches another
    tenant. The owner predicate is applied separately and is not weakened.
    """
    normalized_tenant = str(row_tenant) if row_tenant is not None else None
    _actor_id, actor_tenant = _caller_scope(current_user)
    if is_bootstrap_identity(current_user):
        return normalized_tenant in (None, PERSONAL_TENANT_ID)
    return normalized_tenant == actor_tenant


def _durable_execution_scope(current_user: Any):
    """Ownership + tenant predicate for durable WorkflowExecution rows."""
    from sqlalchemy import and_, false, or_

    from core.models import WorkflowExecution as DBWorkflowExecution

    user_id, tenant_id = _caller_scope(current_user)
    if user_id is None:
        return false()
    owned = or_(
        DBWorkflowExecution.owner_id == user_id,
        DBWorkflowExecution.user_id == user_id,
    )
    if is_bootstrap_identity(current_user):
        # New launches are stamped with the Personal tenant; older own rows
        # predate that stamp and keep a raw NULL tenant. Both stay readable.
        tenant_match = or_(
            DBWorkflowExecution.tenant_id.is_(None),
            DBWorkflowExecution.tenant_id == PERSONAL_TENANT_ID,
        )
    elif tenant_id is None:
        tenant_match = DBWorkflowExecution.tenant_id.is_(None)
    else:
        tenant_match = DBWorkflowExecution.tenant_id == tenant_id
    return and_(owned, tenant_match)


def _durable_row_visible_to_user(row: Any, current_user: Any) -> bool:
    """Defense-in-depth re-check for a durable row after the scoped query."""
    actor_id, _actor_tenant = _caller_scope(current_user)
    if actor_id is None:
        return False
    owner_id = getattr(row, "owner_id", None)
    user_id = getattr(row, "user_id", None)
    if str(owner_id) != actor_id and str(user_id) != actor_id:
        return False
    return _tenant_visible_to_user(
        getattr(row, "tenant_id", None), current_user)


def _context_value(context: Any, key: str) -> Any:
    """Read a top-level execution-context field only."""
    if isinstance(context, dict):
        return context.get(key)
    return getattr(context, key, None)


def _context_visible_to_user(context: Any, current_user: Any) -> bool:
    """Apply the same actor + tenant rule to in-memory orchestrator contexts.

    Identity comes only from the trusted top-level ``user_id``/``tenant_id``
    runtime fields. Variables, parameters and nested execution contexts are
    caller-controlled data and are never used for authorization.
    """
    actor_id, _actor_tenant = _caller_scope(current_user)
    if actor_id is None:
        return False
    context_id = _context_value(context, "user_id")
    if context_id is None or str(context_id) != actor_id:
        return False
    return _tenant_visible_to_user(
        _context_value(context, "tenant_id"), current_user)


def _is_terminal_status(status: Any) -> bool:
    if hasattr(status, "value"):
        status = status.value
    return str(status or "").strip().lower() in _TERMINAL_EXECUTION_STATUSES


def _cancellation_already_settled(status: Any) -> bool:
    """Return True for idempotent already-cancelled state; 409 otherwise."""
    normalized = str(getattr(status, "value", status) or "").strip().lower()
    if normalized in ("cancelled", "canceled"):
        return True
    if _is_terminal_status(status):
        raise HTTPException(
            status_code=409, detail=_CANCELLATION_CONFLICT_DETAIL)
    return False


def _row_has_orchestrator_context(row: Any) -> bool:
    """Identify durable rows persisted by the orchestrator's own state saver.

    The orchestrator writes a JSON ``context`` blob with ``variables``,
    ``execution_history`` and ``results``. A row with that shape is owned by
    an in-process execution and cannot be cancelled safely by SQL alone; the
    live typed context (or the orchestrator's cooperative cancel method) must
    confirm the cancellation. Durable-engine rows do not use this shape, so
    their scoped CAS path is preserved.
    """
    raw = getattr(row, "context", None)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return False
    if not isinstance(raw, dict):
        return False
    variables = raw.get("variables")
    if isinstance(variables, dict) and "_workflow_definition_id" in variables:
        return True
    return all(
        key in raw for key in ("variables", "execution_history", "results"))


async def _cancel_live_context(orchestrator: Any, context: Any) -> Dict[str, Any]:
    """Ask the orchestrator to cancel a typed live context cooperatively.

    Only the orchestrator may mutate its typed context. A missing/declining
    cooperative method is reported as an unconfirmed cancellation rather than
    being papered over with local state changes or a SQL-only update.
    """
    cancel_workflow = getattr(orchestrator, "cancel_workflow", None)
    if not callable(cancel_workflow):
        raise HTTPException(
            status_code=503, detail=_CANCELLATION_NOT_CONFIRMED_DETAIL)
    try:
        confirmed = await cancel_workflow(context)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - fixed public error only
        logger.error(f"Orchestrator cancellation failed: {e}")
        raise HTTPException(
            status_code=503, detail=_CANCELLATION_NOT_CONFIRMED_DETAIL)
    if confirmed is not True:
        raise HTTPException(
            status_code=409, detail=_CANCELLATION_NOT_CONFIRMED_DETAIL)
    return {"success": True}


def _merge_persisted_executions(
    executions: List[Any], current_user: Any
) -> List[Any]:
    """Merge durable-engine executions (DB ``WorkflowExecution``) into the list.

    Executions started via ``POST /workflows/{id}/execute`` run through
    ``WorkflowEngine`` → ``ExecutionStateManager`` → the ``WorkflowExecution``
    table, which the Executions tab never read — so a "Run" on a workflow
    never appeared there. Append any rows we don't already have (dedup by
    execution_id), mapping them to the UI model. Durable rows are scoped to
    the authenticated actor and tenant *before* the result limit is applied.
    """
    from core.models import WorkflowExecution as DBWorkflowExecution
    from core.workflow_endpoints import (
        _event_recovery_reconciliation_projection,
        _manual_graph_receipt_context,
    )

    existing_ids = {getattr(e, "execution_id", None) for e in executions}
    db = next(get_db())
    try:
        rows = (
            db.query(DBWorkflowExecution)
            .filter(_durable_execution_scope(current_user))
            .order_by(DBWorkflowExecution.created_at.desc())
            .limit(100)
            .all()
        )
    finally:
        db.close()

    for row in rows:
        if row.execution_id in existing_ids:
            continue
        try:
            input_data = json.loads(row.input_data) if row.input_data else {}
            outputs = json.loads(row.outputs) if row.outputs else {}
            steps = json.loads(row.steps) if row.steps else {}
        except (TypeError, ValueError):
            input_data, outputs, steps = {}, {}, {}

        start_time = (
            row.created_at.isoformat()
            if isinstance(row.created_at, datetime)
            else datetime.now().isoformat()
        )
        end_time = (
            row.completed_at.isoformat()
            if isinstance(row.completed_at, datetime)
            else None
        )

        executions.append(WorkflowExecution(
            execution_id=row.execution_id,
            workflow_id=row.workflow_id,
            status=(row.status or "unknown").lower(),
            start_time=start_time,
            end_time=end_time,
            current_step=0,
            total_steps=len(steps) if isinstance(steps, (dict, list)) else 0,
            trigger_data=input_data,
            results=outputs,
            errors=[row.error] if row.error else [],
            receipt_kind=(
                "manual_graph"
                if _manual_graph_receipt_context(row) else None
            ),
            requires_reconciliation=(
                _event_recovery_reconciliation_projection(row).get(
                    "requires_reconciliation"
                )
            ),
        ))
        existing_ids.add(row.execution_id)
    return executions


@router.get(
    "/executions",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_VIEW))],
)
async def get_executions(current_user: User = Depends(get_current_user)):
    executions: List[Any] = []

    # 1) Orchestrator in-memory contexts
    try:
        from advanced_workflow_orchestrator import WorkflowStatus, get_orchestrator
        orchestrator = get_orchestrator()

        # Use list() to avoid RuntimeError if dict changes size during iteration
        for context in list(orchestrator.active_contexts.values()):
            try:
                # Only surface contexts owned by the caller in the same tenant.
                # Legacy/mock contexts without an identity are intentionally
                # skipped rather than treated as public.
                if not _context_visible_to_user(context, current_user):
                    continue

                # Handle potential dict vs object (migration safety)
                c_id = getattr(context, 'workflow_id', None)
                if not c_id and isinstance(context, dict):
                     c_id = context.get('workflow_id')

                c_input = getattr(context, 'input_data', {})
                if not c_input and isinstance(context, dict):
                    c_input = context.get('input_data', {})

                c_status = getattr(context, 'status', 'pending')
                if isinstance(context, dict):
                    c_status = context.get('status', 'pending')

                status_str = "unknown"
                if hasattr(c_status, 'value'):
                    status_str = c_status.value
                else:
                    status_str = str(c_status)

                # Safe Date Handling
                c_started = getattr(context, 'started_at', None)
                if isinstance(context, dict):
                     c_started = context.get('started_at')

                start_time_str = datetime.now().isoformat()
                if isinstance(c_started, datetime):
                    start_time_str = c_started.isoformat()
                elif isinstance(c_started, str):
                    start_time_str = c_started

                c_ended = getattr(context, 'completed_at', None)
                if isinstance(context, dict):
                    c_ended = context.get('completed_at')

                end_time_str = None
                if isinstance(c_ended, datetime):
                    end_time_str = c_ended.isoformat()
                elif isinstance(c_ended, str):
                    end_time_str = c_ended

                c_results = getattr(context, 'results', {})
                if isinstance(context, dict):
                    c_results = context.get('results', {})

                c_error = getattr(context, 'error_message', None)
                if isinstance(context, dict):
                    c_error = context.get('error_message')

                # Calculate metrics
                current_step = len(c_results) if c_results else 0

                executions.append(WorkflowExecution(
                    execution_id=str(c_id),
                    workflow_id=c_input.get("_ui_workflow_id", str(c_id)), # Prefer UI ID if stored
                    status=status_str,
                    start_time=start_time_str,
                    end_time=end_time_str,
                    current_step=current_step,
                    total_steps=4,
                    trigger_data=c_input,
                    results=c_results,
                    errors=[str(c_error)] if c_error else []
                ))
            except Exception as e:
                # Log but don't crash the whole list
                logger.error(f"Error parsing execution context: {e}")
                continue
    except ImportError:
        # Mock executions are ownerless legacy state; do not expose them.
        executions = []
    except Exception as e:
        logger.error(f"Failed to load orchestrator executions: {e}")
        executions = []

    # 2) Durable-engine executions (DB workflow_executions) — executions
    # started via POST /workflows/{id}/execute live here, not in the
    # orchestrator. Without this merge, "Run" on a workflow never appears in
    # the Executions tab.
    try:
        executions = _merge_persisted_executions(executions, current_user)
    except Exception as e:
        logger.error(f"Failed to merge persisted executions: {e}")

    # Sort by start time (newest first)
    executions.sort(key=lambda x: x.start_time, reverse=True)
    documents = []
    for execution in executions:
        document = execution.model_dump()
        if execution.receipt_kind is None:
            document.pop("receipt_kind")
        if execution.requires_reconciliation is None:
            document.pop("requires_reconciliation")
        documents.append(document)
    return {"success": True, "executions": documents}

@router.post("/execute")
async def execute_workflow(
    payload: Dict[str, Any],
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
):
    from advanced_workflow_orchestrator import (
        WorkflowContext,
        WorkflowDefinition,
        WorkflowStatus,
        WorkflowStep,
        WorkflowStepType,
        get_orchestrator,
    )
    orchestrator = get_orchestrator()
    
    workflow_id = payload.get("workflow_id")
    input_data = payload.get("input", {})
    
    # Store UI workflow ID in input for correlation
    input_data["_ui_workflow_id"] = workflow_id
    
    # Map UI Template IDs to Orchestrator Workflow IDs
    # This ensures we run the REAL predefined workflows
    orchestrator_id = workflow_id
    if workflow_id == "tpl_o365_finance":
        orchestrator_id = "financial_reporting_automation"
    elif workflow_id == "tpl_o365_project":
        orchestrator_id = "project_inception_workflow"
    
    # Check if workflow exists in orchestrator
    if orchestrator_id not in orchestrator.workflows:
        # [FIX] Bridge Mock/UI Workflows to Real Orchestrator
        # If not found, check MOCK_WORKFLOWS and register it on the fly
        found_mock = next((w for w in MOCK_WORKFLOWS if w.id == workflow_id), None)
        if not found_mock:
            # Check templates if not in active workflows
            found_mock = next((t for t in MOCK_TEMPLATES if t.id == workflow_id), None)
            
        if found_mock:
            orchestrator_steps = []
            
            # Simple conversion logic
            for step in found_mock.steps:
                # Default to universal integration
                step_type = WorkflowStepType.UNIVERSAL_INTEGRATION
                svc = step.service.lower() if step.service else "unknown"
                act = step.action.lower() if step.action else "execute"
                
                if svc in ["ai", "llm"]:
                    step_type = WorkflowStepType.NLU_ANALYSIS
                elif svc in ["slack", "discord"]:
                    step_type = WorkflowStepType.SLACK_NOTIFICATION
                elif svc in ["email", "gmail", "outlook"]:
                    step_type = WorkflowStepType.EMAIL_SEND
                elif svc == "delay":
                    step_type = WorkflowStepType.DELAY
                
                orchestrator_steps.append(WorkflowStep(
                    step_id=step.id,
                    step_type=step_type,
                    description=step.name,
                    parameters={**step.parameters, "service": svc, "action": act},
                    next_steps=[] # Sequential by default in this simple bridge
                ))
            
            # Link steps sequentially
            for i in range(len(orchestrator_steps) - 1):
                orchestrator_steps[i].next_steps = [orchestrator_steps[i+1].step_id]
                
            new_def = WorkflowDefinition(
                workflow_id=workflow_id,
                name=found_mock.name,
                description=found_mock.description,
                steps=orchestrator_steps,
                start_step=orchestrator_steps[0].step_id if orchestrator_steps else "end",
                version="1.0-ui-bridge"
            )
            
            orchestrator.workflows[workflow_id] = new_def
            orchestrator_id = workflow_id # Use the ID we just registered
        else:
             logger.warning(f"Warning: Workflow ID {workflow_id} not found in orchestrator or mocks.")

    # R68: gate AFTER the mock-bridge block so the effective (bridged) steps
    # are checked — a mock workflow bridged to an EMAIL_SEND definition must
    # not slip past a pre-bridge check on the raw UI payload.
    await require_workflow_executor_orchestrator(current_user, orchestrator, orchestrator_id)

    # Generate Execution ID for immediate UI feedback
    execution_id = f"exec_{uuid.uuid4().hex[:8]}"
    
    # [FIX] Pre-register the context so it appears in lists immediately
    # and provides valid data for the UI response. Bind the real caller (not
    # the legacy ui_user placeholder) so history/cancel can scope to them.
    execution_context = _caller_execution_context(current_user)
    context = WorkflowContext(
        workflow_id=execution_id,
        user_id=execution_context["user_id"],
        tenant_id=execution_context["tenant_id"],
        input_data=input_data,
    )
    context.execution_id = execution_id # Ensure this field exists if defined by chance
    context.workspace_id = execution_context.get("workspace_id")
    context.started_at = datetime.now()
    context.status = WorkflowStatus.PENDING
    
    # Register immediately
    orchestrator.active_contexts[execution_id] = context
    
    async def _run_orchestration():
        try:
            # Pass the ALREADY CREATED contex ID
            await orchestrator.execute_workflow(
                orchestrator_id,
                input_data,
                execution_id=execution_id,
                execution_context=execution_context,
            )
        except Exception as e:
            logger.error(f"Background execution failed: {e}")
            import traceback
            logger.error(traceback.format_exc())
            context.status = WorkflowStatus.FAILED
            context.error_message = str(e)
            context.completed_at = datetime.now()
        
    background_tasks.add_task(_run_orchestration)

    # Calculate actual step count from workflow definition
    total_steps = 0
    if orchestrator_id and orchestrator_id in orchestrator.workflows:
        workflow_def = orchestrator.workflows[orchestrator_id]
        total_steps = len(workflow_def.steps) if workflow_def.steps else 0
    elif found_mock and hasattr(found_mock, 'steps'):
        total_steps = len(found_mock.steps)

    # Return FULL Execution Object compatible with Frontend
    return {
        "success": True,
        "execution_id": execution_id,
        "workflow_id": workflow_id,
        "status": "pending",
        "start_time": context.started_at.isoformat(),
        "current_step": 0,
        "total_steps": total_steps,  # Dynamic count from workflow definition
        "results": {},
        "message": "Workflow started via Real Orchestrator"
    }

@router.post(
    "/executions/{execution_id}/cancel",
    dependencies=[Depends(require_permission(Permission.WORKFLOW_RUN))],
)
async def cancel_execution(
    execution_id: str,
    current_user: User = Depends(get_current_user),
):
    # 1) Legacy mock executions — only when they carry the caller's identity
    # (ownerless mock rows are not cancelable by anyone).
    for exc in MOCK_EXECUTIONS:
        if (
            exc.execution_id == execution_id
            and _context_visible_to_user(exc, current_user)
        ):
            if not _cancellation_already_settled(exc.status):
                exc.status = "cancelled"
            return {"success": True}

    # 2) Live orchestrator contexts, checked before the durable-row write.
    # A checkpoint row can exist while the in-process run is still live; a
    # direct SQL update would report success without stopping that run or
    # persisting its terminal receipt. Only the orchestrator may mutate its
    # typed context, and it must confirm the cancellation cooperatively.
    try:
        from advanced_workflow_orchestrator import get_orchestrator
        orchestrator = get_orchestrator()
        context = getattr(orchestrator, "active_contexts", {}).get(execution_id)
        if context is not None and _context_visible_to_user(context, current_user):
            settled = _cancellation_already_settled(
                _context_value(context, "status"))
            if isinstance(context, dict):
                # Legacy dict contexts have no cooperative cancel contract.
                # Never mutate them locally and never claim success by SQL.
                if settled:
                    return {"success": True}
                raise HTTPException(
                    status_code=503,
                    detail=_CANCELLATION_NOT_CONFIRMED_DETAIL)
            # Typed live contexts are only settled once the orchestrator has
            # confirmed cancellation. The engine sets local CANCELLED before
            # persisting, so a prior failed save must still retry the
            # cooperative cancel rather than short-circuit on local state.
            return await _cancel_live_context(orchestrator, context)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Failed to inspect orchestrator execution {execution_id}: {e}")

    # 3) Durable-engine executions (DB workflow_executions). The Executions
    # tab surfaces these rows; the old route only scanned MOCK_EXECUTIONS, so
    # canceling a real execution always 404'd. Scope ownership/tenant in the
    # query so another user's row is indistinguishable from a missing one.
    from core.models import WorkflowExecution as DBWorkflowExecution
    db = next(get_db())
    try:
        row = (
            db.query(DBWorkflowExecution)
            .filter(
                DBWorkflowExecution.execution_id == execution_id,
                _durable_execution_scope(current_user),
            )
            .first()
        )
        if row is not None and _durable_row_visible_to_user(row, current_user):
            if _cancellation_already_settled(row.status):
                return {"success": True}

            # An active row carrying the orchestrator's persisted context is
            # still owned by a live (or restorable) in-process run. Without a
            # cooperative context there is no way to stop it, so refuse to
            # claim cancellation with a SQL-only status flip.
            if _row_has_orchestrator_context(row):
                raise HTTPException(
                    status_code=503,
                    detail=_CANCELLATION_NOT_CONFIRMED_DETAIL)

            # Active durable-engine row: write through a conditional UPDATE so
            # a concurrent finalization cannot be overwritten by this
            # cancellation.
            from sqlalchemy import func

            non_terminal = ~func.lower(DBWorkflowExecution.status).in_(
                tuple(_TERMINAL_EXECUTION_STATUSES))
            updated = (
                db.query(DBWorkflowExecution)
                .filter(
                    DBWorkflowExecution.execution_id == execution_id,
                    _durable_execution_scope(current_user),
                    non_terminal,
                )
                .update(
                    {DBWorkflowExecution.status: "CANCELLED"},
                    synchronize_session=False,
                )
            )
            db.commit()
            if updated == 0:
                current = (
                    db.query(DBWorkflowExecution)
                    .filter(
                        DBWorkflowExecution.execution_id == execution_id,
                        _durable_execution_scope(current_user),
                    )
                    .first()
                )
                if current is None:
                    raise HTTPException(
                        status_code=404, detail="Execution not found")
                if _cancellation_already_settled(
                        getattr(current, "status", None)):
                    return {"success": True}
                raise HTTPException(
                    status_code=409, detail=_CANCELLATION_CONFLICT_DETAIL)
            return {"success": True}
    finally:
        db.close()

    raise HTTPException(status_code=404, detail="Execution not found")


@router.get("/debug/state")
async def get_orchestrator_state(current_user: User = Depends(get_current_user)):
    """Debug endpoint to inspect orchestrator memory"""
    from advanced_workflow_orchestrator import get_orchestrator
    orchestrator = get_orchestrator()
    return {
        "active_contexts": list(orchestrator.active_contexts.keys()),
        "memory_snapshots": list(orchestrator.memory_snapshots.keys()),
        "snapshot_details": {k: {"step": v.get("current_step"), "vars": list(v.get("variables", {}).keys())} for k, v in orchestrator.memory_snapshots.items()}
    }
