"""Original Canvas task admission, composed with the existing SQL decision frame.

Canonical child work composes the existing AgentJob dispatcher; this is not a
second executor. Public integration and durable wait triggers remain unqualified.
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
FINAL_ACTION = "canvas_coordination_finalized"
OPERATION_TYPE = "canvas:coordination"
STRATEGIES = frozenset({"sequential", "coordinated_strategy", "dynamic"})
TERMINAL_STATUSES = frozenset({"completed", "partial", "failed", "cancelled"})


class CoordinationDecisionError(Exception):
    """Carry the existing typed decision across service/API boundaries."""
    def __init__(self, decision):
        self.decision = decision
        super().__init__("Canvas coordination decision refused")


def coordination_data(decision):
    if decision.get("status") not in ("verified", "already_applied"):
        raise CoordinationDecisionError(decision)
    return {**decision["data"], "canvas_id": decision.get("canvas_id"),
            "operation_id": decision["operation_id"],
            "verification": decision.get("verification")}


def coordination_result_for_viewer(result, *, actor_id, viewer_id):
    """A proxy decision is not permission to read the owner's whole team.

    Execution still uses the original actor's verified authority. Returning
    the private parent report follows the same owner identity as its GET.
    Internal recovery without an authenticated viewer needs no public report.
    """
    return result if viewer_id and str(viewer_id) == str(actor_id) else None


def _material(db, record_id):
    row = db.get(TaskOperationRecord, record_id, populate_existing=True)
    if row is None or not isinstance(row.result_json, dict):
        return None
    plan = row.result_json.get("plan")
    if not isinstance(plan, dict) or plan.get("schema") != 1:
        return None
    # Mutable controller progress is deliberately separate from the original
    # intent. It cannot replace the task/roster/basis certified by this receipt.
    material = {"id": row.id, "workspace_id": row.workspace_id,
            "tenant_id": row.tenant_id, "run_id": row.run_id,
            "idempotency_key": row.idempotency_key,
            "operation_id": row.operation_id, "operation_type": row.operation_type,
            "payload_sha256": row.payload_sha256, "plan": plan}
    if plan.get("strategy_record"):
        from core.coordinated_strategy_service import strategy_intent_material
        material["strategy_intent"] = strategy_intent_material(db, plan)
    return material


def admit_coordination_plan(db, *, user_id, canvas_id, task, requested_targets,
                            agent_ids, strategy="sequential", operation_id=None,
                            read_only=False, execution_mode=None):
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
                    strategy=strategy, operation_id=identity, read_only=read_only,
                    execution_mode=execution_mode)
    return decisions.retain_original_refusal(db, result, operation_id=identity,
                                             actor_id=str(user_id))


def _admit(db, *, user_id, canvas_id, task, requested_targets, agent_ids,
           strategy, operation_id, read_only=False, execution_mode=None):
    if decisions.caller_work_pending(db) or caller_has_orm_writes(db):
        return decisions._not_applied("Finish caller-owned work before coordination")
    actor = decisions._resolve_actor(db, SimpleNamespace(id=user_id),
        minimum_role=UserRole.MEMBER, authority_label="Canvas coordination")
    if not actor.get("ok"):
        return decisions._actor_refusal(actor)
    if not RBACService.check_permission(SimpleNamespace(role=actor["role"]), Permission.AGENT_RUN):
        return decisions._refused("Current role cannot run agents", http_status=403,
                                  error_code="PERMISSION_DENIED")
    resolve_specialties = strategy == "coordinated_strategy" and agent_ids is None
    if execution_mode is not None and (strategy != "dynamic" or execution_mode not in ("sequential_fallback", "governed_dynamic")):
        return decisions._refused("Unsupported coordination execution mode", http_status=422,
                                  error_code="VALIDATION_ERROR")
    if (strategy not in STRATEGIES or not isinstance(task, str) or not task.strip()
            or not isinstance(requested_targets, list) or not requested_targets
            or not all(isinstance(x, str) and x.strip() for x in requested_targets)
            or (not resolve_specialties and (not isinstance(agent_ids, list) or not agent_ids
                or not all(isinstance(x, str) and x.strip() for x in agent_ids)
                or len(set(agent_ids)) != len(agent_ids)))):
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
            # Replay may observe this original group's legitimate active child;
            # it never grants permission to dispatch another worker.
            if not _current_plan(fresh, plan, operation_id):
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
    if read_only:
        try:
            original = db.get(TaskOperationRecord, record_id, populate_existing=True)
        except Exception:
            return decisions._effect_unknown(operation_id, canvas_id)
        if original is not None:
            return decisions._committed_unverified(operation_id, {"status": "unavailable"},
                                                   target_id=canvas_id)
        return decisions._refused("Coordination not found", http_status=404, error_code="NOT_FOUND")
    try:
        from core.agent_access import scoped_agent_for_scope
        from services.canvas_context_service import CanvasContextService
        service = CanvasContextService(db, tenant_id=actor["tenant_id"])
        scope = service._read_context_authority(canvas_id, user_id)
        selection = None
        if resolve_specialties:
            from core.coordinated_strategy_service import resolve_scoped_specialties
            agent_ids, selection = resolve_scoped_specialties(db, scope["agent_scope"], requested_targets)
        from_agent = scoped_agent_for_scope(db, scope["agent_scope"], agent_ids[0])
        if from_agent is None:
            raise CanvasAuthorityError("Agent not found", status_code=404, code="NOT_FOUND")
        binding = canvas_run_guard(canvas_id, agent_ids)(db, actor, from_agent)
        if binding["source_commitment"] != decisions._state_digest(scope["source_material"]):
            raise CanvasAuthorityError("Canvas source changed before admission", status_code=409,
                                       code="STALE_SOURCE")
        if selection is not None:
            from core.coordinated_strategy_service import strategy_selection_matches
            if not strategy_selection_matches(db, {"strategy_record": {"selection": selection}}, claim=True):
                raise CanvasAuthorityError("Specialty selection changed", status_code=409, code="STALE_ROSTER")
        canvas = scope["source_material"]["canvas"]
        raw_content = canvas.get("content")
        canvas_context = {"id": canvas_id, "name": canvas.get("name"),
            "type": canvas.get("canvas_type"),
            "content": json.loads(raw_content) if isinstance(raw_content, str) else raw_content}
        if not decisions._claim_actor(db, actor):
            raise CanvasAuthorityError("Current authority changed", status_code=409,
                                       code="AUTHORITY_CHANGED")
        from core.coordination_planning import coordination_children
        plan = {"schema": 1, "actor_id": actor["id"], "canvas_id": canvas_id,
                **request, "agent_ids": list(agent_ids), "binding": binding, "canvas_context": canvas_context,
                "children": coordination_children(operation_id, agent_ids,
                    dynamic=execution_mode == "governed_dynamic")}
        if execution_mode is not None:
            plan["execution_mode"] = execution_mode
        if selection is not None:
            from core.coordinated_strategy_service import prepare_coordination_strategy
            plan["strategy_record"] = prepare_coordination_strategy(db,
                operation_id=operation_id, actor=actor, canvas_id=canvas_id,
                task=task, agent_ids=agent_ids, selection=selection)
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


def _owned_child(db, plan, child, parent_operation):
    """Resolve this plan's original canonical admission, never an id-only job."""
    from core.models import AuditLog, AgentJob, AgentRegistry, AgentExecution
    identity = decisions._operation_id("run", child["operation_id"])
    receipt = db.get(AuditLog, identity)
    if receipt is None:
        if child.get("execution_id") and db.get(AgentExecution, child["execution_id"],
                                                populate_existing=True) is not None:
            raise ValueError("Execution exists without the original child admission")
        return None
    metadata = json.loads(receipt.metadata_json or "{}")
    expected = decisions._expected_from_metadata(metadata, operation_id=identity)
    if (expected["action"] != decisions._ACTION_RUN
            or expected["actor_id"] != plan["actor_id"]
            or expected["target_id"] != child["agent_id"]
            or decisions._verify_audit(db, expected).get("status") != "verified"):
        raise ValueError("Original child admission unavailable")
    job = db.get(AgentJob, expected["extra"]["job_id"], populate_existing=True)
    if job is None or job.agent_id != child["agent_id"]:
        raise ValueError("Original child job unavailable")
    agent = db.get(AgentRegistry, child["agent_id"], populate_existing=True)
    if (agent is None or expected["target_tenant_id"] != agent.tenant_id
            or expected["target_workspace_id"] != agent.workspace_id):
        raise ValueError("Original child scope changed")
    payload = json.loads(job.result_summary or "{}")
    expected_job_tenant = (agent.tenant_id if agent.tenant_id is not None
        else plan["binding"]["actor"]["raw_tenant_id"])
    if 'execution_scope' in payload or 'execution_scope' in (expected.get('extra') or {}):
        # A shared/default registry owner is not the effective owner of the
        # admitted job. Reuse the original keyed scope verifier; never treat
        # null as a wildcard or relax the raw-target checks above.
        from api.agent_routes import _admitted_execution_scope
        from core.models import User
        namespace = _admitted_execution_scope(agent,
            db.get(User, plan['actor_id'], populate_existing=True), job, expected)
        if namespace is None:
            raise ValueError("Original child execution scope unavailable")
        expected_job_tenant = namespace['tenant_id']
    if job.tenant_id != expected_job_tenant:
        raise ValueError("Original child scope changed")
    binding = dict(payload.get("resource_binding") or {})
    from core.coordination_planning import coordination_phase_for_child
    coordination_phase_for_child(child, binding)
    binding.pop("coordination_phase", None)
    parent = binding.pop("coordination_operation_id", None)
    plan_digest = binding.pop("coordination_plan_digest", None)
    bound_execution = binding.pop("coordination_execution_id", None)
    planned_execution = child.get("execution_id")
    if planned_execution is not None:
        if (bound_execution != planned_execution
                or any(payload.get(key) not in (None, planned_execution)
                       for key in ("execution_id", "dispatch_execution_id"))):
            raise ValueError("Original child execution identity changed")
    elif bound_execution is not None:
        raise ValueError("Legacy coordination has no matching frozen execution")
    if (planned_execution and not payload.get("dispatch_execution_id")
            and not payload.get("execution_id")
            and db.get(AgentExecution, planned_execution, populate_existing=True) is not None):
        raise ValueError("Execution exists before its original initial claim")
    if (payload.get("operation_id") != identity or parent != parent_operation
            or plan_digest != decisions._state_digest(plan)
            or binding != plan["binding"]
            or decisions._state_digest(payload["resource_binding"])
                != expected["extra"].get("resource_binding_digest")):
        raise ValueError("Original child material changed")
    # Failure is not a scope exemption. A pre-execution refusal can have no
    # execution row; an existing referenced row must belong to this exact
    # agent and canonical namespace before ANY outcome can be joined/sealed.
    execution = (db.get(AgentExecution, payload["execution_id"], populate_existing=True)
                 if payload.get("execution_id") else None)
    if execution is not None:
        namespace = _child_namespace(db, plan, child, job, payload, expected)
        if (execution.agent_id != child["agent_id"]
                or execution.tenant_id != namespace["tenant_id"]
                or execution.workspace_id != namespace["workspace_id"]):
            raise ValueError("Original child execution scope changed")
    return job, payload, expected


