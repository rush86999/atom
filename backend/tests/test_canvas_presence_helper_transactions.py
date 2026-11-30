"""Existing presence helper preparation keeps caller SQL and notifications owned."""
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from core.models import AgentRegistry,AgentCanvasPresence,User
from core.agent_coordination import MultiAgentCanvasService
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.mark.asyncio
@pytest.mark.parametrize('finish',['commit','rollback','default'])
async def test_presence_sql_and_notification_follow_caller_confirmation(context_world,monkeypatch,finish):
    from core.database import get_db
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    db.add(AgentRegistry(id='presence-own',name='Actual hire',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a'));db.commit()
    events=[]
    async def broadcast(*args):events.append(args)
    monkeypatch.setattr('core.websockets.get_connection_manager',lambda:SimpleNamespace(broadcast_event=broadcast,AGENT_JOIN_CANVAS='join'))
    service=MultiAgentCanvasService(db);db.get(User,actor_id).first_name='Caller presence work'
    result=await service.add_agent_to_canvas('presence-own','own-canvas','t-a',commit=finish=='default')
    assert result=={'status':'joined','agent_id':'presence-own','canvas_id':'own-canvas','role':'collaborator'}
    with Session(engine) as fresh:
        assert fresh.query(AgentCanvasPresence).count()==(1 if finish=='default' else 0)
        assert fresh.get(User,actor_id).first_name==('Caller presence work' if finish=='default' else 'Ada')
    if finish=='default':assert len(events)==1
    else:
        assert events==[]
        assert await service.broadcast_agent_join_to_canvas('presence-own','own-canvas','t-a','collaborator') is False
        assert events==[]
        getattr(db,finish)()
        with Session(engine) as fresh:
            assert fresh.query(AgentCanvasPresence).count()==(1 if finish=='commit' else 0)
            assert fresh.get(User,actor_id).first_name==('Caller presence work' if finish=='commit' else 'Ada')
        assert await service.broadcast_agent_join_to_canvas('presence-own','own-canvas','t-a','collaborator') is (finish=='commit')
        assert len(events)==(1 if finish=='commit' else 0)
    if events:
        assert events[0][2]['agent_name']=='Actual hire'
        assert events[0][0]=='tenant:t-a:canvas:own-canvas'


@pytest.mark.asyncio
async def test_shared_connection_echo_never_publishes_pending_presence(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from core.models import Base,Canvas
    engine=create_engine('sqlite://',poolclass=StaticPool)
    Base.metadata.create_all(engine)
    events=[]
    async def broadcast(*args):events.append(args)
    monkeypatch.setattr('core.websockets.get_connection_manager',lambda:SimpleNamespace(broadcast_event=broadcast,AGENT_JOIN_CANVAS='join'))
    with Session(engine) as db:
        db.add_all([Canvas(id='memory-canvas',name='Memory',tenant_id='t-a',workspace_id='ws-a',created_by='actor'),
            AgentRegistry(id='memory-agent',name='Memory agent',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a')]);db.commit()
        service=MultiAgentCanvasService(db)
        await service.add_agent_to_canvas('memory-agent','memory-canvas','t-a',commit=False)
        # Another ORM Session on StaticPool can see this uncommitted row; that
        # is not confirmation of durability and must never publish a join.
        assert await service.broadcast_agent_join_to_canvas('memory-agent','memory-canvas','t-a','collaborator') is False
        assert events==[]
        db.rollback()
    engine.dispose()
