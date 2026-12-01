"""Original Canvas task admission, composed with the existing SQL decision frame.

This is the admission half of coordination, not a second executor. Canonical
AgentJob dispatch and durable wait continuation are integrated separately.
"""
import copy
import json
import logging
import uuid
from types import SimpleNamespace

from core import agent_decision_write_service as decisions
from core.canvas_authority import CanvasAuthorityError
from core.canvas_run_resource import canvas_run_guard, admitted_canvas_matches
from core.models import AuditEventType, TaskOperationRecord, UserRole
from core.orm_transaction_ownership import caller_has_orm_writes
from core.outbound_operation_claim import allocate_generic_operation_record
from core.rbac_service import Permission, RBACService

logger = logging.getLogger(__name__)
ACTION = "canvas_coordination_admitted"
OPERATION_TYPE = "canvas:coordination"
STRATEGIES = frozenset({"sequential", "coordinated_strategy", "dynamic"})


def _material(db, record_id):
    row = db.get(TaskOperationRecord, record_id, populate_existing=True)
    if row is None or not isinstance(row.result_json, dict):
        return None
    plan = row.result_json.get("plan")
    if not isinstance(plan, dict) or plan.get("schema") != 1:
        return None
    # Mutable controller progress is deliberately separate from the original
    # intent. It cannot replace the task/roster/basis certified by this receipt.
    return {"id": row.id, "workspace_id": row.workspace_id,
            "tenant_id": row.tenant_id, "run_id": row.run_id,
            "idempotency_key": row.idempotency_key,
            "operation_id": row.operation_id, "operation_type": row.operation_type,
            "payload_sha256": row.payload_sha256, "plan": plan}


def admit_coordination_plan(db, *, user_id, canvas_id, task, requested_targets,
                            agent_ids, strategy="sequential", operation_id=None):
    """Freeze one server-resolved roster/task and receipt before child effects.

    ``requested_targets`` preserves the original API vocabulary. ``agent_ids``
    is the explicitly resolved roster, never an inferred specialty/id alias.
    Both are bound. No plan, presence, child job or model is dispatched here.
    """
    try:
        identity = decisions._operation_id("canvas-coordinate", operation_id)
    except ValueError:
        return decisions._refused("Malformed operation id", http_status=422,
                                  error_code="VALIDATION_ERROR")
    result = _admit(db, user_id=str(user_id), canvas_id=str(canvas_id), task=task,
                    requested_targets=requested_targets, agent_ids=agent_ids,
                    strategy=strategy, operation_id=identity)
    return decisions.retain_original_refusal(db, result, operation_id=identity,
                                             actor_id=str(user_id))