def _child_namespace(db, plan, child, job, payload, receipt):
    if not child.get("execution_id"):
        # Preserve the previous read-only projection for old sealed results;
        # legacy unstarted intents cannot receive a new execution identity.
        actor = plan["binding"]["actor"]
        return {"workspace_id": receipt["target_workspace_id"]
                or actor["raw_workspace_id"] or "default",
                "tenant_id": job.tenant_id if job.tenant_id is not None
                else actor["raw_tenant_id"]}
    from api.agent_routes import _admitted_execution_scope
    from core.models import AgentRegistry, User
    namespace = _admitted_execution_scope(
        db.get(AgentRegistry, child["agent_id"], populate_existing=True),
        db.get(User, plan["actor_id"], populate_existing=True), job, receipt)
    if namespace is None:
        raise ValueError("Original canonical namespace is unavailable")
    return namespace


def _current_plan(db, plan, operation_id):
    """Allow only this plan's one active sequential child to be running."""
    from core.models import AgentRegistry
    if plan.get("strategy_record"):
        from core.coordinated_strategy_service import strategy_selection_matches, strategy_state
        if not strategy_selection_matches(db, plan):
            return False
        parent_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "canvas-coordination:" + operation_id))
        parent = db.get(TaskOperationRecord, parent_id, populate_existing=True)
        if parent is not None and parent.status == "claimed":
            state = strategy_state(db, plan)
            if (state["strategy"] is None or state["strategy"]["status"] != "negotiating"
                    or state["strategy"]["approved_at"] is not None or state["contributions"]):
                return False
    running = []
    for entry in plan["binding"]["agents"]:
        agent = db.get(AgentRegistry, entry["id"], populate_existing=True)
        if agent is not None and agent.status == "running":
            active = []
            for child in plan["children"]:
                if child["agent_id"] != entry["id"]:
                    continue
                original = _owned_child(db, plan, child, operation_id)
                if original is not None and original[0].status in ("pending", "running"):
                    active.append(original)
            if len(active) != 1:
                return False
            running.append((entry["id"], active[0][1]))
    if len(running) > 1:
        return False
    identity, payload = running[0] if running else (plan["agent_ids"][0], {})
    return admitted_canvas_matches(db, plan["binding"], agent_id=identity,
                                  job_payload=payload)


