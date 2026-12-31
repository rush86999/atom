from unittest.mock import AsyncMock

import pytest

from core.models import GoalRun
from core.task_lifecycle import open_unresolved_questions
from tests.test_assignment_routes import route_env


def _body(*, use_model, keyed=True, **extra):
    body = {
        "objective": "Prepare an evidence-backed result using PRIVATE_OBJECTIVE_MARKER.",
        "authorized_actions": ["retrieve"],
        "use_model": use_model,
    }
    if keyed:
        body["idempotency_key"] = "employee-initial-information-probe"
    body.update(extra)
    return body


def _forbid_model_calls(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError(
            "source-free public-terms request must not initialize or call a model"
        )

    monkeypatch.setattr("api.assignment_routes._employee_llm", unexpected)
    monkeypatch.setattr(
        "api.assignment_routes._employee_provider_model", unexpected
    )
    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", unexpected
    )


def _mock_search(monkeypatch):
    search = AsyncMock()
    monkeypatch.setattr("integrations.mcp_service.mcp_service.web_search", search)
    return search


def _goal_run_count(route_env):
    with route_env["factory"]() as db:
        return db.query(GoalRun).count()


@pytest.mark.parametrize("use_model", [False, True])
def test_only_requester_terms_cross_public_approval_boundary(
        route_env, monkeypatch, use_model):
    _forbid_model_calls(monkeypatch)
    search = _mock_search(monkeypatch)
    markers = [
        "PRIVATE_OBJECTIVE_MARKER",
        "PRIVATE_CONTEXT_MARKER",
    ]
    body = _body(
        use_model=use_model,
        request_public_terms=True,
        objective=(
            "Prepare a public reference. " + markers[0]
        ),
        task_context={"private_note": markers[1]},
    )
    client = route_env["client"]

    started = client.post("/api/assignments/from-objective", json=body)
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    question, = open_unresolved_questions(
        route_env["lifecycle"].get_task(run_id)
    )
    assert question["concept"] == "public_search_terms"

    query = "Synthetic public manual reference alpha-7"
    response = client.post(
        f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve",
        json={"resolution": query},
    )
    assert response.status_code == 200, response.text
    step, = [
        item for item in response.json()["assignment"]["steps"]
        if item["adapter"] == "external.research"
    ]
    assert step["status"] == "awaiting_approval"
    preview = step["public_search_preview"]
    assert preview["query"] == query
    assert all(marker not in preview["query"] for marker in markers)
    search.assert_not_awaited()

    replay = client.post("/api/assignments/from-objective", json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["run_id"] == run_id
    assert _goal_run_count(route_env) == 1
    search.assert_not_awaited()



@pytest.mark.parametrize("provider_has_sources", [False, True])
def test_requested_research_brief_depends_on_approved_citations(
        route_env, monkeypatch, provider_has_sources):
    from docx import Document

    _forbid_model_calls(monkeypatch)
    search = _mock_search(monkeypatch)
    url = "https://example.org/service"
    excerpt = "Published synthetic maintenance procedure."
    source = {"url": url, "title": "Service guide", "content": excerpt}
    outside_publisher = {
        "url": "https://another-example.org/manual",
        "title": "Secondary guide",
        "content": "This excerpt is outside the approved publisher.",
    }
    search.return_value = {
        "results": [source, outside_publisher] if provider_has_sources else [outside_publisher],
    }
    client = route_env["client"]
    body = _body(
        use_model=False, request_public_terms=True, requested_output="research_brief",
        public_search_publisher_domain="example.org",
    )
    launched = client.post("/api/assignments/from-objective", json=body)
    assert launched.status_code == 200, launched.text
    run_id = launched.json()["run_id"]
    question, = open_unresolved_questions(route_env["lifecycle"].get_task(run_id))
    resumed = client.post(
        f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve",
        json={"resolution": "Synthetic service manual"},
    )
    assert resumed.status_code == 200, resumed.text
    research, artifact = resumed.json()["assignment"]["steps"]
    assert research["status"] == "awaiting_approval"
    assert research["public_search_preview"]["publisher_domain"] == "example.org"
    assert artifact["depends_on"] == [research["step_id"]]
    assert artifact["status"] == "pending"
    search.assert_not_awaited()

    approved = client.post(
        f"/api/assignments/{run_id}/approve/{research['step_id']}", json={},
    )
    assert approved.status_code == 200, approved.text
    assert search.await_count == 1
    assert search.await_args.kwargs["include_domains"] == ["example.org"]
    assignment = approved.json()["assignment"]["assignment"]
    brief, = assignment["deliverables"]
    if provider_has_sources:
        assert assignment["status"] == "completed", assignment
        assert brief["artifact_path"]
        content = "\n".join(p.text for p in Document(brief["artifact_path"]).paragraphs)
        assert url in content
        assert excerpt in content
        assert outside_publisher["url"] not in content
    else:
        assert assignment["status"] != "completed"
        assert not brief["artifact_path"]
        assert open_unresolved_questions(route_env["lifecycle"].get_task(run_id))


@pytest.mark.parametrize("use_model", [False, True])
def test_public_citations_are_available_to_opted_in_employee_recovery(
        route_env, monkeypatch, use_model):
    from core.assignment_executor import AssignmentExecutor
    from core.employee_proposal import context_from_record

    _forbid_model_calls(monkeypatch)
    queued = []
    monkeypatch.setattr(
        AssignmentExecutor, "_schedule_evidence_recovery_wake",
        lambda self, run_id, delay: queued.append(
            (run_id, self._unconsumed_evidence_key(self.lifecycle.get_task(run_id)))),
    )
    search = _mock_search(monkeypatch)
    search.return_value = {"results": [{
        "url": "https://example.org/service",
        "title": "Published service guide",
        "content": "Synthetic reference excerpt.",
    }]}
    client = route_env["client"]
    launched = client.post("/api/assignments/from-objective", json=_body(
        use_model=use_model, request_public_terms=True, requested_output="document",
    ))
    assert launched.status_code == 200, launched.text
    run_id = launched.json()["run_id"]
    question, = open_unresolved_questions(route_env["lifecycle"].get_task(run_id))
    resolved = client.post(
        f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve",
        json={"resolution": "Synthetic service manual"},
    )
    assert resolved.status_code == 200, resolved.text
    step, = resolved.json()["assignment"]["steps"]
    assert queued == []
    search.assert_not_awaited()
    url = f"/api/assignments/{run_id}/approve/{step['step_id']}"
    approved = client.post(url, json={})
    assert approved.status_code == 200, approved.text
    assert search.await_count == 1
    assert len(queued) == int(use_model)
    if use_model:
        assert queued[0][0] == run_id
        assert queued[0][1]
    assert client.post(url, json={}).status_code == 404
    assert search.await_count == 1
    assert len(queued) == int(use_model)

    record = route_env["lifecycle"].get_task(run_id)
    context = context_from_record(record)
    assert context["evidence_results"] == []
    evidence, = context["public_evidence"]
    assert evidence["evidence_role"] == "unverified_public_reference"
    assert evidence["data"]["sources"][0]["excerpt"] == "Synthetic reference excerpt."
    assert not evidence.get("business_role")

    if not use_model:
        return

    import asyncio
    from api import assignment_routes as routes

    question_text = "Which model does the published procedure apply to?"
    adaptation_calls = []

    async def propose(context, observations, **_kwargs):
        assert context["public_evidence"] == [evidence]
        assert context["evidence_results"] == []
        assert observations[0]["step_id"] == step["step_id"]
        adaptation_calls.append(observations[0]["observation_id"])
        return {
            "proposal": {
                "decision": "clarify",
                "clarification": {
                    "question": question_text,
                    "concept": "published_procedure_applicability",
                    "unblocks": "Confirm the manual applies to the requested equipment.",
                },
            },
            "source": "model", "technical_fallback": False, "errors": [],
        }

    monkeypatch.setattr(routes, "propose_adaptation", propose)
    executor = route_env["executor"]

    async def recover():
        async def continue_work():
            return await routes._advance_employee_work(
                executor, run_id, llm=None, max_rounds=1,
            )

        return await executor._recover_accepted_evidence(run_id, continue_work=continue_work)

    first_recovery = asyncio.run(recover())
    assert first_recovery["rounds"][0]["decision"] == "clarify"
    gap, = open_unresolved_questions(route_env["lifecycle"].get_task(run_id))
    assert gap["question"] == question_text
    assert asyncio.run(recover()) is None
    assert len(adaptation_calls) == 1
    assert search.await_count == 1


@pytest.mark.parametrize(("opted_in", "publisher"), [
    (False, "example.org"),
    (True, "https://example.org"),
    (True, "files.internal"),
])
def test_publisher_scope_requires_opt_in_and_a_public_domain(
        route_env, monkeypatch, opted_in, publisher):
    search = _mock_search(monkeypatch)
    response = route_env["client"].post("/api/assignments/from-objective", json=_body(
        use_model=False, request_public_terms=opted_in,
        public_search_publisher_domain=publisher,
    ))
    assert response.status_code == 422, response.text
    assert _goal_run_count(route_env) == 0
    search.assert_not_awaited()
