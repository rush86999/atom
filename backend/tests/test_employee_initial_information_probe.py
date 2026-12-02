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
    assert record['assignment']['status'] == 'waiting', record
    assert record['assignment']['steps'] == []
    assert record['assignment']['budget']['waiting_since']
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
