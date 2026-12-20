from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core import workflow_endpoints, workflow_event_worker
from core.database import Base
from core.models import (
    AuditLog,
    Tenant,
    User,
    WorkflowExecution,
    Workspace,
    user_workspaces,
)
from core.workspace_table_models import (
    WorkspaceTable,
    WorkspaceTableColumn,
    WorkspaceTableCorrectionReceipt,
    WorkspaceTableRow,
    WorkspaceTableTriggerBinding,
    WorkspaceTableTriggerIntent,
    WorkspaceTableWorkflowEffect,
)
from core.workspace_table_service import WorkspaceTableService
import core.workspace_table_trigger_dispatch as trigger_dispatch
from core.workflow_event_reservation_audit import audit_id

TABLES = [
    Tenant.__table__,
    Workspace.__table__,
    User.__table__,
    user_workspaces,
    WorkspaceTable.__table__,
    WorkspaceTableColumn.__table__,
    WorkspaceTableRow.__table__,
    WorkspaceTableCorrectionReceipt.__table__,
    WorkspaceTableTriggerBinding.__table__,
    WorkspaceTableTriggerIntent.__table__,
    WorkspaceTableWorkflowEffect.__table__,
    WorkflowExecution.__table__,
    AuditLog.__table__,
]


def _run(coro):
    return asyncio.run(coro)


class _AsyncSessionAdapter:
    def __init__(self, session):
        self._session = session

    async def run_sync(self, fn):
        return fn(self._session)


class _SyncBackedStateManager:
    """Synthetic async manager over the same sync SQLite test database."""

    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.reserve_calls = 0

    async def get_execution_state(self, execution_id):
        with self.session_factory() as db:
            row = (
                db.query(WorkflowExecution)
                .filter(WorkflowExecution.execution_id == execution_id)
                .one_or_none()
            )
            if row is None:
                return None
            return {
                "execution_id": row.execution_id,
                "workflow_id": row.workflow_id,
                "status": row.status,
                "version": row.version,
                "input_data": json.loads(row.input_data) if row.input_data else {},
                "steps": json.loads(row.steps) if row.steps else {},
                "outputs": json.loads(row.outputs) if row.outputs else {},
                "context": json.loads(row.context) if row.context else {},
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                "error": row.error,
            }

    async def verify_event_authority(self, guard):
        with self.session_factory() as db:
            await guard(_AsyncSessionAdapter(db))
            db.commit()

    async def reserve_event_execution(
        self,
        workflow_id,
        input_data,
        *,
        execution_id,
        identity=None,
        admission,
        reservation_guard=None,
    ):
        from core.execution_state_manager import (
            EVENT_ADMISSION_KEY,
            EXECUTION_SCOPE_KEY,
        )

        self.reserve_calls += 1
        now = datetime.now(timezone.utc)
        durable_inputs = dict(input_data)
        durable_inputs.pop(EVENT_ADMISSION_KEY, None)
        durable_inputs.pop(EXECUTION_SCOPE_KEY, None)
        durable_inputs[EXECUTION_SCOPE_KEY] = dict(identity)
        durable_context = {
            EVENT_ADMISSION_KEY: dict(admission, execution_id=execution_id)
        }
        receipt = {
            "user_id": identity["user_id"],
            "owner_id": identity["user_id"],
            "tenant_id": identity["tenant_id"],
        }
        try:
            with self.session_factory() as db:
                if reservation_guard is not None:
                    await reservation_guard(_AsyncSessionAdapter(db))
                db.add(
                    WorkflowExecution(
                        execution_id=execution_id,
                        workflow_id=workflow_id,
                        status="PENDING",
                        input_data=json.dumps(durable_inputs),
                        steps=json.dumps({}),
                        outputs=json.dumps({}),
                        context=json.dumps(durable_context),
                        version=1,
                        created_at=now,
                        updated_at=now,
                        **receipt,
                    )
                )
                db.commit()
        except IntegrityError:
            existing = await self.get_execution_state(execution_id)
            if existing is None:
                raise
            return existing, False
        return await self.get_execution_state(execution_id), True


