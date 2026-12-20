"""Canonical compiler acceptance fixture for isolated adapter development."""
import pytest

from core.agents.workflow_blueprint import compile_blueprint
from tests.test_orch01_workflow_blueprint import _draft


@pytest.mark.parametrize("mode", ["one_off", "recurring_automation"])
def test_canonical_classifier_retains_explicit_qualification(mode):
    classifier = {
        "id": "classify",
        "type": "agent",
        "name": "Classify fictional topic",
        "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
        "metadata": {"require_qualified_model": True, "categories": ["Billing", "Scheduling"]},
    }
    nodes = [classifier]
    if mode == "recurring_automation":
        classifier["dependencies"] = ["weekly"]
        nodes.insert(0, {
            "id": "weekly",
            "type": "trigger",
            "name": "Fictional schedule",
            "metadata": {"schedule": "0 8 * * 1"},
        })
    compiled = compile_blueprint(_draft(mode=mode, nodes=nodes))
    step = next(step for step in compiled["steps"] if step["step_id"] == "classify")
    assert step["step_type"] != "business_agent_execution"
    params = step["parameters"]
    assert params["service"] == "ai"
    assert params["action"] == "classify_text"
    assert params["require_qualified_model"] is True
    assert params["categories"] == ["Billing", "Scheduling"]
    assert "text" not in params
    assert compiled["definition"]["steps"] == compiled["steps"]


def test_canonical_classifier_requires_explicit_event_binding_before_enrollment():
    from core.agents.workflow_blueprint import BlueprintValidationError

    draft = _draft(mode="recurring_automation", nodes=[
        {"id": "inbox", "type": "trigger", "name": "Fictional event",
         "metadata": {"trigger_event": "message.created"}},
        {"id": "classify", "type": "agent", "name": "Classify fictional topic",
         "dependencies": ["inbox"],
         "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
         "metadata": {"require_qualified_model": True, "categories": ["Billing"]}},
    ])
    with pytest.raises(BlueprintValidationError, match="explicit workflow binding"):
        compile_blueprint(draft)
