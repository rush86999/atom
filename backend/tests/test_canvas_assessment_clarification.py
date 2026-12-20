"""Durable assessment clarification: persist, answer, resume, survive restart."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from core.database import Base
from core.models import Canvas


@pytest.fixture()
def store(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'atom.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    setup = Session()
    canvas = Canvas(
        id="canvas_clarify_1", tenant_id="default", workspace_id="ws-1",
        created_by="user-1", name="Clarify", canvas_type="sheet",
        content={}, status="active",
    )
    setup.add(canvas)
    setup.commit()
    yield Session, canvas
    setup.close()
    engine.dispose()


@pytest.fixture()
def user():
    return SimpleNamespace(
        id="user-1", workspace_id="ws-1", tenant_id="default",
        role="workspace_admin",
    )


def _manifest():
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
        "teaching_binding": {"agent_id": "agent-1", "scope_id": "task-1"},
        "decision_options": ["APPROVE", "REVIEW", "DENY"],
        "task_policy": (
            "Approve Amount >= 100 when Status is Open. Review 50-99. "
            "Deny below 50 or Closed."
        ),
        "outputs": ["xlsx"],
        "required_approvals": [],
    }


def _prepare(db, canvas, user):
    from core.canvas_capability_service import bind_dataset, set_manifest

    set_manifest(db, canvas, user, _manifest())
    bind_dataset(
        db, canvas, user,
        ["Ref", "Amount", "Status", "Note"],
        [
            ["R-1", 120, "Open", "alpha"],
            ["R-2", 75, "Open", "beta"],
            ["R-3", 20, "Closed", "gamma"],
            ["R-4", 95, "Open", "delta"],
        ],
        source={"file_name": "clarify.csv", "sha256": "fixture-sha"},
    )


_FAKE = {"unresolved": {}, "revision": None, "messages": None}


def _fake_review(monkeypatch):
    from core import review_result

    async def fake_generate(llm, **kwargs):
        _FAKE["messages"] = list(kwargs.get("messages") or [])
        rev = _FAKE["revision"]
        assessments = []
        for subject, decision, row in (
            ("R-1", "APPROVE", 2), ("R-2", "REVIEW", 3),
            ("R-3", "DENY", 4), ("R-4", "REVIEW", 5),
        ):
            assessments.append({
                "subject_id": subject,
                "decision": decision,
                "basis": ["fixture"],
                "evidence_ids": [f"ev:{subject}:{row}"],
                "policy_ids": [f"policy:{rev}"],
                "unresolved_requirements": list(
                    _FAKE["unresolved"].get(subject, [])),
            })
        return "```review_result\n" + json.dumps(
            {"assessments": assessments}) + "\n```"

    monkeypatch.setenv("ATOM_REVIEW_MODEL", "deepseek-flash")
    monkeypatch.setattr(review_result, "generate_structured_review", fake_generate)
    review_result.LAST_STRUCTURED_REVIEW.update(
        ok=True, dispatched=True, failure_kind=None, failure_stage=None,
        served_provider="ollama", served_model="llama3.1:8b")


def _assess(db, canvas, user, ask="all rows"):
    from core.canvas_capability_service import (
        assess_operation, get_manifest, policy_revision,
    )

    _FAKE["revision"] = policy_revision(get_manifest(canvas))
    return asyncio.run(assess_operation(
        db, canvas, user, ask, llm_service=object()))


def test_assessment_persists_the_clarification_obligation(
        store, user, monkeypatch):
    from core.canvas_capability_service import assessment_clarification

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount for R-4."]}
        result = _assess(db, canvas, user, ask="Assess every row.")

        clarification = result["clarification"]
        assert clarification["state"] == "open"
        assert clarification["open_count"] == 1
        requirement = clarification["requirements"][0]
        assert requirement["subject"] == "R-4"
        assert requirement["requirement"] == "Confirm the amount for R-4."
        assert clarification["request"]["ask"] == "Assess every row."
        assert clarification["request"]["execution_id"] == result["execution_id"]
        assert clarification["source_revision"]
        assert clarification["policy_revision"]
        assert assessment_clarification(canvas)["state"] == "open"
    finally:
        db.close()


def test_clarification_survives_a_restart(store, user, monkeypatch):
    from core.canvas_capability_service import assessment_clarification

    Session, _ = store
    first = Session()
    try:
        canvas = first.query(Canvas).first()
        _prepare(first, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        result = _assess(first, canvas, user)
        execution_id = result["execution_id"]
    finally:
        first.close()

    second = Session()
    try:
        canvas = second.query(Canvas).first()
        clarification = assessment_clarification(canvas)
        assert clarification["state"] == "open"
        assert clarification["execution_id"] == execution_id
        assert clarification["requirements"][0]["subject"] == "R-4"
    finally:
        second.close()


def test_partial_answer_stays_open_and_clears_approval(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        answer_assessment_clarification, approve_assessment,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {
            "R-2": ["Confirm the band."], "R-4": ["Confirm the amount."]}
        result = _assess(db, canvas, user)
        approve_assessment(db, canvas, user, result["execution_id"])

        answered = answer_assessment_clarification(
            db, canvas, user, result["execution_id"],
            [{"subject": "R-4", "answer": "95.00"}],
        )
        assert answered["ready_to_resume"] is False
        assert answered["clarification"]["open_count"] == 1
        assert answered["clarification"]["requirements"][0]["answer"] is None
        assert answered["clarification"]["requirements"][1]["answer"] == "95.00"
        # New inputs invalidate the earlier approval.
        assert answered["clarification"]["state"] == "open"
    finally:
        db.close()


def test_full_answer_resumes_the_same_work(store, user, monkeypatch):
    from core.canvas_capability_service import (
        answer_assessment_clarification, assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        first = _assess(db, canvas, user, ask="Assess every row.")

        answered = answer_assessment_clarification(
            db, canvas, user, first["execution_id"],
            [{"subject": "R-4", "answer": "95.00"}],
        )
        assert answered["ready_to_resume"] is True
        assert answered["clarification"]["state"] == "answered"

        # Resume re-dispatches the same canvas/policy (model mocked).
        _FAKE["unresolved"] = {}
        resumed = _assess(db, canvas, user, ask="Reassess with the answers.")
        assert resumed["execution_id"] != first["execution_id"]
        assert resumed["certified"] is True
        assert assessment_clarification(canvas)["state"] == "none"
    finally:
        db.close()


def test_answer_for_an_unknown_subject_is_refused(store, user, monkeypatch):
    from core.canvas_capability_service import (
        CapabilityError, answer_assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        result = _assess(db, canvas, user)
        with pytest.raises(CapabilityError) as exc:
            answer_assessment_clarification(
                db, canvas, user, result["execution_id"],
                [{"subject": "R-1", "answer": "120"}],
            )
        assert exc.value.code == "unknown_subject"
    finally:
        db.close()


def test_answer_after_reassessment_is_stale(store, user, monkeypatch):
    from core.canvas_capability_service import (
        CapabilityError, answer_assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        first = _assess(db, canvas, user)
        _fake_review(monkeypatch)
        second = _assess(db, canvas, user)

        with pytest.raises(CapabilityError) as exc:
            answer_assessment_clarification(
                db, canvas, user, first["execution_id"],
                [{"subject": "R-4", "answer": "95"}],
            )
        assert exc.value.code == "stale_assessment"
        assert exc.value.extra["current_execution_id"] == second["execution_id"]
    finally:
        db.close()


def test_two_requirements_on_one_subject_require_requirement_ids(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        CapabilityError, answer_assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {
            "R-4": ["Confirm the amount.", "Confirm the delivery term."]}
        result = _assess(db, canvas, user)
        requirements = [
            item for item in result["clarification"]["requirements"]
            if item["subject"] == "R-4"]
        assert len(requirements) == 2
        amount_id = next(
            item["requirement_id"] for item in requirements
            if item["requirement"] == "Confirm the amount.")
        term_id = next(
            item["requirement_id"] for item in requirements
            if item["requirement"] == "Confirm the delivery term.")
        assert amount_id != term_id

        # A subject-only answer is ambiguous and refused.
        with pytest.raises(CapabilityError) as exc:
            answer_assessment_clarification(
                db, canvas, user, result["execution_id"],
                [{"subject": "R-4", "answer": "95.00"}],
            )
        assert exc.value.code == "ambiguous_requirement"
        assert set(exc.value.extra["requirement_ids"]) == {amount_id, term_id}

        # Identifying the obligation lands on the right one.
        answered = answer_assessment_clarification(
            db, canvas, user, result["execution_id"],
            [{"requirement_id": amount_id, "answer": "95.00"}],
        )
        by_id = {item["requirement_id"]: item
                 for item in answered["clarification"]["requirements"]}
        assert by_id[amount_id]["answer"] == "95.00"
        assert by_id[term_id]["answer"] is None
        assert answered["clarification"]["open_count"] == 1
    finally:
        db.close()


def test_reordered_answers_and_conflicting_replay(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        CapabilityError, answer_assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {
            "R-4": ["Confirm the amount.", "Confirm the delivery term."]}
        result = _assess(db, canvas, user)
        requirements = result["clarification"]["requirements"]
        amount_id = next(
            item["requirement_id"] for item in requirements
            if item["requirement"] == "Confirm the amount.")
        term_id = next(
            item["requirement_id"] for item in requirements
            if item["requirement"] == "Confirm the delivery term.")

        # Reversed order must still bind to the right obligation.
        answered = answer_assessment_clarification(
            db, canvas, user, result["execution_id"],
            [
                {"requirement_id": term_id, "answer": "NET-30"},
                {"requirement_id": amount_id, "answer": "95.00"},
            ],
        )
        by_id = {item["requirement_id"]: item
                 for item in answered["clarification"]["requirements"]}
        assert by_id[amount_id]["answer"] == "95.00"
        assert by_id[term_id]["answer"] == "NET-30"
        assert answered["ready_to_resume"] is True

        # Conflicting answers for one obligation in a single payload refuse.
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        second = _assess(db, canvas, user)
        rid = second["clarification"]["requirements"][0]["requirement_id"]
        with pytest.raises(CapabilityError) as exc:
            answer_assessment_clarification(
                db, canvas, user, second["execution_id"],
                [
                    {"requirement_id": rid, "answer": "95.00"},
                    {"requirement_id": rid, "answer": "120.00"},
                ],
            )
        assert exc.value.code == "conflicting_answer"
    finally:
        db.close()


def test_changed_policy_preserves_the_answer_as_history(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        answer_assessment_clarification, set_manifest,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        result = _assess(db, canvas, user)
        rid = result["clarification"]["requirements"][0]["requirement_id"]

        changed = _manifest()
        changed["task_policy"] = "Approve everything. Deny nothing."
        set_manifest(db, canvas, user, changed)

        answered = answer_assessment_clarification(
            db, canvas, user, result["execution_id"],
            [{"requirement_id": rid, "answer": "95.00"}],
        )
        assert answered["success"] is False
        assert answered["state"] == "reassessment_required"
        assert answered["outcome"] == "refuse"
        assert answered["ready_to_resume"] is False
        assert "policy_revision_changed" in answered["stale"]
        assert answered["clarification"]["state"] == "open"
        assert answered["clarification"]["open_count"] == 1
        assert answered["clarification"]["requirements"][0]["answer"] is None
        history = answered["clarification"]["historical_answers"]
        assert history and history[0]["requirement_id"] == rid
        assert history[0]["answer"] == "95.00"
        assert history[0]["reason"] == "revisions_changed"
    finally:
        db.close()


def test_changed_source_preserves_the_answer_as_history(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        answer_assessment_clarification, bind_dataset,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        result = _assess(db, canvas, user)
        rid = result["clarification"]["requirements"][0]["requirement_id"]

        bind_dataset(
            db, canvas, user,
            ["Ref", "Amount", "Status", "Note"],
            [["R-1", 121, "Open", "alpha"]],
            source={"file_name": "clarify.csv", "sha256": "new-source-sha"},
        )
        answered = answer_assessment_clarification(
            db, canvas, user, result["execution_id"],
            [{"requirement_id": rid, "answer": "95.00"}],
        )
        assert answered["state"] == "reassessment_required"
        assert "source_revision_changed" in answered["stale"]
        assert answered["clarification"]["open_count"] == 1
    finally:
        db.close()


def test_multiple_requirements_on_one_subject_need_requirement_ids(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        CapabilityError, answer_assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {
            "R-4": ["Confirm the amount.", "Confirm the currency."]}
        result = _assess(db, canvas, user)
        requirements = result["clarification"]["requirements"]
        assert len(requirements) == 2
        assert len({item["requirement_id"] for item in requirements}) == 2
        assert all(item["execution_id"] == result["execution_id"]
                   for item in requirements)

        with pytest.raises(CapabilityError) as exc:
            answer_assessment_clarification(
                db, canvas, user, result["execution_id"],
                [{"subject": "R-4", "answer": "95.00"}])
        assert exc.value.code == "ambiguous_requirement"
        assert len(exc.value.extra["requirement_ids"]) == 2

        answered = answer_assessment_clarification(
            db, canvas, user, result["execution_id"],
            [
                {"requirement_id": requirements[0]["requirement_id"],
                 "answer": "95.00"},
                {"requirement_id": requirements[1]["requirement_id"],
                 "answer": "USD"},
            ])
        assert answered["ready_to_resume"] is True
        assert answered["clarification"]["state"] == "answered"
        assert [item["answer"] for item in
                answered["clarification"]["requirements"]] == ["95.00", "USD"]
    finally:
        db.close()


def test_unknown_requirement_id_is_refused(store, user, monkeypatch):
    from core.canvas_capability_service import (
        CapabilityError, answer_assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        result = _assess(db, canvas, user)
        with pytest.raises(CapabilityError) as exc:
            answer_assessment_clarification(
                db, canvas, user, result["execution_id"],
                [{"requirement_id": "req-does-not-exist", "answer": "95"}])
        assert exc.value.code == "unknown_requirement"
    finally:
        db.close()


def test_conflicting_answers_for_one_requirement_are_refused(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        CapabilityError, answer_assessment_clarification,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        result = _assess(db, canvas, user)
        requirement_id = result["clarification"]["requirements"][0][
            "requirement_id"]
        with pytest.raises(CapabilityError) as exc:
            answer_assessment_clarification(
                db, canvas, user, result["execution_id"],
                [
                    {"requirement_id": requirement_id, "answer": "95"},
                    {"requirement_id": requirement_id, "answer": "96"},
                ])
        assert exc.value.code == "conflicting_answer"
    finally:
        db.close()


def test_changed_revision_preserves_answers_and_requires_reassessment(
        store, user, monkeypatch):
    from core.canvas_capability_service import (
        answer_assessment_clarification, set_manifest,
    )

    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _FAKE["unresolved"] = {"R-4": ["Confirm the amount."]}
        result = _assess(db, canvas, user)
        requirement_id = result["clarification"]["requirements"][0][
            "requirement_id"]

        changed = _manifest()
        changed["task_policy"] = "Deny everything regardless of fields."
        set_manifest(db, canvas, user, changed)

        answer = answer_assessment_clarification(
            db, canvas, user, result["execution_id"],
            [{"requirement_id": requirement_id, "answer": "95.00"}])
        assert answer["success"] is False
        assert answer["state"] == "reassessment_required"
        assert answer["ready_to_resume"] is False
        assert "policy_revision_changed" in answer["stale"]
        assert answer["answers_preserved"][0]["answer"] == "95.00"
        assert answer["clarification"]["open_count"] == 1
        assert answer["clarification"]["historical_answers"][0][
            "answer"] == "95.00"
    finally:
        db.close()


def test_canvas_prompt_requires_specific_gap_clarifications(
        store, user, monkeypatch):
    Session, _ = store
    db = Session()
    try:
        canvas = db.query(Canvas).first()
        _prepare(db, canvas, user)
        _fake_review(monkeypatch)
        _assess(db, canvas, user, ask="Assess every row.")
    finally:
        db.close()

    messages = _FAKE["messages"]
    assert messages and [item["role"] for item in messages] == [
        "system", "user"]
    system = messages[0]["content"]
    assert "CANVAS CLARIFICATION RULE" in system
    assert "missing material field" in system
    assert "conflict" in system
    assert "uncovered policy band" in system
    assert (
        "record the specific evidence or policy clarification needed" in system)
    assert "`unresolved_requirements`" in system
    assert "do not put it only in `basis`" in system
    assert "mandated REVIEW" in system
    assert "external action recommendation" in system
    assert "leave `unresolved_requirements` empty" in system
    assert "In each `unresolved_requirements` entry" in system
    assert "precise missing fact or rule" in system
    assert "briefly explain which policy decision it affects" in system
    assert (
        "plain language a mentor can answer without opening `basis`" in system)
    assert "same field and policy terms as `basis`" in system
    assert (
        "never guess an answer or imply a policy the source does not teach"
        in system)
    assert "Synthetic example:" in system
    assert (
        "`unresolved_requirements`: [\"What is the inspection date, or what "
        "rule applies to blank inspection dates? Without it, the service "
        "record must stay under review.\"]"
        in system)
    assert "`unresolved_requirements`: []." in system
    assert (
        "preserve the exact stated values, comparison operators, and "
        "endpoints; never round or stretch a band to cover a value outside "
        "it" in system)
