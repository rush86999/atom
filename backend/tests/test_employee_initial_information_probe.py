"""Desired durable initial-information boundary, no fabricated source/effect.

Controlled proposals and the actual public router/SQLite. This is an additive
original-request goal, not a claim that the old unkeyed API promised a task.
"""
import pytest

from core.models import GoalRun
from core.task_lifecycle import open_unresolved_questions
from tests.test_assignment_routes import route_env


def _request(env, tmp_path, monkeypatch, *, with_source, keyed=True):
    calls = {'proposals': 0}
    async def proposal(_context, **_kwargs):
        calls['proposals'] += 1
        return {'proposal': {'proposal_kind': 'clarification',
            'reason': 'The approved parameter changes the requested result.',
            'clarification': {
                'question': 'What approved value should govern this task?',
                'concept': 'approved_parameter',
                'unblocks': 'Completing the requested evidence-backed result.',
                'expected_answer_type': 'text',
            }}, 'source': 'controlled_proposal', 'technical_fallback': False, 'errors': []}
    monkeypatch.setattr('api.assignment_routes.propose_employee_work', proposal)
    body = {'objective': 'Prepare an evidence-backed result using the approved parameter',
            'authorized_actions': ['retrieve'], 'use_model': False}
    if with_source:
        source = tmp_path/'authorized-context.txt'
        source.write_text('The approved parameter has not been supplied.\n')
        body['sources'] = [{'kind': 'document', 'path': str(source)}]
    if keyed:
        body['idempotency_key'] = 'initial-information-original'
    return body, calls


@pytest.mark.parametrize('with_source', [True, False])
def test_initial_missing_information_is_a_durable_wait_not_a_pre_task_dead_end(
        route_env, tmp_path, monkeypatch, with_source):
    body, calls = _request(route_env, tmp_path, monkeypatch, with_source=with_source)
    response = route_env['client'].post('/api/assignments/from-objective', json=body)
    with route_env['factory']() as db: count = db.query(GoalRun).count()
    assert (response.status_code, count) == (200, 1), {
        'status': response.status_code, 'goal_runs': count, 'body': response.json()}
    result = response.json()
    record = route_env['lifecycle'].get_task(result['run_id'])
    questions = open_unresolved_questions(record)
    assert len(questions) == 1, record
    assert record['assignment']['status'] == 'blocked', record
    assert record['assignment']['steps'] == []
    assert record['assignment']['budget']['idle_open']['started_at']
    if with_source:
        assert questions[0]['question'] == 'What approved value should govern this task?'
        assert questions[0]['concept'] == 'approved_parameter'
    else:
        assert questions[0]['concept'] == 'source_access'
        assert record['assignment']['sources'] == []  # Never invent a source to pass the planner.
    prior_calls = calls['proposals']
    replay = route_env['client'].post('/api/assignments/from-objective', json=body)
    assert replay.status_code == 200 and replay.json()['run_id'] == result['run_id'], replay.text
    assert calls['proposals'] == prior_calls
    current = route_env['lifecycle'].get_task(result['run_id'])
    assert [q['question_id'] for q in open_unresolved_questions(current)] == [questions[0]['question_id']]
    assert route_env['calls']['send'] == 0


def test_unkeyed_legacy_initial_question_stays_a_pre_effect_refusal(route_env, tmp_path, monkeypatch):
    body, _calls = _request(route_env, tmp_path, monkeypatch, with_source=True, keyed=False)
    response = route_env['client'].post('/api/assignments/from-objective', json=body)
    assert response.status_code == 409, response.text
    assert response.json()['detail']['error'] == 'employee_clarification_required'
    with route_env['factory']() as db: assert db.query(GoalRun).count() == 0
    assert route_env['calls']['send'] == 0


