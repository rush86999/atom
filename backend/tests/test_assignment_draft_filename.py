import pytest

from api.assignment_routes import _saved_email_draft_response
from core.assignment_plan import canonical_sha256


def _draft_assignment(deliverables=None, inputs=None):
    draft = {"subject": "Hi", "body": "Line one\nLine two", "draft_only": True,
             "send_performed": False, "draft_revision": 7}
    output = {"deliverable_id": "draft-1", "kind": "email_draft",
              "status": "applied", "step_id": "draft-step",
              "artifact_revision": 7, "sha256": canonical_sha256(draft)}
    step = {"step_id": "draft-step", "adapter": "email.draft",
            "status": "applied", "result": {"draft": draft},
            "inputs": inputs or {}}
    return {"deliverables": [output, *(deliverables or [])], "steps": [step]}


def _document(path, status="applied"):
    return {"step_id": "doc-step", "kind": "document", "status": status,
            "artifact_path": path}


@pytest.mark.parametrize("inputs,docs,expected", [
    ({"reply_from_total": True, "reply_document_step": "doc-step"},
     [_document("nested/acme-0a1b2c3d.docx")], "acme-0a1b2c3d-reply.txt"),
    ({}, [], "email-draft.txt"),
    ({"reply_from_total": True, "reply_document_step": "doc-step"}, [], "email-draft.txt"),
    ({"reply_from_total": True, "reply_document_step": "doc-step"},
     [_document("a-00000001.docx"), _document("b-00000002.docx")], "email-draft.txt"),
    ({"reply_from_total": True, "reply_document_step": "doc-step"},
     [_document(None)], "email-draft.txt"),
    ({"reply_from_total": True, "reply_document_step": "doc-step"},
     [_document("acme-0a1b2c3d.docx", status="superseded")], "email-draft.txt"),
    ({"reply_from_total": True, "reply_document_step": "doc-step"},
     [_document("nested/UPPER-0a1b2c3d.docx")], "email-draft.txt"),
], ids=["paired", "ordinary", "unpaired", "ambiguous", "missing",
        "outdated", "malformed"])
def test_saved_email_draft_filename(inputs, docs, expected):
    response = _saved_email_draft_response(_draft_assignment(docs, inputs), "draft-1")
    disposition = response.headers["Content-Disposition"]
    assert "/" not in disposition and "\\" not in disposition
    assert disposition == f'attachment; filename="{expected}"'
    assert response.body == b"Subject: Hi\n\nLine one\nLine two"
