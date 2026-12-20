from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.workspace_table_routes import (
    BindingCreate,
    BindingStateUpdate,
    BindingTransition,
    create_trigger_binding,
    disable_trigger_binding as disable_trigger_binding_route,
    enable_trigger_binding as enable_trigger_binding_route,
    get_trigger_binding,
    list_trigger_bindings,
    update_trigger_binding_state,
)
from core import workflow_endpoints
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


def _run(coro):
    return asyncio.run(coro)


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
def db(engine):
    session_factory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def workflow_env(monkeypatch):
    """Fictional workflow catalog and execute-check spy; no providers."""
    workflows: list[dict] = []
    calls = {"executor": [], "dag": [], "inputs": []}

    monkeypatch.setattr(workflow_endpoints, "load_workflows", lambda: workflows)

    async def fake_require_workflow_executor(user, steps):
        calls["executor"].append((str(user.id), [s.get("id") for s in steps]))

    monkeypatch.setattr(
        workflow_endpoints,
        "require_workflow_executor",
        fake_require_workflow_executor,
    )
    monkeypatch.setattr(
        workflow_endpoints,
        "_validate_workflow_dag",
        lambda workflow: calls["dag"].append(workflow.get("id")),
    )
    monkeypatch.setattr(
        workflow_endpoints,
        "_validate_required_action_inputs",
        lambda workflow: calls["inputs"].append(workflow.get("id")),
    )
    monkeypatch.setattr(
        workflow_endpoints.RBACService,
        "check_permission",
        lambda user, permission: True,
    )
    return workflows, calls


def _seed_scope(db, suffix: str):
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
    user = _add_user(db, tenant, workspace, suffix)
    db.commit()
    return tenant, workspace, user


