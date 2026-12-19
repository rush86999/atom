from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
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
        "Fictional Invoices",
        "Acceptance fixture table",
        columns=[
            {"name": "Vendor", "type": "text", "required": True},
            {"name": "Amount", "type": "number"},
        ],
    )
    return table, service


def test_durable_table_row_revision_and_receipt_history(db, session_factory):
    _, workspace, user = _seed_scope(db, "a")
    table, service = _seed_table(db, user.id)

    assert table.workspace_id == workspace.id
    assert table.tenant_id == workspace.tenant_id

    columns = service.list_columns(table.id)
    assert [column.name for column in columns] == ["Vendor", "Amount"]
    assert [column.column_type for column in columns] == ["text", "number"]
    assert [column.position for column in columns] == [0, 1]

    row = service.create_row(table.id, {"Vendor": "Northwind", "Amount": 12.5})
    assert row.revision == 1
    row_id = row.id

    # "Reload": a brand new session/process boundary sees the same row/revision.
    with session_factory() as fresh_db:
        fresh_service = _service(fresh_db, user.id)
        reloaded = fresh_service.get_row(table.id, row_id)
        assert reloaded.revision == 1
        assert reloaded.data_json == {"Vendor": "Northwind", "Amount": 12.5}

        updated = fresh_service.update_row(
            table.id,
            row_id,
            1,
            {"Amount": 19.75},
            source="api",
            reason="corrected amount",
        )
        assert updated.revision == 2
        assert updated.data_json == {"Vendor": "Northwind", "Amount": 19.75}

        history = fresh_service.list_row_receipts(table.id, row_id)
        assert [receipt.action for receipt in history] == ["create", "update"]
        create_receipt, update_receipt = history
        assert create_receipt.source == "api"
        assert create_receipt.actor_user_id == user.id
        assert create_receipt.before_state is None
        assert create_receipt.after_state["data"] == {"Vendor": "Northwind", "Amount": 12.5}
        assert create_receipt.after_revision == 1
        assert update_receipt.before_state["revision"] == 1
        assert update_receipt.before_state["data"]["Amount"] == 12.5
        assert update_receipt.after_state["revision"] == 2
        assert update_receipt.after_state["data"]["Amount"] == 19.75
        assert update_receipt.reason == "corrected amount"

        # Default manual changes record non-dispatchable trigger placeholders.
        intents = fresh_service.list_trigger_intents(table.id, row_id=row_id)
        assert len(intents) == 2
        assert all(intent.status == "unbound" and intent.binding_id is None for intent in intents)


def test_typed_column_validation_and_no_false_receipts(db):
    _, _, user = _seed_scope(db, "types")
    service = _service(db, user.id)
    table = service.create_table(
        "Typed Table",
        columns=[
            {"name": "Title", "type": "text", "required": True},
            {"name": "Count", "type": "number"},
            {"name": "Done", "type": "boolean"},
            {"name": "Due", "type": "date"},
        ],
    )
    columns = service.list_columns(table.id)
    assert [c.column_type for c in columns] == ["text", "number", "checkbox", "date"]

    bad_payloads = [
        {"Title": 123},
        {"Title": "ok", "Count": "12"},
        {"Title": "ok", "Count": True},
        {"Title": "ok", "Done": "yes"},
        {"Title": "ok", "Due": "not-a-date"},
        {"Title": "ok", "Unknown": "x"},
        {"Count": 2},
    ]
    for payload in bad_payloads:
        with pytest.raises(Exception) as exc_info:
            service.create_row(table.id, payload)
        assert getattr(exc_info.value, "status_code", None) == 422

    assert service.list_rows(table.id) == []
    assert service.list_receipts(table.id) == []
    assert service.list_trigger_intents(table.id) == []

    with pytest.raises(Exception) as exc_info:
        service.create_column(table.id, "Bad", "money")
    assert exc_info.value.status_code == 422
    with pytest.raises(Exception) as exc_info:
        service.create_column(table.id, "title", "text")
    assert exc_info.value.status_code == 409

    row = service.create_row(
        table.id,
        {"Title": "Ship", "Count": 2, "Done": False, "Due": "2026-12-31"},
    )
    assert row.data_json == {"Title": "Ship", "Count": 2, "Done": False, "Due": "2026-12-31"}
    assert len(service.list_rows(table.id)) == 1
    assert len(service.list_receipts(table.id)) == 1


