"""Focused formatting tests for Canvas capability_edit history/journey rows."""

import asyncio
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import canvas_routes
from api.canvas_routes import (
    _audit_summary,
    _capability_edit_content,
    _capability_edit_summary,
    _history_entry,
)


def _edit(
    row=2,
    column="Amount",
    before="75",
    after="110",
    changed=True,
    already_satisfied=False,
):
    return {
        "row": row,
        "column": column,
        "before": before,
        "after": after,
        "changed": changed,
        "already_satisfied": already_satisfied,
    }


def _detail(edits=None, revision=2):
    return {
        "edits": [_edit()] if edits is None else edits,
        "revision": revision,
    }


def _audit_row(action_type="capability_edit"):
    return SimpleNamespace(action_type=action_type)


def test_capability_edit_summary_uses_location_and_revision_without_values():
    detail = _detail()

    summary = _audit_summary(_audit_row(), detail)

    assert summary == "Cell edit at row 2, column Amount — revision 2"
    assert "75" not in summary
    assert "110" not in summary


def test_capability_edit_summary_counts_only_actual_changes():
    detail = _detail(edits=[
        _edit(2, "Amount", "75", "110"),
        _edit(3, "Tax", "0", "11"),
        _edit(4, "Total", "False", "121"),
        _edit(5, "Unchanged", "1", "2", changed=False),
        _edit(6, "Same", "5", "5", changed=True),
        _edit(7, "Satisfied", "1", "2", already_satisfied=True),
        None,
        "malformed",
    ])

    summary = _capability_edit_summary(detail)

    assert summary == "3 cells edited — revision 2"
    for value in ("75", "110", "11", "121"):
        assert value not in summary


def test_capability_edit_helpers_tolerate_malformed_falsy_and_zero_inputs():
    for detail in (
        None,
        {},
        {"edits": None},
        {"edits": {}},
        {"edits": [None, {}, "malformed"]},
        {"edits": "malformed"},
    ):
        assert _capability_edit_summary(detail).startswith(
            "Cell edit details unavailable")
        assert _capability_edit_content(detail, None) is None

    assert _capability_edit_summary(
        {"edits": [], "revision": 2}) == "No cell changes — revision 2"

    detail = {
        "revision": 0,
        "edits": [{
            "row": 0,
            "column": False,
            "before": 0,
            "after": False,
            "changed": True,
            "already_satisfied": False,
        }],
    }
    content = _capability_edit_content(detail, None, 200)

    assert "row 0" in content
    assert "column False" in content
    assert "0 → False" in content
    assert "revision 0" in _capability_edit_summary(detail)


def test_expanded_capability_edit_content_leads_with_edits_then_existing_body():
    detail = _detail(edits=[
        _edit(2, "Notes", "a" * 5000, "b" * 5000),
    ])

    content = _capability_edit_content(detail, "Existing body", 240)

    assert content.startswith("row 2, column Notes:")
    assert "Existing body" in content
    assert "→" in content
    assert len(content) <= 240


def test_capability_edit_summary_requires_before_and_after_keys():
    detail = _detail(edits=[
        {"row": 2, "column": "Amount", "before": "75", "changed": True},
        {"row": 3, "column": "Tax", "after": "11", "changed": True},
    ])

    assert _capability_edit_summary(detail) == (
        "Cell edit details unavailable — revision 2")
    assert _capability_edit_content(detail, None) is None


def test_capability_edit_summary_requires_boolean_changed_true():
    detail = _detail(edits=[_edit(changed="true"), _edit(changed=1)])

    assert _capability_edit_summary(detail) == "No cell changes — revision 2"
    assert _capability_edit_content(detail, None) is None


def test_capability_edit_marks_null_as_blank_and_empty_string_as_empty():
    detail = _detail(edits=[_edit(before=None, after="")])

    summary = _capability_edit_summary(detail)
    content = _capability_edit_content(detail, None, 500)

    assert summary == "Cell edit at row 2, column Amount — revision 2"
    assert content == "row 2, column Amount: (blank) → (empty)"


def test_capability_edit_normalizes_embedded_whitespace_for_display():
    detail = _detail(edits=[_edit(before="75 \n\t dollars", after="110\nUSD")])

    content = _capability_edit_content(detail, None, 500)

    assert content == "row 2, column Amount: 75 dollars → 110 USD"


def test_capability_edit_preserves_changes_with_identical_visible_previews():
    cases = (
        ("a\n b", "a b"),  # whitespace-only values are still real changes
        (1, "1"),  # number vs text with the same visible rendering
        ("a" * 80 + "old", "a" * 80 + "new"),  # differs beyond the 80-char cap
    )

    for before, after in cases:
        detail = _detail(edits=[_edit(before=before, after=after)])

        summary = _capability_edit_summary(detail)
        content = _capability_edit_content(detail, None, 500)

        assert "row 2" in summary
        assert "revision 2" in summary
        assert "(values differ beyond this preview)" in content


def test_history_entry_uses_human_capability_edit_summary():
    detail = _detail()
    audit = SimpleNamespace(
        id="audit-1",
        canvas_id="canvas-1",
        canvas_type="sheet",
        action_type="capability_edit",
        user_id="user-1",
        details_json=detail,
        created_at=datetime.now(timezone.utc),
    )

    entry = _history_entry(audit)

    assert entry["summary"] == _capability_edit_summary(detail)
    assert "row 2" in entry["summary"]
    assert "Amount" in entry["summary"]
    assert "revision 2" in entry["summary"]
    assert "75" not in entry["summary"]
    assert "110" not in entry["summary"]


class _FakeQuery:
    def __init__(self, items):
        self._items = items

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._items)

    def first(self):
        return self._items[0] if self._items else None


class _FakeDB:
    def __init__(self, audits):
        self._audits = audits

    def query(self, model):
        if getattr(model, "__name__", "") == "CanvasAudit":
            return _FakeQuery(self._audits)
        return _FakeQuery([])


def test_journey_preview_hides_values_while_expanded_content_shows_transition(
    monkeypatch,
):
    detail = _detail()
    audit = SimpleNamespace(
        action_type="capability_edit",
        agent_id=None,
        session_id=None,
        details_json=detail,
        created_at=datetime.now(timezone.utc),
        canvas_type="sheet",
    )

    async def _owned_read(user_id, canvas_id):
        return {"success": True, "content": {}}

    monkeypatch.setattr("tools.canvas_crud_tool.read_canvas", _owned_read)
    user = SimpleNamespace(id="user-1", tenant_id="tenant-1")

    result = asyncio.run(canvas_routes.get_canvas_journey(
        "canvas-1", 50, user, _FakeDB([audit]),
    ))
    event = result["events"][0]

    assert event["content_preview"] == ""
    assert "revision 2" in event["summary"]
    assert "75" not in event["summary"]
    assert "110" not in event["summary"]
    assert event["content"].startswith("row 2, column Amount:")
    assert "75 → 110" in event["content"]
