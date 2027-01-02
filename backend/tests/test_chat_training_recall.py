from copy import deepcopy
from types import SimpleNamespace

import pytest

from core.chat_training_recall import (
    STATUS_AMBIGUOUS,
    STATUS_CLARIFICATION,
    STATUS_RECALLED,
    STATUS_UNAVAILABLE,
    is_training_recall_request,
    recall_training,
)
from tests.test_assignment_formula_receipt import _executed_formula_review
from tests.test_assignment_routes import route_env

QUESTION = (
    "What freight estimate rule has my mentor approved for "
    "Shipping Rates machinery quotes?"
)
FULL_QUESTION = (
    QUESTION + " Give the rate, scope and source cell only if you can verify "
    "them from approved training. If unavailable say so. Read only, no changes."
)


def _approve_estimate(route_env, run_id, record):
    step = record["assignment"]["steps"][0]
    request = {
        "source_step_id": step["step_id"],
        "task": "quote",
        "category": "machinery",
        "measurement_cell": "B2",
        "unit": "lb",
        "maximum": "500",
        "output_currency": "CAD",
        "output_role": "freight_amount",
        "freight_status": "estimate",
        "expected_task_version": record["task_version"],
    }
    route_env["current"]["user"] = route_env["users"]["lead"]
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/formula-guidance", json=request)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["lesson_id"]
    return body, request


def _reviewed_formula_lessons(route_env, agent_id):
    from core.student_learning_service import get_agent_lessons

    with route_env["factory"]() as fresh:
        lessons = get_agent_lessons(
            fresh, agent_id, include_workspace=False,
            include_context_bound=True, limit=200)
    return [
        entry for entry in lessons
        if (entry.get("provenance") or {}).get("kind")
        == "reviewed_workbook_formula_v1"
    ]


def _approved_review(route_env, tmp_path, monkeypatch):
    run_id, record, agent_id = _executed_formula_review(
        route_env, tmp_path, monkeypatch)
    approved, _request = _approve_estimate(route_env, run_id, record)
    return run_id, record, agent_id, approved["lesson_id"]


def _lesson_snapshot(route_env, agent_id):
    return [
        (entry["id"], entry.get("revision"))
        for entry in _reviewed_formula_lessons(route_env, agent_id)
    ]


@pytest.mark.parametrize("message", [
    QUESTION,
    FULL_QUESTION,
    QUESTION.rstrip("?"),
    "what freight estimate rule has my mentor approved for shipping rates "
    "machinery quotes read only no changes",
    "What approved training rules do you have for Shipping Rates machinery?",
    "Which rule has my mentor approved for Shipping Rates machinery quotes?",
    "What freight rule did my mentor approve for Shipping Rates machinery "
    "quotes?",
    "Can you tell me what approved training rule applies to "
    "Shipping Rates machinery?",
    "What freight estimate rule has my mentor approved for "
    "Shipping Rates machinery quotes, per lb?",
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes? Do not change anything; read only.",
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes? If you cannot verify them from approved training, "
    "say so.",
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes, read only, no changes?",
])
def test_classifier_accepts_explicit_read_only_mentor_approval_questions(
        message):
    assert is_training_recall_request(message) is True


@pytest.mark.parametrize("message", [
    None,
    "",
    "What is the current freight rate for Shipping Rates machinery?",
    "What vacation did my mentor approve?",
    "What did my mentor approve for Shipping Rates machinery quotes?",
    "What freight estimate rule has my mentor not approved for "
    "Shipping Rates machinery quotes?",
    "What freight estimate rule hasn't my mentor approved for "
    "Shipping Rates machinery quotes?",
    "What freight estimate rule did my mentor never approve for "
    "Shipping Rates machinery quotes?",
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes? Forward it to the customer.",
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes? Schedule a review tomorrow.",
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes? Read only, no changes, and create a quote for M1.",
    "Calculate the freight for Shipping Rates machinery quotes.",
    "Create a quote for Shipping Rates machinery.",
    "Can you create a quote using the rule my mentor approved for "
    "Shipping Rates machinery quotes?",
    "What freight rule has my mentor approved for Shipping Rates machinery "
    "quotes? Create a quote for M1.",
    "What freight rule has my mentor approved for Shipping Rates machinery "
    "quotes, and then update it to 0.7?",
    "/teach Always use 0.7 for machinery freight?",
    "Remember that my mentor approved 0.7 for Shipping Rates machinery quotes?",
    "What approved training rule should I use to create a quote for "
    "Shipping Rates machinery?",
    "Give me a quote using the freight rule my mentor approved for "
    "Shipping Rates machinery.",
    "Give me a quote using the freight rule my mentor approved for "
    "Shipping Rates machinery?",
    "Tell me what my mentor approved for Shipping Rates machinery and send "
    "it to the customer?",
    "What freight rule has my mentor approved for Shipping Rates machinery "
    "quotes and then quote M1?",
    "What approved training rules do you have for Shipping Rates machinery "
    "quotes? And update them to 0.7?",
])
def test_classifier_rejects_writes_actions_and_unrelated_messages(message):
    assert is_training_recall_request(message) is False


def test_unused_classifier_aliases_are_removed():
    import core.chat_training_recall as recall_module

    assert not hasattr(recall_module, "classify_training_recall")
    assert not hasattr(recall_module, "is_training_recall_question")


