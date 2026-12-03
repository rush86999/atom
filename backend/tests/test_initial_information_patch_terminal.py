"""Cancellation refuses new patches while original applied receipt remains readable."""
import copy
import pytest
from core.employee_patch import apply_plan_patch, PlanPatchError
from tests.test_assignment_executor import env, _patch_ready_assignment
from tests.test_employee_patch_invariants import _patch


def test_applied_patch_receipt_remains_inspectable_after_cancel(env):
    run_id = _patch_ready_assignment(env)
    patch = _patch(env, run_id, patch_id="before-cancel-original")
    assert apply_plan_patch(env["lifecycle"], run_id, patch)["status"] == "applied"
    env["executor"].cancel(run_id, reason="owner withdrew later", cancelled_by="owner")
    before = copy.deepcopy(env["lifecycle"].get_assignment(run_id))
    operations = copy.deepcopy(env["lifecycle"].get_task(run_id)["operations"])
    replay = apply_plan_patch(env["lifecycle"], run_id, patch)
    assert replay["status"] == "already_applied"
    assert env["lifecycle"].get_assignment(run_id) == before
    assert env["lifecycle"].get_task(run_id)["operations"] == operations
    changed = {**patch, "invalidate_steps": []}  # Different work, not narrative text.
    with pytest.raises(PlanPatchError, match="conflict|different"):
        apply_plan_patch(env["lifecycle"], run_id, changed)
    assert env["lifecycle"].get_assignment(run_id)["status"] == "cancelled"
