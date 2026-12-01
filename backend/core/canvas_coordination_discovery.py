"""Owner-only navigation to original Canvas work; never a dispatch authority.

Discovery reuses the SQL ledger and sealed receipts. The selected operation's
existing authoritative GET must still succeed before the browser adopts it.
"""
import json
from datetime import timezone
from types import SimpleNamespace

from sqlalchemy import JSON, cast, func

from core import agent_decision_write_service as decisions
from core.canvas_authority import CanvasAuthorityError
from core.canvas_coordination_execution import ACTION, OPERATION_TYPE, read_original_coordination
from core.models import AuditLog, TaskOperationRecord, UserRole
from core.rbac_service import Permission, RBACService
from core.sql_json import is_postgres, json_field_equals
from services.canvas_context_service import CanvasContextService


def _json_column(db, column):
    # Audit metadata is TEXT. PG needs an explicit JSON cast; SQLite's JSON
    # cast is numeric and must not be used. Malformed PG text is an honest
    # query failure, never an empty-success discovery result.
    return cast(column, JSON) if is_postgres(db) else column


def _candidate_query(db, actor, canvas_id):
    audit_json = _json_column(db, AuditLog.metadata_json)
    record_json = _json_column(db, TaskOperationRecord.result_json)
    audits = db.query(AuditLog.id.label('operation_id'), AuditLog.timestamp.label('created_at')).filter(
        AuditLog.user_id == actor['id'], AuditLog.tenant_id == actor['tenant_id'],
        AuditLog.action == ACTION,
        json_field_equals(db, audit_json, '$.target_id', canvas_id),
        json_field_equals(db, audit_json, '$.extra.actor_workspace_id', actor['raw_workspace_id']),
        json_field_equals(db, audit_json, '$.extra.actor_tenant_id', actor['raw_tenant_id']),
    )
    records = db.query(TaskOperationRecord.operation_id.label('operation_id'),
                       TaskOperationRecord.created_at.label('created_at')).filter(
        TaskOperationRecord.operation_type == OPERATION_TYPE,
        TaskOperationRecord.run_id == 'canvas:' + canvas_id,
        TaskOperationRecord.workspace_id == actor['workspace_id'],
        TaskOperationRecord.tenant_id == actor['raw_tenant_id'],
        json_field_equals(db, record_json, '$.plan.actor_id', actor['id']),
        json_field_equals(db, record_json, '$.plan.canvas_id', canvas_id),
    )
    candidates = audits.union_all(records).subquery()
    created = func.max(candidates.c.created_at)
    return db.query(candidates.c.operation_id, created.label('created_at')).group_by(
        candidates.c.operation_id).order_by(created.desc(), candidates.c.operation_id.desc())


def _owned_receipt(db, actor, canvas_id, operation_id):
    """Unsigned record JSON is only a candidate, never ownership proof."""
    audit = db.get(AuditLog, operation_id, populate_existing=True)
    if audit is None:
        return None
    try:
        expected = decisions._expected_from_metadata(json.loads(audit.metadata_json or '{}'),
                                                      operation_id=operation_id)
        extra = expected.get('extra') or {}
        if (expected.get('action') != ACTION or expected.get('actor_id') != actor['id']
                or expected.get('tenant_id') != actor['tenant_id']
                or expected.get('target_id') != canvas_id
                or extra.get('actor_workspace_id') != actor['raw_workspace_id']
                or extra.get('actor_tenant_id') != actor['raw_tenant_id']
                or not isinstance(extra.get('record_id'), str)
                or expected.get('resource') != 'canvas_coordination:' + extra['record_id']
                or decisions._verify_audit(db, expected).get('status') != 'verified'):
            return None
        return expected
    except (TypeError, ValueError, KeyError, AttributeError):
        return None