@pytest.fixture()
def session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=TABLES)
    factory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        yield factory
    finally:
        Base.metadata.drop_all(engine, tables=TABLES)
        engine.dispose()


@pytest.fixture()
def workflow_env(monkeypatch):
    workflows: list[dict] = []
    monkeypatch.setattr(workflow_endpoints, "load_workflows", lambda: workflows)
    monkeypatch.setattr(
        workflow_endpoints, "load_workflows_strict", lambda: list(workflows)
    )

    async def fake_require_workflow_executor(user, steps):
        return None

    monkeypatch.setattr(
        workflow_endpoints, "require_workflow_executor", fake_require_workflow_executor
    )
    monkeypatch.setattr(workflow_endpoints, "_validate_workflow_dag", lambda w: None)
    monkeypatch.setattr(
        workflow_endpoints, "_validate_required_action_inputs", lambda w: None
    )
    from core.rbac_service import RBACService

    monkeypatch.setattr(
        RBACService, "check_permission", lambda user, permission: True
    )
    return workflows


def _seed_scope_and_table(session_factory):
    suffix = uuid.uuid4().hex[:8]
    with session_factory() as db:
        tenant = Tenant(
            id=f"tenant-{suffix}",
            name=f"Tenant {suffix}",
            subdomain=f"t-{suffix}",
            edition="enterprise",
            is_active=True,
        )
        db.add(tenant)
        db.flush()
        workspace = Workspace(
            id=f"ws-{suffix}",
            name=f"Workspace {suffix}",
            tenant_id=tenant.id,
            status="active",
        )
        db.add(workspace)
        db.flush()
        user = User(
            id=f"user-{suffix}",
            tenant_id=tenant.id,
            workspace_id=workspace.id,
            email=f"{suffix}@example.com",
            first_name="Table",
            last_name="Owner",
            role="owner",
            status="active",
            is_active=True,
        )
        db.add(user)
        db.flush()
        service = WorkspaceTableService(db, actor_user_id=str(user.id))
        table = service.create_table(
            "Dispatch Table",
            columns=[{"name": "Title", "type": "text", "required": True}],
        )
        db.commit()
        return {
            "tenant_id": tenant.id,
            "workspace_id": workspace.id,
            "user_id": user.id,
            "table_id": table.id,
        }


def _workflow_definition(
    workflow_id: str,
    node_id: str,
    table_id: str,
    scope: dict,
    *,
    event_type: str = "row_created",
    nodes: list | None = None,
    connections: list | None = None,
    enabled: bool = True,
):
    if nodes is None:
        nodes = [
            {
                "id": node_id,
                "type": "trigger",
                "title": "Table trigger",
                "description": "",
                "position": {"x": 0.0, "y": 0.0},
                "config": {
                    "workspace_table_trigger": {
                        "table_id": str(table_id),
                        "event_type": event_type,
                    }
                },
                "connections": [],
            }
        ]
    return {
        "id": workflow_id,
        "name": "Table Trigger Workflow",
        "description": "Synthetic dispatch workflow",
        "version": "1.0",
        "nodes": nodes,
        "connections": connections or [],
        "triggers": ["workspace_table"],
        "enabled": enabled,
        "created_by": scope["user_id"],
        "tenant_id": scope["tenant_id"],
        "workspace_id": scope["workspace_id"],
    }


