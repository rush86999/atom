import unittest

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


if __name__ == "__main__":
    unittest.main()