def test_recall_is_unavailable_before_approval_then_returns_receipt_after(
        route_env, tmp_path, monkeypatch):
    run_id, record, agent_id = _executed_formula_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    before = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=QUESTION)
    assert before is not None
    assert set(before) == {"message", "metadata"}
    assert set(before["metadata"]) == {
        "status", "agent_id", "lesson_id", "revision"}
    assert before["metadata"]["status"] == STATUS_UNAVAILABLE
    assert before["metadata"]["lesson_id"] is None
    assert before["metadata"]["revision"] is None
    assert "unavailable" in before["message"].lower()
    assert "no changes were made" in before["message"].lower()
    assert "C2" not in before["message"]
    assert "0.6" not in before["message"]
    assert _reviewed_formula_lessons(route_env, agent_id) == []

    approved, _request = _approve_estimate(route_env, run_id, record)
    lesson_id = approved["lesson_id"]
    lessons = _reviewed_formula_lessons(route_env, agent_id)
    assert len(lessons) == 1
    guidance = lessons[0]["provenance"]["guidance"]
    fixed_references = guidance["fixed_reference_values"]
    assert fixed_references
    snapshot = _lesson_snapshot(route_env, agent_id)

    after = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=QUESTION)
    assert after is not None
    assert after["metadata"] == {
        "status": STATUS_RECALLED,
        "agent_id": agent_id,
        "lesson_id": lesson_id,
        "revision": "1",
    }
    message = after["message"]
    assert "Shipping Rates" in message
    assert guidance["cell"] in message
    assert "CAD" in message
    assert guidance["maximum"] in message
    assert "strictly below" in message
    assert "exclusive" not in message.lower()
    assert guidance["unit"] in message
    assert guidance["category"] in message
    assert guidance["task"] in message
    assert "freight estimate" in message.lower()
    assert "freight_amount" not in message
    assert "replenishment_quantity" not in message
    assert "estimate" in message
    assert "Revision 1" in message
    for cell, value in fixed_references.items():
        assert cell in message
        assert value in message
    lowered = message.lower()
    assert "not a live workbook check" in lowered
    assert "source_run_id" not in message
    assert "resource_id" not in message

    # A no-agent request succeeds only because one scoped employee matches.
    no_agent = recall_training(
        route_env["db"], user=lead, agent_id=None, message=QUESTION)
    assert no_agent is not None
    assert no_agent["metadata"] == after["metadata"]
    assert no_agent["message"] == message

    # Recall makes no journal changes and does not send anything.
    assert _lesson_snapshot(route_env, agent_id) == snapshot
    assert route_env["calls"]["send"] == 0


def test_recall_rejects_wrong_scope_and_mismatched_subject(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    outsider = SimpleNamespace(
        id="other-user", email="other@example.com",
        tenant_id="other-tenant", workspace_id="other-workspace",
    )
    unbound = SimpleNamespace(
        id="unbound-user", email="unbound@example.com",
        tenant_id=None, workspace_id=None,
    )

    for user in (outsider, unbound):
        explicit = recall_training(
            route_env["db"], user=user, agent_id=agent_id, message=QUESTION)
        assert explicit is not None
        assert explicit["metadata"]["status"] != STATUS_RECALLED
        assert explicit["metadata"]["lesson_id"] is None
        assert "C2" not in explicit["message"]
        assert "0.6" not in explicit["message"]
        assert "CAD" not in explicit["message"]

        no_agent = recall_training(
            route_env["db"], user=user, agent_id=None, message=QUESTION)
        assert no_agent is not None
        assert no_agent["metadata"]["status"] != STATUS_RECALLED
        assert no_agent["metadata"]["lesson_id"] is None
        assert "C2" not in no_agent["message"]

    for message in (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates parts quotes?",
        "What freight estimate rule has my mentor approved for "
        "Other Sheet machinery quotes?",
        "What replenishment quantity rule has my mentor approved for "
        "Shipping Rates machinery quotes?",
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes per kg?",
    ):
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id, message=message)
        assert result is not None
        assert result["metadata"]["status"] != STATUS_RECALLED
        assert result["metadata"]["lesson_id"] is None
        assert result["metadata"]["revision"] is None
        assert "C2" not in result["message"]
        assert "0.6" not in result["message"]
        assert "CAD" not in result["message"]
        assert "no changes were made" in result["message"].lower()


def test_recall_rejects_edited_or_withdrawn_lesson(
        route_env, tmp_path, monkeypatch):
    from core.student_learning_service import update_teaching_point

    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    correction = update_teaching_point(
        route_env["db"], agent_id, lesson_id,
        text="Withdraw this freight rate pending a new workbook review.",
    )
    assert correction["status"] == "ok"

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=QUESTION)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["agent_id"] == agent_id
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]


@pytest.mark.parametrize("mismatch", ["formula", "source_run_id", "revision"])
def test_recall_rejects_source_mismatch(
        route_env, tmp_path, monkeypatch, mismatch):
    from sqlalchemy.orm.attributes import flag_modified

    from core.models import AgentRegistry

    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    db = route_env["db"]
    agent = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).one()
    config = deepcopy(agent.configuration)
    target = next(
        entry for entry in config["learning"]["log"]
        if entry.get("id") == lesson_id)
    if mismatch == "formula":
        target["provenance"]["guidance"]["formula"] = "=$F$4*B2+1"
    elif mismatch == "source_run_id":
        target["provenance"]["source_run_id"] = "missing-source-run"
    else:
        target["provenance"]["guidance"]["revision"] = "tampered-revision"
    agent.configuration = config
    flag_modified(agent, "configuration")
    db.commit()

    result = recall_training(
        db, user=lead, agent_id=agent_id, message=QUESTION)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]


def test_recall_rejects_ambiguous_lessons(
        route_env, tmp_path, monkeypatch):
    from sqlalchemy.orm.attributes import flag_modified

    from core.models import AgentRegistry

    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    db = route_env["db"]
    agent = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).one()
    config = deepcopy(agent.configuration)
    log = config["learning"]["log"]
    original = next(entry for entry in log if entry.get("id") == lesson_id)
    duplicate = deepcopy(original)
    duplicate["id"] = "second-approved-freight-lesson"
    duplicate["lesson"] = "Second approved freight estimate guidance entry."
    log.append(duplicate)
    agent.configuration = config
    flag_modified(agent, "configuration")
    db.commit()

    for explicit in (agent_id, None):
        result = recall_training(
            db, user=lead, agent_id=explicit, message=QUESTION)
        assert result is not None
        assert result["metadata"]["status"] == STATUS_AMBIGUOUS
        assert result["metadata"]["lesson_id"] is None
        assert result["metadata"]["revision"] is None
        assert "C2" not in result["message"]
        assert "0.6" not in result["message"]
        assert "CAD" not in result["message"]
        assert "specify" in result["message"].lower()
        assert "no changes were made" in result["message"].lower()


