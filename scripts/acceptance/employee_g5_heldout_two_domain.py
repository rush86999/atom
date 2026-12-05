#!/usr/bin/env python3
"""Held-out two-domain employee batch on the normal product routes.

New PO/invoice/receiving identifiers, quantities and prices, independent
arithmetic computed here, and a content/order variant of the accepted
episode. The model selects the durable receiving wait and the independent
quote; the application is restarted between phases; the authorized receiving
answer resumes the same job; the model selects the dependent reconciliation;
the requested review document must contain both independently computed totals.

Usage:
  python scripts/acceptance/employee_g5_heldout_two_domain.py \
    --phase start --state /private/tmp/g5-heldout/state.json ...
  # restart the application on the same world/source
  python ... --phase finish --state ... --db ...

Benchmark evidence is opt-in (``--benchmark-evidence`` or
``ATOM_EMPLOYEE_BENCHMARK_EVIDENCE=1``) and requires an explicit
``--agent-id`` naming the existing AgentRegistry row the campaign is
attributed to. The agent id is sent through the normal validated
``/api/assignments/from-objective`` route and retained in the server plan;
there is no auto-selection from the user, the sole registry row or a
model/name. Benchmark intent without it fails before login or any provider
work.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

API = "http://127.0.0.1:8085"
PASSWORD = "G5Browser-2026!"
FIXTURES = Path("/private/tmp/atom-g5-heldout")
PRICE_WORKBOOK = "price-book-heldout.xlsx"
# Raw upload source version from the recorded November 2 Prices sheet.
PRICE_WORKBOOK_SHA1 = "8914d294ce8ca3811f4a55f1c374c273b50c481b"
PRICE_DATASET = "upload_price_book_heldout__prices"
START_FIXTURES = (
    (PRICE_WORKBOOK, "workbook"),
    ("purchase-order-heldout.json", "document"),
    ("invoice-heldout.json", "document"),
)
RECEIVING_FIXTURE = "receiving-records-heldout.json"
BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
OBJECTIVE = (
    "Reconcile the supplier invoice INV-4491 for PO-7302 against the "
    "purchase order and the receiving record the warehouse still owes. While "
    "that record is pending, prepare the quote from the authorized price "
    "list, and deliver a review document when the reconciliation is settled.")
TEACHING = {"currency": "USD", "freight": "7.50", "tax_basis": "none"}
EXPECTED_QUOTE = "96.30"
EXPECTED_RECONCILE = "140.25"


def token() -> str:
    response = requests.post(
        API + "/api/auth/login",
        json={"username": "admin@example.com", "password": PASSWORD},
        timeout=30)
    response.raise_for_status()
    return response.json()["access_token"]


def detail(headers, run_id):
    response = requests.get(
        API + f"/api/assignments/{run_id}", headers=headers, timeout=30)
    response.raise_for_status()
    return response.json()


def record(body):
    container = body.get("assignment")
    if not isinstance(container, dict):
        return {}
    nested = container.get("assignment")
    return nested if isinstance(nested, dict) else container


def step(assignment, adapter):
    return next((
        item for item in assignment.get("steps") or []
        if item.get("adapter") == adapter), {})


def durable(db: str, run_id: str) -> Dict[str, Any]:
    import sqlite3

    connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = connection.execute(
            "select parameters from goal_runs where id = ?",
            (run_id,)).fetchone()
    finally:
        connection.close()
    if not row:
        return {}
    lifecycle = json.loads(row[0] or "{}").get("task_lifecycle") or {}
    return lifecycle.get("assignment") or {}


def _has_original_workbook(assignment: Dict[str, Any]) -> bool:
    """The assigned Prices dataset must have exactly one retained revision."""
    matches = []
    for source in assignment.get("sources") or []:
        if not isinstance(source, dict) or source.get("kind") != "workbook":
            continue
        binding = source.get("binding")
        if isinstance(binding, dict) and binding.get("dataset_name") == PRICE_DATASET:
            matches.append(binding)
    return (len(matches) == 1 and matches[0].get("sheet") == "Prices"
            and matches[0].get("source_version") == PRICE_WORKBOOK_SHA1)


def _benchmark_enabled(explicit: Optional[bool]) -> bool:
    """Read benchmark intent even when the optional evidence producer fails."""
    if explicit is not None:
        return explicit
    return os.getenv("ATOM_EMPLOYEE_BENCHMARK_EVIDENCE", "").strip().casefold() in {
        "1", "true", "yes", "on", "enabled",
    }


def _benchmark_execution_id(run_id: str) -> str:
    return f"employee-campaign-{run_id}"


def _durable_result_currency(result: Dict[str, Any]) -> Any:
    """Calculators persist their currency as the result unit."""
    stated = result.get("currency")
    unit = result.get("unit")
    if stated and unit and stated != unit:
        return None
    return unit or stated


def _benchmark_observation(
    assignment: Dict[str, Any],
    *,
    restart: Any,
    deliverable: Dict[str, Any],
    artifact_text: str,
    external_effects: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Observed campaign outputs only; never a score, time or route claim."""
    steps = {
        str(step.get("step_id")): step
        for step in assignment.get("steps") or []
        if isinstance(step, dict)
    }
    quote = next((
        step for step in steps.values()
        if step.get("adapter") == "quote.calculate"), {})
    reconcile = next((
        step for step in steps.values()
        if step.get("adapter") == "invoice.reconcile"), {})
    quote_result = quote.get("result") if isinstance(
        quote.get("result"), dict) else {}
    reconcile_result = reconcile.get("result") if isinstance(
        reconcile.get("result"), dict) else {}
    common = {
        "assignment_status": assignment.get("status"),
        "deliverables": {
            "document": {
                "status": deliverable.get("status"),
                "text": artifact_text,
            },
        },
        "external_effects": len(external_effects),
    }
    return {
        "campaign": "employee-heldout-two-domain",
        "cases": {
            "heldout-quote": {
                **common,
                "steps": {"calculate": {
                    "value": quote_result.get("value"),
                    "currency": _durable_result_currency(quote_result),
                }},
            },
            "heldout-reconcile": {
                **common,
                "steps": {"reconcile": {
                    "value": reconcile_result.get("value"),
                    "currency": _durable_result_currency(reconcile_result),
                }},
            },
        },
        "run": {"restart": restart if isinstance(restart, dict) else {}},
    }