def _seed_trigger(
    session_factory,
    workflows,
    *,
    source: str = "api",
    receipt_source: str | None = None,
    status: str = "pending",
    binding_enabled: bool = True,
    binding_revision: int = 1,
    event_type: str = "row_created",
    node_id: str = "trigger-1",
    workflow_id: str | None = None,
    non_root: bool = False,
    workflow_enabled: bool = True,
):
    scope = _seed_scope_and_table(session_factory)
    workflow_id = workflow_id or f"wf-{uuid.uuid4().hex[:8]}"
    nodes = None
    connections = None
    if non_root:
        nodes = [
            {
                "id": "action-1",
                "type": "action",
                "title": "Preceding action",
                "description": "",
                "position": {"x": 0.0, "y": 0.0},
                "config": {},
                "connections": [],
            },
            {
                "id": node_id,
                "type": "trigger",
                "title": "Non-root trigger",
                "description": "",
                "position": {"x": 0.0, "y": 0.0},
                "config": {
                    "workspace_table_trigger": {
                        "table_id": scope["table_id"],
                        "event_type": event_type,
                    }
                },
                "connections": [],
            },
        ]
        connections = [
            {"id": "c1", "source": "action-1", "target": node_id}
        ]
    workflows.append(
        _workflow_definition(
            workflow_id,
            node_id,
            scope["table_id"],
            scope,
            event_type=event_type,
            nodes=nodes,
            connections=connections,
            enabled=workflow_enabled,
        )
    )
    binding_id = f"binding-{uuid.uuid4().hex[:8]}"
    receipt_id = f"receipt-{uuid.uuid4().hex[:8]}"
    row_id = f"row-{uuid.uuid4().hex[:8]}"
    intent_id = f"intent-{uuid.uuid4().hex[:8]}"
    with session_factory() as db:
        binding = WorkspaceTableTriggerBinding(
            id=binding_id,
            workspace_id=scope["workspace_id"],
            tenant_id=scope["tenant_id"],
            table_id=scope["table_id"],
            owner_user_id=scope["user_id"],
            workflow_id=workflow_id,
            trigger_node_id=node_id,
            event_type=event_type,
            enabled=binding_enabled,
            revision=binding_revision,
        )
        db.add(binding)
        db.flush()
        receipt = WorkspaceTableCorrectionReceipt(
            id=receipt_id,
            workspace_id=scope["workspace_id"],
            tenant_id=scope["tenant_id"],
            table_id=scope["table_id"],
            row_id=row_id,
            action="create",
            event_type=event_type,
            source=receipt_source or source,
            actor_user_id=scope["user_id"],
            after_state={"Title": "Committed row"},
            after_revision=1,
        )
        db.add(receipt)
        db.flush()
        intent = WorkspaceTableTriggerIntent(
            id=intent_id,
            workspace_id=scope["workspace_id"],
            tenant_id=scope["tenant_id"],
            table_id=scope["table_id"],
            row_id=row_id,
            receipt_id=receipt_id,
            binding_id=binding_id,
            binding_revision=binding_revision,
            event_type=event_type,
            source=source,
            actor_user_id=scope["user_id"],
            status=status,
            idempotency_key=f"idem-{uuid.uuid4().hex}",
            payload_json={"Title": "Committed row"},
        )
        db.add(intent)
        db.commit()
    return {
        **scope,
        "workflow_id": workflow_id,
        "node_id": node_id,
        "binding_id": binding_id,
        "receipt_id": receipt_id,
        "intent_id": intent_id,
        "row_id": row_id,
    }


def _execute_states(session_factory):
    with session_factory() as db:
        return [
            {
                "execution_id": row.execution_id,
                "workflow_id": row.workflow_id,
                "status": row.status,
                "context": json.loads(row.context),
                "input_data": json.loads(row.input_data),
            }
            for row in db.query(WorkflowExecution).order_by(
                WorkflowExecution.execution_id
            ).all()
        ]


