from decimal import Decimal

import pytest

from core import reviewed_service_price as service
from core.student_learning_service import MAX_LOG_ENTRIES
from core.employee_work_requests import QuoteLine


def _quote_line(**changes):
    values = {
        "item_id": "SKU-1",
        "quantity": Decimal("2"),
        "unit": "hour",
        "price_basis": "rate",
        "pack_size": 1,
        "currency": "CAD",
    }
    values.update(changes)
    return QuoteLine(**values)


def _lesson():
    learning = {
        "candidate_id": "candidate-1",
        "revision": 4,
        "digest": "sha256:digest",
        "thread_id": "thread-1",
        "source_kind": "email",
        "source_scope": "email_canvas_workspace",
        "source_owner_id": "owner-1",
        "source_revision": 2,
        "agent_id": "agent-1",
        "workspace_id": "workspace-1",
        "tenant_id": "tenant-1",
        "applies_to": ["price_lookup"],
        "context": {"qualification": "SKU-1", "region": "EU"},
        "format_spec": {},
        "conditions": {},
        "decision_options": [],
        "method": {},
        "method_status": "reviewed",
        "references": [],
        "dependencies": [],
        "reviewed_by": "reviewer@example.com",
        "promoted_at": "2026-01-02T03:04:05Z",
        "commercial_terms": {
            "service_unit_price": {
                "value": "85.00",
                "currency": "CAD",
                "unit": "hour",
            },
        },
        "email_source_binding": {
            "source_revision": "source-revision-2",
            "citations": [{
                "message_id": "message-1",
                "revision": "message-revision-2",
                "excerpt": "The approved hourly service rate is CAD 85.00.",
            }],
        },
        "screened_email_statement": {
            "message_id": "message-1",
            "revision": 2,
            "authored_sha256": "abc",
        },
    }
    return {
        "id": "lesson-1",
        "agent_id": "agent-1",
        "workspace_id": "workspace-1",
        "context": dict(learning["context"]),
        "details": {"conversation_learning": learning},
    }


def _install(monkeypatch, lessons):
    calls = {}

    def get_lessons(db, agent_id, **kwargs):
        calls["get"] = (db, agent_id, kwargs)
        return lessons

    monkeypatch.setattr(service, "get_agent_lessons", get_lessons)
    return calls


def _resolve(**overrides):
    arguments = {
        "agent_id": "agent-1",
        "workspace_id": "workspace-1",
        "tenant_id": "tenant-1",
        "task_context": {"qualification": "SKU-1", "region": "EU"},
        "quote_line": _quote_line().manual_line(),
        "now": "2026-06-01T00:00:00Z",
    }
    arguments.update(overrides)
    return service.resolve_reviewed_service_price("db", **arguments)


def test_resolves_reviewed_email_price_with_provenance(monkeypatch):
    lesson = _lesson()
    calls = _install(monkeypatch, [lesson])
    result = _resolve()
    learning = lesson["details"]["conversation_learning"]
    assert calls["get"] == (
        "db",
        "agent-1",
        {"limit": MAX_LOG_ENTRIES, "include_workspace": False, "include_context_bound": True},
    )
    assert result == {
        "line_item": {
            "item_id": "SKU-1",
            "quantity": "2",
            "unit": "hour",
            "price_basis": "rate",
            "pack_size": 1,
            "currency": "CAD",
            "unit_price": "85.00",
        },
        "receipt": {
            "lesson_id": "lesson-1",
            "candidate_id": "candidate-1",
            "digest": "sha256:digest",
            "revision": 4,
            "reviewed_by": "reviewer@example.com",
            "promoted_at": "2026-01-02T03:04:05Z",
            "email_source_binding": learning["email_source_binding"],
            "commercial_terms": learning["commercial_terms"],
        },
    }


def _terms(**changes):
    def mutate(lesson):
        lesson["details"]["conversation_learning"]["commercial_terms"]["service_unit_price"].update(changes)
    return mutate


def _entry_aliases(lesson):
    learning = lesson["details"]["conversation_learning"]
    for key in ("digest", "revision", "reviewed_by", "promoted_at"):
        lesson[key] = learning.pop(key)
    lesson["promoted"] = True


def _promotion_state_alias(lesson):
    learning = lesson["details"]["conversation_learning"]
    learning.pop("source_kind")
    learning["promotion_state"] = "promoted"


