# -*- coding: utf-8 -*-
"""The structured turn-decision contract (2026-09-30 consolidation,
directive steps 1-3): ONE decision, MANY actions, composed from the
existing gates. The six incident transitions are the evaluation set —
the decision must represent the user's requested actions correctly
BEFORE any routing migrates onto it (step 4)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TESTING", "1")

from unittest.mock import AsyncMock, patch

import pytest

from core.turn_decision import (
    AUTH_GRANTED,
    AUTH_NEEDS_CONFIRMATION,
    AUTH_NEEDS_GRANT,
    _requested_sources,
    _user_grounded_edit_instruction,
    _source_family_key,
    apply_degraded_continuation_references,
    build_turn_decision,
    deterministic_source_read_ready,
    extract_request_assignments,
    interpretation_deterministic_continuation,
    resolve_request_source_reference,
    turn_evidence_required,
    turn_presentation_only,
)

ASK = ("find the prices of these 8 machines in Consolidated Price List "
       "2019.xlsx: No. 381, U-22, No. 622, TK Manual Flanger, SLE24-16, "
       "TK 1624, TK Multi Wheel Gang Slitter and GSL48-16")
COMPOUND = ("repeat the search and learn to include tennsmith sheet for "
            "roper whitney searches")
CROSS_SOURCE = ("check Chandrakant's email and or description in workbook "
                "to find correct sheet and row from workbook for "
                "confirmation")
EDIT = ("as you found the latest price for the roper 381 roll bender, "
        "update the email price accordingly")
FORMAT = "make it cleaner"

SESSION = {
    "id": "s-dec",
    "_superseded_file_task_context": {
        "original_message": ASK,
        "mention": "consolidated price list 2019.xlsx",
        "resolved_file": {
            "file_name": "Consolidated Price List 2019.xlsx",
            "file_id": "wd-77", "content_hash": "ff2597d2"},
        "confirmed_mention": "consolidated price list 2019.xlsx",
    },
}


@pytest.fixture
def teachable_agent_list_db():
    """A working registry list for the no-agent destination picker."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from core.models import AgentRegistry, Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    db.add_all([
        AgentRegistry(
            id="chat-agent-1", name="Chat Assistant", category="General",
            description="t", module_path="core.generic_agent",
            class_name="GenericAgent", status="intern",
            confidence_score=0.5, configuration={}, capabilities=[],
            workspace_id="default", tenant_id="default",
        ),
        AgentRegistry(
            id="foreign-agent", name="Foreign Assistant", category="General",
            description="t", module_path="core.generic_agent",
            class_name="GenericAgent", status="intern",
            confidence_score=0.5, configuration={}, capabilities=[],
            workspace_id="other-workspace", tenant_id="other-tenant",
        ),
    ])
    db.commit()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _kinds(d):
    return [a["kind"] for a in d["requested_actions"]]


def test_transition_research_plus_learning():
    """The directive's canonical compound turn: research + learning, NO
    edit — one decision, many actions."""
    d = build_turn_decision(COMPOUND, SESSION, session_id="s-dec")
    kinds = _kinds(d)
    assert "research" in kinds and "learning" in kinds, kinds
    assert "canvas_edit" not in kinds, kinds
    research = next(a for a in d["requested_actions"]
                    if a["kind"] == "research")
    assert research["authorization"] == AUTH_GRANTED
    assert research["proposed_revision"]["retains_previous_objective"], (
        "the previous objective must survive until the revision commits")
    learning = next(a for a in d["requested_actions"]
                    if a["kind"] == "learning")
    assert learning["authorization"] == AUTH_NEEDS_CONFIRMATION
    assert learning["lesson"]
    assert learning["destination_candidates"], (
        "no agent attached: destination selection must be offered, not "
        "silently dropped")


def test_transition_cross_source_confirmation():
    """The workbook reference resolves EVEN THOUGH the request also
    needs email — sources are represented, not an exclusion."""
    d = build_turn_decision(CROSS_SOURCE, SESSION, session_id="s-dec")
    assert d["references"]["sources"], d["references"]
    assert "email" in d["references"]["sources"]
    assert d["references"]["file"], (
        "the workbook reference must resolve alongside the email source")
    assert "research" in _kinds(d)


def test_transition_retry_after_failure():
    """A bare retry of a failed edit is a user-grounded edit decision."""
    from unittest.mock import patch

    import integrations.chat_orchestrator as chat_mod

    with patch.object(chat_mod, "_failed_edit_retry_target",
                      return_value={"instruction": EDIT,
                                   "canvas_id": "c-1",
                                   "execution_id": "e-1"}):
        d = build_turn_decision(
            "try again", SESSION, session_id="s-dec",
            context={"canvas_id": "c-1"})
    edit = next(a for a in d["requested_actions"]
                if a["kind"] == "canvas_edit")
    assert edit["authorization"] == AUTH_GRANTED
    assert edit["user_grounded_instruction"] == EDIT


def test_transition_accepted_proposal_edit():
    """An explicit edit instruction is GRANTED on its own evidence; a mere
    nomination is not. (This test previously asserted the verdict was one
    of two values, which cannot fail — the incident replay showed 0 of 11
    explicit edits in the real transcript were grantable.)"""
    d = build_turn_decision(
        EDIT, SESSION, session_id="s-dec", context={"canvas_id": "c-1"})
    edit = next(a for a in d["requested_actions"] if a["kind"] == "canvas_edit")
    assert edit["authorization"] == AUTH_GRANTED, edit
    assert edit["user_grounded_instruction"], (
        "a granted edit must carry the user's own instruction, not a "
        "shape hint: authorization from a hint is the 'research became an "
        "edit' inversion")
    # a bare nomination without an explicit edit request stays ungated
    d2 = build_turn_decision(
        "the draft should mention the tennsmith sheet",
        SESSION, session_id="s-dec", context={"canvas_id": "c-1"})
    edit2 = next((a for a in d2["requested_actions"]
                  if a["kind"] == "canvas_edit"), None)
    if edit2 is not None:
        assert edit2["authorization"] == AUTH_NEEDS_GRANT, edit2


