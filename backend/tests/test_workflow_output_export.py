"""Workflow execution result export tests (scratch SQL/public routes)."""
from __future__ import annotations

import hashlib
import json

import pytest

from tests.test_generated_workflow_handoff import (
    AGENT_AUTO,
    _deploy,
    _draft_readonly,
    _generate,
    _run_fresh_child,
    harness,
)


def _completed_run(harness):
    harness.drafts["draft"] = _draft_readonly()
    generated = _generate(harness, agent_id=AGENT_AUTO)
    workflow_id = generated["workflow_id"]
    digest = generated["definition_digest"]
    deployed = _deploy(harness, workflow_id, digest, agent_id=AGENT_AUTO)
    assert deployed.status_code == 200, deployed.text
    run = harness.client.post(
        f"/api/v1/workflows/workflows/{workflow_id}/execute", json={})
    assert run.status_code == 200, run.text
    assert run.json()["status"] == "completed"
    return workflow_id, digest, run.json()["execution_id"]


def _export(harness, execution_id):
    return harness.client.get(
        f"/api/v1/workflows/workflows/executions/{execution_id}/export")


def test_export_completed_results_is_deterministic_and_scoped(harness):
    workflow_id, _digest, execution_id = _completed_run(harness)
    first = _export(harness, execution_id)
    assert first.status_code == 200, first.text
    assert first.headers["content-type"].startswith("application/json")
    disposition = first.headers["content-disposition"]
    assert disposition.startswith("attachment; filename=")
    assert disposition.endswith('.json"')
    assert "/" not in disposition and "\\" not in disposition
    expected_hash = hashlib.sha256(first.content).hexdigest()
    assert first.headers["etag"] == f'"sha256:{expected_hash}"'
    assert first.headers["cache-control"] == "no-store"

    document = json.loads(first.content.decode("utf-8"))
    assert document["schema"] == "atom.workflow.execution-result.v1"
    assert document["execution"]["execution_id"] == execution_id
    assert document["execution"]["workflow_id"] == workflow_id
    assert document["workflow"]["workflow_id"] == workflow_id
    assert document["execution"]["status"] == "completed"
    assert document["results"]["lookup"]["status"] == "completed"
    assert isinstance(document["results"]["lookup"]["matches"], list)
    assert all(step["status"] == "completed" for step in document["steps"])
    assert document["provenance"]["source"] == "durable_workflow_execution"
    assert document["provenance"]["execution_id"] == execution_id
    body_text = first.content.decode("utf-8")
    assert "/private/" not in body_text
    assert "context" not in document
    assert "authorization" not in body_text.lower()

    second = _export(harness, execution_id)
    assert second.status_code == 200
    assert second.content == first.content
    assert hashlib.sha256(second.content).hexdigest() == expected_hash

    harness.holder["user"] = harness.user_b
    assert _export(harness, execution_id).status_code == 404


@pytest.mark.parametrize("state", ["running", "failed", "cancelled"])
def test_export_refuses_non_completed_status(harness, state):
    _workflow_id, _digest, execution_id = _completed_run(harness)
    db = harness.Session()
    try:
        from core.models import WorkflowExecution

        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        row.status = state
        db.commit()
    finally:
        db.close()
    response = _export(harness, execution_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "execution_not_completed"


def test_export_refuses_error_missing_output_partial_and_failed_step(harness):
    _workflow_id, _digest, execution_id = _completed_run(harness)
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        original_outputs = row.outputs
        original_context = row.context

        row.error = "boom"
        db.commit()
        refused = _export(harness, execution_id)
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"] == "execution_has_error"

        row.error = None
        row.outputs = "{}"
        db.commit()
        refused = _export(harness, execution_id)
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"] == "execution_has_no_output"

        row.outputs = original_outputs
        context = json.loads(original_context)
        for entry in context.get("execution_history") or []:
            if entry.get("step_id") == "lookup":
                entry["status"] = "waiting_approval"
        row.context = json.dumps(context)
        db.commit()
        refused = _export(harness, execution_id)
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"] == "execution_not_completed"

        row.context = original_context
        outputs = json.loads(original_outputs)
        outputs["lookup"]["status"] = "failed"
        row.outputs = json.dumps(outputs)
        db.commit()
        refused = _export(harness, execution_id)
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"] in {
            "execution_not_completed", "execution_output_contradictory"}
    finally:
        db.close()


