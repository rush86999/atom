"""Typed continuation of a durable pre-work agent task-admission review.

This is a consumer of the existing job/receipt/claim machinery, not another
runner. Information answers and workflow admissions retain their own paths.
"""
from copy import deepcopy
from types import SimpleNamespace
from sqlalchemy import update
from sqlalchemy.orm import Session
from core.models import AgentRegistry,AgentJob,AgentExecution,HITLAction,ActionAutonomyRule,AuditLog
from core import autonomy_policy as policy
from core.review_decision_authority import (
    task_admission_binding_denial,task_admission_binding_conditions,
    resolve_task_admission_reviewer,claim_task_admission_reviewer,
)


class AdmissionResumeRefused(ValueError):
    pass


def _refuse(reason):
    raise AdmissionResumeRefused(reason)


def _exact(column,value):
    return column.is_(None) if value is None else column==value




_AUDIT_FIELDS = ('id', 'event_type', 'security_level', 'threat_level', 'user_id',
    'tenant_id', 'workspace_id', 'resource', 'action', 'metadata_json', 'success')


def _claim_admission_audit(db, audit):
    if db.execute(update(AuditLog).where(*[
        _exact(getattr(AuditLog, key), value) for key, value in audit.items()
    ]).values(action=AuditLog.action)).rowcount != 1:
        _refuse('admission_receipt_changed')


def _legacy_admission_audit(db, action, job, payload, snapshot):
    """Prove the original reservation before restoring its missing row."""
    from api import agent_routes as routes
    from core.agent_decision_write_service import _verify_audit, _run_result_digest, REVIEW_SCHEMA
    from core.goal_run_decision_service import canonical_scope_id
    operation_id = str(payload.get('operation_id') or '')
    metadata = routes._admission_receipt_metadata(db.get_bind(), job_id=job.id,
        agent_id=job.agent_id, actor_id=action.user_id, operation_id=operation_id, db=db)
    if not metadata or metadata.get('schema') != REVIEW_SCHEMA:
        _refuse('legacy_admission_unavailable')
    digest = payload.get('parameters_digest')
    extra = metadata.get('extra') or {}
    if not digest or extra.get('parameters_digest') != digest:
        _refuse('legacy_material_unavailable')
    if metadata.get('result_digest') != _run_result_digest(
            agent_id=job.agent_id, job_id=job.id,
            prior_digest=metadata.get('prior_digest'), payload=payload,
            actor_id=action.user_id, operation_id=operation_id):
        _refuse('legacy_admission_refuted')
    for key in ('workspace_id', 'tenant_id'):
        if canonical_scope_id(metadata.get('target_' + key)) != canonical_scope_id(snapshot.get(key)):
            _refuse('legacy_admission_scope_changed')
    expected = dict(metadata, resource='agent:' + str(job.agent_id))
    if _verify_audit(db, expected).get('status') != 'verified':
        _refuse('legacy_admission_unavailable')
    row = db.get(AuditLog, operation_id)
    return {key: deepcopy(getattr(row, key)) for key in _AUDIT_FIELDS}