def _load_original(db, *, user_id, operation_id):
    from core.models import AuditLog
    actor = decisions._resolve_actor(db, SimpleNamespace(id=str(user_id)),
        minimum_role=UserRole.MEMBER, authority_label="original Canvas coordination")
    if not actor.get("ok") or not RBACService.check_permission(
            SimpleNamespace(role=actor.get("role")), Permission.AGENT_RUN):
        raise CanvasAuthorityError("Current authority unavailable", status_code=403,
                                   code="AUTHORITY_CHANGED")
    audit = db.get(AuditLog, operation_id, populate_existing=True)
    if audit is None or audit.user_id != actor["id"] or audit.action != ACTION:
        raise CanvasAuthorityError("Coordination not found", status_code=404, code="NOT_FOUND")
    expected = decisions._expected_from_metadata(json.loads(audit.metadata_json or "{}"),
                                                  operation_id=operation_id)
    if (not decisions._feedback_authority_matches(expected, actor)
            or decisions._verify_audit(db, expected).get("status") != "verified"):
        raise ValueError("Original coordination receipt unavailable")
    value = _material(db, expected["extra"]["record_id"])
    if value is None or decisions._state_digest(value) != expected["result_digest"]:
        raise ValueError("Original coordination material changed")
    if not _current_plan(db, value["plan"], operation_id):
        raise ValueError("Original Canvas or roster changed")
    return value["plan"], actor


def coordination_binding_matches(db, binding, *, agent_id, job_id, actor_id):
    """Verify the original group, including its one legitimate active child."""
    try:
        operation = binding["coordination_operation_id"]
        plan, actor = _load_original(db, user_id=actor_id, operation_id=operation)
        if decisions._state_digest(plan) != binding.get("coordination_plan_digest"):
            return False
        child = next((entry for entry in plan["children"]
                      if entry["agent_id"] == agent_id
                      and entry.get("execution_id") == binding.get("coordination_execution_id")), None)
        if child is None:
            return False
        original = _owned_child(db, plan, child, operation)
        return original is not None and original[0].id == job_id
    except (CanvasAuthorityError, ValueError, KeyError, TypeError):
        return False