def _owner_alias(lesson):
    learning = lesson["details"]["conversation_learning"]
    learning["owner_id"] = learning.pop("source_owner_id")


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(_promotion_state_alias, id="promotion-state-alias"),
        pytest.param(_entry_aliases, id="entry-level-aliases"),
        pytest.param(_owner_alias, id="owner-alias"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(source_kind="teacher"), id="not-email"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(source_scope="workspace"), id="wrong-source-scope"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].pop("reviewed_by"), id="missing-reviewed-by"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].pop("promoted_at"), id="missing-promoted-at"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].pop("digest"), id="missing-digest"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(revision="4"), id="non-integer-revision"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(agent_id="other"), id="wrong-agent"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(tenant_id="other"), id="wrong-tenant"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(workspace_id="other"), id="wrong-workspace"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(context={"qualification": ("SKU-1",), "region": "EU"}), id="tuple-qualification"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(context={"qualification_id": "SKU-1", "region": "EU"}), id="non-qualification-context-key"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(context={"qualification": "SKU-2", "region": "EU"}), id="wrong-item-qualification"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(context={"qualification": "SKU-1", "region": "US"}), id="task-context-conflict"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(context={"qualification": "SKU-1", "region": "EU", "effective_from": "2027-01-01T00:00:00Z"}), id="not-yet-effective"),
        pytest.param(_terms(unit="day"), id="wrong-unit"),
        pytest.param(_terms(currency="EUR"), id="wrong-currency"),
        pytest.param(_terms(value="0.00"), id="zero-rate"),
        pytest.param(_terms(value="-85.00"), id="negative-rate"),
        pytest.param(_terms(value="NaN"), id="nan-rate"),
        pytest.param(_terms(value="Infinity"), id="infinite-rate"),
        pytest.param(_terms(value="not-a-number"), id="non-numeric-rate"),
        pytest.param(_terms(value=85), id="non-string-rate"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"]["commercial_terms"].pop("service_unit_price"), id="missing-service-unit-price"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(commercial_terms={"rate": "85.00", "rate_basis": "rate", "unit": "hour", "currency": "CAD"}), id="flat-terms-not-reviewed-shape"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].pop("email_source_binding"), id="missing-binding"),
        pytest.param(lambda lesson: lesson["details"]["conversation_learning"].update(email_source_binding={}), id="empty-binding"),
        pytest.param(
            lambda lesson: lesson["details"]["conversation_learning"][
                "email_source_binding"].pop("source_revision"),
            id="binding-without-source-revision",
        ),
        pytest.param(
            lambda lesson: lesson["details"]["conversation_learning"][
                "email_source_binding"].update(citations=[]),
            id="binding-without-citations",
        ),
    ],
)
def test_rejects_non_matching_or_invented_shapes(monkeypatch, mutate):
    lesson = _lesson()
    mutate(lesson)
    _install(monkeypatch, [lesson])
    assert _resolve() is None


def test_invalid_manual_quote_lines_do_not_lookup(monkeypatch):
    calls = _install(monkeypatch, [])
    for quote_line in (None, {}, {"item_id": "SKU-1"}, "not-a-line"):
        assert _resolve(quote_line=quote_line) is None
    assert "get" not in calls
    for quote_line in (
        _quote_line(price_basis="per_hour").manual_line(),
        _quote_line(item_id="SKU-2").manual_line(),
    ):
        assert _resolve(quote_line=quote_line) is None
    assert "get" not in calls


@pytest.mark.parametrize(
    "quote_line",
    [
        pytest.param(lambda: _quote_line(unit="day").manual_line(), id="quote-unit"),
        pytest.param(lambda: _quote_line(currency="USD").manual_line(), id="quote-currency"),
    ],
)
def test_requires_quote_line_unit_and_currency_to_match_lesson(monkeypatch, quote_line):
    _install(monkeypatch, [_lesson()])
    assert _resolve(quote_line=quote_line()) is None


def test_task_context_must_have_exact_qualification(monkeypatch):
    calls = _install(monkeypatch, [_lesson()])
    assert _resolve(task_context={"qualification_id": "SKU-1", "region": "EU"}) is None
    assert "get" not in calls


def test_returns_none_for_multiple_valid_prices(monkeypatch):
    older = _lesson()
    newer = _lesson()
    newer["id"] = "lesson-2"
    learning = newer["details"]["conversation_learning"]
    learning["revision"] = 5
    learning["digest"] = "sha256:newer"
    learning["promoted_at"] = "2026-02-01T00:00:00Z"
    learning["commercial_terms"]["service_unit_price"]["value"] = "95.00"
    _install(monkeypatch, [older, newer])
    assert _resolve() is None


def test_skips_rejected_lessons(monkeypatch):
    rejected = _lesson()
    rejected["details"]["conversation_learning"]["source_kind"] = "teacher"
    accepted = _lesson()
    accepted["id"] = "lesson-2"
    _install(monkeypatch, [rejected, accepted])
    result = _resolve()
    assert result is not None and result["receipt"]["lesson_id"] == "lesson-2"


@pytest.mark.parametrize(("start", "end", "now", "eligible"), [
    ("2025-01-01T00:00:00Z", "2025-01-02T00:00:00Z",
     "2025-01-01T02:00:00+02:00", True),
    ("2025-01-01T00:00:00-05:00", "2025-01-02T00:00:00Z",
     "2025-01-01T03:00:00Z", False),
    ("2025-01-01", "2025-01-02", "2025-01-01T19:00:00-05:00", False),
    ("2025-01-01", "2025-01-02", "2025-01-01T23:59:59Z", True),
    ("2025-01-03", "2025-01-02", "2025-01-02T00:00:00Z", False),
    ("invalid", None, "2025-01-01T00:00:00Z", False),
])
def test_reviewed_price_window_uses_utc_instants(
        monkeypatch, start, end, now, eligible):
    lesson = _lesson()
    lesson["details"]["conversation_learning"]["context"].update(
        effective_from=start, effective_to=end)
    _install(monkeypatch, [lesson])
    assert (_resolve(now=now) is not None) is eligible


def test_older_applicable_price_survives_unrelated_new_lessons(monkeypatch):
    from core.student_learning_service import WORK_TIME_LESSON_LIMIT

    unrelated = [_lesson() for _ in range(WORK_TIME_LESSON_LIMIT + 1)]
    for lesson in unrelated:
        lesson["details"]["conversation_learning"]["context"]["qualification"] = "other"
    retained = [*unrelated, _lesson()]

    def recent_lessons(_db, _agent_id, *, limit=WORK_TIME_LESSON_LIMIT, **_kwargs):
        return retained[:limit]

    monkeypatch.setattr(service, "get_agent_lessons", recent_lessons)
    assert _resolve() is not None
    conflict = _lesson()
    conflict["id"] = "lesson-conflict"
    conflict["details"]["conversation_learning"]["commercial_terms"][
        "service_unit_price"]["value"] = "100.00"
    retained.append(conflict)
    assert _resolve() is None
