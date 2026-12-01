"""Current-authority handoff decisions using the existing sealed SQL frame.

A handoff records coordination intent/result; it does not execute an agent or
certify model correctness. Notifications are best effort after verified commit.
"""
import copy
import json
import logging
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import Text, cast, update
from sqlalchemy.sql.sqltypes import JSON, DateTime
from core import agent_decision_write_service as decisions
from core.canvas_authority import CanvasAuthorityError
from core.models import AgentHandoff, AgentRegistry, AuditLog, AuditEventType, UserRole
from core.orm_transaction_ownership import caller_has_orm_writes
from core.rbac_service import Permission, RBACService

logger = logging.getLogger(__name__)
_ACTIONS = {'create': 'canvas_handoff_created', 'accept': 'canvas_handoff_accepted',
            'reject': 'canvas_handoff_rejected', 'complete': 'canvas_handoff_completed'}
_STATUS = {'create': 'pending', 'accept': 'accepted', 'reject': 'rejected', 'complete': 'completed'}


class HandoffDecisionError(ValueError):
    def __init__(self, decision):
        super().__init__(decision.get('error') or decision.get('message') or 'Handoff decision unavailable')
        self.decision = decision


def _physical(db, identity):
    from services.canvas_context_service import _attachment_physical_row
    return _attachment_physical_row(db, AgentHandoff, identity)


def _claim_handoff(db, snapshot):
    predicates = []
    for column in AgentHandoff.__table__.columns:
        expression = (cast(column, Text) if isinstance(column.type, (JSON, DateTime))
                      or isinstance(getattr(column.type, 'impl', None), JSON) else column)
        value = snapshot[column.name]
        predicates.append(expression.is_(None) if value is None else expression == value)
    return db.execute(update(AgentHandoff).where(*predicates).values(id=AgentHandoff.id)
        .execution_options(synchronize_session=False)).rowcount == 1


def _scope(db, actor, canvas_id, source_agent, destination_agent, *, claim=False):
    from services.canvas_context_service import CanvasContextService
    from core.agent_access import scoped_agent_for_scope
    service = CanvasContextService(db, tenant_id=actor['tenant_id'])
    authority = service._read_context_authority(str(canvas_id), actor['id'])
    if authority['source_material']['canvas'] is None:
        raise CanvasAuthorityError('Canvas not found', status_code=404, code='NOT_FOUND')
    agents = []
    with decisions._fresh_session(db) as fresh:
        for identity in (source_agent, destination_agent):
            agent = scoped_agent_for_scope(fresh, authority['agent_scope'], str(identity))
            if agent is None:
                raise CanvasAuthorityError('Handoff agent not found', status_code=404, code='NOT_FOUND')
            agents.append({name: getattr(agent, name) for name in
                ('id', 'tenant_id', 'workspace_id', 'status', 'user_id')})
    if claim:
        service._guard_context_write(str(canvas_id), actor['id'], agent_id=str(source_agent),
            additional_agent_ids=(str(destination_agent),))
        if not decisions._claim_actor(db, actor):
            raise CanvasAuthorityError('Handoff authority changed', status_code=409, code='AUTHORITY_CHANGED')
    return {'source': authority['source_material'], 'agents': agents}


def _result_material(db, locator, actor):
    row = db.get(AgentHandoff, locator['handoff_id'])
    if row is None or any(str(getattr(row, field)) != str(locator[field]) for field in
                          ('canvas_id', 'from_agent_id', 'to_agent_id')):
        return None
    return {'handoff': _physical(db, row.id),
            'scope': _scope(db, actor, row.canvas_id, row.from_agent_id, row.to_agent_id)}


def _original(result):
    if result is not None and result.get('status') == 'conflict':
        return {**result, 'verification': {**result.get('verification', {}), 'replay': 'do_not_repeat'}}
    return result