@pytest.mark.parametrize("with_source", [True, False])
def test_initial_question_survives_lost_post_commit_finish(route_env, tmp_path, monkeypatch, with_source):
    body, calls = _request(route_env, tmp_path, monkeypatch, with_source=with_source)
    async def lose_finish(*args, **kwargs):
        raise RuntimeError("controlled finish lost after admission")
    monkeypatch.setattr("api.assignment_routes._finish_employee_objective", lose_finish)
    with pytest.raises(RuntimeError, match="controlled finish lost"):
        route_env["client"].post("/api/assignments/from-objective", json=body)
    with route_env["factory"]() as db:
        rows = db.query(GoalRun).all()
        assert len(rows) == 1
        run_id = rows[0].id
    record = route_env["lifecycle"].get_task(run_id)
    questions = open_unresolved_questions(record)
    assert len(questions) == 1
    assert record["assignment"]["status"] == "blocked"
    assert record["assignment"]["budget"]["idle_open"]["started_at"]
    assert record["operations"] == []
    before = calls["proposals"]
    response = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert response.status_code == 200 and response.json()["run_id"] == run_id
    assert calls["proposals"] == before
    assert open_unresolved_questions(route_env["lifecycle"].get_task(run_id)) == questions
    assert route_env["calls"]["send"] == 0


def test_missing_source_wait_needs_no_model_or_fabricated_reference(route_env, tmp_path, monkeypatch):
    body, calls = _request(route_env, tmp_path, monkeypatch, with_source=False)
    body["use_model"] = True
    def unexpected_model(*args, **kwargs):
        raise AssertionError("source access question must not initialize a model")
    monkeypatch.setattr("api.assignment_routes._employee_llm", unexpected_model)
    response = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert response.status_code == 200, response.text
    assert calls["proposals"] == 0
    record = route_env["lifecycle"].get_task(response.json()["run_id"])
    assert record["assignment"]["sources"] == []
    assert record["assignment"]["steps"] == []
    assert record["operations"] == []
    from core.assignment_executor import assignment_run_projection, AssignmentError
    assert assignment_run_projection(record["assignment"]) == []
    without_question = dict(record["assignment"], initial_questions=[])
    with pytest.raises(AssignmentError, match="at least one step"):
        assignment_run_projection(without_question)
    from core.goals.goal_plan_validation import validate_goal_plan
    assert validate_goal_plan([]), "Executable goal plans must still reject empty work"
    from core.assignment_planner import validate_proposed_plan, AssignmentPlanError
    import copy
    invalid = copy.deepcopy(record["assignment"])
    invalid.pop("initial_questions", None)
    with pytest.raises(AssignmentPlanError, match="at least one authorized source"):
        validate_proposed_plan(invalid)
    from core.assignment_plan import new_step
    executable = copy.deepcopy(record["assignment"])
    executable["steps"] = [new_step(step_id="invented-read", title="Cannot read without a source", operation_type="retrieve", adapter="document.read", effect="read_only")]
    with pytest.raises(AssignmentPlanError, match="at least one authorized source"):
        validate_proposed_plan(executable)


def test_authorized_source_arrival_continues_same_task_once(route_env, tmp_path, monkeypatch):
    body, calls = _request(route_env, tmp_path, monkeypatch, with_source=False)
    response = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    question = open_unresolved_questions(route_env["lifecycle"].get_task(run_id))[0]
    source = tmp_path / "later-authorized-source.txt"
    source.write_text("The owner supplied the governing context after the task began.\n")
    arrival = {"source": {"kind": "document", "path": str(source)}, "reason": "owner supplied governing source"}
    first = route_env["client"].post(f"/api/assignments/{run_id}/sources", json=arrival)
    assert first.status_code == 200, first.text
    current = route_env["lifecycle"].get_task(run_id)
    assert open_unresolved_questions(current) == []
    settled = next(q for q in current["task_revision"]["unresolved"] if q["question_id"] == question["question_id"])
    assert settled["status"] == "resolved"
    assert len(current["assignment"]["steps"]) == 1
    assert current["assignment"]["steps"][0]["status"] == "applied"
    duplicate = route_env["client"].post(f"/api/assignments/{run_id}/sources", json=arrival)
    assert duplicate.status_code == 200 and duplicate.json()["status"] == "already_present", duplicate.text
    assert len(route_env["lifecycle"].get_assignment(run_id)["steps"]) == 1
    with route_env["factory"]() as db: assert db.query(GoalRun).count() == 1
    assert calls["proposals"] == 0
    assert route_env["calls"]["send"] == 0


