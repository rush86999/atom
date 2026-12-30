import asyncio
import contextvars
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from core.asyncio_compat import get_event_loop, iscoroutinefunction
from datetime import datetime, timezone
from enum import Enum
import hashlib
import importlib
import io
import itertools
import json
import logging
import math
import os
import re
import tempfile
import threading
import time
import uuid
from typing import Any, AsyncGenerator, Dict, List, Optional, Set, Tuple

# Try imports for optional dependencies
try:
    from openai import AsyncOpenAI, OpenAI
except ImportError:
    OpenAI = None
    AsyncOpenAI = None

try:
    import instructor
    INSTRUCTOR_AVAILABLE = True
except ImportError:
    instructor = None
    INSTRUCTOR_AVAILABLE = False

# Core imports (moved from inline for better testability)
from core.benchmarks import get_quality_score, get_capability_score, MODEL_QUALITY_SCORES
import core.byok_endpoints
def get_byok_manager(*args, **kwargs):
    return core.byok_endpoints.get_byok_manager(*args, **kwargs)

from core.cost_config import (
    BYOK_ENABLED_PLANS,
    MODEL_TIER_RESTRICTIONS,
    get_llm_audio_cost,
    get_llm_cost)
from core.llm.provider_rate_limits import get_provider_rate_tracker
import core.database
def get_db_session(*args, **kwargs):
    return core.database.get_db_session(*args, **kwargs)
from core.dynamic_pricing_fetcher import (
    get_pricing_fetcher,
    get_pricing_fetcher_initialized,
    get_pricing_fetcher_initialized_sync,
    refresh_pricing_cache,
    DynamicPricingFetcher)
from core.llm_call_tracker import get_llm_call_tracker
from core.llm.capability_profiles import (
    load_feedback_evidence,
    pin_decision,
    record_capability_decision,
    resolve_capability_profile,
    select_profile_candidates,
)
from core.llm.model_provenance import (
    set_requested_route,
    set_routing_error,
    set_routing_profile,
    set_served_route,
)
from core.llm.wire_capabilities import (
    STRUCTURED_PROTOCOL_JSON,
    resolve_structured_wire_contract,
)


# Dedicated daemon loop for __init__-time credential resolution. FastAPI async
# routes construct BYOKHandler synchronously while their thread's event loop is
# RUNNING — loop.run_until_complete() then raises "This event loop is already
# running" and ABANDONS the coroutine (RuntimeWarning: never awaited), so the
# credential service never resolved OAuth/subscription credentials on the
# gateway surface (only BYOK/env fallbacks ever fired).
_CREDENTIAL_LOOP: Optional["asyncio.AbstractEventLoop"] = None
_CREDENTIAL_LOOP_LOCK = threading.Lock()

# Reasoning models reject the ``logprobs`` kwarg outright ("logprobs are not
# supported with reasoning models"), so a soft-SC request to one ALWAYS fails
# and then pays the retry. Cache that verdict per provider/model after the
# first rejection so later calls skip the doomed attempt entirely — in a
# ranking cascade over several models this removes one failed network
# round-trip per structured call.
_LOGPROBS_UNSUPPORTED: set = set()

# Provider/model pairs whose endpoint rejects instructor Mode.TOOLS'
# tool_choice="required" because the model runs in thinking mode ("The
# tool_choice parameter does not support being set to required or object
# in thinking mode" — 98 occurrences live 2026-09-08, failing EVERY
# structured call for that model and breaking the whole fallback ladder).
# Known incompatibility: forced tool_choice + thinking (instructor's own
# Anthropic integration downgrades to tool_choice=auto for thinking;
# pydantic-ai #6916 documents the same conflict via OpenRouter). Those
# pairs go straight to instructor Mode.JSON hereafter.
_TOOLCHOICE_UNSUPPORTED: set = set()

# Models whose endpoint REQUIRES reasoning and rejects the disable switch with
# a 400 ("Reasoning is mandatory for this endpoint and cannot be disabled").
# Memoized for the process lifetime so later structured calls skip sending
# ``extra_body.reasoning`` to a pair already known to reject it — mirroring
# _TOOLCHOICE_UNSUPPORTED above. Without the memo every planning call re-pays a
# doomed round trip (observed live 2026-09-10 on openrouter/z-ai/glm-5.3-flash
# and openrouter/openai/gpt-5-mini; the retry meant to handle it never fired).
_REASONING_MANDATORY: set = set()

# Explicit "this endpoint refuses to disable reasoning" semantics. Matching
# only the word "reasoning" is NOT evidence: Instructor copies schema text and
# the model's failed output into its wrapper error, so a validation failure or
# schema dump can mention a ``reasoning`` field without any provider response.
# Keep this anchored to statements about reasoning itself, never a bare token.
_REASONING_DISABLE_REJECTION_RE = re.compile(
    r"\breasoning(?:_effort|_budget|_content)?(?:\s+field)?\s+"
    r"(?:is\s+)?(?:mandatory|required|not\s+optional)\b"
    r"|\breasoning(?:_effort|_budget|_content)?(?:\s+field)?\b"
    r"[^.\n]{0,60}\b(?:cannot|can't|must\s+not|may\s+not)\s+"
    r"(?:be\s+)?(?:disabled|turned\s+off|set\s+to\s+(?:none|false|off))"
    r"|\b(?:cannot|can't|must\s+not|may\s+not)\s+"
    r"(?:disable|turn\s+off)\s+reasoning(?:_effort|_budget|_content)?\b"
    r"|\b(?:disabling|turning\s+off)\s+"
    r"reasoning(?:_effort|_budget|_content)?\b[^.\n]{0,60}"
    r"\b(?:not\s+(?:supported|allowed|possible)|unsupported|rejected)",
    re.IGNORECASE,
)

# The complementary UNSUPPORTED-FIELD semantic: the endpoint explicitly names
# the legacy outbound ``reasoning`` field as an unrecognized/unknown request
# argument. This rejects the FIELD (drop it once), unlike the mandatory wording
# above, which says reasoning itself must stay enabled. The sentence is matched
# whole, after unwrapping the SDK/OpenRouter ``Error code: 400 - {...}`` prefix
# (whose STATUS is verified structurally by the caller, never from this text).
# Wrapper prose or a schema/model dump that merely embeds the phrase therefore
# does not qualify, and the caller still requires an actually-sent disable
# setting before this can run.
_REASONING_FIELD_UNSUPPORTED_MESSAGE_RE = re.compile(
    r"\A\s*(?:unrecognized|unknown|unsupported|unexpected|invalid)\s+"
    r"(?:request\s+)?(?:argument|parameter|field)\s*"
    r"(?:supplied|provided)?\s*:\s*"
    r"['\"]?reasoning['\"]?\s*\.?\s*\Z",
    re.IGNORECASE,
)
_LEGACY_ERROR_ENVELOPE_PREFIX_RE = re.compile(
    r"\A\s*error\s+code:\s*(?:400|422)\s*-\s*",
    re.IGNORECASE,
)
_LEGACY_ERROR_MESSAGE_FIELD_RE = re.compile(
    r"\A\{\s*(?:['\"]error['\"]\s*:\s*\{\s*)?"
    r"['\"]message['\"]\s*:\s*(?P<quote>['\"])(?P<message>.*?)(?P=quote)"
    r"\s*[,}]",
    re.IGNORECASE | re.DOTALL,
)

# Legacy OpenRouter-style compatibility only. Some gateways deliver the
# documented mandatory-reasoning rejection as exception TEXT rather than a
# typed SDK exception. That format is an exact envelope that STARTS the
# exception message, carrying the status and the provider sentence together:
#
#     Error code: 400 - {'error': {'message': 'Reasoning is mandatory for
#     this endpoint and cannot be disabled.', 'code': 400}}
#
# Anchor at the beginning: a local wrapper that merely QUOTES this envelope
# after its own prose ("Provider call failed: Error code: 400 - ...") is not
# evidence that OUR request got a provider 400. The sentence is matched
# narrowly (the observed mandatory-and-cannot-be-disabled wording), never as
# a free-floating substring after an arbitrary interior status marker.
_LEGACY_REASONING_MANDATORY_RE = re.compile(
    r"\Aerror\s+code:\s*(?P<status>400|422)\s*-\s*"
    r"\{['\"]error['\"]:\s*\{['\"]message['\"]:\s*"
    r"['\"]reasoning\s+is\s+mandatory\s+for\s+this\s+endpoint\s+"
    r"and\s+cannot\s+be\s+disabled\.?['\"]",
    re.IGNORECASE,
)

# (provider, model) pairs whose endpoint accepts ONLY temperature=1 (live
# 2026-09-21 on the OpenCode Go endpoint: kimi-k2.7-code answers 400
# "invalid temperature: only 1 is allowed for this model" against the
# structured calls' temperature=0.2). Memoized so later calls send
# temperature=1 from the start — mirrors _TOOLCHOICE_UNSUPPORTED above.
# (provider, model) pairs whose endpoint accepts ONLY a specific temperature
# (live 2026-09-21 on the OpenCode Go endpoint: kimi-k2.7-code answers 400
# "invalid temperature: only 1 is allowed for this model" against the
# structured calls' temperature=0.2). TEMPERATURE VARIES WITH MODEL — the
# value is parsed from each model's own rejection text ("only X is allowed")
# and stored per pair; _required_temperature applies it on every generation
# path. Memoized so the doomed call is paid ONCE per process.
_MODEL_TEMPERATURE: Dict[str, float] = {}

# (provider, model) pairs that reject BOTH structured protocols (instructor
# tool-choice AND Mode.JSON) with 400 ModelProtocolUnsupported — the gateway
# serves the model (it passes the catalog-served pair gate) but the model
# itself cannot carry structured output (live 2026-10-08 case-4 trial:
# opencode-go/claude-haiku-5-5, sweep-injected, burned the planner budget).
# Structured cascades skip these pairs outright; streaming stays allowed.
# Memoized + persisted like the other pair constraints.
_STRUCTURED_PROTOCOL_UNSUPPORTED: set = set()

# (provider, model) pairs whose endpoint rejects the documented thinking
# disable switch our wire-capability declaration selected (for example a
# gateway that forwards chat fields selectively). Memoized like the other
# pair constraints so a deterministic compatibility 400 is paid at most once:
# later structured calls keep the supported JSON protocol but omit the switch.
_THINKING_SWITCH_UNSUPPORTED: set = set()

# OPERATION-KEYED PROTOCOL INCOMPATIBILITY (2026-10-08 owner assignment 2).
# A protocol rejection is a fact about ONE (route, operation) combination,
# not about the provider and not about the model as a whole: the same model
# may still carry text while its structured output is rejected, and other
# models on the same provider stay usable. Keying on the combination is
# what stops a mixed failure from being read as "the provider is down" and
# prompting a funding request. ``_STRUCTURED_PROTOCOL_UNSUPPORTED`` above
# remains the "structured" slice for its existing readers.
_PROTOCOL_INCOMPATIBLE: Dict[str, set] = {}


def _protocol_key(provider_id: str, model: str) -> str:
    return f"{provider_id}/{model}"


# ---------------------------------------------------------------------------
# DURABLE PAIR-CONSTRAINT MEMOS (2026-09-22). The per-(provider, model)
# constraint sets below were process-memory only: every restart re-paid
# EVERY discovery — each 400 round trip re-learned, cascades re-drained
# (live: a fresh boot's first canvas-edit turn burned its planner budget
# rediscovering kimi-k2.7-code's temperature lock and tool_choice/thinking
# conflict, and the edit leg died inside its bound). This repo restarts on
# every code change, so the memos are persisted to a JSON sidecar next to
# the other LLM caches and reloaded at import. Best-effort by contract: a
# missing/corrupt file, or a stale memo, only costs one recovered retry —
# the same first-encounter price the process-memory version already paid.
# ---------------------------------------------------------------------------
def _pair_memo_path():
    from pathlib import Path as _Path

    override = os.getenv("ATOM_PAIR_MEMO_PATH")
    if override:
        return _Path(override)
    # Anchor to backend/data — never CWD (the path-anchoring bug class).
    return _Path(__file__).resolve().parent.parent.parent / "data" / (
        "llm_pair_memos.json")


_PAIR_MEMO_LOCK = threading.Lock()


def _save_pair_memos() -> None:
    if os.getenv("TESTING") and not os.getenv("ATOM_PAIR_MEMO_PATH"):
        return
    try:
        with _PAIR_MEMO_LOCK:
            with _MODEL_OUTPUT_COOLDOWN_LOCK:
                cooldown_payload = dict(_MODEL_OUTPUT_COOLDOWN_UNTIL)
            payload = {
                "temperature": dict(_MODEL_TEMPERATURE),
                "toolchoice_unsupported": sorted(_TOOLCHOICE_UNSUPPORTED),
                "reasoning_mandatory": sorted(_REASONING_MANDATORY),
                "thinking_switch_unsupported": sorted(
                    _THINKING_SWITCH_UNSUPPORTED),
                "logprobs_unsupported": sorted(_LOGPROBS_UNSUPPORTED),
                "auth_failed": sorted(_AUTH_FAILED),
                "structured_protocol_unsupported": sorted(
                    _STRUCTURED_PROTOCOL_UNSUPPORTED),
                "structured_latency_ewma": {
                    k: round(v, 2)
                    for k, v in _MODEL_STRUCTURED_LATENCY.items()},
                "structured_latency_observed_at": dict(
                    _MODEL_STRUCTURED_LATENCY_AT),
                "model_output_cooldown_until": cooldown_payload,
            }
        path = _pair_memo_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except Exception:  # noqa: BLE001 — persistence is best-effort
        logger.debug("pair-memo save skipped")


def _load_pair_memos() -> None:
    # Tests stay cold: the auto-load only runs outside TESTING (an explicit
    # ATOM_PAIR_MEMO_PATH opts back in — the persistence pins rely on it).
    # Preloading real pair constraints inside test processes shifted module
    # routing state for unrelated suites (live 2026-09-22: a 17-file batch
    # flipped 24 storage tests via supplement-gating order effects).
    if os.getenv("TESTING") and not os.getenv("ATOM_PAIR_MEMO_PATH"):
        return
    try:
        path = _pair_memo_path()
        if not path.exists():
            return
        payload = json.loads(path.read_text() or "{}")
        _MODEL_TEMPERATURE.update(
            {str(k): float(v) for k, v in (payload.get("temperature")
                                           or {}).items()})
        _TOOLCHOICE_UNSUPPORTED.update(
            payload.get("toolchoice_unsupported") or [])
        _STRUCTURED_PROTOCOL_UNSUPPORTED.update(
            payload.get("structured_protocol_unsupported") or [])
        _REASONING_MANDATORY.update(payload.get("reasoning_mandatory") or [])
        _THINKING_SWITCH_UNSUPPORTED.update(
            payload.get("thinking_switch_unsupported") or [])
        _LOGPROBS_UNSUPPORTED.update(payload.get("logprobs_unsupported") or [])
        _AUTH_FAILED.update(payload.get("auth_failed") or [])
        _MODEL_STRUCTURED_LATENCY.update(
            {str(k): float(v)
             for k, v in (payload.get("structured_latency_ewma")
                          or {}).items()})
        _MODEL_STRUCTURED_LATENCY_AT.update(
            {str(k): float(v)
             for k, v in (payload.get("structured_latency_observed_at")
                          or {}).items()})
        with _MODEL_OUTPUT_COOLDOWN_LOCK:
            now = time.time()
            _MODEL_OUTPUT_COOLDOWN_UNTIL.update({
                str(k): float(v)
                for k, v in (payload.get("model_output_cooldown_until")
                             or {}).items()
                if float(v) > now
            })
        logger.info(
            "pair-constraint memos loaded: %d temperature, %d toolchoice, "
            "%d reasoning, %d thinking-switch, %d logprobs, %d auth, "
            "%d latency",
            len(_MODEL_TEMPERATURE), len(_TOOLCHOICE_UNSUPPORTED),
            len(_REASONING_MANDATORY), len(_THINKING_SWITCH_UNSUPPORTED),
            len(_LOGPROBS_UNSUPPORTED),
            len(_AUTH_FAILED), len(_MODEL_STRUCTURED_LATENCY))
    except Exception:  # noqa: BLE001 — a corrupt file costs one retry
        logger.debug("pair-memo load skipped")


def _parse_locked_temperature(err_text: str) -> float:
    """The temperature an endpoint's own rejection demands
    ('only 1 is allowed for this model' -> 1.0); 1.0 when unparseable —
    every known lock so far is a thinking-style model requiring 1."""
    import re as _re
    m = _re.search(r"only\s+([0-9.]+)\s+is\s+allowed", err_text or "",
                   _re.IGNORECASE)
    try:
        return float(m.group(1)) if m else 1.0
    except Exception:  # noqa: BLE001
        return 1.0


def _parse_affordable_tokens(err_text: str) -> "Optional[int]":
    """The token budget a PARTIALLY funded account can still afford, from
    the endpoint's own 402 text ('can only afford 8'); None when absent.
    Used by the credit-limited retry — honoring the CURRENT balance every
    time, so deliberately NOT memoized."""
    import re as _re
    m = _re.search(r"can only afford\s+([0-9]+)", err_text or "",
                   _re.IGNORECASE)
    try:
        return int(m.group(1)) if m else None
    except (TypeError, ValueError):
        return None


def _local_qwen_stream_messages(provider_id: str, model: str, messages):
    """Hoist plain system messages for local Qwen3.5 chat templates."""
    if not (isinstance(provider_id, str)
            and (provider_id.startswith("local_") or provider_id == "ollama")):
        return messages
    if not isinstance(model, str) or not re.search(
            r"(?<![A-Za-z0-9.])qwen3\.5(?![A-Za-z0-9.])", model, re.IGNORECASE):
        return messages
    if not isinstance(messages, list) or not all(
            isinstance(message, dict) for message in messages):
        return messages
    system_contents = []
    needs_hoist = False
    for index, message in enumerate(messages):
        if message.get("role") == "system":
            if (set(message) != {"role", "content"}
                    or not isinstance(message.get("content"), str)):
                return messages
            system_contents.append(message["content"])
            if index > 0:
                needs_hoist = True
    if not needs_hoist:
        return messages
    return [{"role": "system", "content": "\n\n".join(system_contents)}] + [
        message for message in messages if message.get("role") != "system"]


def _direct_api_model_name(provider_id: str, model: str) -> str:
    """Bare model name for DIRECT single-vendor APIs.

    Vendor-prefixed catalog ids are route selectors for GATEWAYS; the
    direct provider API rejects them (live 2026-09-23: api.deepseek.com
    400 "supported API model names are deepseek-flash, deepseek-v4-pro"
    for 'tencent/deepseek-v4-pro' AND for multi-segment catalog paths like
    'fireworks_ai/accounts/fireworks/models/deepseek-v4-pro' — the direct
    API saw the whole path, not the model). The direct API serves the same
    underlying model under the LAST path segment, so normalize to that."""
    if provider_id == "deepseek" and "/" in model:
        return model.rsplit("/", 1)[1]
    return model


def _required_temperature(provider_id: str, model: str,
                          requested: float) -> float:
    """The temperature to actually send: the per-model constraint when the
    endpoint has announced one, otherwise the requested value."""
    required = _MODEL_TEMPERATURE.get(f"{provider_id}/{model}")
    return requested if required is None else required

# (provider, model) pairs whose endpoint answered 401 AuthError — the
# credential is wrong for THAT pair. A rejected credential must not be
# retried across every model on the provider (each retry re-pays a full
# round trip and can eat the turn budget before a working route is
# reached — live 2026-09-16: opencode-go/gemini-3-flash 401'd as the
# cheapest planning pick on a canvas teach turn, the UI timed out at
# 120s, and the user saw "Could not reach the agent"). Cleared when a
# pair succeeds (recovery after configuration changes).
_AUTH_FAILED: set = set()

# EWMA of OBSERVED structured-call latency per (provider, model) pair —
# seconds. BPC picks by quality/cost, so the CHEAPEST model can also be the
# SLOWEST (live 2026-09-22: kimi-k2.7-code served structured calls at ~50s
# each once its temperature lock was honored; two such calls cannot fit any
# chat budget under the ~120s client abort, and the canvas-edit leg starved
# on exactly that). Interactive-context admission skips pairs whose EWMA
# exceeds ATOM_INTERACTIVE_STRUCTURED_MAX_SECONDS; background work is free
# to keep using them. Persisted with the other pair memos.
_MODEL_STRUCTURED_LATENCY: Dict[str, float] = {}
#: When each EWMA sample was last updated — the latency gate's EVIDENCE AGE.
#: The exclusion record must be able to say whether "observed latency 27s"
#: is a minute old or a day old (route-exclusion trace, 2026-09-23: the
#: 17:57 first-attempt skip cited 27s with no age, and nothing could tell
#: a live measurement from a hours-old one).
_MODEL_STRUCTURED_LATENCY_AT: Dict[str, float] = {}
_STRUCTURED_LATENCY_ALPHA = 0.4  # EWMA weight of the newest observation


def _record_structured_latency(provider_id: str, model: str,
                               elapsed_seconds: float) -> None:
    pair = f"{provider_id}/{model}"
    try:
        elapsed = max(0.0, float(elapsed_seconds))
    except (TypeError, ValueError):
        return
    prev = _MODEL_STRUCTURED_LATENCY.get(pair)
    _MODEL_STRUCTURED_LATENCY[pair] = (
        elapsed if prev is None
        else prev * (1.0 - _STRUCTURED_LATENCY_ALPHA)
        + elapsed * _STRUCTURED_LATENCY_ALPHA)
    _MODEL_STRUCTURED_LATENCY_AT[pair] = time.time()
    _save_pair_memos()


def apply_failed_pin_exclusion(
    options: List[Any], exclude_provider_model: Optional[tuple],
) -> List[Any]:
    """Drop a just-failed pinned route from a fallback sweep's options.

    A max_tokens truncation (finish=length) is deterministic per
    route+cap: re-ranking the same route repeats the failure and burns
    the plan budget (fork 91fedfd1, 2026-09-29). A single-option pool is
    left intact — an empty dispatch pool is worse than a known route.
    """
    if not exclude_provider_model or len(options or []) <= 1:
        return options
    filtered = [
        o for o in options
        if tuple(o) != tuple(exclude_provider_model)
    ]
    return filtered or [tuple(exclude_provider_model)]


#: LOCAL-ONLY PROVIDER BOUNDARY (owner directive 2026-10-15): the
#: documented local-only policy (core.privsec.local_only_guard) blocks
#: cloud services — DeepSeek included — but the LLM layer never consulted
#: the guard, so a mounted cloud key or an operator env pin dispatched
#: cloud calls under ATOM_LOCAL_ONLY=true. These helpers close that gap at
#: every dispatch seam: the ranked candidate pools (primary routing AND
#: the static fallback rotation), the pin gate
#: (pinned_planning.build_provider_model_pin), and the handler's own
#: provider_model consumption (a pin arriving by any other path).
_LOCAL_PROVIDER_IDS = frozenset((
    "ollama", "lmstudio", "lm-studio", "vllm", "llamacpp", "llama.cpp",
    "localai", "text-generation-webui", "koboldcpp"))


def _provider_is_cloud(provider_id: Any, local_routes: Any = None) -> bool:
    """Whether a provider's calls leave this machine.

    Known local runtimes and REGISTERED local routes are local; every
    other provider is cloud — the SAFE direction (an unknown provider is
    not trusted to be local, and callers use this only to BLOCK under
    local-only mode)."""
    pid = str(provider_id or "").strip().lower()
    if not pid:
        return False
    if pid in _LOCAL_PROVIDER_IDS or pid.startswith("local"):
        return False
    try:
        if isinstance(local_routes, dict):
            for route in local_routes.values():
                if not isinstance(route, dict):
                    continue
                for key in ("provider_id", "provider_key"):
                    if str(route.get(key) or "").strip().lower() == pid:
                        return False
    except Exception:  # noqa: BLE001 — the classification stays conservative
        pass
    return True


def _local_only_blocks_provider(provider_id: Any,
                                local_routes: Any = None) -> bool:
    """True when local-only mode is enabled AND the provider is cloud.

    A guard read failure never blocks (routing must not depend on the
    guard being importable); the env is the guard's own source of truth
    via its singleton."""
    try:
        from core.privsec.local_only_guard import get_local_only_guard

        if not get_local_only_guard().is_local_only_enabled():
            return False
    except Exception:  # noqa: BLE001 — never block on a guard read failure
        return False
    return _provider_is_cloud(provider_id, local_routes)


def _audio_route_evidence(
    routes: Any,
    pair_routes: Any,
    admitted_route: Any,
    *,
    provider_id: Any,
    model: Any,
) -> Dict[Any, Any]:
    """Exact route records that prove the ADMITTED audio provider is local.

    Local-only mode must recognize a registered audio-only provider even
    though that provider deliberately has no CHAT route (and therefore may
    be absent from ``_local_routes``). The evidence here is the admitted
    full-pair audio route plus any entry naming the SAME durable provider id
    and the SAME model. A lookalike route for another registration or model
    is not evidence, so the guard cannot inherit locality from a collision.
    """
    pid = str(provider_id or "").strip()
    model_id = str(model or "").strip()
    evidence: Dict[Any, Any] = {(pid, model_id): admitted_route}
    for source in (routes, pair_routes):
        if not isinstance(source, dict):
            continue
        for key, candidate in source.items():
            if not isinstance(candidate, dict):
                continue
            if str(candidate.get("provider_id") or "").strip() != pid:
                continue
            key_model = (
                key[1] if isinstance(key, tuple) and len(key) == 2 else key)
            if str(key_model) != model_id:
                continue
            evidence[key] = candidate
    return evidence


def _interactive_structured_max_seconds() -> float:
    raw = os.getenv("ATOM_INTERACTIVE_STRUCTURED_MAX_SECONDS")
    if raw is not None and str(raw).strip() != "":
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            pass
    return 25.0


def _run_coroutine_sync(coro, timeout: float = 15.0):
    """Run ``coro`` synchronously from sync code — safe with or without a
    running event loop on the calling thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No running loop on this thread: drive the coroutine on a fresh
        # loop — get_event_loop() no longer creates one implicitly
        # on Python 3.14+, so that call raised RuntimeError here.
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()
    # A loop IS running here — schedule on the dedicated background loop.
    global _CREDENTIAL_LOOP
    with _CREDENTIAL_LOOP_LOCK:
        if _CREDENTIAL_LOOP is None:
            _CREDENTIAL_LOOP = asyncio.new_event_loop()
            _loop_thread = threading.Thread(
                target=_CREDENTIAL_LOOP.run_forever,
                daemon=True,
                name="byok-credential-loop",
            )
            _loop_thread.start()
    future = asyncio.run_coroutine_threadsafe(coro, _CREDENTIAL_LOOP)
    return future.result(timeout=timeout)


class AwaitableResult:
    """A wrapper that allows a synchronous result to be awaited, iterated, indexed, and sized.

    Enables dual-mode sync/async APIs.
    """
    def __init__(self, value):
        self.value = value

    def __await__(self):
        async def _async_val():
            return self.value
        return _async_val().__await__()

    def __iter__(self):
        return iter(self.value)

    def __len__(self):
        return len(self.value)

    def __getitem__(self, index):
        return self.value[index]

    def __eq__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value == val

    def __repr__(self):
        return repr(self.value)

    def __add__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value + val

    def __radd__(self, other):
        return other + self.value

    def __sub__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value - val

    def __rsub__(self, other):
        return other - self.value

    def __neg__(self):
        """Unary minus. Completes the numeric surface: ``calculate_effective_cost``
        returns an ``AwaitableResult``-wrapped float, so any arithmetic done on a
        candidate's cost must survive the wrapper. Without this, cost-keyed
        ranking raised ``bad operand type for unary -: 'AwaitableResult'``
        (caught by get_ranked_providers' broad handler, which then silently fell
        back to the static mapping — masking the failure as "one model")."""
        return -self.value

    def __mul__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value * val

    def __rmul__(self, other):
        return other * self.value

    def __truediv__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value / val

    def __rtruediv__(self, other):
        return other / self.value

    def __lt__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value < val

    def __le__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value <= val

    def __gt__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value > val

    def __ge__(self, other):
        val = other.value if isinstance(other, AwaitableResult) else other
        return self.value >= val

    def __float__(self):
        return float(self.value)

    def __int__(self):
        return int(self.value)
from core.llm.cache_aware_router import CacheAwareRouter
from core.llm.cognitive_tier_service import CognitiveTierService
from core.llm.cognitive_tier_system import CognitiveTier
class CognitiveClassifier:
    def __new__(cls, *args, **kwargs):
        # Resolve the module at call time. During core.llm package
        # initialization the parent package may not yet expose the submodule
        # attribute even though the real module is in sys.modules; importlib
        # returns that exact module object and preserves monkeypatching of its
        # CognitiveClassifier. Do not replace this with a fallback classifier.
        classifier_module = importlib.import_module(
            "core.llm.cognitive_tier_system")
        return classifier_module.CognitiveClassifier(*args, **kwargs)
from core.llm_usage_tracker import llm_usage_tracker
from core.lux_config import lux_config
from core.models import GovernanceDocument, AgentExecution, Tenant, Workspace, ModelCatalog
from core.llm_credential_service import LLMCredentialService

logger = logging.getLogger(__name__)

def _learning_router_enabled() -> bool:
    """Whether RE-RANKING by learned satisfaction is active.

    Delegates to the registry's tri-state gate (true/false/AUTO — auto
    self-activates when the observation history is ready; the default).
    This was a second resolver reading the same setting; two sources of
    truth could disagree after a UI edit. Observation is NOT gated by
    this — see the observe_only sites below."""
    from core.llm.learning_router_registry import learning_router_enabled

    return learning_router_enabled()




def _stop_iteration_safe(fn, *args, **kwargs):
    """Worker-thread shim for _to_thread_safe — the StopIteration must be
    converted INSIDE the worker: once it lands on the executor's concurrent
    future, asyncio's chaining callback dies and the awaiter hangs (py<=3.12)."""
    try:
        return fn(*args, **kwargs)
    except StopIteration as e:
        raise RuntimeError(
            f"{getattr(fn, '__qualname__', fn)} raised StopIteration "
            f"(exhausted iterator?) — converted to keep the awaiting coroutine alive"
        ) from e


_WORKER_EXECUTOR: Optional[Any] = None
_WORKER_EXECUTOR_LOCK = threading.Lock()


def _worker_executor() -> Any:
    """Bounded executor whose futures expose real worker completion.

    ``asyncio.to_thread`` hides the underlying concurrent future. A cancelled
    awaiter then looks like a cancelled provider call even though the worker
    thread is still running. The structured dispatch needs the REAL future so
    its single-flight reservation can be released when the worker exits, not
    when the awaiter stops waiting. A dedicated bounded pool keeps that
    ownership visible without disturbing the loop's default executor.
    """
    global _WORKER_EXECUTOR
    if _WORKER_EXECUTOR is None:
        with _WORKER_EXECUTOR_LOCK:
            if _WORKER_EXECUTOR is None:
                _WORKER_EXECUTOR = ThreadPoolExecutor(
                    max_workers=max(
                        1, int(os.getenv("ATOM_LLM_WORKER_THREADS", "8"))),
                    thread_name_prefix="atom-llm-worker",
                )
    return _WORKER_EXECUTOR


class _CallerDeadlineExceeded(Exception):
    """The caller's absolute monotonic deadline expired BEFORE dispatch.

    Deliberately distinct from a provider failure: no transport request was
    issued, so this must never be classified, bench, or billed as a provider
    response. A caller deadline is an OPTIONAL request boundary; legacy
    callers that do not supply one never see this exception.
    """


def _remaining_caller_deadline(
    caller_deadline: Optional[float],
) -> Optional[float]:
    """Seconds left until an absolute ``time.monotonic()`` deadline.

    ``None`` means "no deadline" (the unset path). A malformed value is
    treated the same way rather than turning an additive option into a crash.
    """
    if caller_deadline is None:
        return None
    try:
        return float(caller_deadline) - time.monotonic()
    except (TypeError, ValueError):
        return None


def _raise_if_caller_deadline_expired(
    caller_deadline: Optional[float],
) -> Optional[float]:
    """Return remaining seconds, or raise before any dispatch if exhausted."""
    remaining = _remaining_caller_deadline(caller_deadline)
    if remaining is not None and remaining <= 0:
        raise _CallerDeadlineExceeded(
            "caller deadline expired before provider dispatch")
    return remaining


def _deadline_completion_create(client: Any, caller_deadline: Optional[float]):
    """Return the completion callable for ONE deadline-opted-in dispatch.

    An SDK client can own an automatic retry budget; a hidden retry is a
    second physical request outside the caller's remaining time. Opted-in
    calls therefore clone the client with ``max_retries=0``. With no caller
    deadline the ORIGINAL callable is returned unchanged, preserving the
    unset path exactly.
    """
    create = client.chat.completions.create
    if caller_deadline is None:
        return create
    with_options = getattr(client, "with_options", None)
    if callable(with_options):
        try:
            return with_options(max_retries=0).chat.completions.create
        except Exception as retry_clone_err:  # noqa: BLE001 — additive option
            logger.warning(
                "Could not clone completion client with SDK retries disabled "
                "(%s); the configured client retry budget applies",
                type(retry_clone_err).__name__)
    return create


async def _to_thread_safe(
    fn, *args, on_worker_done=None, caller_deadline=None,
    caller_timeout=None, on_worker_pre_dispatch_expiry=None,
    on_cancelled_worker_result=None, **kwargs
):
    """await fn(*args, **kwargs) in a bounded worker pool.

    An escaped StopIteration becomes a normal RuntimeError (Python <=3.12
    otherwise hangs the awaiter forever). Unlike ``asyncio.to_thread``, the
    caller may pass ``on_worker_done``: it runs when the WORKER really exits,
    not when the awaiting coroutine is cancelled. That is the cleanup edge the
    structured dispatch uses to retain its endpoint reservation until provider
    work has actually stopped.

    ``on_worker_pre_dispatch_expiry`` is an OPTIONAL cleanup for an admitted
    physical attempt that never reached the transport. It runs exactly when the
    worker future is cancelled BEFORE the worker starts (queued awaiter
    cancellation propagates to the real concurrent future) or when the worker
    itself raises the typed ``_CallerDeadlineExceeded`` from its pre-transport
    deadline check. It is deliberately driven by the WORKER future's final
    state, so it still runs when the awaiting coroutine has already been
    cancelled. A future that ran the transport — success or any other
    exception — never triggers it: entered transport is never zero-settled.

    ``on_cancelled_worker_result`` is an OPTIONAL observer registered only in
    this awaiter's ``asyncio.CancelledError`` handler. It runs when the real
    worker future finishes (including when it already finished before the
    cancellation was observed), receiving the worker's actual result or
    ``None`` for a transport exception, inside the copied caller context.
    Cancelled futures and the typed ``_CallerDeadlineExceeded`` are skipped:
    those retain the existing one-shot pre-dispatch zero-settlement path.

    ``caller_deadline`` is an OPTIONAL absolute ``time.monotonic()`` instant.
    When supplied, an already-expired deadline raises
    ``_CallerDeadlineExceeded`` BEFORE any worker is submitted, and the
    deadline is re-checked inside the worker JUST BEFORE the transport call so
    a worker that waited in the queue cannot dispatch after the budget ran
    out; the request timeout is capped to the time remaining at that point.
    The unset path injects no timeout kwargs, but the same completion-driven
    cleanup still applies to a queued worker cancelled before it starts.
    """
    def _run_worker_cleanup(callback, label):
        if callback is None:
            return
        try:
            callback()
        except Exception:  # noqa: BLE001 — cleanup must not be lost
            logger.exception("%s cleanup failed", label)

    try:
        remaining = _raise_if_caller_deadline_expired(caller_deadline)
    except _CallerDeadlineExceeded:
        # No worker exists yet, so no transport could have been entered. The
        # caller normally closes its own intent in the matching except; this
        # is the shared one-shot cleanup that also covers the worker path.
        _run_worker_cleanup(
            on_worker_pre_dispatch_expiry,
            "worker pre-dispatch settlement")
        raise
    # Each submission gets its own COPY of the caller's context. This is the
    # same propagation asyncio.to_thread provided, without sharing one Context
    # across concurrent jobs (which would serialize Context.run and leak
    # worker-local changes sideways). The copy is created in the caller's
    # task, before submission, so tenant/workspace/trace scope is inherited
    # exactly and never re-read from another task later.
    caller_context = contextvars.copy_context()
    if remaining is None:
        # No deadline: the original direct submission, byte-for-byte.
        submitted = _worker_executor().submit(
            caller_context.run, _stop_iteration_safe, fn, *args, **kwargs)
    else:
        # The pre-submit check above only covers time spent BEFORE the worker
        # starts. A queued worker can start after the deadline expired (the
        # 0.025s budget / 0.1s queue reproduction called the provider late),
        # so re-check here and compute the timeout from the time left NOW.
        # The worker is already submitted, so its completion callback still
        # runs exactly once even when this check raises.
        def _deadline_worker():
            worker_remaining = _raise_if_caller_deadline_expired(
                caller_deadline)
            call_kwargs = kwargs
            if caller_timeout is not None:
                call_kwargs = dict(kwargs)
                call_kwargs["timeout"] = min(
                    float(caller_timeout), worker_remaining)
            return _stop_iteration_safe(fn, *args, **call_kwargs)

        submitted = _worker_executor().submit(
            caller_context.run, _deadline_worker)
    if on_worker_done is not None or on_worker_pre_dispatch_expiry is not None:
        def _finished(future):
            # Decide from the WORKER future, never from the awaiter: an
            # already-cancelled awaiter still accepts this callback.
            undispatched = False
            if future.cancelled():
                # Authoritative concurrent-future cancellation: the queued
                # worker never started, so no transport was entered.
                undispatched = True
            else:
                try:
                    worker_error = future.exception()
                except BaseException:  # noqa: BLE001 — cancelled race
                    worker_error = None
                undispatched = isinstance(
                    worker_error, _CallerDeadlineExceeded)
            if undispatched:
                _run_worker_cleanup(
                    on_worker_pre_dispatch_expiry,
                    "worker pre-dispatch settlement")
            _run_worker_cleanup(
                on_worker_done, "worker completion")
        submitted.add_done_callback(_finished)
    try:
        return await asyncio.wrap_future(submitted)
    except asyncio.CancelledError:
        if on_cancelled_worker_result is not None:
            def _deliver_cancelled_worker_result(future):
                # Decide from the WORKER future, never from the awaiter.
                if future.cancelled():
                    return
                try:
                    worker_error = future.exception()
                except BaseException:  # noqa: BLE001 — cancelled race
                    return
                if isinstance(worker_error, _CallerDeadlineExceeded):
                    return
                result = None
                if worker_error is None:
                    try:
                        result = future.result()
                    except BaseException:  # noqa: BLE001 — transport error
                        result = None

                def _settle_in_caller_context():
                    try:
                        on_cancelled_worker_result(result)
                    except Exception:  # noqa: BLE001 — cleanup must not be lost
                        logger.exception(
                            "worker cancelled-result settlement failed")

                try:
                    caller_context.run(_settle_in_caller_context)
                except Exception:  # noqa: BLE001 — cleanup must not be lost
                    logger.exception(
                        "worker cancelled-result settlement failed")

            submitted.add_done_callback(_deliver_cancelled_worker_result)
        raise

# --- P4 prompt-taint gate (shadow by default) -------------------------------
# The prompt IS the exfil payload on the LLM path: the full text leaves for a
# third-party processor. When the head of the outbound prompt classifies as
# restricted-sensitivity (PII/credential patterns), shadow mode logs a
# structured warning; ATOM_LLM_TAINT_ENFORCE additionally blocks the dispatch.
# Ordinary confidential business text is never flagged.
_LLM_TAINT_SHADOW = os.getenv("ATOM_LLM_TAINT_SHADOW", "true").lower() == "true"
_LLM_TAINT_ENFORCE = os.getenv("ATOM_LLM_TAINT_ENFORCE", "false").lower() == "true"

# Bounded per-request timeout for provider clients (seconds). The OpenAI SDK
# defaults to 600s; with multi-provider fallback + self-heal retries a wedged
# provider (dead key, hanging endpoint) could hold a request — and the
# threadpool/event loop — for many minutes (reproduced in E2E boot verify:
# POST /api/v1/ai/nlu froze the whole server). httpx applies this as a
# per-read timeout, so legitimately long streaming responses are unaffected.
LLM_REQUEST_TIMEOUT_DEFAULT_SECONDS = 120


def _last_user_text(messages: List[Dict]) -> str:
    """Extract the most recent user message's text for the taint gate."""
    for _m in reversed(messages or []):
        if isinstance(_m, dict) and _m.get("role") == "user":
            content = _m.get("content", "")
            if isinstance(content, list):
                # Multimodal form: keep only text parts.
                content = " ".join(
                    p.get("text", "") for p in content
                    if isinstance(p, dict) and p.get("type") == "text"
                )
            return content if isinstance(content, str) else str(content)
    return ""


def _ollama_request_timeout() -> float:
    """Per-request timeout for local Ollama calls (``OLLAMA_REQUEST_TIMEOUT``).

    The OpenAI SDK default is 600s. CPU-only inference over a larger record set
    legitimately needs longer, but silently lengthening every local user's
    timeout is not this change's call: the default stays 600s and the operator
    declares a budget when the serving hardware needs it.
    """
    raw = os.getenv("OLLAMA_REQUEST_TIMEOUT")
    if raw:
        try:
            return float(raw)
        except ValueError:
            logger.warning(
                "Invalid OLLAMA_REQUEST_TIMEOUT=%r, using 600", raw)
    return 600.0


def _llm_request_timeout() -> float:
    """Resolve the provider request timeout from ``ATOM_LLM_REQUEST_TIMEOUT``."""
    raw = os.getenv("ATOM_LLM_REQUEST_TIMEOUT")
    if raw:
        try:
            return float(raw)
        except ValueError:
            logger.warning(
                "Invalid ATOM_LLM_REQUEST_TIMEOUT=%r, using default %s",
                raw,
                LLM_REQUEST_TIMEOUT_DEFAULT_SECONDS,
            )
    return LLM_REQUEST_TIMEOUT_DEFAULT_SECONDS


def _caller_deadline_timeout(
    provider_id: str, caller_deadline: Optional[float],
) -> Optional[float]:
    """Configured request timeout, only for deadline-opted-in calls.

    Returning ``None`` on the unset path keeps legacy behavior byte-for-byte:
    no timeout value is read or injected when the caller supplies no deadline.
    """
    if caller_deadline is None:
        return None
    return (
        _ollama_request_timeout()
        if provider_id == "ollama"
        else _llm_request_timeout()
    )


class QueryComplexity(Enum):
    """Query complexity levels for cost-based routing"""
    SIMPLE = "simple"       # Short, straightforward queries -> cheapest provider
    MODERATE = "moderate"   # Medium complexity -> balanced provider
    COMPLEX = "complex"     # Multi-step reasoning -> quality provider
    ADVANCED = "advanced"   # Code, math, analysis -> specialized provider


class NoProvidersConfiguredError(ValueError):
    """Raised when no LLM providers are configured.

    Subclasses ``ValueError`` so existing callers that catch ``ValueError``
    continue to work. Carries a recovery URL the UI can deep-link to so the
    new-user chat failure ("No LLM providers available") becomes an actionable
    "Configure now" CTA instead of an opaque 500.
    """

    def __init__(
        self,
        message: str = "No LLM providers configured.",
        recovery_url: str = "/settings/ai",
        error_code: str = "no_llm_provider",
    ):
        super().__init__(message)
        self.message = message
        self.recovery_url = recovery_url
        self.error_code = error_code

    def to_dict(self) -> Dict[str, str]:
        return {
            "error_code": self.error_code,
            "message": self.message,
            "recovery_url": self.recovery_url,
        }


class NoSuitableConfiguredModelError(NoProvidersConfiguredError):
    """Configured routes exist, but none meets a workload capability contract.

    This is distinct from "no provider configured" and from a credential or
    protocol failure. Callers may preserve the job and surface the profile/
    reasons; they must not silently relax to a cheaper ineligible route.
    """

    def __init__(self, profile: Any, detail: Dict[str, Any]):
        self.profile = profile
        self.detail = detail
        label = getattr(profile, "name", str(profile))
        super().__init__(
            message=(
                f"no_suitable_configured_model for profile {label!r}: "
                f"{detail.get('selection_reason') or 'no eligible candidate'}"),
            error_code="no_suitable_configured_model",
        )


class GatewayBlockedError(Exception):
    """Raised by the LLM gateway when a request is blocked by a hard guard
    (trial expired or budget exceeded). Maps to an HTTP 429 on the gateway
    surface. The ``reason`` is exposed to clients (it is safe, non-sensitive);
    internal detail stays in logs.
    """

    def __init__(self, reason: str, message: str = "Request blocked"):
        super().__init__(message)
        self.reason = reason
        self.message = message


class AllProvidersFailedError(Exception):
    """Raised when every provider in the fallback chain failed for a
    non-streaming gateway completion. The message is logged server-side only
    and never leaked to the client (the gateway maps this to a generic 502)."""


class _EmptyCompletionError(RuntimeError):
    """A provider answered HTTP-200 with NO visible content.

    Reasoning models that exhaust their completion budget on hidden thinking
    return ``finish_reason='length'`` with ``content=None`` (observed live
    2026-09-01: a chat turn stalled ~2 minutes across retries and delivered
    an empty answer). Treated as a failed attempt so the next ranked
    provider serves the turn — never a silent None success."""
    reason = "empty_output"


class _ModelAttemptInFlight(RuntimeError):
    """Another request is currently dispatching this provider/model pair."""


class _DurableUsageIntentUnavailable(RuntimeError):
    """A paid dispatch was refused because its durable intent could not persist."""


class _SingleAttemptLimitExceeded(RuntimeError):
    """A ``single_attempt`` structured probe tried a second physical request.

    Raised by ``_StructuredPhysicalDispatch`` BEFORE any new admission, so the
    rejected re-ask (Instructor's schema re-ask, an SDK/outer retry, or any
    other re-issue) cannot leave an unused reservation behind.
    """

    reason = "single_attempt_exhausted"


class _AccountingBlockedError(RuntimeError):
    """A physical attempt could not be admitted for accounting reasons.

    Distinct from a provider failure by design: a missing/refused
    reservation (unknown pricing under hard_stop, invalid configured price,
    or an unavailable ledger) must stop the request before dispatch. It must
    never look like a failed provider and trigger a hidden provider/model
    fallback that spends without an authorized bound.
    """


class _StreamInactivityError(RuntimeError):
    """A streaming response produced no chunk for longer than the idle bound.

    The SDK's request-level timeout covers connect + getting the response
    object; once a 200 stream is open, inter-chunk silence is unbounded
    (Qwen Code incident: ~595s of silence with no finish_reason). This makes
    that silence a first-class failed attempt so the next provider/model can
    serve the turn — and, after visible output, ends the stream instead of
    replaying it."""


def _record_generation_outcome(
    sink: Optional[Dict[str, Any]],
    *,
    success: bool,
    reason: Optional[str] = None,
    message: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    diagnostics: Optional[Dict[str, Any]] = None,
    requested_max_tokens: Optional[int] = None,
    effective_max_tokens: Optional[int] = None,
) -> None:
    """Write THIS call's outcome into a caller-owned mapping.

    ``generate_response`` keeps its legacy text return for direct callers, so
    a failure is otherwise only recognizable by matching an error prefix in
    the returned string. The completion facade needs an explicit outcome: a
    provider/policy/budget error must never become ``content`` with
    ``success=True``. The sink is a fresh dict per
    ``LLMService.generate_completion`` call, so concurrent calls on the shared
    handler cannot read each other's status, served identity or diagnostics.

    ``provider``/``model`` on a failure are deliberately absent: no provider
    served the call, and guessing one from a model string would claim a
    transport pair that never answered. Best-effort: never raises.
    """
    if sink is None:
        return
    try:
        sink.clear()
        sink["success"] = bool(success)
        sink["reason"] = reason
        sink["message"] = message
        sink["provider"] = provider
        sink["model"] = model
        sink["diagnostics"] = dict(diagnostics or {})
        # Completion-budget truth for accepted transports. Only reported
        # values are present: an unknown request cap stays absent rather than
        # being fabricated from a handler default.
        if requested_max_tokens is not None:
            sink["requested_max_tokens"] = int(requested_max_tokens)
        if effective_max_tokens is not None:
            sink["effective_max_tokens"] = int(effective_max_tokens)
    except Exception:  # noqa: BLE001 — metadata must never gate generation
        pass


def _accepted_text_return(
    sink: Optional[Dict[str, Any]],
    text: str,
    provider: Optional[str],
    model: Optional[str],
    *,
    requested_max_tokens: Optional[int] = None,
    effective_max_tokens: Optional[int] = None,
) -> str:
    """Record an accepted route and return its text (legacy API unchanged)."""
    _record_generation_outcome(
        sink, success=True, provider=provider, model=model,
        requested_max_tokens=requested_max_tokens,
        effective_max_tokens=effective_max_tokens)
    if sink is not None:
        try:
            from core.llm.graduation_route import (
                IDENTITY_VERIFIED,
                is_concrete_model_build,
                response_build_identity,
                validate_served_identity,
            )
            from core.llm.model_provenance import accepted_transport_call

            transport = accepted_transport_call()
            if transport is not None:
                attribution = {
                    "served_route": transport["served_route"],
                    "transport": transport,
                }
                verdict = validate_served_identity(
                    (provider, model), attribution)
                sink["response_model_identity"] = verdict
                # Only a verified accepted call's provider echo can supply the
                # optional build, and only when it is concrete build proof.
                # Route labels and aliases are never promoted to a build.
                if verdict == IDENTITY_VERIFIED:
                    build = response_build_identity(attribution)
                    if is_concrete_model_build(build):
                        sink["response_model_build"] = build
        except Exception:  # noqa: BLE001 — identity must never gate generation
            pass
    return text


def _failed_text_return(
    sink: Optional[Dict[str, Any]],
    reason: str,
    text: str,
    *,
    message: Optional[str] = None,
    diagnostics: Optional[Dict[str, Any]] = None,
) -> str:
    """Record a terminal failure and return the legacy failure text.

    The text still goes back to direct ``generate_response`` consumers (the
    text API's contract), but the structured outcome says failure so
    ``generate_completion`` never publishes it as an answer.
    """
    _record_generation_outcome(
        sink, success=False, reason=reason, message=message or text,
        diagnostics=diagnostics)
    return text


def _route_pair(provider_id: str, model: str) -> Tuple[str, str]:
    """Canonical exact route key for request-owned attempt ledgers.

    Mirrors ``_StreamRequestState.mark_attempt``: an attempt is identified by
    the EXACT provider/model pair, never by the provider alone, so a different
    model on the same provider remains a distinct, eligible route.
    """
    return (str(provider_id or ""), str(model or ""))


@dataclass
class _StreamRequestState:
    """Call-owned retry state shared by every nested streaming path.

    One request may recurse through the ranked-route fallback and the
    catalogue sweep. Sharing this object means the caller-visible answer and
    the automatic attempt budget belong to the REQUEST, not to whichever
    recursive frame happens to be running:

    * ``visible_yielded`` — once true, no later frame may dispatch another
      generation attempt; the partial answer is returned under the existing
      interruption contract.
    * ``attempted_pairs`` — every pair that actually reached transport. The
      catalogue sweep and ranked fallback skip pairs already tried.
    * ``sweep_consumed`` — the last-resort catalogue sweep is one-shot per
      request, even across recursive ranked-route hops.
    * ``self_heal_used`` — one request repair total; ``paid_retry_used`` —
      one free->paid sibling retry per free pair. Both are bounded separately
      and never restart the sweep.
    * ``attempts`` — per-pair dispatch counter for attribution and evidence.
    * ``request_id`` / ``attempt_seq`` — one server-owned job identity and a
      request-wide monotonically increasing sequence. Every physical paid
      transport attempt (initial, self-heal, paid sibling, reasoning-budget
      retry, ranked-route hop) reserves/settles under
      ``f"{request_id}:{attempt_seq}"`` so nested frames can never reuse one
      authorization for a different route.
    * ``accounting_blocked`` — a reservation could not be admitted. Later
      frames must not dispatch or fall back; the request stops with the
      accounting refusal instead of spending unauthorized.
    * ``accounting_exceeded`` — that refusal carried a typed hard-stop
      budget-cap status, so terminal feedback explains the cap instead of
      blaming unknown pricing or an unavailable ledger.
    * ``claim_busy`` — an otherwise admissible pair lost the model-attempt
      claim to another live request. When the whole request exhausts with
      zero transports, the terminal text reports this retryable busy state
      instead of a configuration failure. A claim this request never owned
      is never released.

    This is state, not a router: every candidate still passes the existing
    policy, catalogue, pin, capability and local-only gates.
    """
    visible_yielded: bool = False
    attempted_pairs: Set[Tuple[str, str]] = field(default_factory=set)
    sweep_consumed: bool = False
    self_heal_used: Set[Tuple[str, str]] = field(default_factory=set)
    paid_retry_used: Set[Tuple[str, str]] = field(default_factory=set)
    attempts: Dict[Tuple[str, str], int] = field(default_factory=dict)
    claim_busy: bool = False
    request_id: str = ""
    attempt_seq: int = 0
    accounting_blocked: bool = False
    accounting_exceeded: bool = False

    def next_attempt_id(self) -> Tuple[str, str]:
        """Server-owned ``(request_id, attempt_id)`` for one physical call."""
        self.attempt_seq += 1
        return self.request_id, f"{self.request_id}:{self.attempt_seq}"

    def mark_attempt(self, provider_id: str, model: str) -> None:
        pair = _route_pair(provider_id, model)
        self.attempted_pairs.add(pair)
        self.attempts[pair] = self.attempts.get(pair, 0) + 1


def _accounting_blocked_cause(exc: BaseException) -> Optional["_AccountingBlockedError"]:
    """Find the admission refusal inside a wrapper exception chain.

    Instructor wraps every exception its internal retry loop raises in
    ``InstructorRetryException`` (the schema-reask loop is the retry owner
    for unprofiled calls). The wrapper must still surface the accounting
    refusal as an accounting event, never as a schema failure that could
    escalate or fall back to another paid route.
    """
    seen: Set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, _AccountingBlockedError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def _is_budget_exceeded_refusal(exc: BaseException) -> bool:
    """Whether an accounting refusal carries a typed hard-stop cap status.

    Only ``BudgetReservationRefused.status_code`` from the ledger service is
    authoritative. Exception text, amounts and reasons are never inspected or
    surfaced. Follow only explicit causes (``__cause__``) so unrelated
    implicit exception context cannot turn another refusal into a cap block.
    A missing ledger module fails safely as a non-cap refusal.
    """
    try:
        from core.spend_aggregation_service import BudgetReservationRefused
    except Exception:  # noqa: BLE001 — ledger import failure is not a cap
        return False

    seen: Set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, BudgetReservationRefused):
            return current.status_code == "BUDGET_EXCEEDED"
        seen.add(id(current))
        current = current.__cause__
    return False


_BUDGET_EXCEEDED_FEEDBACK = (
    "This request would exceed the budget. Reduce the size of the request "
    "(for example, send less text or ask for a shorter reply), or review the "
    "budget limit, then retry."
)


class _StructuredPhysicalDispatch:
    """Admit and settle EVERY physical request an Instructor dispatch issues.

    ``generate_structured_response`` reserves one conservative admission for
    the dispatch it is about to make. Instructor owns a bounded internal
    retry loop (schema re-ask / transport retry) and can therefore issue MORE
    than one physical request for that dispatch. This wrapper claims the
    call-scoped admission for the FIRST request and reserves/settles every
    additional request under its own server-owned attempt id, so one
    authorization can never cover two wire calls. The outer provider cascade
    and its recovery loop are unchanged: route-level retries remain theirs.

    ``single_attempt=True`` changes the wrapper's contract for exactly one
    opt-in probe: the FIRST wire call consumes the caller's admission and any
    later call is refused BEFORE a new reservation is taken. That is how a
    schema re-ask cannot become a second physical provider request.

    The client is cloned with ``max_retries=0`` for this dispatch only: a
    hidden SDK retry is another physical request that no admission covers.
    If the clone or the transport binding fails, the dispatch is refused
    BEFORE admission (fail closed) — never dispatched on the unwrapped
    client under the single call-scoped reservation.
    """

    def __init__(
        self,
        *,
        handler: "BYOKHandler",
        request_id: str,
        provider_id: str,
        model: str,
        next_attempt_id,
        agent_id: Optional[str] = None,
        chain_id: Optional[str] = None,
        single_attempt: bool = False,
    ) -> None:
        self._handler = handler
        self._request_id = request_id
        self._provider_id = provider_id
        self._model = model
        self._next_attempt_id = next_attempt_id
        self._agent_id = agent_id
        self._chain_id = chain_id
        # Narrow opt-in probe mode: the FIRST physical request is the only
        # one this dispatch may ever issue. Any re-ask (Instructor's own
        # retry, an SDK retry, or an outer re-issue) is refused before a new
        # reservation can be taken.
        self._single_attempt = bool(single_attempt)
        self._schema_text: Optional[str] = None
        self._claim: Optional[Dict[str, Any]] = None
        self._original_create = None
        # One invocation == one wire request (SDK retries disabled).
        self.physical_calls = 0
        # A response object came back from the transport (HTTP success). This
        # is intentionally separate from ``physical_calls``: a request that
        # fails at connect/DNS/TLS also increments ``physical_calls`` but never
        # reaches this counter. A single_attempt probe uses it to prove that a
        # malformed structured sample came from a SUCCESSFUL wire response, not
        # from a transport failure.
        self.responses_received = 0
        # (input_tokens, output_tokens, cost) of the most recently settled call.
        self.last_usage: Tuple[int, int, Optional[float]] = (0, 0, None)
        self.refusal: Optional[_AccountingBlockedError] = None

    def set_claim(
        self,
        *,
        attempt_id: str,
        bound: Optional[float],
        unknown: bool,
        schema_text: Optional[str],
    ) -> None:
        """Bind the caller's pre-dispatch admission to the first wire call."""
        self._claim = {
            "attempt_id": attempt_id,
            "bound": bound,
            "unknown": unknown,
            "known_free": bound == 0.0,
        }
        self._schema_text = schema_text

    def wrap_client(self, client: Any) -> Any:
        """Return a one-dispatch client whose transport create is admitted.

        FAIL CLOSED: if the client cannot be cloned or its transport create
        cannot be bound, refuse the dispatch BEFORE the caller reserves its
        call-scoped admission. Returning the unwrapped client (the old
        behavior) silently downgraded the guarantee: Instructor's internal
        retry — or a hidden SDK retry — could then issue several wire
        requests covered by ONE reservation. A wrapper failure is therefore
        an accounting-bound refusal, never a provider failure to fall back
        from.

        Callers MUST invoke this before ``_admit_physical_attempt``: the
        raise then precedes any reservation, so a clone/bind failure cannot
        leave an orphan reservation behind.
        """
        try:
            dispatch_client = client.with_options(max_retries=0)
        except Exception as clone_err:
            logger.error(
                "[structured-dispatch] %s client cannot be cloned for "
                "per-physical admission (%s); refusing dispatch before "
                "admission",
                self._provider_id, type(clone_err).__name__)
            raise _AccountingBlockedError(
                f"structured dispatch for {self._provider_id}/{self._model} "
                f"refused before admission: client clone failed "
                f"({type(clone_err).__name__})"
            ) from clone_err
        try:
            completions = dispatch_client.chat.completions
            original_create = completions.create
            completions.create = self.create
        except Exception as bind_err:
            logger.error(
                "[structured-dispatch] %s transport create cannot be "
                "wrapped (%s); refusing dispatch before admission",
                self._provider_id, type(bind_err).__name__)
            raise _AccountingBlockedError(
                f"structured dispatch for {self._provider_id}/{self._model} "
                f"refused before admission: transport create cannot be "
                f"wrapped ({type(bind_err).__name__})"
            ) from bind_err
        self._original_create = original_create
        return dispatch_client

    def create(self, **kwargs: Any) -> Any:
        """One wire request: claim/admit, dispatch, settle that exact call.

        In ``single_attempt`` mode the FIRST call owns the only admission.
        Every later call is refused HERE, before ``_next_attempt_id`` and
        before ``_admit_physical_attempt``, so there is never a reservation
        for a physical request that was not sent.
        """
        if self._single_attempt and self.physical_calls >= 1:
            raise _SingleAttemptLimitExceeded(
                f"single_attempt probe for {self._provider_id}/"
                f"{self._model} refused a second physical request"
            )
        self.physical_calls += 1
        messages = kwargs.get("messages")
        claim = self._claim
        self._claim = None
        if claim is not None:
            # The dispatcher already reserved this attempt before dispatch.
            attempt_id = claim["attempt_id"]
            bound = claim["bound"]
            unknown = claim["unknown"]
            known_free = claim["known_free"]
        else:
            # Instructor re-issued the same job: it is a NEW physical attempt.
            attempt_id = self._next_attempt_id()
            try:
                bound = self._handler._admit_physical_attempt(
                    request_id=self._request_id,
                    attempt_id=attempt_id,
                    provider_id=self._provider_id,
                    model=self._model,
                    messages=messages,
                    max_output_tokens=kwargs.get("max_tokens"),
                    agent_id=self._agent_id,
                    chain_id=self._chain_id,
                    schema_text=self._schema_text,
                    extra_kwargs={
                        key: value for key, value in kwargs.items()
                        if key not in ("messages", "model", "prompt")
                    },
                )
            except _AccountingBlockedError as refusal:
                self.refusal = refusal
                raise
            unknown = _image_cost_is_unknown(messages, bound)
            known_free = bound == 0.0
        try:
            response = self._original_create(**kwargs)
        except Exception:
            # The dispatch may have reached the provider before it failed
            # (e.g. HTTP 400 after admission). Without a response/usage the
            # actual charge is unknown, never free: settle this EXACT attempt
            # as terminal uncertain liability, retaining its paid reserved
            # bound. Settlement is best-effort so the original transport
            # exception and outer retry behavior are preserved.
            try:
                self._handler._settle_physical_response(
                    provider_id=self._provider_id,
                    model=self._model,
                    response=None,
                    request_id=self._request_id,
                    attempt_id=attempt_id,
                    agent_id=self._agent_id,
                    chain_id=self._chain_id,
                    unknown=unknown,
                    known_free=known_free,
                )
            except Exception as settle_err:  # noqa: BLE001 — preserve dispatch error
                logger.error(
                    "[structured-dispatch] %s failed-attempt settlement "
                    "raised (%s); preserving original transport exception",
                    self._provider_id, type(settle_err).__name__)
            raise
        # The transport returned a response object (HTTP success). Only now may
        # a parse/validation error be evidence of malformed structured output;
        # an exception from the create call above never reaches this line.
        self.responses_received += 1
        # Settle BEFORE returning to Instructor: a later re-ask must see this
        # call's actual spend in the budget state that admits it.
        cost = self._handler._settle_physical_response(
            provider_id=self._provider_id,
            model=self._model,
            response=response,
            request_id=self._request_id,
            attempt_id=attempt_id,
            agent_id=self._agent_id,
            chain_id=self._chain_id,
            unknown=unknown,
            known_free=known_free,
        )
        usage = _response_usage(response)
        self.last_usage = (
            _usage_value(usage, "prompt_tokens", "input_tokens"),
            _usage_value(usage, "completion_tokens", "output_tokens"),
            cost,
        )
        return response


def _stream_connect_timeout_seconds() -> float:
    """Bound on the INITIAL stream request (response headers), ``<=0`` disables.

    The idle watchdog starts only once a stream object exists. A provider that
    accepts the connection and never sends headers blocks the connect await for
    the SDK's read timeout (120 s), which is longer than the turn budget — the
    orchestrator then sees neither a chunk nor an error and the turn dies on
    the budget with nothing to show. Default 30 s: comfortably inside the 95 s
    turn budget and the 115 s derivation budget, so a dead provider is
    abandoned while there is still time for the fallback.
    """
    raw = os.getenv("ATOM_STREAM_CONNECT_TIMEOUT_SECONDS")
    if raw:
        try:
            return float(raw)
        except (TypeError, ValueError):
            logger.warning(
                "Invalid ATOM_STREAM_CONNECT_TIMEOUT_SECONDS=%r; using 30", raw)
    return 30.0


def _stream_idle_timeout_seconds() -> float:
    """Idle bound between stream chunks; ``<=0`` disables the watchdog.

    Read per call so tests and runtime settings can flip it. Default 45s is
    below the 95s turn budget, leaving room for one fallback attempt."""
    raw = os.getenv("ATOM_STREAM_IDLE_TIMEOUT_SECONDS")
    if raw:
        try:
            return float(raw)
        except (TypeError, ValueError):
            logger.warning(
                "Invalid ATOM_STREAM_IDLE_TIMEOUT_SECONDS=%r; using 45", raw)
    return 45.0


async def _stream_with_idle_watchdog(source: Any, idle_seconds: float):
    """Yield chunks from ``source``, failing if none arrives for ``idle_seconds``.

    The timer resets on EVERY chunk (including reasoning deltas), so a
    long-thinking model that streams reasoning is never wrongly aborted — only
    true silence trips it."""
    it = source.__aiter__()
    while True:
        try:
            if idle_seconds and idle_seconds > 0:
                chunk = await asyncio.wait_for(
                    it.__anext__(), timeout=idle_seconds)
            else:
                chunk = await it.__anext__()
        except StopAsyncIteration:
            return
        except asyncio.TimeoutError:
            raise _StreamInactivityError(
                f"stream produced no chunk for {idle_seconds}s")
        yield chunk


def _is_context_length_error(text: str) -> bool:
    """True when a provider rejected the request for exceeding its context."""
    t = (text or "").lower()
    return any(s in t for s in (
        "context length", "context_length", "maximum context", "context window",
        "too many tokens", "reduce the length", "maximum number of tokens",
    ))


def _is_content_policy_error(text: str) -> bool:
    """True when a provider refused the request on content-policy grounds."""
    t = (text or "").lower()
    return any(s in t for s in (
        "content policy", "content_policy", "moderation", "content filter",
        "content_filter", "flagged", "safety system",
    ))


def _visible_content_missing(result: Any) -> bool:
    """True when a completion returned nothing the caller can use.

    ``None`` (reasoning consumed the whole budget before any answer) and
    whitespace-only strings are both dead payloads — every completion site
    in ``generate_response`` routes these into the failed-attempt path
    instead of recording a healthy success and handing None upward."""
    return result is None or (isinstance(result, str) and not result.strip())


def _structured_raw_choices(result: Any) -> Any:
    raw = getattr(result, "_raw_response", None)
    source = raw if raw is not None else result
    if isinstance(source, dict):
        return source.get("choices")
    return getattr(source, "choices", None)


def _structured_choice(result: Any) -> Any:
    choices = _structured_raw_choices(result)
    if isinstance(choices, dict):
        return choices
    if isinstance(choices, (list, tuple)):
        return choices[0] if choices else None
    return None


def _structured_message(choice: Any) -> Any:
    if isinstance(choice, dict):
        return choice.get("message") or choice
    return getattr(choice, "message", None) or choice


def _structured_output_missing(result: Any) -> bool:
    if _visible_content_missing(result):
        return True
    choice = _structured_choice(result)
    if choice is None:
        return False
    message = _structured_message(choice)
    if isinstance(message, dict):
        content = message.get("content")
        tool_calls = message.get("tool_calls")
        function_call = message.get("function_call")
    else:
        content = getattr(message, "content", None)
        tool_calls = getattr(message, "tool_calls", None)
        function_call = getattr(message, "function_call", None)
    if tool_calls or function_call is not None:
        return False
    return content is None or (isinstance(content, str) and not content.strip())


def _structured_finish_reason(result: Any) -> Any:
    choice = _structured_choice(result)
    if isinstance(choice, dict):
        return choice.get("finish_reason")
    return getattr(choice, "finish_reason", None)


def _structured_tool_calls_present(result: Any) -> bool:
    choice = _structured_choice(result)
    message = _structured_message(choice) if choice is not None else None
    if isinstance(message, dict):
        return bool(message.get("tool_calls")) or message.get("function_call") is not None
    return bool(getattr(message, "tool_calls", None)) or (
        getattr(message, "function_call", None) is not None)


def _structured_validation_failure(exc: BaseException) -> bool:
    """Whether ``exc`` is a structured-output parse/validation failure.

    Walks the exception cause chain and matches only TYPED failures
    (``pydantic.ValidationError`` / ``json.JSONDecodeError``). Provider error
    text is never inspected: Instructor embeds the model's failed output in
    its wrapper message, so a raw-content match could misclassify a transport
    failure as malformed output. This is the authoritative parse signal.
    """
    try:
        from pydantic import ValidationError as _PydanticValidationError
    except Exception:  # noqa: BLE001 — pydantic is a core dependency
        _PydanticValidationError = ()

    seen: Set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, json.JSONDecodeError):
            return True
        if _PydanticValidationError and isinstance(
                current, _PydanticValidationError):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _structured_single_attempt_exhausted(exc: BaseException) -> bool:
    """Whether Instructor asked for a re-ask that the probe bound refused.

    A ``single_attempt`` probe allows one wire call. Instructor raises the
    typed ``_SingleAttemptLimitExceeded`` when it tries to re-ask — which it
    does only after an unusable response. The caller must additionally verify
    a response was received, so this never turns a transport failure into
    malformed output.
    """
    seen: Set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, _SingleAttemptLimitExceeded):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _response_field(response: Any, name: str, default: Any = None) -> Any:
    if isinstance(response, dict):
        return response.get(name, default)
    fields = getattr(response, "__dict__", None)
    if isinstance(fields, dict):
        if name in fields:
            return fields[name]
        if not hasattr(type(response), name):
            return default
    return getattr(response, name, default)


def _completion_payload(choice: Any) -> tuple[Any, Any, Any]:
    if choice is None:
        return None, None, None
    message = _response_field(choice, "message")
    if message is None:
        return None, None, None
    return (
        _response_field(message, "content"),
        _response_field(message, "tool_calls"),
        _response_field(message, "function_call"),
    )


def _completion_has_payload(choice: Any) -> bool:
    content, tool_calls, function_call = _completion_payload(choice)
    return (
        not _visible_content_missing(content)
        or bool(tool_calls)
        or function_call is not None
    )


def _jsonable_response_value(value: Any) -> Any:
    if isinstance(value, list):
        return [_jsonable_response_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _jsonable_response_value(item) for key, item in value.items()}
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return model_dump(exclude_none=True)
    return value


def _completion_message_dict(choice: Any) -> Dict[str, Any]:
    content, tool_calls, function_call = _completion_payload(choice)
    message: Dict[str, Any] = {
        "role": "assistant",
        "content": content if content is not None else "",
    }
    if tool_calls:
        message["tool_calls"] = _jsonable_response_value(tool_calls)
    if function_call is not None:
        message["function_call"] = _jsonable_response_value(function_call)
    return message


def _response_usage(response: Any) -> Any:
    raw = getattr(response, "_raw_response", None)
    source = raw if raw is not None else response
    usage = _response_field(source, "usage")
    if usage is None:
        usage = _response_field(response, "usage")
    return usage


def _usage_complete_pair(usage: Any) -> Optional[tuple]:
    """``(prompt_tokens, completion_tokens)`` only for a COMPLETE usage report.

    A missing half is a PARTIAL report: treating it as zero would fabricate an
    authoritative no-charge settlement, so it returns ``None`` (unknown). Both
    keys must be present with non-negative integer values; ``0`` is valid.
    """
    if usage is None:
        return None

    def _present(*names):
        for name in names:
            if isinstance(usage, dict):
                if name in usage and usage[name] is not None:
                    return True
            elif getattr(usage, name, None) is not None:
                return True
        return False

    if not (_present("prompt_tokens", "input_tokens")
            and _present("completion_tokens", "output_tokens")):
        return None
    prompt = _usage_value(usage, "prompt_tokens", "input_tokens")
    completion = _usage_value(usage, "completion_tokens", "output_tokens")
    return max(int(prompt), 0), max(int(completion), 0)


def _valid_cost(cost: Any) -> Optional[float]:
    """Finite, non-negative configured cost or explicit unknown.

    Invalid pricing (negative/NaN/inf/type junk) must not become free or a
    zero/infinite reservation. The durable helper applies the same guard.
    """
    if cost is None or isinstance(cost, bool):
        # Python float(False)==0 and float(True)==1: a bool is malformed
        # pricing, not authoritative free/one-dollar pricing.
        return None
    try:
        value = float(cost)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _usage_value(usage: Any, *names: str) -> int:
    value = None
    for name in names:
        if isinstance(usage, dict):
            value = usage.get(name)
        else:
            value = getattr(usage, name, None)
        if value is not None:
            break
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _payload_token_upper(
    provider_id: Optional[str], model: Optional[str], text: Any) -> int:
    """Proven token upper bound for ONE text payload fragment.

    ``core.llm.prompt_budget.count_tokens`` returns
    ``(token_count, estimated)``. ``estimated=True`` means the count came from
    the chars/4 heuristic — it is NEVER a bound (the pre-fix estimator treated
    the flag as "exact" and used the nominal count for the heuristic branch,
    under-reserving unicode prompts by ~8x).

    No brand/provider mapping in this repo proves a served model's tokenizer
    (o200k is not mathematically monotone against cl100k, and a provider id is
    not a model contract), so the only bound used is the UTF-8 byte length:
    every supported byte/char-aligned text tokenizer emits at most one token
    per input byte, therefore ``tokens <= utf-8 bytes``. This deliberately
    over-reserves rather than guessing a smaller "exact" count; under
    hard_stop that can refuse a call near the cap, which is the safe
    direction. Unknown *pricing* is handled separately (explicit refusal),
    never as a fabricated zero.
    """
    text = "" if text is None else str(text)
    if not text:
        return 0
    from core.llm.prompt_budget import count_tokens

    counted, _estimated = count_tokens(text)
    # Reviewed finite contract (root prerequisite 4559f24a): keep the
    # model-independent UTF-8 floor for EITHER flag value. `estimated=True`
    # means the count is a chars/4 heuristic and must never lower this bound.
    return max(int(counted or 0), len(text.encode("utf-8")), 1)


def _serialized_payload_for_bound(
    messages: Any, extra_kwargs: Optional[Dict[str, Any]] = None) -> str:
    """Serialize the ACTUAL chat payload for the reservation bound.

    Roles, tool/function schemas, stop sequences and the request body shape
    all consume tokens. Inline image data is replaced with a fixed marker (a
    base64 blob is not tokenized proportionally by any provider); a bounded
    per-image allowance is added by the caller instead.
    """
    def _sanitize(value: Any) -> Any:
        if isinstance(value, list):
            return [_sanitize(item) for item in value]
        if isinstance(value, dict):
            clean = {}
            for key, item in value.items():
                if key == "image_url":
                    url = item.get("url") if isinstance(item, dict) else item
                    clean[key] = {
                        "url": "<inline-image>"
                        if isinstance(url, str) and url.startswith("data:")
                        else url,
                    }
                else:
                    clean[key] = _sanitize(item)
            return clean
        return value

    payload: Dict[str, Any] = {"messages": _sanitize(messages)}
    if extra_kwargs:
        payload["request"] = _sanitize(extra_kwargs)
    try:
        return json.dumps(payload, ensure_ascii=False, default=str)
    except Exception:
        return str(payload)


def _has_inline_image(messages: Any) -> bool:
    """True when the request carries a multimodal image part.

    There is no proven token upper bound for an arbitrary image/resolution/
    provider combination, so an image request is normally admitted with an
    explicit UNKNOWN bound: hard_stop refuses before dispatch, while
    no-limit/observe modes run with unknown liability retained. A fixed
    per-image token allowance would be a fabricated bound.

    Authoritative numeric-zero configured pricing is the ONE exception: at
    $0 per token the image token count cannot change the cost, so a genuinely
    free route stays free and is not refused. The price contract (not a brand
    or model-name guess) is what decides; missing/invalid price remains
    unknown and refuses under hard_stop.
    """
    for message in messages or []:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            for part in content:
                if (isinstance(part, dict)
                        and part.get("type") in {"image_url", "input_image"}):
                    return True
    return False


# A single-attempt structured probe is deliberately BOUNDED: exactly one
# physical provider request, an explicit positive completion cap, and no
# images (no proven per-image token bound exists). Larger caps are refused
# before dispatch rather than silently clamped.
_SINGLE_ATTEMPT_MAX_TOKENS = 4096


def _single_attempt_configuration_error(
    *,
    provider_model: Any,
    strict_pin: Any,
    max_tokens: Any,
    image_payload: Any,
    messages: Any,
) -> Optional[str]:
    """Return why a ``single_attempt`` probe is invalid, or ``None``.

    The mode is intentionally narrow and opt-in: it is only meaningful for an
    EXACT strict pin with a bounded, caller-supplied completion cap and no
    vision payload. Validation happens before any routing, reservation or
    provider dispatch so an invalid probe can never spend or fall back.
    """
    if (
        not isinstance(provider_model, (tuple, list))
        or len(provider_model) != 2
        or not all(
            isinstance(part, str) and part.strip()
            for part in provider_model
        )
    ):
        return "an exact (provider, model) provider_model is required"
    if not strict_pin:
        return "strict_pin=True is required"
    if (
        isinstance(max_tokens, bool)
        or not isinstance(max_tokens, int)
        or max_tokens <= 0
        or max_tokens > _SINGLE_ATTEMPT_MAX_TOKENS
    ):
        return (
            "max_tokens must be a positive integer no greater than "
            f"{_SINGLE_ATTEMPT_MAX_TOKENS}"
        )
    if image_payload is not None:
        return "image_payload is not allowed"
    if _has_inline_image(messages):
        return "inline image content is not allowed"
    return None


def _usage_image_detail_is_authoritative(usage: Any) -> bool:
    """True when a provider usage report settles an image-bearing request.

    The provider's prompt/input token count already aggregates image tokens in
    the supported OpenAI-compatible and Anthropic-style reports. A complete
    report with a positive input count is therefore authoritative for THIS
    attempt's cost. If the report discloses ``image_tokens`` it must itself be
    a non-negative integer; malformed detail keeps the settlement unknown.
    Absent/partial usage, or zero input, is never treated as an image zero.
    """
    pair = _usage_complete_pair(usage)
    if pair is None or pair[0] <= 0:
        return False
    for detail_name in ("prompt_tokens_details", "input_tokens_details"):
        if isinstance(usage, dict):
            detail = usage.get(detail_name)
        else:
            detail = getattr(usage, detail_name, None)
        if detail is None:
            continue
        if isinstance(detail, dict):
            value = detail.get("image_tokens")
        else:
            value = getattr(detail, "image_tokens", None)
        if value is None:
            continue
        if isinstance(value, bool):
            return False
        try:
            tokens = int(value)
        except (TypeError, ValueError):
            return False
        if tokens < 0:
            return False
    return True


def _image_cost_is_unknown(
    messages: Any, bound: Optional[float], usage: Any = None) -> bool:
    """True only when an image request's cost has no authoritative source.

    ``bound == 0.0`` is the price contract's authoritative numeric-zero
    answer: any number of image tokens costs 0 at $0/token, so the route is
    genuinely free. A complete provider usage report with a positive input
    count is authoritative for the actual image-bearing attempt and is
    consumed for settlement. Otherwise (absent/partial usage, missing or
    invalid price) the image contribution stays explicit unknown.
    """
    if not _has_inline_image(messages):
        return False
    if bound == 0.0:
        return False
    if _usage_image_detail_is_authoritative(usage):
        return False
    return True


# Completion cap for plain (non-streaming) completions — same rationale as
# the structured path's ATOM_STRUCTURED_MAX_TOKENS: reasoning models burn
# 750–3,155+ tokens thinking BEFORE the visible answer (measured on
# minimax-m3, 2026-08-31), and without an explicit cap the provider default
# starves the answer at finish_reason='length' with content=None. The cap is
# a ceiling, not a target — short answers are unaffected.
_DEFAULT_COMPLETION_MAX_TOKENS = int(os.getenv("ATOM_COMPLETION_MAX_TOKENS", "6000"))

# One admitted physical attempt == one HTTP request. The OpenAI SDK otherwise
# retries connection/408/409/429/5xx up to 2 times per call, which are hidden
# physical requests that no reservation covers. The application's own
# provider/model ladder is the single retry owner.
_SDK_MAX_RETRIES = 0

# Providers that speak OpenRouter's unified ``reasoning`` object (the field is
# an OpenRouter extension, passed through ``extra_body`` for SDK requests).
_REASONING_GATEWAY_PROVIDERS = frozenset(
    {"openrouter", "opencode-go", "opencode", "zen"}
)
# Bounded chat reasoning budget — a fraction of the completion cap, floored and
# capped so both tiny and very large caps keep room for the visible answer.
_REASONING_CHAT_MIN_BUDGET = 1024
_REASONING_CHAT_MAX_BUDGET = 8000
# (provider, model) pairs that rejected the reasoning field (memoized, same
# pattern as _REASONING_MANDATORY) — never asked twice.
_REASONING_BUDGET_UNSUPPORTED: set = set()
# How long a (provider, model) pair is benched after empty/inactivity output.
_MODEL_COOLDOWN_SECONDS = 120.0
_MODEL_OUTPUT_COOLDOWN_UNTIL: Dict[str, float] = {}
_MODEL_OUTPUT_COOLDOWN_LOCK = threading.Lock()
_MODEL_ATTEMPT_INFLIGHT: Dict[str, float] = {}  # pair -> claimed_at epoch
# pair -> (holder label, claimed_at): WHO holds the single-flight claim
# (owner assignment 1 telemetry; guarded by the same lock).
_MODEL_ATTEMPT_HOLDERS: Dict[str, tuple] = {}
# pair -> opaque claim token: the ownership generation for conditional
# cleanup. A late worker from an expired claim must never pop a newer one.
_MODEL_ATTEMPT_TOKENS: Dict[str, str] = {}
# pair -> explicit lease expiry epoch. Kept separate from claimed_at so a
# retained worker lease can be longer than the ordinary leak TTL.
_MODEL_ATTEMPT_EXPIRY: Dict[str, float] = {}
_MODEL_ATTEMPT_INFLIGHT_LOCK = threading.Lock()
# Claims older than this are LEAKS (a hung/crashed turn that never
# released) and are stolen by the next caller — a structured call's own
# latency is bounded well below this.
_MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS = float(
    os.getenv("ATOM_MODEL_ATTEMPT_INFLIGHT_TTL", "120") or 120)

# Provider-scoped failures (a rejected credential, an exhausted quota, an
# entitlement block) mean "asking this provider for a DIFFERENT model fails the
# same way". Pausing the provider stops a turn from re-walking it model by
# model. It is deliberately time-bounded and cleared when credentials change —
# a pause, never a decommission.
_PROVIDER_COOLDOWN_SECONDS = float(
    os.getenv("ATOM_PROVIDER_FAILURE_COOLDOWN_SECONDS", "600") or 600)
_PROVIDER_RATE_LIMIT_COOLDOWN_SECONDS = float(
    os.getenv("ATOM_PROVIDER_RATE_LIMIT_COOLDOWN_SECONDS", "60") or 60)
#: Credit/quota exhaustion is ACCOUNT-level and persists until a top-up,
#: but the top-up can land any minute — bench long enough that one 402
#: stops costing every subsequent call a round trip, short enough that a
#: refill recovers without a restart (user directive 2026-09-22: healthy
#: providers like opencode-go must serve while another's balance is low).
# ACCOUNT-LEVEL CREDIT COOLDOWN (2026-10-03, the taught-employee job):
# the default 300s re-admitted a credit-dead gateway to the TOP of the
# ranking mid-job (benched 22:46, expired 22:51, its 402s killed the next
# reply while opencode-go sat healthy). A balance does not refill in five
# minutes — an account-level quota failure now benches the provider for
# 30 minutes by default; the operator's top-up clears it naturally on the
# next successful call, and ATOM_PROVIDER_QUOTA_COOLDOWN_SECONDS still
# overrides.
_PROVIDER_QUOTA_COOLDOWN_SECONDS = float(
    os.getenv("ATOM_PROVIDER_QUOTA_COOLDOWN_SECONDS", "1800") or 1800)
_PROVIDER_COOLDOWN_UNTIL: Dict[str, float] = {}
_PROVIDER_COOLDOWN_REASON: Dict[str, tuple] = {}
_PROVIDER_COOLDOWN_LOCK = threading.Lock()

#: ONE-SHOT stale-discovery refresh guard (2026-09-23): provider → epoch of
#: its last exhaustion-triggered discovery attempt. A provider whose
#: discovery endpoint is down must not turn every exhausted cascade into a
#: discovery retry — one attempt per provider per window, then wait.
_DISCOVERY_REFRESH_ATTEMPTED_AT: Dict[str, float] = {}
_DISCOVERY_REFRESH_LOCK = threading.Lock()
_RANKING_SKIPS_CTX: contextvars.ContextVar[Optional[List[Dict[str, Any]]]] = (
    contextvars.ContextVar("atom_ranking_skips", default=None)
)
_DISCOVERY_REFRESH_WINDOW_SECONDS = float(
    os.getenv("ATOM_ROUTE_DISCOVERY_REFRESH_WINDOW_SECONDS", "600") or 600)

_load_pair_memos()


def _interleave_provider_families(
    candidates: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    families: Dict[str, List[Dict[str, Any]]] = {}
    for candidate in candidates:
        families.setdefault(str(candidate.get("provider") or ""), []).append(
            candidate)
    if len(families) < 2:
        return list(candidates)
    ordered: List[Dict[str, Any]] = []
    while any(families.values()):
        for family in list(families):
            if families[family]:
                ordered.append(families[family].pop(0))
    return ordered


def _interactive_flag_best_effort() -> Optional[bool]:
    """Whether the CURRENT call runs under interactive-chat rules.

    Recorded in the exclusion trace because the interactive-only latency
    cap firing inside a BACKGROUND continuation (forked task inheriting the
    request's context) is its own defect class: the async tier's 150s edit
    bound is judged by the 25s interactive cap and a healthy-but-slower
    route is skipped on the FIRST attempt (live 2026-09-23, continuation
    ab86e7bf attempt 1: zero dispatches in 1.3s). Recorded, never bypassed
    here."""
    try:
        from core.llm.interactive_context import is_interactive_chat

        return bool(is_interactive_chat())
    except Exception:  # noqa: BLE001 — diagnostic only
        return None


# Provider tier mapping for cost optimization
PROVIDER_TIERS = {
    # Budget tier - cheapest, good for simple tasks
    "budget": ["deepseek", "moonshot", "glm", "ollama", "opencode-go"],
    # Mid tier - balanced cost/quality
    "mid": ["anthropic", "gemini", "mistral"],
    # Premium tier - best quality, higher cost
    "premium": ["openai", "anthropic", "glm"],
    # Specialized - task-specific
    "code": ["deepseek", "openai", "opencode-go"],
    "math": ["deepseek", "openai"],
    "creative": ["anthropic", "openai"],
}

# Model recommendations per provider (2026 Frontier Refresh)
COST_EFFICIENT_MODELS = {
    "openai": {
        QueryComplexity.SIMPLE: "o4-mini",
        QueryComplexity.MODERATE: "o4-mini",
        QueryComplexity.COMPLEX: "o3-mini",
        # Flagship slot (matches anthropic->mythos-5, gemini->3-pro): the
        # static fallback serves ADVANCED with the provider's current SOTA.
        # gpt-6-astra (2026-09-03) replaces gpt-5.6-sol.
        QueryComplexity.ADVANCED: "gpt-6-astra",
    },
    "anthropic": {
        QueryComplexity.SIMPLE: "claude-3-haiku-20240307",
        QueryComplexity.MODERATE: "claude-3-haiku-20240307",
        QueryComplexity.COMPLEX: "claude-3-5-sonnet",
        QueryComplexity.ADVANCED: "claude-mythos-5",
    },
    "deepseek": {
        QueryComplexity.SIMPLE: "deepseek-flash",
        QueryComplexity.MODERATE: "deepseek-flash",
        QueryComplexity.COMPLEX: "deepseek-flash",
        QueryComplexity.ADVANCED: "deepseek-flash",
    },
    "gemini": {
        QueryComplexity.SIMPLE: "gemini-3.5-flash",
        QueryComplexity.MODERATE: "gemini-3.5-flash",
        QueryComplexity.COMPLEX: "gemini-3.5-flash",
        QueryComplexity.ADVANCED: "gemini-3-pro",
    },
    "moonshot": {  # Moonshot AI (Kimi family)
        QueryComplexity.SIMPLE: "moonshot/kimi-k2-thinking",
        QueryComplexity.MODERATE: "moonshot/kimi-k2-thinking",
        QueryComplexity.COMPLEX: "kimi-k3",
        QueryComplexity.ADVANCED: "kimi-k3",
    },
    "minimax": {
        QueryComplexity.SIMPLE: "MiniMax-M3-highspeed",
        QueryComplexity.MODERATE: "MiniMax-M3-highspeed",
        QueryComplexity.COMPLEX: "MiniMax-M3",
        QueryComplexity.ADVANCED: "MiniMax-M3",
    },
    "lux": {  # LUX Computer Use (Claude 3.5 Sonnet based)
        QueryComplexity.SIMPLE: "lux-1.0",
        QueryComplexity.MODERATE: "lux-1.0",
        QueryComplexity.COMPLEX: "lux-1.0",
        QueryComplexity.ADVANCED: "lux-1.0",
    },
    "qwen": {
        QueryComplexity.SIMPLE: "qwen-plus",
        QueryComplexity.MODERATE: "qwen-plus",
        QueryComplexity.COMPLEX: "qwen-plus",
        QueryComplexity.ADVANCED: "qwen-max",
    },
    "xiaomi": {
        QueryComplexity.SIMPLE: "xiaomi/mimo-v2.5-pro",
        QueryComplexity.MODERATE: "xiaomi/mimo-v2.5-pro",
        QueryComplexity.COMPLEX: "xiaomi/mimo-v2.5-pro",
        QueryComplexity.ADVANCED: "xiaomi/mimo-v2.5-pro",
    },
    "ollama": {
        # One local model, actually pulled (`ollama list` is the source of
        # truth — routing to catalog names that aren't pulled 404s every
        # request). llama3.1 (not llama3): the structured-generation path
        # uses tools, which plain llama3 does not support in Ollama.
        QueryComplexity.SIMPLE: "llama3.1:8b",
        QueryComplexity.MODERATE: "llama3.1:8b",
        QueryComplexity.COMPLEX: "llama3.1:8b",
        QueryComplexity.ADVANCED: "llama3.1:8b",
    },
    "glm": {  # Zhipu AI GLM family — OpenAI-compatible API
        QueryComplexity.SIMPLE: "glm-4.5",
        QueryComplexity.MODERATE: "glm-4.6",
        QueryComplexity.COMPLEX: "glm-5",
        QueryComplexity.ADVANCED: "glm-5.2",  # Latest flagship (June 2026) — 1M ctx, reasoning
    },
    "mistral": {
        QueryComplexity.SIMPLE: "mistral-small",
        QueryComplexity.MODERATE: "mistral-medium",
        QueryComplexity.COMPLEX: "mistral-large-latest",
        QueryComplexity.ADVANCED: "mistral-large-latest",
    },
    "groq": {  # Ultra-fast inference (Llama models)
        QueryComplexity.SIMPLE: "llama-3.1-8b-instant",
        QueryComplexity.MODERATE: "llama-3.1-8b-instant",
        QueryComplexity.COMPLEX: "llama-3.3-70b-versatile",
        QueryComplexity.ADVANCED: "llama-3.3-70b-versatile",
    },
    "openrouter": {  # OpenRouter — gateway to 300+ models via one key
        # Chinese models throughout (OpenRouter catalog, Aug 2026, all
        # tool-capable): minimax-m3 for routine turns ($0.30/$1.20 per M —
        # recall-capable and ~7x cheaper than claude-sonnet-5), DeepSeek V4
        # Pro for heavy turns ($0.51/$1.02 — Sonnet-5 class at 4-10x less).
        # BPC value ranking overrides this map per-call when the pricing
        # cache has openrouter entries; this is the fallback.
        QueryComplexity.SIMPLE: "minimax/minimax-m3",
        QueryComplexity.MODERATE: "minimax/minimax-m3",
        QueryComplexity.COMPLEX: "deepseek/deepseek-v4-pro",
        QueryComplexity.ADVANCED: "deepseek/deepseek-v4-pro",
    },
    "opencode-go": {  # OpenCode Go — low-cost subscription via OpenCode Zen gateway
        # https://opencode.ai/zen — tested+verified open coding models served
        # by the OpenCode team; one subscription key, no per-provider signups.
        # Live-measured 2026-10-15 on the Go key: deepseek-v4.1-flash is the
        # cheapest ENTITLED paid model (legacy deepseek-v4-flash is no longer
        # in the authenticated catalog); pro/coding models sit above it.
        QueryComplexity.SIMPLE: "deepseek-v4.1-flash",
        QueryComplexity.MODERATE: "deepseek-v4.1-flash",
        QueryComplexity.COMPLEX: "deepseek-v4-pro",
        QueryComplexity.ADVANCED: "kimi-k2.7-code",
    },
}

# Ladder order for complexity comparisons (SIMPLE < MODERATE < COMPLEX < ADVANCED).
_COMPLEXITY_ORDER = {
    QueryComplexity.SIMPLE: 0,
    QueryComplexity.MODERATE: 1,
    QueryComplexity.COMPLEX: 2,
    QueryComplexity.ADVANCED: 3,
}

# Frontier-reserved models: the most expensive flagship tier serves ONLY the
# hardest requests. Value ranking alone can't express this — a 100-quality
# model passes every min_quality floor (SIMPLE 85 / COMPLEX 88 / ADVANCED 90),
# and cost competes it down only while a healthy cheap pool exists; a pricing
# cache with few cheap entries lets the flagship win routine turns at 10-30x
# the going rate. A model listed here is excluded from the BPC pool for any
# complexity below its floor. When Phase 68 cognitive-tier steering is active
# the cognitive ladder expresses difficulty instead (see
# FRONTIER_RESERVED_MIN_COGNITIVE_TIER).
FRONTIER_RESERVED_MIN_COMPLEXITY = {
    # gpt-6-astra ($10/$50 per MTok — priciest OpenAI model): ADVANCED is the
    # classifier's top rung ("code, math, analysis"). COMPLEX ("multi-step
    # reasoning") still has frontier-class options at a fraction of the price
    # (gemini-3-pro, kimi-k3, deepseek-v3.2-speciale), so the flagship stays
    # above it.
    "gpt-6-astra": QueryComplexity.ADVANCED,
}

# Cognitive-ladder floor for FRONTIER_RESERVED_MIN_COMPLEXITY entries, used
# when cognitive_tier steering is active and the BPC complexity no longer
# carries the difficulty signal: only the top cognitive tier qualifies.
FRONTIER_RESERVED_MIN_COGNITIVE_TIER = CognitiveTier.COMPLEX


def _task_requires_tools(agent_id: Optional[str], task_type: Optional[str]) -> bool:
    """Agentic AND computer-use turns need tool-capable models.

    The computer-use loop drives the desktop through structured action JSON
    on every step (a tools-family workload), so tool-blind candidates must
    not win those turns either.
    """
    return agent_id is not None or task_type in ("agentic", "computer_use")


def _frontier_reserved_floor(model_id: str) -> Optional[QueryComplexity]:
    """FRONTIER_RESERVED_MIN_COMPLEXITY lookup that survives composite ids.

    The pricing cache keys litellm entries as "openai/gpt-6-astra" while the
    gate map keys the bare name — an exact .get() silently MISSED the
    composite form, so a catalog-sourced astra escaped the frontier-reserved
    floor entirely. Try exact, then progressively stripped prefixes (same
    convention as _model_supports_vision / _filter_by_capabilities).
    """
    if model_id in FRONTIER_RESERVED_MIN_COMPLEXITY:
        return FRONTIER_RESERVED_MIN_COMPLEXITY[model_id]
    base = model_id or ""
    while "/" in base:
        base = base.split("/", 1)[1]
        if base in FRONTIER_RESERVED_MIN_COMPLEXITY:
            return FRONTIER_RESERVED_MIN_COMPLEXITY[base]
    return None


# Models that do not support tool calling or agentic runtimes (Phase 6.6)
# DEPRECATED: Use pricing_fetcher._model_supports_tools() instead
# This list is kept for reference/backwards compatibility only
# The pricing cache dynamically infers tool support from model metadata
MODELS_WITHOUT_TOOLS = {
    "deepseek-v3.2-speciale",
}

# OpenCode Go free-usage vs subscription-paid split.
# Per the live Zen models endpoint (2026-10-15): free models carry a "-free"
# suffix in their gateway ID (deepseek-v4.1-flash-free, mimo-v2.6-flash-free,
# longcat-2.5-preview-free, nemotron-3.5-lightning-free, ...) plus the free
# stealth id "big-pickle", and are "available for a limited time". Their free
# allowance can be exhausted — the gateway then returns CreditsError /
# "Insufficient balance" even with an ACTIVE subscription, while the paid
# models would complete fine. When a free-usage attempt fails with an
# insufficient-balance error, the same request is retried on a paid model
# before falling back to other providers. Override via env:
#   OPENCODE_FREE_PAID_FALLBACK='{"deepseek-v4.1-flash-free": "deepseek-v4.1-flash"}'
OPCODE_FREE_MODEL_SUFFIX = "-free"

# Documented paid-sibling fallbacks (model ID as listed on opencode.ai/zen).
# Legacy "-free" ids are kept so older gateway lineups still map to their
# sibling. Any free model WITHOUT an explicit entry falls back to the cheapest
# CURRENT paid model (deepseek-v4.1-flash, $0.30/$1.20 per 1M tokens —
# live-measured as the cheapest model entitled on the Go subscription key).
OPCODE_FREE_MODEL_PAID_FALLBACK_DEFAULTS = {
    "deepseek-v4.1-flash-free": "deepseek-v4.1-flash",
    "mimo-v2.6-flash-free": "minimax-m2.7",
    "deepseek-v4-flash-free": "deepseek-v4-flash",  # legacy free ID
    "mimo-v2.5-free": "minimax-m2.7",               # legacy free ID
}


def _is_opencode_free_model(model: str) -> bool:
    """True for OpenCode Zen free-usage models (documented "-free" suffix)."""
    return model.endswith(OPCODE_FREE_MODEL_SUFFIX)


#: The ONE provider identity whose verified free catalog is authoritative for
#: physical-attempt admission. A "-free" suffix, an alias ID, or the same model
#: name on any other provider is NOT evidence of a free route.
OPCODE_FREE_CATALOG_PROVIDER = "opencode-go"


def _catalog_trusted_free_route(provider_id: str, model: str) -> bool:
    """True only for an ALREADY-SELECTED curated OpenCode Go free route.

    The fact comes from the shared provider catalog
    (:data:`core.llm.opencode_catalog.OPCODE_KNOWN_FREE_MODELS`), which is the
    trusted record of which gateway IDs are genuinely free — it is not derived
    from an absent price or a ``-free`` suffix. Provider-qualified on purpose:
    the same model name on another provider stays unknown. This never widens
    the pricing/ranking catalog; callers have already passed the dispatch
    route gate, and an explicit price (even one conflicting with the free
    entry) always wins over this fact.
    """
    if provider_id != OPCODE_FREE_CATALOG_PROVIDER:
        return False
    # Imported lazily so the catalog module remains reloadable/monkeypatchable
    # in tests and this hot module does not gain an import-time dependency.
    from core.llm.opencode_catalog import OPCODE_KNOWN_FREE_MODELS

    return model in OPCODE_KNOWN_FREE_MODELS


def _dynamic_price_row_present(fetcher: Any, model: str) -> bool:
    """True when the configured catalog HAS a row for ``model``.

    ``estimate_cost`` returns ``None`` for two different states: the model is
    truly absent/unknown, or a row IS present but its explicit monetary
    material is partial/invalid. Only the first may fall through to the static
    fallback or the curated free fact; masking a present-but-unusable row would
    turn invalid pricing into a plausible charge (or into free). Fetchers
    without the probe (test doubles) keep the historical fallback behavior.
    """
    probe = getattr(fetcher, "get_model_price", None)
    if not callable(probe):
        return False
    try:
        return probe(model) is not None
    except Exception:
        # Cannot prove absence: treat the row as present so invalid material
        # is never silently replaced by a fallback or a free fact.
        return True


def _pricing_cache_is_stale(fetcher: Any) -> bool:
    """True when a fetcher's dynamic cache has expired under existing policy.

    Reuses ``DynamicPricingFetcher._is_cache_valid`` (the 24h last_fetch
    policy). Simple test doubles/static catalog objects without that contract
    keep their historical behavior; a real fetcher lacking ``last_fetch``
    (an uninitialized test scratch object) is also treated as static, while an
    unreadable freshness check fails closed for present dynamic rows.
    """
    checker = getattr(fetcher, "_is_cache_valid", None)
    if not callable(checker):
        return False
    try:
        return not bool(checker())
    except AttributeError:
        # Hand-built/static catalog objects may omit last_fetch entirely;
        # without the freshness contract they keep historical behavior.
        return False
    except Exception:
        return True


def _stale_dynamic_price_is_withheld(fetcher: Any, model: str) -> bool:
    """True when stale dynamic evidence may not authorize a NEW reservation.

    A fresh cache is unchanged. When stale, a present catalog row is withheld
    as unknown (never masked by the static fallback); a provably absent row
    keeps the static-catalog path. A stale fetcher without a row probe cannot
    prove absence, so it also withholds rather than inventing static authority.
    """
    if not _pricing_cache_is_stale(fetcher):
        return False
    probe = getattr(fetcher, "get_model_price", None)
    if not callable(probe):
        return True
    return _dynamic_price_row_present(fetcher, model)


def _configured_audio_cost(
    fetcher: Any, model: str, audio_seconds: Optional[float],
    *, require_fresh_dynamic: bool = False,
) -> Optional[float]:
    """Configured USD cost for ``audio_seconds`` of TIME-billed audio.

    Time is the quantity: a token estimate (or a byte length) is not a valid
    substitute. In particular this never routes audio through the per-token
    ``estimate_cost``: a token estimator multiplies a fabricated token count
    and would price an audio attempt on a quantity the provider does not
    bill. The same model-price catalog is reused: an explicit per-second (or
    per-minute) rate wins, a present-but-unusable row is unknown (never masked
    by a static/fallback price), and the static table is consulted only for
    its exact documented model identity.

    With ``require_fresh_dynamic`` (new-reservation admission), a stale
    dynamic audio row is withheld as unknown instead of falling through to the
    static table. Display/settlement callers keep the default false so the
    retained catalog still prices actual usage.
    """
    if audio_seconds is None or isinstance(audio_seconds, bool):
        return None
    try:
        seconds = float(audio_seconds)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    if fetcher is None:
        return _valid_cost(get_llm_audio_cost(model, seconds))
    if require_fresh_dynamic and _stale_dynamic_price_is_withheld(
            fetcher, model):
        return None

    audio_estimate = getattr(fetcher, "estimate_audio_cost", None)
    if callable(audio_estimate):
        try:
            cost = audio_estimate(model, seconds)
        except Exception:
            cost = None
        if cost is not None:
            return _valid_cost(cost)

    price_probe = getattr(fetcher, "get_model_price", None)
    if callable(price_probe):
        try:
            pricing = price_probe(model)
        except Exception:
            # Cannot prove absence: never replace an unreadable configured row
            # with a fallback/free fact.
            return None
        if pricing is not None:
            rate = DynamicPricingFetcher.audio_rate_per_second(pricing)
            if rate is None:
                return None
            return _valid_cost(rate * seconds)

    # No configured audio row is readable: only a static price for this exact
    # model identity may fill the gap. Unknown stays unknown (None).
    return _valid_cost(get_llm_audio_cost(model, seconds))


def _route_audio_cost(
    audio_rate_per_second: Any, audio_seconds: Optional[float],
) -> Optional[float]:
    """USD cost for TIME-billed audio at ONE admitted route's exact rate.

    A registered local route carries its owning workspace's per-second rate
    declaration. That declaration is the ONLY pricing authority for the call:
    the shared/global catalog has no entry attributable to a workspace-defined
    endpoint, and falling back to it would either invent a price or mask an
    invalid declaration. An explicit numeric zero is authoritative free;
    missing/invalid rates or durations stay explicit unknown (``None``).
    """
    rate = _valid_cost(audio_rate_per_second)
    if rate is None:
        return None
    if audio_seconds is None or isinstance(audio_seconds, bool):
        return None
    try:
        seconds = float(audio_seconds)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return _valid_cost(rate * seconds)


def _positive_seconds(value: Any) -> Optional[float]:
    """Finite positive duration in seconds, or ``None``.

    Used for durations that are evidence of the billed quantity. Zero,
    negatives, NaN/inf, bools and non-numerics are not durations.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return seconds


def _read_audio_payload(file: Any) -> tuple:
    """Read audio bytes for duration probing without consuming the transport.

    Returns ``(data, transport_file, filename)``. A seekable file-like object
    is rewound to its original position; a non-seekable stream is replaced by
    an equivalent ``BytesIO`` so the one physical dispatch still receives all
    of the bytes. Unreadable/test objects yield ``(None, file, name)``.
    """
    name = getattr(file, "name", None)
    if isinstance(file, (tuple, list)) and len(file) >= 2:
        if isinstance(file[0], str):
            name = file[0]
        payload = file[1]
        if isinstance(payload, (bytes, bytearray, memoryview)):
            return bytes(payload), file, name
    if isinstance(file, (bytes, bytearray, memoryview)):
        return bytes(file), file, name

    reader = getattr(file, "read", None)
    if callable(reader):
        position = None
        try:
            position = file.tell()
        except Exception:
            position = None
        try:
            payload = reader()
        except Exception:
            return None, file, name
        if isinstance(payload, (bytes, bytearray, memoryview)):
            data = bytes(payload)
            if position is not None:
                try:
                    file.seek(position)
                    return data, file, name
                except Exception:
                    pass
            replacement = io.BytesIO(data)
            if isinstance(name, str) and name:
                try:
                    replacement.name = name
                except Exception:
                    pass
            return data, replacement, name
        return None, file, name

    if isinstance(file, (str, os.PathLike)):
        try:
            with open(file, "rb") as handle:
                return handle.read(), file, os.fspath(file)
        except Exception:
            return None, file, name
    return None, file, name


def _audio_duration_from_response(response: Any) -> Optional[float]:
    """Audio duration the provider reports for the completed call.

    Trusted as the settlement quantity (post-dispatch) only: OpenAI's
    ``verbose_json`` reports the duration it actually billed. It is never used
    to shape the pre-dispatch reservation, and a missing/invalid value returns
    ``None`` (explicit unknown liability) instead of a fabricated number.
    """
    for field in ("duration", "audio_duration"):
        seconds = _positive_seconds(_response_field(response, field))
        if seconds is not None:
            return seconds
    usage = _response_usage(response)
    for field in ("duration", "audio_duration", "seconds"):
        value = _response_field(usage, field) if usage is not None else None
        seconds = _positive_seconds(value)
        if seconds is not None:
            return seconds
    return None


def _opencode_free_paid_fallback() -> dict:
    raw = os.getenv("OPENCODE_FREE_PAID_FALLBACK", "").strip()
    if raw:
        try:
            overrides = json.loads(raw)
            if isinstance(overrides, dict):
                return {k: v for k, v in overrides.items() if isinstance(v, str)}
            logger.warning("OPENCODE_FREE_PAID_FALLBACK must be a JSON object — ignoring")
        except (ValueError, TypeError):
            logger.warning("OPENCODE_FREE_PAID_FALLBACK is not valid JSON — ignoring")
    return dict(OPCODE_FREE_MODEL_PAID_FALLBACK_DEFAULTS)


def _opencode_paid_fallback_model(model: str) -> Optional[str]:
    """Map a free-usage model to the subscription-paid model to retry with."""
    if not _is_opencode_free_model(model):
        return None
    fallbacks = _opencode_free_paid_fallback()
    paid = fallbacks.get(model)
    if paid:
        return paid
    return "deepseek-v4.1-flash"  # cheapest current paid model (Go key, 2026-10-15)


# Free-usage models to retry with when the PAID tier is out of credits.
# The subscription balance can be exhausted (CreditsError on every paid
# model) while the "-free" allowance still works — verified live against the
# Zen gateway on 2026-09. IDs refreshed 2026-10-15 from the live models
# endpoint (laguna-s-2.1-free / nemotron-3-ultra-free are no longer served).
# NOTE: since 2026-10 the free tier answers 403 "can only be used from within
# OpenCode" for direct API clients — the chain is kept for in-OpenCode /
# future routes, and failures fall through to other providers as before.
# Override via env: OPENCODE_FREE_TIER_MODELS='["model-a-free", ...]'
OPCODE_FREE_TIER_FALLBACK_DEFAULTS = [
    "nemotron-3.5-lightning-free",
    "deepseek-v4.1-flash-free",
    "longcat-2.5-preview-free",
]


def _opencode_free_tier_fallbacks(model: str) -> list:
    """Ordered fallback chain for an opencode model that hit a budget error.

    Free model → its paid sibling first, then the verified free tier.
    Paid model → straight to the free tier (the paid balance is gone).
    """
    raw = os.getenv("OPENCODE_FREE_TIER_MODELS", "").strip()
    chain: list = []
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                chain = [m for m in parsed if isinstance(m, str)]
            else:
                logger.warning("OPENCODE_FREE_TIER_MODELS must be a JSON list — ignoring")
        except (ValueError, TypeError):
            logger.warning("OPENCODE_FREE_TIER_MODELS is not valid JSON — ignoring")
    if not chain:
        chain = list(OPCODE_FREE_TIER_FALLBACK_DEFAULTS)
    chain = [m for m in chain if m != model]
    if _is_opencode_free_model(model):
        paid = _opencode_paid_fallback_model(model)
        if paid and paid != model:
            chain.insert(0, paid)
    return chain


# --- OpenRouter: budget-exhausted → free-model fallback (round 80w2) ---
# OpenRouter serves many models with a ":free" variant that has no per-token
# cost but lower rate limits. When the user's credits are exhausted on a
# paid model, retry on the :free sibling before skipping the provider.
# Refreshed 2026-10-15 against the live catalog: the old targets
# (google/gemma-2-9b-it:free, meta-llama/llama-3.1-8b-instruct:free) are no
# longer served. Default = nvidia/nemotron-3-super-120b-a12b:free —
# live-verified (tools + structured output, 262K context); the 2026 flash/
# coding picks map there too.
OPENROUTER_FREE_FALLBACK_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"

OPENROUTER_PAID_FREE_FALLBACK_DEFAULTS = {
    "minimax/minimax-m3": OPENROUTER_FREE_FALLBACK_MODEL,
    "deepseek/deepseek-v4-pro": OPENROUTER_FREE_FALLBACK_MODEL,
    "openai/gpt-4o-mini": OPENROUTER_FREE_FALLBACK_MODEL,
}

_openrouter_free_fallback_cache: dict | None = None


def _openrouter_free_fallback() -> dict:
    """Read OPENROUTER_FREE_FALLBACK env override or return defaults."""
    global _openrouter_free_fallback_cache
    if _openrouter_free_fallback_cache is not None:
        return _openrouter_free_fallback_cache
    raw = os.getenv("OPENROUTER_FREE_FALLBACK", "").strip()
    if raw:
        try:
            overrides = json.loads(raw)
            if isinstance(overrides, dict):
                result = {k: v for k, v in overrides.items() if isinstance(v, str)}
                _openrouter_free_fallback_cache = result
                return result
            logger.warning("OPENROUTER_FREE_FALLBACK must be a JSON object — ignoring")
        except (ValueError, TypeError):
            logger.warning("OPENROUTER_FREE_FALLBACK is not valid JSON — ignoring")
    _openrouter_free_fallback_cache = dict(OPENROUTER_PAID_FREE_FALLBACK_DEFAULTS)
    return _openrouter_free_fallback_cache


def _openrouter_free_fallback_model(model: str) -> Optional[str]:
    """Map an OpenRouter paid model to its :free fallback variant.

    Returns None if the model already ends with ":free" (nothing to fall
    back to) or no mapping exists and no default free model is available.
    """
    if model.endswith(":free"):
        return None
    fallbacks = _openrouter_free_fallback()
    free = fallbacks.get(model)
    if free:
        return free
    # Default: use a known-good free model (live-verified 2026-10-15).
    return OPENROUTER_FREE_FALLBACK_MODEL


def _is_insufficient_balance_error(err: Exception) -> bool:
    """True when an LLM error means the gateway's free/credit allowance is gone.

    Matches the OpenCode Go gateway CreditsError body:
    ``{'type': 'CreditsError', 'message': 'Insufficient balance. ...'}`` — but
    stays loose so any provider reporting credit exhaustion triggers the paid
    retry path.
    """
    text = str(err).lower()
    return (
        "insufficient balance" in text
        or "creditserror" in text
        or "credit limit" in text
        or "insufficient credit" in text
        or "requires more credits" in text
        or "can only afford" in text
        or "fewer max_tokens" in text
        or "payment required" in text
        or ("billing" in text and "401" in text)
    )


# Minimum quality scores by CognitiveTier for model filtering
MIN_QUALITY_BY_TIER = {
    CognitiveTier.MICRO: 0,
    CognitiveTier.STANDARD: 80,
    CognitiveTier.VERSATILE: 86,
    CognitiveTier.HEAVY: 90,
    CognitiveTier.COMPLEX: 94,
}

# Phase 14.5: Coordinated Multimodal Reasoning
# DEPRECATED: Use pricing_fetcher._model_supports_vision() instead
# This list is kept for reference/backwards compatibility only
# The pricing cache dynamically infers vision support from model metadata
REASONING_MODELS_WITHOUT_VISION = {
    "deepseek-v3.2",
    "deepseek-v3.2-speciale",
    "o3",
    "o3-mini",
    "deepseek-chat",
    "MiniMax-M3"
}

VISION_ONLY_MODELS = {
    "janus-pro-7b",
    "janus-pro-1.3b",
}


def _get_drift_detector():
    """R82 module hook: lazy drift-detector accessor (monkeypatchable in tests)."""
    from core.llm.model_provenance import get_drift_detector

    return get_drift_detector()


def key_store_signature():
    """Opaque, CONTENT-derived revision of the durable BYOK key store.

    Uses the runtime manager's non-secret credential fingerprint (provider, key
    identity, environment, tenant, key hash, active flag), so a same-size
    rewrite inside one mtime tick is still detected. Falls back to the file
    stat only when no manager is available.
    """
    import os as _os
    manager = None
    try:
        from core.byok_endpoints import get_byok_manager

        manager = get_byok_manager()
    except Exception:  # noqa: BLE001 — signature is best effort
        manager = None
    fingerprint = getattr(manager, "credential_fingerprint", None)
    if callable(fingerprint):
        try:
            value = fingerprint()
            if value:
                return "content:%s" % value
        except Exception:  # noqa: BLE001
            pass
    path = _os.getenv("BYOK_KEYS_FILE") or getattr(
        core.byok_endpoints, "BYOK_KEYS_FILE", None)
    if not path:
        return None
    try:
        st = _os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def classify_query_complexity(
    prompt: str, task_type: Optional[str] = None,
) -> QueryComplexity:
    """Canonical task-difficulty classifier shared by routing and policy.

    This is the exact heuristic previously embedded in
    ``BYOKHandler.analyze_query_complexity``. It is a module-level pure
    function so task-autonomy policy can reuse the SAME difficulty
    classification without constructing a provider handler or maintaining a
    second classifier. The method below delegates here, preserving every
    existing caller.
    """
    # 1. Length-based scoring (estimated tokens)
    estimated_tokens = len(prompt) / 4
    complexity_score = 0

    if estimated_tokens >= 2000:
        complexity_score += 3
    elif estimated_tokens >= 500:
        complexity_score += 2
    elif estimated_tokens >= 100:
        complexity_score += 1

    # 2. Regex-based vocabulary analysis
    # Using word boundaries \b to avoid matches inside other words
    # Code vocabulary: words that double as everyday English ("try",
    # "return", "import", "class", "print", "final"…) were removed after
    # "try again" scored +3 and routed a trivial chat turn to the premium
    # tier. What remains is unambiguous in business chat; the leftover
    # weight still requires corroboration (code fence or a 2nd match).
    patterns = {
        "simple": (r"\b(hello|hi|thanks|greetings|summarize|translate|list|what is|who is|define|how do i|simplify|brief|basic|short|quick|simple)\b", -2),
        "moderate": (r"\b(analyze|compare|evaluate|synthesize|explain|describe|detailed|background|concept|history|nuance|opinion|critique|pros and cons|advantages|disadvantages)\b", 1),
        "technical": (r"\b(calculate|equation|formula|solve|integral|derivative|calculus|geometry|algebra|math|maths|theorem|statistics|probability|regression|vector|matrix|tensor|log|exp|pow|sqrt|abs|sin|cos|tan|pi|infinity|prime|physics|chemistry|biology|science)\b", 3),
        "code": (r"\b(code|coding|debug|debugging|optimize|optimization|refactor|refactoring|snippet|api|endpoint|webhook|sql|postgresql|mongodb|redis|json|xml|yaml|docker|kubernetes|aws|lambda|gcp|azure|async|await|typedef)\b", 3),
        "advanced": (r"\b(architecture|architecting|security audit|vulnerability|cryptography|encryption|decryption|authentication|authorization|auth|oauth|jwt|performance|bottleneck|concurrency|multithread|parallel|distributed|scale|scaling|load balance|cluster|proprietary|reverse engineer|obfuscate|obfuscation|enterprise|global|large-scale|purchase order|purchase orders)\b", 5)
    }

    # Check for code blocks (significant weight)
    has_code_fence = "```" in prompt
    if has_code_fence:
        complexity_score += 3

    code_vocab_matches = len(re.findall(patterns["code"][0], prompt, re.IGNORECASE))
    for name, (pattern, weight) in patterns.items():
        if not re.search(pattern, prompt, re.IGNORECASE):
            continue
        if name == "code" and not has_code_fence and code_vocab_matches < 2:
            # A lone technical word ("send the api docs") must not flip the
            # tier on its own — require a code fence or a second match.
            continue
        complexity_score += weight

    # 3. Task type override
    if task_type:
        if task_type == "computer_use":
            # Desktop actuation is the highest-difficulty workload the
            # router sees: irreversible real-world actions decided from
            # pixels, needing frontier vision+reasoning. This also carries
            # the frontier-reserved gate's difficulty signal — anything
            # lower would drop gpt-6-astra from its own computer-use
            # candidates (FRONTIER_RESERVED_MIN_COMPLEXITY).
            return QueryComplexity.ADVANCED
        if task_type in ["code", "analysis", "reasoning"]:
            complexity_score += 2
        elif task_type in ["chat", "general"]:
            complexity_score -= 1

    # 4. Map score to complexity level
    # Refined ranges: 2+ is COMPLEX, 5+ is ADVANCED
    if complexity_score <= 0:
        return QueryComplexity.SIMPLE
    elif complexity_score == 1:
        return QueryComplexity.MODERATE
    elif complexity_score <= 4:
        return QueryComplexity.COMPLEX
    else:
        return QueryComplexity.ADVANCED


class BYOKHandler:
    """
    Handler for LLM interactions using BYOK system with intelligent cost optimization.
    Automatically routes queries to the most cost-effective provider based on complexity.

    ``provider_policy`` is normally resolved in ``__init__``. The class
    default keeps the documented legacy behavior for bare/test handlers
    created via ``__new__``; every real constructor replaces it with the
    installation policy (or a fail-closed invalid policy).

    Phase 68-04: MiniMax M3 Integration
    - Positioned in STANDARD tier with estimated $1/M pricing
    - API access may be closed - graceful fallback to next provider
    - Quality score 92 (latest flagship, 512K context, image input)
    - Native agent support, no prompt caching
    """
    from core.llm.provider_policy import ProviderPolicy as _ProviderPolicy
    provider_policy = _ProviderPolicy(mode="unset")

    def __init__(
        self,
        workspace_id: str = "default",
        tenant_id: str = "default",
        provider_id: str = "auto",
        cognitive_classifier: Optional[CognitiveClassifier] = None,
        cache_router: Optional[CacheAwareRouter] = None,
        db_session=None,
        tier_service: Optional[CognitiveTierService] = None,
        user_id: Optional[str] = None  # OAuth: User ID for credential resolution
    ):
        self.workspace_id = workspace_id
        self.tenant_id = tenant_id
        self.user_id = user_id  # OAuth: Store user ID for credential service
        self.default_provider_id = provider_id if provider_id != "auto" else None
        self.clients: Dict[str, Any] = {}
        self.async_clients: Dict[str, Any] = {}
        self.byok_manager = get_byok_manager()

        # Installation provider policy: saved credentials are permission to
        # STORE a key, not permission to send every request there. Resolve
        # once per handler; fail closed on invalid/unreadable restrictive
        # configuration. Enforcement is repeated immediately before every
        # transport attempt (see _dispatch_catalog_admits), not only here.
        from core.llm.provider_policy import ProviderPolicy, resolve_provider_policy
        self.provider_policy = resolve_provider_policy(
            workspace_id=self.workspace_id, tenant_id=self.tenant_id)
        if self.provider_policy.error:
            logger.error(
                "provider policy is invalid for workspace=%s tenant=%s — "
                "all AI dispatch is denied until fixed: %s",
                self.workspace_id, self.tenant_id,
                self.provider_policy.error)
        elif self.provider_policy.enforced:
            logger.info(
                "provider policy selected: allowed=%s preferred=%s revision=%s",
                sorted(self.provider_policy.allowed_providers),
                self.provider_policy.preferred,
                self.provider_policy.revision)

        # OAuth: Initialize credential service for unified credential resolution
        self.credential_service = LLMCredentialService(
            user_id=user_id,
            tenant_id=tenant_id,
            workspace_id=workspace_id
        ) if user_id else None

        # Use injected dependencies or create defaults
        self.cognitive_classifier = cognitive_classifier or CognitiveClassifier()  # Phase 68: Cognitive tier system
        self._initialize_clients()
        # Credential revision this handler's clients were built from. The
        # cached LLMService compares it before reusing the handler, so a key
        # saved/replaced/deleted through Settings is visible without restart.
        self.credential_signature = key_store_signature()
        # Backwards-compatible alias for callers/tests that used the earlier
        # private name.
        self._credential_signature = self.credential_signature

        # Initialize cache-aware router for cost optimization
        self.cache_router = cache_router or CacheAwareRouter(get_pricing_fetcher())

        # Initialize pricing fetcher for capability lookups (Phase 307-08)
        self.pricing_fetcher: DynamicPricingFetcher = get_pricing_fetcher()

        # Phase 68-06: Initialize Cognitive Tier Service for orchestration
        if db_session is not None:
            self.db_session = db_session
        else:
            try:
                self.db_session = get_db_session().__enter__()  # Get session for service
            except Exception as e:
                logger.warning(f"Could not create database session for tier service: {e}")
                self.db_session = None
        self.tier_service = tier_service or CognitiveTierService(workspace_id, self.db_session, tenant_id=tenant_id)

        # Phase 226.4-04: Initialize excluded models cache
        self.excluded_models = set()
        self._refresh_excluded_cache()

        # Phase 226.4-04: Initialize health monitor
        from core.provider_health_monitor import get_provider_health_monitor
        self.health_monitor = get_provider_health_monitor()
        self.async_clients = self.async_clients or {} # Ensure it exists if _initialize_clients failed

        # OpenCode Go / gateway rate-awareness: custom per-provider RPM/TPM/
        # context limits feeding routing decisions (headroom penalty + clamp).
        self.rate_tracker = get_provider_rate_tracker()

        # Last concrete (model, provider) selected by BPC and actually called.
        # generate_response returns only the text, so callers (LLMService.
        # generate_completion) read these to surface the real model in the
        # response and key feedback correctly (instead of the "auto" input).
        self._last_used_model: Optional[str] = None
        self._last_used_provider: Optional[str] = None
        # Provider-native stop reason for the last completed non-streaming
        # call ("stop"/"length"/"max_tokens"/...). generate_response returns
        # only text, so callers that assemble a deliverable (fleet final
        # synthesis) read this to distinguish a natural stop from an output
        # that was cut off at the token cap. Cleared per call.
        self._last_finish_reason: Optional[str] = None
        #: ``routing_result_id`` of the most recently recorded outcome row —
        #: the generation identity a later corrective verdict attaches to.
        self._last_feedback_decision_id: Optional[str] = None
        # Chain-of-thought from the last completed call (delta.reasoning /
        # reasoning_content / thinking fields, provider-dependent). Like the
        # model/provider stash above: generate_response returns only text, so
        # callers read this to persist + display WHAT the model was thinking
        # (reasoning drawers, feedback training). Cleared per call.
        self._last_reasoning: Optional[str] = None
        # routing_result_id stashed by _rerank_with_learning when it computed
        # per-decision prompt features, so the outcome hook can recover them
        # (train/serve consistency). None when re-ranking didn't fire.
        self._pending_routing_result_id: Optional[str] = None

        # Thread safety for lazy embedding init
        self._embedding_initialized = False
        self._embedding_init_lock = threading.Lock()

    def _route_context_window(self, provider_id: str, model: str) -> Optional[int]:
        """Effective context window for a route, or ``None`` when unknown.

        Same source of truth the BPC candidate filter uses: the model's cached
        ``max_input_tokens`` capped by the PROVIDER's configured ceiling
        (``rate_tracker.get_max_context`` — e.g. a gateway that caps what it
        will serve regardless of the model's own advertised window).

        ``None`` means "not known", and callers must not treat that as "too
        small": refusing an unmeasured route would trade a real answer for a
        guess about a number nobody has.
        """
        try:
            from core.dynamic_pricing_fetcher import get_pricing_fetcher

            pricing = (get_pricing_fetcher().pricing_cache or {}).get(model) or {}
            window = pricing.get("max_input_tokens") or pricing.get("max_tokens") or 0
            provider_max = self.rate_tracker.get_max_context(provider_id)
            if provider_max:
                window = min(window, provider_max) if window else provider_max
            return int(window) if window else None
        except Exception as exc:  # noqa: BLE001 — measurement, not a gate
            logger.debug("context window lookup failed for %s/%s: %s",
                         provider_id, model, exc)
            return None

    def _route_output_cap(self, provider_id: str, model: str) -> Optional[int]:
        """Known output/context ceiling for a route, or ``None`` when unknown.

        Prefers the model catalogue's explicit ``max_output_tokens`` when it is
        present and positive, then the effective context window. Both are
        existing local pricing metadata (no discovery/network call here); the
        smaller known number wins so the cap is never above a declared limit.
        """
        caps = []
        try:
            from core.dynamic_pricing_fetcher import get_pricing_fetcher

            pricing = (get_pricing_fetcher().pricing_cache or {}).get(model) or {}
            output_cap = pricing.get("max_output_tokens") or 0
            if output_cap and int(output_cap) > 0:
                caps.append(int(output_cap))
        except Exception as exc:  # noqa: BLE001 — measurement, not a gate
            logger.debug("output cap lookup failed for %s/%s: %s",
                         provider_id, model, exc)
        window = self._route_context_window(provider_id, model)
        if window and window > 0:
            caps.append(int(window))
        return min(caps) if caps else None

    def _bounded_completion_cap(
        self, provider_id: str, model: str, requested: Optional[int],
    ) -> Optional[int]:
        """Lower an explicit completion cap to a known route window.

        The output cap and the prompt share one provider/model context window,
        so a requested ceiling larger than the whole window cannot be honoured.
        This clamp only ever LOWERS the caller's value: an unknown limit is
        left alone (the provider remains the judge), and a smaller explicit
        caller cap is never raised. The admission/reservation path reads the
        returned value, so the authorized bound matches the wire request.
        """
        try:
            requested_int = int(requested)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return requested
        if requested_int <= 0:
            return requested
        cap = self._route_output_cap(provider_id, model)
        if not cap or cap <= 0 or requested_int <= cap:
            return requested_int
        logger.info(
            "Clamping completion cap for %s/%s from %d to its %d-token "
            "output/context limit", provider_id, model, requested_int, cap)
        return int(cap)

    def _explicit_primary_requested(
        self, provider_id: Any, model: Any = None,
        explicit_route: Optional[bool] = None,
    ) -> bool:
        """True only when this route is an OPERATOR-CHOSEN override.

        Being first in a ranked list is NOT evidence of an operator
        override. Every internal caller passes a concrete provider id that
        came out of ``get_ranked_providers`` / ``get_optimal_provider``, so
        "the caller named a provider" would classify every automatic
        primary as an override and re-open the very hole this gate closes —
        an unserved pair reaching dispatch on some paths but not others.

        The route is an override only when the caller SAYS SO
        (``explicit_route=True`` — e.g. pinned planning, a gateway client
        that knows its endpoint) or when it is the installation-level
        preferred route, which is the one documented override surface.
        Everything else is automatic and faces the same checks as every
        fallback.
        """
        if explicit_route is not None:
            return bool(explicit_route)
        if str(provider_id or "").strip().lower() in ("auto", "none", ""):
            return False
        try:
            return self._preference_pair() == (str(provider_id), str(model))
        except Exception:  # noqa: BLE001
            return False

    def _record_protocol_incompatible(
        self, provider_id: str, model: str, operation: str,
        detail: str = "",
    ) -> None:
        """Record that ONE (route, operation) combination is rejected by
        the wire protocol.

        A protocol rejection is not a provider outage and not a funding
        problem: the same model may still carry text while its structured
        output is rejected, and the provider's other models stay usable.
        Keying on the combination is what keeps a mixed failure from being
        reported as "the provider is down". Memoized with the other pair
        constraints so a restart does not re-pay the discovery.
        """
        key = f"{provider_id}/{model}"
        try:
            _PROTOCOL_INCOMPATIBLE.setdefault(str(operation), set()).add(key)
            if str(operation) in ("structured", "tools"):
                _STRUCTURED_PROTOCOL_UNSUPPORTED.add(key)
            logger.info(
                "[route-gate] %s marked protocol-incompatible for "
                "operation=%s%s", key, operation,
                f" ({detail[:120]})" if detail else "")
        except Exception:  # noqa: BLE001 — memo is best-effort
            pass

    def _protocol_incompatible(
        self, provider_id: str, model: str, operation: str,
    ) -> bool:
        key = f"{provider_id}/{model}"
        if key in (_PROTOCOL_INCOMPATIBLE.get(str(operation)) or set()):
            return True
        return str(operation) in ("structured", "tools") and key in (
            _STRUCTURED_PROTOCOL_UNSUPPORTED)

    # --- Qualification authority (dispatch-floor measured prior) ----------

    def _revalidate_pin_authority(
        self, authority: Any, provider: str, model: str,
    ) -> Dict[str, Any]:
        """Recompute one measured qualification authority for THIS pin.

        The handler owns no durable cache of authority: every call re-reads
        the current receipt/binding and the validated benchmark rows through
        the canonical service APIs. A missing/unreadable DB, a stale or
        tampered reference, or an unavailable reader is an explicit failure
        (never a licence to fall back to the static prior for an
        authority-carrying call).
        """
        from core.llm.qualification_authority import (
            revalidate_qualification_authority,
        )

        db = getattr(self, "db_session", None)
        session_context = None
        if db is None:
            try:
                from core.database import get_db_session

                session_context = get_db_session()
                db = session_context.__enter__()
            except Exception as exc:  # noqa: BLE001 — fail closed
                return {
                    "ok": False,
                    "reason": "authority_unavailable",
                    "detail": f"{type(exc).__name__}: {exc}",
                    "provenance": {},
                }
        try:
            return revalidate_qualification_authority(
                authority,
                db=db,
                provider=provider,
                model=model,
                workspace_id=self.workspace_id or "",
                tenant_id=self.tenant_id or "",
            )
        except Exception as exc:  # noqa: BLE001 — fail closed
            return {
                "ok": False,
                "reason": "authority_unavailable",
                "detail": f"{type(exc).__name__}: {exc}",
                "provenance": {},
            }
        finally:
            if session_context is not None:
                try:
                    session_context.__exit__(None, None, None)
                except Exception:  # noqa: BLE001 — never mask the decision
                    pass

    def _dispatch_catalog_admits(
        self, attempt_provider_id: str, model: str,
        requested_provider_id: Any,
        operation: str = "text",
        explicit_route: Optional[bool] = None,
    ) -> bool:
        """ONE route rule for EVERY dispatch boundary — structured,
        streaming, ordinary completion and sweep.

        Evaluates the complete route immediately before the network
        request: provider, provider-specific model identifier, the
        requested operation, and explicit-override status.

        | case                                   | behaviour                |
        | -------------------------------------- | ------------------------ |
        | automatic primary                      | eligibility checks       |
        | automatic fallback / sweep candidate   | the same checks          |
        | explicit operator-selected route       | admitted, OVERRIDE LOGGED |
        | unknown catalog                        | refused (support is not assumed) |
        | known unsupported route                | skipped, NO network call |
        | recorded protocol rejection            | skipped for THIS operation only |
        | provider quota / auth failure          | provider-scoped cooldown |

        Fallbacks are always catalog-checked. The primary is exempt ONLY
        when the caller explicitly named it: being first in a ranked list
        is not evidence of an operator override.
        """
        # LOCAL-ONLY remains a hard boundary independent of provider policy.
        if _local_only_blocks_provider(
                attempt_provider_id, getattr(self, "_local_routes", None)):
            logger.warning(
                "[local-only] BLOCKED %s/%s operation=%s",
                attempt_provider_id, model, operation)
            return False
        # AUDIO-ONLY remains a hard CHAT boundary: the route was explicitly
        # declared transcription-only, so no chat/structured/streaming
        # operation may reach it — not even through an explicit override.
        if self._local_route_is_audio_only(attempt_provider_id, model):
            logger.warning(
                "[audio-only] BLOCKED %s/%s operation=%s (declared for "
                "transcription only)",
                attempt_provider_id, model, operation)
            return False
        # PROVIDER POLICY GATE (2026-10-24): the hard boundary. This runs
        # before the explicit-override/catalog branches so no pin, default,
        # retry, streaming fallback or capability fail-open can widen the
        # provider set. Policy denial is final for this route.
        policy = getattr(self, "provider_policy", None)
        if policy is None or not policy.allows(attempt_provider_id, model):
            logger.warning(
                "[provider-policy] BLOCKED %s/%s operation=%s "
                "(allowed=%s revision=%s error=%s)",
                attempt_provider_id, model, operation,
                sorted(getattr(policy, "allowed_providers", []) or []),
                getattr(policy, "revision", "?"),
                getattr(policy, "error", None))
            return False
        if self._protocol_incompatible(
                attempt_provider_id, model, operation):
            logger.info(
                "[route-gate] skip %s/%s for operation=%s: "
                "protocol-incompatible (other routes unaffected)",
                attempt_provider_id, model, operation)
            return False
        if (attempt_provider_id == str(requested_provider_id or "")
                and self._explicit_primary_requested(
                    requested_provider_id, model, explicit_route)):
            logger.info(
                "[route-gate] EXPLICIT OVERRIDE %s/%s for operation=%s — "
                "operator-selected route admitted under the documented "
                "override policy", attempt_provider_id, model, operation)
            return True
        if not self._provider_serves_model(attempt_provider_id, model):
            return False
        # FABRICATION BENCH applies to every served automatic pair,
        # including fallbacks and sweep candidates that bypass ranking.
        if self._fabrication_benched(attempt_provider_id, model):
            logger.info(
                "[route-gate] skip %s/%s for operation=%s: "
                "fabrication-benched (other routes unaffected)",
                attempt_provider_id, model, operation)
            return False
        return True

    def _local_route_is_audio_only(self, provider_id: Any, model: str) -> bool:
        """True when the EXACT registered local route is declared audio-only.

        The evidence is the route's own ``supports_chat`` declaration — either
        the chat-map entry for this model/provider or the full-pair audio index
        entry. A missing declaration is chat-capable, which preserves every
        legacy row, legacy submission and synthetic route that predates the
        field. Model identifiers are never inspected: modality is declared
        data, not a name pattern.
        """
        pid = str(provider_id or "").strip()
        model_id = str(model or "").strip()
        if not pid or not model_id:
            return False
        route = (getattr(self, "_local_routes", None) or {}).get(model_id)
        if (
            isinstance(route, dict)
            and route.get("supports_chat") is False
            and (
                str(route.get("provider_key") or "").strip() == pid
                or str(route.get("provider_id") or "").strip() == pid
            )
        ):
            return True
        pair_routes = getattr(self, "_local_audio_routes", None) or {}
        if not isinstance(pair_routes, dict):
            return False
        for (route_provider_id, route_model), pair in pair_routes.items():
            if str(route_model) != model_id or not isinstance(pair, dict):
                continue
            pair_provider = str(
                pair.get("provider_id") or route_provider_id).strip()
            pair_key = str(pair.get("provider_key") or "").strip()
            if pid not in (pair_provider, pair_key):
                continue
            if pair.get("supports_chat") is False:
                return True
        return False

    def _provider_has_audio_only_route(self, provider_id: Any) -> bool:
        """Whether this exact provider has a declared audio-only route.

        Used to distinguish "registered provider with NO chat-capable models"
        from "provider whose chat catalogue is unknown": the former is a
        closed served set (``[]``), never a licence to try arbitrary chat
        identifiers against the endpoint.
        """
        pid = str(provider_id or "").strip()
        if not pid:
            return False
        for routes in (
            getattr(self, "_local_routes", None) or {},
            getattr(self, "_local_audio_routes", None) or {},
        ):
            if not isinstance(routes, dict):
                continue
            for route in routes.values():
                if not isinstance(route, dict):
                    continue
                if route.get("supports_chat") is not False:
                    continue
                if str(route.get("provider_key") or "").strip() == pid:
                    return True
        return False

    def _local_served_models(self, provider_id: str) -> Optional[List[str]]:
        """The served set for a REGISTERED-LOCAL provider (J2): the
        models this workspace registered under that provider key. The
        registration is the product record of what the endpoint
        accepts — the same set the ranking, reconcile and dispatch
        gates must agree on. ``None`` for non-local providers (their
        catalogue is discovered, not declared).

        AUDIO-ONLY rows are not chat models: they are excluded from this
        served set. A provider whose registrations are ALL audio-only returns
        an EMPTY list (a known-closed chat catalogue), not ``None``.
        """
        if not provider_id or not provider_id.startswith("local_"):
            return None
        models = sorted(
            m for m, r in (self._local_routes or {}).items()
            if r["provider_key"] == provider_id
            and r.get("supports_chat", True) is not False)
        if models:
            return models
        if self._provider_has_audio_only_route(provider_id):
            return []
        return None

    def _served_local_models_for(self, provider_id: str) -> Optional[List[str]]:
        """Served set for a LOCAL provider, ready for ``evaluate_route``.

        The authoritative record differs by local provider class:

        * the auto-initialized runtime (``ollama``) — its runtime probe's
          pulled set while UP; DOWN/unknown means "not served", never
          "assume everything";
        * a registered local provider (``local_*``) — the workspace's own
          capability rows (:meth:`_local_served_models`), independent of
          any public catalogue.

        ``None`` for non-local providers (their catalogue is discovered).
        """
        if provider_id == "ollama":
            try:
                state, pulled = self._ollama_runtime_state()
            except Exception:  # noqa: BLE001 — eligibility must never raise
                return None
            return sorted(pulled) if state == "up" and pulled else None
        return self._local_served_models(provider_id)

    @staticmethod
    def _local_only_active() -> bool:
        """The documented local-only policy, from its canonical guard.

        A guard read failure returns False (do not grant): the admission
        below is an addition to routing, so its trigger must be positive
        evidence, never a failure default.
        """
        try:
            from core.privsec.local_only_guard import get_local_only_guard

            return bool(get_local_only_guard().is_local_only_enabled())
        except Exception:  # noqa: BLE001
            return False

    def _provider_serves_model(self, provider_id: str, model: str) -> bool:
        """Does this provider actually serve this model identifier?

        Answered from the provider's DISCOVERED catalogue
        (``core.llm.model_route_registry``), not from a name heuristic. The
        previous version returned ``True`` for every gateway provider
        ('opencode-go'/'openrouter'), on the theory that "the gateway client is
        authoritative for any model routed to it". That is precisely backwards:
        it made every catalog identifier eligible for every gateway, which is
        how a ladder of three independent providers failed on all three rungs —
        openrouter answered "not a valid model ID" and opencode-go 401'd.

        A discovery that has never succeeded yields UNKNOWN, and unknown is not
        a licence to dispatch. It is also not a veto on an explicit request:
        callers try the provider the user named regardless of this gate.
        """
        if not model:
            return True
        try:
            from core.llm.model_route_registry import evaluate_route

            local_models = None
            if provider_id in {"ollama", "vllm", "lmstudio"} or provider_id.startswith("local_"):
                state = None
                try:
                    state = self._ollama_runtime_state() if provider_id == "ollama" else None
                except Exception:  # noqa: BLE001
                    state = None
                if state and state[0] == "up":
                    local_models = state[1]
                else:
                    # A REGISTERED route serves what it registered (J2):
                    # the workspace's own capability rows are the product
                    # record of what this endpoint accepts — the served
                    # set for the route-eligibility gate.
                    local_models = self._local_served_models(provider_id)
            decision = evaluate_route(
                provider_id, model,
                configured_providers=sorted(self.clients.keys()),
                local_runtime_models=local_models,
            )
            if not decision.eligible:
                logger.debug(
                    "route %s/%s not dispatched: %s (%s)",
                    provider_id, model, decision.reason, decision.detail)
            return decision.eligible
        except Exception as exc:  # noqa: BLE001 — gate must never break routing
            logger.debug(f"route eligibility check failed for {provider_id}/{model}: {exc}")
            return provider_id in model.lower() or "/" not in model.lower()

    _provider_models_cache: Dict[str, List[str]] = {}

    def _ranked_model_is_known_unserved(self, provider_id: str,
                                         model: str) -> bool:
        """True only when the discovered catalogue POSITIVELY excludes the
        model — the structured cascade's dispatch gate.

        Deliberately narrower than :meth:`_provider_serves_model`: an
        UNKNOWN catalogue (discovery never succeeded) must NOT veto
        dispatch, or an environment without a successful discovery would
        lose its whole structured path. The veto fires only on
        ``not_in_provider_catalog`` — discovery ran, and the identifier is
        not in what the provider serves ('tencent/deepseek-v4-pro' sent to
        direct deepseek; the stale 'deepseek-v3-2-251201'), which is a
        doomed 400 round trip the cascade should skip, not pay.
        """
        try:
            from core.llm.model_route_registry import (
                REASON_NOT_IN_CATALOG, evaluate_route,
            )

            decision = evaluate_route(
                provider_id, model,
                configured_providers=sorted(self.clients.keys()),
            )
            if decision.reason == REASON_NOT_IN_CATALOG:
                logger.info(
                    "structured gate: %s/%s excluded — %s (%s, %s)",
                    provider_id, model, decision.reason, decision.freshness,
                    decision.detail[:80])
            return decision.reason == REASON_NOT_IN_CATALOG
        except Exception:  # noqa: BLE001 — gate must never break dispatch
            return False

    def _provider_models_cached(self, provider_id: str) -> List[str]:
        """Models the pricing cache knows for one provider (cached 60s).
        Used by the executable-routes gate to check whether ALL of a
        provider's models are benched (→ drop the provider) or only some
        (→ keep it, individual pairs were already filtered)."""
        import time as _t

        now = _t.monotonic()
        hit = self._provider_models_cache.get(provider_id)
        if hit and now - hit[0] < 60:
            return hit[1]
        models: List[str] = []
        try:
            for m in self.cache_router.get_all_models():
                name = m if isinstance(m, str) else str(
                    getattr(m, "model", m) or "")
                if "/" in name:
                    prov, model = name.split("/", 1)
                    if prov == provider_id and model not in models:
                        models.append(model)
        except Exception:  # noqa: BLE001 — best-effort list
            models = []
        self._provider_models_cache[provider_id] = (now, models)
        return models

    def _gateway_families(self, pairs: List[tuple]) -> Dict[str, int]:
        """Count candidates per GATEWAY FAMILY. OpenRouter and opencode-go
        are both multi-model gateways; a candidate list concentrated on
        one family has zero fallback diversity regardless of how many
        (provider, model) pairs it contains. Returns {family: count}."""
        families: Dict[str, int] = {}
        for provider_id, _model in pairs:
            # Gateway families: providers that proxy to the same upstream
            # pool. Direct APIs (deepseek, anthropic) are their own family.
            if provider_id in ("openrouter", "opencode-go", "opencode", "zen"):
                fam = provider_id  # distinct gateways, but each is a family
            else:
                fam = provider_id
            families[fam] = families.get(fam, 0) + 1
        return families

    def _get_provider_fallback_order(self, primary_provider: str) -> List[str]:
        """
        Get provider fallback order for resilience.

        Provider priority based on reliability and cost:
        1. deepseek - Primary (most reliable, cost-effective)
        2. openai - Fallback (most reliable but expensive)
        3. moonshot - Fallback
        4. minimax - Fallback (Phase 68 integration)
        5. deepinfra - Last resort

        Args:
            primary_provider: The requested provider to try first

        Returns:
            List of provider IDs in fallback order
        """
        # All available providers that have clients initialized. Some
        # providers (notably the local Ollama runtime) are async-only in
        # modern initialization; ignoring them made the fallback ladder
        # single-provider and defeated cross-provider resilience.
        available_providers = sorted(
            set(self.clients.keys())
            | set(getattr(self, "async_clients", {}).keys())
        )

        # Provider policy first: fallback/cascade may only choose from the
        # allowed set. This is the streaming/non-streaming provider_order
        # boundary; _dispatch_catalog_admits rechecks every actual attempt.
        policy = getattr(self, "provider_policy", None)
        if policy is not None:
            available_providers = [
                p for p in available_providers if policy.allows_provider(p)]
            if not available_providers:
                logger.warning(
                    "[provider-policy] no allowed provider has a client "
                    "(allowed=%s revision=%s error=%s)",
                    sorted(getattr(policy, "allowed_providers", []) or []),
                    getattr(policy, "revision", "?"),
                    getattr(policy, "error", None))
                return []
            preferred_provider = (
                policy.preferred[0] if policy.preferred else None)
            if (preferred_provider in available_providers
                    and primary_provider not in available_providers):
                available_providers = [
                    preferred_provider,
                    *[p for p in available_providers
                      if p != preferred_provider],
                ]

        # Local-only is independent of the saved provider policy: a cloud
        # provider excluded by local-only must not re-enter the fallback
        # ladder merely because the policy allows it.
        available_providers = [
            p for p in available_providers
            if not _local_only_blocks_provider(
                p, getattr(self, "_local_routes", None))]
        if not available_providers:
            logger.warning(
                "[local-only] no local provider has a client; no dispatch")
            return []

        # Same availability rule as ranking: a local runtime that isn't
        # answering stays out of the fallback chain — mid-request fallback
        # to a dead ollama just adds its connection timeout to the failure.
        if "ollama" in available_providers and self._ollama_runtime_state()[0] != "up":
            available_providers = [p for p in available_providers if p != "ollama"]

        if not available_providers:
            return []

        # FALLBACK ORDER: BPC-ranked, GATEWAY-FAMILY-DIVERSE (2026-09-16).
        # The old hardcoded priority list ["deepseek", "openai", ...]
        # ignored credential health, catalog availability, and gateway
        # diversity — it was a static guess that didn't consult the system
        # it was falling back into. The new order:
        #   1. the requested provider (if its client is alive)
        #   2. then providers ordered by gateway-family diversity — the
        #      next candidate from a DIFFERENT family than the primary,
        #      so a single gateway failure doesn't cascade
        #   3. then remaining providers by family-diverse round-robin
        # The executable-routes gate already excluded fully-benched
        # providers from available_providers, so this list is clean.
        _families = {}
        for p in available_providers:
            fam = p  # each provider is its own family (see _gateway_families)
            _families.setdefault(fam, []).append(p)
        _primary_family = None
        for fam, provs in _families.items():
            if primary_provider in provs:
                _primary_family = fam
                break
        # Interleave: first from each non-primary family, then the rest
        priority_order = []
        _remaining = [
            p for p in available_providers if p != primary_provider
        ]
        while _remaining:
            _picked = False
            for p in list(_remaining):
                fam = p
                if fam != _primary_family:
                    priority_order.append(p)
                    _remaining.remove(p)
                    _primary_family = fam  # next pick should be a new family
                    _picked = True
                    break
            if not _picked:
                priority_order.extend(_remaining)
                break

        # Build fallback list: primary first, then others in priority order
        fallback_order = []

        # Add primary provider first if it's available
        if primary_provider in available_providers:
            fallback_order.append(primary_provider)

        # Add remaining providers in priority order
        for provider in priority_order:
            if provider in available_providers and provider not in fallback_order:
                fallback_order.append(provider)

        # Add any remaining available providers not in priority list
        for provider in available_providers:
            if provider not in fallback_order:
                fallback_order.append(provider)

        return fallback_order

    def _refresh_excluded_cache(self):
        """Cache models with exclude_from_general_routing=True"""
        try:
            with get_db_session() as db:
                excluded = db.query(ModelCatalog.model_id).filter(
                    ModelCatalog.exclude_from_general_routing == True
                ).all()
                self.excluded_models = {m[0] for m in excluded}
                logger.debug(f"Refreshed excluded models cache: {len(self.excluded_models)} models excluded")
        except Exception as e:
            logger.warning(f"Failed to refresh excluded models cache: {e}")

    def _load_capability_index(self) -> Optional[Dict[str, list]]:
        """Bulk-load {model_id -> capabilities} from ModelCatalog in ONE query.

        The BPC ranking loop iterates the full pricing cache (hundreds of
        models) and previously called _filter_by_capabilities per model, each
        opening its own DB session — hundreds of round-trips per request plus
        connection-pool pressure whenever a capability filter was active. This
        fetches them all at once; returns None on failure (callers fall back to
        the per-model path, which still passes unknown/error models through).
        """
        try:
            with get_db_session() as db:
                rows = db.query(ModelCatalog).all()
            return {row.model_id: (row.capabilities or ["chat"]) for row in rows}
        except Exception as e:
            logger.warning(f"Could not bulk-load capability index: {e}")
            return None

    def _filter_by_capabilities(
        self,
        model_id: str,
        required_capability: Optional[str],
        capability_index: Optional[Dict[str, list]] = None,
    ) -> bool:
        """
        Check if model has the required capability.

        Args:
            model_id: Model identifier
            required_capability: Required capability (e.g., "computer_use", "vision", "tools")
            capability_index: optional pre-built {model_id -> capabilities} map
                from _load_capability_index(). When provided, avoids a per-model
                DB query inside the hot BPC loop.

        Returns:
            True if model has capability or no requirement, False otherwise.
            Unknown models and DB errors pass through (conservative: don't drop
            a candidate we can't verify — the caller's quality/health filters
            still apply). EXCEPTION: computer_use is evidence-gated and
            fail-closed — see the check below.
        """
        if not required_capability:
            return True  # No capability requirement

        # Computer-use admission is EVIDENCE-gated on top of the catalog's
        # self-declared capability flags (2026-09-21, user directive after
        # web research + the local glm-5.3-flash actuation-floor record):
        # a vision-capable but grounding-weak model silently burns turns on
        # computer-use tasks. Only models with an entry in core.benchmarks
        # .COMPUTER_USE_EVIDENCE (external benchmark citation or local
        # measurement) may serve task_type=computer_use — fail-closed for
        # unlisted models. ATOM_COMPUTER_USE_ALLOW_UNVERIFIED=1 is the
        # documented escape hatch (user-registered local computer-use
        # models, or a new frontier model awaiting a registry entry).
        if required_capability == "computer_use":
            import os
            if os.getenv("ATOM_COMPUTER_USE_ALLOW_UNVERIFIED") != "1":
                from core.benchmarks import computer_use_evidence
                if computer_use_evidence(model_id) is None:
                    return False

        # BYOK composite ids ("openrouter/openai/gpt-4o") — the catalog may
        # key the base name; try progressively stripped variants so a
        # vision/tools model behind a router prefix isn't misclassified.
        def _name_variants(mid: str):
            yield mid
            base = mid
            while "/" in base:
                base = base.split("/", 1)[1]
                yield base

        # Fast path: use the pre-built index (no DB round-trip).
        if capability_index is not None:
            capabilities = capability_index.get(model_id)
            if capabilities is None:
                for variant in _name_variants(model_id):
                    if variant in capability_index:
                        return required_capability in capability_index[variant]
                return True  # Unknown model — pass through
            return required_capability in capabilities

        try:
            with get_db_session() as db:
                model = None
                for variant in _name_variants(model_id):
                    model = db.query(ModelCatalog).filter_by(model_id=variant).first()
                    if model:
                        break
                if not model:
                    return True  # Unknown models pass through
                capabilities = model.capabilities or ["chat"]
                return required_capability in capabilities
        except Exception as e:
            logger.warning(f"Failed to check capabilities for {model_id}: {e}")
            return True  # Pass through on error

    # Providers below this score are hard-excluded from BPC candidacy. Kept
    # low (0.2) on purpose: a higher threshold (the old 0.5) hard-excluded
    # borderline-healthy providers entirely rather than down-ranking them,
    # creating a recovery deadlock — an excluded provider can't get the
    # successful calls needed to push its score back up. Only genuinely-dead
    # providers (score < 0.2, i.e. ~30% success at zero latency) are dropped;
    # borderline ones remain candidates and self-correct via the sliding window.
    _HEALTH_EXCLUDE_THRESHOLD = 0.2

    # FABRICATION BENCH: a model whose RECENT replies were verdict-flagged
    # as fabricated (user_satisfaction <= 0.15 — the unsupported-figures /
    # ungrounded-claims scores) above a rate threshold is EXCLUDED from
    # ranked candidates, independent of ATOM_LEARNING_ROUTER. The learning
    # router re-ranks by learned satisfaction only when the flag is on;
    # fabrication is a safety property — it is avoided NOW, not measured
    # (live 2026-09-15: a model could invent prices every turn and keep
    # winning the route while the flag was off). Kill switch:
    # ATOM_FABRICATION_BENCH=0 restores pure BPC ordering.
    _FAB_BENCH_MIN_EVENTS = max(
        1, int(os.getenv("ATOM_FABRICATION_BENCH_MIN_EVENTS", "3") or 3))
    _FAB_BENCH_RATE = float(
        os.getenv("ATOM_FABRICATION_BENCH_RATE", "0.25") or 0.25)
    _FAB_BENCH_WINDOW_HOURS = max(
        1, int(os.getenv("ATOM_FABRICATION_BENCH_WINDOW_HOURS", "48") or 48))
    _FAB_BENCH_TTL_S = 60.0

    @property
    def _fab_bench_cache(self) -> dict:
        cache = getattr(self, "_fab_bench_cache_store", None)
        if cache is None:
            cache = {}
            self._fab_bench_cache_store = cache
        return cache

    def _fabrication_benched(self, provider_id: str, model_id: str) -> bool:
        """True while the pair's fabrication rate over the recent window is
        at/above threshold. Cached 60s per pair (the query runs on every
        ranking pass otherwise). Fail-open on any error — benching is a
        safety improvement, never a new failure mode.

        The rate is FABRICATED GENERATIONS / EVALUATED GENERATIONS, not
        fabricated rows / all rows: one generation can produce an outcome row
        *and* a corrective-verdict row, and dividing rows let a correction
        inflate the denominator (one fabrication among four evaluated
        generations read as 1/5, below the 0.25 bench threshold). See
        ``core.llm.fabrication_accounting`` for the identities and for how
        unprovenanced history stays explicitly unknown.

        ROUTE ATTRIBUTION (fixed 2026-09-16). This used to query
        ``model_id == f"{provider_id}/{model_id}"`` — a key that is never
        written, because feedback rows carry the PROVIDER'S OWN model
        identifier (an OpenRouter id already contains a vendor namespace:
        ``z-ai/glm-5.3-flash``). Measured on the live table: 667 rows under
        ``z-ai/glm-5.3-flash``, 0 under ``openrouter/z-ai/glm-5.3-flash``, so
        the bench was inert for every gateway-served model while 7/19 of that
        model's evaluated generations carried fabrication verdicts. The rows
        are now matched on the stored identifier and attributed to THIS
        provider by the ``route_provider`` stamp the verdict writers record.
        Rows with no stamp (written before the stamp existed) still count:
        proven fabrications must not be discarded for missing provenance —
        that is the "manufactured clean" failure in the other direction."""
        if os.getenv("ATOM_FABRICATION_BENCH", "1") != "1":
            return False
        pair = f"{provider_id}/{model_id}"
        if not model_id:
            return False
        now = time.monotonic()
        hit = self._fab_bench_cache.get(pair)
        if hit and now - hit[0] < self._FAB_BENCH_TTL_S:
            return hit[1]
        benched = False
        try:
            from datetime import datetime, timedelta

            from core.database import get_db_session
            from core.llm.fabrication_accounting import (
                CURRENT_VERDICT_RULES,
                FABRICATION_VERDICTS,
                account_generations,
                coerce_features,
            )
            from core.models import LLMRoutingFeedback

            cutoff = datetime.utcnow() - timedelta(
                hours=self._FAB_BENCH_WINDOW_HOURS)
            with get_db_session() as db:
                rows = (
                    db.query(
                        LLMRoutingFeedback.id,
                        LLMRoutingFeedback.routing_result_id,
                        LLMRoutingFeedback.model_id,
                        LLMRoutingFeedback.user_satisfaction,
                        LLMRoutingFeedback.prompt_features,
                    )
                    .filter(
                        LLMRoutingFeedback.model_id == model_id,
                        LLMRoutingFeedback.created_at >= cutoff,
                    )
                    .all()
                )

            # Keep the route's own history: a row stamped with a DIFFERENT
            # provider is another gateway's evidence about the same identifier
            # and must not bench this route. Unstamped rows are legacy and are
            # kept (see the docstring).
            #
            # EXCLUSION EVIDENCE NEEDS A RULE (2026-09-16): a fabrication
            # verdict is only as good as the rule that produced it, and the
            # deterministic figure check provably mis-fired on derivation turns
            # (correctly computed values are absent from the evidence text by
            # construction — the live log shows verdicts naming the derivation
            # chain, and the ledger holds 27 such verdicts across two models).
            # A row whose verdict carries no rule is UNKNOWN CONTEXT: counted in
            # the ledger, reported here, never used to exclude a route.
            scoped = []
            other_routes = 0
            unknown_rule = 0
            for row in rows:
                features, _malformed = coerce_features(row[4])
                stamped = str(features.get("route_provider") or "").strip()
                if stamped and stamped != str(provider_id):
                    other_routes += 1
                    continue
                verdict = features.get("verdict")
                if verdict in FABRICATION_VERDICTS:
                    rule = features.get("verdict_rule")
                    if not isinstance(rule, str) or rule.strip() not in CURRENT_VERDICT_RULES:
                        unknown_rule += 1
                        continue
                scoped.append(row)


            accounting = account_generations(scoped)
            total = accounting.generations
            fab = accounting.fabricated
            if (
                total
                and fab >= self._FAB_BENCH_MIN_EVENTS
                and (fab / total) >= self._FAB_BENCH_RATE
            ):
                benched = True
                if not hit or not hit[1]:
                    logger.warning(
                        f"FABRICATION BENCH: {pair} benched — {fab}/{total} "
                        f"evaluated generations verdict-flagged as fabricated "
                        f"in the last {self._FAB_BENCH_WINDOW_HOURS}h "
                        f"(>={self._FAB_BENCH_MIN_EVENTS} events and "
                        f">={self._FAB_BENCH_RATE:.0%} rate). "
                        f"rows={accounting.rows} "
                        f"clean={accounting.clean} "
                        f"unknown={accounting.unknown} "
                        f"availability={accounting.availability} "
                        f"evidence_ignored={accounting.evidence_ignored} "
                        f"other_route_rows={other_routes} "
                        f"unknown_rule_rows={unknown_rule} "
                        f"duplicates={accounting.duplicate_rows} "
                        f"malformed={accounting.malformed_rows}. "
                        "The pair is excluded from ranked candidates until "
                        "the rate falls; ATOM_FABRICATION_BENCH=0 disables."
                    )
        except Exception as e:  # noqa: BLE001 — fail-open, never block routing
            logger.debug(f"fabrication bench check skipped ({pair}): {e}")
            benched = False
        self._fab_bench_cache[pair] = (now, benched)
        return benched

    def _filter_by_health(self, provider_id: str) -> bool:
        """
        Check if provider is healthy enough to remain a candidate.

        Only critically-unhealthy providers (score < _HEALTH_EXCLUDE_THRESHOLD)
        are excluded. Borderline providers are kept (they're effectively
        down-ranked by the broader cost/quality scoring and self-heal via the
        sliding window as successes accumulate).

        Args:
            provider_id: Provider identifier

        Returns:
            True if provider is healthy enough or unknown, False if dead.
        """
        if provider_id not in self.health_monitor.health_scores:
            return True  # Unknown providers pass through (optimistic)
        # Circuit breaker: a provider with recent consecutive connection
        # failures is benched entirely for a short cooldown, regardless of
        # EMA score — connection-dead gateways used to keep ranking on value
        # alone and every call stage re-paid the connect-timeout cascade
        # (observed 2026-08-31: minutes-long chat turns, client-visible
        # timeouts) before the sliding window could react. Strict `is True`
        # so stubbed monitors (tests) keep the legacy behavior.
        try:
            if self.health_monitor.is_breaker_open(provider_id) is True:
                return False
        except Exception:
            pass
        return self.health_monitor.get_health_score(provider_id) >= self._HEALTH_EXCLUDE_THRESHOLD

    @staticmethod
    def _stamp_sample_logprob(result: Any) -> None:
        """R83 #6: attach the sample's mean token log-probability.

        Reads ``choices[0].logprobs.content`` from instructor's
        ``_raw_response`` (present when the request asked for logprobs) and
        stamps ``_atom_mean_logprob`` on the parsed model. Best-effort:
        no logprobs / no raw response / non-writable model ⇒ no stamp, and
        the voter weighs that sample 1.0 (hard-vote semantics).
        """
        raw = getattr(result, "_raw_response", None)
        choices = getattr(raw, "choices", None) if raw is not None else None
        logprobs = getattr(choices, "__getitem__", lambda i: None)(0) if choices else None
        content = getattr(getattr(logprobs, "logprobs", None), "content", None)
        if not content:
            return
        try:
            mean_lp = sum(float(getattr(c, "logprob", 0.0)) for c in content) / len(content)
            setattr(result, "_atom_mean_logprob", mean_lp)
        except (TypeError, ZeroDivisionError, AttributeError):
            return

    @staticmethod
    def _capture_echoed_model(response: Any) -> None:
        """R82: record the provider-echoed (resolved) model ID for this call.

        Reads the ``model`` field off the raw provider response (same
        ``_raw_response`` pattern used for logprobs/usage) into a contextvar.
        This is the POST-flight identity — diverges from the requested model
        exactly on silent checkpoint bumps, which ModelDriftDetector then
        flags in _record_outcome_feedback. Best-effort: never raises.
        """
        try:
            from core.llm.model_provenance import (
                set_echoed_response_model,
                set_resolved_model,
            )

            if response is None:
                return
            raw = getattr(response, "_raw_response", None) or response
            echoed = getattr(raw, "model", None)
            echoed = echoed if isinstance(echoed, str) else None
            set_resolved_model(echoed)
            # The same raw-response field is the ONLY source of an explicit
            # transport identity; a later accepted route consumes it exactly
            # once (``set_served_route``), so retries cannot inherit it.
            set_echoed_response_model(echoed)
        except Exception:
            pass

    @staticmethod
    def _reasoning_from_message(message: Any) -> str:
        """Extract chain-of-thought from a completion message across the
        provider-specific field names: DeepSeek ``reasoning_content``,
        OpenRouter ``reasoning``, vLLM/SGLang ``reasoning_content``, some
        clients ``thinking`` — with extras nested in ``model_extra`` when the
        SDK version predates the field. Returns '' when absent.
        """
        if message is None:
            return ""
        for attr in ("reasoning_content", "reasoning", "thinking_content", "thinking"):
            val = getattr(message, attr, None)
            if isinstance(val, str) and val.strip():
                return val.strip()
        extra = getattr(message, "model_extra", None)
        if isinstance(extra, dict):
            for key in ("reasoning_content", "reasoning", "thinking_content", "thinking"):
                val = extra.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return ""

    def _stash_last_reasoning(
        self,
        response: Any,
        finish_reason_sink: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Stash the chain-of-thought and provider stop reason of the last
        non-streaming completion.

        ``self._last_reasoning`` / ``self._last_finish_reason`` are kept for
        the backward-compatible text API, but they are shared mutable state:
        a concurrent call on the same handler can overwrite them while this
        call is still awaiting post-response work (observed for the fleet
        synthesis consumer). ``LLMService.generate_completion`` therefore
        never reads the shared stop reason; it passes a caller-owned
        ``finish_reason_sink`` mapping, and this method writes THIS call's
        real provider reason there in the same task as the accepted response.
        Concurrent calls cannot read each other's stop reason, and a sink
        that is never written stays unknown (``None``). Best-effort: never
        raises.
        """
        finish_reason: Optional[str] = None
        try:
            choice = response.choices[0]
            finish_reason = _response_field(choice, "finish_reason")
            self._last_finish_reason = finish_reason
            msg = choice.message
            self._last_reasoning = self._reasoning_from_message(msg) or None
        except Exception:
            self._last_finish_reason = None
            self._last_reasoning = None
        if finish_reason_sink is not None:
            try:
                finish_reason_sink["finish_reason"] = finish_reason
            except Exception:
                pass

    @staticmethod
    def _record_auth_success(provider_id: str, model: str) -> None:
        pair = f"{provider_id}/{model}"
        cleared = False
        with _PAIR_MEMO_LOCK:
            if pair in _AUTH_FAILED:
                _AUTH_FAILED.discard(pair)
                cleared = True
        if cleared:
            _save_pair_memos()
        try:
            from core.llm.model_route_registry import get_provider_model_catalog

            get_provider_model_catalog().record_auth_probe(
                provider_id, True, "completion succeeded")
        except Exception:
            pass

    def _model_supports_tools(self, model_id: str) -> bool:
        """
        Check if model supports tool calling using pricing cache (not hardcoded lists).

        Replaces MODELS_WITHOUT_TOOLS pattern matching.

        Args:
            model_id: Model identifier

        Returns:
            True if model supports tools, False otherwise
        """
        capabilities = self.pricing_fetcher.get_model_capabilities(model_id)
        # NOTE: models with an EXPLICIT supports_tools=False in the cache are
        # hard-excluded (data-backed). Models ABSENT from the cache default to
        # tool-capable (availability-first — see dynamic_pricing_fetcher.
        # get_model_capabilities: the old conservative-False default barred
        # every model that postdated the cache snapshot from agentic routing,
        # producing a total agent outage on a stale cache).
        return bool(capabilities.get("supports_tools", False))

    def _model_supports_vision(self, model_id: str) -> bool:
        """
        Check if model supports vision using pricing cache (not hardcoded lists).

        Replaces hardcoded VISION_MODELS lists.

        Args:
            model_id: Model identifier

        Returns:
            True if model supports vision, False otherwise
        """
        capabilities = self.pricing_fetcher.get_model_capabilities(model_id)
        if capabilities.get("supports_vision", False):
            return True
        # BYOK composite ids ("openrouter/openai/gpt-4o"): the pricing cache
        # may key the base name — retry stripped variants before concluding
        # a model is text-only (a false negative demotes perfectly good
        # BYOK vision models during vision routing).
        base = model_id or ""
        while "/" in base:
            base = base.split("/", 1)[1]
            if self.pricing_fetcher.get_model_capabilities(base).get(
                "supports_vision", False
            ):
                return True
        return False

    def _model_supports_reasoning(self, model_id: str) -> bool:
        """
        Check if model is a reasoning model using pricing cache (not hardcoded lists).

        Args:
            model_id: Model identifier

        Returns:
            True if model is a reasoning model, False otherwise
        """
        capabilities = self.pricing_fetcher.get_model_capabilities(model_id)
        return capabilities.get("supports_reasoning", False)

    # Chat replies keep reasoning but BOUNDED. A reasoning model that spends
    # the whole completion cap on hidden thinking returns
    # ``finish_reason='length'`` with no visible content (live 2026-09-11:
    # openrouter/z-ai/glm-5.3-flash streamed 0 chunks at max_tokens=6000 and the
    # Sales Agent turn died). OpenRouter's contract is explicit: "max_tokens must
    # be strictly higher than the reasoning budget". Planning already disables
    # reasoning entirely (`disable_reasoning` / `_REASONING_MANDATORY`); this is
    # the chat-path counterpart.
    def _disable_reasoning_request_body(
        self, provider_id: str, model: str, client: Any,
        disable_reasoning: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """``extra_body`` disabling reasoning on the attested plain Go route."""
        if disable_reasoning is not True:
            return None
        if provider_id != "opencode-go" or model != "deepseek-v4.1-flash":
            return None
        if f"{provider_id}/{model}" in _THINKING_SWITCH_UNSUPPORTED:
            return None
        try:
            contract = resolve_structured_wire_contract(
                provider_id, model,
                configured_endpoint=getattr(client, "base_url", None),
            )
            if contract:
                return contract.extra_body()
        except Exception:
            return None
        return None

    def _reasoning_request_body(
        self, provider_id: str, model: str, max_tokens: int,
    ) -> Optional[Dict[str, Any]]:
        """``extra_body`` reasoning budget for a chat completion, or ``None``.

        Returns ``None`` (send no reasoning field) unless the provider speaks
        OpenRouter's unified ``reasoning`` object, the capability cache marks
        the model as a reasoning model, and the pair has not previously
        rejected the field."""
        if not provider_id or not model:
            return None
        if provider_id not in _REASONING_GATEWAY_PROVIDERS:
            return None
        if f"{provider_id}/{model}" in _REASONING_BUDGET_UNSUPPORTED:
            return None
        try:
            if not self._model_supports_reasoning(model):
                return None
        except Exception:  # noqa: BLE001 — capability lookup is best-effort
            return None
        try:
            cap = int(max_tokens or 0)
        except (TypeError, ValueError):
            return None
        if cap <= _REASONING_CHAT_MIN_BUDGET:
            return None
        budget = max(
            _REASONING_CHAT_MIN_BUDGET,
            min(cap // 3, _REASONING_CHAT_MAX_BUDGET),
        )
        if budget >= cap:  # never violate max_tokens > reasoning budget
            return None
        return {"reasoning": {"max_tokens": budget}}

    def _claim_model_attempt(
        self, provider_id: str, model: str, holder: str = "",
        lease_seconds: Optional[float] = None,
    ) -> Any:
        """Claim a provider/model pair and return its opaque generation token.

        The token is the ownership proof for cleanup. A worker whose claim
        lease expired may finish later; it must not release a newer worker's
        reservation. Every production release/retain passes this token.
        """
        pair = f"{provider_id}/{model}"
        with _MODEL_ATTEMPT_INFLIGHT_LOCK:
            now = time.time()
            claimed_at = _MODEL_ATTEMPT_INFLIGHT.get(pair)
            if claimed_at is not None:
                held_by, held_since = _MODEL_ATTEMPT_HOLDERS.get(
                    pair, (None, None))
                expires = _MODEL_ATTEMPT_EXPIRY.get(pair)
                # Compatibility with callers/tests that directly adjust the
                # legacy claimed_at clock: if it no longer matches the
                # holder's original claim time, honor the legacy TTL from
                # that clock instead of a stale explicit lease.
                if (held_since is None
                        or abs(float(claimed_at) - float(held_since)) > 1e-6):
                    expires = (
                        claimed_at + _MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS)
                elif expires is None:
                    expires = (
                        claimed_at + _MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS)
                else:
                    expires = max(
                        float(expires),
                        claimed_at + _MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS,
                    )
                if now < expires:
                    return False
                logger.warning(
                    f"{pair} inflight claim expired after "
                    f"{now - claimed_at:.0f}s — lease-recovery takeover; "
                    "the prior generation's late cleanup will be ignored")
                # Clear the old generation before installing the new one.
                _MODEL_ATTEMPT_INFLIGHT.pop(pair, None)
                _MODEL_ATTEMPT_HOLDERS.pop(pair, None)
                _MODEL_ATTEMPT_TOKENS.pop(pair, None)
                _MODEL_ATTEMPT_EXPIRY.pop(pair, None)
            token = uuid.uuid4().hex
            try:
                lease = max(1.0, float(lease_seconds))
            except (TypeError, ValueError):
                lease = _MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS
            _MODEL_ATTEMPT_HOLDERS[pair] = (holder or "?", now)
            _MODEL_ATTEMPT_INFLIGHT[pair] = now
            _MODEL_ATTEMPT_TOKENS[pair] = token
            _MODEL_ATTEMPT_EXPIRY[pair] = now + lease
            return token

    def _release_model_attempt(
        self, provider_id: str, model: str, holder: str = "",
        token: Optional[str] = None,
    ) -> bool:
        """Release a claim only for the generation that owns it.

        ``token`` is authoritative. Without a token, a named holder can only
        release the same holder's live claim (the legacy diagnostic path);
        an unnamed release remains the explicit test/cleanup escape hatch.
        """
        pair = f"{provider_id}/{model}"
        with _MODEL_ATTEMPT_INFLIGHT_LOCK:
            current_token = _MODEL_ATTEMPT_TOKENS.get(pair)
            current_holder = _MODEL_ATTEMPT_HOLDERS.get(
                pair, (None, None))[0]
            if token is not None and current_token != token:
                logger.info(
                    "[inflight] %s stale release ignored (token generation "
                    "changed)", pair)
                return False
            if (token is None and holder and current_holder
                    and holder != current_holder):
                logger.info(
                    "[inflight] %s stale release ignored by %r (held by %r)",
                    pair, holder, current_holder)
                return False
            claimed_at = _MODEL_ATTEMPT_INFLIGHT.pop(pair, None)
            held_by, held_since = _MODEL_ATTEMPT_HOLDERS.pop(
                pair, (None, None))
            _MODEL_ATTEMPT_TOKENS.pop(pair, None)
            _MODEL_ATTEMPT_EXPIRY.pop(pair, None)
            if claimed_at is not None:
                started = held_since or claimed_at
                logger.info(
                    "[inflight] %s released by %r after %.1fs", pair,
                    held_by or holder or "?", time.time() - started)
                return True
            return False

    def _retain_model_attempt(
        self, provider_id: str, model: str, seconds: float,
        token: Optional[str] = None, holder: str = "",
    ) -> bool:
        """Extend the EXACT live claim for a worker that outlived its awaiter.

        The lease is stored as an explicit expiry, so a retention longer than
        the ordinary leak TTL is represented correctly. A stale token or
        holder cannot extend a replacement worker's claim, and a claim that
        was already released is never resurrected.
        """
        pair = f"{provider_id}/{model}"
        try:
            keep = max(1.0, float(seconds))
        except (TypeError, ValueError):
            keep = _MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS
        with _MODEL_ATTEMPT_INFLIGHT_LOCK:
            if pair not in _MODEL_ATTEMPT_INFLIGHT:
                logger.info(
                    "[inflight] %s retain ignored — claim already released",
                    pair)
                return False
            current_token = _MODEL_ATTEMPT_TOKENS.get(pair)
            current_holder = _MODEL_ATTEMPT_HOLDERS.get(
                pair, (None, None))[0]
            if token is not None and current_token != token:
                logger.info(
                    "[inflight] %s stale retain ignored (token generation "
                    "changed)", pair)
                return False
            if (token is None and holder and current_holder
                    and holder != current_holder):
                logger.info(
                    "[inflight] %s stale retain ignored by %r (held by %r)",
                    pair, holder, current_holder)
                return False
            _MODEL_ATTEMPT_EXPIRY[pair] = time.time() + keep
            logger.info(
                "[inflight] %s retained for a running worker (%.0fs lease, "
                "explicit expiry)", pair, keep)
            return True

    def _model_cooldown_active(self, provider_id: str, model: str) -> bool:
        """True while a (provider, model) pair is benched for bad output."""
        pair = f"{provider_id}/{model}"
        with _MODEL_OUTPUT_COOLDOWN_LOCK:
            return _MODEL_OUTPUT_COOLDOWN_UNTIL.get(pair, 0) > time.time()

    def _bench_model(self, provider_id: str, model: str,
                     seconds: Optional[float] = None) -> None:
        """Bench a (provider, model) pair for a short cooldown."""
        pair = f"{provider_id}/{model}"
        until = getattr(self, "_model_cooldown_until", None)
        if until is None:
            until = {}
            self._model_cooldown_until = until
        expiry = time.time() + (
            seconds if seconds is not None else _MODEL_COOLDOWN_SECONDS)
        until[pair] = expiry
        with _MODEL_OUTPUT_COOLDOWN_LOCK:
            _MODEL_OUTPUT_COOLDOWN_UNTIL[pair] = expiry
        _save_pair_memos()

    def _clear_model_cooldown(self, provider_id: str, model: str) -> None:
        pair = f"{provider_id}/{model}"
        until = getattr(self, "_model_cooldown_until", None) or {}
        removed = pair in until
        until.pop(pair, None)
        with _MODEL_OUTPUT_COOLDOWN_LOCK:
            removed = removed or pair in _MODEL_OUTPUT_COOLDOWN_UNTIL
            _MODEL_OUTPUT_COOLDOWN_UNTIL.pop(pair, None)
        if removed:
            _save_pair_memos()

    def _record_attempt_failure(
        self, provider_id: str, model: str, exc: Optional[BaseException] = None,
        *, body: Optional[str] = None, status: Optional[int] = None,
        empty_output: bool = False,
    ) -> str:
        """Classify ONE failed attempt and respond according to its cause.

        Returns the cause. The distinction is the point: a rejected credential
        and an unsupported model look alike in a status code and demand
        opposite responses. Retrying a bad key across every model burns the
        turn; disabling a healthy provider because one model was rejected
        throws away capacity.
        """
        from core.llm.model_route_registry import (
            FailureCause, classify_failure, get_provider_model_catalog,
            sanitize_error_text,
        )

        cause, detail, http_status = classify_failure(
            exc, status=status, body=body, empty_output=empty_output)
        logger.warning(
            "attempt %s/%s failed: cause=%s status=%s detail=%s",
            provider_id, model, cause, http_status, detail[:200])

        if cause in FailureCause.PROVIDER_SCOPED:
            # Asking this provider for a DIFFERENT model fails the same way.
            self._bench_provider(provider_id, cause=cause, detail=detail)
            if cause == FailureCause.INVALID_CREDENTIAL:
                try:
                    get_provider_model_catalog().record_auth_probe(
                        provider_id, False, detail)
                except Exception:  # noqa: BLE001
                    pass
        elif cause in FailureCause.ROUTE_SCOPED:
            # The provider may be perfectly healthy for other models.
            self._bench_model(provider_id, model)
        elif cause == FailureCause.RATE_LIMITED:
            self._bench_provider(provider_id, cause=cause, detail=detail,
                                 seconds=_PROVIDER_RATE_LIMIT_COOLDOWN_SECONDS)
        return cause

    def _bench_provider(self, provider_id: str, *, cause: str, detail: str = "",
                        seconds: Optional[float] = None) -> None:
        """Stop asking a provider for other models until the cooldown expires.

        Process-wide on purpose: the chat path builds several handlers per
        message, and a credential the provider just rejected will be rejected
        by all of them. Expiry (plus an explicit invalidation when credentials
        change) is what preserves recovery — this is a pause, not a
        decommission.
        """
        from core.llm.model_route_registry import sanitize_error_text

        with _PROVIDER_COOLDOWN_LOCK:
            _PROVIDER_COOLDOWN_UNTIL[provider_id] = time.time() + (
                seconds if seconds is not None
                else _PROVIDER_COOLDOWN_SECONDS)
            _PROVIDER_COOLDOWN_REASON[provider_id] = (
                cause, sanitize_error_text(detail))

    @staticmethod
    def _exception_status(exc: Optional[BaseException]) -> Optional[int]:
        """The HTTP status carried by a provider exception, when present.

        Prefer structure over prose: SDK exceptions expose ``status_code``
        (and often ``response.status_code``); a status embedded in a dumped
        completion is not evidence of the HTTP response.

        Instructor raises ``InstructorRetryException`` ``from`` the last
        provider exception (``__cause__``), so the wrapper itself has no
        status. Follow that explicit cause chain: a wrapped 400 is still a
        provider 400, while a local validation wrapper has no status at all.
        ``__context__`` is deliberately not followed — an unrelated exception
        raised while handling another must not lend its status to this one.
        """
        seen: set = set()
        current = exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            for attr in ("status_code", "http_status"):
                value = getattr(current, attr, None)
                if isinstance(value, int):
                    return value
            response = getattr(current, "response", None)
            value = getattr(response, "status_code", None)
            if isinstance(value, int):
                return value
            code = getattr(current, "code", None)
            if isinstance(code, int):
                return code
            current = getattr(current, "__cause__", None)
        return None

    @staticmethod
    def _legacy_reasoning_mandatory_status(
        err_text: str,
    ) -> Optional[int]:
        """The status in the documented legacy mandatory-reasoning response.

        This is a narrow compatibility path for gateways that surface the
        provider's 400 as exception text (the OpenRouter error envelope), not
        a general text-status parser. The exception text must START with the
        documented envelope and the exact provider sentence; an Instructor
        schema dump, a bare phrase, or local wrapper prose that merely quotes
        the envelope after its own prefix never qualifies.
        """
        match = _LEGACY_REASONING_MANDATORY_RE.match(err_text or "")
        return int(match.group("status")) if match else None

    @staticmethod
    def _reasoning_field_unsupported_message(err_text: str) -> bool:
        """Whether the provider sentence rejects the legacy ``reasoning`` field.

        Accept the raw message or an SDK/OpenRouter envelope whose body carries
        that message; the envelope's status is not read here. The extracted
        message must be the whole sentence, so local wrapper prose that merely
        embeds the provider wording is not evidence.
        """
        text = (err_text or "").strip()
        prefix = _LEGACY_ERROR_ENVELOPE_PREFIX_RE.match(text)
        if prefix:
            text = text[prefix.end():].strip()
        if text.startswith("{"):
            match = _LEGACY_ERROR_MESSAGE_FIELD_RE.match(text)
            if not match:
                return False
            text = match.group("message").strip()
        return bool(_REASONING_FIELD_UNSUPPORTED_MESSAGE_RE.match(text))

    @staticmethod
    def _reasoning_disable_rejection_evidence(
        exc: Optional[BaseException], err_text: str, *,
        allow_unsupported_field: bool,
    ) -> bool:
        """Whether error TEXT names the sent reasoning disable setting.

        Read the terminal explicit ``__cause__`` — the actual provider
        exception Instructor wraps — so a wrapper that merely embeds the
        provider sentence is not evidence. Mandatory wording keeps its narrow
        existing semantics. The unsupported-field wording names the legacy
        ``reasoning`` object specifically, so it is only eligible on the
        legacy path; a declared switch has its own key-scoped recovery above.
        """
        current = exc
        seen: set = set()
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            cause = getattr(current, "__cause__", None)
            if cause is None:
                break
            current = cause
        provider_text = (
            str(current) if current is not None else (err_text or ""))
        return bool(
            _REASONING_DISABLE_REJECTION_RE.search(provider_text)
            or (
                allow_unsupported_field
                and BYOKHandler._reasoning_field_unsupported_message(
                    provider_text)
            )
            or BYOKHandler._legacy_reasoning_mandatory_status(
                err_text) is not None
        )

    @staticmethod
    def _quota_evidence_status(err_text: str) -> Optional[int]:
        """Status evidence in a provider error string, never model prose.

        Accept only explicit HTTP/API status spellings. A bare ``"402"`` is
        deliberately insufficient: instructor embeds token logprobs and
        generated text in its retry error, where ``-0.000402`` once benched a
        healthy local route for 30 minutes.
        """
        low = (err_text or "").lower()
        if re.search(
                r"(?:error\s*code|http|status)\s*:?\s*402\b"
                r"|\b402\s+payment\s+required\b", low):
            return 402
        if re.search(
                r"\b(?:insufficient_quota|quota_exceeded|"
                r"billing_hard_limit_reached|insufficient_credits|"
                r"credit_balance_too_low)\b", low):
            return 429
        if "exceeded your current quota" in low:
            return 429
        return None

    def _bench_provider_on_quota_error(
        self, provider_id: str, err_text: str = "", *,
        exc: Optional[BaseException] = None,
        status: Optional[int] = None,
    ) -> bool:
        """Bench a provider whose ACCOUNT-level balance/quota failed.

        Mirrors _record_attempt_failure's PROVIDER_SCOPED handling for the
        inline structured-classification path that bypasses it: a 402
        credits/quota failure rejects every model on the provider
        identically, so the provider pauses for the quota cooldown and
        healthy providers take over (user directive 2026-09-22: opencode-go
        must serve while openrouter's balance is low).

        Evidence rule: a structured HTTP status or an explicit provider quota
        code is required. Model output and diagnostic dumps must never
        establish account exhaustion — instructor's Mode.TOOLS retry text
        embeds every failed generation, including token logprobs.
        """
        try:
            low = (err_text or "").lower()
            # Schema/protocol failures are not quota failures. Instructor's
            # retry exception embeds every failed generation (including token
            # logprobs and model-written prose), so a numeric "402" can occur
            # inside otherwise harmless diagnostic text. Live 2026-10-27:
            # a Mode.TOOLS retry dump benched a healthy Ollama route for 30
            # minutes as "account-level credit exhaustion".
            if any(marker in low for marker in (
                    "no tool calls or function call",
                    "<failed_attempts>",
                    "validation error",
                    "json decode error",
                    "mode: tools",
                    "max retries exceeded")):
                return False
            structured_status = (
                status if isinstance(status, int)
                else self._exception_status(exc))
            if structured_status is None:
                structured_status = self._quota_evidence_status(err_text)
            if structured_status not in (402, 429):
                return False
            # A 429 is only account-quota when the body itself carries an
            # explicit quota code; rate limiting is handled by its own bench.
            if structured_status == 429:
                if not re.search(
                        r"\b(?:insufficient_quota|quota_exceeded|"
                        r"billing_hard_limit_reached|insufficient_credits|"
                        r"credit_balance_too_low)\b", low) \
                        and "exceeded your current quota" not in low:
                    return False
            self._bench_provider(
                provider_id, cause="quota_exhausted", detail=err_text,
                seconds=_PROVIDER_QUOTA_COOLDOWN_SECONDS)
            logger.warning(
                f"{provider_id} benched for "
                f"{_PROVIDER_QUOTA_COOLDOWN_SECONDS:.0f}s — account-level "
                "credit exhaustion; healthy providers take over")
            return True
        except Exception as bench_err:  # noqa: BLE001
            logger.debug(f"quota bench skipped: {bench_err}")
            return False

    def _provider_cooldown_active(self, provider_id: str) -> bool:
        with _PROVIDER_COOLDOWN_LOCK:
            return _PROVIDER_COOLDOWN_UNTIL.get(provider_id, 0) > time.time()

    def _provider_cooldown_state(self) -> Dict[str, Any]:
        now = time.time()
        with _PROVIDER_COOLDOWN_LOCK:
            return {
                pid: {
                    "seconds_remaining": round(until - now, 1),
                    "cause": _PROVIDER_COOLDOWN_REASON.get(pid, ("", ""))[0],
                    "detail": _PROVIDER_COOLDOWN_REASON.get(pid, ("", ""))[1][:200],
                }
                for pid, until in _PROVIDER_COOLDOWN_UNTIL.items() if until > now
            }

    def _structured_route_trace_enabled(self) -> bool:
        return os.getenv("ATOM_LLM_ROUTE_TRACE", "").strip().lower() in {
            "1", "true", "yes", "on",
        }

    def _structured_route_state(
        self, provider_id: str, model: str,
    ) -> Dict[str, Any]:
        from core.llm.model_route_registry import (
            evaluate_route,
            get_provider_model_catalog,
        )

        catalog = get_provider_model_catalog()
        decision = evaluate_route(
            provider_id, model, configured_providers=sorted(self.clients))
        observation = catalog.observe(provider_id)
        now = time.time()

        def age(value: Any) -> Optional[float]:
            try:
                return round(max(0.0, now - float(value)), 1)
            except (TypeError, ValueError):
                return None

        cached = getattr(self, "_provider_models_cache", {}).get(provider_id)
        cache_age = None
        cache_count = None
        if cached:
            cache_age = round(max(0.0, time.monotonic() - cached[0]), 1)
            cache_count = len(cached[1])
        cooldown = self._provider_cooldown_state().get(provider_id)
        return {
            "catalog_reason": decision.reason,
            "catalog_freshness": decision.freshness,
            "catalog_detail": decision.detail[:200],
            "catalog_verified_age_s": age(observation.verified_at),
            "catalog_attempt_age_s": age(observation.last_attempt_at),
            "catalog_served_count": observation.served_count
            if hasattr(observation, "served_count") else (
                len(observation.served) if observation.served is not None else None
            ),
            "auth_ok": observation.auth_ok,
            "auth_checked_age_s": age(observation.auth_checked_at),
            "client_initialized": provider_id in self.clients,
            "pair_auth_memo": f"{provider_id}/{model}" in _AUTH_FAILED,
            "provider_cooldown": cooldown,
            "pricing_cache_age_s": cache_age,
            "pricing_cache_model_count": cache_count,
        }

    def _trace_structured_route(
        self,
        trace_id: str,
        provider_id: str,
        model: str,
        event: str,
        reason: str,
        detail: str = "",
    ) -> None:
        if not self._structured_route_trace_enabled():
            return
        state = self._structured_route_state(provider_id, model)
        logger.info(
            "[structured-route-trace] %s",
            json.dumps({
                "trace_id": trace_id,
                "provider": provider_id,
                "model": model,
                "event": event,
                "reason": reason,
                "detail": detail[:200],
                "state": state,
            }, sort_keys=True, default=str),
        )

    def _trace_structured_summary(
        self, trace_id: str, *, examined: int, dispatched: bool,
        skipped: int, last_error: Any = None,
    ) -> None:
        if not self._structured_route_trace_enabled():
            return
        logger.info(
            "[structured-route-trace] %s",
            json.dumps({
                "trace_id": trace_id,
                "event": "summary",
                "examined": examined,
                "dispatched": dispatched,
                "skipped": skipped,
                "last_error": str(last_error or "")[:240],
            }, sort_keys=True),
        )

    def _note_cascade_exclusion(
        self, out_list: list, provider_id: str, model: str, reason: str,
    ) -> None:
        """Record one candidate this structured cascade REFUSED to dispatch,
        with the AGE of the evidence behind the refusal (2026-09-23).

        The scattered per-skip log lines name reasons but not ages, so the
        17:57 first-attempt zero-dispatch exhaustion (continuation ab86e7bf,
        scratch canvas) could not be attributed: was the catalog exclusion
        fresh or six hours old, was the cooldown a minute from expiry, was
        the pinned route ever considered. This is the per-candidate half of
        the correlated record; :meth:`_route_exclusion_trace_and_refresh`
        emits the tied-together line."""
        entry: Dict[str, Any] = {
            "route": f"{provider_id}/{model}", "reason": reason}
        try:
            now = time.time()
            if reason == "provider_cooldown":
                entry["cooldown"] = self._provider_cooldown_state().get(
                    provider_id)
            elif reason == "catalog_not_in_provider":
                from core.llm.model_route_registry import (
                    evaluate_route,
                    get_provider_model_catalog,
                )

                dec = evaluate_route(
                    provider_id, model,
                    configured_providers=sorted(self.clients.keys()))
                obs = get_provider_model_catalog().observe(provider_id)
                entry["catalog"] = {
                    "freshness": dec.freshness,
                    "verified_age_s": (
                        round(now - obs.verified_at, 1)
                        if obs.verified_at else None),
                    "last_attempt_age_s": (
                        round(now - obs.last_attempt_at, 1)
                        if obs.last_attempt_at else None),
                    "last_error": (obs.last_error or "")[:120],
                }
            elif reason == "latency_cap":
                _pair = f"{provider_id}/{model}"
                entry["latency"] = {
                    "observed_s": round(
                        _MODEL_STRUCTURED_LATENCY.get(_pair, 0.0), 1),
                    "observed_age_s": (
                        round(now - _MODEL_STRUCTURED_LATENCY_AT[_pair], 1)
                        if _pair in _MODEL_STRUCTURED_LATENCY_AT else None),
                    "interactive": _interactive_flag_best_effort(),
                }
        except Exception:  # noqa: BLE001 — the note must never break gating
            pass
        out_list.append(entry)

    async def _route_exclusion_trace_and_refresh(
        self,
        trace_id: Optional[str],
        pool_options: list,
        exclusions: list,
        *,
        dispatched: bool,
    ) -> None:
        """ONE correlated record per exhausted structured cascade, plus the
        ONE-SHOT stale-discovery refresh (2026-09-23).

        Emitted unconditionally (INFO, single line) — the env-gated
        per-route JSON trace stays opt-in, but the zero-dispatch exhaustion
        is exactly the moment the record must exist: it answers "why was a
        healthy route skipped on the first attempt?" with evidence AGES
        (catalog verified_at, cooldown remaining, latency observation age),
        the pool composition (a pool missing a whole gateway family is a
        routing-input defect, not a provider failure), and the interactive
        flag (a background continuation judged by the INTERACTIVE latency
        cap is its own defect class — recorded here, not bypassed).

        Classification → refresh: only STALE or never-successfully-discovered
        catalogues are refreshed (once per provider per process window,
        inline within the caller's existing deadline — discovery is one
        cheap GET per provider). Cooldowns, auth failures, rate budgets and
        FRESH catalogue exclusions are legitimate restrictions and are never
        touched or bypassed."""
        try:
            classification: Dict[str, int] = {}
            refresh_candidates: Dict[str, str] = {}
            pre_pool_skips = _RANKING_SKIPS_CTX.get()
            if pre_pool_skips is None:
                pre_pool_skips = getattr(self, "_last_ranking_skips", [])
            for entry in pre_pool_skips:
                reason = str(entry.get("reason") or "unknown")
                cls = f"pre_pool_{reason}"
                classification[cls] = classification.get(cls, 0) + 1
            for entry in exclusions:
                reason = entry.get("reason")
                if reason == "provider_cooldown":
                    cls = "cooldown"
                elif reason == "catalog_not_in_provider":
                    freshness = ((entry.get("catalog") or {})
                                 .get("freshness"))
                    if freshness == "stale":
                        cls = "catalog_stale"
                    elif freshness in ("unknown", None):
                        cls = "catalog_unknown"
                    else:
                        cls = "catalog_fresh_excluded"
                elif reason == "latency_cap":
                    cls = "latency_cap"
                elif reason == "direct_api_model_unserved":
                    cls = "unservable_name"
                elif reason == "client_not_initialized":
                    cls = "init_order"
                else:
                    cls = "prior_attempt_failed"
                classification[cls] = classification.get(cls, 0) + 1
                if cls in ("catalog_stale", "catalog_unknown"):
                    provider = entry.get("route", "/").split("/", 1)[0]
                    refresh_candidates[provider] = cls

            cooldowns = self._provider_cooldown_state()
            # Never refresh discovery for a provider currently restricted:
            # its catalogue is not the operative exclusion.
            blocked = set(cooldowns.keys())
            refresh_providers = sorted(
                p for p in refresh_candidates
                if p not in blocked and p in self.clients)

            refresh_outcome: Any = "not_eligible"
            if refresh_providers and not dispatched:
                refresh_outcome = await self._refresh_stale_discovery_once(
                    refresh_providers)

            logger.info(
                "[route-exclusions] %s",
                json.dumps({
                    "trace_id": trace_id,
                    "event": "structured_cascade_exhausted",
                    "dispatched": bool(dispatched),
                    "interactive": _interactive_flag_best_effort(),
                    "pool": {
                        "size": len(pool_options),
                        "families": self._gateway_families(
                            list(pool_options)),
                    },
                    "exclusions": exclusions[:40],
                    # RANKING-stage skips: why routes were absent from the
                    # pool in the first place (latency cap / rate budgets).
                    "pre_pool_skips": list(pre_pool_skips)[:25],
                    "providers_on_cooldown": cooldowns,
                    "classification": classification,
                    "refresh_providers": refresh_providers,
                    "refresh": refresh_outcome,
                }, sort_keys=True, default=str),
            )
        except Exception as exc:  # noqa: BLE001 — trace must never break routing
            logger.debug(f"route exclusion trace skipped: {exc}")

    async def _refresh_stale_discovery_once(self, providers: list) -> Any:
        """Re-run catalog discovery for STALE providers, once per window.

        The window guard is per provider per process: a provider whose
        discovery endpoint is down must not turn every exhausted cascade
        into a discovery retry. Never raises; returns a small JSON-able
        outcome for the correlated record."""
        with _DISCOVERY_REFRESH_LOCK:
            now = time.time()
            due = [
                p for p in providers
                if now - _DISCOVERY_REFRESH_ATTEMPTED_AT.get(p, 0.0)
                >= _DISCOVERY_REFRESH_WINDOW_SECONDS
            ]
            for p in due:
                _DISCOVERY_REFRESH_ATTEMPTED_AT[p] = now
        if not due:
            return {"skipped": "window", "providers": providers}
        try:
            outcome = await asyncio.to_thread(
                self._refresh_provider_catalog, list(due))
            logger.info(
                "stale-discovery refresh (once per window) for %s: %s",
                due, outcome)
            return {"refreshed": due, "outcome": outcome}
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "stale-discovery refresh failed for %s: %s", due, exc)
            return {"error": str(exc)[:200], "providers": due}

    @staticmethod
    def invalidate_provider_failures(provider_id: Optional[str] = None) -> None:
        """Forget provider cooldowns and discovered catalogues.

        Called when credentials change: a key the provider rejected five
        minutes ago may be valid now, and a catalogue fetched with the old key
        may not describe the new one. Recovery must not wait for a TTL.
        """
        try:
            from core.provider_health_monitor import get_provider_health_monitor

            monitor = get_provider_health_monitor()
            with monitor._lock:
                if provider_id is None:
                    monitor._conn_fail_streak.clear()
                    monitor._breaker_open_until.clear()
                    monitor.health_scores.clear()
                else:
                    monitor._conn_fail_streak.pop(provider_id, None)
                    monitor._breaker_open_until.pop(provider_id, None)
                    monitor.health_scores.pop(provider_id, None)
        except Exception as health_err:  # noqa: BLE001 — best effort
            logger.debug(f"provider health reset skipped: {health_err}")
        with _PROVIDER_COOLDOWN_LOCK:
            if provider_id is None:
                _PROVIDER_COOLDOWN_UNTIL.clear()
                _PROVIDER_COOLDOWN_REASON.clear()
            else:
                _PROVIDER_COOLDOWN_UNTIL.pop(provider_id, None)
                _PROVIDER_COOLDOWN_REASON.pop(provider_id, None)
        with _MODEL_OUTPUT_COOLDOWN_LOCK:
            if provider_id is None:
                _MODEL_OUTPUT_COOLDOWN_UNTIL.clear()
            else:
                prefix = f"{provider_id}/"
                for pair in list(_MODEL_OUTPUT_COOLDOWN_UNTIL):
                    if pair.startswith(prefix):
                        _MODEL_OUTPUT_COOLDOWN_UNTIL.pop(pair, None)
        with _PAIR_MEMO_LOCK:
            if provider_id is None:
                _AUTH_FAILED.clear()
            else:
                prefix = f"{provider_id}/"
                _AUTH_FAILED.difference_update({
                    pair for pair in _AUTH_FAILED if pair.startswith(prefix)
                })
        _save_pair_memos()
        # A credential change must also clear the discovery BACKOFF: the
        # catalogue was just invalidated, but a recent failed/empty discovery
        # would otherwise suppress the refresh for the whole window and the
        # next request would still see the old (or empty) served set.
        with _DISCOVERY_REFRESH_LOCK:
            if provider_id is None:
                _DISCOVERY_REFRESH_ATTEMPTED_AT.clear()
            else:
                _DISCOVERY_REFRESH_ATTEMPTED_AT.pop(provider_id, None)
        try:
            from core.llm.model_route_registry import get_provider_model_catalog

            get_provider_model_catalog().invalidate(provider_id)
        except Exception:  # noqa: BLE001
            pass

    # Availability probe caching. A DOWN runtime must neither stall routing
    # (probes are cached, and localhost connection-refused is instant anyway)
    # nor gate-keep recovery — the down state is re-checked every minute, so
    # a restarted Ollama rejoins the pool without a restart of the backend.
    _OLLAMA_PROBE_TTL_UP = 300
    _OLLAMA_PROBE_TTL_DOWN = 60
    # DOWN verdicts are machine-level facts, but the probe cache lives per
    # BYOKHandler instance and the chat path builds several handlers per
    # message — observed 2026-09-09 as 7 blocking sync probes of a
    # half-broken Ollama (500 on /api/tags) inside one request. DOWN results
    # are memoized process-wide so all instances share one probe window;
    # UP results stay per-instance (they carry the pulled-model set).
    _OLLAMA_DOWN_MEMO_TTL = 300
    _OLLAMA_DOWN_MEMO: Optional[float] = None

    def _ollama_runtime_state(self):
        """("up", pulled_model_names) when the local Ollama runtime answers
        /api/tags, else ("down", None). Cached per state so routing never
        probes per call. Base names are included alongside tagged ones, so a
        catalog 'llama3.1' matches a pulled 'llama3.1:8b'."""
        cache = getattr(self, "_ollama_probe_cache", None)
        now = time.time()
        if cache:
            checked_at, state, pulled = cache
            ttl = (
                self._OLLAMA_PROBE_TTL_UP
                if state == "up"
                else self._OLLAMA_PROBE_TTL_DOWN
            )
            if now - checked_at < ttl:
                return state, pulled
        memo_at = BYOKHandler._OLLAMA_DOWN_MEMO
        if memo_at is not None and now - memo_at < self._OLLAMA_DOWN_MEMO_TTL:
            return "down", None
        base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").rstrip("/")
        if base.endswith("/v1"):
            base = base[: -len("/v1")]
        try:
            import httpx

            resp = httpx.get(f"{base}/api/tags", timeout=(1.0, 2.0))
            resp.raise_for_status()
            names = {
                m.get("name")
                for m in resp.json().get("models", [])
                if m.get("name")
            }
        except Exception:
            self._ollama_probe_cache = (now, "down", None)
            BYOKHandler._OLLAMA_DOWN_MEMO = now
            return "down", None
        BYOKHandler._OLLAMA_DOWN_MEMO = None
        expanded = set(names)
        for n in names:
            expanded.add(n.split(":", 1)[0])
        self._ollama_probe_cache = (now, "up", expanded)
        return "up", expanded

    def _credential_scope_tenant(self) -> Optional[str]:
        """The tenant scope for credential lookups, or None when this handler
        carries no real tenant context.

        ``"default"`` is the constructor sentinel for "no authenticated
        tenant was threaded in" (module-scoped orchestrators, background
        jobs, the Settings probe) — nobody stores a key under that scope.
        Declaring it made the lookup miss the tenant-prefixed entry
        (``tenant_<uuid>_<provider>_...`` written by the save route) AND
        skip ``BYOKManager._find_stored_key``'s single-scope resolution,
        which is the designed personal-edition path (one operator whose
        every key is tenant-prefixed). Passing None keeps the store's own
        safety rules: global entry first, else a single-scope store
        resolves to that scope, and 2+ scopes with no global entry stay
        ambiguous → None. A real tenant id keeps strict own-scope-first
        lookup — never another tenant's key.
        """
        if self.tenant_id in (None, "", "default"):
            return None
        return self.tenant_id

    def _credential_store_signature(self):
        """Current non-secret credential revision for this handler."""
        return key_store_signature()

    def credentials_changed(self) -> bool:
        """True when the BYOK store changed since this handler was built.

        Compatibility view over the canonical ``credential_signature``. The
        dispatch-time backstop is :meth:`refresh_credentials_if_changed`.
        """
        return key_store_signature() != getattr(
            self, "credential_signature", None)

    def _initialize_clients(self) -> None:
        """Initialize clients for all available providers"""
        import sys
        if not OpenAI:
            logger.warning("OpenAI package not installed. LLM features may be limited.")
            return

        # Full rebuild: a deleted/replaced key must never survive in an old
        # client map. Callers that need an additive change construct a new
        # handler instead.
        self.clients = {}
        self.async_clients = {}
        self.env_key_providers = set()

        # Initialize OpenAI-compatible clients for each provider
        providers_config = {
            "openai": {"base_url": None},
            "anthropic": {"base_url": "https://api.anthropic.com/v1"},
            "deepseek": {"base_url": "https://api.deepseek.com/v1"},
            "moonshot": {"base_url": "https://api.moonshot.cn/v1"},
            "deepinfra": {"base_url": "https://api.deepinfra.com/v1/openai"},
            "minimax": {"base_url": "https://api.minimax.io/v1"},  # MiniMax M3 (OpenAI-compatible)
            "lux": {"base_url": None},  # Phase 226.2-01: LUX Computer Use (uses Anthropic API)
            "qwen": {"base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"},
            "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/"},
            "xiaomi": {"base_url": "https://api.xiaomi.com/v1"},
            "ollama": {"base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")},
            # OpenRouter — unified gateway to 300+ models (OpenAI, Anthropic,
            # Google, Meta, …). OpenAI-compatible; one key → all models.
            "openrouter": {"base_url": "https://openrouter.ai/api/v1"},
            # Zhipu AI GLM family — OpenAI-compatible API
            "glm": {"base_url": "https://open.bigmodel.cn/api/paas/v4"},
            # Mistral — OpenAI-compatible API
            "mistral": {"base_url": "https://api.mistral.ai/v1"},
            # Groq — ultra-fast inference, OpenAI-compatible
            "groq": {"base_url": "https://api.groq.com/openai/v1"},
            # Phase C: six OpenAI-compatible providers (all expose /v1)
            "xai": {"base_url": "https://api.x.ai/v1"},          # Grok
            "cerebras": {"base_url": "https://api.cerebras.ai/v1"},
            "fireworks": {"base_url": "https://api.fireworks.ai/inference/v1"},
            "huggingface": {"base_url": "https://router.huggingface.co/v1"},
            "nvidia_nim": {"base_url": "https://integrate.api.nvidia.com/v1"},
            "zai": {"base_url": "https://api.z.ai/api/paas/v4"},
            # OpenCode Go — subscription product on the Go OpenAI-compatible
            # endpoint. A key stored for this provider must not silently hit
            # the Zen gateway (the prior live Zen 402/default-misroute).
            # Explicit OPENCODE_BASE_URL still overrides both providers for
            # custom/loopback setups.
            "opencode-go": {"base_url": os.getenv(
                "OPENCODE_BASE_URL",
                "https://opencode.ai/inference/go/openai/v1")},
            # "opencode" is the distinct OpenCode Zen catalog id (API Keys
            # page); it keeps the Zen default and the same explicit override.
            "opencode": {"base_url": os.getenv("OPENCODE_BASE_URL", "https://opencode.ai/zen/v1")},
        }

        # Separate sync and async clients
        self.async_clients: Dict[str, Any] = {}

        # Providers whose client was built from a process-environment API key
        # (as opposed to a DB-stored BYOK/OAuth credential). In the AGPL
        # self-hosted edition an env key IS the user's own key, so these
        # providers must be treated as BYOK by the plan-gating logic below —
        # free-tier model allow-lists only apply to managed (platform) keys.
        self.env_key_providers: set = set()

        # Phase 226.2-01: Special handling for LUX provider (uses Anthropic API key via lux_config)
        if "lux" in providers_config:
            if "pytest" not in sys.modules:
                # LUX uses Anthropic API key via lux_config or BYOK fallback
                api_key = lux_config.get_anthropic_key() or self.byok_manager.get_api_key("lux")
                if api_key:
                    try:
                        self.clients["lux"] = OpenAI(
                            api_key=api_key, max_retries=_SDK_MAX_RETRIES)
                        if AsyncOpenAI:
                            self.async_clients["lux"] = AsyncOpenAI(
                                api_key=api_key, max_retries=_SDK_MAX_RETRIES)
                        logger.info("Initialized LUX provider with Anthropic client")
                    except Exception as e:
                        logger.error(f"Failed to initialize LUX client: {e}")
            # Remove lux from providers_config so it doesn't get processed in the loop below
            del providers_config["lux"]

        if "ollama" in providers_config:
            if "pytest" not in sys.modules:
                ollama_base_url = providers_config["ollama"]["base_url"]
                try:
                    self.clients["ollama"] = OpenAI(
                        api_key="ollama",  # Dummy key — server ignores it
                        base_url=ollama_base_url,
                        timeout=_ollama_request_timeout(),
                        max_retries=_SDK_MAX_RETRIES,
                    )
                    if AsyncOpenAI:
                        self.async_clients["ollama"] = AsyncOpenAI(
                            api_key="ollama",
                            base_url=ollama_base_url,
                            timeout=_ollama_request_timeout(),
                            max_retries=_SDK_MAX_RETRIES,
                        )
                    logger.info(f"Initialized Ollama (local) client at {ollama_base_url}")
                except Exception as e:
                    logger.error(f"Failed to initialize Ollama client: {e}")
            del providers_config["ollama"]

        for provider_id, config in providers_config.items():
            # OAuth + BYOK: Try credential service first (OAuth → BYOK → ENV)
            api_key = None
            credential_source = None

            if getattr(self, "credential_service", None):
                try:
                    # Try to get credential with OAuth priority. The previous
                    # run_until_complete abandoned the coroutine whenever a
                    # loop was already running (FastAPI async routes), so
                    # OAuth/subscription credentials never resolved there.
                    credential_type, credential_value = _run_coroutine_sync(
                        self.credential_service.get_credential(provider_id)
                    )
                    if isinstance(credential_value, str) and credential_value:
                        api_key = credential_value
                        credential_source = credential_type
                    logger.info(f"Using {credential_source.upper()} credential for {provider_id}")
                except Exception as e:
                    logger.debug(f"Credential service not available for {provider_id}: {e}")

            # Fallback to BYOK if credential service didn't provide one.
            # ONE resolution call, bound to this handler's tenant scope: the
            # previous guard-then-getter pair asked two different questions
            # (is_configured mapped workspace_id to the KEY NAME, get_api_key
            # then used key_name="default"), so a "configured" answer could
            # come back with no key and the provider silently lost its client.
            # isinstance guard kept: a non-string value (corrupted store entry,
            # or a test double returning Mock objects) must NOT count as
            # "found" — otherwise the env fallback below is skipped.
            if not api_key:
                candidate = self.byok_manager.get_api_key(
                    provider_id, tenant_id=self._credential_scope_tenant()
                )
                if isinstance(candidate, str) and candidate:
                    api_key = candidate
                    credential_source = "byok"

            # Special case: Gemini BYOK fallback to Google / Google Flash / Gemini Flash variants
            if not api_key and provider_id == "gemini":
                for alt_provider in ["google", "google_flash", "google_flash_3_5", "gemini_flash", "gemini_flash_3_5"]:
                    candidate = self.byok_manager.get_api_key(
                        alt_provider, tenant_id=self._credential_scope_tenant()
                    )
                    if isinstance(candidate, str) and candidate:
                        api_key = candidate
                        credential_source = "byok"
                        break

            # Final fallback to environment variables
            if not api_key:
                env_key = f"{provider_id.upper()}_API_KEY"

                # Special case: providers whose IDs can't be upper-cased into
                # a valid env name (hyphen breaks the convention).
                # opencode-go → OPENCODE_API_KEY.
                if provider_id == "opencode-go":
                    env_key = "OPENCODE_API_KEY"

                api_key = os.getenv(env_key)

                # Special case: Gemini can use GOOGLE_API_KEY
                if not api_key and provider_id == "gemini":
                    api_key = os.getenv("GOOGLE_API_KEY")

                if api_key:
                    credential_source = "env"
                    self.env_key_providers.add(provider_id)

            # BYOK file-store credential (data/byok_keys.json): same ownership
            # as an env key — the operator's own credential, not a
            # platform-billed managed key. Plan allowlists exist to gate
            # PLATFORM billing, so locally-stored keys must be exempt from
            # plan gating (single-tenant: every key is the operator's own).
            if api_key and credential_source == "byok":
                self.env_key_providers.add(provider_id)

            # Filter out known dummy/invalid placeholder keys
            if api_key and (api_key.startswith("60a9596d") or api_key.startswith("dummy") or len(api_key) < 12):
                logger.debug(f"Ignoring placeholder/invalid API key for {provider_id}")
                api_key = None

            # Initialize client if we have an API key
            if api_key:
                try:
                    # OpenRouter recommends HTTP-Referer + X-Title headers for
                    # better rate-limit treatment. Other providers ignore them.
                    client_kwargs = {
                        "api_key": api_key,
                        "base_url": config["base_url"],  # can be None for OpenAI
                        "timeout": _llm_request_timeout(),
                        "max_retries": _SDK_MAX_RETRIES,
                    }
                    if provider_id == "openrouter":
                        client_kwargs["default_headers"] = {
                            "HTTP-Referer": os.getenv("OPENROUTER_REFERER", "https://atom.ai"),
                            "X-Title": "Atom",
                        }
                    if provider_id in ("opencode-go", "opencode"):
                        # OpenCode Zen docs require third-party API clients to
                        # identify with a custom user agent (not a generic SDK
                        # name) and send a stable x-opencode-session per
                        # conversation. Derived from the workspace so it is
                        # stable across handler instances.
                        client_kwargs["default_headers"] = {
                            "User-Agent": "atom-agent/1.0",
                            "x-opencode-session": f"atom-{self.workspace_id or 'default'}",
                        }
                    self.clients[provider_id] = OpenAI(**client_kwargs)
                    if AsyncOpenAI:
                        self.async_clients[provider_id] = AsyncOpenAI(**client_kwargs)
                    logger.info(f"Initialized {provider_id} client using {credential_source.upper()} credential")
                except Exception as e:
                    logger.error(f"Failed to initialize {provider_id} client: {e}")
            else:
                logger.debug(f"No credential available for {provider_id}, skipping initialization")

        # Load user-registered local model providers (Ollama, LM Studio, vLLM,
        # etc.) from the DB and create OpenAI-compatible clients for each.
        # Their models become eligible for BPC ranking alongside cloud models.
        # REGISTERED-LOCAL ROUTE IDENTITY (J2 work order): every
        # registration keeps its full association on this handler —
        #   authorized workspace → registered provider key (the client
        #   that holds the endpoint) → endpoint model → capabilities —
        # so routing can attribute a model to the client that actually
        # serves it, with THIS workspace's declared capabilities.
        self._local_routes: Dict[str, Dict[str, Any]] = {}
        # AUDIO ROUTE IDENTITY (provider id, exact model): a model NAME is not
        # a durable route identity. Two registrations in one workspace may
        # serve the same model over different endpoints at different prices,
        # so chat keeps its historical model-keyed map (unchanged) while
        # explicit audio selection reads this full-pair index. Each entry
        # carries the client and rate created for THAT registration.
        self._local_audio_routes: Dict[Tuple[str, str], Dict[str, Any]] = {}
        # True once a successful registration read has built the pair index.
        # An authoritative index that lacks a pair means "not registered" —
        # it must not be bypassed through the model-keyed chat map.
        self._local_audio_routes_loaded: bool = False
        self._load_local_providers()

        # Discover which identifiers each configured provider actually serves.
        # A catalog entry proves a model EXISTS and what it costs; it does not
        # prove THIS endpoint serves it (the incident: every ranked rung named
        # an identifier the configured providers reject). Discovery is
        # best-effort and never blocks construction — a provider whose
        # catalogue cannot be read stays "unknown", which is not the same as
        # "serves everything".
        try:
            if "pytest" not in sys.modules:
                self._refresh_provider_catalog()
        except Exception as _disc_err:  # noqa: BLE001 — never block init
            logger.debug(f"provider model discovery skipped: {_disc_err}")

        self._seed_provider_auth_state(self.clients)

    def _seed_provider_auth_state(self, providers: Dict[str, Any]) -> None:
        """Seed the provider cooldown from persisted auth probes.

        AUTH-PROBE SEEDING (2026-09-21): the catalog persists whether each
        provider's last real completion AUTHENTICATED (auth_ok) — a fact
        nothing consumed. Seed the provider cooldown from it so a restart
        does not re-pay a dead workspace's round trip (the 2026-09-20/21
        opencode-go CreditsError loop). Freshness-bounded: a probe older
        than 1h is ignored — credentials change, and the first natural call
        re-probes and re-records either way. Successes clear the persisted
        fact (recorded in the cascade's success path).
        """
        try:
            from core.llm.model_route_registry import get_provider_model_catalog

            observations = getattr(
                get_provider_model_catalog(), "_observations", {}) or {}
            now = time.time()
            for provider_id, obs in observations.items():
                if obs.auth_ok is not False:
                    continue
                checked = getattr(obs, "auth_checked_at", None)
                if checked is None:
                    continue
                try:
                    # auth_checked_at is an epoch float; accept ISO strings
                    # defensively in case the format ever changes.
                    checked_val = float(checked)
                except (TypeError, ValueError):
                    try:
                        from datetime import datetime as _dt, timezone as _tz
                        checked_val = _dt.fromisoformat(
                            str(checked).replace("Z", "+00:00")).timestamp()
                    except Exception:  # noqa: BLE001 — unparseable: ignore
                        continue
                age = now - checked_val
                if 0 <= age <= 3600 and provider_id in providers:
                    with _PROVIDER_COOLDOWN_LOCK:
                        _PROVIDER_COOLDOWN_UNTIL[provider_id] = now + (
                            _PROVIDER_COOLDOWN_SECONDS)
                        _PROVIDER_COOLDOWN_REASON[provider_id] = (
                            "invalid_credential", "persisted auth probe")
                    logger.info(
                        "provider %s starts on cooldown: persisted auth "
                        "probe failed %.0f min ago (credential/billing "
                        "state; clears on first success or expiry)",
                        provider_id, age / 60)
        except Exception as _seed_err:  # noqa: BLE001 — never block init
            logger.debug(f"auth-probe seeding skipped: {_seed_err}")

    def _refresh_provider_catalog(
        self, providers: Optional[List[str]] = None, force: bool = False,
    ) -> Dict[str, Any]:
        """Populate the provider model catalog from each provider's own endpoint.

        Returns a per-provider record of what was discovered or why it was not.
        Never raises: a failed discovery KEEPS the previously verified set
        (marked stale) rather than downgrading the provider to "anything goes".
        """
        from core.llm.model_route_registry import get_provider_model_catalog

        catalog = get_provider_model_catalog()
        targets = providers or sorted(self.clients.keys())
        outcome: Dict[str, Any] = {}
        for provider_id in targets:
            if provider_id in {"ollama", "vllm", "lmstudio"} or provider_id.startswith("local_"):
                # Local runtimes advertise their pulled models through their own
                # runtime probe; the caller supplies that set at decision time.
                outcome[provider_id] = {"skipped": "local runtime"}
                continue
            if not force and catalog.freshness(provider_id) == "fresh":
                outcome[provider_id] = {"skipped": "catalogue is fresh"}
                continue
            client = self.clients.get(provider_id)
            if client is None:
                outcome[provider_id] = {"skipped": "no client configured"}
                continue
            now = time.time()
            if not force:
                with _DISCOVERY_REFRESH_LOCK:
                    last_attempt = _DISCOVERY_REFRESH_ATTEMPTED_AT.get(
                        provider_id, 0.0)
                    if now - last_attempt < _DISCOVERY_REFRESH_WINDOW_SECONDS:
                        outcome[provider_id] = {
                            "skipped": "discovery backoff",
                            "retry_after": max(
                                0.0, _DISCOVERY_REFRESH_WINDOW_SECONDS -
                                (now - last_attempt)),
                        }
                        continue
                    _DISCOVERY_REFRESH_ATTEMPTED_AT[provider_id] = now
            try:
                from core.llm.model_route_registry import discover_provider_models

                model_ids, error = discover_provider_models(client, provider_id)
            except Exception as exc:  # noqa: BLE001
                model_ids, error = None, exc
            if model_ids:
                catalog.record_discovery(provider_id, model_ids)
                outcome[provider_id] = {"discovered": len(model_ids)}
                logger.info(
                    "provider catalogue: %s serves %d identifier(s) (sample: %s)",
                    provider_id, len(model_ids), ", ".join(model_ids[:4]))
            else:
                catalog.record_discovery_failure(provider_id, error)
                outcome[provider_id] = {"error": str(error)[:200]}
                logger.warning(
                    "provider catalogue for %s could not be discovered (%s); "
                    "keeping the last verified set — support is NOT assumed",
                    provider_id, str(error)[:160])
        return outcome

    def _stamp_local_routes_into_pricing_cache(self, fetcher) -> None:
        """REGISTRATION-SCOPED ROUTE AVAILABILITY (Agent 3 finding 2 on
        d6fbcd846): the public pricing cache is REPLACED wholesale by the
        pricing refresh (``refresh_pricing`` rebinds ``pricing_cache``
        from its sources), which dropped a just-stamped registration
        entry before the FIRST ranking — 8/8 cold processes dispatched
        "No eligible LLM providers" while the route sat in
        ``_local_routes``. The owning handler re-stamps its OWN routes
        here, so their availability is independent of public cache
        replacement. Idempotent, bounded by the workspace's own
        registrations; routing still attributes and gates through
        ``_local_routes``, never through a foreign cache entry.
        """
        for model_id, route in (self._local_routes or {}).items():
            # AUDIO-ONLY routes are never chat catalog entries. The loader
            # keeps them out of the chat map, so this is a defensive guard for
            # synthetic/hand-built routes as well.
            if route.get("supports_chat") is False:
                continue
            fetcher.pricing_cache[model_id] = {
                "model_id": model_id,
                "litellm_provider": route.get("provider_type") or "",
                "input_cost": 0.0,
                "output_cost": 0.0,
                "max_input_tokens": route.get("context_window") or 8192,
                "supports_tools": bool(route.get("supports_tools")),
                "supports_structured": bool(
                    route.get("supports_structured", True)),
                "supports_vision": bool(route.get("supports_vision")),
                "supports_reasoning": bool(route.get("supports_reasoning")),
                "quality_score": route.get("quality_score"),
                "provider_key": route["provider_key"],
                "workspace_id": route["workspace_id"],
                "runtime_declared": bool(route.get("runtime_declared")),
            }

    def _policy_is_local_only(self) -> bool:
        """True when the owner's provider policy permits only local routes.

        A selected policy that names only local providers is authority for the
        same runtime admission as ATOM_LOCAL_ONLY. It is not an authority
        expansion: every cloud provider remains outside the allowed set.
        """
        policy = getattr(self, "provider_policy", None)
        if policy is None or policy.mode != "selected":
            return False
        allowed = set(policy.allowed_providers or ())
        if not allowed:
            return False
        return all(
            not _provider_is_cloud(provider, self._local_routes)
            for provider in allowed)

    def _probe_runtime_context_window(self, model: str) -> int:
        """Read the served model's positive integer context_length from /api/ps."""
        base = (os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434/v1").strip()
        base = base.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3].rstrip("/")
        cache = getattr(self, "_runtime_context_cache", None)
        if not isinstance(cache, dict):
            cache = self._runtime_context_cache = {}
        key = (base, model.strip().lower())
        now = time.monotonic()
        cached = cache.get(key)
        if cached and now - cached[0] < 10.0:
            return cached[1]
        context_window = 8192
        found = False
        wanted = model.strip().lower()
        try:
            import httpx
            response = httpx.get(f"{base}/api/ps", timeout=0.5)
            response.raise_for_status()
            payload = response.json()
            models = payload.get("models") if isinstance(payload, dict) else None
            if isinstance(models, list):
                for entry in models:
                    if not isinstance(entry, dict):
                        continue
                    if not any(
                        isinstance(entry.get(field), str)
                        and entry.get(field).strip().lower() == wanted
                        for field in ("model", "name")
                    ):
                        continue
                    value = entry.get("context_length")
                    if type(value) is int and value > 0:
                        context_window = value
                        found = True
                        break
        except Exception:
            context_window = 8192
        if found:
            cache[key] = (now, context_window)
        return context_window

    def _admit_runtime_local_route(
        self, profile_name: Optional[str] = None
    ) -> Optional[str]:
        """Materialize the healthy auto-local runtime as a declared local route.

        F5 (Phase D, 2026-10-17): under the documented local path
        (``ATOM_LOCAL_ONLY=true``) cloud providers are excluded before ranking
        BY DESIGN, but the auto-initialized ollama runtime never entered the
        BPC candidate pool — the public pricing cache has no entry
        attributable to it — so the reply/planning leg ranked ZERO candidates
        and ``generate_response`` returned "No eligible LLM providers found
        for your current plan." while the SAME turn's explicit stream leg
        served from ollama.

        The repair reuses the existing registered-local-route mechanism
        instead of inventing a second admission path: the healthy runtime
        becomes an implicit route on THIS handler (its own association, like
        a registration row), so the SAME stamping/attribution/capability/
        reconcile gates apply.

        Evidence rules (nothing is assumed):

        * probe DOWN (or the declared model not pulled) → no route;
        * the model is the operator's declared ``OLLAMA_MODEL`` (falling back
          to the product default in ``COST_EFFICIENT_MODELS``);
        * the declared quality (``OLLAMA_QUALITY_SCORE``, 0-1) is what the
          quality floor judges — the same contract as a registration's
          ``quality_score``; the default 0.9 is the declaration the J4/J5 r18
          line used for this exact model (llama3.1:8b) through the product
          registration path;
        * an EXPLICIT registration for the same model name keeps precedence.

        Scoped to LOCAL-ONLY mode: mixed-mode ranking is unchanged.
        """
        if not (self._local_only_active() or self._policy_is_local_only()):
            return None
        # Narrow evidence-based planning default from task replay. Only the
        # exact full runtime tag with verified live context is eligible.
        profile_runtime_defaults = {
            "employee_adaptive_planning_compact": (
                "qwen2.5-coder:14b",
                32768,
            ),
        }
        for provider_id in ("ollama",):
            if provider_id not in self.clients:
                continue
            # Declared-model candidates, in precedence order: the operator's
            # OLLAMA_MODEL, the narrow profile planning default when eligible,
            # the product's cost-efficient default, then the documented
            # settings default for the auto-initialized runtime
            # (settings_catalog / byok_endpoints: "llama3:8b"). The FIRST
            # candidate the runtime probe confirms it actually serves wins —
            # a documented default must work with the documented
            # configuration (OLLAMA_MODEL unset), and nothing is admitted
            # that the probe does not confirm.
            declared_candidates = []
            env_model = os.getenv("OLLAMA_MODEL", "").strip()
            if env_model:
                declared_candidates.append(env_model)
            served = self._served_local_models_for(provider_id)
            if not served:
                continue
            served_norm = {str(s).strip().lower() for s in served}

            def _served_by_runtime(name: str) -> bool:
                if not name:
                    return False
                # Require an exact normalized match; never strip tags.
                return name.strip().lower() in served_norm

            profile_default = profile_runtime_defaults.get(profile_name or "")
            if profile_default is not None and not env_model:
                preferred_tag, minimum_context = profile_default
                explicit_preferred = any(
                    not (
                        isinstance(entry, dict)
                        and entry.get("runtime_declared") is True
                    )
                    for entry in (self._local_routes or {}).values()
                )
                preference_pair = self._preference_pair()
                env_context_ok = True
                pinned_context = os.getenv("OLLAMA_CONTEXT_WINDOW")
                if pinned_context is not None:
                    try:
                        env_context_ok = int(pinned_context) >= minimum_context
                    except (TypeError, ValueError):
                        env_context_ok = False
                if (
                    preferred_tag in served_norm
                    and not explicit_preferred
                    and not preference_pair
                    and env_context_ok
                    and self._probe_runtime_context_window(preferred_tag)
                    >= minimum_context
                ):
                    declared_candidates.append(preferred_tag)
            declared_candidates.append(
                (COST_EFFICIENT_MODELS.get(provider_id) or {}).get(
                    QueryComplexity.SIMPLE) or "")
            declared_candidates.append("llama3:8b")

            model = next(
                (m.strip() for m in declared_candidates
                 if _served_by_runtime(m.strip())),
                "",
            )
            if not model:
                continue
            existing_route = (self._local_routes or {}).get(model)
            if existing_route is not None and not (
                isinstance(existing_route, dict)
                and existing_route.get("runtime_declared") is True
            ):
                # A workspace registration for this model is authoritative.
                continue
            try:
                quality = float(os.getenv("OLLAMA_QUALITY_SCORE", "0.9"))
            except (TypeError, ValueError):
                quality = 0.9
            quality = max(0.0, min(1.0, quality))
            env_context = os.getenv("OLLAMA_CONTEXT_WINDOW")
            if env_context is None:
                context_window = self._probe_runtime_context_window(model)
            else:
                try:
                    context_window = int(env_context)
                except (TypeError, ValueError):
                    context_window = 8192
            self._local_routes[model] = {
                "provider_key": provider_id,
                "workspace_id": self.workspace_id,
                "provider_id": provider_id,
                "provider_type": provider_id,
                # The runtime is the authority for its own models — the same
                # convention is_model_approved documents for pulled names.
                "supports_tools": True,
                "supports_structured": True,
                "supports_vision": False,
                "supports_reasoning": False,
                "supports_chat": True,
                "quality_score": quality,
                "context_window": max(1, context_window),
                "runtime_declared": True,
            }
            logger.info(
                "LOCAL-ONLY: admitted healthy local runtime route %s/%s "
                "(probe UP; declared quality %.2f; served: %s)",
                provider_id, model, quality,
                ", ".join(sorted(served_norm)[:6]))
            return model

    def _load_local_providers(self) -> None:
        """Load registered local model providers from the DB into self.clients.

        Each provider gets a client keyed by ``local_{id}``. Their models are
        injected into the pricing cache so BPC ranking and capability detection
        work without special-casing. Best-effort: a DB failure or no providers
        registered is a clean no-op.
        """
        try:
            from core.database import get_db_session
            from core.models import LocalModelProvider, LocalModelCapabilities

            with get_db_session() as db:
                ws_id = self.workspace_id or "default"
                providers = db.query(LocalModelProvider).filter(
                    LocalModelProvider.workspace_id == ws_id,
                    LocalModelProvider.is_active == True,  # noqa: E712
                ).all()

                # A successful registration read is authoritative for audio:
                # rebuild the full-pair index so a removed registration can
                # never keep dispatching audio through a stale chat entry or a
                # previously loaded pair. (Chat's model-keyed map keeps its
                # historical best-effort accumulation.) A DB failure raises
                # before this point, leaving the last verified index intact.
                self._local_audio_routes = {}
                self._local_audio_routes_loaded = True

                if not providers:
                    return

                fetcher = get_pricing_fetcher()

                for provider in providers:
                    provider_key = f"local_{provider.id[:8]}"
                    api_key = provider.api_key or "local"
                    base_url = provider.base_url.rstrip("/")
                    provider_tenant = str(
                        getattr(provider, "tenant_id", None) or "").strip()
                    provider_workspace = str(
                        getattr(provider, "workspace_id", None) or "").strip()

                    try:
                        local_client = OpenAI(
                            api_key=api_key, base_url=base_url,
                            max_retries=_SDK_MAX_RETRIES)
                        self.clients[provider_key] = local_client
                        local_async_client = AsyncOpenAI(
                            api_key=api_key, base_url=base_url,
                            max_retries=_SDK_MAX_RETRIES)
                        self.async_clients[provider_key] = local_async_client
                        logger.info(f"Loaded local provider '{provider.name}' ({provider.provider_type}) at {base_url}")
                    except Exception as e:
                        logger.warning(f"Could not create client for local provider '{provider.name}': {e}")
                        continue

                    # Inject the provider's models into the pricing cache.
                    caps = db.query(LocalModelCapabilities).filter(
                        LocalModelCapabilities.provider_id == provider.id
                    ).all()

                    if caps:
                        for cap in caps:
                            # SCOPED ROUTE RECORD (J2): the handler's own
                            # association for this model — the client that
                            # holds the endpoint and the capabilities the
                            # owning workspace declared. Ranking and
                            # capability gates read THIS, never the shared
                            # cache entry, so two workspaces registering
                            # the same model name keep their own
                            # endpoint and capability association.
                            route = {
                                "provider_key": provider_key,
                                "workspace_id": ws_id,
                                "provider_id": provider.id,
                                "provider_type": provider.provider_type,
                                "supports_tools": bool(cap.supports_tools),
                                "supports_vision": bool(cap.supports_vision),
                                "supports_reasoning": bool(cap.supports_reasoning),
                                # AUDIO DECLARATION (local transcription): the
                                # owning workspace declares whether this exact
                                # model accepts audio and, if so, its own
                                # per-second rate. Both stay on the SCOPED
                                # route record — never inferred from the
                                # shared global price catalog.
                                "supports_transcription": bool(
                                    cap.supports_transcription),
                                "audio_input_cost_per_second_usd": (
                                    cap.audio_input_cost_per_second_usd),
                                # CHAT DECLARATION: true by default, so
                                # legacy rows and legacy submissions keep
                                # their historical chat eligibility. False
                                # means this exact model is AUDIO-ONLY: it
                                # must never enter the chat route map or
                                # chat pricing catalog.
                                "supports_chat": (
                                    True if getattr(
                                        cap, "supports_chat", True) is None
                                    else bool(getattr(
                                        cap, "supports_chat", True))),
                                "quality_score": cap.quality_score,
                                "context_window": cap.context_window or 8192,
                            }
                            # Chat routing keeps its historical model-keyed
                            # map (last registration wins on a name clash),
                            # but an audio-only registration never occupies
                            # a chat slot. If THIS registration previously
                            # declared chat, its stale entry is removed.
                            if route["supports_chat"]:
                                self._local_routes[cap.model_id] = route
                            else:
                                stale = (self._local_routes or {}).get(
                                    cap.model_id)
                                if (
                                    isinstance(stale, dict)
                                    and str(stale.get("provider_id") or "")
                                    == str(provider.id or "")
                                ):
                                    del self._local_routes[cap.model_id]
                            # AUDIO ROUTES ARE PAIR-KEYED: the same model
                            # name on two registrations must stay two
                            # independently selectable routes. The entry
                            # carries THE registration's own client objects,
                            # never a lookup through a display key that two
                            # truncated provider ids can share. Audio-only
                            # routes exist ONLY in this index.
                            audio_route = dict(route)
                            audio_route.update({
                                "client": local_client,
                                "async_client": local_async_client,
                                "tenant_id": provider_tenant,
                                "provider_workspace_id": provider_workspace,
                            })
                            self._local_audio_routes[
                                (str(provider.id or "").strip(),
                                 cap.model_id)] = audio_route
                            # Public pricing metadata stays shared for catalog
                            # display only. It deliberately carries no audio
                            # declaration: a registered local route's own
                            # record remains the only authority for local
                            # transcription capability and rate. Audio-only
                            # models are NOT published here at all; if this
                            # registration previously published chat
                            # metadata, remove exactly its own entry.
                            if route["supports_chat"]:
                                fetcher.pricing_cache[cap.model_id] = {
                                    "model_id": cap.model_id,
                                    "litellm_provider": provider.provider_type,
                                    "input_cost": 0.0,
                                    "output_cost": 0.0,
                                    "max_input_tokens": cap.context_window or 8192,
                                    "supports_tools": cap.supports_tools,
                                    "supports_vision": cap.supports_vision,
                                    "supports_reasoning": cap.supports_reasoning,
                                    "quality_score": cap.quality_score,
                                    "provider_key": provider_key,
                                    "workspace_id": ws_id,
                                }
                            else:
                                stale_entry = fetcher.pricing_cache.get(
                                    cap.model_id)
                                if (
                                    isinstance(stale_entry, dict)
                                    and str(stale_entry.get("provider_key") or "")
                                    == provider_key
                                    and str(stale_entry.get("workspace_id") or "")
                                    == str(ws_id)
                                ):
                                    del fetcher.pricing_cache[cap.model_id]
                    else:
                        # No capabilities configured — register a generic entry
                        # so the model at least appears in BPC with defaults.
                        fetcher.pricing_cache[f"{provider.provider_type}_default"] = {
                            "model_id": f"{provider.provider_type}_default",
                            "litellm_provider": provider.provider_type,
                            "input_cost": 0.0,
                            "output_cost": 0.0,
                            "max_input_tokens": 8192,
                            "supports_tools": True,
                            "supports_vision": False,
                            "supports_reasoning": False,
                            "quality_score": 0.5,
                            "provider_key": provider_key,
                            "workspace_id": ws_id,
                        }
        except Exception as e:
            logger.debug(f"Could not load local providers (non-fatal): {e}")

    def _track_rate_usage(self, provider_id: str, input_tokens: int = 0,
                          output_tokens: int = 0, model_id: Optional[str] = None) -> None:
        """Feed token usage into the custom rate tracker (best-effort, no-op).

        Only providers with custom RPM/TPM limits registered in
        ``core.llm.provider_rate_limits`` (e.g. opencode-go) are tracked; the
        tracker is otherwise a clean no-op so routing behavior is unchanged.

        ``model_id`` enables per-model accounting: weighted provider-level
        TPM consumption + independent per-model RPM/TPM limits + persisted
        monthly usage for subscription-quota routing.
        """
        try:
            self.rate_tracker.record_usage(provider_id, input_tokens, output_tokens,
                                           model_id=model_id)
        except Exception:
            logger.debug("Rate usage tracking failed (non-fatal)", exc_info=True)

    def _is_unmetered_loopback_ollama(self, provider_id: str, model: str) -> bool:
        """Use the owning handler's discovered route as local price authority."""
        if provider_id != "ollama":
            return False
        route = (getattr(self, "_local_routes", None) or {}).get(model) or {}
        if (route.get("runtime_declared") is not True
                or route.get("provider_key") != provider_id
                or route.get("workspace_id") != getattr(self, "workspace_id", None)):
            return False
        client = (getattr(self, "clients", None) or {}).get(provider_id)
        async_client = (getattr(self, "async_clients", None) or {}).get(provider_id)
        clients = [item for item in (client, async_client) if item is not None]
        return bool(clients) and all(
            getattr(getattr(item, "base_url", None), "host", None)
            in ("127.0.0.1", "::1", "localhost")
            for item in clients
        )

    def _estimate_reservation_bound(
        self,
        provider_id: str,
        model: str,
        input_texts,
        max_output_tokens: Optional[int],
        schema_text: Optional[str] = None,
        extra_text: Optional[str] = None,
        output_token_quantity: Optional[int] = None,
    ) -> Optional[float]:
        """Conservative configured USD bound for ONE paid physical attempt.

        Supported text uses the tokenizer-agnostic UTF-8 byte upper bound: no
        provider/brand mapping in this repo proves a served model's tokenizer,
        and every supported byte/char-aligned text tokenizer emits at most one
        token per input byte. ``input_texts`` should carry the ACTUAL
        serialized payload (messages/roles/tool schemas); callers pass
        ``_serialized_payload_for_bound``. ``schema_text`` and ``extra_text``
        add tool schema / request-body fragments. A missing or invalid price
        returns None so hard-stop refuses rather than silently under-reserving
        or admitting a fabricated zero.
        """
        if self._is_unmetered_loopback_ollama(provider_id, model):
            return 0.0
        try:
            if isinstance(input_texts, str):
                input_texts = [input_texts]
            input_tokens_upper = 0
            input_texts = list(input_texts or [])
            for text in input_texts:
                input_tokens_upper += _payload_token_upper(
                    provider_id, model, text)
            input_tokens_upper += int(os.getenv(
                "ATOM_LLM_RESERVATION_OVERHEAD_TOKENS", "256"))
            input_tokens_upper += 8 * max(1, len(input_texts))
            if schema_text:
                input_tokens_upper += _payload_token_upper(
                    provider_id, model, schema_text)
            if extra_text:
                input_tokens_upper += _payload_token_upper(
                    provider_id, model, extra_text)
            input_tokens_upper = max(1, input_tokens_upper)

            if output_token_quantity is not None:
                # Zero is a real quantity (embedding/input-only charge): the
                # absence of an output rate is unused basis, not an invented
                # output price. Positive quantities still need an output rate.
                output_tokens = max(0, int(output_token_quantity))
            else:
                output_tokens = max(
                    1, int(max_output_tokens
                           or _DEFAULT_COMPLETION_MAX_TOKENS))
            fetcher = get_pricing_fetcher()
            if _stale_dynamic_price_is_withheld(fetcher, model):
                # Expired fetched evidence keeps its catalog row for display/
                # settlement, but cannot authorize a NEW reservation. Do not
                # fall through to the static catalog and hide the stale row.
                return None
            cost = fetcher.estimate_cost(
                model, input_tokens_upper, output_tokens)
            if cost is None:
                if _dynamic_price_row_present(fetcher, model):
                    # The catalog HAS an explicit row but its material is
                    # partial/invalid. Static fallback would hide that
                    # malformed price, and the curated free fact must not
                    # apply either: only a TRULY absent price may fall
                    # through to those authorities.
                    return None
                cost = get_llm_cost(
                    model, input_tokens_upper, output_tokens)
            if cost is None:
                # Absence is still unknown EXCEPT for an already-selected,
                # provider-qualified curated free route: there the verified
                # free catalog is an explicit free FACT for THIS route, not an
                # inference from the missing price. An explicit price above
                # (including one that conflicts with the free entry) wins;
                # invalid pricing never reaches this branch. The static
                # catalog is the repo's existing price authority, refreshed by
                # the documented procedure in core.llm.opencode_catalog.
                if _catalog_trusted_free_route(provider_id, model):
                    return 0.0
                return None
            if isinstance(cost, bool):
                return None
            try:
                cost_value = float(cost)
            except (TypeError, ValueError):
                return None
            # Invalid configured pricing is unknown, not free and not an
            # infinite admitted bound. Only a finite, non-negative price can
            # become a reservation; authoritative 0.0 remains known free.
            if not math.isfinite(cost_value) or cost_value < 0:
                return None
            try:
                margin_value = float(
                    os.getenv("ATOM_LLM_RESERVATION_MARGIN", "1.25"))
            except (TypeError, ValueError):
                margin_value = 1.25
            if not math.isfinite(margin_value) or margin_value < 1.0:
                margin_value = 1.25
            bound = cost_value * margin_value
            if not math.isfinite(bound) or bound < 0:
                return None
            return bound
        except Exception:
            return None

    def _admit_physical_attempt(
        self,
        *,
        request_id: str,
        attempt_id: str,
        provider_id: str,
        model: str,
        messages: Any,
        max_output_tokens: Optional[int],
        agent_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        chain_id: Optional[str] = None,
        extra_kwargs: Optional[Dict[str, Any]] = None,
        schema_text: Optional[str] = None,
        output_token_quantity: Optional[int] = None,
    ) -> Optional[float]:
        """Reserve/authorize ONE physical paid transport attempt before dispatch.

        The bound is computed from the ACTUAL payload the transport will send
        (serialized messages/roles, request body, schema) and the request's
        real output cap. Under configured hard_stop a missing/unknown price,
        invalid price or unavailable ledger raises before any provider call.
        Accounting refusal is deliberately NOT a provider failure: callers
        must stop the request rather than fall back to another route.
        """
        payload = _serialized_payload_for_bound(messages, extra_kwargs)
        bound = self._estimate_reservation_bound(
            provider_id, model, [payload],
            max_output_tokens,
            schema_text=schema_text,
            output_token_quantity=output_token_quantity,
        )
        if _has_inline_image(messages):
            if bound == 0.0:
                # Authoritative numeric-zero configured price (the price
                # contract, not a brand guess): image token count cannot
                # change a $0 cost, so this genuinely free route stays free.
                logger.info(
                    "[reservation] multimodal request for %s/%s has "
                    "authoritative zero price; known free route retained",
                    provider_id, model)
            else:
                # No proven bound exists for arbitrary image/resolution/
                # provider combinations. Explicit unknown (not a fabricated
                # allowance): hard_stop refuses before dispatch; observe/
                # no-limit modes run with unknown liability retained.
                logger.warning(
                    "[reservation] multimodal request for %s/%s has no proven "
                    "image token bound; admitting as explicit unknown",
                    provider_id, model)
                bound = None
        try:
            from core.spend_aggregation_service import begin_llm_usage

            begin_llm_usage(
                provider_id=provider_id,
                model_name=model,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=getattr(self, "tenant_id", None),
                execution_id=execution_id,
                chain_id=chain_id,
                request_id=request_id,
                attempt_id=attempt_id,
                reserved_cost_usd=bound,
                enforce_budget=True,
            )
        except Exception as intent_err:
            if _is_budget_exceeded_refusal(intent_err):
                raise _AccountingBlockedError(
                    _BUDGET_EXCEEDED_FEEDBACK
                ) from intent_err
            raise _AccountingBlockedError(
                f"physical attempt admission refused for "
                f"{provider_id}/{model} ({type(intent_err).__name__})"
            ) from intent_err
        return bound

    def _abandon_physical_attempt(
        self,
        *,
        request_id: str,
        attempt_id: str,
        provider_id: str,
        model: str,
        agent_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        chain_id: Optional[str] = None,
    ) -> None:
        """Close an admitted attempt that expired BEFORE provider transport.

        This is NOT a provider response and must never be billed as one: no
        request left the process. The zero-token/zero-cost settlement closes
        the reservation under the attempt's own identity so a pre-dispatch
        caller-deadline expiry cannot be mistaken for paid work.
        """
        try:
            from core.spend_aggregation_service import record_llm_usage

            record_llm_usage(
                provider_id=provider_id,
                model_name=model,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=getattr(self, "tenant_id", None),
                execution_id=execution_id,
                chain_id=chain_id,
                request_id=request_id,
                attempt_id=attempt_id,
            )
        except Exception as settle_err:  # noqa: BLE001 — best-effort close
            logger.error(
                "LLM pre-dispatch settlement failed (%s)",
                type(settle_err).__name__)

    def _pre_dispatch_abandon_once(
        self,
        *,
        request_id: str,
        attempt_id: str,
        provider_id: str,
        model: str,
        agent_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        chain_id: Optional[str] = None,
    ):
        """Return the ONE-SHOT zero settlement for an undispatched attempt.

        The worker's completion callback and the awaiting coroutine can both
        observe the same pre-transport expiry (and an already-cancelled
        awaiter never observes the worker's typed expiry at all). The closure
        carries the attempt's ORIGINAL scoped identities and a lock so the
        durable intent is closed exactly once, never twice and never with a
        later attempt's identity.
        """
        state = {"settled": False}
        lock = threading.Lock()

        def _settle() -> None:
            with lock:
                if state["settled"]:
                    return
                state["settled"] = True
            self._abandon_physical_attempt(
                request_id=request_id,
                attempt_id=attempt_id,
                provider_id=provider_id,
                model=model,
                agent_id=agent_id,
                execution_id=execution_id,
                chain_id=chain_id,
            )

        return _settle

    def _settle_physical_response(
        self,
        *,
        provider_id: str,
        model: str,
        response: Any,
        request_id: str,
        attempt_id: str,
        agent_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        chain_id: Optional[str] = None,
        unknown: bool = False,
        known_free: bool = False,
    ) -> Optional[float]:
        """Settle ONE physical response under its exact attempt identity.

        Uses the response's authoritative usage when present; missing usage
        becomes explicit unknown liability (never a fabricated free). Does
        not duplicate the caller's in-memory tracker/feedback writes.
        ``known_free`` is the SAME attempt's authoritative numeric-zero
        admission bound (verified free route or explicit $0 price): it keeps
        that known-free contract at settlement instead of downgrading it to
        unknown. A valid positive settlement cost still wins (the conflicting
        price is authoritative for this attempt), and an explicit price found
        here still wins for a paid bound.
        """
        usage = _response_usage(response)
        if usage is None:
            prompt_tokens = completion_tokens = 0
            cost: Optional[float] = None
        else:
            prompt_tokens = _usage_value(usage, "prompt_tokens", "input_tokens")
            completion_tokens = _usage_value(
                usage, "completion_tokens", "output_tokens")
            cost = None
            try:
                fetcher = get_pricing_fetcher()
                cost = fetcher.estimate_cost(
                    model, prompt_tokens, completion_tokens)
                if cost is None:
                    cost = get_llm_cost(model, prompt_tokens, completion_tokens)
            except Exception:
                cost = None
            cost = _valid_cost(cost)
        if known_free:
            # Authoritative $0 admission bound for THIS attempt. Settlement
            # preserves the same known-free contract only when no positive
            # settlement exists; it must not become unknown liability just
            # because the pricing catalog omits the free ID. A conflicting
            # valid positive cost is real spend for this attempt and wins.
            if cost is None or self._is_unmetered_loopback_ollama(provider_id, model):
                cost = 0.0
        elif unknown:
            # No proven bound/price existed for this attempt shape (e.g.
            # multimodal image tokens). The settlement is explicit unknown
            # liability, never a guess derived from a partial estimate.
            cost = None
        try:
            from core.spend_aggregation_service import record_llm_usage

            record_llm_usage(
                provider_id=provider_id,
                model_name=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=getattr(self, "tenant_id", None),
                execution_id=execution_id,
                chain_id=chain_id,
                request_id=request_id,
                attempt_id=attempt_id,
            )
        except Exception as settle_err:
            logger.error(
                "LLM durable usage settlement failed (%s)",
                type(settle_err).__name__)
        return cost

    def _settle_stream_attempt(
        self,
        *,
        provider_id: str,
        model: str,
        request_id: str,
        attempt_id: str,
        reserved_bound: Optional[float],
        agent_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        usage: Any = None,
    ) -> None:
        """Settle a successful stream attempt: actual when usage is supplied.

        Some providers emit a terminal usage chunk even though this path does
        not request one. When that report is COMPLETE, its token counts are
        authoritative for THIS attempt and are recorded (cost actual when the
        configured price is usable, otherwise unknown with the token truth).
        Absent or partial usage keeps the conservative reservation as explicit
        unknown liability; it is never silently released. The one trusted free
        case remains an authoritative numeric-zero bound.
        """
        prompt_tokens = 0
        completion_tokens = 0
        cost: Optional[float] = None
        pair = _usage_complete_pair(usage)
        if pair is not None and sum(pair) > 0:
            prompt_tokens, completion_tokens = pair
            try:
                fetcher = get_pricing_fetcher()
                cost = fetcher.estimate_cost(
                    model, prompt_tokens, completion_tokens)
                if cost is None:
                    cost = get_llm_cost(
                        model, prompt_tokens, completion_tokens)
            except Exception:
                cost = None
            cost = _valid_cost(cost)
        if reserved_bound == 0.0:
            # Authoritative numeric-zero configured price.
            cost = 0.0
        try:
            from core.spend_aggregation_service import record_llm_usage

            record_llm_usage(
                provider_id=provider_id,
                model_name=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=getattr(self, "tenant_id", None),
                execution_id=execution_id,
                request_id=request_id,
                attempt_id=attempt_id,
            )
        except Exception as settle_err:
            logger.error(
                "LLM stream settlement failed (%s)",
                type(settle_err).__name__)

    def _record_provider_usage(
        self,
        provider_id: str,
        model: str,
        response: Any,
        *,
        agent_id: Optional[str] = None,
        chain_id: Optional[str] = None,
        complexity: Any = None,
        is_managed_service: bool = True,
        include_savings: bool = False,
        request_id: Optional[str] = None,
        attempt_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
        known_free: bool = False,
        durable_unknown: bool = False,
    ) -> tuple[int, int, Optional[float]]:
        usage = _response_usage(response)
        if usage is None:
            # The response carried no usage. Do not silently drop the
            # attempt: record an explicit unpriced liability (never 0)
            # unless a trusted caller supplied a known-free contract, in
            # which case authoritative 0 is correct even without usage.
            try:
                from core.spend_aggregation_service import record_llm_usage

                record_llm_usage(
                    provider_id=provider_id,
                    model_name=model,
                    prompt_tokens=0,
                    completion_tokens=0,
                    cost_usd=0.0 if known_free else None,
                    agent_id=agent_id,
                    workspace_id=getattr(self, "workspace_id", None),
                    tenant_id=(tenant_id or getattr(self, "tenant_id", None)),
                    execution_id=execution_id,
                    chain_id=chain_id,
                    request_id=request_id,
                    attempt_id=attempt_id,
                )
            except Exception as settle_err:
                logger.error(
                    "LLM unknown-usage settlement failed (%s)",
                    type(settle_err).__name__)
            return 0, 0, (0.0 if known_free else None)
        input_tokens = _usage_value(usage, "prompt_tokens", "input_tokens")
        output_tokens = _usage_value(
            usage, "completion_tokens", "output_tokens")
        cost: Optional[float] = None
        savings_usd = 0.0
        try:
            fetcher = get_pricing_fetcher()
            cost = fetcher.estimate_cost(model, input_tokens, output_tokens)
            if cost is None:
                cost = get_llm_cost(model, input_tokens, output_tokens)
            if include_savings:
                reference_cost = fetcher.estimate_cost(
                    "gpt-4o", input_tokens, output_tokens)
                if reference_cost is None:
                    reference_cost = get_llm_cost(
                        "gpt-4o", input_tokens, output_tokens)
                cost = _valid_cost(cost)
                reference_cost = _valid_cost(reference_cost)
                if reference_cost is not None and cost is not None:
                    savings_usd = max(0.0, reference_cost - cost)
        except Exception as cost_err:
            logger.warning(f"Could not attribute LLM cost: {cost_err}")
        cost = _valid_cost(cost)
        if known_free:
            # Trusted free contract, not a model-name/brand assumption.
            # Authoritative: the free contract wins over a pricing estimate.
            cost = 0.0
        complexity_value = (
            getattr(complexity, "value", None) or complexity or "moderate")
        try:
            llm_usage_tracker.record(
                workspace_id=self.workspace_id,
                provider=provider_id,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost or 0.0,
                savings_usd=savings_usd,
                agent_id=agent_id,
                chain_id=chain_id,
                complexity=str(complexity_value),
                is_managed_service=is_managed_service,
            )
        except Exception as cost_err:
            logger.warning(f"Could not record LLM usage: {cost_err}")
        # Durable authoritative settlement (TokenUsage is the ledger
        # SpendAggregation reads). The in-memory tracker above remains a
        # diagnostic cache. cost=None is an explicit unpriced liability;
        # 0.0 is known free. attempt_id makes replay idempotent.
        try:
            from core.spend_aggregation_service import record_llm_usage

            record_llm_usage(
                provider_id=provider_id,
                model_name=model,
                prompt_tokens=input_tokens,
                completion_tokens=output_tokens,
                # A multimodal attempt whose price has no authoritative zero
                # bound settles as explicit unknown liability, never a guess
                # derived from partial token pricing (known free still wins).
                cost_usd=(
                    None if durable_unknown and not known_free else cost),
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=(tenant_id or getattr(self, "tenant_id", None)),
                execution_id=execution_id,
                chain_id=chain_id,
                request_id=request_id,
                attempt_id=attempt_id,
            )
        except Exception as settle_err:
            logger.error(
                "LLM durable usage settlement failed (%s)",
                type(settle_err).__name__)
        self._track_rate_usage(
            provider_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model_id=model,
        )
        if cost:
            try:
                logger.info(
                    f"LLM Cost Attributed: {model} - ${cost:.6f} "
                    f"(Saved: ${savings_usd:.6f})")
            except (TypeError, ValueError):
                pass
        return input_tokens, output_tokens, cost

    def _track_llm_call(self, provider: str, model: str, success: bool,
                        latency_ms: float = 0.0, input_tokens: int = 0,
                        output_tokens: int = 0, fallback: bool = False,
                        fallback_provider: Optional[str] = None,
                        error: Optional[str] = None) -> None:
        """Record a per-call LLM provider usage entry (best-effort, no-op).

        Feeds ``core.llm_call_tracker``: one record per provider attempt
        (success or failure) with timestamp/provider/model/latency/tokens/
        fallback/error, plus Prometheus counters/histograms. Covers every
        provider (opencode-go, openai, anthropic, deepseek, gemini, ollama,
        ...) across all dispatch paths. Never raises — tracking failures are
        logged and swallowed so the hot generation path is unaffected.
        """
        try:
            get_llm_call_tracker().record(
                provider=provider, model=model, success=success,
                latency_ms=latency_ms, input_tokens=input_tokens,
                output_tokens=output_tokens, fallback=fallback,
                fallback_provider=fallback_provider, error=error,
            )
        except Exception:
            logger.debug("LLM call tracking failed (non-fatal)", exc_info=True)

    def _monthly_tpm_limit(self) -> Optional[int]:
        """Opt-in monthly subscription allowance (``OPENCODE_MONTHLY_TPM``).

        When set, the BPC ranker hard-skips providers whose persisted usage
        for the current calendar month meets/exceeds the allowance — the
        in-window RPM/TPM guards burst rates, this guards the flat-rate
        subscription's monthly budget.
        """
        try:
            raw = os.getenv("OPENCODE_MONTHLY_TPM", "").strip()
            if not raw:
                return None
            limit = int(raw)
            return limit if limit > 0 else None
        except (TypeError, ValueError):
            logger.warning("OPENCODE_MONTHLY_TPM is not a valid integer — ignoring")
            return None

    def _monthly_budget_exhausted(self, provider_id: str, monthly_tpm_limit: int) -> bool:
        """True when a provider's monthly quota (weighted) is exhausted.

        Uses the persisted monthly totals from the rate tracker (best-effort);
        providers without a persistence layer never report exhausted, so
        routing keeps working if the DB is unavailable (fail-open, matches the
        rest of rate tracking).
        """
        try:
            monthly = self.rate_tracker.get_monthly_usage(provider_id)
            if not monthly:
                return False
            total = int(monthly.get("total_tokens") or 0)
            return total >= monthly_tpm_limit
        except Exception:
            logger.debug("Monthly quota check failed (non-fatal)", exc_info=True)
            return False

    def _pinned_model_fits(self, model: str, needed_tokens: int) -> bool:
        """Whether a pinned (provider_model) call may keep its pin given the
        request's estimated size (input + completion headroom).

        The pin exists for latency/quality on a known-reachable model, but it
        silently bypassed every context-window check — a learning-heavy
        prompt would overflow the pinned model and fail where the ranker
        would have chosen a bigger window. Unpin (caller re-ranks) ONLY when
        the pricing cache KNOWS the model and its window cannot hold the
        request: unknown models pass, because the conservative 4096 default
        would otherwise unpin every uncatalogued pin for no reason.
        """
        try:
            pricing = get_pricing_fetcher().get_model_price(model)
            if not pricing:
                return True
            window = pricing.get("max_input_tokens") or pricing.get("max_tokens") or 0
            if not window:
                return True
            return window >= needed_tokens
        except Exception:
            return True

    def get_context_window(self, model_name: str) -> int:
        """
        Get the context window size for a model from dynamic pricing data.
        Returns a safe default if not found.
        """
        try:
            fetcher = get_pricing_fetcher()
            pricing = fetcher.get_model_price(model_name)
            if pricing:
                # Prefer max_input_tokens, fall back to max_tokens
                return pricing.get("max_input_tokens") or pricing.get("max_tokens") or 4096
        except Exception as e:
            logger.debug(f"Could not get context window for {model_name}: {e}")
        
        # Safe defaults by provider/model
        CONTEXT_DEFAULTS = {
            "gpt-4o": 128000,
            "gpt-4o-mini": 128000,
            "gpt-4": 8192,
            "claude-3": 200000,
            "deepseek-chat": 32768,
            "deepseek-reasoner": 32768,
            "deepseek-v4": 200000,  # OpenCode Zen models
            "gemini": 1000000,  # Gemini has huge context
        }
        for key, size in CONTEXT_DEFAULTS.items():
            if key in model_name.lower():
                return size
        return 4096  # Conservative default

    def truncate_to_context(self, text: str, model_name: str, reserve_tokens: int = 1000) -> str:
        """
        Truncate text to fit within the model's context window, preserving the
        HEAD (initial context, system setup, first request) and TAIL (most
        recent turns — the active task) verbatim. Only the stale MIDDLE is
        dropped.

        This is the boundary-protection principle from Hermes' 4-phase
        compressor, applied to a flat prompt string. We deliberately do NOT
        build an LLM-summarization phase here — Hermes' own summary compressor
        has 3 documented production bugs (JSON silent drop, tool-pair 400,
        anti-thrashing permanent lock). Provider compaction APIs are the
        correct place for lossy summarization; this method is the
        deterministic safety net beneath them.

        Tool-pair sanitization (keeping tool_call/tool_result pairs together)
        applies to message-ARRAY truncation, not flat-string; see
        sanitize_tool_pairs() for that path.
        """
        context_window = self.get_context_window(model_name)
        max_input_tokens = max(0, context_window - max(0, reserve_tokens))

        # Approximate: 1 token ≈ 4 characters.
        max_chars = max_input_tokens * 4
        if len(text) <= max_chars:
            return text
        if max_chars == 0:
            return ""

        # Reserve the longest possible marker, including the elided count.
        # Under a tight budget, favor the retained text over the marker.
        marker = "\n\n[... Content truncated: %d chars of middle context elided (head + tail preserved) ...]\n\n"
        marker_budget = max_chars // 4
        reserved_marker = len(marker % len(text))
        if reserved_marker > marker_budget:
            marker = "\n[Truncated]\n"
            if len(marker) > marker_budget:
                marker = ""
            reserved_marker = len(marker)
        available = max_chars - reserved_marker
        budget = available - min(100, available // 10)

        # Keep the beginning and give the latest turns a larger share.
        head_share = max(1, int(budget * 0.4))
        tail_share = budget - head_share
        head = text[:head_share]
        tail = text[-tail_share:] if tail_share else ""
        elided = len(text) - budget
        separator = marker % elided if "%" in marker else marker

        truncated = head + separator + tail
        logger.warning(
            f"Truncated prompt from {len(text)} to {len(truncated)} chars for {model_name} "
            f"(head={head_share}, tail={tail_share}, elided={elided})"
        )
        return truncated

    @staticmethod
    def sanitize_tool_pairs(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Ensure every ``tool`` role message is preceded by a matching
        ``assistant`` message carrying ``tool_calls``.

        OpenAI-compatible providers return HTTP 400 if a ``tool`` result
        appears without a preceding ``assistant.tool_calls`` — this happens
        when context-window truncation or compression cuts between a tool
        call and its result. This function:
          - injects a stub ``assistant`` message before any orphaned ``tool``
            result (Hermes' Phase-4 mitigation, minus the bug)
          - drops trailing ``assistant`` messages that have ``tool_calls``
            but whose ``tool`` results were truncated away

        This is the deterministic companion to ``truncate_to_context``'s
        boundary protection. Operates on message arrays only.
        """
        if not messages:
            return messages

        sanitized: List[Dict[str, Any]] = []
        for i, msg in enumerate(messages):
            role = msg.get("role")
            if role == "tool":
                # Check: is there a preceding assistant.tool_calls?
                prev = sanitized[-1] if sanitized else None
                prev_is_tool_call = (
                    prev
                    and prev.get("role") == "assistant"
                    and prev.get("tool_calls")
                )
                if not prev_is_tool_call:
                    # Inject a stub so the provider doesn't 400.
                    sanitized.append({
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": msg.get("tool_call_id", "stub"),
                            "type": "function",
                            "function": {
                                "name": "_truncated_tool_call",
                                "arguments": "{}",
                            },
                        }],
                    })
                sanitized.append(msg)
            else:
                sanitized.append(msg)

        # Drop a trailing assistant.tool_calls whose tool result was truncated
        if (
            sanitized
            and sanitized[-1].get("role") == "assistant"
            and sanitized[-1].get("tool_calls")
            and not any(m.get("role") == "tool" for m in sanitized[-1:])
        ):
            # Actually: only drop if it's the very last AND has no content
            last = sanitized[-1]
            if last.get("tool_calls") and not last.get("content"):
                sanitized.pop()

        return sanitized

    def analyze_query_complexity(self, prompt: str, task_type: Optional[str] = None) -> QueryComplexity:
        """
        Analyze query complexity to determine optimal provider routing.
        Uses a robust regex-based heuristic with expanded vocabulary.

        Delegates to the module-level canonical classifier so policy and
        routing cannot drift.
        """
        return classify_query_complexity(prompt, task_type)

    def get_optimal_provider(
        self, 
        complexity: QueryComplexity, 
        task_type: Optional[str] = None, 
        prefer_cost: bool = True,
        tenant_plan: str = "free",
        is_managed_service: bool = True,
        requires_tools: bool = False, # Phase 6.6
        requires_structured: bool = False, # Phase 6.6
        turn_index: int = 0
    ) -> tuple[str, str]:
        """Get the single most optimal provider and model."""
        options = self.get_ranked_providers(
            complexity, task_type, prefer_cost, tenant_plan, 
            is_managed_service, requires_tools, requires_structured,
            turn_index=turn_index
        )
        if options:
            return AwaitableResult(options[0])
        
        # Absolute fallback
        # FRESH-INSTALL DEFECT (2026-10-08, isolated clean-install
        # verification, finished the same day per owner correction): the
        # old shape hardcoded "gpt-4o-mini" on the FIRST client — on a
        # keyless install that client is the local provider (ollama),
        # the catalog-served pair gate correctly rejects the name, and
        # the turn renders as "no provider configured" despite a healthy
        # local runtime. The finished repair walks the CONFIGURED
        # providers in fallback order and returns the first pair that
        # passes the EXISTING eligibility checks — catalog-served tier
        # default (or not-known-unserved when discovery never succeeded,
        # the same convention the structured cascade's gate documents),
        # provider not benched, model not on cooldown. No check is
        # bypassed; a pair that qualifies nowhere is an accurately
        # classified unavailable-route outcome, never an unsupported
        # pair the dispatch loop will just reject again.
        for _fb_provider in self._get_provider_fallback_order("auto"):
            if _fb_provider not in self.clients:
                continue
            # LOCAL-ONLY BOUNDARY (F5): the fallback order must not re-admit a
            # cloud provider the policy blocks (same rationale as the static
            # rotation below). Local providers continue through the checks.
            if _local_only_blocks_provider(_fb_provider, self._local_routes):
                continue
            if self._provider_cooldown_active(_fb_provider):
                continue
            _tier_default = (
                (COST_EFFICIENT_MODELS.get(_fb_provider) or {}).get(
                    QueryComplexity.SIMPLE))
            if not _tier_default:
                # REGISTERED-LOCAL FALLBACK (J2 work order): a provider
                # with no static default — a dynamically registered
                # local route, keyed by its own id — falls back to the
                # models IT registered. The registration is the product
                # record of what that endpoint serves; nothing is
                # invented, and every check below still applies.
                _tier_default = next(
                    (m for m in sorted(self._local_routes or {})
                     if (self._local_routes or {})[m]["provider_key"]
                     == _fb_provider
                     and (self._local_routes or {})[m].get(
                         "supports_chat", True) is not False),
                    None)
            if not _tier_default:
                continue
            if self._model_cooldown_active(_fb_provider, _tier_default):
                continue
            # CAPABILITY PARITY ON THE ABSOLUTE FALLBACK (2026-10-27): the
            # ranked path filters tool/structured requirements before it can
            # return a pair. The fallback must not re-admit a model the call
            # declared incompatible. ``_model_supports_tools`` reads the
            # registered-local route's declared capability (stamped into the
            # pricing cache), so this is the same evidence the ranked path
            # uses — not a name heuristic.
            if (requires_tools or requires_structured) and not \
                    self._model_supports_tools(_tier_default):
                continue
            _serves = self._provider_serves_model(
                _fb_provider, _tier_default)
            _pid_low = str(_fb_provider or "").strip().lower()
            if not _serves and (
                    _pid_low in _LOCAL_PROVIDER_IDS
                    or _pid_low.startswith("local")):
                # A LOCAL runtime's probe is authoritative: a model it does
                # not advertise is UNSERVED, never "unknown" — the fallback
                # must not return a pair the dispatch gate will reject
                # (documented-default gap: the probe said llama3:8b served,
                # the fallback named llama3.1:8b).
                continue
            if _serves or not (
                    self._ranked_model_is_known_unserved(
                        _fb_provider, _tier_default)):
                return AwaitableResult((_fb_provider, _tier_default))

        # Recompute FRESH: a stale class-level diagnosis from an earlier
        # call in this process must not speak for this one.
        _pref_diag = ""
        if self._preference_pair() is not None:
            self._apply_preferred_route([])
            _pref_diag = BYOKHandler._PREF_LAST_DIAGNOSIS
        raise NoProvidersConfiguredError(
            "No dispatchable LLM route: every configured provider's "
            "default model is either not served by its discovered "
            "catalogue or on cooldown. You need an AI provider to "
            "continue. Add an API key in Settings or enable local "
            "Ollama to continue."
            + (f" ({_pref_diag})" if _pref_diag else "")
        )

    def _route_for_model(self, model: str) -> Optional[tuple[str, str]]:
        """Resolve a bare model name to a ``(provider, model)`` route it is served by.

        Used only for callers that still hand over names. The provider is
        recovered from the providers' DISCOVERED catalogues: the first
        configured provider observed to serve the identifier wins, in the
        handler's provider-fallback order so the choice is deterministic.

        Returns ``None`` when no configured provider is known to serve it —
        which the caller must treat as "no route", never as "try the original
        provider anyway".
        """
        if not model:
            return None
        for provider_id in self._get_provider_fallback_order("auto"):
            if self._provider_serves_model(provider_id, model):
                return (provider_id, model)
        return None

    def get_fallback_routes(
        self, complexity: QueryComplexity, primary_model: str,
        primary_provider: Optional[str] = None, limit: int = 2,
        **rank_kwargs,
    ) -> List[tuple[str, str]]:
        """Distinct ``(provider, model)`` ROUTES ranked below the primary.

        The provider travels WITH the model. Returning bare model names (the
        previous shape) forced every caller to re-attach a provider — and the
        streaming caller re-attached the ORIGINAL one, so a fallback model
        ranked for provider B was dispatched to provider A. A route is only
        useful if both halves are the ones the ranker chose.

        Routes are reconciled against the providers' discovered catalogues
        first, so every returned pair is one the named provider was observed to
        serve. Fault-isolated: any ranking failure yields an empty list, i.e.
        exactly the previous behavior."""
        try:
            options = self.get_ranked_providers(complexity, **rank_kwargs)
        except Exception as e:  # noqa: BLE001 — fallback list is best-effort
            logger.debug(f"fallback-route ranking skipped: {e}")
            return []
        ranked = self._reconcile_ranked_routes(options)
        out: List[tuple[str, str]] = []
        seen_models = {primary_model} if primary_model else set()
        for provider_id, model_id in ranked:
            if not model_id or model_id in seen_models:
                continue
            if provider_id == primary_provider and model_id == primary_model:
                continue
            seen_models.add(model_id)
            out.append((provider_id, model_id))
            if len(out) >= max(1, int(limit)):
                break
        return out

    def _reconcile_ranked_routes(
        self, options: Optional[List[tuple[str, str]]]
    ) -> List[tuple[str, str]]:
        """Keep the ranked candidates this install can actually dispatch.

        Catalog knowledge is not route knowledge: a model with a benchmark
        score and a price can still be one no configured endpoint serves under
        that identifier. Eligible routes keep their ranking order; a route that
        is not in its provider's discovered catalogue is DROPPED (and why, at
        debug level) instead of being dispatched and failing.

        Availability guard: if NOTHING is verified yet (fresh install, or every
        discovery failed) the ranking is returned unchanged — except routes
        already observed as fresh catalogue misses — refusing to route at all
        would be a self-inflicted outage — but every route is marked unverified
        and the caller sees a warning, so the uncertainty is visible instead of
        implied.
        """
        if not options:
            return []
        # AUDIO-ONLY ROUTES ARE NOT CHAT ROUTES. Ranking normally never sees
        # them (they are absent from the chat route map, the pricing catalog
        # and the served set), but a pin, sweep or caller-supplied option can
        # still name one. Drop those pairs here, before reconciliation, so no
        # path can dispatch chat to a transcription-only model.
        options = [
            (provider_id, model_id) for provider_id, model_id in options
            if not self._local_route_is_audio_only(provider_id, model_id)
        ]
        if not options:
            return []
        fresh_misses = set()
        try:
            from core.llm.model_route_registry import (
                REASON_NOT_IN_CATALOG, evaluate_route)

            configured = sorted(self.clients.keys())
            eligible: List[tuple[str, str]] = []
            excluded: List[str] = []
            for provider_id, model_id in options:
                decision = evaluate_route(
                    provider_id, model_id, configured_providers=configured,
                    # LOCAL routes carry their served set on the handler —
                    # the same source the dispatch gate uses — or reconcile
                    # would drop every local pair the moment ANY catalogue
                    # is verified. Covers registered routes (J2) AND the
                    # auto-local runtime's live probe (F5).
                    local_runtime_models=self._served_local_models_for(
                        provider_id))
                if decision.eligible:
                    eligible.append((provider_id, model_id))
                else:
                    if (decision.reason == REASON_NOT_IN_CATALOG
                            and decision.freshness == "fresh"):
                        fresh_misses.add((provider_id, model_id))
                    excluded.append(
                        f"{provider_id}/{model_id}: {decision.reason}")
            if eligible:
                if excluded:
                    logger.info(
                        "ranked routes reconciled: %d dispatchable, %d excluded "
                        "(%s)", len(eligible), len(excluded),
                        "; ".join(excluded[:4]))
                return eligible
            fallback = [
                option for option in options if option not in fresh_misses]
            if not fallback:
                logger.warning(
                    "no ranked route remains after excluding %d fresh "
                    "catalogue miss(es): %s",
                    len(fresh_misses), "; ".join(excluded[:4]))
                return []
            logger.warning(
                "no ranked route is verified against a provider catalogue "
                "(%d candidate(s) checked); using the unreconciled ranking — "
                "support is UNKNOWN, not confirmed: %s",
                len(options), "; ".join(excluded[:4]))
            return fallback
        except Exception as exc:  # noqa: BLE001 — never break ranking
            logger.debug(f"route reconciliation skipped: {exc}")
            fallback = [
                option for option in options if option not in fresh_misses]
            if not fallback:
                logger.warning(
                    "no ranked route remains after a reconciliation error "
                    "and %d fresh catalogue miss(es)", len(fresh_misses))
                return []
            return fallback

    def get_fallback_models(
        self, complexity: QueryComplexity, primary_model: str,
        limit: int = 2, **rank_kwargs,
    ) -> List[str]:
        """Distinct models ranked below ``primary_model`` — model-level fallback.

        Kept for callers that only need names; the PROVIDER is not recoverable
        from this shape, so anything that dispatches should use
        :meth:`get_fallback_routes` instead. Routes are reconciled against the
        providers' discovered catalogues before their names are returned, so a
        name here is one some configured provider was observed to serve."""
        routes = self.get_fallback_routes(
            complexity, primary_model, limit=limit, **rank_kwargs)
        return [model for _provider, model in routes]

    def get_ranked_providers(
        self,
        complexity: QueryComplexity,
        task_type: Optional[str] = None,
        prefer_cost: bool = True,
        tenant_plan: str = "free",
        is_managed_service: bool = True,
        requires_tools: bool = False, # Phase 6.6
        requires_structured: bool = False, # Phase 6.6
        estimated_tokens: int = 1000, # Cache-aware routing
        workspace_id: str = "default", # Cache-aware routing
        cognitive_tier: Optional[CognitiveTier] = None,  # Phase 68: Cognitive tier system
        max_quality: Optional[int] = None,  # Stage-router "fast" steering: upper quality bound
        required_capability: Optional[str] = None,  # Phase 226.4-04: Capability-based routing
        turn_index: int = 0, # NEW: Deterministic BPC
        relax_tier: bool = False,  # last-resort sweep: admit paid BYOK rungs
        cost_priority: Optional[bool] = None,  # Small structured tasks: let price drive
        capability_profile: Optional[str] = None,  # Server-selected workload contract
        capability_preference: Optional[str] = None,  # economy|balanced|quality
    ) -> List[tuple[str, str]]:
        """
        Get a ranked list of providers and models using the BPC (Benchmark-Price-Capability) algorithm.
        This objectively ranks models based on their value proposition.

        Cache-Aware Extension (Deterministic):
        Uses turn_index (0 = first turn, 1+ = repeat turns) to determine whether
        to use full input price or cached input price.

        Phase 68 Extension:
        When cognitive_tier is provided, uses CognitiveTier-based quality filtering instead of
        QueryComplexity. This enables more granular 5-tier quality control.

        Phase 226.4-04 Extension:
        When required_capability is provided, filters models by capability (e.g., "computer_use", "vision", "tools")
        and uses capability-specific quality scores. Also filters out excluded models and unhealthy providers.

        Args:
            complexity: Query complexity level
            task_type: Optional task type hint
            prefer_cost: Whether to prefer cost over quality
            tenant_plan: Tenant plan for model restrictions
            cognitive_tier: Optional CognitiveTier for 5-tier quality filtering (Phase 68)
            is_managed_service: Whether this is managed service or BYOK
            requires_tools: Whether model must support tool calling
            requires_structured: Whether model must support structured output
            estimated_tokens: Estimated input token count (for cache hit prediction)
            workspace_id: Workspace ID for cache history lookup
            required_capability: Optional capability requirement (e.g., "computer_use", "vision", "tools")
            turn_index: Interaction turn (0 = creation, 1+ = reuse)

        Returns:
            List of (provider, model) tuples ranked by value score
        """
        ranked_options = []
        _capability = resolve_capability_profile(
            capability_profile, task_type)
        if capability_preference is None:
            _env_preference = str(
                os.getenv("ATOM_CAPABILITY_PREFERENCE", "")).strip().lower()
            if _env_preference in ("economy", "balanced", "quality"):
                capability_preference = _env_preference
        _capability_selection: Optional[Dict[str, Any]] = None
        _capability_order: Dict[tuple, int] = {}
        excluded_models = None
        capability_index = None
        
        # 1. Dynamic BPC Selection (Data-Driven)
        try:
            # Lazy async initialization: auto-populate pricing cache on first use
            fetcher = get_pricing_fetcher_initialized_sync(auto_refresh=True)
            # OWN ROUTES FIRST (Agent 3 finding 2): the initializer may
            # have just REPLACED the public cache dict — re-stamp this
            # workspace's registration routes so the candidate source
            # carries them for THIS ranking, whatever the refresh did.
            # RE-LOAD before re-stamp (pristine-J2 user-boundary finding,
            # 2026-10-12): a scoped handler built BEFORE the user
            # registered their provider must still see it — registrations
            # that happen after handler construction are picked up here,
            # at the same boundary, for every ranking.
            self._load_local_providers()
            # F5: materialize the healthy auto-local runtime as an implicit
            # declared route BEFORE the stamp, so an explicit registration
            # for the same model name keeps precedence.
            _admitted_runtime_model = self._admit_runtime_local_route(
                getattr(_capability, "name", None))
            self._stamp_local_routes_into_pricing_cache(fetcher)
            
            # Context window requirements
            MIN_CONTEXT_BY_COMPLEXITY = {
                QueryComplexity.SIMPLE: 4000,
                QueryComplexity.MODERATE: 8000,
                QueryComplexity.COMPLEX: 16000,
                QueryComplexity.ADVANCED: 32000
            }
            min_context = MIN_CONTEXT_BY_COMPLEXITY.get(complexity, 8000)
            # Learning-heavy prompts (canvas co-editor recall, transcripts)
            # dwarf the complexity floor — the request's OWN estimated size
            # sets the real window requirement, plus completion headroom
            # (reasoning models burn output budget thinking before they
            # answer). When the caller supplies a real estimate, that actual
            # request capacity is authoritative over the coarse complexity
            # class: a small structured prompt classified ADVANCED must not
            # exclude a healthy 16k local route that can hold it. The 1000
            # default (unset) keeps the historical complexity floor.
            if estimated_tokens and estimated_tokens > 1000:
                min_context = max(
                    4000,
                    estimated_tokens + _DEFAULT_COMPLETION_MAX_TOKENS,
                )

            # Filter criteria for benchmarks based on complexity
            # Phase 68: Use CognitiveTier thresholds if provided
            if cognitive_tier is not None:
                min_quality = MIN_QUALITY_BY_TIER.get(cognitive_tier, 0)
                logger.debug(f"Using CognitiveTier {cognitive_tier.value} quality threshold: {min_quality}")
            else:
                MIN_QUALITY_BY_COMPLEXITY = {
                    # SIMPLE floor is 85, not 0: "simple" query != "any model".
                    # Short conversational follow-ups ("who was that lead
                    # again?") classify SIMPLE yet need transcript recall —
                    # measured on Aug 30, sub-85 models (qwen3.7-flash,
                    # deepseek-v4-flash) ignored their own prior answers and
                    # claimed no access. Every chat turn gets a model that
                    # passes recall; cost efficiency picks WITHIN the capable
                    # pool (minimax-m3 at $0.30/$1.20 is still ~7x cheaper
                    # than claude-sonnet-5).
                    QueryComplexity.SIMPLE: 85,
                    QueryComplexity.MODERATE: 80,
                    QueryComplexity.COMPLEX: 88,
                    # ADVANCED was 94 (frontier-only): the only vetted models
                    # clearing it were qwen3-max ($2.34/M blended) and
                    # deepseek-v4-pro — so every "advanced"-classified request
                    # paid flagship prices. Recalibrated to 90 (Sept 6): the
                    # 2026 flash tier now benchmarks at last-gen-flagship
                    # level (gemini-3-flash beats o3/GPT-5 on a medical
                    # accuracy battery, PMC12894337; gpt-5-mini = 99.3% of
                    # gpt-5 quality at 4.2x lower cost, Wolfia), and BOTH
                    # passed the same Aug-30 transcript-recall probe that set
                    # the SIMPLE floor (scripts/bpc_recall_probe_sept2026.py;
                    # glm-5.3-flash / qwen3.8-flash / v4-flash-0731 failed it
                    # and stay below 85). 90 keeps the line at "frontier-class
                    # or measured-equivalent" — minimax-m3 (89, no external
                    # frontier-class evidence) still tops out at COMPLEX.
                    # Result: advanced -> gpt-5-mini ($1.13/M blended,
                    # recall ✓) instead of qwen3-max ($2.34/M); deepseek BYOK
                    # advanced -> deepseek-reasoner (91, $0.35/M, recall ✓
                    # probed Sept 6) instead of deepseek-v4-pro ($2.64/M).
                    QueryComplexity.ADVANCED: 90
                }
                min_quality = MIN_QUALITY_BY_COMPLEXITY.get(complexity, 0)
            if _capability is not None:
                # The workload profile is the authoritative floor for this
                # call. A generic complexity floor must not silently exclude
                # a capable Flash model before task-specific evidence is
                # considered (owner clarification 2026-11-04).
                min_quality = min(min_quality, _capability.min_quality)
            
            # Extraction tasks: cap max quality at 90. Pro/opus/frontier
            # models (91-100) are overkill for structured entity extraction.
            # IMPORTANT: For extraction, enforce the cap even if min_quality is higher.
            # COMPLEX tier (min_quality=94) with extraction cap should use max_quality=90,
            # and we adjust min down to avoid creating an impossible window.
            # Also exclude o-series models — they don't reliably return
            # message.content (reasoning goes to a separate field).
            if task_type == "extraction":
                max_quality = min(90, max_quality) if max_quality is not None else 90
                # Adjust min_quality down if it exceeds the cap
                min_quality = min(min_quality, 90)
                _excluded_models = {"o1", "o1-mini", "o1-pro", "o3", "o3-mini", "o4", "o4-mini"}
            else:
                max_quality = min(100, max_quality) if max_quality is not None else 100
                _excluded_models = set()

            # A caller-supplied cap ("fast" steering) can sit below a raised
            # min floor (e.g. ADVANCED=94 vs cap 89) — clamp so the window
            # stays non-empty instead of filtering every candidate out.
            if max_quality is not None:
                min_quality = min(min_quality, max_quality)
            
            available_providers = list(self.clients.keys())
            # PROVIDER POLICY BEFORE RANKING: forbidden providers must not
            # influence BPC scores or survive as candidates. Dispatch still
            # rechecks the same policy immediately before transport.
            policy = getattr(self, "provider_policy", None)
            if policy is not None:
                available_providers = [
                    p for p in available_providers
                    if policy.allows_provider(p)]
                if not available_providers:
                    logger.warning(
                        "[provider-policy] BPC has no allowed provider "
                        "(allowed=%s revision=%s error=%s)",
                        sorted(getattr(policy, "allowed_providers", []) or []),
                        getattr(policy, "revision", "?"),
                        getattr(policy, "error", None))
                    return AwaitableResult([])

            # EXECUTABLE-ROUTES GATE (2026-09-16): BPC consults BYOK's
            # credential and catalog state BEFORE ranking, not at dispatch.
            # A (provider, model) pair is only a candidate if:
            #   (a) its credential hasn't been memoized as 401-rejected
            #       (the _AUTH_FAILED bench was a post-ranking patch for
            #       exactly this gap — broken credentials ranked cheapest
            #       and ate the turn budget before a working route);
            #   (b) the model isn't reasoning-mandatory for a small-JSON
            #       task (memoized after a measured 400);
            #   (c) the provider's client is actually initialized.
            # The gate is fail-open (returns the unfiltered list when the
            # memo sets are empty — the common path for a fresh process).
            _dead_pairs = _AUTH_FAILED | {
                p for p in _REASONING_MANDATORY
                if (task_type or "").strip().lower() in
                ("extraction", "planning", "classification", "routing",
                 "nl2sql", "structured_extract")
            }
            if _dead_pairs:
                _before = len(available_providers)
                available_providers = [
                    p for p in available_providers
                    if not (
                        self._provider_models_cached(p)
                        and all(
                            f"{p}/{m}" in _dead_pairs
                            for m in self._provider_models_cached(p)
                        )
                    )
                ] or available_providers  # never empty
                if len(available_providers) != _before:
                    logger.info(
                        "BPC executable-routes gate: %d provider(s) fully "
                        "benched (401/reasoning memo) — excluded before "
                        "ranking", _before - len(available_providers))
            # PROVIDER-scoped benches (invalid credential, exhausted quota,
            # rate limit — written by _bench_provider) must demote ranking
            # too. The pair-level check above cannot see them, so the ranker
            # kept crowning a dead provider cheapest and every call re-paid
            # its skip/401/402 before reaching the healthy rung (live
            # 2026-09-21: opencode-go CreditsError + openrouter 402 led
            # every ladder while deepseek sat three rungs down). Fail-open:
            # if EVERY provider is benched, ranking proceeds anyway — the
            # cascade's own skips still order attempts, and a cooldown expiry
            # or credential fix recovers without a restart.
            _benched = [p for p in available_providers
                        if self._provider_cooldown_active(p)]
            if _benched and len(_benched) < len(available_providers):
                available_providers = [
                    p for p in available_providers
                    if p not in _benched]
                logger.info(
                    "BPC executable-routes gate: %d provider(s) on "
                    "provider-level cooldown — excluded before ranking: %s",
                    len(_benched), ", ".join(sorted(_benched)))
            # LOCAL-ONLY PROVIDER BOUNDARY (owner directive 2026-10-15):
            # under ATOM_LOCAL_ONLY=true the documented policy blocks
            # cloud providers — this layer previously never consulted the
            # guard, so a mounted cloud key (or a pin, or the static
            # fallback below) dispatched cloud calls anyway. Excluded
            # HERE, before any candidate is scored or attempted; the pin
            # gate and the provider_model consumption below close the
            # remaining seams.
            _cloud_blocked = [
                p for p in available_providers
                if _local_only_blocks_provider(p, self._local_routes)]
            if _cloud_blocked:
                available_providers = [
                    p for p in available_providers
                    if p not in _cloud_blocked]
                logger.info(
                    "LOCAL-ONLY: %d cloud provider(s) excluded from "
                    "ranking before dispatch: %s",
                    len(_cloud_blocked), ", ".join(sorted(_cloud_blocked)))
            candidates = []
            # 2026-09-23 route-exclusion trace: ranking-stage skips (latency
            # cap, rate budgets) shrink the candidate pool BEFORE the
            # structured cascade ever sees it — the 17:57 single-family pool
            # was shaped here. Recorded (bounded) and surfaced on the
            # correlated exhaustion record so "why was this healthy route
            # absent from the initial pool?" is answerable with evidence.
            ranking_skips: list = []
            _RANKING_SKIPS_CTX.set(ranking_skips)

            # General routing refreshes the excluded-model cache once per
            # ranking and uses a stable local snapshot throughout the loop.
            if not required_capability:
                self._refresh_excluded_cache()
                excluded_models = set(self.excluded_models)

            # When a capability filter is active, bulk-load the capability index
            # ONCE instead of querying the DB per model inside the loop below
            # (hundreds of round-trips + connection-pool pressure). None when no
            # filter is needed (the per-model call is then a no-op anyway).
            capability_index = (
                self._load_capability_index() if required_capability else None
            )

            # Use the entire pricing cache to discover models beyond hardcoded lists
            # Phase 5': kick off (never block on) measured endpoint telemetry for
            # openrouter-hosted models so subsequent calls have fresh health data.
            _or_telemetry_ids: List[str] = []
            if "openrouter" in self.clients:
                try:
                    from core.llm.openrouter_endpoints import (
                        get_endpoint_monitor as _get_endpoint_monitor,
                        telemetry_enabled as _or_telemetry_enabled,
                    )
                    if _or_telemetry_enabled():
                        _or_telemetry_ids = [
                            mid for mid, p in fetcher.pricing_cache.items()
                            if (p.get("litellm_provider") or "").lower() == "openrouter"
                        ][:50]
                        if _or_telemetry_ids:
                            _get_endpoint_monitor().ensure_refresh_started(_or_telemetry_ids)
                except Exception as e:  # noqa: BLE001 — telemetry must never break routing
                    logger.debug(f"Endpoint telemetry kickoff skipped: {e}")

            for model_id, pricing in fetcher.pricing_cache.items():
                litellm_provider = pricing.get("litellm_provider", "").lower()

                # REGISTERED-LOCAL ROUTE IDENTITY (J2 work order): an
                # entry whose model this handler registered carries the
                # full association locally — attribute it to the CLIENT
                # that holds the endpoint, with THIS workspace's
                # capabilities. A same-name registration in ANOTHER
                # workspace (which overwrites the shared cache entry)
                # must not route here: the shared entry's workspace
                # stamp marks it foreign, and the handler's own rows
                # keep the local association authoritative either way.
                _own_route = (self._local_routes or {}).get(model_id)
                if (
                    _own_route is not None
                    and _own_route.get("runtime_declared") is True
                    and (
                        model_id != _admitted_runtime_model
                        or _own_route.get("workspace_id") != self.workspace_id
                    )
                ):
                    continue
                if (
                    _own_route is None
                    and pricing.get("runtime_declared") is True
                ):
                    continue
                if _own_route is not None:
                    # Defensive: an audio-only declaration is never a chat
                    # candidate, even if a synthetic route put it here.
                    if _own_route.get("supports_chat") is False:
                        continue
                    active_provider = _own_route["provider_key"]
                    if active_provider not in self.clients:
                        continue
                elif pricing.get("workspace_id") and \
                        pricing.get("workspace_id") != self.workspace_id:
                    # Another workspace's registration echoed through the
                    # shared cache — this handler has no route for it.
                    continue
                else:
                    # Check if we have a client for this provider. Exact catalog
                    # match wins: OpenRouter-hosted IDs often CONTAIN another
                    # client's name ("deepseek/deepseek-v4-flash-0731" contains
                    # "deepseek"), and the old substring-first match handed those
                    # to the wrong client — api.deepseek.com 400s prefixed IDs
                    # ("supported names are deepseek-v4-pro, deepseek-v4-flash,
                    # …", verified Sept 6), so every such request paid a failed
                    # call before escalating. Substring stays as the fallback for
                    # models the catalog can't attribute (local providers).
                    active_provider = next(
                        (p for p in available_providers if p == litellm_provider), None
                    )
                    if not active_provider:
                        active_provider = next(
                            (p for p in available_providers if p in model_id.lower()), None
                        )
                    if not active_provider:
                        continue

                policy = getattr(self, "provider_policy", None)
                if (
                    policy is not None
                    and not policy.allows(active_provider, model_id)
                ):
                    continue

                # Ollama routes ONLY when the local runtime is available —
                # free local models rank well on value, so an unreachable
                # runtime sitting in the pool made every request pay its
                # connection-failure tax before failing over. Availability
                # is probed (cached) and even when up, only models ACTUALLY
                # pulled can serve: catalog names that aren't pulled 404.
                if active_provider == "ollama":
                    ollama_state, pulled = self._ollama_runtime_state()
                    if ollama_state != "up":
                        continue
                    if model_id.split("/", 1)[-1] not in pulled:
                        continue

                if active_provider == "openrouter":
                    # OpenRouter hosts 480+ models; only a vetted allowlist
                    # (exact entries in MODEL_QUALITY_SCORES) may rank. The
                    # partial-match quality scorer crosses model families on
                    # openrouter IDs (a roleplay finetune outscored deepseek
                    # flagship 92-to-42), so unvetted candidates would win on
                    # garbage scores. ":batch"/":floor" suffixes are offline
                    # gateway variants, never interactive chat. Within the
                    # vetted pool the value score (quality²/cost) then always
                    # picks the CHEAPEST model above the tier's quality floor,
                    # adapting automatically as prices change.
                    if ":" in model_id or model_id not in MODEL_QUALITY_SCORES:
                        continue
                
                # Check context window (clamped by the provider's custom
                # max_context limit, if configured — e.g. opencode-go caps the
                # context the gateway will serve regardless of the model's own
                # advertised window). A registered-local route reads the
                # window the OWNING workspace declared, not the shared
                # entry (another workspace's registration may have
                # overwritten it).
                if _own_route is not None:
                    context_window = (
                        _own_route["context_window"]
                        or pricing.get("max_input_tokens")
                        or pricing.get("max_tokens") or 0)
                else:
                    context_window = pricing.get("max_input_tokens") or pricing.get("max_tokens") or 0
                provider_max_context = self.rate_tracker.get_max_context(active_provider)
                if provider_max_context is not None:
                    context_window = min(context_window, provider_max_context)
                if context_window < min_context:
                    continue

                # Phase M (measurement only): count candidates whose OpenRouter
                # payload marks them expired. expiration_date means "may be
                # removed", so routing is deliberately unchanged — this feeds
                # the staleness stats that decide plan-v2 Phases 1–3.
                _exp = pricing.get("expiration_date")
                if _exp:
                    try:
                        from core.dynamic_pricing_fetcher import is_expiration_past
                        if is_expiration_past(_exp):
                            fetcher.record_stale_consideration(model_id)
                    except Exception:  # noqa: BLE001 — measurement must never break routing
                        pass

                # Phase 226.4-04: Check capability filter. A route declared
                # by this handler (registered local or admitted healthy
                # runtime) is authoritative for its own protocol support; the
                # shared capability index carries no entry for a pulled local
                # name and must not silently hide a working structured route.
                if _own_route is not None and required_capability in (
                        "structured", "tools"):
                    if (required_capability == "structured"
                            and not _own_route.get(
                                "supports_structured", True)):
                        continue
                    if (required_capability == "tools"
                            and not _own_route.get("supports_tools", False)):
                        continue
                elif not self._filter_by_capabilities(
                        model_id, required_capability, capability_index):
                    continue

                # Phase 226.4-04: Check if model is excluded from general routing
                if not required_capability and model_id in excluded_models:
                    continue

                # Phase 226.4-04: Check provider health
                if not self._filter_by_health(active_provider):
                    continue

                # FABRICATION BENCH (independent of the learning-router
                # flag): recent verdict-flagged fabrications at/above the
                # rate threshold exclude the pair from ranked candidates.
                if self._fabrication_benched(active_provider, model_id):
                    continue

                # Phase 5': measured endpoint health for openrouter-hosted
                # models. Unknown/no-data ⇒ untouched (fail-open). Measured
                # uptime below floor ⇒ skip; p50 latency above cap ⇒ soft
                # value-score penalty applied at scoring time.
                endpoint_penalty = 1.0
                if active_provider == "openrouter" and _or_telemetry_ids:
                    try:
                        from core.llm.openrouter_endpoints import (
                            endpoint_health_gate,
                        )
                        gate = endpoint_health_gate(model_id)
                    except Exception:  # noqa: BLE001
                        gate = 1.0
                    if gate is None:
                        continue
                    endpoint_penalty = gate

                # Check quality score (use capability-specific score if required).
                # A REGISTERED-LOCAL route is scored by the quality the
                # owning workspace declared at registration (0-1 → 0-100)
                # — the name-based tables/heuristics know nothing about a
                # dynamically registered model and would floor it below
                # every tier.
                if _own_route is not None:
                    if required_capability == "vision" and \
                            not _own_route["supports_vision"]:
                        continue
                    quality_score = max(0, min(100, int(round(
                        (_own_route["quality_score"] or 0.0) * 100.0))))
                elif required_capability:
                    quality_score = get_capability_score(model_id, required_capability)
                else:
                    quality_score = get_quality_score(model_id)
                if quality_score < min_quality or quality_score > max_quality:
                    continue

                # Frontier-reserved floor (see FRONTIER_RESERVED_MIN_COMPLEXITY):
                # expensive flagships rankable only at the top of the difficulty
                # ladder. When cognitive-tier steering is active, the cognitive
                # ladder carries the difficulty signal instead.
                _min_complexity = _frontier_reserved_floor(model_id)
                if _min_complexity is not None:
                    if cognitive_tier is not None:
                        _allowed = cognitive_tier == FRONTIER_RESERVED_MIN_COGNITIVE_TIER
                    else:
                        _allowed = (
                            _COMPLEXITY_ORDER.get(complexity, -1)
                            >= _COMPLEXITY_ORDER[_min_complexity]
                        )
                    if not _allowed:
                        continue

                # Exclude o-series from extraction tasks (no reliable content)
                if task_type == "extraction" and any(
                    m in model_id.lower() for m in _excluded_models
                ):
                    continue

                # Calculate DETERMINISTIC cache-aware effective cost (Turn 0 vs Turn N)
                effective_cost = self.cache_router.calculate_effective_cost(
                    model_id, active_provider, estimated_tokens, turn_index=turn_index
                )

                # NOTE: value_score is computed in a second pass below, after we
                # know the pool's cost scale, so free/local models (cost == 0.0)
                # can be floored RELATIVE to paid models rather than with an
                # absolute floor that either let them dominate unconditionally
                # (old 1e-9 → ~1000x advantage) or over-penalized them.
                candidate = {
                    "provider": active_provider,
                    "model": model_id,
                    "quality": quality_score,
                    "non_exact_prior": (
                        _capability is not None
                        and _own_route is None
                        and not required_capability
                        and model_id not in MODEL_QUALITY_SCORES
                    ),
                    "cost": effective_cost,
                    "endpoint_penalty": endpoint_penalty,
                }
                if _capability is not None:
                    candidate["context_window"] = context_window
                    candidate["max_output_tokens"] = (
                        _own_route.get("max_output_tokens")
                        if _own_route is not None
                        else pricing.get("max_output_tokens"))
                candidates.append(candidate)

            # WORKLOAD CAPABILITY LAYER (owner clarification 2026-11-04):
            # This runs only after the existing provider/credential/protocol/
            # context/rate/policy gates above. It adds task-specific evidence
            # and an explicit no_suitable outcome instead of silently
            # relaxing a required floor to the cheapest ineligible route.
            if _capability is not None and not candidates and self.clients:
                _empty_detail = {
                    "outcome": "no_suitable",
                    "profile": _capability.metadata(),
                    "selection_reason": (
                        "configured routes exist, but none passed the "
                        "workload capability floor/context checks"),
                }
                record_capability_decision({
                    "event": "selection", **_empty_detail,
                    "workspace_id": workspace_id,
                    "tenant_id": self.tenant_id or "default",
                    "task_type": task_type,
                })
                logger.warning(
                    "capability route: zero candidates for %s; clients=%s "
                    "local_routes=%s estimated_tokens=%s min_context=%s "
                    "local_context=%s policy=%s",
                    _capability.name, sorted(self.clients or {}),
                    sorted((self._local_routes or {}).keys()),
                    estimated_tokens, min_context,
                    {m: r.get("context_window") for m, r in
                     (self._local_routes or {}).items()},
                    getattr(getattr(self, "provider_policy", None),
                            "public_dict", lambda: {} )())
                logger.warning(
                    "capability route: no suitable configured model for "
                    "profile %s v%s — %s",
                    _capability.name, _capability.version,
                    _empty_detail["selection_reason"])
                return AwaitableResult([])
            if _capability is not None and candidates:
                _evidence = load_feedback_evidence(
                    _capability,
                    workspace_id=workspace_id,
                    tenant_id=self.tenant_id or "default",
                    policy_revision=str(getattr(
                        getattr(self, "provider_policy", None),
                        "revision", "") or ""),
                )
                _capability_selection = select_profile_candidates(
                    _capability, candidates, evidence=_evidence,
                    preference=capability_preference)
                record_capability_decision({
                    "event": "selection",
                    "profile": _capability.metadata(),
                    "preference": _capability_selection["preference"],
                    "outcome": _capability_selection["outcome"],
                    "selection_reason": _capability_selection[
                        "selection_reason"],
                    "selected": [
                        {"provider": c.get("provider"),
                         "model": c.get("model"),
                         "quality": c.get("quality"),
                         "effective_cost": c.get("effective_cost"),
                         "evidence_state": c.get("evidence_state")}
                        for c in _capability_selection["ranked"][:8]
                    ],
                    "excluded": _capability_selection["excluded"][:20],
                    "task_type": task_type,
                    "workspace_id": workspace_id,
                    "tenant_id": self.tenant_id or "default",
                })
                if _capability_selection["outcome"] != "selected":
                    logger.warning(
                        "capability route: no suitable configured model for "
                        "profile %s v%s — %s (excluded=%s)",
                        _capability.name, _capability.version,
                        _capability_selection["selection_reason"],
                        _capability_selection["excluded"][:4])
                    return AwaitableResult([])
                _capability_order = {
                    (c["provider"], c["model"]): index
                    for index, c in enumerate(
                        _capability_selection["ranked"])
                }
                candidates = list(_capability_selection["ranked"])

            # Second pass: compute value_score with a pool-relative cost floor.
            # Free models are floored at ~half the median PAID cost in this
            # candidate pool, so they remain cheap-but-finite: a free model
            # still beats an equal-quality paid model, but a substantially-
            # higher-quality paid model can win (Bug 8). The factor (0.5) is
            # chosen so that quality gaps (squared in the numerator) overcome
            # the price advantage: quality 0.95 paid beats quality 0.5 free,
            # while quality-0.9 free still beats quality-0.9 paid.
            paid_costs = sorted(c["cost"] for c in candidates if c["cost"] > 0)
            if paid_costs:
                median_paid = paid_costs[len(paid_costs) // 2]
                relative_floor = max(median_paid * 0.5, 1e-9)
            else:
                relative_floor = 1e-9  # all-free pool — original behavior

            # --- Cost-priority mode (small structured tasks) ----------------
            # A planning/extraction/NL→SQL call produces a few hundred tokens of
            # JSON, so the reply-quality spread among flash-class models is a
            # couple of points while their prices differ by >2.5x. The default
            # score rewards quality disproportionately: it breaks down as
            # (quality²) vs (relative cost), and because effective_cost is
            # normalized to the cheapest candidate, the quality term is what
            # actually separates neighbours. Measured on the live pool
            # (estimated_tokens=3000):
            #
            #   model                            quality  eff.cost   score   rank
            #   z-ai/glm-5.3-flash                  92    3.25e-7   26043     1
            #   qwen/qwen3.8-flash                  90    3.10e-7   26129     2
            #   deepseek/deepseek-v4-flash-0731     88    1.225e-7  63216     3 <- cheapest
            #
            # So the cheapest model by a factor of 2.65 loses to a 5%
            # quality edge. For a task whose answer is a small JSON object that
            # is the wrong trade, and it is why "flash" workloads drifted onto
            # 2-6x pricier models.
            #
            # Cost-priority instead ranks by PRICE with a quality floor: never
            # spend more for a worse small-plan model, but do not drop below a
            # model that is genuinely deficient just to save fractions of a
            # cent. The floor is deliberately a filter, not a tiebreak, so the
            # ordering itself is unambiguously cost-first (auditable).
            #
            # Resolution: an explicit argument wins; otherwise the task type
            # decides. Only small-verdict workloads opt in — user-facing
            # generation (chat replies, drafting) keeps quality-weighted BPC.
            _COST_PRIORITY_TASKS = {
                "extraction", "planning", "classification", "routing",
                "nl2sql", "structured_extract",
            }
            _cost_priority = (
                cost_priority
                if cost_priority is not None
                else (task_type or "").strip().lower() in _COST_PRIORITY_TASKS
            )
            if _capability_selection is not None:
                # The capability selector already ordered the eligible pool
                # by expected satisfactory cost/quality; do not re-enter the
                # legacy price-only path or relax below its floor.
                _cost_priority = False
            _COST_PRIORITY_MIN_QUALITY = 85
            if _cost_priority:
                # REASONING-MANDATORY models are latency-ineligible for
                # small-JSON tasks: they spend whole budgets on hidden
                # thinking even when the disable switch is accepted or
                # absent (live 2026-09-15/16: glm-5.3-flash took 75s per
                # planning call on a heavy prompt, blowing the 95s turn
                # budget turn after turn — the memo records the measured
                # rejection, so this is evidence-driven exclusion, not a
                # name heuristic). Any-model fallback if all quality-85+
                # candidates are reasoning-mandatory.
                _auth_dead = [
                    c for c in candidates
                    if f"{c.get('provider')}/{c.get('model')}" in _AUTH_FAILED
                ]
                if _auth_dead:
                    logger.info(
                        "BPC cost-priority: %d auth-failed pair(s) "
                        "benched (401 memo) — skipped before any dispatch",
                        len(_auth_dead))
                candidates = [
                    c for c in candidates
                    if f"{c.get('provider')}/{c.get('model')}"
                    not in _AUTH_FAILED
                ] or candidates
                _reasoning_locked = [
                    c for c in candidates
                    if f"{c.get('provider')}/{c.get('model')}"
                    in _REASONING_MANDATORY
                ]
                _above = [
                    c for c in candidates
                    if (c.get("quality") or 0) * 100 >= _COST_PRIORITY_MIN_QUALITY
                    and f"{c.get('provider')}/{c.get('model')}"
                    not in _REASONING_MANDATORY
                ]
                if not _above and _reasoning_locked:
                    _above = _reasoning_locked
                if _above:
                    _dropped = len(candidates) - len(_above)
                    if _dropped:
                        logger.info(
                            "BPC cost-priority: %d candidate(s) below quality "
                            "floor %d excluded (task_type=%s)",
                            _dropped, _COST_PRIORITY_MIN_QUALITY, task_type,
                        )
                    candidates = _above
                else:
                    logger.warning(
                        "BPC cost-priority: NO candidate clears quality floor %d "
                        "(task_type=%s) — ranking all %d candidates by cost",
                        _COST_PRIORITY_MIN_QUALITY, task_type, len(candidates),
                    )

            # Rate-aware pass: providers with custom RPM/TPM limits (e.g.
            # opencode-go) are penalized by their remaining headroom, and
            # hard-skipped once their budget is exhausted this window. Without
            # limits configured headroom is always 1.0 (no behavior change).
            #
            # Per-model extension (OpenCode Go quota accounting): each model
            # also carries a quota weight + optional per-model RPM/TPM limits.
            # A model with its own limits is hard-skipped INDEPENDENTLY (one
            # quota-hungry model can't take the whole provider down), and the
            # model's quota weight penalizes its value score so cheap models
            # win when quality parity holds.
            _rate_headroom_cache: Dict[str, float] = {}
            _monthly_exhausted: Dict[str, bool] = {}
            monthly_tpm_limit = self._monthly_tpm_limit()
            _lat_gate_relaxed = False
            _survivors = 0
            # Two-pass with a clean boundary: pass 0 applies the latency
            # gate; if NOTHING survives, pass 1 re-ranks without it (a slow
            # answer inside the deadline beats no answer — live 2026-09-22:
            # the gate narrowed generation to one rate-drained model and
            # the cascade died with every healthy-but-slower route gated).
            _pass_survivors = None
            for _gate_pass in (0, 1):
                candidates = list(candidates) if _gate_pass == 0 else candidates
                _lat_gate_relaxed = _gate_pass == 1
                if _gate_pass == 1:
                    logger.warning(
                        "BPC latency gate excluded EVERY candidate — "
                        "re-ranking once without it (a slow answer inside "
                        "the deadline beats no answer)")
                for c in candidates:
                    provider_id = c["provider"]
                    model_id = c["model"]

                    # Monthly subscription allowance hard-skip (opt-in via
                    # OPENCODE_MONTHLY_TPM). Weighted against each model's quota
                    # weight, so heavy models drain the allowance faster.
                    if monthly_tpm_limit:
                        if provider_id not in _monthly_exhausted:
                            _monthly_exhausted[provider_id] = self._monthly_budget_exhausted(
                                provider_id, monthly_tpm_limit
                            )
                        if _monthly_exhausted[provider_id]:
                            logger.info(
                                f"BPC skipped {provider_id} — monthly subscription "
                                f"quota exhausted (limit={monthly_tpm_limit})"
                            )
                            continue

                    # Per-model headroom when the model has its own limits; falls
                    # back to the provider headroom otherwise.
                    #
                    # INTERACTIVE RESERVE (RCA 2026-09-22): background calls
                    # (ingestion triggers, extraction, learning loops — anything
                    # outside an interactive chat request) are admitted only
                    # ABOVE the reserve fraction, so the last slice of every
                    # window stays available for user-facing turns. During the
                    # measured incident, background draft/extraction calls
                    # drained the fleet mid-turn; interactive ranking then saw
                    # headroom=0.00 with nothing left to cascade to.
                    from core.llm.interactive_context import (
                        interactive_rate_reserve,
                        interactive_structured_wait,
                        is_interactive_chat,
                    )

                    _reserve = (
                        0.0 if is_interactive_chat() else interactive_rate_reserve())
                    # LATENCY GATE (interactive only): a pair whose observed
                    # structured latency cannot fit an interactive turn's
                    # serial chain is skipped for interactive calls — background
                    # work may still use it (live 2026-09-22: kimi-k2.7-code at
                    # ~50s/call starved the canvas-edit leg even with every
                    # constraint honored).
                    # Two-pass: pass 2 (after the loop found zero candidates)
                    # drops the latency gate — observed live 2026-09-22: the
                    # gate narrowed interactive generation to ONE model whose
                    # rate budget then drained, and the cascade died with every
                    # healthy-but-slower route gated ("BPC skipped opencode-
                    # go/... 36×"). A slow answer inside the turn deadline
                    # beats no answer; the gate stays a PREFERENCE, not a
                    # hard exclusion at the last resort.
                    _lat_max = (
                        max(
                            _interactive_structured_max_seconds(),
                            interactive_structured_wait(),
                        )
                        if (is_interactive_chat() and not _lat_gate_relaxed
                            and (_capability is None
                                 or "structured" in
                                 _capability.required_capabilities
                                 or requires_structured))
                        else 0.0)
                    _lat_key = f"{provider_id}/{model_id}"
                    if _lat_max and _MODEL_STRUCTURED_LATENCY.get(
                            _lat_key, 0.0) > _lat_max:
                        logger.info(
                            f"BPC skipped {_lat_key} — observed structured "
                            f"latency "
                            f"{_MODEL_STRUCTURED_LATENCY[_lat_key]:.0f}s > "
                            f"interactive cap {_lat_max:.0f}s"
                        )
                        ranking_skips.append({
                            "route": _lat_key, "reason": "latency_cap",
                            "stage": "ranking",
                            "observed_s": round(
                                _MODEL_STRUCTURED_LATENCY.get(_lat_key, 0.0), 1),
                            "observed_age_s": (
                                round(time.time()
                                      - _MODEL_STRUCTURED_LATENCY_AT[_lat_key], 1)
                                if _lat_key in _MODEL_STRUCTURED_LATENCY_AT
                                else None),
                            "cap_s": round(_lat_max, 1),
                            "interactive": True,
                        })
                        continue
                    # KNOWN-UNSERVED ROUTES ARE NOT SURVIVORS (2026-09-30,
                    # frozen trace structured-f2b2a1aa1bc2): the catalog
                    # veto used to fire only in the cascade loop, AFTER
                    # ranking — so doomed routes (10 catalog-stale + 15
                    # unservable) got rate-headroom here, pass 0's survivor
                    # pool never emptied, and the latency-relaxation pass
                    # never ran while the ONLY dispatchable routes sat
                    # latency-capped (dispatched: false, 25 examined). A
                    # route discovery positively excludes is a doomed 400
                    # for every path; it must not count as a survivor in
                    # EITHER pass.
                    if self._ranked_model_is_known_unserved(
                            provider_id, model_id):
                        ranking_skips.append({
                            "route": f"{provider_id}/{model_id}",
                            "reason": "catalog_not_in_provider",
                            "stage": "ranking",
                        })
                        continue
                    model_headroom = self.rate_tracker.get_model_headroom(provider_id, model_id)
                    if model_headroom <= _reserve:
                        logger.info(
                            f"BPC skipped {provider_id}/{model_id} — per-model rate "
                            f"budget {'exhausted' if _reserve == 0.0 else 'below the interactive reserve'} "
                            f"(headroom={model_headroom:.2f}"
                            + (f", reserve={_reserve:.2f}" if _reserve else "") + ")"
                        )
                        ranking_skips.append({
                            "route": f"{provider_id}/{model_id}",
                            "reason": "model_rate_budget", "stage": "ranking",
                            "headroom": round(float(model_headroom), 3),
                            "reserve": round(float(_reserve), 3),
                        })
                        continue

                    if provider_id not in _rate_headroom_cache:
                        _rate_headroom_cache[provider_id] = self.rate_tracker.get_headroom(provider_id)
                    headroom = _rate_headroom_cache[provider_id]
                    if headroom <= _reserve:
                        logger.info(
                            f"BPC skipped {provider_id} — custom rate budget "
                            f"{'exhausted' if _reserve == 0.0 else 'below the interactive reserve'} "
                            f"(headroom={headroom:.2f}"
                            + (f", reserve={_reserve:.2f}" if _reserve else "") + ")"
                        )
                        ranking_skips.append({
                            "route": provider_id,
                            "reason": "provider_rate_budget",
                            "stage": "ranking",
                            "headroom": round(float(headroom), 3),
                            "reserve": round(float(_reserve), 3),
                        })
                        continue
                    c["headroom"] = headroom
                    c["model_headroom"] = model_headroom
                    c["quota_weight"] = self.rate_tracker.get_model_weight(provider_id, model_id)
                    _survivors += 1

                # Survivors of THIS pass only: drop exhausted providers so
                # they can't leak into the ranked output or break the
                # value-score sort below. The ORIGINAL candidate list is
                # preserved for a possible relaxed second pass.
                _survivor_pool = [c for c in candidates if "headroom" in c]
                if _survivor_pool:
                    candidates = _survivor_pool
                    break
                # Pass 0 emptied: loop continues into pass 1 (gate relaxed),
                # re-iterating the ORIGINAL candidates without the gate.

            # Hard price ceiling (P2.3): optional per-Mtok cap so a mis-ranked
            # expensive model can never win by default. 0/empty disables the
            # guard, i.e. no behavior change unless the operator opts in.
            try:
                _max_price_per_mtok = float(
                    os.getenv("ATOM_BPC_MAX_PRICE_PER_MTOK", "0") or 0)
            except (TypeError, ValueError):
                _max_price_per_mtok = 0.0
            if _max_price_per_mtok > 0:
                candidates = [
                    c for c in candidates
                    if (c.get("cost", 0) * 1e6) <= _max_price_per_mtok
                ]

            for c in candidates:
                normalized_cost = max(c["cost"], relative_floor)
                # BPC Score: Higher is better value.
                # Squaring quality penalizes low-end models for complex tasks.
                # The headroom factor (0.25–1.0) deprioritizes providers that
                # are approaching their custom rate ceiling without an abrupt
                # cliff — the router still prefers them at 95% quality parity
                # but a healthy provider wins as limits tighten.
                # The quota factor (0.25–1.0) penalizes quota-hungry OpenCode Go
                # models: weight 1.0 (flash-equivalent) scores 1.0, a ~12x
                # heavier model ~0.61, a ~43x heavier model ~0.47 — a mild
                # routing preference that only matters at quality parity (the
                # model's per-token price is already in ``cost``, so this only
                # nudges, never overrides, quality).
                quota_factor = 1.0
                weight = c.get("quota_weight") or 1.0
                if weight > 1.0:
                    quota_factor = max(0.25, min(1.0, (1.0 / weight) ** 0.2))
                # Latency/health factor (P1.6): the provider health monitor
                # already folds rolling success rate (70%) and average latency
                # (30%; 5s -> 0) into one score. Use it as a mild multiplier so
                # a cheap-but-slow/unreliable provider does not outrank a
                # healthy one at quality parity. Unknown providers stay 1.0.
                health_factor = 1.0
                try:
                    _hs = self.health_monitor.get_health_score(c["provider"])
                    if _hs is not None:
                        health_factor = max(0.5, min(1.0, float(_hs)))
                except Exception:  # noqa: BLE001 — telemetry is advisory only
                    pass
                c["value_score"] = (
                    ((c["quality"] ** 2) / (normalized_cost * 1e6))
                    * max(0.25, c["headroom"])
                    * quota_factor
                    * health_factor
                    * c.get("endpoint_penalty", 1.0)
                )
                # Cost-priority ranks on PRICE (see the _cost_priority block):
                # the pool has already been floored on quality above. The key is
                # the raw cost and the sort is ASCENDING — negating it here and
                # sorting ascending selected the most expensive model first.
                c["cost_rank_key"] = c["cost"]


            
            # Sort by Value Score (Descending). In cost-priority mode the pool
            # is already floored on quality, so the ordering key is price
            # (cheapest first) — see the _cost_priority block above for why.
            if _cost_priority:
                candidates.sort(key=lambda x: x["cost_rank_key"])
                if len({c.get("provider") for c in candidates}) > 1:
                    candidates = _interleave_provider_families(candidates)
                    logger.info(
                        "BPC cost-priority provider diversity applied "
                        "(task_type=%s)", task_type)
                if candidates:
                    logger.info(
                        "BPC cost-priority active (task_type=%s): cheapest "
                        "capable model %s/%s (eff.cost=%.3e, quality=%s, "
                        "default score would have picked %s)",
                        task_type,
                        candidates[0]["provider"], candidates[0]["model"],
                        candidates[0]["cost"], candidates[0]["quality"],
                        max(candidates, key=lambda c: c["value_score"])["model"],
                    )
            else:
                candidates.sort(key=lambda x: x["value_score"], reverse=True)
            
            # Filter by plan restrictions. Plan gating is for MANAGED
            # (platform-billed) keys only: an env-provided key IS the
            # operator's own credential (see env_key_providers note in
            # __init__), so plan allowlists must not zero out its candidates.
            # A local provider — registered (``local_*``) OR the
            # auto-initialized runtime (``ollama``, F5) — is the workspace's
            # own hardware: it bills nobody, so a free-plan allowlist of
            # platform models must not hide it either.
            def _plan_applies(provider_id: str) -> bool:
                own_keys = getattr(self, "env_key_providers", set())
                if provider_id in own_keys or \
                        not _provider_is_cloud(provider_id, self._local_routes):
                    return False
                return is_managed_service

            def is_model_approved(
                model_id: str, allowed_list: any,
                provider_id: Optional[str] = None,
            ) -> bool:
                # The local runtime is the authority for its own models: the
                # remote catalog carries no capability data for pulled names,
                # and its conservative default hid working local models
                # (llama3.1:8b serves tools even though the cache is silent).
                # Availability + pulled-model gating happens at candidate
                # time; a local model that genuinely lacks tools surfaces a
                # normal call error like any other provider mismatch.
                # A REGISTERED route's own record is equally authoritative —
                # with the registration's declared tools support (J2).
                # F5: the local-authority rule keys on the route's PROVIDER
                # (the runtime that will serve the call), not on a bare
                # "ollama/"-prefixed model id — the documented local runtime
                # serves bare names like ``llama3.1:8b``.
                own_route = (self._local_routes or {}).get(model_id)
                if own_route is not None:
                    if (requires_tools or requires_structured) and \
                            not own_route["supports_tools"]:
                        return False
                else:
                    pid = str(provider_id or "").strip().lower()
                    is_local = (
                        model_id.lower().startswith("ollama/")
                        or pid in _LOCAL_PROVIDER_IDS
                        or pid.startswith("local")
                    )
                    if (
                        (requires_tools or requires_structured)
                        and not is_local
                        and not self._model_supports_tools(model_id)
                    ):
                        return False

                if allowed_list == "*" or "*" in allowed_list:
                    return True
                
                # Flexible matching: check if any allowed model name is part of the actual model_id
                model_id_lower = model_id.lower()

                return any(m.lower() in model_id_lower for m in allowed_list)

            for c in candidates:
                allowed_models = (
                    "*" if relax_tier else
                    MODEL_TIER_RESTRICTIONS.get((tenant_plan or "free").lower(), MODEL_TIER_RESTRICTIONS["free"])
                    if _plan_applies(c["provider"]) else "*"
                )
                if is_model_approved(c["model"], allowed_models, c["provider"]):
                    ranked_options.append((c["provider"], c["model"]))

            # Availability-first fail-open: the pricing cache's capability
            # inference can mark genuinely tool-capable models False (and a
            # failed cache refresh leaves it empty), so the filter can
            # eliminate EVERY candidate — observed live as a total agent
            # outage on a structured ReAct request. Structured-only requests
            # degrade gracefully (instructor falls back to prompt-based
            # extraction), so the capability filter fails open with a warning
            # rather than zeroing out the fleet. requires_tools stays HARD —
            # an agentic loop without tool-calling is broken no matter what.
            # Plan/allowlist filtering also stays hard (that's entitlement).
            if not ranked_options and candidates and not requires_tools:
                logger.warning(
                    "BPC capability filter eliminated all %d candidates "
                    "(tools/structured metadata missing or conservative) — "
                    "failing open so routing continues",
                    len(candidates),
                )
                ranked_options = [(c["provider"], c["model"]) for c in candidates]

            policy = getattr(self, "provider_policy", None)
            if policy is not None:
                ranked_options = policy.filter_routes(ranked_options)
            if ranked_options:
                # Hand the ranking-stage skips to the correlated exhaustion
                # record (best-effort attr: concurrent rankings may interleave
                # — the record is diagnostic, slight cross-talk is acceptable
                # and the stage field keeps the classes distinguishable).
                self._last_ranking_skips = ranking_skips[:25]
                if _capability_order:
                    ranked_options.sort(key=lambda route: _capability_order.get(
                        tuple(route), 10**9))
                reconciled = self._reconcile_ranked_routes(ranked_options)
                try:
                    _ranked_routes = {tuple(route) for route in reconciled}
                    _pair = self._preference_pair()
                    if _pair is not None and tuple(_pair) in _ranked_routes:
                        _preferred = self._apply_preferred_route(
                            reconciled, requires_tools=requires_tools,
                            requires_structured=requires_structured,
                            estimated_tokens=estimated_tokens)
                        if all(tuple(route) in _ranked_routes
                               for route in _preferred):
                            reconciled = _preferred
                except Exception as _pref_err:  # noqa: BLE001 — preference is additive
                    logger.debug("preferred-route reorder skipped: %r", _pref_err)
                if reconciled:
                    _top = tuple(reconciled[0])
                    _top_candidate = next(
                        (c for c in candidates
                         if (c["provider"], c["model"]) == _top), None)
                    _top_value = (
                        f"{_top_candidate['value_score']:.2f}"
                        if _top_candidate is not None else "n/a")
                    logger.info(
                        f"BPC Ranking Successful for "
                        f"{getattr(complexity, 'value', complexity)}: "
                        f"Top route {_top[0]}/{_top[1]} "
                        f"(Value: {_top_value})")
                return AwaitableResult(reconciled)
                
        except Exception as e:
            logger.debug(f"BPC ranking failed, falling back to static mapping: {e}")
            if _capability is not None and _capability.policy == "quality_critical":
                detail = {
                    "outcome": "no_suitable",
                    "profile": _capability.metadata(),
                    "selection_reason": (
                        "capability ranking failed before an eligible route "
                        "could be established"),
                    "error": str(e)[:300],
                }
                record_capability_decision({
                    "event": "ranking_error", **detail,
                    "workspace_id": workspace_id,
                    "tenant_id": self.tenant_id or "default",
                })
                return AwaitableResult([])
        
        # 2. Static Fallback (if BPC logic fails or cache empty)
        if complexity == QueryComplexity.SIMPLE:
            provider_priority = ["deepseek", "minimax", "qwen", "moonshot", "gemini", "opencode-go", "openai", "anthropic", "openrouter"]
        elif complexity == QueryComplexity.MODERATE:
            provider_priority = ["deepseek", "minimax", "qwen", "gemini", "moonshot", "opencode-go", "openai", "anthropic", "openrouter"]
        elif complexity == QueryComplexity.COMPLEX:
            provider_priority = ["gemini", "deepseek", "anthropic", "qwen", "minimax", "opencode-go", "openai", "moonshot", "openrouter"]
        else: # ADVANCED
            provider_priority = ["openai", "deepseek", "opencode-go", "anthropic", "qwen", "gemini", "moonshot", "minimax", "openrouter"]
        # LOCAL-ONLY PROVIDER BOUNDARY (owner directive 2026-10-15): the
        # STATIC fallback rotation is a fallback route — it must not
        # re-admit cloud providers the movement above excluded (the same
        # "fallback must not override the gates" contract the hard-gate
        # parity below already enforces for rate/context skips).
        provider_priority = [
            p for p in provider_priority
            if not _local_only_blocks_provider(p, self._local_routes)]
        # The static fallback rotation is a route source, not a policy
        # exemption. A forbidden provider cannot re-enter through a cache
        # miss or an exception in the dynamic ranker.
        policy = getattr(self, "provider_policy", None)
        if policy is not None:
            provider_priority = [
                p for p in provider_priority if policy.allows_provider(p)]
            if not provider_priority:
                logger.warning(
                    "[provider-policy] static fallback has no allowed "
                    "provider (allowed=%s revision=%s)",
                    sorted(getattr(policy, "allowed_providers", []) or []),
                    getattr(policy, "revision", "?"))
                return AwaitableResult([])

        capability_blocked_options: List[tuple] = []

        # Hard-gate parity with the dynamic ranker above. The static fallback
        # exists to recover from pricing-cache misses/exceptions — NOT to
        # override the rate/monthly/context hard-skips: whenever those gates
        # empty the dynamic pool (e.g. the SIMPLE quality floor leaves only
        # one candidate), falling through here re-added the exact exhausted
        # provider the gates had just excluded, routing into guaranteed 429s.
        FALLBACK_MIN_CONTEXT = {
            QueryComplexity.SIMPLE: 4000,
            QueryComplexity.MODERATE: 8000,
            QueryComplexity.COMPLEX: 16000,
            QueryComplexity.ADVANCED: 32000,
        }
        fallback_min_context = FALLBACK_MIN_CONTEXT.get(complexity, 8000)
        fallback_monthly_tpm_limit = self._monthly_tpm_limit()

        if not required_capability:
            if excluded_models is None:
                self._refresh_excluded_cache()
                excluded_models = set(self.excluded_models)
        elif capability_index is None:
            capability_index = self._load_capability_index()

        for provider_id in provider_priority:
            if provider_id in self.clients:
                models = COST_EFFICIENT_MODELS.get(provider_id, {})
                model = models.get(complexity, "gpt-4o-mini")

                policy = getattr(self, "provider_policy", None)
                if (
                    policy is not None
                    and not policy.allows(provider_id, model)
                ):
                    continue

                # Same frontier-reserved floor as the dynamic pool: a
                # misconfigured COST_EFFICIENT_MODELS slot must not route the
                # flagship into easier work.
                _min_complexity = _frontier_reserved_floor(model)
                if _min_complexity is not None and (
                    _COMPLEXITY_ORDER.get(complexity, -1)
                    < _COMPLEXITY_ORDER[_min_complexity]
                ):
                    continue

                # Same hard gates as the dynamic ranker's rate-aware pass:
                # provider/per-model headroom, monthly subscription quota,
                # and the provider-level context clamp. Headroom uses the
                # same INTERACTIVE RESERVE as the dynamic pool (RCA
                # 2026-09-22): background calls are admitted only above the
                # reserved fraction.
                from core.llm.interactive_context import (
                    interactive_rate_reserve,
                    is_interactive_chat,
                )

                _fb_reserve = (
                    0.0 if is_interactive_chat() else interactive_rate_reserve())
                # NOTE: the dynamic pool relaxes this gate at the last
                # resort (a slow answer beats none — live 2026-09-22); this
                # static fallback pool keeps the hard gate: its slots are
                # the cheap/fast COST_EFFICIENT picks that sit under the
                # cap anyway, and the dynamic relaxation covers callers
                # that fall through here empty.
                _fb_lat_max = (
                    _interactive_structured_max_seconds()
                    if is_interactive_chat() else 0.0)
                if _fb_lat_max and _MODEL_STRUCTURED_LATENCY.get(
                        f"{provider_id}/{model}", 0.0) > _fb_lat_max:
                    continue
                if self.rate_tracker.get_headroom(provider_id) <= _fb_reserve:
                    continue
                if self.rate_tracker.get_model_headroom(provider_id, model) <= _fb_reserve:
                    continue
                if fallback_monthly_tpm_limit and self._monthly_budget_exhausted(
                    provider_id, fallback_monthly_tpm_limit
                ):
                    continue
                provider_max_context = self.rate_tracker.get_max_context(provider_id)
                if (
                    provider_max_context is not None
                    and provider_max_context < fallback_min_context
                ):
                    continue

                # Check Tool/Structured Support (Phase 6.6 / BUG-113): the
                # dynamic pricing cache is authoritative for capabilities.
                # requires_tools is a HARD requirement (an agentic loop
                # without tool-calling is broken no matter what), while
                # structured-only blocks are soft — instructor degrades to
                # prompt-based extraction, so they may fail open below when
                # the filter would otherwise zero out the whole ranking.
                try:
                    capability_blocked = (
                        (requires_tools or requires_structured)
                        and not self._model_supports_tools(model)
                    )
                except Exception:
                    capability_blocked = False  # cache unavailable — best-effort
                if capability_blocked and provider_id == "deepseek" and model == "deepseek-v3.2-speciale":
                    # The r2 downgrade resolves the block outright (r2 is the
                    # known tool-capable variant).
                    model = "deepseek-r2"
                    capability_blocked = False
                if capability_blocked and requires_tools:
                    continue

                if required_capability:
                    if not self._filter_by_capabilities(model, required_capability, capability_index):
                        continue
                elif excluded_models is not None and model in excluded_models:
                    continue

                if self._fabrication_benched(provider_id, model):
                    continue

                if not is_managed_service:
                    ranked_options.append((provider_id, model))
                    continue

                # Plan gating applies to managed keys only (env keys are the
                # operator's own — see _plan_applies in the BPC path).
                allowed_models = (
                    "*" if relax_tier else
                    MODEL_TIER_RESTRICTIONS.get((tenant_plan or "free").lower(), MODEL_TIER_RESTRICTIONS["free"])
                    if (is_managed_service and provider_id not in getattr(self, "env_key_providers", set())) else "*"
                )

                # Substring approval, mirroring is_model_approved() in the BPC
                # path: the tier allowlists carry short names ("claude-3-haiku")
                # while COST_EFFICIENT_MODELS carries dated variants
                # ("claude-3-haiku-20240307"). Exact membership matched nothing,
                # so a free-plan tenant got zero ranked models whenever BPC was
                # unavailable (pricing cache down / cache-router failure).
                if "*" in allowed_models or any(
                    m.lower() in model.lower() for m in allowed_models
                ):
                    ranked_options.append((provider_id, model))
                elif capability_blocked:
                    # Blocked by capability AND outside the plan allowlist —
                    # a fail-open candidate (plan check stays the hard
                    # entitlement; see the fail-open below).
                    capability_blocked_options.append((provider_id, model))

        # Availability-first fail-open (mirrors the BPC path): structured-only
        # requests degrade gracefully, so the capability filter fails open
        # with a warning rather than returning zero options. requires_tools
        # stays hard — a non-tool model is useless to an agentic loop.
        if not ranked_options and capability_blocked_options and not requires_tools:
            logger.warning(
                "Static fallback capability filter eliminated all %d options "
                "(tools/structured metadata missing or conservative) — failing "
                "open so routing continues",
                len(capability_blocked_options),
            )
            ranked_options = capability_blocked_options

        # Phase 68-Q: Boost Qwen to top if available and requested
        if "qwen" in self.clients:
            qwen_option = next(((p, m) for p, m in ranked_options if p == "qwen"), None)
            if qwen_option:
                ranked_options.remove(qwen_option)
                ranked_options.insert(0, qwen_option)

        # GATEWAY-FAMILY DIVERSITY CHECK: if the final ranking is
        # concentrated on one gateway family, the caller has zero
        # cross-provider fallback regardless of candidate count. Log it
        # so the operator sees the concentration (the topology finding
        # from the audit — 118 candidates, one upstream).
        try:
            if len(ranked_options) > 1:
                _fam_counts = self._gateway_families(ranked_options)
                if len(_fam_counts) == 1:
                    _only = next(iter(_fam_counts))
                    logger.warning(
                        "BPC: all %d ranked candidates are on ONE gateway "
                        "family (%s) — no cross-provider fallback "
                        "diversity for this call",
                        len(ranked_options), _only)
        except Exception:  # noqa: BLE001 — observability only
            pass

        policy = getattr(self, "provider_policy", None)
        if policy is not None:
            ranked_options = policy.filter_routes(ranked_options)
        reconciled = self._reconcile_ranked_routes(ranked_options)
        # INSTALLATION-LEVEL PREFERENCE (2026-10-08, owner correction 2):
        # ATOM_PREFERRED_LLM_PROVIDER / ATOM_PREFERRED_LLM_MODEL (env or
        # the runtime-settings UI row — the cataloged, supported surface)
        # reorder the ranking when — and ONLY when — the configured pair
        # passes the SAME eligibility the ranking applies: client built,
        # provider and model not on cooldown, catalog-served (or not
        # known-unserved where discovery never succeeded), and capability
        # compatible (tools/structured for this call). A preference is
        # ORDER, not a bypass: quality, cooldown, authorization and plan
        # controls are untouched, and an ineligible preference leaves
        # the ranking unchanged with the precise reason logged and
        # carried on ``last_preference_diagnosis`` for the
        # unavailable-route error below it.
        try:
            reconciled = self._apply_preferred_route(
                reconciled, requires_tools=requires_tools,
                requires_structured=requires_structured,
                estimated_tokens=estimated_tokens)
        except Exception as _pref_err:  # noqa: BLE001 — preference is additive
            logger.debug("preferred-route reorder skipped: %r", _pref_err)
        return AwaitableResult(reconciled)

    _PREF_LAST_DIAGNOSIS: str = ""

    def _preference_pair(self) -> Optional[tuple]:
        """The configured installation-level (provider, model), or None.

        The saved provider policy's preferred pair is the first source;
        the legacy env/catalog pair remains the fallback. A preference is
        still only an ordering hint and is rechecked against the policy
        before it can be inserted.
        """
        policy = getattr(self, "provider_policy", None)
        if policy is not None and policy.preferred:
            return policy.preferred
        provider = str(os.getenv("ATOM_PREFERRED_LLM_PROVIDER",
                                 "") or "").strip()
        model = str(os.getenv("ATOM_PREFERRED_LLM_MODEL", "") or "").strip()
        if provider and model:
            return (provider, model)
        try:
            from core.runtime_settings import get_setting

            provider = provider or str(
                get_setting("ATOM_PREFERRED_LLM_PROVIDER", "") or "").strip()
            model = model or str(
                get_setting("ATOM_PREFERRED_LLM_MODEL", "") or "").strip()
        except Exception:  # noqa: BLE001 — settings optional
            pass
        if provider and model:
            return (provider, model)
        return None

    def _apply_preferred_route(
        self, options: List[tuple], requires_tools: bool = False,
        requires_structured: bool = False, **kwargs: Any,
    ) -> List[tuple]:
        pair = self._preference_pair()
        if pair is None:
            BYOKHandler._PREF_LAST_DIAGNOSIS = ""
            return options
        provider_id, model = pair
        policy = getattr(self, "provider_policy", None)
        if policy is not None and not policy.allows(provider_id, model):
            BYOKHandler._PREF_LAST_DIAGNOSIS = (
                f"preferred route {provider_id}/{model} is outside the "
                f"provider policy (revision {policy.revision})")
            logger.warning("[provider-policy] %s",
                           BYOKHandler._PREF_LAST_DIAGNOSIS)
            return options
        if (provider_id, model) in [tuple(o) for o in options[:1]]:
            BYOKHandler._PREF_LAST_DIAGNOSIS = ""
            return options  # already primary — nothing to do
        reasons: List[str] = []
        if provider_id not in self.clients:
            reasons.append(
                f"no client built for provider '{provider_id}' "
                "(credential not configured)")
        if self._provider_cooldown_active(provider_id):
            reasons.append(f"provider '{provider_id}' is on cooldown")
        if self._model_cooldown_active(provider_id, model):
            reasons.append(f"model '{provider_id}/{model}' is on cooldown")
        if not (self._provider_serves_model(provider_id, model)
                or not self._ranked_model_is_known_unserved(
                    provider_id, model)):
            reasons.append(
                f"'{model}' is not in provider '{provider_id}'s discovered "
                "catalogue")
        try:
            if (requires_tools or requires_structured) \
                    and not self._model_supports_tools(model):
                reasons.append(
                    f"'{model}' does not support the tools/structured "
                    "capability this call requires")
        except Exception:  # noqa: BLE001 — capability check advisory here
            pass
        # CONTEXT CAPACITY (2026-10-08 owner dispatch item 2): the
        # preference must retain the original call's eligibility
        # requirements — a 4096-context free model inserted for a ~17k-
        # char edit-planning call forced silent prompt truncation and a
        # bogus decline. The same window check the ranking applies
        # (get_context_window clamped by the request's estimated
        # tokens) gates the preference too.
        try:
            _est = int(kwargs.get("estimated_tokens") or 0)
            _win = self.get_context_window(model)
            if _win and _est and _est + 1000 > _win:
                reasons.append(
                    f"'{model}' window ({_win}) cannot hold the "
                    f"estimated request ({_est} tokens)")
        except Exception:  # noqa: BLE001 — window check advisory
            pass
        if requires_structured and f"{provider_id}/{model}" in (
                _STRUCTURED_PROTOCOL_UNSUPPORTED):
            reasons.append(
                f"'{provider_id}/{model}' is memoized as rejecting the "
                "structured protocol")
        if (provider_id, model) not in [tuple(o) for o in options] \
                and not reasons:
            # Eligible but unranked (e.g. below BPC's quality floor):
            # inserting it as primary is an EXPLICIT QUALITY-FLOOR
            # OVERRIDE — the operator's documented choice for THIS pair.
            # The floor still governs every other candidate and every
            # unpreferred call; the override is logged so it is visible
            # in dispatch traces.
            logger.info(
                "[preferred-route] %s/%s inserted as primary (operator "
                "preference; was outside the ranked set)", provider_id,
                model)
            BYOKHandler._PREF_LAST_DIAGNOSIS = ""
            return [(provider_id, model)] + list(options)
        if reasons:
            BYOKHandler._PREF_LAST_DIAGNOSIS = (
                f"preferred route {provider_id}/{model} ineligible: "
                + "; ".join(reasons))
            logger.info("[preferred-route] %s",
                        BYOKHandler._PREF_LAST_DIAGNOSIS)
            return options
        BYOKHandler._PREF_LAST_DIAGNOSIS = ""
        return [(provider_id, model)] + [
            o for o in options if tuple(o) != (provider_id, model)]

    def _llm_taint_check(self, text: str, provider_id: str, model: str) -> Optional[str]:
        """P4 prompt-taint gate. Returns a block reason under enforce mode,
        None when the call may proceed. Shadow mode logs only. Never raises."""
        if not (_LLM_TAINT_SHADOW or _LLM_TAINT_ENFORCE):
            return None
        try:
            from core.data_taint_tracker import assess_prompt_outbound

            decision = assess_prompt_outbound(text or "", provider_id, model)
        except Exception:
            return None
        if decision is None:
            return None
        if _LLM_TAINT_SHADOW:
            logger.warning(
                "llm_taint.shadow provider=%s model=%s max_observed=%s — %s "
                "(set ATOM_LLM_TAINT_ENFORCE=true to block)",
                provider_id, model, decision.get("max_observed"),
                decision.get("reason"),
            )
        if _LLM_TAINT_ENFORCE:
            return (
                "[LLM CALL BLOCKED] Prompt classified restricted-sensitivity "
                f"(potential PII/secrets); dispatch to {provider_id}/{model} "
                "denied by taint policy (ATOM_LLM_TAINT_ENFORCE)."
            )
        return None

    def refresh_credentials_if_changed(self) -> bool:
        """Rebuild clients when the durable key store revision changed.

        LLMService already rebuilds its cached handler, but chat/orchestrator
        call sites may hold a handler directly. This is the dispatch-time
        backstop: save, replace and delete all invalidate the provider clients
        and the negative cooldown/circuit-breaker state without a restart.
        """
        # Bare/partially-constructed handlers (BYOKHandler.__new__ is an
        # established test/tooling pattern) have no client snapshot to
        # rebuild; the backstop only applies to initialized handlers.
        if not hasattr(self, "credential_service") or not hasattr(
                self, "clients"):
            return False
        current = key_store_signature()
        if current == getattr(self, "credential_signature", None):
            return False
        self.invalidate_provider_failures()
        self._initialize_clients()
        self.credential_signature = current
        return True

    async def generate_response(
        self,
        prompt: str,
        system_instruction: str = "You are a helpful assistant.",
        model_type: str = "auto",  # "auto", "fast", "quality", or specific model
        temperature: float = 0.7,
        task_type: Optional[str] = None,
        prefer_cost: bool = True,
        agent_id: Optional[str] = None, # Phase 65
        chain_id: Optional[str] = None, # NEW Phase 11
        image_payload: Optional[str] = None, # Phase 14: Base64 or URL
        turn_index: int = 0, # NEW: Deterministic BPC
        cognitive_tier: Optional[str] = None,  # x-atom-tier override
        intent_override: Optional[str] = None,  # x-atom-intent override
        sticky_hint: Optional[tuple] = None,  # LKGP (provider, model) hint
        messages: Optional[List[Dict[str, Any]]] = None,  # Full conversation (chat path)
        max_tokens: Optional[int] = None,  # Per-call completion budget (None = ATOM_COMPLETION_MAX_TOKENS)
        estimated_tokens: Optional[int] = None,  # MEASURED input tokens, when the caller has them
        execution_id: Optional[str] = None,  # Optional server-owned execution attribution
        # Caller-owned, per-call transport metadata sink. The accepted route
        # writes ``finish_reason`` here. Optional and additive: callers that
        # only consume the text API keep working unchanged.
        finish_reason_sink: Optional[Dict[str, Any]] = None,
        # Caller-owned, per-call GENERATION OUTCOME sink. Every terminal
        # return writes ``success`` plus a typed ``reason`` (and diagnostics
        # for failures); the accepted routes write the real served
        # provider/model. ``LLMService.generate_completion`` passes one fresh
        # mapping per call and uses it to distinguish an accepted reply from
        # a provider/policy/budget failure whose text used to be returned
        # with ``success=True``. Optional and additive, so the legacy text
        # API keeps working unchanged.
        outcome_sink: Optional[Dict[str, Any]] = None,
        # Caller-owned ABSOLUTE ``time.monotonic()`` deadline for this
        # workflow step. ``None`` (every legacy caller) preserves the
        # historical dispatch path unchanged. When set, each physical
        # completion is refused before dispatch once the deadline has
        # passed, and its existing SDK timeout is capped to the remaining
        # budget with automatic SDK retries disabled for that call.
        caller_deadline: Optional[float] = None,
        disable_reasoning: bool = False,
        capability_profile: Optional[str] = None,
    ) -> str:
        """
        Generate a response using cost-optimized provider routing.
        Supports multimodal inputs (text + image) via `image_payload`.
        """
        self.refresh_credentials_if_changed()
        # Stage router: clear any stale decision carrier from a previous
        # structured call in this task — plain/fallback generations must not
        # write outcomes onto a prior turn's audit row. (The structured path
        # records its own attempts and re-sets the carrier per call.)
        try:
            from core.llm.stage_router import set_stage_decision_carrier

            set_stage_decision_carrier(None)
        except Exception:
            pass

        # R82: clear any stale resolved-model echo from a previous call in
        # this task so outcome feedback never attributes an old provider echo
        # to a new request.
        try:
            from core.llm.model_provenance import clear_resolved_model

            clear_resolved_model()
        except Exception:
            pass

        # Same staleness rule for the chain-of-thought and stop-reason
        # stashes: a call that produces no reasoning/stop reason must not
        # inherit the previous call's. The caller-owned sink is cleared in
        # the calling task so a retained sink cannot show an older reason
        # either; an accepted route below overwrites it with real provider
        # metadata.
        self._last_reasoning = None
        self._last_finish_reason = None
        if finish_reason_sink is not None:
            try:
                finish_reason_sink["finish_reason"] = None
            except Exception:
                pass
        # A retained outcome mapping must never leak a previous call's
        # success/reason/identity into this one. The sink is normally fresh
        # per call, but clearing here makes "unwritten" mean unknown even for
        # a reused mapping.
        if outcome_sink is not None:
            try:
                outcome_sink.clear()
            except Exception:
                pass

        # Phase 72: Trial Restriction Check
        if self._is_trial_restricted():
            logger.warning(f"AI Blocked: Trial expired for workspace {self.workspace_id}")
            return _failed_text_return(
                outcome_sink, "trial_restricted",
                "Trial Expired: Your free trial has ended. Please upgrade your plan in settings to continue using AI agents.")
        if not self.clients:
            if task_type == "agentic":
                # FOR DEMO: Return a mock JSON that continues the agentic loop
                if "Check my inbox" in prompt or "analyze" in prompt.lower() or "market" in prompt.lower():
                    _demo_text = json.dumps({
                        "thought": "The user wants a full end-to-end machinery quote and client analysis. I will start by performing the market analysis.",
                        "plan_update": ["Perform market analysis for brennan.ca", "Read inbound emails", "Calculate quote and save to Excel", "Update CRM", "Send final email with meeting invite"],
                        "action": "perform_market_analysis",
                        "action_input": {"client_url": "brennan.ca", "product_name": "5-Axis CNC Mill"},
                        "log": "> Starting Market Analysis for Brennan.ca...",
                        "deliverable": None
                    })
                    return _failed_text_return(
                        outcome_sink, "no_providers_configured",
                        _demo_text,
                        message=(
                            "No LLM provider is configured; a scripted agentic "
                            "demo response was returned instead."))
                _demo_text = json.dumps({
                    "thought": "LLM not initialized, but running in agentic demo mode.",
                    "action": "DONE",
                    "log": "AI Employee Demo Mode active (No API Keys found)."
                })
                return _failed_text_return(
                    outcome_sink, "no_providers_configured",
                    _demo_text,
                    message=(
                        "No LLM provider is configured; a scripted agentic "
                        "demo response was returned instead."))
            return _failed_text_return(
                outcome_sink, "no_providers_configured",
                "LLM Client not initialized (No API Keys configured).")
        
        # --- Budget Enforcement (Phase 56) ---
        if llm_usage_tracker.is_budget_exceeded(self.workspace_id):
            logger.warning(f"AI Generation Blocked: Budget exceeded for workspace {self.workspace_id}")
            return _failed_text_return(
                outcome_sink, "budget_exceeded",
                "🚨 BUDGET EXCEEDED: Your AI usage has reached 100% of your limit. Please increase your budget in Settings to continue.")

        try:
            # --- Tier & Pricing Mode Enforcement (Phase 59 Refinement) ---
            
            with get_db_session() as db:
                try:
                    tenant_plan = "free"
                    is_managed = True

                    workspace = db.query(Workspace).filter(Workspace.id == self.workspace_id).first()
                    if workspace and workspace.tenant_id:
                        tenant = db.query(Tenant).filter(Tenant.id == (self.tenant_id if self.tenant_id != "default" else workspace.tenant_id)).first()
                        if tenant:
                            # 1. Determine Plan level
                            plan_type = tenant.plan_type
                            tenant_plan = plan_type.value if hasattr(plan_type, 'value') else str(plan_type).lower()

                            # 2. Determine if Managed or BYOK (Phase 50 Hybrid Logic)
                            complexity = self.analyze_query_complexity(prompt, task_type)

                            # Agents always require tools (Phase 6.6)
                            requires_tools = _task_requires_tools(agent_id, task_type)

                            # Temporary provider check for key resolution
                            temp_provider_id, _ = await self.get_optimal_provider(
                                complexity, task_type, prefer_cost, tenant_plan,
                                is_managed_service=True, requires_tools=requires_tools,
                                turn_index=turn_index
                            )

                            # Key lookup must use the tenant the save route
                            # wrote under (the resolved row above), not the
                            # "default" sentinel this handler may still carry
                            # — the sentinel matches no stored scope, so a
                            # personal-edition key was invisible here too.
                            tenant_key = self.byok_manager.get_tenant_api_key(tenant.id, temp_provider_id)
                            if tenant_key:
                                is_managed = False  # Custom Key = BYOK
                            elif self.env_key_providers:
                                # AGPL self-hosted edition: an env-configured key is
                                # the user's own key — BYOK, never plan-restricted.
                                # (temp_provider_id may itself be skewed by the
                                # free-tier allow-list, so match on any env key.)
                                is_managed = False
                            elif tenant_plan.lower() in [p.lower() for p in BYOK_ENABLED_PLANS]:
                                is_managed = False  # Enterprise Plan = BYOK

                            # 3. Block Managed AI for Free Tier (Phase 59 User Req) - BYPASSED for AI Employee Demo
                            # We bypass this for 'agentic' task types to allow the demo to function.
                            # NOTE: the no-local-keys case is already handled by the `if not self.clients`
                            # gate above (LLM Client not initialized), so a separate restriction return
                            # here would be unreachable dead code.
                except Exception as e:
                    logger.warning(f"Failed to fetch tenant plan: {e}")

            # --- Phase 14-BYOK: Force BYOK behavior if local keys exist for agentic tasks ---
            if task_type == "agentic" and self.clients:
                is_managed = False
                tenant_plan = "enterprise" # Effectively unrestricted
                logger.info("Using local/BYOK mode for agentic task demo")

            # Analyze complexity (skipped when x-atom-tier override forces a tier)
            forced_tier_enum: Optional[CognitiveTier] = None
            if cognitive_tier:
                try:
                    forced_tier_enum = CognitiveTier(cognitive_tier.lower())
                    # Keep the real QueryComplexity enum — a plain string here
                    # crashes later at ``complexity.value`` (the success path
                    # logs it), turning EVERY forced-tier request into a fake
                    # "provider failure" after the model already answered.
                    complexity = QueryComplexity.COMPLEX
                except ValueError:
                    logger.warning(f"Invalid cognitive_tier override: {cognitive_tier}")
                    complexity = self.analyze_query_complexity(prompt, task_type)
            else:
                complexity = self.analyze_query_complexity(prompt, task_type)

            # --- Stage-router / caller model-type steering ---
            # Documented vocabulary: "auto", "fast", "quality", or a concrete
            # model name (stage_router.map_decision_to_model_type emits the
            # first three; the tier-escalation loop passes concrete models).
            # Previously this parameter was accepted and DROPPED, so an
            # enforced stage-router decision changed audit rows but never the
            # actual model selection. An explicit x-atom-tier override
            # (cognitive_tier) always wins over the soft steering.
            max_quality_override: Optional[int] = None
            pinned_model: Optional[str] = None
            if cognitive_tier is None and model_type and model_type != "auto":
                if model_type == "quality":
                    forced_tier_enum = CognitiveTier.HEAVY
                elif model_type == "fast":
                    max_quality_override = 89
                else:
                    pinned_model = model_type

            # Identify tool/structured requirements (Phase 6.6)
            requires_tools = _task_requires_tools(agent_id, task_type)

            # --- Phase 14: Vision Routing ---
            # If image payload exists, we MUST route to a model that supports vision (GPT-4o, Gemini 1.5 Pro)
            # We override the normal routing logic to prioritize Vision-Capable models
            requires_vision = image_payload is not None

            # Get ranked list of providers (forced_tier_enum drives min-quality
            # selection when an x-atom-tier override is present) — window-aware:
            # the conversation transcript plus prompt set the candidate
            # context floor.
            _est_input_chars = len(prompt or "") + sum(
                len(str(m.get("content") or ""))
                for m in (messages or []) if isinstance(m, dict)
            )
            # BYOK images count toward context: a typical image costs
            # ~85-1105 tokens depending on detail (OpenAI accounting) —
            # reserve the high case so window checks don't under-count.
            _image_tokens = 1106 if requires_vision else 0
            options = await self.get_ranked_providers(
                complexity, task_type, prefer_cost, tenant_plan, is_managed,
                requires_tools=requires_tools, requires_structured=False,
                turn_index=turn_index,
                cognitive_tier=forced_tier_enum,
                max_quality=max_quality_override,
                # A MEASURED count beats the char/4 estimate when the caller
                # has one. char/4 understates formula- and number-dense
                # evidence by up to 83% (measured: the same 18k chars cost
                # 4,510 tokens as prose and 8,208 as formulas), so the
                # window filter below could admit a model that cannot hold the
                # prompt. Falls back to the char heuristic when absent.
                estimated_tokens=(
                    int(estimated_tokens)
                    if estimated_tokens
                    else max(1000, _est_input_chars // 4) + _image_tokens
                ),
                # Vision turns rank ONLY vision-capable candidates up front —
                # the old flow ranked vision-blind and either fell back to a
                # lossy image-description pass or hard-pinned GPT-4o, which a
                # BYOK user without an OpenAI key cannot call.
                required_capability=("vision" if requires_vision else None),
                **({"capability_profile": capability_profile} if capability_profile is not None else {}),
            )

            # --- LKGP (Last-Known-Good-Path) sticky boost ---
            # If the session has a last-known-good (provider, model) from a
            # prior successful turn AND that pair is in the candidate list,
            # boost it to position 0 for multi-turn consistency. Evidence:
            # vLLM #1439, Vercel, LLM Gateway — all recommend session
            # stickiness. Falls through silently if the sticky pair is absent
            # or unhealthy.
            if sticky_hint and len(sticky_hint) == 2:
                _sp, _sm = sticky_hint
                sticky_pair = (_sp, _sm)
                if sticky_pair in options:
                    options.remove(sticky_pair)
                    options.insert(0, sticky_pair)
                    logger.debug(f"[LKGP] boosted {_sp}/{_sm} to position 0")

            # --- Intent detection (domain classifier) ---
            # Detects the routing-relevant domain (coding, reasoning, etc.) and
            # feeds it to the learning router so per-model predictors learn
            # intent-specific preferences. Best-effort: any error leaves intent
            # as None and routing behaves as before. An explicit override (from
            # the x-atom-intent header path) skips detection.
            detected_intent = intent_override
            if detected_intent is None:
                try:
                    from core.llm.intent_detector import get_intent_detector
                    _ir = get_intent_detector().detect(prompt)
                    if _ir.category is not None and _ir.confidence >= 0.5:
                        detected_intent = _ir.category
                except Exception:
                    logger.debug("Intent detection failed; continuing without", exc_info=True)

            # --- Learning-router re-ranking (flag-gated, phase 2 of rollout) ---
            # When enabled and a trained predictor exists for this tenant/task,
            # re-order BPC's already-filtered candidate list using the learned
            # satisfaction signal. Never adds/removes candidates — only re-orders
            # — so the live pricing-cache (not the router's stale registry)
            # remains the source of truth for which models are eligible. Cold
            # start (no predictor) leaves BPC order untouched. Best-effort: any
            # error falls back to BPC order so the hot path never breaks.
            options = await self._rerank_with_learning(options, prompt, task_type, intent=detected_intent)

            # --- Concrete-model pinning (model_type = specific model) ---
            # Hoist every candidate serving the requested concrete model to the
            # front (provider order preserved) so the tier-escalation loop's
            # explicit choice is attempted first; the remaining ranked
            # candidates stay available as fallback.
            if pinned_model:
                pinned_opts = [(p, m) for p, m in options if m == pinned_model]
                if pinned_opts:
                    rest_opts = [(p, m) for p, m in options if m != pinned_model]
                    options = pinned_opts + rest_opts
                    logger.debug(f"[model-type] pinned '{pinned_model}' candidates to front")

            # Capture the decision id minted by _rerank_with_learning (if any) in
            # a local so EVERY provider attempt in the fallback loop below can
            # correlate its feedback back to the same prompt features. Previously
            # the id was consumed on the FIRST attempt (success OR failure): if
            # the top-ranked model failed and the loop fell through to a second
            # provider, that fallback's feedback got a random id and lost feature
            # correlation — exactly when the predictor most needs to learn
            # "model X fails". The features are request-level (not per-model), so
            # one id correctly serves the whole ranked list.
            decision_id_for_feedback = self._pending_routing_result_id
            self._pending_routing_result_id = None

            # --- Phase 14.5: Coordinated Vision Logic ---
            # The job identity exists BEFORE the auxiliary vision dispatch:
            # that dispatch is itself a paid physical attempt and must bind
            # its durable admission/settlement to this same request.
            _settlement_request_id = str(uuid.uuid4())
            if requires_vision:
                # Check if the primary ranked model supports vision natively
                primary_provider, primary_model = options[0] if options else (None, None)

                if primary_model and not self._model_supports_vision(primary_model):
                    logger.info(f"Coordinating vision for non-vision model: {primary_model}")
                    vision_desc = await self._get_coordinated_vision_description(
                        image_payload=image_payload,
                        tenant_plan=tenant_plan,
                        is_managed=is_managed,
                        request_id=_settlement_request_id,
                        agent_id=agent_id,
                        execution_id=execution_id,
                        chain_id=chain_id,
                    )
                    if vision_desc:
                        mapping_instr = (
                            "\n[COORDINATE MAPPING]:\n"
                            "The coordinates below are on a normalized 1000x1000 grid. "
                            "Coordinate clicking (browser_click_coords) is retired: derive a CSS selector "
                            "for the element instead and click it with browser_click(selector), or hand the "
                            "whole browser task to operator_start_task.\n"
                        )
                        prompt = f"[VISUAL CONTEXT ANALYSIS]:\n{vision_desc}\n{mapping_instr}\n\n[USER REQUEST]:\n{prompt}"
                        # Disable image_payload for the reasoning call
                        image_payload = None
                        requires_vision = False

            # Filter for Vision logic if needed
            if requires_vision:
                # 1. Specialized Task Preference (e.g., DeepSeek-OCR for PDF)
                if task_type == "pdf_ocr":
                    # Prefer DeepInfra DeepSeek-OCR or Direct DeepSeek
                    preferred_ocr = [(p, m) for p, m in options if "deepinfra" in p.lower() or "deepseek" in p.lower() or ("deepseek" in m.lower() and "ocr" in m.lower())]
                    if preferred_ocr:
                        options = preferred_ocr
                        logger.info(f"Prioritizing {preferred_ocr[0][0]} for PDF OCR task")

                # 2. Cache-based filter: Only keep models that support vision
                vision_options = []
                for prov, mod in options:
                    if self._model_supports_vision(mod):
                        vision_options.append((prov, mod))
                
                if vision_options:
                    options = vision_options
                elif not any("deepseek" in p.lower() for p, m in options):
                    # Fallback default if no ranked vision option matches.
                    # The panic fallback is still a provider dispatch; it
                    # may not re-admit a provider outside the policy.
                    policy = getattr(self, "provider_policy", None)
                    if policy is not None and not policy.allows(
                            "openai", "gpt-4o"):
                        logger.warning(
                            "[provider-policy] vision panic fallback "
                            "openai/gpt-4o blocked by the allowed set")
                        options = []
                    else:
                        logger.warning(
                            "No standard vision models found in ranked "
                            "options. Defaulting to GPT-4o.")
                        options = [("openai", "gpt-4o")]
            
            if not options and self._local_only_active() and capability_profile is None:
                # MIRROR THE STREAMING PATH'S ABSOLUTE FALLBACK (2026-10-27):
                # stream_completion gets its route from get_optimal_provider,
                # which walks the same configured providers after an empty
                # ranking. The non-streaming reply/review retry called
                # generate_response directly and stopped here, so a healthy
                # local-only runtime returned the 54-char "No eligible LLM
                # providers" sentinel while the SAME turn's stream leg served
                # from ollama. The fallback is not a ranking bypass: it walks
                # configured providers through the existing catalog, cooldown,
                # local-only, policy and capability checks, and only supplies
                # one route when the ranked pool is truly empty.
                try:
                    _fb_provider, _fb_model = await self.get_optimal_provider(
                        complexity,
                        task_type,
                        prefer_cost,
                        tenant_plan,
                        is_managed,
                        requires_tools=requires_tools,
                        requires_structured=False,
                        turn_index=turn_index,
                    )
                except NoProvidersConfiguredError:
                    return _failed_text_return(
                        outcome_sink, "no_eligible_providers",
                        "No eligible LLM providers found for your current "
                        "plan.",
                        diagnostics={
                            "candidate_count": 0,
                            "failed_providers": [],
                            "last_error": None,
                            "last_error_type": None,
                            "last_finish_reason": None,
                            "routing": "empty_ranked_pool",
                        })
                options = [(_fb_provider, _fb_model)]
                logger.warning(
                    "[routing] ranked pool empty — using the absolute "
                    "dispatchable fallback %s/%s",
                    _fb_provider, _fb_model)

            # P4 prompt-taint gate (single check — the prompt text is
            # identical for every candidate provider).
            _taint_block = self._llm_taint_check(
                prompt,
                options[0][0] if options else "",
                options[0][1] if options else "",
            )
            if _taint_block:
                return _failed_text_return(
                    outcome_sink, "prompt_blocked", _taint_block,
                    diagnostics={
                        "candidate_count": len(options),
                        "failed_providers": [],
                        "last_error": None,
                        "last_error_type": None,
                        "last_finish_reason": None,
                        "routing": "prompt_taint_gate",
                    })

            last_error = None
            primary_provider = options[0][0] if options else None
            failed_providers = set()
            # Providers that failed THIS cascade with credit/quota errors —
            # drives the honest "out of credits" envelope when EVERY route
            # died the same way (user directive 2026-09-23).
            _credit_failed_providers = set()
            # Snapshot the caller's transcript ONCE: each provider attempt
            # below rebinds `messages` (attaching the image / current turn),
            # and a fallback attempt must start from the pristine copy —
            # otherwise every retry stacked another image or another copy of
            # the user's text onto the same conversation.
            _pristine_messages = [dict(m) for m in messages] if messages else None
            _request_has_image = bool(image_payload) or _has_inline_image(
                messages)
            _settlement_attempts = [0]
            _accounting_blocked = False
            for provider_id, model in options:
                if provider_id in failed_providers:
                    continue
                # Policy denial is provider-wide (the saved policy excludes
                # it). Pair-level catalog/protocol denial is NOT: a later
                # model on the same allowed provider may still be valid.
                policy = getattr(self, "provider_policy", None)
                if policy is not None and not policy.allows(provider_id, model):
                    failed_providers.add(provider_id)
                    continue
                if not self._dispatch_catalog_admits(
                        provider_id, model,
                        options[0][0] if options else provider_id,
                        operation="text"):
                    continue
                if self._model_cooldown_active(provider_id, model):
                    logger.info(
                        "Skipping %s/%s: model cooldown active",
                        provider_id, model,
                    )
                    continue
                # Per-provider flag: each provider gets at most one self-heal retry.
                heal_attempted_for_current = False
                _attempt_input_tokens = 0
                _attempt_output_tokens = 0
                _attempt_cost: Optional[float] = None
                try:
                    import time
                    request_start = time.time()
                    client = self.clients.get(provider_id)
                    if not client:
                        failed_providers.add(provider_id)
                        continue
                    
                    # Construct Messages (Phase 14: Multimodal).
                    # Callers that built a real conversation (system blocks +
                    # transcript + current message — the chat path) pass it
                    # via `messages`; flattening that to prompt+system threw
                    # the transcript away, so follow-up questions referencing
                    # earlier turns were answered blind.
                    if _pristine_messages is not None:
                        messages = [dict(m) for m in _pristine_messages]
                    else:
                        messages = [{"role": "system", "content": system_instruction}]

                    # Normalize the image payload to a URL the provider
                    # accepts. Raw base64 gets wrapped; http(s) URLs and
                    # ALREADY-FORMED data: URLs pass through untouched (the
                    # old check only looked for "http", so a pre-built data:
                    # URL got double-wrapped into an invalid nested URL).
                    _image_url: Optional[str] = None
                    if image_payload:
                        if image_payload.startswith(("http", "data:")):
                            _image_url = image_payload
                        else:
                            _image_url = f"data:image/jpeg;base64,{image_payload}"

                    if _image_url:
                        # Attach the image to the LAST user message when the
                        # caller supplied a transcript — `prompt` is derived
                        # from that same message (LLMService extraction), so
                        # appending a fresh user message here sent the turn's
                        # text TWICE on every vision call. With no transcript
                        # (prompt-only callers), keep the append shape.
                        if messages and messages[-1].get("role") == "user":
                            last_msg = dict(messages[-1])
                            _existing = last_msg.get("content")
                            if isinstance(_existing, list):
                                last_msg["content"] = list(_existing) + [
                                    {"type": "image_url", "image_url": {"url": _image_url}}
                                ]
                            else:
                                last_msg["content"] = [
                                    {"type": "text", "text": _existing or prompt},
                                    {"type": "image_url", "image_url": {"url": _image_url}},
                                ]
                            messages[-1] = last_msg
                        else:
                            messages.append({
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt},
                                    {"type": "image_url", "image_url": {"url": _image_url}},
                                ],
                            })
                        logger.info(f"Adding visual payload to request for {model}")
                    else:
                        # RTK compression: compress terminal/tool output in the
                        # prompt before sending to the LLM. Only touches free-
                        # form log/terminal text — structured data (JSON/SQL/API
                        # responses) is detected and skipped entirely. Default
                        # ON (ATOM_COMPRESSION_ENABLED + COMPRESS_RTK_ENABLED).
                        _original_prompt = prompt
                        try:
                            from core.llm.compression import get_compression_pipeline
                            _compressed_prompt, _rtk_metrics = (
                                get_compression_pipeline().compress_tool_output(prompt)
                            )
                            if _rtk_metrics.savings_tokens > 0:
                                prompt = _compressed_prompt
                        except Exception:
                            pass  # compression must never break the hot path
                        # Skip the append when the caller's transcript already
                        # ends with this exact user turn (the chat path passes
                        # the full conversation INCLUDING the current message,
                        # and `prompt` is extracted from that same message) —
                        # appending anyway sent the turn's text twice on every
                        # non-streaming chat call. If compression rewrote the
                        # text, swap it in place so compression still applies.
                        _last = messages[-1] if messages else None
                        if (
                            _last is not None
                            and _last.get("role") == "user"
                            and _last.get("content") == _original_prompt
                        ):
                            if prompt != _original_prompt:
                                messages[-1] = {**_last, "content": prompt}
                        else:
                            messages.append({"role": "user", "content": prompt})

                    # Local Qwen3.5 nonstream chat templates reject system
                    # instructions that arrive after the conversation starts.
                    # Reuse the streaming adapter by rebinding this iteration's
                    # messages, leaving the pristine source untouched so a
                    # later provider fallback still sees the original shape.
                    messages = _local_qwen_stream_messages(
                        provider_id, model, messages)

                    # Make the request.
                    # asyncio.to_thread: `client` is the SYNC OpenAI SDK, so a
                    # bare call here blocked the event loop for the whole LLM
                    # round trip — one in-flight extraction/chat turn stalled
                    # EVERY concurrent request (observed: ingestion-status
                    # hung 60s while GraphRAG extraction awaited openrouter).
                    _cap = (
                        max_tokens if max_tokens is not None
                        else _DEFAULT_COMPLETION_MAX_TOKENS
                    )
                    # A known provider/model context window is a lower hard
                    # ceiling than a larger requested cap. The clamp happens
                    # BEFORE admission, so the reservation and the wire request
                    # both see the same effective number.
                    _cap = self._bounded_completion_cap(
                        provider_id, model, _cap)
                    _req_kwargs = {
                        "model": _direct_api_model_name(provider_id, model),
                        "messages": messages,
                        # per-model temperature constraint (provider-general:
                        # learned from each endpoint's own rejection)
                        "temperature": _required_temperature(
                            provider_id, model, temperature),
                        "max_tokens": _cap,
                    }
                    # Same bounded-reasoning rule as the streaming path.
                    _reasoning_body = (
                        self._disable_reasoning_request_body(
                            provider_id, model, client,
                            disable_reasoning=disable_reasoning)
                        or self._reasoning_request_body(
                            provider_id, model, _cap)
                    )
                    if _reasoning_body:
                        _req_kwargs["extra_body"] = _reasoning_body
                    # Expire BEFORE the single-flight claim and durable
                    # admission: a pre-dispatch deadline violation must not
                    # create a claim or a billable attempt intent.
                    if caller_deadline is not None:
                        _raise_if_caller_deadline_expired(caller_deadline)
                    _claim_holder = "completion:" + str(
                        task_type or "general")
                    _claim_token = self._claim_model_attempt(
                        provider_id, model, holder=_claim_holder)
                    if not _claim_token:
                        logger.info(
                            "Skipping %s/%s: model attempt already in flight",
                            provider_id, model,
                        )
                        continue
                    _release_state = {
                        "released": False,
                        "lock": threading.Lock(),
                    }

                    def _release_once(*_args):
                        with _release_state["lock"]:
                            if _release_state["released"]:
                                return
                            _release_state["released"] = True
                        self._release_model_attempt(
                            provider_id, model, holder=_claim_holder,
                            token=_claim_token)

                    # Durable paid-liability intent BEFORE dispatch. If it
                    # cannot be persisted, do not dispatch (fail closed).
                    _settlement_attempts[0] += 1
                    _attempt_id = (
                        f"{_settlement_request_id}:"
                        f"{_settlement_attempts[0]}")
                    try:
                        _reservation_bound = self._admit_physical_attempt(
                            request_id=_settlement_request_id,
                            attempt_id=_attempt_id,
                            provider_id=provider_id,
                            model=model,
                            messages=messages,
                            max_output_tokens=_cap,
                            agent_id=agent_id,
                            execution_id=execution_id,
                            chain_id=chain_id,
                            extra_kwargs={
                                k: v for k, v in _req_kwargs.items()
                                if k not in ("messages", "model")
                            },
                        )
                    except _AccountingBlockedError:
                        _release_once()
                        logger.error(
                            "Durable usage intent unavailable; refusing "
                            "dispatch of %s/%s", provider_id, model)
                        # A ledger/scope failure is not a provider failure:
                        # do not silently fall through to another route.
                        _accounting_blocked = True
                        break

                    _settle_undispatched = self._pre_dispatch_abandon_once(
                        request_id=_settlement_request_id,
                        attempt_id=_attempt_id,
                        provider_id=provider_id,
                        model=model,
                        agent_id=agent_id,
                        execution_id=execution_id,
                        chain_id=chain_id,
                    )

                    def _settle_cancelled_primary_result(
                        response,
                        *,
                        _provider_id=provider_id,
                        _model=model,
                        _request_id=_settlement_request_id,
                        _attempt_id=_attempt_id,
                        _agent_id=agent_id,
                        _execution_id=execution_id,
                        _chain_id=chain_id,
                        _messages=messages,
                        _bound=_reservation_bound,
                    ):
                        self._settle_physical_response(
                            provider_id=_provider_id,
                            model=_model,
                            response=response,
                            request_id=_request_id,
                            attempt_id=_attempt_id,
                            agent_id=_agent_id,
                            execution_id=_execution_id,
                            chain_id=_chain_id,
                            unknown=_image_cost_is_unknown(
                                _messages, _bound, _response_usage(response)),
                            known_free=(_bound == 0.0),
                        )

                    try:
                        response = await _to_thread_safe(
                            _deadline_completion_create(
                                client, caller_deadline),
                            on_worker_done=_release_once,
                            on_worker_pre_dispatch_expiry=(
                                _settle_undispatched),
                            on_cancelled_worker_result=(
                                _settle_cancelled_primary_result),
                            caller_deadline=caller_deadline,
                            caller_timeout=_caller_deadline_timeout(
                                provider_id, caller_deadline),
                            **_req_kwargs,
                        )
                    except _CallerDeadlineExceeded:
                        # Expired BEFORE the worker started. This is not a
                        # provider response: release the claim and close the
                        # admitted-but-undispatched attempt at $0. The worker
                        # completion callback uses the SAME one-shot, so an
                        # already-cancelled awaiter cannot double-settle.
                        _release_once()
                        _settle_undispatched()
                        raise
                    except asyncio.CancelledError:
                        _worker_lease = max(
                            _MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS,
                            (
                                _ollama_request_timeout()
                                if provider_id == "ollama"
                                else _llm_request_timeout()
                            ) + 30.0,
                        )
                        self._retain_model_attempt(
                            provider_id, model, _worker_lease,
                            token=_claim_token, holder=_claim_holder)
                        raise
                    except BaseException:
                        _release_once()
                        raise
                    else:
                        _release_once()
                    self._capture_echoed_model(response)
                    self._stash_last_reasoning(response, finish_reason_sink)
                    self._clear_model_cooldown(provider_id, model)

                    if not getattr(response, "choices", None):
                        _attempt_input_tokens, _attempt_output_tokens, _attempt_cost = (
                            self._record_provider_usage(
                                provider_id,
                                model,
                                response,
                                agent_id=agent_id,
                                chain_id=chain_id,
                                execution_id=execution_id,
                                complexity=complexity,
                                is_managed_service=is_managed,
                                include_savings=True,
                                request_id=_settlement_request_id,
                                attempt_id=_attempt_id,
                                known_free=(_reservation_bound == 0.0),
                            )
                        )
                        raise _EmptyCompletionError(
                            f"empty output: {provider_id}/{model} returned no choices")
                    result = response.choices[0].message.content
                    finish_reason = getattr(response.choices[0], "finish_reason", None)
                    if _visible_content_missing(result):
                        _attempt_input_tokens, _attempt_output_tokens, _attempt_cost = (
                            self._record_provider_usage(
                                provider_id,
                                model,
                                response,
                                agent_id=agent_id,
                                chain_id=chain_id,
                                execution_id=execution_id,
                                complexity=complexity,
                                is_managed_service=is_managed,
                                include_savings=True,
                                request_id=_settlement_request_id,
                                attempt_id=_attempt_id,
                                known_free=(_reservation_bound == 0.0),
                            )
                        )
                        # An empty visible payload is a FAILED attempt, not a
                        # success: recording it as healthy and returning None
                        # left the chat path with nothing and the provider
                        # ranked ever higher (observed live 2026-09-01).
                        # Raise into the attempt handler so the next ranked
                        # provider takes the turn.
                        try:
                            self.health_monitor.record_call(
                                provider_id, success=False,
                                latency_ms=(time.time() - request_start) * 1000,
                            )
                        except Exception:
                            pass
                        raise _EmptyCompletionError(
                            f"empty output: {provider_id}/{model} returned no visible content "
                            f"(finish_reason={finish_reason})"
                        )
                    observed_cost = None  # set below if usage attribution succeeds

                    # --- Dynamic Cost Attribution (Phase 47) ---
                    usage = _response_usage(response)
                    if usage:
                        input_tokens = _usage_value(
                            usage, "prompt_tokens", "input_tokens")
                        output_tokens = _usage_value(
                            usage, "completion_tokens", "output_tokens")
                        
                        # Calculate real cost from dynamic pricing
                        try:
                            fetcher = get_pricing_fetcher()
                            cost = fetcher.estimate_cost(model, input_tokens, output_tokens)

                            # Calculate Reference Cost (gpt-4o) for savings tracking (Phase 58)
                            reference_cost = fetcher.estimate_cost("gpt-4o", input_tokens, output_tokens)

                            # Fallback to static pricing if dynamic not available
                            if cost is None:
                                cost = get_llm_cost(model, input_tokens, output_tokens)
                                reference_cost = get_llm_cost("gpt-4o", input_tokens, output_tokens)

                            cost = _valid_cost(cost)
                            if cost is None and _reservation_bound == 0.0:
                                # Same-attempt authoritative $0 admission bound
                                # (verified free route or explicit zero price).
                                cost = 0.0
                            reference_cost = _valid_cost(reference_cost)
                            savings_usd = max(0, reference_cost - cost) if (reference_cost is not None and cost is not None) else 0.0

                            # Record even when the cost resolves to 0/None
                            # (unpriced model) — the budget guard enforces from
                            # recorded usage, so skipping would be
                            # unattributed spend.
                            llm_usage_tracker.record(
                                workspace_id=self.workspace_id,
                                provider=provider_id,
                                model=model,
                                input_tokens=input_tokens,
                                output_tokens=output_tokens,
                                cost_usd=cost or 0.0,
                                savings_usd=savings_usd,
                                agent_id=agent_id,
                                chain_id=chain_id, # Phase 11
                                complexity=complexity.value, # Phase 6.6
                                is_managed_service=is_managed
                            )
                            if cost:
                                logger.info(f"LLM Cost Attributed ({'Managed' if is_managed else 'BYOK'}): {model} - ${cost:.6f} (Saved: ${savings_usd:.6f})")
                            observed_cost = cost
                        except Exception as cost_err:
                            logger.warning(f"Could not attribute LLM cost: {cost_err}")

                        # --- Cache Outcome Recording (Phase 68) ---
                        # Record whether the request hit the prompt cache for future predictions
                        try:
                            # Hash the actual prompt PREFIX (first 1k chars), not just
                            # workspace/provider/model. The old key collapsed every request
                            # for the same (ws, provider, model) onto one history bucket
                            # regardless of prompt, so the cache-hit prediction was global
                            # noise (a cacheable prompt inflated the predicted hit rate for
                            # unrelated prompts). The prefix matches the cache providers'
                            # own prefix-matching behavior and bounds the hash input size.
                            _prompt_prefix = (prompt or "")[:1000]
                            prompt_hash = hashlib.sha256(
                                f"{self.workspace_id}:{provider_id}:{model}:{_prompt_prefix}".encode()
                            ).hexdigest()

                            # Check if response usage includes caching info
                            was_cached = False
                            if hasattr(usage, 'prompt_cache_hit_tokens'):
                                # Anthropic provides explicit cache hit token count
                                was_cached = getattr(usage, 'prompt_cache_hit_tokens', 0) > 0
                            elif hasattr(response, 'cache_controls'):
                                # OpenAI provides cache controls in response
                                was_cached = True  # If cache controls were present, it was cached

                            # Record outcome for future predictions
                            self.cache_router.record_cache_outcome(prompt_hash, self.workspace_id, was_cached)
                            logger.debug(f"Cache outcome recorded: {prompt_hash[:16]} -> {was_cached}")
                        except Exception as cache_err:
                            logger.debug(f"Could not record cache outcome: {cache_err}")

                    # Log for analytics
                    logger.info(f"BYOK Logic: complexity={complexity.value}, provider={provider_id}, model={model}")

                    # Durable authoritative settlement of THIS success attempt.
                    # The pre-dispatch reservation/intent row is the exact
                    # attempt; settle it once via the existing ledger helper.
                    # Missing usage or pricing remains explicit uncertain
                    # liability, never a fabricated 0 or an automatic release.
                    # The inline tracker/cache/rate/feedback above are kept as
                    # the cache/feedback surface and are not duplicated here.
                    try:
                        from core.spend_aggregation_service import (
                            record_llm_usage,
                        )

                        record_llm_usage(
                            provider_id=provider_id,
                            model_name=model,
                            prompt_tokens=_usage_value(
                                usage, "prompt_tokens", "input_tokens"),
                            completion_tokens=_usage_value(
                                usage, "completion_tokens", "output_tokens"),
                            cost_usd=(
                                None if _image_cost_is_unknown(
                                    messages, _reservation_bound, usage)
                                else observed_cost),
                            agent_id=agent_id,
                            workspace_id=getattr(self, "workspace_id", None),
                            tenant_id=getattr(self, "tenant_id", None),
                            execution_id=execution_id,
                            chain_id=chain_id,
                            request_id=_settlement_request_id,
                            attempt_id=_attempt_id,
                        )
                    except Exception as settle_err:
                        logger.error(
                            "LLM durable usage settlement failed (%s)",
                            type(settle_err).__name__)

                    # Phase 226.4-04: Record successful API call for health monitoring
                    latency_ms = (time.time() - request_start) * 1000
                    self.health_monitor.record_call(provider_id, success=True, latency_ms=latency_ms)
                    self._record_auth_success(provider_id, model)
                    self._track_rate_usage(
                        provider_id,
                        input_tokens=_usage_value(
                            usage, "prompt_tokens", "input_tokens"),
                        output_tokens=_usage_value(
                            usage, "completion_tokens", "output_tokens"),
                        model_id=model,
                    )
                    self._track_llm_call(
                        provider=provider_id, model=model, success=True,
                        latency_ms=latency_ms,
                        input_tokens=_usage_value(
                            usage, "prompt_tokens", "input_tokens"),
                        output_tokens=_usage_value(
                            usage, "completion_tokens", "output_tokens"),
                        fallback=provider_id != primary_provider,
                        fallback_provider=primary_provider if provider_id != primary_provider else None,
                    )

                    # Learning-router outcome observation (flag-gated, best-effort).
                    # Feeds real response quality (truncation, empty, etc.) into the
                    # per-model predictors so they learn from outcomes, not just
                    # "did the API return". No-op when ATOM_LEARNING_ROUTER is off.
                    await self._record_outcome_feedback(
                        model=model, provider_id=provider_id, task_type=task_type,
                        content=result, finish_reason=finish_reason,
                        success=True, cost=observed_cost, latency_ms=latency_ms,
                        routing_result_id=decision_id_for_feedback,
                    )

                    # Stash the concrete model/provider so generate_completion
                    # can surface the real model (not the "auto" input) in its
                    # return dict — for the model badge and correct feedback keying.
                    self._last_used_model = model
                    self._last_used_provider = provider_id
                    # Plain-text attribution (R82/graduation): only this
                    # ACCEPTED response may claim service, so stamp the
                    # call-local served route the agent loop reads as
                    # provenance. Every accepted branch below stamps too —
                    # a fallback route is the served route, never the
                    # attempted one.
                    set_served_route(provider_id, model)

                    return _accepted_text_return(
                        outcome_sink, result, provider_id, model,
                        requested_max_tokens=max_tokens,
                        effective_max_tokens=_cap)

                except Exception as attempt_err:
                    if isinstance(attempt_err, _CallerDeadlineExceeded):
                        # The caller deadline is a REQUEST boundary, not a
                        # provider failure: never bench, fall through, or bill
                        # it as a provider response.
                        raise
                    if isinstance(attempt_err, _AccountingBlockedError):
                        _accounting_blocked = True
                        break
                    if isinstance(attempt_err, _EmptyCompletionError):
                        self._bench_model(provider_id, model)
                    logger.warning(f"Attempt failed for {provider_id}/{model}: {attempt_err}")
                    last_error = attempt_err
                    _attempt_str = str(attempt_err)
                    # ACCOUNT-LEVEL BENCH (mirrors the structured path):
                    # without it the dead gateway re-entered the top of
                    # the ranking on the very next turn and killed it
                    # (live 2026-10-03, step 4 of the taught job). The
                    # helper requires structured status/code evidence; the
                    # old substring test also matched model prose.
                    if self._bench_provider_on_quota_error(
                            provider_id, _attempt_str, exc=attempt_err):
                        _credit_failed_providers.add(provider_id)

                    # TEMPERATURE-LOCKED recovery (provider-general,
                    # 2026-09-21): endpoints announce their single allowed
                    # value in their own 400 ("invalid temperature: only 1 is
                    # allowed"). Memoize per (provider, model) — value parsed
                    # from the error — and retry ONCE immediately, before any
                    # fallback logic, so a first-encounter lock does not fail
                    # the whole turn (live: the completeness regen died here
                    # and its apology replaced a good answer).
                    if ("invalid temperature" in str(attempt_err).lower()
                            and f"{provider_id}/{model}" not in _MODEL_TEMPERATURE):
                        _locked_value = _parse_locked_temperature(
                            str(attempt_err))
                        _MODEL_TEMPERATURE[f"{provider_id}/{model}"] = (
                            _locked_value)
                        _save_pair_memos()
                        logger.warning(
                            f"{provider_id}/{model} locks temperature to "
                            f"{_locked_value} — retrying once and memoizing "
                            f"the pair")
                        try:
                            _t_kwargs = dict(_req_kwargs)
                            _t_kwargs["temperature"] = _locked_value
                            if caller_deadline is not None:
                                _raise_if_caller_deadline_expired(
                                    caller_deadline)
                            _settlement_attempts[0] += 1
                            _t_attempt_id = (
                                f"{_settlement_request_id}:"
                                f"{_settlement_attempts[0]}")
                            _t_bound = self._admit_physical_attempt(
                                request_id=_settlement_request_id,
                                attempt_id=_t_attempt_id,
                                provider_id=provider_id,
                                model=model,
                                messages=messages,
                                max_output_tokens=_t_kwargs.get(
                                    "max_tokens")
                                or _DEFAULT_COMPLETION_MAX_TOKENS,
                                agent_id=agent_id,
                                execution_id=execution_id,
                                chain_id=chain_id,
                                extra_kwargs={
                                    k: v for k, v in _t_kwargs.items()
                                    if k not in ("messages", "model")
                                },
                            )
                            _t_settle_undispatched = (
                                self._pre_dispatch_abandon_once(
                                    request_id=_settlement_request_id,
                                    attempt_id=_t_attempt_id,
                                    provider_id=provider_id,
                                    model=model,
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    chain_id=chain_id,
                                )
                            )
                            try:
                                response = await _to_thread_safe(
                                    _deadline_completion_create(
                                        client, caller_deadline),
                                    on_worker_pre_dispatch_expiry=(
                                        _t_settle_undispatched),
                                    caller_deadline=caller_deadline,
                                    caller_timeout=_caller_deadline_timeout(
                                        provider_id, caller_deadline),
                                    **_t_kwargs)
                            except _CallerDeadlineExceeded:
                                _t_settle_undispatched()
                                raise
                            self._capture_echoed_model(response)
                            self._stash_last_reasoning(response, finish_reason_sink)
                            result = response.choices[0].message.content
                            if not _visible_content_missing(result):
                                self._settle_physical_response(
                                    provider_id=provider_id,
                                    model=model,
                                    response=response,
                                    request_id=_settlement_request_id,
                                    attempt_id=_t_attempt_id,
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    chain_id=chain_id,
                                        unknown=_image_cost_is_unknown(
                                            messages, _t_bound, _response_usage(response)),
                                        known_free=(_t_bound == 0.0),
                                )
                                self._last_used_model = model
                                self._last_used_provider = provider_id
                                set_served_route(provider_id, model)
                                return _accepted_text_return(
                                    outcome_sink, result, provider_id, model,
                                    requested_max_tokens=max_tokens,
                                    effective_max_tokens=_t_kwargs.get(
                                        "max_tokens"))
                        except _CallerDeadlineExceeded:
                            raise
                        except _AccountingBlockedError:
                            raise
                        except Exception as _temp_retry_err:
                            logger.warning(
                                f"temperature={_locked_value} retry also "
                                f"failed: {_temp_retry_err}")

                    err_str = str(attempt_err)

                    # Round 80w2: insufficient-balance → model fallback before
                    # skipping the provider. OpenCode Go: free → paid sibling,
                    # then the verified free tier when the paid balance is
                    # exhausted too. OpenRouter: paid → :free variant. Both
                    # gateways serve the same model families from one key; a
                    # budget error on one tier shouldn't kill the request when
                    # another tier works.
                    if provider_id in {"opencode-go", "opencode", "zen", "openrouter"} and _is_insufficient_balance_error(attempt_err) and capability_profile is None:
                        if provider_id in {"opencode-go", "opencode", "zen"}:
                            fallback_chain = _opencode_free_tier_fallbacks(model)
                        else:
                            _orf = _openrouter_free_fallback_model(model)
                            fallback_chain = [_orf] if _orf and _orf != model else []
                        for fallback_model in fallback_chain:
                            if fallback_model == model:
                                continue
                            _fallback_policy = getattr(
                                self, "provider_policy", None)
                            if (_fallback_policy is not None
                                    and not _fallback_policy.allows(
                                        provider_id, fallback_model)):
                                continue
                            logger.info(
                                f"Budget exhausted on {provider_id}/{model} — "
                                f"retrying with {fallback_model}"
                            )
                            try:
                                _fb_kwargs = {
                                    "model": fallback_model,
                                    "messages": messages,
                                    "temperature": _required_temperature(
                                        provider_id, fallback_model,
                                        temperature),
                                    "max_tokens": _DEFAULT_COMPLETION_MAX_TOKENS,
                                }
                                if caller_deadline is not None:
                                    _raise_if_caller_deadline_expired(
                                        caller_deadline)
                                _settlement_attempts[0] += 1
                                _fb_attempt_id = (
                                    f"{_settlement_request_id}:"
                                    f"{_settlement_attempts[0]}")
                                _fb_bound = self._admit_physical_attempt(
                                    request_id=_settlement_request_id,
                                    attempt_id=_fb_attempt_id,
                                    provider_id=provider_id,
                                    model=fallback_model,
                                    messages=messages,
                                    max_output_tokens=_fb_kwargs[
                                        "max_tokens"],
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    chain_id=chain_id,
                                    extra_kwargs={
                                        k: v for k, v in _fb_kwargs.items()
                                        if k not in ("messages", "model")
                                    },
                                )
                                _fb_settle_undispatched = (
                                    self._pre_dispatch_abandon_once(
                                        request_id=_settlement_request_id,
                                        attempt_id=_fb_attempt_id,
                                        provider_id=provider_id,
                                        model=fallback_model,
                                        agent_id=agent_id,
                                        execution_id=execution_id,
                                        chain_id=chain_id,
                                    )
                                )
                                try:
                                    response = await _to_thread_safe(
                                        _deadline_completion_create(
                                            client, caller_deadline),
                                        on_worker_pre_dispatch_expiry=(
                                            _fb_settle_undispatched),
                                        caller_deadline=caller_deadline,
                                        caller_timeout=_caller_deadline_timeout(
                                            provider_id, caller_deadline),
                                        **_fb_kwargs)
                                except _CallerDeadlineExceeded:
                                    _fb_settle_undispatched()
                                    raise
                                self._capture_echoed_model(response)
                                self._stash_last_reasoning(response, finish_reason_sink)
                                result = response.choices[0].message.content
                                if _visible_content_missing(result):
                                    raise _EmptyCompletionError(
                                        f"fallback {fallback_model} returned no visible content"
                                    )
                                self._settle_physical_response(
                                    provider_id=provider_id,
                                    model=fallback_model,
                                    response=response,
                                    request_id=_settlement_request_id,
                                    attempt_id=_fb_attempt_id,
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    chain_id=chain_id,
                                        unknown=_image_cost_is_unknown(
                                            messages, _fb_bound, _response_usage(response)),
                                        known_free=(_fb_bound == 0.0),
                                )
                                self._last_used_model = fallback_model
                                self._last_used_provider = provider_id
                                set_served_route(provider_id, fallback_model)
                                logger.info(
                                    f"Fallback succeeded: {provider_id}/{fallback_model}"
                                )
                                return _accepted_text_return(
                                    outcome_sink, result, provider_id,
                                    fallback_model,
                                    requested_max_tokens=max_tokens,
                                    effective_max_tokens=_fb_kwargs.get(
                                        "max_tokens"))
                            except _CallerDeadlineExceeded:
                                raise
                            except _AccountingBlockedError:
                                raise
                            except Exception as fb_err:
                                logger.warning(
                                    f"Fallback {fallback_model} also failed: {fb_err}"
                                )
                        # All tiers exhausted — skip this provider

                    # Phase 226.4-04: Record failed API call for health monitoring.
                    # Recorded BEFORE the connection-error skip below: connect-level
                    # failures are the strongest dead-provider signal, and this
                    # branch used to `continue` first — the health score stayed
                    # optimistic, the dead provider kept ranking, and every call
                    # re-paid the connect-timeout cascade before failing over.
                    try:
                        latency_ms = (time.time() - request_start) * 1000
                        self.health_monitor.record_call(
                            provider_id, success=False, latency_ms=latency_ms,
                            connection_failure=(
                                "connection error" in err_str.lower()
                                or "refused" in err_str.lower()
                                or "unreachable" in err_str.lower()
                            ),
                        )
                        self._track_llm_call(
                            provider=provider_id, model=model, success=False,
                            latency_ms=latency_ms,
                            input_tokens=_attempt_input_tokens,
                            output_tokens=_attempt_output_tokens,
                            fallback=provider_id != primary_provider,
                            fallback_provider=primary_provider if provider_id != primary_provider else None,
                            error=(
                                f"empty_output: {attempt_err}"
                                if isinstance(attempt_err, _EmptyCompletionError)
                                else str(attempt_err)
                            )[:500],
                        )
                    except Exception:
                        pass  # Don't let health monitoring errors affect primary flow

                    if ("401" in err_str or "auth" in err_str.lower() or "invalid" in err_str.lower() or "connection error" in err_str.lower() or "refused" in err_str.lower() or "1000" in err_str
                            # QUOTA (2026-09-20): a credits-exhausted account
                            # (openrouter 402 "can only afford N tokens") fails
                            # IDENTICALLY for every model on the provider —
                            # without this each cascade paid one 402 round
                            # trip per openrouter model on every call while
                            # the balance was zero.
                            or "402" in err_str
                            or "more credits" in err_str.lower()
                            or "quota" in err_str.lower()):
                        failed_providers.add(provider_id)
                        continue

                    # --- Self-healing autofix (rule-based, single attempt) ---
                    # If this was a repairable 4xx (param rename, unsupported
                    # param, context overflow, etc.), try patching the request
                    # body and retrying ONCE before falling back to the next
                    # provider. Mirrors the structured-response cascade pattern.
                    # ``heal_attempted`` is per-provider so each provider gets
                    # one heal shot.
                    if not heal_attempted_for_current:
                        heal_attempted_for_current = True
                        try:
                            from core.llm.routing.request_healer import get_request_healer
                            healer = get_request_healer()
                            heal_kwargs = {
                                "model": model,
                                "messages": messages,
                                "temperature": _required_temperature(
                                    provider_id, model, temperature),
                                "max_tokens": _DEFAULT_COMPLETION_MAX_TOKENS,
                            }
                            if image_payload and isinstance(messages[-1].get("content"), list):
                                heal_kwargs["messages"] = messages  # multimodal
                            heal_result = healer.heal(attempt_err, heal_kwargs, provider_id, model)
                            if heal_result.patched_kwargs is not None:
                                logger.info(
                                    f"[SelfHeal] retrying {provider_id}/{model} with "
                                    f"patch={heal_result.rule} keys={heal_result.patched_keys}"
                                )
                                try:
                                    if caller_deadline is not None:
                                        _raise_if_caller_deadline_expired(
                                            caller_deadline)
                                    _settlement_attempts[0] += 1
                                    _heal_attempt_id = (
                                        f"{_settlement_request_id}:"
                                        f"{_settlement_attempts[0]}")
                                    _heal_bound = self._admit_physical_attempt(
                                        request_id=_settlement_request_id,
                                        attempt_id=_heal_attempt_id,
                                        provider_id=provider_id,
                                        model=model,
                                        messages=messages,
                                        max_output_tokens=(
                                            heal_result.patched_kwargs.get(
                                                "max_tokens")
                                            or _DEFAULT_COMPLETION_MAX_TOKENS),
                                        agent_id=agent_id,
                                        execution_id=execution_id,
                                        chain_id=chain_id,
                                        extra_kwargs={
                                            k: v for k, v in
                                            heal_result.patched_kwargs.items()
                                            if k not in ("messages", "model")
                                        },
                                    )
                                    _heal_settle_undispatched = (
                                        self._pre_dispatch_abandon_once(
                                            request_id=_settlement_request_id,
                                            attempt_id=_heal_attempt_id,
                                            provider_id=provider_id,
                                            model=model,
                                            agent_id=agent_id,
                                            execution_id=execution_id,
                                            chain_id=chain_id,
                                        )
                                    )
                                    try:
                                        response = await _to_thread_safe(
                                            _deadline_completion_create(
                                                client, caller_deadline),
                                            on_worker_pre_dispatch_expiry=(
                                                _heal_settle_undispatched),
                                            caller_deadline=caller_deadline,
                                            caller_timeout=_caller_deadline_timeout(
                                                provider_id, caller_deadline),
                                            **heal_result.patched_kwargs
                                        )
                                    except _CallerDeadlineExceeded:
                                        _heal_settle_undispatched()
                                        raise
                                    self._capture_echoed_model(response)
                                    self._stash_last_reasoning(response, finish_reason_sink)
                                    result = response.choices[0].message.content
                                    if _visible_content_missing(result):
                                        raise _EmptyCompletionError(
                                            f"healed retry on {model} returned no visible content"
                                        )
                                    finish_reason = getattr(response.choices[0], "finish_reason", None)
                                    logger.info(
                                        f"[SelfHeal] retry SUCCEEDED for {provider_id}/{model} "
                                        f"(rule={heal_result.rule})"
                                    )
                                    # Record success + that a heal was involved.
                                    latency_ms = (time.time() - request_start) * 1000
                                    try:
                                        self.health_monitor.record_call(provider_id, success=True, latency_ms=latency_ms)
                                    except Exception:
                                        pass
                                    self._track_rate_usage(provider_id, model_id=model)
                                    self._track_llm_call(
                                        provider=provider_id, model=model, success=True,
                                        latency_ms=latency_ms,
                                        fallback=provider_id != primary_provider,
                                        fallback_provider=primary_provider if provider_id != primary_provider else None,
                                    )
                                    await self._record_outcome_feedback(
                                        model=model, provider_id=provider_id, task_type=task_type,
                                        content=result, finish_reason=finish_reason,
                                        success=True, cost=None, latency_ms=latency_ms,
                                        routing_result_id=decision_id_for_feedback,
                                    )
                                    self._settle_physical_response(
                                        provider_id=provider_id,
                                        model=model,
                                        response=response,
                                        request_id=_settlement_request_id,
                                        attempt_id=_heal_attempt_id,
                                        agent_id=agent_id,
                                        execution_id=execution_id,
                                        chain_id=chain_id,
                                        unknown=_image_cost_is_unknown(
                                            messages, _heal_bound, _response_usage(response)),
                                        known_free=(_heal_bound == 0.0),
                                    )
                                    self._last_used_model = model
                                    self._last_used_provider = provider_id
                                    set_served_route(provider_id, model)
                                    return _accepted_text_return(
                                        outcome_sink, result, provider_id,
                                        model,
                                        requested_max_tokens=max_tokens,
                                        effective_max_tokens=(
                                            heal_result.patched_kwargs.get(
                                                "max_tokens")))
                                except _CallerDeadlineExceeded:
                                    raise
                                except _AccountingBlockedError:
                                    raise
                                except Exception as retry_err:
                                    logger.warning(
                                        f"[SelfHeal] retry FAILED for {provider_id}/{model}: "
                                        f"{retry_err} (rule={heal_result.rule})"
                                    )
                                    last_error = retry_err
                        except _CallerDeadlineExceeded:
                            raise
                        except _AccountingBlockedError:
                            raise
                        except Exception:
                            logger.debug("[SelfHeal] healer raised; skipping", exc_info=True)

                    # --- OpenCode Go free-usage → paid retry ---
                    # A free-usage model (gateway ID ends in "-free") draws
                    # from the account's FREE allowance, which can be
                    # exhausted even with an active subscription — the gateway
                    # then answers CreditsError / "Insufficient balance" while
                    # paid models would complete fine. Re-issue the SAME
                    # request on the subscription-paid fallback model before
                    # falling back to the next provider.
                    if (
                        provider_id == "opencode-go"
                        and _is_opencode_free_model(model)
                        and _is_insufficient_balance_error(attempt_err)
                        and capability_profile is None
                    ):
                        paid_model = _opencode_paid_fallback_model(model)
                        _paid_policy = getattr(self, "provider_policy", None)
                        if (
                            paid_model
                            and paid_model != model
                            and (
                                _paid_policy is None
                                or _paid_policy.allows(provider_id, paid_model)
                            )
                        ):
                            try:
                                _paid_kwargs = {
                                    "model": paid_model,
                                    "messages": messages,
                                    "temperature": _required_temperature(
                                        provider_id, paid_model, temperature),
                                    "max_tokens": _DEFAULT_COMPLETION_MAX_TOKENS,
                                }
                                if caller_deadline is not None:
                                    _raise_if_caller_deadline_expired(
                                        caller_deadline)
                                _settlement_attempts[0] += 1
                                _paid_attempt_id = (
                                    f"{_settlement_request_id}:"
                                    f"{_settlement_attempts[0]}")
                                _paid_bound = self._admit_physical_attempt(
                                    request_id=_settlement_request_id,
                                    attempt_id=_paid_attempt_id,
                                    provider_id=provider_id,
                                    model=paid_model,
                                    messages=messages,
                                    max_output_tokens=_paid_kwargs[
                                        "max_tokens"],
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    chain_id=chain_id,
                                    extra_kwargs={
                                        k: v for k, v in _paid_kwargs.items()
                                        if k not in ("messages", "model")
                                    },
                                )
                                _paid_settle_undispatched = (
                                    self._pre_dispatch_abandon_once(
                                        request_id=_settlement_request_id,
                                        attempt_id=_paid_attempt_id,
                                        provider_id=provider_id,
                                        model=paid_model,
                                        agent_id=agent_id,
                                        execution_id=execution_id,
                                        chain_id=chain_id,
                                    )
                                )
                                try:
                                    response = await _to_thread_safe(
                                        _deadline_completion_create(
                                            client, caller_deadline),
                                        on_worker_pre_dispatch_expiry=(
                                            _paid_settle_undispatched),
                                        caller_deadline=caller_deadline,
                                        caller_timeout=_caller_deadline_timeout(
                                            provider_id, caller_deadline),
                                        **_paid_kwargs)
                                except _CallerDeadlineExceeded:
                                    _paid_settle_undispatched()
                                    raise
                                self._capture_echoed_model(response)
                                self._stash_last_reasoning(response, finish_reason_sink)
                                result = response.choices[0].message.content
                                if _visible_content_missing(result):
                                    raise _EmptyCompletionError(
                                        f"paid retry {paid_model} returned no visible content"
                                    )
                                finish_reason = getattr(response.choices[0], "finish_reason", None)
                                logger.info(
                                    f"OpenCode Go free-model retry SUCCEEDED on paid model "
                                    f"{paid_model} (free {model} hit credit limit)"
                                )
                                latency_ms = (time.time() - request_start) * 1000
                                try:
                                    self.health_monitor.record_call(provider_id, success=True, latency_ms=latency_ms)
                                except Exception:
                                    pass
                                self._track_rate_usage(provider_id, model_id=paid_model)
                                self._track_llm_call(
                                    provider=provider_id, model=paid_model, success=True,
                                    latency_ms=latency_ms,
                                    fallback=provider_id != primary_provider,
                                    fallback_provider=primary_provider if provider_id != primary_provider else None,
                                )
                                await self._record_outcome_feedback(
                                    model=paid_model, provider_id=provider_id, task_type=task_type,
                                    content=result, finish_reason=finish_reason,
                                    success=True, cost=None, latency_ms=latency_ms,
                                    routing_result_id=decision_id_for_feedback,
                                )
                                self._settle_physical_response(
                                    provider_id=provider_id,
                                    model=paid_model,
                                    response=response,
                                    request_id=_settlement_request_id,
                                    attempt_id=_paid_attempt_id,
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    chain_id=chain_id,
                                        unknown=_image_cost_is_unknown(
                                            messages, _paid_bound, _response_usage(response)),
                                        known_free=(_paid_bound == 0.0),
                                )
                                self._last_used_model = paid_model
                                self._last_used_provider = provider_id
                                set_served_route(provider_id, paid_model)
                                return _accepted_text_return(
                                    outcome_sink, result, provider_id,
                                    paid_model,
                                    requested_max_tokens=max_tokens,
                                    effective_max_tokens=_paid_kwargs.get(
                                        "max_tokens"))
                            except _CallerDeadlineExceeded:
                                raise
                            except _AccountingBlockedError:
                                raise
                            except Exception as paid_err:
                                logger.warning(
                                    f"OpenCode Go paid retry FAILED for {paid_model}: {paid_err}"
                                )
                                last_error = paid_err

                    # Learning-router outcome observation for failures.
                    _empty_output = isinstance(attempt_err, _EmptyCompletionError)
                    await self._record_outcome_feedback(
                        model=model, provider_id=provider_id, task_type=task_type,
                        content="" if _empty_output else None,
                        finish_reason="empty_output" if _empty_output else None,
                        success=False,
                        cost=_attempt_cost if _empty_output else None,
                        latency_ms=latency_ms,
                        exception=attempt_err,
                        schema_error=False,
                        routing_result_id=decision_id_for_feedback,
                    )
                    continue # Try next provider
            
            if _accounting_blocked:
                raise _AccountingBlockedError(
                    "budget authorization unavailable for this request; no "
                    "provider was dispatched without an authorized bound")

            logger.error(f"All providers failed. Last error: {last_error}")

            # LAST-RESORT CATALOG SWEEP for the non-stream path (2026-10-03,
            # the taught-employee job): the ranked candidate list can
            # collapse to ONE gateway's models while another healthy BYOK
            # provider (opencode-go / direct deepseek) sits untried — the
            # ranking favored the dead gateway and the ladder died as
            # "every configured provider is out of credits" that was never
            # true. Mirror the stream path's sweep: walk the untried,
            # non-cooldown providers' SERVED catalogs directly, capped.
            try:
                from core.llm.model_route_registry import (
                    get_provider_model_catalog,
                )

                _attempted = {
                    p for p, _ in options
                } | set(failed_providers)
                _sweep: List[tuple] = []
                for p in (() if capability_profile is not None else self.clients.keys()):
                    if p in _attempted or self._provider_cooldown_active(p):
                        continue
                    _catalog_obj = get_provider_model_catalog()
                    _served = sorted(_catalog_obj.served(p) or [])
                    if not _served:
                        _served = self._provider_models_cached(p)
                    for m in _served[:2]:
                        # Never re-issue the exact pair that just failed —
                        # that is the route the caller already exhausted.
                        if (p, m) == (provider_id, model):
                            continue
                        # Sweep candidates are AUTOMATIC — the same gate as
                        # every other automatic candidate. The narrow
                        # known-unserved rule used here before let an
                        # undiscovered catalogue through to dispatch.
                        if not self._dispatch_catalog_admits(
                                p, m, None, operation="text"):
                            continue
                        _sweep.append((p, m))
                _sweep = _sweep[:4]
            except Exception as _sweep_err:  # noqa: BLE001 — best-effort
                logger.debug(f"completion ladder sweep skipped: {_sweep_err}")
                _sweep = []
            if _sweep:
                logger.warning(
                    "completion ladder exhausted the ranked candidates — "
                    "one catalog-driven sweep over untried healthy "
                    "providers: %s",
                    ", ".join(f"{p}/{m_}" for p, m_ in _sweep))
                for _sp, _sm in _sweep:
                    try:
                        _client = self.clients.get(_sp)
                        if _client is None:
                            continue
                        # Mirror the main loop's request shape (model
                        # remapped to the sweep candidate; pristine
                        # transcript so fallbacks never stack turns).
                        _sweep_kwargs = {
                            "model": _direct_api_model_name(_sp, _sm),
                            "messages": [
                                dict(m) for m in (_pristine_messages
                                                  or messages or [])],
                            "temperature": _required_temperature(
                                _sp, _sm, temperature),
                            "max_tokens": (
                                max_tokens if max_tokens is not None
                                else _DEFAULT_COMPLETION_MAX_TOKENS),
                        }
                        _reasoning_body = (
                            self._disable_reasoning_request_body(
                                _sp, _sm, _client,
                                disable_reasoning=disable_reasoning)
                            or self._reasoning_request_body(
                                _sp, _sm, _sweep_kwargs["max_tokens"])
                        )
                        if _reasoning_body:
                            _sweep_kwargs["extra_body"] = _reasoning_body
                        if caller_deadline is not None:
                            _raise_if_caller_deadline_expired(
                                caller_deadline)
                        _settlement_attempts[0] += 1
                        _sweep_attempt_id = (
                            f"{_settlement_request_id}:"
                            f"{_settlement_attempts[0]}")
                        _sweep_bound = self._admit_physical_attempt(
                            request_id=_settlement_request_id,
                            attempt_id=_sweep_attempt_id,
                            provider_id=_sp,
                            model=_sm,
                            messages=_sweep_kwargs["messages"],
                            max_output_tokens=_sweep_kwargs["max_tokens"],
                            agent_id=agent_id,
                            execution_id=execution_id,
                            chain_id=chain_id,
                            extra_kwargs={
                                k: v for k, v in _sweep_kwargs.items()
                                if k not in ("messages", "model")
                            },
                        )
                        _sweep_settle_undispatched = (
                            self._pre_dispatch_abandon_once(
                                request_id=_settlement_request_id,
                                attempt_id=_sweep_attempt_id,
                                provider_id=_sp,
                                model=_sm,
                                agent_id=agent_id,
                                execution_id=execution_id,
                                chain_id=chain_id,
                            )
                        )
                        try:
                            response = await _to_thread_safe(
                                _deadline_completion_create(
                                    _client, caller_deadline),
                                on_worker_pre_dispatch_expiry=(
                                    _sweep_settle_undispatched),
                                caller_deadline=caller_deadline,
                                caller_timeout=_caller_deadline_timeout(
                                    _sp, caller_deadline),
                                **_sweep_kwargs)
                        except _CallerDeadlineExceeded:
                            _sweep_settle_undispatched()
                            raise
                        self._capture_echoed_model(response)
                        self._stash_last_reasoning(response, finish_reason_sink)
                        _sweep_result = response.choices[0].message.content
                        if _visible_content_missing(_sweep_result):
                            raise _EmptyCompletionError(
                                _sweep_result or "")
                        self._settle_physical_response(
                            provider_id=_sp,
                            model=_sm,
                            response=response,
                            request_id=_settlement_request_id,
                            attempt_id=_sweep_attempt_id,
                            agent_id=agent_id,
                            execution_id=execution_id,
                            chain_id=chain_id,
                                        unknown=_image_cost_is_unknown(
                                            messages, _sweep_bound, _response_usage(response)),
                                        known_free=(_sweep_bound == 0.0),
                        )
                        logger.warning(
                            "completion ladder sweep SUCCEEDED on %s/%s",
                            _sp, _sm)
                        self._last_used_model = _sm
                        self._last_used_provider = _sp
                        set_served_route(_sp, _sm)
                        return _accepted_text_return(
                            outcome_sink, _sweep_result, _sp, _sm,
                            requested_max_tokens=max_tokens,
                            effective_max_tokens=_sweep_kwargs.get(
                                "max_tokens"))
                    except _CallerDeadlineExceeded:
                        raise
                    except Exception as _sweep_attempt_err:
                        logger.warning(
                            f"completion ladder sweep attempt failed for "
                            f"{_sp}/{_sm}: {_sweep_attempt_err}")
                        last_error = _sweep_attempt_err
                logger.error(
                    f"completion ladder sweep exhausted; all fallbacks failed")

            # CALL-LOCAL FAILURE DIAGNOSTICS (2026-11-14). Compute the typed
            # reason and retained attempt evidence BEFORE building any
            # fallback text, so the completion facade can return a structured
            # failure instead of the text as an answer. ``last_error`` and
            # ``failed_providers`` are locals of this call; the stop reason is
            # read from the caller-owned sink, never the shared
            # ``_last_finish_reason`` attribute another concurrent call may
            # have overwritten.
            _last_attempt_finish_reason = None
            if finish_reason_sink is not None:
                _raw_attempt_reason = finish_reason_sink.get("finish_reason")
                if isinstance(_raw_attempt_reason, str):
                    _last_attempt_finish_reason = (
                        _raw_attempt_reason.strip().lower() or None)
            _policy = getattr(self, "provider_policy", None)
            _failure_reason = "all_providers_failed"
            _failure_routing = "ranked_candidates_exhausted"
            if isinstance(last_error, _EmptyCompletionError):
                _failure_reason = "empty_generation"
            if last_error is None and not failed_providers:
                # ZERO provider attempts with no retained error. Two routing
                # shapes produce this: the ranked pool was empty, or the
                # ranked pool had candidates that were all filtered out
                # before dispatch (cooldown, catalog admission, policy,
                # in-flight claim). The retained live evidence cannot
                # distinguish the filters that produced the observed run, so
                # name the ROUTING state and never invent a cause. The old
                # text claimed "every configured provider failed" with
                # "Last error: None".
                _failure_reason = "no_dispatchable_candidates"
                _failure_routing = (
                    "empty_ranked_pool" if not options
                    else "all_candidates_skipped")
                if (_policy is not None
                        and getattr(_policy, "enforced", False)
                        and self.clients
                        and not any(
                            _policy.allows_provider(p)
                            for p in self.clients)):
                    # One REPRODUCIBLE zero-attempt control, not a claim
                    # about the observed live run: an enforcing policy that
                    # allows none of the configured providers. The policy is
                    # never weakened to force a dispatch.
                    _failure_reason = "policy_blocked"
                    _failure_routing = "provider_policy_excluded_all"
            _failure_diagnostics = {
                "candidate_count": len(options),
                "failed_providers": sorted(failed_providers),
                "last_error": (
                    str(last_error)[:500] if last_error else None),
                "last_error_type": (
                    type(last_error).__name__ if last_error else None),
                "last_finish_reason": _last_attempt_finish_reason,
                "routing": _failure_routing,
            }
            if _policy is not None and getattr(_policy, "enforced", False):
                _failure_diagnostics["policy"] = {
                    "mode": getattr(_policy, "mode", None),
                    "allowed_providers": sorted(
                        getattr(_policy, "allowed_providers", []) or []),
                    "revision": getattr(_policy, "revision", None),
                }

            # TRUTHFUL FALLBACK (2026-09-21): the generic "check your API key"
            # text misattributed a temperature-rejection (400) and — worse —
            # was accepted by downstream validators as an answer. Name the
            # actual last error; keep the failure recognizable as failure
            # text (the reply path's error detector matches
            # "couldn't generate a response").
            # CREDIT-EXHAUSTION CLASSIFICATION (user directive 2026-09-23):
            # when every provider failed the SAME way — account-level
            # credit/quota exhaustion — say so plainly and give the
            # actionable remedy; "try again" is false guidance when the
            # balance has not changed. The recognizable failure prefix is
            # kept so downstream error detectors still classify it.
            if _credit_failed_providers:
                _names = ", ".join(sorted(_credit_failed_providers))
                # TRUTHFUL SCOPE (2026-10-03, the taught-employee job): the
                # old text claimed "every configured provider" while the
                # cascade's ranked pool had collapsed to ONE gateway —
                # opencode-go and direct deepseek sat healthy and untried.
                # Name what actually failed, and only claim universality
                # when the sweep found nothing left to try.
                _untried = sorted(
                    p for p in self.clients.keys()
                    if p not in _credit_failed_providers
                    and not self._provider_cooldown_active(p))
                _credit_diagnostics = {
                    "candidate_count": len(options),
                    "failed_providers": sorted(failed_providers),
                    "credit_failed_providers": sorted(
                        _credit_failed_providers),
                    "last_error": (
                        str(last_error)[:500] if last_error else None),
                    "last_error_type": (
                        type(last_error).__name__ if last_error else None),
                    "last_finish_reason": _last_attempt_finish_reason,
                    "routing": (
                        "ranked_candidates_exhausted" if options
                        else "empty_ranked_pool"),
                }
                if _untried:
                    _credit_text = (
                        "I couldn't generate a response — the providers "
                        f"this answer tried ({_names}) are out of credits. "
                        f"Healthy providers ({', '.join(_untried)}) were "
                        "reached by the fallback sweep but could not serve "
                        f"this request either. Last provider error: "
                        f"{str(last_error or '')[:160]}")
                    return _failed_text_return(
                        outcome_sink, "credit_exhausted", _credit_text,
                        diagnostics=_credit_diagnostics)
                _credit_text = (
                    "I couldn't generate a response — every configured "
                    f"provider is out of credits ({_names}). The last "
                    f"provider error: {str(last_error or '')[:160]} Top up "
                    "the provider balances in Settings → Providers, then "
                    "ask again — retrying without a top-up will fail the "
                    "same way.")
                return _failed_text_return(
                    outcome_sink, "credit_exhausted", _credit_text,
                    diagnostics=_credit_diagnostics)
            _cause = str(last_error or "no provider attempted")[:200]
            _failure_text = (
                "I couldn't generate a response — every configured provider "
                f"failed. Last error: {_cause}. Check provider status or "
                "credentials in Settings and try again.")
            # The legacy text above stays for direct generate_response
            # consumers. The STRUCTURED failure message must describe what
            # actually happened: "every configured provider failed" is false
            # when the policy excluded every provider before dispatch.
            _failure_message = _failure_text
            if _failure_reason == "policy_blocked":
                _allowed = ", ".join(
                    _failure_diagnostics.get("policy", {}).get(
                        "allowed_providers") or []) or "none"
                _failure_message = (
                    "No provider was attempted: the installation provider "
                    f"policy excludes every configured provider (allowed: "
                    f"{_allowed}; revision "
                    f"{_failure_diagnostics.get('policy', {}).get('revision')}). "
                    "No provider was called.")
            elif _failure_reason == "no_dispatchable_candidates":
                # The structured message must describe THIS routing state.
                # Saying "the ranked pool was empty" was false whenever
                # candidates existed and every one was filtered out before
                # dispatch. The retained metadata does not identify which
                # filter skipped a candidate, so say filtered/unknown rather
                # than inventing cooldown, catalog, or policy as the cause.
                if _failure_routing == "all_candidates_skipped":
                    _failure_message = (
                        f"No provider was attempted: the ranked pool had "
                        f"{len(options)} candidate(s), but every candidate "
                        "was filtered out before dispatch (the exact skip "
                        "cause was not retained). No provider was called.")
                else:
                    _failure_message = (
                        "No provider was attempted: routing produced no "
                        "dispatchable ranked candidate (the ranked pool was "
                        "empty). No provider was called.")
            elif _failure_reason == "empty_generation":
                _reason_suffix = (
                    f" (last attempt finish_reason={_last_attempt_finish_reason})"
                    if _last_attempt_finish_reason else "")
                _failure_message = (
                    "The provider returned no visible content"
                    f"{_reason_suffix}; no accepted reply was produced. "
                    f"Last error: {_cause}.")
            return _failed_text_return(
                outcome_sink, _failure_reason, _failure_text,
                message=_failure_message,
                diagnostics=_failure_diagnostics)

        except _AccountingBlockedError as accounting_err:
            logger.error(
                "LLM generation blocked by accounting refusal: %s",
                accounting_err)
            _accounting_text = (
                "I couldn't generate a response — this request could not be "
                "authorized against the configured budget/pricing (unknown "
                "or invalid model price, or the budget ledger is "
                "unavailable). Check the model pricing and budget "
                "configuration, then retry.")
            return _failed_text_return(
                outcome_sink, "accounting_blocked", _accounting_text,
                diagnostics={
                    "last_error": str(accounting_err)[:500],
                    "last_error_type": type(accounting_err).__name__,
                })
        except _CallerDeadlineExceeded as deadline_err:
            # PRE-DISPATCH expiry is not a provider response and not a billed
            # attempt: report it as its own terminal outcome so callers cannot
            # mistake it for a provider answer.
            logger.warning(
                "LLM generation stopped before dispatch: %s", deadline_err)
            return _failed_text_return(
                outcome_sink, "deadline_exceeded",
                "I couldn't generate a response — the request deadline "
                "expired before a provider could be dispatched.",
                diagnostics={
                    "last_error": str(deadline_err)[:500],
                    "last_error_type": type(deadline_err).__name__,
                    "routing": "caller_deadline_expired",
                })
        except Exception as e:
            logger.error(f"LLM Generation failed: {e}")
            logger.error(f"LLM Generation failed: {e}", exc_info=True)
            return _failed_text_return(
                outcome_sink, "generation_error",
                "I'm sorry, an error occurred while generating a response. Please try again.",
                diagnostics={
                    "last_error": str(e)[:500],
                    "last_error_type": type(e).__name__,
                })

    def _record_operational_outcome(
        self,
        model: str,
        provider_id: str,
        content: Optional[str],
        finish_reason: Optional[str],
        success: bool,
        cost: Optional[float],
        latency_ms: float,
        exception: Optional[Exception] = None,
        schema_error: bool = False,
        resolved_model: Optional[str] = None,
    ) -> None:
        """Record attempt facts that do not depend on workload learning.

        Drift detection and the stage-router outcome join describe the
        physical attempt, not the learned routing signal. They stay observable
        even when a caller deliberately suppresses learning feedback (the
        opt-in ``single_attempt`` onboarding probe). Best-effort: never raises.
        """
        # R82: silent-bump drift observation (independent of ATOM_LEARNING_ROUTER).
        try:
            from core.llm.model_provenance import (
                get_resolved_model as _cv_resolved,
            )

            effective_resolved = resolved_model or _cv_resolved()
            _get_drift_detector().observe(provider_id, model, effective_resolved or None)
        except Exception:
            pass  # drift detection is best-effort; never blocks generation

        # Stage router outcome join (independent of the learning router flag):
        # when a stage decision is active for this request, write the attempt's
        # outcome back onto the audit row so the calibration script gets
        # cost/quality/latency per decision. Never raises.
        try:
            from core.llm.stage_router import get_stage_decision_carrier, record_stage_outcome

            stage_decision_id = get_stage_decision_carrier()
            if stage_decision_id:
                record_stage_outcome(
                    decision_id=stage_decision_id,
                    success=success,
                    schema_error=schema_error,
                    exception=exception,
                    content=content,
                    finish_reason=finish_reason,
                    actual_cost=cost,
                    actual_latency_ms=latency_ms,
                    actual_model=model,
                    actual_provider=provider_id,
                )
        except Exception:
            pass  # stage outcome is best-effort; never blocks generation

    async def _record_outcome_feedback(
        self,
        model: str,
        provider_id: str,
        task_type: Optional[str],
        content: Optional[str],
        finish_reason: Optional[str],
        success: bool,
        cost: Optional[float],
        latency_ms: float,
        exception: Optional[Exception] = None,
        schema_error: bool = False,
        routing_result_id: Optional[str] = None,
        resolved_model: Optional[str] = None,
        unsupported_figures: Optional[list] = None,
        ungrounded_claims: Optional[list] = None,
        capability_profile: Optional[Any] = None,
    ) -> None:
        """Best-effort workload-learning observation for the learning router.

        Delegates the independent operational signals (drift + stage outcome)
        to ``_record_operational_outcome``, then assesses response quality from
        observable signals (finish_reason, content, exception, schema
        validation) and records it as feedback so per-model predictors learn
        from real outcomes. No-op when ``ATOM_LEARNING_ROUTER`` is off or when
        the router can't be instantiated. Never raises — failures are logged
        and swallowed so the hot generation path is unaffected.

        ``routing_result_id``: when provided (stashed by _rerank_with_learning),
        the feedback carries the id so record_feedback recovers the real
        per-decision prompt features — eliminating train/serve skew. When None,
        a random id is used (feedback falls back to task-level feature defaults).

        ``resolved_model``: R82 provider-echoed model ID. When omitted, falls
        back to the per-call contextvar set by ``_capture_echoed_model``.
        Either way, ``(provider_id, model, resolved)`` is fed to the silent-
        bump drift detector — independent of the learning-router flag.
        """
        self._record_operational_outcome(
            model=model,
            provider_id=provider_id,
            content=content,
            finish_reason=finish_reason,
            success=success,
            cost=cost,
            latency_ms=latency_ms,
            exception=exception,
            schema_error=schema_error,
            resolved_model=resolved_model,
        )

        # OBSERVATION IS NOT GATED: rows accrue in every mode (auto's
        # data supply — gating observation would starve the readiness
        # check that flips re-ranking on). Only RE-RANKING is gated.
        try:
            from core.llm.response_quality import assess_response_quality
            from core.learning_llm_router import LearningBasedRouter
            from core.llm.learning_router_registry import get_learning_router_instance
            import uuid

            learning_router = get_learning_router_instance(observe_only=True)
            if learning_router is None:
                return

            quality = assess_response_quality(
                content=content,
                finish_reason=finish_reason,
                schema_error=schema_error,
                exception=exception,
                unsupported_figures=unsupported_figures,
                ungrounded_claims=ungrounded_claims,
            )
            # Use the stashed decision id when available so feedback recovers
            # the real prompt features (train/serve consistency). Fall back to
            # a random id (task-level feature defaults) when re-ranking didn't fire.
            decision_id = routing_result_id or str(uuid.uuid4())
            # Publish the generation's identity so callers can attach a LATER
            # corrective verdict (fabrication / ungrounded claims are only
            # visible on the assembled reply, after this row exists) to the
            # SAME generation instead of recording a second one. Surfaced
            # through LLMService's result payload; see record_fabrication_signal.
            self._last_feedback_decision_id = decision_id
            try:
                from core.llm.model_provenance import set_feedback_id

                set_feedback_id(decision_id)
            except Exception:  # noqa: BLE001 — attribution is best-effort
                pass
            fb = LearningBasedRouter.build_feedback(
                routing_result_id=decision_id,
                tenant_id=self.tenant_id or "default",
                model_id=model,
                task_type=self._adapt_task_type(task_type),
                quality=quality,
                actual_cost=cost,
                actual_latency_ms=latency_ms,
                provider_id=provider_id,
                capability_profile=(
                    getattr(capability_profile, "name", None)
                    or (str(capability_profile)
                        if capability_profile else None)),
                capability_profile_version=getattr(
                    capability_profile, "version", None),
                workspace_id=self.workspace_id,
            )
            await learning_router.record_feedback(fb)
            # RE-PUBLISH the EFFECTIVE id: when this generation is a RETRY that
            # reused the routing decision, persistence re-keys it onto its own
            # generation id so two real outputs are not merged into one. A
            # corrective verdict must annotate the row THIS attempt wrote, so
            # the payload has to carry the id that was actually stored.
            effective_id = getattr(fb, "routing_result_id", None) or decision_id
            self._last_feedback_decision_id = effective_id
            try:
                from core.llm.model_provenance import set_feedback_id

                set_feedback_id(effective_id)
            except Exception:  # noqa: BLE001 — attribution is best-effort
                pass
        except Exception as e:
            logger.debug(f"Learning-router outcome observation skipped: {e}")

    @staticmethod
    def _adapt_task_type(task_type: Optional[str]) -> str:
        """Map the live path's ad-hoc task_type strings to the router vocabulary."""
        if not task_type:
            return "general"
        mapping = {
            "chat": "question_answering",
            "reasoning": "reasoning",
            "agentic": "tool_use",
            "extraction": "extraction",
            "pdf_ocr": "extraction",
            "code": "code_generation",
            "meta_orchestration": "tool_use",
        }
        return mapping.get(task_type.lower().strip(), "general")

    async def _rerank_with_learning(
        self,
        options: list,
        prompt: str,
        task_type: Optional[str],
        intent: Optional[str] = None,
    ) -> list:
        """Re-rank BPC's candidate list using the learned satisfaction signal.

        Only re-orders the existing list — never adds or removes candidates.
        Returns the original list unchanged when the learning router is off,
        when no learned signal exists (no predictor AND no EMA history), or on
        any error. ``options`` is a list of ``(provider_id, model)`` tuples from
        ``get_ranked_providers``.

        ``intent`` is NOT part of the predictor cache key: training
        (record_feedback) carries no intent dimension, so an intent-scoped key
        would never hit a trained predictor (the live path was dead whenever
        ATOM_LEARNING_ROUTER=true). Predictors are tenant/task-scoped, matching
        the route() path. Intent still enters the *feature vector* (one-hot
        ``intent_*`` features) so per-model predictors learn intent-specific
        satisfaction within the tenant/task bucket — train/serve consistent
        because the same features are stashed with the decision and recovered
        at feedback time.
        """
        if not options or len(options) <= 1:
            # Re-ranking needs at least 2 candidates to matter. Single-provider
            # setups yield 1 — log so operators can diagnose why learning had
            # no effect (it's expected, not a bug).
            if options and _learning_router_enabled():
                logger.debug(
                    f"[LearningRouter] Only {len(options)} BPC candidate(s) — "
                    f"nothing to re-rank (configure multiple provider keys to "
                    f"give the learning router candidates to choose among)"
                )
            return options
        if _learning_router_enabled() is False:
            return options
        try:
            from core.llm.learning_router_registry import get_learning_router_instance
            learning_router = get_learning_router_instance()
            if learning_router is None:
                return options

            # NOTE: the predictor cache key MUST match the training side
            # (record_feedback -> _retrain_router -> _get_per_model_router),
            # which keys per-model predictors under "{tenant}:{task}" — the
            # feedback pipeline has no intent dimension (RoutingFeedback /
            # llm_routing_feedback carry no intent column). An earlier revision
            # appended ":{intent or '_'}" here as a third dimension, but
            # training never wrote that key, so the live path always missed
            # ("cold start") and ATOM_LEARNING_ROUTER=true never re-ranked —
            # the feature was inert in the production path. The 2-part key
            # keeps predictors tenant/task-scoped, consistent with route().
            # Intent still steers routing as one-hot FEATURES (below), which
            # the feedback pipeline DOES carry (stashed prompt_features).
            cache_key = f"{self.tenant_id or 'default'}:{self._adapt_task_type(task_type)}"
            per_model = learning_router._per_model_routers.get(cache_key)

            # EMA can steer even when NO predictor bucket exists yet (full cold
            # start): the EMA term is evaluated per-candidate below, and the
            # learned_any check decides whether any signal exists at all. This
            # used to early-return here, which made the documented cold-start
            # handoff (EMA carries while predictors are cold) dead on the live
            # path. Only skip when neither predictors nor EMA could contribute.
            from core.llm.learning_router_registry import ema_router_enabled

            use_ema = ema_router_enabled()
            if per_model is None and not use_ema:
                return options  # nothing learned available for this tenant/task

            # Build the prompt features once (the 16-feature contract: 10
            # baseline + 6 intent one-hots). The synthetic request object
            # mirrors RoutingRequest without conversation_context — the
            # extractor reads both defensively (getattr), so this can't throw.
            estimated_tokens = max(1, len(prompt) // 4)
            features = learning_router._extract_request_features(
                type("RR", (), {
                    "task_type": self._adapt_task_type(task_type),
                    "estimated_tokens": estimated_tokens,
                    "requires_reasoning": False,
                    "intent": intent,
                })()
            )

            # Score each candidate as a learned per-model satisfaction term
            # (confidence-weighted) PLUS, when ATOM_EMA_ROUTER_ENABLED, an
            # EMA/online-telemetry term weighted by (1 - confidence) — so EMA
            # drives re-ranking during cold start (no/weak predictor) and hands
            # off as predictors mature. Previously this live path ignored EMA
            # entirely, so the EMA flag had zero effect on production routing.
            #
            # Ranking contract (what must stay true for hallucination to steer
            # routing): observed-good > unobserved > observed-bad. A fabricator
            # with success EMA 0.0 must sort BELOW a model with no telemetry at
            # all, or "never observed" silently ties with "observed fabricating"
            # and BPC order reinstates the fabricator.
            tenant = self.tenant_id or "default"
            task = self._adapt_task_type(task_type)
            ema_weight = getattr(learning_router, "_EMA_SCORE_WEIGHT", 0.3)
            # Rank bonus for an UNOBSERVED model — it must sit strictly ABOVE a
            # model observed to fabricate, and strictly BELOW any positive
            # observation. Without it, an unobserved candidate scored exactly
            # 0.0 — identical to a model whose every turn was a fabrication
            # (success EMA 0.0) — so the sort fell back to BPC order and the
            # fabricator was PROMOTED back to its BPC position, including on the
            # next process start (in-memory EMA is rebuilt from DB history).
            #
            # Neutral is not bad: "no evidence" must beat "evidence of harm",
            # while staying sub-CONFIDENCE so it can never outvote a positive
            # observation or a trained predictor. It is a rank gap — it only
            # preserves the existing relative order among unobserved candidates.
            prior_rank_bonus = 0.001

            # NOTE: a model that has never been observed gets no spec-derived
            # score even when its spec looks excellent — "no evidence" must
            # never read as "good evidence".
            scored = []
            learned_any = False
            for idx, (provider_id, model) in enumerate(options):
                if per_model is None:
                    confidence = 0.0
                    pred_term = 0.0
                else:
                    satisfaction = per_model.predict_satisfaction(model, features)
                    if satisfaction is None:
                        # No predictor for this model.
                        confidence = 0.0
                        pred_term = 0.0
                    else:
                        confidence = per_model.confidence(model)
                        pred_term = confidence * satisfaction
                        if confidence > 0:
                            learned_any = True

                # EMA / online term. Even when the predictor is cold
                # (confidence≈0), observed telemetry can still steer ranking.
                #
                # Only a model WITH history produces a term. The route() path can
                # fall back to spec quality/latency/cost when history is missing
                # (it needs a finite score to rank a whole fleet); this live path
                # cannot, because those spec terms are positive for a fabricator
                # too — a spec-quality fallback is exactly what re-promotes a
                # known-bad model above an unobserved one.
                #
                # Success-only by design: latency/cost telemetry must never
                # out-vote hallucination evidence here. A fast, cheap model that
                # invents figures is still a model that invents figures.
                ema_term = None
                if use_ema:
                    ema_key = f"{tenant}:{task}:{model}"
                    ema_data = learning_router._ema_scores.get(ema_key, {})
                    if "success" in ema_data:
                        # EMA of (success AND quality_satisfied), in [0,1].
                        ema_term = (1.0 - confidence) * ema_weight * ema_data["success"]
                        # A zero observation is EVIDENCE (the fabrication is why
                        # this model is ranked last) even though its term is 0.0,
                        # so it must count as a learned signal — otherwise the
                        # whole re-rank was skipped and BPC order silently won.
                        learned_any = True

                if ema_term is not None:
                    score = pred_term + ema_term
                elif pred_term > 0.0:
                    # A trained predictor outranks sheer lack of history.
                    score = pred_term
                else:
                    # Unobserved: keep BPC order, but strictly above a model with
                    # negative evidence (which scores 0.0 from its 0.0 EMA term).
                    score = (len(options) - idx) * prior_rank_bonus
                scored.append((score, provider_id, model))

            if not learned_any:
                return options  # no predictor AND no telemetry to influence order

            # Stable sort by learned score descending (ties keep BPC order).
            scored.sort(key=lambda t: -t[0])
            reranked = [(pid, mdl) for _, pid, mdl in scored]

            # ROUTING DISAGREEMENT LOG (audit item 3): when learned and
            # static ordering disagree, record BOTH orders and the chosen
            # top — an evaluation stream for the trust-horizon decision.
            # Deliberately records no outcome for the unchosen alternative:
            # an unexecuted route has NO known result, and treating it as
            # a success/failure would poison the comparison.
            if reranked and options and reranked[0] != options[0]:
                logger.info(
                    "[LearningRouter] disagreement: static top "
                    f"{options[0][1]} -> learned top {reranked[0][1]} "
                    f"(task={task_type or 'general'}; static order "
                    f"{[m for _, m in options[:3]]}, learned "
                    f"{[m for _, m in reranked[:3]]}; the unchosen "
                    "alternative was not executed and has no outcome)"
                )

            # Mint a routing_result_id and stash the prompt features under it
            # so the outcome-observation hook can recover the REAL features
            # (not task-level defaults) when feedback arrives. This closes the
            # train/serve-skew gap: predictors train on the same features used
            # to make the decision. Stash via the router's thread-safe helper —
            # concurrent handlers on the shared singleton otherwise race on the
            # dict (lost updates / iteration crashes during eviction).
            decision_id = learning_router.stash_decision(features)
            self._pending_routing_result_id = decision_id

            logger.info(
                f"[LearningRouter] Re-ranked {len(reranked)} candidates for "
                f"{cache_key} (learned signal applied, decision_id={decision_id[:8]})"
            )
            return reranked
        except Exception as e:
            logger.debug(f"Learning-router re-rank skipped (non-fatal): {e}")
            return options

    def _stash_decision_features(
        self, prompt: str, task_type: Optional[str],
        intent: Optional[str] = None,
        capability_profile: Optional[Any] = None,
    ) -> Optional[str]:
        """Stash this request's prompt features and return a decision id.

        Paths that DON'T re-rank (structured output, streaming) previously
        recorded outcome feedback with a random id, so record_feedback could
        never recover the real prompt features — predictors for those paths
        trained on constant task-level defaults (Bug 2). This mints a
        routing_result_id and stashes the same feature vector the predictor
        contract expects, so feedback from these paths also trains on real
        features. No-op (returns None) when the learning router is off or on
        any error — callers pass the id through and feedback degrades to the
        random-id path unchanged.

        ``intent`` (when given) is encoded as one-hot intent_* features in the
        stashed vector so these paths' predictors learn intent-specific
        satisfaction too. When None, best-effort intent detection runs on the
        prompt (mirrors generate_response) — any failure leaves intent unset
        (all-zero intent features).
        """
        # Observation-path helper (feeds feedback rows) — not gated;
        # rows accrue in every mode. Rerank consumers gate separately.
        try:
            if intent is None:
                try:
                    from core.llm.intent_detector import get_intent_detector

                    _ir = get_intent_detector().detect(prompt)
                    if _ir.category is not None and _ir.confidence >= 0.5:
                        intent = _ir.category
                except Exception:
                    logger.debug(
                        "Intent detection failed; continuing without", exc_info=True
                    )
            from core.llm.learning_router_registry import get_learning_router_instance

            learning_router = get_learning_router_instance()
            if learning_router is None:
                return None
            estimated_tokens = max(1, len(prompt) // 4)
            features = learning_router._extract_request_features(
                type("RR", (), {
                    "task_type": self._adapt_task_type(task_type),
                    "estimated_tokens": estimated_tokens,
                    "requires_reasoning": False,
                    "intent": intent,
                })()
            )
            if capability_profile is not None:
                # Task-specific routing metadata travels with the outcome
                # row. It is not a training feature; the existing feature
                # extractor ignores unknown keys while the capability ledger
                # reads them with exact profile/version/scope matching.
                features = dict(features or {})
                features.update({
                    "capability_profile": getattr(
                        capability_profile, "name", str(capability_profile)),
                    "profile_version": getattr(
                        capability_profile, "version", ""),
                    "workspace_id": self.workspace_id,
                    "tenant_id": self.tenant_id or "default",
                })
            # Stash via the router's thread-safe helper (concurrent handlers on
            # the shared singleton otherwise race on _routing_decisions).
            return learning_router.stash_decision(features)
        except Exception as e:
            logger.debug(f"Stash-decision-features skipped (non-fatal): {e}")
            return None

    async def generate_with_cognitive_tier(
        self,
        prompt: str,
        system_instruction: str = "You are a helpful assistant.",
        task_type: Optional[str] = None,
        user_tier_override: Optional[str] = None,
        agent_id: Optional[str] = None,
        image_payload: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Generate response using full cognitive tier pipeline.

        Phase 68-06: Integrates CognitiveTierService for end-to-end intelligent routing.

        Pipeline:
        1. Select cognitive tier (classification + workspace preferences)
        2. Check budget constraints (monthly + per-request)
        3. Get optimal model (cache-aware cost scoring)
        4. Generate with automatic escalation on quality issues

        Args:
            prompt: The user query
            system_instruction: System prompt for the LLM
            task_type: Optional task type hint (code, chat, analysis, etc.)
            user_tier_override: Optional user-specified tier (bypasses classification)
            agent_id: Optional agent ID for cost tracking
            image_payload: Optional base64/URL image for multimodal input

        Returns:
            Dictionary with keys:
            - response: Generated text response
            - tier: Cognitive tier used
            - provider: Provider ID used
            - model: Model name used
            - cost_cents: Estimated cost in cents
            - escalated: Whether escalation occurred

        Example:
            >>> handler = BYOKHandler()
            >>> result = await handler.generate_with_cognitive_tier(
            ...     "explain quantum computing",
            ...     task_type="analysis"
            ... )
            >>> print(result["response"])
            >>> print(f"Tier: {result['tier']}, Model: {result['model']}")
        """
        request_id = str(uuid.uuid4())

        # R82: reset stale resolved-model echo (same rationale as
        # generate_response's stage-carrier reset).
        try:
            from core.llm.model_provenance import clear_resolved_model

            clear_resolved_model()
        except Exception:
            pass

        # Phase 68-06: Select tier using CognitiveTierService
        tier = self.tier_service.select_tier(prompt, task_type, user_tier_override)

        # Phase 68-06: Get optimal model (cache-aware)
        estimated_tokens = max(1, len(prompt) // 4) if prompt else 0
        requires_tools = _task_requires_tools(agent_id, task_type)

        provider_id, model = self.tier_service.get_optimal_model(
            tier, estimated_tokens, requires_tools
        )

        if not provider_id or not model:
            logger.warning(f"No models available for tier: {tier.value}")
            return {
                "error": "No models available for this tier",
                "tier": tier.value
            }

        # Phase 68-06: Generate with escalation loop
        current_tier = tier
        max_escalations = 2
        escalated = False
        cumulative_estimated_cents = 0

        for attempt in range(max_escalations + 1):
            estimated_cost = self.tier_service.calculate_request_cost(
                prompt, current_tier, model
            )
            cumulative_estimated_cents += estimated_cost.get('cost_cents', 0)
            if not self.tier_service.check_budget_constraint(cumulative_estimated_cents):
                logger.warning(f"Budget exceeded for request {request_id}")
                cost_is_finite = math.isfinite(cumulative_estimated_cents)
                result = {
                    "error": "Budget exceeded",
                    "tier": current_tier.value,
                    "estimated_cost_cents": cumulative_estimated_cents if cost_is_finite else None
                }
                if not cost_is_finite:
                    result["cost_status"] = "unknown"
                return result

            try:
                # Generate response
                response = await self.generate_response(
                    prompt=prompt,
                    system_instruction=system_instruction,
                    model_type=model,  # Use specific model from tier service
                    task_type=task_type,
                    agent_id=agent_id,
                    image_payload=image_payload
                )

                # generate_response signals failure by returning an apology
                # string rather than raising (its internal fallback). Detect
                # those so escalation can fire on generation failures, not just
                # exceptions (Bug 2): the except block below was unreachable for
                # generation errors because they never raised.
                _GEN_FAILURE_MARKERS = (
                    "i'm sorry, i couldn't generate",
                    "i'm sorry, but an error occurred",
                )
                gen_failed = isinstance(response, str) and any(
                    m in response.lower() for m in _GEN_FAILURE_MARKERS
                )

                if gen_failed:
                    # Treat as an error and let escalation decide (rate-limit /
                    # error branches in should_escalate).
                    should_escalate, reason, target_tier = self.tier_service.handle_escalation(
                        current_tier, None, "generation_failed", False, request_id
                    )
                else:
                    # Phase 68-06: Step 5 - Assess quality and check for
                    # escalation. Previously this passed response_quality=None,
                    # so the QUALITY_THRESHOLD branch never fired and a
                    # truncated/low-quality response was returned as success
                    # every time (Bug 1). Assess the real quality (0-100) and
                    # pass it so quality breaches escalate to a stronger tier.
                    try:
                        from core.llm.response_quality import assess_response_quality
                        rq = assess_response_quality(
                            content=response, finish_reason="stop"
                        )
                        quality_0_100 = (rq.quality_score or 0.0) * 100.0
                    except Exception:
                        quality_0_100 = None
                    should_escalate, reason, target_tier = self.tier_service.handle_escalation(
                        current_tier, quality_0_100, None, False, request_id
                    )

                if not should_escalate:
                    # Success - return response with metadata
                    cost_is_finite = math.isfinite(cumulative_estimated_cents)
                    result = {
                        "response": response,
                        "tier": current_tier.value,
                        "provider": provider_id,
                        "model": model,
                        "cost_cents": cumulative_estimated_cents if cost_is_finite else None,
                        "escalated": escalated,
                        "request_id": request_id
                    }
                    if not cost_is_finite:
                        result["cost_status"] = "unknown"
                    return result

                # Escalate and retry
                logger.info(
                    f"Escalating request {request_id} from {current_tier.value} "
                    f"to {target_tier.value} (reason: {reason.value})"
                )
                current_tier = target_tier
                escalated = True

                # Get new model for escalated tier
                provider_id, model = self.tier_service.get_optimal_model(
                    current_tier, estimated_tokens, requires_tools
                )

                if not provider_id or not model:
                    logger.warning(f"No models available for escalated tier: {current_tier.value}")
                    # Return response from previous attempt
                    cost_is_finite = math.isfinite(cumulative_estimated_cents)
                    result = {
                        "response": response,
                        "tier": tier.value,
                        "provider": provider_id,
                        "model": model,
                        "cost_cents": cumulative_estimated_cents if cost_is_finite else None,
                        "escalated": escalated,
                        "request_id": request_id
                    }
                    if not cost_is_finite:
                        result["cost_status"] = "unknown"
                    return result

            except Exception as e:
                # Check for rate limit escalation
                is_rate_limited = "rate limit" in str(e).lower()

                should_escalate, reason, target_tier = self.tier_service.handle_escalation(
                    current_tier, None, str(e), is_rate_limited, request_id
                )

                if should_escalate and target_tier and attempt < max_escalations:
                    logger.warning(
                        f"Escalating request {request_id} due to error: {reason.value}"
                    )
                    current_tier = target_tier
                    escalated = True

                    # Get new model for escalated tier
                    provider_id, model = self.tier_service.get_optimal_model(
                        current_tier, estimated_tokens, requires_tools
                    )

                    if not provider_id or not model:
                        # No fallback available - return error
                        return {
                            "error": str(e),
                            "tier": current_tier.value,
                            "escalated": escalated
                        }

                    continue  # Retry with escalated tier

                # Max escalations reached or non-escalatable error
                logger.error(f"Generation failed after {attempt + 1} attempts: {e}")
                return {
                    "error": str(e),
                    "tier": current_tier.value,
                    "escalated": escalated
                }

        # Should not reach here, but return last response if loop completes
        return {
            "response": "Max escalation limit reached",
            "tier": current_tier.value,
            "escalated": escalated
        }

    async def generate_structured_response(
        self,
        prompt: str,
        system_instruction: str,
        response_model: Any,
        temperature: float = 0.2,
        task_type: Optional[str] = None,
        agent_id: Optional[str] = None,
        chain_id: Optional[str] = None, # NEW Phase 11
        image_payload: Optional[str] = None, # Phase 14: Vision Support
        cascade: bool = False,  # Phase 2 hallucination mitigation
        provider_model: Optional[tuple] = None,  # R72 F: pin a single (provider, model)
        exclude_provider_model: Optional[tuple] = None,  # route a fallback must NOT retry (e.g. a failed pin: truncation is deterministic per route+cap)
        allow_moa: bool = True,                  # R72 F: opt out of MoA dispatch
        disable_reasoning: bool = False,         # tiny planning calls: skip hidden thinking
        max_tokens: Optional[int] = None,        # explicit structured cap (SC voter passes this)
        stage_decision_id: Optional[str] = None,  # Stage router: audit-row join
        force_value_ranking: bool = False,  # last-resort sweep: rank by value, not cost
        relax_tier: bool = False,  # last-resort sweep: admit paid BYOK rungs (user-approved spend)
        _sweep_depth: int = 0,                   # internal: sweep recursion guard
        route_trace_id: Optional[str] = None,
        _force_candidates: Optional[List[Tuple[str, str]]] = None,  # sweep: catalog-driven pool
        messages: Optional[List[Dict[str, Any]]] = None,  # complete ordered messages
        output_mode: Optional[str] = None,  # "json" forces instructor JSON mode
        claim_wait_seconds: Optional[float] = None,  # bounded sibling-claim wait
        capability_profile: Optional[str] = None,  # server-selected workload contract
        capability_preference: Optional[str] = None,  # economy|balanced|quality
        # Explicit qualification pin: exact route or failed attempt at THIS
        # boundary too. Forwarded by pinned_structured_call for a strict pin;
        # ``None`` (every legacy/ordinary caller) keeps historical behavior.
        strict_pin: Optional[bool] = None,
        # Server-minted reference to a validated measured qualification for
        # this exact pin (see core.llm.qualification_authority). It is
        # revalidated against current durable state inside the pin gate and
        # only substitutes the profile's measured quality component.
        qualification_authority: Optional[Any] = None,
        _precompress_attempted: bool = False,
        # internal: request-wide ledger of exact pairs that already reached
        # transport; the last-resort sweep must not re-dispatch them.
        _attempted_pairs: Optional[Set[Tuple[str, str]]] = None,
        # Narrow opt-in probe mode (default off = ordinary callers unchanged).
        # Requires an exact provider_model + strict_pin + bounded positive
        # max_tokens, forbids images, and issues AT MOST one physical
        # structured request (no MoA, fallback, precompression, provider
        # recovery, wrapper re-ask, or other auxiliary inference).
        single_attempt: bool = False,
    ) -> Any:
        """
        Generate a structured response using instructor with tenant-aware routing.
        Works with both BYOK and Managed AI.
        Supports multimodal inputs via `image_payload`.

        Phase 2 hallucination mitigation — ``cascade`` kwarg:

          When ``True`` AND the original call fails with a *schema-validation*
          error (pydantic ``ValidationError`` or ``json.JSONDecodeError``), the
          handler retries ONCE on the same-provider flagship model. The
          escalation target is resolved via
          ``hallucination_config.get_frontier_model_for_provider`` so the
          BYOK credential set, cost tracker, and rate limits stay constant
          (provider-family invariant is structural here). Transient failures
          (network, rate limit, auth) do NOT escalate — a bigger model won't
          fix them. Already-frontier models do NOT escalate (no double-spend).
          Default ``False`` = byte-identical to pre-Phase-2 behavior.

        R72 Workstream F — Mixture-of-Agents (``allow_moa`` / ``provider_model``):

          When ``allow_moa=True`` (default) AND the global
          ``ATOM_MOA_ENABLED`` flag is on AND this is a genuinely
          hard/irreversible task (COMPLEX/ADVANCED complexity or a
          code/analysis/reasoning task type) with >= 2 candidate providers,
          the handler draws ``ATOM_MOA_SAMPLES`` independent structured
          samples (one per top-ranked provider) then ONE aggregator call to
          synthesize the final answer. MoA replaces the outer cascade loop
          when it fires; each sample still runs with ``cascade`` applied.

          ``provider_model=(provider, model)`` pins the option list to that
          single tuple (used by MoA samples + the aggregator) and disables
          MoA dispatch to prevent recursion. ``allow_moa=False`` opts out of
          MoA entirely (used by the self-consistency voter's own samples).
          ``strict_pin=True`` (forwarded by ``pinned_structured_call`` for an
          explicit qualification pin) makes that pin exact-route-or-failure
          at THIS boundary too: provider/model cooldown, local-only, provider
          policy, request context fit and failed-pin exclusion fail closed
          BEFORE dispatch instead of dropping the pin and re-ranking onto the
          caller's weaker eligible pool. ``None`` keeps the historical
          re-rank for ordinary pins.
          Defaults are chosen so an unmodified call is byte-identical to
          pre-R72 behavior (MoA only fires for hard tasks when enabled).

        ``single_attempt=True`` is a narrowly opt-in server-side probe mode:

          It REQUIRES an exact ``provider_model=(provider, model)``, an
          explicit truthy ``strict_pin``, and a caller-supplied positive
          ``max_tokens`` no greater than ``_SINGLE_ATTEMPT_MAX_TOKENS``; it
          refuses image payloads (including inline image parts). The probe
          issues AT MOST ONE physical ``/chat/completions`` request: MoA,
          fallback/sweep, precompression, provider-recovery re-issues,
          Instructor re-asks, and SDK/wrapper retries are all disabled or
          rejected. The first admission is still reserved/settled normally,
          and provider identity attribution on success is unchanged. The
          default ``False`` leaves every ordinary caller byte-identical.

        Args:
            prompt: The user prompt
            system_instruction: System instruction for the LLM
            response_model: Pydantic model class for structured output
            temperature: Sampling temperature
            task_type: Optional task type hint
            agent_id: Optional agent ID for cost tracking
            image_payload: Optional Base64 image string or URL
            cascade: Opt in to single-retry frontier escalation on
                schema-validation failures (Phase 2 hallucination
                mitigation; default off).
            provider_model: Optional ``(provider, model)`` tuple to pin the
                option list to a single provider/model (R72 F).
            allow_moa: Whether Mixture-of-Agents may fire (R72 F; default
                True). Set False to force the single-attempt path.
            single_attempt: Narrow opt-in probe mode (default False). When
                True, requires an exact ``provider_model``, truthy
                ``strict_pin``, and a bounded positive ``max_tokens``; refuses
                images. It issues at most one physical structured request and
                disables MoA, fallback, precompression, provider recovery,
                Instructor/SDK re-asks, and other auxiliary inference.

        Returns:
            Instance of response_model or None if parsing fails
        """
        if single_attempt:
            # Fail fast on a malformed probe BEFORE routing, admission or any
            # provider interaction. Only opted-in callers can see this error;
            # the ordinary path below is untouched.
            _single_attempt_error = _single_attempt_configuration_error(
                provider_model=provider_model,
                strict_pin=strict_pin,
                max_tokens=max_tokens,
                image_payload=image_payload,
                messages=messages,
            )
            if _single_attempt_error:
                raise ValueError(
                    "single_attempt structured probe refused: "
                    f"{_single_attempt_error}"
                )
            # Normalize the exact pin and hard-disable the modes this probe
            # must never enter. These are LOCAL overrides: the caller's
            # arguments and every ordinary invocation stay unchanged.
            provider_model = tuple(provider_model)
            allow_moa = False
            cascade = False

        self.refresh_credentials_if_changed()
        # Stage router outcome join: stash the decision id on the per-request
        # carrier so _record_outcome_feedback writes the attempt's outcome
        # back onto the audit row (calibration data). Best-effort, never
        # blocks generation.
        try:
            from core.llm.stage_router import set_stage_decision_carrier

            set_stage_decision_carrier(stage_decision_id)
        except Exception:
            pass

        # Check trial/budget restrictions
        if self._is_trial_restricted():
            logger.warning(f"AI Blocked: Trial expired for workspace {self.workspace_id}")
            return None

        # R82: reset stale resolved-model echo before structured attempts.
        try:
            from core.llm.model_provenance import clear_resolved_model

            clear_resolved_model()
        except Exception:
            pass

        if not self.clients:
            logger.warning("No LLM clients available")
            return None

        # REQUEST-OWNED ATTEMPT LEDGER (mirrors _StreamRequestState): one
        # mutable set spans the initial cascade and every recursive sweep
        # frame. The sweep re-ranks the same pool when _force_candidates is
        # None, so without this ledger a failed initial route is paid for
        # twice. A caller that does not pass a ledger gets a fresh one.
        if _attempted_pairs is None:
            _attempted_pairs = set()

        try:
            # Check if instructor is available
            if not INSTRUCTOR_AVAILABLE:
                logger.warning("Instructor not available, falling back to raw response")
                return None
            
            # Get tenant plan and determine BYOK vs managed
            with get_db_session() as db:
                try:
                    tenant_plan = "free"
                    is_managed = True

                    workspace = db.query(Workspace).filter(Workspace.id == self.workspace_id).first()
                    if workspace and workspace.tenant_id:
                        tenant = db.query(Tenant).filter(Tenant.id == workspace.tenant_id).first()
                        if tenant:
                            plan_type = tenant.plan_type
                            tenant_plan = plan_type.value if hasattr(plan_type, 'value') else str(plan_type).lower()

                            # Check for custom BYOK keys
                            complexity = self.analyze_query_complexity(prompt, task_type)
                            temp_provider_id, _ = await self.get_optimal_provider(complexity, task_type, True, tenant_plan, is_managed_service=True)

                            tenant_key = self.byok_manager.get_tenant_api_key(tenant.id, temp_provider_id)
                            if tenant_key:
                                is_managed = False
                            elif self.env_key_providers:
                                # AGPL self-hosted edition: env key = user's own key = BYOK
                                is_managed = False
                            elif tenant_plan.lower() in [p.lower() for p in BYOK_ENABLED_PLANS]:
                                is_managed = False
                except Exception as e:
                    logger.warning(f"Failed to get tenant plan: {e}")
            
            # FREE-TIER MANAGED RESTRICTION — PER ROUTE, IN THE ROUTER.
            # A blanket pre-dispatch return stood here (and briefly came
            # back guarded by `not self.clients`, which the gate above
            # already handles — i.e. disabled for everyone): both forms
            # reject a correctly ranked workspace-owned route before any
            # model call (J6 draft runs 1-4, j6_draft_*2c93a4.json). The
            # policy actually lives in get_ranked_providers' plan gating:
            # `_plan_applies` classifies each candidate's PROVIDER — env-
            # key and registered-local (`local_*`) routes are the
            # workspace's own and exempt; every other (managed, platform-
            # billed) route is held to the tenant plan's allowlist
            # (MODEL_TIER_RESTRICTIONS, core/cost_config.py). A free-tier
            # workspace therefore dispatches only to its own hardware/BYOK
            # or to allowlisted value models, and a workspace with NO
            # configured provider stops at the `if not self.clients` gate
            # above — truthful unavailability, zero dispatch. Dispatch-
            # level controls for all three shapes:
            # tests/test_structured_dispatch_policy.py.
            
            # Get optimal provider and model
            complexity = self.analyze_query_complexity(prompt, task_type)
            _capability = resolve_capability_profile(
                capability_profile, task_type)
            if _capability is not None:
                set_routing_profile(_capability.name, _capability.version)

            # EXPLICIT STRICT QUALIFICATION PIN (dispatch-floor repair).
            # ``pinned_structured_call`` forwards ``strict_pin=True`` only
            # for a call whose contract is exact-route-or-failure. The
            # availability/policy gates below must then REFUSE BEFORE any
            # dispatch instead of dropping the pin and re-ranking onto the
            # caller's already-eligible (weaker/unmeasured) pool: that
            # re-rank used to return a normal model answer before the later
            # identity/effect gate could demote it. ``None`` is every legacy
            # and ordinary caller and keeps the historical re-rank.
            _strict_pin = (
                bool(strict_pin) or qualification_authority is not None
            ) and provider_model is not None

            def _refuse_strict_pin(reason: str, detail: str) -> None:
                """Record and fail ONE strict pin attempt; never dispatch."""
                entry: Dict[str, Any] = {
                    "event": "pin_refused",
                    "route": list(provider_model or ()),
                    "reason": reason,
                    "workspace_id": self.workspace_id or "default",
                    "tenant_id": self.tenant_id or "default",
                }
                if _capability is not None:
                    entry["profile"] = _capability.metadata()
                record_capability_decision(entry)
                set_routing_error("pin_failed", detail)
                _route = tuple(provider_model or ("?", "?"))
                logger.warning(
                    "STRICT PIN %s/%s refused before dispatch (%s): %s — "
                    "no re-ranking, no weaker route",
                    _route[0], _route[1], reason, detail)
                # An availability/policy refusal is an explicit failure of
                # THIS qualification attempt; it never becomes permission to
                # dispatch a different route. The handler's structured
                # contract returns None so the caller keeps its no-result
                # protocol, and the journal carries the precise reason.
                raise RuntimeError(detail)
            
            # Structured generation requires structured support (Phase 6.6)
            requires_tools = _task_requires_tools(agent_id, task_type)
            
            # --- Phase 14: Vision Routing ---
            requires_vision = image_payload is not None
            # Get ranked options — window-aware: the request's own size
            # (learning sections + transcripts can be large) sets the
            # candidate context floor, not just the complexity class.
            estimated_input_tokens = max(
                1000, (len(prompt) + len(system_instruction or "")) // 4
            )
            options = await self.get_ranked_providers(
                complexity, task_type, True, tenant_plan, is_managed,
                requires_tools=True, requires_structured=True,
                estimated_tokens=estimated_input_tokens,
                # Small structured verdicts (planning/extraction/NL→SQL) opt
                # into cost-priority ranking via their task_type — see the
                # _cost_priority block in get_ranked_providers. A pinned
                # provider_model still overrides the list entirely below.
                # The last-resort sweep forces VALUE ranking: its whole point
                # is reaching the healthy paid rung the cost ladder missed.
                cost_priority=(
                    False if (provider_model is not None or force_value_ranking)
                    else None),
                relax_tier=relax_tier,
                capability_profile=(
                    _capability.name if _capability is not None else None),
                capability_preference=capability_preference,
                # SCOPE (owner priority 2026-11-04): the capability layer
                # reads profile-scoped feedback evidence. The handler's own
                # workspace is the scope that wrote those rows; the router's
                # cache default ("default") silently hid workspace-scoped
                # business outcomes from the next decision.
                workspace_id=self.workspace_id or "default",
            )
            # SWEEP ATTEMPT LEDGER (retry amplification): the recursive
            # last-resort sweep re-ranks the same pool when _force_candidates
            # is None. On the SWEEP ONLY, drop every EXACT pair this request
            # already physically attempted — the initial cascade keeps its
            # ranked order and every no-transport exclusion below is still
            # applied by the normal gates.
            if _sweep_depth and _attempted_pairs:
                options = [
                    (p, m) for p, m in options
                    if _route_pair(p, m) not in _attempted_pairs
                ]
            # SWEEP CANDIDATE INJECTION (2026-10-04, the planner-pool
            # starvation): the ranked pool for a task class can contain
            # ONLY the benched gateway's routes (live: planner pool =
            # [openrouter/deepseek-v4-pro] while opencode-go served other
            # calls) because enumeration is keyed on vendor-prefixed
            # model ids. Re-ranking (force_value_ranking) reorders that
            # starved list — it cannot ADD the missing gateway. The sweep
            # injects catalog-driven candidates for untried healthy
            # providers so the healthy gateway actually dispatches.
            if _force_candidates:
                # The injected catalogue pool is subject to the same ledger:
                # a pair that already reached transport must not re-enter the
                # sweep merely because the catalogue still advertises it.
                # Filter exact pairs only, preserving a distinct model on the
                # same provider.
                _force_candidates = [
                    (p, m) for p, m in _force_candidates
                    if _route_pair(p, m) not in _attempted_pairs
                ]
            if _force_candidates:
                # CHURN GUARD (round 64, live DRAFT5 trace): the sweep's
                # candidates can themselves ALL be excluded (single-flight
                # inflight from concurrent turns + provider cooldowns) —
                # re-injecting the same list and re-looping spins exhaust
                # cycles that burn the caller's budget WITHOUT dispatching
                # (attempt 1: 176s, 4 dispatched calls, 5 exhaust loops).
                # Filter to dispatchable candidates; when NONE remain,
                # fail FAST with the diagnosis instead of churning.
                _guard_ok = [
                    (p, m) for p, m in _force_candidates
                    if not self._model_cooldown_active(p, m)]
                if not _guard_ok:
                    logger.warning(
                        "[structured-pool] sweep suppressed: every "
                        "injected candidate is benched/inflight (%s) — "
                        "failing fast with the diagnosis instead of "
                        "spinning exhaust cycles",
                        [f"{p}/{m}" for p, m in _force_candidates[:4]])
                    return None
                # FORCED-CANDIDATE PROFILE GATE (verifier boundary): a sweep
                # must not re-admit a route outside the workload capability
                # profile after the ranked pool was filtered. Apply the same
                # selector to the injected candidates; no hidden fallback.
                if _capability is not None:
                    _forced_evidence = load_feedback_evidence(
                        _capability,
                        workspace_id=self.workspace_id or "default",
                        tenant_id=self.tenant_id or "default",
                        policy_revision=str(getattr(
                            getattr(self, "provider_policy", None),
                            "revision", "") or ""),
                    )
                    _forced_pool = []
                    for _fp, _fm in _guard_ok:
                        _local = (self._local_routes or {}).get(_fm) or {}
                        _owned_local = (
                            _local.get("provider_key") == _fp)
                        if _owned_local:
                            # Declared local limits/flags are authoritative for
                            # this workspace-owned exact route; shared pricing
                            # caches are keyed by model only and can belong to
                            # another provider or carry stale limits.
                            _context_window = _local.get("context_window")
                            if _context_window is None:
                                _context_window = _local.get(
                                    "max_input_tokens")
                            _max_output_tokens = _local.get(
                                "max_output_tokens")
                            if _max_output_tokens is None:
                                _max_output_tokens = _local.get(
                                    "max_tokens")
                            _supports_structured = _local.get(
                                "supports_structured", True)
                            _supports_tools = _local.get(
                                "supports_tools", True)
                            _quality = int(round(float(
                                _local.get("quality_score") or 0.0) * 100.0))
                        else:
                            _context_window = self._route_context_window(
                                _fp, _fm)
                            _max_output_tokens = self._route_output_cap(
                                _fp, _fm)
                            _supports_structured = True
                            _supports_tools = True
                            _quality = get_quality_score(_fm)
                        _forced_pool.append({
                            "provider": _fp, "model": _fm,
                            "quality": _quality,
                            "cost": 0.0,
                            "context_window": _context_window,
                            "max_output_tokens": _max_output_tokens,
                            "supports_structured": _supports_structured,
                            "supports_tools": _supports_tools,
                        })
                    _forced_selection = select_profile_candidates(
                        _capability, _forced_pool,
                        evidence=_forced_evidence,
                        preference=capability_preference)
                    _allowed_routes = [
                        (c["provider"], c["model"])
                        for c in _forced_selection["ranked"]]
                    _allowed_route_set = set(_allowed_routes)
                    _guard_ok = [
                        (p, m) for p, m in _guard_ok
                        if (p, m) in _allowed_route_set]
                    record_capability_decision({
                        "event": "forced_candidates",
                        "profile": _capability.metadata(),
                        "outcome": (
                            "selected" if _guard_ok else "no_suitable"),
                        "candidates": [
                            [c["provider"], c["model"]]
                            for c in _forced_pool],
                        "allowed": [
                            [p, m] for p, m in _allowed_routes],
                        "excluded": list(
                            _forced_selection.get("excluded") or []),
                        "workspace_id": self.workspace_id or "default",
                        "tenant_id": self.tenant_id or "default",
                    })
                    if not _guard_ok:
                        raise NoSuitableConfiguredModelError(
                            _capability, {
                                "outcome": "no_suitable",
                                "selection_reason": (
                                    "forced/catalog fallback candidates "
                                    "do not meet the workload capability "
                                    "profile"),
                            })
                options = list(_guard_ok)
                # EXCLUSION STILL APPLIES (2026-10-04 control check): the
                # injection replaces the starved ranked list, but a route
                # the caller excluded (a failed pin: truncation is
                # deterministic per route+cap) must not re-enter through
                # the sweep. Cooldowns stay enforced per-attempt in the
                # dispatch loop below.
                if exclude_provider_model is not None:
                    options = [
                        (p, m) for p, m in options
                        if (p, m) != tuple(exclude_provider_model)
                    ]
                logger.warning(
                    "[structured-pool] sweep injected %d catalog-driven "
                    "candidate(s): %s", len(options),
                    ", ".join(f"{p}/{m}" for p, m in options[:4]))

            # STRICT QUALIFICATION PIN: an exact capability-pin attempt is
            # either the named route or a failed qualification attempt. It
            # never silently escapes to another model. Availability/context
            # gates still run below for non-capability pins only.
            if provider_model is not None and _capability is not None:
                _pin_evidence = load_feedback_evidence(
                    _capability,
                    workspace_id=self.workspace_id or "default",
                    tenant_id=self.tenant_id or "default",
                    policy_revision=str(getattr(
                        getattr(self, "provider_policy", None),
                        "revision", "") or ""),
                )
                _local_pin = (self._local_routes or {}).get(
                    provider_model[1]) or {}
                _pin_quality = (
                    int(round(float(_local_pin.get("quality_score") or 0.0)
                              * 100.0))
                    if _local_pin else get_quality_score(provider_model[1]))
                _pin_quality_basis = "prior"
                _pin_authority_provenance = None
                # SERVER-VALIDATED MEASURED AUTHORITY (dispatch-floor repair).
                # The repeat-task resolver pins a route from measured held-out
                # benchmark evidence, but this floor used to re-derive the
                # quality input from the static brand prior (or a workspace-
                # declared score) and refuse the very route the comparator
                # had proven. A request-owned reference now carries ONLY the
                # durable identifiers of that measurement; the canonical
                # pipeline is re-run HERE against current state. The reference
                # is never trusted: missing/stale/superseded/tampered/foreign
                # material refuses this exact pin (never a weaker fallback).
                if qualification_authority is not None:
                    _authority = self._revalidate_pin_authority(
                        qualification_authority,
                        provider_model[0], provider_model[1])
                    _pin_authority_provenance = _authority.get(
                        "provenance")
                    if not _authority.get("ok"):
                        _authority_reason = str(
                            _authority.get("reason")
                            or "authority_unreadable")
                        record_capability_decision({
                            "event": "pin_refused",
                            "profile": _capability.metadata(),
                            "route": list(provider_model),
                            "reason": (
                                f"qualification_authority:"
                                f"{_authority_reason}"),
                            "authority": _pin_authority_provenance,
                            "workspace_id": self.workspace_id or "default",
                            "tenant_id": self.tenant_id or "default",
                        })
                        set_routing_error(
                            "pin_failed",
                            "the qualification authority is not current: "
                            f"{_authority_reason}")
                        raise NoSuitableConfiguredModelError(
                            _capability, {
                                "outcome": "pin_failed",
                                "selection_reason": (
                                    "the qualification authority is not "
                                    "current for this route"),
                                "reasons": [_authority_reason],
                            })
                    _pin_quality = int(round(float(
                        _authority["quality"])))
                    _pin_quality_basis = "measured_benchmark"
                _pin_context = None
                try:
                    from core.dynamic_pricing_fetcher import (
                        get_pricing_fetcher_initialized_sync,
                    )
                    _pin_pricing = get_pricing_fetcher_initialized_sync(
                        auto_refresh=False).pricing_cache.get(
                            provider_model[1]) or {}
                    _pin_context = _pin_pricing.get("max_input_tokens")
                except Exception:  # noqa: BLE001 — context is advisory here
                    _pin_context = None
                _pin_decision = pin_decision(
                    _capability, provider_model[0], provider_model[1],
                    quality=_pin_quality,
                    context_window=_pin_context,
                    evidence=_pin_evidence,
                    quality_basis=_pin_quality_basis,
                )
                _pin_journal: Dict[str, Any] = {
                    "event": "pin",
                    "profile": _capability.metadata(),
                    "route": list(provider_model),
                    "eligible": _pin_decision["eligible"],
                    "reasons": _pin_decision["reasons"],
                    "evidence_state": _pin_decision["evidence_state"],
                    "quality": _pin_quality,
                    "quality_basis": _pin_quality_basis,
                    "workspace_id": self.workspace_id or "default",
                    "tenant_id": self.tenant_id or "default",
                }
                if _pin_authority_provenance is not None:
                    _pin_journal["authority"] = _pin_authority_provenance
                record_capability_decision(_pin_journal)
                if not _pin_decision["eligible"]:
                    # Eligibility refusal: publish the existing typed
                    # no_suitable_configured_model code so the strict-pin
                    # wrapper can retain this reason (separate from a
                    # transport/provider failure) without reading prose.
                    set_routing_error(
                        "no_suitable_configured_model",
                        "the qualification pin does not meet the workload "
                        "capability contract")
                    raise NoSuitableConfiguredModelError(
                        _capability, {
                            "outcome": "pin_failed",
                            "selection_reason": (
                                "the qualification pin does not meet the "
                                "workload capability contract"),
                            "reasons": _pin_decision["reasons"],
                        })

            # R72 Workstream F — MoA recursion guard: when a (provider, model)
            # is pinned, reduce the option list to that single tuple so sample
            # and aggregator calls never re-rank providers. The pin is kept
            # ONLY if the pinned model's window can hold the request: the pin
            # used to bypass every context check, and a learning-heavy prompt
            # overflowed it where the ranker would have chosen a bigger model.
            if provider_model is not None:
                _policy = getattr(self, "provider_policy", None)
                if _policy is not None and not _policy.allows(
                        provider_model[0], provider_model[1]):
                    if _strict_pin:
                        _refuse_strict_pin(
                            "provider_policy",
                            "the qualification pin is outside the allowed "
                            "provider policy")
                    # The pin arrived by a path that did not pass the pin
                    # gate. Never dispatch it; the ranked (already policy-
                    # filtered) options govern instead.
                    logger.warning(
                        "[provider-policy] refusing pin %s/%s — outside "
                        "the allowed set (revision %s); re-ranking within "
                        "the policy",
                        provider_model[0], provider_model[1],
                        getattr(_policy, "revision", "?"))
                    provider_model = None
                if provider_model is None:
                    pass
                elif _local_only_blocks_provider(
                        provider_model[0], self._local_routes):
                    if _strict_pin:
                        _refuse_strict_pin(
                            "local_only",
                            "the qualification pin is a cloud route blocked "
                            "by the local-only policy")
                    # LOCAL-ONLY PROVIDER BOUNDARY (owner directive
                    # 2026-10-15): the pin arrived by some path that did
                    # not pass the pin gate (build_provider_model_pin) —
                    # the handler refuses it here, last before dispatch.
                    # The request re-ranks through the local-only pool
                    # (or fails locally); NO cloud call is made.
                    logger.warning(
                        "LOCAL-ONLY: refusing pin %s/%s — cloud dispatch "
                        "is blocked; re-ranking across local providers",
                        provider_model[0], provider_model[1])
                    provider_model = None
                if provider_model is None:
                    pass  # refused above; the ranked options below govern
                elif self._provider_cooldown_active(provider_model[0]) or self._model_cooldown_active(
                    provider_model[0], provider_model[1]
                ):
                    if _strict_pin:
                        _refuse_strict_pin(
                            "cooldown",
                            "the qualification pin's provider or model is "
                            "on cooldown")
                    # A pinned provider on cooldown (rejected credential,
                    # exhausted balance) fails exactly as unpinned — and the
                    # pin BYPASSES the ranking gate where cooldowns are
                    # enforced, so holding it means a guaranteed-dead call
                    # while healthy providers sit idle. Unpin and re-rank;
                    # the ranking gate excludes the benched provider.
                    logger.warning(
                        f"Unpinning {provider_model[0]}/{provider_model[1]} — "
                        "provider or model benched (cooldown active); re-ranking "
                        "across healthy providers"
                    )
                    provider_model = None
                elif not self._pinned_model_fits(
                    provider_model[1],
                    estimated_input_tokens + _DEFAULT_COMPLETION_MAX_TOKENS,
                ):
                    if _strict_pin:
                        _refuse_strict_pin(
                            "context_too_small",
                            "the qualification pin's context window cannot "
                            "hold this request plus completion headroom")
                    logger.warning(
                        f"Unpinning {provider_model[1]} — context window cannot "
                        f"hold ~{estimated_input_tokens} input tokens + completion; "
                        f"re-ranking across all capable providers"
                    )
                    provider_model = None
                else:
                    options = [provider_model]

            # FAILED-PIN EXCLUSION (2026-09-29, fork 91fedfd1): a fallback
            # sweep must not re-rank the route that just failed
            # deterministically (output truncated at max_tokens repeats
            # identically). Filtered where the pin filters — before vision
            # coordination and dispatch.
            options = apply_failed_pin_exclusion(options, exclude_provider_model)
            if _strict_pin and provider_model is not None and (
                    tuple(provider_model) == tuple(exclude_provider_model or ())
                    or tuple(provider_model) not in options):
                # A single-option pool is historically left intact so the
                # cascade is never empty. For a STRICT pin that would dispatch
                # a route the caller explicitly excluded, borrowing an answer
                # from it; the strict contract refuses instead.
                _refuse_strict_pin(
                    "excluded",
                    "the qualification pin was excluded from dispatch")

            # --- Phase 14.5: Coordinated Vision Logic ---
            # Job identity exists before the auxiliary vision dispatch (its
            # own paid physical attempt) so admission and settlement bind to
            # this structured call.
            _structured_settlement_request_id = str(uuid.uuid4())
            if image_payload:
                primary_provider, primary_model = options[0] if options else (None, None)
                if primary_model and not self._model_supports_vision(primary_model):
                    logger.info(f"Coordinating vision (structured) for non-vision model: {primary_model}")
                    vision_desc = await self._get_coordinated_vision_description(
                        image_payload=image_payload,
                        tenant_plan=tenant_plan,
                        is_managed=is_managed,
                        request_id=_structured_settlement_request_id,
                        agent_id=agent_id,
                        chain_id=chain_id,
                    )
                    if vision_desc:
                        mapping_instr = (
                            "\n[COORDINATE MAPPING]:\n"
                            "The coordinates below are on a normalized 1000x1000 grid. "
                            "Coordinate clicking (browser_click_coords) is retired: derive a CSS selector "
                            "for the element instead and click it with browser_click(selector), or hand the "
                            "whole browser task to operator_start_task.\n"
                        )
                        prompt = f"[VISUAL CONTEXT ANALYSIS]:\n{vision_desc}\n{mapping_instr}\n\n[USER REQUEST]:\n{prompt}"
                        image_payload = None
            
            # Filter for Vision logic if needed - Use pricing cache lookup
            if requires_vision:
                vision_options = []
                for prov, mod in options:
                    if self._model_supports_vision(mod):
                        vision_options.append((prov, mod))
                
                if vision_options:
                    options = vision_options
                elif _strict_pin:
                    # The panic default is a DIFFERENT route. A strict pin
                    # refuses instead of borrowing it.
                    _refuse_strict_pin(
                        "vision_unsupported",
                        "the qualification pin cannot serve the request's "
                        "vision payload")
                else:
                    logger.warning("No standard vision models found for structured output. Defaulting to GPT-4o.")
                    options = [("openai", "gpt-4o")] # Panic fallback

            # A capability-profile production call gets the primary eligible
            # route plus at most ONE bounded escalation candidate. The normal
            # structured cascade can otherwise walk the whole ranked pool.
            if _capability is not None and len(options) > 2:
                options = options[:2]
                record_capability_decision({
                    "event": "bounded_cascade",
                    "profile": _capability.metadata(),
                    "routes": [list(route) for route in options],
                    "workspace_id": self.workspace_id or "default",
                    "tenant_id": self.tenant_id or "default",
                })

            if not options:
                if _capability is not None:
                    detail = {
                        "outcome": "no_suitable",
                        "profile": _capability.metadata(),
                        "selection_reason": (
                            "no configured route meets the workload "
                            "capability floor after all eligibility gates"),
                    }
                    record_capability_decision({
                        "event": "no_suitable", **detail,
                        "workspace_id": self.workspace_id or "default",
                        "tenant_id": self.tenant_id or "default",
                    })
                    set_routing_error(
                        "no_suitable_configured_model",
                        detail.get("selection_reason"))
                    raise NoSuitableConfiguredModelError(_capability, detail)
                if _strict_pin:
                    _refuse_strict_pin(
                        "no_eligible_route",
                        "the qualification pin was filtered out of the "
                        "dispatch options")
                return None

            # --- R72 Workstream F: Mixture-of-Agents dispatch ---
            # MoA replaces the outer cascade loop when it fires. Only for
            # genuinely hard tasks (COMPLEX/ADVANCED or code/analysis/
            # reasoning) with >= 2 candidate providers. Vision and pinned
            # provider_model calls never use MoA (both would distort the
            # sample set / re-trigger recursion).
            from core.hallucination_config import (
                get_moa_samples,
                is_moa_enabled,
            )
            if (
                allow_moa
                and not single_attempt
                and is_moa_enabled()
                and provider_model is None
                and image_payload is None
                and len(options) >= 2
                and self._moa_eligible(complexity, task_type)
            ):
                return await self.generate_structured_moa(
                    prompt=prompt,
                    system_instruction=system_instruction,
                    response_model=response_model,
                    temperature=temperature,
                    task_type=task_type,
                    agent_id=agent_id,
                    chain_id=chain_id,
                    options=options,
                    tenant_plan=tenant_plan,
                    is_managed=is_managed,
                    complexity=complexity,
                    cascade=cascade,
                )

            # Stash prompt features for this decision so the structured-output
            # outcome hook can recover REAL features (not task defaults) when
            # recording feedback. The structured path doesn't re-rank, so without
            # this its feedback trained predictors on constant features (Bug 2).
            structured_decision_id = self._stash_decision_features(
                prompt, task_type, capability_profile=_capability)
            route_trace_id = route_trace_id or (
                f"structured-{uuid.uuid4().hex[:12]}"
            )
            # Server-owned settlement identity created ONCE per structured
            # call, before the provider loop (and before the auxiliary vision
            # dispatch above). Never derived from a caller header/trace (two
            # no-trace or pinned calls must not collapse onto the same unique
            # attempt_id), and never regenerated on a replay of the same
            # settlement.
            if self._structured_route_trace_enabled():
                logger.info(
                    "[structured-route-trace] %s",
                    json.dumps({
                        "trace_id": route_trace_id,
                        "event": "start",
                        "task_type": task_type,
                        "route_count": len(options),
                        "sweep_depth": _sweep_depth,
                    }, sort_keys=True),
                )

            # Phase 2 hallucination mitigation — cascade state.
            # Local only; never written to ``self`` (thread-safety).
            from core.hallucination_config import (
                get_frontier_model_for_provider,
                is_frontier_model,
            )

            try:
                from pydantic import ValidationError as _PydanticValidationError
            except ImportError:  # pragma: no cover - pydantic always present
                _PydanticValidationError = ()  # type: ignore[assignment]

            last_error = None
            last_was_schema_error = False
            cascade_attempted = False

            # Mutable list so we can insert the escalation target mid-loop
            # without re-iterating the original ranking.
            cascade_options: list = list(options)
            cascade_idx = 0
            primary_provider = cascade_options[0][0] if cascade_options else None
            failed_providers = set()
            # A pinned pair (MoA recursion guard above) is the caller's
            # explicit choice — the serves-model gate must not veto it. Every
            # OTHER candidate is BPC-ranked, and a ranked name the provider's
            # own API rejects ('tencent/deepseek-v4-pro' sent to direct
            # deepseek, the stale 'deepseek-v3-2-251201') is a doomed round
            # trip: the two completion cascades already gate this way (6255/
            # 6958); the structured path was the one path that didn't, which
            # is why it burned its whole budget on 400s (live 2026-09-20).
            _pinned_pair = tuple(provider_model) if (
                provider_model is not None
                and cascade_options == [tuple(provider_model)]) else None
            _attempted_any = False
            _attempt_count = 0
            # One monotonic attempt id per PHYSICAL paid call. The outer
            # recovery loop and Instructor's own internal retries both draw
            # from this sequence, so a re-issue can never reuse an earlier
            # admission (same request binding, distinct attempt identity).
            _attempt_sequence = itertools.count(1)

            # single_attempt cleanup state: every admitted-but-never-sent
            # reservation must be closed at $0. These stay None for ordinary
            # callers, so their behavior is unchanged.
            _single_attempt_dispatcher: Optional[
                _StructuredPhysicalDispatch] = None
            _single_attempt_settle_unused = None

            def _next_structured_attempt_id() -> str:
                return (
                    f"{_structured_settlement_request_id}:"
                    f"{next(_attempt_sequence)}")

            _structured_skipped = 0
            # 2026-09-23 route-exclusion trace: every refused candidate with
            # its reason + evidence age, emitted as ONE correlated line when
            # the cascade exhausts (see _route_exclusion_trace_and_refresh).
            _cascade_exclusions: list = []

            while cascade_idx < len(cascade_options):
                provider_id, model = cascade_options[cascade_idx]
                cascade_idx += 1
                set_requested_route(provider_id, model)
                if provider_id in failed_providers:
                    self._trace_structured_route(
                        route_trace_id, provider_id, model, "skip",
                        "already_failed_provider")
                    self._note_cascade_exclusion(
                        _cascade_exclusions, provider_id, model,
                        "already_failed_provider")
                    _structured_skipped += 1
                    continue
                # DIRECT deepseek serves ONLY its own two model names (live
                # 2026-09-23: "supported API model names are deepseek-flash,
                # deepseek-v4-pro" — every other catalog variant 400'd).
                # Skip candidates the direct API cannot serve instead of
                # paying the round trip.
                if provider_id == "deepseek":
                    _bare = _direct_api_model_name("deepseek", model)
                    if _bare not in ("deepseek-flash", "deepseek-v4-pro"):
                        logger.info(
                            f"structured gate: skipping deepseek/{model} — "
                            f"direct API does not serve {_bare!r}")
                        self._trace_structured_route(
                            route_trace_id, provider_id, model, "skip",
                            "direct_api_model_unserved", _bare)
                        self._note_cascade_exclusion(
                            _cascade_exclusions, provider_id, model,
                            "direct_api_model_unserved")
                        _structured_skipped += 1
                        continue
                    # SERVABLE name — fall through to dispatch (the stray
                    # unconditional continue here skipped EVERY deepseek
                    # candidate including the valid ones, so direct-deepseek
                    # pins never dispatched — found by review 2026-09-23).
                if not self.clients.get(provider_id):
                    # SILENT before 2026-09-20: this skip made a ladder die
                    # with "Last error: None" and no attempt warnings — the
                    # visible symptom was an unattributable all-providers-
                    # failed. A handler whose client build dropped a provider
                    # (transient credential-store read) must SAY so.
                    logger.warning(
                        "structured cascade skips %s/%s: no client built "
                        "for this provider in this handler", provider_id,
                        model)
                    self._trace_structured_route(
                        route_trace_id, provider_id, model, "skip",
                        "client_not_initialized")
                    self._note_cascade_exclusion(
                        _cascade_exclusions, provider_id, model,
                        "client_not_initialized")
                    _structured_skipped += 1
                    failed_providers.add(provider_id)
                    continue
                if (provider_id, model) != _pinned_pair \
                        and not self._dispatch_catalog_admits(
                            provider_id, model, None,
                            operation="structured"):
                    self._trace_structured_route(
                        route_trace_id, provider_id, model, "skip",
                        "catalog_not_in_provider")
                    self._note_cascade_exclusion(
                        _cascade_exclusions, provider_id, model,
                        "catalog_not_in_provider")
                    _structured_skipped += 1
                    continue
                # STRUCTURED-PROTOCOL GATE (2026-10-08 case-4 trial): a
                # pair memoized as rejecting BOTH instructor protocols
                # (400 ModelProtocolUnsupported in TOOLS and JSON modes)
                # cannot serve this cascade at all — skip it before
                # dispatch instead of re-paying the doomed round trip on
                # every structured sweep. Streaming cascades keep the
                # pair: the model serves plain completions fine. Keyed
                # "provider/model" like every other pair memo.
                if (provider_id, model) != _pinned_pair \
                        and f"{provider_id}/{model}" in (
                            _STRUCTURED_PROTOCOL_UNSUPPORTED):
                    self._trace_structured_route(
                        route_trace_id, provider_id, model, "skip",
                        "structured_protocol_unsupported")
                    self._note_cascade_exclusion(
                        _cascade_exclusions, provider_id, model,
                        "structured_protocol_unsupported")
                    _structured_skipped += 1
                    continue
                if self._model_cooldown_active(provider_id, model):
                    self._trace_structured_route(
                        route_trace_id, provider_id, model, "skip",
                        "model_cooldown")
                    self._note_cascade_exclusion(
                        _cascade_exclusions, provider_id, model,
                        "model_cooldown")
                    _structured_skipped += 1
                    continue
                if self._provider_cooldown_active(provider_id):
                    # Same skip the other cascades apply (see 6247/6946): a
                    # provider benched process-wide (dead credential, rate
                    # limit) must not re-enter THIS cascade either — the
                    # structured path is where a benched opencode-go kept
                    # re-paying a doomed 401 round trip on every call (live
                    # 2026-09-17 acceptance logs: ~700 wasted 401s across
                    # five same-key models, 32 exhausted chains).
                    self._trace_structured_route(
                        route_trace_id, provider_id, model, "skip",
                        "provider_cooldown")
                    self._note_cascade_exclusion(
                        _cascade_exclusions, provider_id, model,
                        "provider_cooldown")
                    _structured_skipped += 1
                    continue
                self._trace_structured_route(
                    route_trace_id, provider_id, model, "dispatch", "")
                _attempt_input_tokens = 0
                _attempt_output_tokens = 0
                _attempt_cost: Optional[float] = None
                try:
                    # Get the client and wrap with instructor
                    client = self.clients.get(provider_id)
                    if not client:
                        self._trace_structured_route(
                            route_trace_id, provider_id, model, "skip",
                            "client_not_initialized")
                        _structured_skipped += 1
                        failed_providers.add(provider_id)
                        continue
                    # Endpoint identity is read from this server-owned client
                    # (never a request field). A client without a readable
                    # base_url is UNKNOWN, not attested: legacy path.
                    try:
                        _configured_endpoint = getattr(
                            client, "base_url", None)
                    except Exception:  # noqa: BLE001 — unknown endpoint
                        _configured_endpoint = None
                    _wire_contract = resolve_structured_wire_contract(
                        provider_id, model,
                        configured_endpoint=_configured_endpoint)
                    _wire_protocol = (
                        _wire_contract.protocol if _wire_contract else None)
                    _json_mode = (
                        str(output_mode or "").strip().lower() == "json"
                        or _wire_protocol == STRUCTURED_PROTOCOL_JSON
                        or f"{provider_id}/{model}" in _TOOLCHOICE_UNSUPPORTED
                        or (
                            _wire_contract is not None
                            and _wire_contract.requires_thinking_disabled
                            and f"{provider_id}/{model}"
                            in _THINKING_SWITCH_UNSUPPORTED
                        ))
                    # ONE ADMISSION PER WIRE CALL. The call-scoped admission
                    # below covers the FIRST physical request; Instructor's
                    # own internal retry (default for unprofiled calls) is
                    # still allowed, and the wrapper admits/settles every
                    # additional wire request under its own attempt id.
                    _dispatcher = _StructuredPhysicalDispatch(
                        handler=self,
                        request_id=_structured_settlement_request_id,
                        provider_id=provider_id,
                        model=model,
                        agent_id=agent_id,
                        chain_id=chain_id,
                        next_attempt_id=_next_structured_attempt_id,
                        single_attempt=single_attempt,
                    )
                    if single_attempt:
                        _single_attempt_dispatcher = _dispatcher
                    _dispatch_client = _dispatcher.wrap_client(client)
                    instructor_client = (
                        instructor.from_openai(
                            _dispatch_client, mode=instructor.Mode.JSON)
                        if _json_mode
                        else instructor.from_openai(_dispatch_client))
                    # MEASURED, NOT ADOPTED (round-19 A/B,
                    # ab_native_schema_20261014_173715.json): a native
                    # json_schema response_format for registered ollama
                    # routes VALIDATES (result_type=CanvasEditPlan) but
                    # drives this model to DEGENERATE empty ops — 0/3
                    # valid plans, no better than the original path's
                    # 0/3 shape-instability failures. Per the work
                    # order, production changes only on a demonstrated
                    # improvement; the constraint selection is therefore
                    # NOT active. The measured arms: original scaffold +
                    # default transport 0/3 (shape instability); original
                    # scaffold + native constraint 0/3 (degenerate ops);
                    # minimal scaffold + default transport 3/3 at
                    # 2.3-11.9s with the full canvas preserved. (The
                    # dispatch/cancellation instrumentation stays — it is
                    # measurement, not behavior.)
                    # TEMPERATURE-LOCKED pairs (OpenCode Go: kimi-k2.7-code et
                    # al. accept only ONE temperature value each) send their
                    # required value from the start — the memo below means the
                    # doomed call at the requested temperature is paid ONCE
                    # per process, never again.
                    _effective_temperature = _required_temperature(
                        provider_id, model, temperature)
                    
                    # Fit the flat prompt for this route only. A larger
                    # fallback still starts from the caller's full prompt.
                    route_prompt = prompt
                    context_window = self.get_context_window(model)
                    reserve_context_tokens = 1500
                    available_chars = max(0, context_window - reserve_context_tokens) * 4
                    if (not single_attempt and not messages
                            and len(prompt) > min(
                                context_window * 3, available_chars)):
                        extraction_user_id = getattr(self, "user_id", None)
                        extraction_scope = (self.workspace_id, self.tenant_id, extraction_user_id)
                        if not _precompress_attempted and all(
                            isinstance(value, str) and value.strip()
                            for value in extraction_scope
                        ):
                            _precompress_attempted = True
                            try:
                                from core.turn_fact_queue import get_extraction_queue

                                queue = get_extraction_queue()
                                queue.enqueue(
                                    prompt=prompt,
                                    workspace_id=self.workspace_id,
                                    tenant_id=self.tenant_id,
                                    user_id=extraction_user_id,
                                    model=model,
                                )
                                queue.ensure_worker()
                            except Exception as exc:
                                logger.debug("turn fact pre-compress enqueue skipped: %s", exc)

                        route_prompt = self.truncate_to_context(
                            prompt, model, reserve_tokens=reserve_context_tokens)
                        logger.info("Truncated prompt for %s (%s context tokens)",
                                    model, context_window)

                    # Make the structured request
                    logger.info(f"Structured generation ({tenant_plan}, {'Managed' if is_managed else 'BYOK'}): {provider_id}/{model}")
                    
                    # Construct Messages (Phase 14: Multimodal). A caller that
                    # supplies the COMPLETE ordered list (review transport)
                    # keeps every message; the legacy prompt/system path is
                    # byte-identical for all other callers.
                    if messages:
                        request_messages = [
                            dict(message) for message in messages
                            if isinstance(message, dict)
                        ]
                    else:
                        request_messages = [{
                            "role": "system", "content": system_instruction,
                        }]
                        if image_payload:
                            # OpenAI / Compatible Vision Format
                            user_content = [
                                {"type": "text", "text": route_prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": image_payload if image_payload.startswith("http") else f"data:image/jpeg;base64,{image_payload}"
                                    }
                                }
                            ]
                            request_messages.append(
                                {"role": "user", "content": user_content})
                            logger.info(
                                f"Adding visual payload to STRUCTURED "
                                f"request for {model}")
                        else:
                            request_messages.append(
                                {"role": "user", "content": route_prompt})

                    _structured_start = time.time()
                    # R83 #6: soft self-consistency — request logprobs and
                    # stamp the parsed model with its mean token logprob so
                    # the voter can weight samples by probability. Default ON
                    # (shadow-only — the vote outcome never changes); strictly
                    # off = byte-identical request and response handling.
                    # A gateway that rejects the ``logprobs`` kwarg gets ONE
                    # retry without it, so soft-SC can never fail a
                    # structured call that would otherwise succeed.
                    _soft_sc_on = False
                    try:
                        from core.hallucination_config import is_sc_soft_enabled
                        _soft_sc_on = is_sc_soft_enabled()
                    except Exception:
                        pass
                    # Completion cap for structured calls. 1000 starved
                    # reasoning models (minimax-m3 burns 750–3,155 tokens
                    # thinking BEFORE the answer): the plan died at
                    # finish_reason='length' with content=None and the whole
                    # structured stage reported "all providers failed"
                    # (observed live on the canvas editor, 2026-08-31). The
                    # cap is a ceiling, not a target — short answers are
                    # unaffected — so default generously and allow override.
                    # An explicit per-call cap (e.g. the SC voter's 500-token
                    # judge samples) wins over the env default.
                    _structured_max_tokens = int(
                        max_tokens) if max_tokens else int(
                        os.getenv("ATOM_STRUCTURED_MAX_TOKENS", "6000")
                    )
                    _create_kwargs = dict(
                        model=_direct_api_model_name(provider_id, model),
                        response_model=response_model,
                        messages=request_messages,
                        temperature=_effective_temperature,
                        max_tokens=_structured_max_tokens,
                    )
                    # ONE RETRY OWNER for a capability-bound workload. The
                    # outer provider cascade + the explicit recovery loop own
                    # this call's bounded retries; Instructor/SDK internal
                    # retries must not multiply them (the held-out timeout
                    # showed instructor_retries while the outer stage also
                    # retried). Unprofiled legacy calls keep their historical
                    # transport behavior.
                    if _capability is not None:
                        _create_kwargs["max_retries"] = 0
                    # Key for the three per-(provider, model) capability memos
                    # below (_TOOLCHOICE_UNSUPPORTED / _REASONING_MANDATORY /
                    # _LOGPROBS_UNSUPPORTED). Defined BEFORE them because the
                    # extra_body decision already consults the reasoning memo.
                    _logprobs_key = f"{provider_id}/{model}"
                    # PROVIDER/MODEL WIRE CONTRACT (2026-11-17): ONLY an
                    # exact, dated (provider, model) declaration in
                    # core.llm.wire_capabilities, bound to the client's ACTUAL
                    # configured base URL, changes the request shape. A
                    # provider label is not an endpoint: OPENCODE_BASE_URL can
                    # repoint opencode-go at Zen/custom/loopback, and that
                    # client must not inherit the Go route's attestation.
                    # Endpoint identity comes from this server-owned client,
                    # never from a request field. A missing/overridden/
                    # look-alike endpoint resolves None and keeps the legacy
                    # payload + reactive recovery below.
                    #
                    # A declared route gets the thinking switch ONLY when its
                    # declaration carries one that the exact endpoint is
                    # attested to accept — never the OpenRouter extension.
                    # DeepSeek's first-party API enables thinking by default
                    # and rejects forced/named tool_choice in that mode; its
                    # documented OpenAI-format switch is
                    # reasoning_effort="none". The Go JSON declaration carries
                    # NO switch: JSON is legal in thinking mode and the
                    # gateway's forwarding of reasoning_effort was never
                    # captured, so none is invented even when the caller asks
                    # to disable reasoning.
                    #
                    # Everything else resolves to None and keeps the
                    # historical payload below byte-for-byte. That includes
                    # OpenAI: this resolver returns None for it, and the
                    # legacy OpenRouter-style reasoning object is STILL
                    # attached unchanged when disable_reasoning is set. The
                    # declaration layer does not suppress it.
                    _structured_thinking_extra: Optional[Dict[str, Any]] = None
                    _structured_thinking_key: Optional[str] = None
                    if _wire_contract is not None:
                        _structured_thinking_key = (
                            _wire_contract.thinking_disable_key)
                        if (
                            _wire_contract.requires_thinking_disabled
                            or disable_reasoning
                        ) and _logprobs_key not in _THINKING_SWITCH_UNSUPPORTED:
                            _structured_thinking_extra = (
                                _wire_contract.extra_body())
                        if _structured_thinking_extra:
                            # extra_body, because the typed SDK create()
                            # rejects provider-extension kwargs directly.
                            _create_kwargs["extra_body"] = (
                                _structured_thinking_extra)
                    elif disable_reasoning:
                        # Legacy (undeclared route, INCLUDING OpenAI and every
                        # future/legacy/other-gateway model): the historical
                        # OpenRouter unified reasoning switch, unchanged. A
                        # reasoning model burns 1,200–2,000 hidden tokens
                        # (30–60s) BEFORE a 60-line planning answer —
                        # measured on minimax-m3 for the canvas editor + tool
                        # planner (2026-09-01). Planning prompts need no
                        # thinking; this turns minute-long stages into
                        # seconds. The exact-route resolver returning None
                        # does NOT remove this field.
                        #
                        # Skipped entirely for a pair already memoized as
                        # reasoning-MANDATORY (see _REASONING_MANDATORY): sending
                        # it again just buys the same 400.
                        if _logprobs_key not in _REASONING_MANDATORY:
                            _create_kwargs["extra_body"] = {
                                "reasoning": {"enabled": False, "exclude": True},
                            }
                    if _soft_sc_on and _logprobs_key not in _LOGPROBS_UNSUPPORTED:
                        # A declared route that documents/observes logprobs
                        # rejection skips the optional field before dispatch:
                        # it only weights soft-SC samples, never validates,
                        # so paying a deterministic 400 for it is pure waste.
                        if (_wire_contract is None
                                or _wire_contract.supports_logprobs):
                            _create_kwargs["logprobs"] = True
                    # Request-kwarg recovery loop. Each recoverable rejection
                    # (thinking-mode tool_choice, reasoning-mandatory 400,
                    # unsupported logprobs) strips the offending kwarg ONCE and
                    # re-issues. Previously these were three SIBLING ``except``
                    # clauses whose ``else: raise`` relied on re-raised
                    # exceptions chaining to the next clause — they do NOT: only
                    # one clause body ever runs, so the later recoveries were
                    # dead code. That silently killed the reasoning-mandatory
                    # retry (live 2026-09-10: every attempt failed with
                    # "Reasoning is mandatory …" and never retried; 13x on
                    # glm-5.3-flash, then gpt-5-mini once routing became
                    # dynamic). A loop makes each recovery reachable, in order,
                    # with each step dropping exactly one kwarg so it cannot
                    # re-trigger itself.
                    _recovered: set = set()
                    result = None
                    while True:
                        try:
                            # to_thread: instructor here wraps the SYNC client —
                            # a bare call blocked the loop for the whole
                            # structured round trip (same starvation as
                            # generate_response).
                            _attempt_t0 = time.time()
                            # BOUNDED CLAIM WAIT (J6 round 19): the
                            # turn's OWN sibling legs (chat-leg tool plan,
                            # edit plan) target the same local route; an
                            # instant refusal made the second leg fail
                            # before any dispatch (counted campaign
                            # 20261014_201654: model_inflight, 0.4s
                            # CanvasPlanUnavailable). Wait — bounded well
                            # inside the caller's own wait_for deadline —
                            # for the current holder to finish, instead
                            # of failing the sibling leg.
                            _holder = "completion2:" + str(
                                task_type or "general")
                            _release_state = {
                                "released": False,
                                "lock": threading.Lock(),
                            }

                            _claim_token: Optional[str] = None

                            def _release_once(*_args):
                                with _release_state["lock"]:
                                    if _release_state["released"]:
                                        return
                                    _release_state["released"] = True
                                self._release_model_attempt(
                                    provider_id, model, holder=_holder,
                                    token=_claim_token)
                            _claim_wait_deadline = time.time() + float(
                                claim_wait_seconds or 20.0)
                            while not _claim_token:
                                _claim_token = self._claim_model_attempt(
                                    provider_id, model, holder=_holder)
                                if _claim_token:
                                    break
                                if time.time() >= _claim_wait_deadline:
                                    raise _ModelAttemptInFlight(
                                        f"{provider_id}/{model} claim "
                                        "still held after the bounded "
                                        "wait")
                                await asyncio.sleep(0.25)
                            # This exact pair now reaches transport. Record it
                            # in the request-wide ledger BEFORE the blocking
                            # call so a timeout/cancellation that later
                            # triggers the sweep cannot re-dispatch it.
                            _attempted_pairs.add(_route_pair(provider_id, model))
                            _attempted_any = True
                            _attempt_count += 1
                            _structured_attempt_id = (
                                _next_structured_attempt_id())
                            _structured_schema_text = None
                            try:
                                if hasattr(response_model, "model_json_schema"):
                                    _structured_schema_text = json.dumps(
                                        response_model.model_json_schema(),
                                        default=str)
                                else:
                                    _structured_schema_text = str(response_model)
                            except Exception:
                                _structured_schema_text = None
                            _structured_reservation_output = (
                                int(max_tokens) if max_tokens else int(
                                    os.getenv(
                                        "ATOM_STRUCTURED_MAX_TOKENS", "6000"))
                            )
                            # Same per-physical-attempt admission as the
                            # chat/stream/ordinary slices: bound the ACTUAL
                            # payload (messages/roles/tool shape), schema and
                            # this attempt's cap; multimodal requests only
                            # stay free on an authoritative numeric-zero price.
                            _structured_dispatch_messages = (
                                _create_kwargs.get("messages")
                                or messages
                                or [{"role": "user", "content": route_prompt}]
                            )
                            try:
                                _structured_reservation_bound = (
                                    self._admit_physical_attempt(
                                        request_id=(
                                            _structured_settlement_request_id),
                                        attempt_id=_structured_attempt_id,
                                        provider_id=provider_id,
                                        model=model,
                                        messages=_structured_dispatch_messages,
                                        max_output_tokens=(
                                            _structured_reservation_output),
                                        agent_id=agent_id,
                                        chain_id=chain_id,
                                        schema_text=_structured_schema_text,
                                        extra_kwargs={
                                            k: v for k, v in
                                            _create_kwargs.items()
                                            if k not in
                                            ("messages", "model", "prompt")
                                        },
                                    )
                                )
                            except _AccountingBlockedError as intent_err:
                                _release_once()
                                logger.error(
                                    "Durable usage intent unavailable; "
                                    "refusing structured dispatch of %s/%s "
                                    "(%s)", provider_id, model,
                                    type(intent_err).__name__)
                                raise _DurableUsageIntentUnavailable(
                                    "durable usage intent unavailable"
                                ) from None
                            if single_attempt:
                                # If the probe never reaches the transport
                                # (cancellation, pre-dispatch error), close
                                # this admission at $0 exactly once. A real
                                # first request is settled by the dispatcher.
                                _single_attempt_settle_unused = (
                                    self._pre_dispatch_abandon_once(
                                        request_id=(
                                            _structured_settlement_request_id),
                                        attempt_id=_structured_attempt_id,
                                        provider_id=provider_id,
                                        model=model,
                                        agent_id=agent_id,
                                        chain_id=chain_id,
                                    )
                                )
                            _structured_cost_unknown = (
                                _image_cost_is_unknown(
                                    _structured_dispatch_messages,
                                    _structured_reservation_bound))
                            # Bind this call-scoped admission to the first
                            # wire request. Ordinary dispatches may admit an
                            # Instructor re-issue separately; a single_attempt
                            # probe REJECTS any later physical request.
                            _dispatcher.set_claim(
                                attempt_id=_structured_attempt_id,
                                bound=_structured_reservation_bound,
                                unknown=_structured_cost_unknown,
                                schema_text=_structured_schema_text,
                            )
                            # PLAN-ATTEMPT ATTRIBUTION, BEFORE THE
                            # BLOCKING CALL (verifier work order, round
                            # 19): the completion trace below emits only
                            # when the worker RETURNS — a cancelled or
                            # hung wait emits nothing and the two are
                            # indistinguishable from queueing. This line
                            # fixes the dispatch point: identity, prompt
                            # size, effective cap, and the wrapper's
                            # internal retry policy. [structured-trace]
                            # after it = worker completed; the absence
                            # of both = still running or cancelled.
                            _dispatch_prompt_chars = len(str(
                                _create_kwargs.get("prompt") or ""))
                            if not _dispatch_prompt_chars:
                                # Instructor converts the prompt into
                                # messages — size THEM.
                                _dispatch_prompt_chars = sum(
                                    len(str(m.get("content") or ""))
                                    for m in (
                                        _create_kwargs.get("messages")
                                        or []) if isinstance(m, dict))
                            logger.info(
                                "[structured-dispatch] %s/%s route=%s "
                                "attempt=%d prompt_chars=%d cap=%s "
                                "instructor_retries=%s wire_protocol=%s "
                                "thinking_switch=%s logprobs=%s",
                                provider_id, model,
                                route_trace_id or "-", _attempt_count,
                                _dispatch_prompt_chars,
                                _create_kwargs.get("max_tokens"),
                                _create_kwargs.get("max_retries", "default"),
                                "json" if _json_mode else "tools",
                                (_structured_thinking_key
                                 if _structured_thinking_extra else "none"),
                                bool(_create_kwargs.get("logprobs")))
                            try:
                                result = await _to_thread_safe(
                                    instructor_client.chat.completions.create,
                                    on_worker_done=_release_once,
                                    on_worker_pre_dispatch_expiry=(
                                        _single_attempt_settle_unused),
                                    **_create_kwargs
                                )
                            except asyncio.CancelledError:
                                # CANCELLATION IS ITS OWN EVENT (verifier
                                # step 3): the awaiting task died but the
                                # worker thread's synchronous request is
                                # NOT cancelled by this. Retain the
                                # single-flight reservation until the real
                                # worker future completes; the done callback
                                # releases it then. The lease is bounded by
                                # the provider request timeout plus margin,
                                # so a truly leaked worker still recovers.
                                _worker_lease = max(
                                    _MODEL_ATTEMPT_INFLIGHT_TTL_SECONDS,
                                    (
                                        _ollama_request_timeout()
                                        if provider_id == "ollama"
                                        else _llm_request_timeout()
                                    ) + 30.0,
                                )
                                self._retain_model_attempt(
                                    provider_id, model, _worker_lease,
                                    token=_claim_token, holder=_holder)
                                logger.warning(
                                    "[structured-cancelled] %s/%s "
                                    "route=%s attempt=%d waited=%.1fs "
                                    "reservation_released=false "
                                    "cleanup_on_worker_exit=true "
                                    "worker_may_still_run=true "
                                    "worker_lease_s=%.0f",
                                    provider_id, model,
                                    route_trace_id or "-", _attempt_count,
                                    time.time() - _attempt_t0, _worker_lease)
                                raise
                            except BaseException:
                                _release_once()
                                if (
                                    single_attempt
                                    and result is None
                                    and _single_attempt_settle_unused is not None
                                    and _dispatcher.physical_calls == 0
                                ):
                                    # The worker finished without entering the
                                    # transport. Close the admitted-but-unused
                                    # reservation so the probe cannot leave it
                                    # pending. (Cancellation is handled by the
                                    # worker-future callback instead, where the
                                    # real pre-dispatch state is authoritative.)
                                    _single_attempt_settle_unused()
                                raise
                            else:
                                _release_once()
                            # REQUEST-LEVEL TRACE (review fix plan 1): one
                            # line per dispatched structured call — model,
                            # effective cap, latency, and the finish reason
                            # when available. No prompt/response bodies.
                            _fr = _structured_finish_reason(result)
                            _content_present = not _structured_output_missing(result)
                            _tool_calls_present = _structured_tool_calls_present(result)
                            logger.info(
                                "[structured-trace] %s/%s cap=%s "
                                "dur=%.1fs finish=%s content_present=%s "
                                "tool_calls_present=%s result_type=%s "
                                "route=%s attempt=%d",
                                provider_id, model,
                                _create_kwargs.get("max_tokens"),
                                time.time() - _attempt_t0, _fr,
                                _content_present, _tool_calls_present,
                                type(result).__name__,
                                route_trace_id or "-", _attempt_count)
                            _record_structured_latency(
                                provider_id, model,
                                time.time() - _structured_start)
                            if _dispatcher.physical_calls:
                                # The transport wrapper already settled EACH
                                # physical request (including this one) under
                                # its own attempt id. Do not settle the final
                                # parsed response again.
                                (_attempt_input_tokens,
                                 _attempt_output_tokens,
                                 _attempt_cost) = _dispatcher.last_usage
                            else:
                                # Doubled instructor (tests) bypasses the
                                # transport wrapper: the call-scoped
                                # admission is the one physical attempt.
                                (_attempt_input_tokens,
                                 _attempt_output_tokens,
                                 _attempt_cost) = (
                                    self._record_provider_usage(
                                        provider_id,
                                        model,
                                        result,
                                        agent_id=agent_id,
                                        chain_id=chain_id,
                                        complexity=complexity,
                                        is_managed_service=is_managed,
                                        request_id=(
                                            _structured_settlement_request_id),
                                        attempt_id=_structured_attempt_id,
                                        durable_unknown=(
                                            _structured_cost_unknown),
                                        known_free=(
                                            _structured_reservation_bound
                                            == 0.0),
                                    )
                                )
                            if _structured_output_missing(result):
                                self._bench_model(provider_id, model)
                                self._trace_structured_route(
                                    route_trace_id, provider_id, model,
                                    "failure", "empty_output")
                                raise _EmptyCompletionError(
                                    f"empty output: {provider_id}/{model} returned no structured content")
                            self._clear_model_cooldown(provider_id, model)
                            break
                        except Exception as _attempt_err:
                            if single_attempt:
                                # No provider-recovery re-issue, no wrapper
                                # re-ask, no kwarg-stripping retry: the probe
                                # owns exactly one physical attempt.
                                raise
                            if isinstance(_attempt_err, _ModelAttemptInFlight):
                                raise
                            if isinstance(
                                    _attempt_err,
                                    _DurableUsageIntentUnavailable):
                                # Do not retry/re-dispatch: the durable
                                # liability intent is unavailable. Propagate
                                # out of the request-recovery loop so this
                                # candidate is not retried forever.
                                raise
                            _err_txt = str(_attempt_err).lower()
                            try:
                                from core.llm.model_route_registry import (
                                    classify_failure,
                                )

                                _failure_cause, _, _ = classify_failure(
                                    _attempt_err,
                                    empty_output=isinstance(
                                        _attempt_err, _EmptyCompletionError),
                                )
                                self._trace_structured_route(
                                    route_trace_id, provider_id, model,
                                    "failure", _failure_cause)
                            except Exception:
                                pass

                            # (1) Thinking-mode endpoints reject Mode.TOOLS'
                            # tool_choice="required". Retry once with the
                            # JSON-mode instructor client (no tools in the
                            # request) and memoize the pair.
                            if (
                                "tool_choice" in _err_txt
                                and "thinking" in _err_txt
                                and not _json_mode
                                and "toolchoice" not in _recovered
                            ):
                                _recovered.add("toolchoice")
                                _TOOLCHOICE_UNSUPPORTED.add(_logprobs_key)
                                _save_pair_memos()
                                logger.warning(
                                    f"{provider_id}/{model} rejects tool_choice "
                                    f"in thinking mode — retrying once in JSON "
                                    f"mode and memoizing the pair"
                                )
                                instructor_client = instructor.from_openai(
                                    _dispatch_client, mode=instructor.Mode.JSON)
                                _json_mode = True
                                continue

                            # (1a) A declared provider's documented thinking
                            # switch was rejected — a valid documented field
                            # may still be unknown to a particular endpoint
                            # implementation. Only an ACTUAL provider
                            # field-rejection (HTTP 400/422, possibly wrapped
                            # by Instructor) may establish a permanent
                            # field-support fact. A 5xx/429/401/403 is
                            # transient/auth/provider state, and a local
                            # validation/schema error never went to the
                            # provider with this field — neither may strip it,
                            # memoize it, or re-protocol the retry. Status is
                            # read structurally from the exception cause chain;
                            # prose in a model-generated schema dump is not
                            # evidence of an HTTP response. When this is a
                            # deterministic compatibility rejection, drop the
                            # switch once (memoize the pair) and, when forced
                            # tool_choice needed it, move to JSON mode so the
                            # retry is a DIFFERENT, supported payload rather
                            # than an identical repeat. The Go JSON declaration
                            # sends no switch, so this branch is unreachable
                            # for it by construction.
                            _switch_rejection_status = self._exception_status(
                                _attempt_err)
                            if (
                                _switch_rejection_status in (400, 422)
                                and _structured_thinking_extra is not None
                                and _structured_thinking_key
                                and _structured_thinking_key in _err_txt
                                and any(marker in _err_txt for marker in (
                                    "not supported", "unsupported", "unknown",
                                    "unrecognized", "not allowed",
                                    "extra inputs", "unexpected"))
                                and "thinking_switch" not in _recovered
                            ):
                                _recovered.add("thinking_switch")
                                _THINKING_SWITCH_UNSUPPORTED.add(
                                    _logprobs_key)
                                _save_pair_memos()
                                _create_kwargs.pop("extra_body", None)
                                if not _json_mode:
                                    instructor_client = instructor.from_openai(
                                        _dispatch_client,
                                        mode=instructor.Mode.JSON)
                                    _json_mode = True
                                logger.warning(
                                    f"{provider_id}/{model} rejects the "
                                    f"thinking disable switch "
                                    f"({_structured_thinking_key}) — "
                                    f"retrying once without it in JSON mode "
                                    f"and memoizing the pair")
                                continue

                            # (1b) MODEL-PROTOCOL-UNSUPPORTED endpoints
                            # (2026-10-08 case-4 trial, opencode-go/
                            # claude-haiku-5-5): the gateway serves the
                            # model but the model rejects the STRUCTURED
                            # protocol itself. First occurrence in TOOLS
                            # mode retries once in JSON mode; a pair that
                            # rejects JSON mode too is memoized into
                            # _STRUCTURED_PROTOCOL_UNSUPPORTED and the
                            # cascade fails over — later structured calls
                            # skip the pair before dispatch.
                            if (
                                "modelprotocouunsupported"
                                in _err_txt.replace(" ", "")
                                or "does not support this protocol"
                                in _err_txt
                            ):
                                if not _json_mode and "protocol_json" \
                                        not in _recovered:
                                    _recovered.add("protocol_json")
                                    _TOOLCHOICE_UNSUPPORTED.add(
                                        _logprobs_key)
                                    _save_pair_memos()
                                    logger.warning(
                                        f"{provider_id}/{model} rejects the "
                                        f"structured tool protocol — "
                                        f"retrying once in JSON mode")
                                    instructor_client = (
                                        instructor.from_openai(
                                            _dispatch_client,
                                            mode=instructor.Mode.JSON))
                                    _json_mode = True
                                    continue
                                # Operation-keyed, not provider-keyed
                                # (owner assignment 2): this disables
                                # (route, structured) only. The model may
                                # still carry text and the provider's other
                                # models stay usable — a mixed failure must
                                # never be reported as "the provider is
                                # down" or prompt a funding request.
                                self._record_protocol_incompatible(
                                    provider_id, model, "structured",
                                    detail=_err_txt[:160])
                                _save_pair_memos()
                                logger.warning(
                                    f"{provider_id}/{model} rejects BOTH "
                                    f"structured protocols (TOOLS and "
                                    f"JSON) — memoized for operation="
                                    f"structured; text and other routes "
                                    f"stay available")
                                raise

                            # (1c) TEMPERATURE-LOCKED endpoints (OpenCode Go,
                            # 2026-09-21): "invalid temperature: only 1 is
                            # allowed for this model" against the
                            # structured calls' temperature=0.2. Retry once with
                            # temperature=1 and memoize the pair so later
                            # calls send 1 from the start.
                            if (
                                "invalid temperature" in _err_txt
                                and "_temp_locked" not in _recovered
                            ):
                                _locked_value = _parse_locked_temperature(
                                    str(_attempt_err))
                                _recovered.add("_temp_locked")
                                _MODEL_TEMPERATURE[_logprobs_key] = (
                                    _locked_value)
                                _save_pair_memos()
                                _create_kwargs["temperature"] = _locked_value
                                logger.warning(
                                    f"{provider_id}/{model} locks temperature "
                                    f"to {_locked_value} — retrying and "
                                    f"memoizing the pair"
                                )
                                continue

                            # (2) Reasoning-mandatory endpoints reject the
                            # disable switch. Evidence must line up end to end:
                            #   * the OUTBOUND extra_body must carry the exact
                            #     disable setting we sent (the legacy
                            #     OpenRouter ``reasoning`` object with
                            #     enabled=False, or the declared route's
                            #     switch). Any unrelated extra_body field is
                            #     not a reasoning setting;
                            #   * the provider must have returned a structured
                            #     400/422 (or the narrowly anchored legacy
                            #     OpenRouter error envelope below);
                            #   * the error text must explicitly say reasoning
                            #     cannot be disabled, OR (for the legacy
                            #     object) be the provider's whole
                            #     unsupported-field sentence naming
                            #     ``reasoning`` — never a bare "reasoning"
                            #     substring.
                            # Instructor embeds schema text and the model's
                            # failed output in its wrapper error, so a local
                            # validation failure (including Ollama/Llama
                            # invalid structured output) has no provider 400
                            # and must fail over unchanged: no same-route
                            # retry, no permanent memo. A 5xx/429/401/403 is
                            # likewise provider state, not a field-support
                            # fact.
                            _sent_reasoning_disable = False
                            _legacy_reasoning_disable = False
                            _extra_body_sent = _create_kwargs.get("extra_body")
                            if isinstance(_extra_body_sent, dict):
                                _legacy_disable = _extra_body_sent.get(
                                    "reasoning")
                                _legacy_reasoning_disable = bool(
                                    isinstance(_legacy_disable, dict)
                                    and _legacy_disable.get("enabled") is False)
                                if (_structured_thinking_extra is not None
                                        and _structured_thinking_key):
                                    _sent_reasoning_disable = bool(
                                        _structured_thinking_key
                                        in _extra_body_sent
                                        and _extra_body_sent.get(
                                            _structured_thinking_key)
                                        == _structured_thinking_extra.get(
                                            _structured_thinking_key))
                                else:
                                    _sent_reasoning_disable = (
                                        _legacy_reasoning_disable)
                            _reasoning_rejection_status = (
                                _switch_rejection_status)
                            if (
                                _reasoning_rejection_status is None
                                and _structured_thinking_extra is None
                                and _legacy_reasoning_disable
                            ):
                                _reasoning_rejection_status = (
                                    self._legacy_reasoning_mandatory_status(
                                        str(_attempt_err)))
                            if (
                                _sent_reasoning_disable
                                and _reasoning_rejection_status in (400, 422)
                                and self._reasoning_disable_rejection_evidence(
                                    _attempt_err, str(_attempt_err),
                                    allow_unsupported_field=(
                                        _structured_thinking_extra is None))
                                and "reasoning" not in _recovered
                            ):
                                _recovered.add("reasoning")
                                _REASONING_MANDATORY.add(_logprobs_key)
                                _save_pair_memos()
                                # Drop ONLY the disable setting we sent;
                                # preserve any unrelated extra_body field.
                                _remaining_extra = dict(_extra_body_sent or {})
                                if (_structured_thinking_extra is not None
                                        and _structured_thinking_key):
                                    _remaining_extra.pop(
                                        _structured_thinking_key, None)
                                else:
                                    _remaining_extra.pop("reasoning", None)
                                if _remaining_extra:
                                    _create_kwargs["extra_body"] = (
                                        _remaining_extra)
                                else:
                                    _create_kwargs.pop("extra_body", None)
                                logger.warning(
                                    f"{provider_id}/{model} requires reasoning "
                                    f"and rejects the disable switch — retrying "
                                    f"once without it and memoizing the pair"
                                )
                                continue

                            # (3) Soft-SC logprobs unsupported. Deliberately
                            # narrow: ONLY an error that actually names the
                            # logprob kwarg family AND says unsupported /
                            # not-supported triggers this (deepseek:
                            # "logprobs are not supported"; OpenCode Go:
                            # '"logprobs" is not supported by this endpoint'
                            # — 2026-09-21; OpenCode Go DFLASH: "does not
                            # support return_logprob yet" — 2026-10-01,
                            # the singular form missed the old substring
                            # match so EVERY structured call on DFLASH
                            # failed instead of retrying once without
                            # logprobs). A broader match would swallow
                            # genuine schema/validation failures by
                            # retrying them once without logprobs.
                            if (
                                _soft_sc_on
                                and "logprobs" in _create_kwargs
                                and "logprob" in _err_txt
                                and ("not supported" in _err_txt
                                     or "are not supported" in _err_txt
                                     or "does not support" in _err_txt)
                                and "logprobs" not in _recovered
                            ):
                                _recovered.add("logprobs")
                                _create_kwargs.pop("logprobs", None)
                                _LOGPROBS_UNSUPPORTED.add(_logprobs_key)
                                _save_pair_memos()
                                logger.warning(
                                    f"soft-SC logprobs request failed for "
                                    f"{provider_id}/{model} ({_attempt_err}); "
                                    f"retrying once without logprobs"
                                )
                                continue

                            raise
                    self._capture_echoed_model(result)  # reads _raw_response.model
                    # This route produced the accepted structured response.
                    # Failed/skipped attempts above never claim service.
                    set_served_route(provider_id, model)
                    # PROVENANCE (2026-10-28): structured successes must set
                    # the same last-used pair as text completions. Review
                    # finalization reads this to report the route that actually
                    # served the payload, never the startup/requested value.
                    self._last_used_provider = provider_id
                    self._last_used_model = model
                    _structured_latency_ms = (time.time() - _structured_start) * 1000.0
                    if _soft_sc_on:
                        # Best-effort — no stamp ⇒ voter weight 1.0.
                        try:
                            self._stamp_sample_logprob(result)
                        except Exception:
                            pass
                    _structured_finish = _structured_finish_reason(result) or "stop"

                    # --- Record Usage (Phase 6.6) ---
                    _structured_cost = None  # surfaced to the feedback call below
                    usage = None
                    try:
                        # Instructor attaches usage to the response object metadata.
                        # Never index into raw_response when it lacks `.usage`
                        # (providers/mocks may omit it) — an AttributeError here
                        # used to leave `usage` unbound and kill the whole
                        # structured attempt with a confusing NameError.
                        usage = _response_usage(result)

                        if usage:
                            input_tokens = _usage_value(
                                usage, "prompt_tokens", "input_tokens")
                            output_tokens = _usage_value(
                                usage, "completion_tokens", "output_tokens")
                            self._track_rate_usage(provider_id, input_tokens, output_tokens,
                                                   model_id=model)

                            fetcher = get_pricing_fetcher()
                            cost = fetcher.estimate_cost(model, input_tokens, output_tokens)
                            if cost is None:
                                cost = get_llm_cost(model, input_tokens, output_tokens)
                            _structured_cost = cost

                            # Record even when the cost resolves to 0/None
                            # (unpriced model) — the budget guard enforces
                            # from recorded usage, so skipping would be
                            # unattributed spend.
                            llm_usage_tracker.record(
                                workspace_id=self.workspace_id,
                                provider=provider_id,
                                model=model,
                                input_tokens=input_tokens,
                                output_tokens=output_tokens,
                                cost_usd=cost or 0.0,
                                agent_id=agent_id,
                                chain_id=chain_id, # Phase 11
                                complexity=complexity.value,
                                is_managed_service=is_managed
                            )
                    except Exception as cost_err:
                        logger.warning(f"Could not attribute structured LLM cost: {cost_err}")

                    # Per-call provider usage tracking (always recorded on
                    # structured success, even when usage is unavailable).
                    self._track_llm_call(
                        provider=provider_id, model=model, success=True,
                        latency_ms=_structured_latency_ms,
                        input_tokens=_usage_value(
                            usage, "prompt_tokens", "input_tokens"),
                        output_tokens=_usage_value(
                            usage, "completion_tokens", "output_tokens"),
                        fallback=provider_id != primary_provider,
                        fallback_provider=primary_provider if provider_id != primary_provider else None,
                    )

                    # Learning-router outcome observation (structured success).
                    # Pass the REAL finish_reason/latency/cost so predictors can
                    # learn "model X truncates structured output" / "model Y is
                    # slow" — previously these were hardcoded (stop/0.0/None),
                    # making structured-output feedback useless for learning.
                    # The single_attempt onboarding probe is excluded from
                    # LEARNING only: its typed answer (and any served-model
                    # echo) is not final until the starter endpoint evaluates
                    # it, so it must not train workload routing beforehand.
                    # The independent physical observations above still apply.
                    if single_attempt:
                        self._record_operational_outcome(
                            model=model, provider_id=provider_id,
                            content=str(result),
                            finish_reason=_structured_finish,
                            success=True, cost=_structured_cost,
                            latency_ms=_structured_latency_ms,
                            schema_error=False,
                        )
                    else:
                        await self._record_outcome_feedback(
                            model=model, provider_id=provider_id,
                            task_type=task_type,
                            content=str(result),
                            finish_reason=_structured_finish,
                            success=True, cost=_structured_cost,
                            latency_ms=_structured_latency_ms,
                            schema_error=False,
                            routing_result_id=structured_decision_id,
                            capability_profile=_capability,
                        )
                    _AUTH_FAILED.discard(f"{provider_id}/{model}")
                    _save_pair_memos()
                    # A success is also an auth fact: it clears the persisted
                    # auth_ok=False a dead-workspace period may have recorded,
                    # so the next restart does not seed a stale cooldown.
                    try:
                        from core.llm.model_route_registry import (
                            get_provider_model_catalog,
                        )

                        get_provider_model_catalog().record_auth_probe(
                            provider_id, True, "structured call succeeded")
                    except Exception:  # noqa: BLE001
                        pass
                    return result
                except Exception as attempt_err:
                    if single_attempt:
                        # The probe stops at its FIRST failure. No cascade,
                        # sweep, auth/quota recovery, provider fallback, or
                        # re-dispatch is permitted. Close an admission that
                        # never reached the transport (the dispatcher already
                        # settled a real first request).
                        _wire_accepted = bool(
                            _single_attempt_dispatcher is not None
                            and _single_attempt_dispatcher.responses_received > 0
                        )
                        _malformed_structured = bool(
                            _wire_accepted
                            and (
                                _structured_validation_failure(attempt_err)
                                or _structured_single_attempt_exhausted(
                                    attempt_err)
                            )
                        )
                        try:
                            if (
                                _single_attempt_dispatcher is not None
                                and _single_attempt_dispatcher.physical_calls == 0
                                and _single_attempt_settle_unused is not None
                            ):
                                _single_attempt_settle_unused()
                        except Exception:  # noqa: BLE001 — cleanup best effort
                            logger.exception(
                                "single_attempt pre-dispatch settlement failed")
                        if _malformed_structured:
                            # A successful wire response did not match the
                            # requested structured fields. Publish only a safe
                            # diagnosis: the provider's raw content (embedded
                            # by Instructor) is never copied into attribution.
                            try:
                                set_routing_error(
                                    "malformed_structured_output",
                                    "the provider returned a successful "
                                    "response that was not valid structured "
                                    "output for the requested fields")
                            except Exception:  # noqa: BLE001 — best effort
                                pass
                            self._trace_structured_route(
                                route_trace_id, provider_id, model,
                                "failure", "malformed_structured_output")
                        logger.warning(
                            "single_attempt structured probe failed for "
                            "%s/%s (%s)%s", provider_id, model,
                            type(attempt_err).__name__,
                            " — malformed structured output on a successful "
                            "wire response" if _malformed_structured else "")
                        return None
                    if isinstance(attempt_err, _ModelAttemptInFlight):
                        self._trace_structured_route(
                            route_trace_id, provider_id, model, "skip",
                            "model_inflight")
                        self._note_cascade_exclusion(
                            _cascade_exclusions, provider_id, model,
                            "model_inflight")
                        _structured_skipped += 1
                        continue
                    if isinstance(attempt_err, _DurableUsageIntentUnavailable):
                        # Accounting refusal is not a provider failure and
                        # must stop the request: no cascade hop may re-dispatch
                        # without a durable bound.
                        raise
                    _retry_refusal = _accounting_blocked_cause(attempt_err)
                    if _retry_refusal is not None:
                        logger.error(
                            "Structured dispatch of %s/%s refused before a "
                            "physical retry (%s) — stopping the cascade",
                            provider_id, model, type(_retry_refusal).__name__)
                        raise _DurableUsageIntentUnavailable(
                            "durable usage intent unavailable") from None
                    logger.warning(f"Structured attempt failed for {provider_id}/{model}: {attempt_err}")
                    last_error = attempt_err

                    err_str = str(attempt_err)
                    _skip_route = False
                    # Only unsupported-model HTTP rejections skip this route.
                    if not isinstance(
                        attempt_err, (_PydanticValidationError, json.JSONDecodeError)
                    ):
                        try:
                            from core.llm.model_route_registry import (
                                FailureCause,
                                _MODEL_RE,
                                classify_failure,
                            )

                            _route_cause, _route_detail, _route_status = classify_failure(
                                attempt_err
                            )
                            _skip_route = (
                                _route_cause == FailureCause.UNSUPPORTED_MODEL
                                and _route_status in {400, 401, 403, 404, 422}
                                and _MODEL_RE.search(_route_detail) is not None
                            )
                        except Exception:  # noqa: BLE001 — classification must not break fallback
                            _skip_route = False
                    if _skip_route:
                        self._bench_model(provider_id, model)
                        continue
                    # AUTH-FAILURE MEMO: a 401 for this (provider, model)
                    # means the credential is rejected for the PROVIDER —
                    # every other model on it would fail identically. Two
                    # layers, matching _record_attempt_failure's design:
                    # the pair memo keeps RANKING from re-picking the pair,
                    # and the process-wide provider bench stops every other
                    # handler and cascade from paying the same doomed round
                    # trip (the pair-only memo is why five opencode-go
                    # models each re-paid a 401 per call window before the
                    # provider was effectively out — live 2026-09-17). Both
                    # clear on success / credential change / cooldown
                    # expiry: a pause, never a decommission.
                    #
                    # Credential status comes from STRUCTURED information
                    # first (the exception chain's status_code / response
                    # status via model_route_registry._status_of); the text
                    # fallback only matches status-BEARING wording
                    # ("error code: 401"), never a bare number — a
                    # standalone "401" inside arbitrary completion text is
                    # not an HTTP authentication failure (acceptance rig
                    # 2026-09-28: echoed completion reprs benched a healthy
                    # provider for 600s on this scan).
                    try:
                        from core.llm.model_route_registry import (
                            _status_of as _exc_status_of,
                        )

                        _auth_status = _exc_status_of(attempt_err)
                    except Exception:  # noqa: BLE001 — memo must not raise
                        _auth_status = None
                    if (_auth_status in (401, 403)
                            or "autherror" in err_str.lower()
                            or "invalid api key" in err_str.lower()):
                        _pair = f"{provider_id}/{model}"
                        if _pair not in _AUTH_FAILED:
                            _AUTH_FAILED.add(_pair)
                            _save_pair_memos()
                            logger.warning(
                                f"AUTH-FAILED memo: {_pair} benched after "
                                "401 AuthError — credential rejected; "
                                "ranking will skip this pair until a "
                                "successful call clears it")
                        try:
                            self._bench_provider(
                                provider_id,
                                cause="invalid_credential",
                                detail=err_str[:200])
                        except Exception as bench_err:  # noqa: BLE001
                            logger.debug(
                                f"provider bench after auth failure skipped: "
                                f"{bench_err}")
                        # Persist the auth fact so a restart does not re-pay
                        # the same dead workspace's round trip (cleared by
                        # the next successful call to this provider).
                        try:
                            from core.llm.model_route_registry import (
                                get_provider_model_catalog,
                            )

                            get_provider_model_catalog().record_auth_probe(
                                provider_id, False, err_str[:200])
                        except Exception:  # noqa: BLE001
                            pass
                    # Record failed structured call for health monitoring.
                    # The structured cascade never fed the health monitor, so
                    # connection-dead providers stayed optimistically healthy,
                    # kept ranking, and re-paid the connect-timeout cascade on
                    # every call (observed 2026-08-31 on chat turns).
                    _is_conn_fail = (
                        "connection error" in err_str.lower()
                        or "refused" in err_str.lower()
                        or "unreachable" in err_str.lower()
                    )
                    try:
                        self.health_monitor.record_call(
                            provider_id, success=False, latency_ms=0.0,
                            connection_failure=_is_conn_fail,
                        )
                    except Exception:
                        pass  # Don't let health monitoring errors affect primary flow
                    # CREDIT-LIMITED AFFORDABILITY RECOVERY (2026-09-22):
                    # a PARTIALLY funded account 402s with its own remedy —
                    # "You requested up to 6000 tokens, but can only afford
                    # N... lower max_tokens to fit your remaining balance".
                    # When N is enough for a structured answer (>=1200),
                    # retry ONCE at N minus a small margin: the ceiling is a
                    # cap, not a target, so a smaller request is the same
                    # call the endpoint says it can serve. Below that floor
                    # the account genuinely cannot fund the call → provider
                    # failure as before. Mirrors the temperature-lock
                    # pattern: parse the endpoint's own remedy, recover once.
                    _afford = _parse_affordable_tokens(err_str)
                    if _afford is not None and _afford >= 1200 \
                            and "_credit_retry" not in _recovered:
                        _recovered.add("_credit_retry")
                        _create_kwargs["max_tokens"] = max(512, _afford - 200)
                        logger.warning(
                            f"{provider_id}/{model} credit-limited to "
                            f"{_afford} tokens — retrying once with "
                            f"max_tokens={_create_kwargs['max_tokens']}"
                        )
                        continue
                    # BENCH the provider (user directive 2026-09-22): an
                    # account-level balance failure rejects every model on
                    # the provider identically — without the bench, each
                    # later structured call re-pays a 402 round trip on the
                    # same dead rung while healthy providers (opencode-go)
                    # sit idle.
                    #
                    # Schema validation failures are NOT account failures.
                    # Instructor embeds the failed generation (including
                    # model-written subject text) in its error string, so a
                    # subject containing "quota" must never bench a healthy
                    # provider for 30 minutes.
                    _is_schema_attempt = bool(
                        isinstance(attempt_err, _PydanticValidationError)
                        or isinstance(attempt_err, json.JSONDecodeError)
                        or "validation error" in err_str.lower())
                    # QUOTA (2026-09-20): a credits-exhausted account
                    # (openrouter 402 "can only afford N tokens") fails
                    # IDENTICALLY for every model on the provider —
                    # without this each cascade paid one 402 round
                    # trip per openrouter model on every call while
                    # the balance was zero. The helper requires a
                    # structured status/code; a dump is not evidence.
                    _quota_failure = False
                    if not _is_schema_attempt:
                        _quota_failure = self._bench_provider_on_quota_error(
                            provider_id, err_str, exc=attempt_err)
                    if (not _is_schema_attempt
                            and ("401" in err_str or "auth" in err_str.lower() or "invalid" in err_str.lower() or "connection error" in err_str.lower() or "refused" in err_str.lower() or "1000" in err_str
                            or _quota_failure)):
                        failed_providers.add(provider_id)
                        continue
                    # Phase 2 cascade classification. Instructor wraps the
                    # underlying model output validation in pydantic; JSON
                    # decode failures come back as json.JSONDecodeError. Both
                    # are *schema* failures that a bigger model might fix.
                    # Everything else (network, rate limit, auth, context
                    # window) is transient and MUST NOT escalate.
                    _empty_output = isinstance(attempt_err, _EmptyCompletionError)
                    is_schema_err = (
                        not _empty_output
                        and (
                            (
                                _PydanticValidationError
                                and isinstance(attempt_err, _PydanticValidationError)
                            )
                            or isinstance(attempt_err, json.JSONDecodeError)
                            or "validation" in str(attempt_err).lower()
                        )
                    )
                    last_was_schema_error = is_schema_err
                    # Per-call provider usage tracking (structured failure).
                    # Schema failures count as failed calls (matching the
                    # learning-router convention); everything else is a
                    # provider failure with the error surfaced.
                    self._track_llm_call(
                        provider=provider_id, model=model, success=False,
                        latency_ms=0.0,
                        input_tokens=_attempt_input_tokens,
                        output_tokens=_attempt_output_tokens,
                        fallback=provider_id != primary_provider,
                        fallback_provider=primary_provider if provider_id != primary_provider else None,
                        error=(
                            f"empty_output: {attempt_err}"
                            if _empty_output
                            else str(attempt_err)
                        )[:500],
                    )
                    # Learning-router outcome observation (structured failure).
                    # schema_error=True tells assess_response_quality this was a
                    # validation failure (not a transient provider error), so the
                    # predictor learns model X fails structured output for this task.
                    await self._record_outcome_feedback(
                        model=model, provider_id=provider_id, task_type=task_type,
                        content="" if _empty_output else None,
                        finish_reason="empty_output" if _empty_output else None,
                        success=False,
                        cost=_attempt_cost if _empty_output else None,
                        latency_ms=0.0,
                        schema_error=is_schema_err,
                        exception=attempt_err if not is_schema_err else None,
                        routing_result_id=structured_decision_id,
                        capability_profile=_capability,
                    )
                    # Fall through to the cascade check below (no continue).

                # ========================================================
                # Phase 2 hallucination mitigation: cascade escalation.
                # ========================================================
                # Fires only when:
                #   1. Caller opted in via ``cascade=True``.
                #   2. The just-failed attempt was a schema-validation
                #      error (transient errors don't benefit from a bigger
                #      model).
                #   3. We haven't already attempted an escalation (single
                #      retry per call).
                #   4. The just-failed model is not already frontier.
                #   5. The same provider has a known flagship to escalate
                #      to.
                #
                # ``insert`` at ``cascade_idx`` puts the frontier next in
                # the iteration order — it is tried BEFORE falling through
                # to other providers in the ranking. The provider-family
                # invariant is structural: the frontier is the flagship of
                # the CURRENT failing provider, so BYOK credentials, cost
                # tracking, and rate limits stay constant across the retry.
                if (
                    cascade
                    and not single_attempt
                    and last_was_schema_error
                    and not cascade_attempted
                    and not is_frontier_model(model)
                    and not _strict_pin
                ):
                    frontier = get_frontier_model_for_provider(provider_id)
                    if frontier and frontier != model:
                        logger.info(
                            f"CASCADE ROUTING: escalating from {model} to {frontier} "
                            f"for provider {provider_id} workspace {self.workspace_id}"
                        )
                        cascade_attempted = True
                        cascade_options.insert(cascade_idx, (provider_id, frontier))

            logger.warning(
                "[structured-pool] depth=%s candidates=%s attempted=%s "
                "credit_failed=%s",
                _sweep_depth,
                [(p, m) for p, m in cascade_options[:6]],
                _attempted_any,
                [])
            _strict_capability_pin = bool(
                provider_model is not None
                and (_strict_pin or _capability is not None))
            if not single_attempt and not _strict_capability_pin and (
                    not _sweep_depth or (
                        last_error is None and not _attempted_any
                        and not cascade_options)):
                # LAST-RESORT SWEEP (2026-09-21): the cost-priority planning
                # ladder is capped and learned-order-sensitive — with two
                # providers dead it could end on a 402 without ever reaching
                # the healthy paid rung (live: deepseek served every
                # evidence leg while the planner died on openrouter 402s).
                # ONE recursive attempt ranked by VALUE instead of cost:
                # benched providers are demoted by the gate above, so the
                # healthy provider leads. Depth-guarded — the sweep itself
                # never sweeps.
                logger.warning(
                    "structured cascade exhausted on cost-priority rungs — "
                    "one value-ranked sweep over untried healthy providers")
                # CORRELATED EXCLUSION TRACE + ONE-SHOT STALE-DISCOVERY
                # REFRESH (2026-09-23): emit the tied-together record of
                # every refused candidate (reason + evidence AGE, pool
                # composition, cooldowns, interactive flag), and refresh
                # discovery — once, inline — for providers whose CATALOGUE
                # is stale/unknown. The sweep below re-ranks against the
                # refreshed catalogues, so a route wrongly excluded by stale
                # discovery gets its first-attempt dispatch here without any
                # cooldown/auth/rate restriction being bypassed.
                await self._route_exclusion_trace_and_refresh(
                    route_trace_id, options, _cascade_exclusions,
                    dispatched=_attempted_any)
                # CATALOG-DRIVEN SWEEP CANDIDATES (2026-10-04, the
                # planner-pool starvation): re-ranking cannot add a
                # gateway the enumeration missed. Walk the untried,
                # non-cooldown providers' SERVED catalogs directly (same
                # walk as the completion ladder's sweep) and inject them.
                try:
                    from core.llm.model_route_registry import (
                        get_provider_model_catalog,
                    )

                    # Exact-pair dedup, not provider-level: a provider already
                    # present in the ranked pool (or already attempted for one
                    # model) must still contribute a DIFFERENT untried model.
                    _ranked_pairs = {
                        _route_pair(p, m) for p, m in options}
                    _sweep_candidates: List[Tuple[str, str]] = []
                    for _sp in self.clients.keys():
                        if self._provider_cooldown_active(_sp):
                            continue
                        _cat = get_provider_model_catalog()
                        _served = sorted(_cat.served(_sp) or [])
                        if not _served:
                            _served = self._provider_models_cached(_sp)
                        for _sm in _served[:2]:
                            _candidate = _route_pair(_sp, _sm)
                            if (_candidate in _ranked_pairs
                                    or _candidate in _attempted_pairs):
                                continue
                            if self._ranked_model_is_known_unserved(_sp, _sm):
                                continue
                            _sweep_candidates.append((_sp, _sm))
                    _sweep_candidates = _sweep_candidates[:4]
                except Exception as _sc_err:  # noqa: BLE001 — best-effort
                    logger.debug(f"sweep candidates skipped: {_sc_err}")
                    _sweep_candidates = []
                try:
                    _swept = await self.generate_structured_response(
                        prompt=prompt,
                        system_instruction=system_instruction,
                        response_model=response_model,
                        temperature=temperature,
                        task_type=task_type,
                        agent_id=agent_id,
                        chain_id=chain_id,
                        image_payload=image_payload,
                        cascade=cascade,
                        exclude_provider_model=exclude_provider_model,
                        allow_moa=False,
                        disable_reasoning=disable_reasoning,
                        max_tokens=max_tokens,
                        stage_decision_id=stage_decision_id,
                        output_mode=output_mode,
                        messages=messages,
                        claim_wait_seconds=claim_wait_seconds,
                        capability_profile=capability_profile,
                        capability_preference=capability_preference,
                        force_value_ranking=True,
                        relax_tier=True,
                        _sweep_depth=_sweep_depth + 1,
                        _precompress_attempted=_precompress_attempted,
                        route_trace_id=route_trace_id,
                        _force_candidates=(
                            _sweep_candidates or None),
                        _attempted_pairs=_attempted_pairs,
                    )
                    if _swept is not None:
                        return _swept
                except Exception as sweep_err:  # noqa: BLE001
                    logger.warning(f"value-ranked sweep failed: {sweep_err}")

            # DISTINCT FAILURE OUTCOMES (review 2026-09-23): "Last error:
            # None" previously meant EITHER no attempt reached a provider
            # (all candidates skipped) OR all attempts returned None. These
            # demand opposite responses — record which happened.
            self._trace_structured_summary(
                route_trace_id,
                examined=len(cascade_options),
                dispatched=_attempted_any,
                skipped=_structured_skipped,
                last_error=last_error,
            )
            if last_error is None and not _attempted_any:
                logger.error(
                    "All structured candidates SKIPPED before dispatch "
                    f"(gate/budget/rate exclusions; {cascade_idx} of "
                    f"{len(cascade_options)} examined) — no request was made")
                if _strict_pin:
                    set_routing_error(
                        "pin_failed",
                        "the qualification pin was not dispatchable after "
                        "all eligibility gates")
            else:
                logger.error(
                    f"All structured providers failed after "
                    f"{_attempt_count} attempt(s). Last error: "
                    f"{last_error}")
            return None
            
        except Exception as e:
            logger.error(f"Structured generation failed: {e}")
            return None


    def _moa_eligible(self, complexity: QueryComplexity, task_type: Optional[str]) -> bool:
        """MoA is worth its N-1 extra LLM calls only on genuinely hard tasks."""
        if complexity in (QueryComplexity.COMPLEX, QueryComplexity.ADVANCED):
            return True
        if task_type and task_type.lower() in {"code", "analysis", "reasoning"}:
            return True
        return False

    @staticmethod
    def _render_sample(sample: Any) -> str:
        """Serialize a structured sample for the aggregator prompt."""
        try:
            if hasattr(sample, "model_dump"):
                return json.dumps(sample.model_dump(), default=str)
            if hasattr(sample, "dict"):
                return json.dumps(sample.dict(), default=str)
        except Exception:
            pass
        return str(sample)

    @staticmethod
    def _build_moa_aggregator_prompt(
        prompt: str, samples: List[Any], agreement: Optional[float] = None
    ) -> str:
        """Concatenate the original request + N candidate answers so the
        aggregator can reconcile them into a single best structured answer.

        ``agreement`` (P4a confidence-modulated update): the consensus ratio
        across the sample pool modulates the aggregation instruction — high
        agreement → harmonize without inventing; low agreement → resolve the
        contradictions explicitly. None (or default) → legacy instruction.
        """
        parts = [
            "[MIXTURE-OF-AGENTS]: synthesize the single best final answer from "
            "the candidate answers below. Produce exactly one answer of the "
            "requested form.\n\n[USER REQUEST]:\n" + prompt,
        ]
        if agreement is not None:
            if agreement >= 0.75:
                parts.insert(
                    1,
                    "[CONSENSUS]: the candidates agree strongly ("
                    f"{agreement:.0%}). Harmonize them into one coherent "
                    "answer WITHOUT introducing new claims or details.",
                )
            elif agreement < 0.5:
                parts.insert(
                    1,
                    "[CONSENSUS]: the candidates disagree substantially ("
                    f"{agreement:.0%}). Identify and resolve the contradictions "
                    "explicitly; say which evidence you weighted and why.",
                )
            else:
                parts.insert(
                    1,
                    f"[CONSENSUS]: candidates partially agree ({agreement:.0%}). "
                    "Reconcile differences; prefer the majority view where "
                    "evidence is ambiguous.",
                )
        for i, sample in enumerate(samples, start=1):
            parts.append(f"\n[CANDIDATE ANSWER {i}]:\n{BYOKHandler._render_sample(sample)}")
        return "\n".join(parts)

    async def generate_structured_moa(
        self,
        prompt: str,
        system_instruction: str,
        response_model: Any,
        temperature: float,
        task_type: Optional[str],
        agent_id: Optional[str],
        chain_id: Optional[str],
        options: List[tuple],
        tenant_plan: str,
        is_managed: bool,
        complexity: QueryComplexity,
        cascade: bool,
    ) -> Any:
        """Mixture-of-Agents for hard structured tasks (R72 Workstream F).

        Draws ``min(ATOM_MOA_SAMPLES, len(options))`` independent samples,
        one per top-ranked ``(provider, model)`` pair, then ONE aggregator
        call on the best-ranked provider to synthesize the final answer.

        Each sample runs the FULL normal path (cascade, cost tracking, outcome
        feedback) via ``generate_structured_response`` with a pinned
        ``provider_model`` and ``allow_moa=False`` (no recursion). The
        aggregator is a final pinned call that sees all candidate answers.
        Aggregator failure degrades to the best-ranked valid sample.

        Returns ``None`` only when every sample AND the aggregator failed.
        """
        from core.hallucination_config import get_moa_samples, is_moa_diversity_enabled
        from core.llm.self_consistency_voter import SelfConsistencyVoter

        n = min(get_moa_samples(), len(options))
        sample_specs = options[:n]  # best-ranked first

        # P4a (W3): diversity-aware init — per-sample perspective overlays
        # (arXiv 2601.19921), disabled by default (kill-switch parity).
        overlays = SelfConsistencyVoter.diversity_overlays(
            n, enabled=is_moa_diversity_enabled()
        )

        async def _sample(pair, idx: int) -> Any:
            provider_id, model = pair
            overlay = overlays[idx] if idx < len(overlays) else ""
            sample_sys = f"{system_instruction}\n\n{overlay}" if overlay else system_instruction
            try:
                return await self.generate_structured_response(
                    prompt=prompt,
                    system_instruction=sample_sys,
                    response_model=response_model,
                    temperature=temperature,
                    task_type=task_type,
                    agent_id=agent_id,
                    chain_id=chain_id,
                    image_payload=None,
                    cascade=cascade,
                    provider_model=pair,
                    allow_moa=False,
                )
            except Exception as e:
                logger.warning(f"MoA sample failed for {provider_id}/{model}: {e}")
                return None

        samples = await asyncio.gather(*[_sample(p, i) for i, p in enumerate(sample_specs)])
        valid = [s for s in samples if s is not None]
        if not valid:
            return None
        if len(valid) == 1:
            return valid[0]

        # P4a (W3): confidence-modulated update — the consensus ratio across
        # the sample pool modulates the aggregation instruction (high
        # agreement → harmonize, low → resolve contradictions explicitly).
        agreement: Optional[float] = None
        try:
            hashes = [SelfConsistencyVoter._hash_sample(s) for s in valid]
            agreement = max(hashes.count(h) for h in hashes) / len(valid)
            logger.info(
                f"MoA sample consensus: agreement={agreement:.2f} "
                f"({len(valid)} valid samples)"
            )
        except Exception as e:
            logger.debug(f"MoA agreement computation skipped: {e}")

        # Post-hoc irreversibility audit: if the consensus looks destructive,
        # surface it for observability. Callers already gate irreversible
        # actions via self-consistency; MoA only records the evidence.
        try:
            if SelfConsistencyVoter.is_irreversible(valid[0]):
                logger.info(
                    f"MoA consensus for workspace {self.workspace_id} looks "
                    f"irreversible (audit only)"
                )
        except Exception:
            pass

        # Aggregator: reconcile candidate answers on the best-ranked provider.
        aggregated_prompt = self._build_moa_aggregator_prompt(prompt, valid, agreement=agreement)
        aggregator_result = await self.generate_structured_response(
            prompt=aggregated_prompt,
            system_instruction=system_instruction,
            response_model=response_model,
            temperature=temperature,
            task_type=task_type,
            agent_id=agent_id,
            chain_id=chain_id,
            image_payload=None,
            cascade=cascade,
            provider_model=sample_specs[0],
            allow_moa=False,
        )
        if aggregator_result is not None:
            return aggregator_result
        # Graceful degradation: best-ranked valid sample wins.
        return valid[0]

    def _local_transcription_dispatch(
        self, *, model: str, local_provider_id: str,
    ) -> tuple:
        """Validate ONE explicitly requested workspace-owned local audio route.

        ``local_provider_id`` is the DURABLE registration id (never a URL)
        supplied by the caller through the public transcription entry points.
        That explicit intent is the only way to reach a local route: without
        it the historical OpenAI path is used unchanged. When supplied, the
        registration itself must prove every dispatch fact before audio
        leaves the process:

        * the exact ``(durable provider id, model)`` pair has a route in
          THIS handler's scoped audio route index;
        * that route names the same durable provider id;
        * the route and this handler have the same NONEMPTY workspace, and
          the provider row's own tenant (when known) matches this handler;
        * the scoped provider key is derived from the registration
          (``local_<provider id prefix>``) and the route's OWN client exists;
        * the route declares transcription support with a valid rate
          (explicit zero is valid free).

        A model name alone is not route identity: two registrations may serve
        the same name, so selection reads the full-pair index. Its entry
        carries the client created for that registration; the shared
        ``clients`` map is keyed by a display id that truncated provider ids
        can collide on and is therefore never used to lend a client to an
        indexed route.

        Anything missing or mismatched raises ``ValueError``. There is no
        cloud fallback and no shared-cache/price authority.
        """
        requested_id = str(local_provider_id or "").strip()
        if not requested_id:
            raise ValueError(
                "Local transcription requires a nonempty durable "
                "local_provider_id; audio was not sent.")
        current_workspace = str(
            getattr(self, "workspace_id", None) or "").strip()
        if not current_workspace:
            raise ValueError(
                "Local transcription requires a resolved nonempty "
                "workspace; audio was not sent.")
        routes = getattr(self, "_local_routes", None) or {}
        # The pair index is authoritative once it holds registered pairs or a
        # successful registration read (which may legitimately be empty) built
        # it. Before either (hand-built handlers, older synthetic route
        # registration) the model-keyed chat map remains the only source.
        pair_routes = getattr(self, "_local_audio_routes", None)
        pair_index_authoritative = (
            isinstance(pair_routes, dict)
            and (bool(getattr(self, "_local_audio_routes_loaded", False))
                 or bool(pair_routes)))
        route = None
        if pair_index_authoritative:
            route = pair_routes.get((requested_id, model))
        else:
            route = routes.get(model)
        if route is None:
            raise ValueError(
                f"No local model route for '{model}'; audio was not sent.")
        if not isinstance(route, dict):
            raise ValueError(
                f"Local transcription route '{model}' is malformed; "
                "audio was not sent.")
        route_workspace = str(route.get("workspace_id") or "").strip()
        if not route_workspace:
            raise ValueError(
                f"Local transcription route '{model}' has no owning "
                "workspace; audio was not sent.")
        if route_workspace != current_workspace:
            raise ValueError(
                f"Local transcription route '{model}' belongs to another "
                "workspace; audio was not sent.")
        registration_id = str(route.get("provider_id") or "").strip()
        if not registration_id or registration_id != requested_id:
            raise ValueError(
                f"Local transcription route '{model}' does not match the "
                "requested durable provider id; audio was not sent.")
        # Provider-row workspace evidence, when the record carries it, must
        # agree with this handler's resolved workspace. The route-level check
        # above stays authoritative for routes that predate this field.
        route_provider_workspace = str(
            route.get("provider_workspace_id") or "").strip()
        if (route_provider_workspace
                and route_provider_workspace != current_workspace):
            raise ValueError(
                f"Local transcription route '{model}' belongs to another "
                "workspace; audio was not sent.")
        # Tenant binding is verified only where BOTH sides are known, and only
        # on this explicit local audio path (non-audio callers unchanged).
        route_tenant = str(route.get("tenant_id") or "").strip()
        handler_tenant = str(
            getattr(self, "tenant_id", None) or "").strip()
        if route_tenant and handler_tenant and route_tenant != handler_tenant:
            raise ValueError(
                f"Local transcription route '{model}' belongs to another "
                "tenant; audio was not sent.")
        # The scoped client key is derived from the registration, never from
        # caller-supplied transport material (a URL cannot select a client).
        provider_id = f"local_{registration_id[:8]}"
        if str(route.get("provider_key") or "").strip() != provider_id:
            raise ValueError(
                f"Local transcription route '{model}' has an invalid scoped "
                "provider key; audio was not sent.")
        if not bool(route.get("supports_transcription")):
            raise ValueError(
                f"Local transcription route '{model}' does not declare "
                "transcription support; audio was not sent.")
        rate = _valid_cost(route.get("audio_input_cost_per_second_usd"))
        if rate is None:
            raise ValueError(
                f"Local transcription route '{model}' has no valid "
                "per-second audio rate; audio was not sent.")
        if _local_only_blocks_provider(
                provider_id,
                _audio_route_evidence(
                    routes, pair_routes, route,
                    provider_id=requested_id, model=model)):
            raise ValueError(
                f"Local-only mode blocks local transcription provider "
                f"'{provider_id}'; audio was not sent.")
        policy = getattr(self, "provider_policy", None)
        if policy is not None and not policy.allows(provider_id, model):
            raise ValueError(
                f"Provider policy excludes the local transcription route "
                f"'{provider_id}/{model}'; audio was not sent.")
        # Selection uses THIS registration's own client when the route record
        # carries it (every loader-produced audio route does). That is the
        # only collision-safe choice: ``clients`` is keyed by the display id
        # ``local_<id[:8]>``, which two durable ids can share. A pair-indexed
        # route without its own client is refused rather than borrowing the
        # map's occupant; the model-keyed legacy path keeps its historical
        # lookup.
        client = route.get("async_client") or route.get("client")
        if not client:
            if pair_index_authoritative:
                raise ValueError(
                    f"Local transcription client '{provider_id}' is not "
                    "configured; audio was not sent.")
            client = (self.async_clients.get(provider_id)
                      or self.clients.get(provider_id))
        if not client:
            raise ValueError(
                f"Local transcription client '{provider_id}' is not "
                "configured; audio was not sent.")
        return provider_id, client, rate

    def _admit_transcription_attempt(
        self,
        *,
        provider_id: str,
        model: str,
        audio_seconds: Optional[float],
        agent_id: Optional[str] = None,
        audio_rate_per_second: Optional[float] = None,
    ) -> tuple:
        """Durable pre-dispatch admission for ONE physical transcription call.

        Transcription is billed by media TIME. The bound uses the duration
        read from the actual audio container (never a byte length or a caller
        hint that contradicts it) and the same TokenUsage reservation ledger
        as every other paid attempt. Unknown duration or unknown/invalid price
        is an explicit unknown bound: hard_stop refuses before any audio
        leaves the process.

        ``audio_rate_per_second`` is the ADMITTED route's exact declared rate
        (registered local audio). When supplied it — never the global catalog
        — prices the bound, and the SAME value is passed to settlement.

        Enforcement is always on. A non-default tenant whose billing policy
        cannot be resolved fails closed through the strict policy read, the
        same as every other paid dispatch; an unresolvable scope is never
        downgraded to an unenforced ledger row.
        """
        request_id = f"transcription-{uuid.uuid4().hex}"
        attempt_id = f"{request_id}:1"
        if audio_rate_per_second is None:
            cost = _configured_audio_cost(
                get_pricing_fetcher(), model, audio_seconds,
                require_fresh_dynamic=True)
        else:
            cost = _route_audio_cost(audio_rate_per_second, audio_seconds)
        if cost is None:
            bound = None
        else:
            try:
                margin = float(
                    os.getenv("ATOM_LLM_RESERVATION_MARGIN", "1.25"))
            except (TypeError, ValueError):
                margin = 1.25
            if not math.isfinite(margin) or margin < 1.0:
                margin = 1.25
            bound = _valid_cost(cost * margin)
        tenant_id = getattr(self, "tenant_id", None)
        try:
            from core.spend_aggregation_service import begin_llm_usage

            begin_llm_usage(
                provider_id=provider_id,
                model_name=model,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=tenant_id,
                request_id=request_id,
                attempt_id=attempt_id,
                reserved_cost_usd=bound,
                enforce_budget=True,
            )
        except Exception as intent_err:
            raise _AccountingBlockedError(
                f"transcription admission refused for "
                f"{provider_id}/{model} ({type(intent_err).__name__})"
            ) from intent_err
        return request_id, attempt_id, bound

    def _settle_transcription_response(
        self,
        *,
        provider_id: str,
        model: str,
        response: Any,
        request_id: str,
        attempt_id: str,
        reserved_bound: Optional[float],
        audio_seconds: Optional[float],
        agent_id: Optional[str] = None,
        audio_rate_per_second: Optional[float] = None,
    ) -> None:
        """Settle one transcription response under its exact attempt id.

        The provider's reported ``duration`` wins; otherwise the duration read
        from the submitted media is the actual billed quantity. No duration
        means explicit unknown liability (the reservation is retained), never
        a fabricated free/zero settlement. A genuine numeric-zero admission
        bound remains authoritative free.

        ``audio_rate_per_second`` is the exact rate pinned at admission for a
        registered local audio route; settlement applies the same rate rather
        than re-pricing the call through the global catalog.
        """
        actual_seconds = _audio_duration_from_response(response)
        if actual_seconds is None:
            actual_seconds = audio_seconds
        cost: Optional[float] = None
        if actual_seconds is not None:
            if audio_rate_per_second is None:
                cost = _configured_audio_cost(
                    get_pricing_fetcher(), model, actual_seconds)
            else:
                cost = _route_audio_cost(
                    audio_rate_per_second, actual_seconds)
        if reserved_bound == 0.0 and cost is None:
            cost = 0.0
        try:
            from core.spend_aggregation_service import record_llm_usage

            record_llm_usage(
                provider_id=provider_id,
                model_name=model,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=cost,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=getattr(self, "tenant_id", None),
                request_id=request_id,
                attempt_id=attempt_id,
            )
        except Exception as settle_err:
            logger.error(
                "LLM transcription settlement failed (%s)",
                type(settle_err).__name__)

    async def generate_transcription(
        self,
        file: Any,
        model: str = "whisper-1",
        language: Optional[str] = None,
        prompt: Optional[str] = None,
        response_format: str = "json",
        duration_seconds: Optional[float] = None,
        local_provider_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Transcribe audio to text.

        ``local_provider_id`` is the explicit, optional durable id of a
        workspace-owned local model provider. Supplying it selects ONLY that
        local registration: the exact (provider id, model) route, matching
        workspace/tenant, the registration-derived scoped client key and its
        own audio declaration/client must all agree, or the call fails closed
        before any audio leaves the process — never a cloud fallback and never
        shared-price/cache authority. Omitting it preserves the historical
        BYOK 'openai' transcription path for every existing caller.
        """
        provider_id = "openai"
        audio_rate_per_second: Optional[float] = None
        if local_provider_id is not None:
            # EXPLICIT LOCAL AUDIO INTENT: validate the durable registration
            # and use its scoped client/rate exclusively.
            provider_id, client, audio_rate_per_second = (
                self._local_transcription_dispatch(
                    model=model, local_provider_id=local_provider_id))
        else:
            # Historical default: Whisper is currently only supported via the
            # OpenAI provider in this architecture. Audio is request content:
            # a policy that excludes openai must fail closed rather than
            # transcribe elsewhere.
            if _local_only_blocks_provider(
                    provider_id, getattr(self, "_local_routes", None)):
                raise ValueError(
                    "Local-only mode blocks openai, the only configured "
                    "transcription route; audio was not sent.")
            policy = getattr(self, "provider_policy", None)
            if policy is not None and not policy.allows(provider_id, model):
                raise ValueError(
                    "Provider policy excludes openai, the only configured "
                    "transcription route; audio was not sent.")
            client = (self.async_clients.get(provider_id)
                      or self.clients.get(provider_id))

            if not client:
                raise ValueError(f"OpenAI provider not configured for transcription. Please add an API key.")

        # ONE physical request per admission. The clients built by
        # `_initialize_clients` already carry `max_retries=0`, but a runtime
        # injected/compatible client (the supported local-verification path
        # points an SDK client at a local server) keeps the SDK default of 2
        # retries: a hidden retry is a second billed wire call that this
        # single reservation does not cover. Any client that declares a
        # positive numeric retry budget must be reduced to zero before audio
        # leaves the process, or the dispatch is refused.
        raw_client = getattr(client, "client", client)
        retry_budget = getattr(raw_client, "max_retries", None)
        if (isinstance(retry_budget, int) and not isinstance(retry_budget, bool)
                and retry_budget > 0):
            disable_retries = getattr(raw_client, "with_options", None)
            if not callable(disable_retries):
                raise ValueError(
                    "Transcription transport retries cannot be disabled; "
                    "audio was not sent.")
            try:
                raw_client = disable_retries(max_retries=_SDK_MAX_RETRIES)
            except Exception as retry_err:
                raise ValueError(
                    "Transcription transport retries cannot be disabled; "
                    "audio was not sent.") from retry_err

        audio_bytes, transport_file, filename = _read_audio_payload(file)
        measured_seconds = None
        if audio_bytes:
            from core.media_duration import media_duration_seconds

            measured_seconds = media_duration_seconds(audio_bytes, filename)
        # Billing evidence order: the submitted media bytes are authoritative
        # for the pre-dispatch bound. A caller-supplied hint is accepted only
        # when the payload could not be measured at all, and it can never
        # override (i.e. shrink) a duration measured from the bytes.
        duration_seconds = (
            measured_seconds if measured_seconds is not None
            else _positive_seconds(duration_seconds))

        _tx_request_id, _tx_attempt_id, _tx_bound = (
            self._admit_transcription_attempt(
                provider_id=provider_id,
                model=model,
                audio_seconds=duration_seconds,
                audio_rate_per_second=audio_rate_per_second,
            )
        )
        try:
            # Use the underlying openai client if it's patched by instructor
            # or use it directly if it's a standard client
            response = await raw_client.audio.transcriptions.create(
                model=model,
                file=transport_file,
                language=language,
                prompt=prompt,
                response_format=response_format
            )
            self._settle_transcription_response(
                provider_id=provider_id,
                model=model,
                response=response,
                request_id=_tx_request_id,
                attempt_id=_tx_attempt_id,
                reserved_bound=_tx_bound,
                audio_seconds=duration_seconds,
                audio_rate_per_second=audio_rate_per_second,
            )
            
            # Format response (handle both standard and raw response types)
            text = response.text if hasattr(response, "text") else str(response)
            
            return {
                "text": text,
                "model": model,
                "provider": provider_id
            }
        except _AccountingBlockedError:
            raise
        except Exception as e:
            logger.error(f"Whisper transcription failed: {e}")
            raise

    def get_available_providers(self) -> List[str]:

        """Get list of providers with valid API keys"""
        return list(self.clients.keys())

    def get_routing_info(self, prompt: str, task_type: Optional[str] = None) -> Dict[str, Any]:
        """Get routing decision info without making an API call (useful for UI)"""
        complexity = self.analyze_query_complexity(prompt, task_type)
        try:
            provider_id, model = self.get_optimal_provider(complexity, task_type)
            
            # Try to get dynamic pricing
            estimated_cost = None
            try:
                fetcher = get_pricing_fetcher()
                pricing = fetcher.get_model_price(model)
                if pricing:
                    # Estimate for ~500 token response
                    input_tokens = len(prompt) // 4
                    output_tokens = 500
                    estimated_cost = fetcher.estimate_cost(model, input_tokens, output_tokens)
            except Exception as e:
                logger.warning(f"Cost estimation failed for model {model}: {e}")
                estimated_cost = None
            
            return {
                "complexity": complexity.value,
                "selected_provider": provider_id,
                "selected_model": model,
                "available_providers": self.get_available_providers(),
                "cost_tier": "budget" if provider_id in PROVIDER_TIERS["budget"] else "mid" if provider_id in PROVIDER_TIERS["mid"] else "premium",
                "estimated_cost_usd": estimated_cost
            }
        except ValueError as e:
            return {
                "complexity": complexity.value,
                "error": str(e),
                "available_providers": []
            }

    async def refresh_pricing(self, force: bool = False) -> Dict[str, Any]:
        """Refresh dynamic pricing data from LiteLLM and OpenRouter"""
        try:
            pricing = await refresh_pricing_cache(force=force)
            return {"status": "success", "model_count": len(pricing)}
        except Exception as e:
            logger.error(f"Failed to refresh pricing: {e}")
            return {"status": "error", "message": str(e)}

    def get_provider_comparison(self) -> Dict[str, Any]:
        """Get cost comparison across all providers using dynamic pricing"""
        try:
            fetcher = get_pricing_fetcher()
            comparison = fetcher.compare_providers()
            if comparison:
                return comparison
            # An EMPTY result is as unusable as a failed fetch (e.g. the price
            # cache holds only zero-cost entries) — fall through to the static
            # table so the pricing surface never renders an empty comparison.
            logger.warning("No dynamic provider comparison data; using static fallback")
        except Exception as e:
            logger.warning(f"Could not get provider comparison: {e}")
        # Static fallback
        return {
            "openai": {"avg_cost_per_token": 0.00003, "tier": "premium"},
            "anthropic": {"avg_cost_per_token": 0.000025, "tier": "premium"},
            "deepseek": {"avg_cost_per_token": 0.000002, "tier": "budget"},
            "moonshot": {"avg_cost_per_token": 0.000003, "tier": "budget"},
        }

    def get_cheapest_models(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Get the cheapest models available"""
        try:
            fetcher = get_pricing_fetcher()
            return fetcher.get_cheapest_models(limit=limit)
        except Exception as e:
            logger.warning(f"Could not get cheapest models: {e}")
            return []
    async def _get_coordinated_vision_description(
        self,
        image_payload: str,
        tenant_plan: str,
        is_managed: bool,
        *,
        request_id: Optional[str] = None,
        attempt_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        chain_id: Optional[str] = None,
    ) -> Optional[str]:
        """
        Calls a vision-only model to extract a semantic description of an image.
        This allows non-vision reasoning models to understand visual context.

        This auxiliary image dispatch is a REAL paid chargeable attempt, so it
        uses the same physical-attempt contract as every other dispatch:
        ``max_retries=0`` on the transport, a durable admission/reservation
        BEFORE the wire call, and an exact/unknown settlement under the same
        attempt id afterwards. ``request_id`` lets chat/structured/PDF callers
        bind the attempt to their job (workspace/tenant attribution comes from
        the handler); a caller without a job id gets a server-owned one.

        Accounting refusal is NOT a provider failure: ``_AccountingBlockedError``
        (unknown/absent image price under hard_stop, invalid price, unavailable
        ledger) propagates so the caller stops instead of falling through to
        the main paid dispatch. Provider failures still return None, leaving
        the active reservation/unknown liability on the ledger.
        """
        # Pick a vision-only model (Janus). The provider must pass the same
        # immutable policy as every other dispatch: auxiliary image content
        # is still request content.
        policy = getattr(self, "provider_policy", None)
        candidates = [
            ("gemini", "gemini-2.0-flash-exp"),
            ("deepseek", "janus-pro-7b"),
            ("openai", "gpt-4o-mini"),
        ]
        provider = model = None
        for candidate_provider, candidate_model in candidates:
            if candidate_provider not in self.clients:
                continue
            if _local_only_blocks_provider(
                    candidate_provider, getattr(self, "_local_routes", None)):
                continue
            if policy is not None and not policy.allows(
                    candidate_provider, candidate_model):
                continue
            provider, model = candidate_provider, candidate_model
            break
        if provider is None:
            logger.warning(
                "[provider-policy] no allowed vision auxiliary provider")
            return None

        try:
            client = self.clients.get(provider)
            if not client: return None

            logger.info(f"Extracting visual description using {model}...")

            messages = [
                {
                    "role": "system",
                    "content": "You are a visual analysis specialist. Your goal is to describe a browser screenshot for an AI agent that cannot see it. "
                               "For every interactive element (buttons, links, inputs, icons, etc.), you MUST provide: "
                               "1. A name or label. "
                               "2. A brief description of its function. "
                               "3. Its precise coordinates as [x, y] center points on a normalized grid from 0 to 1000 "
                               "(where [0, 0] is top-left and [1000, 1000] is bottom-right). "
                               "Format elements as a clear list. Also describe the overall layout and active notifications."
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Analyze this screenshot and provide a semantic list of interactive elements with [x, y] coordinates on a 1000x1000 grid."},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": image_payload if image_payload.startswith("http") else f"data:image/jpeg;base64,{image_payload}"
                            }
                        }
                    ]
                }
            ]

            if policy is not None and not policy.allows(provider, model):
                logger.warning(
                    "[provider-policy] BLOCKED vision auxiliary %s/%s",
                    provider, model)
                return None
            # ONE retry owner: this dispatch owns exactly one physical wire
            # request. Clone the client with retries disabled so a hidden SDK
            # retry cannot become a second paid request under one admission.
            # A clone/bind failure is an accounting refusal (fail closed), not
            # a provider failure to fall back from.
            try:
                dispatch_client = client.with_options(max_retries=0)
                transport_create = dispatch_client.chat.completions.create
            except Exception as clone_err:
                logger.error(
                    "[vision-attempt] %s client cannot be cloned for "
                    "per-physical admission (%s); refusing dispatch before "
                    "admission", provider, type(clone_err).__name__)
                raise _AccountingBlockedError(
                    f"vision auxiliary dispatch for {provider}/{model} "
                    f"refused before admission: client clone failed "
                    f"({type(clone_err).__name__})"
                ) from clone_err

            _request_id = request_id or f"vision-{uuid.uuid4().hex}"
            _attempt_id = attempt_id or (
                f"{_request_id}:vision:{uuid.uuid4().hex[:12]}")
            # Durable paid-liability intent BEFORE dispatch. The request
            # carries an inline image, so the existing admission marks the
            # cost explicitly unknown: hard_stop refuses before the provider
            # call, while observe/no-limit modes retain unknown liability.
            # An authoritative numeric-zero price keeps a genuinely free
            # route free.
            _bound = self._admit_physical_attempt(
                request_id=_request_id,
                attempt_id=_attempt_id,
                provider_id=provider,
                model=model,
                messages=messages,
                max_output_tokens=500,
                agent_id=agent_id,
                execution_id=execution_id,
                chain_id=chain_id,
            )
            response = await _to_thread_safe(
                transport_create,
                model=model,
                messages=messages,
                max_tokens=500
            )
            self._capture_echoed_model(response)
            # Settle this exact attempt before returning. A complete provider
            # usage report is authoritative for the image-bearing request;
            # otherwise the image contribution stays explicit unknown.
            self._settle_physical_response(
                provider_id=provider,
                model=model,
                response=response,
                request_id=_request_id,
                attempt_id=_attempt_id,
                agent_id=agent_id,
                execution_id=execution_id,
                chain_id=chain_id,
                unknown=_image_cost_is_unknown(
                    messages, _bound, usage=_response_usage(response)),
                known_free=(_bound == 0.0),
            )

            desc = response.choices[0].message.content
            return desc
        except _AccountingBlockedError:
            # Budget/price/ledger refusal: stop the request. Never fall back
            # to (or continue into) another paid dispatch.
            raise
        except Exception as e:
            logger.error(f"Coordinated vision extraction failed: {e}")
            return None

    async def stream_completion(
        self,
        messages: List[Dict],
        model: str,
        provider_id: str,
        temperature: float = 0.7,
        max_tokens: int = 1000,
        agent_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        db = None,
        task_type: Optional[str] = "chat",
        extra_kwargs: Optional[Dict[str, Any]] = None,
        reasoning_sink: Optional[Dict[str, Any]] = None,
        fallback_models: Optional[List[str]] = None,
        fallback_routes: Optional[List[tuple[str, str]]] = None,
        estimated_tokens: Optional[int] = None,
        explicit_route: Optional[bool] = None,
        _allow_ladder_sweep: bool = True,  # sweep recursion guard (internal)
        _request_state: Optional["_StreamRequestState"] = None,
        _ranked_routes_only: bool = False,
    ) -> AsyncGenerator[str, None]:
        """
        Stream LLM responses token-by-token with optional governance tracking.

        Includes automatic provider fallback on failure for improved resilience.

        Args:
            messages: Chat messages in OpenAI format
            model: Model name
            provider_id: Provider identifier (e.g., "openai", "deepseek")
            temperature: Sampling temperature
            max_tokens: Maximum tokens to generate
            agent_id: Optional agent ID for governance tracking
            execution_id: Optional server-owned AgentExecution id. Every
                physical attempt (initial, self-heal, paid sibling, ranked
                route hop, sweep) records it on its own durable usage row;
                absent means the caller has no execution to attribute.
            db: Optional database session for governance tracking
            extra_kwargs: Extra kwargs forwarded to the provider stream call
                (e.g. ``stop``/``top_p`` — previously silently dropped, so the
                gateway's streaming requests could not honor stop sequences).
            reasoning_sink: Optional dict. When provided, chain-of-thought
                deltas (``delta.reasoning`` / ``reasoning_content`` /
                ``thinking`` — provider-dependent) are APPENDED to
                ``reasoning_sink["deltas"]`` instead of being dropped. Existing
                callers that don't pass it are unaffected: the yield contract
                (visible content tokens only) is unchanged.
            fallback_routes: Ranked ``(provider, model)`` pairs to try when
                every provider for THIS route fails. The provider travels with
                the model — see :meth:`get_fallback_routes`. Preferred over
                ``fallback_models``, which cannot name the provider that serves
                the fallback model and therefore re-dispatches it to the
                original one.

        Yields:
            Individual tokens as they arrive from the LLM
        """
        if _request_state is None and reasoning_sink is not None:
            reasoning_sink.pop("served_route", None)
        # One request-owned state is shared by the initial attempt, the paid
        # retry, the self-heal retry, every ranked-route hop and the
        # catalogue sweep. A nested frame must never start a second visible
        # answer or a second sweep budget.
        state = _request_state if _request_state is not None else _StreamRequestState()
        if state.visible_yielded:
            return

        self.refresh_credentials_if_changed()
        if not self.async_clients and not self.clients:
            raise ValueError("No available providers. No clients initialized. Streaming unavailable.")

        # Get provider fallback order
        provider_order = self._get_provider_fallback_order(provider_id)
        if _ranked_routes_only:
            provider_order = [
                _provider for _provider in provider_order
                if _provider == provider_id
            ]

        if not provider_order and not (_ranked_routes_only and fallback_routes):
            raise ValueError(f"No available providers for streaming. Requested: {provider_id}")

        primary_provider = provider_order[0] if provider_order else None

        # Stash prompt features for this decision so the streaming outcome hook
        # can recover REAL features (not task defaults) when recording feedback.
        # The streaming path doesn't re-rank, so without this its feedback
        # trained predictors on constant features (Bug 2). Derive a prompt
        # string from the last user message for feature extraction.
        stream_prompt = ""
        for _m in reversed(messages):
            if isinstance(_m, dict) and _m.get("role") == "user":
                stream_prompt = str(_m.get("content", ""))
                break
        stream_decision_id = self._stash_decision_features(stream_prompt, task_type)
        # The learning-router decision id is optional (None when the router is
        # off). Settlement still needs a unique server-owned request identity.
        # One request-owned identity + sequence spans every nested frame
        # (provider loop, self-heal, paid sibling, ranked-route hop, sweep) so
        # each PHYSICAL transport call reserves under its own attempt id and
        # can never reuse another route's authorization.
        if not state.request_id:
            state.request_id = (
                stream_decision_id or f"stream-{uuid.uuid4().hex}")
        _stream_identity = state.request_id

        # No request-level reservation: admission happens immediately before
        # each physical paid transport call (see _admit_physical_attempt).

        # P4 prompt-taint gate (shadow by default; blocks under enforce).
        _taint_block = self._llm_taint_check(
            stream_prompt, primary_provider or "", model
        )
        if _taint_block:
            yield f"Error: {_taint_block}"
            return

        # Governance tracking
        governance_enabled = os.getenv("STREAMING_GOVERNANCE_ENABLED", "true").lower() == "true"
        agent_execution = None

        last_error = None

        # Reasoning models can spend the WHOLE visible-token budget on hidden
        # reasoning and stream nothing (finish_reason=length). The provider is
        # healthy — the budget was too small for the agent-sized prompt. Retry
        # the SAME provider once with a larger budget (live 2026-09-11: only
        # one real provider was configured, so the fallback loop had nothing
        # left and the Sales Agent's canvas turn died "All 2 providers failed"
        # while the same model answered fine on a direct non-streamed call).
        _empty_stream_retry_max_tokens = max(int(max_tokens or 0) * 3, 16000)
        _empty_budget_retry_used: set = set()

        # Try each provider in fallback order
        _window_admitted = False
        for attempt_provider_id in provider_order:
            _attempt_max_tokens = (
                _empty_stream_retry_max_tokens
                if attempt_provider_id in _empty_budget_retry_used
                else max_tokens
            )
            # Per-provider flag: at most one self-heal stream retry.
            heal_attempted_stream = False
            # Get client for this provider (prefer async, fallback to sync)
            client = self.async_clients.get(attempt_provider_id)
            if not client:
                client = self.clients.get(attempt_provider_id)

            if not client:
                logger.warning(f"No client available for provider: {attempt_provider_id}")
                continue

            # DISPATCH-TIME WINDOW CHECK. This streaming path never applied one:
            # it iterated providers for the requested model and let the provider
            # reject an oversized prompt. `get_ranked_providers` (non-streaming)
            # has filtered candidates by `estimated_tokens + output
            # reservation` for a while — the same rule is applied here, against
            # each candidate's configured context cap (closure item 4:
            # "check the actual selected model's limit immediately before
            # dispatch, including fallbacks").
            #
            # FAIL-OPEN BY DESIGN: if the check would exclude EVERY candidate,
            # the first is attempted anyway (see the guard after the loop).
            # Refusing to answer because of a cap we may be misreading is worse
            # than letting the provider be the judge.
            if estimated_tokens and not _window_admitted:
                try:
                    from core.llm.provider_rate_limits import (
                        get_provider_rate_tracker,
                    )

                    _cap = get_provider_rate_tracker().get_max_context(
                        attempt_provider_id)
                    _needed = int(estimated_tokens) + int(
                        _attempt_max_tokens or 0)
                    if _cap and _needed > _cap and attempt_provider_id != provider_order[0]:
                        logger.warning(
                            "[prompt-budget] skipping %s for this turn: "
                            "measured input %d + output reservation %d = %d "
                            "tokens exceeds its %d-token window",
                            attempt_provider_id, int(estimated_tokens),
                            int(_attempt_max_tokens or 0), _needed, _cap,
                        )
                        continue
                except Exception as _win_err:  # noqa: BLE001 — never block a turn
                    logger.debug(f"window check skipped: {_win_err}")


            # Skip candidates that don't serve this model — cross-
            # provider streaming fallback previously retried the SAME model
            # name on incompatible providers (e.g. 'gpt-4o' on Anthropic),
            # which 404s and wastes the attempt (Bug 14). The shared
            # dispatch gate: an EXPLICIT primary (operator override) is
            # exempt; an AUTOMATIC primary ('auto' + ranking) is checked
            # like every fallback (2026-10-08 systemic item 1).
            if not self._dispatch_catalog_admits(
                    attempt_provider_id, model, provider_id,
                    operation="stream", explicit_route=explicit_route):
                continue

            # A provider whose CREDENTIAL was just rejected (or whose quota is
            # exhausted) will reject a different model the same way. Skipping
            # the rest of its rungs is what turns a 401 into a fallback to a
            # provider that works, instead of three failures with the same
            # cause. The requested provider is exempt only when no cooldown is
            # active for it — a rejected key is a fact about the provider, not
            # about the caller's intent.
            if self._provider_cooldown_active(attempt_provider_id):
                logger.info(
                    "Skipping provider %s for this attempt: %s",
                    attempt_provider_id,
                    self._provider_cooldown_state().get(
                        attempt_provider_id, {}).get("cause", "provider cooling down"))
                continue

            # Bench a pair that recently produced empty/inactive output. This
            # is the deterministic counterpart to the learning router: BPC can
            # rank a model top while it is HTTP-healthy but unusable.
            if self._model_cooldown_active(attempt_provider_id, model):
                logger.info(
                    f"Skipping {attempt_provider_id}/{model}: model cooldown active")
                continue

            # (catalogue + protocol eligibility is enforced once by
            # _dispatch_catalog_admits above. This used to be a SECOND
            # strict gate, which silently defeated the documented
            # explicit-override admission.)

            logger.info(
                "Attempting stream with provider: %s (requested: %s) model=%s",
                attempt_provider_id, provider_id, model)

            try:
                import time
                request_start = time.time()
                # True once any token has been yielded — a mid-stream failure
                # must NOT re-issue the request (would duplicate content).
                _tokens_yielded = False
                # Defined before any transport call so nested retry failure
                # feedback can always attribute the partial it actually saw.
                _stream_content_parts: List[str] = []
                # Create execution record if agent_id provided (only on first attempt)
                if agent_execution is None and agent_id and governance_enabled and db:
                    agent_execution = AgentExecution(
                        agent_id=agent_id,
                        workspace_id=self.workspace_id,
                        status="running",
                        input_summary=f"LLM stream: {model} ({attempt_provider_id})",
                        triggered_by="llm_stream"
                    )
                    db.add(agent_execution)
                    db.commit()
                    db.refresh(agent_execution)

                    logger.debug(f"Created agent execution {agent_execution.id} for LLM stream")

                # DIRECT single-vendor APIs reject vendor-prefixed catalog
                # ids ('tencent/deepseek-v4-pro' sent to api.deepseek.com →
                # 400 "supported API model names are deepseek-flash,
                # deepseek-v4-pro"; live 2026-09-23 — the stream ladder's
                # catalog sweep carries composite ids and burned all three
                # rungs on that 400). Strip the vendor prefix: the bare
                # name IS the same underlying model on the direct API.
                _direct_api_model = _direct_api_model_name(
                    attempt_provider_id, model)
                if _direct_api_model != model:
                    logger.info(
                        f"direct dispatch: stripped catalog prefix "
                        f"{model!r} → {_direct_api_model!r} "
                        f"({attempt_provider_id})")

                # Use async streaming API
                create_kwargs: Dict[str, Any] = {
                    "model": _direct_api_model,
                    "messages": messages,
                    "temperature": _required_temperature(
                        attempt_provider_id, model, temperature),
                    "max_tokens": _attempt_max_tokens,
                    "stream": True,
                }
                if extra_kwargs:
                    create_kwargs.update(
                        {k: v for k, v in extra_kwargs.items() if v is not None}
                    )
                create_kwargs["messages"] = _local_qwen_stream_messages(
                    attempt_provider_id, model, create_kwargs["messages"])
                # Bound hidden reasoning so the visible answer always has room
                # (see _reasoning_request_body). Merged, never clobbering an
                # extra_body a caller supplied.
                _reasoning_body = self._reasoning_request_body(
                    attempt_provider_id, model, _attempt_max_tokens)
                if _reasoning_body:
                    _merged_extra = dict(create_kwargs.get("extra_body") or {})
                    _merged_extra.update(_reasoning_body)
                    create_kwargs["extra_body"] = _merged_extra
                # BOUND THE CONNECT, not just the silence between chunks. The
                # idle watchdog below covers a stream that OPENS and then goes
                # quiet; it cannot help while the initial `create()` await is
                # still blocked, because no stream object exists yet. That await
                # is bounded only by the SDK's own read timeout (120 s by
                # default), which is longer than the turn budget — so a provider
                # that accepts the request and never answers consumed the WHOLE
                # turn without the orchestrator ever receiving a chunk to
                # decide on (measured 2026-09-16: `Attempting stream with
                # provider: openrouter …` then, 115 s later, `reply generation:
                # 115.0s` with no zero-chunk warning and no first-visible
                # abort — neither bound could fire).
                _claim_holder = "structured:" + str(task_type or "?")
                _claim_token = self._claim_model_attempt(
                    attempt_provider_id, model, holder=_claim_holder)
                if not _claim_token:
                    logger.info(
                        "Skipping %s/%s: model attempt already in flight",
                        attempt_provider_id, model,
                    )
                    # This pair passed every admission gate above; only the
                    # live claim owned by another request kept it from
                    # transport. Remember that shape for the terminal text,
                    # but never release a claim this frame does not own.
                    state.claim_busy = True
                    continue
                # This pair actually reaches transport. The request-wide
                # ledger is what later ranked-route/sweep hops consult.
                state.mark_attempt(attempt_provider_id, model)
                _stream_request_id, _stream_attempt_id = (
                    state.next_attempt_id())
                try:
                    _stream_attempt_bound = self._admit_physical_attempt(
                        request_id=_stream_request_id,
                        attempt_id=_stream_attempt_id,
                        provider_id=attempt_provider_id,
                        model=model,
                        messages=create_kwargs["messages"],
                        max_output_tokens=_attempt_max_tokens,
                        agent_id=agent_id,
                        execution_id=execution_id,
                        extra_kwargs={
                            k: v for k, v in create_kwargs.items()
                            if k not in ("messages", "model")
                        },
                    )
                except _AccountingBlockedError as _admit_err:
                    self._release_model_attempt(
                        attempt_provider_id, model, holder=_claim_holder,
                        token=_claim_token)
                    logger.error(
                        "Stream physical-attempt admission refused for "
                        "%s/%s; no dispatch (%s)",
                        attempt_provider_id, model, type(_admit_err).__name__)
                    state.accounting_blocked = True
                    state.accounting_exceeded = (
                        state.accounting_exceeded
                        or _is_budget_exceeded_refusal(_admit_err))
                    last_error = _admit_err
                    break
                try:
                    _connect_s = _stream_connect_timeout_seconds()
                    if _connect_s and _connect_s > 0:
                        stream = await asyncio.wait_for(
                            client.chat.completions.create(**create_kwargs),
                            timeout=_connect_s)
                    else:
                        stream = await client.chat.completions.create(**create_kwargs)
                finally:
                    self._release_model_attempt(
                        attempt_provider_id, model, holder=_claim_holder,
                        token=_claim_token)
                # Bound inter-chunk silence (see _stream_with_idle_watchdog).
                _idle_s = _stream_idle_timeout_seconds()
                if _idle_s and _idle_s > 0:
                    stream = _stream_with_idle_watchdog(stream, _idle_s)

                token_count = 0
                # Terminal usage, when the provider actually supplies it.
                _stream_usage = None
                # Accumulate streamed content (capped) so the outcome hook can
                # assess real quality (truncation/refusal/empty) instead of the
                # literal placeholder "(streamed)", which always scored 0.7 and
                # masked truncation. Cap keeps memory bounded for long streams.
                _stream_content_parts = []
                _stream_content_chars = 0
                _STREAM_CONTENT_CAP = 4000
                _stream_finish_reason = None
                async for chunk in stream:
                    _chunk_usage = getattr(chunk, "usage", None)
                    if _chunk_usage is not None:
                        _stream_usage = _chunk_usage
                    if chunk.choices:
                        choice = chunk.choices[0]
                        delta = choice.delta
                        # Chain-of-thought deltas ride a separate field
                        # (provider-dependent name) and were previously
                        # dropped on the floor. Capture into the caller's
                        # sink when one is provided; the visible-content
                        # yield contract is untouched.
                        if reasoning_sink is not None:
                            _rdelta = self._reasoning_from_message(delta)
                            if _rdelta:
                                reasoning_sink.setdefault("deltas", []).append(_rdelta)
                        if hasattr(delta, 'content') and delta.content:
                            token_count += 1
                            if _stream_content_chars < _STREAM_CONTENT_CAP:
                                _stream_content_parts.append(delta.content)
                                _stream_content_chars += len(delta.content)
                            _tokens_yielded = True
                            state.visible_yielded = True
                            if reasoning_sink is not None:
                                reasoning_sink.setdefault(
                                    "served_route",
                                    (attempt_provider_id, model),
                                )
                            yield delta.content
                        # Capture the real finish_reason from the final chunk
                        # (OpenAI/compatible APIs populate it on the last choice).
                        fr = getattr(choice, "finish_reason", None)
                        if fr:
                            _stream_finish_reason = fr

                # An empty visible stream is a FAILED attempt, not a success.
                # Same contract the non-streaming path enforces for an empty
                # visible payload (_EmptyCompletionError): a provider that
                # streams no visible content — reasoning-only drift
                # (model_provenance logged openrouter/z-ai/glm-5.3-flash
                # resolving to qwen/qwen3.7-flash), an upstream that closes
                # the stream early, or a model that returned only
                # finish_reason chunks — must hand the turn to the next
                # ranked provider instead of being recorded healthy and
                # returning. The live 2026-09-10 incident: the silent stream
                # returned "success", the caller re-ran the SAME model on the
                # non-streaming path, and the turn (serialized with the
                # grounded-regeneration second call) overshot the frontend's
                # 120s axios budget — 128.7s / 196.5s / 245.5s / 392.4s
                # reply-generation times.
                if not _tokens_yielded:
                    _empty_detail = (
                        f"{attempt_provider_id}/{model} streamed no visible "
                        f"content (chunks={token_count}, "
                        f"finish_reason={_stream_finish_reason})"
                    )
                    logger.warning(f"[stream-empty] {_empty_detail}")
                    raise _EmptyCompletionError(_empty_detail)

                # Record successful completion
                if agent_execution and governance_enabled and db:
                    try:
                        agent_execution.status = "completed"
                        agent_execution.output_summary = f"Generated {token_count} tokens via {model} ({attempt_provider_id})"
                        agent_execution.completed_at = datetime.now()
                        db.commit()

                        # Record outcome for confidence scoring
                        from core.agent_governance_service import AgentGovernanceService
                        governance = AgentGovernanceService(db)
                        await governance.record_outcome(agent_id, success=True)

                        logger.info(f"Completed LLM stream execution {agent_execution.id} via {attempt_provider_id}")
                    except Exception as tracking_error:
                        logger.error(f"Failed to track LLM stream completion: {tracking_error}")

                # Phase 226.4-04: Record successful streaming API call for health monitoring
                latency_ms = (time.time() - request_start) * 1000
                # WHICH route actually produced this text. The caller reported
                # the REQUESTED pair, so a turn that fell back advertised the
                # primary it never used — observed live 2026-09-16: a reply
                # attributed to opencode-go/<model>, whose provider rejects
                # every completion with 401, while the text came from the
                # fallback route. Attribution must come from the attempt that
                # succeeded, not from the ranking that started the turn.
                self._last_used_model = model
                self._last_used_provider = attempt_provider_id
                self.health_monitor.record_call(attempt_provider_id, success=True, latency_ms=latency_ms)
                self._record_auth_success(attempt_provider_id, model)
                self._track_rate_usage(attempt_provider_id, output_tokens=token_count,
                                       model_id=model)
                self._track_llm_call(
                    provider=attempt_provider_id, model=model, success=True,
                    latency_ms=latency_ms, output_tokens=token_count,
                    fallback=attempt_provider_id != primary_provider,
                    fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                )

                # Learning-router outcome observation (streaming success).
                # Pass the accumulated content + real finish_reason so quality
                # assessment can detect truncation/refusal/empty on streams
                # (previously hardcoded "(streamed)"/"stop" masked all of these).
                await self._record_outcome_feedback(
                    model=model, provider_id=attempt_provider_id, task_type=task_type,
                    content="".join(_stream_content_parts),
                    finish_reason=_stream_finish_reason or "stop",
                    success=True, cost=None, latency_ms=latency_ms,
                    routing_result_id=stream_decision_id,
                )

                if token_count == 0:
                    # Zero VISIBLE chunks is a distinct outcome from a failed
                    # request: the provider answered (transport OK) but emitted
                    # no content — a reasoning model that spent its whole budget
                    # thinking, or an empty completion. The caller then pays for
                    # a full non-streaming regeneration, so say which shape it
                    # was instead of leaving "produced no tokens" unexplained.
                    logger.warning(
                        "stream for %s/%s finished with ZERO visible chunks "
                        "(finish_reason=%s); caller will fall back",
                        attempt_provider_id, model, _stream_finish_reason)

                # Durable settlement of THIS physical stream attempt. Stream
                # usage is not authoritative on this path, so the settlement
                # is explicit unknown liability (or 0.0 for a trusted
                # numeric-zero bound); the conservative reservation is never
                # silently released.
                self._settle_stream_attempt(
                    provider_id=attempt_provider_id,
                    model=model,
                    request_id=_stream_request_id,
                    attempt_id=_stream_attempt_id,
                    reserved_bound=_stream_attempt_bound,
                    agent_id=agent_id,
                    execution_id=execution_id,
                    usage=_stream_usage,
                )

                # Success! Return from the function
                return

            except Exception as e:
                last_error = e
                logger.warning(f"Streaming failed for {attempt_provider_id}/{model}: {e}")

                # Accounting refusal is not a provider failure: no hidden
                # fallback, no unauthorized spend.
                if isinstance(e, _AccountingBlockedError):
                    state.accounting_blocked = True
                    state.accounting_exceeded = (
                        state.accounting_exceeded
                        or _is_budget_exceeded_refusal(e))
                    break

                # Classify BEFORE deciding what to do next: a rejected
                # credential and an unsupported model look alike in a status
                # code and demand opposite responses.
                try:
                    self._record_attempt_failure(
                        attempt_provider_id, model, e,
                        status=getattr(getattr(e, "response", None),
                                       "status_code", None))
                except Exception as _cause_err:  # noqa: BLE001
                    logger.debug(f"failure classification skipped: {_cause_err}")

                # Mid-stream failure: the user already has partial output.
                # End the stream with what arrived — replaying the request on
                # a paid sibling, another provider, or the catalogue sweep
                # would duplicate visible content (Qwen Code: never retry
                # after the first chunk). This applies to ANY mid-stream
                # error, not only the inactivity timeout: a provider that
                # drops the connection after yielding text is the same
                # caller-visible situation.
                if _tokens_yielded:
                    logger.warning(
                        f"mid-stream failure on {attempt_provider_id}/{model} "
                        f"after {token_count} visible chunk(s) — keeping the "
                        f"partial answer, not replaying")
                    return

                # Phase 226.4-04: Record failed streaming API call for health monitoring
                try:
                    latency_ms = (time.time() - request_start) * 1000
                    self.health_monitor.record_call(attempt_provider_id, success=False, latency_ms=latency_ms,
                                                    connection_failure=(
                                                        "connection error" in str(e).lower()
                                                        or "refused" in str(e).lower()
                                                        or "unreachable" in str(e).lower()
                                                    ))
                    self._track_llm_call(
                        provider=attempt_provider_id, model=model, success=False,
                        latency_ms=latency_ms,
                        fallback=attempt_provider_id != primary_provider,
                        fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                        error=str(e)[:500],
                    )
                except Exception:                     pass  # Don't let health monitoring errors affect primary flow

                # Reasoning-only empty stream: the BUDGET failed, not the
                # provider. `finish_reason=length` with zero visible content
                # means hidden reasoning consumed max_tokens; the same model
                # answers fine with more room. Re-queue the same provider once
                # with the larger budget before falling through.
                if (
                    isinstance(e, _EmptyCompletionError)
                    and "finish_reason=length" in str(e)
                    and attempt_provider_id not in _empty_budget_retry_used
                ):
                    _empty_budget_retry_used.add(attempt_provider_id)
                    provider_order.append(attempt_provider_id)
                    logger.warning(
                        f"[stream-empty] retrying {attempt_provider_id}/{model} "
                        f"with max_tokens={_empty_stream_retry_max_tokens} "
                        f"(was {max_tokens})")
                    continue

                # Empty / inactive output survives the budget retry → this
                # pair is unusable right now. Bench it (P1.4) and record the
                # outcome so the learning router down-ranks it for this
                # workload too (P1.5).
                if isinstance(e, (_EmptyCompletionError, _StreamInactivityError)):
                    self._bench_model(attempt_provider_id, model)
                    try:
                        await self._record_outcome_feedback(
                            model=model, provider_id=attempt_provider_id,
                            task_type=task_type, content="",
                            finish_reason=(
                                "length" if "finish_reason=length" in str(e)
                                else "empty"),
                            # Zero-completion accounting (P2.4): an empty
                            # response carries no model cost — never let a dead
                            # completion pollute spend/quality feedback.
                            success=False, cost=0.0,
                            latency_ms=(time.time() - request_start) * 1000,
                            routing_result_id=stream_decision_id,
                        )
                    except Exception as _fb_err:  # noqa: BLE001
                        logger.debug(f"empty-stream feedback skipped: {_fb_err}")

                # Context-window / content-policy errors fail on EVERY provider
                # of this model — skip the rest of them and jump straight to the
                # model-level fallback (LiteLLM's context_window_fallbacks /
                # content_policy_fallbacks classes). P2.1/P2.2.
                if (fallback_models and not _tokens_yielded
                        and (_is_context_length_error(str(e))
                             or _is_content_policy_error(str(e)))):
                    logger.warning(
                        f"{attempt_provider_id}/{model} failed with a "
                        f"{'context-window' if _is_context_length_error(str(e)) else 'content-policy'}"
                        f" error — skipping same-model providers for the model fallback")
                    break

                # --- Self-healing autofix (rule-based, single attempt) ---
                # For repairable 4xx errors only. Retries the stream creation
                # with a patched body once before falling back to the next
                # provider. Heal is only attempted on the initial stream
                # creation failure (before any tokens were yielded), never
                # mid-stream.
                _heal_pair = (attempt_provider_id, model)
                if (not heal_attempted_stream
                        and not state.visible_yielded
                        and not state.self_heal_used):
                    heal_attempted_stream = True
                    state.self_heal_used.add(_heal_pair)
                    try:
                        from core.llm.routing.request_healer import get_request_healer
                        healer = get_request_healer()
                        heal_kwargs = {
                            "model": model,
                            "messages": messages,
                            "temperature": _required_temperature(
                                attempt_provider_id, model, temperature),
                            "max_tokens": max_tokens,
                            "stream": True,
                        }
                        heal_kwargs["messages"] = _local_qwen_stream_messages(
                            attempt_provider_id, model, heal_kwargs["messages"])
                        heal_result = healer.heal(e, heal_kwargs, attempt_provider_id, model)
                        if heal_result.patched_kwargs is not None:
                            _heal_messages = _local_qwen_stream_messages(
                                attempt_provider_id, model,
                                heal_result.patched_kwargs.get(
                                    "messages", heal_kwargs["messages"]))
                            heal_result.patched_kwargs["messages"] = _heal_messages
                            logger.info(
                                f"[SelfHeal-stream] retrying {attempt_provider_id}/{model} "
                                f"with patch={heal_result.rule} keys={heal_result.patched_keys}"
                            )
                            try:
                                state.mark_attempt(attempt_provider_id, model)
                                _heal_request_id, _heal_attempt_id = (
                                    state.next_attempt_id())
                                _heal_bound = self._admit_physical_attempt(
                                    request_id=_heal_request_id,
                                    attempt_id=_heal_attempt_id,
                                    provider_id=attempt_provider_id,
                                    model=model,
                                    messages=_heal_messages,
                                    max_output_tokens=(
                                        heal_result.patched_kwargs.get(
                                            "max_tokens") or max_tokens),
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    extra_kwargs={
                                        k: v for k, v in
                                        heal_result.patched_kwargs.items()
                                        if k not in ("messages", "model")
                                    },
                                )
                                stream = await client.chat.completions.create(
                                    **heal_result.patched_kwargs
                                )
                                logger.info(
                                    f"[SelfHeal-stream] retry SUCCEEDED for "
                                    f"{attempt_provider_id}/{model} (rule={heal_result.rule})"
                                )
                                # The patched stream succeeded — fall through to
                                # the normal streaming loop below by re-running
                                # the token iteration. We can't easily re-enter
                                # the try block, so yield from the patched stream
                                # inline and return on success.
                                token_count = 0
                                _stream_usage = None
                                _stream_content_parts = []
                                _stream_content_chars = 0
                                _STREAM_CONTENT_CAP = 4000
                                _stream_finish_reason = None
                                async for chunk in stream:
                                    _chunk_usage = getattr(chunk, "usage", None)
                                    if _chunk_usage is not None:
                                        _stream_usage = _chunk_usage
                                    if chunk.choices:
                                        choice = chunk.choices[0]
                                        delta = choice.delta
                                        if hasattr(delta, 'content') and delta.content:
                                            token_count += 1
                                            if _stream_content_chars < _STREAM_CONTENT_CAP:
                                                _stream_content_parts.append(delta.content)
                                                _stream_content_chars += len(delta.content)
                                            _tokens_yielded = True
                                            state.visible_yielded = True
                                            if reasoning_sink is not None:
                                                reasoning_sink.setdefault(
                                                    "served_route",
                                                    (attempt_provider_id, model),
                                                )
                                            yield delta.content
                                        if getattr(choice, 'finish_reason', None):
                                            _stream_finish_reason = choice.finish_reason
                                if not _tokens_yielded:
                                    raise _EmptyCompletionError(
                                        f"self-heal stream for "
                                        f"{attempt_provider_id}/{model} "
                                        f"produced no visible content")
                                latency_ms = (time.time() - request_start) * 1000
                                try:
                                    self.health_monitor.record_call(attempt_provider_id, success=True, latency_ms=latency_ms)
                                except Exception:
                                    pass
                                self._track_rate_usage(attempt_provider_id, output_tokens=token_count,
                                                       model_id=model)
                                self._track_llm_call(
                                    provider=attempt_provider_id, model=model, success=True,
                                    latency_ms=latency_ms, output_tokens=token_count,
                                    fallback=attempt_provider_id != primary_provider,
                                    fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                                )
                                await self._record_outcome_feedback(
                                    model=model, provider_id=attempt_provider_id, task_type=task_type,
                                    content="".join(_stream_content_parts),
                                    finish_reason=_stream_finish_reason or "stop",
                                    success=True, cost=None, latency_ms=latency_ms,
                                    routing_result_id=stream_decision_id,
                                )
                                self._settle_stream_attempt(
                                    provider_id=attempt_provider_id,
                                    model=model,
                                    request_id=_heal_request_id,
                                    attempt_id=_heal_attempt_id,
                                    reserved_bound=_heal_bound,
                                    agent_id=agent_id,
                                    execution_id=execution_id,
                                    usage=_stream_usage,
                                )
                                return
                            except _AccountingBlockedError:
                                raise
                            except Exception as retry_err:
                                logger.warning(
                                    f"[SelfHeal-stream] retry FAILED for "
                                    f"{attempt_provider_id}/{model}: {retry_err} "
                                    f"(rule={heal_result.rule})"
                                )
                                last_error = retry_err
                    except _AccountingBlockedError:
                        raise
                    except Exception:
                        logger.debug("[SelfHeal-stream] healer raised; skipping", exc_info=True)

                # --- OpenCode Go free-usage → paid retry (streaming) ---
                # Mirrors the non-streaming retry: a free-usage model
                # (gateway ID ends in "-free") draws from the account's FREE
                # allowance, which can be exhausted even with an ACTIVE
                # subscription — the gateway then answers CreditsError /
                # "Insufficient balance" while paid models would complete
                # fine. Re-issue the SAME streaming request on the paid
                # fallback model before falling back to the next provider.
                # Only when the failure happened BEFORE any token was
                # yielded — a mid-stream error must not duplicate content.
                _paid_pair = (attempt_provider_id, model)
                if (
                    not _tokens_yielded
                    and not state.visible_yielded
                    and _paid_pair not in state.paid_retry_used
                    and attempt_provider_id == "opencode-go"
                    and _is_opencode_free_model(model)
                    and _is_insufficient_balance_error(e)
                    and not _ranked_routes_only
                ):
                    paid_model = _opencode_paid_fallback_model(model)
                    _paid_policy = getattr(self, "provider_policy", None)
                    if (
                        paid_model
                        and paid_model != model
                        and (
                            _paid_policy is None
                            or _paid_policy.allows(
                                attempt_provider_id, paid_model)
                        )
                    ):
                        state.paid_retry_used.add(_paid_pair)
                        try:
                            retry_kwargs: Dict[str, Any] = {
                                "model": paid_model,
                                "messages": messages,
                                "temperature": _required_temperature(
                                    provider_id, paid_model, temperature),
                                "max_tokens": max_tokens,
                                "stream": True,
                            }
                            if extra_kwargs:
                                retry_kwargs.update(
                                    {k: v for k, v in extra_kwargs.items() if v is not None}
                                )
                            state.mark_attempt(attempt_provider_id, paid_model)
                            _paid_request_id, _paid_attempt_id = (
                                state.next_attempt_id())
                            _paid_bound = self._admit_physical_attempt(
                                request_id=_paid_request_id,
                                attempt_id=_paid_attempt_id,
                                provider_id=attempt_provider_id,
                                model=paid_model,
                                messages=messages,
                                max_output_tokens=(
                                    retry_kwargs.get("max_tokens")
                                    or _DEFAULT_COMPLETION_MAX_TOKENS),
                                agent_id=agent_id,
                                execution_id=execution_id,
                                extra_kwargs={
                                    k: v for k, v in retry_kwargs.items()
                                    if k not in ("messages", "model")
                                },
                            )
                            stream = await client.chat.completions.create(**retry_kwargs)
                            logger.info(
                                f"OpenCode Go free-model stream retry started on paid model "
                                f"{paid_model} (free {model} hit credit limit)"
                            )
                            token_count = 0
                            _stream_usage = None
                            _stream_content_parts = []
                            _stream_content_chars = 0
                            _STREAM_CONTENT_CAP = 4000
                            _stream_finish_reason = None
                            async for chunk in stream:
                                _chunk_usage = getattr(chunk, "usage", None)
                                if _chunk_usage is not None:
                                    _stream_usage = _chunk_usage
                                if chunk.choices:
                                    choice = chunk.choices[0]
                                    delta = choice.delta
                                    if hasattr(delta, 'content') and delta.content:
                                        token_count += 1
                                        if _stream_content_chars < _STREAM_CONTENT_CAP:
                                            _stream_content_parts.append(delta.content)
                                            _stream_content_chars += len(delta.content)
                                        _tokens_yielded = True
                                        state.visible_yielded = True
                                        if reasoning_sink is not None:
                                            reasoning_sink.setdefault(
                                                "served_route",
                                                (attempt_provider_id, paid_model),
                                            )
                                        yield delta.content
                                    if getattr(choice, 'finish_reason', None):
                                        _stream_finish_reason = choice.finish_reason
                            if not _tokens_yielded:
                                raise _EmptyCompletionError(
                                    f"paid retry stream for "
                                    f"{attempt_provider_id}/{paid_model} "
                                    f"produced no visible content")
                            latency_ms = (time.time() - request_start) * 1000
                            try:
                                self.health_monitor.record_call(attempt_provider_id, success=True, latency_ms=latency_ms)
                            except Exception:
                                pass
                            self._track_rate_usage(attempt_provider_id, output_tokens=token_count,
                                                   model_id=paid_model)
                            self._track_llm_call(
                                provider=attempt_provider_id, model=paid_model, success=True,
                                latency_ms=latency_ms, output_tokens=token_count,
                                fallback=attempt_provider_id != primary_provider,
                                fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                            )
                            await self._record_outcome_feedback(
                                model=paid_model, provider_id=attempt_provider_id, task_type=task_type,
                                content="".join(_stream_content_parts),
                                finish_reason=_stream_finish_reason or "stop",
                                success=True, cost=None, latency_ms=latency_ms,
                                routing_result_id=stream_decision_id,
                            )
                            self._settle_stream_attempt(
                                provider_id=attempt_provider_id,
                                model=paid_model,
                                request_id=_paid_request_id,
                                attempt_id=_paid_attempt_id,
                                reserved_bound=_paid_bound,
                                agent_id=agent_id,
                                execution_id=execution_id,
                                usage=_stream_usage,
                            )
                            return
                        except _AccountingBlockedError:
                            raise
                        except Exception as retry_err:
                            logger.warning(
                                f"OpenCode Go free-model stream retry FAILED on paid model "
                                f"{paid_model}: {retry_err}"
                            )
                            last_error = retry_err
                            # The paid attempt ran; attribute its failure to the
                            # paid route, not to the free route that failed
                            # before it. A visible partial is preserved by the
                            # request-owned state below.
                            try:
                                await self._record_outcome_feedback(
                                    model=paid_model,
                                    provider_id=attempt_provider_id,
                                    task_type=task_type,
                                    content="".join(_stream_content_parts),
                                    finish_reason=None,
                                    success=False, cost=None, latency_ms=0.0,
                                    exception=retry_err,
                                    routing_result_id=stream_decision_id,
                                )
                            except Exception as _paid_fb_err:  # noqa: BLE001
                                logger.debug(
                                    f"paid-retry failure feedback skipped: "
                                    f"{_paid_fb_err}")

                # Learning-router outcome observation (streaming failure).
                await self._record_outcome_feedback(
                    model=model, provider_id=attempt_provider_id, task_type=task_type,
                    content=None, finish_reason=None,
                    success=False, cost=None, latency_ms=0.0,
                    exception=e,
                    routing_result_id=stream_decision_id,
                )

                # A nested retry (self-heal or paid sibling) may have put
                # visible text on the wire before failing. The caller already
                # has that partial answer; no later provider or route may
                # append another completion to it.
                if state.visible_yielded:
                    logger.warning(
                        "visible partial already delivered for "
                        "%s/%s — stopping the request without replay",
                        attempt_provider_id, model)
                    break

                # If this is not the last provider, try the next one
                if attempt_provider_id != provider_order[-1]:
                    logger.info(f"Falling back to next provider...")
                    continue

                # This was the last provider, fall through to error handling
                break

        # Model-level fallback: every provider for THIS route failed. Try the
        # next ranked ROUTE before declaring the turn dead — the mature-gateway
        # behavior (LiteLLM model-group fallbacks, OpenRouter `models: []`).
        # Zero visible tokens reached the caller here (a mid-stream stall
        # returns above), so replaying on another route cannot duplicate output.
        #
        # The provider must travel with the model. Passing the ORIGINAL
        # ``provider_id`` here dispatched a model ranked for provider B to
        # provider A, which is why "provider fallback" could walk three
        # independent providers and fail on all of them: none of them was
        # asked for a model it serves.
        if state.visible_yielded:
            return

        # Accounting refusal is not a provider failure. Never replay an
        # unauthorized physical request on a ranked route or a catalogue
        # sweep: surface the bounded refusal instead.
        if state.accounting_blocked:
            logger.error(
                "accounting refusal for %s/%s — no route/sweep replay",
                provider_id, model)
            if state.accounting_exceeded:
                yield f"\n\n[Error: {_BUDGET_EXCEEDED_FEEDBACK}]"
            else:
                yield (
                    "\n\n[Error: LLM budget authorization is unavailable for "
                    "this request (unknown or invalid model price, or the budget "
                    "ledger could not be read). Check the model pricing and "
                    "budget configuration, then retry.]")
            return

        _next_routes = list(fallback_routes or [])
        if not _next_routes and fallback_models and not _ranked_routes_only:
            # Legacy shape: names only. The provider that serves them is not
            # recoverable, so route each name through the ranker's own
            # reconciliation rather than assuming the original provider.
            logger.debug(
                "stream fallback received model names without providers; "
                "resolving each name to a route")
            for _name in fallback_models:
                _route = self._route_for_model(_name)
                if _route:
                    _next_routes.append(_route)
        # The request-wide ledger, not just this frame's inputs: a ranked
        # route already attempted in an outer hop must not be re-issued.
        _next_routes = [
            (p, m) for p, m in _next_routes
            if (p, m) not in state.attempted_pairs
        ]
        if _next_routes:
            _next_provider, _next_model = _next_routes[0]
            logger.warning(
                f"all {len(provider_order)} provider(s) failed for "
                f"{provider_id}/{model} — falling back to ranked route "
                f"{_next_provider}/{_next_model}")
            async for _fb_tok in self.stream_completion(
                messages=messages,
                model=_next_model,
                provider_id=_next_provider,
                temperature=temperature,
                max_tokens=max_tokens,
                agent_id=agent_id,
                execution_id=execution_id,
                db=db,
                task_type=task_type,
                extra_kwargs=extra_kwargs,
                reasoning_sink=reasoning_sink,
                fallback_routes=_next_routes[1:],
                _allow_ladder_sweep=_allow_ladder_sweep,
                _request_state=state,
                **(
                    {
                        "estimated_tokens": estimated_tokens,
                        "_ranked_routes_only": True,
                    }
                    if _ranked_routes_only
                    else {}
                ),
            ):
                yield _fb_tok
            return

        # All providers failed — mark execution as failed and yield error.
        # #4 fix: wrap post-loop error path so CancelledError (client
        # disconnect, a BaseException) still cleans up the execution record.
        try:
            logger.error(f"All {len(provider_order)} providers failed for {model}. Last error: {last_error}")

            # LAST-RESORT LADDER SWEEP (2026-09-21): the caller's fallback
            # list was ranked BEFORE this turn's failures benched anything —
            # with two providers dying mid-turn (credits, auth), a 2-route
            # list is exhausted while a healthy provider three rungs down
            # was never tried (live: opencode CreditsError + openrouter 402
            # exhausted the ladder; deepseek served every other leg). The
            # sweep does NOT re-rank — ranking (BPC + the learning router)
            # is exactly what kept crowning dead rungs; instead it walks the
            # untried providers' catalog-served models directly, cooldown-
            # and client-checked, capped. The sweep is one-shot: a recursive
            # sweep would retry the same dead catalogue forever when every
            # served model fails.
            try:
                from core.llm.model_route_registry import (
                    get_provider_model_catalog,
                )

                _catalog = get_provider_model_catalog()
                _sweep: List[tuple] = []
                # One sweep per request, not one per recursive frame.
                _sweep_allowed = _allow_ladder_sweep and not state.sweep_consumed and not _ranked_routes_only
                if _sweep_allowed:
                    state.sweep_consumed = True
                for p in (self.clients.keys() if _sweep_allowed else ()):
                    if self._provider_cooldown_active(p):
                        continue
                    # A provider in provider_order may still be untried for
                    # ITS OWN models: the fan-out dispatches ONE fixed model
                    # across gateways, and a gateway skipped as unserved for
                    # that model (live: qwen3.8-flash skipped on deepseek)
                    # must not exclude the provider's healthy catalogue from
                    # the sweep. The DISCOVERED catalog is the authoritative
                    # served-set; the pricing-cache helper parses slash-names
                    # only and misses direct providers.
                    _served = sorted(_catalog.served(p) or [])
                    if not _served:
                        _served = self._provider_models_cached(p)
                    for m in _served[:2]:
                        # The request-wide ledger: never re-issue any pair
                        # that already reached transport in this request.
                        if (p, m) in state.attempted_pairs:
                            continue
                        # Sweep candidates are AUTOMATIC — the same gate as
                        # every other automatic candidate. The narrow
                        # known-unserved rule used here before let an
                        # undiscovered catalogue through to dispatch.
                        if not self._dispatch_catalog_admits(
                                p, m, None, operation="text"):
                            continue
                        _sweep.append((p, m))
                _sweep = _sweep[:4]
            except Exception as _sweep_err:  # noqa: BLE001 — best-effort
                logger.debug(f"last-resort ladder sweep skipped: {_sweep_err}")
                _sweep = []
            if _sweep:
                logger.warning(
                    "stream ladder exhausted the caller's fallbacks — one "
                    "catalog-driven sweep over untried healthy providers: %s",
                    ", ".join(f"{p}/{m_}" for p, m_ in _sweep))
                async for _fb_tok in self.stream_completion(
                    messages=messages,
                    model=_sweep[0][1],
                    provider_id=_sweep[0][0],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    agent_id=agent_id,
                    execution_id=execution_id,
                    db=db,
                    task_type=task_type,
                    extra_kwargs=extra_kwargs,
                    reasoning_sink=reasoning_sink,
                    fallback_routes=_sweep[1:],
                    _allow_ladder_sweep=False,
                    _request_state=state,
                ):
                    yield _fb_tok
                return

            if agent_execution and governance_enabled and db:
                try:
                    agent_execution.status = "failed"
                    agent_execution.error_message = f"All providers failed. Last: {str(last_error)}"
                    agent_execution.completed_at = datetime.now()
                    db.commit()

                    # Record failure for confidence scoring
                    from core.agent_governance_service import AgentGovernanceService
                    governance = AgentGovernanceService(db)
                    await governance.record_outcome(agent_id, success=False)

                except Exception as tracking_error:
                    logger.error(f"Failed to track LLM stream failure: {tracking_error}")

            # Yield final error message. A request whose ONLY admissible
            # pair(s) were already claimed by another live request never
            # reached transport: that is a retryable busy state, not an API
            # key/config failure. Any real transport attempt keeps the
            # original terminal text below.
            if state.claim_busy and not state.attempted_pairs:
                logger.warning(
                    "stream exhausted with zero provider attempts after a "
                    "model-attempt claim was held by another request — "
                    "reporting a retryable busy state")
                yield (
                    "\n\n[Error: All LLM providers are busy serving another "
                    "request. Please retry in a moment.]")
            else:
                yield "\n\n[Error: All LLM providers failed. Please check your API key configuration and try again.]"
        except BaseException:
            # Client disconnect / CancelledError: mark execution as failed.
            if agent_execution is not None and getattr(agent_execution, 'status', None) == "running":
                try:
                    agent_execution.status = "failed"
                    agent_execution.error_message = "Stream interrupted"
                    agent_execution.completed_at = datetime.now(timezone.utc)
                    db.commit()
                except Exception:
                    pass
            raise

    async def chat_completion(
        self,
        messages: List[Dict],
        model: str,
        provider_id: str,
        temperature: float = 0.7,
        max_tokens: int = 1000,
        task_type: Optional[str] = "chat",
        agent_id: Optional[str] = None,
        extra_kwargs: Optional[Dict[str, Any]] = None,
        _allow_ladder_sweep: bool = True,  # sweep recursion guard (internal)
        explicit_route: Optional[bool] = None,
        _settlement_request_id: Optional[str] = None,  # job identity (internal)
        _attempt_seq: Optional[List[int]] = None,  # shared physical counter
    ) -> Dict[str, Any]:
        """Non-streaming chat completion with fallback + self-heal (gateway).

        Mirrors ``stream_completion``'s fallback/heal shape but returns a full
        OpenAI-compatible completion dict instead of yielding tokens. The full
        message history is passed through untouched (no flattening) so
        multi-turn gateway callers (Claude Code, Hermes, OpenAI-SDK apps) get
        correct context.

        Args:
            messages: Chat messages in OpenAI format (full history).
            model: Model name.
            provider_id: Primary provider identifier.
            temperature: Sampling temperature.
            max_tokens: Maximum tokens to generate.
            task_type: Task type hint (for routing/feedback).
            agent_id: Optional agent ID for cost tracking.
            extra_kwargs: Extra kwargs forwarded to the provider (e.g. ``stop``).

        Returns:
            OpenAI-shaped completion dict with ``choices`` and ``usage``.

        Raises:
            GatewayBlockedError: Trial expired or budget exceeded.
            ValueError: No clients / no providers configured.
            AllProvidersFailedError: Every provider in the fallback chain failed.
        """
        if not self.async_clients and not self.clients:
            raise ValueError("No available providers. No clients initialized. Completion unavailable.")

        # Hard guards (mapped to 429 by the gateway).
        # FAIL CLOSED: if the budget/trial tracker is unavailable (DB error,
        # import failure, etc.) we cannot confirm the workspace is within
        # budget — block the request rather than silently allowing unbounded
        # spend. Previously this swallowed the tracker exception via
        # ``except Exception: pass``, disabling the only spend guard on the
        # gateway path.
        try:
            if llm_usage_tracker.is_budget_exceeded(self.workspace_id):
                raise GatewayBlockedError("budget_exceeded", "Budget exceeded")
        except GatewayBlockedError:
            raise
        except Exception as tracker_err:
            logger.error(
                f"Budget tracker unavailable for workspace {self.workspace_id}; "
                f"blocking request (fail-closed): {tracker_err}"
            )
            raise GatewayBlockedError(
                "budget_check_failed",
                "Unable to verify budget status. Please try again.",
            )
        trial_check = getattr(llm_usage_tracker, "is_trial_expired", None)
        if callable(trial_check):
            try:
                if trial_check(self.workspace_id):
                    raise GatewayBlockedError("trial_expired", "Trial expired")
            except GatewayBlockedError:
                raise
            except Exception as trial_err:
                logger.warning(
                    f"Trial check failed for workspace {self.workspace_id} "
                    f"(allowing — trial gate is advisory): {trial_err}"
                )

        provider_order = self._get_provider_fallback_order(provider_id)
        if not provider_order:
            raise ValueError(f"No available providers for completion. Requested: {provider_id}")

        last_error: Optional[Exception] = None
        prompt_str = ""
        for _m in reversed(messages):
            if isinstance(_m, dict) and _m.get("role") == "user":
                content = _m.get("content", "")
                prompt_str = content if isinstance(content, str) else str(content)
                break
        decision_id = self._stash_decision_features(prompt_str, task_type)
        if not _settlement_request_id:
            _settlement_request_id = str(decision_id or uuid.uuid4())
        if _attempt_seq is None:
            _attempt_seq = [0]
        _accounting_blocked = False
        _accounting_exceeded = False
        _request_has_image = _has_inline_image(messages)

        # P4 prompt-taint gate (shadow by default; GatewayBlockedError maps to
        # a 4xx by the gateway's error mapping).
        _taint_block = self._llm_taint_check(
            prompt_str, provider_id, model
        )
        if _taint_block:
            raise GatewayBlockedError("taint_blocked", _taint_block)

        base_kwargs: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if extra_kwargs:
            base_kwargs.update({k: v for k, v in extra_kwargs.items() if v is not None})

        primary_provider = provider_order[0] if provider_order else None
        for attempt_provider_id in provider_order:
            heal_attempted = False
            client = self.async_clients.get(attempt_provider_id)
            if not client:
                client = self.clients.get(attempt_provider_id)
            if not client:
                logger.warning(f"No client available for provider: {attempt_provider_id}")
                continue

            # Skip candidates that don't serve this model (same
            # catalogue rule as stream_completion, via the shared dispatch
            # gate). The requested primary is exempt ONLY when explicitly
            # named (operator override); an automatic primary is checked.
            if not self._dispatch_catalog_admits(
                    attempt_provider_id, model, provider_id,
                    operation="text", explicit_route=explicit_route):
                continue

            if self._model_cooldown_active(attempt_provider_id, model):
                logger.info(
                    "Skipping %s/%s: model cooldown active",
                    attempt_provider_id, model,
                )
                continue

            # Provider-scoped failure (rejected credential / exhausted quota):
            # a different model on the same provider fails identically, so stop
            # spending the request budget on it and keep the fallback moving.
            if self._provider_cooldown_active(attempt_provider_id):
                logger.info(
                    "Skipping provider %s for this attempt: %s",
                    attempt_provider_id,
                    self._provider_cooldown_state().get(
                        attempt_provider_id, {}).get("cause", "provider cooling down"))
                continue

            logger.info(f"Attempting completion with provider: {attempt_provider_id} (requested: {provider_id})")
            # TEMPERATURE-LOCKED pairs (OpenCode Go models announce their one
            # allowed value via their own 400): clamp instead of paying the
            # doomed request; the map records pairs discovered in-flight.
            _attempt_kwargs = base_kwargs
            _base_temperature = base_kwargs.get("temperature")
            if _base_temperature is not None:
                _attempt_temperature = _required_temperature(
                    attempt_provider_id, model, _base_temperature)
                if _attempt_temperature != _base_temperature:
                    _attempt_kwargs = {**base_kwargs,
                                       "temperature": _attempt_temperature}
            _attempt_kwargs = {
                **_attempt_kwargs,
                "model": _direct_api_model_name(attempt_provider_id, model),
            }
            _attempt_input_tokens = 0
            _attempt_output_tokens = 0
            _attempt_cost: Optional[float] = None
            try:
                request_start = datetime.now()
                _claim_holder = "structured:" + str(task_type or "?")
                _claim_token = self._claim_model_attempt(
                    attempt_provider_id, model, holder=_claim_holder)
                if not _claim_token:
                    logger.info(
                        "Skipping %s/%s: model attempt already in flight",
                        attempt_provider_id, model,
                    )
                    continue
                _attempt_seq[0] += 1
                _attempt_id = f"{_settlement_request_id}:{_attempt_seq[0]}"
                try:
                    _chat_reservation_bound = self._admit_physical_attempt(
                        request_id=_settlement_request_id,
                        attempt_id=_attempt_id,
                        provider_id=attempt_provider_id,
                        model=model,
                        messages=messages,
                        max_output_tokens=(
                            _attempt_kwargs.get("max_tokens")
                            or _DEFAULT_COMPLETION_MAX_TOKENS),
                        agent_id=agent_id,
                        extra_kwargs={
                            k: v for k, v in _attempt_kwargs.items()
                            if k not in ("messages", "model")
                        },
                    )
                except _AccountingBlockedError as _admit_err:
                    self._release_model_attempt(
                        attempt_provider_id, model, holder=_claim_holder,
                        token=_claim_token)
                    logger.error(
                        "Durable usage intent unavailable; refusing "
                        "completion dispatch of %s/%s",
                        attempt_provider_id, model)
                    # Accounting/scope failure must not trigger a hidden
                    # fallback to another provider/model.
                    _accounting_blocked = True
                    _accounting_exceeded = (
                        _accounting_exceeded
                        or _is_budget_exceeded_refusal(_admit_err))
                    break
                try:
                    response = await client.chat.completions.create(**_attempt_kwargs)
                finally:
                    self._release_model_attempt(
                        attempt_provider_id, model, holder=_claim_holder,
                        token=_claim_token)
                self._capture_echoed_model(response)
                latency_ms = (datetime.now() - request_start).total_seconds() * 1000.0

                choice = response.choices[0] if getattr(response, "choices", None) else None
                if not _completion_has_payload(choice):
                    _attempt_input_tokens, _attempt_output_tokens, _attempt_cost = (
                        self._record_provider_usage(
                            attempt_provider_id,
                            model,
                            response,
                            agent_id=agent_id,
                            complexity=self.analyze_query_complexity(
                                prompt_str, task_type),
                            request_id=_settlement_request_id,
                            attempt_id=_attempt_id,
                            known_free=(_chat_reservation_bound == 0.0),
                        )
                    )
                    self._bench_model(attempt_provider_id, model)
                    raise _EmptyCompletionError(
                        f"empty output: {attempt_provider_id}/{model} returned no completion payload"
                    )
                content, _, _ = _completion_payload(choice)
                content = content or ""
                finish_reason = _response_field(choice, "finish_reason") or "stop"
                self._clear_model_cooldown(attempt_provider_id, model)

                usage = _response_usage(response)
                prompt_tokens = _usage_value(usage, "prompt_tokens", "input_tokens")
                completion_tokens = _usage_value(
                    usage, "completion_tokens", "output_tokens")
                total_tokens = (prompt_tokens or 0) + (completion_tokens or 0)

                cost: Optional[float] = None
                try:
                    fetcher = get_pricing_fetcher()
                    cost = fetcher.estimate_cost(model, prompt_tokens or 0, completion_tokens or 0)
                    if cost is None:
                        cost = get_llm_cost(model, prompt_tokens or 0, completion_tokens or 0)
                except Exception as cost_err:
                    logger.warning(f"Could not attribute LLM cost: {cost_err}")
                else:
                    cost = _valid_cost(cost)
                    if cost is None and _chat_reservation_bound == 0.0:
                        # THIS attempt was admitted at an authoritative $0
                        # bound (verified free catalog route or explicit zero
                        # price). Settlement keeps that known-free contract
                        # instead of downgrading the same attempt to unknown.
                        # A paid bound (explicit price) never reaches here.
                        cost = 0.0
                    # Record even when the cost resolves to 0/None (unpriced
                    # model) — the budget guard enforces from recorded usage,
                    # so skipping would be unattributed spend. Only a FAILED
                    # resolution skips recording.
                    try:
                        llm_usage_tracker.record(
                            workspace_id=self.workspace_id,
                            provider=attempt_provider_id,
                            model=model,
                            input_tokens=prompt_tokens or 0,
                            output_tokens=completion_tokens or 0,
                            cost_usd=cost or 0.0,
                            savings_usd=0.0,
                            agent_id=agent_id,
                            complexity=str(getattr(self.analyze_query_complexity(prompt_str, task_type), "value", "moderate")),
                        )
                    except Exception as cost_err:
                        logger.warning(f"Could not record LLM usage: {cost_err}")
                    try:
                        from core.spend_aggregation_service import record_llm_usage

                        record_llm_usage(
                            provider_id=attempt_provider_id,
                            model_name=model,
                            prompt_tokens=prompt_tokens or 0,
                            completion_tokens=completion_tokens or 0,
                            # A multimodal attempt is unknown only when its
                            # price has no authoritative zero bound.
                            cost_usd=(
                                None if _image_cost_is_unknown(
                                    messages, _chat_reservation_bound, usage)
                                else cost),
                            agent_id=agent_id,
                            workspace_id=getattr(self, "workspace_id", None),
                            tenant_id=getattr(self, "tenant_id", None),
                            request_id=_settlement_request_id,
                            attempt_id=_attempt_id,
                        )
                    except Exception as settle_err:
                        logger.error(
                            "LLM durable usage settlement failed (%s)",
                            type(settle_err).__name__)

                self.health_monitor.record_call(attempt_provider_id, success=True, latency_ms=latency_ms)
                self._record_auth_success(attempt_provider_id, model)
                self._track_rate_usage(
                    attempt_provider_id,
                    input_tokens=prompt_tokens or 0,
                    output_tokens=completion_tokens or 0,
                    model_id=model,
                )
                self._track_llm_call(
                    provider=attempt_provider_id, model=model, success=True,
                    latency_ms=latency_ms,
                    input_tokens=prompt_tokens or 0,
                    output_tokens=completion_tokens or 0,
                    fallback=attempt_provider_id != primary_provider,
                    fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                )
                await self._record_outcome_feedback(
                    model=model, provider_id=attempt_provider_id, task_type=task_type,
                    content=content, finish_reason=finish_reason,
                    success=True, cost=cost, latency_ms=latency_ms,
                    routing_result_id=decision_id,
                )
                self._last_used_model = model
                self._last_used_provider = attempt_provider_id

                return {
                    "id": f"chatcmpl_atom_{uuid.uuid4().hex}",
                    "object": "chat.completion",
                    "created": int(datetime.now().timestamp()),
                    "model": model,
                    "provider": attempt_provider_id,
                    "choices": [
                        {
                            "index": 0,
                            "message": _completion_message_dict(choice),
                            "finish_reason": finish_reason,
                            "logprobs": None,
                        }
                    ],
                    "usage": {
                        "prompt_tokens": prompt_tokens or 0,
                        "completion_tokens": completion_tokens or 0,
                        "total_tokens": total_tokens,
                    },
                }

            except Exception as e:
                if isinstance(e, _AccountingBlockedError):
                    _accounting_blocked = True
                    _accounting_exceeded = (
                        _accounting_exceeded
                        or _is_budget_exceeded_refusal(e))
                    break
                if isinstance(e, _EmptyCompletionError):
                    self._bench_model(attempt_provider_id, model)
                last_error = e
                logger.warning(f"Completion failed for {attempt_provider_id}/{model}: {e}")
                # TEMPERATURE-LOCKED recovery (OpenCode Go, 2026-09-21):
                # "invalid temperature: only 1 is allowed for this model" is
                # a request-shape rejection, not a provider failure — memoize
                # the pair and retry ONCE at temperature=1 before the ladder
                # moves on. Same contract as the structured path's arm.
                if ("invalid temperature" in str(e).lower()
                        and f"{attempt_provider_id}/{model}" not in _MODEL_TEMPERATURE):
                    _locked_value = _parse_locked_temperature(str(e))
                    _MODEL_TEMPERATURE[f"{attempt_provider_id}/{model}"] = (
                        _locked_value)
                    logger.warning(
                        f"{attempt_provider_id}/{model} locks temperature to "
                        f"{_locked_value} — retrying once and memoizing the "
                        f"pair")
                    _save_pair_memos()
                    _retry_at_1 = {
                        **base_kwargs,
                        "temperature": _locked_value,
                        "model": _direct_api_model_name(attempt_provider_id, model),
                    }
                    try:
                        _attempt_seq[0] += 1
                        _t1_attempt_id = (
                            f"{_settlement_request_id}:{_attempt_seq[0]}")
                        _t1_bound = self._admit_physical_attempt(
                            request_id=_settlement_request_id,
                            attempt_id=_t1_attempt_id,
                            provider_id=attempt_provider_id,
                            model=model,
                            messages=messages,
                            max_output_tokens=(
                                _retry_at_1.get("max_tokens")
                                or _DEFAULT_COMPLETION_MAX_TOKENS),
                            agent_id=agent_id,
                            extra_kwargs={
                                k: v for k, v in _retry_at_1.items()
                                if k not in ("messages", "model")
                            },
                        )
                        response = await client.chat.completions.create(
                            **_retry_at_1)
                        _choice = (response.choices[0]
                                   if getattr(response, "choices", None)
                                   else None)
                        if not _completion_has_payload(_choice):
                            self._bench_model(attempt_provider_id, model)
                            raise _EmptyCompletionError(
                                f"temperature retry on {model} returned no completion payload"
                            )
                        self._settle_physical_response(
                            provider_id=attempt_provider_id,
                            model=model,
                            response=response,
                            request_id=_settlement_request_id,
                            attempt_id=_t1_attempt_id,
                            agent_id=agent_id,
                            unknown=_image_cost_is_unknown(
                                messages, _t1_bound, _response_usage(response)),
                            known_free=(_t1_bound == 0.0),
                        )
                        self._clear_model_cooldown(attempt_provider_id, model)
                        last_error = None
                        self._last_used_model = model
                        self._last_used_provider = attempt_provider_id
                        _usage = getattr(response, "usage", None)
                        return {
                            "id": f"chatcmpl_atom_{uuid.uuid4().hex}",
                            "object": "chat.completion",
                            "created": int(datetime.now().timestamp()),
                            "model": model,
                            "provider": attempt_provider_id,
                            "choices": [
                                {
                                    "index": 0,
                                    "message": _completion_message_dict(_choice),
                                    "finish_reason": (
                                        _response_field(_choice, "finish_reason")
                                        or "stop"),
                                    "logprobs": None,
                                }
                            ],
                            "usage": {
                                "prompt_tokens": getattr(_usage, "prompt_tokens", 0) or 0,
                                "completion_tokens": getattr(_usage, "completion_tokens", 0) or 0,
                                "total_tokens": getattr(_usage, "total_tokens", 0) or 0,
                            },
                        }
                    except _AccountingBlockedError:
                        raise
                    except Exception as _t1_err:
                        logger.warning(
                            f"temperature=1 retry also failed: {_t1_err}")
                try:
                    self._record_attempt_failure(
                        attempt_provider_id, model, e,
                        status=getattr(getattr(e, "response", None),
                                       "status_code", None),
                        empty_output=isinstance(e, _EmptyCompletionError))
                except Exception as _cause_err:  # noqa: BLE001
                    logger.debug(f"failure classification skipped: {_cause_err}")
                try:
                    latency_ms = (datetime.now() - request_start).total_seconds() * 1000.0
                    self.health_monitor.record_call(attempt_provider_id, success=False, latency_ms=latency_ms,
                                                    connection_failure=(
                                                        "connection error" in str(e).lower()
                                                        or "refused" in str(e).lower()
                                                        or "unreachable" in str(e).lower()
                                                    ))
                    self._track_llm_call(
                        provider=attempt_provider_id, model=model, success=False,
                        latency_ms=latency_ms,
                        input_tokens=_attempt_input_tokens,
                        output_tokens=_attempt_output_tokens,
                        fallback=attempt_provider_id != primary_provider,
                        fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                        error=(
                            f"empty_output: {e}"
                            if isinstance(e, _EmptyCompletionError)
                            else str(e)
                        )[:500],
                    )
                except Exception:
                    pass

                # --- Self-healing autofix (rule-based, single attempt) ---
                if not heal_attempted:
                    heal_attempted = True
                    try:
                        from core.llm.routing.request_healer import get_request_healer
                        healer = get_request_healer()
                        heal_result = healer.heal(e, dict(base_kwargs), attempt_provider_id, model)
                        if heal_result.patched_kwargs is not None:
                            logger.info(
                                f"[SelfHeal] retrying {attempt_provider_id}/{model} "
                                f"with patch={heal_result.rule} keys={heal_result.patched_keys}"
                            )
                            try:
                                healed_kwargs = {
                                    **heal_result.patched_kwargs,
                                    "model": _direct_api_model_name(
                                        attempt_provider_id, model),
                                }
                                _attempt_seq[0] += 1
                                _heal_attempt_id = (
                                    f"{_settlement_request_id}:"
                                    f"{_attempt_seq[0]}")
                                _chat_heal_bound = self._admit_physical_attempt(
                                    request_id=_settlement_request_id,
                                    attempt_id=_heal_attempt_id,
                                    provider_id=attempt_provider_id,
                                    model=model,
                                    messages=messages,
                                    max_output_tokens=(
                                        healed_kwargs.get("max_tokens")
                                        or _DEFAULT_COMPLETION_MAX_TOKENS),
                                    agent_id=agent_id,
                                    extra_kwargs={
                                        k: v for k, v in healed_kwargs.items()
                                        if k not in ("messages", "model")
                                    },
                                )
                                healed_response = await client.chat.completions.create(**healed_kwargs)
                                self._capture_echoed_model(healed_response)
                                healed_choice = healed_response.choices[0] if getattr(healed_response, "choices", None) else None
                                if not _completion_has_payload(healed_choice):
                                    self._bench_model(attempt_provider_id, model)
                                    raise _EmptyCompletionError(
                                        f"healed retry on {model} returned no completion payload"
                                    )
                                healed_content, _, _ = _completion_payload(healed_choice)
                                healed_content = healed_content or ""
                                healed_finish = _response_field(healed_choice, "finish_reason") or "stop"
                                self._clear_model_cooldown(attempt_provider_id, model)
                                healed_usage = getattr(healed_response, "usage", None)
                                hp = getattr(healed_usage, "prompt_tokens", 0) if healed_usage else 0
                                hc = getattr(healed_usage, "completion_tokens", 0) if healed_usage else 0
                                try:
                                    heal_cost = get_pricing_fetcher().estimate_cost(model, hp, hc)
                                except Exception:
                                    heal_cost = None
                                self.health_monitor.record_call(attempt_provider_id, success=True, latency_ms=0.0)
                                self._record_auth_success(attempt_provider_id, model)
                                self._track_rate_usage(attempt_provider_id, input_tokens=hp, output_tokens=hc,
                                                       model_id=model)
                                self._track_llm_call(
                                    provider=attempt_provider_id, model=model, success=True,
                                    latency_ms=(datetime.now() - request_start).total_seconds() * 1000.0,
                                    input_tokens=hp, output_tokens=hc,
                                    fallback=attempt_provider_id != primary_provider,
                                    fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                                )
                                await self._record_outcome_feedback(
                                    model=model, provider_id=attempt_provider_id, task_type=task_type,
                                    content=healed_content, finish_reason=healed_finish,
                                    success=True, cost=heal_cost, latency_ms=0.0,
                                    routing_result_id=decision_id,
                                )
                                self._settle_physical_response(
                                    provider_id=attempt_provider_id,
                                    model=model,
                                    response=healed_response,
                                    request_id=_settlement_request_id,
                                    attempt_id=_heal_attempt_id,
                                    agent_id=agent_id,
                                    unknown=_image_cost_is_unknown(
                                        messages, _chat_heal_bound, _response_usage(healed_response)),
                                    known_free=(_chat_heal_bound == 0.0),
                                )
                                self._last_used_model = model
                                self._last_used_provider = attempt_provider_id
                                return {
                                    "id": f"chatcmpl_atom_{uuid.uuid4().hex}",
                                    "object": "chat.completion",
                                    "created": int(datetime.now().timestamp()),
                                    "model": model,
                                    "provider": attempt_provider_id,
                                    "choices": [
                                        {
                                            "index": 0,
                                            "message": _completion_message_dict(healed_choice),
                                            "finish_reason": healed_finish,
                                            "logprobs": None,
                                        }
                                    ],
                                    "usage": {
                                        "prompt_tokens": hp,
                                        "completion_tokens": hc,
                                        "total_tokens": hp + hc,
                                    },
                                }
                            except _AccountingBlockedError:
                                raise
                            except Exception as retry_err:
                                logger.warning(
                                    f"[SelfHeal] retry FAILED for {attempt_provider_id}/{model}: {retry_err} "
                                    f"(rule={heal_result.rule})"
                                )
                                last_error = retry_err
                    except _AccountingBlockedError:
                        raise
                    except Exception:
                        logger.debug("[SelfHeal] healer raised; skipping", exc_info=True)

                # --- OpenCode Go free-usage → paid retry ---
                # Mirrors generate_response/stream_completion: a free-usage
                # model (gateway ID ends in "-free") draws from the account's
                # FREE allowance, which can be exhausted even with an ACTIVE
                # subscription — the gateway then answers CreditsError /
                # "Insufficient balance" while paid models would complete
                # fine. Re-issue the SAME request on the subscription-paid
                # fallback model before falling back to the next provider.
                # The gateway path (chat_completion backs the inbound LLM
                # Gateway and workflow engine) previously lacked this retry
                # entirely, so free-tier exhaustion surfaced as hard failures.
                if (
                    attempt_provider_id == "opencode-go"
                    and _is_opencode_free_model(model)
                    and _is_insufficient_balance_error(e)
                ):
                    paid_model = _opencode_paid_fallback_model(model)
                    _paid_policy = getattr(self, "provider_policy", None)
                    if (
                        paid_model
                        and paid_model != model
                        and (
                            _paid_policy is None
                            or _paid_policy.allows(
                                attempt_provider_id, paid_model)
                        )
                    ):
                        try:
                            retry_kwargs: Dict[str, Any] = {
                                k: v for k, v in base_kwargs.items() if k != "model"
                            }
                            retry_kwargs["model"] = paid_model
                            _attempt_seq[0] += 1
                            _paid_attempt_id = (
                                f"{_settlement_request_id}:"
                                f"{_attempt_seq[0]}")
                            _chat_paid_bound = self._admit_physical_attempt(
                                request_id=_settlement_request_id,
                                attempt_id=_paid_attempt_id,
                                provider_id=attempt_provider_id,
                                model=paid_model,
                                messages=messages,
                                max_output_tokens=(
                                    retry_kwargs.get("max_tokens")
                                    or _DEFAULT_COMPLETION_MAX_TOKENS),
                                agent_id=agent_id,
                                extra_kwargs={
                                    k: v for k, v in retry_kwargs.items()
                                    if k not in ("messages", "model")
                                },
                            )
                            paid_response = await client.chat.completions.create(**retry_kwargs)
                            self._capture_echoed_model(paid_response)
                            p_choice = (
                                paid_response.choices[0]
                                if getattr(paid_response, "choices", None)
                                else None
                            )
                            if not _completion_has_payload(p_choice):
                                self._bench_model(attempt_provider_id, paid_model)
                                raise _EmptyCompletionError(
                                    f"paid retry on {paid_model} returned no completion payload"
                                )
                            p_content, _, _ = _completion_payload(p_choice)
                            p_content = p_content or ""
                            p_finish = _response_field(p_choice, "finish_reason") or "stop"
                            self._clear_model_cooldown(attempt_provider_id, paid_model)
                            p_usage = getattr(paid_response, "usage", None)
                            pp = getattr(p_usage, "prompt_tokens", 0) if p_usage else 0
                            pc = getattr(p_usage, "completion_tokens", 0) if p_usage else 0
                            latency_ms = (datetime.now() - request_start).total_seconds() * 1000.0
                            self.health_monitor.record_call(attempt_provider_id, success=True, latency_ms=latency_ms)
                            self._record_auth_success(attempt_provider_id, paid_model)
                            self._track_rate_usage(
                                attempt_provider_id,
                                input_tokens=pp,
                                output_tokens=pc,
                                model_id=paid_model,
                            )
                            self._track_llm_call(
                                provider=attempt_provider_id, model=paid_model, success=True,
                                latency_ms=latency_ms, input_tokens=pp, output_tokens=pc,
                                fallback=attempt_provider_id != primary_provider,
                                fallback_provider=primary_provider if attempt_provider_id != primary_provider else None,
                            )
                            # Usage attribution: the gateway enforces budgets
                            # from recorded usage — an unattributed retry would
                            # be unbounded spend on this path. Record even when
                            # the cost resolves to 0/None (unpriced model);
                            # only a FAILED resolution skips recording.
                            paid_cost: Optional[float] = None
                            try:
                                fetcher = get_pricing_fetcher()
                                paid_cost = fetcher.estimate_cost(paid_model, pp or 0, pc or 0)
                                if paid_cost is None:
                                    paid_cost = get_llm_cost(paid_model, pp or 0, pc or 0)
                            except Exception as cost_err:
                                logger.warning(f"Could not attribute LLM cost: {cost_err}")
                            else:
                                try:
                                    llm_usage_tracker.record(
                                        workspace_id=self.workspace_id,
                                        provider=attempt_provider_id,
                                        model=paid_model,
                                        input_tokens=pp or 0,
                                        output_tokens=pc or 0,
                                        cost_usd=paid_cost or 0.0,
                                        savings_usd=0.0,
                                        agent_id=agent_id,
                                        complexity=str(getattr(self.analyze_query_complexity(prompt_str, task_type), "value", "moderate")),
                                    )
                                except Exception as cost_err:
                                    logger.warning(f"Could not record LLM usage: {cost_err}")
                            await self._record_outcome_feedback(
                                model=paid_model, provider_id=attempt_provider_id, task_type=task_type,
                                content=p_content, finish_reason=p_finish,
                                success=True, cost=paid_cost, latency_ms=latency_ms,
                                routing_result_id=decision_id,
                            )
                            self._settle_physical_response(
                                provider_id=attempt_provider_id,
                                model=paid_model,
                                response=paid_response,
                                request_id=_settlement_request_id,
                                attempt_id=_paid_attempt_id,
                                agent_id=agent_id,
                                unknown=_image_cost_is_unknown(
                                    messages, _chat_paid_bound, _response_usage(paid_response)),
                                known_free=(_chat_paid_bound == 0.0),
                            )
                            self._last_used_model = paid_model
                            self._last_used_provider = attempt_provider_id
                            logger.info(
                                f"OpenCode Go free-model retry SUCCEEDED on paid model "
                                f"{paid_model} (free {model} hit credit limit)"
                            )
                            return {
                                "id": f"chatcmpl_atom_{uuid.uuid4().hex}",
                                "object": "chat.completion",
                                "created": int(datetime.now().timestamp()),
                                "model": paid_model,
                                "provider": attempt_provider_id,
                                "choices": [
                                    {
                                        "index": 0,
                                        "message": _completion_message_dict(p_choice),
                                        "finish_reason": p_finish,
                                        "logprobs": None,
                                    }
                                ],
                                "usage": {
                                    "prompt_tokens": pp or 0,
                                    "completion_tokens": pc or 0,
                                    "total_tokens": (pp or 0) + (pc or 0),
                                },
                            }
                        except _AccountingBlockedError:
                            raise
                        except Exception as paid_err:
                            logger.warning(
                                f"OpenCode Go paid retry FAILED for {paid_model}: {paid_err}"
                            )
                            last_error = paid_err

                _empty_output = isinstance(e, _EmptyCompletionError)
                await self._record_outcome_feedback(
                    model=model, provider_id=attempt_provider_id, task_type=task_type,
                    content="" if _empty_output else None,
                    finish_reason="empty_output" if _empty_output else None,
                    success=False,
                    cost=_attempt_cost if _empty_output else None,
                    latency_ms=latency_ms,
                    exception=e,
                    schema_error=False,
                    routing_result_id=decision_id,
                )

        # LAST-RESORT SWEEP (2026-09-21): provider_order was computed before
        # this turn's failures benched anything. When every rung in it is
        # dead, walk the untried providers' catalog-served models directly
        # (no re-ranking — BPC + the learning router were what kept dead
        # rungs on top). One pass, no nested sweeps.
        if _allow_ladder_sweep and not _accounting_blocked:
            try:
                from core.llm.model_route_registry import (
                    get_provider_model_catalog,
                )

                _catalog = get_provider_model_catalog()
                _sweep: List[tuple] = []
                for p in self.clients.keys():
                    if self._provider_cooldown_active(p):
                        continue
                    # same rule as stream_completion: provider_order members
                    # are tried for the FIXED model only; their own served
                    # models remain sweep candidates
                    _served = sorted(_catalog.served(p) or [])
                    if not _served:
                        _served = self._provider_models_cached(p)
                    for m in _served[:2]:
                        # Never re-issue the exact pair that just failed —
                        # that is the route the caller already exhausted.
                        if (p, m) == (provider_id, model):
                            continue
                        if (
                            not self._ranked_model_is_known_unserved(p, m)
                            and not self._model_cooldown_active(p, m)
                        ):
                            _sweep.append((p, m))
                _sweep = _sweep[:4]
            except Exception as _sweep_err:  # noqa: BLE001 — best-effort
                logger.debug(f"chat ladder sweep skipped: {_sweep_err}")
                _sweep = []
            for _p, _m in _sweep:
                logger.warning(
                    "chat ladder exhausted — catalog-driven sweep trying "
                    "%s/%s", _p, _m)
                try:
                    return await self.chat_completion(
                        messages=messages, model=_m, provider_id=_p,
                        temperature=temperature, max_tokens=max_tokens,
                        task_type=task_type, agent_id=agent_id,
                        extra_kwargs=extra_kwargs, _allow_ladder_sweep=False,
                        _settlement_request_id=_settlement_request_id,
                        _attempt_seq=_attempt_seq,
                    )
                except _AccountingBlockedError:
                    raise
                except GatewayBlockedError:
                    raise
                except Exception as _sweep_call_err:
                    last_error = _sweep_call_err

        if _accounting_blocked:
            if _accounting_exceeded:
                raise GatewayBlockedError(
                    "budget_exceeded", _BUDGET_EXCEEDED_FEEDBACK
                )
            raise AllProvidersFailedError(
                "LLM budget authorization is unavailable for this request "
                "(unknown or invalid model price, or the budget ledger could "
                "not be read). No provider was dispatched without an "
                "authorized bound."
            ) from last_error

        raise AllProvidersFailedError(
            f"All {len(provider_order)} providers failed for {model}. Last error: {last_error}"
        )

    def _admit_embedding_attempt(
        self,
        *,
        provider: str,
        model: str,
        texts: List[str],
        agent_id: Optional[str] = None,
    ) -> tuple:
        """Durable pre-dispatch admission for ONE physical embedding call.

        Embeddings are an input-only charge: the output quantity is genuinely
        zero, so an absent output rate is unused basis rather than a missing
        price. The same TokenUsage ledger/admission adapter as every other
        physical attempt is used; unknown/invalid input pricing still refuses
        under hard_stop. One physical SDK call owns one attempt id.
        """
        request_id = f"embedding-{uuid.uuid4().hex}"
        attempt_id = f"{request_id}:1"
        bound = self._estimate_reservation_bound(
            provider, model, list(texts or [""]), 0,
            output_token_quantity=0)
        try:
            from core.spend_aggregation_service import begin_llm_usage

            begin_llm_usage(
                provider_id=provider,
                model_name=model,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=getattr(self, "tenant_id", None),
                request_id=request_id,
                attempt_id=attempt_id,
                reserved_cost_usd=bound,
                enforce_budget=True,
            )
        except Exception as intent_err:
            raise _AccountingBlockedError(
                f"embedding admission refused for {provider}/{model} "
                f"({type(intent_err).__name__})") from intent_err
        return request_id, attempt_id, bound

    def _settle_embedding_response(
        self,
        *,
        provider: str,
        model: str,
        response: Any,
        request_id: str,
        attempt_id: str,
        reserved_bound: Optional[float],
        agent_id: Optional[str] = None,
    ) -> None:
        """Exact settlement of one embedding response.

        Provider usage (prompt/input tokens) is authoritative when present;
        cost is the configured input-only price when usable. Absent usage
        stays explicit unknown liability (reservation retained) — never a
        fabricated zero. A genuine numeric-zero bound remains free.
        """
        tokens = 0
        cost: Optional[float] = None
        usage_tokens = None
        usage = _response_field(response, "usage")
        if usage is not None:
            present = False
            if isinstance(usage, dict):
                present = usage.get("prompt_tokens") is not None or (
                    usage.get("input_tokens") is not None)
            else:
                present = (getattr(usage, "prompt_tokens", None) is not None
                           or getattr(usage, "input_tokens", None) is not None)
            if present:
                usage_tokens = _usage_value(
                    usage, "prompt_tokens", "input_tokens")
        if usage_tokens is None:
            # Cohere reports billed input tokens under meta.billed_units
            # rather than a usage object; consume it when present.
            meta = _response_field(response, "meta")
            billed = _response_field(meta, "billed_units") if meta else None
            billed_tokens = _response_field(billed, "input_tokens") if billed else None
            if billed_tokens is not None:
                try:
                    billed_value = int(billed_tokens)
                except (TypeError, ValueError):
                    billed_value = None
                if billed_value is not None and billed_value >= 0:
                    usage_tokens = billed_value
        if usage_tokens is not None:
            tokens = usage_tokens
            try:
                fetcher = get_pricing_fetcher()
                cost = fetcher.estimate_cost(model, tokens, 0)
                if cost is None:
                    cost = get_llm_cost(model, tokens, 0)
            except Exception:
                cost = None
            cost = _valid_cost(cost)
        if reserved_bound == 0.0:
            cost = 0.0
        try:
            from core.spend_aggregation_service import record_llm_usage

            record_llm_usage(
                provider_id=provider,
                model_name=model,
                prompt_tokens=tokens,
                completion_tokens=0,
                cost_usd=cost,
                agent_id=agent_id,
                workspace_id=getattr(self, "workspace_id", None),
                tenant_id=getattr(self, "tenant_id", None),
                request_id=request_id,
                attempt_id=attempt_id,
            )
        except Exception as settle_err:
            logger.error(
                "LLM embedding settlement failed (%s)",
                type(settle_err).__name__)

    async def generate_embedding(
        self,
        text: str,
        model: str,
        provider: str = "openai"
    ) -> List[float]:
        """
        Generate embedding vector for a single text string using managed clients.
        
        Args:
            text: Text to embed
            model: Model identifier
            provider: Provider identifier ("openai" or "cohere")
            
        Returns:
            List of floats representing the embedding vector
        """
        if _local_only_blocks_provider(
                provider, getattr(self, "_local_routes", None)):
            raise ValueError(
                f"Local-only mode blocks {provider}/{model}; text was not "
                "sent for embedding.")
        policy = getattr(self, "provider_policy", None)
        if policy is not None and not policy.allows(provider, model):
            raise ValueError(
                f"Provider policy excludes {provider}/{model}; text was not "
                "sent for embedding.")
        client = self.async_clients.get(provider) or self.clients.get(provider)
        if not client:
            raise ValueError(f"No client available for provider: {provider}")

        logger.info(f"Attempting embedding with provider: {provider} (model: {model})")

        _embed_request_id, _embed_attempt_id, _embed_bound = (
            self._admit_embedding_attempt(
                provider=provider, model=model, texts=[text]))
        try:
            if provider == "openai":
                response = await client.embeddings.create(model=model, input=text)
                self._settle_embedding_response(
                    provider=provider, model=model, response=response,
                    request_id=_embed_request_id,
                    attempt_id=_embed_attempt_id,
                    reserved_bound=_embed_bound)
                return response.data[0].embedding
            elif provider == "cohere":
                # Cohere async client uses .embed()
                response = await client.embed(texts=[text], model=model, input_type="search_document")
                self._settle_embedding_response(
                    provider=provider, model=model, response=response,
                    request_id=_embed_request_id,
                    attempt_id=_embed_attempt_id,
                    reserved_bound=_embed_bound)
                return response.embeddings[0]
            else:
                raise ValueError(f"Provider {provider} does not support embeddings via BYOKHandler yet.")
        except _AccountingBlockedError:
            raise
        except Exception as e:
            logger.error(f"Embedding generation failed for {provider}: {e}")
            raise

    async def generate_embeddings_batch(
        self,
        texts: List[str],
        model: str,
        provider: str = "openai",
        *,
        agent_id: Optional[str] = None,
    ) -> List[List[float]]:
        """
        Generate embeddings for multiple texts in batch using managed clients.
        """
        if _local_only_blocks_provider(
                provider, getattr(self, "_local_routes", None)):
            raise ValueError(
                f"Local-only mode blocks {provider}/{model}; text was not "
                "sent for embedding.")
        policy = getattr(self, "provider_policy", None)
        if policy is not None and not policy.allows(provider, model):
            raise ValueError(
                f"Provider policy excludes {provider}/{model}; text was not "
                "sent for embedding.")
        client = self.async_clients.get(provider) or self.clients.get(provider)
        if not client:
            raise ValueError(f"No client available for provider: {provider}")

        logger.info(f"Attempting batch embedding with provider: {provider} (model: {model}, count: {len(texts)})")

        # Attribution does not authorize a call or change reservation identity.
        attribution = {"agent_id": agent_id} if agent_id is not None else {}
        _embed_request_id, _embed_attempt_id, _embed_bound = (
            self._admit_embedding_attempt(
                provider=provider, model=model, texts=list(texts), **attribution))
        try:
            if provider == "openai":
                response = await client.embeddings.create(model=model, input=texts)
                self._settle_embedding_response(
                    provider=provider, model=model, response=response,
                    request_id=_embed_request_id,
                    attempt_id=_embed_attempt_id,
                    reserved_bound=_embed_bound, **attribution)
                return [item.embedding for item in response.data]
            elif provider == "cohere":
                response = await client.embed(texts=texts, model=model, input_type="search_document")
                self._settle_embedding_response(
                    provider=provider, model=model, response=response,
                    request_id=_embed_request_id,
                    attempt_id=_embed_attempt_id,
                    reserved_bound=_embed_bound, **attribution)
                return [emb for emb in response.embeddings]
            else:
                raise ValueError(f"Provider {provider} does not support batch embeddings via BYOKHandler yet.")
        except _AccountingBlockedError:
            raise
        except Exception as e:
            logger.error(f"Batch embedding generation failed for {provider}: {e}")
            raise

    def classify_cognitive_tier(self, prompt: str, task_type: Optional[str] = None) -> CognitiveTier:
        """
        Classify a query into a cognitive tier using the 5-tier system.

        Phase 68: Wrapper method for CognitiveClassifier to enable easy cognitive
        tier classification from BYOKHandler instances.

        Args:
            prompt: The query text to classify
            task_type: Optional task type hint (code, chat, analysis, etc.)

        Returns:
            CognitiveTier classification for the query

        Example:
            >>> handler = BYOKHandler()
            >>> tier = handler.classify_cognitive_tier("explain quantum computing")
            >>> print(tier.value)  # 'standard' or 'versatile'
        """
        return self.cognitive_classifier.classify(prompt, task_type)

    def _is_trial_restricted(self) -> bool:
        """
        Check if the workspace has trial restrictions.
        Returns False for now (can be enhanced later).
        """
        try:
            with get_db_session() as db:
                workspace = db.query(Workspace).filter(Workspace.id == self.workspace_id).first()
                if workspace and hasattr(workspace, 'trial_ended') and workspace.trial_ended:
                    return True
                return False
        except Exception as e:
            logger.debug(f"Could not check trial restriction: {e}")
            return False
