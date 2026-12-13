from datetime import datetime, timezone

import pytest

from core.agent_world_model import AgentExperience, format_experiences_block


@pytest.fixture
def real_experience():
    return AgentExperience(
        id="exp-1",
        agent_id="agent-1",
        task_type="reconciliation",
        input_summary="Reconcile SKU-123",
        outcome="Success",
        learnings="Timing difference",
        agent_role="Finance",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_mixed_dict_and_object(real_experience):
    block = format_experiences_block([
        real_experience,
        {"input_summary": "Reconcile SKU-456", "outcome": "Failure"},
    ])

    assert block == (
        "PAST EXPERIENCES:\n"
        "- Reconcile SKU-123... → Success\n"
        "- Reconcile SKU-456... → Failure"
    )


def test_caps_at_three_items(real_experience):
    block = format_experiences_block([
        {"input_summary": "Task one", "outcome": "Success"},
        {"input_summary": "Task two", "outcome": "Failure"},
        {"input_summary": "Task three", "outcome": "Success"},
        real_experience,
    ])

    bullets = block.splitlines()[1:]
    assert len(bullets) == 3
    assert "Task one" in bullets[0]
    assert "Task two" in bullets[1]
    assert "Task three" in bullets[2]
    assert "Reconcile SKU-123" not in block


def test_empty_experiences():
    assert format_experiences_block([]) == ""
    assert format_experiences_block(None) == ""


def test_summary_is_truncated_to_80_characters():
    block = format_experiences_block([
        {"input_summary": "x" * 100, "outcome": "Failure"},
    ])

    assert block == "PAST EXPERIENCES:\n- " + ("x" * 80) + "... → Failure"


def test_missing_fields_do_not_invent_success():
    block = format_experiences_block([
        {"input_summary": "Task without outcome"},
        {"outcome": "Failure"},
        {"input_summary": None, "outcome": None},
    ])

    assert block.startswith("PAST EXPERIENCES:\n")
    assert "- Task without outcome... → Unknown" in block
    assert "- Task... → Failure" in block
    assert "- Task... → Unknown" in block
    assert "Success" not in block
    assert "completed" not in block


def test_skips_malformed_entries(real_experience):
    block = format_experiences_block([
        None,
        "not an experience",
        real_experience,
    ])

    assert block == "PAST EXPERIENCES:\n- Reconcile SKU-123... → Success"
