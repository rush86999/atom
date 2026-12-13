import copy
import unittest

from core.assignment_plan import assignment_projection
from core.employee_patch import PlanPatchError, _retire_resolved_source_revision


def _binding(version="v1", columns=None):
    return {
        "resource_id": "resource-1",
        "sheet": "Sheet1",
        "workspace_id": "workspace-1",
        "tenant_id": "tenant-1",
        "source_version": version,
        "columns": list(columns or ["old"]),
    }


def _scenario():
    old = {
        "step_id": "old",
        "status": "applied",
        "effect": "read_only",
        "adapter": "workbook.read",
        "inputs": {"resource_binding": _binding()},
    }
    replacement = {
        "step_id": "new",
        "status": "applied",
        "effect": "read_only",
        "adapter": "workbook.read",
        "inputs": {
            "resource_binding": _binding(
                version="v2", columns=["new", "extra"]),
        },
    }
    descendant = {
        "step_id": "downstream",
        "status": "applied",
        "effect": "local",
        "adapter": "local.write",
        "depends_on": ["old"],
        "inputs": {"deliverable_id": "deliverable-1"},
    }
    unrelated = {
        "step_id": "unrelated",
        "status": "applied",
        "effect": "local",
        "adapter": "local.write",
        "inputs": {"deliverable_id": "deliverable-2"},
    }
    plan = {
        "steps": [old, replacement, descendant, unrelated],
        "sources": [{"binding": _binding()}],
        "deliverables": [
            {"deliverable_id": "deliverable-1", "status": "applied"},
            {"deliverable_id": "deliverable-2", "status": "applied"},
        ],
    }
    assignment = {"status": "completed"}
    info = {
        "previous_step_id": "old",
        "replacement_step_id": "new",
        "resolved": {
            "resource_id": "resource-1",
            "sheet": "Sheet1",
            "workspace_id": "workspace-1",
            "tenant_id": "tenant-1",
            "source_version": "v2",
        },
    }
    return assignment, plan, info


class RetireResolvedSourceRevisionTests(unittest.TestCase):
    def test_refuses_mismatched_scope(self):
        assignment, plan, info = _scenario()
        plan["steps"][1]["inputs"]["resource_binding"]["workspace_id"] = (
            "workspace-2")

        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

        self.assertEqual(plan["steps"][0]["status"], "applied")

    def test_refuses_replacement_version_that_does_not_match_resolved(self):
        assignment, plan, info = _scenario()
        plan["steps"][1]["inputs"]["resource_binding"]["source_version"] = "v3"

        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

        self.assertEqual(plan["steps"][0]["status"], "applied")

    def test_refuses_equal_old_and_new_versions(self):
        assignment, plan, info = _scenario()
        plan["steps"][1]["inputs"]["resource_binding"]["source_version"] = "v1"
        info["resolved"]["source_version"] = "v1"

        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

        self.assertEqual(plan["steps"][0]["status"], "applied")

    def test_refuses_retained_source_with_mismatched_version_or_scope(self):
        assignment, plan, info = _scenario()
        plan["sources"][0]["binding"]["workspace_id"] = "workspace-2"

        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

        self.assertEqual(plan["steps"][0]["status"], "applied")

    def test_refuses_external_descendant(self):
        assignment, plan, info = _scenario()
        plan["steps"][2]["effect"] = "external"

        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

        self.assertEqual(plan["steps"][0]["status"], "applied")

    def test_retires_source_and_preserves_unrelated_deliverable(self):
        assignment, plan, info = _scenario()

        _retire_resolved_source_revision(assignment, plan, info)

        old = plan["steps"][0]
        self.assertEqual(old["status"], "superseded")
        self.assertFalse(old["required"])
        self.assertEqual(old["historical_source_replaced_by"], "new")
        source = plan["sources"][0]["binding"]
        self.assertEqual(source["source_version"], "v2")
        self.assertEqual(source["columns"], ["new", "extra"])
        deliverables = {
            item["deliverable_id"]: item
            for item in plan["deliverables"]
        }
        self.assertEqual(deliverables["deliverable-1"]["status"], "outdated")
        self.assertEqual(deliverables["deliverable-2"]["status"], "applied")


def _projection_step(step_id, status="applied", depends_on=None, **extra):
    step = {
        "step_id": step_id,
        "status": status,
        "required": True,
        "depends_on": list(depends_on or []),
        "effect": "local",
        "adapter": "local.write",
    }
    step.update(extra)
    return step


