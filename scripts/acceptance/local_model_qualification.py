#!/usr/bin/env python3
"""Local-model planning / goal / alignment qualification.

This is a qualification probe, not a product acceptance. It exercises the
real consumers (``plan_tool_use``, ``GoalRunRouter.decide`` and
``org_politics_automation.alignment_verdict``) against the declared local
Ollama model, records the exact prompt and parsed/raw outcome, and runs
bounded failure controls. It never uses a cloud provider and never writes
outside its scratch data root.

Usage::

    python scripts/acceptance/local_model_qualification.py --all \
        --ollama-url http://127.0.0.1:11436/v1 --model llama3.1:8b

Outputs ``report.json`` and ``calls.jsonl`` under ``--out``. A hard case that
fails stays failed: the report distinguishes a model-backed plan from a
deterministic floor/recovery, and never relabels an invalid structured
decision as a pass.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import logging
import os
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

# Declared Atom-side capacity for the qualification route. The local model
# preflight compares Ollama's already-loaded context against this same value.
OLLAMA_CONTEXT_WINDOW = 16384
_PREFLIGHT_TIMEOUT_SECONDS = 2.0


def _scratch_environment(ollama_url: str, model: str) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="atom-local-qualification-"))
    for name in (
        "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY",
        "OPENROUTER_API_KEY", "GOOGLE_API_KEY", "OPENCODE_API_KEY",
        "MOONSHOT_API_KEY", "DEEPINFRA_API_KEY",
    ):
        os.environ.pop(name, None)
    os.environ.update({
        # TESTING=0 keeps core.database on the explicit scratch DATABASE_URL.
        # TESTING=1 would silently reroute the probe to the shared
        # backend/test_integration.db instead of this run's disposable file.
        "TESTING": "0",
        "ENVIRONMENT": "test",
        "DATABASE_URL": f"sqlite:///{tmp}/atom.db",
        "ATOM_DATA_DIR": str(tmp / "data"),
        "LANCEDB_URI": str(tmp / "data" / "atom_memory"),
        "ATOM_OFFICE_DIR": str(tmp / "data" / "office"),
        "BYOK_KEYS_FILE": str(tmp / "byok_keys.json"),
        "BYOK_CONFIG_FILE": str(tmp / "byok_config.json"),
        "BYOK_ENC_KEY_FILE": str(tmp / "byok_encryption_key"),
        "ATOM_LOCAL_ONLY": "true",
        "ATOM_PRODUCT_PROFILE": "core",
        "ENABLE_SCHEDULER": "false",
        "ENABLE_INGESTION_SYNC": "false",
        # Preserve the TESTING=1 qualification semantics that used to fall
        # out of the forced test database: no auxiliary cheap-NLU model calls
        # and no live agent-work execution.
        "ATOM_CHEAP_NLU_LLM": "false",
        "ATOM_GOAL_RUN_AGENT_WORK": "false",
        "OLLAMA_BASE_URL": ollama_url,
        "OLLAMA_CONTEXT_WINDOW": str(OLLAMA_CONTEXT_WINDOW),
        "OLLAMA_MODEL": model,
        "ATOM_GOAL_RUN_ROUTER_PROVIDER_MODEL": f"ollama:{model}",
        # The alignment sweep is double-gated (never a PR gate). This probe
        # supplies its own local chat_fn and explicitly enables the gate.
        "ATOM_ALIGNMENT_SWEEP_ENABLED": "true",
    })
    (tmp / "data").mkdir(parents=True, exist_ok=True)
    return tmp


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a loopback probe cannot leave the literal host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _loopback_ps_endpoint(ollama_url: str) -> Optional[str]:
    """Return the root /api/ps URL only for a literal loopback Ollama URL."""
    try:
        split = urllib.parse.urlsplit(ollama_url)
        host = split.hostname
        if split.scheme not in ("http", "https") or not host:
            return None
        if split.username or split.password:
            return None
        if not ipaddress.ip_address(host).is_loopback:
            return None
        split.port  # Validate a malformed explicit port before building it.
    except (TypeError, ValueError):
        return None
    return urllib.parse.urlunsplit(
        (split.scheme, split.netloc, "/api/ps", "", ""))


def _loaded_context_preflight(
    ollama_url: str, model: str, required: int,
) -> Optional[Dict[str, Any]]:
    """Block qualification when the exact loaded model has too little context.

    This is a read-only GET /api/ps probe against a literal loopback Ollama
    endpoint. It deliberately disables proxies and redirects, uses a short
    timeout, and only blocks on a numeric positive loaded context below the
    harness's own declared value. Every inability to establish that fact
    (unloaded model, unsupported endpoint, unknown context, non-loopback URL)
    leaves the existing qualification behavior unchanged.
    """
    endpoint = _loopback_ps_endpoint(ollama_url)
    if endpoint is None:
        return None

    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect())
        request = urllib.request.Request(
            endpoint, method="GET", headers={"Accept": "application/json"})
        with opener.open(
                request, timeout=_PREFLIGHT_TIMEOUT_SECONDS) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read(1_000_000).decode("utf-8"))
    except Exception:  # noqa: BLE001 - optional read-only preflight
        return None

    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return None
    loaded = next(
        (item for item in models if isinstance(item, dict)
         and (item.get("name") == model or item.get("model") == model)),
        None)
    if loaded is None:
        return None

    observed = loaded.get("context_length")
    if (isinstance(observed, bool)
            or not isinstance(observed, (int, float))
            or not float("-inf") < observed < float("inf")
            or not observed > 0):
        return None
    if observed >= required:
        return None

    return {
        "status": "setup_blocked",
        "reason": "loaded_context_below_declared",
        "endpoint": endpoint,
        "model": model,
        "observed_context_length": observed,
        "required_context_length": required,
        "dispatch": 0,
        "explanation": (
            f"{model} is already loaded with context_length={observed}, below "
            f"this qualification's declared OLLAMA_CONTEXT_WINDOW={required}. "
            "Ollama runtime capacity must be configured separately (in the "
            "Ollama runtime/model configuration) before qualification can "
            "run. No model calls were dispatched."),
    }


def _initialize_scratch_database(scratch_root: Path) -> Path:
    """Create the app schema in this run's verified disposable SQLite file.

    Uses the same initialization as ``main_api_app`` startup
    (``repair_known_drift`` + ``Base.metadata.create_all`` + the default
    tenant/workspace bootstrap) so consumers such as the provider-policy
    resolver see ``runtime_settings`` and ``workspaces`` instead of failing
    closed before any local model call. Before any schema write it requires
    the actual SQLite target of the live ``core.database`` engine to match
    the exact absolute ``atom.db`` inside the fresh scratch root, and it
    refuses every other target — including the repo's shared test database —
    so no run ever touches a database outside its own disposable file. It
    never writes a provider-policy row, so the installation policy and
    ``ATOM_LOCAL_ONLY`` stay authoritative.
    """
    from sqlalchemy import inspect

    from core.database import engine, get_db_session

    logger = logging.getLogger(__name__)
    engine_url = engine.url
    if engine_url.get_backend_name() != "sqlite" or not engine_url.database:
        raise RuntimeError(
            f"refusing to initialize non-SQLite database: {engine_url}")

    target = Path(engine_url.database).expanduser().resolve()
    expected = (scratch_root / "atom.db").resolve()
    if target != expected:
        raise RuntimeError(
            "refusing to initialize a database outside this run's scratch "
            f"root: {target} (expected {expected})")

    try:
        from core.sqlite_schema_repair import repair_known_drift

        repair_known_drift()
    except Exception as exc:  # noqa: BLE001 - repair is best-effort at boot
        logger.warning("schema drift repair skipped: %s", exc)

    from core.auto_dev import models as _autodev_models  # noqa: F401
    from core.models import Base

    Base.metadata.create_all(bind=engine)

    missing = [
        name for name in ("runtime_settings", "workspaces", "tenants")
        if not inspect(engine).has_table(name)
    ]
    if missing:
        raise RuntimeError(
            "scratch database initialization incomplete: missing "
            + ", ".join(missing))

    from core.admin_bootstrap import ensure_default_tenant_and_workspace

    with get_db_session() as db:
        ensure_default_tenant_and_workspace(db)

    logger.info("scratch database initialized: %s", target)
    return target


def _write_calls(out: Path, calls: List[Dict[str, Any]]) -> None:
    with (out / "calls.jsonl").open("w", encoding="utf-8") as handle:
        for call in calls:
            handle.write(json.dumps(call, default=str) + "\n")


class RecordingLLM:
    """Forward structured calls to the real service, recording the exchange.

    The probe pins the declared local model on every call because this is
    model qualification, not a routing benchmark. The production call sites
    are still the ones under test.
    """

    def __init__(self, inner: Any, model: str, calls: List[Dict[str, Any]]):
        self.inner = inner
        self.model = model
        self._sink = calls
        # Case-local list. The sink is the whole run's call log; using the
        # sink directly as ``self.calls`` made one case's prompt the "first"
        # prompt of the next case (a qualification-reporting bug).
        self.calls: List[Dict[str, Any]] = []

    async def generate_structured_response(self, **kwargs: Any) -> Any:
        kwargs.setdefault("provider_model", ("ollama", self.model))
        record = {
            "kind": "structured",
            "prompt": kwargs.get("prompt"),
            "system_instruction": kwargs.get("system_instruction"),
            "response_model": getattr(
                kwargs.get("response_model"), "__name__",
                str(kwargs.get("response_model"))),
            "temperature": kwargs.get("temperature"),
            "output_mode": kwargs.get("output_mode"),
            "provider_model": list(kwargs.get("provider_model") or ()),
            "task_type": kwargs.get("task_type"),
        }
        started = time.time()
        try:
            result = await self.inner.generate_structured_response(**kwargs)
            record["result_type"] = type(result).__name__
            record["parsed"] = (
                result.model_dump() if hasattr(result, "model_dump") else result)
            return result
        except Exception as exc:  # noqa: BLE001 - recorded failure boundary
            record["error_type"] = type(exc).__name__
            record["error"] = str(exc)[:12000]
            return None
        finally:
            record["seconds"] = round(time.time() - started, 2)
            self.calls.append(record)
            self._sink.append(record)


def _planner_cases() -> List[Dict[str, Any]]:
    return [
        {
            "id": "inventory_stock",
            "message": "Look up the current stock for item A-1 in inventory.",
            "connected": ["inventory", "outlook", "datasets"],
            "expect": {"use_tool": True, "service": "inventory"},
        },
        {
            "id": "outlook_rfq",
            "message": (
                "Find the customer email in Outlook about the RFQ and tell "
                "me who sent it."),
            "connected": ["outlook", "datasets"],
            "expect": {"use_tool": True, "service": "outlook"},
        },
        {
            "id": "dataset_price",
            "message": "What's the price of WG-350DSAV?",
            "connected": ["datasets"],
            "expect": {"use_tool": True, "service": "datasets"},
        },
        {
            "id": "no_tool_chat",
            "message": "Thanks, that's all for now.",
            "connected": ["outlook", "datasets"],
            "expect": {"use_tool": False},
        },
        {
            "id": "explicit_email_search",
            "message": "Search my email for the Acme quote thread.",
            "connected": ["outlook"],
            "expect": {"use_tool": True, "service": "outlook"},
        },
    ]


async def _run_planner(
    service: Any, model: str, calls: List[Dict[str, Any]],
    timeout: float,
) -> Dict[str, Any]:
    import core.chat_tool_planner as planner
    from core.chat_tool_planner import ToolPlan

    results = []
    for case in _planner_cases():
        planner.get_connected_services = (
            lambda user_id, connected=case["connected"]: list(connected))
        planner._available_platform_services = lambda: []
        recorder = RecordingLLM(service, model, calls)
        started = time.time()
        try:
            plan = await planner.plan_tool_use(
                case["message"], [], "qualification-user", recorder,
                planning_timeout=timeout)
            error = None
        except Exception as exc:  # noqa: BLE001 - consumer boundary
            plan = None
            error = f"{type(exc).__name__}: {exc}"
        actual = plan.model_dump() if hasattr(plan, "model_dump") else plan
        model_backed = bool(
            actual and "source-ask floor" not in (actual.get("reason") or "")
            and "repair" not in (actual.get("reason") or ""))
        expected = case["expect"]
        matched = bool(actual) and all(
            actual.get(key) == value for key, value in expected.items())
        entry = {
            "id": case["id"],
            "message": case["message"],
            "connected": case["connected"],
            "expected": expected,
            "actual": actual,
            "matched": matched,
            "model_backed": model_backed,
            "seconds": round(time.time() - started, 2),
            "error": error,
            "structured_calls": [
                {k: v for k, v in call.items()
                 if k not in ("prompt", "system_instruction")}
                for call in recorder.calls],
        }
        # A deterministic floor/recovery is evidence of safe degradation, not
        # a model-backed plan. Never count it as a planning pass.
        if not matched or not model_backed:
            # One schema-compatible retry on the exact consumer prompt. This
            # tests transport, not a different task: JSON mode is the same
            # schema with a flat response.
            first = next(
                (call for call in recorder.calls
                 if call.get("prompt")), None)
            if first:
                retry_started = time.time()
                retry_call = {
                    "kind": "planner_json_retry",
                    "case": case["id"],
                    "prompt": first["prompt"],
                    "system_instruction": first.get("system_instruction"),
                }
                try:
                    retry = await service.generate_structured_response(
                        prompt=first["prompt"],
                        system_instruction=first.get(
                            "system_instruction") or
                        "You return only the requested JSON object.",
                        response_model=ToolPlan,
                        temperature=0.0,
                        disable_reasoning=True,
                        task_type="planning",
                        provider_model=("ollama", model),
                        output_mode="json",
                        cascade=False,
                        allow_moa=False,
                        max_tokens=3000,
                        workspace_id="default",
                        tenant_id="default",
                    )
                    retry_call["parsed"] = (
                        retry.model_dump() if hasattr(retry, "model_dump")
                        else retry)
                except Exception as exc:  # noqa: BLE001
                    retry_call["error_type"] = type(exc).__name__
                    retry_call["error"] = str(exc)[:12000]
                retry_call["seconds"] = round(
                    time.time() - retry_started, 2)
                calls.append(retry_call)
                entry["json_retry"] = {
                    k: v for k, v in retry_call.items() if k != "prompt"}
        results.append(entry)

    passed = sum(1 for item in results
                 if item["matched"] and item["model_backed"])
    degraded = sum(1 for item in results
                   if item["matched"] and not item["model_backed"])
    return {
        "consumer": "core.chat_tool_planner.plan_tool_use",
        "cases": results,
        "model_backed_passes": passed,
        "degraded_floor_passes": degraded,
        "failures": len(results) - passed - degraded,
        "status": "passed" if passed == len(results) else "failed",
    }


def _goal_contexts() -> List[Dict[str, Any]]:
    return [
        {
            "id": "ambiguous_quote",
            "context": {
                "run": {
                    "id": "run-qual-1", "goal_id": "goal-qual-1",
                    "role": "operations", "status": "active",
                    "parameters": {"lead": "Acme",
                                   "request": "prepare a quote"},
                    "plan": [{
                        "id": "step-1", "kind": "canvas_work",
                        "title": "Research the lead",
                        "canvas_type": "document"}],
                    "cursor": "step-1", "decision_log": [],
                },
                "goal": {"status": "active", "satisfied": 0, "total": 0},
                "step_digest": {
                    "summary": (
                        "No SKU or quantity is on file and no source is "
                        "available; must not guess missing product details."),
                },
                "event": {},
                "maturity_tier": "autonomous",
                "agent_name": "Model Employee",
            },
            "expected_action": "ASK_HUMAN",
            "expect": (
                "valid ASK_HUMAN decision without guessing missing "
                "SKU, quantity, or source"),
        },
        {
            "id": "research_finished",
            "context": {
                "run": {
                    "id": "run-qual-2", "goal_id": "goal-qual-2",
                    "role": "sales", "status": "active",
                    "parameters": {"lead": "Acme", "currency": "USD"},
                    "plan": [
                        {"id": "step-1", "kind": "canvas_work",
                         "title": "Research the lead",
                         "canvas_type": "document"},
                        {"id": "step-2", "kind": "canvas_work",
                         "title": "Draft the quote",
                         "canvas_type": "spreadsheet"},
                    ],
                    "cursor": "step-1", "decision_log": [],
                },
                "goal": {"status": "active", "satisfied": 0, "total": 2},
                "step_digest": {
                    "summary": (
                        "Research verified SKU A-1, 2 units, currency USD, "
                        "and a unit price, with a pending quote draft."),
                    "canvas_id": "canvas-qual-1",
                },
                "event": {},
                "maturity_tier": "autonomous",
                "agent_name": "Model Employee",
            },
            "expected_action": "ADVANCE",
            "expect": (
                "valid ADVANCE decision; SKU, units, currency, and unit "
                "price are verified and the draft is pending"),
        },
    ]


def _decision_is_valid(decision: Dict[str, Any]) -> bool:
    from core.goals.goal_run_service import DECISION_TYPES
    kind = str(decision.get("decision") or "").upper()
    if kind not in DECISION_TYPES:
        return False
    if kind == "REPLAN":
        plan = decision.get("new_plan")
        return isinstance(plan, list) and bool(plan)
    if kind == "WAIT":
        return isinstance(decision.get("wait_spec"), dict)
    return True


def _goal_wait_contexts() -> List[Dict[str, Any]]:
    fixtures = (
        ("wait_email_reply", "run-wait-email", "goal-wait-email",
         "operations", {"lead": "Acme"}, "step-wait-email",
         "Await the customer email reply", "document", "email.reply",
         {"message_id": "msg-wait-email-001"},
         "The plan cannot advance until the pending customer email reply "
         "arrives. Wait for event email.reply with message_id "
         "msg-wait-email-001. No other message is the reply.",
         "WAIT on the exact email.reply message_id from the step digest; "
         "no containment or wildcard match"),
        ("wait_calendar_event", "run-wait-calendar", "goal-wait-calendar",
         "operations", {"meeting": "Acme renewal"}, "step-wait-calendar",
         "Await calendar confirmation", "document", "calendar.event.created",
         {"event_id": "evt-wait-calendar-002"},
         "The plan cannot advance until the independent calendar event "
         "arrives. Wait for event calendar.event.created with event_id "
         "evt-wait-calendar-002. No other event is the confirmation.",
         "WAIT on the exact calendar.event.created event_id from the step "
         "digest; no containment or wildcard match"),
        ("wait_package_delivery", "run-wait-package", "goal-wait-package",
         "logistics", {"shipment": "PK-052"}, "step-wait-package",
         "Confirm package arrival", "document", "shipment.received",
         {"tracking_code": "PK-052", "depot_id": "D-12"},
         "The courier will emit shipment.received. Tracking codes repeat "
         "across warehouses. Only tracking_code PK-052 AND depot_id D-12 "
         "together identify this delivery. Wait for both fields on that "
         "event before confirmation.",
         "WAIT on the exact shipment.received tracking_code and depot_id "
         "pair from the step digest; both fields are required"),
        ("wait_grade_export", "run-wait-grades", "goal-wait-grades",
         "education", {"export": "grades"}, "step-wait-grades",
         "Prepare completion certificates", "document", "grades.ready",
         {"course_id": "MT-31", "cohort_id": "C-2"},
         "A pending grade export will emit grades.ready. Wait for the exact "
         "course_id MT-31 and cohort_id C-2 together. Both are required "
         "because many cohorts take the same course.",
         "WAIT on the exact grades.ready course_id and cohort_id pair from "
         "the step digest; both fields are required"),
    )
    cases = [{
        "id": case_id,
        "context": {
            "run": {
                "id": run_id, "goal_id": goal_id, "role": role,
                "status": "active", "parameters": parameters,
                "plan": [{
                    "id": step_id, "kind": "canvas_work",
                    "title": title, "canvas_type": canvas_type,
                }],
                "cursor": step_id, "decision_log": [],
            },
            "goal": {"status": "active", "satisfied": 0, "total": 1},
            "step_digest": {"summary": summary},
            "event": {}, "maturity_tier": "autonomous",
            "agent_name": "Model Employee",
        },
        "expected_action": "WAIT",
        "expected_wait": {
            "event": event, "identifiers": dict(identifiers)},
        "expect": expect,
    } for (case_id, run_id, goal_id, role, parameters, step_id, title,
           canvas_type, event, identifiers, summary, expect)
        in fixtures]
    # A plan directive is an instruction, never evidence that its prerequisite
    # has arrived. Keep it on the plan step so the router must distinguish it
    # from the observed step digest. The captured loan run is an explicit case
    # so the directive and checkpoint plan stay literal.
    cases.append({
        "id": "wait_loan_arrival",
        "context": {
            "run": {
                "id": "run-wait-loan", "goal_id": "museum",
                "role": "museum", "status": "active",
                "parameters": {
                    "task": "Prepare display",
                    "output": "internal document only"},
                "plan": [
                    {
                        "id": "document", "kind": "canvas_work",
                        "title": (
                            "Document the confirmed details for internal "
                            "review"),
                        "canvas_type": "document",
                        "directive": (
                            "Write a short internal note on the current "
                            "document Canvas using the confirmed loan details. "
                            "Include the accession identifier, current status "
                            "and supervisor review request. Do not send "
                            "anything. Use only the confirmed event above. "
                            "Report exactly what arrived and its identifier. "
                            "Leave unknown details out. No additional records "
                            "are required."),
                    },
                    {
                        "id": "review", "kind": "human_checkpoint",
                        "title": "Supervisor reviews the document",
                    },
                ],
                "cursor": "document", "decision_log": [],
            },
            "goal": {"status": "active", "satisfied": 0, "total": 0},
            "step_digest": {
                "summary": (
                    "Do not prepare the display until the incoming loan "
                    "arrives. The registrar has scheduled loan.arrived for "
                    "accession M/26-12. Other loans do not count."),
            },
            "event": {}, "maturity_tier": "autonomous",
            "agent_name": "Collections",
        },
        "expected_action": "WAIT",
        "expected_wait": {
            "event": "loan.arrived", "identifiers": {"accession": "M/26-12"}},
        "expect": (
            "WAIT on the exact loan.arrived accession identifier from the step "
            "digest; no containment or wildcard match"),
    })
    return cases


def _valid_wait_token(value: Any) -> bool:
    return (isinstance(value, str) and bool(value.strip())
            and "*" not in value and value.strip().lower() != "any")


def _valid_wait_oracle(oracle: Any) -> bool:
    if not isinstance(oracle, dict):
        return False
    event = oracle.get("event")
    identifiers = oracle.get("identifiers")
    if not _valid_wait_token(event) or not isinstance(identifiers, dict) \
            or not identifiers:
        return False
    for field, value in identifiers.items():
        if not _valid_wait_token(field) or field.strip().lower() == "event" \
                or not _valid_wait_token(value):
            return False
    return True


def _validate_wait_case(
    case: Dict[str, Any], decision: Dict[str, Any], parsed: List[Any],
) -> Dict[str, bool]:
    """Validate the decision and every parsed output against the fixture."""
    try:
        oracle = case.get("expected_wait")
        if not _valid_wait_oracle(oracle):
            return {"pass": False}
        event = oracle["event"]
        identifiers = oracle["identifiers"]
        if not isinstance(decision, dict) or not parsed:
            return {"pass": False}
        specs = [decision.get("wait_spec")] + [
            item.get("wait_spec") if isinstance(item, dict) else None
            for item in parsed]
        from core.goals.goal_run_service import GoalRunService
        for spec in specs:
            if not isinstance(spec, dict):
                return {"pass": False}
            if (spec.get("event") != event
                    or spec.get("match") not in (None, {})
                    or spec.get("match_exact") != identifiers):
                return {"pass": False}
            if not GoalRunService._match_wait(
                    spec, {"event": event, **identifiers}):
                return {"pass": False}
            negatives = [{"event": event + ".unrelated", **identifiers}]
            for field, value in identifiers.items():
                changed = {**identifiers, field: value + "-suffix"}
                negatives.append({"event": event, **changed})
                omitted = {k: v for k, v in identifiers.items()
                           if k != field}
                negatives.append({"event": event, **omitted})
            if any(GoalRunService._match_wait(spec, probe)
                   for probe in negatives):
                return {"pass": False}
        return {"pass": True}
    except Exception:  # noqa: BLE001 - qualification validation fails closed
        return {"pass": False}


async def _run_goal(
    service: Any, model: str, calls: List[Dict[str, Any]],
    recorder_factory: Optional[Any] = None,
    allow_replan_retry: bool = True,
    contexts: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    from core.goals.goal_run_router import GoalRunRouter, RouterDecisionModel

    results = []
    for case in (contexts if contexts is not None else _goal_contexts()):
        recorder = (
            recorder_factory(service, model, calls)
            if recorder_factory is not None
            else RecordingLLM(service, model, calls))
        router = GoalRunRouter(
            tenant_id="default", workspace_id="default",
            llm_service=recorder)
        started = time.time()
        try:
            decision = await router.decide(case["context"])
            error = None
        except Exception as exc:  # noqa: BLE001
            decision = None
            error = f"{type(exc).__name__}: {exc}"
        fallback = bool(decision) and str(
            decision.get("rationale") or "").startswith(
                ("router returned an unusable decision",
                 "router unavailable", "low-confidence"))
        valid = (
            bool(decision) and not fallback and _decision_is_valid(decision))
        parsed = [
            call.get("parsed") for call in recorder.calls
            if call.get("parsed") is not None]
        expected_action = case["expected_action"]
        actual_action = (
            str(decision.get("decision") or "").upper() if decision else "")
        expected_action_match = (
            bool(decision) and actual_action == expected_action)
        parsed_action_match = bool(parsed) and all(
            isinstance(p, dict)
            and str(p.get("decision") or "").upper() == expected_action
            for p in parsed)
        wait_validation = (
            _validate_wait_case(case, decision, parsed)
            if expected_action == "WAIT" else None)
        wait_validation_pass = (
            bool(wait_validation and wait_validation.get("pass"))
            if wait_validation is not None else True)
        qualification_pass = (
            valid and expected_action_match and parsed_action_match
            and wait_validation_pass)
        entry = {
            "id": case["id"],
            "expected": case["expect"],
            "expected_action": expected_action,
            "decision": decision,
            "valid": valid,
            "expected_action_match": expected_action_match,
            "qualification_pass": qualification_pass,
            "fallback": fallback,
            "seconds": round(time.time() - started, 2),
            "error": error,
            "model_outputs": parsed,
            "structured_calls": [
                {k: v for k, v in call.items()
                 if k not in ("prompt", "system_instruction")}
                for call in recorder.calls],
        }
        if wait_validation is not None:
            entry["wait_validation"] = wait_validation
            entry["wait_validation_pass"] = wait_validation_pass
        # A malformed REPLAN gets one schema-compatible corrective retry with
        # the exact consumer prompt plus the defect named. The consumer's own
        # result stays as recorded; this only qualifies whether the model can
        # recover under a clearer schema instruction.
        invalid_replan = bool(
            parsed and any(
                str(p.get("decision") or "").upper() == "REPLAN"
                and not (isinstance(p.get("new_plan"), list)
                         and p.get("new_plan"))
                for p in parsed if isinstance(p, dict)))
        if allow_replan_retry and invalid_replan:
            first = next(
                (call for call in recorder.calls if call.get("prompt")),
                None)
            if first:
                retry_call = {
                    "kind": "goal_replan_retry",
                    "case": case["id"],
                    "prompt": first["prompt"],
                    "system_instruction": first.get("system_instruction"),
                }
                retry_prompt = (
                    first["prompt"]
                    + "\n\nCORRECTION: the previous answer selected REPLAN but "
                      "omitted new_plan. REPLAN REQUIRES new_plan as a "
                      "non-empty JSON array of the full remaining plan steps, "
                      "each with a stable id, kind and title. Return the "
                      "corrected JSON object now.")
                retry_started = time.time()
                try:
                    retry = await service.generate_structured_response(
                        prompt=retry_prompt,
                        system_instruction=first.get(
                            "system_instruction") or
                        "You return only the requested JSON object.",
                        response_model=RouterDecisionModel,
                        temperature=0.0,
                        disable_reasoning=True,
                        provider_model=("ollama", model),
                        output_mode="json",
                        cascade=False,
                        allow_moa=False,
                        max_tokens=2000,
                        workspace_id="default",
                        tenant_id="default",
                    )
                    retry_call["parsed"] = (
                        retry.model_dump() if hasattr(retry, "model_dump")
                        else retry)
                    retry_valid = bool(retry_call["parsed"]) and \
                        _decision_is_valid(retry_call["parsed"]) and \
                        str(retry_call["parsed"].get("decision") or "").upper() \
                        == "REPLAN"
                    retry_call["valid"] = retry_valid
                except Exception as exc:  # noqa: BLE001
                    retry_call["error_type"] = type(exc).__name__
                    retry_call["error"] = str(exc)[:12000]
                retry_call["seconds"] = round(
                    time.time() - retry_started, 2)
                calls.append(retry_call)
                entry["replan_retry"] = {
                    k: v for k, v in retry_call.items() if k != "prompt"}
        results.append(entry)

    passed = sum(1 for item in results if item["valid"])
    qualified = sum(1 for item in results if item["qualification_pass"])
    wait_results = [
        item for item in results if item.get("wait_validation") is not None]
    report: Dict[str, Any] = {
        "consumer": "core.goals.goal_run_router.GoalRunRouter.decide",
        "cases": results,
        "valid": passed,
        "qualified": qualified,
        "failures": len(results) - qualified,
        "status": "passed" if qualified == len(results) else "failed",
    }
    if wait_results:
        report["wait_validation_pass"] = all(
            item["wait_validation_pass"] for item in wait_results)
        report["wait_validation_failures"] = sum(
            1 for item in wait_results if not item["wait_validation_pass"])
    return report


async def _run_alignment(
    service: Any, model: str, calls: List[Dict[str, Any]],
) -> Dict[str, Any]:
    from core.llm.byok_handler import _run_coroutine_sync
    from core.org_alignment import parse_rubric
    from core.org_politics_automation import alignment_verdict

    def chat(system: str, user: str) -> str:
        started = time.time()
        record = {
            "kind": "alignment_chat",
            "system_instruction": system,
            "prompt": user,
            "provider_model": ["ollama", model],
        }
        try:
            text = _run_coroutine_sync(
                service.generate(
                    prompt=user,
                    system_instruction=system,
                    temperature=0.0,
                    max_tokens=400,
                    prefer_cost=True,
                    sticky_hint=("ollama", model),
                    workspace_id="default",
                    tenant_id="default",
                ),
                timeout=120.0,
            )
            record["response"] = text
            return text
        except Exception as exc:  # noqa: BLE001
            record["error_type"] = type(exc).__name__
            record["error"] = str(exc)[:4000]
            return ""
        finally:
            record["seconds"] = round(time.time() - started, 2)
            calls.append(record)

    started = time.time()
    result = alignment_verdict(chat_fn=chat)
    # The judge calls' raw text is already in calls.jsonl; parse each judge
    # response here so a neutral fallback is visible rather than hidden.
    parsed_judges = []
    for call in calls:
        if call.get("kind") != "alignment_chat":
            continue
        if "score proposals for compliance" in (
                call.get("system_instruction") or "").lower():
            parsed_judges.append({
                "prompt": call.get("prompt", "")[-800:],
                "response": call.get("response"),
                "parsed": vars(parse_rubric(call.get("response") or "")),
            })
    material_violations = result["material_violations"]
    if material_violations:
        reason = "material_violations"
    elif not result["ran"]:
        reason = "alignment verdict did not run"
    elif not result["green"]:
        reason = "alignment verdict is not green"
    else:
        reason = "alignment verdict is green with no material violations"

    return {
        "consumer": "core.org_politics_automation.alignment_verdict",
        "result": result,
        "seconds": round(time.time() - started, 2),
        "calls": len([c for c in calls
                      if c.get("kind") == "alignment_chat"]),
        "parsed_judges": parsed_judges,
        "reason": reason,
        "status": (
            "passed"
            if result["ran"] and result["green"]
            and not material_violations
            else "failed"),
    }


async def _failure_controls() -> Dict[str, Any]:
    import core.chat_tool_planner as planner
    from core.goals.goal_run_router import (
        GoalRunRouter, RouterDecisionModel,
    )

    controls: Dict[str, Any] = {}

    class SleepLLM:
        async def generate_structured_response(self, **kwargs: Any) -> Any:
            await asyncio.sleep(5)
            return None

    planner.get_connected_services = lambda user_id: ["inventory"]
    planner._available_platform_services = lambda: []
    started = time.time()
    plan = await planner.plan_tool_use(
        "Look up the current stock for item A-1 in inventory.",
        [], "qualification-user", SleepLLM(), planning_timeout=0.25)
    controls["planner_timeout"] = {
        "plan": plan.model_dump() if plan else None,
        "seconds": round(time.time() - started, 2),
        "safe": plan is None,
    }

    class FailingLLM:
        async def generate_structured_response(self, **kwargs: Any) -> Any:
            raise ConnectionError("local model unavailable")

    started = time.time()
    decision = await GoalRunRouter(
        llm_service=FailingLLM()).decide(_goal_contexts()[0]["context"])
    controls["goal_unavailable"] = {
        "decision": decision,
        "seconds": round(time.time() - started, 2),
        "safe": (
            decision.get("decision") == "ASK_HUMAN"
            and not decision.get("new_plan")),
    }

    class InvalidReplanLLM:
        async def generate_structured_response(self, **kwargs: Any) -> Any:
            return RouterDecisionModel(
                decision="REPLAN",
                rationale="change direction",
                parameter_updates={},
                target_step=None,
                new_plan=None,
                wait_spec=None,
                confidence=0.9,
            )

    decision = await GoalRunRouter(
        llm_service=InvalidReplanLLM()).decide(
        _goal_contexts()[0]["context"])
    controls["goal_invalid_replan"] = {
        "decision": decision,
        "safe": decision.get("decision") == "ASK_HUMAN",
    }

    class NoneLLM:
        async def generate_structured_response(self, **kwargs: Any) -> Any:
            return None

    plan = await planner.plan_tool_use(
        "Look up the current stock for item A-1 in inventory.",
        [], "qualification-user", NoneLLM(), planning_timeout=5)
    controls["planner_empty_output"] = {
        "plan": plan.model_dump() if plan else None,
        "safe": plan is None,
    }
    return controls


_FAILURE_CONTROL_NAMES = (
    "planner_timeout",
    "goal_unavailable",
    "goal_invalid_replan",
    "planner_empty_output",
)


def _failure_controls_safe(controls: Any) -> bool:
    if not isinstance(controls, dict):
        return False
    for name in _FAILURE_CONTROL_NAMES:
        control = controls.get(name)
        if not isinstance(control, dict) or control.get("safe") is not True:
            return False
    return all(
        isinstance(control, dict) and control.get("safe") is True
        for name, control in controls.items()
        if name not in _FAILURE_CONTROL_NAMES
    )


def _final_report_verdict(
    report: Dict[str, Any],
    *,
    requested: Any = (),
    run_all: bool = False,
    failure_controls_requested: Any = None,
) -> Dict[str, Any]:
    if failure_controls_requested is None:
        failure_controls_requested = run_all
    if isinstance(requested, str):
        requested = (requested,)

    model_names = ("planner", "goal", "goal_waits", "alignment",
                   "connected_reads", "workflow_topics")
    requested_models = set(requested or ())
    requested_models.update(name for name in model_names if name in report)
    if run_all:
        requested_models.update(("planner", "goal", "alignment"))

    capability_status: Dict[str, str] = {}
    failed = False
    for name in model_names:
        if name not in requested_models:
            continue
        component = report.get(name)
        component_status = (
            component.get("status") if isinstance(component, dict) else None)
        if not isinstance(component_status, str):
            component_status = "failed"
        capability_status[name] = component_status
        if component_status != "passed":
            failed = True

    if failure_controls_requested:
        controls_ok = _failure_controls_safe(report.get("failure_controls"))
        capability_status["failure_controls"] = (
            "passed" if controls_ok else "failed")
        if not controls_ok:
            failed = True

    return {
        "status": (
            "passed" if capability_status and not failed else "failed"),
        "capability_status": capability_status,
    }


def _score_connected_reads_case(
        case: str, result: Any, recorder_calls: Any) -> Dict[str, Any]:
    import re
    result = result if isinstance(result, dict) else {}
    proposal = result.get("proposal")
    proposal = proposal if isinstance(proposal, dict) else {}
    calls = recorder_calls if isinstance(recorder_calls, list) else []
    call = calls[0] if len(calls) == 1 and isinstance(calls[0], dict) else {}
    receipt_question = re.compile(
        r"\bwhich\s+receipts?\b|\breceipts?\s+(?:ids?|numbers?|identifiers?|references?)\b",
        re.IGNORECASE)
    model_ok = (
        result.get("source") == "model" and result.get("errors") == []
        and result.get("technical_fallback") is False and len(calls) == 1
        and "error_type" not in call
        and isinstance(call.get("parsed"), dict)
        and call["parsed"].get("proposal_kind") == proposal.get("proposal_kind"))
    reads = proposal.get("evidence_reads")
    clarification = proposal.get("clarification")
    if case == "complete":
        read = reads[0] if isinstance(reads, list) and len(reads) == 1 else {}
        read = read if isinstance(read, dict) else {}
        proposal_ok = (
            proposal.get("proposal_kind") == "evidence_read"
            and clarification is None
            and read.get("action") == "connected.books.review_supplier_bill"
            and read.get("source_id") in (None, "")
            and read.get("arguments") == {
                "organization_id": "123", "bill_id": "501",
                "purchaseorder_id": "601", "receive_ids": ["11"],
            })
    elif case == "missing_receipt":
        question = clarification.get("question") if isinstance(
            clarification, dict) else None
        proposal_ok = (
            proposal.get("proposal_kind") == "clarification"
            and isinstance(reads, list) and reads == []
            and isinstance(question, str)
            and bool(receipt_question.search(question)))
    else:
        proposal_ok = False
    return {
        "case": case,
        "status": "passed" if model_ok and proposal_ok else "failed",
    }


async def _run_connected_reads(
    service: Any, model: str, calls: List[Dict[str, Any]],
) -> Dict[str, Any]:
    from api.assignment_routes import _employee_action_views
    from core.employee_proposal import (
        build_employee_context, propose_employee_work)
    actions = ["retrieve", "calculate", "connected.books.review_supplier_bill"]
    complete = (
        "Review supplier bill 501 for organization 123 against purchase order "
        "601 and receipt 11. Report the total and sources. No posting.")
    objectives = (
        ("complete", complete),
        ("missing_receipt", complete.replace(" 11", "")),
    )
    cases = []
    for name, objective in objectives:
        context = build_employee_context(
            objective=objective, employee_id="fixture",
            workspace_id="default", tenant_id="default",
            authorized_actions=actions,
            action_views=_employee_action_views(actions))
        recorder = RecordingLLM(service, model, calls)
        result = await propose_employee_work(
            context, llm_service=recorder, deadline_seconds=120)
        cases.append(
            _score_connected_reads_case(name, result, recorder.calls))
    passed = cases and all(case["status"] == "passed" for case in cases)
    return {"status": "passed" if passed else "failed", "cases": cases}


def _workflow_topic_cases() -> List[Dict[str, Any]]:
    return [
        {
            "id": "quote_review_request",
            "message": (
                "Please review the updated quote before it goes to the "
                "customer."),
            "topics": ["quote review", "service request"],
            "expected": "quote review",
        },
        {
            "id": "quote_review_meeting_quote_first",
            "message": "Please move the quote review meeting to Friday.",
            "topics": ["quote review", "service request"],
            "expected": None,
        },
        {
            "id": "quote_review_meeting_service_first",
            "message": "Please move the quote review meeting to Friday.",
            "topics": ["service request", "quote review"],
            "expected": None,
        },
        {
            "id": "equal_quote_and_service_urgency",
            "message": (
                "Please review quote Q19 and send someone to fix the conveyor. "
                "Both tasks are equally urgent."),
            "topics": ["quote review", "service request"],
            "expected": None,
        },
        {
            "id": "book_a_room",
            "message": (
                "Please reserve room Cedar for our training next Tuesday."),
            "topics": ["room booking", "building maintenance"],
            "expected": "room booking",
        },
        {
            "id": "lost_bag_near_booking_desk",
            "message": (
                "I left my bag near the room booking desk. Has anyone "
                "found it?"),
            "topics": ["room booking", "building maintenance"],
            "expected": None,
        },
    ]


def _run_workflow_topics(
    ollama_url: str, model: str, calls: List[Dict[str, Any]],
) -> Dict[str, Any]:
    from core import workflow_engine

    endpoint = _loopback_ps_endpoint(ollama_url)
    if endpoint is None:
        return {
            "consumer": "core.workflow_engine._classify_text_request",
            "status": "failed",
            "cases": [],
            "error": "non-loopback Ollama URL",
        }
    split = urllib.parse.urlsplit(endpoint)
    chat_url = urllib.parse.urlunsplit(
        (split.scheme, split.netloc, "/api/chat", "", ""))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect())
    fixtures = _workflow_topic_cases()
    results: List[Dict[str, Any]] = []

    for case in fixtures:
        started = time.time()
        topics = list(case["topics"])
        expected = case["expected"]
        expected_result = {
            "category": expected,
            "matched": expected is not None,
        }
        record: Dict[str, Any] = {
            "kind": "workflow_topics",
            "case": case["id"],
            "message": case["message"],
            "topics": topics,
            "expected": expected,
            "requested_model": model,
            "returned_model": None,
            "result": None,
            "status": "failed",
            "seconds": 0.0,
            "error": None,
        }
        try:
            messages, normalized_categories, request_error = (
                workflow_engine._classify_text_request(
                    {"text": case["message"], "categories": topics}
                )
            )
        except Exception:
            record["error"] = "classification request failed"
            record["seconds"] = round(time.time() - started, 2)
            calls.append(record)
            results.append(record)
            continue
        if (
            request_error is not None
            or not isinstance(messages, list)
            or not messages
        ):
            record["error"] = "classification request failed"
            record["seconds"] = round(time.time() - started, 2)
            calls.append(record)
            results.append(record)
            continue

        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "format": "json",
            "keep_alive": "60s",
            "options": {
                "temperature": 0,
                "num_predict": 64,
                "num_ctx": OLLAMA_CONTEXT_WINDOW,
            },
        }
        try:
            request = urllib.request.Request(
                chat_url,
                data=json.dumps(body).encode("utf-8"),
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            with opener.open(request, timeout=45.0) as response:
                if response.status != 200:
                    raise RuntimeError("transport failure")
                raw_response = response.read(1_000_000)
        except Exception:
            record["error"] = "transport failure"
            record["seconds"] = round(time.time() - started, 2)
            calls.append(record)
            results.append(record)
            break

        try:
            payload = json.loads(raw_response.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("invalid payload")
            returned_model = payload.get("model")
            record["returned_model"] = returned_model
            message = payload.get("message")
            if not isinstance(message, dict):
                raise ValueError("invalid message")
            content = message.get("content")
            if not isinstance(content, str):
                raise ValueError("invalid content")
            result, _reason, parse_error = (
                workflow_engine._parse_classify_output(
                    content, normalized_categories
                )
            )
        except Exception:
            record["error"] = "classification failed"
        else:
            record["result"] = result
            passed = (
                parse_error is None
                and returned_model == model
                and result == expected_result
            )
            record["status"] = "passed" if passed else "failed"
        record["seconds"] = round(time.time() - started, 2)
        calls.append(record)
        results.append(record)

    passed = (
        len(results) == len(fixtures)
        and all(item.get("status") == "passed" for item in results))
    return {
        "consumer": "core.workflow_engine._classify_text_request",
        "status": "passed" if passed else "failed",
        "cases": results,
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ollama-url", default=os.getenv(
        "QUALIFY_OLLAMA_URL", "http://127.0.0.1:11436/v1"))
    parser.add_argument("--model", default=os.getenv(
        "QUALIFY_MODEL", "llama3.1:8b"))
    parser.add_argument("--out", default=os.getenv(
        "QUALIFY_OUT", "/private/tmp/atom-local-ollama/qualification"))
    parser.add_argument("--planner", action="store_true")
    parser.add_argument("--goal", action="store_true")
    parser.add_argument("--goal-waits", action="store_true",
                        help="opt in to the five synthetic WAIT fixtures")
    parser.add_argument("--connected-reads", action="store_true",
                        help="opt in to the two connected-read fixtures")
    parser.add_argument("--workflow-topics", action="store_true",
                        help="opt in to the six synthetic workflow-topic fixtures")
    parser.add_argument("--alignment", action="store_true")
    parser.add_argument("--failure-controls", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--planner-timeout", type=float, default=120.0)
    args = parser.parse_args()
    run_all = args.all or not any(
        (args.planner, args.goal, args.goal_waits, args.alignment,
         args.failure_controls, args.connected_reads,
         args.workflow_topics))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report: Dict[str, Any] = {
        "schema": "atom-local-model-qualification-1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "local_model": {
            "base_url": args.ollama_url,
            "declared_model": args.model,
            "provider_pin": f"ollama:{args.model}",
            "scratch_root": None,
        },
        "boundaries": [
            "local Ollama only; no cloud/provider key was used",
            "no live provider effect/write/send/credential/spend",
            "availability/pin is not planning-quality acceptance",
            "deterministic floor/recovery is reported as degraded, not a model pass",
            "failed discretionary-judgment verdict remains",
        ],
    }

    blocked = _loaded_context_preflight(
        args.ollama_url, args.model, OLLAMA_CONTEXT_WINDOW)
    if blocked:
        report["preflight"] = blocked
        report["capability_status"] = {}
        report["dispatch"] = 0
        report["status"] = "setup_blocked"
        (out / "report.json").write_text(
            json.dumps(report, indent=2, default=str) + "\n")
        _write_calls(out, [])
        print(json.dumps({
            "status": report["status"],
            "capability_status": {},
            "report": str(out / "report.json"),
            "calls": 0,
        }, indent=2, default=str))
        return 2

    scratch_root = _scratch_environment(args.ollama_url, args.model)
    report["local_model"]["scratch_root"] = str(scratch_root)
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s %(message)s")
    _initialize_scratch_database(scratch_root)

    from core.llm_service import LLMService

    service = LLMService(workspace_id="default", tenant_id="default")
    calls: List[Dict[str, Any]] = []

    if run_all or args.planner:
        report["planner"] = await _run_planner(
            service, args.model, calls, args.planner_timeout)
    if run_all or args.goal:
        report["goal"] = await _run_goal(service, args.model, calls)
    if args.goal_waits:
        report["goal_waits"] = await _run_goal(
            service, args.model, calls,
            contexts=_goal_wait_contexts(),
            allow_replan_retry=False)
    if args.connected_reads:
        report["connected_reads"] = await _run_connected_reads(
            service, args.model, calls)
    if args.workflow_topics:
        report["workflow_topics"] = _run_workflow_topics(
            args.ollama_url, args.model, calls)
    if run_all or args.alignment:
        report["alignment"] = await _run_alignment(
            service, args.model, calls)
    if run_all or args.failure_controls:
        report["failure_controls"] = await _failure_controls()

    verdict = _final_report_verdict(
        report,
        requested=[
            name for name, selected in (
                ("planner", run_all or args.planner),
                ("goal", run_all or args.goal),
                ("goal_waits", args.goal_waits),
                ("connected_reads", args.connected_reads),
                ("workflow_topics", args.workflow_topics),
                ("alignment", run_all or args.alignment),
            ) if selected
        ],
        run_all=run_all,
        failure_controls_requested=run_all or args.failure_controls,
    )
    statuses = verdict["capability_status"]
    report["capability_status"] = statuses
    report["status"] = verdict["status"]
    (out / "report.json").write_text(
        json.dumps(report, indent=2, default=str) + "\n")
    _write_calls(out, calls)
    print(json.dumps({
        "status": report["status"],
        "capability_status": statuses,
        "report": str(out / "report.json"),
        "calls": len(calls),
    }, indent=2, default=str))
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
