"""Original proposal identity survives advanced state and a fresh OS process."""
import json, os, subprocess, sys
from pathlib import Path
import pytest
from core.models import ConversationEvent
from tests.test_conversation_learning_routes import route_env
from tests.test_conversation_learning_proposal_identity import proposal

@pytest.mark.parametrize('advanced', ['revised', 'promoted'])
def test_original_proposal_replay_preserves_advanced_state(route_env, advanced):
    env = route_env
    body = proposal(method_status='not_applicable', applies_to=['pricing'])
    first = env['client'].post('/api/conversation-learning/candidates', json=body)
    assert first.status_code == 200, first.text
    original = first.json()['candidate']; path='/api/conversation-learning/candidates/'+original['candidate_id']
    if advanced == 'revised':
        response=env['client'].post(path+'/revise',json={'thread_id':'thread-1',
            'expected_revision':original['revision'],'expected_status':original['status'],
            'proposed_lesson':'Retain the current revised guidance.','reason':'Current decision'})
    else:
        confirmed=env['client'].post(path+'/confirm',json={'thread_id':'thread-1','reviewer':'ignored',
            'expected_revision':original['revision'],'expected_status':original['status']})
        assert confirmed.status_code == 200, confirmed.text
        value=confirmed.json()
        response=env['client'].post(path+'/promote',json={'thread_id':'thread-1','reviewer':'ignored',
            'expected_revision':value['candidate']['revision'],'expected_status':value['candidate']['status'],
            'expected_digest':value['review']['digest']})
    assert response.status_code == 200, response.text
    current=response.json()['candidate'];before=env['db'].query(ConversationEvent).count()
    replay=env['client'].post('/api/conversation-learning/candidates',json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()['candidate'] == current
    assert env['db'].query(ConversationEvent).count() == before

@pytest.mark.parametrize('active', [True, False])
def test_fresh_process_reads_original_intent_with_current_authority(route_env, active, tmp_path):
    env=route_env
    created=env['client'].post('/api/conversation-learning/candidates',json=proposal())
    assert created.status_code == 200, created.text
    original=created.json()['candidate']['candidate_id']
    if not active:
        env['user'].is_active=False;env['db'].commit()
    database=str(env['db'].get_bind().url)
    backend=Path(__file__).resolve().parents[1]
    script = """
import json,socket
connect=socket.socket.connect
def local_only(sock,address):
    if isinstance(address,tuple) and address[0] not in ('127.0.0.1','localhost','::1'):
        raise AssertionError('External connection forbidden')
    return connect(sock,address)
socket.socket.connect=local_only
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from api.conversation_learning_routes import router
from core.database import get_db
from core.auth import get_current_user
from core.models import ConversationEvent
import os
engine=create_engine(os.environ['DATABASE_URL']);factory=sessionmaker(bind=engine)
def request_db():
    with factory() as db:yield db
app=FastAPI();app.include_router(router)
app.dependency_overrides[get_db]=request_db
app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id='user-1')
response=TestClient(app).get('/api/conversation-learning/proposal-intents/proposal-intent-one',
    params={'thread_id':'thread-1','agent_id':'agent-1','source_kind':'email'})
with factory() as db:count=db.query(ConversationEvent).filter(ConversationEvent.kind=='learning_candidate_created').count()
print('DURABILITY_RESULT:'+json.dumps({'status':response.status_code,
    'candidate_id':response.json().get('candidate',{}).get('candidate_id'),'created_events':count}))
engine.dispose()
"""
    child_env={key:os.environ[key] for key in ('PATH','HOME','TMPDIR') if key in os.environ}
    child_env.update(TESTING='1',DATABASE_URL=database,SECRET_KEY='synthetic-proposal-restart',
        PYTHONPATH=str(backend),PYTHON_DOTENV_DISABLED='1',ATOM_DATA_DIR=str(tmp_path/'child-data'))
    child=subprocess.run([sys.executable,'-c',script],cwd=backend,env=child_env,
        capture_output=True,text=True,timeout=90)
    assert child.returncode == 0,child.stderr[-2000:]
    result=json.loads(next(line.split(':',1)[1] for line in child.stdout.splitlines() if line.startswith('DURABILITY_RESULT:')))
    assert result['status'] == (200 if active else 403), result
    assert result['candidate_id'] == (original if active else None)
    assert result['created_events'] == 1