def test_export_is_read_only_no_execution_or_scheduler_effect(harness):
    _workflow_id, _digest, execution_id = _completed_run(harness)
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        before = db.query(WorkflowExecution).count()
    finally:
        db.close()
    assert _export(harness, execution_id).status_code == 200
    assert _export(harness, execution_id).status_code == 200
    db = harness.Session()
    try:
        assert db.query(WorkflowExecution).count() == before
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        assert row.status == "completed"
    finally:
        db.close()
    assert harness.recorder.calls == []


def test_export_fresh_process_bytes_and_hash_match(harness):
    workflow_id, digest, execution_id = _completed_run(harness)
    parent = _export(harness, execution_id)
    assert parent.status_code == 200, parent.text
    parent_hash = hashlib.sha256(parent.content).hexdigest()

    row = next(item for item in _catalog_rows(harness)
               if item["id"] == workflow_id)
    operation_id = row["deployment"]["operation_id"]
    owner_id = row["deployment"]["owner_user_id"]

    first = _run_fresh_child(
        harness, "export", workflow_id=workflow_id, digest=digest,
        execution_id=execution_id, operation_id=operation_id,
        owner_id=owner_id)
    print("FRESH_EXPORT_FIRST:" + json.dumps(first, sort_keys=True))
    assert first["export_sha256"] == parent_hash
    assert first["export_bytes"] == len(parent.content)
    assert first["export_schema"] == "atom.workflow.execution-result.v1"
    assert first["export_execution_id"] == execution_id
    assert first["export_workflow_id"] == workflow_id
    assert "/" not in (first["export_filename"] or "")
    assert "\\" not in (first["export_filename"] or "")

    second = _run_fresh_child(
        harness, "export", workflow_id=workflow_id, digest=digest,
        execution_id=execution_id, operation_id=operation_id,
        owner_id=owner_id)
    print("FRESH_EXPORT_SECOND:" + json.dumps(second, sort_keys=True))
    assert second["export_sha256"] == parent_hash
    assert harness.recorder.calls == []


@pytest.mark.parametrize("state", ["completed", "partial"])
def test_export_event_receipt_fresh_process_is_byte_identical(harness, state):
    event_id, workflow_id, _snapshot, trigger_id, _history = _event_receipt_run(
        harness)
    if state == "partial":
        from datetime import datetime

        from core.models import WorkflowExecution

        db = harness.Session()
        try:
            row = db.query(WorkflowExecution).filter(
                WorkflowExecution.execution_id == event_id).one()
            steps = json.loads(row.steps)
            row.steps = json.dumps({trigger_id: steps[trigger_id]})
            row.status = "PARTIAL"
            row.error = None
            row.completed_at = datetime.utcnow()
            db.commit()
        finally:
            db.close()

    parent = _export(harness, event_id)
    assert parent.status_code == 200, parent.text
    parent_hash = hashlib.sha256(parent.content).hexdigest()

    row = next(item for item in _catalog_rows(harness)
               if item["id"] == workflow_id)
    deployment = row["deployment"]
    fresh = _run_fresh_child(
        harness, "export", workflow_id=workflow_id,
        digest=deployment["definition_digest"], execution_id=event_id,
        operation_id=deployment["operation_id"],
        owner_id=deployment["owner_user_id"])
    assert fresh["export_sha256"] == parent_hash
    assert fresh["export_bytes"] == len(parent.content)
    assert fresh["export_schema"] == "atom.workflow.event-run-receipt.v1"
    assert fresh["export_execution_id"] == event_id
    assert fresh["export_workflow_id"] == workflow_id


def _catalog_rows(harness):
    return json.loads(harness.catalog.read_text())


def test_export_refuses_revoked_actor_on_fresh_read(harness):
    _workflow_id, _digest, execution_id = _completed_run(harness)
    db = harness.Session()
    try:
        from core.models import User

        actor = db.query(User).filter(User.id == harness.user_a.id).one()
        actor.is_active = False
        actor.status = "disabled"
        db.commit()
    finally:
        db.close()
    response = _export(harness, execution_id)
    assert response.status_code == 404, response.text


def test_export_refuses_sensitive_fields_instead_of_rewriting(harness):
    _workflow_id, _digest, execution_id = _completed_run(harness)
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        outputs = json.loads(row.outputs)
        outputs["lookup"]["api_key"] = "sk-this-should-never-export"
        row.outputs = json.dumps(outputs)
        db.commit()
    finally:
        db.close()
    response = _export(harness, execution_id)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "execution_output_sensitive"
    assert any("api_key" in field for field in detail["fields"])