def test_recall_missing_subject_gives_clear_clarification(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message="What freight estimate rule has my mentor approved?")
    assert result is not None
    assert result["metadata"]["status"] == STATUS_CLARIFICATION
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "unavailable" in result["message"].lower()
    assert "worksheet" in result["message"].lower()
    assert "category" in result["message"].lower()
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]


def test_recall_never_intercepts_teach_writes_or_compound_actions(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    snapshot = _lesson_snapshot(route_env, agent_id)
    guidance = _reviewed_formula_lessons(route_env, agent_id)[0][
        "provenance"]["guidance"]

    for message in (
        "/teach Always use 0.9 for Shipping Rates machinery freight.",
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes? Create a quote for M1.",
        "Create a quote for Shipping Rates machinery using the approved rule.",
        "What approved training rule should I use to create a quote for "
        "Shipping Rates machinery?",
    ):
        assert recall_training(
            route_env["db"], user=lead, agent_id=agent_id,
            message=message) is None

    assert _lesson_snapshot(route_env, agent_id) == snapshot
    assert _reviewed_formula_lessons(route_env, agent_id)[0][
        "provenance"]["guidance"] == guidance
    assert route_env["calls"]["send"] == 0


def test_recall_supports_full_public_question_and_unpunctuated_question(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    for message in (FULL_QUESTION, QUESTION.rstrip("?")):
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id, message=message)
        assert result is not None
        assert result["metadata"]["status"] == STATUS_RECALLED
        assert result["metadata"]["agent_id"] == agent_id
        assert result["metadata"]["lesson_id"] == lesson_id
        assert result["metadata"]["revision"] == "1"
        assert "freight estimate" in result["message"].lower()
        assert "freight_amount" not in result["message"]


def test_recall_refuses_truncated_lesson_scan(
        route_env, tmp_path, monkeypatch):
    import core.chat_training_recall as recall_module

    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    monkeypatch.setattr(recall_module, "_MAX_LESSONS", 0)

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=QUESTION)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_CLARIFICATION
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    lowered = result["message"].lower()
    assert "lesson" in lowered
    assert "narrow" in lowered or "name the employee" in lowered
    assert "C2" not in result["message"]
    assert "CAD" not in result["message"]
    assert "no changes were made" in lowered


def test_recall_refuses_truncated_employee_scan_but_explicit_agent_works(
        route_env, tmp_path, monkeypatch):
    import core.chat_training_recall as recall_module

    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    monkeypatch.setattr(recall_module, "_MAX_EMPLOYEES", 0)

    result = recall_training(
        route_env["db"], user=lead, agent_id=None, message=QUESTION)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_CLARIFICATION
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    lowered = result["message"].lower()
    assert "employee" in lowered
    assert "agent" in lowered
    assert "C2" not in result["message"]
    assert "CAD" not in result["message"]
    assert "no changes were made" in lowered

    explicit = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=QUESTION)
    assert explicit is not None
    assert explicit["metadata"]["status"] == STATUS_RECALLED
    assert explicit["metadata"]["lesson_id"] == lesson_id


@pytest.mark.parametrize("message", [
    "What approved training do you have about service pricing?",
    "What rules has my mentor approved for overtime?",
    "What approved training rule applies to email replies?",
    "What approved training rules do you have for Shipping Rates?",
    "What approved training rules do you have for Other Sheet machinery?",
    "What approved training rules do you have for Shipping Rates parts?",
])
def test_recall_leaves_generic_questions_without_matching_scope_to_chat(
        route_env, tmp_path, monkeypatch, message):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    for explicit in (agent_id, None):
        assert recall_training(
            route_env["db"], user=lead, agent_id=explicit,
            message=message) is None


def test_recall_generic_rule_question_with_named_scope_still_recalls(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    for message in (
        "What approved training rules do you have for Shipping Rates machinery?",
        "What approved training rule applies to Shipping Rates machinery?",
    ):
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id, message=message)
        assert result is not None
        assert result["metadata"]["status"] == STATUS_RECALLED
        assert result["metadata"]["lesson_id"] == lesson_id
        assert "Shipping Rates" in result["message"]


def test_recall_renders_verified_inline_formula_without_references(
        route_env, tmp_path, monkeypatch):
    from sqlalchemy.orm.attributes import flag_modified

    from core.models import AgentRegistry, GoalRun

    run_id, record, agent_id = _executed_formula_review(
        route_env, tmp_path, monkeypatch)
    approved, _request = _approve_estimate(route_env, run_id, record)
    lesson_id = approved["lesson_id"]
    lead = route_env["users"]["lead"]
    db = route_env["db"]

    agent = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).one()
    config = deepcopy(agent.configuration)
    target = next(
        entry for entry in config["learning"]["log"]
        if entry.get("id") == lesson_id)
    source_step_id = target["provenance"]["source_step_id"]
    target["provenance"]["guidance"]["formula"] = "=B2*0.6"
    target["provenance"]["guidance"]["fixed_reference_values"] = {}
    agent.configuration = config
    flag_modified(agent, "configuration")

    run = db.query(GoalRun).filter(GoalRun.id == run_id).one()
    parameters = deepcopy(run.parameters)
    steps = parameters["task_lifecycle"]["assignment"]["steps"]
    source_step = next(
        entry for entry in steps if entry.get("step_id") == source_step_id)
    source_step["result"]["formula_proof"]["formula"] = "=B2*0.6"
    run.parameters = parameters
    flag_modified(run, "parameters")
    db.commit()

    result = recall_training(
        db, user=lead, agent_id=agent_id, message=QUESTION)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_RECALLED
    assert result["metadata"]["lesson_id"] == lesson_id
    assert "=B2*0.6" in result["message"]
    lowered = result["message"].lower()
    assert "formula =b2*0.6" in lowered
    assert "references none" in lowered


def test_recall_distinguishes_lesson_and_workbook_revisions(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    lesson = next(
        entry for entry in _reviewed_formula_lessons(route_env, agent_id)
        if entry.get("id") == lesson_id)
    lesson_revision = str(lesson["revision"])
    workbook_revision = lesson["provenance"]["guidance"]["revision"]
    assert workbook_revision != lesson_revision

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=QUESTION)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_RECALLED
    assert result["metadata"]["revision"] == lesson_revision
    lowered = result["message"].lower()
    assert f"lesson revision {lesson_revision.lower()}" in lowered
    assert f"workbook revision {workbook_revision.lower()}" in lowered


