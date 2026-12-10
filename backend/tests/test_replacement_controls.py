import copy

import pytest

from core.models import Skill, workspace_skills
from core.reviewed_improvement import mark_reviewed
from core.skill_retrieval_service import SkillRetrievalService
from tests.test_reviewed_improvement_apply import (
    _apply,
    _association_count,
    _candidate,
    env,
)


def approved(env, name, marker, replacement=None, failure_pattern=None):
    proposal = _candidate(env, status="pending", name=name)
    proposal.generated_code = ""
    proposal.skill_description = "Handle a verified service ticket. " + marker
    proposal.failure_pattern = (
        failure_pattern
        if failure_pattern is not None
        else {"failure_summary": "Reviewer confirmed handling"})
    if replacement:
        proposal.failure_pattern = {**proposal.failure_pattern, "replacement": replacement}
    proposal.validation_status = "validated"
    mark_reviewed(proposal, reviewer_id=env["user"].id, tenant_id=env["tenant"].id,
                  workspace_id=env["workspace"].id)
    env["db"].commit()
    return proposal


def test_replace_one_active_lesson_without_mutating_its_history(env):
    old = approved(env, "old_scoped_ticket", "OLD_LESSON_SENTENCE")
    original = _apply(env, old)
    assert original["status"] == "promoted"
    env["db"].refresh(old)
    old_receipt = copy.deepcopy(old.validation_result)
    assert old_receipt["applied"]["skill_id"] == original["skill_id"]
    linked = {
        "schema": "atom-reviewed-skill-replacement-1",
        "candidate_id": old.id,
        "review_revision": original["review_revision"],
        "review_digest": original["review_digest"],
    }
    next_proposal = approved(env, "new_scoped_ticket", "NEW_LESSON_SENTENCE", linked)
    competing = approved(env, "competing_scoped_ticket", "OTHER_LESSON_SENTENCE", linked)

    def current_guidance():
        with env["factory"]() as readback:
            return SkillRetrievalService().retrieve_top_skills(
                readback, env["tenant"].id, env["workspace"].id, "Handle a verified service ticket")

    assert "OLD_LESSON_SENTENCE" in current_guidance()
    assert "NEW_LESSON_SENTENCE" not in current_guidance()
    applied = _apply(env, next_proposal)
    assert applied["status"] == "promoted"
    assert "NEW_LESSON_SENTENCE" in current_guidance()
    assert "OLD_LESSON_SENTENCE" not in current_guidance()
    assert _apply(env, next_proposal)["skill_id"] == applied["skill_id"]

    with pytest.raises(ValueError):
        _apply(env, competing)
    env["db"].rollback()
    env["db"].refresh(old)
    assert old.validation_result == old_receipt
    assert "OTHER_LESSON_SENTENCE" not in current_guidance()
    assert env["db"].get(Skill, original["skill_id"]) is not None
    memberships = env["db"].query(workspace_skills.c.skill_id).filter(
        workspace_skills.c.workspace_id == env["workspace"].id).all()
    assert {item[0] for item in memberships} == {applied["skill_id"]}


@pytest.mark.parametrize(
    "mode",
    ["missing_schema", "wrong_schema", "extra_key", "missing_digest",
     "not_object"],
)
def test_replacement_refuses_malformed_or_wrong_schema(env, mode):
    old = approved(env, f"old_{mode}", f"OLD_{mode}")
    original = _apply(env, old)
    env["db"].refresh(old)
    old_receipt = copy.deepcopy(old.validation_result["applied"])
    link = {
        "schema": "atom-reviewed-skill-replacement-1",
        "candidate_id": old.id,
        "review_revision": original["review_revision"],
        "review_digest": original["review_digest"],
    }
    if mode == "missing_schema":
        link.pop("schema")
    elif mode == "wrong_schema":
        link["schema"] = "atom-reviewed-skill-replacement-0"
    elif mode == "extra_key":
        link["unexpected"] = "not part of the canonical linkage"
    elif mode == "missing_digest":
        link.pop("review_digest")
    else:
        link = old.id
    successor = approved(env, f"new_{mode}", f"NEW_{mode}", link)

    with pytest.raises(ValueError, match="replacement_linkage_invalid"):
        _apply(env, successor)

    env["db"].rollback()
    env["db"].refresh(successor)
    env["db"].refresh(old)
    assert successor.validation_status == "validated"
    assert old.validation_status == "promoted"
    assert old.validation_result["applied"] == old_receipt
    assert _association_count(env, original["skill_id"]) == 1
    assert len(list(env["tmp_path"].rglob("SKILL.md"))) == 1


def test_unrelated_replacement_metadata_does_not_trigger_replacement(env):
    old = approved(env, "old_unrelated", "OLD_UNRELATED")
    original = _apply(env, old)
    env["db"].refresh(old)
    old_receipt = copy.deepcopy(old.validation_result["applied"])
    link = {
        "schema": "atom-reviewed-skill-replacement-1",
        "candidate_id": old.id,
        "review_revision": original["review_revision"],
        "review_digest": original["review_digest"],
    }
    # Legacy containers and flat spellings are unrelated metadata now. Only the
    # exact ``replacement`` key may switch an apply into replacement.
    proposal = approved(
        env, "new_unrelated", "NEW_UNRELATED",
        failure_pattern={
            "failure_summary": "Reviewer confirmed handling",
            "replaces": link,
            "replacement_of": link,
            "supersedes": link,
            "replaces_candidate_id": old.id,
            "replacement_candidate_id": old.id,
            "predecessor_candidate_id": old.id,
            "replaced_candidate_id": old.id,
            "review_revision": original["review_revision"],
            "review_digest": original["review_digest"],
        })

    applied = _apply(env, proposal)
    assert applied["status"] == "promoted"
    assert "replaces" not in applied
    assert "replacement" not in applied
    assert _association_count(env, original["skill_id"]) == 1
    assert _association_count(env, applied["skill_id"]) == 1
    env["db"].refresh(old)
    assert old.validation_status == "promoted"
    assert old.validation_result["applied"] == old_receipt
