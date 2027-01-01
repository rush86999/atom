# -*- coding: utf-8 -*-
"""Scope-correct pin gating (owner-approved repair 2026-10-18).

The pin gate must resolve the SAME (workspace, tenant) handler the
structured dispatch will use. Providers registered through BYOK live in
scoped handlers; gating against the service's unscoped constructor
handler silently dropped the declared pin in live attempt 7, and the
unpinned fallback dispatched a different model to a different gateway.

Fakes only — no provider calls, no network.
"""
from __future__ import annotations

import asyncio

from core.llm import pinned_planning as pp


class _FakeHandler:
    def __init__(self, clients):
        self.clients = dict(clients)


class _FakeService:
    """Models LLMService._get_handler semantics for these tests:

    - no scope named -> the service's own (startup) handler;
    - a named scope -> its scoped handler, or ``None`` when unresolved
      (never the startup handler — a named scope cannot borrow another).
    """

    def __init__(self, startup=None, scoped=None, unresolved=()):
        self._startup = startup
        self._scoped = dict(scoped or {})
        self._unresolved = set(unresolved)
        self.scope_calls = []

    def _get_handler(self, workspace_id=None, tenant_id=None):
        self.scope_calls.append((workspace_id, tenant_id))
        if workspace_id is None and tenant_id is None:
            return self._startup
        key = (workspace_id, tenant_id)
        if key in self._unresolved:
            return None
        return self._scoped.get(key)


def _stub():
    return object()


def test_startup_lacks_provider_requested_workspace_has_it_pin_retained():
    service = _FakeService(
        startup=_FakeHandler({}),
        scoped={("ws-a", "t1"): _FakeHandler({"opencode-go": _stub()})})
    pin = pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro",
        workspace_id="ws-a", tenant_id="t1")
    assert pin == {"provider_model": ("opencode-go", "deepseek-v4-pro")}
    assert service.scope_calls[-1] == ("ws-a", "t1")


def test_startup_has_provider_requested_workspace_lacks_it_pin_refused():
    service = _FakeService(
        startup=_FakeHandler({"opencode-go": _stub()}),
        scoped={("ws-b", "t1"): _FakeHandler({})})
    assert pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro",
        workspace_id="ws-b", tenant_id="t1") == {}
    # Callers WITHOUT request scope keep the established behavior
    # byte-identically (the unscoped startup handler still decides).
    assert pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro") == {
            "provider_model": ("opencode-go", "deepseek-v4-pro")}
    assert service.scope_calls == [("ws-b", "t1"), (None, None)]


def test_two_overlapping_workspaces_retain_their_respective_scopes():
    service = _FakeService(
        startup=_FakeHandler({}),
        scoped={("ws-a", "t1"): _FakeHandler({"opencode-go": _stub()}),
                ("ws-b", "t1"): _FakeHandler({})})
    assert pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro",
        workspace_id="ws-a", tenant_id="t1") != {}
    assert pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro",
        workspace_id="ws-b", tenant_id="t1") == {}
    assert service.scope_calls == [("ws-a", "t1"), ("ws-b", "t1")]


def test_unresolved_scope_cannot_borrow_another_handler():
    service = _FakeService(
        startup=_FakeHandler({"opencode-go": _stub()}),
        unresolved=[("ws-gone", "t1")])
    assert pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro",
        workspace_id="ws-gone", tenant_id="t1") == {}
    # The gate consulted ONLY the named scope — never the startup handler.
    assert service.scope_calls == [("ws-gone", "t1")]


def test_local_only_policy_still_blocks_cloud_pins(monkeypatch):
    service = _FakeService(
        startup=_FakeHandler({}),
        scoped={("ws-a", "t1"): _FakeHandler({"opencode-go": _stub()})})
    import core.llm.byok_handler as byok

    monkeypatch.setattr(byok, "_local_only_blocks_provider",
                        lambda provider, *a, **k: True)
    assert pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro",
        workspace_id="ws-a", tenant_id="t1") == {}
    monkeypatch.setattr(byok, "_local_only_blocks_provider",
                        lambda provider, *a, **k: False)
    assert pp.build_provider_model_pin(
        service, "opencode-go", "deepseek-v4-pro",
        workspace_id="ws-a", tenant_id="t1") != {}