def test_recall_refuses_different_task_without_disclosure(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message="What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery invoices?")
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]


def test_recall_refuses_different_unit_kilogram_without_disclosure(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message="What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes per kilogram?")
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]


@pytest.mark.parametrize("message", [
    "What freight estimate rule has my mentor approved for machinery quotes "
    "on the Shipping Rates worksheet?",
    "What freight estimate rule has my mentor approved for machinery quotes "
    "on the Shipping Rates sheet?",
    "What freight estimate rule has my mentor approved for machinery quotes "
    "on the Shipping Rates tab?",
    "Could you please tell me what freight estimate rule has my mentor "
    "approved for machinery quotes on the Shipping Rates worksheet?",
    "Can you show me what freight estimate rule my mentor approved for "
    "machinery quotes on the Shipping Rates sheet?",
    "Would you be able to tell me what freight estimate rule my mentor "
    "approved for machinery quotes on the Shipping Rates worksheet?",
    "Would you be kind enough to share what freight estimate rule has my "
    "mentor approved for machinery quotes on the Shipping Rates tab?",
    "Would you mind telling me what freight estimate rule has my mentor "
    "approved for machinery quotes on the Shipping Rates tab, please?",
    "Kindly tell me what freight estimate rule has my mentor approved for "
    "machinery quotes on the Shipping Rates worksheet?",
    "Please, what freight estimate rule has my mentor approved for "
    "machinery quotes on the Shipping Rates worksheet?",
    "What's the freight estimate rule my mentor approved for machinery "
    "quotes on the Shipping Rates worksheet?",
])
def test_recall_accepts_source_reference_and_polite_phrasing(
        route_env, tmp_path, monkeypatch, message):
    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_RECALLED
    assert result["metadata"]["agent_id"] == agent_id
    assert result["metadata"]["lesson_id"] == lesson_id
    assert result["metadata"]["revision"] == "1"
    assert "freight estimate" in result["message"].lower()
    assert "Shipping Rates" in result["message"]
    assert "machinery" in result["message"]
    assert "CAD" in result["message"]


@pytest.mark.parametrize("message", [
    "What freight estimate rule has my mentor approved for machinery "
    "invoices on the Shipping Rates worksheet?",
    "Could you please tell me what freight estimate rule has my mentor "
    "approved for machinery orders on the Shipping Rates sheet?",
    "Would you mind telling me what freight estimate rule has my mentor "
    "approved for parts quotes on the Shipping Rates tab?",
    "Kindly tell me what freight estimate rule has my mentor approved for "
    "machinery quotes per kilogram on the Shipping Rates worksheet?",
    "Please, what replenishment quantity rule has my mentor approved for "
    "machinery quotes on the Shipping Rates tab?",
])
def test_recall_refuses_distinct_task_category_or_unit_with_source_and_polite_words(
        route_env, tmp_path, monkeypatch, message):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] != STATUS_RECALLED
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]


