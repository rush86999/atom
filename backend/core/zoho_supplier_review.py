"""Pure Zoho supplier-evidence mapper for the generic adapter.

No I/O, no mutation of the supplied records.  ValueError means the evidence
cannot be reviewed safely and should be routed to review_required.
"""

from decimal import Decimal, InvalidOperation

_MISSING = object()

_DIRECT_PO_KEYS = ("purchaseorder_id", "purchase_order_id", "po_id")
_LIST_PO_KEYS = ("purchaseorders", "purchase_orders")
_RATE_KEYS = ("rate", "unit_price", "unitprice", "unit_price_amount")
_SUBTOTAL_KEYS = ("sub_total", "subtotal")


def _present(value):
    return value is not None and value != ""


def _as_dict(value, what):
    if not isinstance(value, dict):
        raise ValueError("%s must be an object" % what)
    return value


_ENVELOPE_KEYS = (
    "data", "result", "bill", "invoice", "receipt", "order", "purchaseorder",
)


def _reject_envelopes(obj, context):
    for key in _ENVELOPE_KEYS:
        if isinstance(obj.get(key), dict):
            raise ValueError("nested envelope %s in %s" % (key, context))


def _text(value, field):
    if isinstance(value, bool) or value is None:
        raise ValueError("missing or malformed %s" % field)
    if isinstance(value, str):
        value = value.strip()
        if not value:
            raise ValueError("missing or malformed %s" % field)
        return value
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    raise ValueError("missing or malformed %s" % field)


def _alias_text(obj, names, field, required=True):
    found = []
    for name in names:
        if _present(obj.get(name)):
            found.append((name, _text(obj.get(name), field)))
    if not found:
        if required:
            raise ValueError("missing %s" % field)
        return _MISSING
    first = found[0][1]
    for name, value in found[1:]:
        if value != first:
            raise ValueError("conflicting %s aliases (%s)" % (field, name))
    return first


def _decimal(value, field):
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError("missing or malformed %s" % field)
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("malformed %s" % field)
    if not number.is_finite():
        raise ValueError("non-finite %s" % field)
    if number < 0:
        raise ValueError("negative %s" % field)
    return number


def _quantity(value, field):
    number = _decimal(value, field)
    if number <= 0:
        raise ValueError("nonpositive %s" % field)
    return number


def _decimal_alias(obj, names, field, required=True):
    found = []
    for name in names:
        if _present(obj.get(name)):
            found.append((name, _decimal(obj.get(name), field)))
    if not found:
        if required:
            raise ValueError("missing %s" % field)
        return _MISSING
    first = found[0][1]
    for name, value in found[1:]:
        if value != first:
            raise ValueError("conflicting %s aliases (%s)" % (field, name))
    return first


def _first_raw(obj, names):
    for name in names:
        if _present(obj.get(name)):
            return obj.get(name)
    return _MISSING


def _format_money(number):
    text = format(number, "f")
    if "." not in text:
        return text + ".00"
    whole, fraction = text.split(".", 1)
    fraction = fraction.rstrip("0")
    if len(fraction) < 2:
        fraction = fraction.ljust(2, "0")
    return whole + "." + fraction


def _require_cents(number, field):
    scaled = number * 100
    if scaled != scaled.to_integral_value():
        raise ValueError("%s not representable in cents" % field)


_MAX_TAX_DIGITS = 30
_MAX_TAX_EXPONENT = 30


def _exact_cents(number, field):
    """Convert a nonnegative Decimal to cents without context rounding."""
    if number == 0:
        return 0
    _, digits, exponent = number.as_tuple()
    if len(digits) > _MAX_TAX_DIGITS or abs(exponent) > _MAX_TAX_EXPONENT:
        raise ValueError("%s out of range" % field)
    coefficient = 0
    for digit in digits:
        coefficient = coefficient * 10 + digit
    if exponent >= -2:
        return coefficient * 10 ** (exponent + 2)
    divisor = 10 ** (-exponent - 2)
    quotient, remainder = divmod(coefficient, divisor)
    if remainder:
        raise ValueError("%s not representable in cents" % field)
    return quotient


def _tax_name(value, field):
    if not isinstance(value, str):
        raise ValueError("missing or malformed %s" % field)
    name = value.strip()
    if not name:
        raise ValueError("missing or malformed %s" % field)
    return name