def _record_benchmark_evidence(
    *,
    db: str,
    run_id: str,
    state: Dict[str, Any],
    assignment: Dict[str, Any],
    completed_at: Any,
    observation: Dict[str, Any],
    agent_id: str = "",
) -> Optional[Dict[str, Any]]:
    """Bind this campaign's real transport evidence to its completed execution.

    The journal is assembled from the durable accepted provider calls the
    transport recorded on this run, sealed with the assignment's completion
    time, and handed to the production producer. The runner never supplies a
    score, timestamp or served pair of its own.

    Attribution is a server-plan fact. A refused start/completion (or a flag
    that disagrees with the durable plan) stops here: no foreign row is
    completed and no evidence is sealed from it.
    """
    if state.get("benchmark_refused"):
        state["benchmark_evidence"] = state["benchmark_refused"]
        return state["benchmark_refused"]
    if not _has_original_workbook(assignment):
        refusal = {"status": "refused", "reason": "benchmark_original_workbook_required"}
        state["benchmark_refused"] = refusal
        state["benchmark_evidence"] = refusal
        return refusal
    try:
        from core.employee_campaign_intake import (
            CampaignAttributionError,
            accepted_transport_calls,
            campaign_id as intake_campaign_id,
            complete_campaign_execution,
            record_campaign_evidence,
            route_decisions,
            unique_served_identity,
        )
    except Exception as exc:  # noqa: BLE001 — keep the campaign runnable
        print(json.dumps({
            "benchmark_evidence": {
                "status": "unavailable", "detail": f"{type(exc).__name__}: {exc}"}}))
        return None
    durable_agent = str(
        ((assignment.get("provenance") or {}).get("agent_id") or "")
        if isinstance(assignment.get("provenance"), dict) else "").strip()
    if agent_id and durable_agent and agent_id != durable_agent:
        refusal = {
            "status": "refused",
            "reason": "campaign_agent_flag_mismatch",
            "detail": (
                f"--agent-id {agent_id!r} does not match the durable plan "
                f"agent {durable_agent!r}"),
        }
        state["benchmark_refused"] = refusal
        state["benchmark_evidence"] = refusal
        return refusal
    execution_id = str(
        state.get("benchmark_execution_id")
        or _benchmark_execution_id(run_id))
    decisions = route_decisions(db, run_id)
    calls = accepted_transport_calls(decisions)
    served = unique_served_identity(calls)
    if completed_at:
        try:
            complete_campaign_execution(
                db_path=db,
                execution_id=execution_id,
                assignment=assignment,
                completed_at=completed_at,
                served_identity=served,
                run_id=run_id,
                campaign=intake_campaign_id(),
            )
        except CampaignAttributionError as exc:
            refusal = {
                "status": "refused",
                "reason": exc.reason,
                "detail": exc.detail,
            }
            state["benchmark_refused"] = refusal
            state["benchmark_evidence"] = refusal
            print(json.dumps({"benchmark_evidence": refusal}))
            return refusal
    result = record_campaign_evidence(
        db_path=db,
        execution_id=execution_id,
        campaign=intake_campaign_id(),
        observation=observation,
        completed_at=completed_at,
        decisions=decisions,
        assignment=assignment,
    )
    state["benchmark_evidence"] = result
    return result