def _second_approved_review(
        route_env, tmp_path, monkeypatch, agent_id, *, filename,
        sheet_title="Shipping Rates"):
    from openpyxl import Workbook

    from core.assignment_planner import _source_step
    from core.assignment_resources import resolve_assignment_source
    from tests.test_assignment_routes import _run, new_assignment

    async def ignore_learning(*args, **kwargs):
        pass

    monkeypatch.setattr(
        "core.goals.goal_run_learning.record_run_outcome", ignore_learning)
    db = route_env["db"]
    lead = route_env["users"]["lead"]
    folder = tmp_path / filename.replace(".", "_")
    folder.mkdir(exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title
    sheet.append(["Item", "Weight", "Freight"])
    sheet.append(["M1", 275, "=$F$4*B2"])
    sheet.append(["M2", 150, "=$F$4*B3"])
    sheet["F4"] = 0.75
    path = folder / filename
    workbook.save(path)
    workbook.close()
    source = resolve_assignment_source(
        db, lead, {"kind": "workbook", "path": str(path)},
        allow_internal=True)
    source.update(
        sheet=sheet.title, formula_column="Freight",
        filters=[{"column": "Item", "value": "M1"}])
    step = _source_step(source, 1)
    objective = "Review the workbook freight formula for the machinery quote"
    plan = new_assignment(
        objective=objective, employee_id=lead.id,
        workspace_id=lead.workspace_id, tenant_id=lead.tenant_id,
        provenance={
            "agent_id": agent_id, "requester_id": lead.id,
            "started_from": "employee_objective",
        },
        steps=[step],
    )
    executor = route_env["executor"]
    created = executor.create_assignment(
        "formula-review-two", objective, assignment=plan)
    run_id = created["run_id"]
    _run(executor.execute(run_id))
    record = route_env["lifecycle"].get_task(run_id)
    result = record["assignment"]["steps"][0]["result"]
    assert result["formula_proof"]["computation"]
    approved, _request = _approve_estimate(route_env, run_id, record)
    return run_id, record, approved["lesson_id"]


def _install_source_record(
        route_env, run_id, lesson_id, agent_id, *, filename,
        tenant_id=None, workspace_id=None, resource_id=None,
        source_version=None):
    from sqlalchemy.orm.attributes import flag_modified

    from core.models import GoalRun

    lesson = next(
        entry for entry in _reviewed_formula_lessons(route_env, agent_id)
        if entry.get("id") == lesson_id)
    guidance = lesson["provenance"]["guidance"]
    rid = (resource_id if resource_id is not None
           else guidance["resource_id"])
    version = (source_version if source_version is not None
               else guidance["revision"])
    db = route_env["db"]
    run = db.query(GoalRun).filter(GoalRun.id == run_id).one()
    parameters = deepcopy(run.parameters)
    assignment = parameters["task_lifecycle"]["assignment"]
    sources = assignment.get("sources")
    if not isinstance(sources, list):
        sources = []
        assignment["sources"] = sources
    source_record = next((
        entry for entry in sources
        if isinstance(entry, dict)
        and isinstance(entry.get("binding"), dict)
        and entry["binding"].get("resource_id") == rid
        and entry["binding"].get("source_version") == version
    ), None)
    if source_record is None:
        source_record = {}
        sources.append(source_record)
    binding = source_record.get("binding")
    if not isinstance(binding, dict):
        binding = {}
        source_record["binding"] = binding
    binding.update({
        "resource_id": rid,
        "source_version": version,
        "sheet": guidance["sheet"],
        "original_file_name": filename,
    })
    if tenant_id is not None:
        source_record["tenant_id"] = tenant_id
    if workspace_id is not None:
        source_record["workspace_id"] = workspace_id
    run.parameters = parameters
    flag_modified(run, "parameters")
    db.commit()


def _two_workbook_reviews(route_env, tmp_path, monkeypatch):
    run_a, _record_a, agent_id, lesson_a = _approved_review(
        route_env, tmp_path, monkeypatch)
    run_b, _record_b, lesson_b = _second_approved_review(
        route_env, tmp_path, monkeypatch, agent_id,
        filename="shipping-rates-b.xlsx")
    _install_source_record(
        route_env, run_a, lesson_a, agent_id,
        filename="shipping-rates-a.xlsx")
    _install_source_record(
        route_env, run_b, lesson_b, agent_id,
        filename="shipping-rates-b.xlsx")
    return {
        "agent_id": agent_id,
        "a": (lesson_a, "shipping-rates-a.xlsx"),
        "b": (lesson_b, "shipping-rates-b.xlsx"),
    }


def _source_question(filename=None):
    base = (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes"
    )
    if filename:
        base += f" in {filename}"
    return base + "?"


def test_recall_two_workbook_rules_require_and_resolve_exact_source_filename(
        route_env, tmp_path, monkeypatch):
    setup = _two_workbook_reviews(route_env, tmp_path, monkeypatch)
    agent_id = setup["agent_id"]
    lead = route_env["users"]["lead"]
    snapshot = _lesson_snapshot(route_env, agent_id)

    ambiguous = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question())
    assert ambiguous is not None
    assert ambiguous["metadata"]["status"] == STATUS_AMBIGUOUS
    assert ambiguous["metadata"]["lesson_id"] is None
    assert "source" in ambiguous["message"].lower()
    assert "workbook" in ambiguous["message"].lower()
    assert "filename" in ambiguous["message"].lower()
    assert "shipping-rates-a" not in ambiguous["message"]
    assert "shipping-rates-b" not in ambiguous["message"]

    for lesson_id, filename in (setup["a"], setup["b"]):
        other = (setup["b"][1] if filename == setup["a"][1]
                 else setup["a"][1])
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id,
            message=_source_question(filename))
        assert result is not None
        assert result["metadata"]["status"] == STATUS_RECALLED
        assert result["metadata"]["agent_id"] == agent_id
        assert result["metadata"]["lesson_id"] == lesson_id
        assert result["metadata"]["revision"] == "1"
        assert filename in result["message"]
        assert f"Source workbook {filename}." in result["message"]
        assert other not in result["message"]
        assert "Shipping Rates" in result["message"]
        assert "machinery" in result["message"]
        assert "not a live workbook check" in result["message"].lower()
        assert "C2" not in ambiguous["message"]

    unknown = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("shipping-rates-c.xlsx"))
    assert unknown is not None
    assert unknown["metadata"]["status"] == STATUS_UNAVAILABLE
    assert unknown["metadata"]["lesson_id"] is None
    assert unknown["metadata"]["revision"] is None
    assert "shipping-rates-a" not in unknown["message"]
    assert "shipping-rates-b" not in unknown["message"]
    assert "C2" not in unknown["message"]
    assert "0.6" not in unknown["message"]
    assert "0.75" not in unknown["message"]
    assert "CAD" not in unknown["message"]
    assert "no changes were made" in unknown["message"].lower()
    assert _lesson_snapshot(route_env, agent_id) == snapshot
    assert route_env["calls"]["send"] == 0


def test_recall_single_workbook_keeps_existing_behavior_for_unknown_filename(
        route_env, tmp_path, monkeypatch):
    run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    _install_source_record(
        route_env, run_id, lesson_id, agent_id,
        filename="shipping-rates-a.xlsx")
    lead = route_env["users"]["lead"]

    plain = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question())
    assert plain is not None
    assert plain["metadata"]["status"] == STATUS_RECALLED
    assert plain["metadata"]["lesson_id"] == lesson_id
    assert "Source workbook shipping-rates-a.xlsx." in plain["message"]

    exact = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("shipping-rates-a.xlsx"))
    assert exact is not None
    assert exact["metadata"]["status"] == STATUS_RECALLED
    assert exact["metadata"]["lesson_id"] == lesson_id
    assert "Source workbook shipping-rates-a.xlsx." in exact["message"]

    for unknown in ("shipping-rates-c.xlsx", "other-workbook.xlsx"):
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id,
            message=_source_question(unknown))
        assert result is not None
        assert result["metadata"]["status"] == STATUS_UNAVAILABLE
        assert result["metadata"]["lesson_id"] is None
        assert result["metadata"]["revision"] is None
        assert unknown not in result["message"]
        assert "shipping-rates-a.xlsx" not in result["message"]
        assert "C2" not in result["message"]
        assert "0.6" not in result["message"]
        assert "CAD" not in result["message"]
        assert "no changes were made" in result["message"].lower()