def _add_user(db, tenant, workspace, suffix: str, *, role: str = "owner"):
    user = User(
        id=f"user-{suffix}-{uuid.uuid4().hex[:8]}",
        tenant_id=tenant.id,
        workspace_id=workspace.id,
        email=f"{suffix}-{uuid.uuid4().hex[:8]}@example.com",
        first_name="Test",
        last_name="Actor",
        role=role,
        status="active",
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _service(db, user) -> WorkspaceTableService:
    return WorkspaceTableService(db, actor_user_id=str(user.id))


def _seed_table(db, user):
    service = _service(db, user)
    table = service.create_table(
        "Trigger Bindings Table",
        columns=[
            {"name": "Title", "type": "text", "required": True},
            {"name": "Amount", "type": "number"},
        ],
    )
    return table, service


def _trigger_node(
    node_id: str,
    table_id: str,
    event_type: str = "row_created",
    *,
    extra_config: dict | None = None,
):
    config = {
        "workspace_table_trigger": {
            "table_id": str(table_id),
            "event_type": event_type,
        }
    }
    if extra_config:
        config.update(extra_config)
    return {
        "id": node_id,
        "type": "trigger",
        "title": "Atom Table Trigger",
        "description": "Fictional internal table trigger",
        "position": {"x": 0.0, "y": 0.0},
        "config": config,
        "connections": [],
    }


def _fictional_workflow(
    workflow_id: str,
    node_id: str,
    table_id: str,
    event_type: str = "row_created",
    *,
    user=None,
    nodes: list | None = None,
    **overrides,
):
    workflow = {
        "id": workflow_id,
        "name": "Fictional Table Trigger Workflow",
        "description": "No provider or real execution",
        "version": "1.0",
        "nodes": nodes
        if nodes is not None
        else [_trigger_node(node_id, table_id, event_type)],
        "connections": [],
        "triggers": ["workspace_table"],
        "enabled": True,
    }
    if user is not None:
        workflow.update(
            {
                "created_by": user.id,
                "tenant_id": user.tenant_id,
                "workspace_id": user.workspace_id,
            }
        )
    workflow.update(overrides)
    return workflow


def _create_via_route(
    db,
    user,
    table_id,
    *,
    workflow_id="wf-fictional-1",
    trigger_node_id="trigger-1",
    event_type="row_created",
):
    return _run(
        create_trigger_binding(
            table_id=str(table_id),
            payload=BindingCreate(
                workflow_id=workflow_id,
                trigger_node_id=trigger_node_id,
                event_type=event_type,
            ),
            current_user=user,
            db=db,
        )
    )


def test_create_binding_is_only_disabled_matching_binding_for_saved_node(
    db, workflow_env
):
    workspace_list, calls = workflow_env
    _, _, user = _seed_scope(db, "create")
    table, service = _seed_table(db, user)
    workspace_list.append(
        _fictional_workflow("wf-fictional-1", "trigger-1", table.id, user=user)
    )

    created = _create_via_route(db, user, table.id)

    assert created.enabled is False
    assert created.revision == 1
    assert created.owner_user_id == user.id
    assert created.workspace_id == user.workspace_id
    assert created.tenant_id == user.tenant_id
    assert created.table_id == table.id
    assert created.workflow_id == "wf-fictional-1"
    assert created.trigger_node_id == "trigger-1"
    assert created.event_type == "row_created"
    assert calls["executor"] == [(
        str(user.id),
        ["trigger-1"],
    )]
    assert calls["dag"] == ["wf-fictional-1"]
    assert calls["inputs"] == ["wf-fictional-1"]

    # Creating/activating a binding never creates rows, intents or runs.
    assert service.list_rows(table.id) == []
    assert service.list_trigger_intents(table.id) == []
    listed = service.list_bindings(table.id)
    assert [binding.id for binding in listed] == [created.id]
    assert listed[0].enabled is False

    # Enabled/owner/scope fields in a request cannot override the service.
    raw_payload = BindingCreate(
        workflow_id="wf-fictional-1",
        node_id="trigger-1",
        event_type="row_created",
        enabled=True,
        owner_user_id="attacker",
        workspace_id="other-workspace",
        tenant_id="other-tenant",
    )
    second = _run(
        create_trigger_binding(
            table_id=str(table.id),
            payload=raw_payload,
            current_user=user,
            db=db,
        )
    )
    assert second.enabled is False
    assert second.owner_user_id == user.id
    assert second.workspace_id == user.workspace_id
    assert second.tenant_id == user.tenant_id


@pytest.mark.parametrize(
    ("event_type", "status_code"),
    [
        ("row_created", 201),
        ("row_updated", 201),
        ("row_deleted", 201),
        ("create", 422),
        ("unknown", 422),
        ("", 422),
    ],
)
def test_supported_event_types_are_exact_and_canonical(
    db, workflow_env, event_type, status_code
):
    workspace_list, _ = workflow_env
    _, _, user = _seed_scope(db, f"event-{uuid.uuid4().hex[:6]}")
    table, _ = _seed_table(db, user)
    node_event = event_type if status_code == 201 else "row_created"
    workspace_list.append(
        _fictional_workflow(
            "wf-fictional-event",
            "trigger-1",
            table.id,
            node_event,
            user=user,
        )
    )

    if status_code == 201:
        created = _create_via_route(
            db,
            user,
            table.id,
            workflow_id="wf-fictional-event",
            event_type=event_type,
        )
        assert created.event_type == event_type
        assert created.enabled is False
    else:
        with pytest.raises(HTTPException) as exc_info:
            _create_via_route(
                db,
                user,
                table.id,
                workflow_id="wf-fictional-event",
                event_type=event_type,
            )
        assert exc_info.value.status_code == status_code


def test_create_rejects_missing_multiple_mismatched_and_external_nodes(
    db, workflow_env
):
    workspace_list, _ = workflow_env
    _, _, user = _seed_scope(db, "nodes")
    table, service = _seed_table(db, user)
    workflow_id = "wf-fictional-nodes"

    def assert_rejected(nodes, *, expected_status, event_type="row_created"):
        workspace_list[:] = [
            _fictional_workflow(
                workflow_id,
                "trigger-1",
                table.id,
                event_type,
                user=user,
                nodes=nodes,
            )
        ]
        with pytest.raises(HTTPException) as exc_info:
            _create_via_route(
                db,
                user,
                table.id,
                workflow_id=workflow_id,
                event_type=event_type,
            )
        assert exc_info.value.status_code == expected_status
        assert service.list_bindings(table.id) == []

    # Missing target node.
    assert_rejected([], expected_status=404)

    # Multiple nodes claiming the same target id.
    assert_rejected(
        [
            _trigger_node("trigger-1", table.id),
            _trigger_node("trigger-1", table.id, "row_updated"),
        ],
        expected_status=409,
    )

    # Node type mismatch.
    action_node = _trigger_node("trigger-1", table.id)
    action_node["type"] = "action"
    assert_rejected([action_node], expected_status=409)

    # Wrong table in node config.
    assert_rejected(
        [_trigger_node("trigger-1", "some-other-table-id")],
        expected_status=409,
    )

    # Unsupported node event type (aliases are not exact canonical types).
    assert_rejected(
        [_trigger_node("trigger-1", table.id, "create")],
        expected_status=409,
        event_type="row_created",
    )

    # Binding request event type differs from saved node event type.
    workspace_list[:] = [
        _fictional_workflow(
            workflow_id,
            "trigger-1",
            table.id,
            "row_updated",
            user=user,
        )
    ]
    with pytest.raises(HTTPException) as exc_info:
        _create_via_route(
            db,
            user,
            table.id,
            workflow_id=workflow_id,
            event_type="row_created",
        )
    assert exc_info.value.status_code == 409

    # External connector trigger config is not an internal table trigger.
    external_node = _trigger_node("trigger-1", table.id)
    external_node["config"]["event_subscription"] = {
        "connection_id": "conn-1",
        "source": "github",
        "event_type": "issues",
        "enabled": True,
    }
    assert_rejected([external_node], expected_status=409)

    external_only = {
        "id": "trigger-1",
        "type": "trigger",
        "title": "External Connector Trigger",
        "description": "Fictional external connector trigger",
        "position": {"x": 0.0, "y": 0.0},
        "config": {
            "event_subscription": {
                "connection_id": "conn-1",
                "source": "github",
                "event_type": "issues",
                "enabled": True,
            }
        },
        "connections": [],
    }
    assert_rejected([external_only], expected_status=409)

    # Extra/unknown keys make the internal node config ambiguous.
    extra_node = _trigger_node("trigger-1", table.id)
    extra_node["config"]["workspace_table_trigger"]["enabled"] = True
    assert_rejected([extra_node], expected_status=409)

    # Unsupported canonical event on a saved node is also rejected.
    assert_rejected(
        [_trigger_node("trigger-1", table.id, "row_archived")],
        expected_status=409,
        event_type="row_created",
    )


def test_enable_requires_current_saved_workflow_node_owner_scope_table_event_and_revision(
    db, workflow_env
):
    workspace_list, calls = workflow_env
    tenant, workspace, user = _seed_scope(db, "enable")
    other_user = _add_user(db, tenant, workspace, "enable-other", role="member")
    table, service = _seed_table(db, user)
    workflow_id = "wf-fictional-enable"
    workspace_list.append(
        _fictional_workflow(workflow_id, "trigger-1", table.id, user=user)
    )
    binding = _create_via_route(
        db,
        user,
        table.id,
        workflow_id=workflow_id,
    )
    assert binding.enabled is False

    # Missing expected_revision is refused before any transition.
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 422
    assert service.get_binding(table.id, binding.id).enabled is False

    # Stale expected_revision is refused.
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=2),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"] == "stale_version"
    assert service.get_binding(table.id, binding.id).enabled is False

    # Non-owner in the same workspace cannot enable or disable.
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=other_user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 403
    with pytest.raises(HTTPException) as exc_info:
        _run(
            disable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=other_user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 403

    # Cross-scope table/binding access is not found.
    _, _, outsider = _seed_scope(db, "enable-outsider")
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=outsider,
                db=db,
            )
        )
    assert exc_info.value.status_code == 404

    # Workflow node changed after the binding was created.
    workspace_list[:] = [
        _fictional_workflow(
            workflow_id,
            "trigger-1",
            table.id,
            "row_updated",
            user=user,
        )
    ]
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 409
    assert service.get_binding(table.id, binding.id).enabled is False

    # Workflow node missing after the binding was created.
    workspace_list[:] = [
        _fictional_workflow(workflow_id, "other-node", table.id, user=user)
    ]
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 404

    # Workflow owner changed and row is a scoped event workflow: not visible.
    workspace_list[:] = [
        _fictional_workflow(
            workflow_id,
            "trigger-1",
            table.id,
            user=other_user,
            created_by=other_user.id,
            event_binding_version=1,
        )
    ]
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 404  # scoped workflow is not visible

    workspace_list[:] = [
        _fictional_workflow(
            workflow_id,
            "trigger-1",
            table.id,
            user=user,
            created_by=other_user.id,
        )
    ]
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 409

    # Workflow scope changed (legacy-looking row with mismatched workspace).
    workspace_list[:] = [
        _fictional_workflow(
            workflow_id,
            "trigger-1",
            table.id,
            user=user,
            workspace_id="different-workspace",
        )
    ]
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 404

    # Workflow removed entirely.
    workspace_list.clear()
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 404
    assert service.get_binding(table.id, binding.id).enabled is False

    # Restore exact current saved workflow and enable with the expected revision.
    workspace_list.append(
        _fictional_workflow(workflow_id, "trigger-1", table.id, user=user)
    )
    calls["executor"].clear()
    enabled = _run(
        enable_trigger_binding_route(
            table.id,
            binding.id,
            payload=BindingTransition(expected_revision=1),
            expected_revision=None,
            if_match=None,
            current_user=user,
            db=db,
        )
    )
    assert enabled.enabled is True
    assert enabled.revision == 2
    assert enabled.owner_user_id == user.id
    assert enabled.workflow_id == workflow_id
    assert enabled.trigger_node_id == "trigger-1"
    assert enabled.event_type == "row_created"
    assert len(calls["executor"]) == 1
    assert service.list_trigger_intents(table.id) == []
    assert service.list_rows(table.id) == []