def _read_current_coordination(db, *, user_id, operation_id):
    """Read attributed durable outputs; this function never admits or dispatches."""
    from api.agent_routes import (_durable_public_result, _JOB_WAITING_STATUSES,
                                  _RESULT_SUCCESS_STATUSES, _RESULT_CANCELLED_STATUSES)
    identity = decisions._operation_id("canvas-coordinate", operation_id)
    try:
        with decisions._fresh_session(db) as fresh:
            plan, actor = _load_original(fresh, user_id=user_id, operation_id=identity)
            results = []
            for child in plan["children"]:
                original = _owned_child(fresh, plan, child, identity)
                if original is None:
                    results.append({"agent_id": child["agent_id"], "status": "not_started",
                        **({"phase": child["phase"]} if child.get("phase") else {})})
                    continue
                job, payload, receipt = original
                item = {"agent_id": job.agent_id, "job_id": job.id,
                        "execution_id": payload.get("execution_id"), "status": job.status,
                        **({"phase": child["phase"]} if child.get("phase") else {})}
                if payload.get("requires_reconciliation") is True:
                    item["status"] = "uncertain"
                    item["requires_reconciliation"] = True
                elif payload.get("outcome") in _RESULT_CANCELLED_STATUSES:
                    item["status"] = "cancelled"
                elif job.status not in (_RESULT_SUCCESS_STATUSES | _JOB_WAITING_STATUSES
                                        | {"pending", "running", "failed"}):
                    item["status"] = "uncertain"
                    item["requires_reconciliation"] = True
                if item["status"] in _RESULT_SUCCESS_STATUSES:
                    output = _durable_public_result(fresh.get_bind(), payload.get("execution_id"),
                        agent_id=job.agent_id,
                        namespace=_child_namespace(fresh, plan, child, job, payload, receipt))
                    if output is None or output.get("output_complete") is False:
                        raise ValueError("Complete original child output unavailable")
                    item["output"] = output["output"]
                    from core.models import AgentExecution
                    from core.llm.model_provenance import provenance_from_metadata, unknown_provenance
                    execution = fresh.get(AgentExecution, payload["execution_id"], populate_existing=True)
                    item["model_provenance"] = (provenance_from_metadata(execution.metadata_json)
                                                or unknown_provenance())
                results.append(item)
            if not _current_plan(fresh, plan, identity):
                raise ValueError("Coordination scope changed during readback")
            all_successful = [x for x in results if x["status"] in _RESULT_SUCCESS_STATUSES]
            work_results = [x for x in results if not x.get("phase")]
            successful = [x for x in work_results if x["status"] in _RESULT_SUCCESS_STATUSES]
            states = {x["status"] for x in results}
            if len(all_successful) == len(results):
                status = "completed"
            elif "uncertain" in states:
                status = "uncertain"
            elif states & _JOB_WAITING_STATUSES:
                status = "waiting"
            elif states & {"running", "pending"}:
                status = "running"
            elif states & {"cancelled", "stopped"}:
                status = "cancelled"
            elif "not_started" in states and not states & {"failed"}:
                status = "admitted"
            else:
                status = "partial" if successful else "failed"
            report = {"coordination_type": plan["strategy"], "task": plan["task"],
                "status": status, "success": status == "completed", "agent_results": work_results,
                "incomplete_agents": [x["agent_id"] for x in work_results if x["status"] not in _RESULT_SUCCESS_STATUSES],
                "requires_reconciliation": status == "uncertain",
                "do_not_repeat": status == "uncertain"}
            if plan.get("execution_mode") == "governed_dynamic":
                report["execution_mode"] = "governed_dynamic"
                report["planning_results"] = [x for x in results if x.get("phase")]
                report["parallel_execution"] = False
            if plan.get("execution_mode") == "sequential_fallback":
                report.update(coordination_type="sequential", requested_strategy=plan["strategy"],
                              execution_mode="sequential_fallback")
            if plan.get("strategy_record"):
                report["strategy_id"] = plan["strategy_record"]["id"]
                report["recruited_partners"] = [{"agent_id": child["agent_id"], "specialty": specialty}
                    for child, specialty in zip(plan["children"], plan["requested_targets"])]
            if successful:
                report["final_output"] = "\n\n".join(
                    "[" + x["agent_id"] + "]\n" + x["output"] for x in successful)
            return {"status": "verified", "operation_id": identity, "canvas_id": plan["canvas_id"], "data": report,
                    "verification": {"status": "verified", "effect": "committed", "replay": "read_only"}}
    except CanvasAuthorityError as exc:
        result = decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code)
        return decisions.retain_original_refusal(db, result, operation_id=identity, actor_id=str(user_id))
    except Exception:
        return decisions._committed_unverified(identity, {"status": "unavailable"}, target_id="")