def test_unpinned_fallback_behavior_unchanged():
    class _Service:
        def __init__(self):
            self.calls = []

        async def generate_structured_response(self, **kwargs):
            self.calls.append(dict(kwargs))
            if kwargs.get("provider_model"):
                return None  # pinned attempt yields nothing
            return {"ok": True}

    # No pin -> exactly one unpinned call, scope forwarded.
    svc = _Service()
    result = asyncio.run(pp.pinned_structured_call(
        svc, prompt="p", response_model=dict,
        system_instruction="s", log_label="test",
        call_kwargs={}, workspace_id="ws-a", tenant_id="t1"))
    assert result == {"ok": True}
    assert len(svc.calls) == 1
    assert "provider_model" not in svc.calls[0]
    assert svc.calls[0]["workspace_id"] == "ws-a"
    assert svc.calls[0]["tenant_id"] == "t1"

    # Failed pin -> one unpinned retry that EXCLUDES the failed pin.
    svc2 = _Service()
    result2 = asyncio.run(pp.pinned_structured_call(
        svc2, prompt="p", response_model=dict,
        system_instruction="s", log_label="test",
        call_kwargs={"provider_model": ("opencode-go", "deepseek-v4-pro")},
        workspace_id="ws-a", tenant_id="t1"))
    assert result2 == {"ok": True}
    assert len(svc2.calls) == 2
    assert svc2.calls[0]["provider_model"] == (
        "opencode-go", "deepseek-v4-pro")
    assert "provider_model" not in svc2.calls[1]
    assert svc2.calls[1]["exclude_provider_model"] == (
        "opencode-go", "deepseek-v4-pro")
    assert svc2.calls[1]["workspace_id"] == "ws-a"


def test_resolve_pinned_provider_model_threads_scope(monkeypatch):
    service = _FakeService(
        startup=_FakeHandler({}),
        scoped={("ws-a", "t1"): _FakeHandler({"opencode-go": _stub()})})
    # Expired legacy "provider:model" form, scoped.
    monkeypatch.setenv("ATOM_TEST_PIN", "opencode-go:deepseek-v4-pro")
    assert pp.resolve_pinned_provider_model(
        service, "ATOM_TEST_PIN", "",
        workspace_id="ws-a", tenant_id="t1") == {
            "provider_model": ("opencode-go", "deepseek-v4-pro")}
    assert pp.resolve_pinned_provider_model(
        service, "ATOM_TEST_PIN", "",
        workspace_id="ws-other", tenant_id="t1") == {}
    # Bare model with a fallback provider, scoped.
    monkeypatch.setenv("ATOM_TEST_PIN2", "deepseek-v4-pro")
    assert pp.resolve_pinned_provider_model(
        service, "ATOM_TEST_PIN2", "", provider="opencode-go",
        workspace_id="ws-a", tenant_id="t1") == {
            "provider_model": ("opencode-go", "deepseek-v4-pro")}
    assert pp.resolve_pinned_provider_model(
        service, "ATOM_TEST_PIN2", "", provider="opencode-go") == {}


def test_plan_structured_threads_turn_scope_into_the_gate(monkeypatch):
    """The canvas planner's pin gate receives the turn's workspace/tenant
    (the same scope the dispatch receives)."""
    from core import chat_canvas_editor as cce

    monkeypatch.setenv("ATOM_ASYNC_EDIT_PLAN_MODEL",
                       "opencode-go/deepseek-v4-pro")
    recorded = {}

    def _gate(llm_service, provider, model, **kwargs):
        recorded["call"] = (provider, model, kwargs)
        return {}

    monkeypatch.setattr(pp, "build_provider_model_pin", _gate)

    class _Svc:
        async def generate_structured_response(self, **kwargs):
            return None

    asyncio.run(cce._plan_structured(
        _Svc(), prompt="x", response_model=dict,
        system_instruction="s", message="m",
        workspace_id="ws-a", tenant_id="t1"))
    assert recorded["call"] == (
        "opencode-go", "deepseek-v4-pro",
        {"workspace_id": "ws-a", "tenant_id": "t1"})


