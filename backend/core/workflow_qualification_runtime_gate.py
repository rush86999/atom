from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any


class OutcomeClass(str, Enum):
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    REFUSED = "REFUSED"


class ReviewReason(str, Enum):
    EVIDENCE_MISSING = "evidence_missing"
    EVIDENCE_EXPIRED = "evidence_expired"
    MODEL_REVOKED = "model_revoked"
    MODEL_BUILD_MISMATCH = "model_build_mismatch"
    ROUTE_MISMATCH = "route_mismatch"


_REVIEW_REASONS = frozenset(reason.value for reason in ReviewReason)
_OUTPUT_TRIAGE = "classifier_output_unusable"
_PAUSE_FAILED = "review_pause_failed"


@dataclass(frozen=True, slots=True)
class Outcome:
    outcome: OutcomeClass
    reason: str | None = None
    review_id: object | None = None
    category: str | None = None


@dataclass(frozen=True, slots=True)
class _Evidence:
    evidence_id: str
    provider: str
    model: str
    model_build: str
    served_route: str
    policy_revision: str


@dataclass(frozen=True, slots=True)
class _Review:
    reason: str


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _review_reason(value: Any) -> str | None:
    if isinstance(value, str) and value in _REVIEW_REASONS:
        return ReviewReason(value).value
    return None


def _read_evidence(decision: Any) -> _Evidence | _Review:
    missing = _Review(ReviewReason.EVIDENCE_MISSING.value)
    if not isinstance(decision, Mapping):
        return missing

    if decision.get("allowed") is not True:
        return _Review(_review_reason(decision.get("reason")) or missing.reason)

    fields = tuple(
        decision.get(key)
        for key in ("evidence_id", "provider", "model", "model_build")
    )
    if not all(_text(value) for value in fields):
        return missing

    evidence_id, provider, model, model_build = fields
    served_route = decision.get("served_route")
    policy_revision = decision.get("policy_revision")
    if not _text(served_route) or not isinstance(policy_revision, str):
        return missing
    return _Evidence(evidence_id, provider, model, model_build, served_route, policy_revision)


def _changed_reason(before: _Evidence, after: _Evidence) -> str | None:
    if (
        before.evidence_id != after.evidence_id
        or before.provider != after.provider
        or before.model != after.model
        or before.served_route != after.served_route
        or before.policy_revision != after.policy_revision
    ):
        return ReviewReason.ROUTE_MISMATCH.value
    if before.model_build != after.model_build:
        return ReviewReason.MODEL_BUILD_MISMATCH.value
    return None


def _served_reason(evidence: _Evidence, response: Mapping[str, Any]) -> str | None:
    provider = response.get("provider")
    model = response.get("model")
    identity = response.get("response_model_identity")
    build = response.get("response_model_build")

    if not all(_text(value) for value in (provider, model, identity)) or (
        provider != evidence.provider
        or model != evidence.model
        or identity != "verified"
        or response.get("served_route") != evidence.served_route
    ):
        return ReviewReason.ROUTE_MISMATCH.value

    if not _text(build) or build != evidence.model_build:
        return ReviewReason.MODEL_BUILD_MISMATCH.value

    return None


async def _pause_or_refuse(
    binding: Any,
    reason: str,
    pause: Callable[[Any, str], Awaitable[Any]],
) -> Outcome:
    review_id = await pause(binding, reason)
    if not review_id or (isinstance(review_id, str) and not review_id.strip()):
        return Outcome(OutcomeClass.REFUSED, reason=_PAUSE_FAILED)
    return Outcome(OutcomeClass.PAUSED, reason=reason, review_id=review_id)


def _refuse_output() -> Outcome:
    return Outcome(OutcomeClass.REFUSED, reason=_OUTPUT_TRIAGE)


async def run_qualified_classifier(
    *,
    binding: Any,
    categories: Any,
    prompt: str,
    lookup: Callable[[Any, Any], Awaitable[Any]],
    classify: Callable[..., Awaitable[Any]],
    pause: Callable[[Any, str], Awaitable[Any]],
    utc_now: Callable[[], Any],
) -> Outcome:
    initial = _read_evidence(await lookup(binding, utc_now()))
    if isinstance(initial, _Review):
        return await _pause_or_refuse(binding, initial.reason, pause)
    evidence = initial

    response = await classify(
        prompt=prompt,
        categories=categories,
        tenant_id=binding["tenant_id"],
        workspace_id=binding["workspace_id"],
        provider=evidence.provider,
        model=evidence.model,
        expected_build=evidence.model_build,
    )
    if not isinstance(response, Mapping):
        return _refuse_output()

    if response.get("success") is not True:
        adapter_reason = response.get("reason")
        reason = (
            {"route_unverified": "route_mismatch", "build_mismatch": "model_build_mismatch"}
            .get(adapter_reason)
            if isinstance(adapter_reason, str) else None
        ) or _review_reason(adapter_reason)
        if reason is not None:
            return await _pause_or_refuse(binding, reason, pause)
        return _refuse_output()

    current = _read_evidence(await lookup(binding, utc_now()))
    if isinstance(current, _Review):
        return await _pause_or_refuse(binding, current.reason, pause)

    changed = _changed_reason(evidence, current)
    if changed is not None:
        return await _pause_or_refuse(binding, changed, pause)

    served = _served_reason(evidence, response)
    if served is not None:
        return await _pause_or_refuse(binding, served, pause)

    if "content" not in response:
        return _refuse_output()

    try:
        parsed = json.loads(response["content"])
    except (TypeError, ValueError):
        return _refuse_output()
    if not isinstance(parsed, dict) or set(parsed) != {"category"}:
        return _refuse_output()
    category = parsed["category"]
    if category is not None and (
        not isinstance(category, str) or category not in categories
    ):
        return _refuse_output()

    return Outcome(OutcomeClass.COMPLETED, category=category)
