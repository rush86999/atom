import importlib.util
from pathlib import Path
from core.models import UserTask, AuditLog
root=Path('/private/tmp/atom-project-write-claims-20261202')
spec=importlib.util.spec_from_file_location('task_fixture',root/'backend/tests/test_nav_stub_task_crud.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);task_client=m.task_client

def test_same_original_operation_must_not_create_two_tasks(task_client):
    client,db=task_client
    body={'title':'One original task','operation_id':'task-original-controlled-probe'}
    first=client.post('/api/v1/tasks',json=body)
    second=client.post('/api/v1/tasks',json=body)
    assert first.status_code==second.status_code==200
    ids=[first.json()['task']['id'],second.json()['task']['id']]
    count=db.query(UserTask).count()
    print({'http':[first.status_code,second.status_code],'same_original':True,'same_task':ids[0]==ids[1],'task_rows':count})
    assert count==1 and ids[0]==ids[1], 'The same original operation created a second task'


def test_stale_visible_task_cannot_overwrite_peer_change(task_client):
    client,db=task_client
    first=client.post('/api/v1/tasks',json={'title':'Original task'}).json()['task']
    identity=first['id']
    peer=client.put('/api/v1/tasks/'+identity,json={'title':'Peer winner'})
    assert peer.status_code==200
    stale=client.put('/api/v1/tasks/'+identity,json={'title':'Stale overwrite','expected_task':first,'operation_id':'task-stale-controlled-probe'})
    db.expire_all();name=db.get(UserTask,identity).title
    print({'http':stale.status_code,'peer_preserved':name=='Peer winner'})
    assert stale.status_code==409 and name=='Peer winner','A stale visible task overwrote the peer winner'
