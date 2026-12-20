import asyncio

import pytest
from fastapi import Response

from core import workflow_endpoints as we


class _User:
    def __init__(self, user_id, tenant_id, workspace_id):
        self.id = user_id
        self.tenant_id = tenant_id
        self.workspace_id = workspace_id
        self.role = "admin"
        self.is_active = True
        self.status = "active"


def _run(coro):
    return asyncio.run(coro)


def _action_node(node_id="notify"):
    return {
        "id": node_id,
        "type": "action",
        "title": node_id,
        "description": "Synthetic action",
        "position": {"x": 200, "y": 0},
        "config": {
            "service": "synthetic",
            "action": "noop",
            "parameters": {},
        },
        "connections": [],
    }


def _table_trigger_node(
    node_id="table-trigger", table_id="tbl_alpha", event_type="row_created"
):
    return {
        "id": node_id,
        "type": "trigger",
        "title": "Table trigger",
        "description": "Synthetic Tables trigger",
        "position": {"x": 0, "y": 0},
        "config": {
            we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY: {
                "table_id": table_id,
                "event_type": event_type,
            }
        },
        "connections": ["notify"],
    }


def _payload(
    workflow_id,
    *,
    name="Synthetic workflow",
    nodes=None,
    connections=None,
):
    nodes = (
        [_table_trigger_node(), _action_node()]
        if nodes is None
        else nodes
    )
    connections = (
        [{"id": "trigger-to-notify", "source": "table-trigger", "target": "notify"}]
        if connections is None
        else connections
    )
    return {
        "id": workflow_id,
        "name": name,
        "description": "Synthetic test workflow",
        "version": "1",
        "enabled": True,
        "triggers": [],
        "nodes": nodes,
        "connections": connections,
    }


def _ordinary_payload(workflow_id, *, name="Legacy graph"):
    return _payload(
        workflow_id,
        name=name,
        nodes=[_action_node()],
        connections=[],
    )


def _stored(workflow_id):
    return next(
        row for row in we.load_workflows_strict()
        if row.get("id") == workflow_id or row.get("workflow_id") == workflow_id
    )


def _create(user, payload):
    return _run(we.create_workflow(
        we.WorkflowDefinition(**payload), user=user, db=None))


def _save(user, workflow_id, **fields):
    body = we.WorkflowSaveRequest(**fields)
    return _run(we.save_structured_workflow(
        workflow_id, Response(), body=body, user=user, db=None))


@pytest.fixture
def isolated_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(
        we, "WORKFLOWS_FILE", str(tmp_path / "workflows.json"))


def test_new_table_workflow_is_server_stamped_and_actor_scoped(isolated_catalog):
    alice = _User("alice", "tenant-a", "workspace-1")
    bob = _User("bob", "tenant-a", "workspace-1")
    carol = _User("carol", "tenant-b", "workspace-2")

    payload = _payload("table-owned")
    payload.update(
        created_by="spoofed-owner",
        tenant_id="spoofed-tenant",
        workspace_id="spoofed-workspace",
        workspace_table_binding_version="spoofed-marker",
    )
    created = _create(alice, payload)

    assert created["created_by"] == "alice"
    assert created["tenant_id"] == "tenant-a"
    assert created["workspace_id"] == "workspace-1"
    assert created[we.WORKSPACE_TABLE_BINDING_MARKER] == 1
    assert not created.get("event_binding_version")

    stored = _stored("table-owned")
    assert stored["created_by"] == "alice"
    assert stored["tenant_id"] == "tenant-a"
    assert stored["workspace_id"] == "workspace-1"
    assert stored[we.WORKSPACE_TABLE_BINDING_MARKER] == 1
    assert not stored.get("event_binding_version")

    assert we._is_visible_to_user(stored, alice)
    assert not we._is_visible_to_user(stored, bob)
    assert not we._is_visible_to_user(stored, carol)
    assert [row["id"] for row in we._visible_workflows(alice)] == ["table-owned"]
    assert we._visible_workflows(bob) == []
    assert we._visible_workflows(carol) == []
    assert we._find_visible_workflow("table-owned", bob) is None

    bob_row = _create(bob, _payload("table-bob"))
    assert bob_row["created_by"] == "bob"
    assert bob_row["tenant_id"] == "tenant-a"
    assert bob_row["workspace_id"] == "workspace-1"
    assert [row["id"] for row in we._visible_workflows(alice)] == ["table-owned"]
    assert [row["id"] for row in we._visible_workflows(bob)] == ["table-bob"]


