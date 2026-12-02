"""Project operation framing using the existing decision receipt engine.

Project authority and material CAS stay in the existing route preparations.
This module supplies their local transaction/receipt boundary, not a new ledger.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import Text, cast
from sqlalchemy.exc import IntegrityError

from core import agent_decision_write_service as decisions
from core.models import AuditEventType, AuditLog, UserRole, Workspace
from core.orm_transaction_ownership import caller_has_orm_writes
from core.personal_scope import resolve_tenant_id
from service_delivery.models import Project


def _material(db, identity, actor):
    found = db.query(Project, cast(Project.metadata_json, Text), Workspace).join(
        Workspace, Workspace.id == Project.workspace_id).filter(
            Project.id == identity, Project.workspace_id == actor['workspace_id']
        ).populate_existing().first()
    if found is None:
        return None, None
    row, raw_metadata, workspace = found
    if resolve_tenant_id(workspace) != actor['tenant_id']:
        return None, None
    return row, {
        'id': row.id, 'workspace_id': row.workspace_id,
        'workspace_tenant': workspace.tenant_id,
        'name': row.name, 'description': row.description,
        'raw_metadata': raw_metadata,
    }


async def write_project_operation(db, *, actor_user, payload, kind,
                                  prepare, serialize, project_id=None, read_only=False):
    if decisions.caller_work_pending(db) or caller_has_orm_writes(db):
        return decisions._not_applied('Finish caller-owned work before changing a project')
    actor = decisions._resolve_actor(
        db, actor_user, minimum_role=UserRole.GUEST,
        authority_label='authenticated project writer')
    if not actor.get('ok'):
        return decisions._actor_refusal(actor)
    for field, actual in (('expected_actor_id', actor['id']),
                          ('expected_workspace_id', actor['workspace_id']),
                          ('expected_tenant_id', actor['tenant_id'])):
        if field in payload and payload[field] != actual:
            return decisions._refused('Original project scope does not match the current account',
                                      http_status=403, error_code='AUTHORITY_CHANGED')
    if read_only and not str(payload.get('operation_id') or '').strip():
        return decisions._refused('Original operation_id is required', http_status=422,
                                  error_code='VALIDATION_ERROR')
    if payload.get('operation_id') is not None and not isinstance(payload['operation_id'], str):
        return decisions._refused('operation_id must be a string', http_status=422,
                                  error_code='VALIDATION_ERROR')
    try:
        operation_id = decisions._operation_id('project-' + kind, payload.get('operation_id'))
    except ValueError:
        return decisions._refused('operation_id is malformed', http_status=422,
                                  error_code='VALIDATION_ERROR')
    identity = (str(uuid.uuid5(uuid.NAMESPACE_URL, operation_id))
                if kind == 'create' else str(project_id))
    action = 'project_' + kind
    request = {key: value for key, value in payload.items() if key != 'operation_id'}
    base = {
        'operation_id': operation_id, 'schema': decisions.REVIEW_SCHEMA,
        'action': action, 'event_type': AuditEventType.UPDATE.value,
        'target_id': identity, 'actor_id': actor['id'],
        'request_digest': decisions._request_digest(action, identity, request),
    }

    def authority(expected):
        return decisions._feedback_authority_matches(expected, actor)

    def resource(metadata):
        return metadata.get('resource') == 'project:' + identity

    def read_verified(expected):
        with decisions._fresh_session(db) as fresh:
            row, state = _material(fresh, identity, actor)
            if state is None or decisions._state_digest(
                    {'state': state, 'decision': expected['extra']}) != expected['result_digest']:
                return None
            data = serialize(fresh, row, actor['id'])
            current = decisions._resolve_actor(
                fresh, SimpleNamespace(id=actor['id']), minimum_role=UserRole.GUEST,
                authority_label='original project readback')
            if not current.get('ok') or not decisions._feedback_authority_matches(expected, current):
                return None
            return data

    def check(expected):
        return read_verified(expected) is not None

    def data(expected):
        result = read_verified(expected)
        if result is None:
            raise ValueError('Original project could not be verified')
        return result

    replay = decisions._replay(
        db, operation_id, base, authority=actor, target_check=check,
        success_data=data, authority_check=authority, resource_check=resource)
    if replay is not None:
        return replay
    if read_only:
        return decisions._effect_unknown(operation_id, identity)
    # Claim the same principal that supplied the receipt identity before prepare
    # can flush a target; preparations retain their existing exact actor guard.
    if not decisions._claim_actor(db, actor):
        db.rollback()
        return decisions._conflict('Project authority changed', code='AUTHORITY_CHANGED')
    # A same-actor competitor may have committed while the principal claim
    # waited. Release only our no-op claim, then reconcile its durable receipt.
    if db.get(AuditLog, operation_id) is not None:
        db.rollback()
        return decisions._replay(
            db, operation_id, base, authority=actor, target_check=check,
            success_data=data, authority_check=authority, resource_check=resource
        ) or decisions._effect_unknown(operation_id, identity)
    try:
        row, prior = await prepare(identity)
        db.flush()
        _, state = _material(db, identity, actor)
        if state is None:
            db.rollback()
            return decisions._not_applied('Project scope changed; no write was applied')
        extra = {
            'actor_workspace_id': actor['raw_workspace_id'],
            'actor_tenant_id': actor['raw_tenant_id'],
            'actor_status': actor['status'], 'actor_role': actor['role'],
        }
        expected = {
            **base, 'target_tenant_id': actor['tenant_id'],
            'target_workspace_id': actor['workspace_id'],
            'agent_name': 'Project write', 'prior_status': 'absent' if kind == 'create' else 'present',
            'result_status': 'present', 'prior_digest': decisions._state_digest(prior),
            'result_digest': decisions._state_digest({'state': state, 'decision': extra}),
            'actor_role': actor['role'], 'tenant_id': actor['tenant_id'],
            'resource': 'project:' + identity, 'extra': extra,
        }
        success = serialize(db, row, actor['id'])
        if kind == 'update' and getattr(row, '_web_write_no_change', False):
            db.rollback()  # Only guarded no-op claims; no receipt for no change.
            outcome = decisions._no_change(success, 'Project already has these values')
            outcome['data'].update(operation_id=operation_id, audit_id=None)
            return outcome
        audit = decisions._audit_row(expected=expected, actor=actor)
        audit.description = 'Project write recorded'
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        replay = decisions._replay(
            db, operation_id, base, authority=actor, target_check=check,
            success_data=data, authority_check=authority, resource_check=resource)
        return replay or decisions._not_applied('Project preparation rolled back; no write was applied')
    except Exception:
        db.rollback()
        return decisions._not_applied('Project preparation could not be completed')
    return decisions._commit_and_verify(
        db, expected=expected, audit_row=audit, target_check=lambda: check(expected),
        success_data=success, authority=actor, replay_check=check, replay_data=data,
        authority_check=authority, resource_check=resource)
