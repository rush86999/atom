"""Reusable, evidence-only public citation search.

This module owns only the public search boundary: request validation, the
provider call, response normalization, and optional publisher-domain filtering.
Route handling, approval, and persistence stay with the caller.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any, List, Optional, Protocol

from .mentor_research import EvidenceResult, normalize_provider_response

MAX_QUERY_CHARS = 400

logger = logging.getLogger(__name__)


class PublicSearchService(Protocol):
    """Search-provider surface required by :func:`search_public_citations`."""

    async def web_search(
        self,
        *,
        query: str,
        tenant_id: str,
        include_domains: Optional[List[str]] = None,
        evidence_only: bool = True,
    ) -> Any:
        ...


_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def _valid_dns_label(label: Any) -> bool:
    return isinstance(label, str) and _DNS_LABEL.fullmatch(label) is not None


def is_public_publisher_domain(value: Any) -> bool:
    if (not isinstance(value, str) or not value
            or len(value) > 253 or not value.isascii()):
        return False
    labels = value.split(".")
    if len(labels) < 2 or not all(_valid_dns_label(label) for label in labels):
        return False
    tld = labels[-1]
    if (len(tld) < 2
            or not any("a" <= character <= "z" for character in tld)
            or tld in ("localhost", "local", "internal")):
        return False
    return True


def _publisher_host_in_domain(host: Any, domain: str) -> bool:
    if not isinstance(host, str) or not host:
        return False
    normalized = host.lower()
    if normalized == domain:
        return True
    suffix = "." + domain
    if not normalized.endswith(suffix):
        return False
    prefix = normalized[:-len(suffix)]
    if not prefix:
        return False
    return all(_valid_dns_label(label) for label in prefix.split("."))


def _validated_query(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("query must be a string")
    if not value or len(value) > MAX_QUERY_CHARS:
        raise ValueError(
            f"query must be between 1 and {MAX_QUERY_CHARS} characters")
    query = value.strip()
    if not query:
        raise ValueError("query must be nonblank")
    return query


def _validated_publisher_domain(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not is_public_publisher_domain(value):
        raise ValueError(
            "publisher_domain must be a lowercase ASCII public DNS domain name")
    return value


def _validated_tenant_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("tenant_id must be a nonblank string")
    return value


def validate_literal_public_search_arguments(
    arguments: Any,
) -> tuple[str, Optional[str]]:
    """Validate raw public-search arguments and return normalized values."""
    if not isinstance(arguments, Mapping):
        raise ValueError("arguments must be a mapping")
    allowed_fields = {"query", "publisher_domain"}
    if any(field not in allowed_fields for field in arguments):
        raise ValueError("arguments contains unsupported fields")
    if "query" not in arguments:
        raise ValueError("query is required")
    raw_query = arguments["query"]
    if isinstance(raw_query, (Mapping, list)):
        raise ValueError("query must be a literal string, not a dictionary or list")
    query = _validated_query(raw_query)
    if "${" in query:
        raise ValueError("query must not contain interpolation markers")
    publisher_domain = _validated_publisher_domain(
        arguments.get("publisher_domain"))
    return query, publisher_domain


async def search_public_citations(
    search_service: PublicSearchService,
    query: str,
    tenant_id: str,
    publisher_domain: Optional[str] = None,
) -> EvidenceResult:
    """Search public sources and return normalized, evidence-only citations.

    The query is stripped and required to be nonblank and at most
    ``MAX_QUERY_CHARS`` characters. ``publisher_domain``, when supplied, must
    be a lowercase ASCII public DNS domain name. Provider failures and
    malformed provider output normalize to the ``"unavailable"`` result. When
    a publisher domain is supplied, only sources on that domain (or its
    subdomains) survive; an empty filtered set normalizes to ``"no_results"``.
    """
    validated_query = _validated_query(query)
    validated_domain = _validated_publisher_domain(publisher_domain)
    validated_tenant_id = _validated_tenant_id(tenant_id)

    provider_response: Any = None
    try:
        provider_response = await search_service.web_search(
            query=validated_query,
            tenant_id=validated_tenant_id,
            include_domains=(
                [validated_domain] if validated_domain is not None else None
            ),
            evidence_only=True,
        )
    except Exception as exc:  # noqa: BLE001 — provider failure is expected
        logger.warning(
            "Public citation search provider unavailable: %s",
            type(exc).__name__)

    try:
        result = normalize_provider_response(provider_response)
    except Exception:  # noqa: BLE001 — malformed provider output
        logger.warning(
            "Public citation search response could not be normalized")
        result = normalize_provider_response(None)

    if validated_domain is not None and result["status"] == "sources_found":
        filtered_sources = [
            source for source in result["sources"]
            if _publisher_host_in_domain(
                source.get("publisher_host"), validated_domain)
        ]
        if filtered_sources:
            result = {**result, "sources": filtered_sources}
        else:
            result = normalize_provider_response({"results": []})

    return result


def public_search_approval_payload(step: Mapping[str, Any]) -> dict[str, Any]:
    """Return the literal public request that the reviewer authorizes."""
    inputs = step.get("inputs")
    if (
        step.get("adapter") != "external.research"
        or not isinstance(inputs, Mapping)
        or set(inputs) != {"mode", "arguments"}
        or inputs["mode"] != "public_citations"
    ):
        raise ValueError("invalid public citation search step")
    query, publisher_domain = validate_literal_public_search_arguments(
        inputs["arguments"])
    return {
        "adapter": "external.research",
        "mode": "public_citations",
        "query": query,
        "publisher_domain": publisher_domain,
    }


def public_search_approval_preview(
    step: Mapping[str, Any],
) -> Optional[dict[str, Any]]:
    if step.get("status") != "awaiting_approval":
        return None
    request = step.get("approval_request")
    if not isinstance(request, Mapping):
        return None
    from core.task_lifecycle import _approval_payload_hash

    try:
        payload = public_search_approval_payload(step)
    except ValueError:
        return None
    if request.get("payload_sha256") != _approval_payload_hash(payload):
        return None
    return {
        "query": payload["query"],
        "publisher_domain": payload["publisher_domain"],
    }


def public_search_result_evidence(
    step: Mapping[str, Any],
) -> Optional[EvidenceResult]:
    """Return re-normalized, display-only evidence for an applied public search step."""
    if step.get("status") != "applied":
        return None
    try:
        public_search_approval_payload(step)
    except ValueError:
        return None

    result = step.get("result")
    if not isinstance(result, Mapping):
        return None
    data = result.get("data")
    if not isinstance(data, Mapping):
        return None
    if data.get("status") != "sources_found":
        return None
    sources = data.get("sources")
    if not isinstance(sources, list):
        return None

    projected = normalize_provider_response({"results": sources})
    if projected["status"] != "sources_found":
        return None
    return projected
