import copy

import pytest

from tests.test_workflow_event_registration import world


def action(kind, service, name, parameters):
    if kind == "graph":
        return {
            "id": "step-one", "type": "action", "title": "Action",
            "description": "Step", "position": {"x": 1.0, "y": 2.0},
            "connections": [],
            "config": {"service": service, "action": name, "parameters": parameters},
        }
    return {"id": "step-one", "service": service, "action": name, "parameters": parameters}


def body(original, kind, service, name, parameters, enabled=True):
    item = action(kind, service, name, parameters)
    result = copy.deepcopy(original)
    result.pop("event_subscriptions", None)
    result.update(triggers=[], enabled=enabled)
    result["nodes"] = [item] if kind == "graph" else []
    if kind == "step":
        result["steps"] = [item]
    return result


CASES = [
    ("goal_management", "create_goal", {"title": "Private goal"}, "target_date", "Private goal"),
    ("workflow_notification", "notify_caller",
     {"title": "Private notice", "message": "   "}, "message", "Private notice"),
    ("ai", "classify_text", {"text": "Private text", "categories": []}, "categories", "Private text"),
]


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize("service,name,parameters,field,secret", CASES)
def test_http1_required_fields(world, kind, service, name, parameters, field, secret):
    client, catalog, *_, original = world
    result = client.post("/workflows", json=body(original, kind, service, name, parameters))
    assert result.status_code == 400, result.text
    detail = str(result.json()["detail"])
    assert "step-one" in detail and field in detail
    assert secret not in detail


@pytest.mark.parametrize("kind", ["graph", "step"])
def test_unknown_action_unaffected(world, kind):
    client, catalog, *_, original = world
    result = client.post("/workflows", json=body(original, kind, "other_service", "do_thing", {"value": "kept"}))
    assert result.status_code == 200, result.text


def test_http2_disabled_then_activate_with_revision(world):
    client, catalog, *_, original = world
    missing = body(original, "graph", "goal_management", "create_goal", {"title": "Private"})
    missing["enabled"] = False
    assert client.post("/workflows", json=missing).status_code == 200
    revision = client.get("/workflows/workflow-one").json()["revision"]
    before = catalog.read_bytes()
    change = copy.deepcopy(missing)
    change.update(enabled=True, revision=revision, reason="Activate workflow")
    rejected = client.put("/workflows/workflow-one", json=change)
    assert rejected.status_code == 400, rejected.text
    assert catalog.read_bytes() == before
    change["nodes"][0]["config"]["parameters"] = {
        "title": "${input.event.payload.subject}", "target_date": "2030-01-01",
    }
    accepted = client.put("/workflows/workflow-one", json=change)
    assert accepted.status_code == 200, accepted.text


INVALID_TARGET_DATES = ["2030-02-30", "01/01/2030", 20300101, 2030.01]
VALID_TARGET_DATES = [
    "2028-02-29",
    "2030-01-01T12:34:56+05:30",
    "2030-01-01T12:34:56Z",
    "${input.event.payload.target_date}",
    "${input.event.payload.target_date}T12:00:00",
]


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize("target_date", INVALID_TARGET_DATES)
def test_target_date_rejects_invalid_on_post(world, kind, target_date):
    client, catalog, *_, original = world
    payload = body(original, kind, "goal_management", "create_goal",
                   {"title": "Private goal", "target_date": target_date})
    result = client.post("/workflows", json=payload)
    assert result.status_code == 400, result.text
    detail = str(result.json()["detail"])
    assert "step-one" in detail and "target_date" in detail and "YYYY-MM-DD" in detail
    assert str(target_date) not in detail


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize("target_date", VALID_TARGET_DATES)
def test_target_date_accepts_supported_values(world, kind, target_date):
    client, catalog, *_, original = world
    payload = body(original, kind, "goal_management", "create_goal",
                   {"title": "Private goal", "target_date": target_date})
    result = client.post("/workflows", json=payload)
    assert result.status_code == 200, result.text


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize("target_date", [
    "${step-one.result.goal.target_date}",
    "${step-one.result.goal.target_date}T12:00:00",
])
def test_target_date_accepts_prior_step_references(world, kind, target_date):
    client, catalog, *_, original = world
    payload = body(original, kind, "goal_management", "create_goal",
                   {"title": "Private goal", "target_date": "2030-01-01"})
    dependent = action(kind, "goal_management", "create_goal",
                       {"title": "Private goal", "target_date": target_date})
    dependent["id"] = "step-two"
    if kind == "graph":
        payload["nodes"].append(dependent)
    else:
        payload["steps"].append(dependent)
    result = client.post("/workflows", json=payload)
    assert result.status_code == 200, result.text


@pytest.mark.parametrize("kind", ["graph", "step"])
def test_target_date_rejects_invalid_on_enable_without_mutation(world, kind):
    client, catalog, *_, original = world
    payload = body(original, kind, "goal_management", "create_goal",
                   {"title": "Private goal", "target_date": "2030-02-30"},
                   enabled=False)
    assert client.post("/workflows", json=payload).status_code == 200
    revision = client.get("/workflows/workflow-one").json()["revision"]
    before = catalog.read_bytes()
    change = copy.deepcopy(payload)
    change.update(enabled=True, revision=revision, reason="Activate workflow")
    rejected = client.put("/workflows/workflow-one", json=change)
    assert rejected.status_code == 400, rejected.text
    detail = str(rejected.json()["detail"])
    assert "step-one" in detail and "target_date" in detail and "YYYY-MM-DD" in detail
    assert "2030-02-30" not in detail
    assert catalog.read_bytes() == before