# ---------------------------------------------------------------------------
# Implicit default pin vs. the provider catalogue
# ---------------------------------------------------------------------------

def _install_catalog(monkeypatch, tmp_path, *, provider="opencode-go",
                     served=None, freshness_seconds=3600):
    from core.llm import model_route_registry as registry

    catalog = registry.ProviderModelCatalog(
        path=str(tmp_path / "provider_model_catalog.json"),
        freshness_seconds=freshness_seconds)
    if served is not None:
        catalog.record_discovery(provider, served)
    monkeypatch.setattr(registry, "_CATALOG", catalog)
    return catalog


def _pinnable_service(provider="opencode-go"):
    return _FakeService(startup=_FakeHandler({provider: _stub()}))


def test_implicit_default_fresh_served_pin_retained(monkeypatch, tmp_path):
    _install_catalog(monkeypatch, tmp_path, served=["served-model"])
    monkeypatch.delenv("ATOM_TEST_DEFAULT_PIN", raising=False)
    assert pp.resolve_pinned_provider_model(
        _pinnable_service(), "ATOM_TEST_DEFAULT_PIN", "served-model",
        provider="opencode-go") == {
            "provider_model": ("opencode-go", "served-model")}


def test_implicit_default_fresh_missing_pin_skipped(monkeypatch, tmp_path):
    _install_catalog(monkeypatch, tmp_path, served=["served-model"])
    monkeypatch.delenv("ATOM_TEST_DEFAULT_PIN", raising=False)
    assert pp.resolve_pinned_provider_model(
        _pinnable_service(), "ATOM_TEST_DEFAULT_PIN", "missing-model",
        provider="opencode-go") == {}


def test_implicit_default_stale_missing_pin_retained(monkeypatch, tmp_path):
    _install_catalog(monkeypatch, tmp_path, served=["served-model"],
                     freshness_seconds=-1)
    monkeypatch.delenv("ATOM_TEST_DEFAULT_PIN", raising=False)
    assert pp.resolve_pinned_provider_model(
        _pinnable_service(), "ATOM_TEST_DEFAULT_PIN", "missing-model",
        provider="opencode-go") == {
            "provider_model": ("opencode-go", "missing-model")}


def test_implicit_default_unknown_catalogue_pin_retained(monkeypatch, tmp_path):
    _install_catalog(monkeypatch, tmp_path, served=None)
    monkeypatch.delenv("ATOM_TEST_DEFAULT_PIN", raising=False)
    assert pp.resolve_pinned_provider_model(
        _pinnable_service(), "ATOM_TEST_DEFAULT_PIN", "missing-model",
        provider="opencode-go") == {
            "provider_model": ("opencode-go", "missing-model")}


def test_implicit_default_catalogue_error_pin_retained(monkeypatch, tmp_path):
    from core.llm import model_route_registry as registry

    _install_catalog(monkeypatch, tmp_path, served=["served-model"])
    monkeypatch.delenv("ATOM_TEST_DEFAULT_PIN", raising=False)

    def _raise(*args, **kwargs):
        raise RuntimeError("catalogue unavailable")

    monkeypatch.setattr(registry, "evaluate_route", _raise)
    assert pp.resolve_pinned_provider_model(
        _pinnable_service(), "ATOM_TEST_DEFAULT_PIN", "served-model",
        provider="opencode-go") == {
            "provider_model": ("opencode-go", "served-model")}


def test_explicit_env_pin_overrides_fresh_missing_catalogue(
        monkeypatch, tmp_path):
    _install_catalog(monkeypatch, tmp_path, served=["served-model"])
    monkeypatch.setenv("ATOM_TEST_EXPLICIT_PIN",
                       "opencode-go:explicit-model")
    assert pp.resolve_pinned_provider_model(
        _pinnable_service(), "ATOM_TEST_EXPLICIT_PIN", "served-model",
        provider="opencode-go") == {
            "provider_model": ("opencode-go", "explicit-model")}


# ---------------------------------------------------------------------------
# Employee required exact model contract
# ---------------------------------------------------------------------------

