"""Actual exited-process admission, read-only successor and existing boot owner.

Only synthetic principal overrides/local files. No canonical auth/browser or
provider qualification. Child processes cannot connect to external hosts.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

from tests.test_assignment_launch_receipt_contract import _counts, _request
from tests.test_assignment_routes import route_env


CHILD = r'''
import asyncio, json, os, socket, sys
from pathlib import Path
phase, database, request_path = sys.argv[1:]
network_attempts = []
original_connect = socket.socket.connect
original_lookup = socket.getaddrinfo
def permitted(host):
    return host in ('localhost', '127.0.0.1', '::1', None)
def lookup(host, *args, **kwargs):
    if not permitted(host):
        network_attempts.append('external_dns')
        raise AssertionError('External networking forbidden in process proof')
    return original_lookup(host, *args, **kwargs)
def connect(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6) and not permitted(address[0]):
        network_attempts.append('external_connect')
        raise AssertionError('External networking forbidden in process proof')
    return original_connect(sock, address)
socket.getaddrinfo = lookup
socket.socket.connect = connect

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from fastapi import FastAPI
from fastapi.testclient import TestClient
from core.auth import get_current_user
import core.database as database_module
from core.database import get_db
from core.models import User
from core.assignment_executor import AssignmentExecutor
from api.assignment_routes import router

engine = create_engine('sqlite:///' + database)
factory = sessionmaker(bind=engine, expire_on_commit=False)
database_module.get_db_session = factory
writes = []
@event.listens_for(engine, 'before_cursor_execute')
def observe(conn, cursor, statement, parameters, context, executemany):
    kind = statement.lstrip().split(None, 1)[0].upper()
    if kind in ('INSERT','UPDATE','DELETE','REPLACE','CREATE','DROP','ALTER'):
        writes.append(kind)

with factory() as db:
    principal = db.get(User, 'lead-1')
app = FastAPI()
app.include_router(router)
def owned_session():
    with factory() as db:
        yield db
app.dependency_overrides[get_db] = owned_session
app.dependency_overrides[get_current_user] = lambda: principal
body = json.loads(Path(request_path).read_text())
executions = []
real_execute = AssignmentExecutor.execute

async def execute(executor, run_id, **kwargs):
    executions.append(run_id)
    if phase == 'stop_after_admission':
        print('PROCESS_PROOF ' + json.dumps({'phase':phase, 'run_id':run_id, 'pid':os.getpid()}), flush=True)
        os._exit(73)
    if phase == 'inspect':
        raise AssertionError('Original inspection attempted dispatch')
    return await real_execute(executor, run_id, **kwargs)
AssignmentExecutor.execute = execute

if phase in ('stop_after_admission', 'inspect'):
    with TestClient(app) as client:
        response = client.post('/api/assignments' if phase == 'stop_after_admission'
                               else '/api/assignments/reconcile-launch', json=body)
    result = {'status_code':response.status_code, 'body':response.json()}
else:
    from core.assignment_recovery import recover_active_assignments_at_startup
    result = {'recovered':asyncio.run(recover_active_assignments_at_startup())}
assert not network_attempts, network_attempts
print('PROCESS_PROOF ' + json.dumps({'phase':phase, 'pid':os.getpid(),
      'result':result, 'executions':executions, 'writes':writes,
      'external_network_attempts':network_attempts}), flush=True)
engine.dispose()
'''


def test_exited_original_is_inspected_then_existing_boot_owner_completes_once(
        route_env, tmp_path):
    body = _request(tmp_path)
    request_path = tmp_path / 'original-launch.json'
    request_path.write_text(json.dumps(body))
    child = tmp_path / 'launch-process.py'
    child.write_text(CHILD)
    database = str(route_env['db'].get_bind().url.database)
    record_root = None
    if os.environ.get('ATOM_ASSIGNMENT_PROCESS_EVIDENCE_DIR'):
        record_root = Path(os.environ['ATOM_ASSIGNMENT_PROCESS_EVIDENCE_DIR']).resolve()
        assert record_root.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve())
        record_root.mkdir(parents=True, exist_ok=False)
    environment = dict(os.environ)
    environment['TESTING'] = '1'
    environment['PYTHONDONTWRITEBYTECODE'] = '1'
    environment['HF_HUB_OFFLINE'] = '1'
    environment['TRANSFORMERS_OFFLINE'] = '1'
    environment['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])

    def run(phase, expected=0):
        result = subprocess.run([sys.executable, str(child), phase, database, str(request_path)],
                                env=environment, capture_output=True, text=True, timeout=90)
        (tmp_path / (phase + '.stdout')).write_text(result.stdout)
        (tmp_path / (phase + '.stderr')).write_text(result.stderr)
        if record_root is not None:
            (record_root / (phase + '.stdout')).write_text(result.stdout)
            (record_root / (phase + '.stderr')).write_text(result.stderr)
        assert result.returncode == expected, result.stdout + result.stderr
        rows = [json.loads(line[len('PROCESS_PROOF '):]) for line in result.stdout.splitlines()
                if line.startswith('PROCESS_PROOF ')]
        assert len(rows) == 1, result.stdout
        if record_root is not None:
            (record_root / (phase + '.json')).write_text(json.dumps(rows[0], indent=2) + '\n')
        return rows[0]

    stopped = run('stop_after_admission', expected=73)
    assert _counts(route_env) == (1, 1, 1)
    assert not list(tmp_path.rglob('*.pptx'))
    inspected = run('inspect')
    assert inspected['pid'] != stopped['pid']
    assert inspected['writes'] == [] and inspected['executions'] == []
    assert inspected['result']['status_code'] == 200
    assert inspected['result']['body']['run_id'] == stopped['run_id']
    assert inspected['result']['body']['assignment']['assignment']['status'] == 'planned'

    recovered = run('recover')
    assert recovered['pid'] not in (stopped['pid'], inspected['pid'])
    assert recovered['executions'] == [stopped['run_id']]
    assert recovered['result']['recovered'][0]['assignment']['status'] == 'completed'
    artifacts = list(tmp_path.rglob('*.pptx'))
    assert len(artifacts) == 1
    original_bytes = artifacts[0].read_bytes()
    assert _counts(route_env) == (1, 1, 1)

    second = run('second_boot')
    assert second['pid'] not in (stopped['pid'], inspected['pid'], recovered['pid'])
    assert second['executions'] == [] and second['writes'] == []
    assert second['result']['recovered'] == []
    assert list(tmp_path.rglob('*.pptx')) == artifacts
    assert artifacts[0].read_bytes() == original_bytes
    assert _counts(route_env) == (1, 1, 1)
    if record_root is not None:
        (record_root / 'RESULT.json').write_text(json.dumps({
            'phase': 'passed', 'run_id': stopped['run_id'],
            'distinct_pids': [stopped['pid'], inspected['pid'], recovered['pid'], second['pid']],
            'goal_run_audit_counts': list(_counts(route_env)), 'presentation_files': len(artifacts),
            'inspection_sql_writes': inspected['writes'], 'second_boot_sql_writes': second['writes'],
            'recovery_executions': recovered['executions'], 'second_boot_executions': second['executions'],
            'scope': 'Synthetic SQLite actual exited process and fresh ordinary startup owner; not canonical auth/browser/provider/PostgreSQL',
        }, indent=2) + '\n')