def test_learned_clause_never_grounds_an_edit():
    """"learn to INCLUDE the tennsmith sheet" is a request to remember a
    search rule, not to change a canvas. This is the general form of the
    teaching veto that was hard-coded into the shared edit gate on
    2026-09-30."""
    assert _user_grounded_edit_instruction(
        "repeat the search and learn to include tennsmith sheet for roper "
        "whitney searches") == ""
    assert _user_grounded_edit_instruction(
        "make sure to update the price in the table") == ""
    assert _user_grounded_edit_instruction(
        "rebuild the draft now with all eight machines") != ""
    assert _user_grounded_edit_instruction("tell me if the price changed") == ""


def test_edit_authorization_tighten_draft_direct_imperatives():
    from core.turn_decision import (
        AUTH_GRANTED,
        AUTH_NEEDS_GRANT,
        edit_authorization,
    )

    active_canvas = "canvas-1"

    for message in (
        "tighten the draft",
        "tighten this draft!",
        "tighten my draft.",
        "please tighten the draft",
        "Please tighten this draft.",
        "PLEASE TIGHTEN MY DRAFT!",
    ):
        assert edit_authorization(
            message, canvas_id=active_canvas
        ) == (AUTH_GRANTED, message)

    for message in (
        "do not tighten the draft",
        "don't tighten the draft",
        "won't tighten this draft",
        "how do I tighten the draft?",
        "how to tighten my draft",
        "learn to tighten the draft",
        "tighten it",
        "tighten the",
        '"tighten the draft"',
        "'tighten the draft'",
        "tighten the draft.docx",
        "tighten the draft in notes.docx",
        "tighten the report",
        "tighten the draft now",
    ):
        assert edit_authorization(
            message, canvas_id=active_canvas
        ) == (AUTH_NEEDS_GRANT, "")

    assert edit_authorization("tighten the draft", canvas_id=None) == (
        AUTH_NEEDS_GRANT,
        "",
    )


def test_transition_formatting():
    """Formatting-only: a PRESENTATION action over existing evidence —
    no research, no edit, no learning, and no re-read."""
    d = build_turn_decision(FORMAT, SESSION, session_id="s-dec")
    kinds = _kinds(d)
    assert kinds == ["presentation"], kinds


def test_transition_ambiguous_reference():
    """An unknown generic reference with no resolved identity: the
    decision must not invent a target."""
    d = build_turn_decision(
        "find this in the tracker", {"id": "s-bare"}, session_id="s-bare")
    assert d["references"]["file"] is None
    research = [a for a in d["requested_actions"]
                if a["kind"] == "research"]
    assert not research or research[0]["target"].get("kind") != (
        "spreadsheet"), research


def test_decision_is_pure_and_shadow_shaped():
    SESSION_COPY = dict(SESSION)
    d = build_turn_decision(COMPOUND, SESSION_COPY, session_id="s-dec",
                            routed_lane="read")
    assert d["schema"] == "turn-decision-1"
    assert d["routed_lane"] == "read"
    assert SESSION_COPY == SESSION, "the decision must never mutate state"
    assert d["provenance"]["signals"]


def test_learning_without_agent_resolves_a_destination(
    monkeypatch, teachable_agent_list_db
):
    """Activation behavior (2026-09-30 step 4): a learning request with
    no attached agent was silently dropped — the contract surfaces it as a
    confirm-first picker over the authorized eligible employees, never an
    automatic selection. The kill switch restores the drop."""
    from core.chat_teaching import detect_mid_message_cue, suggest_lesson

    lesson = detect_mid_message_cue(
        "repeat the search and learn to include tennsmith sheet for "
        "roper whitney searches")
    assert lesson

    db = teachable_agent_list_db
    sug = suggest_lesson(db, agent_id=None, lesson=lesson)
    assert sug
    assert sug["status"] == "suggested"
    assert sug["agent"] is None, "no automatic destination selection"
    assert [a["id"] for a in sug["agents"]] == ["chat-agent-1"]

    # Confirm-first: offering the eligible choice writes no lesson.
    from core.models import AgentRegistry

    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == "chat-agent-1").first()
    assert ((agent.configuration or {}).get("learning") or {}).get("log") in (
        None, [])

    monkeypatch.setenv("ATOM_TEACHING_DEFAULT_DESTINATION", "off")
    assert suggest_lesson(db, agent_id=None, lesson=lesson) is None


