"""Map runtime spreadsheet rows into quote line items.

This is a deterministic data-shaping capability, not pricing logic: it maps
column names, validates required values and normalizes an explicit percentage
or amount discount into the line-item contract consumed by ``quote.calculate``.
No customer, SKU, price or business rule is embedded here.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from numbers import Number
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.method_operands import _KNOWN_CURRENCY_CODES
from core.assignment_executor import (
    NeedsContext,
    register_assignment_adapter,
)

MAX_ROWS = 500

_STATUS_FIELDS = frozenset({"status", "price status", "price state"})
_EXPLICIT_STATUS_FIELDS = frozenset({"price status", "price state"})
_ACTIVE_STATUSES = frozenset({"active", "current", "approved"})
_NEGATIVE_STATUSES = frozenset({
    "inactive", "expired", "retired", "superseded",
})
_PRICE_DATE_FIELDS = {
    # Header spelling is normalized by removing spaces, underscores, hyphens
    # or nothing at all, so Price Valid Until/PriceValidUntil both match.
    "pricevalidfrom": "from",
    "priceeffectivefrom": "from",
    "priceeffectivedate": "from",
    "pricevaliduntil": "to",
    "pricevalidto": "to",
    "priceeffectiveto": "to",
    "priceexpirydate": "to",
    "priceexpirationdate": "to",
}
_ISO_PRICE_DATE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?"
    r"(Z|[+-]\d{2}:\d{2})?)?$")
_MISSING = object()


def _header_text(key: Any) -> str:
    return " ".join(str(key).lower().replace("_", " ").split())


def _field_key(key: Any) -> str:
    """Header identity without separator spelling or case."""
    return "".join(
        character for character in str(key).lower() if character.isalnum())


_DUPLICATE_HEADER_SUFFIX = re.compile(r"(.+)(?:\.(\d+)|_(\d+))\Z")


def _source_header(
    column: Any, columns: Optional[Sequence[Any]] = None,
) -> Any:
    """Return the original header behind a generated duplicate suffix.

    CSV duplicate headers become ``Header.1`` while XLSX uses ``Header_2``.
    A suffix is only stripped when its exact base is present in the same
    column set, so standalone numbered fields stay unrelated. Repeating the
    check also supports nested collisions built from an already suffixed name.
    """
    if columns is None or not isinstance(column, str):
        return column
    current = column
    while True:
        match = _DUPLICATE_HEADER_SUFFIX.fullmatch(current)
        if not match:
            return current
        dot_number, underscore_number = match.group(2), match.group(3)
        number_text = dot_number if dot_number is not None else underscore_number
        if number_text is None or number_text.startswith("0"):
            return current
        number = int(number_text)
        if dot_number is not None and number < 1:
            return current
        if underscore_number is not None and number < 2:
            return current
        base = match.group(1)
        if base not in columns:
            return current
        current = base


def _literal_category_header(column: Any) -> bool:
    """Whether a header is literally Category, ignoring case and padding."""
    return isinstance(column, str) and column.strip().casefold() == "category"


_NORMALIZED_SUFFIX_PADDING = re.compile(r"\s+(?=[._]\d+\Z)")


def _normalized_header_columns(columns: Sequence[Any]) -> set:
    return {
        column.strip().casefold()
        for column in columns or []
        if isinstance(column, str)
    }


def _normalized_source_header(
    column: Any, normalized_columns: set,
) -> str:
    """Header identity with trimmed casefold duplicate suffixes removed."""
    if not isinstance(column, str):
        return ""
    current = column.strip().casefold()
    while True:
        candidate = _NORMALIZED_SUFFIX_PADDING.sub("", current)
        stripped = _source_header(candidate, normalized_columns)
        if stripped == candidate:
            return current
        current = stripped


def _unique_category_column(columns: Sequence[Any]) -> Optional[str]:
    """Return the sole literal Category column, or None when ambiguous."""
    source = [column for column in columns or [] if isinstance(column, str)]
    literals = [
        column for column in source if _literal_category_header(column)]
    if not literals:
        return None
    normalized_columns = _normalized_header_columns(source)
    grouped: List[str] = []
    for column in source:
        if _normalized_source_header(column, normalized_columns) != "category":
            continue
        if column not in grouped:
            grouped.append(column)
    if len(grouped) != 1:
        return None
    return grouped[0]


def _multiple_header_groups(
    headers: Sequence[Any], columns: Sequence[Any],
) -> bool:
    """Whether mapped headers span more than one normalized source group."""
    normalized_columns = _normalized_header_columns(columns)
    groups = {
        _normalized_source_header(header, normalized_columns)
        for header in headers
        if isinstance(header, str)
    }
    return len(groups) > 1


def repeated_columns(
    column: Any, columns: Optional[Sequence[Any]] = None,
) -> List[str]:
    """Every real header that is the same mapped field as ``column``.

    Generated duplicate suffixes (``Header.1``/``Header_2``) are grouped with
    their base, so a mapping may name either spelling and still cover every
    repeated copy. A standalone numbered header with no matching base remains
    unrelated to the field its prefix resembles.
    """
    source = [item for item in (columns or []) if isinstance(item, str)]
    if not isinstance(column, str) or not column:
        return []
    base = _source_header(column, source)
    selected: List[str] = []
    for candidate in source:
        if candidate not in selected and _source_header(candidate, source) == base:
            selected.append(candidate)
    return selected


def _status_field(
    column: Any, columns: Optional[Sequence[Any]] = None,
) -> str:
    key = _field_key(_source_header(column, columns))
    if key == "status":
        return "status"
    if key == "pricestatus":
        return "price status"
    if key == "pricestate":
        return "price state"
    return ""


def _price_date_bound(
    column: Any, columns: Optional[Sequence[Any]] = None,
) -> str:
    return _PRICE_DATE_FIELDS.get(_field_key(_source_header(column, columns)), "")


def price_status_columns(columns: Sequence[Any]) -> List[str]:
    """Declared status headers, in source order and without duplicates."""
    source = list(columns or [])
    selected: List[str] = []
    seen = set()
    for column in source:
        if not isinstance(column, str) or not _status_field(column, source):
            continue
        if column in seen:
            continue
        seen.add(column)
        selected.append(column)
    return selected


def price_date_columns(columns: Sequence[Any]) -> List[str]:
    """Declared explicit price-date headers, in source order, deduplicated."""
    source = list(columns or [])
    selected: List[str] = []
    seen = set()
    for column in source:
        if not isinstance(column, str) or not _price_date_bound(column, source):
            continue
        if column in seen:
            continue
        seen.add(column)
        selected.append(column)
    return selected


def _text(value: Any) -> str:
    # Preserve zero, False and other falsy executable values as text; only
    # None/absent is missing. `0 or ""` would turn a zero discount into a gap.
    return "" if value is None else str(value).strip()


def _quantity_header_time_unit(column: Any) -> str:
    """Infer a time unit only from an exact normalized quantity header."""
    normalized = _header_text(column)
    if normalized == "hours":
        return "hour"
    if normalized == "minutes":
        return "minute"
    return ""


def _exact_currency_code(value: Any) -> bool:
    """An explicitly confirmed three-letter uppercase ASCII currency code."""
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


def _decimal(value: Any, field: str, row_number: int) -> Decimal:
    text = _text(value)
    if not text:
        raise NeedsContext({
            "concept": "quote_row",
            "reason": f"row {row_number} has no {field}",
            "question": f"What {field} applies to row {row_number}?",
            "affected_subjects": [f"row {row_number}"],
            "kind": "missing_evidence",
        })
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise NeedsContext({
            "concept": "quote_row",
            "reason": f"row {row_number} {field} is not a decimal",
            "question": f"What {field} applies to row {row_number}?",
            "affected_subjects": [f"row {row_number}"],
            "kind": "missing_evidence",
        }) from exc
    if not number.is_finite():
        raise NeedsContext({
            "concept": "quote_row",
            "reason": f"row {row_number} {field} is not finite",
            "question": f"What {field} applies to row {row_number}?",
            "affected_subjects": [f"row {row_number}"],
            "kind": "missing_evidence",
        })
    return number


def current_quote_rows(
    rows: Sequence[Any], item_column: str, item: str, supplier: str,
) -> List[Mapping[str, Any]]:
    """Select rows that explicitly identify the active item and supplier."""
    selected = []
    for row in rows:
        if not isinstance(row, Mapping) or _text(row.get(item_column)) != item:
            continue
        suppliers, statuses = set(), set()
        column_set = list(row.keys())
        for key, value in row.items():
            field = _header_text(_source_header(key, column_set))
            text = _text(value)
            if text and field in ("supplier", "supplier id", "vendor", "vendor id"):
                suppliers.add(text)
            if text and field in _STATUS_FIELDS:
                statuses.add(text.casefold())
        if supplier not in suppliers:
            continue
        if suppliers == {supplier}:
            if statuses and statuses <= _ACTIVE_STATUSES:
                selected.append(row)
                continue
            if statuses and statuses <= _NEGATIVE_STATUSES:
                continue
        raise NeedsContext({
            "concept": "current_price",
            "reason": "a matching price row has missing or conflicting status or supplier",
            "question": "Which verified price row is active for this item and supplier?",
            "kind": "missing_evidence",
        })
    return selected


_PRICE_LOOKUP_COLUMNS = ("item_column", "price_column", "currency_column")
_PRICE_LOOKUP_FORBIDDEN_LINE_FIELDS = ("unit_price", "source_ref", "evidence")


def _price_lookup_gap(
    reason: str,
    question: str,
    *,
    subjects: Optional[Sequence[str]] = None,
    checked: Optional[Sequence[str]] = None,
) -> NeedsContext:
    return NeedsContext({
        "concept": "verified_price_lookup",
        "reason": reason,
        "question": question,
        "affected_subjects": list(subjects or []),
        "checked_evidence": list(checked or []),
        "kind": "missing_evidence",
        "next_retrieval": "re-read the authorized versioned price dataset",
        "next_action": "read the verified price rows and retry",
    })


_QUANTITY_TERM_KINDS = {
    "minimumorderquantity": "minimum_quantity",
    "minorderquantity": "minimum_quantity",
    "minimumorderqty": "minimum_quantity",
    "minorderqty": "minimum_quantity",
    "moq": "minimum_quantity",
    "minimumquantity": "minimum_quantity",
    "minquantity": "minimum_quantity",
    "minimumqty": "minimum_quantity",
    "minqty": "minimum_quantity",
    "maximumorderquantity": "maximum_quantity",
    "maxorderquantity": "maximum_quantity",
    "maximumorderqty": "maximum_quantity",
    "maxorderqty": "maximum_quantity",
    "maximumquantity": "maximum_quantity",
    "maxquantity": "maximum_quantity",
    "maximumqty": "maximum_quantity",
    "maxqty": "maximum_quantity",
    "ordermultiple": "order_multiple",
    "quantitymultiple": "order_multiple",
    "qtymultiple": "order_multiple",
    "priceperquantity": "price_quantity",
    "priceunitquantity": "price_quantity",
    "priceperqty": "price_quantity",
    "priceunitqty": "price_quantity",
}


def _price_term_kind(
    key: Any, columns: Optional[Sequence[Any]] = None,
) -> str:
    """Return the price-term concept for a header, or an empty string."""
    key = _field_key(_source_header(key, columns))
    if key in {"unit", "uom", "unitofmeasure", "priceunit", "sellingunit"}:
        return "unit"
    if key == "pricebasis":
        return "price_basis"
    if key in {"packsize", "unitsperpack"}:
        return "pack_size"
    return _QUANTITY_TERM_KINDS.get(key, "")


def price_term_columns(columns: Sequence[Any]) -> List[str]:
    """Declared price-term headers, in source order and without duplicates."""
    source = list(columns or [])
    selected = [
        column
        for column in source
        if isinstance(column, str) and _price_term_kind(column, source)
    ]
    return list(dict.fromkeys(selected))

_COST_HEADER_QUALIFIER_WORDS = frozenset({
    "american", "america", "australia", "australian", "brazil",
    "brazilian", "britain", "british", "canada", "canadian", "china",
    "chinese", "currency", "dirham", "dollar", "dollars", "domestic",
    "euro", "euros", "european", "federal", "foreign", "franc",
    "francs", "france", "french", "german", "germany", "global",
    "india", "indian", "international", "italian", "italy", "japan",
    "japanese", "korea", "korean", "lira", "local", "mexican",
    "mexico", "national", "offshore", "onshore", "overseas", "peso",
    "pesos", "pound", "pounds", "provincial", "real", "reais",
    "regional", "ringgit", "riyal", "rupee", "rupees", "rand",
    "spain", "spanish", "state", "states", "uk", "united", "us",
    "usa", "won", "worldwide", "yen", "yuan",
})

_NON_SELLING_QUOTE_PRICE_KEYS = frozenset({
    "cost", "unitcost", "costprice", "internalcost", "landedcost",
    "purchaseprice", "purchasecost", "purchaserate",
    "lastpurchaseprice", "lastpurchaserate", "vendorprice",
    "vendorcost", "vendorrate", "supplierprice", "suppliercost",
    "supplierrate", "purchaseunitprice", "purchaseunitcost",
    "purchaseunitrate", "vendorunitprice", "vendorunitcost",
    "vendorunitrate", "supplierunitprice", "supplierunitcost",
    "supplierunitrate", "lastpurchasecost", "lastpurchaseunitprice",
    "lastpurchaseunitcost", "lastpurchaseunitrate", "averagecost",
    "averageunitcost", "costperunit", "purchasecostperunit",
    "vendorcostperunit", "suppliercostperunit",
    "lastpurchasecostperunit", "averagecostperunit", "wholesalecost",
    "total", "linetotal", "grandtotal", "subtotal", "extendedprice",
    "quantity", "qty", "tax", "taxrate",
    "discount", "freight", "shipping", "margin", "profitmargin",
    # Identifier and descriptive metadata.
    "sku", "skucode", "skunumber", "skuno", "itemsku",
    "part", "partno", "partnumber", "mpn",
    "factorypartnumber", "orderentrypartno",
    "description", "itemdescription",
    "catalogno", "catalognumber", "cataloguenumber",
    "sheetrow",
    # Weight metadata, including common lb/lbs/kg abbreviations.
    "weight", "wtlbs", "wtkg",
    "weightlb", "weightlbs", "weightkg",
    "itemweight", "itemweightlbs",
    "productweight", "unitweight",
    "grossweight", "grossweightkg",
    "netweight", "shippingweight", "packageweight",
    # Freight and shipping components computed by weight, percentage or flat rate.
    "freightbyweight", "freightby", "freightbypercentage",
    "freightpercentage", "freightflatrate", "flatratefreight",
    # Dealer margin and exchange-rate components.
    "dealermargin", "dealermarginpercentage",
    "exchangerate", "currentexchangerate",
    "currencyconversionrate"})


def _header_currency_codes_and_field_key(column: Any):
    """Return distinct known currency codes and the remaining field key."""
    if not isinstance(column, str):
        return [], column
    codes = []
    field_tokens = []
    for token in re.findall(r"[^\W_]+", column):
        code = token.upper()
        if code in _KNOWN_CURRENCY_CODES:
            if code not in codes:
                codes.append(code)
        else:
            field_tokens.append(token)
    return codes, _field_key("".join(field_tokens))


def _field_key_without_cost_qualifiers(column: str) -> str:
    """Return the field key after removing geography/currency qualifiers."""
    column = re.sub(r"(?<=\b[A-Za-z])\.(?=[A-Za-z]\b)", "", column)
    tokens = [
        token
        for token in re.findall(r"[^\W_]+", column)
        if token.lower() not in _COST_HEADER_QUALIFIER_WORDS
    ]
    if not tokens:
        return ""
    _, field_key = _header_currency_codes_and_field_key(" ".join(tokens))
    return field_key


def is_quote_price_candidate(
    column: Any, columns: Optional[Sequence[Any]] = None,
) -> bool:
    """Return whether a column is eligible to be an approved selling price.

    Eligibility only rejects headers that cannot be selling prices; it does
    not prove that the column's values were approved.
    """
    if not isinstance(column, str) or not column.strip():
        return False
    source = list(columns or [])
    if _price_term_kind(column, source):
        return False
    base = column
    while True:
        match = _DUPLICATE_HEADER_SUFFIX.fullmatch(base)
        if not match:
            break
        dot_number, underscore_number = match.group(2), match.group(3)
        number_text = dot_number if dot_number is not None else underscore_number
        if number_text is None or number_text.startswith("0"):
            break
        if dot_number is not None and int(number_text) < 1:
            break
        if underscore_number is not None and int(number_text) < 2:
            break
        base = match.group(1)
    _, field_key = _header_currency_codes_and_field_key(base)
    if not field_key:
        return True
    if field_key in _NON_SELLING_QUOTE_PRICE_KEYS:
        return False
    qualified_field_key = _field_key_without_cost_qualifiers(base)
    if (
        qualified_field_key != field_key
        and qualified_field_key in _NON_SELLING_QUOTE_PRICE_KEYS
    ):
        return False
    if _price_term_kind(field_key):
        return False
    return True


def _require_selected_row_terms(
    row: Mapping[Any, Any],
    *,
    line: Mapping[str, Any],
    item_id: str,
    declared_columns: Sequence[Any],
    quantity_constraints_only: bool = False,
) -> None:
    """Require one consistent, usable value for every selected price term."""
    labels = {
        "unit": "unit",
        "price_basis": "price basis",
        "pack_size": "pack size",
        "minimum_quantity": "minimum order quantity",
        "maximum_quantity": "maximum order quantity",
        "order_multiple": "order multiple",
        "price_quantity": "price per quantity",
    }
    numeric_kinds = frozenset({
        "minimum_quantity", "maximum_quantity", "order_multiple",
        "price_quantity",
    })
    decimal_text = re.compile(r"\d+(?:\.\d+)?")

    def gap(
        column: Any, kind: str, detail: str,
        unit_comparison: Optional[Tuple[str, str]] = None,
        guidance: str = "",
    ) -> None:
        reason = f"The selected row has {detail} {labels[kind]} in column {column!r} for item {item_id!r}."
        question = f"What is the verified {labels[kind]} in column {column!r} for item {item_id!r}?"
        if guidance:
            question += f" {guidance}"
        if unit_comparison:
            sheet_unit, requested_unit = unit_comparison
            question += (
                f" The sheet unit is {sheet_unit!r} but the requested unit is "
                f"{requested_unit!r}. Check the quantity before you "
                "start a new quote using the sheet unit.")
        raise _price_lookup_gap(reason, question, subjects=[item_id])

    def normalized(kind: str, column: Any, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            gap(column, kind, "a blank")
        if kind in ("unit", "price_basis"):
            if not isinstance(value, str):
                gap(column, kind, "a non-text")
            return value.strip() if kind == "unit" else value.strip().casefold()
        if isinstance(value, bool):
            gap(column, kind, "an invalid")
        if isinstance(value, (int, float, Decimal)) and value == 1:
            return 1
        if isinstance(value, str) and re.fullmatch(r"1(?:\.0+)?", value):
            return 1
        gap(column, kind, "an invalid")

    def positive_decimal(column: Any, kind: str, value: Any) -> Decimal:
        if value is None or (isinstance(value, str) and not value.strip()):
            gap(column, kind, "a blank")
        if isinstance(value, bool) or not isinstance(value, (Number, str)):
            gap(column, kind, "an invalid")
        text = value.strip() if isinstance(value, str) else str(value)
        if not decimal_text.fullmatch(text):
            gap(column, kind, "an invalid")
        try:
            number = Decimal(text)
        except (InvalidOperation, ValueError):
            gap(column, kind, "an invalid")
        if not number.is_finite() or number <= 0:
            gap(column, kind, "an invalid")
        return number

    def safe_unit(value: Any) -> str:
        if not isinstance(value, str):
            return ""
        text = value.strip()
        return text if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,15}", text) else ""

    def constraint_gap(column: Any, reason: str, question: str) -> None:
        raise _price_lookup_gap(reason, question, subjects=[item_id])

    column_set = [*declared_columns, *row.keys()]
    constraints: Dict[str, List[Tuple[Any, Decimal]]] = {}
    for column in price_term_columns(column_set):
        kind = _price_term_kind(column, column_set)
        if kind not in numeric_kinds:
            if quantity_constraints_only:
                continue
            if column not in row:
                gap(column, kind, "a missing")
            sheet_value = normalized(kind, column, row[column])
            requested_value = normalized(kind, column, line.get(kind))
            if sheet_value != requested_value:
                unit_comparison = None
                if kind == "unit":
                    sheet_unit = safe_unit(row[column])
                    requested_unit = safe_unit(line.get(kind))
                    if sheet_unit and requested_unit:
                        unit_comparison = (sheet_unit, requested_unit)
                gap(column, kind, "a mismatched", unit_comparison)
            continue
        if column not in row:
            gap(column, kind, "a missing")
        value = positive_decimal(column, kind, row[column])
        existing = constraints.setdefault(kind, [])
        if existing and value != existing[0][1]:
            first_column = existing[0][0]
            raise _price_lookup_gap(
                f"The selected row has conflicting {labels[kind]} values "
                f"in columns {first_column!r} and {column!r} for item "
                f"{item_id!r}.",
                f"Which verified {labels[kind]} applies in columns "
                f"{first_column!r} and {column!r} for item {item_id!r}?",
                subjects=[item_id])
        existing.append((column, value))

    for kind, entries in constraints.items():
        column, value = entries[0]
        quantity = positive_decimal(column, kind, line.get("quantity"))
        if kind == "minimum_quantity" and quantity < value:
            constraint_gap(
                column,
                f"The requested quantity {quantity} for item {item_id!r} is "
                f"below the minimum order quantity {value} in column "
                f"{column!r}.",
                f"Provide a verified price row whose minimum order quantity in "
                f"column {column!r} is at most {quantity}, or confirm a "
                f"different requested quantity for item {item_id!r}.")
        elif kind == "maximum_quantity" and quantity > value:
            constraint_gap(
                column,
                f"The requested quantity {quantity} for item {item_id!r} is "
                f"above the maximum order quantity {value} in column "
                f"{column!r}.",
                f"Provide a verified price row whose maximum order quantity in "
                f"column {column!r} is at least {quantity}, or confirm a "
                f"different requested quantity for item {item_id!r}.")
        elif kind == "order_multiple" and quantity % value != 0:
            constraint_gap(
                column,
                f"The requested quantity {quantity} for item {item_id!r} is "
                f"not an exact multiple of the order multiple {value} in "
                f"column {column!r}.",
                f"Provide a verified order multiple in column {column!r} that "
                f"divides the requested quantity {quantity} exactly, or "
                f"confirm a different requested quantity for item {item_id!r}.")
        elif kind == "price_quantity" and value != 1:
            constraint_gap(
                column,
                f"The price per quantity {value} in column {column!r} for item "
                f"{item_id!r} is not a per-unit price.",
                f"Provide the verified per-unit price for item {item_id!r} "
                f"where the price per quantity in column {column!r} equals 1; "
                f"the requested quantity {quantity} must not be scaled.")


def _require_selected_row_status(
    row: Mapping[str, Any],
    *,
    item_id: str,
    declared_columns: Sequence[str],
) -> None:
    """Refuse a selected price row whose own status says it is not active.

    Status only gates the verified row; it is never proof that a price is
    approved. Explicit Price Status/Price State fields must say active,
    current or approved. A generic Status field may describe something else,
    so only its known negative states block.
    """
    entries: List[tuple[str, str, Any]] = []
    column_set = [*declared_columns, *row.keys()]
    seen = set()
    for column in declared_columns:
        if not isinstance(column, str):
            continue
        field = _status_field(column, column_set)
        if not field:
            continue
        seen.add(column)
        entries.append((
            field, column, row[column] if column in row else _MISSING))
    for key in row:
        if key in seen:
            continue
        field = _status_field(key, column_set)
        if not field:
            continue
        entries.append((field, str(key), row.get(key)))

    explicit = [
        entry for entry in entries if entry[0] in _EXPLICIT_STATUS_FIELDS]
    if explicit:
        values: List[tuple[str, str]] = []
        for field, header, value in explicit:
            if value is _MISSING:
                raise _price_lookup_gap(
                    f"the verified price row for {item_id} is missing its "
                    f"{field} field",
                    f"Which verified {field} applies to {item_id}?",
                    subjects=[item_id],
                    checked=[header])
            text = _text(value)
            if not text:
                raise _price_lookup_gap(
                    f"the verified price row for {item_id} has a blank "
                    f"{field} field",
                    f"Which active, current or approved {field} applies to "
                    f"{item_id}?",
                    subjects=[item_id],
                    checked=[header])
            values.append((header, text.casefold()))
        statuses = {value for _, value in values}
        if not statuses <= _ACTIVE_STATUSES:
            if statuses & _ACTIVE_STATUSES:
                reason = (
                    f"the verified price row for {item_id} has conflicting "
                    "price status values")
            elif statuses <= _NEGATIVE_STATUSES:
                reason = (
                    f"the verified price row for {item_id} is not active "
                    f"(price status {', '.join(sorted(statuses))})")
            else:
                reason = (
                    f"the verified price row for {item_id} has an unknown "
                    f"price status {', '.join(sorted(statuses))}")
            raise _price_lookup_gap(
                reason,
                f"Which active, current or approved price row applies to "
                f"{item_id}?",
                subjects=[item_id],
                checked=[f"{header}={value}" for header, value in values])
    for field, header, value in entries:
        if field != "status" or value is _MISSING:
            continue
        status = _text(value).casefold()
        if status in _NEGATIVE_STATUSES:
            raise _price_lookup_gap(
                f"the verified price row for {item_id} has status {status!r}",
                f"Which active, current or approved price row applies to "
                f"{item_id}?",
                subjects=[item_id],
                checked=[f"{header}={status}"])


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _parse_price_date(value: Any) -> date:
    """Strict YYYY-MM-DD or an ISO datetime whose UTC time is midnight."""
    text = _text(value)
    match = _ISO_PRICE_DATE.fullmatch(text)
    if not match:
        raise ValueError(text)
    year, month, day = match.group(1), match.group(2), match.group(3)
    try:
        parsed = date.fromisoformat(f"{year}-{month}-{day}")
    except ValueError as exc:
        raise ValueError(text) from exc
    if match.group(4) is not None:
        hour, minute, second = (
            int(match.group(4)), int(match.group(5)), int(match.group(6)))
        fraction = match.group(7) or ""
        offset = match.group(8) or ""
        if (hour, minute, second) != (0, 0, 0):
            raise ValueError(text)
        if fraction and any(character != "0" for character in fraction):
            raise ValueError(text)
        if offset and offset not in ("Z", "+00:00", "-00:00"):
            raise ValueError(text)
    return parsed


def _require_selected_row_dates(
    row: Mapping[str, Any],
    *,
    item_id: str,
    declared_columns: Sequence[str],
    today: Optional[date] = None,
) -> Optional[Dict[str, str]]:
    """Validate a selected row's explicit price dates against the UTC day.

    Only recognized Price Valid/Effective/Expiry headers participate. Dates
    are validated only for a row that is actually selected, and the day is the
    current UTC calendar day, never a caller-supplied discount ``as_of``.
    """
    reference_day = today or _utc_today()
    entries: List[Tuple[str, str, Any]] = []
    column_set = [*declared_columns, *row.keys()]
    seen = set()
    for column in declared_columns:
        if not isinstance(column, str):
            continue
        bound = _price_date_bound(column, column_set)
        if not bound:
            continue
        seen.add(column)
        entries.append((
            bound, column, row[column] if column in row else _MISSING))
    for key in row:
        if key in seen:
            continue
        bound = _price_date_bound(key, column_set)
        if not bound:
            continue
        entries.append((bound, str(key), row.get(key)))
    if not entries:
        return None

    parsed: Dict[str, List[Tuple[str, date, str]]] = {
        "from": [], "to": []}
    for bound, header, value in entries:
        if value is _MISSING:
            raise _price_lookup_gap(
                f"the verified price row for {item_id} is missing its "
                f"{header} date (UTC reference day "
                f"{reference_day.isoformat()})",
                f"Which verified {header} date applies to {item_id} on "
                f"{reference_day.isoformat()} (UTC)?",
                subjects=[item_id],
                checked=[f"{header}=<missing>"])
        text = _text(value)
        if not text:
            raise _price_lookup_gap(
                f"the verified price row for {item_id} has a blank "
                f"{header} date (UTC reference day "
                f"{reference_day.isoformat()})",
                f"Which verified {header} date applies to {item_id} on "
                f"{reference_day.isoformat()} (UTC)?",
                subjects=[item_id],
                checked=[f"{header}=<blank>"])
        try:
            parsed_date = _parse_price_date(value)
        except ValueError:
            raise _price_lookup_gap(
                f"the verified price row for {item_id} has a malformed "
                f"{header} date {text!r}; expected YYYY-MM-DD or a midnight "
                f"ISO datetime (UTC reference day "
                f"{reference_day.isoformat()})",
                f"Which verified {header} date applies to {item_id} on "
                f"{reference_day.isoformat()} (UTC)?",
                subjects=[item_id],
                checked=[f"{header}={text}"])
        parsed[bound].append((header, parsed_date, text))

    bounds: Dict[str, date] = {}
    for bound in ("from", "to"):
        values = parsed[bound]
        if not values:
            continue
        distinct = {item[1] for item in values}
        if len(distinct) > 1:
            evidence = ", ".join(
                f"{header}={text}" for header, _, text in values)
            raise _price_lookup_gap(
                f"the verified price row for {item_id} has conflicting "
                f"same-bound price dates: {evidence} (UTC reference day "
                f"{reference_day.isoformat()})",
                f"Which verified price date applies to {item_id} on "
                f"{reference_day.isoformat()} (UTC)?",
                subjects=[item_id],
                checked=[
                    f"{header}={text}" for header, _, text in values])
        bounds[bound] = values[0][1]

    if "from" in bounds and reference_day < bounds["from"]:
        header, _, text = next(
            item for item in parsed["from"] if item[1] == bounds["from"])
        raise _price_lookup_gap(
            f"the verified price row for {item_id} is not yet effective "
            f"(future): {header}={text} is after the UTC reference day "
            f"{reference_day.isoformat()}",
            f"Which verified price row applies to {item_id} on "
            f"{reference_day.isoformat()} (UTC)?",
            subjects=[item_id],
            checked=[f"{header}={text}"])
    if "to" in bounds and reference_day > bounds["to"]:
        header, _, text = next(
            item for item in parsed["to"] if item[1] == bounds["to"])
        raise _price_lookup_gap(
            f"the verified price row for {item_id} is expired: "
            f"{header}={text} is before the UTC reference day "
            f"{reference_day.isoformat()}",
            f"Which active, current or approved price row applies to "
            f"{item_id} on {reference_day.isoformat()} (UTC)?",
            subjects=[item_id],
            checked=[f"{header}={text}"])

    provenance = {"evaluated_date": reference_day.isoformat()}
    if "from" in bounds:
        provenance["valid_from"] = bounds["from"].isoformat()
    if "to" in bounds:
        provenance["valid_to"] = bounds["to"].isoformat()
    return provenance


def resolve_price_lookup_lines(
    *,
    line_items: Sequence[Dict[str, Any]],
    rows: Sequence[Dict[str, Any]],
    lookup: Dict[str, Any],
    resource_id: str,
    version: str,
    sheet: str = "",
) -> List[Dict[str, Any]]:
    """Attach the one verified source row price to each exact quote item.

    The caller-supplied lines name only item/quantity/unit/basis/pack/currency.
    Every price, source reference and evidence entry comes from the verified
    dataset.read result; user-supplied pricing overrides are refused.
    """
    if not isinstance(lookup, dict):
        raise _price_lookup_gap(
            "the verified price lookup has no column mapping",
            "Which columns identify the item, price and currency?")
    confirmed_mode = "confirmed_price_currency" in lookup
    confirmed_value = lookup.get("confirmed_price_currency")
    confirmed_currency = _text(confirmed_value)
    currency_column = _text(lookup.get("currency_column"))
    if confirmed_mode:
        if "currency_column" in lookup:
            raise _price_lookup_gap(
                "the verified price lookup cannot combine a currency column "
                "with a confirmed price currency",
                "Which one currency authority applies to the price rows?")
        if not _exact_currency_code(confirmed_value):
            raise _price_lookup_gap(
                "the confirmed price currency must be exactly three uppercase "
                "ASCII letters",
                "Which explicit price currency applies to these rows?")
        item_column = _text(lookup.get("item_column"))
        price_column = _text(lookup.get("price_column"))
        columns = [item_column, price_column]
        if not item_column or not price_column or item_column == price_column:
            raise _price_lookup_gap(
                "the confirmed price lookup needs distinct item and price "
                "columns",
                "Which distinct item and price columns apply?")
    else:
        mapping = {
            key: _text(lookup.get(key)) for key in _PRICE_LOOKUP_COLUMNS}
        item_column = mapping["item_column"]
        price_column = mapping["price_column"]
        currency_column = mapping["currency_column"]
        columns = [item_column, price_column, currency_column]
        if not all(columns) or len(set(columns)) != len(columns):
            raise _price_lookup_gap(
                "the verified price lookup needs three distinct real columns",
                "Which distinct item, price and currency columns apply?")
    if not isinstance(line_items, list) or not line_items:
        raise _price_lookup_gap(
            "the verified price lookup has no explicit line items",
            "Which items should be priced from the verified dataset?")
    if not isinstance(rows, list) or not rows:
        raise _price_lookup_gap(
            "the verified price read returned no rows",
            "Can the authorized price dataset be read again?")
    real_columns: List[str] = []
    real_column_set = set()
    for row in rows:
        if isinstance(row, Mapping):
            for key in row:
                name = str(key)
                if name not in real_column_set:
                    real_column_set.add(name)
                    real_columns.append(name)
        else:
            raise _price_lookup_gap(
                "the verified price read returned a non-row value",
                "Can the authorized price dataset be read again?")
    missing_columns = [
        column for column in columns if column not in real_column_set]
    if confirmed_mode and any(
            _obvious_currency_header(column) for column in real_columns):
        raise _price_lookup_gap(
            "the confirmed price currency cannot be used when the verified "
            "rows have an obvious Currency or Currency Code header; use the "
            "existing currency_column row method",
            "Which currency column governs these price rows?",
            checked=sorted(real_columns))
    if missing_columns:
        raise _price_lookup_gap(
            "the verified price lookup columns are not present in the read: "
            + ", ".join(missing_columns),
            "Which real columns identify the item, price and currency?",
            checked=missing_columns)

    item_column, price_column = columns[0], columns[1]
    declared_mapped = lookup.get("mapped_columns")
    if not isinstance(declared_mapped, dict):
        declared_mapped = {}

    if not is_quote_price_candidate(price_column, real_columns):
        raise _price_lookup_gap(
            "the selected price column is not an approved selling price: "
            + str(price_column),
            "Which real column contains the approved selling price?",
            checked=[price_column])

    def mapped_headers(kind: str, literal: str) -> List[str]:
        headers: List[str] = []
        declared = declared_mapped.get(kind)
        if isinstance(declared, (list, tuple)):
            for column in declared:
                if (isinstance(column, str) and column
                        and column not in headers):
                    headers.append(column)
        for column in repeated_columns(literal, real_columns):
            if column not in headers:
                headers.append(column)
        if literal and literal not in headers and literal in real_column_set:
            headers.insert(0, literal)
        return headers

    item_headers = mapped_headers("item", item_column)
    price_headers = mapped_headers("price", price_column)
    currency_headers = (
        [] if confirmed_mode else mapped_headers("currency", currency_column))
    category_column = _unique_category_column(real_columns)
    if category_column is not None and (
        _multiple_header_groups(item_headers, real_columns)
        or _multiple_header_groups(price_headers, real_columns)
    ):
        category_column = None

    requested_item_ids = {
        _text(raw.get("item_id"))
        for raw in line_items
        if isinstance(raw, dict) and _text(raw.get("item_id"))
    }
    rows_by_item: Dict[str, Mapping[str, Any]] = {}
    for row in rows:
        raw_item = row.get(item_column)
        if not isinstance(raw_item, str) or not raw_item:
            raise _price_lookup_gap(
                f"a verified price row has no exact string {item_column}",
                f"Which item does the {item_column} value identify?",
                checked=[f"{item_column}=<missing>"])
        if raw_item in requested_item_ids:
            sheet_location = row.get("__sheet_row")
            row_reference = (
                f"row {sheet_location} ({raw_item!r})"
                if type(sheet_location) is int and sheet_location >= 1
                else f"item {raw_item!r}")
            for header in item_headers:
                if header == item_column:
                    continue
                if header not in row:
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} is missing "
                        f"repeated item column {header!r}",
                        f"Which exact item in column {header!r} applies to the "
                        f"{item_column!r} value {raw_item!r}?",
                        subjects=[raw_item],
                        checked=[f"{header}=<missing>",
                                 f"{item_column}={raw_item}"])
                value = row.get(header)
                if not isinstance(value, str) or value != raw_item:
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} has "
                        f"conflicting repeated item columns: "
                        f"{item_column}={raw_item!r}, {header}={value!r}",
                        f"Which exact item applies to the verified price row "
                        f"for {raw_item!r}?",
                        subjects=[raw_item],
                        checked=[f"{item_column}={raw_item}",
                                 f"{header}={value}"])
        if raw_item in rows_by_item:
            raise _price_lookup_gap(
                f"the verified price read returned duplicate rows for {raw_item!r}",
                f"Which single verified row applies to {raw_item}?",
                subjects=[raw_item])
        rows_by_item[raw_item] = row

    declared_status_columns = lookup.get("status_columns") or []
    if not isinstance(declared_status_columns, (list, tuple)):
        declared_status_columns = []
    declared_date_columns = lookup.get("date_columns") or []
    if not isinstance(declared_date_columns, (list, tuple)):
        declared_date_columns = []
    reference_day = _utc_today()

    resolved: List[Dict[str, Any]] = []
    seen_items = set()
    for raw in line_items:
        if not isinstance(raw, dict):
            raise _price_lookup_gap(
                "a price lookup line item is not an object",
                "Which explicit quote line should be priced?")
        line = dict(raw)
        # Caller supplied categories are untrusted and are replaced below
        # only when the selected verified row has unambiguous evidence.
        line.pop("category", None)
        for field in _PRICE_LOOKUP_FORBIDDEN_LINE_FIELDS:
            if field in line:
                raise _price_lookup_gap(
                    f"price lookup line must not override {field}",
                    "The verified price read is the only pricing authority.",
                    subjects=[_text(line.get("item_id")) or "line"])
        item_id = line.get("item_id")
        if not isinstance(item_id, str) or not item_id:
            raise _price_lookup_gap(
                "a price lookup line has no exact item_id string",
                "Which exact item should be priced?")
        if item_id in seen_items:
            raise _price_lookup_gap(
                f"the quote contains duplicate item {item_id!r}",
                f"Which single line applies to {item_id}?",
                subjects=[item_id])
        seen_items.add(item_id)
        pack_size = line.get("pack_size")
        if pack_size not in (1, "1"):
            raise _price_lookup_gap(
                f"price lookup line {item_id} requires pack_size 1",
                f"Which pack size applies to {item_id}?",
                subjects=[item_id])
        row = rows_by_item.get(item_id)
        if row is None:
            raise _price_lookup_gap(
                f"the verified price read has no row for item {item_id!r}",
                f"Which verified price row applies to {item_id}?",
                subjects=[item_id])
        _require_selected_row_terms(
            row,
            line=line,
            item_id=item_id,
            declared_columns=lookup.get('term_columns') or [],
        )
        _require_selected_row_status(
            row,
            item_id=item_id,
            declared_columns=declared_status_columns,
        )
        date_provenance = _require_selected_row_dates(
            row,
            item_id=item_id,
            declared_columns=declared_date_columns,
            today=reference_day,
        )
        sheet_row = row.get("__sheet_row")
        if type(sheet_row) is not int or sheet_row < 1:
            raise _price_lookup_gap(
                f"the verified price row for {item_id} has no integer "
                "__sheet_row",
                f"Can the original sheet row for {item_id} be read again?",
                subjects=[item_id])
        row_reference = (
            f"row {sheet_row} ({item_id!r})" if sheet_row >= 1
            else f"item {item_id!r}")

        price_entries: List[Tuple[str, Decimal, str]] = []
        if len(price_headers) > 1:
            for header in price_headers:
                if header not in row:
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} is missing "
                        f"repeated price column {header!r}",
                        f"What is the verified price in column {header!r} for "
                        f"item {item_id!r}?",
                        subjects=[item_id],
                        checked=[f"{header}=<missing>",
                                 f"{item_column}={item_id}"])
                price_text = _text(row.get(header))
                if not price_text:
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} has a "
                        f"blank repeated price column {header!r}",
                        f"What is the verified price in column {header!r} for "
                        f"item {item_id!r}?",
                        subjects=[item_id],
                        checked=[f"{header}=<blank>",
                                 f"{item_column}={item_id}"])
                try:
                    price_number = Decimal(price_text)
                except (InvalidOperation, ValueError) as exc:
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} has a "
                        f"non-numeric repeated price column {header!r}: "
                        f"{price_text!r}",
                        f"What is the verified price in column {header!r} for "
                        f"item {item_id!r}?",
                        subjects=[item_id],
                        checked=[f"{header}={price_text}",
                                 f"{item_column}={item_id}"]) from exc
                if not price_number.is_finite():
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} has a "
                        f"non-finite repeated price column {header!r}: "
                        f"{price_text!r}",
                        f"What is the verified price in column {header!r} for "
                        f"item {item_id!r}?",
                        subjects=[item_id],
                        checked=[f"{header}={price_text}",
                                 f"{item_column}={item_id}"])
                price_entries.append((header, price_number, price_text))
            reference_price = next(
                (entry for entry in price_entries
                 if entry[0] == price_column),
                price_entries[0])
            if any(entry[1] != reference_price[1]
                   for entry in price_entries):
                evidence = ", ".join(
                    f"{header}={text}" for header, _, text in price_entries)
                raise _price_lookup_gap(
                    f"the verified price row at {row_reference} has "
                    f"conflicting repeated price columns: {evidence}",
                    f"Which verified price applies to item {item_id!r}?",
                    subjects=[item_id],
                    checked=[f"{header}={text}"
                             for header, _, text in price_entries])

        row_currency: Optional[str] = None
        if not confirmed_mode and len(currency_headers) > 1:
            currency_entries: List[Tuple[str, str]] = []
            for header in currency_headers:
                if header not in row:
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} is missing "
                        f"repeated currency column {header!r}",
                        f"Which currency in column {header!r} applies to "
                        f"item {item_id!r}?",
                        subjects=[item_id],
                        checked=[f"{header}=<missing>",
                                 f"{item_column}={item_id}"])
                currency_text = _text(row.get(header))
                if not currency_text:
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} has a "
                        f"blank repeated currency column {header!r}",
                        f"Which currency in column {header!r} applies to "
                        f"item {item_id!r}?",
                        subjects=[item_id],
                        checked=[f"{header}=<blank>",
                                 f"{item_column}={item_id}"])
                currency_entries.append((header, currency_text.upper()))
            if currency_entries:
                if len({value for _, value in currency_entries}) > 1:
                    evidence = ", ".join(
                        f"{header}={value}"
                        for header, value in currency_entries)
                    raise _price_lookup_gap(
                        f"the verified price row at {row_reference} has "
                        f"conflicting repeated currency columns: {evidence}",
                        f"Which currency applies to item {item_id!r}?",
                        subjects=[item_id],
                        checked=[f"{header}={value}"
                                 for header, value in currency_entries])
                row_currency = next(
                    (value for header, value in currency_entries
                     if header == currency_column),
                    currency_entries[0][1])

        line_currency = _text(line.get("currency"))
        if not line_currency:
            raise _price_lookup_gap(
                f"quote line {item_id} has no currency",
                f"Which currency applies to {item_id}?",
                subjects=[item_id])
        line_currency = line_currency.upper()
        price_column_codes, _ = _header_currency_codes_and_field_key(
            price_column)
        if price_column_codes and set(price_column_codes) != {line_currency}:
            raise _price_lookup_gap(
                f"Price column {price_column!r} lists "
                f"{', '.join(price_column_codes)}, but the quote for "
                f"{item_id} uses {line_currency}.",
                f"Which currency governs {item_id}?",
                subjects=[item_id],
                checked=[
                    f"line={line_currency}",
                    f"column={price_column!r}",
                    f"column_currencies={','.join(price_column_codes)}",
                    f"item={item_id}",
                ])
        if confirmed_mode:
            if line_currency != confirmed_currency:
                raise _price_lookup_gap(
                    f"item {item_id} currency {line_currency} conflicts with "
                    f"the confirmed price currency {confirmed_currency}",
                    f"Which currency governs {item_id}?",
                    subjects=[item_id],
                    checked=[
                        f"line={line_currency}",
                        f"confirmed={confirmed_currency}",
                    ])
        else:
            if row_currency is None:
                row_currency = _text(row.get(currency_column)).upper()
            if not row_currency:
                raise _price_lookup_gap(
                    f"the verified price row for {item_id} has no currency",
                    f"Which currency applies to {item_id}?",
                    subjects=[item_id])
            if row_currency != line_currency:
                raise _price_lookup_gap(
                    f"item {item_id} currency {line_currency} conflicts with "
                    f"the verified price row currency {row_currency}",
                    f"Which currency governs {item_id}?",
                    subjects=[item_id],
                    checked=[f"line={line_currency}", f"row={row_currency}"])
        price = _decimal(
            row.get(price_column), f"verified {price_column}", sheet_row)
        if price < 0:
            raise _price_lookup_gap(
                f"the verified price for {item_id} must not be negative",
                f"Which verified price applies to {item_id}?",
                subjects=[item_id])
        binding = {
            "resource_id": _text(resource_id),
            "version": _text(version),
            "sheet_row": sheet_row,
            "row": sheet_row,
            "price_column": price_column,
        }
        if category_column is not None and category_column in row:
            category_value = row.get(category_column)
            if (
                isinstance(category_value, str)
                and category_value.strip()
            ):
                line["category"] = category_value
                binding["category_column"] = category_column
        if confirmed_mode:
            binding["confirmed_price_currency"] = confirmed_currency
        if date_provenance:
            binding.update(date_provenance)
        sheet_name = _text(sheet)
        if sheet_name:
            binding["sheet"] = sheet_name
        line["unit_price"] = str(price)
        line["currency"] = line_currency
        line["source_ref"] = dict(binding)
        line["evidence"] = [dict(binding)]
        resolved.append(line)
    return resolved


def lines_from_rows(
    *,
    rows: Sequence[Dict[str, Any]],
    columns: Optional[Dict[str, str]] = None,
    defaults: Optional[Dict[str, Any]] = None,
    discount_mode: str = "percent",
    discount_authority: str = "row-evidence",
    source_ref: Optional[Dict[str, Any]] = None,
    source_identity: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Return normalized line items; refuse rows with missing identity/value.

    ``source_identity`` is the accepted read receipt's resource/version/hash.
    A caller-supplied ``source_ref`` that conflicts with it is refused rather
    than copied into pricing evidence.
    """
    columns = dict(columns or {})
    defaults = dict(defaults or {})
    mapped_unit_price = columns.get("unit_price")
    if mapped_unit_price and not is_quote_price_candidate(
        mapped_unit_price, list(columns.values())
    ):
        raise NeedsContext({
            "concept": "quote_row",
            "reason": (
                "the employee-mapped unit_price column is not an approved "
                f"selling price: {mapped_unit_price!r}"
            ),
            "question": "Which column contains the selling price for these rows?",
            "kind": "business_decision",
        })
    mode = str(discount_mode or "percent").strip().lower()
    if mode not in ("percent", "amount"):
        raise NeedsContext({
            "concept": "quote_row",
            "reason": f"unsupported discount mode {discount_mode!r}",
            "question": "Is the row discount a percentage or an amount?",
            "kind": "business_decision",
        })
    identity_scope = dict(source_identity or source_ref or {})
    for date_field in ("evaluated_date", "valid_from", "valid_to"):
        identity_scope.pop(date_field, None)
    if source_identity and source_ref:
        for field in ("resource_id", "version", "sha256"):
            supplied = _text(source_ref.get(field))
            accepted = _text(source_identity.get(field))
            if supplied and accepted and supplied != accepted:
                raise NeedsContext({
                    "concept": "source_identity_conflict",
                    "reason": (
                        f"the supplied {field} conflicts with the accepted "
                        "read receipt"),
                    "question": (
                        f"Which source {field} governs these rows?"),
                    "checked_evidence": [f"supplied={supplied}",
                                         f"receipt={accepted}"],
                    "kind": "missing_evidence",
                })
    lines: List[Dict[str, Any]] = []
    today = _utc_today()
    for index, row in enumerate(list(rows or [])[:MAX_ROWS], start=1):
        if not isinstance(row, dict):
            continue
        def value(field: str) -> Any:
            key = columns.get(field, field)
            if key in row and row.get(key) not in (None, ""):
                return row.get(key)
            return defaults.get(field)
        item_id = _text(value("item_id"))
        if not item_id:
            raise NeedsContext({
                "concept": "quote_row",
                "reason": f"row {index} has no item identity",
                "question": f"Which item does row {index} describe?",
                "affected_subjects": [f"row {index}"],
                "kind": "missing_evidence",
            })
        quantity = _decimal(value("quantity"), "quantity", index)
        unit_price = _decimal(value("unit_price"), "unit_price", index)
        if quantity <= 0:
            raise NeedsContext({
                "concept": "quote_row",
                "reason": f"row {index} quantity must be positive",
                "question": f"What quantity applies to {item_id}?",
                "affected_subjects": [item_id],
                "kind": "missing_evidence",
            })
        if unit_price < 0:
            raise NeedsContext({
                "concept": "quote_row",
                "reason": f"row {index} price must not be negative",
                "question": f"What price applies to {item_id}?",
                "affected_subjects": [item_id],
                "kind": "missing_evidence",
            })
        _require_selected_row_status(
            row,
            item_id=item_id,
            declared_columns=list(columns.values()),
        )
        date_provenance = _require_selected_row_dates(
            row,
            item_id=item_id,
            declared_columns=list(columns.values()),
            today=today,
        )
        line = {
            "item_id": item_id,
            "description": _text(value("description")) or item_id,
            "quantity": str(quantity),
            "unit": (
                _text(value("unit"))
                or _quantity_header_time_unit(
                    columns.get("quantity", "quantity"))
                or "each"
            ),
            "pack_size": _text(value("pack_size")) or "1",
            "unit_price": str(unit_price),
            "price_basis": _text(value("price_basis")) or "contract",
            "currency": _text(value("currency")).upper(),
            "category": _text(value("category")),
            "source_ref": {
                **identity_scope,
                "resource_id": identity_scope.get("resource_id")
                or row.get("resource_id"),
                "version": identity_scope.get("version")
                or row.get("version"),
                "row": row.get("__row"),
                **(date_provenance or {}),
            },
            "evidence": [{
                **identity_scope,
                "resource_id": identity_scope.get("resource_id")
                or row.get("resource_id"),
                "version": identity_scope.get("version")
                or row.get("version"),
                "row": row.get("__row"),
                **(date_provenance or {}),
            }],
        }
        if not line["currency"]:
            raise NeedsContext({
                "concept": "quote_row",
                "reason": f"row {index} has no explicit currency",
                "question": f"What currency applies to {item_id}?",
                "affected_subjects": [item_id],
                "kind": "missing_evidence",
            })
        line_currency = str(line["currency"]).strip().upper()
        unit_price_codes, _ = _header_currency_codes_and_field_key(
            mapped_unit_price)
        if unit_price_codes and set(unit_price_codes) != {line_currency}:
            raise NeedsContext({
                "concept": "quote_row",
                "reason": (
                    f"Price column {mapped_unit_price!r} lists "
                    f"{', '.join(unit_price_codes)}, but the quote for "
                    f"{item_id} uses {line_currency}."
                ),
                "question": f"Which currency applies to {item_id}?",
                "affected_subjects": [item_id],
                "kind": "business_decision",
            })
        raw_discount = value("discount")
        if raw_discount not in (None, ""):
            discount = _decimal(raw_discount, "discount", index)
            if discount < 0:
                raise NeedsContext({
                    "concept": "quote_row",
                    "reason": f"row {index} discount must not be negative",
                    "question": f"What discount applies to {item_id}?",
                    "affected_subjects": [item_id],
                    "kind": "missing_evidence",
                })
            if mode == "percent":
                rate = discount / Decimal("100")
            else:
                gross = quantity * unit_price
                if gross == 0:
                    raise NeedsContext({
                        "concept": "quote_row",
                        "reason": (
                            f"row {index} amount discount has a zero gross"),
                        "question": f"What discount applies to {item_id}?",
                        "affected_subjects": [item_id],
                        "kind": "missing_evidence",
                    })
                rate = discount / gross
            if rate != 0:
                line["discount_rate"] = str(rate)
                line["discount_authority"] = discount_authority
        _require_selected_row_terms(
            row,
            line=line,
            item_id=item_id,
            declared_columns=list(columns.values()),
            quantity_constraints_only=True,
        )
        lines.append(line)
    if not lines:
        raise NeedsContext({
            "concept": "quote_rows",
            "reason": "the returned source contained no usable quote rows",
            "question": "Which authorized price rows apply to this quote?",
            "kind": "missing_evidence",
        })
    return lines


