"""Failure-first public Canvas context controls; scratch SQL, no model calls."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from tests.test_skill_package_delete_truth import scratch
from core.models import Canvas, CanvasAudit, CanvasContext, User
from core.auth import get_current_user
from core.database import get_db
from services.canvas_context_service import CanvasContextService
from api import canvas_routes

@pytest.fixture
def context_world(scratch):
    db, actor, peer, _, engine=scratch
    db.add_all([
        Canvas(id='own-canvas',tenant_id='t-a',workspace_id='ws-a',created_by=actor.id,name='Own',canvas_type='document',status='active',content={'value':'Original'}),
        Canvas(id='peer-canvas',tenant_id='t-b',workspace_id='ws-b',created_by=peer.id,name='Peer',canvas_type='document',status='active',content={'value':'Peer'}),
        CanvasAudit(id='own-create',canvas_id='own-canvas',tenant_id='t-a',user_id=actor.id,canvas_type='document',action_type='create',details_json={'content':{'value':'Original'}}),
        CanvasAudit(id='peer-create',canvas_id='peer-canvas',tenant_id='t-b',user_id=peer.id,canvas_type='document',action_type='create',details_json={'content':{'value':'Peer'}}),
        CanvasContext(id='own-context',canvas_id='own-canvas',tenant_id='t-a',canvas_type='document',user_id=actor.id,agent_id=None,current_state={'value':'Original'},user_corrections=[]),
    ]);db.commit()
    app=FastAPI();app.include_router(canvas_routes.router)
    app.dependency_overrides[get_current_user]=lambda:actor
    app.dependency_overrides[get_db]=lambda:db
    with TestClient(app) as client:yield client,engine,actor.id

@pytest.mark.parametrize('kind',['state','correction'])
@pytest.mark.parametrize('change',[None,{'is_active':False},{'status':'suspended'},{'tenant_id':'reassigned-account'}])
def test_public_context_write_rechecks_authority_before_commit(context_world,monkeypatch,kind,change):
    client,engine,actor_id=context_world
    original=CanvasContextService.get_context;changed=[]
    def resolve_then_revoke(self,*args,**kwargs):
        context=original(self,*args,**kwargs)
        if change and not changed:
            with Session(engine) as peer:
                peer.execute(update(User).where(User.id==actor_id).values(**change));peer.commit()
            changed.append(True)
        return context
    monkeypatch.setattr(CanvasContextService,'get_context',resolve_then_revoke)
    if kind=='state':response=client.put('/api/canvas/own-canvas/context/state',json={'state_update':{'value':'Unauthorized replacement'}})
    else:response=client.post('/api/canvas/own-canvas/context/correction',json={'original_action':{'value':'Original'},'corrected_action':{'value':'Unverified lesson'},'context_info':'Synthetic manual correction'})
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        if change:
            actor=fresh.get(User,actor_id)
            assert all(getattr(actor,k)==v for k,v in change.items())
            assert response.status_code in (401,403,404,409),(response.status_code,response.json(),row.current_state,row.user_corrections)
            assert row.current_state=={'value':'Original'} and row.user_corrections==[]
        else:
            assert response.status_code==200,response.text
            if kind=='state':assert row.current_state=={'value':'Unauthorized replacement'}
            else:assert len(row.user_corrections)==1

@pytest.mark.parametrize('canvas_id',['own-canvas','peer-canvas'])
def test_public_context_creation_requires_its_durable_canvas(context_world,canvas_id):
    client,engine,actor_id=context_world
    response=client.post('/api/canvas/'+canvas_id+'/context',json={'canvas_type':'document','initial_state':{'value':'New'}})
    with Session(engine) as fresh:
        row=fresh.query(CanvasContext).filter(CanvasContext.canvas_id==canvas_id,CanvasContext.user_id==actor_id).first()
        if canvas_id=='peer-canvas':
            assert response.status_code in (403,404),(response.status_code,response.json(),row.id if row else None)
            assert row is None
        else:assert response.status_code==200,response.text

@pytest.mark.parametrize('kind',['state','correction'])
def test_peer_context_edit_wins_the_exact_material_claim(context_world,monkeypatch,kind):
    client,engine,_=context_world
    original=CanvasContextService.get_context;changed=[]
    def resolve_then_edit(self,*args,**kwargs):
        context=original(self,*args,**kwargs)
        if not changed:
            with Session(engine) as peer:
                peer.execute(update(CanvasContext).where(CanvasContext.id=='own-context').values(current_state={'peer':'winner'}));peer.commit()
            changed.append(True)
        return context
    monkeypatch.setattr(CanvasContextService,'get_context',resolve_then_edit)
    response=(client.put('/api/canvas/own-canvas/context/state',json={'state_update':{'value':'loser'}}) if kind=='state'
        else client.post('/api/canvas/own-canvas/context/correction',json={'original_action':{'value':'Original'},'corrected_action':{'value':'loser'}}))
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        assert row.current_state=={'peer':'winner'} and row.user_corrections==[]

@pytest.mark.parametrize('flushed',[False,True])
def test_caller_work_is_not_committed_or_rolled_back(context_world,flushed):
    client,engine,actor_id=context_world
    db=client.app.dependency_overrides[get_db]()
    actor=db.get(User,actor_id);actor.first_name='Caller-owned edit'
    if flushed:db.flush()
    response=client.put('/api/canvas/own-canvas/context/state',json={'state_update':{'value':'Must not commit'}})
    assert response.status_code==409,response.text
    assert actor.first_name=='Caller-owned edit'
    if not flushed:assert actor in db.dirty
    with Session(engine) as fresh:assert fresh.get(User,actor_id).first_name=='Ada'
    db.commit()
    with Session(engine) as fresh:
        assert fresh.get(User,actor_id).first_name=='Caller-owned edit'
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'Original'}


def test_new_context_and_initial_state_have_one_commit(context_world):
    from sqlalchemy import event
    client,engine,_=context_world;db=client.app.dependency_overrides[get_db]()
    db.delete(db.get(CanvasContext,'own-context'));db.commit()
    commits=[]
    def committed(session):commits.append(True)
    event.listen(db,'after_commit',committed)
    try:
        response=client.post('/api/canvas/own-canvas/context',json={'canvas_type':'document','initial_state':{'value':'Initial'}})
        assert response.status_code==200,response.text
        assert len(commits)==1
    finally:event.remove(db,'after_commit',committed)
    with Session(engine) as fresh:
        rows=fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').all()
        assert len(rows)==1 and rows[0].current_state=={'value':'Initial'}


def test_context_appearing_before_creation_claim_is_preserved(context_world,monkeypatch):
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    db.delete(db.get(CanvasContext,'own-context'));db.commit()
    original=CanvasContextService.get_context;appeared=[]
    def miss_then_peer(self,*args,**kwargs):
        context=original(self,*args,**kwargs)
        if context is None and not appeared:
            with Session(engine) as peer:
                peer.add(CanvasContext(id='peer-won-context',canvas_id='own-canvas',tenant_id='t-a',canvas_type='document',user_id=actor_id,current_state={'peer':'winner'}));peer.commit()
            appeared.append(True)
        return context
    monkeypatch.setattr(CanvasContextService,'get_context',miss_then_peer)
    response=client.post('/api/canvas/own-canvas/context',json={'canvas_type':'document','initial_state':{'value':'loser'}})
    assert response.status_code==409,response.text
    with Session(engine) as fresh:
        rows=fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').all()
        assert len(rows)==1 and rows[0].id=='peer-won-context' and rows[0].current_state=={'peer':'winner'}


def test_correction_cannot_commit_training_after_its_authority_transaction(context_world,monkeypatch):
    """Real SQL learning row, controlled model/journal leaves; no inference."""
    from sqlalchemy import event
    from core.models import AgentRegistry,AgentFeedback
    import core.agent_learning_enhanced as learning
    import core.autonomy_policy as autonomy
    import core.student_learning_service as lessons
    import core.incident_eval_service as incidents
    import core.correction_reflection_service as reflection
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    db.add(AgentRegistry(id='context-agent',name='Own context agent',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a'))
    db.get(CanvasContext,'own-context').agent_id='context-agent';db.commit()
    monkeypatch.setattr(learning,'AgentLearningEnhanced',lambda session:object())
    monkeypatch.setattr(autonomy,'reset_autonomy_cycle',lambda *args,**kwargs:True)
    async def no_inference(*args,**kwargs):return None
    monkeypatch.setattr(lessons,'distill_and_journal_correction',no_inference)
    monkeypatch.setattr(incidents,'generate_from_correction',lambda *args,**kwargs:None)
    monkeypatch.setattr(reflection,'reflect_on_correction',lambda *args,**kwargs:None)
    commits=[]
    def committed(session):
        with Session(engine) as peer:
            count=peer.query(AgentFeedback).filter(AgentFeedback.agent_id=='context-agent').count()
            commits.append(count)
            if len(commits)==1:
                peer.execute(update(User).where(User.id==actor_id).values(is_active=False));peer.commit()
    event.listen(db,'after_commit',committed)
    try:
        response=client.post('/api/canvas/own-canvas/context/correction',json={'original_action':{'content':'Original'},'corrected_action':{'content':'Corrected'},'context_info':'Synthetic manual correction'})
        assert response.status_code in (200,503),response.text
    finally:event.remove(db,'after_commit',committed)
    with Session(engine) as fresh:
        assert not fresh.get(User,actor_id).is_active
        final=fresh.query(AgentFeedback).filter(AgentFeedback.agent_id=='context-agent').count()
        assert final==1,'The ordinary correction must retain its real learning record, not drop training to pass.'
        assert commits and commits[0]==final,('Training escaped the admitted authority transaction',commits,final)

@pytest.mark.parametrize('binding',['own-agent','foreign-agent','missing-agent'])
def test_context_creation_requires_actual_agent_binding(context_world,binding):
    from core.models import AgentRegistry,AgentFeedback
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    db.delete(db.get(CanvasContext,'own-context'))
    db.add_all([AgentRegistry(id='own-agent',name='Own',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a'),
        AgentRegistry(id='foreign-agent',name='Peer',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-b',workspace_id='ws-b')]);db.commit()
    response=client.post('/api/canvas/own-canvas/context',json={'canvas_type':'document','agent_id':binding})
    with Session(engine) as fresh:
        rows=fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas',CanvasContext.user_id==actor_id).all()
        if binding=='own-agent':
            assert response.status_code==200,response.text
            assert len(rows)==1 and rows[0].agent_id==binding
        else:
            assert response.status_code in (403,404),(response.status_code,response.json(),[(r.id,r.agent_id) for r in rows])
            assert rows==[]
        assert fresh.query(AgentFeedback).count()==0

@pytest.mark.parametrize('peer_change',[{'workspace_id':'peer-workspace'},{'status':'paused'}])
def test_agent_change_while_claiming_binding_preserves_peer(context_world,monkeypatch,peer_change):
    from core.models import AgentRegistry
    import core.agent_access as access
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    db.delete(db.get(CanvasContext,'own-context'))
    db.add(AgentRegistry(id='own-agent',name='Own',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a'));db.commit()
    original=access.scoped_agent_for_scope;changed=[]
    def resolve_then_move(*args,**kwargs):
        agent=original(*args,**kwargs)
        if agent is not None and not changed:
            with Session(engine) as peer:
                peer.execute(update(AgentRegistry).where(AgentRegistry.id=='own-agent').values(**peer_change));peer.commit()
            changed.append(True)
        return agent
    monkeypatch.setattr(access,'scoped_agent_for_scope',resolve_then_move)
    response=client.post('/api/canvas/own-canvas/context',json={'canvas_type':'document','agent_id':'own-agent'})
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:
        row=fresh.get(AgentRegistry,'own-agent');assert all(getattr(row,k)==v for k,v in peer_change.items())
        assert fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas',CanvasContext.user_id==actor_id).count()==0


def test_local_derived_learning_is_in_the_original_correction_commit(context_world,monkeypatch):
    """Real primary/incident/draft/lesson/epoch SQL; only model leaf controlled."""
    from sqlalchemy import event
    from core.models import AgentRegistry,AgentFeedback,IncidentEval,Playbook
    import core.student_learning_service as lessons
    import core.playbook_service as playbooks
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    db.add(AgentRegistry(id='derived-agent',name='Derived',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a',configuration={'capability_maturities':{'canvas_edit':'autonomous'},'capability_stats':{'canvas_edit':{'verified_success':27}}}))
    db.get(CanvasContext,'own-context').agent_id='derived-agent';db.commit()
    async def no_inference(*args,**kwargs):return None
    monkeypatch.setattr(lessons,'distill_and_journal_correction',no_inference)
    monkeypatch.setattr(playbooks,'_shared_embedding_backend',lambda:None)
    snapshots=[]
    def committed(session):
        with Session(engine) as fresh:
            agent=fresh.get(AgentRegistry,'derived-agent')
            snapshots.append({'feedback':fresh.query(AgentFeedback).count(),'incidents':fresh.query(IncidentEval).count(),'drafts':fresh.query(Playbook).count(),'config':agent.configuration})
    event.listen(db,'after_commit',committed)
    try:
        response=client.post('/api/canvas/own-canvas/context/correction',json={'original_action':{'content':'Old value'},'corrected_action':{'content':'New value'},'context_info':'Keep the corrected wording'})
        assert response.status_code==200,response.text
    finally:event.remove(db,'after_commit',committed)
    assert len(snapshots)==1,snapshots
    first=snapshots[0]
    assert first['feedback']==first['incidents']==first['drafts']==1,first
    assert first['config']['capability_maturities']['canvas_edit']=='student'
    assert first['config']['capability_stats']['canvas_edit']['verified_success']==27
    assert first['config']['learning']['log'],first


@pytest.mark.parametrize('commit',[True,False])
@pytest.mark.parametrize('failure_at',['incident','reflection','journal'])
def test_derived_learning_failure_rolls_back_the_entire_local_unit(context_world,monkeypatch,failure_at,commit):
    from copy import deepcopy
    from core.models import AgentRegistry,AgentFeedback,IncidentEval,Playbook
    import core.incident_eval_service as incidents
    import core.correction_reflection_service as reflection
    import core.student_learning_service as lessons
    import core.playbook_service as playbooks
    client,engine,actor_id=context_world;db=client.app.dependency_overrides[get_db]()
    initial={'capability_maturities':{'canvas_edit':'autonomous'},'capability_stats':{'canvas_edit':{'verified_success':27}},'peer':{'keep':True}}
    db.add(AgentRegistry(id='rollback-derived',name='Rollback',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a',configuration=deepcopy(initial)))
    db.get(CanvasContext,'own-context').agent_id='rollback-derived';db.commit()
    monkeypatch.setattr(playbooks,'_shared_embedding_backend',lambda:None)
    module,attribute={'incident':(incidents,'generate_from_correction'),'reflection':(reflection,'reflect_on_correction'),'journal':(lessons,'journal_standing_lesson_entry')}[failure_at]
    original=getattr(module,attribute);called=[]
    def prepare_then_fail(*args,**kwargs):
        result=original(*args,**kwargs);called.append(result)
        raise RuntimeError('Controlled derived SQL failure')
    monkeypatch.setattr(module,attribute,prepare_then_fail)
    service=CanvasContextService(db,tenant_id='t-a')
    if commit:
        from core.canvas_authority import CanvasAuthorityError
        with pytest.raises(CanvasAuthorityError) as refusal:
            service.record_user_correction('own-canvas',actor_id,{'content':'Old value'},{'content':'New value'})
        assert refusal.value.status_code==409
        assert refusal.value.code=='AGENT_TRANSACTION_ROLLED_BACK'
        assert 'Controlled derived SQL failure' not in str(refusal.value)
    else:
        with pytest.raises(RuntimeError,match='Controlled derived SQL failure'):
            service.record_user_correction('own-canvas',actor_id,{'content':'Old value'},{'content':'New value'},commit=False)
    assert called
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').user_corrections==[]
        assert fresh.query(AgentFeedback).count()==0
        assert fresh.query(IncidentEval).count()==0
        assert fresh.query(Playbook).count()==0
        assert fresh.get(AgentRegistry,'rollback-derived').configuration==initial
        from core.models import AuditLog,TaskOperationRecord
        assert fresh.query(AuditLog).count()==fresh.query(TaskOperationRecord).count()==0
