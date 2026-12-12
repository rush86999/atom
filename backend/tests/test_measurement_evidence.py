import copy

import pytest
from core.assignment_executor import NeedsContext, _compose_reply_total_body
from tests.test_assignment_reply_total import _context, _reply_inputs


INPUTS = {
    "operation": "sum",
    "unit_column": "Unit",
    "value_column": "Reading",
    "measurement_unit": "kWh",
}

RESULT = {
    "measure": "Reading",
    "operation": "sum",
    "unit": "kWh",
    "value": "0.008",
    "rows": [{"row": 2}],
    "selected_count": 2,
    "values": [{"currency": "(unstated)", "rows": 2, "value": "0.008"}],
    "subtotals": {"(unstated)": {"value": "0.008", "rows": 2}},
}


def _body(result, inputs=None):
    ctx = _context("dataset.aggregate", result)
    ctx["assignment"]["steps"][0]["inputs"] = INPUTS if inputs is None else inputs
    return _compose_reply_total_body(_reply_inputs(), ctx)


def test_reply_total_uses_measured_kwh_value():
    body = _body(copy.deepcopy(RESULT))
    assert "0.008" in body
    assert "kWh" in body


def test_reply_total_accepts_optional_population_count():
    result = copy.deepcopy(RESULT)
    result["population_count"] = None
    body = _body(result)
    assert "0.008" in body
    assert "kWh" in body
    result["population_count"] = 2
    body = _body(result)
    assert "0.008" in body
    assert "kWh" in body


@pytest.mark.parametrize(
    "mutate",
    [
        lambda result: result["values"][0].update(value="0.009"),
        lambda result: result["subtotals"]["(unstated)"].update(value="0.009"),
        lambda result: result["values"][0].update(rows=3),
        lambda result: result["subtotals"]["(unstated)"].update(rows=3),
        lambda result: result.update(population_count=3),
        lambda result: result.update(population_count=True),
        lambda result: result["subtotals"].update(
            {"other": {"value": "0.008", "rows": 2}}
        ),
        lambda result: result.update(unit="USD"),
    ],
)
def test_reply_total_rejects_mismatched_evidence(mutate):
    result = copy.deepcopy(RESULT)
    mutate(result)
    with pytest.raises(NeedsContext) as excinfo:
        _body(result)
    assert excinfo.value.gap["concept"] == "reply_total"


def test_reply_total_rejects_non_ascii_decimal():
    result = copy.deepcopy(RESULT)
    result["value"] = "٠.٠٠٨"
    result["values"][0]["value"] = "٠.٠٠٨"
    result["subtotals"]["(unstated)"]["value"] = "٠.٠٠٨"
    with pytest.raises(NeedsContext):
        _body(result)