class _StructuredFakeService:
    def __init__(self, outcomes):
        self.calls = []
        self._outcomes = outcomes

    async def generate_structured_response(self, **kwargs):
        index = len(self.calls)
        self.calls.append(dict(kwargs))
        outcomes = self._outcomes
        outcome = outcomes[index] if isinstance(outcomes, list) else outcomes
        if callable(outcome):
            outcome = outcome(kwargs)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _require_model_env(monkeypatch, provider_model):
    monkeypatch.setenv("ATOM_EMPLOYEE_REQUIRE_MODEL", "1")
    if provider_model is None:
        monkeypatch.delenv("ATOM_EMPLOYEE_PROVIDER_MODEL", raising=False)
    else:
        monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", provider_model)


def _employee_call(service, *, call_kwargs=None, strict_pin=False,
                   employee_planning=True, failure_capture=None,
                   attempt_observer=None):
    return asyncio.run(pp.pinned_structured_call(
        service, prompt="p", response_model=dict,
        system_instruction="s", log_label="employee test",
        call_kwargs=call_kwargs, strict_pin=strict_pin,
        employee_planning=employee_planning,
        failure_capture=failure_capture,
        attempt_observer=attempt_observer))


def test_employee_required_model_exact_pin_forces_strict(monkeypatch):
    _require_model_env(
        monkeypatch, " openrouter : meta/llama:free ")
    service = _StructuredFakeService([{"ok": True}])
    failure = {}
    events = []
    result = _employee_call(
        service,
        call_kwargs={
            "provider_model": ("openrouter", "meta/llama:free")},
        strict_pin=False,
        failure_capture=failure,
        attempt_observer=lambda event, **fields: events.append(
            (event, fields.get("route"))))
    assert result == {"ok": True}
    assert len(service.calls) == 1
    assert service.calls[0]["provider_model"] == (
        "openrouter", "meta/llama:free")
    assert service.calls[0]["strict_pin"] is True
    assert failure["kind"] is None
    assert events == [("dispatch", "pinned"), ("parsed", "pinned")]


def test_employee_required_model_failure_has_no_unpinned_retry(monkeypatch):
    _require_model_env(monkeypatch, "opencode-go:required-model")
    for outcome in (None, RuntimeError("pinned route failed")):
        service = _StructuredFakeService([outcome, {"unpinned": True}])
        failure = {}
        result = _employee_call(
            service,
            call_kwargs={
                "provider_model": ("opencode-go", "required-model")},
            strict_pin=False,
            failure_capture=failure)
        assert result is None
        assert len(service.calls) == 1
        assert service.calls[0]["provider_model"] == (
            "opencode-go", "required-model")
        assert service.calls[0]["strict_pin"] is True
        assert "exclude_provider_model" not in service.calls[0]
        assert "kind" in failure


def test_employee_required_model_conflicting_pin_is_configuration_error(
        monkeypatch):
    _require_model_env(monkeypatch, "opencode-go:required-model")
    service = _StructuredFakeService([{"ok": True}])
    failure = {}
    events = []
    result = _employee_call(
        service,
        call_kwargs={
            "provider_model": ("opencode-go", "different-model")},
        strict_pin=False,
        failure_capture=failure,
        attempt_observer=lambda event, **fields: events.append(
            (event, fields.get("route"), fields.get("attempt"))))
    assert result is None
    assert service.calls == []
    assert failure["kind"] == "no_suitable_configured_model"
    assert "does not match" in failure["detail"]
    assert "required-model" not in failure["detail"]
    assert events == [("no_result", "pinned", 0)]


def test_employee_required_model_malformed_env_is_configuration_error(
        monkeypatch):
    _require_model_env(monkeypatch, "opencode-go")
    for raw in ("no-colon", "opencode-go:", ":required-model", " : "):
        monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", raw)
        service = _StructuredFakeService([{"ok": True}])
        failure = {}
        result = _employee_call(
            service,
            call_kwargs={
                "provider_model": ("opencode-go", "required-model")},
            failure_capture=failure)
        assert result is None
        assert service.calls == []
        assert failure["kind"] == "no_suitable_configured_model"
        assert "malformed" in failure["detail"]


