# -*- coding: utf-8 -*-
"""Read-only recall of ordinary human-taught global lessons from chat."""
import copy
from types import SimpleNamespace

import pytest

from core import chat_lesson_lookup as lookup


class _Predicate:
    def __init__(self, column, expected):
        self.column = column
        self.expected = expected

    def matches(self, row):
        return getattr(row, self.column, None) == self.expected


class _Column:
    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return _Predicate(self.name, other)

    def asc(self):
        return (self.name, False)


class _FakeAgentRegistry:
    id = _Column("id")
    name = _Column("name")
    tenant_id = _Column("tenant_id")
    workspace_id = _Column("workspace_id")


class _FakeAgent:
    def __init__(self, id, name, tenant_id="t1", workspace_id="w1"):
        self.id = id
        self.name = name
        self.tenant_id = tenant_id
        self.workspace_id = workspace_id


class _FakeQuery:
    def __init__(self, db):
        self.db = db
        self.preds = []
        self.limit_n = None

    def filter(self, *preds):
        self.preds.extend(p for p in preds if isinstance(p, _Predicate))
        return self

    def order_by(self, *args):
        return self

    def limit(self, n):
        self.limit_n = n
        return self

    def _rows(self):
        rows = [
            agent for agent in self.db.agents
            if all(pred.matches(agent) for pred in self.preds)
        ]
        rows.sort(key=lambda agent: agent.id)
        if self.limit_n is not None:
            rows = rows[: self.limit_n]
        return rows

    def first(self):
        rows = self._rows()
        return rows[0] if rows else None

    def all(self):
        return self._rows()


class _FakeDB:
    def __init__(self, agents):
        self.agents = list(agents)
        self.writes = 0
        self.queries = 0

    def query(self, model):
        self.queries += 1
        return _FakeQuery(self)

    def add(self, *args, **kwargs):  # pragma: no cover - must never be called
        self.writes += 1
        raise AssertionError("lookup must not write")

    def commit(self):  # pragma: no cover - must never be called
        self.writes += 1
        raise AssertionError("lookup must not write")


def _lesson(text, *, id="lesson-1", revision=1, **extra):
    entry = {
        "id": id,
        "source": "teacher",
        "teacher_agent_id": "human_supervisor",
        "scope": "global",
        "topic": "general",
        "lesson": text,
        "revision": revision,
        "learned_at": "2026-01-01T00:00:00+00:00",
    }
    entry.update(extra)
    return entry


LABOUR = "For repair estimates, add 1.5 hours of labour per estimate."
SALES = "Never discount list price without checking with the sales lead."
USER = {"tenant_id": "t1", "workspace_id": "w1"}
NATURAL_SERVICE_DESK_FORMS = (
    "How should we show labour on repair estimates according to the rule "
    "I taught Service Desk?",
    "What is the rule I taught Service Desk about labour on repair "
    "estimates?",
    "Remind me what I taught Service Desk about labour on repair estimates?",
    "Based on what I taught Service Desk how should we show labour on "
    "repair estimates?",
)
NATURAL_YOU_FORMS = (
    "How should we show labour on repair estimates according to the rule "
    "I taught you?",
    "What is the rule I taught you about labour on repair estimates?",
    "Remind me what I taught you about labour on repair estimates?",
    "Based on what I taught you how should we show labour on repair "
    "estimates?",
)


@pytest.fixture
def env(monkeypatch):
    agents = [
        _FakeAgent("svc", "Service Desk"),
        _FakeAgent("sales", "Sales"),
    ]
    store = {
        "svc": [_lesson(LABOUR, id="svc-labour", topic="repair estimates")],
        "sales": [_lesson(SALES, id="sales-list", topic="pricing")],
    }
    db = _FakeDB(agents)
    calls = []

    def load_lessons(_db, agent_id, **kwargs):
        calls.append((agent_id, dict(kwargs)))
        return [copy.deepcopy(entry) for entry in store.get(agent_id, [])]

    monkeypatch.setattr(lookup, "_agent_model", lambda: _FakeAgentRegistry)
    monkeypatch.setattr(lookup, "resolve_execution_scope", lambda user: user)
    monkeypatch.setattr(lookup, "get_agent_lessons", load_lessons)
    return SimpleNamespace(db=db, store=store, calls=calls, agents=db.agents)


