"""Row-scope projection tests for applied dataset aggregates."""
import pytest

from core.assignment_plan import assignment_projection

_MISSING = object()


def _aggregate_step(
    *,
    status="applied",
    adapter="dataset.aggregate",
    filters=_MISSING,
    selected_count=3,
    result=None,
):
    step_result = dict(result or {})
    if selected_count is not _MISSING:
        step_result["selected_count"] = selected_count
    inputs = {}
    if filters is not _MISSING:
        inputs["filters"] = filters
    return {
        "step_id": "step-aggregate",
        "status": status,
        "adapter": adapter,
        "inputs": inputs,
        "result": step_result,
    }


def _projected_step(step):
    projection = assignment_projection({"steps": [step]})
    return projection["steps"][0]


def test_zero_selected_count_is_projected_without_private_material():
    secret = "private-EMEA"
    step = _aggregate_step(
        filters=[
            {"column": "region", "operator": "eq", "value": secret},
        ],
        selected_count=0,
        result={
            "summary": "no rows",
            "value": 987654,
            "records": [{"region": secret}],
        },
    )

    row_scope = _projected_step(step)["row_scope"]

    assert row_scope == {"column": "region", "selected_count": 0}
    assert set(row_scope) == {"column", "selected_count"}
    assert secret not in repr(row_scope)
    assert "records" not in row_scope
    assert "value" not in row_scope
    assert "filter" not in row_scope


@pytest.mark.parametrize(
    "filters",
    [
        [],
        [
            {"column": "region", "operator": "eq", "value": "EMEA"},
            {"column": "status", "operator": "eq", "value": "won"},
        ],
        [{"column": "region", "operator": "gt", "value": 1}],
        [{"column": "region", "operator": "EQ", "value": "EMEA"}],
        [{"column": "region", "operator": "", "value": "EMEA"}],
        [{"column": "region", "value": "EMEA"}],
        [{"column": "region", "operator": "eq"}],
        [{"column": "__sheet_row", "operator": "eq", "value": 1}],
        [{"column": "", "operator": "eq", "value": 1}],
        [{"column": 12, "operator": "eq", "value": 1}],
        "region=EMEA",
        {"column": "region", "operator": "eq", "value": "EMEA"},
    ],
)
def test_malformed_or_multiple_filters_do_not_produce_row_scope(filters):
    assert "row_scope" not in _projected_step(
        _aggregate_step(filters=filters))


@pytest.mark.parametrize(
    "selected_count",
    [_MISSING, None, -1, True, False, 1.5, "3"],
)
def test_invalid_selected_count_does_not_produce_row_scope(selected_count):
    assert "row_scope" not in _projected_step(
        _aggregate_step(
            filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
            selected_count=selected_count,
        ))


@pytest.mark.parametrize(
    "step",
    [
        _aggregate_step(
            status="running",
            filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
        ),
        _aggregate_step(
            adapter="dataset.other",
            filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
        ),
    ],
)
def test_row_scope_is_limited_to_applied_aggregate_steps(step):
    assert "row_scope" not in _projected_step(step)


@pytest.mark.parametrize(
    "filters",
    [
        [{"column": "region", "op": "eq", "value": "EMEA"}],
        [{"column": "region", "comparison": "eq", "value": "EMEA"}],
        [{"column": "region", "predicate": "eq", "value": "EMEA"}],
        [{"column": "region", "eq": "EMEA"}],
    ],
)
def test_operator_aliases_are_ignored(filters):
    assert "row_scope" not in _projected_step(
        _aggregate_step(filters=filters))


def test_result_side_filters_do_not_fallback():
    secret = "private-value"
    step = _aggregate_step(
        filters=_MISSING,
        selected_count=2,
        result={
            "filters": [
                {"column": "segment", "operator": "eq", "value": secret},
            ],
            "filter": {"column": "segment", "operator": "eq", "value": secret},
            "records": [{"segment": secret}, {"segment": secret}],
        },
    )

    assert "row_scope" not in _projected_step(step)


def test_result_side_filters_do_not_override_inputs():
    step = _aggregate_step(
        filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
        selected_count=2,
        result={
            "filters": [
                {"column": "segment", "operator": "eq", "value": "private"},
            ],
        },
    )

    row_scope = _projected_step(step)["row_scope"]

    assert row_scope == {"column": "region", "selected_count": 2}
    assert "segment" not in repr(row_scope)
