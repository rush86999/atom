"""Attach a verified stock invoice reservation to its original assignment."""

from datetime import datetime, timezone
import json
import uuid

from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from core.assignment_launch_write_service import admit_original_launch
from core.autonomy_policy import evaluate_task_admission, warm_task_admission_receipt_denial
from core.execution_state_manager import (
    InvoiceLaunchConflict,
    _claim_invoice_launch_snapshot,
    _invoice_intent_digest,
    _is_matching_invoice_reservation,
    decode_json_object,
)
from core.invoice_reminder_plan import stock_invoice_review_material
from core.models import WorkflowExecution
from core.task_classification import build_workflow_task_profile

_LINK = "_atom_stock_invoice_assignment"


async def attach_reserved_invoice(
    db, *, actor_user, snapshot, executor_factory, approval_id=None,
):
    """Stage the assignment, original receipt and source link in one commit."""
    execution_id = snapshot["execution_id"]
    identity = snapshot["identity"]
    payload = {
        "launch_kind": "stock_invoice",
        "execution_id": execution_id,
        "invoice_number": snapshot["invoice_number"],
        "account_owner_user_id": snapshot["account_owner_user_id"],
    }
    workflow, plan = stock_invoice_review_material(snapshot)
    payload["objective"] = plan["objective"]

    async def prepare(principal):
        try:
            current = _claim_invoice_launch_snapshot(db, execution_id)
        except (InvoiceLaunchConflict, PermissionError) as exc:
            raise HTTPException(409, "Invoice reservation is no longer eligible") from exc
        if (str(principal.id) != identity["user_id"] or current is None
                or current["status"] not in ("PENDING", "PAUSED")
                or any(current[key] != snapshot[key] for key in (
                    "identity", "invoice_number", "account_owner_user_id",
                ))):
            raise HTTPException(409, "Invoice reservation changed before attachment")
        decision = evaluate_task_admission(
            db, build_workflow_task_profile(workflow),
            task_material=" ".join(workflow[key] for key in (
                "name", "description", "objective",
            )),
            agent_id=workflow["agent_id"], user_id=identity["user_id"],
            execution_id=execution_id, tenant_id=identity["tenant_id"],
            workspace_id=identity["workspace_id"], admission_action_id=approval_id,
        )
        if approval_id is not None and decision.get("outcome") != "review":
            raise HTTPException(409, "Invoice task review is no longer current")
        if decision.get("outcome") == "review":
            action_id = (decision.get("durable_admission") or {}).get("hitl_action_id")
            if not action_id or warm_task_admission_receipt_denial(
                decision, decision, hitl_action_id=action_id,
            ):
                raise HTTPException(409, "Invoice task review is required")
        return plan, plan["employee_id"]

    def stage_source_link(run_id):
        row = db.get(WorkflowExecution, execution_id, populate_existing=True)
        context = decode_json_object(row.context)
        if _LINK in context:
            raise InvoiceLaunchConflict("Invoice reservation already has an assignment")
        context[_LINK] = run_id
        row.context = json.dumps(context)
        row.status = "ATTACHED"
        row.version += 1
        return {
            "kind": "stock_invoice",
            "execution_id": execution_id,
            "invoice_digest": _invoice_intent_digest(snapshot["invoice_number"]),
            "account_owner_user_id": snapshot["account_owner_user_id"],
        }

    return await admit_original_launch(
        db, actor_user=actor_user, key="stock-invoice:" + execution_id,
        payload=payload, prepare=prepare, executor_factory=executor_factory,
        expected_scope={
            "actor_id": identity["user_id"],
            "tenant_id": identity["tenant_id"],
            "workspace_id": identity["workspace_id"],
        },
        stage_source_link=stage_source_link,
    )


def verify_invoice_assignment_link(db, run_id, actor, source):
    """Read the same receipt-bound stock link on replay and cold execution."""
    if (not isinstance(source, dict) or source.get("kind") != "stock_invoice"
            or not source.get("execution_id") or not source.get("invoice_digest")):
        return False
    row = db.get(WorkflowExecution, source["execution_id"])
    identity = {
        "user_id": actor["id"],
        "tenant_id": actor["tenant_id"],
        "workspace_id": actor["workspace_id"],
    }
    return (
        _is_matching_invoice_reservation(
            row, source["invoice_digest"], identity, source.get("account_owner_user_id"),
        )
        and row.status == "ATTACHED"
        and decode_json_object(row.context).get(_LINK) == run_id
    )


