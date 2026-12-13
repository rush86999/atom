"""Price-proof projection tests for applied quote calculations."""
import pytest

from core.assignment_plan import assignment_projection

_MISSING = object()

_RESOURCE = "res-price-1"
_VERSION = "v7"
_SHEET = "Prices"
_PRICE_COLUMN = "Unit Price"


def _source_ref(**overrides):
    source_ref = {
        "resource_id": _RESOURCE,
        "version": _VERSION,
        "sheet": _SHEET,
        "row": 4,
        "sheet_row": 4,
        "price_column": _PRICE_COLUMN,
    }
    source_ref.update(overrides)
    return source_ref


def _line_evidence(*refs):
    return [
        {
            "item_id": f"item-{index}",
            "source_ref": ref,
            "evidence": [{"raw": "private-evidence"}],
        }
        for index, ref in enumerate(refs, start=1)
    ]


def _price_step(
    *,
    status="applied",
    adapter="quote.calculate",
    line_evidence=_MISSING,
    receipt=_MISSING,
    price_lookup=_MISSING,
    source_binding=_MISSING,
    result=None,
):
    step_result = dict(result or {})
    if receipt is not _MISSING:
        step_result["calculation_receipt"] = receipt
    elif line_evidence is not _MISSING:
        step_result["calculation_receipt"] = {"line_evidence": line_evidence}
    inputs = {}
    if price_lookup is not _MISSING:
        inputs["price_lookup"] = price_lookup
    if source_binding is not _MISSING:
        inputs["source_binding"] = source_binding
    return {
        "step_id": "step-price",
        "status": status,
        "adapter": adapter,
        "inputs": inputs,
        "result": step_result,
    }


def _valid_step(**overrides):
    defaults = {
        "line_evidence": _line_evidence(_source_ref()),
        "price_lookup": {
            "item_column": "Item",
            "price_column": _PRICE_COLUMN,
            "currency_column": "Currency",
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        },
        "source_binding": {
            "sheet": _SHEET,
            "source_version": _VERSION,
            "resource_id": _RESOURCE,
        },
    }
    defaults.update(overrides)
    return _price_step(**defaults)


def _confirmed_step(*, currency="EUR", refs=None, lookup=None, receipt=_MISSING):
    refs = list(refs or [
        _source_ref(confirmed_price_currency=currency)])
    if lookup is None:
        lookup = {
            "item_column": "Item",
            "price_column": _PRICE_COLUMN,
            "confirmed_price_currency": currency,
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        }
    if receipt is _MISSING:
        receipt = {
            "currency": currency,
            "line_evidence": _line_evidence(*refs),
        }
    return _price_step(
        receipt=receipt,
        price_lookup=lookup,
        source_binding={
            "sheet": _SHEET,
            "source_version": _VERSION,
            "resource_id": _RESOURCE,
        },
    )


def _projected_step(step):
    projection = assignment_projection({"steps": [step]})
    return projection["steps"][0]


def test_valid_price_proof_is_projected_without_private_material():
    step = _valid_step()
    step["result"]["calculation_receipt"]["line_evidence"][0][
        "evidence"] = [{"item": "private-item", "price": 987654}]
    step["inputs"]["filters"] = [
        {"column": "region", "operator": "eq", "value": "private-EMEA"},
    ]

    price_proof = _projected_step(step)["price_proof"]

    assert price_proof == {
        "sheet": _SHEET,
        "version": _VERSION,
        "column": _PRICE_COLUMN,
        "rows": [4],
    }
    assert set(price_proof) == {"sheet", "version", "column", "rows"}
    assert "private-item" not in repr(price_proof)
    assert "987654" not in repr(price_proof)
    assert "private-EMEA" not in repr(price_proof)
    assert "item-1" not in repr(price_proof)
    assert "evidence" not in price_proof


def test_rows_follow_line_evidence_order():
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(row=9, sheet_row=9),
            _source_ref(row=2, sheet_row=2),
            _source_ref(row=7, sheet_row=7),
        ),
    )

    assert _projected_step(step)["price_proof"]["rows"] == [9, 2, 7]