def _admit(db, *, user_id, canvas_id, task, requested_targets, agent_ids,
           strategy, operation_id):
    if decisions.caller_work_pending(db) or caller_has_orm_writes(db):
        return decisions._not_applied("Finish caller-owned work before coordination")
    actor = decisions._resolve_actor(db, SimpleNamespace(id=user_id),
        minimum_role=UserRole.MEMBER, authority_label="Canvas coordination")
    if not actor.get("ok"):
        return decisions._actor_refusal(actor)
    if not RBACService.check_permission(SimpleNamespace(role=actor["role"]), Permission.AGENT_RUN):
        return decisions._refused("Current role cannot run agents", http_status=403,
                                  error_code="PERMISSION_DENIED")
    if (strategy not in STRATEGIES or not isinstance(task, str) or not task.strip()
            or not isinstance(requested_targets, list) or not requested_targets
            or not all(isinstance(x, str) and x.strip() for x in requested_targets)
            or not isinstance(agent_ids, list) or not agent_ids
            or not all(isinstance(x, str) and x.strip() for x in agent_ids)
            or len(set(agent_ids)) != len(agent_ids)):
        return decisions._refused("Explicit task, targets and unique resolved roster required",
                                  http_status=422, error_code="VALIDATION_ERROR")
    request = copy.deepcopy({"task": task, "requested_targets": requested_targets,
                             "agent_ids": agent_ids, "strategy": strategy})
    request_digest = decisions._request_digest(ACTION, canvas_id, request)
    base = {"schema": decisions.REVIEW_SCHEMA, "operation_id": operation_id,
            "action": ACTION, "event_type": AuditEventType.CREATE.value,
            "target_id": canvas_id, "actor_id": actor["id"],
            "request_digest": request_digest}
    record_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "canvas-coordination:" + operation_id))

    def authority(expected):
        return decisions._feedback_authority_matches(expected, actor)

    def resource(metadata):
        return (metadata.get("resource") == "canvas_coordination:" + record_id
                and (metadata.get("extra") or {}).get("record_id") == record_id)

    def checked(expected):
        with decisions._fresh_session(db) as fresh:
            value = _material(fresh, record_id)
            current = decisions._resolve_actor(fresh, SimpleNamespace(id=user_id),
                minimum_role=UserRole.MEMBER, authority_label="original coordination")
            if (not current.get("ok") or not decisions._feedback_authority_matches(expected, current)
                    or not RBACService.check_permission(SimpleNamespace(role=current["role"]), Permission.AGENT_RUN)
                    or value is None or decisions._state_digest(value) != expected["result_digest"]):
                return None
            plan = value["plan"]
            binding = plan["binding"]
            # Admission-only verification: no running child is implied. The
            # controller must supply verified original child material later.
            if not admitted_canvas_matches(fresh, binding, agent_id=plan["agent_ids"][0],
                    job_payload={}):
                return None
            return value

    def data(expected):
        value = checked(expected)
        if value is None:
            raise ValueError("Original coordination is unavailable")
        return {"coordination_id": record_id, "canvas_id": canvas_id,
                "status": "admitted", "coordination_type": strategy,
                "agent_ids": list(value["plan"]["agent_ids"])}

    replay = decisions._replay(db, operation_id, base, authority=actor,
        target_check=lambda expected: checked(expected) is not None,
        success_data=data, authority_check=authority, resource_check=resource)
    if replay is not None:
        return replay
    try:
        from core.agent_access import scoped_agent_for_scope
        from services.canvas_context_service import CanvasContextService
        service = CanvasContextService(db, tenant_id=actor["tenant_id"])
        scope = service._read_context_authority(canvas_id, user_id)
        from_agent = scoped_agent_for_scope(db, scope["agent_scope"], agent_ids[0])
        if from_agent is None:
            raise CanvasAuthorityError("Agent not found", status_code=404, code="NOT_FOUND")
        binding = canvas_run_guard(canvas_id, agent_ids)(db, actor, from_agent)
        if not decisions._claim_actor(db, actor):
            raise CanvasAuthorityError("Current authority changed", status_code=409,
                                       code="AUTHORITY_CHANGED")
        plan = {"schema": 1, "actor_id": actor["id"], "canvas_id": canvas_id,
                **request, "binding": binding,
                "children": [{"agent_id": identity, "operation_id": str(uuid.uuid5(
                    uuid.NAMESPACE_URL, operation_id + ":" + str(index) + ":" + identity))}
                    for index, identity in enumerate(agent_ids)]}
        row = allocate_generic_operation_record(db, workspace_id=actor["workspace_id"],
            tenant_id=actor["raw_tenant_id"], operation_id=operation_id,
            action=ACTION, payload_hash=request_digest, scope_id="canvas:" + canvas_id,
            record_id=record_id, operation_type=OPERATION_TYPE)
        row.result_json = {"plan": plan}
        db.flush()
        material = _material(db, record_id)
        extra = {"record_id": record_id, "actor_workspace_id": actor["raw_workspace_id"],
                 "actor_tenant_id": actor["raw_tenant_id"], "actor_status": actor["status"],
                 "actor_role": actor["role"]}
        expected = {**base, "target_tenant_id": scope["source_material"]["canvas"]["tenant_id"],
            "target_workspace_id": scope["source_material"]["canvas"]["workspace_id"],
            "agent_name": "Canvas coordination", "prior_status": "absent",
            "result_status": "admitted", "prior_digest": decisions._state_digest(None),
            "result_digest": decisions._state_digest(material), "actor_role": actor["role"],
            "tenant_id": actor["tenant_id"], "resource": "canvas_coordination:" + record_id,
            "extra": extra}
    except CanvasAuthorityError as exc:
        if exc.code != "CALLER_TRANSACTION_OWNED":
            db.rollback()
        return decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code)
    except Exception as exc:
        db.rollback()
        logger.warning("Coordination admission rolled back: error_class=%s", type(exc).__name__)
        return decisions._not_applied("Coordination admission rolled back")
    return decisions._commit_and_verify(db, expected=expected,
        audit_row=decisions._audit_row(expected=expected, actor=actor),
        target_check=lambda: checked(expected) is not None,
        success_data={"coordination_id": record_id, "canvas_id": canvas_id,
                      "status": "admitted", "coordination_type": strategy,
                      "agent_ids": list(agent_ids)},
        authority=actor, replay_check=lambda expected: checked(expected) is not None,
        replay_data=data, authority_check=authority, resource_check=resource)