async def execute_original_sequential(*, user_id, operation_id, db_factory):
    """Advance original children through the SAME canonical admission/worker.

    Call only for a newly verified intent or an explicit trusted continuation.
    Read/replay endpoints call read_original_coordination instead. A wait stops
    this pass; integrating its durable completion trigger remains separate.
    """
    from api.agent_routes import (_dispatch_admitted_run, _RESULT_SUCCESS_STATUSES,
        _JOB_ACTIVE_STATUSES, _admitted_parameters_match)
    identity = decisions._operation_id("canvas-coordinate", operation_id)
    index = 0
    while True:
        # Re-read the immutable roster on every step; later source/authority
        # changes cannot admit descendants.
        with db_factory() as db:
            try:
                plan, actor = _load_original(db, user_id=user_id, operation_id=identity)
            except Exception:
                return read_original_coordination(db, user_id=user_id, operation_id=identity)
            current = read_original_coordination(db, user_id=user_id, operation_id=identity)
            if current.get("status") != "verified":
                return current
            if current["data"]["status"] == "pending_finalization":
                return finalize_original_coordination(user_id=user_id,
                    operation_id=identity, db_factory=db_factory)
            if current["data"]["status"] in TERMINAL_STATUSES:
                return current
            if any(not entry.get("execution_id") for entry in plan["children"]):
                return decisions._committed_unverified(identity, {"status": "unavailable"},
                                                       target_id=plan["canvas_id"])
            children = list(plan["children"])
            topology_result = None
            topology_value = None
            if plan.get("execution_mode") == "governed_dynamic":
                topology_result = next((x for x in current["data"].get("planning_results", [])
                    if x.get("phase") == "topology" and x["status"] in _RESULT_SUCCESS_STATUSES), None)
                if topology_result is not None:
                    try:
                        from core.coordination_planning import dynamic_dependency_order
                        topology_value = json.loads(topology_result["output"])
                        if set(topology_value) != {"adjacency", "work_order"}:
                            raise ValueError("Invalid original topology")
                        order = dynamic_dependency_order(plan["agent_ids"], topology_value["adjacency"])
                        if topology_value["work_order"] != order:
                            raise ValueError("Original work order changed")
                        work = {x["agent_id"]: x for x in children if not x.get("phase")}
                        children = [x for x in children if x.get("phase")] + [work[n] for n in order]
                    except (ValueError, TypeError, KeyError):
                        return decisions._committed_unverified(identity, {"status": "unavailable"},
                                                               target_id=plan["canvas_id"])
            if index >= len(children):
                return finalize_original_coordination(user_id=user_id,
                    operation_id=identity, db_factory=db_factory)
            child = children[index]
            original = _owned_child(db, plan, child, identity)
            reserved = None
            if original is not None:
                job, payload, receipt = original
                if job.status in _RESULT_SUCCESS_STATUSES and not payload.get("requires_reconciliation"):
                    index += 1
                    continue
                # Admission is durable before initial dispatch. Recover only
                # an original reservation with no evidence of ever starting;
                # the canonical _begin_job CAS still chooses the sole worker.
                if (job.status not in _JOB_ACTIVE_STATUSES
                        or any(payload.get(key) for key in (
                            "dispatch_started", "dispatch_execution_id", "dispatch_owner",
                            "execution_id", "resume_claim", "requires_reconciliation"))):
                    return read_original_coordination(db, user_id=user_id, operation_id=identity)
                reserved = {"job_id": job.id, "prior_status": payload.get("prior_status")}
            current = read_original_coordination(db, user_id=user_id, operation_id=identity)
            if current.get("status") != "verified":
                return current
            report = current["data"]
            if (report["status"] in ("failed", "partial", "cancelled", "waiting", "uncertain")
                    or (report["status"] == "running" and reserved is None)):
                return current
            if not child.get("execution_id"):
                return decisions._committed_unverified(identity, {"status": "unavailable"},
                                                       target_id=plan["canvas_id"])
            prior = [x for x in report["agent_results"][:index] if x["status"] in _RESULT_SUCCESS_STATUSES]
            proof_items = list(prior)
            if plan.get("execution_mode") == "governed_dynamic":
                if child.get("phase") == "descriptor":
                    prior = []
                elif child.get("phase") == "topology":
                    prior = [x for x in report.get("planning_results", []) if x.get("phase") == "descriptor"]
                    if (len(prior) != len(plan["agent_ids"])
                            or any(x["status"] not in _RESULT_SUCCESS_STATUSES for x in prior)):
                        return current
                elif len(plan["agent_ids"]) > 1:
                    if topology_value is None:
                        return current
                    needed = topology_value["adjacency"][child["agent_id"]]
                    prior = [x for x in report["agent_results"] if x["agent_id"] in needed]
                    if (len(prior) != len(needed)
                            or any(x["status"] not in _RESULT_SUCCESS_STATUSES for x in prior)):
                        return current
                else:
                    prior = []
                proof_items = list(prior) + ([topology_result] if topology_result is not None
                                            and not child.get("phase") else [])
            # GenericAgent's actual prompt consumes task_input, not arbitrary
            # context keys. Preserve the opaque task and complete attributed
            # prior work as explicit JSON data in that canonical input.
            input_material = {"task": plan["task"], "canvas": plan["canvas_context"],
                "prior_specialist_outputs": [{"agent_id": item["agent_id"],
                    "output": item["output"]} for item in prior]}
            if plan.get("execution_mode") == "governed_dynamic":
                input_material["coordination_roster"] = list(plan["agent_ids"])
                if topology_value is not None and not child.get("phase"):
                    input_material["dependency_topology"] = topology_value
            parameters = {"task_input": json.dumps(input_material, ensure_ascii=False,
                sort_keys=True, allow_nan=False), "coordination": {
                "operation_id": identity, "canvas_id": plan["canvas_id"]}}
            def guard(session, authority, agent):
                from core.canvas_correction_followthrough import _exact_claim
                from services.canvas_context_service import _attachment_physical_row
                from core.models import AgentJob, AgentExecution, AuditLog
                from api.agent_routes import _durable_public_result
                if session.get(AgentExecution, child["execution_id"], populate_existing=True) is not None:
                    raise ValueError("Original execution identity already exists")
                binding = canvas_run_guard(plan["canvas_id"], plan["agent_ids"])(session, authority, agent)
                if binding != plan["binding"]:
                    raise CanvasAuthorityError("Original coordination basis changed", status_code=409,
                                               code="STALE_SOURCE")
                # Bind the original intent and prerequisite outputs inside the
                # SAME transaction as canonical child admission. A stale read
                # outside this transaction is never a dispatch grant.
                record_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "canvas-coordination:" + identity))
                snapshots = [(model, key, _attachment_physical_row(session, model, key))
                    for model, key in ((TaskOperationRecord, record_id), (AuditLog, identity))]
                current_plan, _ = _load_original(session, user_id=user_id, operation_id=identity)
                if decisions._state_digest(current_plan) != decisions._state_digest(plan):
                    raise ValueError("Original coordination intent changed")
                parent = session.get(TaskOperationRecord, record_id, populate_existing=True)
                if parent is None or parent.status != "claimed":
                    raise ValueError("Original coordination is already terminal")
                for item in proof_items:
                    snapshots.extend((model, key, _attachment_physical_row(session, model, key))
                        for model, key in ((AgentJob, item["job_id"]), (AgentExecution, item["execution_id"])))
                    original_child = next(x for x in plan["children"] if x["agent_id"] == item["agent_id"]
                                          and x["execution_id"] == item["execution_id"])
                    original_job = _owned_child(session, plan, original_child, identity)
                    if (original_job is None or original_job[0].status not in _RESULT_SUCCESS_STATUSES
                            or original_job[0].id != item["job_id"]
                            or original_job[1].get("execution_id") != item["execution_id"]):
                        raise ValueError("Prerequisite child changed")
                    output = _durable_public_result(session.get_bind(), item["execution_id"],
                        agent_id=item["agent_id"],
                        namespace=_child_namespace(session, plan, original_child, *original_job))
                    if output is None or output.get("output") != item["output"] or output.get("output_complete") is False:
                        raise ValueError("Prerequisite output changed")
                for model, key, snapshot in snapshots:
                    _exact_claim(session, model, key, snapshot)
                bound = {**binding, "coordination_operation_id": identity,
                         "coordination_plan_digest": decisions._state_digest(plan),
                         "coordination_execution_id": child["execution_id"]}
                if child.get("phase") is not None:
                    from core.coordination_planning import coordination_phase_for_child
                    bound["coordination_phase"] = child["phase"]
                    coordination_phase_for_child(child, bound)
                return bound
            bind = db.get_bind()
            if reserved is not None:
                if not _admitted_parameters_match(bind, job_id=reserved["job_id"], parameters=parameters):
                    return read_original_coordination(db, user_id=user_id, operation_id=identity)
                data = reserved
            else:
                admitted = decisions.admit_agent_run(db, actor=SimpleNamespace(id=str(user_id)),
                    agent_id=child["agent_id"], parameters=parameters,
                    operation_id=child["operation_id"], resource_guard=guard)
                if admitted.get("status") != "verified":
                    return read_original_coordination(db, user_id=user_id, operation_id=identity)
                data = admitted["data"]
        await _dispatch_admitted_run(child["agent_id"], parameters, data["job_id"],
                                    data["prior_status"], bind, actor_id=str(user_id))
        index += 1