async def write_handoff_decision(db, *, user_id, kind, operation_id=None, handoff_id=None,
        canvas_id=None, from_agent_id=None, to_agent_id=None, context=None, reason=None,
        result=None, input_schema=None, output_schema=None, agent_id=None, read_only=False):
    if kind not in _ACTIONS:
        return decisions._refused('Unknown handoff decision', http_status=422, error_code='VALIDATION_ERROR')
    if not read_only and (decisions.caller_work_pending(db) or caller_has_orm_writes(db)):
        return decisions._not_applied('Finish caller-owned work before changing a handoff')
    actor = decisions._resolve_actor(db, SimpleNamespace(id=str(user_id)),
        minimum_role=UserRole.GUEST, authority_label='authenticated Canvas handoff')
    if not actor.get('ok'):
        return decisions._actor_refusal(actor)
    if not RBACService.check_permission(SimpleNamespace(role=actor['role']), Permission.AGENT_RUN):
        return decisions._refused('Current role lacks the required permission',
            http_status=403, error_code='PERMISSION_DENIED')
    if read_only and not str(operation_id or '').strip():
        return decisions._refused('operation_id is required', http_status=422, error_code='VALIDATION_ERROR')
    try:
        operation_id = decisions._operation_id('canvas-handoff', operation_id)
    except ValueError:
        return decisions._refused('operation_id is malformed', http_status=422, error_code='VALIDATION_ERROR')
    context, result, input_schema, output_schema = copy.deepcopy((context, result, input_schema, output_schema))
    if not read_only and kind in ('accept', 'reject') and not agent_id:
        return decisions._refused('Receiving agent is required', http_status=422, error_code='VALIDATION_ERROR')
    target_id = str(canvas_id if kind == 'create' else handoff_id)
    payload = ({'from_agent_id': from_agent_id, 'to_agent_id': to_agent_id, 'context': context,
                'reason': reason, 'input_schema': input_schema, 'output_schema': output_schema}
               if kind == 'create' else {'agent_id': agent_id, 'reason': reason, 'result': result})
    base = {'operation_id': operation_id, 'schema': decisions.REVIEW_SCHEMA, 'action': _ACTIONS[kind],
            'event_type': AuditEventType.UPDATE.value, 'target_id': target_id, 'actor_id': actor['id'],
            'request_digest': decisions._request_digest(_ACTIONS[kind], target_id, payload)}
    def authority(expected):
        return decisions._feedback_authority_matches(expected, actor)
    def resource(metadata):
        identity = (metadata.get('extra') or {}).get('locator', {}).get('handoff_id')
        return isinstance(identity, str) and metadata.get('resource') == 'canvas_handoff:' + identity
    def verified_material(expected):
        with decisions._fresh_session(db) as fresh:
            material = _result_material(fresh, expected['extra']['locator'], actor)
            # Resolve the current principal after capturing response material;
            # replay cannot certify a result across an intervening role loss.
            current = decisions._resolve_actor(fresh, SimpleNamespace(id=actor['id']),
                minimum_role=UserRole.GUEST, authority_label='original handoff readback')
            if (not current.get('ok') or not decisions._feedback_authority_matches(expected, current)
                    or not RBACService.check_permission(SimpleNamespace(role=current['role']), Permission.AGENT_RUN)):
                return None
            if material is None or decisions._state_digest(
                    {'state': material, 'decision': expected['extra']}) != expected['result_digest']:
                return None
            if expected['result_status'] == 'completed':
                from core.agent_coordination import AgentHandoffProtocol
                raw_schema = material['handoff']['output_schema']
                declared = json.loads(raw_schema) if isinstance(raw_schema, str) else raw_schema
                raw_result = material['handoff']['result']
                output = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
                if declared is not None and not AgentHandoffProtocol(fresh).validate_handoff_payload(output, declared):
                    return None
            return material
    def check(expected):
        return verified_material(expected) is not None
    def data(expected):
        material = verified_material(expected)
        if material is None:
            raise ValueError('Original handoff unavailable')
        value = {'handoff_id': expected['extra']['locator']['handoff_id'], 'status': expected['result_status']}
        messages = {'pending': 'Handoff initiated', 'accepted': 'Handoff accepted', 'rejected': 'Handoff rejected'}
        if expected['result_status'] == 'completed':
            raw = material['handoff']['result']
            value['result'] = json.loads(raw) if isinstance(raw, str) else raw
        else:
            value['message'] = expected['extra'].get('message') or messages[expected['result_status']]
        return value
    if read_only:
        try:
            with decisions._fresh_session(db) as fresh:
                row = fresh.get(AuditLog, operation_id)
                if row is None:
                    return decisions._effect_unknown(operation_id, target_id)
                if row.user_id != actor['id'] or row.tenant_id != actor['tenant_id'] or row.action != _ACTIONS[kind]:
                    return decisions._refused('Handoff operation not found', http_status=404, error_code='NOT_FOUND')
                metadata = json.loads(row.metadata_json or '{}')
                base = decisions._expected_from_metadata(metadata, operation_id=operation_id)
            return _original(decisions._replay(db, operation_id, base, authority=actor, target_check=check,
                success_data=data, authority_check=authority, resource_check=resource)) or decisions._effect_unknown(operation_id, target_id)
        except Exception:
            return decisions._committed_unverified(operation_id, {'status': 'unavailable'}, target_id=target_id)
    replay = decisions._replay(db, operation_id, base, authority=actor, target_check=check,
        success_data=data, authority_check=authority, resource_check=resource)
    if replay is not None:
        return _original(replay)
    try:
        from core.agent_coordination import AgentHandoffProtocol
        validator = AgentHandoffProtocol(db).validate_handoff_payload
        if kind == 'create':
            if not all((canvas_id, from_agent_id, to_agent_id)):
                return decisions._refused('Canvas and both agents are required', http_status=422, error_code='VALIDATION_ERROR')
            if input_schema is not None and not validator(context, input_schema):
                return decisions._refused('Handoff context does not match its schema', http_status=422, error_code='VALIDATION_ERROR')
            identity = str(uuid.uuid5(uuid.NAMESPACE_URL, operation_id))
            source = _scope(db, actor, canvas_id, from_agent_id, to_agent_id, claim=True)
            prior = None
            row = AgentHandoff(id=identity, canvas_id=str(canvas_id), from_agent_id=str(from_agent_id),
                to_agent_id=str(to_agent_id), tenant_id=source['source']['canvas']['tenant_id'] or actor['tenant_id'],
                status='pending', context=context, reason=reason, input_schema=input_schema,
                output_schema=output_schema, initiated_at=datetime.now(timezone.utc))
            db.add(row)
        else:
            with decisions._fresh_session(db) as fresh:
                snapshot = _physical(fresh, str(handoff_id))
                existing = fresh.get(AgentHandoff, str(handoff_id))
                if existing is None:
                    return decisions._refused('Handoff not found', http_status=404, error_code='NOT_FOUND')
                canvas_id, from_agent_id, to_agent_id = existing.canvas_id, existing.from_agent_id, existing.to_agent_id
                required_status = 'accepted' if kind == 'complete' else 'pending'
                if agent_id is not None and str(agent_id) != str(to_agent_id):
                    return decisions._refused('Handoff agent not found', http_status=404, error_code='NOT_FOUND')
                declared_output = existing.output_schema
            source = _scope(db, actor, canvas_id, from_agent_id, to_agent_id, claim=True)
            if str(snapshot['tenant_id']) != str(source['source']['canvas']['tenant_id'] or actor['tenant_id']):
                db.rollback()
                return decisions._refused('Handoff not found', http_status=404, error_code='NOT_FOUND')
            if snapshot['status'] != required_status:
                db.rollback()
                return decisions._conflict('Handoff state changed or is terminal', code='STALE_HANDOFF')
            if kind == 'complete' and (not isinstance(result, dict) or (declared_output is not None and not validator(result, declared_output))):
                db.rollback()
                return decisions._refused('Handoff result does not match its schema', http_status=422, error_code='VALIDATION_ERROR')
            if not _claim_handoff(db, snapshot):
                db.rollback()
                return decisions._conflict('Handoff material changed', code='STALE_HANDOFF')
            prior = snapshot
            row = db.query(AgentHandoff).filter(AgentHandoff.id == str(handoff_id)).populate_existing().one()
            row.status = _STATUS[kind]
            if kind == 'complete':
                row.result = result
                row.completed_at = datetime.now(timezone.utc)
            else:
                row.responded_at = datetime.now(timezone.utc)
                if kind == 'reject':
                    row.rejection_reason = reason
        db.flush()
        locator = {'handoff_id': str(row.id), 'canvas_id': str(canvas_id),
                   'from_agent_id': str(from_agent_id), 'to_agent_id': str(to_agent_id)}
        extra = {'locator': locator, 'actor_workspace_id': actor['raw_workspace_id'],
                 'actor_tenant_id': actor['raw_tenant_id'], 'actor_status': actor['status'], 'actor_role': actor['role']}
        from_row = db.get(AgentRegistry, str(from_agent_id))
        to_row = db.get(AgentRegistry, str(to_agent_id))
        if kind == 'create':
            extra['message'] = f'Handoff initiated from {from_row.name} to {to_row.name}'
        material = _result_material(db, locator, actor)
        expected = {**base, 'target_tenant_id': row.tenant_id,
            'target_workspace_id': source['source']['canvas']['workspace_id'], 'agent_name': 'Canvas handoff decision',
            'prior_status': prior['status'] if prior else 'absent', 'result_status': row.status,
            'prior_digest': decisions._state_digest(prior),
            'result_digest': decisions._state_digest({'state': material, 'decision': extra}),
            'actor_role': actor['role'], 'tenant_id': actor['tenant_id'], 'resource': 'canvas_handoff:' + str(row.id),
            'extra': extra}
        success = {'handoff_id': str(row.id), 'status': row.status}
        if kind == 'complete': success['result'] = row.result
        else: success['message'] = extra.get('message') or {'create': 'Handoff initiated', 'accept': 'Handoff accepted', 'reject': 'Handoff rejected'}[kind]
        notification = {'handoff_id': str(row.id), 'status': row.status,
            'canvas_id': str(canvas_id), 'from_agent_id': str(from_agent_id), 'to_agent_id': str(to_agent_id),
            'timestamp': datetime.now(timezone.utc).isoformat()}
        if kind == 'create':
            notification.update(context=context, reason=reason, initiated_by=actor['id'],
                from_agent={'id': str(from_row.id), 'name': from_row.name, 'role': from_row.category},
                to_agent={'id': str(to_row.id), 'name': to_row.name, 'role': to_row.category})
        if kind == 'complete': notification['result'] = result
        if kind == 'reject': notification['reason'] = reason
        room_tenant = row.tenant_id
    except CanvasAuthorityError as exc:
        if exc.code != 'CALLER_TRANSACTION_OWNED': db.rollback()
        return decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code)
    except Exception as exc:
        db.rollback()
        logger.warning('Handoff preparation refused: error_class=%s', type(exc).__name__)
        return decisions._not_applied('Handoff preparation rolled back')
    try:
        outcome = _original(decisions._commit_and_verify(db, expected=expected,
            audit_row=decisions._audit_row(expected=expected, actor=actor), target_check=lambda: check(expected),
            success_data=success, authority=actor, replay_check=check, replay_data=data,
            authority_check=authority, resource_check=resource))
    except Exception:
        return decisions._effect_unknown(operation_id, target_id)
    if outcome.get('status') == 'verified':
        try:
            from core.websockets import get_connection_manager
            manager = get_connection_manager()
            event = manager.AGENT_HANDOFF if kind == 'create' else manager.AGENT_ACTION_COMPLETE if kind == 'complete' else manager.AGENT_COORDINATION_RESPONSE
            await manager.broadcast_event(f'tenant:{room_tenant}:canvas:{canvas_id}', event, notification)
        except Exception as exc:
            logger.warning('Committed handoff notification unavailable: error_class=%s', type(exc).__name__)
    return outcome