class TestExactPrompt:
    def test_exact_service_desk_prompt(self, env):
        message = "what did I teach Service Desk about labour on repair estimates?"
        assert lookup.is_lesson_lookup(message) is True
        result = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert result["metadata"] == {
            "status": "recalled",
            "agent_id": "svc",
            "lesson_id": "svc-labour",
            "revision": "1",
        }
        text = result["message"]
        assert text == (
            f"`{LABOUR}`\n"
            "Service Desk · Revision 1 · Saved lesson only. No action taken."
        )
        assert "approv" not in text.lower()
        assert all(
            kwargs.get("include_workspace") is False
            for _, kwargs in env.calls
        )

    def test_recall_displays_lesson_literally_before_attribution(self, env):
        lesson = (
            "Confirm [the order](https://example.test/order) and "
            "![chart](https://example.test/chart.png) before shipping!"
        )
        env.store["svc"] = [_lesson(lesson, id="literal")]
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about shipping?")
        assert result["metadata"]["status"] == "recalled"
        assert result["message"] == (
            f"`{lesson}`\n"
            "Service Desk · Revision 1 · Saved lesson only. No action taken."
        )
        assert lesson in result["message"]

    def test_you_bound_and_unbound_variants(self, env):
        for message in (
            "what did I teach you about labour on repair estimates?",
            "what have I taught you about labour on repair estimates?",
            "what did I teach the Service Desk about repair estimates?",
        ):
            assert lookup.is_lesson_lookup(message) is True
            bound = lookup.lookup_lesson(
                env.db, user=USER, agent_id="svc", message=message)
            assert bound["metadata"]["status"] == "recalled"
            assert LABOUR in bound["message"]
            unbound = lookup.lookup_lesson(env.db, user=USER, message=message)
            assert unbound["metadata"]["status"] == "recalled"
            assert unbound["metadata"]["agent_id"] == "svc"

    def test_joint_subject_terms_are_allowed(self, env):
        env.store["svc"] = [
            _lesson("Labour and repair estimates need a second review.", id="both")
        ]
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what have I taught you about labour and repair estimates?")
        assert result["metadata"]["status"] == "recalled"
        assert "Labour and repair estimates" in result["message"]

    def test_lookup_is_read_only(self, env):
        before = copy.deepcopy(env.store)
        lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what did I teach you about labour on repair estimates?")
        assert env.store == before
        assert env.db.writes == 0
        assert env.db.queries >= 1