def test_confirmed_currency_price_proof_is_projected_only_in_confirmation_mode():
    price_proof = _projected_step(_confirmed_step())["price_proof"]

    assert price_proof == {
        "sheet": _SHEET,
        "version": _VERSION,
        "column": _PRICE_COLUMN,
        "rows": [4],
        "confirmed_price_currency": "EUR",
    }
    assert "currency_column" not in price_proof


@pytest.mark.parametrize(
    "step",
    [
        _confirmed_step(refs=[
            _source_ref(confirmed_price_currency="EUR"),
            _source_ref(row=5, sheet_row=5),
        ]),
        _confirmed_step(refs=[
            _source_ref(confirmed_price_currency="EUR"),
            _source_ref(
                row=5, sheet_row=5, confirmed_price_currency="USD"),
        ]),
        _confirmed_step(refs=[
            _source_ref(
                confirmed_price_currency="EUR",
                currency_column="Currency"),
        ]),
        _confirmed_step(receipt={
            "currency": "USD",
            "line_evidence": _line_evidence(
                _source_ref(confirmed_price_currency="EUR")),
        }),
        _confirmed_step(receipt={
            "line_evidence": _line_evidence(
                _source_ref(confirmed_price_currency="EUR")),
        }),
        _confirmed_step(lookup={
            "item_column": "Item",
            "price_column": _PRICE_COLUMN,
            "confirmed_price_currency": "eur",
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        }),
        _confirmed_step(lookup={
            "item_column": "Item",
            "price_column": _PRICE_COLUMN,
            "currency_column": "Currency",
            "confirmed_price_currency": "EUR",
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        }),
    ],
)
def test_mixed_or_conflicting_confirmation_proof_is_omitted(step):
    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "ref_override",
    [
        {"row": 4, "sheet_row": 5},
        {"row": True, "sheet_row": True},
        {"row": True},
        {"row": 4, "sheet_row": True},
        {"row": 4, "sheet_row": False},
        {"row": 4, "sheet_row": 4.0},
        {"row": 4, "sheet_row": "4"},
        {"row": 4, "sheet_row": 0},
        {"row": 4, "sheet_row": None},
    ],
)
def test_row_and_sheet_row_mismatch_or_bool_omits_whole_proof(ref_override):
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(),
            _source_ref(**ref_override),
        ))

    assert "price_proof" not in _projected_step(step)


def test_duplicate_rows_omit_whole_proof():
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(row=4, sheet_row=4),
            _source_ref(row=4, sheet_row=4),
        ))

    assert "price_proof" not in _projected_step(step)


def test_line_items_count_must_match_when_present():
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(row=4, sheet_row=4),
            _source_ref(row=5, sheet_row=5),
        ))
    step["inputs"]["line_items"] = [{"item_id": "item-1"},
                                   {"item_id": "item-2"}]

    assert _projected_step(step)["price_proof"]["rows"] == [4, 5]


@pytest.mark.parametrize(
    "line_items",
    [[], [{"item_id": "item-1"}], [{"item_id": "item-1"},
                                   {"item_id": "item-2"},
                                   {"item_id": "item-3"}],
     "not-a-list", None, {}],
)
def test_inconsistent_line_items_omit_whole_proof(line_items):
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(row=4, sheet_row=4),
            _source_ref(row=5, sheet_row=5),
        ))
    step["inputs"]["line_items"] = line_items

    assert "price_proof" not in _projected_step(step)


def test_empty_line_evidence_omits_the_whole_proof():
    step = _valid_step(line_evidence=[])

    assert "price_proof" not in _projected_step(step)


def test_five_hundred_entries_are_allowed_and_five_hundred_one_is_not():
    allowed = _valid_step(
        line_evidence=_line_evidence(
            *[_source_ref(row=index + 1, sheet_row=index + 1)
              for index in range(500)]))
    rejected = _valid_step(
        line_evidence=_line_evidence(
            *[_source_ref(row=index + 1, sheet_row=index + 1)
              for index in range(501)]))

    assert len(_projected_step(allowed)["price_proof"]["rows"]) == 500
    assert "price_proof" not in _projected_step(rejected)


