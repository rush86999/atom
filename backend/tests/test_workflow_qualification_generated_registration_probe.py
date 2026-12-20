"""Keep typed qualified classifiers out of the legacy business-agent runner."""
import pytest

from advanced_workflow_orchestrator import get_orchestrator
from core.workflow_blueprint_service import register_compiled_workflow


@pytest.mark.parametrize("shape", ["classifier_only", "scheduled_classifier"])
def test_legacy_registration_does_not_demote_typed_classifier(shape, monkeypatch):
    compiled = {
        "workflow_id": "synthetic-generated-classifier",
        "architecture_name": "Classify fictional caller text",
        "execution_ready": True,
        "start_step": "classify",
        "steps": [{
            "step_id": "classify",
            "step_type": "ai_classify_text",
            "description": "Classify fictional text",
            "next_steps": [],
            "parameters": {
                "service": "ai", "action": "classify_text",
                "require_qualified_model": True,
                "categories": ["Billing", "Scheduling"],
            },
        }],
    }
    if shape == "scheduled_classifier":
        compiled["start_step"] = "start"
        compiled["steps"].insert(0, {
            "step_id": "start", "step_type": "trigger",
            "description": "Fictional weekday schedule", "next_steps": ["classify"],
            "parameters": {"schedule": "0 9 * * 1"},
        })
    recorded = []
    monkeypatch.setattr(get_orchestrator(), "register_workflow", recorded.append)
    assert register_compiled_workflow(compiled) is False
    assert recorded == []