def _final_id(identity):
    return decisions._operation_id("canvas-coordinate-final", str(
        uuid.uuid5(uuid.NAMESPACE_URL, "coordination-outcome:" + identity)))


async def continue_after_information_wait(*, bind, actor_id, agent_id, job_id, execution_id):
    """Join an existing resumer to its server-bound original coordination.

    Ordinary jobs have no such binding and keep their existing response. No
    request-supplied parent identity, replacement actor or new runner is used.
    """
    from sqlalchemy.orm import Session
    from core.models import AgentJob
    with Session(bind=bind) as db:
        job = db.get(AgentJob, job_id, populate_existing=True)
        if job is None:
            return None
        try:
            payload = json.loads(job.result_summary or "{}")
        except (TypeError, ValueError):
            return None
        binding = payload.get("resource_binding") if isinstance(payload, dict) else None
        if not isinstance(binding, dict) or not binding.get("coordination_operation_id"):
            return None
        identity = binding["coordination_operation_id"]
        try:
            plan, actor = _load_original(db, user_id=actor_id, operation_id=identity)
            # One agent can own descriptor, topology and business executions.
            # Its id alone selects the first planning child, not this resumer.
            child = next(x for x in plan["children"]
                         if x["agent_id"] == str(agent_id)
                         and x.get("execution_id") == str(execution_id))
            original = _owned_child(db, plan, child, identity)
            if (str(plan["actor_id"]) != str(actor_id) or original is None
                    or str(original[0].id) != str(job_id)
                    or str(original[1].get("execution_id") or "") != str(execution_id)
                    or str(original[1].get("dispatch_execution_id") or "") != str(execution_id)):
                raise ValueError("Resumed child is not the original coordination owner")
        except Exception as exc:
            logger.warning("Coordination continuation refused: error_class=%s", type(exc).__name__)
            return decisions._committed_unverified(identity, {"status": "unavailable"}, target_id="")
    # The canonical wait/answer owner already resumed the SAME execution. The
    # controller now reads it, skips completed work and admits only its next
    # original child under the existing authority/material transaction.
    return await execute_original_sequential(user_id=actor_id, operation_id=identity,
                                            db_factory=lambda: Session(bind=bind))


