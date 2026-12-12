"""End-to-end wiring for the pin-then-unpin contract (R90 follow-up).

``test_chat_canvas_editor_pin_fallback.py`` proves the CALLER issues a second,
unpinned request. This module closes the last gap: that the unpinned request
really is re-ranked instead of landing back on the same dead model.

That matters because ``provider_model`` is implemented by collapsing the
candidate list to one tuple (``options = [provider_model]``). If the unpinned
retry still ended up on the same rate-limited model, the retry would be
theatre — the 2026-09-10 incident (OpenRouter 429 on ``qwen/qwen3.7-flash``)
would recur with one wasted extra round trip.

Harness mirrors ``tests/unit/llm/test_cascade_routing.py``: a fake
``instructor`` module, an ``AwaitableResult``-wrapped ranked list, and a
mocked tenant-plan lookup, so the real routing code runs with no I/O.
"""
from __future__ import annotations

import itertools
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("TESTING", "1")


@pytest.fixture(autouse=True)
def _fake_instructor(monkeypatch):
    """Fake ``instructor`` whose ``from_openai`` records the client it wrapped.

    ``BYOKHandler`` builds each attempt as
    ``instructor.from_openai(self.clients[provider_id])``, so the client
    identity is the ground truth for WHICH provider was selected.
    """
    fake_module = MagicMock()
    attempted: list = []

    def _from_openai(client, **kwargs):
        def _create(**kwargs):
            attempted.append((client, kwargs.get("model")))
            raise RuntimeError(f"provider unavailable for {kwargs.get('model')}")
        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
        )

    fake_module.from_openai.side_effect = _from_openai
    fake_module.Mode = SimpleNamespace(JSON="json")
    monkeypatch.setitem(sys.modules, "instructor", fake_module)

    from core.llm import byok_handler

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
    return attempted