def _projection_assignment(steps):
    return {
        "assignment_id": "assignment-1",
        "status": "completed",
        "steps": steps,
        "sources": [],
        "deliverables": [],
        "business_requirements": [],
    }


def _projected_steps(assignment):
    return {
        step["step_id"]: step
        for step in assignment_projection(assignment)["steps"]
    }


class AssignmentProjectionHistoricalSourceTests(unittest.TestCase):
    def test_marks_applied_descendants_across_multiple_hops(self):
        old = _projection_step(
            "old",
            status="superseded",
            required=False,
            historical_source_replaced_by="new",
        )
        new = _projection_step("new")
        first_hop = _projection_step(
            "first-hop",
            depends_on=["old"],
            result={"summary": "first", "value": 2, "unit": "kg"},
            prior_results=[{"value": 1}],
        )
        second_hop = _projection_step(
            "second-hop",
            depends_on=["first-hop"],
            result={"summary": "second", "value": 3, "unit": "kg"},
        )
        assignment = _projection_assignment(
            [old, new, first_hop, second_hop])

        steps = _projected_steps(assignment)

        for step_id in ("first-hop", "second-hop"):
            step = steps[step_id]
            self.assertTrue(step["required"])
            self.assertTrue(step["historical_result"])
            self.assertNotIn("historical_source_replaced_by", step)
        self.assertFalse(steps["old"]["required"])
        self.assertNotIn("historical_result", steps["old"])
        self.assertNotIn("historical_source_replaced_by", steps["old"])
        self.assertTrue(steps["new"]["required"])
        self.assertNotIn("historical_result", steps["new"])
        self.assertEqual(steps["first-hop"]["result_summary"], "first")
        self.assertEqual(steps["first-hop"]["result_value"], 2)
        self.assertEqual(steps["first-hop"]["result_unit"], "kg")
        self.assertEqual(steps["first-hop"]["prior_result_count"], 1)
        self.assertEqual(steps["second-hop"]["result_summary"], "second")
        self.assertEqual(steps["second-hop"]["result_value"], 3)

    def test_does_not_mark_unrelated_step(self):
        old = _projection_step(
            "old",
            status="superseded",
            required=False,
            historical_source_replaced_by="new",
        )
        new = _projection_step("new")
        descendant = _projection_step(
            "descendant",
            depends_on=["old"],
            result={"summary": "kept", "value": 6},
        )
        unrelated = _projection_step(
            "unrelated",
            result={"summary": "other", "value": 7},
        )
        assignment = _projection_assignment(
            [old, new, descendant, unrelated])

        steps = _projected_steps(assignment)

        self.assertTrue(steps["unrelated"]["required"])
        self.assertNotIn("historical_result", steps["unrelated"])
        self.assertNotIn(
            "historical_source_replaced_by", steps["unrelated"])
        self.assertEqual(steps["unrelated"]["result_value"], 7)
        self.assertTrue(steps["descendant"]["historical_result"])
        self.assertTrue(steps["descendant"]["required"])
        self.assertNotIn(
            "historical_source_replaced_by", steps["descendant"])

    def test_does_not_mark_current_independent_branch(self):
        old = _projection_step(
            "old",
            status="superseded",
            required=False,
            historical_source_replaced_by="new",
        )
        new = _projection_step("new")
        current = _projection_step(
            "current",
            depends_on=["new"],
            result={"summary": "current", "value": 4},
        )
        assignment = _projection_assignment([old, new, current])

        steps = _projected_steps(assignment)

        self.assertTrue(steps["current"]["required"])
        self.assertNotIn("historical_result", steps["current"])
        self.assertNotIn(
            "historical_source_replaced_by", steps["current"])
        self.assertEqual(steps["current"]["result_value"], 4)
        self.assertTrue(steps["new"]["required"])
        self.assertNotIn("historical_result", steps["new"])

    def test_legacy_superseded_without_replacement_marker_is_unchanged(self):
        legacy = _projection_step(
            "legacy",
            status="superseded",
            required=False,
            result={"summary": "legacy", "value": 9},
        )
        descendant = _projection_step(
            "legacy-descendant",
            depends_on=["legacy"],
            result={"summary": "kept", "value": 10},
        )
        assignment = _projection_assignment([legacy, descendant])

        steps = _projected_steps(assignment)

        self.assertFalse(steps["legacy"]["required"])
        self.assertTrue(steps["legacy-descendant"]["required"])
        self.assertNotIn("historical_result", steps["legacy-descendant"])
        self.assertNotIn(
            "historical_source_replaced_by", steps["legacy-descendant"])
        self.assertEqual(steps["legacy-descendant"]["result_value"], 10)

    def test_projection_does_not_mutate_source_assignment(self):
        old = _projection_step(
            "old",
            status="superseded",
            required=False,
            historical_source_replaced_by="new",
        )
        new = _projection_step("new")
        descendant = _projection_step(
            "descendant",
            depends_on=["old"],
            result={"summary": "kept", "value": 5, "unit": "kg"},
            prior_results=[{"value": 4}],
        )
        assignment = _projection_assignment([old, new, descendant])
        before = copy.deepcopy(assignment)

        assignment_projection(assignment)

        self.assertEqual(assignment, before)


