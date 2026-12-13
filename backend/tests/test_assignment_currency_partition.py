import asyncio
from decimal import Decimal
from pathlib import Path

import pytest

from tests.test_assignment_multi_source_total import (
    _catalog, _document_text, _plan, env, TENANT, USER, WORKSPACE)


TOTAL = {"aggregate": {"operation": "sum", "value_column": "Total"}}
CASES = [
    ([10.004, 10.004], "20.01", [Decimal("10.004"), Decimal("10.004")]),
    ([10.006, 10.006], "20.01", [Decimal("10.006"), Decimal("10.006")]),
    ([-1.006, 2.004], "1.00", [Decimal("-1.006"), Decimal("2.004")]),
]


def _run(env, tmp_path, monkeypatch, sheets):
    _db, sources = _catalog(tmp_path, monkeypatch, sheets)
    plan = _plan(sources, tmp_path, calculation=TOTAL,
                 deliverable_path=tmp_path / "office" / "totals.docx")
    record = env["executor"].create_assignment(
        "partition", plan["objective"], assignment=plan, employee_id=USER,
        workspace_id=WORKSPACE, tenant_id=TENANT)
    asyncio.run(env["executor"].execute(record["run_id"]))
    task = env["lifecycle"].get_task(record["run_id"])["assignment"]
    assert task["status"] == "completed"
    result = next(step for step in task["steps"]
                  if step["adapter"] == "dataset.aggregate")["result"]
    artifact = next(item for item in task["deliverables"]
                    if item["kind"] == "document")
    return result, _document_text(Path(artifact["artifact_path"]))


@pytest.mark.parametrize("values,final,sources", CASES,
                         ids=["subcent", "round-up", "credit"])
@pytest.mark.parametrize("split", [False, True], ids=["single", "split"])
def test_currency_partition(env, tmp_path, monkeypatch, values, final,
                            sources, split):
    sheets = ({"Data01": [values[0]], "Data02": [values[1]]}
              if split else {"Data01": values})
    result, text = _run(env, tmp_path, monkeypatch, sheets)

    assert result["value"] == final
    assert result["selected_count"] == 2
    assert result["unit"] == "USD"
    assert final in text
    if split:
        assert [Decimal(str(item["value"]))
                for item in result["per_source"]] == sources
    assert [Decimal(row["value"]) for row in result["rows"]] == sources


def test_currency_partition_uses_rows_beyond_500(env, tmp_path, monkeypatch):
    first_sheet = [1.000] * 501 + [0.004]
    result, text = _run(
        env, tmp_path, monkeypatch,
        {"Data01": first_sheet, "Data02": [0.004]})

    assert result["value"] == "501.01"
    assert result["selected_count"] == 503
    assert result["unit"] == "USD"
    assert "501.01" in text
    assert [Decimal(str(item["value"]))
            for item in result["per_source"]] == [
        Decimal("501.004"), Decimal("0.004")]