def test_foreign_actor_cannot_answer_or_supply_source_for_initial_wait(route_env, tmp_path, monkeypatch):
    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=False)
    created = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    before = route_env["lifecycle"].get_task(run_id)
    qid = open_unresolved_questions(before)[0]["question_id"]
    source = tmp_path / "foreign-attempt.txt"
    source.write_text("This file grants no authority over another task.\n")
    route_env["current"]["user"] = route_env["users"]["other"]
    denied = route_env["client"].post(f"/api/assignments/{run_id}/sources", json={"source": {"kind": "document", "path": str(source)}})
    assert denied.status_code == 404, denied.text
    answer = route_env["client"].post(f"/api/assignments/{run_id}/gaps/{qid}/resolve", json={"resolution": "pretend access is granted"})
    assert answer.status_code == 404, answer.text
    assert route_env["lifecycle"].get_task(run_id) == before
    assert route_env["calls"]["send"] == 0


def test_failed_source_read_does_not_settle_initial_access_question(route_env, tmp_path, monkeypatch):
    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=False)
    created = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    initial_question = open_unresolved_questions(route_env["lifecycle"].get_task(run_id))[0]
    qid = initial_question["question_id"]
    source = tmp_path / "disappearing-source.txt"
    source.write_text("This source disappears before its read.\n")
    import core.assignment_planner as planner
    original = planner._source_step
    def disappear_after_authorization(resolved, index):
        step = original(resolved, index)
        source.unlink()
        return step
    monkeypatch.setattr(planner, "_source_step", disappear_after_authorization)
    route_env["client"].post(f"/api/assignments/{run_id}/sources", json={"source": {"kind": "document", "path": str(source)}})
    current = route_env["lifecycle"].get_task(run_id)
    questions = open_unresolved_questions(current)
    assert next(q for q in questions if q["question_id"] == qid) == initial_question
    # The executor separately records the actual failed read, scoped to its step.
    read_gaps = [q for q in questions if q["question_id"] != qid]
    assert len(read_gaps) == 1
    assert read_gaps[0]["kind"] == "missing_evidence"
    assert read_gaps[0]["concept"] == "document_resource"
    assert read_gaps[0]["step_id"] in {step["step_id"] for step in current["assignment"]["steps"]}
    assert not any(step["status"] == "applied" for step in current["assignment"]["steps"])
    assert current["assignment"]["status"] != "completed"
    assert route_env["calls"]["send"] == 0


def test_source_arrival_does_not_answer_unrelated_initial_business_fact(route_env, tmp_path, monkeypatch):
    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=True)
    created = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    qid = open_unresolved_questions(route_env["lifecycle"].get_task(run_id))[0]["question_id"]
    source = tmp_path / "additional-context.txt"
    source.write_text("Additional context does not answer the approved parameter.\n")
    added = route_env["client"].post(f"/api/assignments/{run_id}/sources", json={"source": {"kind": "document", "path": str(source)}})
    assert added.status_code == 200, added.text
    assert [q["question_id"] for q in open_unresolved_questions(route_env["lifecycle"].get_task(run_id))] == [qid]
    assert route_env["calls"]["send"] == 0


def test_cancelled_initial_wait_rejects_late_source_without_new_work(route_env, tmp_path, monkeypatch):
    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=False)
    created = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    cancelled = route_env["client"].post(f"/api/assignments/{run_id}/cancel", json={"reason": "owner withdrew task"})
    assert cancelled.status_code == 200, cancelled.text
    before = route_env["lifecycle"].get_task(run_id)
    source = tmp_path / "too-late-context.txt"
    source.write_text("Late information must not revive cancelled work.\n")
    late = route_env["client"].post(f"/api/assignments/{run_id}/sources", json={"source": {"kind": "document", "path": str(source)}})
    assert late.status_code == 409, late.text
    assert route_env["lifecycle"].get_task(run_id) == before
    assert route_env["calls"]["send"] == 0


def test_cancel_wins_during_source_answer_preparation(route_env, tmp_path, monkeypatch):
    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=False)
    created = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    source = tmp_path / "cancel-during-source.txt"
    source.write_text("Authorized source, withdrawn task.\n")
    import core.assignment_planner as planner
    original = planner._source_step
    def cancel_before_patch(resolved, index):
        step = original(resolved, index)
        route_env["executor"].cancel(run_id, reason="peer cancellation won", cancelled_by="lead-1")
        return step
    monkeypatch.setattr(planner, "_source_step", cancel_before_patch)
    response = route_env["client"].post(f"/api/assignments/{run_id}/sources", json={"source": {"kind": "document", "path": str(source)}})
    assert response.status_code == 409, response.text
    record = route_env["lifecycle"].get_task(run_id)
    assert record["assignment"]["status"] == "cancelled"
    assert record["assignment"]["steps"] == []
    assert record["operations"] == []
    assert route_env["calls"]["send"] == 0


