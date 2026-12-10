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
    assert "apply directly without tools" in system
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