def test_export_rejects_malformed_identity_and_unknown_material(harness):
    _workflow_id, _digest, execution_id = _completed_run(harness)
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        original_context = row.context
        original_outputs = row.outputs

        context = json.loads(original_context)
        context["execution_history"] = [None]
        row.context = json.dumps(context)
        db.commit()
        assert _export(harness, execution_id).status_code == 409

        context = json.loads(original_context)
        context["execution_history"] = [{"status": "completed"}]
        row.context = json.dumps(context)
        db.commit()
        assert _export(harness, execution_id).status_code == 409

        context = json.loads(original_context)
        context["execution_history"] = list(
            context.get("execution_history") or []) + [{
                "step_id": "unknown-step", "status": "completed"}]
        row.context = json.dumps(context)
        row.outputs = original_outputs
        db.commit()
        response = _export(harness, execution_id)
        assert response.status_code == 409
        assert response.json()["detail"]["error"] == (
            "execution_history_unknown_step")

        row.context = original_context
        outputs = json.loads(original_outputs)
        outputs["unknown-step"] = {"status": "completed"}
        row.outputs = json.dumps(outputs)
        db.commit()
        response = _export(harness, execution_id)
        assert response.status_code == 409
        assert response.json()["detail"]["error"] == (
            "execution_output_unknown_step")
    finally:
        db.close()


def _context_of(harness, execution_id):
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        return json.loads(row.context), row
    finally:
        db.close()


def test_export_binds_executed_definition_digest_to_authoritative_revision(
        harness):
    workflow_id, original_digest, execution_id = _completed_run(harness)
    from core.models import Workflow, WorkflowExecution

    context, _row = _context_of(harness, execution_id)
    assert context["variables"]["_workflow_definition_digest"] == original_digest
    assert context["variables"]["_workflow_definition_id"] == workflow_id

    positive = _export(harness, execution_id)
    assert positive.status_code == 200, positive.text
    document = json.loads(positive.content.decode("utf-8"))
    assert document["provenance"]["definition_digest"] == original_digest
    assert document["provenance"]["executed_definition_digest"] == original_digest
    assert document["provenance"]["executed_definition_id"] == workflow_id
    assert document["provenance"]["definition_binding"] == (
        "executed-context-vs-authoritative-configuration")

    # Failure-first: a revised authoritative digest must not be relabelled as
    # the revision that actually executed.
    db = harness.Session()
    try:
        definition = db.query(Workflow).filter(Workflow.id == workflow_id).one()
        configuration = dict(definition.configuration)
        configuration["definition_digest"] = "different-authoritative-revision"
        definition.configuration = configuration
        db.commit()
    finally:
        db.close()
    mismatch = _export(harness, execution_id)
    assert mismatch.status_code == 409, mismatch.text
    assert mismatch.json()["detail"]["error"] == (
        "execution_definition_binding_mismatch")