if __name__ == "__main__":
    unittest.main()


def _parquet_binding(version="v1", resource_id="resource-1", **overrides):
    binding = _binding(version=version)
    binding.update({
        "resource_id": resource_id,
        "representation": "parquet_frame",
        "source": "google_drive",
        "external_id": "external-1",
    })
    binding.update(overrides)
    return binding


def _parquet_scenario(new_id="resource-2"):
    assignment, plan, info = _scenario()
    old_binding = _parquet_binding("v1", "resource-1")
    replacement_binding = _parquet_binding(
        "v2", new_id, columns=["new", "extra"])
    plan["steps"][0]["inputs"]["resource_binding"] = copy.deepcopy(old_binding)
    plan["steps"][1]["inputs"]["resource_binding"] = copy.deepcopy(
        replacement_binding)
    plan["sources"] = [{"binding": copy.deepcopy(old_binding)}]
    info["resolved"] = copy.deepcopy(replacement_binding)
    return assignment, plan, info


class SourceRevisionRetirementTests(unittest.TestCase):
    def test_unchanged_nonparquet_id_still_retires(self):
        _retire_resolved_source_revision(*_scenario())

    def test_changed_parquet_id_is_retired(self):
        _retire_resolved_source_revision(*_parquet_scenario())

    def test_changed_nonparquet_id_is_rejected(self):
        assignment, plan, info = _scenario()
        plan["steps"][1]["inputs"]["resource_binding"]["resource_id"] = (
            "resource-2")
        info["resolved"]["resource_id"] = "resource-2"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_requires_resolved_new_id(self):
        assignment, plan, info = _parquet_scenario()
        info["resolved"]["resource_id"] = "resource-1"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_requires_replacement_scope(self):
        assignment, plan, info = _parquet_scenario()
        info["resolved"]["tenant_id"] = "tenant-2"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_requires_replacement_version(self):
        assignment, plan, info = _parquet_scenario()
        info["resolved"]["source_version"] = "v1"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_equal_parquet_id_rejects_changed_identity(self):
        assignment, plan, info = _parquet_scenario(new_id="resource-1")
        plan["steps"][1]["inputs"]["resource_binding"]["source"] = "other"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_rejects_contradictory_resolved_external_id(self):
        assignment, plan, info = _parquet_scenario()
        info["resolved"]["external_id"] = "external-2"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_requires_nonblank_source(self):
        assignment, plan, info = _parquet_scenario()
        plan["steps"][0]["inputs"]["resource_binding"].pop("source")
        plan["steps"][1]["inputs"]["resource_binding"].pop("source")
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_requires_exact_sheet(self):
        assignment, plan, info = _parquet_scenario()
        plan["steps"][1]["inputs"]["resource_binding"]["sheet"] = "sheet1"
        info["resolved"]["sheet"] = "sheet1"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_requires_new_version(self):
        assignment, plan, info = _parquet_scenario()
        plan["steps"][1]["inputs"]["resource_binding"]["source_version"] = "v1"
        info["resolved"]["source_version"] = "v1"
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)

    def test_changed_parquet_id_keeps_retained_original(self):
        assignment, plan, info = _parquet_scenario()
        plan["sources"] = [{"binding": copy.deepcopy(
            plan["steps"][1]["inputs"]["resource_binding"])}]
        with self.assertRaises(PlanPatchError):
            _retire_resolved_source_revision(assignment, plan, info)
