from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base
from core.models import Tenant, User, Workspace, user_workspaces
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
]


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng, tables=TABLES)
    try:
        yield eng
    finally:
        Base.metadata.drop_all(eng, tables=TABLES)
        eng.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db(session_factory):
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def _seed_scope(db, suffix: str, *, tenant: Tenant | None = None):
    if tenant is None:
        tenant = Tenant(
            id=f"tenant-{suffix}-{uuid.uuid4().hex[:8]}",
            name=f"Tenant {suffix}",
            subdomain=f"t-{suffix}-{uuid.uuid4().hex[:8]}",
            edition="enterprise",
            is_active=True,
        )
        db.add(tenant)
        db.flush()
    workspace = Workspace(
        id=f"ws-{suffix}-{uuid.uuid4().hex[:8]}",
        name=f"Workspace {suffix}",
        tenant_id=tenant.id,
        status="active",
    )
    db.add(workspace)
    db.flush()
    user = User(
        id=f"user-{suffix}-{uuid.uuid4().hex[:8]}",
        tenant_id=tenant.id,
        workspace_id=workspace.id,
        email=f"{suffix}-{uuid.uuid4().hex[:8]}@example.com",
        first_name="Test",
        last_name="Actor",
        role="owner",
        status="active",
        is_active=True,
    )
    db.add(user)
    db.commit()
    return tenant, workspace, user


def _service(db, user_id: str) -> WorkspaceTableService:
    return WorkspaceTableService(db, actor_user_id=str(user_id))


def _seed_table(db, user_id: str):
    service = _service(db, user_id)
    table = service.create_table(
        "Bindings Table",
        columns=[
            {"name": "Title", "type": "text", "required": True},
            {"name": "Amount", "type": "number"},
        ],
    )
    return table, service


def _create_binding(service, table_id, *, workflow_id="wf-1", node_id="trigger-1", event_type="row_created"):
    return service.create_binding(
        table_id,
        workflow_id,
        node_id,
        event_type,
    )


def test_two_active_bindings_produce_one_intent_each_and_start_disabled(db):
    _, _, user = _seed_scope(db, "two")
    table, service = _seed_table(db, user.id)

    first = _create_binding(
        service,
        table.id,
        workflow_id="wf-a",
        node_id="node-a",
    )
    # Caller-supplied enabled/id/owner values must not take effect.
    second = service.create_binding(
        table.id,
        workflow_id="wf-b",
        trigger_node_id="node-b",
        event_type="row_created",
        enabled=True,
        binding_id="caller-chosen",
        owner_user_id="other-user",
    )

    assert first.id != second.id
    assert second.id != "caller-chosen"
    assert first.enabled is False and second.enabled is False
    assert first.revision == 1 and second.revision == 1
    assert first.owner_user_id == user.id
    assert second.owner_user_id == user.id
    assert first.tenant_id == user.tenant_id
    assert first.workspace_id == user.workspace_id

    # Disabled bindings do not create pending intents.
    row = service.create_row(table.id, {"Title": "Draft", "Amount": 1})
    intents = service.list_trigger_intents(table.id, row_id=row.id)
    assert len(intents) == 1
    assert intents[0].status == "unbound"
    assert intents[0].binding_id is None

    service.enable_binding(table.id, first.id, expected_revision=1)
    service.enable_binding(table.id, second.id, expected_revision=1)
    scope_binding_1 = service.get_binding(table.id, first.id)
    scope_binding_2 = service.get_binding(table.id, second.id)
    assert scope_binding_1.revision == 2
    assert scope_binding_2.revision == 2

    row2 = service.create_row(table.id, {"Title": "Ready", "Amount": 2})
    intents = service.list_trigger_intents(table.id, row_id=row2.id)
    assert len(intents) == 2
    assert {intent.binding_id for intent in intents} == {first.id, second.id}
    for intent in intents:
        assert intent.status == "pending"
        assert intent.receipt_id == intents[0].receipt_id
        assert intent.binding_revision == 2
        assert intent.idempotency_key == f"{intent.receipt_id}:{intent.binding_id}"
        assert intent.payload_json["binding_revision"] == 2
        assert intent.payload_json["workflow_id"] in {"wf-a", "wf-b"}
    assert len({intent.idempotency_key for intent in intents}) == 2


def test_disabled_and_mismatched_events_keep_unbound_evidence(db):
    _, _, user = _seed_scope(db, "events")
    table, service = _seed_table(db, user.id)

    disabled = _create_binding(service, table.id, event_type="row_created")
    mismatched = _create_binding(
        service,
        table.id,
        workflow_id="wf-update",
        node_id="node-update",
        event_type="row_updated",
    )
    service.enable_binding(table.id, mismatched.id, expected_revision=1)
    assert service.get_binding(table.id, disabled.id).enabled is False

    row = service.create_row(table.id, {"Title": "Created", "Amount": 1})
    intents = service.list_trigger_intents(table.id, row_id=row.id)
    assert len(intents) == 1
    assert intents[0].status == "unbound"
    assert intents[0].binding_id is None
    assert intents[0].binding_revision is None

    # A matching update event only reaches the row_updated binding.
    updated = service.update_row(table.id, row.id, 1, {"Amount": 2})
    update_intents = [
        intent
        for intent in service.list_trigger_intents(table.id, row_id=row.id)
        if intent.receipt_id != intents[0].receipt_id
    ]
    assert len(update_intents) == 1
    assert update_intents[0].status == "pending"
    assert update_intents[0].binding_id == mismatched.id
    assert update_intents[0].event_type == "row_updated"
    assert update_intents[0].binding_revision == 2
    assert updated.revision == 2

    # Editing a binding bumps its revision; old intents retain their snapshot.
    service.update_binding(
        table.id,
        mismatched.id,
        trigger_node_id="node-update-v2",
        expected_revision=2,
    )
    edited = service.get_binding(table.id, mismatched.id)
    assert edited.revision == 3
    assert edited.trigger_node_id == "node-update-v2"

    service.update_row(table.id, row.id, 2, {"Amount": 3})
    all_intents = service.list_trigger_intents(table.id, row_id=row.id)
    pending = [intent for intent in all_intents if intent.status == "pending"]
    assert [intent.binding_revision for intent in pending] == [2, 3]
    assert pending[0].payload_json["trigger_node_id"] == "node-update"
    assert pending[1].payload_json["trigger_node_id"] == "node-update-v2"

    # Disabling the binding stops new pending delivery and keeps unbound rows.
    service.disable_binding(table.id, mismatched.id, expected_revision=3)
    assert service.get_binding(table.id, mismatched.id).revision == 4
    service.update_row(table.id, row.id, 3, {"Amount": 4})
    latest_intents = service.list_trigger_intents(table.id, row_id=row.id)
    assert latest_intents[-1].status == "unbound"
    assert latest_intents[-1].binding_id is None