def test_legacy_graph_strips_owner_fields_and_stays_globally_visible(
    isolated_catalog,
):
    alice = _User("alice", "tenant-a", "workspace-1")
    bob = _User("bob", "tenant-a", "workspace-1")
    carol = _User("carol", "tenant-b", "workspace-2")

    payload = _ordinary_payload("legacy-graph")
    payload.update(
        created_by="spoofed-owner",
        tenant_id="spoofed-tenant",
        workspace_id="spoofed-workspace",
        event_binding_version=1,
        workspace_table_binding_version=1,
    )
    created = _create(alice, payload)

    assert "created_by" not in created
    assert "tenant_id" not in created
    assert "workspace_id" not in created
    assert not created.get("event_binding_version")
    assert not created.get(we.WORKSPACE_TABLE_BINDING_MARKER)

    stored = _stored("legacy-graph")
    assert "created_by" not in stored
    assert "tenant_id" not in stored
    assert "workspace_id" not in stored
    assert not stored.get("event_binding_version")
    assert not stored.get(we.WORKSPACE_TABLE_BINDING_MARKER)
    assert we._is_visible_to_user(stored, alice)
    assert we._is_visible_to_user(stored, bob)
    assert we._is_visible_to_user(stored, carol)
    assert we._find_visible_workflow("legacy-graph", carol)["id"] == "legacy-graph"


def test_post_edit_preserves_authority_when_trigger_changes_or_is_removed(
    isolated_catalog,
):
    alice = _User("alice", "tenant-a", "workspace-1")
    bob = _User("bob", "tenant-a", "workspace-1")
    _create(alice, _payload("table-owned"))

    changed_trigger = _payload(
        "table-owned",
        name="Changed trigger",
        nodes=[
            _table_trigger_node(table_id="tbl_beta", event_type="row.deleted"),
            _action_node(),
        ],
    )
    changed_trigger.update(
        created_by="bob",
        tenant_id="tenant-b",
        workspace_id="workspace-2",
        workspace_table_binding_version="spoofed",
    )
    updated = _create(alice, changed_trigger)

    assert updated["name"] == "Changed trigger"
    assert updated["created_by"] == "alice"
    assert updated["tenant_id"] == "tenant-a"
    assert updated["workspace_id"] == "workspace-1"
    assert updated[we.WORKSPACE_TABLE_BINDING_MARKER] == 1
    trigger = updated["nodes"][0]["config"][we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY]
    assert trigger == {"table_id": "tbl_beta", "event_type": "row.deleted"}

    removed = _ordinary_payload("table-owned", name="Trigger removed")
    removed.update(created_by="bob", tenant_id="tenant-b", workspace_id="workspace-2")
    stripped = _create(alice, removed)

    assert stripped["name"] == "Trigger removed"
    assert stripped["created_by"] == "alice"
    assert stripped["tenant_id"] == "tenant-a"
    assert stripped["workspace_id"] == "workspace-1"
    assert stripped[we.WORKSPACE_TABLE_BINDING_MARKER] == 1
    assert all(
        we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY not in (node.get("config") or {})
        for node in stripped["nodes"]
    )
    stored = _stored("table-owned")
    assert not we._is_visible_to_user(stored, bob)
    assert we._is_visible_to_user(stored, alice)