def _check_bill_taxes(bill, tax_total):
    if "taxes" not in bill:
        return
    taxes = bill.get("taxes")
    if taxes is None:
        return
    if not isinstance(taxes, list):
        raise ValueError("bill taxes must be a list")
    if not taxes:
        return

    seen = set()
    amounts = []
    for index, entry in enumerate(taxes, 1):
        context = "bill tax %d" % index
        entry = _as_dict(entry, context)
        if set(entry) != {"tax_name", "tax_amount"}:
            raise ValueError("unexpected keys in %s" % context)
        name = _tax_name(entry.get("tax_name"), context + " tax_name")
        key = name.casefold()
        if key in seen:
            raise ValueError("duplicate %s tax_name" % context)
        seen.add(key)
        amounts.append(
            _exact_cents(
                _decimal(entry.get("tax_amount"), context + " tax_amount"),
                context + " tax_amount",
            )
        )
    if sum(amounts) != _exact_cents(tax_total, "tax_total"):
        raise ValueError("The tax amounts on the bill do not add up to its stated tax total.")


def _preserve(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    return value


def _is_zeroish(value):
    if value is None or value is False or value == "":
        return True
    if isinstance(value, (list, tuple, dict)) and not value:
        return True
    try:
        return Decimal(str(value).strip()) == 0
    except (InvalidOperation, ValueError):
        return False


_HEADER_METADATA_KEYS = frozenset((
    "discount_setting",
    "tds_calculation_type",
    "tax_rounding",
    "track_discount_in_account",
    "adjustment_description",
    "is_discount_before_tax",
    "tax_override_preference",
))
_LINE_METADATA_KEYS = frozenset((
    "tax_type",
    "product_tax_category",
))
_METADATA_KEYS_LOWER = frozenset(
    key.lower() for key in _HEADER_METADATA_KEYS | _LINE_METADATA_KEYS
)
_TDS_CALCULATION_TYPES = frozenset(("tds_item_level",))
_LINE_TAX_TYPES = frozenset(("tax",))
_PRODUCT_TAX_CATEGORY_KEYS = frozenset((
    "description",
    "tax_category_code",
    "tax_category_name",
))


def _blank_metadata(value):
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict)):
        return not value
    return False


def _header_metadata_ok(key, value):
    if key == "discount_setting":
        return isinstance(value, str) and value == "flat"
    if key == "tds_calculation_type":
        return isinstance(value, str) and value in _TDS_CALCULATION_TYPES
    if key == "tax_rounding":
        return isinstance(value, str) and value == "entity_level"
    if key in ("track_discount_in_account", "is_discount_before_tax"):
        return isinstance(value, bool)
    if key == "adjustment_description":
        return isinstance(value, str)
    if key == "tax_override_preference":
        return isinstance(value, str) and value == "no_override"
    return False


def _product_tax_category_ok(value):
    if not isinstance(value, dict):
        return False
    for key, item in value.items():
        if not isinstance(key, str) or key not in _PRODUCT_TAX_CATEGORY_KEYS:
            return False
        if not isinstance(item, str):
            return False
    return True


def _line_metadata_ok(key, value):
    if key == "tax_type":
        return isinstance(value, str) and value in _LINE_TAX_TYPES
    if key == "product_tax_category":
        return _product_tax_category_ok(value)
    return False


def _reject_unexpected(obj, context, allowed_tax=()):
    allowed_tax = set(allowed_tax)
    allowed_tax_lower = {name.lower() for name in allowed_tax}
    is_header = context in ("bill", "order")
    is_line = context.startswith(("bill line ", "order line "))
    for key, value in obj.items():
        if not isinstance(key, str):
            raise ValueError("unexpected non-string key %r in %s" % (key, context))
        lowered = key.lower()
        if lowered in _METADATA_KEYS_LOWER:
            if key in _HEADER_METADATA_KEYS:
                if is_header and (
                    _blank_metadata(value) or _header_metadata_ok(key, value)
                ):
                    continue
            elif key in _LINE_METADATA_KEYS:
                if is_line and (
                    _blank_metadata(value) or _line_metadata_ok(key, value)
                ):
                    continue
            raise ValueError("unexpected %s in %s" % (key, context))
        if "tax" in lowered and key not in allowed_tax:
            if lowered in allowed_tax_lower or not _is_zeroish(value):
                raise ValueError("unexpected %s in %s" % (key, context))
        if any(part in lowered for part in (
            "discount", "adjustment", "withholding", "surcharge",
            "roundoff", "round_off", "tds", "tcs", "withheld",
        )):
            if _is_zeroish(value):
                continue
            if "discount" in lowered and lowered.endswith(
                ("_type", "_reason", "_note", "_description", "_name")
            ):
                continue
            raise ValueError("unexpected %s in %s" % (key, context))