def test_recall_distinguishes_near_name_filename_punctuation(
        route_env, tmp_path, monkeypatch):
    run_a, _record_a, agent_id, lesson_a = _approved_review(
        route_env, tmp_path, monkeypatch)
    _install_source_record(
        route_env, run_a, lesson_a, agent_id,
        filename="annual-report.xlsx")
    lead = route_env["users"]["lead"]

    exact = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("annual-report.xlsx"))
    assert exact is not None
    assert exact["metadata"]["status"] == STATUS_RECALLED
    assert exact["metadata"]["lesson_id"] == lesson_a
    assert "Source workbook annual-report.xlsx." in exact["message"]

    case_only = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("ANNUAL-REPORT.XLSX"))
    assert case_only is not None
    assert case_only["metadata"]["status"] == STATUS_RECALLED
    assert case_only["metadata"]["lesson_id"] == lesson_a

    for near in ("annual_report.xlsx", "annual.report.xlsx"):
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id,
            message=_source_question(near))
        assert result is not None
        assert result["metadata"]["status"] == STATUS_UNAVAILABLE
        assert result["metadata"]["lesson_id"] is None
        assert near not in result["message"]
        assert "annual-report.xlsx" not in result["message"]
        assert "C2" not in result["message"]
        assert "CAD" not in result["message"]

    run_b, _record_b, lesson_b = _second_approved_review(
        route_env, tmp_path, monkeypatch, agent_id,
        filename="annual_report.xlsx")
    _install_source_record(
        route_env, run_b, lesson_b, agent_id,
        filename="annual_report.xlsx")
    snapshot = _lesson_snapshot(route_env, agent_id)
    for lesson_id, filename in (
        (lesson_a, "annual-report.xlsx"),
        (lesson_b, "annual_report.xlsx"),
    ):
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id,
            message=_source_question(filename))
        assert result is not None
        assert result["metadata"]["status"] == STATUS_RECALLED
        assert result["metadata"]["lesson_id"] == lesson_id
        assert f"Source workbook {filename}." in result["message"]

    unknown = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("annual.report.xlsx"))
    assert unknown is not None
    assert unknown["metadata"]["status"] == STATUS_UNAVAILABLE
    assert unknown["metadata"]["lesson_id"] is None
    assert "annual-report.xlsx" not in unknown["message"]
    assert "annual_report.xlsx" not in unknown["message"]
    assert _lesson_snapshot(route_env, agent_id) == snapshot
    assert route_env["calls"]["send"] == 0


def test_recall_matched_filename_does_not_leak_into_worksheet_matching(
        route_env, tmp_path, monkeypatch):
    run_a, _record_a, agent_id, lesson_a = _approved_review(
        route_env, tmp_path, monkeypatch)
    run_b, _record_b, lesson_b = _second_approved_review(
        route_env, tmp_path, monkeypatch, agent_id,
        filename="shipping-rates-b.xlsx", sheet_title="Rates")
    _install_source_record(
        route_env, run_a, lesson_a, agent_id,
        filename="Shipping Rates.xlsx")
    _install_source_record(
        route_env, run_b, lesson_b, agent_id,
        filename="Shipping Rates.xlsx")
    lead = route_env["users"]["lead"]

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=(
            "What freight estimate rule has my mentor approved for "
            "Rates machinery quotes in Shipping Rates.xlsx?"
        ))
    assert result is not None
    assert result["metadata"]["status"] == STATUS_RECALLED
    assert result["metadata"]["lesson_id"] == lesson_b
    assert "Source workbook Shipping Rates.xlsx." in result["message"]
    assert "on Rates," in result["message"]
    assert "on Shipping Rates," not in result["message"]


def _suffix_overlap_reviews(route_env, tmp_path, monkeypatch):
    run_a, _record_a, agent_id, lesson_a = _approved_review(
        route_env, tmp_path, monkeypatch)
    run_b, _record_b, lesson_b = _second_approved_review(
        route_env, tmp_path, monkeypatch, agent_id,
        filename="shipping-rates-b.xlsx")
    _install_source_record(
        route_env, run_a, lesson_a, agent_id, filename="rates.xlsx")
    _install_source_record(
        route_env, run_b, lesson_b, agent_id,
        filename="shipping rates.xlsx")
    return agent_id, lesson_a, lesson_b


def test_recall_contained_short_filename_is_not_an_extra_request(
        route_env, tmp_path, monkeypatch):
    agent_id, lesson_a, lesson_b = _suffix_overlap_reviews(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    for filename in ("shipping rates.xlsx", "SHIPPING RATES.XLSX"):
        result = recall_training(
            route_env["db"], user=lead, agent_id=agent_id,
            message=_source_question(filename))
        assert result is not None
        assert result["metadata"]["status"] == STATUS_RECALLED
        assert result["metadata"]["lesson_id"] == lesson_b
        assert "Source workbook shipping rates.xlsx." in result["message"]

    short = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("rates.xlsx"))
    assert short is not None
    assert short["metadata"]["status"] == STATUS_RECALLED
    assert short["metadata"]["lesson_id"] == lesson_a
    assert "Source workbook rates.xlsx." in short["message"]


@pytest.mark.parametrize("filenames", [
    "rates.xlsx and shipping rates.xlsx",
    "shipping rates.xlsx and rates.xlsx",
])
def test_recall_separate_short_filename_occurrence_remains_ambiguous(
        route_env, tmp_path, monkeypatch, filenames):
    agent_id, _lesson_a, _lesson_b = _suffix_overlap_reviews(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question(filenames))
    assert result is not None
    assert result["metadata"]["status"] == STATUS_AMBIGUOUS
    assert result["metadata"]["lesson_id"] is None
    assert "specify" in result["message"].lower()
    assert "no changes were made" in result["message"].lower()


def test_recall_prior_ambiguity_then_exact_filename_without_stale_or_writes(
        route_env, tmp_path, monkeypatch):
    setup = _two_workbook_reviews(route_env, tmp_path, monkeypatch)
    agent_id = setup["agent_id"]
    lead = route_env["users"]["lead"]
    snapshot = _lesson_snapshot(route_env, agent_id)

    first_ambiguous = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question())
    assert first_ambiguous["metadata"]["status"] == STATUS_AMBIGUOUS
    lesson_a, name_a = setup["a"]
    lesson_b, name_b = setup["b"]
    first = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question(name_a))
    assert first["metadata"]["status"] == STATUS_RECALLED
    assert first["metadata"]["lesson_id"] == lesson_a
    assert name_a in first["message"]
    assert name_b not in first["message"]

    second_ambiguous = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question())
    assert second_ambiguous["metadata"]["status"] == STATUS_AMBIGUOUS
    assert second_ambiguous["metadata"]["lesson_id"] is None
    second = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question(name_b))
    assert second["metadata"]["status"] == STATUS_RECALLED
    assert second["metadata"]["lesson_id"] == lesson_b
    assert name_b in second["message"]
    assert name_a not in second["message"]

    unknown = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("other-workbook.xlsx"))
    assert unknown["metadata"]["status"] == STATUS_UNAVAILABLE
    assert unknown["metadata"]["lesson_id"] is None
    assert "C2" not in unknown["message"]
    assert "CAD" not in unknown["message"]
    again = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question(name_a))
    assert again["metadata"]["status"] == STATUS_RECALLED
    assert again["metadata"]["lesson_id"] == lesson_a
    assert _lesson_snapshot(route_env, agent_id) == snapshot
    assert route_env["calls"]["send"] == 0