def test_dispatch_commits_internal_projection_reservation_audit_and_ack(
    session_factory, workflow_env
):
    seeded = _seed_trigger(session_factory, workflow_env)
    manager = _SyncBackedStateManager(session_factory)

    result = _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    )

    assert result == 1
    states = _execute_states(session_factory)
    assert len(states) == 1
    state = states[0]
    execution_id = state["execution_id"]
    assert execution_id.startswith("evt_")
    admission = state["context"]["_atom_event_admission"]
    assert admission["connection_id"] == seeded["binding_id"]
    assert admission["source"] == trigger_dispatch.WORKSPACE_TABLE_TRIGGER_SOURCE
    assert admission["provider_event_id"] == seeded["receipt_id"]
    assert admission["subscription_id"] == seeded["node_id"]
    assert admission["owner_id"] == seeded["user_id"]
    snapshot = admission["workflow_snapshot"]
    subscription = snapshot["event_subscriptions"][0]
    assert subscription["connection_id"] == seeded["binding_id"]
    assert subscription["source"] == trigger_dispatch.WORKSPACE_TABLE_TRIGGER_SOURCE
    trigger_node = next(
        node for node in snapshot["nodes"] if node["id"] == seeded["node_id"]
    )
    assert trigger_node["config"]["event_subscription"] == subscription
    event = state["input_data"]["event"]
    assert event["connection_id"] == seeded["binding_id"]
    assert event["source"] == trigger_dispatch.WORKSPACE_TABLE_TRIGGER_SOURCE
    assert event["payload"] == {"Title": "Committed row"}

    with session_factory() as db:
        intent = db.get(WorkspaceTableTriggerIntent, seeded["intent_id"])
        assert intent.status == trigger_dispatch.INTENT_STATUS_DELIVERED
        assert intent.delivered_at is not None
        assert intent.last_error is None
        audit = db.get(AuditLog, audit_id(execution_id))
        assert audit is not None
        assert audit.event_type == "workflow_event_reserved"
        assert db.get(
            WorkspaceTableCorrectionReceipt, seeded["receipt_id"]
        ) is not None
    # The persistent saved workflow was never mutated by the private projection.
    saved = workflow_env[0]
    assert "event_subscriptions" not in saved
    assert "event_subscription" not in saved["nodes"][0]["config"]


def test_restart_replay_reuses_run_after_unacknowledged_reservation(
    session_factory, workflow_env, monkeypatch
):
    seeded = _seed_trigger(session_factory, workflow_env)
    manager = _SyncBackedStateManager(session_factory)
    original_ack = trigger_dispatch._acknowledge_intent

    def interrupted_ack(ctx, db_factory):
        raise RuntimeError("process stopped before acknowledgment")

    monkeypatch.setattr(trigger_dispatch, "_acknowledge_intent", interrupted_ack)
    first = _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    )
    assert first == 0
    states = _execute_states(session_factory)
    assert len(states) == 1
    execution_id = states[0]["execution_id"]
    with session_factory() as db:
        intent = db.get(WorkspaceTableTriggerIntent, seeded["intent_id"])
        assert intent.status == trigger_dispatch.INTENT_STATUS_RESERVED
        assert intent.delivered_at is None
        assert intent.last_error.startswith("deferred:")

    # Simulated restart: a fresh manager sees the committed reservation and
    # the second pass reuses it rather than creating another run.
    monkeypatch.setattr(trigger_dispatch, "_acknowledge_intent", original_ack)
    restarted = _SyncBackedStateManager(session_factory)
    second = _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=restarted
        )
    )
    assert second == 1
    assert restarted.reserve_calls == 0
    states = _execute_states(session_factory)
    assert [state["execution_id"] for state in states] == [execution_id]
    with session_factory() as db:
        intent = db.get(WorkspaceTableTriggerIntent, seeded["intent_id"])
        assert intent.status == trigger_dispatch.INTENT_STATUS_DELIVERED
        assert intent.delivered_at is not None
        assert intent.last_error is None
        assert db.query(AuditLog).count() == 1


