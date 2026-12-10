"""Reasoning-mandatory endpoints: retry without the disable switch, and learn.

OpenRouter (and some self-hosted gateways) serve models that REQUIRE reasoning
and reject the disable switch with::

    400 - {'error': {'message': 'Reasoning is mandatory for this endpoint and
                      cannot be disabled.'}}

``BYOKHandler.generate_structured_response`` has an except block meant to catch
exactly this and retry once WITHOUT ``extra_body`` (byok_handler.py:4319). In
the live 2026-09-10 log that retry NEVER fired: its log line appears 0 times,
every structured attempt fails with the 400, and the stage silently burns the
attempt before moving to the next provider. Observed on
``openrouter/z-ai/glm-5.3-flash`` (13x) and, after the canvas-editor pin was
removed, on ``openrouter/openai/gpt-5-mini`` too -- i.e. the bug is
model-agnostic and gets MORE reachable as routing becomes dynamic.

Two contracts are pinned here:
1. The retry actually happens (the request is re-issued without the disable
   switch) so the attempt is not wasted.
2. The pair is MEMOIZED, so later calls skip sending the switch to a model
   already known to reject it — mirroring ``_TOOLCHOICE_UNSUPPORTED``.
"""
from __future__ import annotations

import itertools
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("TESTING", "1")

_MANDATORY_MSG = (
    "Error code: 400 - {'error': {'message': 'Reasoning is mandatory for this "
    "endpoint and cannot be disabled.', 'code': 400}}"
)


class _Http400(Exception):
    pass


@pytest.fixture(autouse=True)
def _fake_instructor(monkeypatch):
    """Fake instructor whose create() records every ``extra_body`` it is given.

    Raises the mandatory-reasoning 400 whenever ``extra_body`` carries the
    disable switch; succeeds (with a stand-in parsed object) otherwise.
    """
    from core.llm import byok_handler

    calls: list = []

    def _from_openai(client):
        def _create(**kwargs):
            calls.append(kwargs)
            eb = kwargs.get("extra_body")
            if eb and "reasoning" in eb:
                raise _Http400(_MANDATORY_MSG)
            return SimpleNamespace(ok=True)
        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
        )

    fake_module = MagicMock()
    fake_module.from_openai.side_effect = _from_openai
    fake_module.Mode = SimpleNamespace(JSON="json")
    monkeypatch.setitem(sys.modules, "instructor", fake_module)
    monkeypatch.setattr(byok_handler, "instructor", fake_module, raising=False)
    monkeypatch.setattr(byok_handler, "INSTRUCTOR_AVAILABLE", True)

    fake_db = MagicMock()
    paid_workspace = SimpleNamespace(tenant_id="t-1")
    paid_tenant = SimpleNamespace(id="t-1", plan_type=SimpleNamespace(value="pro"))
    fake_db.query.return_value.filter.return_value.first.side_effect = itertools.cycle(
        [paid_workspace, paid_tenant]
    )

    class _Ctx:
        def __enter__(self):
            return fake_db

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(byok_handler, "get_db_session", lambda: _Ctx())

    # The parsed result after a successful create: the handler validates the
    # response against response_model, so give it a permissive stub.
    monkeypatch.setattr(
        byok_handler, "_parse_structured_result",
        lambda *a, **k: "PARSED", raising=False,
    )
    return calls


@pytest.fixture(autouse=True)
def _fake_accounting(monkeypatch):
    """Test-only durable-ledger boundary for this file's structured attempts.

    ``BYOKHandler.__new__`` below has no tenant/execution usage scope, so the
    real ``begin_llm_usage`` refuses every physical attempt before transport
    (including the baseline success these recovery tests need). Replace ONLY
    the two durable-ledger seams and record their calls, so each test still
    proves the production admission path ran for every dispatch.
    """
    import core.spend_aggregation_service as spend_service

    admissions: list = []
    settlements: list = []

    def _begin(**kwargs):
        admissions.append(kwargs)

    def _record(**kwargs):
        settlements.append(kwargs)

    monkeypatch.setattr(spend_service, "begin_llm_usage", _begin)
    monkeypatch.setattr(spend_service, "record_llm_usage", _record)
    return SimpleNamespace(admissions=admissions, settlements=settlements)


