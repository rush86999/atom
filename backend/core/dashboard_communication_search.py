"""Bounded, owner-verified communications search over a LanceDB table.

The caller supplies an already-authorized workspace table.  Text retrieval and
optional vector retrieval run as independent pre-filtered legs.  Candidates are
merged and deduplicated by stable id with a consistent rank, then every
candidate is independently decoded and checked for an exact top-level JSON
owner stamp plus the requested app and tag filters before it can be returned.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from numbers import Real
from typing import Any

DEFAULT_WORK_BUDGET = 128
MAX_RESULT_LIMIT = 100

_MAX_OWNER_ID_LENGTH = 256
_MAX_QUERY_LENGTH = 4096
_MAX_FILTER_VALUE_LENGTH = 512
_MAX_VECTOR_DIMENSIONS = 4096

_REGEX_META_CHARS = frozenset("\\.^$|?*+()[]{}")
_ROW_TEXT_FIELDS = ("id", "content", "sender", "app_type", "subject")
_RRF_RANK_CONSTANT = 60


class CommunicationSearchBudgetExhausted(Exception):
    """Typed failure raised when the total work budget is consumed first."""

    error = "work_budget_exhausted"

    def __init__(
        self,
        *,
        budget: int,
        scanned: int,
        verified: int,
        requested_limit: int,
    ) -> None:
        self.budget = budget
        self.scanned = scanned
        self.verified = verified
        self.requested_limit = requested_limit
        super().__init__(
            f"Verified {verified} of {requested_limit} requested rows "
            f"after scanning {scanned} candidates with a budget of {budget}"
        )


def _validate_required_string(value: Any, name: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if not value.strip():
        raise ValueError(f"{name} must not be empty")
    if len(value) > max_length:
        raise ValueError(f"{name} exceeds the maximum length of {max_length}")
    return value


def _validate_optional_string(value: Any, name: str, max_length: int) -> str | None:
    if value is None:
        return None
    return _validate_required_string(value, name, max_length)


def _validate_limit(limit: Any) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError("limit must be an integer")
    if not 1 <= limit <= MAX_RESULT_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_RESULT_LIMIT}")
    return limit


def _validate_vector(vector: Any) -> list[float] | None:
    if vector is None:
        return None
    if isinstance(vector, (str, bytes, bytearray)):
        raise TypeError("vector must be a sequence of numbers")
    try:
        values = list(vector)
    except TypeError as exc:
        raise TypeError("vector must be a sequence of numbers") from exc
    if not values:
        raise ValueError("vector must not be empty")
    if len(values) > _MAX_VECTOR_DIMENSIONS:
        raise ValueError(
            f"vector exceeds the maximum of {_MAX_VECTOR_DIMENSIONS} dimensions"
        )
    cleaned: list[float] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, Real):
            raise TypeError("vector values must be numbers")
        as_float = float(value)
        if not math.isfinite(as_float):
            raise ValueError("vector values must be finite")
        cleaned.append(as_float)
    return cleaned


def _sql_literal(value: str) -> str:
    """Quote a value as a standard SQL string literal."""

    return "'" + value.replace("'", "''") + "'"


def _escape_regex_literal(value: str) -> str:
    parts: list[str] = []
    for character in value:
        if character in _REGEX_META_CHARS:
            parts.append("\\")
        parts.append(character)
    return "".join(parts)


def _coarse_owner_pattern(owner_id: str) -> str:
    """Match canonical JSON user_id text without JSON extraction functions."""

    bodies: list[str] = []
    for ensure_ascii in (True, False):
        body = json.dumps(owner_id, ensure_ascii=ensure_ascii)[1:-1]
        if body not in bodies:
            bodies.append(body)

    escaped_alternatives = [_escape_regex_literal(body) for body in bodies]
    if len(escaped_alternatives) == 1:
        owner_body = escaped_alternatives[0]
    else:
        owner_body = "(?:" + "|".join(escaped_alternatives) + ")"

    # The key may be preceded/followed by other JSON fields, and a compact
    # writer may omit the whitespace around the colon.
    return (
        '"user_id"[[:space:]]*:[[:space:]]*"'
        + owner_body
        + '"'
    )


def build_search_predicate(
    owner_id: str,
    app_type: str | None = None,
    tag: str | None = None,
) -> str:
    """Validate search filters and build the coarse pre-filter predicate."""

    validated_owner = _validate_required_string(
        owner_id, "owner_id", _MAX_OWNER_ID_LENGTH
    )
    validated_app_type = _validate_optional_string(
        app_type, "app_type", _MAX_FILTER_VALUE_LENGTH
    )
    validated_tag = _validate_optional_string(
        tag, "tag", _MAX_FILTER_VALUE_LENGTH
    )

    owner_pattern = _coarse_owner_pattern(validated_owner)
    clauses = [f"regexp_like(metadata, {_sql_literal(owner_pattern)})"]
    if validated_app_type is not None:
        clauses.append(f"app_type = {_sql_literal(validated_app_type)}")
    if validated_tag is not None:
        clauses.append(f"array_has_any(tags, [{_sql_literal(validated_tag)}])")
    return " AND ".join(f"({clause})" for clause in clauses)


def _normalize_candidate(
    row: Any,
    *,
    owner_id: str,
    app_type: str | None,
    tag: str | None,
) -> dict[str, Any] | None:
    if not isinstance(row, Mapping):
        return None

    metadata_text = row.get("metadata")
    if not isinstance(metadata_text, str):
        return None
    try:
        metadata = json.loads(metadata_text)
    except (TypeError, ValueError):
        return None
    if not isinstance(metadata, dict):
        return None
    stamped_owner = metadata.get("user_id")
    if not isinstance(stamped_owner, str) or stamped_owner != owner_id:
        return None

    normalized: dict[str, Any] = {}
    for field in _ROW_TEXT_FIELDS:
        value = row.get(field)
        if not isinstance(value, str):
            return None
        normalized[field] = value
    if not normalized["id"]:
        return None

    timestamp = row.get("timestamp")
    if isinstance(timestamp, bool) or not isinstance(timestamp, (str, int, float)):
        return None
    normalized["timestamp"] = timestamp

    tags = row.get("tags")
    if not isinstance(tags, (list, tuple)):
        return None
    if not all(isinstance(item, str) for item in tags):
        return None
    normalized_tags = list(tags)

    if app_type is not None and normalized["app_type"] != app_type:
        return None
    if tag is not None and tag not in normalized_tags:
        return None

    normalized["tags"] = normalized_tags
    return normalized


def _query_leg(
    table: Any,
    query: str | list[float],
    *,
    query_type: str,
    predicate: str,
    budget: int,
) -> list[Any]:
    return (
        table.search(query, query_type=query_type)
        .where(predicate, prefilter=True)
        .limit(budget)
        .to_list()
    )


def _stable_candidate_id(row: Any) -> str | None:
    if not isinstance(row, Mapping):
        return None
    row_id = row.get("id")
    if isinstance(row_id, str) and row_id:
        return row_id
    return None


def _merge_candidates(
    leg_candidates: Sequence[Sequence[Any]],
) -> list[Any]:
    """Merge ranked legs, dedupe by stable id, and rank consistently."""

    by_id: dict[str, list[Any]] = {}
    anonymous: list[list[Any]] = []
    position = 0
    for candidates in leg_candidates:
        for rank, row in enumerate(candidates):
            contribution = 1.0 / (_RRF_RANK_CONSTANT + rank + 1)
            stable_id = _stable_candidate_id(row)
            if stable_id is None:
                anonymous.append([contribution, position, row])
            elif stable_id in by_id:
                by_id[stable_id][0] += contribution
            else:
                by_id[stable_id] = [contribution, position, row]
            position += 1

    merged = list(by_id.values()) + anonymous
    merged.sort(key=lambda entry: (-entry[0], entry[1]))
    return [entry[2] for entry in merged]


def search_dashboard_communications(
    table: Any,
    *,
    owner_user_id: str,
    query: str,
    limit: int,
    app_type: str | None,
    tag: str | None,
    vector: Sequence[Real] | None = None,
) -> list[dict[str, Any]]:
    """Search an authorized workspace table with one bounded total budget.

    Text-only searches use the table's existing FTS index and never invoke an
    embedding model.  When ``vector`` is supplied, independent FTS and vector
    queries are run with the same pre-filter, then merged and deduplicated by
    stable row id using reciprocal-rank fusion.

    Only rows whose metadata JSON decodes to an object whose string ``user_id``
    exactly matches ``owner_user_id`` and whose app/tag match exactly are
    returned.  Returned rows are projected without metadata.  If candidates
    exhaust the total work budget before ``limit`` verified rows are found, a
    typed :class:`CommunicationSearchBudgetExhausted` exception is raised.
    """

    predicate = build_search_predicate(owner_user_id, app_type=app_type, tag=tag)
    validated_query = _validate_required_string(
        query, "query", _MAX_QUERY_LENGTH
    )
    validated_limit = _validate_limit(limit)
    validated_vector = _validate_vector(vector)
    budget = DEFAULT_WORK_BUDGET

    legs = [
        _query_leg(
            table,
            validated_query,
            query_type="fts",
            predicate=predicate,
            budget=budget,
        )
    ]
    if validated_vector is not None:
        legs.append(
            _query_leg(
                table,
                validated_vector,
                query_type="vector",
                predicate=predicate,
                budget=budget,
            )
        )

    merged = _merge_candidates(legs)
    verified: list[dict[str, Any]] = []
    scanned = 0
    for candidate in merged:
        if scanned >= budget:
            break
        scanned += 1
        normalized = _normalize_candidate(
            candidate,
            owner_id=owner_user_id,
            app_type=app_type,
            tag=tag,
        )
        if normalized is None:
            continue
        verified.append(normalized)
        if len(verified) >= validated_limit:
            break

    if len(verified) >= validated_limit:
        return verified
    if scanned >= budget:
        raise CommunicationSearchBudgetExhausted(
            budget=budget,
            scanned=scanned,
            verified=len(verified),
            requested_limit=validated_limit,
        )
    return verified


__all__ = [
    "CommunicationSearchBudgetExhausted",
    "DEFAULT_WORK_BUDGET",
    "MAX_RESULT_LIMIT",
    "build_search_predicate",
    "search_dashboard_communications",
]