def _check_org(obj, organization_id, context):
    found = []
    for key in ("organization_id", "org_id"):
        if _present(obj.get(key)):
            found.append(_text(obj.get(key), key))
    organization = obj.get("organization")
    if isinstance(organization, dict) and _present(organization.get("organization_id")):
        found.append(_text(organization.get("organization_id"), "organization_id"))
    for value in found:
        if value != organization_id:
            raise ValueError("organization conflict in %s" % context)


def _reject_void(obj, context, *, void_message=None):
    for key in ("status", "bill_status", "order_status"):
        if _present(obj.get(key)):
            status = _text(obj.get(key), context + " status").strip().lower()
            if status in ("void", "voided", "canceled", "cancelled"):
                raise ValueError(void_message or "void %s" % context)
    for key in ("is_void", "is_voided", "void", "voided", "is_deleted", "deleted"):
        value = obj.get(key)
        if value is not None and _bool(value, context + " " + key):
            raise ValueError(void_message or "void %s" % context)


def _currency(obj, context):
    return _alias_text(obj, ("currency_code", "currency"), context + " currency")


_VOID_RECEIPT = "void supplier receipt or linked bill"
_BILL_LINK_REVIEW = "receipt bill link requires review"
_RECEIPT_BILL_TOTAL_REVIEW = "receipt linked bill total requires review"
_RECEIPT_QTY_TOTAL_REVIEW = "receipt quantity total requires review"
_ORDER_RECEIVED_QTY_REVIEW = (
    "order received quantity does not match order quantity"
)
_BILL_PO_LINE_LINK_REVIEW = "bill purchase order line link requires review"
_RECEIPT_BILL_LINE_LINK_REVIEW = "receipt bill line link requires review"
_ORDER_BILL_LINK_REVIEW = "purchase order bills require review"
_ORDER_BILL_TOTAL_REVIEW = "purchase order linked bill total requires review"
_ORDER_RECEIVE_LINK_REVIEW = (
    "purchase order purchasereceives require review"
)


def _check_linked_bill(
    linked, context, bill_id, bill_number, organization_id, bill_total,
    order_vendor_id, order_currency, order_po_id,
    link_message=_BILL_LINK_REVIEW,
    total_message=_RECEIPT_BILL_TOTAL_REVIEW,
):
    try:
        linked_bill_id = _text(linked.get("bill_id"), "bill_id")
        _check_org(linked, organization_id, context)
    except ValueError:
        raise ValueError(link_message)
    if linked_bill_id != bill_id:
        raise ValueError(link_message)
    linked_bill_number = linked.get("bill_number", _MISSING)
    try:
        if bill_number is not _MISSING and _present(bill_number):
            bill_number = _text(bill_number, "bill_number")
        else:
            bill_number = _MISSING
        if linked_bill_number is not _MISSING and _present(linked_bill_number):
            linked_bill_number = _text(
                linked_bill_number, context + " bill_number"
            )
        else:
            linked_bill_number = _MISSING
    except ValueError:
        raise ValueError(link_message)
    if (
        bill_number is not _MISSING
        and linked_bill_number is not _MISSING
        and bill_number != linked_bill_number
    ):
        raise ValueError(link_message)

    try:
        linked_vendor = _alias_text(
            linked, ("vendor_id",), context + " vendor_id", required=False
        )
        if linked_vendor is not _MISSING and linked_vendor != order_vendor_id:
            raise ValueError("vendor conflict")
        linked_currency = _alias_text(
            linked, ("currency_code", "currency"), context + " currency",
            required=False,
        )
        if linked_currency is not _MISSING and linked_currency != order_currency:
            raise ValueError("currency conflict")
        if any(
            _present(linked.get(key))
            for key in _DIRECT_PO_KEYS + _LIST_PO_KEYS
        ):
            if _bill_po_id(linked) != order_po_id:
                raise ValueError("wrong purchase order link")
    except ValueError:
        raise ValueError(link_message)

    raw_total = linked.get("total", _MISSING)
    if raw_total is not _MISSING:
        try:
            linked_total = _decimal(raw_total, context + " linked bill total")
        except ValueError:
            raise ValueError(total_message)
        if linked_total != bill_total:
            raise ValueError(total_message)


