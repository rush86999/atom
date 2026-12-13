"""Deterministic taught-rule assessment, separate from model judgment."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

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
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def user():
    return SimpleNamespace(
        id="user-det", workspace_id="ws-det", tenant_id="tenant-det",
        role="workspace_admin",
    )


def _manifest(*, with_review=True):
    decisions = ["APPROVE", "REVIEW", "DENY"] if with_review else [
        "APPROVE", "DENY"]
    return {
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
        "teaching_binding": {"agent_id": "agent-det", "scope_id": "task-det"},
        "decision_options": decisions,
        "task_policy": (
            "Deny Closed. Approve Open with Amount >= 100. "
            "Review Open with Amount 50-99. Otherwise review."),
        "assessment_mode": "deterministic",
        "decision_rules": [
            {"decision": "DENY",
             "when": [{"field": "Status", "op": "eq", "value": "Closed"}],
             "basis": "Closed records are denied."},
            {"decision": "APPROVE",
             "when": [
                 {"field": "Status", "op": "eq", "value": "Open"},
                 {"field": "Amount", "op": "gte", "value": 100},
             ],
             "basis": "Open and Amount at least 100."},
            {"decision": "REVIEW",
             "when": [
                 {"field": "Status", "op": "eq", "value": "Open"},
                 {"field": "Amount", "op": "gte", "value": 50},
                 {"field": "Amount", "op": "lt", "value": 100},
             ],
             "basis": "Open and Amount in the 50-99 band."},
        ],
        "outputs": ["xlsx"],
        "required_approvals": [],
    }


def _prepare(db, user, *, with_review=True):
    from core.canvas_capability_service import bind_dataset, set_manifest

    canvas = Canvas(
        id="canvas_det_1", tenant_id=user.tenant_id,
        workspace_id=user.workspace_id, created_by=user.id,
        name="Deterministic review", canvas_type="sheet", content={},
        status="active",
    )
    db.add(canvas)
    db.commit()
    set_manifest(db, canvas, user, _manifest(with_review=with_review))
    bind_dataset(
        db, canvas, user,
        ["Ref", "Amount", "Status", "Note"],
        [
            ["R-1", 120, "Open", "alpha"],
            ["R-2", 75, "Open", "beta"],
            ["R-3", 20, "Closed", "gamma"],
            ["R-4", "", "Open", "missing amount"],
            ["R-5", 0, "Open", "below the taught band"],
        ],
        source={"file_name": "deterministic.csv", "sha256": "det-sha"},
    )
    return canvas


def _assess(db, canvas, user):
    from core.canvas_capability_service import assess_operation

    return asyncio.run(assess_operation(
        db, canvas, user, "all rows", llm_service=object()))


def test_deterministic_rules_certify_without_a_model(db, user, monkeypatch):
    from core.canvas_capability_service import approve_assessment

    monkeypatch.delenv("ATOM_REVIEW_MODEL", raising=False)
    canvas = _prepare(db, user)
    result = _assess(db, canvas, user)

    assert result["certified"] is True
    assert result["route"]["served_provider"] == "deterministic"
    assert result["route"]["served_model"] == "taught_rules"
    assert result["qualification"]["status"] == "deterministic_rules"
    by_subject = {item["subject_id"]: item for item in result["assessments"]}
    assert by_subject["R-1"]["decision"] == "APPROVE"
    assert by_subject["R-2"]["decision"] == "REVIEW"
    assert by_subject["R-3"]["decision"] == "DENY"
    assert by_subject["R-4"]["decision"] == "REVIEW"
    assert by_subject["R-4"]["unresolved_requirements"]
    assert by_subject["R-5"]["decision"] == "REVIEW"
    assert by_subject["R-5"]["unresolved_requirements"]

    # Human review is still the default: the deterministic method does not
    # authorize its own output.
    assert result["authorized"] is False
    assert result["review_required"] is True
    assert "review_policy_always" in result["review_reasons"]
    approve_assessment(db, canvas, user, result["execution_id"])
    from core.canvas_capability_service import decisions_operation

    decisions = decisions_operation(canvas, db=db)
    assert decisions["decisions"]["R-1"] == "APPROVE"
    assert decisions["decisions"]["R-3"] == "DENY"


def test_deterministic_manifest_requires_review_fallback(db, user):
    from core.canvas_capability_service import CapabilityError, set_manifest

    canvas = _prepare(db, user)
    with pytest.raises(CapabilityError) as exc:
        set_manifest(db, canvas, user, _manifest(with_review=False))
    assert exc.value.code == "invalid_manifest"
    assert "REVIEW fallback" in exc.value.message


def test_deterministic_rule_change_invalidates_the_assessment(db, user):
    from core.canvas_capability_service import (
        CapabilityError, assess_operation, set_manifest,
    )

    canvas = _prepare(db, user)
    first = _assess(db, canvas, user)
    changed = _manifest()
    changed["decision_rules"][1]["when"][1]["value"] = 200
    set_manifest(db, canvas, user, changed)

    with pytest.raises(CapabilityError) as exc:
        from core.canvas_capability_service import decisions_operation

        decisions_operation(canvas, db=db)
    assert exc.value.code in ("review_required", "stale_assessment")
    second = _assess(db, canvas, user)
    assert second["execution_id"] != first["execution_id"]
    by_subject = {item["subject_id"]: item for item in second["assessments"]}
    assert by_subject["R-1"]["decision"] == "REVIEW"
    assert by_subject["R-1"]["unresolved_requirements"]


def test_policy_revision_tracks_deterministic_rule_order():
    from core.canvas_capability_service import policy_revision

    manifest = _manifest()
    reordered = _manifest()
    reordered["decision_rules"] = [
        reordered["decision_rules"][1],
        reordered["decision_rules"][0],
        reordered["decision_rules"][2],
    ]

    assert policy_revision(reordered) != policy_revision(manifest)


def test_policy_revision_tracks_deterministic_threshold_change():
    from core.canvas_capability_service import policy_revision

    manifest = _manifest()
    changed = _manifest()
    changed["decision_rules"][1]["when"][1]["value"] = 200

    assert policy_revision(changed) != policy_revision(manifest)


@pytest.mark.parametrize("assessment_mode", ["model", "missing"])
def test_policy_revision_preserves_legacy_hash_outside_deterministic(
        assessment_mode):
    from core.canvas_capability_service import _sha256_json, policy_revision

    manifest = _manifest()
    if assessment_mode == "missing":
        manifest.pop("assessment_mode")
    else:
        manifest["assessment_mode"] = assessment_mode
    manifest["teaching_context"] = {"subject": "math", "grade": 9}

    # The rule list is retained in the manifest but is not part of the legacy
    # model/missing-mode policy revision.
    legacy_policy = {
        "task_policy": manifest.get("task_policy") or "",
        "decision_options": manifest.get("decision_options") or [],
        "teaching_context": manifest.get("teaching_context") or {},
    }

    assert policy_revision(manifest) == _sha256_json(legacy_policy)[:16]


def test_unchanged_save_keeps_approved_deterministic_decision(db, user):
    from core.canvas_capability_service import (
        approve_assessment, decisions_operation, policy_revision, set_manifest,
    )

    canvas = _prepare(db, user)
    first = _assess(db, canvas, user)
    approve_assessment(db, canvas, user, first["execution_id"])
    assert decisions_operation(canvas, db=db)["decisions"]["R-1"] == "APPROVE"

    unchanged = _manifest()
    assert policy_revision(unchanged) == policy_revision(_manifest())
    set_manifest(db, canvas, user, unchanged)

    # The effective policy did not change, so the approved decision remains
    # current rather than becoming stale.
    assert decisions_operation(canvas, db=db)["decisions"]["R-1"] == "APPROVE"


def test_deterministic_reassessment_uses_new_policy_revision(db, user):
    from core.canvas_capability_service import (
        CapabilityError, approve_assessment, decisions_operation,
        policy_revision, set_manifest,
    )

    canvas = _prepare(db, user)
    original = _manifest()
    first = _assess(db, canvas, user)
    approve_assessment(db, canvas, user, first["execution_id"])

    changed = _manifest()
    changed["decision_rules"][1]["when"][1]["value"] = 200
    assert policy_revision(changed) != policy_revision(original)

    set_manifest(db, canvas, user, changed)

    # The previously approved decisions belong to the old policy revision and
    # cannot be served without a fresh assessment.
    with pytest.raises(CapabilityError) as exc:
        decisions_operation(canvas, db=db)
    assert exc.value.code in ("review_required", "stale_assessment")

    second = _assess(db, canvas, user)
    assert second["execution_id"] != first["execution_id"]
    by_subject = {item["subject_id"]: item for item in second["assessments"]}
    assert by_subject["R-1"]["decision"] == "REVIEW"


@pytest.mark.parametrize(
    "condition",
    [
        {"field": "Status", "op": "eq"},
        {"field": "Status", "op": "eq", "value": None},
        {"field": "Status", "op": "eq", "value": ""},
        {"field": "Status", "op": "eq", "value": "   "},
        {"field": "Status", "op": "ne", "value": None},
        {"field": "Status", "op": "ne", "value": ""},
        {"field": "Status", "op": "ne", "value": [1]},
        {"field": "Note", "op": "contains", "value": None},
        {"field": "Note", "op": "contains", "value": ""},
        {"field": "Note", "op": "contains", "value": "   "},
        {"field": "Note", "op": "contains", "value": ("a", "b")},
        {"field": "Amount", "op": "eq", "value": [1, 2]},
        {"field": "Amount", "op": "ne", "value": {"value": 1}},
        {"field": "Amount", "op": "gt", "value": float("nan")},
        {"field": "Amount", "op": "gte", "value": float("inf")},
        {"field": "Amount", "op": "lt", "value": Decimal("NaN")},
        {"field": "Amount", "op": "lte", "value": "not-a-number"},
        {"field": "Amount", "op": "gte", "value": "1__2"},
        {"field": "Amount", "op": "gt", "value": "1e999"},
        {"field": "Amount", "op": "gt", "value": None},
        {"field": "Amount", "op": "gte", "value": ""},
        {"field": "Amount", "op": "lt", "value": []},
        {"field": "Status", "op": "in", "value": []},
        {"field": "Status", "op": "in", "value": ()},
        {"field": "Status", "op": "in", "value": set()},
        {"field": "Status", "op": "in", "value": {}},
        {"field": "Status", "op": "in", "value": [None]},
        {"field": "Status", "op": "in", "value": ["Open", ""]},
        {"field": "Status", "op": "in", "value": ["Open", "   "]},
        {"field": "Status", "op": "in", "value": ["Open", ["Closed"]]},
    ],
)
def test_invalid_rule_operands_are_rejected_with_1_based_locations(
        condition):
    from core.assessment_rules import validate_decision_rules

    rules = [{
        "decision": "APPROVE",
        "when": [condition],
        "basis": "Regression fixture",
    }]
    with pytest.raises(ValueError) as exc:
        validate_decision_rules(
            rules, columns=["Status", "Amount", "Note"],
            decisions=["APPROVE", "REVIEW", "DENY"])

    message = str(exc.value)
    assert "rule 1" in message
    assert "condition 1" in message
    assert repr(condition.get("value")) not in message


@pytest.mark.parametrize(
    "condition",
    [
        {"field": "Status", "op": "eq", "value": "Closed"},
        {"field": "Status", "op": "ne", "value": "Closed"},
        {"field": "Status", "op": "eq", "value": 0},
        {"field": "Amount", "op": "eq", "value": Decimal("0")},
        {"field": "Amount", "op": "gte", "value": 0},
        {"field": "Amount", "op": "gte", "value": "100"},
        {"field": "Amount", "op": "gte", "value": "-.5e+1"},
        {"field": "Status", "op": "eq", "value": "INF"},
        {"field": "Amount", "op": "lte", "value": Decimal("99.50")},
        {"field": "Status", "op": "eq", "value": True},
        {"field": "Status", "op": "ne", "value": False},
        {"field": "Status", "op": "blank"},
        {"field": "Status", "op": "not_blank"},
        {"field": "Status", "op": "in", "value": "Closed"},
        {"field": "Status", "op": "in", "value": ["Open", "Closed"]},
        {"field": "Status", "op": "in", "value": (0, False)},
        {"field": "Note", "op": "contains", "value": "pen"},
    ],
)
def test_valid_rule_operands_are_accepted(condition):
    from core.assessment_rules import validate_decision_rules

    rules = [{
        "decision": "APPROVE",
        "when": [condition],
        "basis": "Regression fixture",
    }]
    cleaned = validate_decision_rules(
        rules, columns=["Status", "Amount", "Note"],
        decisions=["APPROVE", "REVIEW", "DENY"])

    assert cleaned[0]["when"][0]["op"] == condition["op"]
    assert cleaned[0]["decision"] == "APPROVE"


@pytest.mark.parametrize(
    "condition",
    [
        {"field": "Status", "op": "ne", "value": None},
        {"field": "Note", "op": "contains", "value": ""},
        {"field": "Status", "op": "in", "value": []},
        {"field": "Amount", "op": "gte", "value": float("nan")},
        {"field": "Amount", "op": "lt", "value": "not-a-number"},
    ],
)
def test_manifest_save_maps_invalid_operands_to_invalid_manifest(
        db, user, condition):
    from core.canvas_capability_service import CapabilityError, set_manifest

    canvas = _prepare(db, user)
    manifest = _manifest()
    manifest["decision_rules"][1]["when"][0] = condition

    with pytest.raises(CapabilityError) as exc:
        set_manifest(db, canvas, user, manifest)

    assert exc.value.code == "invalid_manifest"
    assert "rule 2" in exc.value.message
    assert "condition 1" in exc.value.message
    assert repr(condition.get("value")) not in exc.value.message


@pytest.mark.parametrize("approved", [False, True])
def test_invalid_legacy_policy_forces_reassessment(db, user, approved):
    from core.canvas_capability_service import (
        CapabilityError,
        approve_assessment,
        assessment_authorization,
        policy_revision,
        set_manifest,
    )

    canvas = _prepare(db, user)
    result = _assess(db, canvas, user)
    if approved:
        approve_assessment(db, canvas, user, result["execution_id"])

    content = deepcopy(canvas.content)
    manifest = content["capability_manifest"]
    manifest["decision_rules"][0]["when"][0] = {
        "field": "Status", "op": "contains", "value": ""}
    content["assessment_review"]["policy_revision"] = policy_revision(manifest)
    canvas.content = content
    db.commit()

    auth = assessment_authorization(canvas, db=db)
    assert auth["state"] == "stale_assessment"
    assert auth["reason"] == (
        "Correct the invalid decision rule, save it and run a new assessment.")

    with pytest.raises(CapabilityError) as error:
        approve_assessment(db, canvas, user, result["execution_id"])
    assert error.value.code == "stale_assessment"
    with pytest.raises(CapabilityError) as error:
        _assess(db, canvas, user)
    assert error.value.code == "invalid_manifest"

    set_manifest(db, canvas, user, _manifest())
    assert _assess(db, canvas, user)["certified"] is True


@pytest.mark.parametrize("op", ["gt", "gte", "lt", "lte", "eq", "ne"])
def test_policy_revision_versions_numeric_comparisons(op):
    from core.canvas_capability_service import _sha256_json, policy_revision

    manifest = _manifest()
    manifest["decision_rules"] = [{
        "decision": "APPROVE",
        "when": [{"field": "Amount", "op": op, "value": 100}],
        "basis": "Numeric comparison.",
    }]
    legacy_policy = {
        "task_policy": manifest.get("task_policy") or "",
        "decision_options": manifest.get("decision_options") or [],
        "teaching_context": manifest.get("teaching_context") or {},
        "assessment_mode": "deterministic",
        "decision_rules": manifest.get("decision_rules") or [],
    }

    assert policy_revision(manifest) != _sha256_json(legacy_policy)[:16]


def test_policy_revision_tolerates_malformed_legacy_rules():
    from core.canvas_capability_service import policy_revision

    manifest = _manifest()
    manifest["decision_rules"] = [
        None,
        "not-a-rule",
        {"when": None},
        {"when": [None, {"op": None}, {"op": "contains"}]},
    ]

    assert isinstance(policy_revision(manifest), str)


@pytest.mark.parametrize("approved", [False, True])
def test_numeric_semantics_policy_revision_stales_assessment(
        db, user, approved):
    from core.canvas_capability_service import (
        CapabilityError,
        _sha256_json,
        approve_assessment,
        assessment_authorization,
    )

    canvas = _prepare(db, user)
    result = _assess(db, canvas, user)
    if approved:
        approve_assessment(db, canvas, user, result["execution_id"])

    content = deepcopy(canvas.content)
    manifest = content["capability_manifest"]
    legacy_policy = {
        "task_policy": manifest.get("task_policy") or "",
        "decision_options": manifest.get("decision_options") or [],
        "teaching_context": manifest.get("teaching_context") or {},
        "assessment_mode": manifest.get("assessment_mode") or "",
        "decision_rules": manifest.get("decision_rules") or [],
    }
    content["assessment_review"]["policy_revision"] = _sha256_json(
        legacy_policy)[:16]
    canvas.content = content
    db.commit()

    auth = assessment_authorization(canvas, db=db)
    assert auth["state"] == "stale_assessment"

    with pytest.raises(CapabilityError) as exc_info:
        approve_assessment(db, canvas, user, result["execution_id"])
    assert exc_info.value.code == "stale_assessment"

    fresh = _assess(db, canvas, user)
    assert fresh["execution_id"] != result["execution_id"]
    assert fresh["certified"] is True
    assert fresh["authorized"] is False
    db.expire_all()
    auth = assessment_authorization(canvas, db=db)
    assert auth["state"] != "stale_assessment"


def test_malformed_numeric_amounts_require_review(db, user):
    from core.canvas_capability_service import bind_dataset

    canvas = _prepare(db, user)
    bind_dataset(
        db, canvas, user,
        ["Ref", "Amount", "Status", "Note"],
        [
            ["R-1", "1__00", "Open", "alpha"],
            ["R-2", "1e999", "Open", "beta"],
            ["R-3", "1.50e2", "Open", "gamma"],
        ],
        source={"file_name": "numbers.csv", "sha256": "test-sha"},
    )

    result = _assess(db, canvas, user)
    by_subject = {item["subject_id"]: item for item in result["assessments"]}
    assert by_subject["R-1"]["decision"] == "REVIEW"
    assert by_subject["R-1"]["unresolved_requirements"]
    assert by_subject["R-2"]["decision"] == "REVIEW"
    assert by_subject["R-2"]["unresolved_requirements"]
    assert by_subject["R-3"]["decision"] == "APPROVE"