def _event_receipt_run(harness, *, root_status="COMPLETED",
                       provider_result=None, provider_results=None,
                       extra_connector_steps=(), extra_steps=None):
    """Turn one completed durable run into an actual frozen ``evt_`` row."""
    workflow_id, _digest, execution_id = _completed_run(harness)
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        raw_steps = row.steps
        source_steps = (
            json.loads(raw_steps) if isinstance(raw_steps, str)
            else raw_steps or {})
        step_ids = [str(step_id) for step_id in source_steps]
        if not step_ids:
            context = json.loads(row.context)
            history = context.get("execution_history") or []
            step_ids = list(dict.fromkeys(
                str(entry["step_id"]) for entry in history
                if isinstance(entry, dict) and entry.get("step_id")))
        for step_id in extra_connector_steps:
            step_id = str(step_id)
            if step_id not in step_ids:
                step_ids.append(step_id)

        trigger_id = "event-trigger"
        while trigger_id in step_ids:
            trigger_id += "-root"

        action_config = {
            step_id: {
                "service": f"service-{step_id}",
                "action": f"action-{step_id}",
            }
            for step_id in step_ids
        }
        snapshot = {
            "id": workflow_id,
            "name": "Event rule",
            "description": "",
            "version": "1",
            "nodes": [{
                "id": trigger_id,
                "type": "trigger",
                "title": "Event trigger",
                "description": "",
                "position": {"x": 0.0, "y": 0.0},
                "config": {"event_subscription": {
                    "id": trigger_id,
                    "connection_id": "connection-1",
                    "source": "provider",
                    "event_type": "record.completed",
                    "enabled": True,
                }},
                "connections": list(step_ids),
            }] + [{
                "id": step_id,
                "type": "action",
                "title": step_id,
                "description": "",
                "position": {"x": 0.0, "y": 0.0},
                "config": dict(action_config[step_id]),
                "connections": [],
            } for step_id in step_ids],
            "connections": [{
                "id": f"{trigger_id}->{step_id}",
                "source": trigger_id,
                "target": step_id,
            } for step_id in step_ids],
            "triggers": ["event"],
        }

        owner_id = str(row.owner_id or row.user_id or harness.user_a.id)
        tenant_id = str(
            getattr(row, "tenant_id", None)
            or getattr(harness.user_a, "tenant_id", None)
            or "default")
        workspace_id = str(
            getattr(row, "workspace_id", None)
            or getattr(harness.user_a, "workspace_id", None)
            or "default")

        event_execution_id = "evt_" + hashlib.sha256(
            f"{workflow_id}|{trigger_id}".encode("utf-8")).hexdigest()
        admission = {
            "event_id": event_execution_id,
            "execution_id": event_execution_id,
            "tenant_id": tenant_id,
            "workspace_id": workspace_id,
            "owner_id": owner_id,
            "workflow_id": workflow_id,
            "subscription_id": trigger_id,
            "connection_id": "connection-1",
            "source": "provider",
            "event_type": "record.completed",
            "provider_event_id": "provider-event-1",
            "payload_digest": "sha256:" + ("0" * 64),
            "workflow_snapshot": snapshot,
        }

        fallback_result = dict(provider_result or {})
        results_by_step = provider_results or {}
        steps = {
            trigger_id: {
                "status": root_status,
                "output": {
                    "status": "success",
                    "result": {"event_id": event_execution_id},
                    "execution_method": "durable_event_admission",
                },
            },
        }
        for step_id in step_ids:
            config = action_config[step_id]
            result = dict(results_by_step.get(step_id, fallback_result))
            result.setdefault("payload", {
                "provider_accepted": False,
                "effect_uncertain": True,
                "secret": "nested-never-export",
            })
            steps[step_id] = {
                "status": "COMPLETED",
                "output": {
                    "status": "success",
                    "service": config["service"],
                    "action": config["action"],
                    "execution_method": "service_registry",
                    "result": result,
                },
            }
        steps.update(extra_steps or {})

        row.execution_id = event_execution_id
        row.context = json.dumps({
            "_atom_event_admission": admission,
            "_atom_event_claim": {
                "event_id": event_execution_id,
                "execution_id": event_execution_id,
            },
        })
        row.input_data = json.dumps({
            "event": {
                "tenant_id": tenant_id,
                "workspace_id": workspace_id,
                "owner_id": owner_id,
                "connection_id": "connection-1",
                "source": "provider",
                "event_type": "record.completed",
                "provider_event_id": "provider-event-1",
                "payload": {"record": "safe"},
            },
            "_atom_execution_scope": {
                "user_id": owner_id,
                "tenant_id": tenant_id,
                "workspace_id": workspace_id,
            },
        })
        row.steps = json.dumps(steps)
        row.outputs = "{}"
        row.status = "completed"
        row.error = None
        db.commit()
        return event_execution_id, workflow_id, snapshot, trigger_id, steps
    finally:
        db.close()


def _mutate_event_admission(harness, execution_id, mutate):
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        context = json.loads(row.context)
        mutate(context["_atom_event_admission"])
        row.context = json.dumps(context)
        db.commit()
    finally:
        db.close()


def _mutate_event_steps(harness, execution_id, mutate):
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        steps = json.loads(row.steps)
        mutate(steps)
        row.steps = json.dumps(steps)
        db.commit()
    finally:
        db.close()