def _bound_task_job(db, action):
    """Resolve immutable permission/job identity without treating it as a fact.

    This binding also permits non-executing terminal cleanup. Current actor,
    reviewer and policy authority is checked again by _prepared before work.
    """
    import json
    from api import agent_routes as routes
    from core.goal_run_decision_service import canonical_scope_id

    if action is None or action.action_type != policy.NEVER_TASK_ADMISSION_ACTION:
        _refuse('review_unavailable')
    snapshot = action.context_snapshot
    if not isinstance(snapshot, dict) or not snapshot.get('job_id'):
        return None  # Workflow task permissions retain their existing consumer.
    if task_admission_binding_denial(action):
        _refuse('review_binding_invalid')
    job_id = str(snapshot['job_id'])
    execution_id = str(snapshot.get('execution_id') or snapshot.get('run_id') or '')
    actor_id = str(action.user_id or '')
    agent_id = str(action.agent_id or '')
    workspace_id = snapshot.get('workspace_id')
    tenant_id = snapshot.get('tenant_id')
    if not all((execution_id, actor_id, agent_id, workspace_id)):
        _refuse('review_binding_incomplete')
    if str(snapshot.get('actor_id') or snapshot.get('user_id') or '') != actor_id:
        _refuse('review_owner_changed')
    job = db.get(AgentJob, job_id)
    execution = db.get(AgentExecution, execution_id)
    if job is None:
        _refuse('job_unavailable')
    if job.agent_id != agent_id or (execution is not None and execution.agent_id != agent_id):
        _refuse('execution_agent_changed')
    scope_rows = (action, job) if execution is None else (action, job, execution)
    for row in (action,) if execution is None else (action, execution):
        if canonical_scope_id(row.workspace_id) != canonical_scope_id(workspace_id):
            _refuse('review_scope_changed')
    if any(canonical_scope_id(row.tenant_id) != canonical_scope_id(tenant_id)
            for row in scope_rows):
        _refuse('review_scope_changed')
    try:
        payload = json.loads(job.result_summary or '{}')
    except (TypeError, ValueError):
        _refuse('job_material_invalid')
    if not isinstance(payload, dict) or str(payload.get('execution_id') or '') != execution_id:
        _refuse('execution_changed')
    if routes._wait_receipt_action_id(payload) != str(action.id):
        _refuse('review_not_current')
    receipt = payload.get('wait_receipt')
    if not isinstance(receipt, dict) or receipt.get('verified') is not True:
        _refuse('review_receipt_unverified')
    legacy_audit = None
    if execution is None:
        if payload.get('resume_claim') or job.status not in routes._JOB_WAITING_STATUSES:
            _refuse('execution_missing_after_claim')
        legacy_audit = _legacy_admission_audit(db, action, job, payload, snapshot)
    return dict(action=action, job=job, execution=execution, payload=payload,
        job_id=job_id, execution_id=execution_id, agent_id=agent_id,
        actor_id=actor_id, workspace_id=workspace_id, tenant_id=tenant_id,
        action_id=str(action.id), reviewer_id=action.reviewed_by, legacy_audit=legacy_audit)


def task_admission_job_locator(db, action, *, viewer_id):
    """An owner's opaque read locator, never authority or a cached result.

    The queue may contain peer reviews, but the job GET still requires its
    admitted owner. Offer a locator only to that owner and only when the
    existing task/review/job binding resolves. This read never restores or
    claims an execution.
    """
    if str(action.user_id or '') != str(viewer_id or ''):
        return None
    try:
        binding = _bound_task_job(db, action)
    except AdmissionResumeRefused:
        return None
    if binding is None:
        return None
    return {key: binding[key] for key in ('agent_id', 'job_id', 'execution_id')}