def test_research_backstop_routes_ask_lane(monkeypatch):
    """Full activation: with ATOM_TURN_DECISION_ROUTING on, a granted
    research action's file reference feeds the ask lane when every
    lexical resolver missed the wording; off (or error) restores the
    resolver-only behavior."""
    import asyncio
    import os as _os

    import integrations.chat_orchestrator as chat_mod

    # a wording the resolvers miss but the decision reads (task state
    # + seek + file reference)
    state = {"id": "s-bs", "_pending_file_task": {
        "original_message": "find prices",
        "mention": "consolidated price list 2019.xlsx",
        "status": "delivered",
        "resolved_file": {
            "file_name": "Consolidated Price List 2019.xlsx"}}}

    async def fail_resolver(message, session, llm_service=None):
        return ""

    monkeypatch.setattr(chat_mod, "_resolve_anaphoric_file_mention",
                        fail_resolver)
    monkeypatch.setenv("ATOM_TURN_DECISION_ROUTING", "1")
    orch = chat_mod.ChatOrchestrator()
    orch.ai_engines = {}

    read = {"ok": True,
            "block": "FRESH READ via decision routing",
            "rendered_answer": "FRESH READ via decision routing",
            "identity": {"file_id": "wd-77", "resource_id": "wd-77",
                         "file_name": "Consolidated Price List 2019.xlsx",
                         "identity_verified": True,
                         "coverage_complete": True},
            "meta": {"completed": True, "identity_verified": True,
                     "coverage_complete": True,
                     "workbook_read": {"coverage": {"complete": True}}},
            "retrieval_complete": True}
    session = dict(state)
    with (patch.object(orch, "_get_or_create_session",
                       return_value=session),
          patch.object(orch, "_resolve_canvas_ctx",
                       new=AsyncMock(return_value=None)),
          patch.object(orch, "_start_chat_execution", return_value="e-bs"),
          patch.object(orch, "_record_chat_step", new=AsyncMock()),
          patch.object(orch, "_emit_agent_status", new=AsyncMock()),
          patch.object(orch, "_finish_chat_execution"),
          patch.object(orch, "_update_session"),
          patch("core.chat_mini_app_authoring.try_handle",
                new=AsyncMock(return_value=None)),
          patch.object(orch, "_try_zoho_crm_write", new=AsyncMock()),
          patch.object(orch, "_route_to_features",
                       new=AsyncMock(return_value={})),
          patch.object(orch, "_get_qwen_response", new=AsyncMock(
              side_effect=AssertionError(
                  "the decision must route the read"))),
          patch.object(orch, "_direct_confirmed_file_read",
                       new=AsyncMock(return_value=read)) as rd):
        res = asyncio.run(orch.process_chat_message(
            "u1", "run the lookup again on that price sheet please",
            "s-bs", context={}))
    assert rd.await_args.args[0]["mention"] == (
        "consolidated price list 2019.xlsx")
    # flag OFF restores resolver-only behavior
    monkeypatch.setenv("ATOM_TURN_DECISION_ROUTING", "0")
    session2 = dict(state)
    with (patch.object(orch, "_get_or_create_session",
                       return_value=session2),
          patch.object(orch, "_resolve_canvas_ctx",
                       new=AsyncMock(return_value=None)),
          patch.object(orch, "_start_chat_execution", return_value="e-bs2"),
          patch.object(orch, "_record_chat_step", new=AsyncMock()),
          patch.object(orch, "_emit_agent_status", new=AsyncMock()),
          patch.object(orch, "_finish_chat_execution"),
          patch.object(orch, "_update_session"),
          patch("core.chat_mini_app_authoring.try_handle",
                new=AsyncMock(return_value=None)),
          patch.object(orch, "_try_canvas_edit", new=AsyncMock()),
          patch.object(orch, "_try_canvas_action", new=AsyncMock()),
          patch.object(orch, "_try_zoho_crm_write", new=AsyncMock()),
          patch.object(orch, "_route_to_features",
                       new=AsyncMock(return_value={})),
          patch.object(orch, "_get_qwen_response", new=AsyncMock(
              return_value={"success": True, "content": "ok",
                           "model": "m", "provider": "p"})),
          patch.object(orch, "_direct_confirmed_file_read",
                       new=AsyncMock(side_effect=AssertionError(
                           "resolvers failed and flag off: no read")))):
        asyncio.run(orch.process_chat_message(
            "u1", "run the lookup again on that price sheet please",
            "s-bs", context={}))


def test_presentation_only_predicate_over_an_attached_canvas():
    """The J6 T2 shape (owner directive 2026-10-15): a read-only
    comparison over the attached canvas is presentation-only — the
    recorded-outcome resolver classifies its DELIVERY as such, without
    blessing any answer wording."""
    d = build_turn_decision(
        "Compare the Unit price and the Subtotal lines on this quotation "
        "and tell me whether they are consistent. Do NOT change anything "
        "on the quote.",
        {"id": "s-dec"}, session_id="s-dec", context={"canvas_id": "c-1"})
    assert turn_presentation_only(d) is True
    assert turn_evidence_required(d) is False


def test_explicit_edit_is_never_presentation_only():
    d = build_turn_decision(
        "On this quotation, update the Valid Until date to 2026-12-31. "
        "Change nothing else.",
        {"id": "s-dec"}, session_id="s-dec", context={"canvas_id": "c-1"})
    assert turn_presentation_only(d) is False


def test_presentation_naming_a_live_source_is_not_presentation_only():
    """The guard's teeth: a presentation whose request names a live
    source ('from our records') carries an evidence requirement — the
    predicate must be False so its delivery is validated by evidence,
    never by the presentation classification."""
    d = {
        "requested_actions": [
            {"kind": "presentation", "field": "tax", "style": "default"}],
        "references": {"sources": [], "file": None},
        "message": "show me the tax number from our records",
    }
    assert turn_evidence_required(d) is True
    assert turn_presentation_only(d) is False


def test_absent_decision_is_never_presentation_only():
    assert turn_presentation_only(None) is False


# ---------------------------------------------------------------------------
# Deterministic source-read admission
# ---------------------------------------------------------------------------

CEDAR_SOURCE_READ = (
    "Search my documents for the Cedar Warehouse receiving policy. What is "
    "the December confirmation phrase? Name the source.")
CEDAR_TEACHING_COMPOUND = (
    "Find the December confirmation phrase in my documents and learn that "
    "receiving policies should always be checked first.")


def test_fresh_explicit_source_read_is_admitted_deterministically():
    """The Cedar lookup is already a complete deterministic contract: one
    seek, one explicit source family, one granted research action."""
    session = {"id": "s-cedar"}
    decision = build_turn_decision(
        CEDAR_SOURCE_READ, session, session_id="s-cedar")
    signals = decision["provenance"]["signals"]
    assert "requested_sources" in signals
    assert "research_source_ask" in signals
    assert _kinds(decision) == ["research"]

    admitted = deterministic_source_read_ready(
        CEDAR_SOURCE_READ, session, decision)
    assert admitted is not None
    assert admitted["reason"] == "explicit_source_read"
    assert admitted["sources"] == [_source_family_key("documents")]
    assert admitted["reference"]["state"] == "admitted_kind_only"
    assert not admitted["reference"]["resolved_file"], (
        "a fresh search must not invent a resolved source")


