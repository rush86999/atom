"""Synthetic acceptance test for an internal Word note quoting a captured passage.

The default run performs no network access: the initial evidence read is
deterministic and only the model boundary used by the real adaptation consumer
is substituted.  With ``RUN_CAPTURE_LIVE=1`` both planning stages use the real
provider configured by the existing wrapper.
"""
from __future__ import annotations

import copy
import io
import json
import os
from pathlib import Path

import pytest

try:  # flat test root in the acceptance sandbox
    from test_assignment_routes import route_env  # noqa: F401
except ImportError:  # normal repository tests/ package
    from tests.test_assignment_routes import route_env  # noqa: F401


CAPTURE_DOCUMENT_ID = "doc-capture-synthetic-order-portal"
CAPTURE_FILE_NAME = "synthetic-order-portal.txt"
CAPTURE_TITLE = "Synthetic order portal"
CAPTURE_SENTENCE = (
    "Fixture order A-17 has three packages ready for collection."
)
CAPTURE_TEXT = f"{CAPTURE_TITLE}\n# A-17\n- Ready for collection\n{CAPTURE_SENTENCE}"

DECOY_DOCUMENT_ID = "doc-decoy-synthetic-warehouse-memo"
DECOY_FILE_NAME = "decoy-warehouse-memo.txt"
DECOY_TITLE = "Decoy warehouse memo"
DECOY_SNIPPET = "# D-99\n- Hold at the decoy warehouse"
DECOY_TEXT = (
    f"{DECOY_TITLE}\n{DECOY_SNIPPET}\n"
    "Fixture decoy D-99 is unrelated to the captured order."
)

_PRICE_MARKERS = (
    "price",
    "pricing",
    "quote_freight",
    "quote_tax",
    "tabular price",
)


def _context_snapshot(context):
    """Small JSON-safe record of the real adaptation/discovery context."""
    def source_view(source):
        return {
            key: source.get(key)
            for key in (
                "source_id", "kind", "file_name", "read", "source_version",
                "representation", "sheet",
            )
        }

    schemas = []
    for schema in context.get("work_request_schemas") or []:
        if isinstance(schema, dict):
            schemas.append({
                "operation": schema.get("operation"),
                "title": schema.get("title"),
            })
        else:
            schemas.append(str(schema))

    evidence = []
    for item in context.get("evidence_results") or []:
        if not isinstance(item, dict):
            continue
        evidence.append({
            "step_id": item.get("step_id"),
            "adapter": item.get("adapter"),
            "status": item.get("status"),
            "summary": item.get("summary"),
            "value": item.get("value"),
            "data_keys": list(item.get("data_keys") or []),
            "rows_count": len(item.get("rows") or []),
            "coverage": copy.deepcopy(item.get("coverage") or {}),
            "verification": copy.deepcopy(item.get("verification") or {}),
        })

    operations = []
    for item in context.get("available_business_operations") or []:
        if not isinstance(item, dict):
            continue
        operations.append({
            "operation": item.get("operation"),
            "label": item.get("label"),
            "status": item.get("status"),
            "missing": list(item.get("missing") or []),
            "question_hint": item.get("question_hint"),
        })

    return {
        "objective": context.get("objective"),
        "stage": context.get("stage"),
        "sources": [
            source_view(source)
            for source in context.get("sources") or []
            if isinstance(source, dict)
        ],
        "evidence_results": evidence,
        "work_request_schemas": schemas,
        "available_business_operations": operations,
        "ready_operations": list(context.get("ready_operations") or []),
        "missing_prerequisites": copy.deepcopy(
            context.get("missing_prerequisites") or []),
        "rules": copy.deepcopy(context.get("rules") or {}),
    }


def _mock_model_payload(response_model, reason):
    """Choose a schema-valid no-work model decision without a provider call."""
    fields = getattr(response_model, "model_fields", None) or {}
    candidates = [
        {
            "decision": "retain",
            "reason": reason,
            "observation_ids": [],
        },
        {
            "decision": "clarify",
            "reason": reason,
            "observation_ids": [],
            "clarification": {
                "question": (
                    "Should I use a supported document workflow for the "
                    "quoted internal note?"
                ),
                "concept": "document_output",
                "unblocks": "preparing the requested internal Word note",
            },
        },
    ]
    errors = []
    for candidate in candidates:
        payload = {
            key: value for key, value in candidate.items()
            if key in fields
        }
        if "decision" not in payload:
            payload["decision"] = candidate["decision"]
        try:
            parsed = response_model.model_validate(payload)
        except Exception as exc:  # try the next schema-valid decision
            errors.append(f"{type(exc).__name__}: {exc}")
            continue
        return parsed, payload
    raise RuntimeError(
        "fixture model could not satisfy adaptation schema: "
        + "; ".join(errors)
    )