def _claim_review_execution(db, binding):
    """Fence the review and original execution in the existing job TX."""
    action = binding['action']
    conditions = task_admission_binding_conditions(action) + [
        _exact(HITLAction.status, action.status),
        _exact(HITLAction.required_role, action.required_role),
        _exact(HITLAction.reviewed_by, action.reviewed_by),
        _exact(HITLAction.reviewed_at, action.reviewed_at),
    ]
    if db.execute(update(HITLAction).where(*conditions).values(
            status=HITLAction.status)).rowcount != 1:
        _refuse('review_changed')
    execution = binding['execution']
    if execution is None:
        # This is the original reserved id, not another run. Only an untouched
        # pre-work wait with its independently verified admission may restore
        # the omitted row; a unique-id race or losing job CAS rolls it back.
        _claim_admission_audit(db, binding['legacy_audit'])
        metadata = {'reconstructed_prework_wait': True,
            'wait_receipt': deepcopy(binding['payload']['wait_receipt'])}
        if 'governance_tier' in binding['payload']:
            metadata['governance_tier'] = binding['payload']['governance_tier']
        execution = AgentExecution(id=binding['execution_id'], agent_id=binding['agent_id'],
            workspace_id=binding['workspace_id'], tenant_id=binding['tenant_id'],
            status='waiting', started_at=binding['job'].start_time,
            triggered_by='approval_recovery', metadata_json=metadata)
        db.add(execution)
        db.flush()  # The existing primary key arbitrates a peer insertion.
        binding['execution'] = execution
    if execution.status != 'waiting':
        _refuse('execution_not_waiting')
    conditions = [
        AgentExecution.id == binding['execution_id'],
        AgentExecution.agent_id == binding['agent_id'],
        _exact(AgentExecution.workspace_id, execution.workspace_id),
        _exact(AgentExecution.tenant_id, execution.tenant_id),
        AgentExecution.status == 'waiting',
        _exact(AgentExecution.metadata_json, execution.metadata_json),
    ]
    if db.execute(update(AgentExecution).where(*conditions).values(
            status=AgentExecution.status)).rowcount != 1:
        _refuse('execution_changed')


def expire_task_admission_if_due(action, *, bind=None, db_session=None, now=None):
    """Use the existing atomic deadline settlement for a bound task review."""
    from core.information_wait import deadline_passed, expire_waiting_job
    if action.action_type != policy.NEVER_TASK_ADMISSION_ACTION:
        return {'expired': False, 'reason': 'not_task_admission'}
    owns_session = db_session is None
    db = db_session or Session(bind=bind)
    try:
        binding = _bound_task_job(db, action)
        if binding is None or not deadline_passed(binding['payload'], now=now):
            return {'expired': False, 'reason': 'deadline_not_passed'}
        if binding['job'].status not in ('waiting', 'paused'):
            return {'expired': False, 'reason': 'job_not_waiting'}
        _claim_review_execution(db, binding)
        return expire_waiting_job(binding['job_id'], bind=bind, now=now,
            action_id=str(action.id), db_session=db)
    except AdmissionResumeRefused as exc:
        db.rollback()
        return {'expired': False, 'reason': str(exc)}
    finally:
        if owns_session:
            db.close()


def _settle_rejected_task(action_id, bind, reviewer_id):
    from datetime import datetime, timezone
    from api import agent_routes as routes
    with Session(bind=bind) as db:
        binding = _bound_task_job(db, db.get(HITLAction, str(action_id)))
        if binding is None:
            return dict(handled=False, reason='not_an_agent_job_review')
        action = binding['action']
        if action.status != 'rejected':
            _refuse('review_not_rejected')
        if reviewer_id is not None and str(action.reviewed_by or '') != str(reviewer_id):
            _refuse('reviewer_changed')
        expected_summary = binding['job'].result_summary
    outcome = routes._execution_outcome({'status': 'failed'})
    outcome.update(reason='task_admission_rejected', next_action='review_failure',
        requires_reconciliation=False)
    def settle(db, job, payload):
        fresh = _bound_task_job(db, db.get(HITLAction, str(action_id)))
        if fresh is None or job.result_summary != expected_summary:
            _refuse('job_changed')
        if fresh['action'].status != 'rejected':
            _refuse('review_changed')
        # The preflight reviewed this exact receipt/execution, not whatever
        # coherent replacement a peer wrote before the settlement callback.
        _claim_review_execution(db, binding)
        execution = binding['execution']
        changed = db.execute(update(AgentExecution).where(
            AgentExecution.id == binding['execution_id'],
            AgentExecution.status == 'waiting',
            _exact(AgentExecution.metadata_json, execution.metadata_json),
        ).values(status='failed', completed_at=datetime.now(timezone.utc),
            error_message='The owner or authorized reviewer rejected this task before work resumed.'))
        if changed.rowcount != 1:
            _refuse('execution_changed')
        return True
    status = routes._finish_waiting_job(binding['job_id'], outcome, bind,
        execution_id=binding['execution_id'], action_id=str(action_id),
        settlement_guard=settle)
    return dict(handled=True, resumed=False, status='rejected' if status else 'already_claimed_or_settled',
        job_id=binding['job_id'], execution_id=binding['execution_id'], job_status=status,
        outcome=outcome, do_not_repeat=True)