def test_stale_revision_guard_and_delete_history(db):
    _, _, user = _seed_scope(db, "stale")
    table, service = _seed_table(db, user.id)
    row = service.create_row(table.id, {"Vendor": "Acme", "Amount": 1})
    row_id = row.id

    updated = service.update_row(table.id, row_id, 1, {"Amount": 2})
    assert updated.revision == 2
    receipt_count = len(service.list_receipts(table.id))
    intent_count = len(service.list_trigger_intents(table.id))
    assert receipt_count == 2
    assert intent_count == 2

    with pytest.raises(Exception) as exc_info:
        service.update_row(table.id, row_id, 1, {"Amount": 999})
    detail = exc_info.value.detail
    assert exc_info.value.status_code == 409
    assert detail["error"] == "stale_version"
    assert detail["expected_version"] == 1
    assert detail["actual_version"] == 2

    db.expire_all()
    unchanged = service.get_row(table.id, row_id)
    assert unchanged.revision == 2
    assert unchanged.data_json == {"Vendor": "Acme", "Amount": 2}
    assert len(service.list_receipts(table.id)) == receipt_count
    assert len(service.list_trigger_intents(table.id)) == intent_count

    with pytest.raises(Exception) as exc_info:
        service.delete_row(table.id, row_id, 1)
    assert exc_info.value.status_code == 409
    assert service.get_row(table.id, row_id).revision == 2

    snapshot = service.delete_row(table.id, row_id, 2, reason="duplicate")
    assert snapshot["revision"] == 2
    assert snapshot["data"] == {"Vendor": "Acme", "Amount": 2}
    with pytest.raises(Exception) as exc_info:
        service.get_row(table.id, row_id)
    assert exc_info.value.status_code == 404

    history = service.list_row_receipts(table.id, row_id)
    assert [receipt.action for receipt in history] == ["create", "update", "delete"]
    assert history[-1].before_state["data"] == {"Vendor": "Acme", "Amount": 2}
    assert history[-1].after_state is None
    assert history[-1].reason == "duplicate"


def test_workspace_scope_isolation_same_tenant_and_second_tenant(db):
    tenant, _, user_a = _seed_scope(db, "iso")
    workspace_a = db.query(Workspace).filter(Workspace.id == user_a.workspace_id).one()
    # Second workspace under the SAME tenant.
    _, workspace_b, user_b = _seed_scope(db, "iso-b", tenant=tenant)
    # A completely separate tenant/workspace as well.
    _, _, user_c = _seed_scope(db, "iso-c")

    table, service_a = _seed_table(db, user_a.id)
    row = service_a.create_row(table.id, {"Vendor": "Secret", "Amount": 50})

    service_b = _service(db, user_b.id)
    service_c = _service(db, user_c.id)
    for other in (service_b, service_c):
        assert other.list_tables() == []
        for call in (
            lambda: other.get_table(table.id),
            lambda: other.list_columns(table.id),
            lambda: other.list_rows(table.id),
            lambda: other.get_row(table.id, row.id),
            lambda: other.create_row(table.id, {"Vendor": "Intruder"}),
            lambda: other.update_row(table.id, row.id, 1, {"Amount": 0}),
            lambda: other.delete_row(table.id, row.id, 1),
            lambda: other.list_receipts(table.id),
            lambda: other.list_trigger_intents(table.id),
        ):
            with pytest.raises(Exception) as exc_info:
                call()
            assert exc_info.value.status_code == 404

    assert workspace_a.tenant_id == workspace_b.tenant_id
    assert workspace_a.id != workspace_b.id
    assert service_a.get_row(table.id, row.id).revision == 1
    assert len(service_a.list_receipts(table.id)) == 1


def test_failed_commit_rolls_back_row_receipt_and_intent(db, monkeypatch):
    _, _, user = _seed_scope(db, "rollback")
    table, service = _seed_table(db, user.id)
    original_commit = db.commit

    def boom():
        raise RuntimeError("simulated commit failure")

    # Failed CREATE: no row, receipt, or intent survives.
    monkeypatch.setattr(db, "commit", boom)
    with pytest.raises(RuntimeError):
        service.create_row(
            table.id,
            {"Vendor": "Ghost", "Amount": 1},
            trigger_binding_id="binding-1",
        )
    monkeypatch.setattr(db, "commit", original_commit)
    db.expire_all()
    assert service.list_rows(table.id) == []
    assert service.list_receipts(table.id) == []
    assert service.list_trigger_intents(table.id) == []

    row = service.create_row(
        table.id,
        {"Vendor": "Real", "Amount": 1},
        trigger_binding_id="binding-1",
    )
    row_id = row.id
    assert row.revision == 1
    assert len(service.list_receipts(table.id)) == 1
    bound_intents = service.list_trigger_intents(table.id)
    assert len(bound_intents) == 1
    assert bound_intents[0].status == "pending"
    assert bound_intents[0].binding_id == "binding-1"

    # Failed UPDATE: row/revision and receipts/intents stay at the create state.
    monkeypatch.setattr(db, "commit", boom)
    with pytest.raises(RuntimeError):
        service.update_row(
            table.id,
            row_id,
            1,
            {"Amount": 999},
            trigger_binding_id="binding-1",
        )
    monkeypatch.setattr(db, "commit", original_commit)
    db.expire_all()
    after_failed_update = service.get_row(table.id, row_id)
    assert after_failed_update.revision == 1
    assert after_failed_update.data_json == {"Vendor": "Real", "Amount": 1}
    assert len(service.list_receipts(table.id)) == 1
    assert len(service.list_trigger_intents(table.id)) == 1

    # Failed DELETE: the row is restored and no delete receipt/intent exists.
    monkeypatch.setattr(db, "commit", boom)
    with pytest.raises(RuntimeError):
        service.delete_row(table.id, row_id, 1, trigger_binding_id="binding-1")
    monkeypatch.setattr(db, "commit", original_commit)
    db.expire_all()
    after_failed_delete = service.get_row(table.id, row_id)
    assert after_failed_delete.revision == 1
    assert after_failed_delete.data_json == {"Vendor": "Real", "Amount": 1}
    assert [r.action for r in service.list_receipts(table.id)] == ["create"]
    assert len(service.list_trigger_intents(table.id)) == 1