def test_current_version_patch_cannot_adopt_work_after_cancellation(route_env, tmp_path, monkeypatch):
    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=False)
    created = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    route_env["executor"].cancel(run_id, reason="owner withdrew", cancelled_by="lead-1")
    before = route_env["lifecycle"].get_task(run_id)
    source = tmp_path / "late-current-version.txt"
    source.write_text("A fresh version number cannot override cancellation.\n")
    from core.assignment_resources import resolve_assignment_source
    from core.assignment_planner import _source_step
    from core.employee_patch import apply_plan_patch, PlanPatchError
    resolved = resolve_assignment_source(route_env["db"], route_env["users"]["lead"],
        {"kind": "document", "path": str(source)}, allow_internal=True)
    raw = _source_step(resolved, 1)
    step = {k: raw[k] for k in ("step_id", "title", "operation_type", "adapter", "depends_on", "inputs", "effect", "requires", "required") if raw.get(k) is not None}
    patch = {"patch_id": "late-source-current-version", "base_task_version": before["task_version"],
        "base_plan_revision": before["assignment"]["plan_revision"], "reason": "late information",
        "observations": [{"kind": "authorized_source_added", "resource_id": resolved["resource_id"]}],
        "invalidate_steps": [], "remove_steps": [], "add_steps": [step], "update_steps": [], "add_facts": [], "set_requires": {}}
    with pytest.raises(PlanPatchError, match="cancelled"):
        apply_plan_patch(route_env["lifecycle"], run_id, patch, rationale="late source")
    assert route_env["lifecycle"].get_task(run_id) == before
    assert route_env["calls"]["send"] == 0