async def recover_task_admission(action_id, *, bind):
    """Typed consumer on the existing finite startup/maintenance drain."""
    from api import agent_routes as routes
    from core.information_wait import _reconcile_interrupted_resume_claim
    try:
        with Session(bind=bind) as db:
            binding = _bound_task_job(db, db.get(HITLAction, str(action_id)))
            if binding is None:
                return {'status': 'skipped', 'reason': 'not_an_agent_job_review'}
            status = binding['action'].status
            job_status = binding['job'].status
            claim = binding['payload'].get('resume_claim') or {}
        if status not in ('approved', 'rejected'):
            return {'status': 'skipped', 'reason': 'not_decided'}
        if job_status in routes._JOB_WAITING_STATUSES:
            result = await resume_task_admission(str(action_id), approved=status == 'approved',
                reviewer_id=binding['reviewer_id'], bind=bind)
            return dict(result, status='resumed' if result.get('resumed') else
                'refused' if result.get('status') in ('refused', 'resume_unverified') else 'skipped')
        if job_status in routes._JOB_ACTIVE_STATUSES and isinstance(claim, dict) and (
            str(claim.get('action_id') or '') == str(action_id)
            and str(claim.get('execution_id') or '') == binding['execution_id']
        ):
            return await _reconcile_interrupted_resume_claim(binding, bind=bind)
        return {'status': 'skipped', 'reason': 'job_not_waiting'}
    except AdmissionResumeRefused as exc:
        return {'status': 'refused', 'reason': str(exc)}