async def resume_stock_invoice_review(action, execution_id, approved, state_manager):
    """Attach a reservation approved through the existing workflow decision path."""
    outcome = {"handled": True, "resumed": False, "kind": "stock_invoice"}
    if not approved or action.get("status") not in ("approved", "executed"):
        return {**outcome, "status": "REJECTED"}
    try:
        snapshot = await state_manager.read_invoice_launch_snapshot(execution_id)
    except (InvoiceLaunchConflict, PermissionError):
        return {**outcome, "status": "STALE"}
    if snapshot is None:
        return {**outcome, "status": "STALE"}
    identity = snapshot["identity"]
    scope = {key: identity[key] for key in ("workspace_id", "tenant_id")}
    if (any(action.get(key) != value for key, value in scope.items())
            or action.get("bind") is None or not action.get("id")
            or action.get("action_type") != "never_autonomous_task"):
        return {**outcome, "status": "STALE"}

    try:
        result = await attach_stock_invoice_snapshot(
            snapshot, sessionmaker(bind=action["bind"]), approval_id=action["id"],
        )
    except HTTPException:
        return {**outcome, "status": "STALE"}
    if result.get("status") not in ("verified", "already_applied"):
        return {**outcome, "status": "ATTACHMENT_UNVERIFIED"}
    return {**outcome, "resumed": True, "status": "ATTACHED",
            "run_id": result["data"]["run_id"]}


async def attach_stock_invoice_snapshot(snapshot, sessions, *, approval_id=None):
    """Use the normal assignment lifecycle for this reserved identity."""
    from core.assignment_executor import AssignmentExecutor
    from core.goals.goal_run_service import GoalRunService
    from core.goals.goal_service import GoalService
    from core.task_lifecycle import TaskLifecycle

    identity = snapshot["identity"]
    scope = {key: identity[key] for key in ("tenant_id", "workspace_id")}
    executor = AssignmentExecutor(TaskLifecycle(
        GoalRunService(**scope, session_factory=sessions),
        GoalService(**scope, session_factory=sessions),
    ))
    with sessions() as db:
        return await attach_reserved_invoice(
            db, actor_user=SimpleNamespace(id=identity["user_id"]),
            snapshot=snapshot, executor_factory=lambda _: executor,
            approval_id=approval_id,
        )


async def advance_stock_invoice_reservation(execution_id, sessions):
    """Advance an original reservation through review and attachment."""
    from core.execution_state_manager import get_state_manager
    from core.workflow_engine import get_workflow_engine

    manager = get_state_manager()
    snapshot = await manager.read_invoice_launch_snapshot(execution_id)
    if snapshot is None:
        raise InvoiceLaunchConflict("Invoice reservation is unavailable")
    if snapshot["status"] not in ("PENDING", "PAUSED"):
        return
    outcome = await get_workflow_engine().review_reserved_invoice_launch(execution_id)
    if outcome == "ready_for_attachment":
        result = await attach_stock_invoice_snapshot(snapshot, sessions)
        if result.get("status") not in ("verified", "already_applied"):
            raise HTTPException(503, "Invoice assignment attachment could not be verified")


def _stock_invoice_owner_notice_id(run_id):
    import uuid

    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"atom:invoice-owner:{run_id}"))


