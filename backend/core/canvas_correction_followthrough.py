"""Original-only correction follow-through over the existing operation ledger.

This is a Canvas adapter, not a runner or learning store. Model transport is
never repeated after a dispatch claim; local journal and child proof share CAS.
"""
import hmac
import json
from types import SimpleNamespace
from sqlalchemy import update,cast,Text
from sqlalchemy.sql.sqltypes import JSON,DateTime
from core import outbound_operation_claim as operations
from core import agent_decision_write_service as decisions
from core.models import AuditLog,TaskOperationRecord,CanvasContext,AgentRegistry,UserRole

KIND='canvas:correction:distillation:v1'
CHILD_ACTION='canvas_correction_distilled'
DISPATCH_ACTION='canvas_correction_dispatch_admitted'


def reserve(db,actor,base,locator):
    context=db.get(CanvasContext,locator['context_id'])
    index=len(context.user_corrections or [])-1
    payload=decisions._state_digest({'parent':base['operation_id'],'request':base['request_digest'],
        'locator':locator,'index':index,'actor':{k:actor[k] for k in ('id','role','status','raw_tenant_id','raw_workspace_id')}})
    row=operations.allocate_generic_operation_record(db,workspace_id=actor['workspace_id'],tenant_id=actor['tenant_id'],
        operation_id=base['operation_id']+':lesson',action='correction_distillation',payload_hash=payload,
        scope_id=base['operation_id'],operation_type=KIND)
    return {'record_id':row.id,'operation_id':row.operation_id,'run_id':row.run_id,
        'workspace_id':row.workspace_id,'tenant_id':row.tenant_id,'operation_type':row.operation_type,
        'payload_sha256':row.payload_sha256,'correction_index':index}


def _ledger(db,parent):
    descriptor=parent.get('extra',{}).get('followthrough')
    if not isinstance(descriptor,dict):return None
    row=db.get(TaskOperationRecord,descriptor.get('record_id'))
    if row is None:return None
    if row.operation_type!=KIND:return None
    for key in ('operation_id','run_id','workspace_id','tenant_id','operation_type','payload_sha256'):
        if getattr(row,key)!=descriptor.get(key):return None
    if row.idempotency_key!=descriptor.get('operation_id'):return None
    return row


def intent_matches(db,parent):
    # Historical receipts had no reservation. Do not invent one on replay.
    return 'followthrough' not in parent.get('extra',{}) or _ledger(db,parent) is not None


def _sealed(db,operation_id,action):
    row=db.get(AuditLog,str(operation_id))
    if row is None or row.action!=action:raise ValueError('original receipt unavailable')
    metadata=json.loads(row.metadata_json or '{}')
    seal=metadata.get('receipt_seal')
    if not isinstance(seal,str) or not hmac.compare_digest(seal,decisions._feedback_receipt_seal(row,metadata)):
        raise ValueError('original receipt unverified')
    expected=decisions._expected_from_metadata(metadata,operation_id=str(operation_id))
    if (metadata.get('operation_id')!=str(operation_id) or expected['action']!=action
        or expected['schema']!=decisions.REVIEW_SCHEMA or row.user_id!=expected['actor_id']
        or row.tenant_id!=expected['tenant_id'] or row.resource!=expected['resource']):
        raise ValueError('original receipt identity mismatch')
    return expected


def _material(db,parent):
    from services.canvas_context_service import _correction_result_material
    return _correction_result_material(db,parent['extra']['locator'])