def test_disable_by_binding_owner_survives_workflow_change_and_removal(
    db, workflow_env
):
    workspace_list, calls = workflow_env
    tenant, workspace, user = _seed_scope(db, "disable")
    other_user = _add_user(db, tenant, workspace, "disable-other", role="member")
    table, service = _seed_table(db, user)
    workflow_id = "wf-fictional-disable"
    workspace_list.append(
        _fictional_workflow(workflow_id, "trigger-1", table.id, user=user)
    )
    binding = _create_via_route(
        db,
        user,
        table.id,
        workflow_id=workflow_id,
    )
    enabled = _run(
        enable_trigger_binding_route(
            table.id,
            binding.id,
            payload=BindingTransition(expected_revision=1),
            expected_revision=None,
            if_match=None,
            current_user=user,
            db=db,
        )
    )
    assert enabled.enabled is True
    assert enabled.revision == 2

    # Change the workflow and remove the trigger node; disable still works.
    workspace_list[:] = [
        _fictional_workflow(workflow_id, "renamed-node", table.id, "row_deleted", user=user)
    ]
    executor_calls_before_disable = len(calls["executor"])

    # Missing expected_revision is refused.
    with pytest.raises(HTTPException) as exc_info:
        _run(
            disable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 422

    # Stale expected_revision is refused.
    with pytest.raises(HTTPException) as exc_info:
        _run(
            disable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"] == "stale_version"

    # Non-owner cannot disable.
    with pytest.raises(HTTPException) as exc_info:
        _run(
            disable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=2),
                expected_revision=None,
                if_match=None,
                current_user=other_user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 403

    # Owner disables even though the trigger node is gone.
    disabled = _run(
        disable_trigger_binding_route(
            table.id,
            binding.id,
            payload=BindingTransition(expected_revision=2),
            expected_revision=None,
            if_match=None,
            current_user=user,
            db=db,
        )
    )
    assert disabled.enabled is False
    assert disabled.revision == 3
    assert disabled.owner_user_id == user.id
    assert len(calls["executor"]) == executor_calls_before_disable
    assert service.list_trigger_intents(table.id) == []

    # Remove the workflow entirely; re-enable is intentionally refused.
    workspace_list[:] = []
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=3),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 404
    assert service.get_binding(table.id, binding.id).enabled is False
    assert service.list_trigger_intents(table.id) == []


def test_patch_transition_uses_same_guards_and_expected_revision(db, workflow_env):
    workspace_list, _ = workflow_env
    _, _, user = _seed_scope(db, "patch")
    table, service = _seed_table(db, user)
    workflow_id = "wf-fictional-patch"
    workspace_list.append(
        _fictional_workflow(workflow_id, "trigger-1", table.id, user=user)
    )
    binding = _create_via_route(
        db,
        user,
        table.id,
        workflow_id=workflow_id,
    )

    with pytest.raises(HTTPException) as exc_info:
        _run(
            update_trigger_binding_state(
                table.id,
                binding.id,
                payload=BindingStateUpdate(enabled=True),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 422

    enabled = _run(
        update_trigger_binding_state(
            table.id,
            binding.id,
            payload=BindingStateUpdate(enabled=True, expected_revision=1),
            expected_revision=None,
            if_match=None,
            current_user=user,
            db=db,
        )
    )
    assert enabled.enabled is True
    assert enabled.revision == 2

    # PATCH disable still works after the workflow is gone.
    workspace_list.clear()
    disabled = _run(
        update_trigger_binding_state(
            table.id,
            binding.id,
            payload=BindingStateUpdate(enabled=False, expected_revision=2),
            expected_revision=None,
            if_match=None,
            current_user=user,
            db=db,
        )
    )
    assert disabled.enabled is False
    assert disabled.revision == 3
    assert service.list_trigger_intents(table.id) == []


def test_unowned_visible_workflow_cannot_create_or_enable_binding(
    db, workflow_env
):
    workspace_list, _ = workflow_env
    _, _, user = _seed_scope(db, "unowned")
    table, service = _seed_table(db, user)
    workflow_id = "wf-fictional-unowned"

    # Legacy rows without authored owner/scope fields are visible through the
    # normal workflow read path, but visibility does not establish authorship.
    unowned = _fictional_workflow(workflow_id, "trigger-1", table.id)
    workspace_list[:] = [unowned]
    assert workflow_endpoints._find_visible_workflow(workflow_id, user) is not None

    with pytest.raises(HTTPException) as exc_info:
        _create_via_route(db, user, table.id, workflow_id=workflow_id)
    assert exc_info.value.status_code == 409
    assert service.list_bindings(table.id) == []

    # Deployment metadata is not an ownership fallback either.
    deployment_only = _fictional_workflow(
        workflow_id,
        "trigger-1",
        table.id,
        deployment={
            "tenant_id": user.tenant_id,
            "workspace_id": user.workspace_id,
            "owner_user_id": user.id,
            "canonical_workflow_id": workflow_id,
        },
    )
    workspace_list[:] = [deployment_only]
    with pytest.raises(HTTPException) as exc_info:
        _create_via_route(db, user, table.id, workflow_id=workflow_id)
    assert exc_info.value.status_code == 409

    # Partial authorship (no persisted tenant/workspace) is also not enough.
    creator_only = _fictional_workflow(
        workflow_id,
        "trigger-1",
        table.id,
        created_by=user.id,
    )
    workspace_list[:] = [creator_only]
    with pytest.raises(HTTPException) as exc_info:
        _create_via_route(db, user, table.id, workflow_id=workflow_id)
    assert exc_info.value.status_code == 404
    assert service.list_bindings(table.id) == []

    # Create against an authored workflow, then make the visible workflow
    # unowned before attempting to enable the existing binding.
    workspace_list[:] = [
        _fictional_workflow(workflow_id, "trigger-1", table.id, user=user)
    ]
    binding = _create_via_route(db, user, table.id, workflow_id=workflow_id)
    assert binding.enabled is False

    workspace_list[:] = [unowned]
    assert workflow_endpoints._find_visible_workflow(workflow_id, user) is not None
    with pytest.raises(HTTPException) as exc_info:
        _run(
            enable_trigger_binding_route(
                table.id,
                binding.id,
                payload=BindingTransition(expected_revision=1),
                expected_revision=None,
                if_match=None,
                current_user=user,
                db=db,
            )
        )
    assert exc_info.value.status_code == 409
    assert service.get_binding(table.id, binding.id).enabled is False
    assert service.get_binding(table.id, binding.id).revision == 1
    assert service.list_trigger_intents(table.id) == []


def test_list_and_get_binding_are_table_scoped(db, workflow_env):
    workspace_list, _ = workflow_env
    _, _, user = _seed_scope(db, "read")
    table, _ = _seed_table(db, user)
    workspace_list.append(
        _fictional_workflow("wf-fictional-read", "trigger-1", table.id, user=user)
    )
    created = _create_via_route(
        db, user, table.id, workflow_id="wf-fictional-read"
    )

    listed = _run(
        list_trigger_bindings(
            table_id=table.id,
            current_user=user,
            db=db,
        )
    )
    assert [item.id for item in listed] == [created.id]
    fetched = _run(
        get_trigger_binding(
            table.id,
            created.id,
            current_user=user,
            db=db,
        )
    )
    assert fetched.id == created.id
    assert fetched.enabled is False

    _, _, outsider = _seed_scope(db, "read-outsider")
    with pytest.raises(HTTPException) as exc_info:
        _run(
            get_trigger_binding(
                table.id,
                created.id,
                current_user=outsider,
                db=db,
            )
        )
    assert exc_info.value.status_code == 404
