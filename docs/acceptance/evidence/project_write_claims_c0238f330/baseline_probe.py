import importlib.util
from pathlib import Path
import pytest
from core.models import User
from service_delivery.models import Project
import api.nav_stub_routes as routes
spec=importlib.util.spec_from_file_location("retained_projects",Path(__file__).with_name("retained_existing_tests.py"))
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
world=module.world

def test_unchanged_actor_can_create(world):
 client,sessions=world
 result=client.post('/api/v1/projects',json={'name':'Allowed'})
 assert result.status_code in (200,201),result.text
 with sessions() as db: assert db.query(Project).count()==1

@pytest.mark.parametrize('operation',['create','update'])
def test_actor_deactivated_after_resolution_cannot_write(world,monkeypatch,operation):
 client,sessions=world
 if operation=='update':
  with sessions() as db: db.add(Project(id='race-project',workspace_id='web-workspace',name='Peer original'));db.commit()
 original=routes._current_workspace_id
 def deactivate(db,actor):
  workspace=original(db,actor)
  with sessions() as peer:
   user=peer.get(User,'web-owner');user.is_active=False;user.status='inactive';peer.commit()
  return workspace
 monkeypatch.setattr(routes,'_current_workspace_id',deactivate)
 if operation=='create': result=client.post('/api/v1/projects',json={'name':'Forbidden'})
 else: result=client.put('/api/v1/projects/race-project',json={'name':'Forbidden'})
 with sessions() as db:
  rows=db.query(Project).all();state=[(r.id,r.name) for r in rows]
 assert result.status_code in (403,404,409),f'HTTP {result.status_code}; durable rows={state}'
 assert state==([] if operation=='create' else [('race-project','Peer original')])

def test_peer_project_change_after_lookup_is_preserved(world,monkeypatch):
 client,sessions=world
 with sessions() as db:db.add(Project(id='race-project',workspace_id='web-workspace',name='Original'));db.commit()
 original=routes._authorized_project
 def peer_update(db,project_id,actor):
  row=original(db,project_id,actor)
  with sessions() as peer:
   peer.get(Project,'race-project').name='Peer winner';peer.commit()
  return row
 monkeypatch.setattr(routes,'_authorized_project',peer_update)
 result=client.put('/api/v1/projects/race-project',json={'name':'Stale overwrite'})
 with sessions() as db: actual=db.get(Project,'race-project').name
 assert result.status_code==409 and actual=='Peer winner',f'HTTP {result.status_code}; durable name={actual}'
