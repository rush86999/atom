"""Regression tests for opt-in document payment policy teaching."""
from __future__ import annotations

import uuid

import pytest

from core.artifact_teaching import (
    format_spec_summary,
    normalize_artifact_teaching,
    resolve_artifact_teaching,
)
from core.models import AgentRegistry
from core.student_learning_service import deliver_teacher_lesson


def _policy(method="card", **overrides):
    policy = {
        "id": f"standard-{method}",
        "revision": 1,
        "method": method,
        "currency": "USD",
        "allowed_categories": [method],
        "max_total": 1000,
        "fee_above": 100,
        "fee_rate": 0.03,
    }
    if "fee_from" in overrides and "fee_above" not in overrides:
        policy.pop("fee_above", None)
    policy.update(overrides)
    return policy


def _agent(db, workspace="ws-pay"):
    agent = AgentRegistry(
        id=f"pay-{uuid.uuid4().hex[:8]}", name="Payment Teaching Agent",
        category="operations", description="t", module_path="core.generic_agent",
        class_name="GenericAgent", status="intern", confidence_score=0.5,
        configuration={}, capabilities=[], workspace_id=workspace,
        tenant_id="default",
    )
    db.add(agent)
    db.commit()
    return agent


def _payment_lesson(db, agent, lesson_text, policies, **overrides):
    payload = {
        "topic": "payment policy",
        "applies_to": ["document"],
        "format_spec": {"payment_policies": policies},
        "context": {"business_category": "pricing"},
    }
    payload.update(overrides)
    return deliver_teacher_lesson(
        db, agent.id, lesson_text, workspace_id=agent.workspace_id, **payload)


def test_normalize_document_payment_policies_preserves_valid_map():
    policies = {
        "card": _policy("card"),
        "cash": _policy(
            "cash", id="standard-cash", allowed_categories=["cash"],
            fee_from=50),
    }
    result = normalize_artifact_teaching(
        ["document"], {"payment_policies": policies})

    assert result["errors"] == []
    assert result["unsupported"] == []
    assert result["format_spec"] == {"payment_policies": policies}


@pytest.mark.parametrize("raw", [
    None,
    [],
    {},
    "card",
    {"": _policy("card")},
    {1: _policy("card")},
    {" card ": _policy("card")},
])
def test_normalize_rejects_malformed_payment_policy_maps(raw):
    result = normalize_artifact_teaching(
        ["document"], {"payment_policies": raw})

    assert result["errors"]
    assert "payment_policies" not in result["format_spec"]


@pytest.mark.parametrize("overrides", [
    {"method": "cash"},
    {"currency": "usd"},
    {"currency": "Usd"},
    {"currency": " USD "},
    {"revision": 0},
    {"revision": -2},
    {"revision": True},
    {"revision": ""},
    {"revision": "junk"},
    {"revision": "1.5"},
    {"revision": "1_0"},
    {"unexpected": "value"},
    {"allowed_categories": []},
    {"allowed_categories": [""]},
    {"max_total": -1},
    {"fee_rate": 1.5},
])
def test_normalize_rejects_invalid_policy_fields_atomically(overrides):
    policies = {"card": {**_policy("card"), **overrides}}
    result = normalize_artifact_teaching(
        ["document"], {"payment_policies": policies})

    assert result["errors"]
    assert "payment_policies" not in result["format_spec"]


def test_malformed_policy_rejects_whole_payment_policies_map():
    policies = {
        "card": _policy("card"),
        "cash": _policy("cash", currency="usd"),
    }
    result = normalize_artifact_teaching(
        ["document"], {"payment_policies": policies})

    assert result["errors"]
    assert "payment_policies" not in result["format_spec"]


def test_payment_policies_validation_requires_missing_fields():
    incomplete = _policy("card")
    incomplete.pop("max_total")
    result = normalize_artifact_teaching(
        ["document"], {"payment_policies": {"card": incomplete}})

    assert result["errors"]
    assert "payment_policies" not in result["format_spec"]