def test_revision_bound_update_preserves_authority_and_owner_scope(
    isolated_catalog,
):
    alice = _User("alice", "tenant-a", "workspace-1")
    bob = _User("bob", "tenant-a", "workspace-1")
    created = _create(alice, _payload("table-owned"))
    revision = created["revision"]

    with pytest.raises(we.HTTPException) as denied:
        _save(bob, "table-owned", revision=revision, name="Bob overwrite")
    assert denied.value.status_code == 404

    renamed = _save(alice, "table-owned", revision=revision, name="Alice rename")
    assert renamed["name"] == "Alice rename"
    assert renamed["created_by"] == "alice"
    assert renamed["tenant_id"] == "tenant-a"
    assert renamed["workspace_id"] == "workspace-1"
    assert renamed[we.WORKSPACE_TABLE_BINDING_MARKER] == 1

    removal = _save(
        alice,
        "table-owned",
        revision=renamed["revision"],
        nodes=[_action_node()],
        connections=[],
    )
    assert removal["created_by"] == "alice"
    assert removal["tenant_id"] == "tenant-a"
    assert removal["workspace_id"] == "workspace-1"
    assert removal[we.WORKSPACE_TABLE_BINDING_MARKER] == 1
    assert all(
        we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY not in (node.get("config") or {})
        for node in removal["nodes"]
    )
    stored = _stored("table-owned")
    assert not we._is_visible_to_user(stored, bob)
    assert we._is_visible_to_user(stored, alice)


def test_existing_unscoped_graph_cannot_be_claimed_by_post_or_revision_save(
    isolated_catalog,
):
    alice = _User("alice", "tenant-a", "workspace-1")
    bob = _User("bob", "tenant-a", "workspace-1")
    _create(alice, _ordinary_payload("legacy-graph"))

    claim = _payload("legacy-graph")
    with pytest.raises(we.HTTPException) as post_conflict:
        _create(bob, claim)
    assert post_conflict.value.status_code == 409

    stored = _stored("legacy-graph")
    assert not stored.get(we.WORKSPACE_TABLE_BINDING_MARKER)
    assert "created_by" not in stored
    assert "tenant_id" not in stored
    assert "workspace_id" not in stored

    revision = we._workflow_revision(stored)
    with pytest.raises(we.HTTPException) as save_conflict:
        _save(
            bob,
            "legacy-graph",
            revision=revision,
            nodes=claim["nodes"],
            connections=claim["connections"],
        )
    assert save_conflict.value.status_code == 409

    stored = _stored("legacy-graph")
    assert not stored.get(we.WORKSPACE_TABLE_BINDING_MARKER)
    assert "created_by" not in stored
    assert we._workflow_revision(stored) == revision


@pytest.mark.parametrize(
    "trigger_node",
    [
        {
            **_table_trigger_node(),
            "config": {we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY: True},
        },
        {
            **_table_trigger_node(),
            "config": {
                we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY: {
                    "table_id": "",
                    "event_type": "row_created",
                }
            },
        },
        {
            **_table_trigger_node(),
            "config": {
                we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY: {
                    "table_id": "tbl_*",
                    "event_type": "row_created",
                }
            },
        },
        {
            **_table_trigger_node(),
            "config": {
                we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY: {
                    "table_id": "tbl_alpha",
                    "event_type": "table_deleted",
                }
            },
        },
        {
            **_action_node("table-trigger"),
            "config": {
                we.WORKSPACE_TABLE_TRIGGER_CONFIG_KEY: {
                    "table_id": "tbl_alpha",
                    "event_type": "row_created",
                }
            },
        },
    ],
)
def test_invalid_workspace_table_trigger_is_rejected(
    isolated_catalog, trigger_node
):
    alice = _User("alice", "tenant-a", "workspace-1")
    payload = _payload(
        "bad-table-trigger",
        nodes=[trigger_node, _action_node()],
        connections=[
            {"id": "trigger-to-notify", "source": "table-trigger", "target": "notify"}
        ],
    )
    with pytest.raises(we.HTTPException) as invalid:
        _create(alice, payload)
    assert invalid.value.status_code == 400
    assert we.load_workflows_strict() == []