def _docx_text(source):
    import docx

    document = docx.Document(
        str(source) if isinstance(source, Path) else source)
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))
    return "\n".join(parts)


def _price_gap_evidence(body, task):
    """Return any observed user-facing gap/question about prices or pricing."""
    from core.task_lifecycle import open_unresolved_questions

    candidates = [
        ("open_questions", item)
        for item in open_unresolved_questions(task)
    ]
    candidates.extend(
        ("employee_job.open_obligations", item)
        for item in ((body.get("employee_job") or {}).get(
            "open_obligations") or [])
    )
    for round_item in body.get("adaptive_rounds") or []:
        if not isinstance(round_item, dict):
            continue
        for key in (
                "obligation", "proposal_clarification", "clarification"):
            if round_item.get(key):
                candidates.append((f"adaptive_rounds.{key}", round_item[key]))

    matches = []
    for where, value in candidates:
        encoded = json.dumps(
            value, sort_keys=True, default=str).lower()
        if any(marker in encoded for marker in _PRICE_MARKERS):
            matches.append({"where": where, "value": value})
    return matches


def _failure_detail(reason, report, report_path):
    observed_response = (
        report.get("response")
        if report.get("response") is not None
        else report.get("response_text")
    )
    return (
        f"{reason}\n"
        f"Observed HTTP status: {report.get('http_status')}\n"
        "Observed response: "
        + json.dumps(
            observed_response, indent=2, sort_keys=True, default=str)
        + "\nObserved assignment status: "
        + json.dumps(report.get("assignment_status"), default=str)
        + "\nObserved open questions: "
        + json.dumps(
            report.get("open_questions"), indent=2, sort_keys=True,
            default=str)
        + "\nObserved adaptation context: "
        + json.dumps(
            report.get("adaptation_calls"), indent=2, sort_keys=True,
            default=str)
        + f"\nFull observation report: {report_path}"
    )


