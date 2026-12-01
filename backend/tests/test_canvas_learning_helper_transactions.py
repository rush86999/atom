"""Prepared learning helpers must not consume their caller's transaction/model budget."""
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from tests.test_skill_package_delete_truth import scratch
from core.models import Tenant,Workspace,Canvas,User,IncidentEval,Playbook
from core.incident_eval_service import generate_from_correction
from core.correction_reflection_service import reflect_on_correction
from core.playbook_service import PlaybookService
import core.playbook_service as playbooks

@pytest.fixture
def helpers(scratch,monkeypatch):
    db,actor,_,_,engine=scratch
    db.add_all([Tenant(id=k,name=k,subdomain=k) for k in ['default','t-a','t-b']])
    db.add_all([Workspace(id=k,name=k,tenant_id=t) for k,t in [('default','default'),('ws-a','t-a'),('ws-b','t-b')]])
    db.add(Canvas(id='helper-canvas',tenant_id='t-a',workspace_id='ws-a',created_by=actor.id,name='Helper',canvas_type='document',content={'value':'Original'},status='active'));db.commit()
    class Backend:
        available=True;model='controlled-two-dimensional'
        def __init__(self):self.calls=[]
        def embed(self,texts):self.calls.append(list(texts));return [[0.25,0.75] for text in texts]
    backend=Backend();monkeypatch.setattr(playbooks,'_shared_embedding_backend',lambda:backend)
    def invoke(kind,**kwargs):
        if kind=='incident':return generate_from_correction(db,'t-a','helper-canvas','document',{'content':'Original'},'Old value','New value',**kwargs)
        if kind=='reflection':return reflect_on_correction(db,'t-a','helper-canvas','document','Old value','New value','other',**kwargs)
        return PlaybookService(db,tenant_id='t-a',workspace_id='ws-a',embedding_backend=backend).create('Prepared helper',steps=['Review'],**kwargs)
    return SimpleNamespace(db=db,engine=engine,actor_id=actor.id,backend=backend,invoke=invoke)

@pytest.mark.parametrize('kind',['incident','reflection','playbook'])
@pytest.mark.parametrize('finish',['commit','rollback'])
def test_prepared_helper_leaves_commit_and_embedding_to_caller(helpers,kind,finish):
    w=helpers;actor=w.db.get(User,w.actor_id);actor.first_name='Caller-owned edit'
    row=w.invoke(kind,commit=False)
    assert row.id
    model=IncidentEval if kind=='incident' else Playbook
    with Session(w.engine) as fresh:
        assert fresh.get(model,row.id) is None
        assert fresh.get(User,w.actor_id).first_name=='Ada'
    assert w.backend.calls==[],'Prepared SQL must not trigger the embedding callback that commits or rolls back.'
    identity=row.id
    getattr(w.db,finish)()
    with Session(w.engine) as fresh:
        assert (fresh.get(model,identity) is not None)==(finish=='commit')
        assert fresh.get(User,w.actor_id).first_name==('Caller-owned edit' if finish=='commit' else 'Ada')
    assert w.backend.calls==[]

@pytest.mark.parametrize('kind',['incident','reflection','playbook'])
def test_default_helper_still_persists_and_keeps_default_embedding(helpers,kind):
    w=helpers;row=w.invoke(kind);model=IncidentEval if kind=='incident' else Playbook
    with Session(w.engine) as fresh:assert fresh.get(model,row.id) is not None
    assert len(w.backend.calls)==(0 if kind=='incident' else 1)

@pytest.mark.parametrize('kind,field',[('incident','occurrences'),('reflection','version')])
def test_prepared_existing_update_remains_rollbackable(helpers,kind,field):
    w=helpers;row=w.invoke(kind);identity=row.id;before=getattr(row,field)
    updated=w.invoke(kind,commit=False)
    assert updated.id==identity and getattr(updated,field)==before+1
    model=IncidentEval if kind=='incident' else Playbook
    with Session(w.engine) as fresh:assert getattr(fresh.get(model,identity),field)==before
    w.db.rollback()
    with Session(w.engine) as fresh:assert getattr(fresh.get(model,identity),field)==before

@pytest.mark.parametrize('kind',['capability','autonomy'])
@pytest.mark.parametrize('finish',['commit','rollback'])
def test_prepared_correction_epoch_preserves_caller_and_verified_history(helpers,kind,finish):
    from copy import deepcopy
    from sqlalchemy import select
    from core.models import AgentRegistry
    from core.capability_graduation_service import CapabilityGraduationService
    from core.autonomy_policy import reset_autonomy_cycle
    w=helpers
    initial={'capability_maturities':{'canvas_edit':'autonomous'},'capability_stats':{'canvas_edit':{'success':40,'total':55,'verified_success':27}},'peer_material':{'keep':True}}
    w.db.add(AgentRegistry(id='epoch-agent',name='Epoch',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a',configuration=deepcopy(initial)));w.db.commit()
    w.db.get(User,w.actor_id).first_name='Caller epoch edit'
    result=(CapabilityGraduationService(w.db).reset_maturity('epoch-agent','canvas_edit','manual correction',commit=False) if kind=='capability'
        else reset_autonomy_cycle(w.db,'epoch-agent','canvas_edit','manual correction',commit=False))
    assert result is True
    config=w.db.execute(select(AgentRegistry.configuration).where(AgentRegistry.id=='epoch-agent')).scalar_one()
    assert config['capability_maturities']['canvas_edit']=='student'
    stats=config['capability_stats']['canvas_edit']
    assert stats['epoch_baseline_verified_success']==27 and stats['verified_success']==27
    assert stats['success']==40 and stats['total']==55 and 'failures_verified' not in stats
    assert config['peer_material']=={'keep':True}
    with Session(w.engine) as fresh:
        assert fresh.get(AgentRegistry,'epoch-agent').configuration==initial
        assert fresh.get(User,w.actor_id).first_name=='Ada'
    getattr(w.db,finish)()
    with Session(w.engine) as fresh:
        observed=fresh.get(AgentRegistry,'epoch-agent').configuration
        assert observed==(config if finish=='commit' else initial)
        assert fresh.get(User,w.actor_id).first_name==('Caller epoch edit' if finish=='commit' else 'Ada')