def test_source_read_record_is_fresh_not_a_continuation():
    """The accepted deterministic record records the skipped model step
    honestly and uses a new-request scope, never 'continue'."""
    session = {
        "id": "s-cedar",
        "_retrieval_source_observations_e1": [{
            "source": "ingested",
            "file_name": "Cedar Warehouse receiving policy.docx",
        }],
    }
    decision = build_turn_decision(
        CEDAR_SOURCE_READ, session, session_id="s-cedar")
    admitted = deterministic_source_read_ready(
        CEDAR_SOURCE_READ, session, decision)
    assert admitted is not None

    record = interpretation_deterministic_continuation(
        CEDAR_SOURCE_READ, "req-cedar", decision,
        admitted["reference"],
        scope_change="replace",
        origin="deterministic:source_read",
        note="deterministic explicit source read",
        model_step_reason="deterministic_source_read_admission")

    assert record["origin"] == "deterministic:source_read"
    assert record["scope_change"] == "replace"
    assert record["scope_change"] != "continue", (
        "a fresh explicit search is not a continuation")
    assert record["model_step"] == {
        "status": "skipped",
        "reason": "deterministic_source_read_admission",
    }
    assert record["sources"] == [_source_family_key("documents")], (
        "the requested source family is recorded; an observed filename is "
        "not invented as this fresh search's antecedent")

    composed = apply_degraded_continuation_references(
        decision, record, session, CEDAR_SOURCE_READ,
        fill_missing_source=True)
    assert composed["references"].get("file") is None, (
        "the degraded source-reference fill must not bind a fresh search "
        "to a previously observed file")


def test_teaching_compound_keeps_interpretation_despite_same_actions():
    """The exact teaching wording has the SAME research action and
    requested_sources/research_source_ask signals as the plain lookup on
    baseline. Action shape therefore cannot be the admission's guard; the
    shared compound veto must reject it."""
    plain = build_turn_decision(
        CEDAR_SOURCE_READ, {"id": "s-cedar"}, session_id="s-cedar")
    compound = build_turn_decision(
        CEDAR_TEACHING_COMPOUND, {"id": "s-cedar"}, session_id="s-cedar")

    assert "research" in _kinds(compound)
    for signal in ("requested_sources", "research_source_ask"):
        assert signal in plain["provenance"]["signals"]
        assert signal in compound["provenance"]["signals"], (
            f"{signal!r} alone is indistinguishable from a plain lookup")

    assert deterministic_source_read_ready(
        CEDAR_SOURCE_READ, {"id": "s-cedar"}, plain) is not None
    assert deterministic_source_read_ready(
        CEDAR_TEACHING_COMPOUND, {"id": "s-cedar"}, compound) is None, (
        "a teaching compound must retain the interpretation path")

    # The same teaching wording, with an action table identical to a plain
    # lookup (one granted source_ask research action), must still be
    # rejected. This is the incident's precise baseline shape: action
    # receipts alone cannot prove the turn is a bounded read.
    single_research = {
        "schema": "turn-decision-1",
        "message": CEDAR_TEACHING_COMPOUND,
        "requested_actions": [{
            "kind": "research",
            "reason": "source_ask",
            "authorization": AUTH_GRANTED,
        }],
        "references": {
            "sources": ["documents"],
            "file": None,
        },
    }
    assert deterministic_source_read_ready(
        CEDAR_TEACHING_COMPOUND, {"id": "s-cedar"},
        single_research) is None, (
        "the compound/teaching guard must not depend on action kinds")


def test_ambiguous_and_unresolved_named_sources_keep_interpretation():
    ambiguous_message = (
        "Search the approved document for the December confirmation phrase.")
    ambiguous_session = {
        "id": "s-amb",
        "_retrieval_source_observations_e1": [
            {"source": "ingested",
             "file_name": "approved_document_A.txt"},
            {"source": "ingested",
             "file_name": "approved_document_B.txt"},
        ],
    }
    ambiguous_decision = build_turn_decision(
        ambiguous_message, ambiguous_session)
    assert resolve_request_source_reference(
        ambiguous_message, ambiguous_session)["state"] == "ambiguous"
    assert deterministic_source_read_ready(
        ambiguous_message, ambiguous_session,
        ambiguous_decision) is None

    unresolved_session = {"id": "s-unresolved"}
    unresolved_decision = build_turn_decision(
        ambiguous_message, unresolved_session)
    assert deterministic_source_read_ready(
        ambiguous_message, unresolved_session,
        unresolved_decision) is None, (
        "an unresolved named source must retain the interpretation path")


def test_positively_resolved_named_source_is_admitted():
    message = (
        "Search the approved document for the December confirmation phrase.")
    session = {
        "id": "s-resolved",
        "_retrieval_source_observations_e1": [{
            "source": "ingested",
            "file_name": "approved_document_A.txt",
        }],
    }
    decision = build_turn_decision(message, session)
    admitted = deterministic_source_read_ready(
        message, session, decision)
    assert admitted is not None
    assert admitted["reference"]["state"] == "resolved"
    assert admitted["reference"]["resolved_file"] == (
        "approved_document_A.txt")

    record = interpretation_deterministic_continuation(
        message, "req-resolved", decision, admitted["reference"],
        scope_change="replace", origin="deterministic:source_read",
        note="deterministic explicit source read",
        model_step_reason="deterministic_source_read_admission")
    composed = apply_degraded_continuation_references(
        decision, record, session, message, fill_missing_source=True)
    assert (composed["references"].get("file") or {}).get(
        "file_name") == "approved_document_A.txt", (
        "a positively resolved named source keeps its identity")


def test_source_read_admission_is_generic_across_source_kinds():
    """No source-kind allowlist: the guard is the single explicit family,
    not a documents-only rule."""
    for message in (
            "Search my email for the December confirmation phrase.",
            "Search my calendar for the December confirmation phrase.",
            "Search my tickets for the December confirmation phrase."):
        session = {"id": "s-kind"}
        decision = build_turn_decision(message, session)
        assert deterministic_source_read_ready(
            message, session, decision) is not None, message