def _prepared(db,action_id,reviewer_id,bind):
    import json
    from api import agent_routes as routes
    from core.task_classification import build_task_profile
    from core.information_wait import current_actor_authority
    from core.goal_run_decision_service import _resolve_actor
    from core.agent_decision_write_service import _load_replace_source
    action=db.get(HITLAction,str(action_id))
    if action is None or action.action_type!=policy.NEVER_TASK_ADMISSION_ACTION:_refuse('review_unavailable')
    snapshot=action.context_snapshot
    if not isinstance(snapshot,dict) or not snapshot.get('job_id'):
        return None
    if action.status!='approved':_refuse('review_not_approved')
    if task_admission_binding_denial(action):_refuse('review_binding_invalid')
    job_id=str(snapshot['job_id']);execution_id=str(snapshot.get('execution_id') or snapshot.get('run_id') or '')
    actor_id=str(action.user_id or '');agent_id=str(action.agent_id or '')
    if not all((execution_id,actor_id,agent_id)):_refuse('review_binding_incomplete')
    if str(snapshot.get('user_id') or snapshot.get('actor_id') or '')!=actor_id:_refuse('review_owner_changed')
    if reviewer_id is not None and str(action.reviewed_by or '')!=str(reviewer_id):_refuse('reviewer_changed')
    binding=_bound_task_job(db,action)
    if binding is None:return None
    execution=binding['execution']
    job=binding['job']
    if job is None or job.agent_id!=agent_id:_refuse('job_unavailable')
    try:payload=json.loads(job.result_summary or '{}')
    except (TypeError,ValueError):_refuse('job_material_invalid')
    if not isinstance(payload,dict) or str(payload.get('execution_id') or '')!=execution_id:_refuse('execution_changed')
    if routes._wait_receipt_action_id(payload)!=str(action_id):_refuse('review_not_current')
    if routes._deadline_passed(payload):_refuse('task_deadline_elapsed')
    parameters=payload.get('resume_parameters')
    if not isinstance(parameters,dict) or not payload.get('parameters_digest'):_refuse('admission_material_unavailable')
    if not routes._admitted_parameters_match(bind,job_id=job_id,parameters=parameters,db=db):_refuse('task_material_changed')
    trusted=routes._trusted_execution_context(bind,agent_id=agent_id,job_id=job_id,actor_id=actor_id,execution_id=execution_id,db=db)
    if not trusted or trusted.get('_governance_tier_error'):_refuse('execution_authority_unavailable')
    actor,reason=current_actor_authority(db,actor_id=actor_id,workspace_id=trusted['workspace_id'],tenant_id=trusted.get('tenant_id'))
    if reason:_refuse(reason)
    if snapshot.get('workspace_id')!=trusted['workspace_id'] or snapshot.get('tenant_id')!=trusted.get('tenant_id'):_refuse('review_scope_changed')
    full_input=payload.get('task_input_material')
    if 'task_input_material' not in payload:
        # Older jobs with explicit full input remain recoverable; a truncated
        # preview or reconstructed fallback cannot invent missing material.
        full_input=parameters.get('task_input') or parameters.get('request')
    if full_input is None or full_input=='':_refuse('full_task_material_unavailable')
    profile=build_task_profile(full_input,user_id=actor_id)
    decision=policy.evaluate_task_admission(db,profile,task_material=full_input,agent_id=agent_id,user_id=actor_id,
        execution_id=execution_id,tenant_id=trusted.get('tenant_id'),workspace_id=trusted['workspace_id'],admission_action_id=action_id)
    receipt=decision.get('durable_admission') or {}
    if receipt.get('hitl_action_id')!=str(action_id):_refuse('review_no_longer_covers_task')
    reviewer=resolve_task_admission_reviewer(db,action,action.reviewed_by)
    actor_authority=_resolve_actor(db,actor_id)
    if not reviewer.get('ok') or not actor_authority.get('ok'):_refuse('current_authority_unavailable')
    agent,raw_config,raw_schedule=_load_replace_source(db,agent_id)
    if agent is None or agent.enabled is not True:_refuse('agent_unavailable')
    audit=db.get(AuditLog,str(payload.get('operation_id') or ''))
    if audit is None:_refuse('admission_receipt_unavailable')
    admission_audit={key:deepcopy(getattr(audit,key)) for key in _AUDIT_FIELDS}
    fields=('id','action_type','agent_id','workspace_id','tenant_id','user_id','params','context_snapshot',
        'required_role','reviewed_by','reviewed_at','status')
    frozen=SimpleNamespace(**{k:deepcopy(getattr(action,k)) for k in fields})
    rules=policy._load_enabled_never_rows(db,actor_id,tenant_id=trusted.get('tenant_id'),workspace_id=trusted['workspace_id'])
    return dict(action=frozen,binding=binding,job_id=job_id,execution_id=execution_id,agent_id=agent_id,actor_id=actor_id,
        summary=job.result_summary,deadline=routes.canonical_deadline(payload.get('deadline')),
        parameters=deepcopy(parameters),trusted=trusted,full_input=full_input,
        reviewer=reviewer,actor_authority=actor_authority,admission_audit=admission_audit,agent=agent,raw_config=raw_config,raw_schedule=raw_schedule,
        rules=[{k:deepcopy(getattr(row,k)) for k in ('id','user_id','tenant_id','workspace_id','name','enabled','match_json','revision')} for row in rules])