async def recover_terminal_stock_invoice_notices(*, limit):
    """Retry terminal notices without executing any assignment steps."""
    from sqlalchemy import String, and_, cast, func, or_, update

    from core.database import get_db_session
    from core.models import GoalRun, Notification

    cursor = None
    attempted = set()
    remaining = limit
    while remaining > 0:
        with get_db_session() as db:
            parameters = cast(GoalRun.parameters, String)
            activity = func.coalesce(GoalRun.updated_at, GoalRun.created_at)
            query = (
                db.query(GoalRun.id, GoalRun.parameters, GoalRun.updated_at, activity)
                .filter(
                    GoalRun.status.in_(("achieved", "failed")),
                    parameters.contains("original_assignment_launch"),
                    or_(
                        parameters.contains("invoice_reply_expired"),
                        parameters.contains("invoice_commitment_review_expired"),
                        parameters.contains("requires_owner_attention"),
                    ),
                )
            )
            if cursor is not None:
                last_activity, last_id = cursor
                query = query.filter(or_(
                    activity > last_activity,
                    and_(activity == last_activity, GoalRun.id > last_id),
                ))
            rows = query.order_by(activity, GoalRun.id).limit(limit).all()
            if not rows:
                return
            cursor = (rows[-1][3], rows[-1][0])
            eligible = {
                run_id: updated_at for run_id, material, updated_at, _ in rows
                if run_id not in attempted and stock_invoice_needs_owner_attention(
                    ((material or {}).get("task_lifecycle") or {}).get("assignment") or {},
                )
            }
            existing = {
                row[0] for row in db.query(Notification.id).filter(
                    Notification.id.in_([_stock_invoice_owner_notice_id(run_id) for run_id in eligible]),
                )
            }
            sessions = sessionmaker(bind=db.get_bind())

        for run_id, updated_at in eligible.items():
            if _stock_invoice_owner_notice_id(run_id) in existing:
                continue
            result = await deliver_stock_invoice_owner_attention(run_id, sessions)
            if result is not None:
                attempted.add(run_id)
                if result.get("success") is not True:
                    # Move a failed attempt behind older work on the next boot.
                    # Keep scope, task material, and concurrent updates intact.
                    with sessions.begin() as db:
                        db.execute(update(GoalRun).where(
                            GoalRun.id == run_id,
                            GoalRun.status.in_(("achieved", "failed")),
                            GoalRun.updated_at == updated_at,
                        ).values(updated_at=datetime.now(timezone.utc)))
                remaining -= 1
                if remaining <= 0:
                    return


async def recover_stock_invoice_reservations(*, limit):
    """Re-enter incomplete stock admission through the existing approval gate."""
    from core.database import get_db_session
    from core.execution_state_manager import (
        INVOICE_LAUNCH_WORKFLOW_ID, _INVOICE_LAUNCH_CONTEXT_KEY,
    )

    # The text predicate only bounds the candidates. Each candidate is
    # revalidated against its exact private marker and live actor below.
    with get_db_session() as db:
        candidates = db.query(WorkflowExecution.execution_id).filter(
            WorkflowExecution.workflow_id == INVOICE_LAUNCH_WORKFLOW_ID,
            WorkflowExecution.status.in_(("PENDING", "PAUSED")),
            WorkflowExecution.context.contains(_INVOICE_LAUNCH_CONTEXT_KEY),
        ).order_by(WorkflowExecution.updated_at, WorkflowExecution.execution_id).limit(limit).all()
        sessions = sessionmaker(bind=db.get_bind())

    for (execution_id,) in candidates:
        try:
            await advance_stock_invoice_reservation(execution_id, sessions)
        except (InvoiceLaunchConflict, PermissionError, HTTPException):
            continue


def read_stock_invoice_receipt(db, row, *, actor_id, execution_id):
    """Project an exact reservation for its current owner without writes."""
    from core.assignment_launch_write_service import original_launch_allows_execution
    from core.execution_state_manager import (
        _stored_invoice_account_owner, frozen_execution_identity,
    )
    from core.models import GoalRun, User

    if row.execution_id != execution_id:
        return None
    inputs = decode_json_object(row.input_data)
    identity = frozen_execution_identity(inputs)
    actor = db.get(User, actor_id, populate_existing=True)
    if (actor is None or not actor.is_active or actor.status != "active"
            or identity != {"user_id": str(actor.id), "workspace_id": actor.workspace_id,
                            "tenant_id": actor.tenant_id}
            or not actor.workspace_id or not actor.tenant_id):
        return None
    number = inputs.get("invoice_number")
    if not isinstance(number, str):
        return None
    try:
        account_owner = _stored_invoice_account_owner(row)
    except ValueError:
        return None
    if not _is_matching_invoice_reservation(
        row, _invoice_intent_digest(number), identity, account_owner,
    ):
        return None
    view = {
        "success": True,
        "execution_id": execution_id,
        "workflow_id": row.workflow_id,
        "status": row.status,
        "run_id": None,
    }
    if row.status == "ATTACHED":
        run_id = decode_json_object(row.context).get(_LINK)
        if not isinstance(run_id, str) or not original_launch_allows_execution(
            run_id, sessionmaker(bind=db.get_bind()), source_execution_id=execution_id,
        ):
            return {**view, "success": False, "status": "ATTACHMENT_UNVERIFIED"}
        run = db.get(GoalRun, run_id, populate_existing=True)
        if run is None:
            return {**view, "success": False, "status": "ATTACHMENT_UNVERIFIED"}
        view.update(run_id=run_id, assignment_status=run.status)
        notice = _read_owner_attention_notice(
            db, run, identity, account_owner, number,
        )
        if notice:
            view["owner_notice"] = notice
    return view