@pytest.mark.parametrize(
    "ref_override",
    [
        {"resource_id": "res-other"},
        {"version": "v8"},
        {"sheet": "Other Prices"},
        {"price_column": "Cost"},
        {"row": 0},
        {"row": -1},
        {"row": True},
        {"row": False},
        {"row": 1.5},
        {"row": "4"},
        {"row": None},
    ],
)
def test_inconsistent_or_invalid_source_ref_omits_whole_proof(ref_override):
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(),
            _source_ref(**ref_override),
        ))

    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "bad_entry",
    [
        "not-a-line",
        {"item_id": "item-1"},
        {"item_id": "item-1", "source_ref": "not-a-ref"},
        {"item_id": "item-1", "source_ref": None},
    ],
)
def test_malformed_line_evidence_omits_whole_proof(bad_entry):
    step = _valid_step(line_evidence=[_dict_valid(), bad_entry])

    assert "price_proof" not in _projected_step(step)


def _dict_valid():
    return {
        "item_id": "item-0",
        "source_ref": _source_ref(),
        "evidence": [],
    }


@pytest.mark.parametrize(
    "receipt",
    [_MISSING, None, "receipt", {}, {"line_evidence": None},
     {"line_evidence": {"row": 1}}, {"line_evidence": "rows"}],
)
def test_missing_or_malformed_receipt_does_not_produce_price_proof(receipt):
    step = _price_step(
        receipt=receipt,
        price_lookup={
            "item_column": "Item",
            "price_column": _PRICE_COLUMN,
            "currency_column": "Currency",
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        },
        source_binding={
            "sheet": _SHEET,
            "source_version": _VERSION,
            "resource_id": _RESOURCE,
        },
    )

    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "price_lookup",
    [
        _MISSING,
        None,
        "lookup",
        {},
        {
            "item_column": "Item",
            "currency_column": "Currency",
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        },
        {
            "item_column": "Item",
            "price_column": _PRICE_COLUMN,
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        },
        {
            "item_column": "Item",
            "price_column": "",
            "currency_column": "Currency",
            "resource_id": _RESOURCE,
            "source_version": _VERSION,
        },
    ],
)
def test_missing_or_incomplete_price_lookup_omits_proof(price_lookup):
    step = _valid_step(price_lookup=price_lookup)

    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "source_binding",
    [
        _MISSING,
        None,
        "binding",
        {},
        {"source_version": _VERSION, "resource_id": _RESOURCE},
        {"sheet": "", "source_version": _VERSION, "resource_id": _RESOURCE},
        {"sheet": _SHEET, "resource_id": _RESOURCE},
        {"sheet": _SHEET, "source_version": _VERSION},
    ],
)
def test_missing_or_incomplete_source_binding_omits_proof(source_binding):
    step = _valid_step(source_binding=source_binding)

    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "lookup_override",
    [
        {"resource_id": "res-other"},
        {"source_version": "v8"},
    ],
)
def test_lookup_and_source_binding_must_agree(lookup_override):
    lookup = {
        "item_column": "Item",
        "price_column": _PRICE_COLUMN,
        "currency_column": "Currency",
        "resource_id": _RESOURCE,
        "source_version": _VERSION,
    }
    lookup.update(lookup_override)
    step = _valid_step(price_lookup=lookup)

    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "step",
    [
        _valid_step(status="running"),
        _valid_step(status="pending"),
        _valid_step(status="failed"),
        _valid_step(adapter="dataset.aggregate"),
        _valid_step(adapter="quote.manual"),
    ],
)
def test_price_proof_is_limited_to_applied_quote_calculate_steps(step):
    assert "price_proof" not in _projected_step(step)


def test_manual_quote_without_explicit_bindings_is_unchanged():
    step = _price_step(
        adapter="quote.calculate",
        line_evidence=_line_evidence(_source_ref()),
        result={"value": 42, "summary": "manual quote"},
    )

    projected = _projected_step(step)

    assert "price_proof" not in projected
    assert projected["result_value"] == 42
    assert projected["result_summary"] == "manual quote"