def _handler():
    from core.llm.byok_handler import AwaitableResult, BYOKHandler

    handler = BYOKHandler.__new__(BYOKHandler)
    handler.workspace_id = "ws-1"
    handler.tenant_id = "t-1"
    handler.db_session = MagicMock()
    handler.clients = {"openrouter": MagicMock()}
    handler.async_clients = {}
    handler.governance = None
    handler._is_trial_restricted = lambda: False
    handler.byok_manager = MagicMock()
    handler.byok_manager.get_tenant_api_key = MagicMock(return_value=None)
    handler.analyze_query_complexity = MagicMock(return_value=MagicMock(value="standard"))
    handler.get_ranked_providers = MagicMock(
        return_value=AwaitableResult([("openrouter", "reasoning-only-model")])
    )
    handler.get_context_window = MagicMock(return_value=8000)
    handler.truncate_to_context = MagicMock(side_effect=lambda p, *a, **k: p)
    # Reset the memo between tests (module-level, like _TOOLCHOICE_UNSUPPORTED).
    from core.llm import byok_handler as bh
    bh._REASONING_MANDATORY.clear()
    # Unified dispatch gate: synthetic pairs are unknown to the real route
    # registry and would be refused before the recovery ladder under test.
    # Catalog admission stubbed open; catalog policy pinned elsewhere.
    handler._dispatch_catalog_admits = (
        lambda attempt_provider_id, model, requested=None,
        operation="text", explicit_route=None: True)
    return handler


def _call(handler, **kwargs):
    return handler.generate_structured_response(
        prompt="plan",
        system_instruction="json",
        response_model=object,
        disable_reasoning=True,
        **kwargs,
    )


def test_legacy_envelope_must_start_the_exception_text():
    """Only the start-anchored OpenRouter envelope is provider evidence."""
    from core.llm.byok_handler import BYOKHandler

    assert BYOKHandler._legacy_reasoning_mandatory_status(_MANDATORY_MSG) == 400
    for wrapped in (
        "Local provider wrapper failed: " + _MANDATORY_MSG,
        "status: 400\n" + _MANDATORY_MSG,
        "upstream said: " + _MANDATORY_MSG,
    ):
        assert BYOKHandler._legacy_reasoning_mandatory_status(wrapped) is None


@pytest.mark.asyncio
async def test_retry_drops_the_disable_switch(
        _fake_instructor, _fake_accounting):
    handler = _handler()
    await _call(handler)

    assert len(_fake_instructor) == 2, (
        "expected the mandatory-reasoning 400 to be retried once without "
        f"extra_body; got {len(_fake_instructor)} attempt(s)"
    )
    assert "extra_body" in _fake_instructor[0], "first attempt must send the switch"
    assert "extra_body" not in _fake_instructor[1], (
        "the retry must drop the disable switch or it will 400 again"
    )
    # The recovery runs on the REAL admission seam: one reservation per
    # physical attempt, each under its own server-owned attempt identity.
    assert len(_fake_accounting.admissions) == 2
    first_admission, retry_admission = _fake_accounting.admissions
    assert first_admission["attempt_id"] != retry_admission["attempt_id"]


@pytest.mark.asyncio
async def test_memoized_so_later_calls_skip_the_switch(
        _fake_instructor, _fake_accounting):
    handler = _handler()
    await _call(handler)
    first_round = len(_fake_instructor)

    # A SECOND call to the same model must not re-send the doomed switch.
    await _call(handler)

    later = _fake_instructor[first_round:]
    assert len(later) == 1, (
        "memoized model should need exactly one attempt on later calls; "
        f"got {len(later)}"
    )
    assert "extra_body" not in later[0]
    # Every fake transport attempt still crossed the production admission
    # seam: two on the first call (switch rejected, then retry), one here.
    assert len(_fake_accounting.admissions) == len(_fake_instructor) == 3


