"""Ordinary-work consumption of a reviewed prompt skill.

The accepted lifecycle proved SkillRetrievalService directly. This control
goes through the real GenericAgent prompt-injection path and a new session,
and proves the generated executable code is not present.
"""
from __future__ import annotations

import pytest

from tests.test_reviewed_improvement_apply import (  # noqa: F401
    _apply,
    _candidate,
    env,
)

REQUEST = "outlook customer email search"


def _agent(env, db):
    from core.generic_agent import GenericAgent

    model = db.query(type(env["agent"])).filter(
        type(env["agent"]).id == env["agent"].id).one()
    agent = GenericAgent(model, workspace_id=env["workspace"].id)
    agent.tenant_id = env["tenant"].id
    return agent


def _capture_skill_retrieval(monkeypatch, calls):
    import core.hallucination_config as hallucination_config
    import core.skill_retrieval_service as skill_retrieval_service

    class _Service:
        def retrieve_top_skills(self, db, tenant_id, workspace_id, query,
                                **kwargs):
            calls.append(kwargs)
            return "REVIEWED SKILL"

    monkeypatch.setattr(
        hallucination_config, "is_skill_injection_enabled", lambda: True)
    monkeypatch.setattr(
        skill_retrieval_service, "get_skill_retrieval_service",
        lambda: _Service())


def test_promoted_skill_reaches_the_real_agent_prompt(env, monkeypatch):  # noqa: F811
    candidate = _candidate(env)
    applied = _apply(env, candidate)
    assert applied["status"] == "promoted"

    monkeypatch.setattr("core.database.get_db_session", env["factory"])
    agent = _agent(env, env["db"])
    block = agent._retrieve_skill_instructions(REQUEST)
    assert "repair_outlook_search" in block
    assert "repair outlook customer email search failures" in block
    assert "def repair_outlook_search" not in block

    workspace_block = agent._workspace_context_block()
    assert "WORKSPACE-ASSIGNED SKILLS" in workspace_block
    assert "repair_outlook_search" in workspace_block


def test_promoted_skill_is_consumed_after_a_new_session(env, monkeypatch):  # noqa: F811
    candidate = _candidate(env)
    _apply(env, candidate)
    monkeypatch.setattr("core.database.get_db_session", env["factory"])

    fresh = env["factory"]()
    try:
        agent = _agent(env, fresh)
        block = agent._retrieve_skill_instructions(REQUEST)
        assert "repair_outlook_search" in block
        assert "def repair_outlook_search" not in block
    finally:
        fresh.close()


def test_promoted_skill_does_not_leak_to_another_workspace(env):  # noqa: F811
    from core.models import Workspace
    from core.skill_retrieval_service import SkillRetrievalService

    candidate = _candidate(env)
    _apply(env, candidate)
    other = Workspace(
        id="other-consumer-workspace", name="Other",
        tenant_id=env["tenant"].id)
    env["db"].add(other)
    env["db"].commit()
    block = SkillRetrievalService().retrieve_top_skills(
        env["db"], env["tenant"].id, other.id, REQUEST)
    assert block == ""
    own = SkillRetrievalService().retrieve_top_skills(
        env["db"], env["tenant"].id, env["workspace"].id, REQUEST)
    assert "repair_outlook_search" in own


def test_meta_agent_consumes_the_promoted_skill(env, monkeypatch):  # noqa: F811
    candidate = _candidate(env)
    _apply(env, candidate)
    import core.atom_meta_agent as meta

    monkeypatch.setattr(meta, "SessionLocal", env["factory"])
    agent = object.__new__(meta.AtomMetaAgent)
    agent.workspace_id = env["workspace"].id
    agent.tenant_id = env["tenant"].id
    block = agent._retrieve_skill_instructions(REQUEST)
    assert "repair_outlook_search" in block
    assert "def repair_outlook_search" not in block