def test_labels_are_bounded_and_version_is_exact():
    long_sheet = "S" * 500
    long_column = "C" * 500
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(
                sheet=long_sheet,
                price_column=long_column,
                version="release-2026.12.11-exact")),
        price_lookup={
            "item_column": "Item",
            "price_column": long_column,
            "currency_column": "Currency",
            "resource_id": _RESOURCE,
            "source_version": "release-2026.12.11-exact",
        },
        source_binding={
            "sheet": long_sheet,
            "source_version": "release-2026.12.11-exact",
            "resource_id": _RESOURCE,
        },
    )

    price_proof = _projected_step(step)["price_proof"]

    assert price_proof["sheet"] == "S" * 200
    assert price_proof["column"] == "C" * 200
    assert price_proof["version"] == "release-2026.12.11-exact"


def _base_price_proof(rows):
    return {
        "sheet": _SHEET,
        "version": _VERSION,
        "column": _PRICE_COLUMN,
        "rows": rows,
    }


def test_dated_evidence_adds_evaluation_date_and_ordered_row_dates():
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(
                row=9,
                sheet_row=9,
                evaluated_date="2024-02-29",
                valid_from="2024-02-01",
                valid_to="2024-02-29",
            ),
            _source_ref(
                row=2,
                sheet_row=2,
                evaluated_date="2024-02-29",
                valid_from="2024-02-29",
            ),
            _source_ref(
                row=7,
                sheet_row=7,
                evaluated_date="2024-02-29",
                valid_to="2024-02-29",
            ),
        ),
    )

    assert _projected_step(step)["price_proof"] == {
        **_base_price_proof([9, 2, 7]),
        "evaluated_date": "2024-02-29",
        "row_dates": [
            {
                "row": 9,
                "valid_from": "2024-02-01",
                "valid_to": "2024-02-29",
            },
            {"row": 2, "valid_from": "2024-02-29"},
            {"row": 7, "valid_to": "2024-02-29"},
        ],
    }


def test_legacy_undated_evidence_keeps_the_existing_price_proof():
    price_proof = _projected_step(_valid_step())["price_proof"]

    assert price_proof == _base_price_proof([4])
    assert set(price_proof) == {"sheet", "version", "column", "rows"}
    assert "evaluated_date" not in price_proof
    assert "row_dates" not in price_proof


@pytest.mark.parametrize(
    "line_evidence",
    [
        _line_evidence(
            _source_ref(
                row=4,
                sheet_row=4,
                evaluated_date="2026-01-15",
                valid_from="2026-01-01",
            ),
            _source_ref(row=5, sheet_row=5),
        ),
        _line_evidence(
            _source_ref(
                row=4,
                sheet_row=4,
                valid_from="2026-01-01",
            ),
        ),
        _line_evidence(
            _source_ref(
                row=4,
                sheet_row=4,
                evaluated_date="2026-01-15",
            ),
        ),
        _line_evidence(
            _source_ref(
                row=4,
                sheet_row=4,
                evaluated_date="2026-01-15",
                valid_from="2026-01-01",
            ),
            _source_ref(
                row=5,
                sheet_row=5,
                evaluated_date="2026-01-16",
                valid_from="2026-01-01",
            ),
        ),
        _line_evidence(
            _source_ref(
                row=4,
                sheet_row=4,
                evaluated_date="2026-01-15",
                valid_from="2026-01-01",
            ),
            _source_ref(
                row=5,
                sheet_row=5,
                valid_to="2026-01-31",
            ),
        ),
    ],
)
def test_partial_or_inconsistent_date_evidence_omits_whole_proof(line_evidence):
    step = _valid_step(line_evidence=line_evidence)

    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "date_override",
    [
        {"evaluated_date": None},
        {"evaluated_date": ""},
        {"evaluated_date": "2026-1-01"},
        {"evaluated_date": "2026-01-1"},
        {"evaluated_date": "2026-13-01"},
        {"evaluated_date": "2026-02-29"},
        {"evaluated_date": "2026-02-30"},
        {"evaluated_date": "2026-00-01"},
        {"evaluated_date": "0000-01-01"},
        {"evaluated_date": "2026-01-01T00:00:00Z"},
        {"evaluated_date": "\uff12\uff10\uff12\uff16-01-01"},
        {"evaluated_date": 20260101},
        {"evaluated_date": True},
        {"valid_from": None},
        {"valid_from": "2026-1-01"},
        {"valid_from": "2026-02-30"},
        {"valid_from": "2026-01-01T00:00:00Z"},
        {"valid_to": None},
        {"valid_to": "2026-01-01T00:00:00Z"},
        {"valid_to": "not-a-date"},
    ],
)
def test_malformed_date_evidence_omits_whole_proof(date_override):
    second_ref = {
        "row": 5,
        "sheet_row": 5,
        "evaluated_date": "2026-01-15",
        "valid_from": "2026-01-01",
    }
    second_ref.update(date_override)
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(
                evaluated_date="2026-01-15",
                valid_from="2026-01-01",
            ),
            _source_ref(**second_ref),
        ),
    )

    assert "price_proof" not in _projected_step(step)


