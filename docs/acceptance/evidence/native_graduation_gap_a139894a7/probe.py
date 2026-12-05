import json
import sqlite3
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.episode_routes import router
from core.auth import get_current_user
from core.database import get_db
from core.models import AgentRegistry, User

source, work_db, label = sys.argv[1:]
with sqlite3.connect(Path(source).as_uri() + '?mode=ro', uri=True) as old:
    with sqlite3.connect(work_db) as copied:
        old.backup(copied)
factory = sessionmaker(bind=create_engine(f'sqlite:///{work_db}'), expire_on_commit=False)
with factory() as db:
    agent = db.query(AgentRegistry).one()
    actor = db.query(User).one()
    agent_id = agent.id

def session():
    with factory() as db:
        yield db

app = FastAPI()
app.include_router(router)
app.dependency_overrides[get_db] = session
app.dependency_overrides[get_current_user] = lambda: actor
with TestClient(app) as client:
    response = client.get(f'/api/episodes/graduation/readiness/{agent_id}',
                          params={'target_maturity': 'AUTONOMOUS'})
    assert response.status_code == 200, response.status_code
    data = response.json()
    result = {key: data[key] for key in ('ready','score','episode_count','gaps')}
    result['qualification'] = data['assessment']['state']
    assert result['episode_count'] == 50 and result['ready'] is False
    assert result['gaps'] == ([] if label == 'main' else [
        'Readiness score 88.46 below required 95.00'])
    print(json.dumps(result))
