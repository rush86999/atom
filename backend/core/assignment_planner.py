"""Capability planner for durable assignments.

The existing GoalRun router decides ADVANCE/WAIT/REPLAN for a process; it is
not a typed assignment-plan generator and it cannot grant permissions. This
module turns an accepted objective plus explicit source/deliverable
descriptors into steps over the REGISTERED assignment adapters, then validates
the result before any work starts.

No business vocabulary is required: sources, deliverables, calculations and
outbound payloads are caller-supplied opaque descriptors. Unknown kinds or
unregistered adapters become validation errors or durable gaps, never invented
steps.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from core.assignment_executor import default_adapter_registry
import core.assignment_quote  # noqa: F401,E402  (registers quote.calculate)
from core.public_research import validate_literal_public_search_arguments
from core.public_search_plan import build_public_search_step
import core.quote_rows  # noqa: F401,E402  (registers quote.lines_from_rows)
from core.quote_rows import (
    price_date_columns,
    price_status_columns,
    price_term_columns,
    repeated_columns,
)
from core.reviewed_quantity_request import (
    ReviewedQuantityRequest,
    ReviewedQuantityRequestError,
)
from core.assignment_resources import resource_binding
from core.assignment_plan import (
    ASSIGNMENT_SCHEMA_VERSION,
    new_assignment,
    new_deliverable,
    new_step,
    new_teaching_snapshot,
    normalize_output_type,
    select_output_format,
    validate_assignment,
)
from core.action_effects import MUTATING_EFFECTS
from core.task_lifecycle import TaskLifecycleError

_DELIVERABLE_ADAPTERS = {
    "document": "artifact.document",
    "spreadsheet": "artifact.spreadsheet",
    "presentation": "artifact.presentation",
    "email_draft": "email.draft",
}
_DELIVERABLE_CRITERIA = {
    "document": "artifact_verified",
    "spreadsheet": "artifact_verified",
    "presentation": "artifact_verified",
    "email_draft": "draft_saved",
}
_SOURCE_ADAPTERS = {
    "workbook": "workbook.read",
    "document": "document.read",
}

_PRICE_LOOKUP_KEYS = frozenset({
    "item_column", "price_column", "currency_column",
})
_PRICE_LOOKUP_CONFIRMED_KEYS = frozenset({
    "item_column", "price_column", "confirmed_price_currency",
})
_PRICE_LOOKUP_LINE_FIELDS = frozenset({
    "item_id", "quantity", "unit", "price_basis", "pack_size", "currency",
})
_PRICE_LOOKUP_FORBIDDEN_LINE_FIELDS = frozenset({
    "unit_price", "source_ref", "evidence",
})

_MUTATING_ACTION_EFFECTS = MUTATING_EFFECTS


def _registered_action_effect(action: Any) -> str:
    effects = [str(item.get("effect") or "")
               for item in (getattr(action, "effects", None) or [])
               if isinstance(item, dict)]
    return "external" if any(
        effect.lower() in _MUTATING_ACTION_EFFECTS for effect in effects
    ) else ("read_only" if effects else "external")


def _action_steps(
    actions: Sequence[Dict[str, Any]],
    *,
    depends_on: Sequence[str],
) -> List[Dict[str, Any]]:
    """Create registered-action steps without inventing an action name."""
    from core.action_registry import action_registry

    steps: List[Dict[str, Any]] = []
    for index, raw in enumerate(actions or []):
        spec = dict(raw or {})
        name = str(spec.get("action") or "").strip()
        action = action_registry.get_action(name)
        if action is None:
            raise AssignmentPlanError(
                f"registered action '{name or '(missing)'}' is not available")
        effect = _registered_action_effect(action)
        step_id = str(spec.get("step_id") or f"action-{index + 1}")
        arguments = spec.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise AssignmentPlanError(
                f"registered action '{name}' arguments must be a mapping")
        step = new_step(
            step_id=step_id,
            title=str(spec.get("title") or f"Run {name}"),
            operation_type="outbound" if effect == "external" else "retrieve",
            adapter="action.registry",
            depends_on=list(depends_on),
            inputs={
                "action": name,
                "arguments": arguments,
                "target": dict(spec.get("target") or {}),
                "permitted_fields": list(spec.get("permitted_fields") or []),
                "expected_version": spec.get("expected_version"),
            },
            effect=effect,
            approval_required=bool(
                spec.get("approval_required", effect == "external")),
            approval_purpose=str(
                spec.get("approval_purpose")
                or f"Apply the registered action '{name}'"),
            requires=list(spec.get("requires") or []),
        )
        steps.append(step)
    return steps



class AssignmentPlanError(TaskLifecycleError):
    """The proposed assignment plan is not executable as declared."""


_PUBLIC_CITATIONS_MODE = "public_citations"
_PUBLIC_SEARCH_APPROVAL_PURPOSE = (
    "Run a public search for public citation candidates."
)


def _normalized_public_search_arguments(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise AssignmentPlanError("public_search must be an object")
    allowed = {"query", "publisher_domain", "publisher"}
    if any(key not in allowed for key in raw):
        raise AssignmentPlanError("public_search contains unsupported fields")
    if "publisher" in raw:
        if "publisher_domain" in raw:
            raise AssignmentPlanError(
                "public_search must not supply both publisher and "
                "publisher_domain")
        raw = {
            **{key: value for key, value in raw.items() if key != "publisher"},
            "publisher_domain": raw["publisher"],
        }
    try:
        query, domain = validate_literal_public_search_arguments(raw)
    except ValueError as exc:
        raise AssignmentPlanError(str(exc)) from None
    return {"query": query, "publisher_domain": domain}


def _is_public_citations_mode_step(step: Any) -> bool:
    if not isinstance(step, Mapping):
        return False
    inputs = step.get("inputs")
    return isinstance(inputs, Mapping) and inputs.get("mode") == (
        _PUBLIC_CITATIONS_MODE)


def _is_canonical_public_citation_step(step: Any) -> bool:
    if not isinstance(step, Mapping):
        return False
    if step.get("adapter") != "external.research":
        return False
    if step.get("operation_type") != "retrieve":
        return False
    if step.get("effect") != "read_only":
        return False
    if step.get("standing_authorization"):
        return False
    approval = step.get("approval")
    if not isinstance(approval, Mapping):
        return False
    if approval.get("required") is not True:
        return False
    if str(approval.get("purpose") or "") != _PUBLIC_SEARCH_APPROVAL_PURPOSE:
        return False
    inputs = step.get("inputs")
    if not isinstance(inputs, Mapping):
        return False
    if set(inputs) != {"mode", "arguments"}:
        return False
    if inputs.get("mode") != _PUBLIC_CITATIONS_MODE:
        return False
    arguments = inputs.get("arguments")
    if not isinstance(arguments, Mapping):
        return False
    if any(key not in {"query", "publisher_domain"} for key in arguments):
        return False
    try:
        query, domain = validate_literal_public_search_arguments(arguments)
    except ValueError:
        return False
    if arguments.get("query") != query:
        return False
    if arguments.get("publisher_domain") != domain:
        return False
    return True


def _only_canonical_public_citations(assignment: Any) -> bool:
    steps = assignment.get("steps") or []
    research_ids = {
        step["step_id"] for step in steps
        if _is_canonical_public_citation_step(step)
    }
    return bool(research_ids) and all(
        step["step_id"] in research_ids
        or (
            step.get("adapter") == "artifact.document"
            and step.get("operation_type") == "present"
            and step.get("effect") == "local"
            and not step.get("standing_authorization")
            and bool(step.get("depends_on"))
            and set(step["depends_on"]) <= research_ids
        )
        for step in steps
    )


def _canonical_reviewed_service_price(value: Any) -> Optional[Dict[str, Any]]:
    """Accept only the server resolver's line-item + non-empty receipt pair."""
    if not isinstance(value, Mapping):
        return None
    line_item = value.get("line_item")
    receipt = value.get("receipt")
    calculation = value.get("calculation")
    term_receipt = value.get("term_receipt")
    if (not isinstance(line_item, Mapping)
            or not isinstance(receipt, Mapping)
            or not receipt
            or not isinstance(calculation, Mapping)
            or not isinstance(term_receipt, Mapping)
            or not term_receipt):
        return None
    item_id = line_item.get("item_id")
    if (not isinstance(item_id, str) or not item_id
            or item_id != item_id.strip()):
        return None
    return {
        "line_item": dict(line_item),
        "receipt": dict(receipt),
        "calculation": dict(calculation),
        "term_receipt": dict(term_receipt),
    }