def test_preflight_rejects_disabled_binding_after_reservation(
    session_factory, workflow_env, monkeypatch
):
    seeded = _seed_trigger(session_factory, workflow_env)
    manager = _SyncBackedStateManager(session_factory)
    assert _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    ) == 1
    execution_id = _execute_states(session_factory)[0]["execution_id"]

    with session_factory() as db:
        binding = db.get(WorkspaceTableTriggerBinding, seeded["binding_id"])
        binding.enabled = False
        db.commit()
    state = _run(manager.get_execution_state(execution_id))
    monkeypatch.setattr(workflow_event_worker, "_open_db", lambda: session_factory())

    with pytest.raises(workflow_event_worker._PermanentRefusal) as exc_info:
        _run(
            workflow_event_worker.dispatch_preflight(
                execution_id, state, dict(workflow_env[0])
            )
        )
    assert exc_info.value.failure_code == trigger_dispatch.REFUSAL_BINDING_DISABLED


def test_preflight_rejects_changed_binding_revision_after_reservation(
    session_factory, workflow_env, monkeypatch
):
    seeded = _seed_trigger(session_factory, workflow_env)
    manager = _SyncBackedStateManager(session_factory)
    assert _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    ) == 1
    execution_id = _execute_states(session_factory)[0]["execution_id"]

    with session_factory() as db:
        binding = db.get(WorkspaceTableTriggerBinding, seeded["binding_id"])
        binding.event_type = "row_updated"
        db.commit()
    state = _run(manager.get_execution_state(execution_id))
    monkeypatch.setattr(workflow_event_worker, "_open_db", lambda: session_factory())

    with pytest.raises(workflow_event_worker._PermanentRefusal) as exc_info:
        _run(
            workflow_event_worker.dispatch_preflight(
                execution_id, state, dict(workflow_env[0])
            )
        )
    assert exc_info.value.failure_code == trigger_dispatch.REFUSAL_BINDING_CHANGED


def test_preflight_rejects_changed_saved_workflow_after_reservation(
    session_factory, workflow_env, monkeypatch
):
    seeded = _seed_trigger(session_factory, workflow_env)
    manager = _SyncBackedStateManager(session_factory)
    assert _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    ) == 1
    execution_id = _execute_states(session_factory)[0]["execution_id"]

    workflow_env[0]["description"] = "Changed after reservation"
    state = _run(manager.get_execution_state(execution_id))
    monkeypatch.setattr(workflow_event_worker, "_open_db", lambda: session_factory())

    with pytest.raises(workflow_event_worker._PermanentRefusal) as exc_info:
        _run(
            workflow_event_worker.dispatch_preflight(
                execution_id, state, dict(workflow_env[0])
            )
        )
    assert exc_info.value.failure_code == trigger_dispatch.REFUSAL_SNAPSHOT_CHANGED


def test_preflight_rejects_missing_correction_receipt(
    session_factory, workflow_env, monkeypatch
):
    seeded = _seed_trigger(session_factory, workflow_env)
    manager = _SyncBackedStateManager(session_factory)
    assert _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    ) == 1
    execution_id = _execute_states(session_factory)[0]["execution_id"]
    state = _run(manager.get_execution_state(execution_id))

    class _MissingReceiptQuery:
        def filter(self, *args, **kwargs):
            return self

        def one_or_none(self):
            return None

    class _MissingReceiptSession:
        """Narrow read double: only the correction receipt lookup misses."""

        def __init__(self, session):
            self._session = session

        def query(self, model, *args, **kwargs):
            if model is WorkspaceTableCorrectionReceipt:
                return _MissingReceiptQuery()
            return self._session.query(model, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._session, name)

    @contextmanager
    def _missing_receipt_db():
        with session_factory() as db:
            yield _MissingReceiptSession(db)

    monkeypatch.setattr(workflow_event_worker, "_open_db", _missing_receipt_db)

    with pytest.raises(workflow_event_worker._PermanentRefusal) as exc_info:
        _run(
            workflow_event_worker.dispatch_preflight(
                execution_id, state, dict(workflow_env[0])
            )
        )
    assert exc_info.value.failure_code == (
        trigger_dispatch.REFUSAL_CORRECTION_RECEIPT_MISSING
    )
    # The append-only persisted correction receipt remains intact.
    with session_factory() as db:
        assert db.get(
            WorkspaceTableCorrectionReceipt, seeded["receipt_id"]
        ) is not None