def test_reviewed_guidance_is_scoped_in_both_agent_prompts(env, monkeypatch):  # noqa: F811
    import core.atom_meta_agent as meta
    from core.reviewed_improvement import mark_reviewed

    candidate = _candidate(env, status="pending")
    candidate.skill_description = (
        "repair outlook customer email search failures; "
        "REVIEWED_GUIDANCE_VERBATIM_MARKER_7C1D")
    env["db"].flush()
    mark_reviewed(
        candidate, reviewer_id=env["user"].id,
        tenant_id=env["tenant"].id, workspace_id=env["workspace"].id)
    env["db"].commit()
    _apply(env, candidate)

    monkeypatch.setattr("core.database.get_db_session", env["factory"])
    monkeypatch.setattr(meta, "SessionLocal", env["factory"])
    meta_agent = object.__new__(meta.AtomMetaAgent)
    meta_agent.workspace_id = env["workspace"].id
    meta_agent.tenant_id = env["tenant"].id

    blocks = (
        _agent(env, env["db"])._retrieve_skill_instructions(REQUEST),
        meta_agent._retrieve_skill_instructions(REQUEST),
    )
    for block in blocks:
        assert "REVIEWED_GUIDANCE_VERBATIM_MARKER_7C1D" in block
        assert "reviewed prompt guidance" in block
        assert "not a tool" in block
        assert "matches its subject and conditions" in block
        assert "never a reason to override the requested form of answer" in block
        assert "continue exactly as if it were absent" in block
        assert "missing-information control" in block
        assert "apply directly without tools" not in block


def test_react_step_final_model_request_contains_the_reviewed_skill(
        env, monkeypatch, tmp_path):  # noqa: F811
    import asyncio
    import json
    import os

    from core.react_models import ReActStep
    from core.reviewed_improvement import mark_reviewed

    candidate = _candidate(env, status="pending")
    candidate.skill_description = (
        f"{candidate.skill_description} "
        "Lesson: reproduce the mailbox search with the exact customer query, "
        "inspect the returned message metadata, and verify the recovered "
        "body before changing the tool path. "
        "REVIEWED_PROMPT_TAIL_MARKER_9F3C"
    )
    env["db"].flush()
    mark_reviewed(
        candidate, reviewer_id=env["user"].id,
        tenant_id=env["tenant"].id, workspace_id=env["workspace"].id)
    env["db"].commit()
    _apply(env, candidate)
    monkeypatch.setattr("core.database.get_db_session", env["factory"])
    agent = _agent(env, env["db"])
    captured = {}

    async def capture_structured(**kwargs):
        captured.update(kwargs)
        return ReActStep(thought="pin", final_answer="PIN")

    monkeypatch.setattr(agent.llm, "generate_structured", capture_structured)
    step = asyncio.run(agent._react_step(
        REQUEST, memory={}, history="", context={}))
    assert step.final_answer == "PIN"
    system = str(captured.get("system_instruction") or "")
    prompt = str(captured.get("prompt") or "")
    assert "repair_outlook_search" in system
    assert "repair outlook customer email search failures" in system
    assert "REVIEWED_PROMPT_TAIL_MARKER_9F3C" in system
    assert "matches its subject and conditions" in system
    assert "apply directly without tools" not in system
    assert "def repair_outlook_search" not in system
    assert REQUEST in prompt
    target = os.getenv("ATOM_MODEL_REQUEST_CAPTURE")
    if target:
        from pathlib import Path
        Path(target).write_text(json.dumps({
            "kind": "atom-final-model-request",
            "model": "llama3.1:8b",
            "system_instruction": system,
            "prompt": prompt,
        }, indent=2))


def test_normal_skill_retrieval_forwards_the_server_owned_profile(
        env, monkeypatch):  # noqa: F811
    import core.atom_meta_agent as meta
    from core.task_classification import (
        bind_task_profile,
        build_task_profile,
        reset_task_profile,
    )

    calls = []
    _capture_skill_retrieval(monkeypatch, calls)
    monkeypatch.setattr("core.database.get_db_session", env["factory"])
    monkeypatch.setattr(meta, "SessionLocal", env["factory"])

    profile = build_task_profile(REQUEST, user_id=env["user"].id)
    context = {}
    token = bind_task_profile(context, profile)
    try:
        generic = _agent(env, env["db"])
        assert generic._retrieve_skill_instructions(
            REQUEST) == "REVIEWED SKILL"

        meta_agent = object.__new__(meta.AtomMetaAgent)
        meta_agent.workspace_id = env["workspace"].id
        meta_agent.tenant_id = env["tenant"].id
        assert meta_agent._retrieve_skill_instructions(
            REQUEST, context=context) == "REVIEWED SKILL"
    finally:
        reset_task_profile(token, context)

    assert len(calls) == 2
    for call in calls:
        applicability = call["applicability_context"]
        assert applicability.subject is None
        assert applicability.task_profile is profile