class TestNaturalQuestionForms:
    @pytest.mark.parametrize("message", NATURAL_SERVICE_DESK_FORMS)
    def test_service_desk_forms_recall_exactly(self, env, message):
        assert lookup.is_lesson_lookup(message) is True
        result = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert result["metadata"] == {
            "status": "recalled",
            "agent_id": "svc",
            "lesson_id": "svc-labour",
            "revision": "1",
        }
        assert result["message"] == (
            f"`{LABOUR}`\n"
            "Service Desk · Revision 1 · Saved lesson only. No action taken."
        )
        assert env.db.writes == 0

    @pytest.mark.parametrize("message", NATURAL_YOU_FORMS)
    def test_forms_include_you_bound_and_unbound(self, env, message):
        assert lookup.is_lesson_lookup(message) is True
        bound = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc", message=message)
        assert bound["metadata"]["status"] == "recalled"
        assert bound["metadata"]["agent_id"] == "svc"
        assert LABOUR in bound["message"]
        unbound = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert unbound["metadata"]["status"] == "recalled"
        assert unbound["metadata"]["agent_id"] == "svc"
        assert LABOUR in unbound["message"]

    @pytest.mark.parametrize(
        "message,lesson,lesson_id",
        [
            (
                "How should we show chemical containers according to the "
                "rule I taught Service Desk?",
                "Always label hazardous chemical containers with the batch date.",
                "chem",
            ),
            (
                "What is the rule I taught Service Desk about delivery dates?",
                "Never promise delivery dates before stock is checked.",
                "delivery",
            ),
            (
                "Remind me what I taught you about weather delays?",
                "Weather delays must be reported to dispatch the same day.",
                "weather",
            ),
            (
                "Based on what I taught Service Desk how should we show "
                "fragile items?",
                "Mark fragile items with the red handling label.",
                "fragile",
            ),
        ],
    )
    def test_forms_are_domain_neutral(self, env, message, lesson, lesson_id):
        env.store["svc"] = [_lesson(lesson, id=lesson_id)]
        result = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert result["metadata"]["status"] == "recalled"
        assert result["metadata"]["lesson_id"] == lesson_id
        assert result["message"].startswith(f"`{lesson}`")

    @pytest.mark.parametrize(
        "message",
        [
            message.replace("Service Desk", "Sales")
            for message in NATURAL_SERVICE_DESK_FORMS
        ],
    )
    def test_named_employee_is_exact_and_does_not_fall_back(
        self, env, message,
    ):
        result = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert result["metadata"]["status"] == "unavailable"
        assert LABOUR not in result["message"]
        assert [agent_id for agent_id, _ in env.calls] == ["sales"]

    def test_bound_you_form_does_not_fall_back_to_peer(self, env):
        env.store["svc"] = []
        env.store["sales"] = [_lesson(LABOUR, id="sales-labour")]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message=(
                "How should we show labour on repair estimates according to "
                "the rule I taught you?"
            ),
        )
        assert result["metadata"]["status"] == "unavailable"
        assert LABOUR not in result["message"]
        assert [agent_id for agent_id, _ in env.calls] == ["svc"]

    @pytest.mark.parametrize("message", NATURAL_SERVICE_DESK_FORMS)
    def test_forms_require_all_subject_terms(self, env, message):
        env.store["svc"] = [
            _lesson("Never discount labour.", id="labour-only")
        ]
        result = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert result["metadata"]["status"] == "unavailable"
        assert "Never discount labour." not in result["message"]

    @pytest.mark.parametrize(
        "message",
        [
            "please remind me what I taught Service Desk about labour on "
            "repair estimates.",
            "PLEASE WHAT IS THE RULE I TAUGHT SERVICE DESK ABOUT LABOUR ON "
            "REPAIR ESTIMATES?",
            "Based on what I taught Service Desk, how should we show labour "
            "on repair estimates?",
        ],
    )
    def test_forms_allow_please_case_and_punctuation(self, env, message):
        result = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert result["metadata"]["status"] == "recalled"
        assert LABOUR in result["message"]

    @pytest.mark.parametrize(
        "message",
        [
            "How should we show labour on repair estimates?",
            "How should we show labour on repair estimates according to the "
            "rule?",
            "What is the rule I taught Service Desk?",
            "Remind me what I taught Service Desk?",
            "What is the rule about labour on repair estimates?",
            "What is the rule I taught Service Desk about everything?",
            "How should we show labour on repair estimates according to the "
            "rule I taught the class?",
            "How should we show labour on repair estimates according to the "
            "rule I taught Service Desk and send the quote?",
            "What is the rule I taught Service Desk about labour and what "
            "about repair estimates?",
            "What is the rule I taught Service Desk about labour and also "
            "what about repair estimates?",
            "Remind me what I taught Service Desk about labour and then how "
            "should we show it?",
            "Remind me what I taught Service Desk about labour then email it?",
            "Remind me what I taught Service Desk about labour and also email "
            "it?",
            "Based on what I taught Service Desk how should we show labour "
            "and create an estimate?",
            "Based on what I taught Service Desk how should we show labour "
            "on repair estimates and what about warranty?",
            "What is the rule I taught Service Desk about labour? Send it",
            "/remind me what I taught Service Desk about labour on repair "
            "estimates",
        ],
    )
    def test_forms_reject_unattributed_action_and_compound(
        self, env, message,
    ):
        before = copy.deepcopy(env.store)
        assert lookup.is_lesson_lookup(message) is False
        assert lookup.lookup_lesson(env.db, user=USER, message=message) is None
        assert env.calls == []
        assert env.store == before