def _check_receipt_bills(
    receipt, context, bill_id, bill_number, organization_id, bill_total,
    order_vendor_id, order_currency, order_po_id,
):
    try:
        is_billed = _bool(receipt.get("is_billed"), context + " is_billed")
    except ValueError:
        raise ValueError(_BILL_LINK_REVIEW)

    bills = receipt.get("bills", [])
    if not isinstance(bills, list):
        raise ValueError(_BILL_LINK_REVIEW)

    for linked in bills:
        if not isinstance(linked, dict):
            raise ValueError(_BILL_LINK_REVIEW)
        _reject_void(linked, context, void_message=_VOID_RECEIPT)

    raw_is_billed = receipt.get("is_billed")
    is_billed_present = "is_billed" in receipt
    if is_billed_present and (
        raw_is_billed is None
        or (isinstance(raw_is_billed, str) and not raw_is_billed.strip())
    ):
        raise ValueError(_BILL_LINK_REVIEW)

    line_bill_links = False
    for lines_key in ("line_items", "lines"):
        lines = receipt.get(lines_key)
        if not isinstance(lines, (list, tuple)):
            continue
        if any(
            isinstance(line, dict) and line.get("bill_line_items")
            for line in lines
        ):
            line_bill_links = True
            break

    if "billed_status" in receipt:
        billed_status = receipt.get("billed_status")
        if not isinstance(billed_status, str):
            raise ValueError(_BILL_LINK_REVIEW)
        billed_status = billed_status.strip().lower()
        if billed_status not in ("billed", "unbilled"):
            raise ValueError(_BILL_LINK_REVIEW)
        if is_billed_present and is_billed != (billed_status == "billed"):
            raise ValueError(_BILL_LINK_REVIEW)
        if billed_status == "billed":
            if not bills:
                raise ValueError(_BILL_LINK_REVIEW)
        elif bills or line_bill_links:
            raise ValueError(_BILL_LINK_REVIEW)

    if not bills:
        if is_billed:
            raise ValueError(_BILL_LINK_REVIEW)
        if is_billed_present and not is_billed and line_bill_links:
            raise ValueError(_BILL_LINK_REVIEW)
        return
    if "is_billed" in receipt and not is_billed:
        raise ValueError(_BILL_LINK_REVIEW)
    if len(bills) != 1:
        raise ValueError(_BILL_LINK_REVIEW)

    _check_linked_bill(
        bills[0], context, bill_id, bill_number, organization_id, bill_total,
        order_vendor_id, order_currency, order_po_id,
    )


def _check_order_bills(
    order, context, bill_id, bill_number, organization_id, bill_total,
    order_vendor_id, order_currency, order_po_id,
):
    if "bills" not in order:
        return
    bills = order.get("bills")
    if not isinstance(bills, list) or not bills:
        raise ValueError(_ORDER_BILL_LINK_REVIEW)
    seen = set()
    for index, linked in enumerate(bills, 1):
        link_context = "%s bill %d" % (context, index)
        if not isinstance(linked, dict):
            raise ValueError(_ORDER_BILL_LINK_REVIEW)
        try:
            _reject_void(
                linked, link_context, void_message=_ORDER_BILL_LINK_REVIEW
            )
        except ValueError:
            raise ValueError(_ORDER_BILL_LINK_REVIEW)
        try:
            linked_bill_id = _text(linked.get("bill_id"), "bill_id")
        except ValueError:
            raise ValueError(_ORDER_BILL_LINK_REVIEW)
        if linked_bill_id in seen:
            raise ValueError(_ORDER_BILL_LINK_REVIEW)
        seen.add(linked_bill_id)
        _check_linked_bill(
            linked, link_context, bill_id, bill_number, organization_id,
            bill_total, order_vendor_id, order_currency, order_po_id,
            link_message=_ORDER_BILL_LINK_REVIEW,
            total_message=_ORDER_BILL_TOTAL_REVIEW,
        )
    if seen != {bill_id}:
        raise ValueError(_ORDER_BILL_LINK_REVIEW)


def _check_order_receives(order, context, receive_ids):
    if "purchasereceives" not in order:
        return
    receives = order.get("purchasereceives")
    if not isinstance(receives, list) or not receives:
        raise ValueError(_ORDER_RECEIVE_LINK_REVIEW)
    seen = set()
    for index, linked in enumerate(receives, 1):
        link_context = "%s purchase receive %d" % (context, index)
        if not isinstance(linked, dict):
            raise ValueError(_ORDER_RECEIVE_LINK_REVIEW)
        try:
            _reject_void(
                linked, link_context, void_message=_ORDER_RECEIVE_LINK_REVIEW
            )
        except ValueError:
            raise ValueError(_ORDER_RECEIVE_LINK_REVIEW)
        try:
            receive_id = _alias_text(
                linked,
                ("receive_id", "receipt_id", "purchase_receive_id"),
                link_context + " receive_id",
            )
        except ValueError:
            raise ValueError(_ORDER_RECEIVE_LINK_REVIEW)
        if receive_id in seen:
            raise ValueError(_ORDER_RECEIVE_LINK_REVIEW)
        seen.add(receive_id)
    if seen != set(receive_ids):
        raise ValueError(_ORDER_RECEIVE_LINK_REVIEW)


