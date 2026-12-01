"""Real-process join of original canvas coordination and information waits.

Reuse the existing GenericAgent transport-only process harness. Authentication
is controlled; recovery/controller/registry/tool/oracle paths run normally on
scratch SQL. Three days is a controlled wait-age clock, not a real-time soak.
"""
import json
import signal
from urllib.parse import quote

from tests.test_agent_generic_information_wait_process import (
    ANSWER, _call, _query, _require_python, _start, _state, _stop,
)


def _group(scratch):
    rows = _query(scratch, "select operation_id,status,result_json from task_operation_records "
                  "where operation_type='canvas:coordination'")
    assert len(rows) == 1, rows
    return {**rows[0], 'result_json': json.loads(rows[0]['result_json'])}


def test_canvas_wait_survives_process_loss_and_answer_finishes_original_group(tmp_path):
    _require_python()
    scratch = tmp_path / 'canvas-wait-world'
    assert scratch.resolve().is_relative_to(tmp_path.resolve())
    mode = {'GENERIC_WAIT_COORDINATION': '1'}
    identity = 'agent:canvas-coordinate:canvas-process-wait-original'
    path = '/api/agent-coordination/canvas/process-canvas/coordination/operations/' + quote(identity, safe='')
    first, port, log, _ = _start(scratch, 'first-process.log', mode)
    try:
        status, response = _call(port, '/api/agent-coordination/canvas/process-canvas/coordinate', {
            'task': 'Create the closing task then summarize its result',
            'required_agents': ['a1', 'coord-second'], 'coordination_strategy': 'sequential',
            'operation_id': identity, 'expected_actor_id': 'member-1',
        })
        assert status == 200, (status, response)
        data = response['data']
        assert data['status'] == 'waiting' and data['success'] is False, data
        assert [row['status'] for row in data['agent_results']] == ['waiting', 'not_started'], data
        job_id = data['agent_results'][0]['job_id']
        before = _state(scratch)
        assert len(before['jobs']) == len(before['executions']) == len(before['waits']) == 1, before
        assert before['jobs'][0]['id'] == job_id and before['jobs'][0]['status'] == 'waiting'
        execution_id = before['executions'][0]['id']
        receipt = before['jobs'][0]['result_summary']['wait_receipt']
        assert receipt['subject']['execution_id'] == execution_id
        assert before['waits'][0]['status'] == 'pending' and before['tasks'] == []
        frozen_plan = _group(scratch)['result_json']['plan']
        assert frozen_plan['children'][0]['execution_id'] == execution_id
        assert json.loads((scratch/'phase.json').read_text())['step'] == 1
        first_pid = first.pid
    finally:
        assert _stop(first, log, kill=True) == -signal.SIGKILL
        assert first.poll() == -signal.SIGKILL

    second, port, log, _ = _start(scratch, 'second-process.log', {
        **mode, 'GENERIC_WAIT_COORDINATION_CLOCK_DAYS': '3',
    })
    try:
        assert second.pid != first_pid
        recovery = json.loads((scratch/f'recovery-{second.pid}.json').read_text())
        assert recovery['ran'] is True and recovery['result']['agent_recovered'] == 0, recovery
        pending = _state(scratch)
        assert len(pending['jobs']) == len(pending['executions']) == len(pending['waits']) == 1
        assert pending['jobs'][0]['id'] == job_id and pending['jobs'][0]['status'] == 'waiting'
        assert pending['executions'][0]['id'] == execution_id and pending['executions'][0]['status'] == 'waiting'
        assert pending['waits'][0]['status'] == 'pending' and pending['tasks'] == []
        status, waiting = _call(port, path)
        assert status == 200 and waiting['data']['status'] == 'waiting', waiting
        assert _group(scratch)['result_json']['plan'] == frozen_plan
        status, aged = _call(port, f'/api/agents/a1/jobs/{job_id}')
        assert status == 200 and aged['data']['waiting_age_seconds'] >= 3*24*3600-10, aged
        assert aged['data']['job_status'] == 'waiting'
        assert aged['data']['execution_id'] == execution_id
        assert json.loads((scratch/'phase.json').read_text())['step'] == 1
        assert _state(scratch)['tasks'] == []

        status, answer = _call(port, f'/api/agents/a1/jobs/{job_id}/answer', {
            'answer': ANSWER, 'correlation_id': receipt['correlation_id'],
        })
        assert status == 200, (status, answer)
        task_steps = [step for step in answer['data']['result'].get('steps', [])
                      if (step.get('action') or {}).get('tool') == 'tasks.create']
        assert len(task_steps) == 1 and task_steps[0]['output'].get('oracle_verified') is True, answer
        status, completed = _call(port, path)
        assert status == 200 and completed['data']['status'] == 'completed', completed
        report = completed['data']
        assert report['success'] is True and report['verification']['completion_audit_id']
        assert report['operation_id'] == identity
        assert [row['agent_id'] for row in report['agent_results']] == ['a1', 'coord-second']
        assert all(row['status'] == 'success' and row['output'] for row in report['agent_results'])
        after = _state(scratch)
        assert len(after['jobs']) == len(after['executions']) == 2, after
        assert len(after['tasks']) == 1 and after['tasks'][0]['title'] == ANSWER, after
        assert len(after['waits']) == 1 and after['waits'][0]['status'] == 'approved'
        assert _group(scratch)['result_json']['plan'] == frozen_plan
        for child, result in zip(frozen_plan['children'], report['agent_results']):
            assert result['execution_id'] == child['execution_id']
        assert report['agent_results'][0]['job_id'] == job_id
        phase = json.loads((scratch/'phase.json').read_text())
        assert phase['step'] == 4, phase
        assert 'AUTHORIZED INFORMATION ANSWER' in phase['prompts'][1] and ANSWER in phase['prompts'][1]
        assert report['agent_results'][0]['output'] in phase['prompts'][3]

        replay_status, replay = _call(port, f'/api/agents/a1/jobs/{job_id}/answer', {
            'answer': ANSWER, 'correlation_id': receipt['correlation_id'],
        })
        assert replay_status == 200 and replay['data']['already_resumed'] is True, replay
        late_status, _ = _call(port, f'/api/agents/a1/jobs/{job_id}/answer', {
            'answer': 'Different late title', 'correlation_id': receipt['correlation_id'],
        })
        assert late_status == 409
        assert json.loads((scratch/'phase.json').read_text()) == phase
        assert len(_state(scratch)['tasks']) == 1
        (tmp_path/'process-checkpoints.json').write_text(json.dumps({
            'pids': [first_pid, second.pid], 'operation_id': identity,
            'original_job_id': job_id, 'original_execution_id': execution_id,
            'controlled_wait_age_seconds': aged['data']['waiting_age_seconds'],
            'final_report': report, 'real_tool_effect_count': len(after['tasks']),
            'oracle_verified': task_steps[0]['output']['oracle_verified'],
            'first_process_exit': first.returncode,
            'model_transport_steps': phase['step'], 'replay_status': replay_status,
            'late_answer_status': late_status, 'restart_recovery': recovery,
        }, indent=2)+'\n')
    finally:
        _stop(second, log, kill=False)