class TestLessonLifecycle:
    def test_edit_shows_new_wording_and_revision(self, env):
        env.store["svc"][0]["lesson"] = (
            "For repair estimates, add 2 hours of labour per estimate.")
        env.store["svc"][0]["revision"] = 2
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "recalled"
        assert result["metadata"]["revision"] == "2"
        assert result["message"] == (
            "`For repair estimates, add 2 hours of labour per estimate.`\n"
            "Service Desk · Revision 2 · Saved lesson only. No action taken."
        )
        assert "1.5 hours" not in result["message"]

    def test_multiline_initial_save_renders_literally(self, env):
        lesson = (
            "First line <script>alert(1)</script>\n"
            "\tSecond line [link](https://example.test/link) and `code`"
        )
        env.store["svc"] = [_lesson(lesson, id="multiline-initial")]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what have I taught you about first line?")
        assert result["metadata"] == {
            "status": "recalled",
            "agent_id": "svc",
            "lesson_id": "multiline-initial",
            "revision": "1",
        }
        assert result["message"] == (
            f"```\n{lesson}\n```\n"
            "Service Desk · Revision 1 · Saved lesson only. No action taken."
        )
        assert "\n\tSecond line" in result["message"]

    def test_multiline_edit_shows_new_wording_and_revision(self, env):
        edited = (
            "For repair estimates,\n"
            "\tadd 2 hours of labour per estimate."
        )
        env.store["svc"][0]["lesson"] = edited
        env.store["svc"][0]["revision"] = 2
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "recalled"
        assert result["metadata"]["revision"] == "2"
        assert result["message"] == (
            f"```\n{edited}\n```\n"
            "Service Desk · Revision 2 · Saved lesson only. No action taken."
        )
        assert "1.5 hours" not in result["message"]

    def test_multiline_lesson_cannot_close_fence_or_inject_markup(self, env):
        lesson = (
            "Line one\n"
            "```\n"
            "<img src=x onerror=alert(1)>\n"
            "\tLine two"
        )
        env.store["svc"] = [_lesson(lesson, id="multiline-fence")]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what have I taught you about line one?")
        assert result["metadata"]["status"] == "recalled"
        assert result["message"] == (
            f"````\n{lesson}\n````\n"
            "Service Desk · Revision 1 · Saved lesson only. No action taken."
        )

    @pytest.mark.parametrize("bad", ["\x00", "\r", "\x1b", "\x7f", "\x08", "\x0b"])
    def test_multiline_lesson_still_rejects_other_control_characters(
        self, env, bad,
    ):
        lesson = f"First line{bad}\n\tSecond line"
        env.store["svc"] = [_lesson(lesson, id="bad-control")]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what have I taught you about first line?")
        assert result["metadata"]["status"] == "unavailable"
        assert "First line" not in result["message"]

    def test_withdrawn_lesson_is_not_recalled(self, env):
        env.store["svc"] = []
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "unavailable"
        assert LABOUR not in result["message"]


