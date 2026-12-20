"""Verify generated event projection against ordinary admission and engine contracts."""
from copy import deepcopy

import pytest

from core.workflow_blueprint_service import project_qualified_classifier_graph
from core.workflow_event_admission import WorkflowEventAdmissionCoordinator
from tests.test_workflow_event_admission import _ReceiptStore, _event

SCOPE = {"tenant_id": "tenant_a", "workspace_id": "workspace_a", "user_id": "owner_a"}
VIEW = {
    "workflow_id": "wf_a", "architecture_name": "Synthetic topic classifier",
    "definition_digest": "a" * 64, "execution_mode": "recurring_automation", "start_step": "trigger",
    "steps": [
        {"step_id": "trigger", "step_type": "trigger", "next_steps": ["classify"],
         "parameters": {"trigger_event": "message.created"}},
        {"step_id": "classify", "step_type": "ai_classify_text", "next_steps": [],
         "parameters": {"service": "ai", "action": "classify_text",
                        "require_qualified_model": True, "categories": ["Billing"]}},
    ],
}
BINDING = {
    "owner_id": "owner_a", "tenant_id": "tenant_a", "workspace_id": "workspace_a",
    "connection_id": "conn_a", "source": "synthetic-mail", "event_type": "message.created",
    "enabled": True, "text_field": "subject", "definition_digest": VIEW["definition_digest"],
}


@pytest.mark.parametrize("override", [
    {"enabled": "true"}, {"tenant_id": "wrong"}, {"definition_digest": "b" * 64},
    {"source": ""}, {"event_type": "different"}, {"text_field": "root.other_field"},
])
def test_projection_refuses_incompatible_bindings(override):
    with pytest.raises(ValueError):
        project_qualified_classifier_graph(VIEW, event_binding={**BINDING, **override}, event_scope=SCOPE)


@pytest.mark.asyncio
async def test_event_projection_requires_binding_and_reuses_frozen_receipt():
    preview = project_qualified_classifier_graph(VIEW)
    assert "event_subscriptions" not in preview
    assert [node["id"] for node in preview["nodes"]] == ["classify"]
    before = deepcopy(VIEW)
    graph = project_qualified_classifier_graph(VIEW, event_binding=BINDING, event_scope=SCOPE)
    assert VIEW == before
    store = _ReceiptStore()
    coordinator = WorkflowEventAdmissionCoordinator(store.lookup, store.reserve)
    incoming = _event(source="synthetic-mail", event_type="message.created")
    disabled = project_qualified_classifier_graph(
        VIEW, event_binding={**BINDING, "enabled": False}, event_scope=SCOPE,
    )
    assert await coordinator.admit(incoming, disabled) is None
    admitted = await coordinator.admit(incoming, graph)
    assert admitted and not admitted.duplicate
    assert admitted.workflow_snapshot == graph
    assert graph["nodes"][1]["config"]["parameters"]["text"] == "${input.event.payload.subject}"
    replay = await coordinator.admit(incoming, disabled)
    assert replay and replay.duplicate
    assert replay.workflow_snapshot == graph
    assert len(store.rows) == 1


@pytest.mark.asyncio
async def test_real_compiler_event_design_requires_explicit_activation():
    from core.agents.workflow_blueprint import compile_blueprint
    from tests.test_orch01_workflow_blueprint import _draft

    compiled = compile_blueprint(_draft(mode="recurring_automation", nodes=[
        {"id": "trigger", "type": "trigger", "name": "Fictional event",
         "metadata": {"trigger_event": "message.created"}},
        {"id": "classify", "type": "agent", "name": "Classify fictional topic",
         "dependencies": ["trigger"],
         "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
         "metadata": {"require_qualified_model": True, "categories": ["Billing"]}},
    ]))
    store = _ReceiptStore()
    coordinator = WorkflowEventAdmissionCoordinator(store.lookup, store.reserve)
    incoming = _event(source="synthetic-mail", event_type="message.created")
    assert await coordinator.admit(incoming, project_qualified_classifier_graph(compiled)) is None
    graph = project_qualified_classifier_graph(
        compiled, event_scope=SCOPE,
        event_binding={**BINDING, "definition_digest": compiled["definition_digest"]},
    )
    result = await coordinator.admit(incoming, graph)
    assert result and result.workflow_snapshot == graph
    assert result.workflow_snapshot["canonical_definition_digest"] == compiled["definition_digest"]
    assert len(store.rows) == 1
