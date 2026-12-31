import pytest

from copy import deepcopy
from unittest.mock import AsyncMock

from core.assignment_plan import assignment_projection, step_by_id
from core.public_search_plan import build_public_search_step
from integrations.mcp_service import mcp_service
from tests.test_assignment_executor import _create, _run, _teaching, env


def test_public_search_waits_for_approval_then_persists_exact_citation(env, monkeypatch):
    query = "Synthetic service manual revision 2"
    domain = "example.org"
    url = "https://example.org/manual?revision=2"
    search = AsyncMock(return_value={"results": [{
        "url": url, "title": "Service manual", "content": "Published procedure."
    }]})
    monkeypatch.setattr(mcp_service, "web_search", search)
    step = build_public_search_step(
        "research", {"query": query, "publisher_domain": domain},
        authorized_actions=["retrieve"],
    )
    run_id, _ = _create(
        env, objective="Find the published manual", steps=[step],
        teaching=_teaching(), authorized_actions=["retrieve"],
    )
    executor = env["executor"]
    first = _run(executor.execute(run_id))
    assert step_by_id(first["assignment"], "research")["status"] == "awaiting_approval"
    pending = env["lifecycle"].get_assignment(run_id)
    projected = assignment_projection(pending)
    preview = step_by_id(projected, "research")["public_search_preview"]
    assert preview == {"query": query, "publisher_domain": domain}
    stale = deepcopy(pending)
    step_by_id(stale, "research")["inputs"]["arguments"]["query"] = "Changed query"
    assert "public_search_preview" not in step_by_id(
        assignment_projection(stale), "research")
    search.assert_not_awaited()
    assert executor.approve_step(run_id, "research", approved_by="owner")["status"] == "approved"
    _run(executor.execute(run_id))
    durable_step = step_by_id(env["lifecycle"].get_assignment(run_id), "research")
    assert durable_step["status"] == "applied", durable_step.get("failure")
    search.assert_awaited_once_with(
        query=query, tenant_id="tenant_assign", include_domains=[domain], evidence_only=True,
    )
    assert durable_step["result"]["data"]["sources"][0]["url"] == url
    public_step = step_by_id(executor.status(run_id)["assignment"], "research")
    evidence = public_step["public_search_evidence"]
    assert evidence["sources"][0]["url"] == url
    assert "data" not in public_step
    assert "public_search_preview" not in public_step


@pytest.mark.parametrize(("response", "expected_status"), [
    ({"results": []}, "no_results"),
    (None, "unavailable"),
])
def test_missing_public_search_evidence_leaves_an_open_question(
    env, monkeypatch, response, expected_status,
):
    search = AsyncMock(return_value=response)
    monkeypatch.setattr(mcp_service, "web_search", search)
    step = build_public_search_step(
        "research", {"query": "Synthetic supplier warranty terms"},
        authorized_actions=["retrieve"],
    )
    run_id, _ = _create(
        env, objective="Find published warranty terms", steps=[step],
        teaching=_teaching(), authorized_actions=["retrieve"],
    )
    executor = env["executor"]
    _run(executor.execute(run_id))
    search.assert_not_awaited()
    executor.approve_step(run_id, "research", approved_by="owner")
    _run(executor.execute(run_id))
    task = env["lifecycle"].get_task(run_id)
    research = step_by_id(task["assignment"], "research")
    assert research["status"] == "waiting", research
    gaps = task["task_revision"]["unresolved"]
    gap = next(
        gap for gap in gaps
        if gap["kind"] == "external_research" and gap["status"] == "open"
    )
    assert gap["inputs"]["search_status"] == expected_status
    assert search.await_count == 1

    search.return_value = {"results": [{
        "url": "https://example.org/warranty", "title": "Warranty",
        "content": "Published warranty terms.",
    }]}
    executor.resolve_gap(
        run_id, gap["question_id"], resolution="Retry the same public search",
        resolved_by="user-1",
    )
    resumed = _run(executor.resume(run_id))
    pending_retry = step_by_id(resumed["assignment"], "research")
    assert pending_retry["status"] == "awaiting_approval", pending_retry
    assert search.await_count == 1
    executor.approve_step(run_id, "research", approved_by="owner")
    finished = _run(executor.execute(run_id))
    assert step_by_id(finished["assignment"], "research")["status"] == "applied"
    assert search.await_count == 2


@pytest.mark.parametrize(("objective", "query", "title", "url", "excerpt"), [
    ("Prepare a supplier service evidence note", "Synthetic service manual",
     "Service manual", "https://example.org/manual?revision=2", "# Published procedure."),
    ("Prepare a retail return-policy evidence note", "Synthetic retailer return terms",
     "Return policy", "https://example.org/policies/returns", "- Returns accepted within 30 days."),
])
def test_approved_public_search_carries_its_citation_into_word(
    env, monkeypatch, objective, query, title, url, excerpt,
):
    from docx import Document
    from core.assignment_planner import plan_assignment

    search = AsyncMock(return_value={"results": [{
        "url": url, "title": title, "content": excerpt, "published_date": "2025-03-01",
    }]})
    monkeypatch.setattr(mcp_service, "web_search", search)
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(env["tmp"]))
    output = env["tmp"] / "research.docx"
    plan = plan_assignment(
        objective=objective,
        workspace_id="ws_assign", tenant_id="tenant_assign", employee_id="user-1",
        public_search={"query": query, "publisher_domain": "example.org"},
        authorized_actions=["retrieve", "present"],
        deliverables=[{"kind": "document", "title": "Service evidence",
                       "path": str(output), "content": "Supplier evidence for review."}],
    )
    executor = env["executor"]
    run = executor.create_assignment("test-public-evidence", plan["objective"], assignment=plan)
    run_id = run["run_id"]
    _run(executor.execute(run_id))
    search.assert_not_awaited()
    assert not output.exists()
    executor.approve_step(run_id, "public-search", approved_by="owner")
    finished = _run(executor.execute(run_id))
    assert finished["assignment"]["status"] == "completed", finished
    assert search.await_count == 1
    contents = "\n".join(paragraph.text for paragraph in Document(output).paragraphs)
    assert "Public sources for review" in contents
    assert f"{title}: {url}" in contents
    assert excerpt in contents
    assert "Published 2025-03-01" in contents