@pytest.fixture(autouse=True)
def _durable_usage_scope(monkeypatch, tmp_path):
    """The rerank paths still use real scoped budget admission.

    These constructor-bypass handlers declare ws-1/t-1. Seed that actual
    scratch authority instead of weakening strict non-default scope checks
    or mocking the durable intent writer.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    import core.database as database
    from core.models import Base, Tenant, Workspace
    from core.spend_aggregation_service import clear_settlement_failure

    engine = create_engine(
        f"sqlite:///{tmp_path / 'pinned-planning-rerank.db'}",
        connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(Tenant(id="t-1", name="Pinned planning test", subdomain="ws-1-tenant"))
        db.add(Workspace(id="ws-1", name="Pinned planning test", tenant_id="t-1"))
        db.commit()
    monkeypatch.setattr(database, "SessionLocal", Session)
    clear_settlement_failure()
    try:
        yield
    finally:
        clear_settlement_failure()
        engine.dispose()


@pytest.fixture(autouse=True)
def _seed_route_catalog(monkeypatch, tmp_path):
    """Give the real route registry a catalog containing both test routes."""
    from core.llm import model_route_registry

    catalog = model_route_registry.ProviderModelCatalog(
        path=str(tmp_path / "catalog.json")
    )
    for provider, model in (
        ("openrouter", "qwen/qwen3.7-flash"),
        ("openai", "gpt-4o"),
    ):
        catalog.record_discovery(provider, [model])
    monkeypatch.setattr(model_route_registry, "_CATALOG", catalog)
    return catalog


def _make_handler(options):
    """BYOKHandler skeleton wired to two distinct fake clients."""
    from core.llm.byok_handler import AwaitableResult, BYOKHandler

    openrouter_client = MagicMock(name="openrouter-client")
    openai_client = MagicMock(name="openai-client")
    openrouter_attempt_client = MagicMock(name="openrouter-attempt-client")
    openai_attempt_client = MagicMock(name="openai-attempt-client")
    openrouter_client.with_options.return_value = openrouter_attempt_client
    openai_client.with_options.return_value = openai_attempt_client

    handler = BYOKHandler.__new__(BYOKHandler)
    handler.workspace_id = "ws-1"
    handler.tenant_id = "t-1"
    handler.db_session = MagicMock()
    handler.clients = {"openrouter": openrouter_client, "openai": openai_client}
    handler.async_clients = {}
    handler._local_routes = {}
    handler.env_key_providers = set()
    handler.governance = None
    handler._is_trial_restricted = lambda: False
    handler.byok_manager = MagicMock()
    handler.byok_manager.get_tenant_api_key = MagicMock(return_value=None)

    handler.analyze_query_complexity = MagicMock(return_value=MagicMock(value="standard"))
    handler.get_ranked_providers = MagicMock(return_value=AwaitableResult(list(options)))
    handler.get_context_window = MagicMock(return_value=8000)
    handler.truncate_to_context = MagicMock(side_effect=lambda p, *a, **k: p)
    return handler, openrouter_attempt_client, openai_attempt_client


@pytest.fixture(autouse=True)
def _moa_off(monkeypatch):
    monkeypatch.setattr(
        "core.hallucination_config.is_frontier_model", lambda *a, **k: False
    )
    monkeypatch.setattr(
        "core.hallucination_config.get_frontier_model_for_provider",
        lambda *a, **k: "gpt-4o",
    )
    monkeypatch.setattr(
        "core.hallucination_config.is_moa_enabled", lambda *a, **k: False
    )


@pytest.mark.asyncio
async def test_pinned_attempt_uses_only_the_pinned_provider(
    monkeypatch, _fake_instructor
):
    handler, or_client, _oa_client = _make_handler(
        [("openrouter", "qwen/qwen3.7-flash"), ("openai", "gpt-4o")]
    )
    await handler.generate_structured_response(
        prompt="plan",
        system_instruction="json",
        response_model=object,
        provider_model=("openrouter", "qwen/qwen3.7-flash"),
        strict_pin=True,
    )

    assert _fake_instructor, "pinned call never reached a provider"
    assert all(c is or_client for c, _ in _fake_instructor), (
        "a pinned call must not try other providers"
    )


@pytest.mark.asyncio
async def test_unpinned_retry_reaches_the_ranked_alternative(
    monkeypatch, _fake_instructor
):
    """The retry must land on the OTHER provider, not the dead pinned one."""
    handler, _or_client, oa_client = _make_handler([("openai", "gpt-4o")])
    await handler.generate_structured_response(
        prompt="plan",
        system_instruction="json",
        response_model=object,
        exclude_provider_model=("openrouter", "qwen/qwen3.7-flash"),
    )

    assert _fake_instructor, "unpinned call never reached a provider"
    assert any(c is oa_client for c, _ in _fake_instructor), (
        "unpinned call must route to the ranked provider"
    )
    assert all(
        m != "qwen/qwen3.7-flash" for _, m in _fake_instructor
    ), "unpinned call must not re-select the dead pinned model"


@pytest.mark.asyncio
async def test_ordinary_pin_tries_requested_route_then_sweeps_alternative(
    monkeypatch, _fake_instructor
):
    """A non-strict pin tries the requested route first, then sweeps."""
    handler, or_client, oa_client = _make_handler(
        [("openrouter", "qwen/qwen3.7-flash"), ("openai", "gpt-4o")]
    )
    await handler.generate_structured_response(
        prompt="plan",
        system_instruction="json",
        response_model=object,
        provider_model=("openrouter", "qwen/qwen3.7-flash"),
    )

    assert _fake_instructor, "ordinary pinned call never reached a provider"
    first_client, first_model = _fake_instructor[0]
    assert first_client is or_client, (
        "a non-strict pin must try the requested route first"
    )
    assert first_model == "qwen/qwen3.7-flash", (
        "a non-strict pin must try the requested model first"
    )
    assert any(c is oa_client for c, _ in _fake_instructor), (
        "a non-strict pin must sweep an alternative after the requested route fails"
    )