def _bool(value, field):
    if value is None or value == "":
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
    raise ValueError("malformed %s" % field)


def _get_lines(obj, context):
    present = [(key, obj.get(key)) for key in ("line_items", "lines") if _present(obj.get(key))]
    if not present:
        raise ValueError("missing %s line_items" % context)
    if len(present) > 1:
        raise ValueError("ambiguous %s line_items" % context)
    lines = present[0][1]
    if not isinstance(lines, (list, tuple)) or not lines:
        raise ValueError("missing %s line_items" % context)
    return list(lines)


def _line_total(item, quantity, rate, context):
    found = []
    for key in ("item_total", "line_total", "amount", "total"):
        if _present(item.get(key)):
            found.append((key, _decimal(item.get(key), context + " " + key)))
    if not found:
        return
    first = found[0][1]
    for key, value in found[1:]:
        if value != first:
            raise ValueError("conflicting %s item total aliases" % context)
    if first != (quantity * rate):
        raise ValueError("inconsistent %s item_total" % context)


_LINE_ID_ACTIONS = {
    "bill": "bill",
    "order": "order",
    "receipt": "receiving",
}


def _strict_id(value, field):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("missing or malformed %s" % field)
    return _text(value, field)


def _check_line_identifier(item, context, kind, seen):
    raw = item.get("line_item_id", _MISSING)
    if raw is _MISSING:
        return _MISSING
    try:
        identifier = _strict_id(raw, context + " line_item_id")
    except ValueError:
        raise ValueError(
            "malformed %s line identifier, check original %s records"
            % (kind, _LINE_ID_ACTIONS[kind])
        )
    if identifier in seen:
        raise ValueError(
            "duplicate %s line identifier, check original %s records"
            % (kind, _LINE_ID_ACTIONS[kind])
        )
    seen.add(identifier)
    return identifier


def _map_lines(obj, context, meta=None):
    mapped = []
    seen_line_ids = set()
    for index, item in enumerate(_get_lines(obj, context)):
        item = _as_dict(item, "%s line %d" % (context, index + 1))
        line_context = "%s line %d" % (context, index + 1)
        _reject_unexpected(item, line_context)
        identifier = _check_line_identifier(
            item, line_context, context, seen_line_ids
        )

        item_id = _text(item.get("item_id"), line_context + " item_id")
        unit = _text(item.get("unit"), line_context + " unit")
        quantity_raw = item.get("quantity")
        rate_raw = _first_raw(item, _RATE_KEYS)
        quantity = _quantity(quantity_raw, line_context + " quantity")
        if context == "order" and "quantity_received" in item:
            try:
                received = _quantity(
                    item.get("quantity_received"),
                    line_context + " quantity_received",
                )
            except ValueError:
                raise ValueError(_ORDER_RECEIVED_QTY_REVIEW)
            if received != quantity:
                raise ValueError(_ORDER_RECEIVED_QTY_REVIEW)
        rate = _decimal_alias(item, _RATE_KEYS, line_context + " rate")
        _line_total(item, quantity, rate, line_context)

        line = {
            "item_id": item_id,
            "unit": unit,
            "quantity": _preserve(quantity_raw),
            "unit_price": _preserve(rate_raw),
        }
        if _present(item.get("sku")):
            line["sku"] = _preserve(item.get("sku"))
        mapped.append(line)
        if meta is not None:
            meta.append({
                "line_item_id": identifier,
                "item_id": item_id,
                "purchaseorder_item_id": item.get(
                    "purchaseorder_item_id", _MISSING
                ),
            })
    return mapped


def _mapped_subtotal(lines, context):
    return sum(
        _decimal(line.get("quantity"), context + " line quantity")
        * _decimal(line.get("unit_price"), context + " line rate")
        for line in lines
    )


def _declared_subtotal(record, context, lines):
    computed = _mapped_subtotal(lines, context)
    declared = _decimal_alias(
        record, _SUBTOTAL_KEYS, context + " sub_total", required=False
    )
    if declared is _MISSING:
        return computed
    _require_cents(declared, context + " sub_total")
    if declared != computed:
        raise ValueError("%s sub_total does not match line items" % context)
    return computed