def _guard(prepared,action_id,reviewer_id,bind):
    def claim(db,job,payload):
        from core.agent_decision_write_service import _replace_agent_predicates,_agent_predicates
        fresh=_prepared(db,action_id,reviewer_id,bind)
        if fresh is None or job.result_summary!=prepared['summary']:_refuse('job_changed')
        if not claim_task_admission_reviewer(db,prepared['reviewer']):_refuse('reviewer_changed')
        if not claim_task_admission_reviewer(db,prepared['actor_authority']):_refuse('actor_changed')
        # The original admission ledger is part of execution authority, not
        # a read-only hint. Fence the exact same row as the job claim.
        _claim_admission_audit(db,prepared['admission_audit'])
        _claim_review_execution(db,prepared['binding'])
        predicates,params=_replace_agent_predicates(prepared['agent'],prepared['raw_config'],prepared['raw_schedule'])
        agent=prepared['agent']
        predicates+=_agent_predicates(agent,agent.status)+[
            _exact(AgentRegistry.module_path,agent.module_path),_exact(AgentRegistry.class_name,agent.class_name)]
        if db.execute(update(AgentRegistry).where(*predicates).values(status=AgentRegistry.status,
            updated_at=AgentRegistry.updated_at).execution_options(synchronize_session=False),params).rowcount!=1:_refuse('agent_changed')
        for rule in prepared['rules']:
            conditions=[_exact(getattr(ActionAutonomyRule,k),v) for k,v in rule.items()]
            if db.execute(update(ActionAutonomyRule).where(*conditions).values(revision=ActionAutonomyRule.revision,
                updated_at=ActionAutonomyRule.updated_at).execution_options(synchronize_session=False)).rowcount!=1:_refuse('policy_changed')
        return True
    return claim


async def resume_task_admission(action_id, *, approved, reviewer_id=None, bind=None,
        wait_for_completion=True):
    """Keep work owned independently; messaging may acknowledge admission.

    The readiness signal is emitted only after the winning durable claim is
    registered. An acknowledgement never labels scheduled work completed.
    """
    import asyncio
    ready = asyncio.Event()
    ownership = {}
    child = asyncio.create_task(_resume_task_admission_owned(action_id,
        approved=approved, reviewer_id=reviewer_id, bind=bind,
        ownership_signal=(ready, ownership)))
    child.add_done_callback(lambda task: ready.set())
    if not wait_for_completion:
        await ready.wait()
        if not child.done():
            return dict(ownership)
    return await asyncio.shield(child)


async def _continue_original_coordination(prepared, bind, status, *, viewer_id=None):
    """Wake only a server-bound original parent after known child settlement."""
    payload = (prepared.get('binding') or {}).get('payload') or {}
    resource = payload.get('resource_binding') if isinstance(payload, dict) else None
    if status is None or not isinstance(resource, dict) or not resource.get('coordination_operation_id'):
        return None
    try:
        from core.canvas_coordination_execution import (
            continue_after_information_wait, coordination_result_for_viewer)
        result = await continue_after_information_wait(bind=bind,
            actor_id=prepared['actor_id'], agent_id=prepared['agent_id'],
            job_id=prepared['job_id'], execution_id=prepared['execution_id'])
        return coordination_result_for_viewer(
            result, actor_id=prepared['actor_id'], viewer_id=viewer_id)
    except Exception:
        # This downstream wake cannot relabel or repeat the settled child.
        return (dict(status='unavailable', do_not_repeat=True,
            requires_reconciliation=True)
            if viewer_id and str(viewer_id)==str(prepared['actor_id']) else None)