def test_virtual_three_day_information_wait_preserves_active_budget(route_env, tmp_path, monkeypatch):
    import time
    from datetime import datetime
    import api.assignment_routes as routes
    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=False)
    body["budget"] = {"max_wall_seconds": 30}
    # Persisted ISO timestamps have microsecond precision. Start the virtual
    # clock on an exact CURRENT second so it agrees with persisted task start
    # times and duplicate waits cannot accrue a discarded sub-microsecond tail.
    # A historical epoch would make active elapsed time clamp to zero.
    clock = [float(int(time.time()))]
    initial_clock = clock[0]
    original_factory = routes._executor
    def executor_for_clock(run):
        executor = original_factory(run)
        executor.clock = lambda: clock[0]
        return executor
    monkeypatch.setattr(routes, "_executor", executor_for_clock)
    created = route_env["client"].post("/api/assignments/from-objective", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    clock[0] += 72 * 3600  # Virtual accounting control, not real-duration proof.
    source = tmp_path / "three-days-later.txt"
    source.write_text("The governing context is now available.\n")
    arrival = {"source": {"kind": "document", "path": str(source)}}
    response = route_env["client"].post(f"/api/assignments/{run_id}/sources", json=arrival)
    assert response.status_code == 200, response.text
    record = route_env["lifecycle"].get_task(run_id)
    assert len(record["assignment"]["steps"]) == 1
    assert record["assignment"]["steps"][0]["status"] == "applied"
    budget = record["assignment"]["budget"]
    assert abs(datetime.fromisoformat(budget["started_at"]).timestamp() - initial_clock) < 30
    paused = budget["paused_seconds"]
    assert paused >= 72 * 3600 - 1
    duplicate = route_env["client"].post(f"/api/assignments/{run_id}/sources", json=arrival)
    assert duplicate.status_code == 200 and duplicate.json()["status"] == "already_present", duplicate.text
    current = route_env["lifecycle"].get_task(run_id)
    assert current["assignment"]["budget"]["paused_seconds"] == paused
    assert len(current["assignment"]["steps"]) == 1
    assert route_env["calls"]["send"] == 0


def test_initial_source_arrival_triggers_real_adaptation_then_waits_for_next_fact(route_env, tmp_path, monkeypatch):
    """Actual advance consumer; only model output is controlled, never dispatched."""
    import api.assignment_routes as routes
    body, initial_calls = _request(route_env, tmp_path, monkeypatch, with_source=False)
    body['use_model'] = True
    adaptation_calls = []
    sentinel = object()
    monkeypatch.setattr(routes, '_employee_llm', lambda *args, **kwargs: sentinel)
    async def adaptation(context, observations, **kwargs):
        assert kwargs['llm_service'] is sentinel
        assert observations
        evidence = [item for item in context['evidence_results'] if item['status'] == 'applied']
        assert len(evidence) == 1
        assert evidence[0]['adapter'] in ('document.read', 'document.text')
        assert not context['open_obligations'], 'Settled source question must not block the consumer'
        adaptation_calls.append({'observations': len(observations), 'step_id': evidence[0]['step_id']})
        return {'source': 'model', 'technical_fallback': False, 'errors': [], 'proposal': {
            'decision': 'clarify',
            'reason': 'The evidence is available but the governing parameter is still missing.',
            'clarification': {'question': 'Which approved parameter governs the result?',
                'concept': 'approved_parameter', 'unblocks': 'Preparing the requested result'}}}
    monkeypatch.setattr(routes, 'propose_adaptation', adaptation)
    created = route_env['client'].post('/api/assignments/from-objective', json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()['run_id']
    initial = open_unresolved_questions(route_env['lifecycle'].get_task(run_id))[0]
    assert adaptation_calls == [] and initial_calls['proposals'] == 0
    source = tmp_path / 'new-governing-context.txt'
    source.write_text('Context is now available; the approved parameter still needs confirmation.\n')
    arrival = {'source': {'kind': 'document', 'path': str(source)}}
    added = route_env['client'].post(f'/api/assignments/{run_id}/sources', json=arrival)
    assert added.status_code == 200, added.text
    assert len(adaptation_calls) == 1, added.json()
    current = route_env['lifecycle'].get_task(run_id)
    questions = open_unresolved_questions(current)
    assert len(questions) == 1 and questions[0]['concept'] == 'approved_parameter'
    assert questions[0]['question_id'] != initial['question_id']
    assert any(q['question_id'] == initial['question_id'] and q['status'] == 'resolved'
               for q in current['task_revision']['unresolved'])
    assert current['assignment']['status'] == 'blocked'
    assert current['assignment']['budget']['idle_open']
    duplicate = route_env['client'].post(f'/api/assignments/{run_id}/sources', json=arrival)
    assert duplicate.status_code == 200 and duplicate.json()['status'] == 'already_present'
    assert len(adaptation_calls) == 1
    assert open_unresolved_questions(route_env['lifecycle'].get_task(run_id)) == questions
    with route_env['factory']() as db: assert db.query(GoalRun).count() == 1
    assert route_env['calls']['send'] == 0


def test_employee_research_wait_prepares_query_at_public_boundary(route_env, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    body, _ = _request(route_env, tmp_path, monkeypatch, with_source=True)

    async def proposal(_context, **_kwargs):
        return {"proposal": {"proposal_kind": "clarification", "reason": "Public guidance is needed.",
            "clarification": {"concept": "public_search_terms", "question": "Ignored model wording.",
                              "unblocks": "Finding a published service manual.", "expected_answer_type": "text"}},
            "source": "controlled_proposal", "technical_fallback": False, "errors": []}

    search = AsyncMock()
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", proposal)
    monkeypatch.setattr("integrations.mcp_service.mcp_service.web_search", search)
    client = route_env["client"]
    started = client.post("/api/assignments/from-objective", json=body)
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    question, = open_unresolved_questions(route_env["lifecycle"].get_task(run_id))
    assert question["kind"] == "external_research"
    query = "Synthetic service manual published reference"
    response = client.post(
        f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve",
        json={"resolution": query},
    )
    assert response.status_code == 200, response.text
    step, = [step for step in response.json()["assignment"]["steps"] if step["adapter"] == "external.research"]
    assert step["status"] == "awaiting_approval"
    assert step["public_search_preview"]["query"] == query
    search.assert_not_awaited()