@pytest.mark.asyncio
async def test_schema_reasoning_text_without_provider_400_is_not_recovery(
        _fake_instructor, _fake_accounting, monkeypatch):
    """Instructor/schema prose mentioning "reasoning" is not provider evidence.

    The initial Ollama/Llama structured call can fail local validation while a
    legacy ``extra_body.reasoning`` disable object is present. That failure has
    no provider 400/422; it must not be logged/memoized as a
    reasoning-mandatory rejection and must not re-dispatch the same route.
    """
    from core.llm import byok_handler

    calls = []

    def _from_openai(client):
        def _create(**kwargs):
            calls.append(kwargs)
            raise RuntimeError(
                "1 validation error for Plan\n"
                "reasoning\n"
                "  Field required [type=missing, input_value="
                "{'reasoning': None}, input_type=dict]\n"
                "Instructor validation failed; no provider response returned."
            )
        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
        )

    fake_module = MagicMock()
    fake_module.from_openai.side_effect = _from_openai
    fake_module.Mode = SimpleNamespace(JSON="json")
    monkeypatch.setitem(sys.modules, "instructor", fake_module)
    monkeypatch.setattr(byok_handler, "instructor", fake_module, raising=False)
    monkeypatch.setattr(byok_handler, "INSTRUCTOR_AVAILABLE", True)

    handler = _handler()
    # The last-resort sweep is a separate caller-owned recovery; pin this test
    # to the request-recovery loop so a failure cannot be hidden by a sweep.
    result = await _call(handler, _sweep_depth=1)

    assert result is None
    assert len(calls) == 1, (
        "a local Instructor/schema failure that merely mentions reasoning "
        f"must not retry the same route; got {len(calls)} attempt(s)"
    )
    assert len(_fake_accounting.admissions) == 1
    assert "openrouter/reasoning-only-model" not in (
        byok_handler._REASONING_MANDATORY
    ), "schema prose must never memoize the pair as reasoning-mandatory"


@pytest.mark.asyncio
async def test_wrapped_legacy_envelope_is_not_provider_evidence(
        _fake_instructor, _fake_accounting, monkeypatch):
    """Local wrapper prose that QUOTES the provider envelope is not evidence.

    The statusless text fallback exists for gateways whose exception text IS
    the OpenRouter envelope, starting at its beginning. Prefixing that same
    envelope with local wrapper prose must not turn a local failure into a
    provider 400, retry the same route, or memoize the pair.
    """
    from core.llm import byok_handler

    calls = []

    def _from_openai(client):
        def _create(**kwargs):
            calls.append(kwargs)
            raise RuntimeError(
                "Provider dispatch wrapper failed after retry: "
                + _MANDATORY_MSG
            )
        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
        )

    fake_module = MagicMock()
    fake_module.from_openai.side_effect = _from_openai
    fake_module.Mode = SimpleNamespace(JSON="json")
    monkeypatch.setitem(sys.modules, "instructor", fake_module)
    monkeypatch.setattr(byok_handler, "instructor", fake_module, raising=False)
    monkeypatch.setattr(byok_handler, "INSTRUCTOR_AVAILABLE", True)

    handler = _handler()
    # A last-resort sweep is a separate caller-owned recovery; pin this test
    # to the request-recovery loop so a failure cannot be hidden by a sweep.
    result = await _call(handler, _sweep_depth=1)

    assert result is None
    assert len(calls) == 1, (
        "quoted provider text inside local wrapper prose must not retry the "
        f"same route; got {len(calls)} attempt(s)"
    )
    assert len(_fake_accounting.admissions) == 1
    assert "openrouter/reasoning-only-model" not in (
        byok_handler._REASONING_MANDATORY
    ), "quoted wrapper prose must never memoize the pair as mandatory"
