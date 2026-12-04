"""Targeted authorized source answer must trigger same-task business continuation.

Public assignment API, real compiler/executor and scratch records; proposal
transport and authenticated-user dependency use existing controlled fixtures.
This is not model quality, ordinary-login or browser qualification.
"""
import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import assignment_routes
from tests.test_assignment_routes import route_env
from core.employee_adaptation import WorkAdaptationProposal
from core.employee_work_requests import InvoiceReconciliationRequest
from core.task_lifecycle import open_unresolved_questions

@pytest.mark.parametrize('separate_advance',[False,True])
@pytest.mark.parametrize('missing_receiving', [False, True])
def test_authorized_source_answer_continues_same_task(
        route_env, tmp_path, monkeypatch, request, separate_advance, missing_receiving):
    facts={'po.json':{'po_id':'PO-TRIGGER-63','vendor_id':'V-6','quantity':'3','unit_price':'42.50','freight':'12.75','currency':'USD'},
           'receiving.json':{'po_id':'PO-TRIGGER-63','received_quantity':'3'},
           'invoice.json':{'po_id':'PO-TRIGGER-63','invoice_id':'INV-TRIGGER-91','quantity':'3','unit_price':'42.50','freight':'12.75','currency':'USD'}}
    for name,value in facts.items():(tmp_path/name).write_text(json.dumps(value))
    calls=[]
    async def discovery(context,**kwargs):
        return {'proposal':{'proposal_kind':'evidence_read','reason':'read authorized procurement records','evidence_reads':[{'step_id':f'evidence-{i}','title':'Read source','source_id':s['source_id']} for i,s in enumerate(context['sources'],1)]},'source':'model','technical_fallback':False,'errors':[]}
    async def adaptation(context,observations,**kwargs):
        roles={str(x.get('business_role') or ''):x['step_id'] for x in context.get('evidence_results',[]) if x.get('business_role')}
        calls.append(dict(roles))
        common={'reason':'select supported work from accepted records','observation_ids':[o['observation_id'] for o in observations]}
        if all(roles.get(k) for k in ('invoice','purchase_order','receiving')):
            proposal=WorkAdaptationProposal(decision='replan',work_request=InvoiceReconciliationRequest(operation='invoice_reconciliation',invoice_step_id=roles['invoice'],purchase_order_step_id=roles['purchase_order'],receiving_step_id=roles['receiving']),**common)
        elif not roles.get('receiving'):
            proposal=WorkAdaptationProposal(decision='clarify',clarification={
                'question':'Which authorized source confirms receiving for purchase order PO-TRIGGER-63?',
                'concept':'invoice_reconciliation', 'unblocks':'invoice reconciliation',
                'missing_roles':['receiving'],
            },**common)
        else:
            proposal=WorkAdaptationProposal(decision='clarify',clarification={'question':'Which authorized source contains invoice INV-TRIGGER-91 for purchase order PO-TRIGGER-63?','concept':'invoice_reconciliation','unblocks':'invoice reconciliation'},**common)
        return {'proposal':proposal.model_dump(),'source':'model','technical_fallback':False,'errors':[]}
    monkeypatch.setattr('api.assignment_routes.propose_employee_work',discovery)
    monkeypatch.setattr('api.assignment_routes.propose_adaptation',adaptation)
    monkeypatch.setattr('api.assignment_routes._employee_llm',lambda *a,**k:object())
    client=route_env['client']; lifecycle=route_env['lifecycle']
    sources = [{'path': str(tmp_path/'po.json')}]
    if not missing_receiving:
        sources.append({'path': str(tmp_path/'receiving.json')})
    start=client.post('/api/assignments/from-objective',json={'objective':'Reconcile invoice INV-TRIGGER-91 for PO-TRIGGER-63','sources':sources,'authorized_actions':['retrieve','calculate'],'use_model':True})
    assert start.status_code==200,start.text
    run_id=start.json()['run_id']
    questions_before = open_unresolved_questions(lifecycle.get_task(run_id))
    assert questions_before, 'must request missing evidence before answering'
    if missing_receiving:
        receiving_reply = {
            'source': {'path': str(tmp_path/'receiving.json')},
            'reason': 'authorized receiving record answers the original question',
        }
        first = client.post(f'/api/assignments/{run_id}/sources', json=receiving_reply)
        assert first.status_code == 200, first.text
        assert first.json()['resolved_question_ids'] == [questions_before[0]['question_id']]
        after_receiving = lifecycle.get_assignment(run_id)
        questions_after = open_unresolved_questions(lifecycle.get_task(run_id))
        invoice_questions = [
            question for question in questions_after
            if 'INV-TRIGGER-91' in question['question']
        ]
        assert len(invoice_questions) == 1
        assert questions_before[0]['question_id'] not in {
            question['question_id'] for question in questions_after
        }
        assert after_receiving['status'] != 'completed'
        assert not any(step['adapter'] == 'invoice.reconcile' and step['status'] == 'applied'
                       for step in after_receiving['steps'])
        assert calls[-1]['purchase_order'] == calls[0]['purchase_order']
        assert calls[-1].get('receiving')
        calls_after_receiving = len(calls)
        duplicate = client.post(f'/api/assignments/{run_id}/sources', json=receiving_reply)
        assert duplicate.status_code == 200, duplicate.text
        assert duplicate.json()['resolved_question_ids'] == []
        assert len(calls) == calls_after_receiving
        assert open_unresolved_questions(lifecycle.get_task(run_id)) == questions_after
        # Reopen the persisted run through a new API instance and connection pool.
        client.close()
        engine = create_engine(f"sqlite:///{tmp_path}/routes.db")
        request.addfinalizer(engine.dispose)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        db = factory()
        request.addfinalizer(db.close)
        monkeypatch.setattr("core.database.get_db_session", factory)
        app = FastAPI()
        app.include_router(assignment_routes.router)
        user = db.get(type(route_env["users"]["lead"]), route_env["users"]["lead"].id)
        app.dependency_overrides[assignment_routes.get_current_user] = lambda: user
        app.dependency_overrides[assignment_routes.get_db] = lambda: db
        client = TestClient(app)
        request.addfinalizer(client.close)
        resumed = client.get(f'/api/assignments/{run_id}')
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()['run_id'] == run_id
    before=len(calls)
    answer=client.post(f'/api/assignments/{run_id}/sources',json={'source':{'path':str(tmp_path/'invoice.json')},'reason':'authorized source answers the invoice question'})
    assert answer.status_code==200,answer.text
    assert answer.json()['resolved_question_ids'],answer.json()
    if missing_receiving:
        assert answer.json()['resolved_question_ids'] == [
            invoice_questions[0]['question_id']
        ]
    if separate_advance:
        extra=client.post(f'/api/assignments/{run_id}/advance',json={'use_model':True})
        assert extra.status_code==200,extra.text
    final=lifecycle.get_assignment(run_id)
    reconciliations=[s for s in final['steps'] if s['adapter']=='invoice.reconcile' and s['status']=='applied']
    assert len(reconciliations)==1,{'status':final['status'],'separate_advance':separate_advance,'adaptations_after_answer':len(calls)-before,'steps':[(s['adapter'],s['status']) for s in final['steps']]}
    assert reconciliations[0]['result']['value']=='140.25'
    assert final['status']=='completed'
