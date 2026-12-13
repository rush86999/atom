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


INVALID_CLASSIFY_CATEGORY_CASES = [
    pytest.param(
        ["Private Label", "private label"],
        ("Private Label", "private label"),
        id="duplicate-casefold-label",
    ),
    pytest.param(
        ["Straße", "STRASSE"],
        ("Straße", "STRASSE"),
        id="duplicate-casefold-expansion",
    ),
    pytest.param(
        ["Private Label", ""],
        ("Private Label",),
        id="empty-label",
    ),
    pytest.param(
        ["Private Label", "   "],
        ("Private Label",),
        id="space-only-label",
    ),
    pytest.param(
        ["Private Label", "\t\n"],
        ("Private Label",),
        id="tab-newline-label",
    ),
    pytest.param(
        ["x" * 101],
        ("x" * 101,),
        id="label-over-100-characters",
    ),
    pytest.param(
        [f"Private Label {index}" for index in range(51)],
        ("Private Label 0", "Private Label 50"),
        id="over-50-labels",
    ),
    pytest.param(None, (), id="none-categories"),
    pytest.param(42, (), id="number-categories"),
    pytest.param({"Private Label": True}, ("Private Label",), id="object-categories"),
    pytest.param(["Private Label", 42], ("Private Label", "42"), id="number-label"),
    pytest.param(["Private Label", None], ("Private Label",), id="null-label"),
    pytest.param("Private Label", ("Private Label",), id="literal-categories-string"),
]


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize("categories,secrets", INVALID_CLASSIFY_CATEGORY_CASES)
def test_classify_text_enabled_save_rejects_invalid_categories(world, kind, categories, secrets):
    client, catalog, *_, original = world
    payload = body(
        original, kind, "ai", "classify_text",
        {"text": "Private text", "categories": categories},
    )
    result = client.post("/workflows", json=payload)
    assert result.status_code == 400, result.text
    detail = str(result.json()["detail"])
    assert "step-one" in detail and "categories" in detail
    for secret in secrets:
        assert secret not in detail


INVALID_CLASSIFY_TEXT_CASES = [
    pytest.param("", None, id="empty-text"),
    pytest.param("   ", None, id="space-only-text"),
    pytest.param("\t\n", None, id="tab-newline-text"),
    pytest.param(None, None, id="null-text"),
    pytest.param(42, None, id="number-text"),
    pytest.param(["Private Text Sentry"], "Private Text Sentry", id="list-text"),
]


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize("text,secret", INVALID_CLASSIFY_TEXT_CASES)
def test_classify_text_enabled_save_rejects_invalid_text(world, kind, text, secret):
    client, catalog, *_, original = world
    category_secret = "Private Category Sentry"
    payload = body(
        original, kind, "ai", "classify_text",
        {"text": text, "categories": [category_secret]},
    )
    result = client.post("/workflows", json=payload)
    assert result.status_code == 400, result.text
    detail = str(result.json()["detail"])
    assert "step-one" in detail and "text" in detail
    assert category_secret not in detail
    if secret is not None:
        assert secret not in detail


@pytest.mark.parametrize("kind", ["graph", "step"])
def test_classify_text_disabled_draft_edit_and_activate_with_same_revision(world, kind):
    client, catalog, *_, original = world
    invalid_parameters = {
        "text": "Private text",
        "categories": ["Private Label", "private label"],
    }
    draft = body(original, kind, "ai", "classify_text", invalid_parameters, enabled=False)
    assert client.post("/workflows", json=draft).status_code == 200

    revision = client.get("/workflows/workflow-one").json()["revision"]
    edited_parameters = {
        "text": "Private text edited",
        "categories": invalid_parameters["categories"],
    }
    edit = body(original, kind, "ai", "classify_text", edited_parameters, enabled=False)
    edit.update(revision=revision, reason="Edit draft")
    editable = client.put("/workflows/workflow-one", json=edit)
    assert editable.status_code == 200, editable.text

    revision = client.get("/workflows/workflow-one").json()["revision"]
    before = catalog.read_bytes()
    activate = copy.deepcopy(edit)
    activate.update(enabled=True, revision=revision, reason="Activate workflow")
    rejected = client.put("/workflows/workflow-one", json=activate)
    assert rejected.status_code == 400, rejected.text
    detail = str(rejected.json()["detail"])
    assert "step-one" in detail and "categories" in detail
    assert "Private Label" not in detail and "private label" not in detail
    assert catalog.read_bytes() == before
    assert client.get("/workflows/workflow-one").json()["revision"] == revision

    corrected = body(
        original, kind, "ai", "classify_text",
        {"text": "Private text edited", "categories": ["Customer Support", "Billing Issue"]},
    )
    corrected.update(revision=revision, reason="Activate workflow")
    accepted = client.put("/workflows/workflow-one", json=corrected)
    assert accepted.status_code == 200, accepted.text


ALLOWED_CLASSIFY_CATEGORY_CASES = [
    pytest.param("${input.event.payload.categories}", id="whole-list-reference"),
    pytest.param(
        ["${input.event.payload.category}", "Customer Support"],
        id="dynamic-and-static-labels",
    ),
    pytest.param(
        ["${input.event.payload.category}", "Support ${input.event.payload.tier}"],
        id="dynamic-label-expressions",
    ),
]


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize("categories", ALLOWED_CLASSIFY_CATEGORY_CASES)
def test_classify_text_allows_dynamic_categories(world, kind, categories):
    client, catalog, *_, original = world
    payload = body(
        original, kind, "ai", "classify_text",
        {"text": "Private text", "categories": categories},
    )
    result = client.post("/workflows", json=payload)
    assert result.status_code == 200, result.text


INVALID_DYNAMIC_CLASSIFY_CATEGORY_CASES = [
    pytest.param(
        ["${input.event.payload.category}", ""],
        (),
        id="dynamic-with-empty-static-sibling",
    ),
    pytest.param(
        ["${input.event.payload.category}", "   "],
        (),
        id="dynamic-with-whitespace-static-sibling",
    ),
    pytest.param(
        ["${input.event.payload.category}", "x" * 101],
        ("x" * 101,),
        id="dynamic-with-overlong-static-sibling",
    ),
    pytest.param(
        ["${input.event.payload.category}", "Private Label", "private label"],
        ("Private Label", "private label"),
        id="dynamic-with-duplicate-static-siblings",
    ),
    pytest.param(
        ["${input.event.payload.category}", 42],
        ("42",),
        id="dynamic-with-non-string-static-sibling",
    ),
]


@pytest.mark.parametrize("kind", ["graph", "step"])
@pytest.mark.parametrize(
    "categories,secrets", INVALID_DYNAMIC_CLASSIFY_CATEGORY_CASES
)
def test_classify_text_still_rejects_invalid_static_category_siblings(
    world, kind, categories, secrets
):
    client, catalog, *_, original = world
    payload = body(
        original, kind, "ai", "classify_text",
        {"text": "Private text", "categories": categories},
    )
    result = client.post("/workflows", json=payload)
    assert result.status_code == 400, result.text
    detail = str(result.json()["detail"])
    assert "step-one" in detail and "categories" in detail
    for secret in secrets:
        assert secret not in detail