def test_binding_queries_and_mutations_are_scope_checked(db):
    tenant, _, user_a = _seed_scope(db, "scope-a")
    _, _, user_b = _seed_scope(db, "scope-b", tenant=tenant)
    _, _, user_c = _seed_scope(db, "scope-c")

    table_a, service_a = _seed_table(db, user_a.id)
    binding = _create_binding(service_a, table_a.id)

    for other_user in (user_b, user_c):
        other = _service(db, other_user.id)
        for call in (
            lambda: other.list_bindings(table_a.id),
            lambda: other.get_binding(table_a.id, binding.id),
            lambda: _create_binding(other, table_a.id),
            lambda: other.update_binding(table_a.id, binding.id, workflow_id="hijack"),
            lambda: other.enable_binding(table_a.id, binding.id),
            lambda: other.create_row(table_a.id, {"Title": "Intruder"}),
        ):
            with pytest.raises(Exception) as exc_info:
                call()
            assert getattr(exc_info.value, "status_code", None) == 404

    assert service_a.get_binding(table_a.id, binding.id).workflow_id == "wf-1"
    assert service_a.get_binding(table_a.id, binding.id).enabled is False
    assert [item.id for item in service_a.list_bindings(table_a.id)] == [binding.id]


def test_failed_commit_rolls_back_row_binding_intent_and_binding_edit(db, monkeypatch):
    _, _, user = _seed_scope(db, "rollback-bind")
    table, service = _seed_table(db, user.id)
    binding = _create_binding(service, table.id)
    service.enable_binding(table.id, binding.id, expected_revision=1)
    binding = service.get_binding(table.id, binding.id)
    assert binding.revision == 2

    original_commit = db.commit

    def boom():
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(db, "commit", boom)
    with pytest.raises(RuntimeError):
        service.create_row(table.id, {"Title": "Ghost", "Amount": 1})
    monkeypatch.setattr(db, "commit", original_commit)
    db.expire_all()

    assert service.list_rows(table.id) == []
    assert service.list_receipts(table.id) == []
    assert service.list_trigger_intents(table.id) == []
    assert service.get_binding(table.id, binding.id).revision == 2

    row = service.create_row(table.id, {"Title": "Real", "Amount": 1})
    row_id = row.id
    assert len(service.list_trigger_intents(table.id, row_id=row_id)) == 1

    monkeypatch.setattr(db, "commit", boom)
    with pytest.raises(RuntimeError):
        service.update_row(table.id, row_id, 1, {"Amount": 2})
    with pytest.raises(RuntimeError):
        service.disable_binding(table.id, binding.id, expected_revision=2)
    monkeypatch.setattr(db, "commit", original_commit)
    db.expire_all()

    reloaded = service.get_row(table.id, row_id)
    assert reloaded.revision == 1
    assert reloaded.data_json == {"Title": "Real", "Amount": 1}
    assert [receipt.action for receipt in service.list_receipts(table.id)] == ["create"]
    assert len(service.list_trigger_intents(table.id, row_id=row_id)) == 1
    assert service.get_binding(table.id, binding.id).enabled is True
    assert service.get_binding(table.id, binding.id).revision == 2


def test_workflow_write_replay_does_not_duplicate_intents(db):
    _, _, user = _seed_scope(db, "replay")
    table, service = _seed_table(db, user.id)
    binding = _create_binding(service, table.id)
    service.enable_binding(table.id, binding.id, expected_revision=1)

    identity = {
        "workspace_id": user.workspace_id,
        "tenant_id": user.tenant_id,
        "user_id": user.id,
        "execution_id": "exec-1",
        "step_id": "step-1",
    }
    first = service.create_row_with_effect(
        table.id,
        {"Title": "Workflow Row", "Amount": 7},
        trusted_identity=identity,
    )
    assert first["created"] is True
    replay = service.create_row_with_effect(
        table.id,
        {"Title": "Workflow Row", "Amount": 7},
        trusted_identity=identity,
    )
    assert replay["created"] is False
    assert replay["row_id"] == first["row_id"]
    assert replay["receipt_id"] == first["receipt_id"]

    assert len(service.list_rows(table.id)) == 1
    assert len(service.list_receipts(table.id)) == 1
    intents = service.list_trigger_intents(table.id, row_id=first["row_id"])
    assert len(intents) == 1
    assert intents[0].status == "pending"
    assert intents[0].binding_id == binding.id
    assert intents[0].binding_revision == 2