def test_workspace_table_api_scope_and_safe_edits(session_factory):
    from api import workspace_table_routes

    with session_factory() as setup_db:
        tenant, _, user_a = _seed_scope(setup_db, "api-a")
        _, _, user_b = _seed_scope(setup_db, "api-b", tenant=tenant)
        user_a_id = str(user_a.id)
        user_b_id = str(user_b.id)

    app = FastAPI()
    app.include_router(workspace_table_routes.router)
    actor = {"id": user_a_id}
    app.dependency_overrides[workspace_table_routes.get_current_user] = lambda: SimpleNamespace(id=actor["id"])

    def override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[workspace_table_routes.get_db] = override_get_db
    client = TestClient(app)

    create_response = client.post(
        "/api/workspace-tables",
        json={
            "name": "Fictional CRM",
            "columns": [
                {"name": "Company", "type": "text", "required": True},
                {"name": "Seats", "type": "number"},
            ],
        },
    )
    assert create_response.status_code == 201
    table = create_response.json()
    assert [col["type"] for col in table["columns"]] == ["text", "number"]
    table_id = table["id"]

    col_response = client.post(
        f"/api/workspace-tables/{table_id}/columns",
        json={"name": "Renewed", "type": "checkbox"},
    )
    assert col_response.status_code == 201
    assert col_response.json()["column_type"] == "checkbox"

    row_response = client.post(
        f"/api/workspace-tables/{table_id}/rows",
        json={"data": {"Company": "Contoso", "Seats": 4}},
    )
    assert row_response.status_code == 201
    row = row_response.json()
    assert row["revision"] == 1
    row_id = row["id"]

    patch_response = client.patch(
        f"/api/workspace-tables/{table_id}/rows/{row_id}",
        json={"expected_revision": 1, "data": {"Seats": 7}},
    )
    assert patch_response.status_code == 200
    assert patch_response.json()["revision"] == 2
    assert patch_response.json()["data"] == {"Company": "Contoso", "Seats": 7}

    stale_response = client.patch(
        f"/api/workspace-tables/{table_id}/rows/{row_id}",
        json={"expected_revision": 1, "data": {"Seats": 0}},
    )
    assert stale_response.status_code == 409

    bad_type_response = client.post(
        f"/api/workspace-tables/{table_id}/rows",
        json={"data": {"Company": "Bad", "Seats": "many"}},
    )
    assert bad_type_response.status_code == 422

    receipts_response = client.get(f"/api/workspace-tables/{table_id}/rows/{row_id}/receipts")
    assert receipts_response.status_code == 200
    receipts = receipts_response.json()
    assert [receipt["action"] for receipt in receipts] == ["create", "update"]
    assert receipts[0]["actor_user_id"] == user_a_id
    assert receipts[1]["before_state"]["data"]["Seats"] == 4
    assert receipts[1]["after_state"]["data"]["Seats"] == 7

    # A different workspace under the same tenant sees nothing and gets 404.
    actor["id"] = user_b_id
    assert client.get("/api/workspace-tables").json() == []
    assert client.get(f"/api/workspace-tables/{table_id}").status_code == 404
    assert client.get(f"/api/workspace-tables/{table_id}/rows/{row_id}").status_code == 404
    assert (
        client.patch(
            f"/api/workspace-tables/{table_id}/rows/{row_id}",
            json={"expected_revision": 2, "data": {"Seats": 99}},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/workspace-tables/{table_id}/rows/{row_id}?expected_revision=2").status_code == 404
    assert client.get(f"/api/workspace-tables/{table_id}/receipts").status_code == 404

    # The owner's row is unchanged by all denied probes.
    actor["id"] = user_a_id
    final_row = client.get(f"/api/workspace-tables/{table_id}/rows/{row_id}").json()
    assert final_row["revision"] == 2
    assert final_row["data"] == {"Company": "Contoso", "Seats": 7}