def list_original_coordinations(db, *, user_id, canvas_id, limit=20, offset=0):
    """Bounded read of this active caller's own originals on this Canvas.

    Healthy entries survive beside an opaque integrity gap. No identifier or
    task/roster is returned without a sealed original-owner receipt. Missing
    counterparts cannot silently authorize replacing an unknown original.
    Caller-owned ORM edits are never flushed, committed or rolled back.
    """
    if type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or not 0 <= offset <= 10000:
        return decisions._refused('Invalid task discovery page', http_status=422, error_code='VALIDATION_ERROR')
    try:
        with decisions._fresh_session(db) as fresh:
            actor = decisions._resolve_actor(fresh, SimpleNamespace(id=str(user_id)),
                minimum_role=UserRole.MEMBER, authority_label='Canvas task discovery')
            if not actor.get('ok'):
                return decisions._actor_refusal(actor)
            if not RBACService.check_permission(SimpleNamespace(role=actor['role']), Permission.AGENT_VIEW):
                return decisions._refused('Current role cannot view agents', http_status=403,
                                          error_code='PERMISSION_DENIED')
            service = CanvasContextService(fresh, tenant_id=actor['tenant_id'])
            scope = service._read_context_authority(str(canvas_id), actor['id'])
            rows = _candidate_query(fresh, actor, str(canvas_id)).offset(offset).limit(limit + 1).all()
            items = []
            unresolved = False
            for candidate in rows[:limit]:
                identity = candidate.operation_id
                expected = _owned_receipt(fresh, actor, str(canvas_id), identity)
                if expected is None:
                    unresolved = True
                    continue
                current = read_original_coordination(fresh, user_id=actor['id'], operation_id=identity)
                report = current.get('data') or {}
                state = report.get('status') if current.get('status') == 'verified' else None
                known = {'admitted', 'running', 'waiting', 'completed', 'partial', 'failed', 'cancelled', 'uncertain'}
                if (state not in known or current.get('canvas_id') != str(canvas_id)
                        or report.get('success') is not (state == 'completed')):
                    state = 'unverified'
                if (state in ('unverified', 'uncertain') or report.get('do_not_repeat') is True
                        or report.get('requires_reconciliation') is True):
                    unresolved = True
                created = candidate.created_at
                if created is not None and created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                items.append({'operation_id': identity, 'canvas_id': str(canvas_id),
                              'status': state, 'created_at': created.isoformat() if created else None})
            latest_actor = decisions._resolve_actor(fresh, SimpleNamespace(id=actor['id']),
                minimum_role=UserRole.MEMBER, authority_label='Canvas task discovery')
            if not latest_actor.get('ok'):
                return decisions._actor_refusal(latest_actor)
            fields = ('id', 'role', 'status', 'tenant_id', 'workspace_id', 'raw_tenant_id', 'raw_workspace_id')
            if any(latest_actor.get(key) != actor.get(key) for key in fields):
                return decisions._refused('Current authority changed', http_status=403,
                                          error_code='AUTHORITY_CHANGED')
            latest = service._read_context_authority(str(canvas_id), actor['id'])
            if decisions._state_digest(latest['source_material']) != decisions._state_digest(scope['source_material']):
                return decisions._refused('Canvas changed during task discovery', http_status=409,
                                          error_code='STALE_SOURCE')
            return {'status': 'verified', 'data': {'actor_id': actor['id'], 'canvas_id': str(canvas_id),
                'items': items, 'requires_reconciliation': unresolved, 'has_more': len(rows) > limit,
                'next_offset': offset + min(len(rows), limit), 'limit': limit},
                'verification': {'status': 'verified', 'effect': 'none', 'replay': 'read_only'}}
    except CanvasAuthorityError as exc:
        return decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code)
    except Exception as exc:
        decisions.logger.warning('Canvas task discovery unavailable: error_class=%s', type(exc).__name__)
        return decisions._refused('Original task discovery unavailable', http_status=503,
                                  error_code='DISCOVERY_UNAVAILABLE')