def test_meta_prompt_forwards_the_context_owned_profile(
        env, monkeypatch):  # noqa: F811
    import asyncio

    import core.atom_meta_agent as meta
    from core.react_models import ReActStep
    from core.task_classification import (
        TASK_PROFILE_CONTEXT_KEY,
        begin_task_profile_boundary,
        build_task_profile,
        end_task_profile_boundary,
    )

    calls = []
    _capture_skill_retrieval(monkeypatch, calls)
    monkeypatch.setattr("core.database.get_db_session", env["factory"])
    monkeypatch.setattr(meta, "SessionLocal", env["factory"])

    profile = build_task_profile(REQUEST, user_id=env["user"].id)
    # Explicit context only: no ambient ContextVar binding, so this fails if
    # prompt assembly does not forward the real context into retrieval.
    context = {TASK_PROFILE_CONTEXT_KEY: profile}
    boundary = begin_task_profile_boundary({})
    try:
        meta_agent = object.__new__(meta.AtomMetaAgent)
        meta_agent.workspace_id = env["workspace"].id
        meta_agent.tenant_id = env["tenant"].id
        meta_agent.user = None
        meta_agent._stage_group = None
        captured = {}

        class _CaptureLLM:
            async def generate_structured_response(self, **kwargs):
                captured.update(kwargs)
                return ReActStep(thought="pin", final_answer="PIN")

        meta_agent.llm = _CaptureLLM()
        step = asyncio.run(meta_agent._react_step(
            REQUEST, memory_context={}, tool_descriptions="",
            execution_history="", context=context))
        assert step.final_answer == "PIN"
        assert "REVIEWED SKILL" in str(
            captured.get("system_instruction") or "")
    finally:
        end_task_profile_boundary(boundary)

    assert len(calls) == 1
    applicability = calls[0]["applicability_context"]
    assert applicability.subject is None
    assert applicability.task_profile is profile


def test_meta_skill_retrieval_never_borrows_ambient_for_explicit_context(
        env, monkeypatch):  # noqa: F811
    import core.atom_meta_agent as meta
    from core.task_classification import (
        TASK_PROFILE_CONTEXT_KEY,
        bind_task_profile,
        build_task_profile,
        reset_task_profile,
    )

    calls = []
    _capture_skill_retrieval(monkeypatch, calls)
    monkeypatch.setattr(meta, "SessionLocal", env["factory"])

    profile = build_task_profile(REQUEST, user_id=env["user"].id)
    ambient = {}
    token = bind_task_profile(ambient, profile)
    try:
        meta_agent = object.__new__(meta.AtomMetaAgent)
        meta_agent.workspace_id = env["workspace"].id
        meta_agent.tenant_id = env["tenant"].id
        assert meta_agent._retrieve_skill_instructions(
            REQUEST, context={}) == "REVIEWED SKILL"
        assert meta_agent._retrieve_skill_instructions(
            REQUEST,
            context={TASK_PROFILE_CONTEXT_KEY: {"category": "task"}},
        ) == "REVIEWED SKILL"
    finally:
        reset_task_profile(token, ambient)

    assert len(calls) == 2
    assert all(
        "applicability_context" not in call for call in calls)


def test_normal_skill_retrieval_keeps_the_legacy_unbound_path(
        env, monkeypatch):  # noqa: F811
    import core.atom_meta_agent as meta
    from core.task_classification import (
        begin_task_profile_boundary,
        current_task_profile,
        end_task_profile_boundary,
    )

    calls = []
    _capture_skill_retrieval(monkeypatch, calls)
    monkeypatch.setattr("core.database.get_db_session", env["factory"])
    monkeypatch.setattr(meta, "SessionLocal", env["factory"])

    boundary = begin_task_profile_boundary({})
    try:
        assert current_task_profile() is None

        generic = _agent(env, env["db"])
        assert generic._retrieve_skill_instructions(
            REQUEST) == "REVIEWED SKILL"

        meta_agent = object.__new__(meta.AtomMetaAgent)
        meta_agent.workspace_id = env["workspace"].id
        meta_agent.tenant_id = env["tenant"].id
        assert meta_agent._retrieve_skill_instructions(
            REQUEST) == "REVIEWED SKILL"
    finally:
        end_task_profile_boundary(boundary)

    assert len(calls) == 2
    assert all(
        "applicability_context" not in call for call in calls)