def _only_verified_reviewed_service_price(
    assignment: Any,
    verified: Any,
) -> bool:
    """Admit only the trusted, source-free quote calculation and nothing else."""
    evidence = _canonical_reviewed_service_price(verified)
    if evidence is None:
        return False
    line_item = evidence["line_item"]
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return False
    recorded = provenance.get("reviewed_service_price")
    if not isinstance(recorded, Mapping):
        return False
    if set(recorded) != {"quote_item_id", "receipt", "term_receipt"}:
        return False
    if recorded.get("quote_item_id") != line_item["item_id"]:
        return False
    receipt = recorded.get("receipt")
    if not isinstance(receipt, Mapping) or any(
            receipt.get(key) != evidence["receipt"].get(key)
            for key in ("lesson_id", "candidate_id", "digest", "revision")):
        return False

    steps = assignment.get("steps")
    if not isinstance(steps, list) or not steps:
        return False
    for candidate in steps:
        if not isinstance(candidate, Mapping):
            return False
        if candidate.get("effect") != "local":
            return False
        if (candidate.get("standing_authorization")
                or candidate.get("approval_required")):
            return False
        approval = candidate.get("approval")
        if approval and (
                not isinstance(approval, Mapping)
                or approval.get("required")):
            return False
    step = steps[0]
    if step.get("adapter") != "quote.calculate":
        return False
    if step.get("operation_type") != "calculate":
        return False
    if step.get("depends_on"):
        return False
    inputs = step.get("inputs")
    if (not isinstance(inputs, Mapping)
            or inputs.get("reviewed_service_price_receipt") != evidence["receipt"]
            or inputs.get("term_receipt") != evidence["term_receipt"]):
        return False
    lines = inputs.get("line_items")
    if not isinstance(lines, list) or len(lines) != 1:
        return False
    line = lines[0]
    if not isinstance(line, Mapping) or dict(line) != line_item:
        return False
    if any(key in inputs for key in ("fees", "payment_method", "price_lookup")):
        return False
    calculation = evidence["calculation"]
    if not (
        all(key in calculation and inputs.get(key) == calculation[key]
            for key in ("currency", "freight", "tax"))
        and not inputs.get("source_evidence")
        and not inputs.get("discount_rules")
    ):
        return False
    if len(steps) == 1:
        return True
    if len(steps) != 3:
        return False
    calculate_id = step.get("step_id")
    document, draft = steps[1], steps[2]
    if not isinstance(calculate_id, str) or not calculate_id:
        return False
    if (document.get("adapter") != "artifact.document"
            or document.get("operation_type") != "present"
            or list(document.get("depends_on") or []) != [calculate_id]):
        return False
    document_id = document.get("step_id")
    document_inputs = document.get("inputs")
    if (not isinstance(document_id, str) or not document_id
            or not isinstance(document_inputs, Mapping)
            or not document_inputs.get("path")
            or document_inputs.get("compose_from_results") is not True
            or str(document_inputs.get("content") or "").strip()):
        return False
    if (draft.get("adapter") != "email.draft"
            or draft.get("operation_type") != "outbound"):
        return False
    draft_dependencies = list(draft.get("depends_on") or [])
    if (len(draft_dependencies) != 2
            or set(draft_dependencies) != {calculate_id, document_id}):
        return False
    draft_inputs = draft.get("inputs")
    if not isinstance(draft_inputs, Mapping):
        return False
    if (draft_inputs.get("reply_from_total") is not True
            or draft_inputs.get("calculation_step") != calculate_id
            or draft_inputs.get("reply_document_step") != document_id):
        return False
    if (draft_inputs.get("to") or draft_inputs.get("cc")
            or draft_inputs.get("recipient")
            or draft_inputs.get("recipients")
            or draft_inputs.get("compose_from_results")
            or str(draft_inputs.get("body") or "").strip()):
        return False
    return True