def test_cross_source_and_compound_actions_keep_interpretation():
    messages = [
        "Search my documents and my email for the Cedar Warehouse "
        "receiving policy.",
        "Search my documents for the receiving policy and update the "
        "December confirmation phrase.",
        "Search my documents for the receiving policy and schedule a "
        "review.",
        "Search my documents for the receiving policy and ask legal to "
        "review the confirmation phrase.",
        "Search my documents and compare the receiving policy with the "
        "December confirmation phrase.",
        "Search my email for the December confirmation phrase and email me "
        "the answer.",
        "Search my documents for the receiving policy and remind me to "
        "check the December confirmation phrase.",
        "Search my documents for the receiving policy and reschedule the "
        "review.",
    ]
    for message in messages:
        decision = build_turn_decision(message, {"id": "s-compound"})
        assert deterministic_source_read_ready(
            message, {"id": "s-compound"}, decision) is None, message

    follow_up = (
        "Search my documents again for the December confirmation phrase.")
    follow_session = {
        "id": "s-follow",
        "_pending_file_task": {
            "original_message": "find the December confirmation phrase",
            "mention": "Cedar Warehouse receiving policy.docx",
            "status": "delivered",
            "resolved_file": {
                "file_name": "Cedar Warehouse receiving policy.docx"},
        },
    }
    follow_decision = build_turn_decision(follow_up, follow_session)
    assert deterministic_source_read_ready(
        follow_up, follow_session, follow_decision) is None, (
        "a follow-up search must retain the interpretation path")


# ---------------------------------------------------------------------------
# Output roles are not requested sources
# ---------------------------------------------------------------------------

def test_newly_authored_output_roles_are_not_requested_sources():
    """A noun immediately preceded by an authoring command names what is
    being CREATED, not a source to consult. The same noun still counts
    when it names an input."""
    for message in (
            "draft a message",
            "compose a note",
            "write a memo from the attached memo",
            "draft an email using my emails",
            "consult my notes and write a document",
            "write a summary of a memo"):
        sources = _requested_sources(message)
        if message in ("write a memo from the attached memo",
                       "write a summary of a memo"):
            assert sources == ["memo"], (message, sources)
        elif message == "draft an email using my emails":
            assert sources == ["emails"], (message, sources)
        elif message == "consult my notes and write a document":
            assert sources == ["notes"], (message, sources)
        else:
            assert sources == [], (message, sources)

    for message in (
            "search sent emails",
            "find the shared document",
            "forward the memo",
            "prepare the existing file"):
        assert _requested_sources(message), message


def test_authored_memo_regression_has_no_required_source_lookup():
    """An authored memo names no source to consult: the output-role nouns
    ("memo", "draft text") are what is being CREATED, so references.sources
    stays empty. Evidence is still required because extract_request_assignments
    records the writing instruction itself as an additional_action. An
    additional action is distinct from a source lookup: it keeps the turn
    from being treated as evidence-free without asking the planner to read.
    """
    from core.chat_tool_planner import _required_read_authority

    message = (
        "Write a short internal handoff memo titled Cedar Dispatch. Include "
        "both facts exactly: 24 cartons are ready and pickup is Friday. "
        "Return only the draft text here.")
    decision = build_turn_decision(
        message, {"id": "s-output"}, session_id="s-output")
    assert decision["references"]["sources"] == [], decision["references"]
    assert turn_evidence_required(decision) is True, (
        "the writing instruction is an additional action, not a source "
        "lookup: evidence is required but no read is")
    authority = _required_read_authority(
        {"required": turn_evidence_required(decision),
         "sources": decision["references"]["sources"]},
        message)
    assert authority["fires"] is False
    assert authority["kinds"] == []

    # Positive counterpart: an actual requested source must still fire the
    # planner read, even beside an authored output.
    lookup_message = "Search my documents and write a memo"
    lookup_decision = build_turn_decision(
        lookup_message, {"id": "s-output"}, session_id="s-output")
    lookup_authority = _required_read_authority(
        {"required": turn_evidence_required(lookup_decision),
         "sources": lookup_decision["references"]["sources"]},
        lookup_message)
    assert lookup_authority["fires"] is True
    assert lookup_authority["kinds"]


def test_return_only_draft_text_does_not_hide_following_source_nouns():
    """The "return only the draft" output role is limited to the literal
    noun "text"; a following noun still names a source to consult."""
    assert _requested_sources(
        "Return only the draft emails from my inbox") == ["emails", "inbox"]
    assert _requested_sources(
        "Return only the draft and documents") == ["documents"]
    assert _requested_sources("Return only the draft, emails") == ["emails"]
    assert _requested_sources("Return only the draft text here") == []
    assert _requested_sources(
        "Return only the draft text and emails") == ["emails"]


def test_chat_delivery_only_clauses_are_not_requested_sources():
    """A clause that only routes the reply to chat does not ask to read
    chat, so it must not displace an accepted web source."""
    message = (
        "Read https://example.org/page and show original and proposed "
        "wording. Keep this in Chat.")
    for text, expected in (
            (message, []),
            ("keep this in chat", []),
            ("keep it in the chat", []),
            ("keep that in chat.", []),
            ("keep the reply in chat", []),
            ("keep the answer in chat", []),
            ("keep the response in the chat", []),
            ("keep the output in chat", []),
            ("respond in chat", []),
            ("reply in chat", []),
            ("answer in the chat", []),
            ("search my email and respond in chat", ["email"])):
        sources = _requested_sources(text)
        assert sources == expected, (text, sources)

    decision = build_turn_decision(
        message, {"id": "s-chat-delivery"}, session_id="s-chat-delivery")
    assert "chat" not in decision["references"]["sources"], decision