def child_matches(db,parent):
    try:
        row=_ledger(db,parent)
        if row is None or row.status!=operations.SUCCEEDED:return False
        receipt=row.result_json or {}
        descriptor=parent['extra']['followthrough']
        if receipt.get('child_audit_id')!=descriptor['operation_id']:return False
        dispatch=_sealed(db,descriptor['operation_id']+':dispatch',DISPATCH_ACTION)
        if (dispatch['extra'].get('parent_operation_id')!=parent['operation_id']
            or dispatch['extra'].get('parent_result_digest')!=parent['result_digest']
            or dispatch['extra'].get('followthrough')!=descriptor
            or any(dispatch.get(key)!=parent.get(key) for key in ('actor_id','tenant_id','target_id'))):
            return False
        child=_sealed(db,descriptor['operation_id'],CHILD_ACTION)
        extra=child['extra']
        if (child['actor_id']!=parent['actor_id'] or child['target_id']!=parent['target_id']
            or child['tenant_id']!=parent['tenant_id'] or extra.get('parent_operation_id')!=parent['operation_id']
            or extra.get('parent_result_digest')!=parent['result_digest']
            or extra.get('parent_request_digest')!=parent['request_digest']
            or extra.get('followthrough')!=descriptor or extra.get('locator')!=parent['extra']['locator']):return False
        public_outcome='not_teachable' if extra.get('outcome')=='unteachable' else extra.get('outcome')
        if receipt.get('parent_operation_id')!=parent['operation_id'] or receipt.get('outcome')!=public_outcome:return False
        state=_material(db,child)
        return state is not None and decisions._state_digest({'state':state,'decision':extra})==child['result_digest']
    except Exception:return False


def status(db,parent):
    row=_ledger(db,parent)
    if row is None:return 'separate_unverified'
    if row.status==operations.CLAIMED:
        return 'in_progress_or_unknown' if db.get(AuditLog,row.operation_id+':dispatch') is not None else 'pending'
    if row.status==operations.SUCCEEDED and child_matches(db,parent):
        return (row.result_json or {}).get('outcome','verified')
    return 'in_progress_or_unknown'


def _exact_claim(db,model,identity,snapshot=None):
    from services.canvas_context_service import _attachment_physical_row
    if snapshot is None:snapshot=_attachment_physical_row(db,model,identity)
    if snapshot is None:raise ValueError('claimed material missing')
    predicates=[]
    for column in model.__table__.columns:
        expression=(cast(column,Text) if isinstance(column.type,(JSON,DateTime))
            or isinstance(getattr(column.type,'impl',None),JSON) else column)
        value=snapshot[column.name]
        predicates.append(expression.is_(None) if value is None else expression==value)
    values={'id':model.id}
    if hasattr(model,'updated_at'):values['updated_at']=model.updated_at
    if db.execute(update(model).where(*predicates).values(**values).execution_options(synchronize_session=False)).rowcount!=1:
        raise ValueError('claimed material changed')


def _validate(db,user_id,operation_id,*,claim=False):
    from services.canvas_context_service import CanvasContextService
    actor=decisions._resolve_actor(db,SimpleNamespace(id=str(user_id)),minimum_role=UserRole.GUEST,
        authority_label='original Canvas correction')
    if not actor.get('ok'):raise ValueError('current authority refused')
    parent=_sealed(db,operation_id,'canvas_context_corrected')
    if parent['actor_id']!=actor['id'] or not decisions._feedback_authority_matches(parent,actor):
        raise ValueError('original authority changed')
    ledger=_ledger(db,parent)
    if ledger is None:raise ValueError('original reservation unavailable')
    service=CanvasContextService(db,tenant_id=actor['tenant_id'])
    context=service.get_context(parent['target_id'],actor['id'])
    locator=parent['extra']['locator']
    if context is None or str(context.id)!=locator['context_id'] or context.agent_id!=locator['agent_id']:
        raise ValueError('original context changed')
    from services.canvas_context_service import _attachment_physical_row
    agent_snapshot=_attachment_physical_row(db,AgentRegistry,locator['agent_id'])
    descriptor=parent['extra']['followthrough']
    ledger_snapshot=_attachment_physical_row(db,TaskOperationRecord,descriptor['record_id'])
    if ledger_snapshot is None or ledger_snapshot['idempotency_key']!=descriptor['operation_id']:
        raise ValueError('original reservation changed')
    for key in ('operation_id','run_id','workspace_id','tenant_id','operation_type','payload_sha256'):
        if ledger_snapshot[key]!=descriptor[key]:raise ValueError('original reservation changed')
    material=_material(db,parent)
    if material is None or decisions._state_digest({'state':material,'decision':parent['extra']})!=parent['result_digest']:
        raise ValueError('original correction changed')
    descriptor=parent['extra']['followthrough'];index=descriptor['correction_index']
    correction=(context.user_corrections or [])[index]
    request_material={'original':correction['original'],'corrected':correction['corrected'],'context':correction['context']}
    if parent['extra'].get('source_audit_id') is not None:request_material['source_audit_id']=parent['extra']['source_audit_id']
    digest=decisions._request_digest('canvas_context_corrected',parent['target_id'],request_material)
    if digest!=parent['request_digest']:raise ValueError('original correction input mismatch')
    if claim:
        service._guard_context_write(parent['target_id'],actor['id'],context,agent_id=locator['agent_id'])
        if not decisions._claim_actor(db,actor):raise ValueError('authority changed before claim')
        _exact_claim(db,AgentRegistry,locator['agent_id'],agent_snapshot)
        _exact_claim(db,TaskOperationRecord,descriptor['record_id'],ledger_snapshot)
    return parent,actor,context,correction


