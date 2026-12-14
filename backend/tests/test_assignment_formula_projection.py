"""Formula evidence published in the bounded assignment view."""
import pytest

from core.assignment_plan import assignment_projection


@pytest.mark.parametrize("adapter", ["workbook.read", "dataset.read"])
def test_applied_formula_projection_bounds_dependencies_and_omits_raw_fields(adapter):
    dependency = {
        "sheet": "Rates",
        "cell": "B2",
        "role": "reference",
        "value": "0.6",
        "source": {"private": "private observation"},
    }
    proof = {
        "cell": "Rates!R4",
        "formula": "=SUM($B$2*M4)",
        "computation": "99.0",
        "cached_value": "99",
        "workbook_revision": "revision-1",
        "dependencies": [dependency] * 22,
        "steps": ["private evaluation trace"],
    }
    step = {"adapter": adapter, "status": "applied", "result": {"formula_proof": proof}}
    view = assignment_projection({"steps": [step]})["steps"][0]["formula_proof"]

    assert view["formula"] == proof["formula"]
    assert view["computation"] == "99.0"
    assert view["workbook_revision"] == "revision-1"
    assert len(view["dependencies"]) == 20
    assert view["dependencies"][0]["value"] == "0.6"
    assert view["dependencies"][0]["source"] == ""
    assert "steps" not in view

    step["status"] = "waiting"
    assert "formula_proof" not in assignment_projection({"steps": [step]})["steps"][0]

    step["status"] = "applied"
    proof["computation"] = "Infinity"
    assert "formula_proof" not in assignment_projection({"steps": [step]})["steps"][0]
