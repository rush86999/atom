"""Bind an admitted agent job to existing Canvas/Agent authority.

This adapter supplies a trusted resource guard to the existing run admission;
it neither dispatches work nor implements a second permission policy. Durable
bindings contain keyed commitments, never raw Canvas content/configuration.
"""
from types import SimpleNamespace

from sqlalchemy import Text, cast, update
from sqlalchemy.sql.sqltypes import JSON, DateTime

from core import agent_decision_write_service as decisions
from core.canvas_authority import CanvasAuthorityError
from core.models import AgentRegistry, UserRole

_FIELDS = (
    'id', 'tenant_id', 'workspace_id', 'user_id', 'name', 'description',
    'category', 'module_path', 'class_name', 'configuration', 'schedule_config',
    'capabilities', 'status', 'enabled', 'promotion_episode_floor',
    'last_exam_id', 'exam_eligible_at',
)


def _material(db, identity):
    from services.canvas_context_service import _attachment_physical_row
    row = _attachment_physical_row(db, AgentRegistry, identity)
    return None if row is None else {field: row[field] for field in _FIELDS}


def _claim_agent(db, material):
    predicates = []
    for field, value in material.items():
        column = AgentRegistry.__table__.columns[field]
        expression = (cast(column, Text) if isinstance(column.type, (JSON, DateTime))
            or isinstance(getattr(column.type, 'impl', None), JSON) else column)
        predicates.append(expression.is_(None) if value is None else expression == value)
    return db.execute(update(AgentRegistry).where(*predicates)
        .values(updated_at=AgentRegistry.updated_at)
        .execution_options(synchronize_session=False)).rowcount == 1


def _actor_material(actor):
    return {key: actor[key] for key in
        ('id', 'status', 'role', 'raw_tenant_id', 'raw_workspace_id')}


def canvas_run_guard(canvas_id, agent_ids):
    """Return a server-owned guard; callers never supply it through HTTP.

    The guard runs before the existing agent status claim and job/receipt write.
    Exact physical JSON NULL and empty-object material remain distinct.
    """
    roster = tuple(str(value) for value in agent_ids)

    def guard(db, actor, agent):
        from core.agent_access import scoped_agent_for_scope
        from core.orm_transaction_ownership import caller_has_orm_writes
        from services.canvas_context_service import CanvasContextService
        if decisions.caller_work_pending(db) or caller_has_orm_writes(db):
            raise CanvasAuthorityError('Finish caller-owned work before admission',
                status_code=409, code='CALLER_TRANSACTION_OWNED')
        if not roster or len(set(roster)) != len(roster) or str(agent.id) not in roster:
            raise CanvasAuthorityError('A unique scoped roster is required',
                status_code=422, code='INVALID_ROSTER')
        service = CanvasContextService(db, tenant_id=actor['tenant_id'])
        authority = service._read_context_authority(str(canvas_id), actor['id'])
        if authority['source_material']['canvas'] is None:
            raise CanvasAuthorityError('Canvas not found', status_code=404, code='NOT_FOUND')
        materials = []
        with decisions._fresh_session(db) as fresh:
            for identity in roster:
                scoped = scoped_agent_for_scope(fresh, authority['agent_scope'], identity)
                if scoped is None:
                    raise CanvasAuthorityError('Agent not found', status_code=404, code='NOT_FOUND')
                material = _material(fresh, identity)
                if not material['enabled'] or material['status'] in ('running', 'paused', 'deprecated'):
                    raise CanvasAuthorityError('Roster agent is not available',
                        status_code=409, code='AGENT_INVALID_STATE')
                materials.append(material)
        service._guard_context_write(str(canvas_id), actor['id'],
            agent_id=roster[0], additional_agent_ids=roster[1:])
        for material in materials:
            if not _claim_agent(db, material):
                raise CanvasAuthorityError('Roster material changed',
                    status_code=409, code='STALE_ROSTER')
        return {
            'kind': 'canvas', 'canvas_id': str(canvas_id), 'actor': _actor_material(actor),
            'source_commitment': decisions._state_digest(authority['source_material']),
            'agents': [{'id': item['id'], 'status': item['status'],
                'commitment': decisions._state_digest(item)} for item in materials],
        }
    return guard


def admitted_canvas_matches(db, binding, *, agent_id, job_payload):
    """Read-only revalidation used by receipt recovery and canonical dispatch."""
    from core.agent_access import scoped_agent_for_scope
    from services.canvas_context_service import CanvasContextService, _canvas_context_source_material
    try:
        if not isinstance(binding, dict) or binding.get('kind') != 'canvas':
            return False
        frozen_actor = binding['actor']
        actor = decisions._resolve_actor(db, SimpleNamespace(id=frozen_actor['id']),
            minimum_role=UserRole.MEMBER, authority_label='admitted Canvas run')
        if not actor.get('ok') or _actor_material(actor) != frozen_actor:
            return False
        service = CanvasContextService(db, tenant_id=actor['tenant_id'])
        source = service._read_context_authority(binding['canvas_id'], actor['id'])
        if decisions._state_digest(source['source_material']) != binding['source_commitment']:
            return False
        entries = binding['agents']
        identities = [entry['id'] for entry in entries]
        if not identities or len(set(identities)) != len(identities) or str(agent_id) not in identities:
            return False
        for entry in entries:
            if scoped_agent_for_scope(db, source['agent_scope'], entry['id']) is None:
                return False
            material = _material(db, entry['id'])
            # Only this admitted job's own running label replaces its frozen
            # tier. Peer pauses, disabled agents and configuration changes fail.
            if entry['id'] == str(agent_id) and material['status'] == 'running':
                if job_payload.get('prior_status') != entry['status']:
                    return False
                material['status'] = entry['status']
            if decisions._state_digest(material) != entry['commitment']:
                return False
        # Do not certify a snapshot across a role/scope change during readback.
        current = decisions._resolve_actor(db, SimpleNamespace(id=actor['id']),
            minimum_role=UserRole.MEMBER, authority_label='current Canvas run')
        return bool(current.get('ok') and _actor_material(current) == frozen_actor
            and decisions._state_digest(_canvas_context_source_material(db, binding['canvas_id']))
                == binding['source_commitment'])
    except Exception:
        return False
