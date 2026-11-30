"""Real OS-process decision-before-wake and interrupted-claim task recovery.

Reuses the accepted information-wait server harness with a task-policy variant.
The actual GenericAgent, structured response consumer, public approval writer,
job/execution stores and bounded startup drain run. Authentication and model
transport are controlled; no live account/provider or full-app boot is claimed.
"""
import json
import time
import sqlite3

import pytest

from tests.test_agent_generic_information_wait_process import (
    _require_python, _start, _spawn, _await_health, _stop, _call, _call_disconnect, _state,
)

TASK = ('Analyse the January finance invoice expense and accounting records '
        'and summarize the reconciled totals for the finance team')
MODE = {'GENERIC_WAIT_TASK_ADMISSION': '1'}


@pytest.mark.parametrize('crash,recoverers,legacy', [('before_claim', 1, False), ('after_claim', 1, False), ('before_claim', 2, False), ('before_claim', 1, True)])
def test_actual_process_task_permission_recovery_preserves_original_identity(tmp_path, crash, recoverers, legacy):
    _require_python()
    scratch = tmp_path / ('task-permission-' + crash)
    first, port, log, _ = _start(scratch, 'task-wait.log', MODE)
    try:
        status, body = _call(port, '/api/agents/a1/run?operation_id=task-process-review',
            {'parameters': {'sync': True, 'task_input': TASK}})
        assert status == 202, body
        job_id, execution = body['data']['job_id'], body['data']['execution_id']
        waiting = _state(scratch)
        assert len(waiting['jobs']) == len(waiting['executions']) == len(waiting['waits']) == 1
        assert waiting['jobs'][0]['status'] == waiting['executions'][0]['status'] == 'waiting'
        action_id = waiting['waits'][0]['id']
        assert waiting['waits'][0]['action_type'] == 'never_autonomous_task'
        assert not (scratch / 'phase.json').exists()  # Permission precedes model work.
    finally:
        _stop(first, log, kill=True)

    if legacy:
        # Retain the old real producer shape across OS processes: only the
        # empty pre-work execution row was missing; its reserved id/receipts
        # and full original job material remain durable.
        with sqlite3.connect(scratch / 'probe.db') as db:
            removed = db.execute('DELETE FROM agent_executions WHERE id=? AND status=?',
                (execution, 'waiting'))
            assert removed.rowcount == 1

    crashing, port, log, _ = _start(scratch, 'task-decision-crash.log',
        dict(MODE, GENERIC_WAIT_CRASH=crash))
    try:
        status, _ = _call_disconnect(port, '/api/agents/approvals/' + action_id,
            {'decision': 'approved'})
        assert status is None
    finally:
        assert _stop(crashing, log, kill=False) == 17
    decided = _state(scratch)
    assert decided['waits'][0]['status'] == 'approved'
    assert not decided['waits'][0]['user_feedback']
    assert not (scratch / 'phase.json').exists()

    workers = []
    try:
        if recoverers == 1:
            workers.append(_start(scratch, 'task-startup-recovery.log',
                dict(MODE, GENERIC_WAIT_RECOVER_ACCEPTED='1')))
        else:
            gate = scratch / 'release-recovery'
            for index in range(recoverers):
                workers.append(_spawn(scratch, f'task-competing-{index}.log',
                    dict(MODE, GENERIC_WAIT_RECOVER_ACCEPTED='1',
                        GENERIC_WAIT_RECOVERY_GATE=str(gate))))
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                assert all(worker[0].poll() is None for worker in workers)
                if all((scratch / f'recovery-ready-{worker[0].pid}.json').exists() for worker in workers):
                    break
                time.sleep(0.05)
            assert all((scratch / f'recovery-ready-{worker[0].pid}.json').exists() for worker in workers)
            gate.write_text('release')
            for worker in workers:
                _await_health(*worker)
        reports = [json.loads((scratch / f'accepted-recovery-{worker[0].pid}.json').read_text())
            for worker in workers]
        assert all(report['ran'] is True for report in reports), reports
        final = _state(scratch)
        assert len(final['jobs']) == len(final['executions']) == len(final['waits']) == 1
        assert final['jobs'][0]['id'] == job_id and final['executions'][0]['id'] == execution
        if legacy:
            assert final['executions'][0]['metadata_json']['reconstructed_prework_wait'] is True
        if crash == 'before_claim':
            assert sum(report['result']['resumed'] for report in reports) == 1, reports
            assert sum(report['result']['uncertain'] for report in reports) == 0, reports
            assert final['jobs'][0]['status'] == final['executions'][0]['status'] == 'success', final
            assert json.loads((scratch / 'phase.json').read_text())['step'] == 1
        else:
            assert sum(report['result']['uncertain'] for report in reports) == 1, reports
            assert final['jobs'][0]['status'] == final['executions'][0]['status'] == 'failed', final
            assert final['jobs'][0]['result_summary']['requires_reconciliation'] is True
            assert not (scratch / 'phase.json').exists()
    finally:
        for worker in workers:
            _stop(worker[0], worker[2], kill=False)

    again, _, log, _ = _start(scratch, 'task-second-restart.log',
        dict(MODE, GENERIC_WAIT_RECOVER_ACCEPTED='1'))
    try:
        report = json.loads((scratch / f'accepted-recovery-{again.pid}.json').read_text())
        assert report['result']['resumed'] == report['result']['uncertain'] == 0, report
        assert _state(scratch)['jobs'][0]['id'] == job_id
        assert (json.loads((scratch / 'phase.json').read_text())['step']
            if (scratch / 'phase.json').exists() else 0) == (1 if crash == 'before_claim' else 0)
    finally:
        _stop(again, log, kill=False)