def _check_order_financials(order, tax_total, total, inclusive, shipping):
    order_tax_total = _decimal_alias(
        order, ("tax_total", "tax_amount"), "order tax_total", required=False
    )
    if order_tax_total is not _MISSING and order_tax_total != tax_total:
        raise ValueError("order tax_total conflicts with bill")

    if _present(order.get("is_inclusive_tax")):
        order_inclusive = _bool(
            order.get("is_inclusive_tax"), "order is_inclusive_tax"
        )
        if order_inclusive != inclusive:
            raise ValueError("order is_inclusive_tax conflicts with bill")

    order_shipping = _decimal_alias(
        order, ("shipping_charge", "freight"), "order shipping_charge",
        required=False,
    )
    if order_shipping is not _MISSING and order_shipping != shipping:
        raise ValueError("order shipping_charge conflicts with bill")

    order_total = _decimal_alias(
        order, ("total", "total_amount"), "order total", required=False
    )
    if order_total is not _MISSING and order_total != total:
        raise ValueError("order total conflicts with bill")


def _check_bill_po_line_links(bill_meta, order_meta):
    order_by_line_id = {
        entry["line_item_id"]: entry
        for entry in order_meta
        if entry["line_item_id"] is not _MISSING
    }
    for entry in bill_meta:
        raw = entry["purchaseorder_item_id"]
        if raw is _MISSING or not _present(raw):
            continue
        try:
            reference = _strict_id(raw, "purchaseorder_item_id")
        except ValueError:
            raise ValueError(_BILL_PO_LINE_LINK_REVIEW)
        target = order_by_line_id.get(reference)
        if target is None or target["item_id"] != entry["item_id"]:
            raise ValueError(_BILL_PO_LINE_LINK_REVIEW)


def _check_receipt_bill_line_links(item, item_id, effective, bill_by_line_id):
    links = item.get("bill_line_items", _MISSING)
    if links is _MISSING or not _present(links):
        return
    if not isinstance(links, list):
        raise ValueError(_RECEIPT_BILL_LINE_LINK_REVIEW)
    if not links:
        return
    if len(links) != 1:
        raise ValueError(_RECEIPT_BILL_LINE_LINK_REVIEW)
    entry = links[0]
    if not isinstance(entry, dict) or set(entry) != {"bill_item_id", "quantity"}:
        raise ValueError(_RECEIPT_BILL_LINE_LINK_REVIEW)
    try:
        reference = _strict_id(entry.get("bill_item_id"), "bill_item_id")
        quantity = _quantity(entry.get("quantity"), "quantity")
    except ValueError:
        raise ValueError(_RECEIPT_BILL_LINE_LINK_REVIEW)
    target = bill_by_line_id.get(reference)
    if target is None or target["item_id"] != item_id:
        raise ValueError(_RECEIPT_BILL_LINE_LINK_REVIEW)
    if quantity != effective:
        raise ValueError(_RECEIPT_BILL_LINE_LINK_REVIEW)


