"""Actual process loss before task creation; no automatic proposal replay.

Reuse the retained scratch/public-router process harness. Only the new phase
adapter is supplied; the old guided proof and its original bytes stay unchanged.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.test_assignment_launch_process_recovery import CHILD as GUIDED_CHILD
from tests.test_assignment_routes import route_env

assert GUIDED_CHILD.count('executions = []\n') == 1
CHILD = GUIDED_CHILD.split('executions = []\n', 1)[0] + r'''
import api.assignment_routes as routes
from core import employee_launch_preparation as preparation
proposal_path = Path(request_path).with_suffix('.proposals.jsonl')
proposals = []
async def proposal(context, **kwargs):
    proposals.append(os.getpid())
    with proposal_path.open('a') as file:
        file.write(json.dumps({'pid':os.getpid(),'phase':phase})+'\n')
    if phase == 'stop_during_proposal':
        print('PROCESS_PROOF '+json.dumps({'phase':phase,'pid':os.getpid()}),flush=True)
        os._exit(78)
    if phase not in ('stop_after_preparation',):
        raise AssertionError('Original preparation was proposed a second time')
    return {'proposal': {'proposal_kind':'evidence_read','reason':'Read authorized note',
        'evidence_reads':[{'step_id':'evidence-1','title':'Read note',
        'source_id':context['sources'][0]['source_id']}]},
        'source':'controlled_proposal','technical_fallback':False,'errors':[]}
routes.propose_employee_work = proposal
real_mark = preparation.operations.mark_status
def mark(record_id,status,**kwargs):
    result=real_mark(record_id,status,**kwargs)
    if phase == 'stop_after_preparation' and status == preparation.operations.SUCCEEDED:
        assert result
        print('PROCESS_PROOF '+json.dumps({'phase':phase,'pid':os.getpid()}),flush=True)
        os._exit(73)
    return result
preparation.operations.mark_status=mark
path='/api/assignments/from-objective'
if phase == 'inspect': path+='/reconcile-launch'
with TestClient(app) as client:
    response=client.post(path,json=body)
assert not network_attempts, network_attempts
print('PROCESS_PROOF '+json.dumps({'phase':phase,'pid':os.getpid(),
    'status_code':response.status_code,'body':response.json(),'writes':writes,
    'proposals':proposals,'external_network_attempts':network_attempts}),flush=True)
engine.dispose()
'''


@pytest.mark.parametrize('stop_phase,exit_code', [
    ('stop_after_preparation', 73), ('stop_during_proposal', 78),
])
def test_original_preparation_survives_actual_process_loss_without_reproposal(
        route_env, tmp_path, stop_phase, exit_code):
    from core.models import GoalRun, TaskOperationRecord
    from core.employee_launch_preparation import KIND
    source = tmp_path / 'authorized-note.txt'
    source.write_text('Approved delivery window: ten days.\n')
    request = tmp_path / 'employee-original.json'
    request.write_text(json.dumps({
        'objective':'Prepare a customer delivery answer',
        'idempotency_key':'employee-process-original',
        'sources':[{'kind':'document','path':str(source)}],
        'authorized_actions':['retrieve'],'use_model':False,
    }))
    script = tmp_path / 'employee-launch-process.py'
    script.write_text(CHILD)
    database = str(route_env['db'].get_bind().url.database)
    env = dict(os.environ)
    env.update(TESTING='1',PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',
               PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    evidence = None
    if os.environ.get('ATOM_EMPLOYEE_PROCESS_EVIDENCE_DIR'):
        evidence = Path(os.environ['ATOM_EMPLOYEE_PROCESS_EVIDENCE_DIR']).resolve()/stop_phase
        assert evidence.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve())
        evidence.mkdir(parents=True,exist_ok=False)
    def run(phase,expected=0):
        result = subprocess.run([sys.executable,str(script),phase,database,str(request)],
            env=env,capture_output=True,text=True,timeout=90)
        if evidence:
            (evidence/(phase+'.stdout')).write_text(result.stdout)
            (evidence/(phase+'.stderr')).write_text(result.stderr)
        assert result.returncode == expected, result.stdout+result.stderr
        rows=[json.loads(line[len('PROCESS_PROOF '):]) for line in result.stdout.splitlines()
              if line.startswith('PROCESS_PROOF ')]
        assert len(rows)==1,result.stdout
        if evidence:(evidence/(phase+'.json')).write_text(json.dumps(rows[0],indent=2)+'\n')
        return rows[0]
    stopped=run(stop_phase,exit_code)
    with route_env['factory']() as db:
        assert db.query(GoalRun).count()==0
        ledger=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_type==KIND).one()
        assert ledger.status==('succeeded' if stop_phase=='stop_after_preparation' else 'dispatching')
    inspected=run('inspect')
    assert inspected['status_code']==503 and inspected['writes']==[] and inspected['proposals']==[]
    retried=run('retry_original')
    assert retried['status_code']==(200 if stop_phase=='stop_after_preparation' else 503),retried
    assert retried['proposals']==[]
    expected_count=1 if stop_phase=='stop_after_preparation' else 0
    with route_env['factory']() as db:assert db.query(GoalRun).count()==expected_count
    assert len(request.with_suffix('.proposals.jsonl').read_text().splitlines())==1
    assert len({stopped['pid'],inspected['pid'],retried['pid']})==3
    if evidence:
        (evidence/'RESULT.json').write_text(json.dumps({'phase':'passed','stop_phase':stop_phase,
            'distinct_pids':[stopped['pid'],inspected['pid'],retried['pid']],
            'original_proposal_calls':1,'readonly_inspection_writes':[],
            'retry_proposal_calls':0,'goal_runs':expected_count,
            'scope':'Actual exit and fresh processes over SQLite/public route, controlled proposal/synthetic principal; not model/canonical-auth/PostgreSQL proof.'},indent=2)+'\n')