def _stub_route_attribution(monkeypatch):
    import sys
    import types

    module = types.ModuleType("core.llm.model_provenance")
    seen = {"mode": None, "requested_route": None, "routing_error": None}

    def _attribution():
        error = None
        if seen["routing_error"] is not None:
            code, detail = seen["routing_error"]
            error = {"code": code, "detail": detail}
        return {
            "mode": seen["mode"],
            "requested_route": seen["requested_route"],
            "error": error,
        }

    module.clear_route_attribution = lambda: None
    module.clear_routing_error = lambda: None
    module.get_route_attribution = _attribution
    module.set_requested_route = (
        lambda provider, model: seen.__setitem__(
            "requested_route", (provider, model)))
    module.set_route_mode = (
        lambda mode: seen.__setitem__("mode", mode))
    module.set_routing_error = (
        lambda code, detail: seen.__setitem__(
            "routing_error", (code, detail)))
    module.set_routing_profile = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, "core.llm.model_provenance", module)
    return seen


def test_employee_required_model_config_errors_keep_pin_failed_and_safe_kind(
        monkeypatch):
    cases = [
        ("opencode-go:required-model",
         {"provider_model": 123},
         "does not match", None),
        ("opencode-go:required-model",
         {"provider_model": ("opencode-go", "different-model")},
         "does not match", ("opencode-go", "different-model")),
        ("opencode-go",
         {"provider_model": ("opencode-go", "required-model")},
         "malformed", ("opencode-go", "required-model")),
        (None,
         {"provider_model": ("opencode-go", "required-model")},
         "missing", ("opencode-go", "required-model")),
        ("opencode-go:required-model",
         None,
         "absent", None),
    ]
    for raw, call_kwargs, phrase, requested in cases:
        _require_model_env(monkeypatch, raw)
        provenance = _stub_route_attribution(monkeypatch)
        service = _StructuredFakeService([{"ok": True}])
        failure = {}
        result = _employee_call(
            service, call_kwargs=call_kwargs, failure_capture=failure)
        assert result is None
        assert service.calls == []
        assert failure["kind"] == "no_suitable_configured_model"
        assert phrase in failure["detail"]
        assert "required-model" not in failure["detail"]
        assert "opencode-go" not in failure["detail"]
        assert provenance["mode"] == "pinned"
        assert provenance["requested_route"] == requested
        assert provenance["routing_error"][0] == "pin_failed"
        assert "required-model" not in provenance["routing_error"][1]


def test_employee_required_model_missing_env_and_absent_pin_fail(
        monkeypatch):
    _require_model_env(monkeypatch, None)
    service = _StructuredFakeService([{"ok": True}])
    failure = {}
    result = _employee_call(
        service,
        call_kwargs={"provider_model": ("opencode-go", "required-model")},
        failure_capture=failure)
    assert result is None
    assert service.calls == []
    assert failure["kind"] == "no_suitable_configured_model"
    assert "missing" in failure["detail"]

    _require_model_env(monkeypatch, "opencode-go:required-model")
    service = _StructuredFakeService([{"ok": True}])
    failure = {}
    result = _employee_call(
        service, call_kwargs=None, failure_capture=failure)
    assert result is None
    assert service.calls == []
    assert failure["kind"] == "no_suitable_configured_model"
    assert "absent" in failure["detail"]


def test_employee_required_model_disabled_keeps_historical_fallback(
        monkeypatch):
    monkeypatch.setenv("ATOM_EMPLOYEE_REQUIRE_MODEL", "0")
    monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL",
                       "opencode-go:required-model")
    service = _StructuredFakeService([None, {"fallback": True}])
    result = _employee_call(
        service,
        call_kwargs={
            "provider_model": ("opencode-go", "other-model")})
    assert result == {"fallback": True}
    assert len(service.calls) == 2
    assert service.calls[0]["provider_model"] == (
        "opencode-go", "other-model")
    assert "strict_pin" not in service.calls[0]
    assert "provider_model" not in service.calls[1]
    assert service.calls[1]["exclude_provider_model"] == (
        "opencode-go", "other-model")


def test_employee_required_model_does_not_affect_unrelated_call(monkeypatch):
    _require_model_env(monkeypatch, "opencode-go:required-model")
    service = _StructuredFakeService([None, {"fallback": True}])
    result = _employee_call(
        service,
        call_kwargs={
            "provider_model": ("opencode-go", "different-model")},
        strict_pin=None,
        employee_planning=False)
    assert result == {"fallback": True}
    assert len(service.calls) == 2
    assert service.calls[0]["provider_model"] == (
        "opencode-go", "different-model")
    assert "strict_pin" not in service.calls[0]
    assert "provider_model" not in service.calls[1]
    assert service.calls[1]["exclude_provider_model"] == (
        "opencode-go", "different-model")