@register_assignment_adapter(
    "quote.lines_from_rows",
    description="Map runtime rows to quote line items with explicit columns",
    metadata={"effect": "local", "required_actions": ["calculate"],
              "required_inputs": ["rows", "columns"],
              "allow_standing_authorization": False},
)
async def _lines_from_rows(
    inputs: Dict[str, Any], context: Dict[str, Any],
) -> Dict[str, Any]:
    rows = inputs.get("rows") or []
    row_numbers = inputs.get("row_numbers")
    if row_numbers is not None:
        if (not isinstance(row_numbers, list) or len(row_numbers) != len(rows)
                or any(type(number) is not int or number < 1 for number in row_numbers)
                or row_numbers != sorted(set(row_numbers))):
            raise NeedsContext({
                "concept": "source_row_location",
                "reason": "the workbook row positions do not match the verified rows",
                "question": "Can the verified workbook range be read again?",
                "kind": "missing_evidence",
            })
        rows = [
            {**row, "__row": row_number} if isinstance(row, dict) else row
            for row_number, row in zip(row_numbers, rows)
        ]
    scope = inputs.get("current_price_scope")
    if scope is not None:
        rows = current_quote_rows(
            rows, scope["item_column"], scope["item"], scope["supplier"])
        if len(rows) != 1:
            raise NeedsContext({
                "concept": "current_price",
                "reason": "the verified register must yield one active price row",
                "question": "Which active price row applies to this quote?",
                "kind": "missing_evidence",
            })
    lines = lines_from_rows(
        rows=rows,
        columns=inputs.get("columns") or {},
        defaults=inputs.get("defaults") or {},
        discount_mode=str(inputs.get("discount_mode") or "percent"),
        discount_authority=str(
            inputs.get("discount_authority") or "row-evidence"),
        source_ref=inputs.get("source_ref") or {},
        source_identity=inputs.get("source_identity") or {},
    )
    return {
        "status": "applied",
        "summary": f"mapped {len(lines)} quote row(s)",
        "line_items": lines,
        "selected_count": len(lines),
        "truncated": len(inputs.get("rows") or []) > MAX_ROWS,
    }