def _final_material(db, record_id):
    row = db.get(TaskOperationRecord, record_id, populate_existing=True)
    if row is None or not isinstance(row.result_json, dict):
        return None
    material = {"intent": _material(db, record_id), "status": row.status,
            "outcome": row.result_json.get("outcome"),
            "child_state": row.result_json.get("child_state")}
    if row.result_json.get("plan", {}).get("strategy_record"):
        material["strategy_state"] = row.result_json.get("strategy_state")
    return material


def _final_request(plan, identity):
    return decisions._request_digest(FINAL_ACTION, plan["canvas_id"], {
        "parent_operation_id": identity, "plan_digest": decisions._state_digest(plan)})


def read_original_coordination(db, *, user_id, operation_id):
    """Certify terminal work only against its original sealed outcome.

    Reading never finalizes a missing receipt or replaces a changed result.
    """
    from core.models import AuditLog
    identity = decisions._operation_id("canvas-coordinate", operation_id)
    current = _read_current_coordination(db, user_id=user_id, operation_id=identity)
    if current.get("status") != "verified":
        return current
    try:
        with decisions._fresh_session(db) as fresh:
            plan, actor = _load_original(fresh, user_id=user_id, operation_id=identity)
            record_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "canvas-coordination:" + identity))
            row = fresh.get(AuditLog, _final_id(identity), populate_existing=True)
            material = _final_material(fresh, record_id)
            if row is None:
                if material["status"] != "claimed" or material["outcome"] is not None:
                    raise ValueError("Original finalization receipt unavailable")
                if current["data"]["status"] in TERMINAL_STATUSES:
                    report = {**current["data"], "status": "pending_finalization", "success": False,
                              "requires_reconciliation": True, "do_not_repeat": True}
                    return {**current, "data": report}
                return current
            expected = decisions._expected_from_metadata(json.loads(row.metadata_json or "{}"),
                                                          operation_id=_final_id(identity))
            if (expected["action"] != FINAL_ACTION or expected["actor_id"] != str(user_id)
                    or expected["target_id"] != plan["canvas_id"]
                    or expected["resource"] != "canvas_coordination_result:" + record_id
                    or expected["request_digest"] != _final_request(plan, identity)
                    or expected["extra"].get("parent_operation_id") != identity
                    or expected["extra"].get("record_id") != record_id
                    or not decisions._feedback_authority_matches(expected, actor)
                    or decisions._verify_audit(fresh, expected).get("status") != "verified"
                    or decisions._state_digest(material) != expected["result_digest"]
                    or material["status"] != expected["result_status"]
                    or decisions._state_digest(_child_states(fresh, plan, identity))
                        != decisions._state_digest(material["child_state"])
                    or decisions._state_digest(current["data"])
                        != decisions._state_digest(material["outcome"])):
                raise ValueError("Original coordination result changed")
            if plan.get("strategy_record"):
                from core.coordinated_strategy_service import strategy_state
                if decisions._state_digest(strategy_state(fresh, plan)) != decisions._state_digest(material["strategy_state"]):
                    raise ValueError("Original strategy result changed")
            # Neither a cached SQL row nor a preceding capture certifies a
            # peer change committed during readback.
            latest = _read_current_coordination(db, user_id=user_id, operation_id=identity)
            if (latest.get("status") != "verified"
                    or decisions._state_digest(latest["data"]) != decisions._state_digest(current["data"])
                    or decisions._verify_audit(fresh, expected).get("status") != "verified"):
                raise ValueError("Coordination result changed during verification")
            if plan.get("strategy_record"):
                if decisions._state_digest(strategy_state(fresh, plan)) != decisions._state_digest(material["strategy_state"]):
                    raise ValueError("Original strategy changed during the final readback fence")
            return {**current, "verification": {**current["verification"],
                    "completion_audit_id": expected["operation_id"]}}
    except Exception:
        return decisions._committed_unverified(identity, {"status": "unavailable"}, target_id="")


