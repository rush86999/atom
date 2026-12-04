import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def verify(world: Path) -> None:
    identity = json.loads((world / "browser-identities.private.json").read_text())
    with closing(sqlite3.connect((world / "world.db").as_uri() + "?mode=ro", uri=True)) as db:
        executions = db.execute(
            "SELECT execution_id, status, context FROM workflow_executions"
        ).fetchall()
        assignments = db.execute("SELECT id, goal_id, parameters FROM goal_runs").fetchall()
        receipts = db.execute(
            "SELECT success, metadata_json FROM saas_audit_logs WHERE action = ?",
            ("assignment_launch",),
        ).fetchall()

    if len(executions) != 1 or len(assignments) != 1 or len(receipts) != 1:
        raise RuntimeError("Expected one execution, one assignment and one launch receipt")
    execution, status, context_json = executions[0]
    assignment, goal, parameters_json = assignments[0]
    success, receipt_json = receipts[0]
    context = json.loads(context_json)
    origin = json.loads(parameters_json)["original_assignment_launch"]
    receipt = json.loads(receipt_json)
    if (identity != {"execution": execution, "assignment": assignment}
            or status != "ATTACHED"
            or context["_atom_stock_invoice_launch"]["execution_id"] != execution
            or context["_atom_stock_invoice_assignment"] != assignment
            or origin["goal_id"] != goal
            or success != 1
            or receipt["target_id"] != assignment
            or receipt["operation_id"] != origin["operation_id"]
            or receipt["request_digest"] != origin["request_digest"]):
        raise RuntimeError("Browser identity, persisted launch and receipt do not agree")

    result_file = world / "browser-result.json"
    result = json.loads(result_file.read_text())
    result["durableOriginalLaunchVerified"] = True
    result_file.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True))