def _map_receipts(
    receipts, order_po_id, organization_id, order_vendor_id, order_currency,
    order_lines, bill_id, bill_number, bill_total, bill_by_line_id,
):
    order_by_item = {line["item_id"]: line for line in order_lines}
    mapped = []
    seen = set()
    seen_line_ids = set()
    for index, raw in enumerate(receipts):
        context = "receipt %d" % (index + 1)
        receipt = _as_dict(raw, context)
        _reject_envelopes(receipt, context)
        _check_org(receipt, organization_id, context)
        _reject_void(receipt, context, void_message=_VOID_RECEIPT)
        _check_receipt_bills(
            receipt, context, bill_id, bill_number, organization_id, bill_total,
            order_vendor_id, order_currency, order_po_id,
        )
        _reject_unexpected(receipt, context)

        receipt_vendor = _alias_text(
            receipt, ("vendor_id",), context + " vendor_id", required=False
        )
        if receipt_vendor is not _MISSING and receipt_vendor != order_vendor_id:
            raise ValueError("vendor conflict in %s" % context)
        receipt_currency = _alias_text(
            receipt, ("currency_code", "currency"), context + " currency",
            required=False,
        )
        if receipt_currency is not _MISSING and receipt_currency != order_currency:
            raise ValueError("currency conflict in %s" % context)

        receive_id = _alias_text(
            receipt, ("receive_id", "receipt_id"), context + " receive_id"
        )
        if receive_id in seen:
            raise ValueError("duplicate receipt id")
        seen.add(receive_id)

        receipt_po_id = _alias_text(
            receipt, _DIRECT_PO_KEYS, context + " purchaseorder_id"
        )
        if receipt_po_id != order_po_id:
            raise ValueError("wrong purchase order link in %s" % context)

        statuses = []
        for key in ("status", "received_status"):
            if _present(receipt.get(key)):
                status = _text(
                    receipt.get(key), context + " status"
                ).strip().lower()
                if status != "received":
                    raise ValueError("bad receipt status in %s" % context)
                statuses.append(status)
        if not statuses:
            raise ValueError("bad receipt status in %s" % context)

        lines = []
        quantities = []
        units = []
        for line_index, item in enumerate(_get_lines(receipt, context)):
            line_context = "%s line %d" % (context, line_index + 1)
            item = _as_dict(item, line_context)
            _reject_unexpected(item, line_context)
            _check_line_identifier(item, line_context, "receipt", seen_line_ids)

            item_id = _text(item.get("item_id"), line_context + " item_id")
            unit = _text(item.get("unit"), line_context + " unit")
            quantity_raw = item.get("quantity")
            received_raw = item.get("received_quantity")
            if _present(quantity_raw):
                quantity = _quantity(quantity_raw, line_context + " quantity")
            else:
                quantity = _MISSING
            if _present(received_raw):
                received = _quantity(
                    received_raw, line_context + " received_quantity"
                )
            else:
                received = _MISSING
            if quantity is _MISSING and received is _MISSING:
                raise ValueError("missing %s quantity" % line_context)
            if (
                quantity is not _MISSING
                and received is not _MISSING
                and quantity != received
            ):
                raise ValueError("quantity conflict in %s" % line_context)
            effective = received if received is not _MISSING else quantity
            effective_raw = (
                received_raw if received is not _MISSING else quantity_raw
            )
            _check_receipt_bill_line_links(
                item, item_id, effective, bill_by_line_id
            )
            quantities.append(effective)
            units.append(unit)

            rate = _decimal_alias(
                item, _RATE_KEYS, line_context + " rate", required=False
            )
            order_line = order_by_item.get(item_id)
            order_rate = None
            if order_line is not None:
                order_rate = _decimal(
                    order_line.get("unit_price"), line_context + " order rate"
                )
            if rate is not _MISSING:
                if order_rate is not None and rate != order_rate:
                    raise ValueError("rate conflict in %s" % line_context)
                check_rate = rate
            else:
                check_rate = order_rate
            if check_rate is not None:
                _line_total(item, effective, check_rate, line_context)

            line = {"item_id": item_id, "unit": unit}
            if _present(item.get("sku")):
                line["sku"] = _preserve(item.get("sku"))
            line["received_quantity"] = _preserve(effective_raw)
            lines.append(line)

        if "total_quantity_received" in receipt:
            try:
                declared_total = _quantity(
                    receipt.get("total_quantity_received"),
                    context + " total_quantity_received",
                )
            except ValueError:
                raise ValueError(_RECEIPT_QTY_TOTAL_REVIEW)
            if len(set(units)) > 1:
                raise ValueError(_RECEIPT_QTY_TOTAL_REVIEW)
            if declared_total != sum(quantities, Decimal("0")):
                raise ValueError(_RECEIPT_QTY_TOTAL_REVIEW)

        mapped.append({
            "receive_id": receive_id,
            "po_id": receipt_po_id,
            "status": "received",
            "version": receipt.get("last_modified_time"),
            "line_items": lines,
        })
    if not mapped:
        raise ValueError("no receipts")
    return mapped


def _bill_po_id(bill):
    direct = [
        (key, _text(bill.get(key), "purchaseorder_id"))
        for key in _DIRECT_PO_KEYS
        if _present(bill.get(key))
    ]
    listed = [key for key in _LIST_PO_KEYS if _present(bill.get(key))]

    direct_ids = set(value for _, value in direct)
    if len(direct_ids) > 1:
        raise ValueError("conflicting purchaseorder_id aliases")
    if direct and listed:
        raise ValueError("ambiguous purchaseorder links")
    if listed:
        if len(listed) > 1:
            raise ValueError("ambiguous purchaseorder links")
        entries = bill.get(listed[0])
        if isinstance(entries, (str, dict)):
            entries = [entries]
        if not isinstance(entries, (list, tuple)) or len(entries) != 1:
            raise ValueError("ambiguous purchaseorder links")
        entry = entries[0]
        if isinstance(entry, dict):
            return _alias_text(entry, _DIRECT_PO_KEYS, "purchaseorder_id")
        return _text(entry, "purchaseorder_id")
    if direct:
        return direct[0][1]
    raise ValueError("missing purchaseorder link")