def test_recall_source_filename_ignores_lesson_metadata_and_other_scope(
        route_env, tmp_path, monkeypatch):
    from sqlalchemy.orm.attributes import flag_modified

    from core.models import AgentRegistry

    run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    _install_source_record(
        route_env, run_id, lesson_id, agent_id,
        filename="trusted-rates.xlsx")
    lead = route_env["users"]["lead"]
    db = route_env["db"]
    agent = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).one()
    config = deepcopy(agent.configuration)
    target = next(
        entry for entry in config["learning"]["log"]
        if entry.get("id") == lesson_id)
    target["source_name"] = "forged-rates.xlsx"
    target["provenance"]["guidance"]["file_name"] = "forged-rates.xlsx"
    agent.configuration = config
    flag_modified(agent, "configuration")
    db.commit()

    forged = recall_training(
        db, user=lead, agent_id=agent_id,
        message=_source_question("forged-rates.xlsx"))
    assert forged is not None
    assert forged["metadata"]["status"] == STATUS_UNAVAILABLE
    assert forged["metadata"]["lesson_id"] is None
    assert "forged-rates.xlsx" not in forged["message"]
    assert "trusted-rates.xlsx" not in forged["message"]
    assert "C2" not in forged["message"]
    assert "CAD" not in forged["message"]

    trusted = recall_training(
        db, user=lead, agent_id=agent_id,
        message=_source_question("trusted-rates.xlsx"))
    assert trusted is not None
    assert trusted["metadata"]["status"] == STATUS_RECALLED
    assert trusted["metadata"]["lesson_id"] == lesson_id
    assert "Source workbook trusted-rates.xlsx." in trusted["message"]
    assert "forged-rates.xlsx" not in trusted["message"]

    outsider = SimpleNamespace(
        id="other-user", email="other@example.com",
        tenant_id="other-tenant", workspace_id="other-workspace")
    isolated = recall_training(
        db, user=outsider, agent_id=agent_id,
        message=_source_question("trusted-rates.xlsx"))
    assert isolated is not None
    assert isolated["metadata"]["status"] != STATUS_RECALLED
    assert isolated["metadata"]["lesson_id"] is None
    assert "trusted-rates.xlsx" not in isolated["message"]
    assert "C2" not in isolated["message"]
    assert "CAD" not in isolated["message"]


@pytest.mark.parametrize("tamper", [
    "tenant_id", "workspace_id", "resource_id", "source_version",
])
def test_recall_untrusted_source_record_name_is_not_used(
        route_env, tmp_path, monkeypatch, tamper):
    run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    overrides = {
        "tenant_id": {"tenant_id": "other-tenant"},
        "workspace_id": {"workspace_id": "other-workspace"},
        "resource_id": {"resource_id": "other-resource"},
        "source_version": {"source_version": "other-version"},
    }[tamper]
    _install_source_record(
        route_env, run_id, lesson_id, agent_id,
        filename="untrusted-rates.xlsx", **overrides)
    lead = route_env["users"]["lead"]

    exact = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question("untrusted-rates.xlsx"))
    assert exact is not None
    assert exact["metadata"]["status"] == STATUS_UNAVAILABLE
    assert exact["metadata"]["lesson_id"] is None
    assert "untrusted-rates.xlsx" not in exact["message"]
    assert "C2" not in exact["message"]
    assert "CAD" not in exact["message"]

    plain = recall_training(
        route_env["db"], user=lead, agent_id=agent_id,
        message=_source_question())
    assert plain is not None
    assert plain["metadata"]["status"] == STATUS_RECALLED
    assert plain["metadata"]["lesson_id"] == lesson_id
    assert "untrusted-rates.xlsx" not in plain["message"]


@pytest.mark.parametrize("bound", [
    "under 500 lb",
    "below 500 lb",
    "less than 500 lb",
    "strictly under 500 lb",
    "under 500 pounds",
    "under 500 lb per approved training",
])
def test_recall_accepts_explicit_bound_matching_approved_maximum(
        route_env, tmp_path, monkeypatch, bound):
    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    message = (
        "What freight estimate rule has my mentor approved for "
        f"Shipping Rates machinery quotes {bound}?"
    )
    assert is_training_recall_request(message) is True

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_RECALLED
    assert result["metadata"]["agent_id"] == agent_id
    assert result["metadata"]["lesson_id"] == lesson_id
    assert result["metadata"]["revision"] == "1"
    assert "Shipping Rates" in result["message"]
    assert "machinery" in result["message"]
    assert "strictly below 500 lb" in result["message"]
    assert "not a live workbook check" in result["message"].lower()


@pytest.mark.parametrize("bound", [
    "under 600 lb",
    "under 499 lb",
    "under 500 kg",
    "under 500 lb per hour",
    "under 500",
    "under 500 lb and under 600 lb",
    "at most 500 lb",
    "up to 500 lb",
    "500 lb or less",
    "over 500 lb",
    "above 500 lb",
    "at least 500 lb",
    "between 100 and 500 lb",
])
def test_recall_rejects_mismatched_or_ambiguous_explicit_bound(
        route_env, tmp_path, monkeypatch, bound):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    message = (
        "What freight estimate rule has my mentor approved for "
        f"Shipping Rates machinery quotes {bound}?"
    )
    assert is_training_recall_request(message) is True

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]
    assert "no changes were made" in result["message"].lower()