@pytest.mark.parametrize(
    "bounds",
    [
        {
            "evaluated_date": "2026-01-01",
            "valid_from": "2026-01-02",
        },
        {
            "evaluated_date": "2026-01-01",
            "valid_to": "2025-12-31",
        },
        {
            "evaluated_date": "2026-01-15",
            "valid_from": "2026-02-01",
            "valid_to": "2026-01-01",
        },
    ],
)
def test_evaluated_date_outside_inclusive_bounds_omits_whole_proof(bounds):
    evaluated_date = bounds["evaluated_date"]
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(
                evaluated_date=evaluated_date,
                valid_from=evaluated_date,
            ),
            _source_ref(row=5, sheet_row=5, **bounds),
        ),
    )

    assert "price_proof" not in _projected_step(step)


def test_dated_proof_does_not_leak_injected_or_private_fields():
    step = _valid_step(
        line_evidence=_line_evidence(
            _source_ref(
                row=9,
                sheet_row=9,
                evaluated_date="2026-05-05",
                valid_from="2026-05-01",
                valid_to="2026-05-09",
                secret="private-secret",
                raw_dates={"value": "private-raw"},
                date_note="private-note",
            ),
        ),
    )
    evidence = step["result"]["calculation_receipt"]["line_evidence"][0]
    evidence["evaluated_date"] = "2026-05-06"
    evidence["evidence"] = [{
        "valid_from": "2020-01-01",
        "raw": "private-evidence",
    }]
    step["inputs"]["filters"] = [
        {"column": "region", "operator": "eq", "value": "private-EMEA"},
    ]

    price_proof = _projected_step(step)["price_proof"]

    assert price_proof == {
        **_base_price_proof([9]),
        "evaluated_date": "2026-05-05",
        "row_dates": [{
            "row": 9,
            "valid_from": "2026-05-01",
            "valid_to": "2026-05-09",
        }],
    }
    assert set(price_proof) == {
        "sheet",
        "version",
        "column",
        "rows",
        "evaluated_date",
        "row_dates",
    }
    assert set(price_proof["row_dates"][0]) == {
        "row", "valid_from", "valid_to",
    }
    rendered = repr(price_proof)
    assert "private-secret" not in rendered
    assert "private-raw" not in rendered
    assert "private-note" not in rendered
    assert "private-evidence" not in rendered
    assert "private-EMEA" not in rendered
    assert "2020-01-01" not in rendered


def test_injected_date_fields_outside_source_ref_are_ignored():
    step = _valid_step()
    receipt = step["result"]["calculation_receipt"]
    receipt["evaluated_date"] = "2026-01-15"
    receipt["line_evidence"][0]["evaluated_date"] = "2026-01-15"
    receipt["line_evidence"][0]["valid_from"] = "2026-01-01"
    step["inputs"]["price_lookup"]["evaluated_date"] = "2026-01-15"

    price_proof = _projected_step(step)["price_proof"]

    assert price_proof == _base_price_proof([4])
    assert "evaluated_date" not in price_proof
    assert "row_dates" not in price_proof


def test_confirmed_currency_dated_proof_includes_date_evidence():
    step = _confirmed_step(refs=[
        _source_ref(
            confirmed_price_currency="EUR",
            evaluated_date="2026-06-15",
            valid_from="2026-06-01",
            valid_to="2026-06-30",
        ),
    ])

    assert _projected_step(step)["price_proof"] == {
        **_base_price_proof([4]),
        "confirmed_price_currency": "EUR",
        "evaluated_date": "2026-06-15",
        "row_dates": [{
            "row": 4,
            "valid_from": "2026-06-01",
            "valid_to": "2026-06-30",
        }],
    }