def _bounded(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _source_step(
    source: Dict[str, Any],
    index: int,
    *,
    aggregate: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    kind = str(source.get("kind") or "").strip().lower()
    representation = str(source.get("representation") or "").strip().lower()
    if representation == "parquet_frame":
        adapter = "dataset.aggregate" if aggregate else "dataset.read"
    elif representation == "document_text":
        adapter = "document.text"
    elif representation in ("xlsx", "file"):
        adapter = "workbook.read" if kind == "workbook" else "document.read"
    else:
        adapter = _SOURCE_ADAPTERS.get(kind)
    if not adapter:
        raise AssignmentPlanError(
            f"unsupported source kind '{kind}'; supported: "
            f"{sorted(_SOURCE_ADAPTERS)}")
    binding = resource_binding(source)
    if not binding.get("resource_id") and not binding.get("dataset_name"):
        raise AssignmentPlanError(
            f"source {kind!r} requires a server-resolved resource binding")
    inputs: Dict[str, Any] = {"resource_binding": binding}
    if source.get("path") and (
            source.get("internal_fixture")
            or source.get("document_id")):
        # Server-resolved path only; catalog parquet paths stay behind the
        # resource binding, and a caller can never supply a raw path.
        inputs["path"] = str(source["path"])
    if kind == "workbook":
        for key in ("sheet", "columns", "filters", "header_row", "max_rows"):
            if source.get(key) is not None:
                inputs[key] = source[key]
        if adapter == "workbook.read" and source.get("formula_column"):
            inputs["formula_column"] = source["formula_column"]
    elif representation == "parquet_frame":
        for key in ("columns", "filters", "max_rows"):
            if source.get(key) is not None:
                inputs[key] = source[key]
    if adapter == "dataset.read" and source.get("formula_column"):
        formula_column = source["formula_column"]
        formula_row = source.get("formula_row")
        if source.get("formula_row_from_quote_item") is True and formula_row is None:
            # Server-selected single quote item mode: the executor derives the
            # original row from the already-authorized catalog read after the
            # route adds the exact quote-item predicate. No row is supplied or
            # guessed here.
            inputs["formula_column"] = formula_column
            inputs["formula_row_from_quote_item"] = True
        elif formula_row is not None:
            inputs.update(formula_column=formula_column, formula_row=formula_row)
            inputs["filters"] = [
                *(inputs.get("filters") or []),
                {"column": "__sheet_row", "operator": "eq", "value": formula_row},
            ]
        else:
            # No caller-selected row: only the server-sealed route below may
            # bind the item-derived mode. An unsealed step reaches the
            # executor without formula_row and pauses instead of guessing.
            inputs["formula_column"] = formula_column
    if aggregate:
        inputs["operation"] = str(
            aggregate.get("operation") or "sum").strip().lower()
        if "identity_column" in aggregate:
            inputs["identity_column"] = aggregate["identity_column"]
        if aggregate.get("value_column"):
            inputs["value_column"] = str(aggregate["value_column"])
        if aggregate.get("filters") is not None:
            inputs["filters"] = aggregate["filters"]
        if "unit_column" in aggregate:
            inputs["unit_column"] = aggregate["unit_column"]
        if "measurement_unit" in aggregate:
            inputs["measurement_unit"] = aggregate["measurement_unit"]
        display_name = str(
            source.get("original_file_name") or source.get("file_name")
            or source.get("resource_id") or "").strip()
        return new_step(
            step_id=f"source-{index}",
            title=(f"Aggregate {display_name}" if display_name
                   else f"Aggregate {kind} source"),
            operation_type="calculate",
            adapter=adapter,
            inputs=inputs,
            effect="local",
            requires=list(source.get("requires") or []),
        )
    display_name = str(
        source.get("original_file_name") or source.get("file_name")
        or source.get("resource_id") or "").strip()
    return new_step(
        step_id=f"source-{index}",
        title=(f"Read {display_name}" if display_name
               else f"Read {kind} source"),
        operation_type="retrieve",
        adapter=adapter,
        inputs=inputs,
        effect="read_only",
        requires=list(source.get("requires") or []),
    )


def _aggregate_sources_step(
    sources: Sequence[Dict[str, Any]],
    aggregate: Dict[str, Any],
) -> Dict[str, Any]:
    """Aggregate the WHOLE accepted source scope as one calculation.

    A calculation that names no source applies to every accepted source. The
    alternative — silently aggregating the first source and merely reading the
    rest — serves a partial total as if it were the requested one (the
    2026-11-13 full-population workbook: 1,758.00 served where the 20 data
    sheets total 34,533). Every binding is aggregated and combined by the
    dataset.aggregate adapter, so a source that cannot be aggregated fails the
    calculation with a named gap instead of being dropped.
    """
    bindings = [resource_binding(dict(source)) for source in sources]
    from core.assignment_resources import (
        duplicate_resource_binding_positions,
    )
    duplicate = duplicate_resource_binding_positions(bindings)
    if duplicate is not None:
        first_position, repeated_position = duplicate
        repeated_sheet = str(
            bindings[repeated_position - 1].get("sheet") or "")
        raise AssignmentPlanError(
            "The multi-source aggregate repeats sheet "
            f"{repeated_sheet!r} at source positions {first_position} and "
            f"{repeated_position}. Each sheet can be aggregated only once; "
            "remove the repeated sheet and re-plan.")
    file_names = {
        str(source.get("original_file_name") or source.get("file_name") or "")
        for source in sources
    }
    display_name = file_names.pop() if len(file_names) == 1 else ""
    inputs: Dict[str, Any] = {
        "resource_bindings": bindings,
        "source_count": len(bindings),
        "operation": str(aggregate.get("operation") or "sum").strip().lower(),
    }
    if "identity_column" in aggregate:
        inputs["identity_column"] = aggregate["identity_column"]
    if aggregate.get("value_column"):
        inputs["value_column"] = str(aggregate["value_column"])
    if aggregate.get("filters") is not None:
        inputs["filters"] = aggregate["filters"]
    if "unit_column" in aggregate:
        inputs["unit_column"] = aggregate["unit_column"]
    if "measurement_unit" in aggregate:
        inputs["measurement_unit"] = aggregate["measurement_unit"]
    requires: List[str] = []
    for source in sources:
        for item in source.get("requires") or []:
            text = str(item or "").strip()
            if text and text not in requires:
                requires.append(text)
    return new_step(
        step_id="source-1",
        title=(f"Aggregate {display_name} across {len(bindings)} sources"
               if display_name else f"Aggregate {len(bindings)} sources"),
        operation_type="calculate",
        adapter="dataset.aggregate",
        inputs=inputs,
        effect="local",
        requires=requires,
    )


def _reply_from_total_requested(deliverable: Dict[str, Any]) -> bool:
    """Only an explicit email_draft opt-in enables reply-from-total mode."""
    return (
        str(deliverable.get("kind") or "").strip().lower() == "email_draft"
        and deliverable.get("reply_from_total") is True
    )


def _validate_reply_total_calculation(
    calculation: Optional[Dict[str, Any]],
    aggregate: Optional[Dict[str, Any]],
) -> None:
    """A reply total must be a quote line-item, sum or explicit row count."""
    line_items = (
        calculation.get("line_items")
        if isinstance(calculation, dict) else None)
    if isinstance(line_items, list) and line_items:
        return
    if isinstance(aggregate, dict):
        operation = str(aggregate.get("operation") or "sum").strip().lower()
        if operation == "sum":
            return
        if operation == "count" and not aggregate.get("value_column"):
            return
        raise AssignmentPlanError(
            "reply_from_total requires a quote line-item calculation, a sum "
            "aggregate, or an explicit row count without value_column; "
            f"aggregate operation '{operation}' is not a quote total")
    raise AssignmentPlanError(
        "reply_from_total requires a validated quote calculation (line items, "
        "a sum aggregate, or a row count); no calculation method was supplied")


def _exact_currency_code(value: Any) -> bool:
    """An explicitly confirmed ISO-style code, never inferred or normalised."""
    return (
        isinstance(value, str)
        and len(value) == 3
        and all("A" <= character <= "Z" for character in value)
    )


def _obvious_currency_header(column: Any) -> bool:
    """Whether a source header is an obvious Currency/Currency Code field."""
    if not isinstance(column, str):
        return False
    normalized = "".join(
        character for character in column.lower() if character.isalnum())
    return normalized in ("currency", "currencycode")


def _price_lookup_mapping(
    calculation: Optional[Dict[str, Any]],
) -> Optional[Dict[str, str]]:
    """Return one opt-in verified price-lookup mapping, if supplied."""
    if not isinstance(calculation, dict) or "price_lookup" not in calculation:
        return None
    raw = calculation.get("price_lookup")
    if not isinstance(raw, dict):
        raise AssignmentPlanError("calculation.price_lookup must be an object")
    keys = set(raw)
    if keys == _PRICE_LOOKUP_KEYS:
        column_keys = ("item_column", "price_column", "currency_column")
        confirmed = False
    elif keys == _PRICE_LOOKUP_CONFIRMED_KEYS:
        column_keys = ("item_column", "price_column")
        confirmed = True
    else:
        raise AssignmentPlanError(
            "calculation.price_lookup must contain exactly "
            f"{sorted(_PRICE_LOOKUP_KEYS)} or "
            f"{sorted(_PRICE_LOOKUP_CONFIRMED_KEYS)}; got {sorted(keys)}")
    mapping: Dict[str, str] = {}
    for key in column_keys:
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            raise AssignmentPlanError(
                f"calculation.price_lookup.{key} must be a non-empty column name")
        column = value.strip()
        if column.startswith("_"):
            raise AssignmentPlanError(
                f"calculation.price_lookup.{key} must not name a hidden column")
        mapping[key] = column
    if len(set(mapping.values())) != len(mapping):
        raise AssignmentPlanError(
            "calculation.price_lookup columns must be distinct real columns")
    if confirmed:
        currency = raw.get("confirmed_price_currency")
        if not _exact_currency_code(currency):
            raise AssignmentPlanError(
                "calculation.price_lookup.confirmed_price_currency must be "
                "exactly three uppercase ASCII letters")
        mapping["confirmed_price_currency"] = currency
    return mapping


def _validate_price_lookup_source_columns(
    mapping: Dict[str, str],
    source: Dict[str, Any],
) -> None:
    """The mapping must name real columns of the resolved source."""
    columns = {
        column for column in (source.get("columns") or [])
        if isinstance(column, str)
    }
    confirmed = "confirmed_price_currency" in mapping
    if confirmed and any(_obvious_currency_header(column) for column in columns):
        raise AssignmentPlanError(
            "calculation.price_lookup.confirmed_price_currency is not allowed "
            "when the source has an obvious Currency or Currency Code header; "
            "use the existing currency_column row method")
    column_keys = (
        ("item_column", "price_column") if confirmed
        else ("item_column", "price_column", "currency_column"))
    for key in column_keys:
        column = mapping[key]
        if column not in columns:
            raise AssignmentPlanError(
                f"calculation.price_lookup.{key} must name a resolved "
                f"source.columns entry; {column!r} is not present")


def _price_lookup_line_items(
    line_items: Sequence[Dict[str, Any]],
    calculation: Dict[str, Any],
    mapping: Optional[Dict[str, str]] = None,
) -> List[str]:
    """Validate the literal quote lines that will receive looked-up prices."""
    if not isinstance(line_items, list) or not line_items:
        raise AssignmentPlanError(
            "a price_lookup calculation requires explicit line items")
    if len(line_items) > 500:
        raise AssignmentPlanError(
            "a price_lookup calculation accepts at most 500 line items")
    currency = str(calculation.get("currency") or "").strip().upper()
    if not currency:
        raise AssignmentPlanError(
            "a price_lookup calculation requires an explicit document currency")
    confirmed_currency = (
        mapping or {}).get("confirmed_price_currency")
    if confirmed_currency is not None:
        if not _exact_currency_code(confirmed_currency):
            raise AssignmentPlanError(
                "calculation.price_lookup.confirmed_price_currency must be "
                "exactly three uppercase ASCII letters")
        if confirmed_currency != currency:
            raise AssignmentPlanError(
                "calculation.price_lookup.confirmed_price_currency must match "
                f"the document currency {currency}")
    seen: set[str] = set()
    item_ids: List[str] = []
    for index, raw in enumerate(line_items):
        if not isinstance(raw, dict):
            raise AssignmentPlanError(
                f"price_lookup line {index + 1} must be an object")
        for field in _PRICE_LOOKUP_FORBIDDEN_LINE_FIELDS:
            if field in raw:
                raise AssignmentPlanError(
                    f"price_lookup line {index + 1} must not supply {field}; "
                    "the verified price read is the only authority")
        unknown = sorted(set(raw) - _PRICE_LOOKUP_LINE_FIELDS)
        if unknown:
            raise AssignmentPlanError(
                f"price_lookup line {index + 1} has unknown properties "
                f"{unknown}; allowed: {sorted(_PRICE_LOOKUP_LINE_FIELDS)}")
        item_id = raw.get("item_id")
        if not isinstance(item_id, str) or not item_id or item_id != item_id.strip():
            raise AssignmentPlanError(
                f"price_lookup line {index + 1} requires an exact item_id string")
        if item_id in seen:
            raise AssignmentPlanError(
                f"price_lookup line items contain duplicate item_id {item_id!r}")
        seen.add(item_id)
        item_ids.append(item_id)
        if raw.get("quantity") in (None, ""):
            raise AssignmentPlanError(
                f"price_lookup line {item_id} requires an explicit quantity")
        unit = raw.get("unit")
        if not isinstance(unit, str) or not unit.strip():
            raise AssignmentPlanError(
                f"price_lookup line {item_id} requires an explicit unit")
        price_basis = raw.get("price_basis")
        if not isinstance(price_basis, str) or not price_basis.strip():
            raise AssignmentPlanError(
                f"price_lookup line {item_id} requires an explicit price_basis")
        pack_size = raw.get("pack_size")
        if isinstance(pack_size, bool) or pack_size not in (1, "1"):
            raise AssignmentPlanError(
                f"price_lookup line {item_id} requires pack_size 1")
        line_currency = raw.get("currency")
        if not isinstance(line_currency, str) or not line_currency.strip():
            raise AssignmentPlanError(
                f"price_lookup line {item_id} requires an explicit currency")
        if line_currency.strip().upper() != currency:
            raise AssignmentPlanError(
                f"price_lookup line {item_id} currency {line_currency!r} does "
                f"not match document currency {currency}")
        if (confirmed_currency is not None
                and line_currency.strip().upper() != confirmed_currency):
            raise AssignmentPlanError(
                f"price_lookup line {item_id} currency {line_currency!r} does "
                "not match the confirmed price currency "
                f"{confirmed_currency}")
    return item_ids


def _price_lookup_source(
    sources: Optional[Sequence[Dict[str, Any]]],
) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """Require one server-resolved, versioned Parquet source for the lookup."""
    if not isinstance(sources, (list, tuple)) or len(sources) != 1:
        raise AssignmentPlanError(
            "price_lookup requires exactly one resolved parquet_frame source")
    source = dict(sources[0] or {})
    if str(source.get("representation") or "").strip().lower() != "parquet_frame":
        raise AssignmentPlanError(
            "price_lookup requires a materialized parquet_frame source")
    binding = resource_binding(source)
    if not binding.get("resource_id"):
        raise AssignmentPlanError(
            "price_lookup requires a server-resolved resource binding")
    version = str(
        source.get("source_version") or source.get("version")
        or binding.get("source_version") or binding.get("version") or "").strip()
    if not version:
        raise AssignmentPlanError(
            "price_lookup requires a resolved source version")
    return source, binding, version


def _validate_reply_total_deliverables(
    reply_deliverables: Sequence[Dict[str, Any]],
    *,
    calculation: Optional[Dict[str, Any]],
    aggregate: Optional[Dict[str, Any]],
    calculation_step: Optional[str],
    document_step: Optional[str],
    outbound: Optional[Dict[str, Any]],
    actions: Optional[Sequence[Dict[str, Any]]],
) -> None:
    """Reject every mixed or ungrounded reply-from-total plan."""
    if not reply_deliverables:
        return
    if outbound:
        raise AssignmentPlanError(
            "reply_from_total cannot be mixed with an outbound send")
    if actions:
        raise AssignmentPlanError(
            "reply_from_total cannot be mixed with registered actions")
    for deliverable in reply_deliverables:
        for field in ("to", "cc", "recipient", "recipients"):
            value = deliverable.get(field)
            present = (
                bool(value.strip()) if isinstance(value, str) else bool(value))
            if present:
                raise AssignmentPlanError(
                    "reply_from_total does not accept a recipient; the draft "
                    "is prepared without choosing one")
        for field in ("attachments", "attachment_ids", "attachment_hashes"):
            if deliverable.get(field):
                raise AssignmentPlanError(
                    "reply_from_total does not accept attachments")
        if str(deliverable.get("body") or "").strip():
            raise AssignmentPlanError(
                "reply_from_total composes the body; explicit body content is "
                "not allowed")
    _validate_reply_total_calculation(calculation, aggregate)
    if not calculation_step:
        raise AssignmentPlanError(
            "reply_from_total requires a real calculation step")
    if not document_step:
        raise AssignmentPlanError(
            "reply_from_total requires one paired document deliverable")


def _deliverable_step(
    deliverable: Dict[str, Any],
    *,
    index: int,
    depends_on: Sequence[str],
    teaching: Dict[str, Any],
    objective: str,
    calculation_step: Optional[str],
    source_step: Optional[str],
    transport_adapter: Optional[str],
    reply_document_step: Optional[str] = None,
) -> List[Dict[str, Any]]:
    kind = str(deliverable.get("kind") or "").strip().lower()
    if kind not in _DELIVERABLE_ADAPTERS:
        raise AssignmentPlanError(
            f"unsupported deliverable kind '{kind}'; supported: "
            f"{sorted(_DELIVERABLE_ADAPTERS)}")
    step_id = str(deliverable.get("step_id") or f"deliverable-{index}")
    if kind == "email_draft":
        draft_id = step_id
        body = str(deliverable.get("body") or "").strip()
        reply_from_total = _reply_from_total_requested(deliverable)
        compose = False
        if reply_from_total:
            if body:
                raise AssignmentPlanError(
                    "reply_from_total composes the body; explicit body content "
                    "is not allowed")
            if not calculation_step or not reply_document_step:
                raise AssignmentPlanError(
                    "reply_from_total requires a validated calculation and a "
                    "paired document step")
        else:
            if not body and calculation_step:
                compose = True
            if not body and not compose:
                raise AssignmentPlanError(
                    "an email draft requires explicit body content or a "
                    "validated result to compose from")
        draft_depends = list(depends_on)
        format_spec = select_output_format(teaching, "email")
        inputs = {
            "to": deliverable.get("to") or [],
            "cc": deliverable.get("cc") or [],
            "subject": deliverable.get("subject")
            or ("Requested total" if reply_from_total
                else _bounded(objective, 200)),
            "body": body,
            "compose_from_results": compose,
            "format_spec": format_spec,
            "deliverable_id": str(
                deliverable.get("deliverable_id")
                or f"del-{step_id}"),
        }
        if reply_from_total:
            inputs.update({
                "reply_from_total": True,
                "calculation_step": calculation_step,
                "reply_document_step": reply_document_step,
            })
            if reply_document_step not in draft_depends:
                draft_depends.append(reply_document_step)
        draft = new_step(
            step_id=draft_id,
            title=f"Prepare {deliverable.get('description') or 'email draft'}",
            operation_type="outbound",
            adapter="email.draft",
            depends_on=draft_depends,
            inputs=inputs,
            effect="local",
            requires=list(deliverable.get("requires") or []),
        )
        return [draft]

    adapter = _DELIVERABLE_ADAPTERS[kind]
    format_spec = select_output_format(
        teaching, normalize_output_type(kind))
    inputs: Dict[str, Any] = {
        "path": deliverable.get("path"),
        "title": deliverable.get("title") or _bounded(objective, 200),
        "format_spec": format_spec,
        "deliverable_id": str(
            deliverable.get("deliverable_id") or f"del-{step_id}"),
    }
    if kind == "spreadsheet":
        rows = deliverable.get("rows")
        if isinstance(rows, list) and rows:
            inputs["rows"] = rows
        elif source_step:
            inputs["rows"] = f"${{{source_step}.rows}}"
            inputs["compose_from_results"] = True
        else:
            raise AssignmentPlanError(
                "a spreadsheet deliverable requires explicit rows or a "
                "validated source read")
    else:
        content = str(deliverable.get("content") or "").strip()
        if content:
            inputs["content"] = content
        elif calculation_step:
            inputs["content"] = ""
            inputs["compose_from_results"] = True
        else:
            raise AssignmentPlanError(
                "a grounded deliverable requires explicit content or a "
                "validated calculation; generic prose is not a deliverable")
    if not inputs.get("path"):
        raise AssignmentPlanError(
            f"deliverable {kind!r} requires an output path")
    step = new_step(
        step_id=step_id,
        title=f"Render {deliverable.get('description') or kind}",
        operation_type="present",
        adapter=adapter,
        depends_on=list(depends_on),
        inputs=inputs,
        effect="local",
        requires=list(deliverable.get("requires") or []),
    )
    return [step]


def _send_step(
    outbound: Dict[str, Any],
    *,
    step_id: str,
    depends_on: Sequence[str],
    draft_step: Optional[str],
    transport_adapter: Optional[str],
    teaching: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    adapter = transport_adapter or "email.send_outlook"
    if adapter == "email.send_outlook" and os.getenv(
            "ATOM_ASSIGNMENT_ALLOW_LIVE_SEND", "0") != "1":
        raise AssignmentPlanError(
            "production email sending is not authorized in this release; "
            "use a draft-and-approval deliverable or the isolated controlled "
            "outbox adapter")
    if adapter == "email.send_outlook" and not outbound.get("canvas_id"):
        raise AssignmentPlanError(
            "the Outlook send adapter requires an existing prepared canvas_id; "
            "without one, use a draft-only step")
    attachment_ids = [
        str(item).strip() for item in (outbound.get("attachment_ids") or [])
        if str(item).strip()
    ]
    attachment_hashes = {
        str(key).strip(): str(value).strip()
        for key, value in (outbound.get("attachment_hashes") or {}).items()
        if str(key).strip()
    }
    if attachment_ids and not attachment_hashes:
        raise AssignmentPlanError(
            "outbound attachments require an exact sha256 binding; "
            "attachment ids alone can resolve to changed bytes")
    if attachment_hashes and not attachment_ids:
        raise AssignmentPlanError(
            "attachment sha256 bindings require matching attachment ids")
    if set(attachment_hashes) != set(attachment_ids):
        raise AssignmentPlanError(
            "attachment sha256 bindings must name exactly the sent attachments")
    format_spec = select_output_format(teaching or {}, "email")
    inputs: Dict[str, Any] = {
        "to": outbound.get("to") or [],
        "cc": outbound.get("cc") or [],
        "subject": outbound.get("subject") or "",
        "body": str(outbound.get("body") or ""),
        "attachment_ids": attachment_ids,
        "attachment_hashes": attachment_hashes,
        "format_spec": format_spec,
        "deliverable_id": str(
            outbound.get("deliverable_id") or "del-send"),
    }
    if not inputs["body"].strip():
        if outbound.get("compose_from_results"):
            inputs["compose_from_results"] = True
        else:
            raise AssignmentPlanError(
                "an outbound effect requires explicit body content or a "
                "validated result to compose from")
    if draft_step:
        inputs["canvas_id"] = outbound.get("canvas_id") or ""
        inputs["draft_revision"] = {
            "$ref": f"{draft_step}.artifact.revision"}
    inputs["deliverable_id"] = str(
        outbound.get("deliverable_id") or "del-send")
    return new_step(
        step_id=step_id,
        title="Send the approved response",
        operation_type="outbound",
        adapter=adapter,
        depends_on=list(depends_on),
        inputs=inputs,
        effect="external",
        approval_required=True,
        approval_purpose="Send the prepared response",
        requires=list(outbound.get("requires") or []),
    )


def plan_assignment(
    *,
    objective: str,
    sources: Optional[Sequence[Dict[str, Any]]] = None,
    authorized_sources: Optional[Sequence[Dict[str, Any]]] = None,
    deliverables: Optional[Sequence[Dict[str, Any]]] = None,
    calculation: Optional[Dict[str, Any]] = None,
    outbound: Optional[Dict[str, Any]] = None,
    actions: Optional[Sequence[Dict[str, Any]]] = None,
    public_search: Optional[Dict[str, Any]] = None,
    wait: Optional[Dict[str, Any]] = None,
    teaching_snapshot: Optional[Dict[str, Any]] = None,
    authorized_actions: Optional[Sequence[str]] = None,
    employee_id: str = "",
    workspace_id: str = "",
    tenant_id: str = "",
    agent_id: Optional[str] = None,
    transport_adapter: Optional[str] = None,
    provenance: Optional[Dict[str, Any]] = None,
    proposed_steps: Optional[Sequence[Dict[str, Any]]] = None,
    evidence_reads: Optional[Sequence[Dict[str, Any]]] = None,
    standing_authority: Optional[Dict[str, Any]] = None,
    budget: Optional[Dict[str, Any]] = None,
    facts: Optional[Sequence[Dict[str, Any]]] = None,
    workload_scope: Optional[Any] = None,
    initial_questions: Optional[Sequence[Dict[str, Any]]] = None,
    _verified_reviewed_service_price: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build and validate an assignment plan from opaque descriptors.

    ``workload_scope`` is SERVER-owned workload identity (resolved by the
    route from a registered repeat-task reference); callers never pass
    request payload here. It is persisted verbatim on the plan so the
    repeat-task route resolver reads durable, server-derived scope.
    """
    teaching = teaching_snapshot or new_teaching_snapshot(
        revision="untrained")
    price_lookup = _price_lookup_mapping(calculation)
    if price_lookup is not None and calculation.get("expression"):
        raise AssignmentPlanError(
            "price_lookup is only available with explicit line items")
    aggregate: Optional[Dict[str, Any]] = None
    if calculation and isinstance(calculation.get("aggregate"), dict):
        aggregate = dict(calculation["aggregate"])
        if calculation.get("expression") or calculation.get("line_items"):
            raise AssignmentPlanError(
                "a calculation cannot be both an expression/line-item "
                "calculation and a connected aggregate")
        if price_lookup is not None:
            raise AssignmentPlanError(
                "price_lookup cannot be combined with a connected aggregate")
        if "unit_column" in aggregate or "measurement_unit" in aggregate:
            from core.assignment_executor import valid_measurement_spec

            if not valid_measurement_spec(aggregate):
                raise AssignmentPlanError(
                    "aggregate measurement requires an explicit sum "
                    "operation and measurement fields")
    line_items = (
        list(calculation.get("line_items") or [])
        if calculation and isinstance(calculation.get("line_items"), list)
        else [])
    if line_items and calculation.get("expression"):
        raise AssignmentPlanError(
            "a calculation cannot be both an expression and line items")
    fees_supplied = (
        isinstance(calculation, dict) and "fees" in calculation)
    if fees_supplied:
        if price_lookup is not None:
            raise AssignmentPlanError(
                "calculation.fees is not allowed with price_lookup; the "
                "verified price evidence cannot attest fees")
        if not line_items:
            raise AssignmentPlanError(
                "calculation.fees requires a line-item calculation")
    payment_method_supplied = (
        isinstance(calculation, dict) and "payment_method" in calculation)
    if payment_method_supplied and not line_items:
        raise AssignmentPlanError(
            "calculation.payment_method requires a line-item calculation")
    try:
        quantity_request = ReviewedQuantityRequest.from_calculation(calculation)
    except ReviewedQuantityRequestError as exc:
        raise AssignmentPlanError(str(exc)) from None
    price_lookup_item_ids: List[str] = []
    price_lookup_binding: Optional[Dict[str, Any]] = None
    price_lookup_version = ""
    price_lookup_status_columns: List[str] = []
    price_lookup_date_columns: List[str] = []
    price_lookup_headers: Dict[str, List[str]] = {}
    if price_lookup is not None:
        price_lookup_item_ids = _price_lookup_line_items(
            line_items, calculation, price_lookup)
        price_lookup_source, price_lookup_binding, price_lookup_version = (
            _price_lookup_source(sources))
        _validate_price_lookup_source_columns(
            price_lookup, price_lookup_source)
        source_columns = list(price_lookup_source.get("columns") or [])
        price_lookup_headers = {
            "item": repeated_columns(
                price_lookup["item_column"], source_columns),
            "price": repeated_columns(
                price_lookup["price_column"], source_columns),
        }
        if "confirmed_price_currency" not in price_lookup:
            price_lookup_headers["currency"] = repeated_columns(
                price_lookup["currency_column"], source_columns)
        price_lookup_status_columns = price_status_columns(source_columns)
        price_lookup_date_columns = price_date_columns(source_columns)
        price_lookup_term_columns = price_term_columns(source_columns)
    aggregate_index = 0
    aggregate_all_sources = False
    if aggregate is not None:
        requested_index = calculation.get("source_index")
        # An aggregate that names no source addresses every accepted source.
        # Picking index 0 for a multi-source request is the silent-partial bug
        # this branch removes.
        aggregate_all_sources = (
            requested_index is None and len(sources or []) > 1)
        if aggregate_all_sources:
            aggregate_indexes = list(range(len(sources or [])))
        else:
            if requested_index is None:
                aggregate_index = 0
            elif type(requested_index) is int and requested_index >= 0:
                aggregate_index = requested_index
            elif (isinstance(requested_index, str) and requested_index.isascii()
                  and requested_index.isdigit()
                  and len(requested_index.lstrip("0") or "0") <= 19):
                aggregate_index = int(requested_index.lstrip("0") or "0")
            else:
                raise AssignmentPlanError(
                    "source_index must be a non-negative integer or a "
                    "decimal integer string")
            if aggregate_index >= len(sources or []):
                raise AssignmentPlanError(
                    "source_index names a source that is not in the accepted "
                    "source scope")
            aggregate_indexes = [aggregate_index]
        for index in aggregate_indexes:
            if str((sources or [])[index].get("representation")
                   or "") != "parquet_frame":
                raise AssignmentPlanError(
                    "a connected aggregate requires a materialized Parquet "
                    "dataset; an authorized workbook is read as rows")
    if aggregate_all_sources:
        source_steps = [_aggregate_sources_step(
            [dict(source) for source in sources or []], aggregate)]
    else:
        source_steps = [
            _source_step(
                dict(source), index + 1,
                aggregate=aggregate if index == aggregate_index else None,
            )
            for index, source in enumerate(sources or [])
        ]
    source_ids = [step["step_id"] for step in source_steps]
    if price_lookup is not None:
        # source-1 reads only the verified lookup columns for the exact quote
        # items; the quote step never receives a caller-supplied price. In
        # confirmation mode the price column is the only currency authority,
        # so no fabricated currency column is projected.
        source_inputs = source_steps[0]["inputs"]
        projected_columns: List[str] = []
        for kind in ("item", "price", "currency"):
            if kind == "currency" and "confirmed_price_currency" in price_lookup:
                continue
            headers = price_lookup_headers.get(kind) or [
                price_lookup[f"{kind}_column"]]
            for column in headers:
                if column not in projected_columns:
                    projected_columns.append(column)
        for column in price_lookup_status_columns:
            if column not in projected_columns:
                projected_columns.append(column)
        for column in price_lookup_date_columns + price_lookup_term_columns:
            if column not in projected_columns:
                projected_columns.append(column)
        source_inputs["columns"] = projected_columns
        source_inputs["filters"] = [{
            "column": price_lookup["item_column"],
            "operator": "in",
            "value": list(price_lookup_item_ids),
        }]
        source_inputs["max_rows"] = 500
    read_steps: List[Dict[str, Any]] = []
    read_ids: List[str] = []
    for index, raw in enumerate(evidence_reads or []):
        item = dict(raw)
        step_id = str(item.get("step_id") or f"evidence-{index + 1}")
        adapter = str(item.get("adapter") or "action.registry")
        inputs = item.get("inputs")
        if not isinstance(inputs, dict):
            inputs = {
                "action": item.get("action"),
                "arguments": dict(item.get("arguments") or {}),
            }
        read_steps.append(new_step(
            step_id=step_id,
            title=str(item.get("title") or f"Read evidence {index + 1}"),
            operation_type="retrieve", adapter=adapter,
            inputs=inputs, effect="read_only",
            requires=list(item.get("requires") or []),
        ))
        read_ids.append(step_id)
    public_steps: List[Dict[str, Any]] = []
    public_ids: List[str] = []
    if public_search is not None:
        normalized_public_search = _normalized_public_search_arguments(
            public_search)
        try:
            public_step = build_public_search_step(
                "public-search",
                normalized_public_search,
                authorized_actions=list(authorized_actions or []),
            )
        except PermissionError as exc:
            raise AssignmentPlanError(str(exc)) from None
        except ValueError as exc:
            raise AssignmentPlanError(str(exc)) from None
        public_steps.append(public_step)
        public_ids.append(public_step["step_id"])
    wait_step: Optional[str] = None
    wait_steps: List[Dict[str, Any]] = []
    if wait:
        correlation = str(wait.get("correlation_id") or "").strip()
        if not correlation:
            raise AssignmentPlanError(
                "a wait step requires a correlation_id")
        wait_step = "wait"
        wait_steps = [new_step(
            step_id=wait_step,
            title="Wait for the missing external fact",
            operation_type="retrieve",
            adapter=str(wait.get("adapter") or "assignment.controlled_wait"),
            depends_on=source_ids,
            inputs={
                "correlation_id": correlation,
                "party": wait.get("party") or "",
                "detail": wait.get("detail") or "",
                "fact": str(wait.get("fact") or "").strip(),
            },
            effect="read_only",
        )]
    calc_step: Optional[str] = None
    calc_steps: List[Dict[str, Any]] = []
    if quantity_request is not None:
        if line_items or aggregate is not None:
            raise AssignmentPlanError(
                "reviewed quantity cannot be combined with line items or an "
                "aggregate")
        if quantity_request.source_step_id not in [*source_ids, *read_ids]:
            raise AssignmentPlanError(
                "reviewed quantity must depend on a declared source step")
        calc_step = "calculate"
        calc_steps = [new_step(
            step_id=calc_step,
            title="Apply the reviewed quantity result",
            operation_type="calculate",
            adapter="formula.calculate",
            depends_on=(
                [quantity_request.source_step_id]
                + ([wait_step] if wait_step else [])),
            inputs=quantity_request.as_inputs(),
            effect="local",
        )]
    elif aggregate is not None:
        calc_step = source_ids[aggregate_index]
    elif line_items:
        calc_step = "calculate"
        from core.assignment_quote import (
            QuoteInputError,
            validate_discount_rules,
        )
        selected_rules = (
            calculation.get("discount_rules")
            or (teaching.get("output_requirements") or {}).get(
                "line_discount_rules")
            or [])
        try:
            validate_discount_rules(selected_rules)
        except QuoteInputError as exc:
            raise AssignmentPlanError(str(exc)) from exc
        source_evidence = [{
            "resource_id": source.get("resource_id"),
            "dataset_name": source.get("dataset_name"),
            "source": source.get("source"),
            "external_id": source.get("external_id"),
            "source_version": source.get("source_version"),
            "sheet": source.get("sheet"),
            "coverage": dict(source.get("coverage") or {}),
        } for source in (sources or []) if isinstance(source, dict)]
        calculation_inputs: Dict[str, Any] = {
            "line_items": line_items,
            "currency": calculation.get("currency"),
            "freight": calculation.get("freight"),
            "tax": calculation.get("tax"),
            "discount_rules": selected_rules,
            "as_of": calculation.get("as_of") or "",
            "rounding": calculation.get("rounding") or "half_up",
            "scale": int(calculation.get("scale") or 2),
            "rounding_authority": calculation.get(
                "rounding_authority") or "currency_minor_unit",
            "source_evidence": source_evidence,
        }
        if _verified_reviewed_service_price is not None:
            calculation_inputs["reviewed_service_price_receipt"] = (
                _verified_reviewed_service_price["receipt"])
            calculation_inputs["term_receipt"] = (
                _verified_reviewed_service_price["term_receipt"])
        if fees_supplied:
            calculation_inputs["fees"] = calculation["fees"]
        if payment_method_supplied:
            calculation_inputs["payment_method"] = calculation["payment_method"]
        if price_lookup is not None:
            lookup_inputs = {
                **price_lookup,
                "resource_id": price_lookup_binding.get("resource_id"),
                "source_version": price_lookup_version,
            }
            if price_lookup_status_columns:
                lookup_inputs["status_columns"] = list(
                    price_lookup_status_columns)
            if price_lookup_date_columns:
                lookup_inputs["date_columns"] = list(
                    price_lookup_date_columns)
            if price_lookup_term_columns:
                lookup_inputs["term_columns"] = list(
                    price_lookup_term_columns)
            if any(len(headers) > 1
                   for headers in price_lookup_headers.values()):
                lookup_inputs["mapped_columns"] = {
                    kind: list(headers)
                    for kind, headers in price_lookup_headers.items()
                    if headers
                }
            calculation_inputs["price_lookup"] = lookup_inputs
            calculation_inputs["source_binding"] = dict(
                price_lookup_binding or {})
        calc_steps = [new_step(
            step_id=calc_step,
            title="Calculate the requested line items",
            operation_type="calculate",
            adapter="quote.calculate",
            depends_on=(
                source_ids + read_ids
                + ([wait_step] if wait_step else [])),
            inputs=calculation_inputs,
            effect="local",
        )]
    elif calculation and calculation.get("expression"):
        calc_step = "calculate"
        calc_steps = [new_step(
            step_id=calc_step,
            title="Calculate the requested result",
            operation_type="calculate",
            adapter="formula.calculate",
            depends_on=source_ids + ([wait_step] if wait_step else []),
            inputs={
                "expression": calculation["expression"],
                "bindings": calculation.get("bindings") or {},
                "units": calculation.get("units") or {},
                "output_unit": calculation.get("output_unit") or "",
                "origin": calculation.get("origin") or {},
            },
            effect="local",
        )]
    if (calculation and not calculation.get("expression")
            and not line_items and aggregate is None
            and quantity_request is None):
        raise AssignmentPlanError(
            "a calculation requires an explicit expression, line items or a "
            "validated aggregate; a method gap cannot be invented")

    reply_deliverables = [
        dict(raw or {}) for raw in (deliverables or [])
        if _reply_from_total_requested(dict(raw or {}))]
    reply_document_step: Optional[str] = None
    if reply_deliverables:
        document_deliverables = [
            (index, dict(raw)) for index, raw in enumerate(deliverables or [])
            if str((raw or {}).get("kind") or "").strip().lower() == "document"
        ]
        if len(document_deliverables) > 1:
            raise AssignmentPlanError(
                "reply_from_total requires exactly one paired document "
                "deliverable")
        if document_deliverables:
            document_index, document = document_deliverables[0]
            if str(document.get("content") or "").strip():
                raise AssignmentPlanError(
                    "reply_from_total requires the paired document to be "
                    "composed from the calculation; custom document content is "
                    "not allowed")
            reply_document_step = str(
                document.get("step_id") or f"deliverable-{document_index + 1}")
        _validate_reply_total_deliverables(
            reply_deliverables,
            calculation=calculation,
            aggregate=aggregate,
            calculation_step=calc_step,
            document_step=reply_document_step,
            outbound=outbound,
            actions=actions,
        )
    if price_lookup is not None and not reply_deliverables:
        raise AssignmentPlanError(
            "price_lookup requires a paired reply_from_total email draft and "
            "document deliverable")

    deliverable_steps: List[Dict[str, Any]] = []
    deliverable_records: List[Dict[str, Any]] = []
    base_deps = (source_ids + read_ids + public_ids
                 + ([wait_step] if wait_step else [])
                 + ([calc_step] if calc_step else []))

    def _build_deliverable(index: int, raw: Dict[str, Any],
                           depends_on: Sequence[str]) -> None:
        deliverable = dict(raw)
        kind = str(deliverable.get("kind") or "").strip().lower()
        steps = _deliverable_step(
            deliverable,
            index=index + 1,
            depends_on=list(depends_on),
            teaching=teaching,
            objective=objective,
            calculation_step=calc_step,
            source_step=source_ids[0] if source_ids else None,
            transport_adapter=transport_adapter,
            reply_document_step=(
                reply_document_step
                if _reply_from_total_requested(deliverable) else None),
        )
        deliverable_steps.extend(steps)
        deliverable_records.append(new_deliverable(
            deliverable_id=str(
                deliverable.get("deliverable_id")
                or f"del-{steps[0]['step_id']}"),
            kind=kind,
            description=str(deliverable.get("description") or kind),
            required=bool(deliverable.get("required", True)),
            step_id=steps[0]["step_id"],
        ))

    # Documents/spreadsheets are prepared before registered commercial
    # actions; the email draft then follows the accepted update.
    for index, raw in enumerate(deliverables or []):
        if str((raw or {}).get("kind") or "").strip().lower() == "email_draft":
            continue
        _build_deliverable(index, raw, base_deps)
    document_step_ids = [step["step_id"] for step in deliverable_steps]
    action_steps = _action_steps(
        actions or [], depends_on=list(base_deps) + document_step_ids)
    action_step_ids = [step["step_id"] for step in action_steps]
    for index, raw in enumerate(deliverables or []):
        if str((raw or {}).get("kind") or "").strip().lower() != "email_draft":
            continue
        _build_deliverable(
            index, raw,
            list(base_deps) + action_step_ids)

    send_steps: List[Dict[str, Any]] = []
    if outbound:
        outbound_payload = dict(outbound)
        if not str(outbound_payload.get("body") or "").strip() and calc_step:
            outbound_payload["compose_from_results"] = True
        send_steps = [_send_step(
            outbound_payload, step_id="send",
            depends_on=list(base_deps) + [
                step["step_id"] for step in deliverable_steps] + action_step_ids,
            draft_step=next((
                step["step_id"] for step in deliverable_steps
                if step["adapter"] == "email.draft"), None),
            transport_adapter=transport_adapter,
            teaching=teaching,
        )]
        deliverable_records.append(new_deliverable(
            deliverable_id=str(
                outbound.get("deliverable_id") or "del-send"),
            kind="email",
            description="Provider-accepted response",
            required=True,
            step_id="send",
        ))

    if proposed_steps is not None:
        steps = ([dict(step) for step in proposed_steps]
                 + [dict(step) for step in public_steps])
        # A proposed plan must not rename or expand the accepted objective's
        # scope; validate below against the registered catalog.
        source_steps = []
        wait_steps = []
        calc_steps = []
        deliverable_steps = []
        action_steps = []
        send_steps = []
    else:
        steps = (read_steps + source_steps + public_steps + wait_steps
                 + calc_steps + deliverable_steps + action_steps + send_steps)

    if standing_authority and "outbound" in (
            standing_authority.get("actions") or []):
        for step in steps:
            if (str(step.get("effect") or "") == "external"
                    and str(step.get("operation_type") or "") == "outbound"):
                step["standing_authorization"] = (
                    f"grant:{standing_authority.get('grant_id')}")

    criteria: List[Dict[str, Any]] = []

    def _criterion(kind: str, **extra: Any) -> Dict[str, Any]:
        identity = extra.get("deliverable_id") or "assignment"
        return {
            "criterion_id": f"{kind}:{identity}",
            "kind": kind,
            "required": True,
            "verifier": kind,
            "scope": {"workspace_id": workspace_id or None},
            **extra,
        }

    for record in deliverable_records:
        criterion = _DELIVERABLE_CRITERIA.get(record["kind"])
        if criterion:
            criteria.append(_criterion(
                criterion, deliverable_id=record["deliverable_id"]))
    if send_steps:
        criteria.append(_criterion(
            "provider_accepted", deliverable_id="del-send"))
    criteria.append(_criterion("required_work_complete"))

    actions = sorted(set(str(item) for item in (authorized_actions or [])
                          if str(item).strip()))

    assignment = new_assignment(
        objective=objective,
        employee_id=employee_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        teaching_snapshot=teaching,
        steps=steps,
        deliverables=deliverable_records,
        standing_authority=standing_authority,
        sources=[
            {
                "kind": source.get("kind"),
                "binding": resource_binding(source),
                # Only a true internal fixture persists its path + marker.
                # Catalog/upload resources keep their typed binding and are
                # re-resolved through it; carrying their materialized path
                # here would falsely mark them as controlled fixtures and
                # make later discovery reads require the fixture env flag.
                **({"path": str(source["path"]),
                    "internal_fixture": True}
                   if source.get("internal_fixture") else {}),
            }
            for source in (
                authorized_sources
                if authorized_sources is not None else sources or [])
        ],
        authorized_actions=actions,
        completion_criteria=criteria,
        facts=list(facts or []),
        workload_scope=workload_scope,
        budget={
            "max_steps": max(4, min(len(steps) + 8, 40)),
            "max_attempts_per_step": 3,
            "max_wall_seconds": 900,
            **dict(budget or {}),
        },
        provenance={
            **dict(provenance or {}),
            "agent_id": agent_id,
            "planner": "capability_registry",
            "source_kinds": [s.get("kind") for s in (sources or [])],
            "authorized_source_count": len(
                authorized_sources
                if authorized_sources is not None else sources or []),
        },
    )
    if initial_questions:
        from core.task_lifecycle import normalize_initial_questions
        assignment["initial_questions"] = normalize_initial_questions(initial_questions)
    validate_proposed_plan(
        assignment, _verified_reviewed_service_price=_verified_reviewed_service_price)
    return assignment


def _only_authorized_connected_reads(assignment):
    from core.action_registry import action_registry
    from core.employee_connected_reads import connected_read_view
    import jsonschema
    try:
        if not isinstance(assignment, dict):
            return False
        actions = assignment.get("authorized_actions")
        steps = assignment.get("steps")
        if not isinstance(actions, list) or not all(isinstance(a, str) for a in actions):
            return False
        if "retrieve" not in actions or not isinstance(steps, list) or not steps:
            return False
        for step in steps:
            if not isinstance(step, dict):
                return False
            if step.get("adapter") != "action.registry":
                return False
            if step.get("effect") != "read_only" or step.get("operation_type") != "retrieve":
                return False
            inputs = step.get("inputs")
            if not isinstance(inputs, dict):
                return False
            name, args = inputs.get("action"), inputs.get("arguments")
            if not isinstance(name, str) or name not in actions or not isinstance(args, dict):
                return False
            view = connected_read_view(action_registry.get_action(name))
            if not isinstance(view, dict):
                return False
            schema = dict(view["parameters_schema"])
            schema["additionalProperties"] = False
            jsonschema.validate(args, schema)
        return True
    except Exception:
        return False


def validate_proposed_plan(
    assignment: Dict[str, Any],
    *,
    registry=None,
    _verified_reviewed_service_price: Optional[Mapping[str, Any]] = None,
) -> None:
    """Validate every executable step before the assignment is created."""
    validate_assignment(assignment)
    registry = registry or default_adapter_registry
    if not assignment.get("workspace_id"):
        raise AssignmentPlanError(
            "the assignment must carry an explicit workspace scope")
    for step in assignment.get("steps") or []:
        if (_is_public_citations_mode_step(step)
                and not _is_canonical_public_citation_step(step)):
            raise AssignmentPlanError(
                f"step {step.get('step_id')} public_citations mode requires "
                "a canonical approval-required contract")
    if not assignment.get("sources"):
        from core.task_lifecycle import normalize_initial_questions
        questions = normalize_initial_questions(assignment.get("initial_questions") or [])
        if assignment.get("steps"):
            if not (_only_authorized_connected_reads(assignment)
                    or _only_canonical_public_citations(assignment)
                    or _only_verified_reviewed_service_price(
                        assignment, _verified_reviewed_service_price)):
                raise AssignmentPlanError(
                    "the assignment must identify at least one authorized source")
        elif not questions:
            raise AssignmentPlanError(
                "the assignment must identify at least one authorized source")
    if len(assignment.get("steps") or []) > int(
            (assignment.get("budget") or {}).get("max_steps") or 40):
        raise AssignmentPlanError("the plan exceeds its step budget")
    known_steps = {step["step_id"] for step in assignment["steps"]}
    accepted_actions = set(assignment.get("authorized_actions") or [])
    for step in assignment["steps"]:
        adapter = registry.get(step.get("adapter") or "")
        if adapter is None:
            raise AssignmentPlanError(
                f"step {step['step_id']} names unregistered adapter "
                f"'{step.get('adapter')}'")
        metadata = dict(adapter.metadata or {})
        expected_effect = metadata.get("effect")
        if expected_effect and expected_effect != "declared" and str(
                step.get("effect") or "") != str(expected_effect):
            raise AssignmentPlanError(
                f"step {step['step_id']} declares effect "
                f"'{step.get('effect')}' but adapter "
                f"'{step.get('adapter')}' is '{expected_effect}'")
        required_actions = set(metadata.get("required_actions") or [])
        if required_actions and not required_actions <= accepted_actions:
            raise AssignmentPlanError(
                f"step {step['step_id']} requires actions "
                f"{sorted(required_actions)} outside the accepted authority "
                f"{sorted(accepted_actions)}")
        standing_allowed = bool(metadata.get(
            "allow_standing_authorization")) or (
            step.get("adapter") == "email.send_outlook"
            and os.getenv("ATOM_ASSIGNMENT_ALLOW_LIVE_SEND", "0") == "1"
            and os.getenv(
                "ATOM_ASSIGNMENT_ALLOW_STANDING_LIVE_SEND", "0") == "1")
        if step.get("standing_authorization") and not standing_allowed:
            raise AssignmentPlanError(
                f"step {step['step_id']} invents standing authorization; "
                f"the adapter does not accept it")
        for dependency in step.get("depends_on") or []:
            if dependency not in known_steps:
                raise AssignmentPlanError(
                    f"step {step['step_id']} depends on missing step "
                    f"{dependency}")
        if step.get("adapter") == "action.registry":
            from core.action_registry import action_registry

            action_name = str((step.get("inputs") or {}).get("action") or "")
            action = action_registry.get_action(action_name)
            if action is None:
                raise AssignmentPlanError(
                    f"step {step['step_id']} names unregistered action "
                    f"'{action_name}'")
            effects = [str(item.get("effect") or "")
                       for item in (action.effects or [])
                       if isinstance(item, dict)]
            mutating = {"write", "create", "update", "delete", "send",
                        "execute", "graph_updated", "record_created"}
            action_effect = "external" if any(
                effect.lower() in mutating for effect in effects
            ) else ("read_only" if effects else "external")
            if str(step.get("effect") or "") != action_effect:
                raise AssignmentPlanError(
                    f"step {step['step_id']} declares "
                    f"'{step.get('effect')}' but registered action "
                    f"'{action_name}' is '{action_effect}'")
            required_action = (
                "retrieve" if action_effect == "read_only" else "outbound")
            if required_action not in accepted_actions:
                raise AssignmentPlanError(
                    f"step {step['step_id']} invokes registered action "
                    f"'{action_name}' which requires accepted action "
                    f"'{required_action}' outside the accepted authority "
                    f"{sorted(accepted_actions)}")
        if step.get("effect") == "external" and not (
                (step.get("approval") or {}).get("required")):
            raise AssignmentPlanError(
                f"external step {step['step_id']} requires approval")
        if step.get("operation_type") == "outbound" and step.get(
                "effect") == "external" and step.get(
                "adapter") in ("email.send_outlook",
                               "assignment.controlled_outbox") and not (
                (step.get("inputs") or {}).get("to")):
            raise AssignmentPlanError(
                f"outbound step {step['step_id']} requires a recipient")
        outbound_inputs = step.get("inputs") or {}
        proposed_attachment_ids = [
            str(item).strip() for item in (
                outbound_inputs.get("attachment_ids") or [])
            if str(item).strip()
        ]
        proposed_attachment_hashes = {
            str(key).strip() for key in (
                outbound_inputs.get("attachment_hashes") or {})
            if str(key).strip()
        }
        if proposed_attachment_ids or proposed_attachment_hashes:
            if set(proposed_attachment_ids) != proposed_attachment_hashes:
                raise AssignmentPlanError(
                    f"outbound step {step['step_id']} must bind every "
                    "attachment id to exactly one sha256")
    seen_deliverable_ids = set()
    seen_deliverable_steps = set()
    for item in assignment.get("deliverables") or []:
        deliverable_id = str(item.get("deliverable_id") or "")
        if not deliverable_id or deliverable_id in seen_deliverable_ids:
            raise AssignmentPlanError(
                "deliverable identities must be present and unique")
        seen_deliverable_ids.add(deliverable_id)
        step_id = str(item.get("step_id") or "")
        if step_id not in known_steps:
            raise AssignmentPlanError(
                f"deliverable {deliverable_id} references missing step "
                f"{step_id}")
        if step_id in seen_deliverable_steps:
            raise AssignmentPlanError(
                f"more than one deliverable claims step {step_id}")
        seen_deliverable_steps.add(step_id)
        step = next(s for s in assignment["steps"] if s["step_id"] == step_id)
        output_kind = {
            "artifact.document": "document",
            "artifact.spreadsheet": "spreadsheet",
            "artifact.presentation": "presentation",
            "email.draft": "email_draft",
            "email.send_outlook": "email",
            "assignment.controlled_outbox": "email",
        }.get(str(step.get("adapter") or ""))
        if output_kind != str(item.get("kind") or ""):
            raise AssignmentPlanError(
                f"deliverable {deliverable_id} is '{item.get('kind')}' but "
                f"step {step_id} produces '{output_kind or 'nothing'}'")
    if not assignment.get("completion_criteria"):
        raise AssignmentPlanError(
            "the assignment must declare acceptance criteria")