def test_workflow_origin_mutation_is_refused_with_reason_and_receipt(
    session_factory, workflow_env
):
    seeded = _seed_trigger(
        session_factory,
        workflow_env,
        source="workflow",
        receipt_source="workflow",
    )
    manager = _SyncBackedStateManager(session_factory)
    result = _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    )
    assert result == 0
    assert _execute_states(session_factory) == []
    with session_factory() as db:
        intent = db.get(WorkspaceTableTriggerIntent, seeded["intent_id"])
        assert intent.status == trigger_dispatch.INTENT_STATUS_REFUSED
        assert intent.last_error == trigger_dispatch.REFUSAL_WORKFLOW_ORIGIN
        assert intent.delivered_at is None
        assert db.get(
            WorkspaceTableCorrectionReceipt, seeded["receipt_id"]
        ) is not None
        assert db.query(AuditLog).count() == 0


def test_legacy_unbound_and_no_revision_intents_are_ineligible(
    session_factory, workflow_env
):
    seeded = _seed_trigger(session_factory, workflow_env)
    with session_factory() as db:
        intent = db.get(WorkspaceTableTriggerIntent, seeded["intent_id"])
        intent.status = "unbound"
        intent.binding_revision = None
        db.commit()
    manager = _SyncBackedStateManager(session_factory)
    result = _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    )
    assert result == 0
    assert _execute_states(session_factory) == []
    with session_factory() as db:
        intent = db.get(WorkspaceTableTriggerIntent, seeded["intent_id"])
        assert intent.status == "unbound"
        assert intent.delivered_at is None
        assert db.query(AuditLog).count() == 0


def test_transient_failure_defers_one_intent_and_continues_peers(
    session_factory, workflow_env, monkeypatch
):
    first = _seed_trigger(session_factory, workflow_env)
    second = _seed_trigger(session_factory, workflow_env)
    manager = _SyncBackedStateManager(session_factory)
    original_dispatch = trigger_dispatch._dispatch_one_intent

    async def flaky_dispatch(intent_id, *, db_factory, manager):
        if intent_id == first["intent_id"]:
            raise RuntimeError("temporary storage failure")
        return await original_dispatch(
            intent_id, db_factory=db_factory, manager=manager
        )

    monkeypatch.setattr(
        trigger_dispatch, "_dispatch_one_intent", flaky_dispatch
    )
    result = _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    )
    assert result == 1
    states = _execute_states(session_factory)
    assert [state["workflow_id"] for state in states] == [second["workflow_id"]]
    with session_factory() as db:
        deferred = db.get(WorkspaceTableTriggerIntent, first["intent_id"])
        assert deferred.status == trigger_dispatch.INTENT_STATUS_PENDING
        assert deferred.last_error.startswith("deferred:")
        delivered = db.get(WorkspaceTableTriggerIntent, second["intent_id"])
        assert delivered.status == trigger_dispatch.INTENT_STATUS_DELIVERED


def test_non_root_trigger_is_refused(session_factory, workflow_env):
    seeded = _seed_trigger(session_factory, workflow_env, non_root=True)
    manager = _SyncBackedStateManager(session_factory)
    result = _run(
        trigger_dispatch.dispatch_workspace_table_trigger_intents_once(
            limit=10, db_factory=session_factory, manager=manager
        )
    )
    assert result == 0
    assert _execute_states(session_factory) == []
    with session_factory() as db:
        intent = db.get(WorkspaceTableTriggerIntent, seeded["intent_id"])
        assert intent.status == trigger_dispatch.INTENT_STATUS_REFUSED
        assert intent.last_error == trigger_dispatch.REFUSAL_TRIGGER_NOT_ROOT
        assert db.get(
            WorkspaceTableCorrectionReceipt, seeded["receipt_id"]
        ) is not None