@pytest.mark.parametrize("missing", ["url", "excerpt"])
def test_public_research_word_verifier_refuses_missing_evidence(tmp_path, missing):
    from docx import Document
    from core.assignment_executor import NeedsContext, _verify_artifact_substance

    url = "https://example.org/manual?revision=2"
    excerpt = "Published procedure."
    path = tmp_path / "incomplete.docx"
    doc = Document()
    doc.add_paragraph("Research evidence for review.")
    doc.add_paragraph(excerpt if missing == "url" else url)
    doc.save(path)
    with pytest.raises(NeedsContext):
        _verify_artifact_substance(
            "document", str(path), {}, {}, public_evidence=[(url, excerpt)],
        )


def test_public_search_preserves_conflicting_sources_for_review(env, monkeypatch):
    sources = [
        {"url": "https://example.org/manual-v1", "title": "2024 manual",
         "content": "Inspection interval is 12 months.", "published_date": "2024-03-01"},
        {"url": "https://example.org/manual-v2", "title": "2026 manual",
         "content": "Inspection interval is 6 months.", "published_date": "2026-03-01"},
    ]
    search = AsyncMock(return_value={"results": sources})
    monkeypatch.setattr(mcp_service, "web_search", search)
    step = build_public_search_step(
        "research", {"query": "Synthetic inspection interval manual"},
        authorized_actions=["retrieve"],
    )
    run_id, _ = _create(
        env, objective="Collect public inspection references", steps=[step],
        teaching=_teaching(), authorized_actions=["retrieve"],
    )
    executor = env["executor"]
    _run(executor.execute(run_id))
    executor.approve_step(run_id, "research", approved_by="owner")
    _run(executor.execute(run_id))
    result = step_by_id(env["lifecycle"].get_assignment(run_id), "research")["result"]
    assert [(item["url"], item["excerpt"], item["published_date"])
            for item in result["data"]["sources"]] == [
        (source["url"], source["content"], source["published_date"]) for source in sources
    ]
    assert result.get("value") is None


def test_employee_public_search_question_adds_one_reviewed_step(env, monkeypatch):
    from api.assignment_routes import _employee_clarification_question
    from core.assignment_launch_write_service import _initial_task_digest
    from core.assignment_executor import AssignmentError
    from core.assignment_planner import plan_assignment

    search = AsyncMock(return_value={"results": [{
        "url": "https://example.org/guide", "title": "Public guide",
        "content": "Published reference.",
    }]})
    monkeypatch.setattr(mcp_service, "web_search", search)
    # This fixture stages the task directly, so it has no HTTP admission receipt.
    monkeypatch.setattr(
        "core.assignment_launch_write_service.original_launch_allows_execution",
        lambda *_: True,
    )
    objective = "Find the public service reference"
    plan = plan_assignment(
        objective=objective, workspace_id="ws_assign", tenant_id="tenant_assign",
        employee_id="user-1", authorized_actions=["retrieve"],
        provenance={"started_from": "employee_objective", "requester_id": "user-1"},
        initial_questions=[_employee_clarification_question({
            "concept": "public_search_terms", "question": "ignored model phrasing",
        })],
    )
    executor = env["executor"]
    run_id = "test-research-question"
    plan = executor._open_idle(plan, reason="waiting for initial information")
    plan["status"] = "blocked"
    with env["factory"]() as session:
        staged = executor.lifecycle.stage_assignment_creation(
            session, run_id=run_id, actor_id="user-1", conversation_id=run_id,
            objective_text=objective, assignment=plan,
            launch_frame={"operation_id": "test-research-launch"},
        )
        parameters = dict(staged.parameters)
        frame = dict(parameters["original_assignment_launch"])
        frame["initial_material_digest"] = _initial_task_digest(
            run_id, frame, parameters["task_lifecycle"],
        )
        staged.parameters = {**parameters, "original_assignment_launch": frame}
        session.commit()
    _run(executor.execute(run_id))
    question = env["lifecycle"].get_task(run_id)["task_revision"]["unresolved"][0]
    assert question["kind"] == "external_research"
    query = "Synthetic published service reference"
    with pytest.raises(AssignmentError, match="original requester"):
        executor.resolve_gap(run_id, question["question_id"], resolution=query, resolved_by="someone-else")
    executor.resolve_gap(run_id, question["question_id"], resolution=query, resolved_by="user-1")
    again = executor.resolve_gap(run_id, question["question_id"], resolution=query, resolved_by="user-1")
    assert again["status"] == "already_resolved"
    state = _run(executor.resume(run_id))
    steps = state["assignment"]["steps"]
    assert len(steps) == 1
    assert steps[0]["status"] == "awaiting_approval"
    assert steps[0]["public_search_preview"]["query"] == query
    search.assert_not_awaited()
    executor.approve_step(run_id, steps[0]["step_id"], approved_by="owner")
    _run(executor.execute(run_id))
    assert search.await_count == 1
    assert search.await_args.kwargs["query"] == query