def test_recall_explicit_bound_preserves_category_and_workspace_isolation(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    outsider = SimpleNamespace(
        id="other-user", email="other@example.com",
        tenant_id="other-tenant", workspace_id="other-workspace")

    for user, message in (
        (lead,
         "What freight estimate rule has my mentor approved for "
         "Shipping Rates parts quotes under 500 lb?"),
        (outsider,
         "What freight estimate rule has my mentor approved for "
         "Shipping Rates machinery quotes under 500 lb?"),
    ):
        result = recall_training(
            route_env["db"], user=user, agent_id=agent_id, message=message)
        assert result is not None
        assert result["metadata"]["status"] != STATUS_RECALLED
        assert result["metadata"]["lesson_id"] is None
        assert result["metadata"]["revision"] is None
        assert "C2" not in result["message"]
        assert "0.6" not in result["message"]
        assert "CAD" not in result["message"]


@pytest.mark.parametrize("bound", [
    "not under 500 lb",
    "never under 500 lb",
    "not strictly under 500 lb",
    "not below 500 lb",
    "not less than 500 lb",
    "no less than 500 lb",
    "not lower than 500 lb",
    "no fewer than 500 lb",
    "except under 500 lb",
    "excluding under 500 lb",
    "other than under 500 lb",
    "not not under 500 lb",
    "not without under 500 lb",
])
def test_recall_rejects_negated_excluded_or_inclusive_bound(
        route_env, tmp_path, monkeypatch, bound):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    message = (
        "What freight estimate rule has my mentor approved for "
        f"Shipping Rates machinery quotes {bound}?"
    )
    assert is_training_recall_request(message) is True

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]
    assert "no changes were made" in result["message"].lower()


def test_recall_rejects_negated_bound_with_read_only_instruction(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    message = (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes not under 500 lb? "
        "Read only, no changes."
    )
    assert is_training_recall_request(message) is True

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]
    assert "no changes were made" in result["message"].lower()


@pytest.mark.parametrize("message", [
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes strictly under 500 lb? Read only, no changes.",
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes below 500 lb, read only, no changes?",
    "Read only, no changes. What freight estimate rule has my mentor approved "
    "for Shipping Rates machinery quotes under 500 lb?",
])
def test_recall_affirmative_strict_bound_with_read_only_instruction(
        route_env, tmp_path, monkeypatch, message):
    _run_id, _record, agent_id, lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    assert is_training_recall_request(message) is True

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_RECALLED
    assert result["metadata"]["agent_id"] == agent_id
    assert result["metadata"]["lesson_id"] == lesson_id
    assert result["metadata"]["revision"] == "1"
    assert "freight estimate" in result["message"].lower()
    assert "strictly below 500 lb" in result["message"]


def test_recall_rejects_exclusion_far_before_bound_in_same_clause(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    message = (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes not for any amount that is "
        "under 500 lb?"
    )
    assert is_training_recall_request(message) is True

    result = recall_training(
        route_env["db"], user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_UNAVAILABLE
    assert result["metadata"]["lesson_id"] is None
    assert result["metadata"]["revision"] is None
    assert "C2" not in result["message"]
    assert "0.6" not in result["message"]
    assert "CAD" not in result["message"]
    assert "no changes were made" in result["message"].lower()


def test_recall_bound_requires_complete_compatible_unit():
    import core.chat_training_recall as recall_module

    message = (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes under 500 kg?"
    )
    _remaining, bound = recall_module._requested_bound(
        message, recall_module._normalized_words(message))
    assert bound is not None
    assert recall_module._bound_matches(
        {"maximum": "500", "unit": "kg/hour"}, bound) is False
    assert recall_module._bound_matches(
        {"maximum": "500", "unit": "kg"}, bound) is True
    assert recall_module._bound_matches(
        {"maximum": "500", "unit": "kilograms"}, bound) is True

    compound = (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes under 500 kg/hour?"
    )
    _remaining, rejected = recall_module._requested_bound(
        compound, recall_module._normalized_words(compound))
    assert rejected is recall_module._INVALID_BOUND

    per_measurement = (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes under 500 lb per hour?"
    )
    _remaining, rejected = recall_module._requested_bound(
        per_measurement, recall_module._normalized_words(per_measurement))
    assert rejected is recall_module._INVALID_BOUND

    per_approval = (
        "What freight estimate rule has my mentor approved for "
        "Shipping Rates machinery quotes under 500 lb per approved training?"
    )
    _remaining, accepted = recall_module._requested_bound(
        per_approval, recall_module._normalized_words(per_approval))
    assert accepted == (recall_module.Decimal("500"), "lb")


def test_recall_worksheet_name_with_negation_word_does_not_block_bound(
        route_env, tmp_path, monkeypatch):
    _run_id, _record, agent_id, _lesson_id = _approved_review(
        route_env, tmp_path, monkeypatch)
    _new_run_id, _new_record, lesson_id = _second_approved_review(
        route_env, tmp_path, monkeypatch, agent_id,
        filename="no-vat-rates.xlsx", sheet_title="No VAT Rates")
    lead = route_env["users"]["lead"]
    db = route_env["db"]
    message = (
        "What freight estimate rule has my mentor approved on the No VAT "
        "Rates worksheet for machinery quotes under 500 lb?"
    )
    assert is_training_recall_request(message) is True
    result = recall_training(
        db, user=lead, agent_id=agent_id, message=message)
    assert result is not None
    assert result["metadata"]["status"] == STATUS_RECALLED
    assert result["metadata"]["agent_id"] == agent_id
    assert result["metadata"]["lesson_id"] == lesson_id
    assert "No VAT Rates" in result["message"]
    assert "strictly below 500 lb" in result["message"]

    negated = (
        "What freight estimate rule has my mentor approved on the No VAT "
        "Rates worksheet for machinery quotes not under 500 lb?"
    )
    rejected = recall_training(
        db, user=lead, agent_id=agent_id, message=negated)
    assert rejected is not None
    assert rejected["metadata"]["status"] == STATUS_UNAVAILABLE
    assert rejected["metadata"]["lesson_id"] is None
    assert "No VAT Rates" not in rejected["message"]