class TestConservativeMatching:
    def test_unrelated_subject_does_not_return_lesson(self, env):
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about warranty on used machines?")
        assert result["metadata"]["status"] == "unavailable"
        assert LABOUR not in result["message"]

    def test_partial_overlap_is_not_enough(self, env):
        env.store["svc"] = [_lesson("Never discount labour.", id="labour-only")]
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "unavailable"
        assert "Never discount labour." not in result["message"]

    @pytest.mark.parametrize(
        "message,lesson,lesson_id",
        [
            (
                "what did I teach Service Desk about chemical containers?",
                "Always label hazardous chemical containers with the batch date.",
                "chem",
            ),
            (
                "what have I taught you about delivery dates?",
                "Never promise delivery dates before stock is checked.",
                "delivery",
            ),
        ],
    )
    def test_domain_independence(self, env, message, lesson, lesson_id):
        env.store["svc"] = [_lesson(lesson, id=lesson_id)]
        result = lookup.lookup_lesson(env.db, user=USER, message=message)
        assert result["metadata"]["status"] == "recalled"
        assert lesson in result["message"]
        assert result["metadata"]["lesson_id"] == lesson_id

    @pytest.mark.parametrize(
        "message",
        [
            "what did I teach you?",
            "what have I taught Service Desk?",
            "what did I teach you about the?",
            "what did I teach you about things?",
            "what did I teach you about everything?",
            "what is the weather?",
            "what did I teach you about labour and send the quote?",
            "what did I teach you about labour? then email it",
            "what did I teach you about labour and what about repair estimates?",
            "/teach always add labour",
            "what did I teach the class about labour?",
        ],
    )
    def test_explicit_subject_and_compound_guards(self, env, message):
        before = copy.deepcopy(env.store)
        assert lookup.is_lesson_lookup(message) is False
        assert lookup.lookup_lesson(env.db, user=USER, message=message) is None
        assert env.calls == []
        assert env.store == before