@pytest.mark.parametrize(
    "source_mode",
    [
        pytest.param("one", id="one-source"),
        pytest.param("two", id="two-sources"),
    ],
)
def test_capture_text_produces_internal_word_note_with_exact_quote(
        route_env, tmp_path, monkeypatch, source_mode):
    import api.assignment_routes as routes
    from core.models import IngestedDocument

    client = route_env["client"]
    live = os.getenv("RUN_CAPTURE_LIVE") == "1"
    two_sources = source_mode == "two"
    if live and two_sources:
        pytest.skip("two-source replan fixture is deterministic-only")

    # Synthetic captured texts stored exactly like ordinary uploaded documents.
    # In the two-source case the decoy is inserted first and the real capture
    # second. The compiler assigns source-2 to the second accepted read.
    if two_sources:
        decoy_path = tmp_path / DECOY_FILE_NAME
        decoy_path.write_text(DECOY_TEXT, encoding="utf-8")
        route_env["db"].add(IngestedDocument(
            id=DECOY_DOCUMENT_ID,
            workspace_id="ws-1",
            tenant_id="tenant-1",
            file_name=DECOY_FILE_NAME,
            file_path=str(decoy_path),
            file_type="txt",
            integration_id="upload",
            external_id="upload-decoy-synthetic-1",
            source_content_hash="decoy-v1",
            freshness_status="fresh",
        ))
        route_env["db"].commit()

    capture_path = tmp_path / CAPTURE_FILE_NAME
    capture_path.write_text(CAPTURE_TEXT, encoding="utf-8")
    route_env["db"].add(IngestedDocument(
        id=CAPTURE_DOCUMENT_ID,
        workspace_id="ws-1",
        tenant_id="tenant-1",
        file_name=CAPTURE_FILE_NAME,
        file_path=str(capture_path),
        file_type="txt",
        integration_id="upload",
        external_id="upload-capture-synthetic-1",
        source_content_hash="capture-v1",
        freshness_status="fresh",
    ))
    route_env["db"].commit()

    listing = client.get("/api/assignments/sources")
    assert listing.status_code == 200, listing.text
    uploaded_rows = [
        item for item in listing.json()
        if item.get("document_id") == CAPTURE_DOCUMENT_ID
    ]
    assert len(uploaded_rows) == 1, listing.text
    assert uploaded_rows[0].get("kind") == "document", uploaded_rows[0]
    assert uploaded_rows[0].get("file_name") == CAPTURE_FILE_NAME, (
        uploaded_rows[0])
    if two_sources:
        decoy_rows = [
            item for item in listing.json()
            if item.get("document_id") == DECOY_DOCUMENT_ID
        ]
        assert len(decoy_rows) == 1, listing.text
        assert decoy_rows[0].get("kind") == "document", decoy_rows[0]
        assert decoy_rows[0].get("file_name") == DECOY_FILE_NAME, (
            decoy_rows[0])

    # Capture what the real adaptation consumer receives without replacing it.
    adaptation_calls = []
    real_propose_adaptation = routes.propose_adaptation

    async def capture_adaptation(context, observations, *, assignment, **kwargs):
        adaptation_calls.append({
            "context": _context_snapshot(context),
            "observations": copy.deepcopy(list(observations or [])),
        })
        return await real_propose_adaptation(
            context, observations, assignment=assignment, **kwargs)

    monkeypatch.setattr(routes, "propose_adaptation", capture_adaptation)

    discovery_contexts = []
    model_calls = []
    replan_selected = False
    if live:
        # Real app planning and real provider; no model or route mocks.
        real_propose_work = routes.propose_employee_work

        async def capture_discovery_provider(context, **kwargs):
            discovery_contexts.append(_context_snapshot(context))
            return await real_propose_work(context, **kwargs)

        monkeypatch.setattr(
            routes, "propose_employee_work", capture_discovery_provider)
    else:
        # No-network default: deterministic first read, and only the model
        # boundary behind the real adaptation consumer is substituted.
        async def deterministic_initial_proposal(context, **_kwargs):
            discovery_contexts.append(_context_snapshot(context))
            sources = list(context.get("sources") or [])
            assert sources, context
            if two_sources:
                assert len(sources) >= 2, context
                evidence_reads = [
                    {
                        "step_id": "evidence-1",
                        "title": "Read the synthetic decoy warehouse memo",
                        "source_id": sources[0]["source_id"],
                    },
                    {
                        "step_id": "evidence-2",
                        "title": "Read the synthetic order portal capture",
                        "source_id": sources[1]["source_id"],
                    },
                ]
            else:
                evidence_reads = [{
                    "step_id": "evidence-1",
                    "title": "Read the synthetic order portal capture",
                    "source_id": sources[0]["source_id"],
                }]
            return {
                "proposal": {
                    "proposal_kind": "evidence_read",
                    "output_intent": "source_text_document",
                    "reason": (
                        "Read the authorized synthetic capture before "
                        "writing the internal note."
                    ),
                    "evidence_reads": evidence_reads,
                },
                "source": "model",
                "technical_fallback": False,
                "errors": [],
            }

        monkeypatch.setattr(
            routes, "propose_employee_work", deterministic_initial_proposal)
        monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "ollama:fixture")
        monkeypatch.setattr(
            routes, "_employee_llm", lambda *_args, **_kwargs: object())

        async def fake_pinned(_llm, *, response_model, **_kwargs):
            nonlocal replan_selected
            model_name = getattr(
                response_model, "__name__", str(response_model))
            call_record = {
                "response_model": model_name,
            }
            model_calls.append(call_record)
            try:
                if (two_sources and model_name == "WorkAdaptationProposal"
                        and not replan_selected):
                    replan_selected = True
                    payload = {
                        "decision": "replan",
                        "observation_ids": [
                            item["observation_id"]
                            for item in adaptation_calls[-1]["observations"]
                        ],
                        "work_request": {
                            "operation": "text_document",
                            "source_step_id": "source-2",
                            "passage": CAPTURE_TEXT,
                        },
                    }
                    parsed = response_model.model_validate(payload)
                else:
                    reason = (
                        "No supported work request is available for an "
                        "internal Word note that only quotes a passage from "
                        "the captured text."
                    )
                    parsed, payload = _mock_model_payload(
                        response_model, reason)
            except Exception as exc:
                call_record["error"] = f"{type(exc).__name__}: {exc}"
                raise
            call_record["accepted"] = True
            call_record["payload"] = payload
            return parsed

        monkeypatch.setattr(
            "core.llm.pinned_planning.pinned_structured_call", fake_pinned)

    objective = (
        "Quote the exact captured passage verbatim in an internal Word note: "
        f'"{CAPTURE_SENTENCE}" and cites the source {CAPTURE_FILE_NAME}. '
        "This is an internal note only. No pricing is requested; do not "
        "include or ask for prices."
    )
    if two_sources:
        source_refs = [
            {"document_id": DECOY_DOCUMENT_ID},
            {"document_id": CAPTURE_DOCUMENT_ID},
        ]
    else:
        source_refs = [{"document_id": CAPTURE_DOCUMENT_ID}]
    request_payload = {
        "objective": objective,
        "sources": source_refs,
        "authorized_actions": ["retrieve"],
        "requested_output": "document",
        "use_model": True,
    }
    response = client.post(
        "/api/assignments/from-objective", json=request_payload)
    try:
        body = response.json()
    except Exception:
        body = None
    body_dict = body if isinstance(body, dict) else {}
    run_id = body_dict.get("run_id")
    task = route_env["lifecycle"].get_task(run_id) if run_id else {}
    internal = (
        route_env["lifecycle"].get_assignment(run_id) if run_id else {})
    from core.task_lifecycle import open_unresolved_questions

    questions = open_unresolved_questions(task) if task else []
    price_gaps = _price_gap_evidence(body_dict, task or {})
    report = {
        "mode": "live" if live else "deterministic",
        "source_mode": source_mode,
        "request": request_payload,
        "http_status": response.status_code,
        "response_text": response.text,
        "response": body,
        "assignment_status": internal.get("status"),
        "steps": [
            {
                "step_id": step.get("step_id"),
                "title": step.get("title"),
                "adapter": step.get("adapter"),
                "status": step.get("status"),
                "effect": step.get("effect"),
                "depends_on": list(step.get("depends_on") or []),
                "result_summary": (
                    (step.get("result") or {}).get("summary")
                    if isinstance(step.get("result"), dict) else None),
            }
            for step in internal.get("steps") or []
        ],
        "deliverables": copy.deepcopy(internal.get("deliverables") or []),
        "open_questions": questions,
        "price_gap_evidence": price_gaps,
        "adaptive_rounds": body_dict.get("adaptive_rounds") or [],
        "adaptation_calls": adaptation_calls,
        "discovery_contexts": discovery_contexts,
        "model_mock_calls": model_calls,
    }
    report_path = tmp_path / "capture-word-acceptance-observed.json"
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True, default=str),
        encoding="utf-8")

    assert response.status_code == 200, _failure_detail(
        "POST /api/assignments/from-objective did not accept the synthetic "
        "captured-text request.",
        report,
        report_path,
    )
    assert run_id, _failure_detail(
        "The assignment response did not contain a run_id.",
        report,
        report_path,
    )

    # The uploaded capture is the accepted, read source for this run.
    source_views = (body_dict.get("employee_job") or {}).get("sources") or []
    accepted_source = next((
        source for source in source_views
        if source.get("file_name") == CAPTURE_FILE_NAME
    ), None)
    assert accepted_source is not None, _failure_detail(
        "The assignment did not retain the uploaded synthetic capture as an "
        "authorized source.",
        report,
        report_path,
    )
    assert accepted_source.get("authorized") is True, accepted_source
    assert accepted_source.get("kind") == "document", accepted_source
    assert accepted_source.get("read") is True, _failure_detail(
        "The uploaded synthetic capture was accepted but not read.",
        report,
        report_path,
    )
    if two_sources:
        decoy_source = next((
            source for source in source_views
            if source.get("file_name") == DECOY_FILE_NAME
        ), None)
        assert decoy_source is not None, _failure_detail(
            "The assignment did not retain the decoy synthetic capture as "
            "an authorized source.",
            report,
            report_path,
        )
        assert decoy_source.get("authorized") is True, decoy_source
        assert decoy_source.get("kind") == "document", decoy_source
        assert decoy_source.get("read") is True, _failure_detail(
            "The decoy synthetic capture was accepted but not read.",
            report,
            report_path,
        )
        replan_calls = [
            call for call in model_calls
            if call.get("response_model") == "WorkAdaptationProposal"
            and (call.get("payload") or {}).get("decision") == "replan"
        ]
        assert replan_calls, _failure_detail(
            "The deterministic WorkAdaptationProposal replan model path did "
            "not run for the two-source request.",
            report,
            report_path,
        )
        assert replan_calls[0].get("accepted") is True, replan_calls
        assert replan_calls[0].get("payload") == {
            "decision": "replan",
            "observation_ids": [
                item["observation_id"]
                for item in adaptation_calls[0]["observations"]
            ],
            "work_request": {
                "operation": "text_document",
                "source_step_id": "source-2",
                "passage": CAPTURE_TEXT,
            },
        }, replan_calls
    read_steps = [
        step for step in internal.get("steps") or []
        if str(step.get("adapter") or "") == "document.text"
    ]
    assert read_steps, _failure_detail(
        "No document.text step was compiled for the accepted capture.",
        report,
        report_path,
    )
    assert read_steps[0].get("status") == "applied", _failure_detail(
        "The accepted synthetic capture was not read successfully.",
        report,
        report_path,
    )
    if two_sources:
        assert all(
            step.get("status") == "applied" for step in read_steps
        ), _failure_detail(
            "Both accepted synthetic captures were not read successfully.",
            report,
            report_path,
        )

    # A no-pricing quoted note must never turn into a price/pricing gap.
    assert not price_gaps, _failure_detail(
        "Observed a price/pricing gap for a no-pricing quoted-note request: "
        + json.dumps(price_gaps, indent=2, sort_keys=True, default=str),
        report,
        report_path,
    )

    # The ordinary document compiler must produce an applied DOCX deliverable.
    deliverable = next((
        item for item in internal.get("deliverables") or []
        if item.get("kind") == "document"
    ), None)
    if (deliverable is None
            or deliverable.get("status") != "applied"
            or not deliverable.get("artifact_path")):
        pytest.fail(_failure_detail(
            "The ordinary document compiler did not produce an applied Word "
            "note for the quoted-passage request; no DOCX was fabricated.",
            report,
            report_path,
        ))
    artifact_path = Path(str(deliverable["artifact_path"]))
    if not artifact_path.is_file():
        pytest.fail(_failure_detail(
            "The applied document deliverable has no readable artifact file "
            "on disk; no DOCX was fabricated.",
            report,
            report_path,
        ))
    try:
        artifact_text = _docx_text(artifact_path)
    except Exception as exc:
        pytest.fail(_failure_detail(
            "The applied document deliverable could not be read as DOCX: "
            f"{type(exc).__name__}: {exc}",
            report,
            report_path,
        ))
    assert CAPTURE_SENTENCE in artifact_text, _failure_detail(
        "The actual DOCX does not contain the exact quoted sentence. "
        f"Observed DOCX text: {artifact_text!r}",
        report,
        report_path,
    )
    assert CAPTURE_FILE_NAME in artifact_text, _failure_detail(
        "The actual DOCX does not cite the uploaded source file name. "
        f"Observed DOCX text: {artifact_text!r}",
        report,
        report_path,
    )
    if two_sources:
        assert DECOY_SNIPPET not in artifact_text, _failure_detail(
            "The DOCX contains the unselected decoy source snippet. "
            f"Observed DOCX text: {artifact_text!r}",
            report,
            report_path,
        )
        assert DECOY_FILE_NAME not in artifact_text, _failure_detail(
            "The DOCX cites the unselected decoy source name. "
            f"Observed DOCX text: {artifact_text!r}",
            report,
            report_path,
        )

    # Read the served download bytes as DOCX too; the route must not expose a
    # fake or different artifact.
    download = client.get(
        f"/api/assignments/{run_id}/deliverables/"
        f"{deliverable['deliverable_id']}/download")
    assert download.status_code == 200, _failure_detail(
        "The applied Word note could not be downloaded.",
        report,
        report_path,
    )
    assert download.content == artifact_path.read_bytes(), _failure_detail(
        "The downloaded bytes differ from the verified DOCX artifact.",
        report,
        report_path,
    )
    downloaded_text = _docx_text(io.BytesIO(download.content))
    assert CAPTURE_SENTENCE in downloaded_text, downloaded_text
    assert "# A-17\n- Ready for collection" in downloaded_text, downloaded_text
    assert CAPTURE_FILE_NAME in downloaded_text, downloaded_text
    if two_sources:
        assert DECOY_SNIPPET not in downloaded_text, downloaded_text
        assert DECOY_FILE_NAME not in downloaded_text, downloaded_text

    criteria = (body_dict.get("employee_job") or {}).get("criteria") or []
    assert any(
        item.get("kind") == "artifact_verified"
        and item.get("deliverable_id") == deliverable.get("deliverable_id")
        for item in criteria
    ), criteria

    # The internal note must not send or authorize any outbound effect.
    assert route_env["calls"]["send"] == 0, route_env["calls"]
    for step in internal.get("steps") or []:
        adapter = str(step.get("adapter") or "")
        assert step.get("effect") != "external", step
        assert not adapter.startswith(("email.send", "outbound.")), step
    outbox = Path(os.environ["ATOM_ASSIGNMENT_OUTBOX"])
    assert not outbox.exists() or not outbox.read_text(
        encoding="utf-8").strip(), (
        outbox.read_text(encoding="utf-8") if outbox.exists() else "")
