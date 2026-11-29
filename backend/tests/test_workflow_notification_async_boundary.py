"""Owned workflow persistence must not prevent another coroutine's commit."""
import asyncio
import threading
from contextlib import contextmanager
from core.notification_service import NotificationService

ARGS=dict(user_id='owner',workspace_id='workspace',tenant_id='tenant',
          operation_id='notification-operation',title='Synthetic title',message='Synthetic message')


def test_owned_session_does_not_block_event_loop_and_is_created_on_worker(monkeypatch):
    loop_thread=threading.get_ident();progress=threading.Event();sessions=[]
    @contextmanager
    def owned_session():
        session=object();sessions.append((session,threading.get_ident()))
        yield session
    monkeypatch.setattr('core.database.SessionLocal',owned_session)
    def persist(self,**kwargs):
        allowed_progress=progress.wait(0.5)
        return {'success':allowed_progress,'thread':threading.get_ident(),'session':self.db}
    monkeypatch.setattr(NotificationService,'_persist_workflow_notification',persist)
    service=NotificationService()
    async def scenario():
        async def release():
            await asyncio.sleep(0)
            progress.set()
        delivered,released=await asyncio.gather(service.send_workflow_notification(**ARGS),release())
        return delivered
    result=asyncio.run(scenario())
    assert result['success'] is True,'synchronous persistence prevented the other coroutine from completing'
    assert result['thread']!=loop_thread
    assert sessions==[(result['session'],result['thread'])]
    assert service.db is None


def test_caller_owned_session_stays_on_its_original_thread(monkeypatch):
    session=object();thread=threading.get_ident();service=NotificationService(db_session=session)
    def persist(self,**kwargs):
        assert self.db is session and threading.get_ident()==thread
        return {'success':True}
    monkeypatch.setattr(NotificationService,'_persist_workflow_notification',persist)
    assert asyncio.run(service.send_workflow_notification(**ARGS))['success'] is True