def test_chat_delivery_only_requires_tight_verb_object_and_preposition():
    """Other verbs, adjectives/possessives, non-delivery nouns, other
    prepositions and plural chat are not delivery-only clauses."""
    cases = (
        ("show this in chat", ["chat"]),
        ("give the reply in chat", ["chat"]),
        ("send the answer in chat", ["chat"]),
        ("message the reply in chat", ["chat", "message"]),
        ("keep the detailed reply in chat", ["chat"]),
        ("keep my reply in chat", ["chat"]),
        ("keep the result in chat", ["chat"]),
        ("keep the wording in chat", ["chat"]),
        ("keep the message in chat", ["chat", "message"]),
        ("keep this inside chat", ["chat"]),
        ("keep this on chat", ["chat"]),
        ("keep this to chat", ["chat"]),
        ("keep this in chats", ["chats"]),
        ("respond to chat", ["chat"]),
        ("reply in chats", ["chats"]),
    )
    for message, expected in cases:
        sources = _requested_sources(message)
        assert sources == expected, (message, sources)


def test_chat_lookups_and_ambiguous_chat_mentions_stay_sources():
    """Real chat lookups, chat history, separate source mentions and
    mixed or non-assertive wording keep chat as a requested source."""
    cases = (
        ("find this in chat", ["chat"]),
        ("check the chat", ["chat"]),
        ("keep this in chat history", ["chat"]),
        ("show me what's in chat", ["chat"]),
        ("check the chat and respond in chat", ["chat"]),
        ("find this in chat. Keep this in Chat.", ["chat"]),
        ("search the chat and keep the reply in chat", ["chat"]),
        ("keep this in chat history and respond in chat", ["chat"]),
        ("respond in chat or email", ["chat", "email"]),
        ("should I respond in chat?", ["chat"]),
        ("do not keep this in chat", ["chat"]),
        ("Show my last message in chat", ["chat", "message"]),
        ("show original and proposed wording in the chat", ["chat"]),
        ("Please show the original and proposed wording in the chat.",
         ["chat"]),
    )
    for message, expected in cases:
        sources = _requested_sources(message)
        assert sources == expected, (message, sources)


def test_chat_draft_only_labels_are_not_requested_sources():
    """Standalone chat draft-only delivery labels do not ask to read chat,
    while mixed source mentions are preserved."""
    message = (
        "Read https://example.org/services and draft a replacement HTML "
        "paragraph. Use only this public page. Chat draft only.")
    for text, expected in (
            (message, []),
            ("Chat draft only.", []),
            ("chat draft only", []),
            ("Draft in chat only.", []),
            ("draft in the chat only.", []),
            ("Chat draft only and search email", ["email"]),
            ("Read email. Draft in chat only.", ["email"]),
            ("Chat draft only, chat history", ["chat"]),
            ("Draft in chat only and check email", ["email"])):
        sources = _requested_sources(text)
        assert sources == expected, (text, sources)

    decision = build_turn_decision(
        message, {"id": "s-chat-draft-only"}, session_id="s-chat-draft-only")
    assert "chat" not in decision["references"]["sources"], decision


def test_chat_draft_only_labels_require_standalone_boundaries():
    """Search/review verbs, history, extensions, plurals and negatives
    keep chat as a requested source."""
    cases = (
        ("search chat draft only", ["chat"]),
        ("review chat draft only", ["chat"]),
        ("chat history", ["chat"]),
        ("Chat draft only from last week", ["chat"]),
        ("Draft in chat only from last week", ["chat"]),
        ("Draft in chats only", ["chats"]),
        ("chat drafts only", ["chat"]),
        ("do not use Chat draft only", ["chat"]),
        ("do not use Draft in chat only", ["chat"]),
        ("should I use Chat draft only?", ["chat"]),
    )
    for message, expected in cases:
        sources = _requested_sources(message)
        assert sources == expected, (message, sources)


def test_standalone_text_only_output_clause_is_not_a_requested_source():
    """A standalone Text only label sets output format, not a text source."""
    message = (
        "Write Markdown status lines for the rollout using these facts: "
        "build is green and review is pending. Text only. Do not use tools, "
        "search, send, forward, or contact anyone.")
    for text, expected in (
            (message, []),
            ("Text only.", []),
            ("text only", []),
            ("Write the summary. Text only.", []),
            ("Text only and search email", ["email"]),
            ("Read email. Text only.", ["email"]),
            ("Text only. Do not use tools, search, send, forward, or "
             "contact anyone.", [])):
        sources = _requested_sources(text)
        assert sources == expected, (text, sources)

    decision = build_turn_decision(
        message, {"id": "s-text-only"}, session_id="s-text-only")
    assert decision["references"]["sources"] == [], decision["references"]
    assert "research" not in _kinds(decision), decision["requested_actions"]
    assert decision["action_program"] is not None, decision

    sourced_message = "Read email. Text only."
    sourced = build_turn_decision(
        sourced_message, {"id": "s-text-only-source"},
        session_id="s-text-only-source")
    assert sourced["references"]["sources"] == ["email"], sourced
    assert "research" in _kinds(sourced), sourced["requested_actions"]
    assert sourced["action_program"] is not None, sourced


def test_text_only_output_guidance_versus_text_input_source():
    """Both meanings: standalone "Text only." is output guidance, while
    "Search email and text only." keeps text as an input source."""
    output_only = (
        "Write Markdown status lines for the rollout using these facts: "
        "build is green and review is pending. Text only.")
    assert _requested_sources(output_only) == []
    output_decision = build_turn_decision(
        output_only, {"id": "s-text-output"}, session_id="s-text-output")
    assert output_decision["references"]["sources"] == [], output_decision
    assert "research" not in _kinds(output_decision), output_decision

    text_input = "Search email and text only."
    assert _requested_sources(text_input) == ["email", "text"]
    input_decision = build_turn_decision(
        text_input, {"id": "s-text-input"}, session_id="s-text-input")
    assert input_decision["references"]["sources"] == [
        "email", "text"], input_decision
    assert "research" in _kinds(input_decision), input_decision

    # A comma before "and" still coordinates the source list.
    assert _requested_sources("Search email, and text only.") == [
        "email", "text"]