def finalize_original_coordination(*, user_id, operation_id, db_factory):
    """First-writer finalization in the existing ledger/audit transaction.

    This operation never dispatches a child. An uncertain finalization cannot
    become permission to regenerate already completed specialist work.
    """
    from core.models import AuditLog, AgentJob, AgentExecution, AgentRegistry
    from core.canvas_correction_followthrough import _exact_claim
    from services.canvas_context_service import _attachment_physical_row
    identity = decisions._operation_id("canvas-coordinate", operation_id)
    with db_factory() as db:
        try:
            plan, actor = _load_original(db, user_id=user_id, operation_id=identity)
            if db.get(AuditLog, _final_id(identity)) is not None:
                return read_original_coordination(db, user_id=user_id, operation_id=identity)
            if any(not child.get("execution_id") for child in plan["children"]):
                raise ValueError("Legacy original has no frozen dispatch identities")
            record_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "canvas-coordination:" + identity))
            snapshots = [(model, key, _attachment_physical_row(db, model, key))
                for model, key in ((TaskOperationRecord, record_id), (AuditLog, identity))]
            for child in plan["children"]:
                original = _owned_child(db, plan, child, identity)
                if original is None:
                    continue
                job, payload, receipt = original
                snapshots.extend((model, key, _attachment_physical_row(db, model, key))
                    for model, key in ((AgentJob, job.id), (AuditLog, receipt["operation_id"])))
                if payload.get("execution_id"):
                    snapshots.append((AgentExecution, payload["execution_id"],
                        _attachment_physical_row(db, AgentExecution, payload["execution_id"])))
            if plan.get("strategy_record"):
                from core.models import CoordinatedStrategy, AgentCanvasPresence
                snapshots.append((CoordinatedStrategy, plan["strategy_record"]["id"],
                    _attachment_physical_row(db, CoordinatedStrategy, plan["strategy_record"]["id"])))
                for presence_id in plan["strategy_record"]["presence_ids"]:
                    snapshots.append((AgentCanvasPresence, presence_id,
                        _attachment_physical_row(db, AgentCanvasPresence, presence_id)))
            current = _read_current_coordination(db, user_id=user_id, operation_id=identity)
            if current.get("status") != "verified" or current["data"]["status"] not in TERMINAL_STATUSES:
                return read_original_coordination(db, user_id=user_id, operation_id=identity)
            binding = canvas_run_guard(plan["canvas_id"], plan["agent_ids"])(db, actor,
                db.get(AgentRegistry, plan["agent_ids"][0]))
            if binding != plan["binding"] or not decisions._claim_actor(db, actor):
                raise ValueError("Finalization authority or source changed")
            check = _read_current_coordination(db, user_id=user_id, operation_id=identity)
            if (check.get("status") != "verified"
                    or decisions._state_digest(check["data"]) != decisions._state_digest(current["data"])):
                raise ValueError("Finalization material changed")
            for model, key, snapshot in snapshots:
                _exact_claim(db, model, key, snapshot)
            locked = _read_current_coordination(db, user_id=user_id, operation_id=identity)
            if (locked.get("status") != "verified"
                    or decisions._state_digest(locked["data"]) != decisions._state_digest(current["data"])):
                raise ValueError("Finalization changed before the original parent claim")
            record = db.get(TaskOperationRecord, record_id, populate_existing=True)
            if record.status != "claimed":
                raise ValueError("Original outcome already has a winner")
            before = _final_material(db, record_id)
            if plan.get("strategy_record"):
                from core.coordinated_strategy_service import prepare_actual_contributions
                prepare_actual_contributions(db, plan, current["data"], identity)
            record.status = current["data"]["status"]
            record.result_json = {**record.result_json, "outcome": copy.deepcopy(current["data"]),
                                  "child_state": _child_states(db, plan, identity)}
            db.flush()
            if plan.get("strategy_record"):
                from core.coordinated_strategy_service import strategy_state
                record.result_json = {**record.result_json, "strategy_state": strategy_state(db, plan)}
                db.flush()
            parent = db.get(AuditLog, identity)
            original = decisions._expected_from_metadata(json.loads(parent.metadata_json), operation_id=identity)
            expected = {**original, "operation_id": _final_id(identity), "action": FINAL_ACTION,
                "event_type": AuditEventType.UPDATE.value, "prior_status": "claimed",
                "result_status": record.status, "prior_digest": decisions._state_digest(before),
                "result_digest": decisions._state_digest(_final_material(db, record_id)),
                "request_digest": _final_request(plan, identity),
                "resource": "canvas_coordination_result:" + record_id,
                "extra": {**original["extra"], "parent_operation_id": identity}}
            verified = lambda: read_original_coordination(db, user_id=user_id, operation_id=identity).get("status") == "verified"
            outcome = decisions._commit_and_verify(db, expected=expected,
                audit_row=decisions._audit_row(expected=expected, actor=actor),
                target_check=verified, success_data={"coordination_id": record_id}, authority=actor,
                replay_check=lambda expected: verified(),
                authority_check=lambda expected: decisions._feedback_authority_matches(expected, actor),
                resource_check=lambda metadata: metadata.get("resource") == expected["resource"])
            if outcome.get("status") in ("verified", "already_applied"):
                return read_original_coordination(db, user_id=user_id, operation_id=identity)
            if outcome.get("status") == "effect_unknown":
                return decisions._effect_unknown(identity, plan["canvas_id"])
            return decisions._committed_unverified(identity, {"status": "unavailable"},
                                                   target_id=plan["canvas_id"])
        except Exception as exc:
            db.rollback()
            logger.warning("Coordination finalization unavailable: error_class=%s", type(exc).__name__)
            return decisions._committed_unverified(identity, {"status": "unavailable"}, target_id="")


def _child_states(db, plan, identity):
    """Private keyed commitments to outcome-bearing rows; never public payloads."""
    from core.models import AgentJob, AgentExecution, AuditLog
    from services.canvas_context_service import _attachment_physical_row
    states = []
    for child in plan["children"]:
        original = _owned_child(db, plan, child, identity)
        if original is None:
            material = None
        else:
            job, payload, receipt = original
            job_row = _attachment_physical_row(db, AgentJob, job.id)
            execution = (_attachment_physical_row(db, AgentExecution, payload["execution_id"])
                         if payload.get("execution_id") else None)
            material = {"job": {key: job_row[key] for key in
                ("id", "agent_id", "tenant_id", "status", "result_summary")},
                "execution": None if execution is None else {key: execution[key] for key in
                    ("id", "agent_id", "tenant_id", "workspace_id", "status",
                     "output_summary", "metadata_json", "error_message")},
                "receipt": _attachment_physical_row(db, AuditLog, receipt["operation_id"])}
        states.append({"agent_id": child["agent_id"], "operation_id": child["operation_id"],
                       "commitment": decisions._state_digest(material)})
    return states