def test_export_event_run_receipt_is_bounded_and_deterministic(harness):
    event_id, workflow_id, snapshot, trigger_id, history = _event_receipt_run(
        harness,
        provider_result={
            "provider_accepted": True, "raw": {"secret": "never-export"}},
        extra_connector_steps=["connector-check"],
    )
    first = _export(harness, event_id)
    assert first.status_code == 200, first.text
    assert first.headers["content-type"].startswith("application/json")
    assert first.headers["content-disposition"].startswith(
        "attachment; filename=")
    assert first.headers["cache-control"] == "no-store"
    expected_hash = hashlib.sha256(first.content).hexdigest()
    assert first.headers["etag"] == f'"sha256:{expected_hash}"'

    document = json.loads(first.content.decode("utf-8"))
    assert document["schema"] == "atom.workflow.event-run-receipt.v1"
    assert document["execution"]["execution_id"] == event_id
    assert document["execution"]["workflow_id"] == workflow_id
    assert document["execution"]["status"] == "completed"
    assert document["workflow"]["workflow_id"] == workflow_id
    from core.workflow_endpoints import _workflow_revision

    assert document["workflow"]["snapshot_digest"] == _workflow_revision(
        snapshot)
    assert document["triggered_root"] == trigger_id
    assert document["steps"][0] == {
        "step_id": trigger_id, "status": "completed"}
    assert {step["step_id"] for step in document["steps"]} == set(history)
    assert all(
        set(step) == {"step_id", "status"} for step in document["steps"])
    connector_step_ids = [
        step_id for step_id in history if step_id != trigger_id]
    assert document["provider_outcomes"] == {
        step_id: {"provider_accepted": True}
        for step_id in connector_step_ids}

    body_text = first.content.decode("utf-8")
    for forbidden in (
            "workflow_snapshot", "event_subscription", "payload", "outputs",
            "secret", "connection-1"):
        assert forbidden not in body_text

    second = _export(harness, event_id)
    assert second.status_code == 200
    assert second.content == first.content

    harness.holder["user"] = harness.user_b
    assert _export(harness, event_id).status_code == 404


def test_export_event_receipt_retains_outcomes_per_connector_step(harness):
    first_step = "connector-primary"
    second_step = "connector-secondary"
    event_id, _workflow_id, _snapshot, _trigger_id, _history = (
        _event_receipt_run(
            harness,
            extra_connector_steps=[first_step, second_step],
            provider_results={
                first_step: {
                    "provider_accepted": True,
                    "effect_uncertain": False,
                    "payload": {
                        "provider_accepted": False,
                        "effect_uncertain": True,
                    },
                },
                second_step: {
                    "provider_accepted": False,
                    "effect_uncertain": True,
                    "input": {
                        "provider_accepted": True,
                        "effect_uncertain": False,
                    },
                },
            },
        ))

    response = _export(harness, event_id)
    assert response.status_code == 200, response.text
    document = json.loads(response.content.decode("utf-8"))
    assert document["provider_outcomes"] == {
        first_step: {
            "provider_accepted": True,
            "effect_uncertain": False,
        },
        second_step: {
            "provider_accepted": False,
            "effect_uncertain": True,
        },
    }
    body_text = response.content.decode("utf-8")
    assert "payload" not in body_text
    assert "input" not in body_text