def test_text_only_output_label_requires_standalone_boundaries():
    """Verbs, source extensions, plurals and negatives keep text as a
    requested source, including in the turn decision."""
    cases = (
        ("read the text only", ["text"]),
        ("text only from the attachment", ["text"]),
        ("quote the source text", ["text"]),
        ("search text only", ["text"]),
        ("forward text only", ["text"]),
        ("Texts only.", ["texts"]),
        ("Text only from last week", ["text"]),
        ("do not use Text only", ["text"]),
        ("should I use Text only?", ["text"]),
    )
    for message, expected in cases:
        sources = _requested_sources(message)
        assert sources == expected, (message, sources)
        decision = build_turn_decision(
            message, {"id": "s-text-boundary"},
            session_id="s-text-boundary")
        assert decision["references"]["sources"] == expected, (
            message, decision)

    read = build_turn_decision(
        "read the text only", {"id": "s-text-read"},
        session_id="s-text-read")
    assert "research" in _kinds(read), read["requested_actions"]
    assert read["action_program"] is not None, read


def test_chat_delivery_only_accepts_optional_only_before_terminator():
    """Reply in chat only still names delivery, not a chat lookup; the
    same strict terminator keeps extensions, lookups and negatives."""
    for message, expected in (
            ("Reply in chat only.", []),
            ("reply in the chat only", []),
            ("Please respond in chat only.", []),
            ("Keep this in chat only.", []),
            ("Reply in chat only and search email", ["email"]),
            ("Reply in chat only. Search my documents.", ["documents"])):
        sources = _requested_sources(message)
        assert sources == expected, (message, sources)

    for message, expected in (
            ("Reply in chat only from last week", ["chat"]),
            ("Reply in chat only history", ["chat"]),
            ("Reply in chats only", ["chats"]),
            ("search chat and reply in chat only", ["chat"]),
            ("do not reply in chat only", ["chat"]),
            ("should I reply in chat only?", ["chat"])):
        sources = _requested_sources(message)
        assert sources == expected, (message, sources)


def test_chat_delivery_span_excludes_only_that_delivery_action():
    """The delivery clause is not an external action, while coordinated
    real actions and lookups in the same message are conserved."""
    delivery_only = extract_request_assignments("Reply in chat only.")
    assert delivery_only["additional_actions"] == []

    mixed = (
        "Keep the reply in chat only and add the terms to the quote.")
    obligations = extract_request_assignments(mixed)
    texts = [action["text"] for action in obligations["additional_actions"]]
    assert any("add the terms" in text for text in texts), texts
    assert not any("reply in chat" in text.lower() for text in texts), texts

    lookup = "Reply in chat only and search my email."
    assert _requested_sources(lookup) == ["email"]
    decision = build_turn_decision(
        lookup, {"id": "s-delivery-lookup"},
        session_id="s-delivery-lookup")
    assert decision["references"]["sources"] == ["email"], decision
    assert "research" in _kinds(decision), decision["requested_actions"]


def test_chat_delivery_filter_keeps_punctuation_and_real_email_action():
    """Filtering per action match never blanks delivery punctuation, so a
    prior prohibition cannot swallow a real email action; an artifact
    target stays a real assignment."""
    message = "Do not send it. Reply in chat only and email the report."
    texts = [
        action["text"]
        for action in extract_request_assignments(
            message)["additional_actions"]]
    assert any("email the report" in text for text in texts), texts
    assert not any("reply" in text.lower() for text in texts), texts

    artifact = "Do not send it. Reply in chat only and update the quote to 500."
    obligations = extract_request_assignments(artifact)
    assert [a["target"] for a in obligations["assignments"]] == ["quote"], (
        obligations)
    texts = [a["text"] for a in obligations["additional_actions"]]
    assert not any("reply" in text.lower() for text in texts), texts


def test_synthetic_arithmetic_example_has_no_false_obligations():
    """The arithmetic-only example neither reads chat nor creates pending
    chat-delivery or percent-arithmetic external actions."""
    message = (
        "Synthetic arithmetic only. Reply in chat only. No tools or "
        "search. At 200 inclusive and above add 3.5% of the full "
        "eligible total. Show the results.")
    obligations = extract_request_assignments(message)
    assert obligations["assignments"] == [], obligations
    assert obligations["unresolved_additions"] == [], obligations
    assert obligations["additional_actions"] == [], obligations
    assert _requested_sources(message) == []

    decision = build_turn_decision(
        message, {"id": "s-arithmetic-only"},
        session_id="s-arithmetic-only")
    assert decision["references"]["sources"] == [], decision
    assert "research" not in _kinds(decision), decision["requested_actions"]
    assert "canvas_edit" not in _kinds(decision), decision["requested_actions"]
    assert turn_evidence_required(decision) is False, decision


def test_arithmetic_only_percent_keeps_mixed_real_actions_and_lookups():
    """Only the standalone percent operation is arithmetic; real
    coordinated work and genuine lookups remain obligations."""
    arithmetic = (
        "Synthetic arithmetic only. Add 3.5% of the full eligible total.")
    assert extract_request_assignments(
        arithmetic)["additional_actions"] == []

    mixed = (
        "Synthetic arithmetic only. Add 3.5% of the full eligible total. "
        "Then send the summary and update the quote.")
    texts = [
        action["text"]
        for action in extract_request_assignments(
            mixed)["additional_actions"]]
    assert any("send the summary" in text for text in texts), texts
    assert any("update the quote" in text for text in texts), texts
    assert not any("3.5%" in text for text in texts), texts

    lookup = (
        "Synthetic arithmetic only. Add 3.5% of the full eligible total "
        "and search my email.")
    assert _requested_sources(lookup) == ["email"]
    decision = build_turn_decision(
        lookup, {"id": "s-arithmetic-lookup"},
        session_id="s-arithmetic-lookup")
    assert (decision["references"]["sources"], _kinds(decision)) == (
        ["email"], ["conversation"]), decision