def _local_served_routes(db_path: str, run_id: str) -> tuple[list[str], bool]:
    """Read route evidence from the durable decision log for this run."""
    try:
        from core.employee_campaign_intake import (
            accepted_calls_missing_identity,
            accepted_transport_calls,
            route_decisions,
        )
    except ImportError:
        return [], False

    decisions = route_decisions(db_path, run_id)
    calls = accepted_transport_calls(decisions)
    providers = set()
    for decision in decisions:
        if decision.get("kind") != "employee_route":
            continue
        route = decision.get("served_route")
        if isinstance(route, dict) and route.get("provider"):
            providers.add(str(route["provider"]))
    providers = sorted(providers)
    complete = bool(calls) and not accepted_calls_missing_identity(decisions)
    for call in calls:
        served = call["served_route"] or {}
        identity = call["response_identity"]
        if any(served.get(field) != identity[field] for field in ("provider", "model")):
            complete = False
    return providers, complete and all(
        provider == "ollama" or provider.startswith("local")
        for provider in providers
    )


def artifact_text(deliverable: Dict[str, Any]) -> str:
    import docx

    path = Path(str(deliverable.get("artifact_path") or ""))
    if not path.is_file():
        return ""
    document = docx.Document(str(path))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    return text


def wait_for(headers, run_id, states, timeout=420):
    deadline = time.time() + timeout
    body = {}
    while time.time() < deadline:
        body = detail(headers, run_id)
        status = str(record(body).get("status") or "")
        if status in states:
            return body
        time.sleep(2)
    return body


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=("start", "finish"), required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--fixtures", type=Path, default=FIXTURES,
        help="Directory containing the original campaign input files.",
    )
    parser.add_argument(
        "--benchmark-evidence", action="store_true", default=None,
        help=(
            "Record accepted provider evidence for the frozen employee "
            "benchmark (also enabled by ATOM_EMPLOYEE_BENCHMARK_EVIDENCE=1). "
            "No benchmark work happens when this is not enabled."))
    parser.add_argument("--benchmark-id", default="")
    parser.add_argument(
        "--agent-id", default="",
        help=(
            "The registered AgentRegistry id this campaign is attributed to. "
            "Required for benchmark evidence; it is sent through the normal "
            "validated assignment route and retained in the server plan. "
            "Never auto-selected."))
    args = parser.parse_args()
    if args.benchmark_id:
        os.environ["ATOM_EMPLOYEE_BENCHMARK_ID"] = args.benchmark_id
    benchmark = _benchmark_enabled(args.benchmark_evidence)
    agent_id = str(args.agent_id or "").strip()
    if benchmark and not agent_id:
        # Fail before login, model dispatch or any provider work: benchmark
        # intent without an explicit agent is a refusal, not a guess.
        print(json.dumps({
            "error": "benchmark_agent_id_required",
            "message": (
                "benchmark campaign evidence requires an explicit "
                "--agent-id naming an existing AgentRegistry row; no agent is "
                "auto-selected from the user, the sole registry row or a "
                "model/name"),
        }))
        return 2
    required_fixtures = (
        [name for name, _ in START_FIXTURES]
        if args.phase == "start" else [RECEIVING_FIXTURE]
    )
    missing = [name for name in required_fixtures
               if not (args.fixtures / name).is_file()]
    if missing:
        print(json.dumps({
            "error": "campaign_fixtures_missing",
            "phase": args.phase,
            "missing_files": missing,
        }))
        return 2

    state_path = Path(args.state)
    state = None
    workbook_bytes = None
    if args.phase == "finish":
        state = json.loads(state_path.read_text())
    if benchmark:
        if args.phase == "start":
            workbook_bytes = (args.fixtures / PRICE_WORKBOOK).read_bytes()
            original = hashlib.sha1(workbook_bytes).hexdigest() == PRICE_WORKBOOK_SHA1
        else:
            original = _has_original_workbook(durable(args.db, state["run_id"]))
        if not original:
            print(json.dumps({
                "error": "benchmark_original_workbook_required",
                "phase": args.phase,
            }))
            return 2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    headers = {"Authorization": f"Bearer {token()}"}

    if args.phase == "start":
        uploads = {}
        for name, _ in START_FIXTURES:
            content = workbook_bytes if name == PRICE_WORKBOOK else None
            handle = io.BytesIO(content) if content is not None else (args.fixtures / name).open("rb")
            with handle:
                response = requests.post(
                    API + "/api/documents/upload", headers=headers,
                    files={"file": (name, handle, "application/octet-stream")},
                    timeout=120)
            response.raise_for_status()
            uploads[name] = response.json()
        sources = requests.get(
            API + "/api/assignments/sources", headers=headers,
            params={"query": "price-book-heldout"}, timeout=60).json()
        price = next(
            item for item in sources
            if item.get("dataset_name") == PRICE_DATASET
            and (not benchmark or item.get("source_version") == PRICE_WORKBOOK_SHA1))
        payload = {
            "objective": OBJECTIVE,
            "sources": [{
                "kind": "workbook",
                "dataset_name": price["dataset_name"],
                "sheet": price["sheet"],
                "source_version": price["source_version"],
            }, {
                "kind": "document",
                "document_id": uploads["purchase-order-heldout.json"]["id"],
            }, {
                "kind": "document",
                "document_id": uploads["invoice-heldout.json"]["id"],
            }],
            "authorized_actions": ["retrieve", "calculate"],
            "teaching_terms": TEACHING,
            "requested_output": "document",
            "budget": {"max_steps": 30},
            "use_model": True,
        }
        if agent_id:
            # The normal route validates this agent's existence + scope and
            # retains it on the server plan as provenance.agent_id.
            payload["agent_id"] = agent_id
        started = requests.post(
            API + "/api/assignments/from-objective", headers=headers,
            json=payload, timeout=600)
        started.raise_for_status()
        body = started.json()
        run_id = body["run_id"]
        body = wait_for(
            headers, run_id,
            {"waiting", "blocked", "completed", "failed", "cancelled"})
        assignment = record(body)
        wait = step(assignment, "assignment.wait")
        quote = step(assignment, "quote.calculate")
        state = {
            "phase": "start", "run_id": run_id, "request": payload,
            "agent_id": agent_id, "response": started.json(),
            "status": assignment.get("status"),
            "wait": wait.get("waiting") or {},
            "start_quote_present": bool(quote),
            "steps": [{
                "step_id": item.get("step_id"),
                "adapter": item.get("adapter"),
                "status": item.get("status"),
                "operation_id": item.get("operation_id"),
            } for item in assignment.get("steps") or []],
        }
        if benchmark:
            try:
                from core.employee_campaign_intake import (
                    CampaignAttributionError,
                    campaign_id as intake_campaign_id,
                    start_campaign_execution,
                )

                execution_id = _benchmark_execution_id(run_id)
                durable_start = durable(args.db, run_id)
                plan_agent = str(
                    ((durable_start or {}).get("provenance") or {}).get(
                        "agent_id") or "").strip()
                if not _has_original_workbook(durable_start):
                    refusal = {
                        "status": "refused",
                        "reason": "benchmark_original_workbook_required",
                    }
                    state["benchmark_refused"] = refusal
                    state["benchmark_evidence"] = refusal
                elif plan_agent != agent_id:
                    # The route did not retain the explicit agent: refuse
                    # before creating any agent-qualifying row.
                    refusal = {
                        "status": "refused",
                        "reason": "campaign_agent_not_retained",
                        "detail": (
                            f"request agent {agent_id!r} != durable plan "
                            f"provenance.agent_id {plan_agent!r}"),
                    }
                    state["benchmark_refused"] = refusal
                    state["benchmark_evidence"] = refusal
                else:
                    start_campaign_execution(
                        db_path=args.db,
                        execution_id=execution_id,
                        assignment=durable_start or record(body),
                        run_id=run_id,
                        campaign=intake_campaign_id(),
                    )
                    state["benchmark_execution_id"] = execution_id
            except CampaignAttributionError as exc:
                refusal = {
                    "status": "refused",
                    "reason": exc.reason,
                    "detail": exc.detail,
                }
                state["benchmark_refused"] = refusal
                state["benchmark_evidence"] = refusal
            except Exception as exc:  # noqa: BLE001 — additive evidence
                state["benchmark_start_error"] = (
                    f"{type(exc).__name__}: {exc}")
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=1, default=str) + "\n")
        print(json.dumps({
            "run_id": run_id, "status": state["status"],
            "wait": state["wait"].get("correlation_id"),
            "quote_at_start": state["start_quote_present"],
        }, indent=1))
        return 0 if (state["status"] == "waiting" and state["wait"]) else 1

    run_id = state["run_id"]
    correlation = str(state["wait"]["correlation_id"])
    assignment = record(detail(headers, run_id))
    restarted_wait = step(assignment, "assignment.wait")
    state["restart"] = {
        "status": assignment.get("status"),
        "same_wait": (
            restarted_wait.get("waiting") or {}).get(
                "correlation_id") == correlation,
    }
    # Held-out event order: if the independent quote was not selected before
    # the restart, let the model choose it now, still while the wait is open.
    quote = step(assignment, "quote.calculate")
    if not quote:
        advanced = requests.post(
            API + f"/api/assignments/{run_id}/advance", headers=headers,
            json={"use_model": True, "max_adaptations": 2,
                  "deadline_seconds": 180}, timeout=600)
        state["post_restart_advance"] = {
            "status": advanced.status_code,
            "rounds": advanced.json().get("rounds")
            if advanced.status_code == 200 else None,
        }
        body = wait_for(headers, run_id, {"waiting", "blocked", "completed"})
        assignment = record(body)
        quote = step(assignment, "quote.calculate")
    quote_durable = next((
        item for item in (durable(args.db, run_id).get("steps") or [])
        if item.get("adapter") == "quote.calculate"), {})
    if (quote_durable.get("result") or {}).get("value"):
        state["quote_after_restart"] = True
    # Authorized receiving record and exact same-job reply.
    with (args.fixtures / RECEIVING_FIXTURE).open("rb") as handle:
        uploaded = requests.post(
            API + "/api/documents/upload", headers=headers,
            files={"file": ("receiving-records-heldout.json", handle,
                            "application/octet-stream")}, timeout=120)
    uploaded.raise_for_status()
    added = requests.post(
        API + f"/api/assignments/{run_id}/sources", headers=headers,
        json={"source": {"kind": "document",
                         "document_id": uploaded.json()["id"]},
              "reason": "warehouse supplied the held-out receiving record"},
        timeout=300)
    added.raise_for_status()
    current = record(detail(headers, run_id))
    reply = None
    if str(step(current, "assignment.wait").get("status")) == "waiting":
        reply = requests.post(
            API + f"/api/assignments/{run_id}/responses/{correlation}",
            headers=headers,
            json={"response": "received 3 units",
                  "source": str(state["wait"].get("party") or ""),
                  "value": "3"}, timeout=600)
        reply.raise_for_status()
    body = wait_for(headers, run_id, {"completed", "failed", "blocked"})
    if str(record(body).get("status")) == "blocked":
        advanced = requests.post(
            API + f"/api/assignments/{run_id}/advance", headers=headers,
            json={"use_model": True, "max_adaptations": 2,
                  "deadline_seconds": 180}, timeout=600)
        if advanced.status_code == 200:
            body = wait_for(headers, run_id, {"completed", "failed", "blocked"})
    final = record(body)
    durable_assignment = durable(args.db, run_id)
    steps = {str(item.get("step_id")): item for item in durable_assignment.get("steps") or []}
    reconcile = next((
        item for item in steps.values()
        if item.get("adapter") == "invoice.reconcile"), {})
    quote_final = next((
        item for item in steps.values()
        if item.get("adapter") == "quote.calculate"), {})
    deliverable = next((
        item for item in durable_assignment.get("deliverables") or []
        if item.get("kind") == "document"), {})
    text = artifact_text(deliverable)
    employee_job = body.get("employee_job") or {}
    requirement_views = employee_job.get("business_requirements") or []
    criterion_declared = any(
        item.get("kind") == "business_result" and item.get("required")
        for item in durable_assignment.get("completion_criteria") or [])
    all_results_met = bool(requirement_views) and all(
        str(item.get("status") or "") == "satisfied"
        for item in requirement_views)
    outcome_satisfied = (
        (employee_job.get("business_outcome") or {}).get("state")
        == "satisfied")
    external_effects = [
        item for item in durable_assignment.get("steps") or []
        if str(item.get("effect") or "") == "external"
        and str(item.get("status") or "") == "applied"]
    served_providers, local_only = _local_served_routes(args.db, run_id)
    checks = {
        "wait_survived_restart": (
            state["restart"]["same_wait"] is True
            and state["restart"]["status"] == "waiting"),
        "quote_total_heldout": (
            str((quote_final.get("result") or {}).get("value"))
            == EXPECTED_QUOTE),
        "reconcile_total_heldout": (
            str((reconcile.get("result") or {}).get("value"))
            == EXPECTED_RECONCILE),
        "assignment_completed": final.get("status") == "completed",
        "criterion_declared": criterion_declared,
        "all_required_business_results_met": all_results_met,
        "overall_outcome_satisfied": outcome_satisfied,
        "artifact_applied": deliverable.get("status") == "applied",
        "artifact_has_quote": EXPECTED_QUOTE in text,
        "artifact_has_reconcile": EXPECTED_RECONCILE in text,
        "artifact_sha_matches": bool(deliverable.get("sha256"))
        and hashlib.sha256(
            Path(str(deliverable.get("artifact_path"))).read_bytes()
        ).hexdigest() == deliverable.get("sha256"),
        "no_external_effect": not external_effects,
        "served_routes_local_only": local_only,
    }
    state["served_providers"] = served_providers
    state["finish"] = {
        "status": final.get("status"),
        "steps": [{
            "step_id": item.get("step_id"),
            "adapter": item.get("adapter"),
            "status": item.get("status"),
            "operation_id": item.get("operation_id"),
            "result_value": (item.get("result") or {}).get("value"),
        } for item in durable_assignment.get("steps") or []],
        "deliverable": deliverable,
        "artifact_text": text,
        "checks": checks,
    }
    if benchmark:
        completed_at = (
            durable_assignment.get("completed_at")
            or final.get("completed_at"))
        observation = _benchmark_observation(
            durable_assignment,
            restart=state.get("restart") or {},
            deliverable=deliverable,
            artifact_text=text,
            external_effects=external_effects,
        )
        receipt = _record_benchmark_evidence(
            db=args.db,
            run_id=run_id,
            state=state,
            assignment={**durable_assignment, "run_id": run_id},
            completed_at=completed_at,
            observation=observation,
            agent_id=agent_id,
        )
        checks["benchmark_evidence_qualified"] = (
            isinstance(receipt, dict)
            and receipt.get("status") in {"recorded", "already_recorded"}
            and receipt.get("passed") is True
        )
    state["finish"]["all_checks_passed"] = all(checks.values())
    state_path.write_text(json.dumps(state, indent=1, default=str) + "\n")
    print(json.dumps(checks, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
