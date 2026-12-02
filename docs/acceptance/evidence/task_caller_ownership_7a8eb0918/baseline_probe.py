import importlib.util
from pathlib import Path
import pytest
from sqlalchemy import select
from core.models import User, UserTask
root=Path('/private/tmp/atom-project-write-claims-20261202')
spec=importlib.util.spec_from_file_location('task_fixture',root/'backend/tests/test_nav_stub_task_crud.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
task_client=mod.task_client

def test_task_create_must_not_commit_unrelated_caller_edit(task_client):
    client,db=task_client
    user=db.get(User,'member-1');user.first_name='Unchosen caller edit'
    result=client.post('/api/v1/tasks',json={'title':'Task ownership probe'})
    with db.get_bind().connect() as fresh:
        name=fresh.execute(select(User.first_name).where(User.id=='member-1')).scalar_one()
        count=len(fresh.execute(select(UserTask.id)).all())
    print({'http':result.status_code,'persisted_unrelated_edit':name=='Unchosen caller edit','task_count':count})
    assert name=='M','Task endpoint committed an unrelated dirty caller edit'
