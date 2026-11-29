"""Typed continuation of a durable pre-work agent task-admission review.

This is a consumer of the existing job/receipt/claim machinery, not another
runner. Information answers and workflow admissions retain their own paths.
"""
from copy import deepcopy
from types import SimpleNamespace
from sqlalchemy import update
from sqlalchemy.orm import Session
from core.models import AgentRegistry,AgentJob,HITLAction,ActionAutonomyRule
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
    job=db.get(AgentJob,job_id)
    if job is None or job.agent_id!=agent_id:_refuse('job_unavailable')
    try:payload=json.loads(job.result_summary or '{}')
    except (TypeError,ValueError):_refuse('job_material_invalid')
    if not isinstance(payload,dict) or str(payload.get('execution_id') or '')!=execution_id:_refuse('execution_changed')
    if routes._wait_receipt_action_id(payload)!=str(action_id):_refuse('review_not_current')
    if routes._deadline_passed(payload):_refuse('task_deadline_elapsed')
    parameters=payload.get('resume_parameters')
    if not isinstance(parameters,dict) or not payload.get('parameters_digest'):_refuse('admission_material_unavailable')
    if not routes._admitted_parameters_match(bind,job_id=job_id,parameters=parameters):_refuse('task_material_changed')
    trusted=routes._trusted_execution_context(bind,agent_id=agent_id,job_id=job_id,actor_id=actor_id,execution_id=execution_id)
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
    fields=('id','action_type','agent_id','workspace_id','tenant_id','user_id','params','context_snapshot',
        'required_role','reviewed_by','reviewed_at','status')
    frozen=SimpleNamespace(**{k:deepcopy(getattr(action,k)) for k in fields})
    rules=policy._load_enabled_never_rows(db,actor_id,tenant_id=trusted.get('tenant_id'),workspace_id=trusted['workspace_id'])
    return dict(action=frozen,job_id=job_id,execution_id=execution_id,agent_id=agent_id,actor_id=actor_id,
        summary=job.result_summary,deadline=routes.canonical_deadline(payload.get('deadline')),
        parameters=deepcopy(parameters),trusted=trusted,full_input=full_input,
        reviewer=reviewer,actor_authority=actor_authority,agent=agent,raw_config=raw_config,raw_schedule=raw_schedule,
        rules=[{k:deepcopy(getattr(row,k)) for k in ('id','user_id','tenant_id','workspace_id','name','enabled','match_json','revision')} for row in rules])


def _guard(prepared,action_id,reviewer_id,bind):
    def claim(db,job,payload):
        from core.agent_decision_write_service import _replace_agent_predicates,_agent_predicates
        fresh=_prepared(db,action_id,reviewer_id,bind)
        if fresh is None or job.result_summary!=prepared['summary']:_refuse('job_changed')
        if not claim_task_admission_reviewer(db,prepared['reviewer']):_refuse('reviewer_changed')
        if not claim_task_admission_reviewer(db,prepared['actor_authority']):_refuse('actor_changed')
        action=prepared['action']
        conditions=task_admission_binding_conditions(action)+[
            HITLAction.status=='approved',_exact(HITLAction.required_role,action.required_role),
            HITLAction.reviewed_by==action.reviewed_by,HITLAction.reviewed_at==action.reviewed_at]
        if db.execute(update(HITLAction).where(*conditions).values(status=HITLAction.status)).rowcount!=1:_refuse('review_changed')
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


async def resume_task_admission(action_id,*,approved,reviewer_id=None,bind=None):
    from api import agent_routes as routes
    if bind is None:return dict(handled=False,reason='review_store_unavailable')
    claimed=False
    prepared=None
    try:
        with Session(bind=bind) as db:prepared=_prepared(db,action_id,reviewer_id,bind)
        if prepared is None:return dict(handled=False,reason='not_an_agent_job_review')
        if not approved:return dict(handled=True,resumed=False,status='refused',reason='review_not_approved')
        if not routes._claim_waiting_job_for_resume(prepared['job_id'],bind,agent_id=prepared['agent_id'],
            execution_id=prepared['execution_id'],action_id=action_id,actor_id=prepared['actor_id'],
            workspace_id=prepared['trusted']['workspace_id'],tenant_id=prepared['trusted'].get('tenant_id'),
            resume_guard=_guard(prepared,action_id,reviewer_id,bind)):
            return dict(handled=True,resumed=False,status='already_claimed_or_settled')
        claimed=True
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
        return dict(handled=True,resumed=status is not None,kind='agent_job',
            notification_status=notification_status,
            status='resumed' if status is not None else 'resume_unverified',
            job_id=prepared['job_id'],execution_id=prepared['execution_id'],job_status=status,
            do_not_repeat=True,outcome=effective)
    except AdmissionResumeRefused as exc:
        return dict(handled=True,resumed=False,status='refused',reason=str(exc))
    except Exception as exc:
        result=dict(handled=True,resumed=False,status='resume_unverified',error_class=type(exc).__name__)
        if claimed and prepared is not None:
            result.update(job_id=prepared['job_id'],execution_id=prepared['execution_id'],
                do_not_repeat=True,requires_reconciliation=True,next_action='reconcile_operation')
        return result