def read_handoffs(db, *, user_id, canvas_id, status=None):
    from services.canvas_context_service import CanvasContextService, _canvas_context_source_material
    from core.agent_access import scoped_agent_for_scope
    actor = decisions._resolve_actor(db, SimpleNamespace(id=str(user_id)),
        minimum_role=UserRole.GUEST, authority_label='authenticated handoff reader')
    if not actor.get('ok'):
        return decisions._actor_refusal(actor)
    if not RBACService.check_permission(SimpleNamespace(role=actor['role']), Permission.AGENT_VIEW):
        return decisions._refused('Current role lacks the required permission',
            http_status=403, error_code='PERMISSION_DENIED')
    try:
        with decisions._fresh_session(db) as fresh:
            service = CanvasContextService(fresh, tenant_id=actor['tenant_id'])
            authority = service._read_context_authority(str(canvas_id), actor['id'])
            source = authority['source_material']
            if source['canvas'] is None:
                return decisions._refused('Canvas not found', http_status=404, error_code='NOT_FOUND')
            query = fresh.query(AgentHandoff).filter(AgentHandoff.canvas_id == str(canvas_id),
                AgentHandoff.tenant_id == (source['canvas']['tenant_id'] or actor['tenant_id']))
            if status is not None:
                query = query.filter(AgentHandoff.status == status)
            items = []
            for row in query.all():
                if any(scoped_agent_for_scope(fresh, authority['agent_scope'], identity) is None
                       for identity in (row.from_agent_id, row.to_agent_id)):
                    continue
                items.append({'handoff_id': str(row.id), 'from_agent_id': row.from_agent_id,
                    'to_agent_id': row.to_agent_id, 'status': row.status, 'reason': row.reason,
                    'initiated_at': row.initiated_at.isoformat() if row.initiated_at else None})
            current = decisions._resolve_actor(fresh, SimpleNamespace(id=actor['id']),
                minimum_role=UserRole.GUEST, authority_label='current handoff reader')
            if not current.get('ok') or any(current.get(key) != actor.get(key) for key in
                    ('id', 'status', 'role', 'raw_tenant_id', 'raw_workspace_id')):
                return decisions._refused('Handoff reader changed', http_status=403, error_code='AUTHORITY_CHANGED')
            if _canvas_context_source_material(fresh, str(canvas_id)) != source:
                return decisions._conflict('Canvas source changed during read', code='STALE_SOURCE')
            return {'status': 'verified', 'data': items}
    except CanvasAuthorityError as exc:
        return decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code)
    except Exception as exc:
        logger.warning('Handoff read unavailable: error_class=%s', type(exc).__name__)
        return decisions._refused('Handoff read unavailable', http_status=503, error_code='READBACK_UNAVAILABLE')