def normalize_supplier_evidence(bill, order, receipts, organization_id):
    """Map raw bill/order/receipts to the generic adapter's evidence shape."""
    organization_id = _text(organization_id, "organization_id")
    bill = _as_dict(bill, "bill")
    order = _as_dict(order, "order")
    _reject_envelopes(bill, "bill")
    _reject_envelopes(order, "order")

    _check_org(bill, organization_id, "bill")
    _check_org(order, organization_id, "order")
    _reject_void(bill, "bill")
    _reject_void(order, "order")
    allowed_tax = ("tax_total", "tax_amount", "is_inclusive_tax")
    _reject_unexpected(bill, "bill", allowed_tax=allowed_tax + ("taxes",))
    _reject_unexpected(order, "order", allowed_tax=allowed_tax)

    bill_id = _text(bill.get("bill_id"), "bill_id")
    bill_number = bill.get("bill_number", _MISSING)
    order_po_id = _alias_text(order, _DIRECT_PO_KEYS, "purchaseorder_id")
    bill_po_id = _bill_po_id(bill)
    if bill_po_id != order_po_id:
        raise ValueError("wrong purchase order link on bill")

    vendor_id = _text(bill.get("vendor_id"), "vendor_id")
    order_vendor_id = _text(order.get("vendor_id"), "vendor_id")
    if vendor_id != order_vendor_id:
        raise ValueError("vendor conflict")

    currency = _currency(bill, "bill")
    if currency != _currency(order, "order"):
        raise ValueError("currency conflict")

    bill_meta = []
    order_meta = []
    invoice_lines = _map_lines(bill, "bill", bill_meta)
    order_lines = _map_lines(order, "order", order_meta)
    _check_bill_po_line_links(bill_meta, order_meta)
    bill_by_line_id = {
        entry["line_item_id"]: entry
        for entry in bill_meta
        if entry["line_item_id"] is not _MISSING
    }

    subtotal = _declared_subtotal(bill, "bill", invoice_lines)
    _declared_subtotal(order, "order", order_lines)

    tax_total = _decimal_alias(
        bill, ("tax_total", "tax_amount"), "tax_total"
    )
    _check_bill_taxes(bill, tax_total)
    total = _decimal_alias(bill, ("total", "total_amount"), "total")
    inclusive = _bool(bill.get("is_inclusive_tax"), "is_inclusive_tax")

    net = subtotal if inclusive else subtotal + tax_total

    shipping = _decimal_alias(
        bill, ("shipping_charge", "freight"), "shipping_charge", required=False
    )
    if shipping is _MISSING:
        residual = total - net
        if residual != 0:
            raise ValueError("missing shipping_charge with non-zero residual")
        shipping = Decimal("0")

    if total != (net + shipping):
        raise ValueError("bill total does not reconcile")

    _require_cents(total, "total")
    _require_cents(tax_total, "tax_total")
    _require_cents(shipping, "shipping")

    _check_order_financials(order, tax_total, total, inclusive, shipping)

    receiving = _map_receipts(
        receipts, order_po_id, organization_id, order_vendor_id, currency,
        order_lines, bill_id, bill_number, total, bill_by_line_id,
    )
    _check_order_bills(
        order, "order", bill_id, bill_number, organization_id, total,
        order_vendor_id, currency, order_po_id,
    )
    _check_order_receives(
        order, "order", [receipt["receive_id"] for receipt in receiving],
    )

    result = {
        "invoice": {
            "po_id": bill_po_id,
            "invoice_id": bill_id,
            "vendor_id": vendor_id,
            "currency": currency,
            "freight": _format_money(shipping),
            "total": _format_money(total),
            "tax_total": _format_money(tax_total),
            "is_inclusive_tax": inclusive,
            "version": bill.get("last_modified_time"),
            "line_items": invoice_lines,
        },
        "purchase_order": {
            "po_id": order_po_id,
            "vendor_id": order_vendor_id,
            "currency": currency,
            "version": order.get("last_modified_time"),
            "line_items": order_lines,
        },
        "receiving": receiving[0],
    }
    if len(receiving) > 1:
        result["additional_receiving"] = receiving[1:]
    return result


# Adapter-facing entry point for the pure mapping operation.
map_supplier_evidence = normalize_supplier_evidence

__all__ = [
    "normalize_supplier_evidence",
    "map_supplier_evidence",
]
