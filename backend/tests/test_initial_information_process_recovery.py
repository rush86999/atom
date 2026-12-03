"""Cold-process initial-question persistence; existing startup owner holds work.

Synthetic principal, controlled proposal/local file and real SQLite processes.
No canonical authentication, live model/provider or real-duration qualification.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from tests.test_assignment_launch_process_recovery import CHILD as GUIDED_CHILD
from tests.test_assignment_routes import route_env

TAIL = r'''
import api.assignment_routes as routes
from core.models import GoalRun, AuditLog
from core.task_lifecycle import open_unresolved_questions
proposal_file = Path(request_path).with_suffix('.proposals.jsonl')
proposals = []
async def proposal(context, **kwargs):
    proposals.append(os.getpid())
    with proposal_file.open('a') as file:
        file.write(json.dumps({'pid':os.getpid(),'phase':phase})+'\n')
    assert phase == 'stop_after_question_admission', 'cold re-entry reproposed'
    return {'proposal': {'proposal_kind':'clarification','reason':'Approved parameter missing',
        'clarification': {'question':'Which approved parameter should govern this task?',
            'concept':'approved_parameter','unblocks':'Preparing the requested result',
            'expected_answer_type':'text'}},
        'source':'controlled_proposal','technical_fallback':False,'errors':[]}
routes.propose_employee_work = proposal
routes._employee_llm = lambda *args: (_ for _ in ()).throw(AssertionError('No model dispatch authorized'))
def snapshot(run_id):
    record=routes._executor({'workspace_id':'ws-1','tenant_id':'tenant-1'}).lifecycle.get_task(run_id)
    assert record is not None
    return {'run_id':run_id,'question_ids':[q['question_id'] for q in open_unresolved_questions(record)],
        'status':record['assignment']['status'],'steps':len(record['assignment']['steps']),
        'idle_open':bool(record['assignment']['budget'].get('idle_open')),
        'operations':len(record['operations'])}
async def lose_finish(executor, record, prepared):
    proof=snapshot(record['run_id'])
    assert len(proof['question_ids'])==1 and proof['idle_open'] and proof['steps']==0
    print('PROCESS_PROOF '+json.dumps({'phase':phase,'pid':os.getpid(),'snapshot':proof}),flush=True)
    os._exit(79)
if phase == 'stop_after_question_admission': routes._finish_employee_objective=lose_finish
if phase == 'startup_hold':
    from core.assignment_recovery import recover_active_assignments_at_startup
    outcome=asyncio.run(recover_active_assignments_at_startup())
    with factory() as db: run_id=db.query(GoalRun).one().id
    result={'startup':outcome}
else:
    path='/api/assignments/from-objective'
    if phase.startswith('inspect'):path+='/reconcile-launch'
    with TestClient(app) as client: response=client.post(path,json=body)
    assert response.status_code==200,response.text
    run_id=response.json()['run_id'];result={'status_code':response.status_code}
proof=snapshot(run_id)
assert len(proof['question_ids'])==1 and proof['status']=='blocked' and proof['idle_open']
assert proof['steps']==0 and proof['operations']==0 and not proposals
if phase.startswith('inspect'):assert not writes,writes
with factory() as db:
    assert db.query(GoalRun).count()==1
    assert db.query(AuditLog).filter(AuditLog.id.like('assignment-launch:%')).count()==1
assert not network_attempts,network_attempts
print('PROCESS_PROOF '+json.dumps({'phase':phase,'pid':os.getpid(),'snapshot':proof,
    'result':result,'writes':writes,'proposals':proposals,'external_network_attempts':network_attempts}),flush=True)
engine.dispose()
'''
CHILD = GUIDED_CHILD.split('executions = []\n', 1)[0] + TAIL


@pytest.mark.parametrize('with_source', [False, True])
def test_initial_question_survives_process_exit_and_existing_startup_hold(route_env, tmp_path, with_source):
    body={'objective':'Prepare the requested result when governing information arrives',
        'idempotency_key':'initial-question-process','authorized_actions':['retrieve'],'use_model':False}
    if with_source:
        source=tmp_path/'authorized-context.txt';source.write_text('The approved parameter is not supplied.\n')
        body['sources']=[{'kind':'document','path':str(source)}]
    request=tmp_path/'initial-question.json';request.write_text(json.dumps(body))
    script=tmp_path/'initial-question-worker.py';script.write_text(CHILD)
    database=str(route_env['db'].get_bind().url.database)
    assert Path(database).resolve().is_relative_to(tmp_path.resolve())
    env=dict(os.environ);env.update(TESTING='1',PYTHONDONTWRITEBYTECODE='1',
        HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    evidence=None
    if os.environ.get('ATOM_INITIAL_INFORMATION_PROCESS_EVIDENCE_DIR'):
        evidence=Path(os.environ['ATOM_INITIAL_INFORMATION_PROCESS_EVIDENCE_DIR'])/('with-source' if with_source else 'no-source')
        assert evidence.resolve().is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve())
        evidence.mkdir(parents=True,exist_ok=False)
    def run(phase,expected=0):
        result=subprocess.run([sys.executable,str(script),phase,database,str(request)],
            env=env,capture_output=True,text=True,timeout=90)
        if evidence:
            (evidence/(phase+'.stdout')).write_text(result.stdout)
            (evidence/(phase+'.stderr')).write_text(result.stderr)
        assert result.returncode==expected,result.stdout+result.stderr
        rows=[json.loads(line[len('PROCESS_PROOF '):]) for line in result.stdout.splitlines() if line.startswith('PROCESS_PROOF ')]
        assert len(rows)==1,result.stdout
        if evidence:(evidence/(phase+'.json')).write_text(json.dumps(rows[0],indent=2)+'\n')
        return rows[0]
    first=run('stop_after_question_admission',79)
    inspected=run('inspect')
    boot=run('startup_hold')
    again=run('inspect_after_boot')
    rows=[first,inspected,boot,again]
    assert len({r['pid'] for r in rows})==4
    assert all(r['snapshot']['run_id']==first['snapshot']['run_id'] for r in rows)
    assert all(r['snapshot']['question_ids']==first['snapshot']['question_ids'] for r in rows)
    count=len(request.with_suffix('.proposals.jsonl').read_text().splitlines()) if request.with_suffix('.proposals.jsonl').exists() else 0
    assert count==int(with_source)
    if evidence:(evidence/'RESULT.json').write_text(json.dumps({'phase':'passed','distinct_pids':[r['pid'] for r in rows],
        'same_task_and_question':True,'controlled_proposals':count,'actual_model_calls':0,
        'read_only_inspection_writes':[],'startup_added_work':False},indent=2)+'\n')