def test_payment_policies_are_document_only_opt_in():
    result = normalize_artifact_teaching(
        ["email"], {"payment_policies": {"card": _policy("card")}})

    assert "payment_policies" not in result["format_spec"]
    assert "payment_policies" in result["unsupported"]


def test_format_spec_summary_renders_payment_policies_readably():
    summary = format_spec_summary({
        "font_name": "Arial",
        "payment_policies": {
            "card": _policy("card"),
            "cash": _policy(
                "cash", id="standard-cash", allowed_categories=["cash"],
                fee_from=50),
        },
    })

    assert "payment_policies=" in summary
    assert "card: id=standard-card" in summary
    assert "cash: id=standard-cash" in summary
    assert "currency=USD" in summary
    assert "allowed_categories=[card]" in summary
    assert "fee_above=100" in summary
    assert "fee_from=50" in summary
    assert "{'" not in summary


def test_resolve_preserves_saved_scoped_payment_policy_map_as_unit(db_session):
    agent = _agent(db_session)
    policies = {
        "card": _policy("card"),
        "cash": _policy(
            "cash", id="standard-cash", allowed_categories=["cash"],
            fee_from=50),
    }
    taught = _payment_lesson(
        db_session, agent, "Use these store payment policies.", policies,
        context={"business_category": "pricing", "location": "Store A"},
    )
    assert taught.get("status") not in ("error", "refused"), taught

    resolved = resolve_artifact_teaching(
        db_session, agent.id, "document",
        task_context={"business_category": "pricing", "location": "Store A"},
        workspace_id=agent.workspace_id,
    )
    assert resolved["status"] == "applicable"
    assert resolved["spec"]["payment_policies"] == policies
    assert resolved["unsupported"] == []
    assert resolved["errors"] == []

    outside = resolve_artifact_teaching(
        db_session, agent.id, "document",
        task_context={"business_category": "pricing", "location": "Store B"},
        workspace_id=agent.workspace_id,
    )
    assert outside["status"] == "not_applicable"
    assert outside["spec"] == {}


def test_scoped_payment_policy_map_replaces_general_map_as_unit(db_session):
    agent = _agent(db_session)
    general = {
        "card": _policy("card"),
        "cash": _policy(
            "cash", id="standard-cash", allowed_categories=["cash"],
            fee_from=50),
    }
    scoped = {
        "card": _policy(
            "card", id="store-card", allowed_categories=["card"],
            fee_above=25, fee_rate=0.02),
    }
    _payment_lesson(db_session, agent, "Use general payment policies.",
                    general)
    _payment_lesson(
        db_session, agent, "Use Store B payment policies.", scoped,
        context={"business_category": "pricing", "location": "Store B"},
    )

    inside = resolve_artifact_teaching(
        db_session, agent.id, "document",
        task_context={"business_category": "pricing", "location": "Store B"},
        workspace_id=agent.workspace_id,
    )
    assert inside["status"] == "applicable"
    assert inside["spec"]["payment_policies"] == scoped

    outside = resolve_artifact_teaching(
        db_session, agent.id, "document",
        task_context={"business_category": "pricing", "location": "Store A"},
        workspace_id=agent.workspace_id,
    )
    assert outside["status"] == "applicable"
    assert outside["spec"]["payment_policies"] == general


def test_conflicting_equally_applicable_payment_policies_do_not_override(
    db_session,
):
    agent = _agent(db_session)
    _payment_lesson(
        db_session, agent, "Use the 3 percent card fee.",
        {"card": _policy("card", fee_rate=0.03)},
    )
    _payment_lesson(
        db_session, agent, "Use the 4 percent card fee.",
        {"card": _policy("card", id="alternate-card", fee_rate=0.04)},
    )

    resolved = resolve_artifact_teaching(
        db_session, agent.id, "document",
        task_context={"business_category": "pricing"},
        workspace_id=agent.workspace_id,
    )
    assert resolved["status"] == "conflict"
    assert "payment_policies" not in resolved["spec"]
    assert any(
        conflict.get("conflicts")
        and conflict["conflicts"][0]["key"] == "payment_policies"
        for conflict in resolved["conflicts"]
    )
    assert "conflict" in resolved["explanation"].lower()
