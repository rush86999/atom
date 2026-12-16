"""Exact, sourced wire-capability declarations for structured LLM calls.

Why this module exists
======================

The structured path wraps an OpenAI-compatible client with Instructor. Its
default protocol is function calling: one synthetic tool plus a forced,
named ``tool_choice``. That is a strong, validating protocol, but it is not
universally supported by the model behind an OpenAI-compatible route.

DeepSeek's current Chat Completions API documents two facts that matter here
(<https://api-docs.deepseek.com/api/create-chat-completion/> and
<https://api-docs.deepseek.com/guides/thinking_mode/>):

* thinking is enabled by default unless the request disables it
  (``thinking: {"type": "disabled"}`` or ``reasoning_effort: "none"``);
* ``tool_choice: "required"`` and named tool choices are rejected with HTTP
  400 while thinking is enabled.

The exact OpenCode Go ``deepseek-v4-pro`` route has the same rejection in-repo
(see :data:`_DECLARATIONS`), and its JSON-mode retry served. The exact Go
``deepseek-v4.1-flash`` route was observed on 2026-12-14 at
``https://opencode.ai/inference/go/openai/v1``: JSON object plus ``logprobs``
returned HTTP 400 (the cell router does not support logprobs), then four HTTP
200 JSON-object rounds without logprobs passed Pydantic validation. On
2026-12-15, three synthetic Atom Chat interpretation rounds on that exact
route with JSON object plus ``thinking: {"type": "disabled"}`` and no
``logprobs`` each returned HTTP 200; recorded structured completion tokens were
296/280/321 versus prior 1188/805/1764 without the toggle. That is evidence of
acceptance, not a guarantee of forwarding. Both Go routes are declared
JSON-only with ``supports_logprobs=False``; only Flash declares the
thinking-disable extension and emits it on explicit ``disable_reasoning``
(``requires_thinking_disabled`` stays false), while ``deepseek-v4-pro``
declares and sends no switch.

Ollama local route
------------------
The exact local route ``ollama``/``llama3.1:8b`` is declared JSON-only for
three exact loopback ``/v1`` endpoints. The original 2026-11-18 evidence is on
``http://127.0.0.1:11434/v1`` and its documented-equivalent
``http://localhost:11434/v1`` spelling (Atom's existing local default): the
same Chat turn interpretation call produced no tool call under Instructor's
forced ``tools`` protocol and exhausted its retries, while the same call with
Instructor JSON returned a valid Pydantic interpretation (one action, no
error) in 12.08s. A separate 2026-12-11 observation adds only the exact Atom
isolated local qualification server ``http://127.0.0.1:11436/v1``: a real
signed Chat interpretation TOOLS request failed with no tool calls and a 95s
interrupted turn; on the same endpoint JSON interpretation worked, and two
synthetic handoff memo requests after an output-source fix completed in 22.5s
and 24.4s with the draft persisted and reopened. Ollama documents local
structured outputs/JSON
(<https://docs.ollama.com/capabilities/structured-outputs>) and the local
OpenAI-compatible ``/v1`` surface
(<https://docs.ollama.com/api/openai-compatibility>); cloud endpoints lack
structured outputs and are not attested here. ``localhost:11436`` is NOT
attested, and no other Ollama model, cloud host, port, path, or
thinking/logprobs extension inherits this declaration. This records wire
observations only, not model quality.

Scope rule: EXACT ROUTES AND ENDPOINTS ONLY
==========================================

A declaration is one EXACT ``(provider_id, model_id)`` pair, in the identifier
that provider serves, bound to the EXACT configured wire endpoint that served
it, with a dated source. Model-family vocabulary (a brand token such as
``deepseek``) is used for *provenance*, never as wire-capability proof: a
future, legacy, renamed, or differently-translated model on the same endpoint
can accept a different request shape. For the same reason, a provider label is
not a wire endpoint: ``OPENCODE_BASE_URL`` can point the ``opencode-go`` label
at the Zen gateway, a custom host, or loopback, and such a client did not serve
the attested route. Therefore:

* ``opencode-go``/``deepseek-v4-pro`` is declared because that exact route was
  served on the documented Go base URL and its rejection/retry was captured;
  only that JSON protocol is declared — the gateway's thinking-switch
  forwarding was never attested, so none is sent;
* ``opencode-go``/``deepseek-v4.1-flash`` is declared JSON-only on that same
  exact Go endpoint from the 2026-12-14 Atom mentor observation: JSON object
  plus ``logprobs`` returned HTTP 400 (cell router does not support logprobs),
  then four HTTP 200 JSON-object rounds without logprobs passed Pydantic
  validation. On 2026-12-15, three synthetic Atom Chat interpretation rounds
  with JSON object plus ``thinking: {"type": "disabled"}`` and no ``logprobs``
  each returned HTTP 200, with recorded structured completion tokens
  296/280/321 versus prior 1188/805/1764 without the toggle. This is evidence
  of acceptance, not a guarantee of forwarding. Flash declares
  ``thinking_disable_key="thinking"`` with
  ``thinking_disable_extra={"thinking": {"type": "disabled"}}`` and emits it
  only on explicit ``disable_reasoning``; ``requires_thinking_disabled`` stays
  false;
* ``opencode-go``/``deepseek-unannounced-synthetic-v999`` and native
  ``deepseek``/``deepseek-r1-distill-synthetic`` are NOT declared — an
  unverified/future/legacy identifier inherits nothing from its brand name;
* a declared label sent to an OVERRIDDEN, missing, or look-alike endpoint is
  NOT declared — the endpoint identity is part of the route, so the caller
  keeps the historical payload and reactive recovery;
* ``ollama``/``llama3.1:8b`` is declared JSON-only for the three exact
  loopback ``/v1`` endpoints — the two 11434 spellings plus
  ``http://127.0.0.1:11436/v1`` — and nothing else; ``localhost:11436``, an
  Ollama cloud host, another model/port/path, or the native ``/api`` surface
  inherits nothing;
* ``opencode``, ``zen``, ``openrouter`` and every other gateway are NOT
  declared for DeepSeek models — no source establishes their translation, so
  Go evidence is never transplanted to them.

No model-name regex, vendor-path strip, date-tail strip, or family-prefix
match is used here. Identifier normalization is case/whitespace only, the same
exact-matching rule ``core.llm.model_route_registry`` uses for executable
routes. Endpoint matching is exact scheme + host + port + path (case and one
trailing slash normalised); a hostname that merely starts with the official
name, userinfo, a query, or a path suffix does not match.

Endpoint provenance
-------------------
``configured_endpoint`` MUST be the server-owned base URL of the very SDK
client that will dispatch the request (``client.base_url`` in the handler).
It is never read from a request body, header, model string, or provider label:
an unauthenticated request field cannot claim attestation. When the endpoint
is missing or unrecognised the resolver returns ``None``; no code path guesses
an endpoint, logs credentials, or logs base-URL userinfo.

Sources
-------
* Native served identifiers: ``core/llm/model_route_registry.py`` records the
  first-party endpoint's observed 400 (2026-09-16) naming
  ``deepseek-flash`` and ``deepseek-v4-pro`` as the supported API model names.
  The public API reference (retrieved 2026-11-17) lists exactly
  ``model: deepseek-flash, deepseek-v4-pro``.
* DeepSeek Chat Completions (retrieved 2026-11-17): thinking is enabled by
  default; ``reasoning_effort: "none"`` disables it; ``required`` and named
  ``tool_choice`` are not supported in thinking mode (HTTP 400); ``logprobs``
  is a documented boolean:
  https://api-docs.deepseek.com/api/create-chat-completion/
* DeepSeek thinking mode (retrieved 2026-11-17): the toggle/effort table and
  the instruction to disable thinking before forced tool choice:
  https://api-docs.deepseek.com/guides/thinking_mode/
* DeepSeek tool calls: https://api-docs.deepseek.com/guides/tool_calls/
* OpenCode Go exact route evidence:
  ``backend/scripts/orchestration_acceptance/journey_matrix/l1_s6_successor_served_20261018/README.md``
  (frozen ``ATOM_ASYNC_EDIT_PLAN_MODEL: opencode-go/deepseek-v4-pro``;
  ``OPENCODE_BASE_URL=https://opencode.ai/inference/go/openai/v1``; run 1
  "Thinking mode does not support this tool_choice" then one JSON-mode retry;
  run 2 dispatched cleanly).
* OpenCode Go Flash Atom mentor observation (2026-12-14): exact route
  ``opencode-go/deepseek-v4.1-flash`` at
  ``https://opencode.ai/inference/go/openai/v1`` returned HTTP 400 when JSON
  object mode was combined with ``logprobs`` ("cell router does not support
  logprobs"), then four HTTP 200 JSON-object rounds without logprobs passed
  Pydantic validation.
* OpenCode Go Flash synthetic Atom Chat interpretation observation
  (2026-12-15): exact route ``opencode-go/deepseek-v4.1-flash`` at
  ``https://opencode.ai/inference/go/openai/v1`` returned HTTP 200 in all
  three rounds with JSON object mode plus ``thinking={"type":"disabled"}`` and
  no ``logprobs``; recorded structured completion tokens were 296/280/321
  versus prior 1188/805/1764 without the toggle. This is evidence of
  acceptance, not a guarantee of forwarding.
* Official base URLs: DeepSeek documents ``https://api.deepseek.com`` and,
  for OpenAI compatibility, ``https://api.deepseek.com/v1``
  (https://api-docs.deepseek.com/). The Go route's documented base is
  ``https://opencode.ai/inference/go/openai/v1`` (and the same URL is the one
  frozen in the served evidence above). The Zen base
  (``https://opencode.ai/zen/v1``) is a DIFFERENT endpoint and is deliberately
  not attested for the Go route.
* OpenCode Go logprobs rejection: the 2026-12-14 Atom mentor observation above
  directly recorded HTTP 400 ("cell router does not support logprobs") for
  JSON object plus ``logprobs`` on ``deepseek-v4.1-flash``. Existing recovery
  comments in ``core/llm/byok_handler.py`` also record the Go endpoint's
  2026-09-21 logprobs rejection and the 2026-10-01 DFLASH singular
  ``return_logprob`` rejection.

Unknowns (deliberately not encoded)
-----------------------------------
The private relay rewrote the 2026-11-17 upstream 400s as generic 502s and
discarded the bodies, so the exact cause of those failures remains unknown.
Nothing here claims the fleet run failed for the reason a declaration selects;
this is a documented-route compatibility layer, not a diagnosis.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import urlsplit

#: Structured protocol names used by ``generate_structured_response``.
STRUCTURED_PROTOCOL_TOOLS = "tools"
STRUCTURED_PROTOCOL_JSON = "json"


@dataclass(frozen=True)
class RouteWireDeclaration:
    """One exact route's sourced structured-output capability.

    ``protocol`` is the transport the structured handler should use:
    ``"tools"`` for the historical forced function-call scaffold or ``"json"``
    for Instructor's schema-in-prompt JSON mode.

    ``thinking_disable_extra`` is the provider-documented request extension
    that disables hidden thinking when it is required for the selected
    protocol (or when the caller asked for ``disable_reasoning``). It is
    ``None`` when the vendor documents no such switch — and also when the
    configured endpoint is a gateway whose acceptance of the vendor's switch
    has not been observed: vendor documentation is not proof that a gateway
    accepts the field. Observed acceptance is evidence for emitting the field,
    not a guarantee that the gateway forwards it upstream. In both omission
    cases the handler keeps the historical payload rather than inventing one.
    A declared endpoint that rejects the field with an actual provider HTTP
    400/422 may have it dropped once and memoized; a 5xx, auth/rate-limit
    status, or a local validation/schema error is not evidence about field
    support and never changes the declared request.
    """

    provider_id: str
    model_id: str
    protocol: str
    observed_on: str
    evidence: str
    #: Exact canonical base URLs whose wire behavior this declaration attests.
    #: Empty means "no endpoint attested" and disables the declaration.
    attested_endpoints: Tuple[str, ...] = ()
    thinking_disable_extra: Optional[Mapping[str, Any]] = None
    thinking_disable_key: Optional[str] = None
    requires_thinking_disabled: bool = False
    #: Whether the route accepts the optional soft-self-consistency
    #: ``logprobs`` request field. It is never required for validation; a
    #: documented/observed rejection is skipped BEFORE dispatch because the
    #: field only weights samples and its rejection would otherwise waste a
    #: deterministic compatibility round trip. ``logprobs_note`` must state
    #: when the value is a conservative request policy rather than a claim
    #: about the model family.
    supports_logprobs: bool = True
    logprobs_note: str = ""


@dataclass(frozen=True)
class StructuredWireContract:
    """The resolved contract for one declared route (public handler view)."""

    provider_id: str
    model_id: str
    protocol: str
    thinking_disable_extra: Optional[Mapping[str, Any]] = None
    thinking_disable_key: Optional[str] = None
    requires_thinking_disabled: bool = False
    supports_logprobs: bool = True
    observed_on: str = ""
    documented: str = ""

    def extra_body(self) -> Optional[Dict[str, Any]]:
        if self.thinking_disable_extra is None:
            return None
        return {
            str(key): (dict(value) if isinstance(value, Mapping) else value)
            for key, value in self.thinking_disable_extra.items()
        }


# DeepSeek's OpenAI-format toggle. ``reasoning_effort: "none"`` is documented
# as disabling thinking mode (the ``thinking`` object is the explicit object
# form used in the vendor's OpenAI-SDK example). Only the FIRST-PARTY native
# routes use this ``reasoning_effort`` form; vendor documentation alone does
# not establish a gateway's request schema. The exact Go Flash route separately
# declares the explicit ``thinking`` object extension from its 2026-12-15
# acceptance evidence, which does not guarantee gateway forwarding.
_DEEPSEEK_THINKING_OFF = {"reasoning_effort": "none"}

# Immutable nested mapping for the exact Go Flash route's explicit thinking
# disable extension. ``StructuredWireContract.extra_body`` returns a mutable
# copy for dispatch.
_GO_FLASH_THINKING_OFF = MappingProxyType(
    {"thinking": MappingProxyType({"type": "disabled"})}
)

#: Documented first-party DeepSeek base paths. Both are the SAME official
#: service: ``/v1`` is the OpenAI-compatibility alias, not a model version.
_NATIVE_DEEPSEEK_ENDPOINTS = (
    "https://api.deepseek.com",
    "https://api.deepseek.com/v1",
)

#: The exact Go OpenAI-compatible endpoint that served the 2026-10-18
#: ``deepseek-v4-pro`` evidence and the 2026-12-14 and 2026-12-15
#: ``deepseek-v4.1-flash`` observations. The Zen base is a different endpoint
#: and is NOT included.
_GO_OPENCODE_ENDPOINTS = (
    "https://opencode.ai/inference/go/openai/v1",
)

#: The exact loopback endpoints of Ollama's local OpenAI-compatible base path.
#: ``localhost:11434`` and ``127.0.0.1:11434`` are the same documented local
#: service, and ``localhost:11434/v1`` is Atom's existing local default;
#: ``http://127.0.0.1:11436/v1`` is Atom's isolated local qualification
#: server, attested separately on 2026-12-11. Its ``localhost:11436`` spelling
#: is NOT attested. The native ``/api`` path, another port/scheme/host, and
#: every cloud endpoint are NOT attested; there is no generic port match.
_OLLAMA_LOCAL_ENDPOINTS = (
    "http://127.0.0.1:11434/v1",
    "http://localhost:11434/v1",
    "http://127.0.0.1:11436/v1",
)

#: The verifier-facing capability catalogue. EXACT route keys only.
#:
#: Native identifiers are limited to the two the first-party endpoint itself
#: reported as supported (2026-09-16). Go is limited to the two exact routes
#: with served/observed evidence: ``deepseek-v4-pro`` (2026-10-18) and
#: ``deepseek-v4.1-flash`` (2026-12-14; 2026-12-15 explicit thinking-disable
#: acceptance). Ollama is limited to the one local route with runtime evidence
#: (2026-11-18) plus the separate 2026-12-11 observation at the isolated
#: qualification endpoint, and to those three exact loopback ``/v1``
#: spellings. Everything else resolves to ``None`` and keeps the historical
#: payload plus reactive recovery.
_DECLARATIONS: Tuple[RouteWireDeclaration, ...] = (
    RouteWireDeclaration(
        provider_id="deepseek",
        model_id="deepseek-flash",
        protocol=STRUCTURED_PROTOCOL_TOOLS,
        observed_on="2026-09-16",
        evidence=(
            "core/llm/model_route_registry.py: first-party endpoint reported "
            "supported API model names deepseek-flash, deepseek-v4-pro "
            "(observed 2026-09-16); DeepSeek API reference/thinking guide "
            "(retrieved 2026-11-17) lists the same two model ids and "
            "documents thinking-by-default, reasoning_effort=none, the "
            "thinking-mode tool_choice 400, and logprobs; documented base "
            "paths are https://api.deepseek.com and "
            "https://api.deepseek.com/v1"),
        attested_endpoints=_NATIVE_DEEPSEEK_ENDPOINTS,
        thinking_disable_extra=_DEEPSEEK_THINKING_OFF,
        thinking_disable_key="reasoning_effort",
        requires_thinking_disabled=True,
        supports_logprobs=True,
        logprobs_note=(
            "DeepSeek's current Chat Completions API documents logprobs; the "
            "optional soft-SC weighting is retained on this native route"),
    ),
    RouteWireDeclaration(
        provider_id="deepseek",
        model_id="deepseek-v4-pro",
        protocol=STRUCTURED_PROTOCOL_TOOLS,
        observed_on="2026-09-16",
        evidence=(
            "core/llm/model_route_registry.py: first-party endpoint reported "
            "supported API model names deepseek-flash, deepseek-v4-pro "
            "(observed 2026-09-16); DeepSeek API reference/thinking guide "
            "(retrieved 2026-11-17) lists the same two model ids and "
            "documents thinking-by-default, reasoning_effort=none, the "
            "thinking-mode tool_choice 400, and logprobs; documented base "
            "paths are https://api.deepseek.com and "
            "https://api.deepseek.com/v1"),
        attested_endpoints=_NATIVE_DEEPSEEK_ENDPOINTS,
        thinking_disable_extra=_DEEPSEEK_THINKING_OFF,
        thinking_disable_key="reasoning_effort",
        requires_thinking_disabled=True,
        supports_logprobs=True,
        logprobs_note=(
            "DeepSeek's current Chat Completions API documents logprobs; the "
            "optional soft-SC weighting is retained on this native route"),
    ),
    RouteWireDeclaration(
        provider_id="opencode-go",
        model_id="deepseek-v4-pro",
        protocol=STRUCTURED_PROTOCOL_JSON,
        observed_on="2026-10-18",
        evidence=(
            "backend/scripts/orchestration_acceptance/journey_matrix/"
            "l1_s6_successor_served_20261018/README.md: frozen pin "
            "opencode-go/deepseek-v4-pro on "
            "OPENCODE_BASE_URL=https://opencode.ai/inference/go/openai/v1; "
            "run 1 forced tool_choice rejected "
            "('Thinking mode does not support this tool_choice') then ONE "
            "JSON-mode retry served; run 2 dispatched cleanly on this exact "
            "route. JSON was the attested post-rejection transport. The "
            "gateway's acceptance or forwarding of reasoning_effort was NOT "
            "captured and is not attested, so this declaration deliberately "
            "carries NO thinking switch and injects none even when the "
            "caller asks to disable reasoning; only the sourced JSON "
            "protocol and the optional-logprobs skip are declared"),
        attested_endpoints=_GO_OPENCODE_ENDPOINTS,
        # JSON output is valid in thinking mode, so the protocol does not
        # require a switch. No switch is declared: see evidence above.
        requires_thinking_disabled=False,
        supports_logprobs=False,
        logprobs_note=(
            "CONSERVATIVE REQUEST POLICY, not a model-family claim: this "
            "repo's existing reactive-recovery comments in "
            "core/llm/byok_handler.py record the Go endpoint's 2026-09-21 "
            "logprobs rejection and the 2026-10-01 DFLASH 'does not support "
            "return_logprob yet'. Those are code comments, not preserved "
            "response bodies. Native DeepSeek's current docs DO document "
            "logprobs and keep it."),
    ),
    RouteWireDeclaration(
        provider_id="opencode-go",
        model_id="deepseek-v4.1-flash",
        protocol=STRUCTURED_PROTOCOL_JSON,
        observed_on="2026-12-15",
        evidence=(
            "Atom mentor observation 2026-12-14 at "
            "https://opencode.ai/inference/go/openai/v1 on exact route "
            "opencode-go/deepseek-v4.1-flash: JSON object mode plus "
            "logprobs returned HTTP 400 ('cell router does not support "
            "logprobs'), then four HTTP 200 JSON-object rounds without "
            "logprobs completed with Pydantic validation. Newly observed "
            "2026-12-15 on that exact route and endpoint: three synthetic "
            "Atom Chat interpretation rounds with JSON object mode plus "
            "thinking={\"type\": \"disabled\"} and no logprobs each "
            "returned HTTP 200; recorded structured completion tokens were "
            "296/280/321 versus prior 1188/805/1764 without the toggle. "
            "This is evidence that the gateway accepted the toggle, not a "
            "guarantee that it forwards it upstream. Only that exact Go "
            "endpoint is attested; JSON object mode with optional logprobs "
            "skipped remains declared, and the thinking-disable extension "
            "is emitted only when the caller explicitly requests "
            "disable_reasoning (requires_thinking_disabled stays false)"),
        attested_endpoints=_GO_OPENCODE_ENDPOINTS,
        # JSON output is attested and needs no switch. The switch is declared
        # for explicit disable_reasoning only; requires_thinking_disabled
        # stays False.
        thinking_disable_extra=_GO_FLASH_THINKING_OFF,
        thinking_disable_key="thinking",
        requires_thinking_disabled=False,
        supports_logprobs=False,
        logprobs_note=(
            "OBSERVED REQUEST POLICY, not a model-family claim: on this "
            "exact Go route, JSON object mode plus logprobs returned HTTP "
            "400 ('cell router does not support logprobs'), then four HTTP "
            "200 JSON-object rounds without logprobs passed Pydantic "
            "validation. The optional soft-SC weighting is therefore "
            "skipped before dispatch."),
    ),
    RouteWireDeclaration(
        provider_id="ollama",
        model_id="llama3.1:8b",
        protocol=STRUCTURED_PROTOCOL_JSON,
        observed_on="2026-11-18",
        evidence=(
            "local runtime evidence 2026-11-18: exact "
            "ollama/llama3.1:8b at http://127.0.0.1:11434/v1 returned no "
            "tool call using Instructor TOOLS for Chat turn interpretation, "
            "and retries exceeded the deadline; the SAME interpretation call "
            "on that exact route with Instructor JSON returned a valid "
            "Pydantic interpretation (one action, no error) in 12.08s. "
            "http://localhost:11434/v1 is the documented-equivalent loopback "
            "spelling and Atom's existing local default. Ollama documents "
            "local structured outputs/JSON (cloud lacks structured outputs) "
            "at https://docs.ollama.com/capabilities/structured-outputs and "
            "the local OpenAI-compatible /v1 surface at "
            "https://docs.ollama.com/api/openai-compatibility (retrieved "
            "2026-11-18). No cloud endpoint, other model, or thinking switch "
            "is attested. Separate 2026-12-11 observation at the Atom isolated "
            "local qualification server http://127.0.0.1:11436/v1: a real "
            "signed Chat interpretation TOOLS request failed with no tool "
            "calls and a 95s interrupted turn; on the same endpoint the JSON "
            "interpretation worked, and two synthetic handoff memo requests "
            "after an output-source fix completed in 22.5s and 24.4s with the "
            "draft persisted and reopened. This adds only that endpoint's "
            "runtime JSON evidence; no other port/path (including "
            "localhost:11436) and no model-quality claim is made"),
        attested_endpoints=_OLLAMA_LOCAL_ENDPOINTS,
        # JSON mode needs no vendor thinking switch, and none was captured on
        # these local routes.
        requires_thinking_disabled=False,
        supports_logprobs=False,
        logprobs_note=(
            "CONSERVATIVE REQUEST POLICY, not a model-family claim: neither "
            "the 2026-11-18 local JSON runtime evidence, the 2026-12-11 "
            "qualification-endpoint observation, nor the cited Ollama "
            "OpenAI-compatibility/structured-output documentation attests "
            "logprobs on these exact routes, so the optional soft-SC "
            "weighting is skipped"),
    ),
)

#: Case/whitespace-normalised exact route index. Deliberately NOT a family,
#: prefix, vendor-tail or date-tail match.
_DECLARATIONS_BY_ROUTE = {
    (declaration.provider_id.strip().lower(),
     declaration.model_id.strip().lower()): declaration
    for declaration in _DECLARATIONS
}


def _canonical_endpoint(
    endpoint: Any,
) -> Optional[Tuple[str, str, Optional[int], str]]:
    """Canonical wire-identity tuple for a configured base URL, or ``None``.

    Only scheme, host, port and path are identity. Credentials (userinfo),
    queries and fragments are refused outright: they are not part of an
    attested base path, and accepting them would let a look-alike URL carry a
    deceptive host past the exact check. Nothing here is logged.
    """
    try:
        raw = str(endpoint or "").strip()
    except Exception:  # noqa: BLE001 — an unreadable endpoint is unknown
        return None
    if not raw:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        return None
    if parts.username or parts.password:
        return None
    if parts.query or parts.fragment:
        return None
    host = parts.hostname
    if not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
        port = None
    path = (parts.path or "/").rstrip("/") or "/"
    return scheme, host, port, path


#: Canonical attested endpoint identities per exact route. A declaration with
#: no attested endpoints can never resolve.
_ATTESTED_ENDPOINTS_BY_ROUTE = {
    route: frozenset(
        identity for identity in (
            _canonical_endpoint(endpoint)
            for endpoint in declaration.attested_endpoints
        )
        if identity is not None
    )
    for route, declaration in _DECLARATIONS_BY_ROUTE.items()
}


def declared_routes() -> Tuple[RouteWireDeclaration, ...]:
    """The complete catalogue, for review/audit and offline regressions."""
    return _DECLARATIONS


def _route_key(provider_id: str, model: str) -> Tuple[str, str]:
    return (
        str(provider_id or "").strip().lower(),
        str(model or "").strip().lower(),
    )


def resolve_structured_wire_contract(
    provider_id: str,
    model: str,
    *,
    configured_endpoint: Optional[str] = None,
) -> Optional[StructuredWireContract]:
    """Return the declared contract for an EXACT route + endpoint, or ``None``.

    ``configured_endpoint`` is the server-owned base URL of the SDK client that
    will actually dispatch the request (``client.base_url``). It is REQUIRED
    for attestation: the provider/model pair alone is a request label, not a
    wire endpoint, and ``OPENCODE_BASE_URL`` can repoint that label at Zen, a
    custom host, or loopback. A missing, unparseable, or unrecognised endpoint
    returns ``None`` — never an inferred one.

    ``None`` means "no declaration": the caller keeps its historical behavior
    byte-for-byte, including the OpenRouter-style reasoning extension for an
    undeclared route and the reactive typed-error recovery. A declaration is
    only returned for a ``(provider, model)`` pair that has a dated source in
    :data:`_DECLARATIONS` AND whose configured endpoint is one of that
    declaration's attested base paths.
    """
    route = _route_key(provider_id, model)
    declaration = _DECLARATIONS_BY_ROUTE.get(route)
    if declaration is None:
        return None
    endpoint_identity = _canonical_endpoint(configured_endpoint)
    if endpoint_identity is None:
        return None
    if endpoint_identity not in _ATTESTED_ENDPOINTS_BY_ROUTE.get(route, ()):
        return None
    return StructuredWireContract(
        provider_id=declaration.provider_id,
        model_id=declaration.model_id,
        protocol=declaration.protocol,
        thinking_disable_extra=declaration.thinking_disable_extra,
        thinking_disable_key=declaration.thinking_disable_key,
        requires_thinking_disabled=declaration.requires_thinking_disabled,
        supports_logprobs=declaration.supports_logprobs,
        observed_on=declaration.observed_on,
        documented=(
            f"{declaration.evidence}"
            + (f"; logprobs: {declaration.logprobs_note}"
               if declaration.logprobs_note else "")
        ),
    )
