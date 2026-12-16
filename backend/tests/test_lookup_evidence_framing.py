import ast
from pathlib import Path

import pytest

from integrations.chat_orchestrator import (
    _NO_LOOKUP_BLOCK,
    _canvas_evidence_status_for_turn,
)

SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "chat_orchestrator.py"


def _no_lookup_instruction():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        test = node.test if isinstance(node, ast.If) else None
        if (
            isinstance(test, ast.Compare)
            and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq)
            and {ast.unparse(test.left), ast.unparse(test.comparators[0])}
            == {"_tool_block.strip()", "_NO_LOOKUP_BLOCK.strip()"}
        ):
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and any(
                    isinstance(target, ast.Name)
                    and target.id == "_evidence_instruction"
                    for target in stmt.targets
                ):
                    return ast.literal_eval(stmt.value)
    raise AssertionError("no-lookup _evidence_instruction override not found")


def test_no_lookup_instruction_is_neutral_without_success_framing():
    instruction = _no_lookup_instruction()
    text = instruction.lower()
    assert "NO TOOL LOOKUP RAN THIS TURN" in instruction
    assert "no lookup was performed" in text
    assert "do not describe or invent tool activity" in text
    assert "ask the user" in text
    forbidden = (
        "tool execution result", "harness ran", "successfully", "success",
        "on your behalf", "fresh result", "outdated", "ignore it",
    )
    assert not [phrase for phrase in forbidden if phrase in text]


REAL_BLOCK = "TOOL EXECUTION RESULT — retrieved order 123"


@pytest.mark.parametrize(
    ("shared_tool", "gate_relevance", "expected"),
    [
        ({"block": ""}, "mismatch", None),
        ({"block": _NO_LOOKUP_BLOCK}, "mismatch", None),
        ({"block": "", "canvas_evidence_declined": True}, "mismatch", "fetch_declined"),
        ({"block": _NO_LOOKUP_BLOCK, "canvas_evidence_declined": True}, "unproven", "fetch_declined"),
        ({"block": REAL_BLOCK}, "unproven", "relevance_unproven"),
        ({"block": REAL_BLOCK}, "mismatch", "mismatch"),
    ],
)
def test_canvas_evidence_status_for_turn(shared_tool, gate_relevance, expected):
    status = _canvas_evidence_status_for_turn(shared_tool, gate_relevance)
    if expected is None:
        assert status == _canvas_evidence_status_for_turn(shared_tool, None)
        assert status is None or status.value not in {"mismatch", "relevance_unproven"}
    else:
        assert status.value == expected