async def run(*,user_id,operation_id,db_factory,allow_model=True,expected_agent_id=None,expected_canvas_id=None):
    """Serve an original reservation once; retries only inspect durable state."""
    from core.student_learning_service import _correction_llm,_distill_with_llm,raw_correction_gist,StudentLearningService
    try:
        with db_factory() as db:
            parent=_sealed(db,operation_id,'canvas_context_corrected')
            if parent['actor_id']!=str(user_id):raise ValueError('original subject mismatch')
            if expected_agent_id is not None and parent['extra']['locator']['agent_id']!=str(expected_agent_id):
                raise ValueError('original hire mismatch')
            if expected_canvas_id is not None and parent['target_id']!=str(expected_canvas_id):
                raise ValueError('original Canvas mismatch')
            actor=decisions._resolve_actor(db,SimpleNamespace(id=str(user_id)),minimum_role=UserRole.GUEST,
                authority_label='original Canvas correction recovery')
            if not actor.get('ok') or not decisions._feedback_authority_matches(parent,actor):
                raise ValueError('current original authority refused')
            from services.canvas_context_service import CanvasContextService
            if CanvasContextService(db,tenant_id=actor['tenant_id']).get_context(parent['target_id'],actor['id']) is None:
                raise ValueError('current original Canvas refused')
            ledger=_ledger(db,parent)
            if ledger is None:raise ValueError('original reservation missing')
            descriptor=parent['extra']['followthrough']
            if ledger.status!=operations.CLAIMED or db.get(AuditLog,descriptor['operation_id']+':dispatch') is not None:
                return {'status':status(db,parent),'operation_id':operation_id,'replay':'do_not_repeat'}
        admitted={}
        def admit(db):
            admitted['value']=_validate(db,user_id,operation_id,claim=True)
        def dispatch_proof(db):
            parent,actor,_,_=admitted['value']
            extra={**parent['extra'],'parent_operation_id':operation_id,
                'parent_result_digest':parent['result_digest'],'source_kind':'manual_correction_dispatch_admission'}
            expected={**parent,'operation_id':descriptor['operation_id']+':dispatch',
                'action':DISPATCH_ACTION,'result_status':'dispatch_admitted','extra':extra,
                'request_digest':decisions._request_digest(DISPATCH_ACTION,parent['target_id'],{'parent':operation_id,'reservation':descriptor}),
                'prior_digest':parent['result_digest'],
                'result_digest':decisions._state_digest({'state':_material(db,parent),'decision':extra})}
            db.add(decisions._audit_row(expected=expected,actor=actor))
        if not operations.mark_status(descriptor['record_id'],operations.DISPATCHING,
            expected_status=operations.CLAIMED,expected_payload_sha256=descriptor['payload_sha256'],
            db_factory=db_factory,transition_admission=admit,transition_effect=dispatch_proof):
            return {'status':'refused','operation_id':operation_id}
        with db_factory() as db:
            parent,actor,context,correction=_validate(db,user_id,operation_id)
            agent_id=parent['extra']['locator']['agent_id']
            agent=db.get(AgentRegistry,agent_id)
            outcome,lesson='fallback',None
            if agent.status!='student':outcome='not_student'
            elif allow_model:
                llm=_correction_llm(db=db,workspace_id=actor['workspace_id'],tenant_id=actor['tenant_id'])
                if llm is not None:
                    try:
                        before=correction['original'];after=correction['corrected']
                        outcome,lesson=await _distill_with_llm(llm,
                            before.get('content') if isinstance(before,dict) else before,
                            after.get('content') if isinstance(after,dict) else after,context.canvas_type,None,
                            user_id=actor['id'],agent_id=agent_id)
                    except Exception:outcome,lesson='fallback',None
            if outcome not in ('unteachable','not_student') and (outcome!='distilled' or not lesson):
                corrected=correction['corrected']
                lesson=raw_correction_gist(corrected.get('content') if isinstance(corrected,dict) else corrected)
                outcome='fallback'
        prepared={}
        def journal_admission(db):prepared['value']=_validate(db,user_id,operation_id,claim=True)
        def journal(db):
            parent,actor,context,_=prepared['value']
            if outcome not in ('unteachable','not_student'):
                result=StudentLearningService(db).learn_from_observation(agent_id,'human_correction',lesson,
                    details={'canvas_id':parent['target_id'],'canvas_type':context.canvas_type,
                        'distilled':outcome=='distilled','parent_operation_id':operation_id},commit=False)
                if result.get('status')!='ok':raise ValueError('journal preparation refused')
            db.flush()
            extra={**parent['extra'],'parent_operation_id':operation_id,
                'parent_result_digest':parent['result_digest'],'parent_request_digest':parent['request_digest'],
                'source_kind':'manual_correction_distillation','outcome':outcome}
            state=_material(db,parent)
            child={**parent,'operation_id':descriptor['operation_id'],'action':CHILD_ACTION,
                'request_digest':decisions._request_digest(CHILD_ACTION,parent['target_id'],
                    {'parent':operation_id,'reservation':descriptor}),
                'prior_digest':parent['result_digest'],'result_digest':decisions._state_digest({'state':state,'decision':extra}),
                'prior_status':'corrected','result_status':outcome,'extra':extra}
            db.add(decisions._audit_row(expected=child,actor=actor))
        public_outcome='not_teachable' if outcome=='unteachable' else outcome
        if not operations.mark_status(descriptor['record_id'],operations.SUCCEEDED,
            expected_status=operations.DISPATCHING,expected_payload_sha256=descriptor['payload_sha256'],
            result={'child_audit_id':descriptor['operation_id'],'parent_operation_id':operation_id,'outcome':public_outcome},
            db_factory=db_factory,transition_admission=journal_admission,transition_effect=journal):
            return {'status':'committed_unverified','operation_id':operation_id,'replay':'do_not_repeat'}
        with db_factory() as db:
            parent=_sealed(db,operation_id,'canvas_context_corrected')
            if not child_matches(db,parent):return {'status':'committed_unverified','operation_id':operation_id,'replay':'do_not_repeat'}
        try:
            from core.governance_cache import get_governance_cache
            get_governance_cache().invalidate_agent(agent_id)
        except Exception:pass
        return {'status':public_outcome,'operation_id':operation_id,'lesson':lesson}
    except Exception:
        return {'status':'refused','operation_id':operation_id,'replay':'do_not_repeat'}
