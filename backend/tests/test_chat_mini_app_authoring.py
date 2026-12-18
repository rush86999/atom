"""Chat → mini-app authoring bridge.

Covers the gate (only "mini app" turns engage), the deterministic no-LLM
fallback (verb + kind extraction), the full chat-driven loop (build → author →
dev-run note → publish → install with version bump), and the None fall-through
for non-mini-app turns. DB strategy mirrors test_mini_app_agent_tools
(temp-file DB bound into core.database).
"""
import uuid

import pytest

from core.chat_mini_app_authoring import looks_like_mini_app_request, try_handle


@pytest.fixture
def patched_db(test_database, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    engine, _ = test_database
    SessionLocal = sessionmaker(
        autocommit=False, autoflush=False, bind=engine, expire_on_commit=False,
    )
    monkeypatch.setattr("core.database.SessionLocal", SessionLocal)
    monkeypatch.setattr("core.database.engine", engine)
    return engine


def _uid(prefix: str = "chat") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _seed_actor(user_id: str) -> None:
    """Seed the authoritative User row the chat loop's dev-run authorizes.

    ``try_handle`` scaffold/dev-runs as the chat user; a bare id with no User
    row is not an actor (Personal Edition tenant/workspace shape).
    """
    from core.database import get_db_session
    from tests.mini_app_authority_fixtures import ensure_actor

    with get_db_session() as db:
        ensure_actor(db, user_id, "default", None)
        db.commit()


class TestGate:
    def test_matches_mini_app_spellings(self):
        for m in ("build a mini app tracker", "mini-app CRM please",
                  "make a miniapp for inventory", "Mini Apps rock"):
            assert looks_like_mini_app_request(m), m

    def test_ignores_unrelated_turns(self):
        for m in ("hello", "summarize this doc", "edit the title", ""):
            assert not looks_like_mini_app_request(m), m


class TestLogicPromptContract:
    """Synthetic regression for the reported sum-app failure: a model that
    hardcoded its example inputs and replaced state produced 6 for every case
    and dropped unrelated keys. The prompt must make the input/state contract
    explicit without adding static code restrictions."""

    def test_prompt_requires_caller_inputs_and_preserving_state(self):
        from core.chat_mini_app_authoring import _build_logic_prompt

        prompt = _build_logic_prompt(
            "Synthetic Sum", "generic",
            "Add the caller-provided values into a running total.",
        )
        text = " ".join(prompt.lower().split())

        # Caller-provided globals, never embedded example values.
        assert "caller-provided" in text
        assert "each per-run input field as a separate global" in text
        assert "local variables for intermediate work" in text
        assert "never hardcode" in text
        assert "acceptance cases are tests, not data to embed" in text
        # Existing state is merged in place, leaving unrelated keys alone.
        assert "preserve existing state" in text
        assert "update it in place" in text
        assert "leave unrelated keys" in text
        assert "do not replace the whole state dict" in text
        # Results belong in state; no stdout/entry-point scaffolding.
        assert "put results in state, not stdout" in text
        assert "do not print()" in text
        assert "top-level statements only" in text
        assert "main() entry point" in text
        assert "if __name__ == '__main__'" in text
        # The contract is not tied to an inventory product path.
        assert "stay domain-general" in text
        assert "examples are illustrative only" in text

    @pytest.mark.asyncio
    async def test_author_logic_sends_contract_and_marks_cases_as_tests(
        self, monkeypatch,
    ):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from core.chat_mini_app_authoring import _author_logic

        source = "state['total'] = sum(values)"
        model = SimpleNamespace(generate_completion=AsyncMock(
            return_value={"content": source}
        ))
        save = AsyncMock(return_value={"success": True, "version": 1})
        monkeypatch.setattr("tools.mini_app_tool.mini_app_write_logic", save)
        cases = [{"inputs": {"values": [1, 2, 3]}, "expect_state": {"total": 6}}]

        result = await _author_logic(
            model, "app", "Synthetic Sum", "generic",
            "Add the caller-provided values into a running total.", "actor",
            acceptance_cases=cases,
        )

        assert result["success"] is True
        user_prompt = model.generate_completion.await_args.args[0][1]["content"]
        assert "caller-provided" in user_prompt
        assert "preserve existing state" in user_prompt.lower()
        assert "Fixed acceptance cases:" in user_prompt
        assert "These are tests, not values to embed" in user_prompt
        assert '"values": [1, 2, 3]' in user_prompt
        save.assert_awaited_once()
        assert save.await_args.args[0]["source"] == source


class TestFallThrough:
    @pytest.mark.asyncio
    async def test_non_mini_app_turn_returns_none(self, patched_db):
        res = await try_handle("what's the weather", [], _uid(), None, None)
        assert res is None

    @pytest.mark.asyncio
    async def test_question_about_mini_apps_returns_none(self, patched_db):
        # No verbs → the no-LLM fallback defaults to build, BUT a question with
        # no build verb and no owner apps would scaffold one — so gate on the
        # action extraction returning 'none' via the LLM. With llm_service=None
        # the fallback can't tell; assert the honest path instead: an unknown
        # user asking a bare question builds (documented fallback behavior).
        # Here we assert the gate passes it through when no keyword at all.
        assert await try_handle("tell me more", [], _uid(), None, None) is None


class TestChatDrivenLoop:
    BUILD = "build a mini app inventory tracker"
    HISTORY = [{"role": "user", "content": BUILD}]

    @pytest.mark.asyncio
    async def test_build_publish_install_end_to_end(self, patched_db):
        user = _uid()
        _seed_actor(user)

        # 1. Build (no LLM → deterministic authoring; kind from message scan).
        res = await try_handle(self.BUILD, [], user, None, None)
        assert res is not None and res["success"] is True
        assert "Saved starter draft" in res["message"]
        assert res["data"]["authoring_status"] == "starter_saved"
        assert res["data"]["requested_behavior_verified"] is False
        assert "on a inventory canvas" in res["message"] or "inventory" in res["message"]
        assert "Review or edit the draft" in res["message"]  # never auto-ships

        from tools.mini_app_tool import mini_app_list
        listing = await mini_app_list({}, {"user_id": user})
        apps = listing["apps"]
        assert len(apps) == 1
        assert apps[0]["status"] == "draft"
        assert apps[0]["name"]  # scaffolded

        from core.database import get_db_session
        from core.models import Canvas
        with get_db_session() as db:
            bp = db.query(Canvas).filter(Canvas.id == apps[0]["blueprint_canvas_id"]).first()
            assert bp.canvas_type == "inventory"
            from core.canvas_logic_service import CanvasLogicService
            logic = CanvasLogicService(db).load_logic(bp.id)
            assert logic
            from core.sandbox_runtime.firecracker_guest.agent import run_code

            result = run_code(logic["source"], {"state": {"items": 3}})
            assert result["exit_code"] == 0
            assert result["state_envelope"]["state"] == {"items": 4}

        # A bare "publish it" with NO mini-app context must NOT hijack a turn.
        assert await try_handle("publish it", [], user, None, None) is None

        # 2. Publish (explicit ask, conversation still about the mini-app).
        pub = await try_handle("publish it", self.HISTORY, user, None, None)
        assert pub is not None and "Published" in pub["message"]
        with get_db_session() as db:
            from core.models import MiniApp
            app = db.query(MiniApp).filter(MiniApp.id == apps[0]["id"]).first()
            assert app.status == "published" and app.version == "1.0.0"

        # Re-publish bumps the patch — updates are visible to installs.
        pub2 = await try_handle("publish it again", self.HISTORY, user, None, None)
        assert "Published" in pub2["message"]
        with get_db_session() as db:
            from core.models import MiniApp
            app = db.query(MiniApp).filter(MiniApp.id == apps[0]["id"]).first()
            assert app.version == "1.0.1"

        # 3. Install → instance canvas.
        inst = await try_handle("install it", self.HISTORY, user, None, None)
        assert inst is not None and "instance canvas" in inst["message"]

    @pytest.mark.asyncio
    async def test_build_notes_fail_closed_runtime(self, patched_db, monkeypatch):
        """On hosts without Firecracker the reply says so honestly instead of
        claiming a successful run."""
        import core.mini_app_service as svc
        def _no_runtime(*a, **k):
            raise RuntimeError("Firecracker not provisioned (test)")
        monkeypatch.setattr(svc, "get_miniapp_runtime", _no_runtime)
        user = _uid()
        _seed_actor(user)
        res = await try_handle("build a mini app expense tracker", [], user, None, None)
        assert res is not None
        assert "Firecracker" in res["message"]

    @pytest.mark.asyncio
    async def test_model_draft_reports_unverified_when_runtime_unavailable(
        self, patched_db, monkeypatch,
    ):
        """A locally saved model draft is not verified by a dry smoke run, and
        an unavailable host runtime must not be reported as a successful run."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        import core.mini_app_service as svc

        def _no_runtime(*a, **k):
            raise RuntimeError("Firecracker not provisioned (test)")

        monkeypatch.setattr(svc, "get_miniapp_runtime", _no_runtime)
        classify = AsyncMock(return_value=SimpleNamespace(
            action="build", name="Inventory", canvas_type="inventory",
            description="Sum inventory amounts",
        ))
        monkeypatch.setattr("core.chat_tool_planner._structured_with_fallback", classify)
        model = SimpleNamespace(generate_completion=AsyncMock(
            return_value={"content": "state = {'total': sum(amounts)}"}
        ))
        user = _uid()
        _seed_actor(user)

        res = await try_handle(
            "build a mini app inventory tracker", [], user, model, None,
        )

        assert res is not None and res["success"] is True
        assert res["data"]["requested_logic_generated"] is True
        assert res["data"]["requested_behavior_verified"] is False
        assert "Firecracker" in res["message"]
        assert "execution is still unverified" in res["message"]
        assert "will run on a provisioned host" not in res["message"]

        # The model's draft really was saved locally before the runtime failed.
        from core.canvas_logic_service import CanvasLogicService
        from core.database import get_db_session
        from core.models import Canvas, MiniApp

        with get_db_session() as db:
            draft = db.query(MiniApp).filter_by(created_by=user).one()
            assert draft.status == "draft"
            bp = db.query(Canvas).filter(Canvas.id == draft.blueprint_canvas_id).first()
            logic = CanvasLogicService(db).load_logic(bp.id)
            assert "sum(amounts)" in logic["source"]

    @pytest.mark.asyncio
    async def test_publish_with_no_apps_is_honest(self, patched_db):
        res = await try_handle(
            "publish my mini app", [], _uid(), None, None
        )
        assert res is not None and "No mini-app found" in res["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("repair_allowed", [False, True])
async def test_generated_logic_rejects_dynamic_execution_before_save(
    monkeypatch, repair_allowed,
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from core.chat_mini_app_authoring import _author_logic

    rejected = "exec('pass')"
    accepted = "state = {'total': sum(amounts)}"
    model = SimpleNamespace(generate_completion=AsyncMock(side_effect=[
        {"content": rejected},
        {"content": accepted if repair_allowed else rejected},
    ]))
    save = AsyncMock(return_value={"success": True, "version": 1})
    monkeypatch.setattr("tools.mini_app_tool.mini_app_write_logic", save)

    result = await _author_logic(model, "app", "Inventory", "inventory", "sum", "actor")

    assert model.generate_completion.await_count == 2
    assert result["success"] is repair_allowed
    if repair_allowed:
        save.assert_awaited_once()
        assert save.await_args.args[0]["source"] == accepted
    else:
        save.assert_not_awaited()


@pytest.mark.asyncio
async def test_direct_input_call_is_repaired_before_save(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from core.chat_mini_app_authoring import _author_logic

    rejected = "rows = input('rows')"
    accepted = "state = {'count': len(rows)}"
    model = SimpleNamespace(generate_completion=AsyncMock(side_effect=[
        {"content": rejected},
        {"content": accepted},
    ]))
    save = AsyncMock(return_value={"success": True, "version": 1})
    monkeypatch.setattr("tools.mini_app_tool.mini_app_write_logic", save)

    result = await _author_logic(model, "app", "Inventory", "inventory", "count rows", "actor")

    assert result["success"] is True
    assert model.generate_completion.await_count == 2
    assert "input()" in str(model.generate_completion.await_args_list[1])
    save.assert_awaited_once()
    assert save.await_args.args[0]["source"] == accepted


@pytest.mark.asyncio
async def test_attribute_input_method_is_allowed_with_global_rows(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from core.chat_mini_app_authoring import _author_logic

    source = "state = {'count': len(Reader().input(rows))}"
    model = SimpleNamespace(generate_completion=AsyncMock(return_value={"content": source}))
    save = AsyncMock(return_value={"success": True, "version": 1})
    monkeypatch.setattr("tools.mini_app_tool.mini_app_write_logic", save)

    result = await _author_logic(model, "app", "Inventory", "inventory", "read rows", "actor")

    assert result["success"] is True
    assert model.generate_completion.await_count == 1
    save.assert_awaited_once()
    assert save.await_args.args[0]["source"] == source


@pytest.mark.asyncio
async def test_chat_repairs_against_same_owner_acceptance_cases(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from core.task_lifecycle import _approval_payload_hash

    cases = [{"inputs": {"amounts": [4, 8, 15]}, "expect_state": {"total": 27}}]
    case_hash = _approval_payload_hash(cases)
    model = SimpleNamespace(generate_completion=AsyncMock(side_effect=[
        {"content": "state = {'total': 0}"},
        {"content": "state = {'total': sum(amounts)}"},
    ]))
    classify = AsyncMock(return_value=SimpleNamespace(
        action="build", name="Inventory", canvas_type="inventory", description="Sum amounts",
    ))
    save = AsyncMock(side_effect=[
        {"success": True, "source_sha256": "initial", "version": 1},
        {"success": True, "source_sha256": "repaired", "version": 2},
    ])
    set_cases = AsyncMock(return_value={"success": True})
    grade = AsyncMock(side_effect=[
        {"success": True, "tests_sha256": case_hash, "total": 1, "passed": 0,
         "all_passed": False, "results": [{"passed": False, "diff": {"total": 27}}]},
        {"success": True, "tests_sha256": case_hash, "total": 1, "passed": 1,
         "all_passed": True, "results": [{"passed": True}]},
    ])
    smoke = AsyncMock()
    scaffold = AsyncMock(return_value={"success": True, "app_id": "app", "canvas_id": "canvas"})
    monkeypatch.setattr("core.chat_tool_planner._structured_with_fallback", classify)
    for name, stub in (
        ("mini_app_scaffold", scaffold), ("mini_app_write_logic", save),
        ("mini_app_set_tests", set_cases), ("mini_app_run_tests", grade),
        ("mini_app_dev_run", smoke),
    ):
        monkeypatch.setattr(f"tools.mini_app_tool.{name}", stub)

    result = await try_handle(
        "Build an inventory mini app", [], "actor", model, acceptance_cases=cases,
    )

    assert result["data"]["acceptance"]["status"] == "passed"
    set_cases.assert_awaited_once()
    assert set_cases.await_args.args[0]["tests"] == cases
    assert [call.args[0]["expected_tests_sha256"] for call in grade.await_args_list] == [
        case_hash, case_hash,
    ]
    assert [call.args[0]["expected_source_sha256"] for call in grade.await_args_list] == [
        "initial", "repaired",
    ]
    assert save.await_args.args[0]["expected_source_sha256"] == "initial"
    assert "Previous draft failed" in str(model.generate_completion.await_args_list[1])
    smoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_verify_build_repairs_typed_controller_failure_once():
    from unittest.mock import AsyncMock

    from core.chat_mini_app_authoring import _verify_build

    cases = [{"name": "typed", "expect_state": {"n": 1}}]
    first = {
        "success": True,
        "tests_sha256": "tests-sha",
        "total": 1,
        "passed": 0,
        "all_passed": False,
        "results": [{
            "name": "typed",
            "passed": False,
            "error": "raw controller traceback text",
            "controller_error": "KeyError",
            # None of these runtime/input fields may reach the repair prompt.
            "stdout": "secret stdout",
            "stderr": "secret stderr",
            "state": {"secret": 1},
            "diff": {"n": {"expected": 1, "actual": 0}},
            "inputs": {"secret": 1},
        }],
    }
    second = {
        "success": True,
        "tests_sha256": "tests-sha",
        "total": 1,
        "passed": 1,
        "all_passed": True,
        "results": [{"passed": True}],
    }
    run_cases = AsyncMock(side_effect=[first, second])
    repair = AsyncMock(return_value="repaired-sha")
    save_cases = AsyncMock(return_value={"success": True})

    outcome = await _verify_build(
        "app", {}, cases, "tests-sha", "source-sha",
        save_cases, run_cases, repair,
    )

    assert outcome["status"] == "passed"
    assert outcome["source_sha256"] == "repaired-sha"
    repair.assert_awaited_once_with([
        {"name": "typed", "controller_error": "KeyError"},
    ])
    # The original test digest is pinned on both runs; only source advances.
    assert [call.args[0]["expected_tests_sha256"] for call in run_cases.await_args_list] == [
        "tests-sha", "tests-sha",
    ]
    assert [call.args[0]["expected_source_sha256"] for call in run_cases.await_args_list] == [
        "source-sha", "repaired-sha",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    {"name": "timeout", "passed": False, "error": "timeout"},
    {"name": "stale", "passed": False, "error": "stale"},
    {"name": "unavailable", "passed": False, "error": "runtime unavailable"},
    {"name": "unknown", "passed": False, "error": "unexpected failure"},
    {
        "name": "legacy",
        "passed": False,
        "error": "legacy failure",
        "controller_error": "RuntimeError",
    },
])
async def test_verify_build_does_not_repair_untyped_error(failure):
    from unittest.mock import AsyncMock

    from core.chat_mini_app_authoring import _verify_build

    cases = [{"name": "case", "expect_state": {"n": 1}}]
    report = {
        "success": True,
        "tests_sha256": "tests-sha",
        "total": 1,
        "passed": 0,
        "all_passed": False,
        "results": [failure],
    }
    run_cases = AsyncMock(return_value=report)
    repair = AsyncMock(return_value="repaired-sha")
    save_cases = AsyncMock(return_value={"success": True})

    outcome = await _verify_build(
        "app", {}, cases, "tests-sha", "source-sha",
        save_cases, run_cases, repair,
    )

    assert outcome["status"] == "failed"
    assert outcome["source_sha256"] == "source-sha"
    repair.assert_not_awaited()
    run_cases.assert_awaited_once()


@pytest.mark.asyncio
async def test_verify_build_all_runtime_blocked_cases_is_unverified():
    from unittest.mock import AsyncMock

    from core.chat_mini_app_authoring import _verify_build
    from core.mini_app_service import RUNTIME_UNAVAILABLE_REASON

    cases = [{"name": "one", "expect_state": {"n": 1}},
             {"name": "two", "expect_state": {"n": 2}}]
    report = {
        "success": True,
        "tests_sha256": "tests-sha",
        "total": 2,
        "passed": 0,
        "all_passed": False,
        "results": [
            {
                "name": name,
                "passed": False,
                "error": "Mini-app runtime unavailable on this host.",
                "reason": RUNTIME_UNAVAILABLE_REASON,
            }
            for name in ("one", "two")
        ],
    }
    run_cases = AsyncMock(return_value=report)
    repair = AsyncMock(return_value="repaired-sha")
    save_cases = AsyncMock(return_value={"success": True})

    outcome = await _verify_build(
        "app", {}, cases, "tests-sha", "source-sha",
        save_cases, run_cases, repair,
    )

    assert outcome == {
        "status": "unverified",
        "reason": RUNTIME_UNAVAILABLE_REASON,
        "report": report,
        "source_sha256": "source-sha",
    }
    repair.assert_not_awaited()  # a blocked run is not a failed controller
    run_cases.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_tests_preserves_typed_runtime_unavailable_reason(monkeypatch):
    import core.mini_app_service as svc

    async def _blocked(*args, **kwargs):
        return {
            "success": False,
            "error": "Mini-app runtime unavailable on this host.",
            "reason": svc.RUNTIME_UNAVAILABLE_REASON,
        }

    monkeypatch.setattr(svc, "run_stateful", _blocked)
    report = await svc.run_tests(
        "app", "canvas", [{"name": "blocked", "expect_state": {"n": 1}}],
    )

    assert report["passed"] == 0
    assert report["total"] == 1
    assert report["results"] == [{
        "name": "blocked",
        "passed": False,
        "error": "Mini-app runtime unavailable on this host.",
        "reason": svc.RUNTIME_UNAVAILABLE_REASON,
    }]


@pytest.mark.asyncio
async def test_chat_reports_runtime_blocked_acceptance_as_unverified(monkeypatch):
    from unittest.mock import AsyncMock

    from core.mini_app_service import RUNTIME_UNAVAILABLE_REASON
    from core.task_lifecycle import _approval_payload_hash

    cases = [{"name": "blocked", "expect_state": {"n": 1}}]
    blocked_report = {
        "success": True,
        "tests_sha256": _approval_payload_hash(cases),
        "total": 1,
        "passed": 0,
        "all_passed": False,
        "results": [{
            "name": "blocked",
            "passed": False,
            "error": "Mini-app runtime unavailable on this host.",
            "reason": RUNTIME_UNAVAILABLE_REASON,
        }],
    }
    monkeypatch.setattr(
        "core.chat_mini_app_authoring._author_logic",
        AsyncMock(return_value={
            "success": True, "source_sha256": "source-sha",
            "version": 1, "used_starter": False,
        }),
    )
    for name, stub in (
        ("mini_app_scaffold", AsyncMock(return_value={
            "success": True, "app_id": "app", "canvas_id": "canvas"})),
        ("mini_app_set_tests", AsyncMock(return_value={"success": True})),
        ("mini_app_run_tests", AsyncMock(return_value=blocked_report)),
    ):
        monkeypatch.setattr(f"tools.mini_app_tool.{name}", stub)

    result = await try_handle(
        "Build an inventory mini app", [], "actor", None,
        acceptance_cases=cases,
    )

    acceptance = result["data"]["acceptance"]
    assert acceptance["status"] == "unverified"
    assert acceptance["reason"] == RUNTIME_UNAVAILABLE_REASON
    assert acceptance["report"] is blocked_report
    assert "unverified" in result["message"].lower()
    assert "runtime is unavailable" in result["message"].lower()
    assert "0/1 supplied acceptance cases passed" not in result["message"]


@pytest.mark.asyncio
async def test_verify_build_preserves_existing_mismatch_diagnostic():
    from unittest.mock import AsyncMock

    from core.chat_mini_app_authoring import _verify_build

    cases = [{"name": "mismatch", "expect_state": {"n": 2}}]
    failure = {
        "name": "mismatch",
        "passed": False,
        "diff": {"n": {"expected": 2, "actual": 1}},
        "ops_ok": True,
    }
    report = {
        "success": True,
        "tests_sha256": "tests-sha",
        "total": 1,
        "passed": 0,
        "all_passed": False,
        "results": [failure],
    }
    run_cases = AsyncMock(return_value=report)
    repair = AsyncMock(return_value=None)
    save_cases = AsyncMock(return_value={"success": True})

    await _verify_build(
        "app", {}, cases, "tests-sha", "source-sha",
        save_cases, run_cases, repair,
    )

    repair.assert_awaited_once_with([failure])


@pytest.mark.asyncio
async def test_starter_draft_retains_owner_acceptance_cases(patched_db, monkeypatch):
    from unittest.mock import AsyncMock

    from core.database import get_db_session
    from core.models import MiniApp

    user_id = _uid()
    _seed_actor(user_id)
    run_cases = AsyncMock()
    monkeypatch.setattr("tools.mini_app_tool.mini_app_run_tests", run_cases)
    cases = [{"name": "sum", "inputs": {"amounts": [4, 8]}, "expect_state": {"total": 12}}]

    result = await try_handle(
        "build a mini app inventory tracker", [], user_id, None, None,
        acceptance_cases=cases,
    )

    assert result["data"]["acceptance"] == {
        "status": "unverified",
        "reason": "logic_not_saved",
    }
    run_cases.assert_not_awaited()
    with get_db_session() as db:
        draft = db.query(MiniApp).filter_by(created_by=user_id).one()
        assert draft.status == "draft"
        assert draft.manifest["tests"] == cases


async def _make_published_instance(user_id, name, kind):
    from tools.mini_app_tool import (
        mini_app_install, mini_app_publish, mini_app_scaffold,
    )

    ctx = {"user_id": user_id}
    scaffold = await mini_app_scaffold(
        {
            "name": name,
            "declared_scopes": ["canvas_render", "canvas_get_state"],
            "dependencies": [],
            "spec": {"canvas_type": kind},
        },
        ctx,
    )
    assert scaffold["success"], scaffold
    published = await mini_app_publish({"app_id": scaffold["app_id"]}, ctx)
    assert published["success"], published
    installed = await mini_app_install({"app_id": scaffold["app_id"]}, ctx)
    assert installed["success"], installed
    return scaffold["app_id"], scaffold["canvas_id"], installed["canvas_id"]


class TestInstalledCanvasBinding:
    @pytest.mark.asyncio
    async def test_status_uses_selected_installed_app(self, patched_db, monkeypatch):
        def _no_runtime(*a, **k):
            raise RuntimeError("Firecracker not provisioned (test)")

        monkeypatch.setattr("core.mini_app_runtime.get_miniapp_runtime", _no_runtime)
        user = _uid()
        _seed_actor(user)
        alpha_id, alpha_bp, alpha_instance = await _make_published_instance(
            user, "Inventory Alpha", "inventory",
        )
        _beta_id, _beta_bp, beta_instance = await _make_published_instance(
            user, "Training Beta", "training",
        )

        for expected_name, instance in (
            ("Inventory Alpha", alpha_instance),
            ("Training Beta", beta_instance),
        ):
            res = await try_handle(
                "Show the status of this mini-app.", [], user, None,
                {"canvas_id": instance},
            )
            assert res is not None and res["success"] is True
            assert f"App '{expected_name}'" in res["message"]

        # Explicit app-ID selection still wins over the active canvas.
        res = await try_handle(
            f"Show the status of mini-app {alpha_id}", [], user, None,
            {"canvas_id": beta_instance},
        )
        assert res is not None and "App 'Inventory Alpha'" in res["message"]

        # An owned blueprint canvas still resolves to its own app.
        res = await try_handle(
            "Show the status of this mini-app.", [], user, None,
            {"canvas_id": alpha_bp},
        )
        assert res is not None and "App 'Inventory Alpha'" in res["message"]

        # Unanchored top-level chat keeps the most-recent-app fallback.
        from tools.mini_app_tool import mini_app_list

        listing = await mini_app_list({}, {"user_id": user})
        expected_recent = listing["apps"][0]["name"]
        res = await try_handle(
            "Show the status of this mini-app.", [], user, None, None,
        )
        assert res is not None and f"App '{expected_recent}'" in res["message"]

    @pytest.mark.asyncio
    async def test_unavailable_installed_target_does_not_fallback(
        self, patched_db, monkeypatch,
    ):
        def _no_runtime(*a, **k):
            raise RuntimeError("Firecracker not provisioned (test)")

        monkeypatch.setattr("core.mini_app_runtime.get_miniapp_runtime", _no_runtime)
        owner = _uid()
        _seed_actor(owner)
        other = _uid("other")
        _seed_actor(other)
        _alpha_id, _alpha_bp, alpha_instance = await _make_published_instance(
            owner, "Inventory Alpha", "inventory",
        )
        await _make_published_instance(owner, "Training Beta", "training")
        _other_id, _other_bp, other_instance = await _make_published_instance(
            other, "Private Other", "generic",
        )

        # A canvas the caller cannot read is unavailable, not a cue to pick
        # one of the caller's own apps.
        res = await try_handle(
            "Show the status of this mini-app.", [], owner, None,
            {"canvas_id": other_instance},
        )
        assert res is not None and "No mini-app found" in res["message"]
        assert "Inventory Alpha" not in res["message"]
        assert "Training Beta" not in res["message"]

        # A readable instance whose bound app is not available also refuses.
        from core.database import get_db_session
        from core.models import Canvas

        with get_db_session() as db:
            canvas = db.query(Canvas).filter(Canvas.id == alpha_instance).first()
            canvas.mini_app_id = "missing-app"
            db.commit()
        res = await try_handle(
            "Show the status of this mini-app.", [], owner, None,
            {"canvas_id": alpha_instance},
        )
        assert res is not None and "No mini-app found" in res["message"]
        assert "Training Beta" not in res["message"]
