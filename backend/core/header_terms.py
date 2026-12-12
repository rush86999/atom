"""Shared header-label detection for tabular imports."""

import re


_BASE_HEADER_TERMS = (
    "id",
    "name",
    "code",
    "sku",
    "item",
    "model",
    "part",
    "product",
    "description",
    "date",
    "time",
    "status",
    "version",
    "quantity",
    "qty",
    "stock",
    "weight",
    "price",
    "cost",
    "amount",
    "value",
    "rate",
    "lead",
    "expiry",
    "expiration",
    "certification",
    "organization",
    "company",
    "minimum",
    "required",
)

_EXTENDED_HEADER_TERMS = (
    "id",
    "name",
    "code",
    "sku",
    "item",
    "model",
    "part",
    "product",
    "description",
    "date",
    "time",
    "status",
    "state",
    "version",
    "revision",
    "release",
    "quantity",
    "qty",
    "stock",
    "weight",
    "mass",
    "price",
    "cost",
    "amount",
    "value",
    "rate",
    "lead",
    "delivery",
    "expiry",
    "expiration",
    "certification",
    "organization",
    "company",
    "manufacturer",
    "supplier",
    "owner",
    "category",
    "region",
    "location",
    "unit",
    "minimum",
    "maximum",
    "required",
    "available",
)

# A token is any alphanumeric character. Underscore is deliberately excluded so
# that labels such as Item_ID are treated as two whole tokens.
_TOKEN_CHAR = r"[^\W_]"


def _term_pattern(terms):
    alternatives = "|".join(re.escape(term) for term in terms)
    return re.compile(
        rf"(?<!{_TOKEN_CHAR})(?:{alternatives})(?!{_TOKEN_CHAR})",
        re.IGNORECASE,
    )


_BASE_HEADER_RE = _term_pattern(_BASE_HEADER_TERMS)
_EXTENDED_HEADER_RE = _term_pattern(_EXTENDED_HEADER_TERMS)


def has_header_label(values, *, extended=False):
    """Return whether any value contains a whole header term.

    Underscore, whitespace, and punctuation separate tokens. Compound labels
    such as ``Unit Price``, ``Item_ID``, and ``Weight kg`` still match, while
    embedded substrings such as the ``id`` in ``guide`` do not.
    """
    pattern = _EXTENDED_HEADER_RE if extended else _BASE_HEADER_RE
    if isinstance(values, str):
        values = (values,)
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text and pattern.search(text):
            return True
    return False
