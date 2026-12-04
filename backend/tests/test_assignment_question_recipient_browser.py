"""Verify the existing inbox opens the original question in the served web app."""
import json
from urllib.parse import parse_qs, urlencode, urlsplit

from core.models import GoalRun, Notification
from core.task_lifecycle import open_unresolved_questions
from tests.test_assignment_launch_browser_recovery import (
    _actual_panel_recovers_original,
    pytestmark,
)
from tests.test_assignment_question_recipient import question_request, route_env


def test_member_answers_original_question_from_inbox(question_request, tmp_path, monkeypatch):
    from playwright.sync_api import expect

    env, run_id, question_id, _ = question_request
    lead = env["users"]["lead"]
    member = env["users"]["member"]
    requested_answer = "Use approved parameter 42"
    linked_query = urlencode({"run": run_id, "question": question_id})

    def qualify(creator_page, origin, open_fixture_context):
        creator_page.goto(f"{origin}/assignments?{linked_query}", wait_until="domcontentloaded")
        card = creator_page.locator(f'[id="assignment-question-{question_id}"]')
        card.get_by_label("Workspace member email").fill(member.email, timeout=60_000)
        suffix = f"/gaps/{question_id}/recipient"
        with creator_page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(suffix)) as receipt:
            card.get_by_role("button", name="Ask in app", exact=True).click()
        assert receipt.value.status == 200, receipt.value.text()
        assigned = receipt.value.json()
        assert assigned["status"] == "assigned"
        expect(card.get_by_text("Routed to a workspace member")).to_be_visible()
        assert env["current"]["user"].id == lead.id
        # Close the creator session before switching the backend fixture.
        # NextAuth reauthorizes the cookie against the current backend ID.
        creator_page.context.close()
        env["current"]["user"] = member
        context = open_fixture_context(member.id)
        session = context.request.get(f"{origin}/api/auth/session")
        assert session.ok
        assert session.json()["user"]["id"] == member.id
        page = context.new_page()
        page.goto(f"{origin}/assignments", wait_until="domcontentloaded")
        page.get_by_role("button", name="Notifications", exact=False).click(timeout=60_000)
        notification = page.get_by_role("link", name="An assignment needs your answer", exact=False)
        expected_query = {"run": [run_id], "question": [question_id]}
        expect(notification).to_have_attribute("href", f"/assignments?{linked_query}", timeout=30_000)
        notification.click()
        page.wait_for_url(
            lambda url: urlsplit(url).path == "/assignments"
            and parse_qs(urlsplit(url).query) == expected_query,
            timeout=30_000,
        )
        expect(page.locator(f'[id="assignment-question-{question_id}"]')).to_be_visible()

        question = page.locator(f'[id="assignment-question-{question_id}"]')
        question.get_by_label("Gap answer").fill(requested_answer)
        suffix = f"/gaps/{question_id}/resolve"
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(suffix)) as receipt:
            question.get_by_role("button", name="Resolve gap:", exact=False).click()
        assert receipt.value.status == 200, receipt.value.text()
        expect(question).to_have_count(0)
        page.reload(wait_until="domcontentloaded")
        expect(page.get_by_test_id("assignment-detail")).to_be_visible(timeout=30_000)
        expect(question).to_have_count(0)

        task = env["lifecycle"].get_task(run_id)
        assert not any(gap["question_id"] == question_id for gap in open_unresolved_questions(task))
        answered = next(gap for gap in task["task_revision"]["unresolved"] if gap["question_id"] == question_id)
        assert answered["resolution_value"] == requested_answer
        assert member.id in answered["resolution"]
        with env["factory"]() as db:
            assert db.query(GoalRun).count() == 1
            row, = db.query(Notification).all()
            assert row.id == assigned["notification_id"]
        assert env["calls"]["send"] == 0
        (tmp_path / "recipient-browser-result.json").write_text(json.dumps({
            "run_id": run_id,
            "question_id": question_id,
            "notification_id": assigned["notification_id"],
            "same_task_answer_persisted": True,
            "outbound_calls": 0,
            "scope": "Served Next UI and mounted SQLite API with fixture-controlled identity.",
        }, indent=2) + "\n")

    _actual_panel_recovers_original(env, tmp_path, monkeypatch, recipient_request=qualify)