class TestIsolation:
    def test_exact_tenant_and_workspace_scope(self, env, monkeypatch):
        env.agents.append(_FakeAgent("svc-other-ws", "Service Desk", "t1", "w2"))
        env.agents.append(_FakeAgent("svc-other-tenant", "Service Desk", "t2", "w1"))
        env.store["svc-other-ws"] = [
            _lesson(
                "Other workspace labour rule for repair estimates.",
                id="other-ws")]
        env.store["svc-other-tenant"] = [
            _lesson(
                "Other tenant labour rule for repair estimates.",
                id="other-tenant")]
        env.store["svc"] = []
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "unavailable"
        assert "Other workspace" not in result["message"]
        assert "Other tenant" not in result["message"]

        # A different workspace sees only its own Service Desk lesson.
        result_other = lookup.lookup_lesson(
            env.db, user={"tenant_id": "t1", "workspace_id": "w2"},
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result_other["metadata"]["status"] == "recalled"
        assert result_other["metadata"]["agent_id"] == "svc-other-ws"
        assert (
            "Other workspace labour rule for repair estimates."
            in result_other["message"]
        )
        assert "Other tenant" not in result_other["message"]

    def test_named_employee_does_not_fall_back_to_peer(self, env):
        env.store["svc"] = []
        env.store["sales"] = [_lesson(LABOUR, id="sales-labour")]
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "unavailable"
        assert LABOUR not in result["message"]
        assert [agent_id for agent_id, _ in env.calls] == ["svc"]

    def test_bound_employee_does_not_fall_back_to_peer(self, env):
        env.store["svc"] = []
        env.store["sales"] = [_lesson(LABOUR, id="sales-labour")]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what did I teach you about labour on repair estimates?")
        assert result["metadata"]["status"] == "unavailable"
        assert LABOUR not in result["message"]
        assert [agent_id for agent_id, _ in env.calls] == ["svc"]

    def test_bound_employee_is_not_made_ambiguous_by_peer(self, env):
        env.store["sales"] = [_lesson(LABOUR, id="sales-labour")]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what did I teach you about labour on repair estimates?")
        assert result["metadata"]["status"] == "recalled"
        assert result["metadata"]["agent_id"] == "svc"
        assert LABOUR in result["message"]

    def test_unbound_you_requires_one_unambiguous_agent(self, env):
        env.store["svc"] = []
        env.store["sales"] = [_lesson(LABOUR, id="sales-labour")]
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach you about labour on repair estimates?")
        assert result["metadata"]["status"] == "recalled"
        assert result["metadata"]["agent_id"] == "sales"
        assert LABOUR in result["message"]

        env.store["svc"] = [_lesson(LABOUR, id="svc-labour")]
        both = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach you about labour on repair estimates?")
        assert both["metadata"]["status"] == "ambiguous"
        assert both["metadata"]["agent_id"] is None

    def test_entry_workspace_mismatch_is_excluded(self, env):
        env.store["svc"] = [
            _lesson(LABOUR, id="wrong-ws", workspace_id="w2")]
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "unavailable"

    def test_lesson_filter_excludes_non_ordinary_or_unverified(self, env):
        variants = [
            _lesson(LABOUR, provenance={"kind": "reviewed_formula"}),
            _lesson(LABOUR, scope="goal", goal_id="goal-1"),
            _lesson(LABOUR, conditions={"region": "north"}),
            _lesson(LABOUR, context={"project": "alpha"}),
            _lesson(LABOUR, format_spec={"format": "pdf"}),
            _lesson(LABOUR, applies_to=["invoice"]),
            _lesson(LABOUR, details={"conversation_learning": {"method": {}}}),
            _lesson(LABOUR, decision_options=["yes"]),
            _lesson(LABOUR, teacher_agent_id="meta_agent"),
            _lesson(LABOUR, status="unverified"),
            _lesson(LABOUR, verified=False),
            _lesson(LABOUR, withdrawn=True),
            _lesson(LABOUR, active=False),
            _lesson(LABOUR, workspace_id="other"),
            _lesson(LABOUR, _source_agent_id="sales"),
            {**_lesson(LABOUR), "source": "observation",
             "observation_type": "human_correction"},
        ]
        for entry in variants:
            env.store["svc"] = [entry]
            result = lookup.lookup_lesson(
                env.db, user=USER, agent_id="svc",
                message="what did I teach you about labour on repair estimates?")
            assert result["metadata"]["status"] == "unavailable", entry
            assert LABOUR not in result["message"]


class TestAmbiguityAndBounds:
    def test_duplicate_matching_lessons_are_ambiguous(self, env):
        env.store["svc"] = [
            _lesson(LABOUR, id="a"),
            _lesson(LABOUR, id="b"),
        ]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what did I teach you about labour on repair estimates?")
        assert result["metadata"]["status"] == "ambiguous"
        assert result["metadata"]["agent_id"] == "svc"
        assert LABOUR not in result["message"]

    def test_conflicting_matching_lessons_are_ambiguous(self, env):
        env.store["svc"] = [
            _lesson(LABOUR, id="a"),
            _lesson("For repair estimates, add 2 hours of labour per estimate.",
                    id="b"),
        ]
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "ambiguous"

    def test_duplicate_employee_names_are_ambiguous(self, env):
        env.agents.append(_FakeAgent("svc-2", "Service Desk"))
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "ambiguous"

    def test_bound_and_named_conflict_clarifies(self, env):
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what did I teach Sales about list price?")
        assert result["metadata"]["status"] == "clarification"
        assert SALES not in result["message"]
        assert "bound to Service Desk" in result["message"]
        assert "names Sales" in result["message"]

    def test_too_many_lessons_clarifies(self, env):
        env.store["svc"] = [
            _lesson(f"Unrelated note number {i}.", id=f"n{i}")
            for i in range(lookup._MAX_LESSONS)
        ] + [_lesson(LABOUR, id="match")]
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what did I teach you about labour on repair estimates?")
        assert result["metadata"]["status"] == "clarification"
        assert LABOUR not in result["message"]

    def test_too_many_employees_clarifies(self, env):
        env.agents.extend(
            _FakeAgent(f"emp-{i:02d}", f"Employee {i}")
            for i in range(lookup._MAX_EMPLOYEES + 1)
        )
        result = lookup.lookup_lesson(
            env.db, user=USER,
            message="what did I teach Service Desk about labour on repair estimates?")
        assert result["metadata"]["status"] == "clarification"
        assert env.calls == []

    def test_unverified_scope_is_unavailable_and_never_reads(self, env, monkeypatch):
        monkeypatch.setattr(lookup, "resolve_execution_scope", lambda user: {})
        result = lookup.lookup_lesson(
            env.db, user=USER, agent_id="svc",
            message="what did I teach you about labour on repair estimates?")
        assert result["metadata"]["status"] == "unavailable"
        assert env.calls == []