def stock_invoice_needs_owner_attention(assignment):
    """Recognize the terminal collection signals the existing steps persist."""
    for step in assignment.get("steps") or ():
        waiting = step.get("waiting") or {}
        result = (step.get("result") or {}).get("data") or {}
        if step.get("adapter") == "invoice.wait_for_reply":
            if waiting.get("event") == "invoice_reply_expired":
                return True
        if step.get("adapter") == "invoice.await_commitment":
            if (waiting.get("event") == "invoice_commitment_review_expired"
                    or (step.get("status") == "applied"
                        and result.get("requires_owner_attention") is True)):
                return True
    return False


def _owner_attention_material(run_id, identity, account_owner, invoice_number):
    return {
        "user_id": account_owner or identity["user_id"],
        "tenant_id": identity["tenant_id"],
        "workspace_id": identity["workspace_id"],
        "operation_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"atom:invoice-owner:{run_id}")),
        "title": "Invoice follow-up needs attention",
        "message": f"Review the original assignment for invoice {invoice_number}.",
    }


def _read_owner_attention_notice(db, run, identity, account_owner, invoice_number):
    from core.models import Notification
    from core.notification_service import _workflow_material_matches

    material = _owner_attention_material(run.id, identity, account_owner, invoice_number)
    row = db.get(Notification, material["operation_id"], populate_existing=True)
    if row is not None:
        if _workflow_material_matches(row, **material):
            return {"status": "delivered", "channel": "in_app", "notification_id": row.id}
        return {"status": "unverified"}
    task = (run.parameters or {}).get("task_lifecycle") or {}
    if stock_invoice_needs_owner_attention(task.get("assignment") or {}):
        return {"status": "unverified"}
    return None


async def deliver_stock_invoice_owner_attention(run_id, sessions):
    """Deliver the existing in-app notification against the sealed stock run."""

    from sqlalchemy import select

    from core.assignment_launch_write_service import original_task_material_matches
    from core.models import AuditLog, GoalRun
    from core.notification_service import NotificationService

    with sessions() as db:
        row = db.get(GoalRun, run_id)
        frame = (row.parameters or {}).get("original_assignment_launch") if row else None
        original_id = frame.get("operation_id") if isinstance(frame, dict) else None
        audit = db.get(AuditLog, original_id) if original_id else None
        extra = decode_json_object(audit.metadata_json).get("extra") if audit else None
        source = extra.get("source_link") if isinstance(extra, dict) else None
        if (not isinstance(source, dict) or source.get("kind") != "stock_invoice"
                or not source.get("execution_id")):
            return
        try:
            snapshot = _claim_invoice_launch_snapshot(db, source["execution_id"])
        except (InvoiceLaunchConflict, PermissionError):
            return
        if snapshot is None or snapshot["status"] != "ATTACHED":
            return
        current = db.execute(select(GoalRun).where(GoalRun.id == run_id)
                             .with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if current is None or not original_task_material_matches(current):
            return
        task = (current.parameters or {}).get("task_lifecycle") or {}
        revision = task.get("task_revision") or {}
        if (current.status == "cancelled" or revision.get("authorization") == "cancelled"
                or "edit" not in (revision.get("authorized_actions") or ())
                or not stock_invoice_needs_owner_attention(task.get("assignment") or {})):
            return
        identity = snapshot["identity"]
        if (current.created_by != identity["user_id"]
                or current.tenant_id != identity["tenant_id"]
                or current.workspace_id != identity["workspace_id"]
                or not verify_invoice_assignment_link(db, run_id, {
                    "id": identity["user_id"],
                    "tenant_id": identity["tenant_id"],
                    "workspace_id": identity["workspace_id"],
                }, source)):
            return
        return await NotificationService(db).send_workflow_notification(
            **_owner_attention_material(
                run_id, identity, snapshot["account_owner_user_id"], snapshot["invoice_number"],
            ),
        )
