"""Desired exact-operation contract, baseline feature-gap probes."""
import importlib.util
from pathlib import Path
from service_delivery.models import Project
spec=importlib.util.spec_from_file_location('retained_project_operation_world',Path(__file__).with_name('retained_existing_tests.py'))
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
world=module.world

def test_distinct_operations_can_create_distinct_projects(world):
    client,sessions=world
    one=client.post('/api/v1/projects',json={'name':'First','operation_id':'project-positive-one'})
    two=client.post('/api/v1/projects',json={'name':'Second','operation_id':'project-positive-two'})
    assert one.status_code==two.status_code==200
    with sessions() as db: assert db.query(Project).count()==2

def test_same_operation_reconciles_original_project(world):
    client,sessions=world
    payload={'name':'One durable project','operation_id':'project-replay-original'}
    one=client.post('/api/v1/projects',json=payload)
    two=client.post('/api/v1/projects',json=payload)
    with sessions() as db: count=db.query(Project).count()
    assert one.status_code==two.status_code==200
    assert one.json()['project']['id']==two.json()['project']['id'] and count==1, f'project count={count}'

def test_changed_material_cannot_reuse_original_operation(world):
    client,sessions=world
    assert client.post('/api/v1/projects',json={'name':'Original','operation_id':'project-material-original'}).status_code==200
    result=client.post('/api/v1/projects',json={'name':'Changed','operation_id':'project-material-original'})
    with sessions() as db: names=[row.name for row in db.query(Project).all()]
    assert result.status_code==409 and names==['Original'], f'HTTP {result.status_code}; names={names}'