# ---------------------------------------------------------------------------
# Real employee planning callers honour the required-model contract
# ---------------------------------------------------------------------------

def _employee_planning_fixture():
    """Minimal real employee proposal/adaptation inputs for one fresh run."""
    from core.employee_proposal import build_employee_context

    context = build_employee_context(
        objective="Review the supplier quote for INV-1001",
        employee_id="employee-1",
        workspace_id="ws-a",
        tenant_id="t1",
    )
    assignment = {
        "assignment_id": "assignment-1",
        "plan_revision": 1,
        "status": "active",
        "steps": [],
        "sources": [],
        "deliverables": [],
    }
    observations = [{
        "observation_id": "obs-quote-read",
        "kind": "evidence_result",
        "subject_id": "source-quote",
        "resource_id": "source-quote",
        "step_id": "read-1",
        "reason": "The quote source read completed.",
    }]
    return context, observations, assignment


def test_propose_employee_work_missing_required_model_env_no_dispatch(
        monkeypatch):
    _require_model_env(monkeypatch, None)
    from core.employee_proposal import propose_employee_work

    context, _, _ = _employee_planning_fixture()
    service = _StructuredFakeService([{"unexpected": "dispatch"}])
    result = asyncio.run(propose_employee_work(
        context,
        llm_service=service,
        provider_model=("opencode-go", "required-model"),
    ))
    assert service.calls == []
    assert result["source"] == "deterministic"
    assert result["technical_fallback"] is True


def test_propose_adaptation_missing_required_model_env_no_dispatch(
        monkeypatch):
    _require_model_env(monkeypatch, None)
    from core.employee_adaptation import propose_adaptation

    context, observations, assignment = _employee_planning_fixture()
    service = _StructuredFakeService([
        {"decision": "retain", "reason": "unexpected dispatch"},
    ])
    result = asyncio.run(propose_adaptation(
        context,
        observations,
        assignment=assignment,
        llm_service=service,
        provider_model=("opencode-go", "required-model"),
    ))
    assert service.calls == []
    assert result["source"] == "deterministic"
    assert result["technical_fallback"] is True


def test_propose_employee_work_required_model_failure_no_unpinned_retry(
        monkeypatch):
    _require_model_env(monkeypatch, "opencode-go:required-model")
    from core.employee_proposal import propose_employee_work

    context, _, _ = _employee_planning_fixture()
    for outcome in (None, RuntimeError("pinned route failed")):
        service = _StructuredFakeService([outcome, {"unpinned": True}])
        result = asyncio.run(propose_employee_work(
            context,
            llm_service=service,
            provider_model=("opencode-go", "required-model"),
        ))
        assert result["source"] == "deterministic"
        assert result["technical_fallback"] is True
        assert len(service.calls) == 1
        assert service.calls[0]["provider_model"] == (
            "opencode-go", "required-model")
        assert service.calls[0]["strict_pin"] is True
        assert "exclude_provider_model" not in service.calls[0]


def test_propose_adaptation_required_model_failure_no_unpinned_retry(
        monkeypatch):
    _require_model_env(monkeypatch, "opencode-go:required-model")
    from core.employee_adaptation import propose_adaptation

    for outcome in (None, RuntimeError("pinned route failed")):
        context, observations, assignment = _employee_planning_fixture()
        service = _StructuredFakeService([outcome, {"unpinned": True}])
        result = asyncio.run(propose_adaptation(
            context,
            observations,
            assignment=assignment,
            llm_service=service,
            provider_model=("opencode-go", "required-model"),
        ))
        assert result["source"] == "deterministic"
        assert result["technical_fallback"] is True
        assert len(service.calls) == 1
        assert service.calls[0]["provider_model"] == (
            "opencode-go", "required-model")
        assert service.calls[0]["strict_pin"] is True
        assert "exclude_provider_model" not in service.calls[0]
