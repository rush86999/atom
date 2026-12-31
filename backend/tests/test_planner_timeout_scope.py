import asyncio
from unittest.mock import AsyncMock

import pytest

from core import chat_tool_planner
from core.action_program import normalize_source_kind
from integrations import chat_orchestrator


@pytest.mark.parametrize(
    ("source_noun", "expected"),
    [
        ("doc", "document"),
        ("pdf", "document"),
        ("file", "document"),
        ("folder", "document"),
        ("drive", "document"),
        ("workbook", "spreadsheet"),
        ("dm", "chat"),
        ("e-mail", "email"),
        ("e-mails", "email"),
        ("knowledgebase", "document"),
        ("knowledge base", "document"),
        ("knowledge\t  base", "document"),
        ("unknown noun", ""),
    ],
)
def test_normalize_source_kind_aliases(source_noun, expected):
    assert normalize_source_kind(source_noun) == expected


@pytest.mark.parametrize(
    "message",
    [
        "summarize my documents",
        "compare my spreadsheets",
        "what is on my calendar",
    ],
)
def test_noncommunication_sources_skip_mail(monkeypatch, message):
    handle = AsyncMock(return_value=["handle"])
    scan = AsyncMock(return_value=["scan"])
    monkeypatch.setattr(chat_orchestrator, "_verbatim_mail_evidence", handle)
    monkeypatch.setattr(chat_tool_planner, "_ingested_mailbox_lines", scan)

    result = asyncio.run(
        chat_orchestrator._planner_timeout_evidence(message, "user-1", None)
    )

    assert result == chat_orchestrator._NO_LOOKUP_BLOCK
    handle.assert_not_awaited()
    scan.assert_not_awaited()


@pytest.mark.parametrize(
    "message",
    [
        "summarize my documents and emails",
        "summarize my documents and e-mails",
        "summarize my doc and e-mail",
        "what did we decide about the launch?",
    ],
)
def test_mixed_and_unscoped_messages_still_scan_mail(monkeypatch, message):
    handle = AsyncMock(return_value=[])
    scan = AsyncMock(return_value=[])
    monkeypatch.setattr(chat_orchestrator, "_verbatim_mail_evidence", handle)
    monkeypatch.setattr(chat_tool_planner, "_ingested_mailbox_lines", scan)

    result = asyncio.run(
        chat_orchestrator._planner_timeout_evidence(message, "user-1", None)
    )

    assert result == chat_orchestrator._NO_LOOKUP_BLOCK
    handle.assert_awaited_once()
    scan.assert_awaited_once()
