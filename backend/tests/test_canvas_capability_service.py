"""Permanent controls for user-created canvas capabilities.

These tests exercise the server-side intersection and the adapters directly;
they are scratch-store only.
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base
from core.models import Canvas


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def office_root(tmp_path, monkeypatch):
    root = tmp_path / "office"
    root.mkdir()
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(root))
    return root


@pytest.fixture()
def canvas(db):
    row = Canvas(
        id="canvas_cap_1", tenant_id="default", workspace_id="ws-1",
        created_by="user-1", name="Pipeline", canvas_type="sheet",
        content={}, status="active",
    )
    db.add(row)
    db.commit()
    return row


@pytest.fixture()
def user():
    return SimpleNamespace(
        id="user-1", workspace_id="ws-1", tenant_id="default",
        role="workspace_admin",
    )


def _manifest(**over):
    base = {
        "schema_version": 1,
        "base_component": "table",
        "operations": [
            "read", "select", "calculate", "assess", "edit", "export", "bind",
        ],
        "data_binding": {
            "subject_field": "Ref", "measure_field": "Amount",
            "status_field": "Status",
        },
        "editable_fields": ["Amount", "Status"],
        "teaching_binding": {"agent_id": "agent-1", "scope_id": "task-1"},
        "decision_options": ["APPROVE", "REVIEW", "DENY"],
        "task_policy": (
            "Approve Amount >= 100 when Status is Open. Review 50-99. "
            "Deny below 50 or Closed."
        ),
        "outputs": ["xlsx"],
        "required_approvals": [],
    }
    base.update(over)
    return base


def _bind(db, canvas, user):
    from core.canvas_capability_service import bind_dataset, set_manifest

    set_manifest(db, canvas, user, _manifest())
    return bind_dataset(
        db, canvas, user,
        ["Ref", "Amount", "Status", "Note"],
        [
            ["R-1", 120, "Open", "alpha"],
            ["R-2", 75, "Open", "beta"],
            ["R-3", 20, "Closed", "gamma"],
            ["R-4", 95, "Open", "delta"],
        ],
        source={"file_name": "pipeline.csv", "sha256": "fixture-sha"},
    )


def test_unknown_adapter_cannot_acquire_write_operations(db, canvas, user):
    from core.canvas_capability_service import (
        CapabilityError, effective_operations, set_manifest,
    )

    with pytest.raises(CapabilityError) as exc:
        set_manifest(db, canvas, user, _manifest(base_component="mystery_grid"))
    assert exc.value.code == "unsupported_adapter"


def test_client_declared_permissions_cannot_widen_server_authority(db, canvas, user):
    from core.canvas_capability_service import effective_operations, set_manifest

    manifest = _manifest()
    manifest["permissions"] = ["send_email", "delete_workspace"]
    set_manifest(db, canvas, user, manifest)
    ops = effective_operations(canvas)
    assert "send_email" not in ops["effective"]
    assert "delete_workspace" not in ops["effective"]


def test_wrong_workspace_cannot_read_or_mutate(db, canvas, user):
    from core.canvas_capability_service import CapabilityError, authorize_canvas

    stranger = SimpleNamespace(id="user-2", workspace_id="ws-2", tenant_id="default")
    with pytest.raises(CapabilityError) as exc:
        authorize_canvas(db, canvas, stranger)
    assert exc.value.status_code == 403


def test_stale_revision_cannot_overwrite_newer_state(db, canvas, user):
    from core.canvas_capability_service import CapabilityError, edit_operation

    _bind(db, canvas, user)
    edit_operation(
        db, canvas, user, [{"row": 3, "column": "Amount", "value": 30}],
        expected_revision=1,
    )
    with pytest.raises(CapabilityError) as exc:
        edit_operation(
            db, canvas, user, [{"row": 3, "column": "Amount", "value": 99}],
            expected_revision=1,
        )
    assert exc.value.code == "stale_revision"


def test_ambiguous_subject_mapping_clarifies(db, canvas, user):
    from core.canvas_capability_service import bind_dataset, edit_operation, set_manifest

    set_manifest(db, canvas, user, _manifest())
    bind_dataset(
        db, canvas, user, ["Ref", "Amount", "Status"],
        [[None, 10, "Open"]], source={"file_name": "blank-subject.csv"},
    )
    # Blank subject is preserved by the edit path and cannot be certified.
    from core.canvas_capability_service import assess_operation
    import asyncio

    with pytest.raises(Exception) as exc:
        asyncio.run(assess_operation(db, canvas, user, "all rows", llm_service=object()))
    assert getattr(exc.value, "code", "") == "ambiguous_subject_mapping"


def test_changed_teaching_changes_policy_revision(db, canvas, user):
    from core.canvas_capability_service import policy_revision, set_manifest

    set_manifest(db, canvas, user, _manifest())
    first = policy_revision({"task_policy": _manifest()["task_policy"],
                             "decision_options": ["APPROVE", "REVIEW", "DENY"]})
    changed = _manifest(task_policy="Deny everything.")
    set_manifest(db, canvas, user, changed)
    second = policy_revision(changed)
    assert first != second


def test_unsupported_formula_cannot_return_a_total(db, canvas, user):
    from core.canvas_capability_service import CapabilityError, calculate_operation

    _bind(db, canvas, user)
    with pytest.raises(CapabilityError) as exc:
        calculate_operation(db, canvas, user, "sum =SUM(Amount) for Open rows")
    assert exc.value.code == "unsupported_formula"


def test_total_uses_full_dataset_not_display_page(db, canvas, user):
    from core.canvas_capability_service import bind_dataset, calculate_operation, set_manifest

    set_manifest(db, canvas, user, _manifest())
    rows = [["R-1", 100, "Open"]]
    rows += [[f"R-{i}", 1, "Open"] for i in range(2, 302)]
    bind_dataset(db, canvas, user, ["Ref", "Amount", "Status"], rows,
                 source={"file_name": "long.csv"})
    result = calculate_operation(db, canvas, user, "sum Amount for Open rows")
    assert result["selected_count"] == 301
    assert result["total_values"]["(unstated)"] == "400.00"


def test_repeated_edit_is_an_honest_noop(db, canvas, user):
    from core.canvas_capability_service import edit_operation

    _bind(db, canvas, user)
    first = edit_operation(
        db, canvas, user, [{"row": 2, "column": "Amount", "value": 120}],
        expected_revision=1,
    )
    assert first["changed_count"] == 0
    assert first["edits"][0]["already_satisfied"] is True
    assert first["edits"][0]["readback_matches"] is True
    second = edit_operation(
        db, canvas, user, [{"row": 2, "column": "Amount", "value": 120}],
        expected_revision=1,
    )
    assert second["revision"] == 1


def test_manifest_and_binding_survive_new_session(db, canvas, user):
    from core.canvas_capability_service import current_revision, get_dataset, get_manifest

    _bind(db, canvas, user)
    # A fresh query is the restart-equivalent authoritative read.
    fresh = db.query(Canvas).filter(Canvas.id == canvas.id).first()
    assert get_manifest(fresh)["base_component"] == "table"
    assert get_dataset(fresh)["columns"] == ["Ref", "Amount", "Status", "Note"]
    assert current_revision(fresh) == 1


def test_assessment_is_certified_from_authoritative_rows(db, canvas, user, monkeypatch):
    from core import review_result
    monkeypatch.setenv("ATOM_REVIEW_MODEL", "deepseek-flash")
    from core.canvas_capability_service import assess_operation, policy_revision

    _bind(db, canvas, user)
    rev = policy_revision({
        "task_policy": _manifest()["task_policy"],
        "decision_options": ["APPROVE", "REVIEW", "DENY"],
    })

    async def fake_generate(_llm, **kwargs):
        return (
            "```review_result\n"
            + json.dumps({"assessments": [
                {
                    "subject_id": "R-1", "decision": "APPROVE",
                    "basis": ["Amount 120 and Open"],
                    "evidence_ids": ["ev:R-1:2"],
                    "policy_ids": [f"policy:{rev}"],
                    "unresolved_requirements": [],
                },
                {
                    "subject_id": "R-2", "decision": "REVIEW",
                    "basis": ["Amount 75"],
                    "evidence_ids": ["ev:R-2:3"],
                    "policy_ids": [f"policy:{rev}"],
                    "unresolved_requirements": [],
                },
                {
                    "subject_id": "R-4", "decision": "REVIEW",
                    "basis": ["Amount 95"],
                    "evidence_ids": ["ev:R-4:5"],
                    "policy_ids": [f"policy:{rev}"],
                    "unresolved_requirements": [],
                },
            ]})
            + "\n```"
        )

    monkeypatch.setattr(review_result, "generate_structured_review", fake_generate)
    import asyncio

    result = asyncio.run(assess_operation(
        db, canvas, user, "assess Open rows", llm_service=object(),
    ))
    assert result["certified"] is True
    assert {a["subject_id"]: a["decision"] for a in result["assessments"]} == {
        "R-1": "APPROVE", "R-2": "REVIEW", "R-4": "REVIEW",
    }
    assert result["policy_revision"] == rev


def test_export_is_a_real_xlsx_with_readback(db, canvas, user, office_root):
    from core.canvas_capability_service import export_operation

    _bind(db, canvas, user)
    result = export_operation(db, canvas, user)
    assert result["artifact"]["format"] == "xlsx"
    assert os.path.exists(result["artifact"]["file_path"])
    wb = openpyxl.load_workbook(result["artifact"]["file_path"])
    assert wb["Data"].max_row == 5
    assert wb["Provenance"]["A1"].value == "canvas_id"


def test_reexport_after_edit_retains_versions_and_audit(
    db, canvas, user, office_root
):
    import hashlib

    from core.canvas_capability_service import edit_operation, export_operation
    from core.models import CanvasAudit

    _bind(db, canvas, user)
    first = export_operation(db, canvas, user)
    edited = edit_operation(
        db, canvas, user,
        [{"row": 2, "column": "Amount", "value": 135}],
        expected_revision=1,
    )
    assert edited["revision"] == 2
    second = export_operation(db, canvas, user)

    first_path = first["artifact"]["file_path"]
    second_path = second["artifact"]["file_path"]
    assert first_path != second_path
    assert first["download_url"] != second["download_url"]

    for result, amount in ((first, 120), (second, 135)):
        path = result["artifact"]["file_path"]
        assert os.path.exists(path)
        with open(path, "rb") as handle:
            assert result["artifact"]["sha256"] == hashlib.sha256(
                handle.read()
            ).hexdigest()
        wb = openpyxl.load_workbook(path, data_only=True)
        assert wb["Data"]["B2"].value == amount
        provenance = {
            row[0]: row[1]
            for row in wb["Provenance"].iter_rows(values_only=True)
            if row and row[0]
        }
        assert provenance["source_version"] == result["source"]["source_version"]

    db.refresh(canvas)
    retained = (canvas.content or {}).get("capability_exports") or []
    assert first_path in retained
    assert second_path in retained

    audits = (
        db.query(CanvasAudit)
        .filter(
            CanvasAudit.canvas_id == canvas.id,
            CanvasAudit.action_type == "capability_export",
        )
        .all()
    )
    assert len(audits) == 2
    by_path = {
        str((audit.details_json or {}).get("artifact")): audit.details_json or {}
        for audit in audits
    }
    for result in (first, second):
        details = by_path[str(result["artifact"]["file_path"])]
        assert details["source_version"] == result["source"]["source_version"]
        assert details["sha256"] == result["artifact"]["sha256"]


def test_export_rejects_concurrent_edit_without_artifact_or_audit(
    db, canvas, user, office_root, monkeypatch
):
    from core.canvas_capability_service import (
        CapabilityError, edit_operation, export_operation,
    )
    from core.models import CanvasAudit

    _bind(db, canvas, user)
    original_save = openpyxl.Workbook.save
    observed = {}

    def save_then_edit(workbook, *args, **kwargs):
        original_save(workbook, *args, **kwargs)
        if "revision" in observed:
            return
        session = sessionmaker(bind=db.get_bind())()
        try:
            current = session.get(Canvas, canvas.id)
            edited = edit_operation(
                session, current, user,
                [{"row": 2, "column": "Amount", "value": 135}],
                expected_revision=1,
            )
            session.commit()
            observed["revision"] = edited["revision"]
        finally:
            session.close()

    monkeypatch.setattr(openpyxl.Workbook, "save", save_then_edit)

    with pytest.raises(CapabilityError) as excinfo:
        export_operation(db, canvas, user)
    error = excinfo.value
    assert "concurrent_edit" in str(error) or getattr(
        error, "code", None
    ) == "concurrent_edit"

    db.rollback()
    export_audits = (
        db.query(CanvasAudit)
        .filter(
            CanvasAudit.canvas_id == canvas.id,
            CanvasAudit.action_type.like("%export%"),
        )
        .all()
    )
    assert export_audits == []
    assert list(office_root.rglob("*.xlsx")) == []

    check = sessionmaker(bind=db.get_bind())()
    try:
        current = check.get(Canvas, canvas.id)
        readback = edit_operation(
            check, current, user,
            [{"row": 2, "column": "Amount", "value": 135}],
            expected_revision=observed["revision"],
        )
        assert readback["changed_count"] == 0
        assert readback["edits"][0]["readback_matches"] is True
    finally:
        check.close()


def test_edit_requires_an_explicit_revision(db, canvas, user):
    from core.canvas_capability_service import CapabilityError, edit_operation

    _bind(db, canvas, user)
    with pytest.raises(CapabilityError) as exc:
        edit_operation(db, canvas, user, [{"row": 2, "column": "Amount", "value": 130}])
    assert exc.value.code == "revision_required"


def test_manifest_revision_is_stable_across_resave(db, canvas, user):
    from core.canvas_capability_service import set_manifest

    first = set_manifest(db, canvas, user, _manifest())["manifest"]["manifest_revision"]
    second = set_manifest(db, canvas, user, _manifest())["manifest"]["manifest_revision"]
    assert first == second


def test_client_file_sha_is_not_trusted_for_json_binding(db, canvas, user):
    from core.canvas_capability_service import bind_dataset, set_manifest

    set_manifest(db, canvas, user, _manifest())
    result = bind_dataset(
        db, canvas, user, ["Ref", "Amount"],
        [["R-1", 10]],
        source={
            "file_name": "forged.csv",
            "file_sha256": "deadbeef",
            "_verified_file_sha256": "cafebabe",
        },
    )
    assert result["source"]["sha256"] != "deadbeef"
    assert result["source"]["sha256"] != "cafebabe"
    assert len(result["source"]["sha256"]) == 64


def test_export_numeric_measure_is_numeric_and_formula_text_is_not_live(db, canvas, user, office_root):
    from core.canvas_capability_service import bind_dataset, export_operation, set_manifest
    import openpyxl

    manifest = _manifest()
    manifest["editable_fields"] = ["Amount", "Status", "Note"]
    set_manifest(db, canvas, user, manifest)
    bind_dataset(
        db, canvas, user, ["Ref", "Amount", "Status", "Note"],
        [["R-1", "120", "Open", "=HYPERLINK(\"https://example.invalid\")"]],
        source={"file_name": "typed.csv"},
    )
    result = export_operation(db, canvas, user)
    ws = openpyxl.load_workbook(result["artifact"]["file_path"], data_only=True)["Data"]
    assert ws["B2"].value == 120 and ws["B2"].data_type == "n"
    assert ws["D2"].value.startswith("=HYPERLINK")
    assert ws["D2"].data_type == "s"


def test_fork_copy_drops_private_teaching_and_source_binding(db, canvas, user):
    from core.canvas_capability_service import sanitize_capability_copy

    _bind(db, canvas, user)
    copied = sanitize_capability_copy(canvas.content, "canvas_copy_9")
    manifest = copied["capability_manifest"]
    assert manifest["task_policy"] == ""
    assert manifest["decision_options"] == []
    assert manifest["teaching_binding"]["agent_id"] == ""
    assert manifest["required_approvals"] == []
    assert copied["dataset"]["source"]["resource_id"] == "canvas:canvas_copy_9"
    assert copied["dataset"]["source"]["file_name"] == "copied dataset"
    assert "capability_revision" not in copied
    # The original row is untouched.
    assert canvas.content["capability_manifest"]["task_policy"]


def _bind_count_labels(db, canvas, user, labels):
    from core.canvas_capability_service import bind_dataset, set_manifest

    set_manifest(db, canvas, user, _manifest(data_binding={"subject_field": "Ref", "measure_field": labels[0], "status_field": "Status"}, editable_fields=list(labels)))
    bind_dataset(
        db, canvas, user, ["Ref", *labels, "Status"],
        [
            ["R-1", *([12] * len(labels)), "Open"],
            ["R-2", *([23] * len(labels)), "Open"],
            ["R-3", *([90] * len(labels)), "Closed"],
        ],
        source={"file_name": "count-labels.csv"},
    )


def test_count_substrings_in_labels_are_summed_not_counted(db, canvas, user):
    from core.canvas_capability_service import CapabilityError, calculate_operation

    labels = ["Discount", "Account Balance", "County Population", "Headcount"]
    _bind_count_labels(db, canvas, user, labels)
    for label in labels:
        result = calculate_operation(db, canvas, user, f"sum {label} for Open rows")
        assert result["operation"] == "sum"
        assert result["measure"] == label
        assert result["selected_count"] == 2
        assert result["total_values"]["(unstated)"] == "35.00"
    with pytest.raises(CapabilityError) as exc:
        calculate_operation(db, canvas, user, "Discount")
    assert exc.value.code == "unsupported_operation"


def test_sum_count_named_column_is_sum_but_count_rows_is_count(db, canvas, user):
    from core.canvas_capability_service import calculate_operation

    _bind_count_labels(db, canvas, user, ["Count"])
    summed = calculate_operation(db, canvas, user, "sum Count for Open rows")
    assert summed["operation"] == "sum"
    assert summed["measure"] == "Count"
    assert summed["selected_count"] == 2
    assert summed["total_values"]["(unstated)"] == "35.00"
    for ask in ("count Open rows", "how many Open rows", "number of rows"):
        result = calculate_operation(db, canvas, user, ask)
        assert result["operation"] == "count"
        assert result["measure"] == "row count"
    assert calculate_operation(
        db, canvas, user, "count Open rows")["selected_count"] == 2
    assert calculate_operation(
        db, canvas, user, "number of rows")["selected_count"] == 3
    total = calculate_operation(db, canvas, user, "total Count for Open rows")
    assert total["operation"] == "sum"
    assert total["total_values"]["(unstated)"] == "35.00"


def test_count_visit_count_column_counts_rows_not_values(db, canvas, user):
    from core.canvas_capability_service import calculate_operation

    _bind_count_labels(db, canvas, user, ["Visit Count"])
    counted = calculate_operation(
        db, canvas, user, "count Visit Count for Open rows")
    assert counted["operation"] == "count"
    assert counted["measure"] == "row count"
    assert counted["selected_count"] == 2
    summed = calculate_operation(db, canvas, user, "sum Visit Count for Open rows")
    assert summed["operation"] == "sum"
    assert summed["measure"] == "Visit Count"
    assert summed["total_values"]["(unstated)"] == "35.00"


def test_mixed_explicit_count_and_sum_is_rejected(db, canvas, user):
    from core.canvas_capability_service import CapabilityError, calculate_operation

    _bind_count_labels(db, canvas, user, ["Count"])
    for ask in (
        "count and sum Count for Open rows",
        "sum Count and count Open rows",
    ):
        with pytest.raises(CapabilityError) as exc:
            calculate_operation(db, canvas, user, ask)
        assert exc.value.code == "ambiguous_operation"


def test_two_different_user_canvases_share_supported_operations(
    db, canvas, user, office_root
):
    """Same server operations, two different headers/identifiers/policies and
    decision vocabularies. No developer setup or adapter fork per canvas."""
    from core.canvas_capability_service import (
        bind_dataset, calculate_operation, export_operation, set_manifest,
    )

    second = Canvas(
        id="canvas_cap_2", tenant_id="default", workspace_id="ws-1",
        created_by="user-1", name="Grant review", canvas_type="sheet",
        content={}, status="active",
    )
    db.add(second)
    db.commit()

    _bind(db, canvas, user)
    set_manifest(db, second, user, _manifest(
        data_binding={
            "subject_field": "Grant Ref", "measure_field": "Requested",
            "status_field": "Stage",
        },
        editable_fields=["Requested", "Stage"],
        decision_options=["FUND", "HOLD", "DECLINE"],
        task_policy=(
            "Fund Requested >= 30000 when Stage is Submitted. Hold 10000-29999. "
            "Decline below 10000."
        ),
        teaching_binding={"agent_id": "agent-2", "scope_id": "task-2"},
    ))
    bind_dataset(
        db, second, user, ["Grant Ref", "Requested", "Stage"],
        [
            ["GR-2026-014", 40000, "Submitted"],
            ["GR-2026-021", 12500.5, "Submitted"],
            ["GR-2026-033", 99000, "Withdrawn"],
        ],
        source={"file_name": "grants.csv", "sha256": "grants-sha"},
    )

    orders = calculate_operation(db, canvas, user, "sum Amount for Open rows")
    grants = calculate_operation(
        db, second, user, "sum Requested for Submitted rows")
    assert orders["total_values"]["(unstated)"] == "290.00"
    assert grants["total_values"]["(unstated)"] == "52500.50"
    assert orders["selected_count"] == 3
    assert grants["selected_count"] == 2

    first_export = export_operation(db, canvas, user)
    second_export = export_operation(db, second, user)
    first_ws = openpyxl.load_workbook(
        first_export["artifact"]["file_path"], data_only=True)["Data"]
    second_ws = openpyxl.load_workbook(
        second_export["artifact"]["file_path"], data_only=True)["Data"]
    assert [c.value for c in first_ws[1]][:3] == ["Ref", "Amount", "Status"]
    assert [c.value for c in second_ws[1]][:3] == [
        "Grant Ref", "Requested", "Stage"]
    assert db.query(Canvas).filter(Canvas.id == second.id).first() is not None


def test_export_preserves_unsafe_measure_text_and_safe_numeric_values(db, canvas, user, office_root):
    from core.canvas_capability_service import bind_dataset, export_operation, set_manifest
    import openpyxl

    manifest = _manifest()
    manifest["editable_fields"] = ["Amount"]
    set_manifest(db, canvas, user, manifest)
    bind_dataset(
        db, canvas, user, ["Ref", "Amount"],
        [
            ["R-1", "12345678901234567.89"],
            ["R-2", "0.123456789012345678"],
            ["R-3", "12345678901234567890"],
            ["R-4", "12.5"],
            ["R-5", "1,234.56"],
            ["R-6", "1,23"],
            ["R-7", "1,234"],
            ["R-8", 1234567890123456789],
        ],
        source={"file_name": "measures.csv"},
    )
    result = export_operation(db, canvas, user)
    ws = openpyxl.load_workbook(result["artifact"]["file_path"], data_only=True)["Data"]
    assert ws["B2"].value == "12345678901234567.89"
    assert ws["B2"].data_type == "s"
    assert ws["B3"].value == "0.123456789012345678"
    assert ws["B3"].data_type == "s"
    assert ws["B4"].value == "12345678901234567890"
    assert ws["B4"].data_type == "s"
    assert ws["B5"].value == 12.5
    assert ws["B5"].data_type == "n"
    assert ws["B6"].value == 1234.56
    assert ws["B6"].data_type == "n"
    assert ws["B7"].value == "1,23"
    assert ws["B7"].data_type == "s"
    assert ws["B8"].value == 1234
    assert ws["B8"].data_type == "n"
    assert ws["B9"].value == "1234567890123456789"
    assert ws["B9"].data_type == "s"


def test_two_thousandth_rows_total_exactly(db, canvas, user):
    from core.canvas_capability_service import (
        bind_dataset, calculate_operation, set_manifest)

    set_manifest(db, canvas, user, _manifest())
    rows = [["R-1", 0.004, "Open"], ["R-2", 0.004, "Open"]]
    bind_dataset(db, canvas, user, ["Ref", "Amount", "Status"], rows,
                 source={"file_name": "small-amounts.csv"})
    result = calculate_operation(db, canvas, user, "sum Amount for Open rows")
    assert result["selected_count"] == 2
    assert result["total_values"]["(unstated)"] == "0.008"


def _capability_client(db, user):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import canvas_capability_routes as api

    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.get_db] = lambda: db
    app.dependency_overrides[api.get_current_user] = lambda: user
    app.dependency_overrides[api.require_pilot_user] = lambda: user
    return TestClient(app)


def _export_audits(db, canvas):
    from core.models import CanvasAudit

    return (
        db.query(CanvasAudit)
        .filter(
            CanvasAudit.canvas_id == canvas.id,
            CanvasAudit.action_type == "capability_export",
        )
        .all()
    )


def _current_export_body(canvas):
    from core.canvas_capability_service import (
        current_revision, get_dataset, get_manifest,
    )

    manifest = get_manifest(canvas)
    source = get_dataset(canvas).get("source") or {}
    return {
        "expected_revision": current_revision(canvas),
        "manifest_revision": manifest.get("manifest_revision") or "",
        "source_version": source.get("source_version") or "",
    }


def test_export_api_bodyless_legacy_still_exports(
    db, canvas, user, office_root
):
    _bind(db, canvas, user)
    with _capability_client(db, user) as client:
        response = client.post(
            f"/api/canvas/{canvas.id}/capability/export")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["success"] is True
    assert payload["revision"] == 1
    assert os.path.exists(payload["artifact"]["file_path"])
    assert len(_export_audits(db, canvas)) == 1


def test_export_api_partial_body_checks_current_revision(
    db, canvas, user, office_root
):
    from core.canvas_capability_service import edit_operation

    _bind(db, canvas, user)
    edit_operation(
        db, canvas, user,
        [{"row": 2, "column": "Amount", "value": 135}],
        expected_revision=1,
    )
    with _capability_client(db, user) as client:
        response = client.post(
            f"/api/canvas/{canvas.id}/capability/export",
            json={"expected_revision": 2},
        )
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2


def test_export_api_checked_body_reports_numeric_revision(
    db, canvas, user, office_root
):
    from core.canvas_capability_service import edit_operation

    _bind(db, canvas, user)
    edited = edit_operation(
        db, canvas, user,
        [{"row": 2, "column": "Amount", "value": 135}],
        expected_revision=1,
    )
    assert edited["revision"] == 2

    body = _current_export_body(canvas)
    body["expected_revision"] = 2
    with _capability_client(db, user) as client:
        response = client.post(
            f"/api/canvas/{canvas.id}/capability/export", json=body)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["revision"] == 2

    wb = openpyxl.load_workbook(
        payload["artifact"]["file_path"], data_only=True)
    assert wb["Data"]["B2"].value == 135
    provenance = {
        row[0]: row[1]
        for row in wb["Provenance"].iter_rows(values_only=True)
        if row and row[0]
    }
    assert provenance["capability_revision"] == 2
    assert type(provenance["capability_revision"]) is int


@pytest.mark.parametrize(
    "field,error_code",
    [("manifest_revision", "stale_manifest"),
     ("source_version", "stale_source")],
)
def test_export_api_rejects_stale_snapshot_at_same_revision(
    db, canvas, user, office_root, field, error_code
):
    _bind(db, canvas, user)
    body = _current_export_body(canvas)
    # Keep the canvas revision current; only the typed snapshot is stale.
    body[field] = "" if body[field] else "stale-snapshot"
    with _capability_client(db, user) as client:
        response = client.post(
            f"/api/canvas/{canvas.id}/capability/export", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == error_code
    assert list(office_root.rglob("*.xlsx")) == []
    assert _export_audits(db, canvas) == []
    db.refresh(canvas)
    assert not (canvas.content or {}).get("capability_exports")


def test_export_api_zero_revision_is_checked(
    db, canvas, user, office_root
):
    _bind(db, canvas, user)
    body = _current_export_body(canvas)
    body["expected_revision"] = 0
    with _capability_client(db, user) as client:
        response = client.post(
            f"/api/canvas/{canvas.id}/capability/export", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "stale_revision"
    assert list(office_root.rglob("*.xlsx")) == []
    assert _export_audits(db, canvas) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"expected_revision": True},
        {"expected_revision": 1.0},
        {"expected_revision": 2.7},
        {"expected_revision": -1},
        {"expected_revision": "1"},
        {"expected_revision": 1, "unexpected": "field"},
        {"expected_revision": 1, "manifest_revision": 2},
        {"expected_revision": 1, "source_version": False},
    ],
)
def test_export_api_rejects_malformed_body_without_side_effects(
    db, canvas, user, office_root, body
):
    _bind(db, canvas, user)
    with _capability_client(db, user) as client:
        response = client.post(
            f"/api/canvas/{canvas.id}/capability/export", json=body)
    assert response.status_code == 422, response.text
    assert list(office_root.rglob("*.xlsx")) == []
    assert _export_audits(db, canvas) == []
    db.refresh(canvas)
    assert not (canvas.content or {}).get("capability_exports")