def test_arithmetic_percent_accepts_currency_threshold_and_keeps_artifact():
    """The bounded threshold accepts an optional three-letter currency or
    symbol before the amount; artifact targets remain real actions."""
    for threshold in ("CAD 1000", "USD 1000", "$1000", "€1000", "1000"):
        message = (
            "Synthetic arithmetic only. At %s inclusive and above add "
            "2.4%% of the full eligible total." % threshold)
        obligations = extract_request_assignments(message)
        assert obligations["additional_actions"] == [], (
            threshold, obligations)
        assert _requested_sources(message) == [], threshold

    artifact = (
        "Synthetic arithmetic only. At CAD 1000 inclusive and above add "
        "2.4% of the full eligible total to the quote.")
    texts = [
        action["text"]
        for action in extract_request_assignments(
            artifact)["additional_actions"]]
    assert any("2.4%" in text for text in texts), texts


def test_percent_arithmetic_requires_explicit_arithmetic_only_label():
    """Without the explicit exercise label, a percent instruction stays a
    pending external action."""
    message = "Reply in chat only. Add 3.5% of the full eligible total."
    texts = [
        action["text"]
        for action in extract_request_assignments(
            message)["additional_actions"]]
    assert any("3.5%" in text for text in texts), texts
    assert not any("reply" in text.lower() for text in texts), texts


def test_percent_arithmetic_never_exempts_artifact_edits_or_subjects():
    """Artifact edits stay real actions even with the arithmetic label;
    quoted or non-exercise arithmetic wording does not activate it."""
    for message in (
            "Synthetic arithmetic only. Add 3.5% of the full eligible "
            "total to the quote.",
            "Synthetic arithmetic only. Add 3.5% of the ledger balance.",
            "Synthetic arithmetic only. Add 3.5% of the spreadsheet total.",
            "Synthetic arithmetic only. In the spreadsheet, add 3.5% of "
            "the total.",
            "Synthetic arithmetic only. Add 3.5% of the order total.",
            "Arithmetic only. Add 3.5% of the total to the draft."):
        texts = [
            action["text"]
            for action in extract_request_assignments(
                message)["additional_actions"]]
        assert texts, message
        assert any("3.5%" in text for text in texts), (message, texts)

    for message in (
            'Write a memo with subject "Arithmetic only". Add 3.5% of '
            "the full eligible total.",
            "Synthetic arithmetic only models are the topic. Add 3.5% of "
            "the full eligible total.",
            "Do not treat this as synthetic arithmetic only. Add 3.5% of "
            "the full eligible total."):
        texts = [
            action["text"]
            for action in extract_request_assignments(
                message)["additional_actions"]]
        assert any("3.5%" in text for text in texts), (message, texts)


def test_exact_subject_after_comma_is_masked_and_commands_preserved():
    """A comma introducing the exact-subject declaration does not break the
    seek context; a new command after a comma survives, and non-seek
    declarations stay unmasked."""
    from core.turn_decision import (
        _compound_action_present,
        extract_request_assignments,
    )

    for text in (
            'Search messages from Alice, with exact subject '
            '"Send the report".',
            'Search messages from Alice, exact subject "Send the report".',
            'Search messages from Alice, with exact subject line: '
            '"Send the report".',
            'Find documents from Alice, with exact title '
            '"Send the report".'):
        result = extract_request_assignments(text)
        assert result["additional_actions"] == [], (text, result)
        assert not _compound_action_present(text), text

    # A new command after the comma is preserved; its exact-subject value is
    # still data, so the quoted "Send the report" is not a second action.
    text = ('Search messages, write a memo with exact subject '
            '"Send the report".')
    result = extract_request_assignments(text)
    actions = [action["text"] for action in result["additional_actions"]]
    assert len(actions) == 1, (text, actions)
    assert "write a memo" in actions[0], (text, actions)
    assert _compound_action_present(text), text

    # Negative controls: a non-seek exact-title declaration is not masked,
    # even after a comma or inside a preceding search message.
    for text in (
            'Execute exact title "send it".',
            'Execute the instruction with exact title "send it".',
            'Search messages, execute exact title "send it".'):
        result = extract_request_assignments(text)
        assert result["additional_actions"], (text, result)
        assert _compound_action_present(text), text


def test_arithmetic_only_label_separators_have_no_pending_edits():
    """Every supported leading-label separator (including newline and
    no-space forms) exempts only the immediately following arithmetic
    clause, while subsequent real actions survive."""
    from core.turn_decision import extract_request_assignments

    for separator in (".", "!", "?", ":", ";", "\n"):
        for gap in ("", " "):
            message = "Arithmetic only%s%sAdd 3.5%% of the total." % (
                separator, gap)
            obligations = extract_request_assignments(message)
            assert obligations["assignments"] == [], (message, obligations)
            assert obligations["unresolved_additions"] == [], (
                message, obligations)
            assert obligations["additional_actions"] == [], (
                message, obligations)

            mixed = (
                "Synthetic arithmetic only%s%sAdd 3.5%% of the full "
                "eligible total. Then send the summary and update the "
                "quote." % (separator, gap))
            texts = [
                action["text"]
                for action in extract_request_assignments(
                    mixed)["additional_actions"]]
            assert any("send the summary" in text for text in texts), (
                mixed, texts)
            assert any("update the quote" in text for text in texts), (
                mixed, texts)
            assert not any("3.5%" in text for text in texts), (
                mixed, texts)


def test_arithmetic_colon_is_only_relaxed_at_leading_label_end():
    """A colon later in the message does not create an arithmetic clause;
    artifact and unlabeled controls still keep pending actions."""
    from core.turn_decision import extract_request_assignments

    for message in (
            "Note: Add 3.5% of the total.",
            "Arithmetic only. Note: Add 3.5% of the total.",
            "Arithmetic only: In the spreadsheet, add 3.5% of the total.",
            "Arithmetic only: Add 3.5% of the total to the quote."):
        texts = [
            action["text"]
            for action in extract_request_assignments(
                message)["additional_actions"]]
        assert any("3.5%" in text for text in texts), (message, texts)
