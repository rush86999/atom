import pytest

import integrations.chat_orchestrator as orchestrator

CANDIDATES = [{"file_name": "plan-a.pdf", "file_id": "doc-a"},
              {"file_name": "plan-b.pdf", "file_id": "doc-b"}]
RESOLVED = {"state": "resolved", "file_id": "catalog-should-not-win",
            "file_name": "catalog-should-not-win.md"}
ACTION = ["draft an update for review"]
MISSING = ["missing-source.pdf"]

@pytest.fixture
def catalog_calls(monkeypatch):
    calls = []

    def resolve(message, workspace_id):
        calls.append((message, workspace_id))
        return dict(RESOLVED)

    monkeypatch.setattr(orchestrator, "_resolve_catalog_mention", resolve)
    return calls


def _decision(**evidence):
    refs = {"sources": []}
    if evidence:
        refs["continuation_evidence"] = evidence
    return {"references": refs}


def _verdict(identity):
    key = "candidates" if identity["state"] == "ambiguous" else "names"
    return {"state": identity["state"],
            "reason": identity.get("unresolved_reason"),
            key: identity[key]}


@pytest.mark.parametrize(
    ("message", "decision", "identity", "kind_only"),
    [
        pytest.param(
            "Read URL and draft an update for review",
            _decision(state="unresolved", unresolved_reason="additional_action",
                      names=ACTION),
            {"state": "unresolved", "names": ACTION,
             "unresolved_reason": "additional_action"},
            False, id="additional-action",
        ),
        pytest.param(
            "Compare the missing source document",
            _decision(state="unresolved", unresolved_reason="no_catalog_match",
                      names=MISSING),
            {"state": "unresolved", "names": MISSING},
            False, id="unresolved-document",
        ),
        pytest.param(
            "Read the source document",
            _decision(state="ambiguous", candidates=CANDIDATES),
            {"state": "ambiguous", "candidates": CANDIDATES},
            False, id="ambiguous",
        ),
        pytest.param(
            "Review the uploaded release smoke record",
            _decision(), RESOLVED, True, id="kind-only-catalog",
        ),
    ],
)
def test_evidence_requirements(
    catalog_calls, message, decision, identity, kind_only
):
    requirement = orchestrator._build_evidence_requirement(
        decision, message, not kind_only, workspace_id="ws-1"
    )
    assert requirement["required"] is True
    assert requirement["sources"] == (["document"] if kind_only else [])
    assert requirement["identity"] == identity
    if "unresolved_reason" not in identity:
        assert "unresolved_reason" not in requirement["identity"]
    assert catalog_calls == ([(message, "ws-1")] if kind_only else [])
    if kind_only:
        assert requirement["file"] == {
            "file_name": "catalog-should-not-win.md",
            "resource_id": "catalog-should-not-win",
        }

    execution_id = "exec-test"
    verdict = orchestrator._context_backed_fulfillment(
        {f"_evidence_requirement_{execution_id}": requirement},
        execution_id, "ws-1",
    )
    if identity["state"] == "resolved":
        assert verdict is None
    else:
        assert verdict == _verdict(identity)