async def _resume_task_admission_owned(action_id,*,approved,reviewer_id=None,bind=None,
        ownership_signal=None):
    from api import agent_routes as routes
    if bind is None:return dict(handled=False,reason='review_store_unavailable')
    prepared=None
    known_binding=None
    try:
        with Session(bind=bind) as db:
            action=db.get(HITLAction,str(action_id))
            if action is not None:
                try:
                    known_binding=_bound_task_job(db,action)
                except AdmissionResumeRefused:
                    # A failed identity read cannot grant execution. The
                    # normal preparation below still owns typed refusal.
                    known_binding=None
            if action is not None and action.status=='rejected':
                return _settle_rejected_task(action_id,bind,reviewer_id)
            if action is not None:
                expiry=expire_task_admission_if_due(action,bind=bind,db_session=db)
                if expiry.get('expired'):
                    return dict(handled=True,resumed=False,status='expired',**expiry)
            prepared=_prepared(db,action_id,reviewer_id,bind)
        if prepared is None:return dict(handled=False,reason='not_an_agent_job_review')
        if not approved:return dict(handled=True,resumed=False,status='refused',reason='review_not_approved')
        # Prepare ownership material before the durable claim. Missing local
        # metadata must refuse before admission, never strand a claimed job.
        import asyncio
        import uuid
        from core.agent_task_registry import agent_task_registry
        from core.execution_ownership import current_owner
        owned = asyncio.current_task()
        task_id = 'task-admission:' + str(uuid.uuid4())
        task_identity = {key: prepared['binding'][key] for key in (
            'job_id', 'execution_id', 'agent_id', 'actor_id',
            'workspace_id', 'tenant_id')}
        task_identity.update(action_id=str(action_id), claim_owner=current_owner())
        guarded = _guard(prepared, action_id, reviewer_id, bind)
        def completed(task):
            agent_task_registry.unregister_task(task_id)
            if not task.cancelled():
                task.exception()
        def register_guarded_claim(db, job, payload):
            if not guarded(db, job, payload):
                return False
            # Register synchronously before the DB claim commits. A local
            # maintenance observer cannot see a committed claim whose owned
            # child has not yet been registered. Losing/unknown commits are
            # removed when this child returns; they never authorize dispatch.
            owned._atom_task_admission_identity = task_identity
            agent_task_registry.register_task(task_id, prepared['agent_id'],
                prepared['execution_id'], owned, prepared['actor_id'])
            owned.add_done_callback(completed)
            return True
        if not routes._claim_waiting_job_for_resume(prepared['job_id'],bind,agent_id=prepared['agent_id'],
            execution_id=prepared['execution_id'],action_id=action_id,actor_id=prepared['actor_id'],
            workspace_id=prepared['trusted']['workspace_id'],tenant_id=prepared['trusted'].get('tenant_id'),
            resume_guard=register_guarded_claim,
            resume_owner=task_identity['claim_owner'], registry_task_id=task_id):
            agent_task_registry.unregister_task(task_id)
            current=routes._job_outcome_projection(prepared['job_id'],bind) or {}
            response = dict(handled=True,resumed=False,status='already_claimed_or_settled',
                job_id=prepared['job_id'],execution_id=prepared['execution_id'],
                job_status=current.get('job_status'),do_not_repeat=True)
            if (current.get('job_status') in routes._RESULT_SUCCESS_STATUSES
                    and not current.get('requires_reconciliation')):
                coordination = await _continue_original_coordination(
                    prepared, bind, current['job_status'], viewer_id=reviewer_id)
                if coordination is not None:
                    response['coordination'] = coordination
            return response
        if ownership_signal is not None:
            ready, ownership = ownership_signal
            ownership.update(handled=True, resumed=False, status='scheduled',
                kind='agent_job', job_id=prepared['job_id'],
                execution_id=prepared['execution_id'], do_not_repeat=True)
            ready.set()
        trusted=dict(prepared['trusted'],_task_admission_input=prepared['full_input'])
        # The successful claim bound the entire preflight summary. Its exact
        # deadline is already known; another fallible read here cannot add
        # authority and must not strand the newly owned claim.
        deadline=prepared['deadline']
        if deadline:trusted['_trusted_job_deadline']=deadline
        result=await routes.execute_agent_task(prepared['agent_id'],prepared['parameters'],execution_context=trusted)
        outcome=routes._execution_outcome(result,bind=bind,agent_id=prepared['agent_id'],namespace=trusted,actor_id=prepared['actor_id'])
        status=routes._finish_job(prepared['job_id'],outcome,bind,execution_id=prepared['execution_id'],agent_id=prepared['agent_id'])
        effective=outcome
        if status is None:
            effective=routes._execution_outcome({'status':'failed','requires_reconciliation':True})
            effective.update(reason='execution_durable_state_unavailable',next_action='refresh_required_state')
        elif status!=outcome['job_status']:
            effective=routes._execution_outcome({'status':status})
        # A claimed attempt is not a verified completion. Broadcast the
        # persisted winner (or uncertainty), never the hoped-for result.
        notification_status='sent'
        try:
            await routes._broadcast_agent_outcome(prepared['agent_id'],effective,routes._execution_namespace(None,trusted),result)
        except Exception:
            # Announcement is downstream of durable settlement. Failure is
            # observable without rewriting a persisted completion as unknown.
            notification_status='unavailable'
        coordination = await _continue_original_coordination(
            prepared, bind, status, viewer_id=reviewer_id)
        response = dict(handled=True,resumed=status is not None,kind='agent_job',
            notification_status=notification_status,
            status='resumed' if status is not None else 'resume_unverified',
            job_id=prepared['job_id'],execution_id=prepared['execution_id'],job_status=status,
            do_not_repeat=True,outcome=effective)
        if coordination is not None:
            response['coordination'] = coordination
        return response
    except AdmissionResumeRefused as exc:
        return dict(handled=True,resumed=False,status='refused',reason=str(exc))
    except Exception as exc:
        result=dict(handled=True,resumed=False,status='resume_unverified',
            action_id=str(action_id),error_class=type(exc).__name__)
        identity=prepared or known_binding
        if identity is not None:
            # A real commit may have landed even if its helper never returned.
            # Retain the independently validated original identities; never
            # turn a missing local confirmation into permission to repeat.
            result.update(job_id=identity['job_id'],execution_id=identity['execution_id'],
                do_not_repeat=True,requires_reconciliation=True,next_action='reconcile_operation')
        return result