def estimate_lines_from_calculated_rows(
    rows: Sequence[Dict[str, Any]],
    *,
    account_map: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Flatten calculated rows into provider estimate line items.

    Source references, evidence, discount-rule snapshots and gross/net
    intermediates stay in the calculation receipt; the provider payload keeps
    only fields the estimate operation accepts.
    """
    account_map = dict(account_map or {})
    lines: List[Dict[str, Any]] = []
    for raw in list(rows or [])[:MAX_ROWS]:
        if not isinstance(raw, dict):
            continue
        item_id = _text(raw.get("item_id"))
        line = {
            "item_id": item_id,
            "name": _text(raw.get("description")) or item_id or "Quote line",
            "quantity": _text(raw.get("quantity")),
            "rate": _text(raw.get("unit_price")),
        }
        if raw.get("unit"):
            line["unit"] = _text(raw.get("unit"))
        if account_map.get(item_id):
            line["account_id"] = account_map[item_id]
        rate = _text(raw.get("discount_rate"))
        if rate:
            try:
                points = Decimal(rate) * Decimal("100")
            except (InvalidOperation, ValueError):
                points = Decimal("0")
            if points != 0:
                line["discount_percent"] = str(points)
        lines.append(line)
    if not lines:
        raise NeedsContext({
            "concept": "quote_rows",
            "reason": "the calculated quote has no line items to send",
            "question": "Which calculated lines should be sent to the provider?",
            "kind": "missing_evidence",
        })
    return lines


@register_assignment_adapter(
    "quote.estimate_lines",
    description="Flatten calculated rows into provider estimate line items",
    metadata={"effect": "local", "required_actions": ["calculate"],
              "allow_standing_authorization": False},
)
async def _estimate_lines(
    inputs: Dict[str, Any], context: Dict[str, Any],
) -> Dict[str, Any]:
    lines = estimate_lines_from_calculated_rows(
        inputs.get("rows") or [],
        account_map=inputs.get("account_map") or {},
    )
    return {
        "status": "applied",
        "summary": f"prepared {len(lines)} estimate line(s)",
        "line_items": lines,
        "selected_count": len(lines),
    }