@pytest.mark.parametrize(("field", "value"), [
    ("execution_id", "evt_other"),
    ("workflow_id", "other-workflow"),
    ("owner_id", "other-owner"),
    ("tenant_id", "other-tenant"),
    ("workspace_id", "other-workspace"),
])
def test_export_event_receipt_refuses_identity_mismatch(harness, field, value):
    event_id, _workflow_id, _snapshot, _root, _history = _event_receipt_run(
        harness)
    _mutate_event_admission(
        harness, event_id, lambda admission: admission.__setitem__(field, value))
    response = _export(harness, event_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "event_receipt_mismatch"


def test_export_event_receipt_refuses_snapshot_mismatch(harness):
    event_id, _workflow_id, _snapshot, trigger_id, _history = (
        _event_receipt_run(harness))

    def remove_trigger(snapshot):
        snapshot["nodes"] = [
            node for node in snapshot["nodes"] if node.get("id") != trigger_id]

    _mutate_event_admission(
        harness, event_id,
        lambda admission: remove_trigger(admission["workflow_snapshot"]))
    response = _export(harness, event_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "event_snapshot_mismatch"


def test_export_event_receipt_refuses_unknown_step_and_unsuccessful_root(
        harness):
    event_id, _workflow_id, _snapshot, _root, _history = _event_receipt_run(
        harness)
    _mutate_event_admission(
        harness, event_id,
        lambda admission: admission.update({"subscription_id": "not-a-node"}))
    response = _export(harness, event_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "event_snapshot_mismatch"

    failing_id, _workflow_id, _snapshot, trigger_id, _history = (
        _event_receipt_run(harness, root_status="failed"))
    _mutate_event_admission(
        harness, failing_id,
        lambda admission: admission.__setitem__("subscription_id", trigger_id))
    response = _export(harness, failing_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "event_trigger_not_successful"


def test_export_event_receipt_refuses_step_marker_mismatch(harness):
    event_id, _workflow_id, _snapshot, trigger_id, _steps = _event_receipt_run(
        harness)

    def change_marker(steps):
        steps[trigger_id]["output"]["execution_method"] = "compiled"

    _mutate_event_steps(harness, event_id, change_marker)
    response = _export(harness, event_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == (
        "event_trigger_marker_mismatch")


def test_export_event_receipt_allows_admitted_root_only_partial(harness):
    from datetime import datetime

    event_id, _workflow_id, _snapshot, trigger_id, _history = (
        _event_receipt_run(harness))
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == event_id).one()
        steps = json.loads(row.steps)
        row.steps = json.dumps({trigger_id: steps[trigger_id]})
        row.status = "PARTIAL"
        row.error = None
        row.completed_at = datetime.utcnow()
        db.commit()
        assert row.completed_at is not None
    finally:
        db.close()

    response = _export(harness, event_id)
    assert response.status_code == 200, response.text
    document = json.loads(response.content.decode("utf-8"))
    assert document["schema"] == "atom.workflow.event-run-receipt.v1"
    assert document["execution"]["execution_id"] == event_id
    assert document["execution"]["status"] == "partial"
    assert document["execution"]["completed_at"] is not None
    assert document["triggered_root"] == trigger_id
    assert document["steps"] == [
        {"step_id": trigger_id, "status": "completed"}]
    assert "provider_outcomes" not in document


def test_export_event_receipt_refuses_error_bearing_partial(harness):
    event_id, _workflow_id, _snapshot, _trigger_id, _history = (
        _event_receipt_run(harness))
    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == event_id).one()
        row.status = "PARTIAL"
        row.error = "condition evaluation failed"
        db.commit()
    finally:
        db.close()

    response = _export(harness, event_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "execution_has_error"


def test_export_event_receipt_refuses_missing_receipt_and_manual_run_stays_compiled(
        harness):
    manual_workflow_id, _digest, manual_execution_id = _completed_run(harness)
    manual = _export(harness, manual_execution_id)
    assert manual.status_code == 200, manual.text
    assert json.loads(manual.content.decode("utf-8"))["schema"] == (
        "atom.workflow.execution-result.v1")

    event_id, _workflow_id, _snapshot, _root, _history = _event_receipt_run(
        harness)

    def remove_receipt(admission):
        admission.clear()

    from core.models import WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == event_id).one()
        context = json.loads(row.context)
        context.pop("_atom_event_admission", None)
        row.context = json.dumps(context)
        db.commit()
    finally:
        db.close()

    response = _export(harness, event_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "event_receipt_unavailable"


def test_export_refuses_missing_or_contradictory_definition_binding(harness):
    workflow_id, _digest, execution_id = _completed_run(harness)
    from core.models import Workflow, WorkflowExecution

    db = harness.Session()
    try:
        row = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        original_context = row.context
        definition = db.query(Workflow).filter(Workflow.id == workflow_id).one()
        original_config = dict(definition.configuration)

        context = json.loads(original_context)
        context["variables"].pop("_workflow_definition_digest", None)
        row.context = json.dumps(context)
        db.commit()
        missing = _export(harness, execution_id)
        assert missing.status_code == 409
        assert missing.json()["detail"]["error"] == (
            "execution_definition_binding_missing")

        context = json.loads(original_context)
        context["variables"]["_workflow_definition_digest"] = "contradictory"
        row.context = json.dumps(context)
        db.commit()
        contradictory = _export(harness, execution_id)
        assert contradictory.status_code == 409
        assert contradictory.json()["detail"]["error"] == (
            "execution_definition_binding_mismatch")

        context = json.loads(original_context)
        context["variables"]["_workflow_definition_id"] = "other-workflow"
        row.context = json.dumps(context)
        db.commit()
        identity = _export(harness, execution_id)
        assert identity.status_code == 409
        assert identity.json()["detail"]["error"] == (
            "execution_definition_binding_mismatch")

        row.context = original_context
        configuration = dict(original_config)
        configuration.pop("definition_digest", None)
        definition.configuration = configuration
        db.commit()
        no_authority = _export(harness, execution_id)
        assert no_authority.status_code == 409
        assert no_authority.json()["detail"]["error"] == (
            "execution_definition_binding_missing")

        configuration = dict(original_config)
        configuration["steps"] = [
            {**step, "description": "tampered"}
            for step in configuration.get("steps") or []
        ]
        definition.configuration = configuration
        db.commit()
        tampered = _export(harness, execution_id)
        assert tampered.status_code == 409
        assert tampered.json()["detail"]["error"] == (
            "execution_definition_binding_mismatch")
    finally:
        db.close()