def settle_cancelled_task_admissions(db, tasks):
    """Join confirmed local task cancellation to the existing stop transaction.

    Only registry entries created by this typed consumer have this identity.
    No independent commit is allowed while the stop writer owns authority and
    target claims; its audit and these terminal writes commit together.
    """
    from api import agent_routes as routes
    from core.goal_run_decision_service import canonical_scope_id
    for registered in tasks:
        task = getattr(registered, 'task', None)
        identity = getattr(task, '_atom_task_admission_identity', None)
        if not isinstance(identity, dict):
            continue
        if not task.done() or not task.cancelled():
            # A completed peer is authoritative. A still-running task cannot
            # be certified physically stopped from a cancellation request.
            if task.done():
                continue
            _refuse('task_cancellation_unconfirmed')
        binding = _bound_task_job(db, db.get(HITLAction, identity['action_id']))
        if binding is None:
            _refuse('cancelled_task_binding_unavailable')
        for key in ('job_id', 'execution_id', 'agent_id', 'actor_id'):
            if binding[key] != identity[key]:
                _refuse('cancelled_task_binding_changed')
        for key in ('workspace_id', 'tenant_id'):
            if canonical_scope_id(binding[key]) != canonical_scope_id(identity[key]):
                _refuse('cancelled_task_scope_changed')
        claim = binding['payload'].get('resume_claim') or {}
        if (claim.get('action_id') != identity['action_id']
                or claim.get('execution_id') != identity['execution_id']
                or claim.get('claim_owner') != identity['claim_owner']):
            _refuse('cancelled_task_claim_changed')
        outcome = routes._execution_outcome({'status': 'cancelled'})
        outcome.update(job_status='cancelled', outcome='uncertain',
            reason='execution_cancelled', requires_reconciliation=True,
            next_action='reconcile_operation')
        status = routes._finish_job(identity['job_id'], outcome, db.get_bind(),
            execution_id=identity['execution_id'], agent_id=identity['agent_id'],
            db_session=db)
        if status not in ('success', 'completed', 'failed', 'cancelled'):
            _refuse('cancelled_task_settlement_unverified')
