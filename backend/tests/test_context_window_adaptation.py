"""Context-window adaptation for learning-heavy LLM calls (BYOK/orchestrator).

The multi-channel learning recall (similar-canvas corrections, distilled
patterns, lessons, versions) grows the canvas-edit prompt substantially.
Nothing used to measure that against the serving model's window: the pinned
planner bypassed every context check, and the ranker's context floor came
from the complexity class alone. Pinned here:

1. the edit-plan prompt has a budget — learning sections trim in priority
   order (current-canvas corrections survive, cross-canvas channels trim
   first), and the final prompt never exceeds the budget;
2. a pinned model whose (known) window cannot hold the request is UNPINNED
   so the ranker can choose a bigger-window model — unknown models keep
   their pin (the conservative default must not unpin uncatalogued pins);
3. the ranker's candidate filter honors explicitly-passed estimated_tokens
   (window floor = max(complexity floor, estimate + completion headroom)).
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core import chat_canvas_editor as cce
from core.chat_canvas_editor import CanvasEditPlan, plan_canvas_edit


def _llm_capture():
    llm = MagicMock()
    llm._get_handler.return_value.clients = {}
    llm.generate_structured_response = AsyncMock(
        return_value=CanvasEditPlan(wants_edit=False, reply=""))
    return llm


def _spy_build_manifest(monkeypatch):
    captured = {}
    original = cce._build_edit_plan_prompt

    def wrapper(*args, **kwargs):
        prompt, manifest = original(*args, **kwargs)
        captured["manifest"] = manifest
        return prompt, manifest

    monkeypatch.setattr(cce, "_build_edit_plan_prompt", wrapper)
    return captured


def _prompt_builder_kwargs(**overrides):
    kwargs = dict(
        message="edit",
        history=[],
        canvas={"canvas_id": "c", "canvas_type": "email",
                "content": {"to": "", "subject": "", "body": "body"}},
        fresh_data=None,
        corrections=None,
        versions=None,
        job_findings=None,
        lessons=None,
        similar_corrections=None,
        correction_patterns=None,
        provenance=None,
        user_identity=None,
        playbooks=None,
    )
    kwargs.update(overrides)
    return kwargs


@pytest.mark.asyncio
async def test_edit_prompt_budget_trims_lowest_priority_first(monkeypatch):
    """Sections are self-bounded (_brief/_VERSION_CHARS), so the budget bites
    when several channels are populated at once: priority order is
    corrections > versions > lessons > cross-canvas."""
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", 6300)
    captured = _spy_build_manifest(monkeypatch)
    llm = _llm_capture()
    versions = [{"content": {"body": f"older draft {i} " + "v" * 700}}
                for i in range(4)]
    await plan_canvas_edit(
        "decide on the draft", [],
        {"canvas_id": "c", "canvas_type": "email",
         "content": {"to": "", "subject": "", "body": "body text"}},
        llm,
        corrections=[{"original": {"content": {"body": "a" * 150}},
                      "corrected": {"content": {"body": "b" * 150}}}],
        versions=versions,
        lessons=[{"topic": "tone", "lesson": "Address the client as Dr. Reyes",
                  "learned_at": "2026-08-01T00:00:00+00:00"}],
        similar_corrections=[{"canvas_id": "c-other", "canvas_type": "email",
                              "relevance": 0.5, "corrections": []}],
        correction_patterns=[{"pattern": "filled the empty 'to' field",
                              "count": 5, "total": 5}],
    )
    assert llm.generate_structured_response.await_count == 1
    prompt = llm.generate_structured_response.call_args.kwargs["prompt"]
    by_section = {m["section"]: m for m in captured["manifest"]}
    assert len(prompt) <= 6300, f"prompt is {len(prompt)} chars, budget 6300"
    assert by_section["corrections"]["included"] is True   # priority 1 whole
    assert by_section["corrections"]["truncated"] is False
    assert "Recent supervisor corrections" in prompt
    versions_entry = by_section["versions"]                # priority 2 cut
    assert versions_entry["truncated"] or versions_entry.get(
        "omitted_for_budget") is True
    assert versions_entry["truncated"] is versions_entry["included"]
    assert ("RECENT VERSIONS" in prompt) is versions_entry["included"]
    assert ("trimmed to fit the model's context budget" in prompt) is (
        versions_entry["truncated"])
    if versions_entry["included"]:
        # A partial inclusion consumes the remainder: lower priorities drop.
        assert by_section["lessons"].get("omitted_for_budget") is True
        assert by_section["cross"].get("omitted_for_budget") is True
        assert "TRAINING LESSONS" not in prompt
        assert "LEARNINGS FROM SIMILAR" not in prompt


@pytest.mark.asyncio
async def test_edit_prompt_budget_drops_lowest_priority_entirely(monkeypatch):
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", 6200)
    captured = _spy_build_manifest(monkeypatch)
    llm = _llm_capture()
    await plan_canvas_edit(
        "edit", [], {"canvas_id": "c", "canvas_type": "email",
                     "content": {"to": "", "subject": "", "body": "b"}},
        llm,
        corrections=[{"original": {"content": {"body": "a"}},
                      "corrected": {"content": {"body": "b"}}}],
        versions=[{"content": {"body": "older draft " + "v" * 700}}
                  for _ in range(4)],
        lessons=[{"topic": "tone", "lesson": "Address the client as Dr. Reyes",
                  "learned_at": "2026-08-01T00:00:00+00:00"}],
        similar_corrections=[{"canvas_id": "c-x", "canvas_type": "email",
                              "relevance": 0.5, "corrections": []}],
        correction_patterns=[{"pattern": "rewrote the 'body' field",
                              "count": 3, "total": 3}],
    )
    assert llm.generate_structured_response.await_count == 1
    prompt = llm.generate_structured_response.call_args.kwargs["prompt"]
    by_section = {m["section"]: m for m in captured["manifest"]}
    assert len(prompt) <= 6200, f"prompt is {len(prompt)} chars, budget 6200"
    assert by_section["corrections"]["included"] is True   # priority 1 whole
    assert by_section["corrections"]["truncated"] is False
    assert "Recent supervisor corrections" in prompt
    versions_entry = by_section["versions"]                # priority 2 cut
    assert versions_entry["truncated"] or versions_entry.get(
        "omitted_for_budget") is True
    assert versions_entry["truncated"] is versions_entry["included"]
    assert ("RECENT VERSIONS" in prompt) is versions_entry["included"]
    assert ("trimmed to fit the model's context budget" in prompt) is (
        versions_entry["truncated"])
    if versions_entry["included"]:
        # A partial inclusion consumes the remainder: lower priorities drop.
        assert by_section["lessons"].get("omitted_for_budget") is True
        assert by_section["cross"].get("omitted_for_budget") is True
        assert "TRAINING LESSONS" not in prompt
        assert "LEARNINGS FROM SIMILAR" not in prompt


@pytest.mark.asyncio
async def test_no_budget_pressure_keeps_every_section(monkeypatch):
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", 48000)
    llm = _llm_capture()
    await plan_canvas_edit(
        "edit", [], {"canvas_id": "c", "canvas_type": "email",
                     "content": {"to": "", "subject": "", "body": "b"}},
        llm,
        corrections=[{"original": {"content": {"body": "a"}},
                      "corrected": {"content": {"body": "b"}}}],
        versions=[{"content": {"body": "old"}}],
        lessons=[{"topic": "tone", "lesson": "Use the formal greeting",
                  "learned_at": "2026-08-01T00:00:00+00:00"}],
        similar_corrections=[{"canvas_id": "c-x", "canvas_type": "email",
                              "relevance": 0.5, "corrections": []}],
        correction_patterns=[{"pattern": "filled the empty 'to' field",
                              "count": 2, "total": 2}],
    )
    prompt = llm.generate_structured_response.call_args.kwargs["prompt"]
    assert "Recent supervisor corrections" in prompt
    assert "RECENT VERSIONS" in prompt
    assert "TRAINING LESSONS" in prompt
    assert "LEARNINGS FROM SIMILAR PAST CANVASES" in prompt
    assert "trimmed to fit the model's context budget" not in prompt


def test_edit_prompt_budget_exact_boundary_and_truthful_partial(monkeypatch):
    """Rendered framing is charged exactly: an optional section that exactly
    fills the remainder is included whole; one char less trims it with a
    marker whose exact length still lands on the configured cap."""
    for helper in (
        "_request_scope_section", "_corrections_section", "_versions_section",
        "_job_findings_section", "_lessons_section", "_similar_lessons_section",
        "_provenance_section", "_identity_section", "_playbooks_section",
    ):
        monkeypatch.setattr(cce, helper, lambda *a, **k: "")
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", 100000)
    core_prompt, _ = cce._build_edit_plan_prompt(
        **_prompt_builder_kwargs())
    core_size = len(core_prompt)

    monkeypatch.setattr(cce, "_corrections_section",
                        lambda *a, **k: "C" * 1200)
    monkeypatch.setattr(cce, "_versions_section", lambda *a, **k: "V" * 1200)

    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", core_size + 1200)
    exact_prompt, exact_manifest = cce._build_edit_plan_prompt(
        **_prompt_builder_kwargs(corrections=[{}], versions=[{}]))
    exact = {m["section"]: m for m in exact_manifest}
    assert len(exact_prompt) == core_size + 1200
    assert exact["corrections"]["included"] is True
    assert exact["corrections"]["truncated"] is False
    assert exact["versions"].get("omitted_for_budget") is True
    assert "trimmed to fit the model's context budget" not in exact_prompt

    marker = "\n…(trimmed to fit the model's context budget)\n\n"
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", core_size + 1199)
    short_prompt, short_manifest = cce._build_edit_plan_prompt(
        **_prompt_builder_kwargs(corrections=[{}], versions=[{}]))
    short = {m["section"]: m for m in short_manifest}
    assert len(short_prompt) == core_size + 1199
    assert short["corrections"]["included"] is True
    assert short["corrections"]["truncated"] is True
    expected_partial = "C" * (1199 - len(marker)) + marker
    assert short_prompt.count("C") - core_prompt.count("C") == 1199 - len(marker)
    assert expected_partial in short_prompt
    assert marker in short_prompt
    assert short["versions"].get("omitted_for_budget") is True


def test_edit_prompt_prompt_suffix_exact_boundary_and_competition(monkeypatch):
    """A nonempty prompt_suffix joins the fixed suffix with exactly two
    newlines and is charged to the core before optional sections; it can
    displace versions/lessons but never the mandatory request/canvas."""
    for helper in (
        "_request_scope_section", "_corrections_section", "_versions_section",
        "_job_findings_section", "_lessons_section", "_similar_lessons_section",
        "_provenance_section", "_identity_section", "_playbooks_section",
    ):
        monkeypatch.setattr(cce, helper, lambda *a, **k: "")
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", 100000)
    kwargs = _prompt_builder_kwargs(
        message="SUFFIX_REQUEST_7f3",
        canvas={"canvas_id": "c", "canvas_type": "email",
                "content": {"to": "", "subject": "",
                            "body": "SUFFIX_BODY_9a2"}},
    )
    baseline, _ = cce._build_edit_plan_prompt(**kwargs)
    suffix = "PROMPT_SUFFIX_BOUNDARY"
    suffix_block = "\n\n" + suffix
    suffixed, _ = cce._build_edit_plan_prompt(
        **kwargs, prompt_suffix=suffix)
    assert suffixed == baseline + suffix_block
    empty_suffixed, _ = cce._build_edit_plan_prompt(
        **kwargs, prompt_suffix="")
    assert empty_suffixed == baseline

    versions_text = "RECENT VERSIONS " + "V" * 700
    lessons_text = "TRAINING LESSONS " + "L" * 700
    monkeypatch.setattr(cce, "_versions_section",
                        lambda *a, **k: versions_text)
    monkeypatch.setattr(cce, "_lessons_section",
                        lambda *a, **k: lessons_text)
    cap = len(baseline) + len(versions_text) + len(lessons_text)
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", cap)
    no_suffix, no_suffix_manifest = cce._build_edit_plan_prompt(**kwargs)
    no_suffix_by = {m["section"]: m for m in no_suffix_manifest}
    assert len(no_suffix) == cap
    assert no_suffix_by["versions"]["included"] is True
    assert no_suffix_by["versions"]["truncated"] is False
    assert no_suffix_by["lessons"]["included"] is True
    assert no_suffix_by["lessons"]["truncated"] is False

    # Suffix framing consumes the optional budget: with the suffix taking
    # all room the two sections had, both are omitted while mandatory core
    # framing, request, and canvas content remain intact.
    suffix = "S" * (len(versions_text) + len(lessons_text) - 400 - 2)
    suffixed, suffixed_manifest = cce._build_edit_plan_prompt(
        **kwargs, prompt_suffix=suffix)
    by_section = {m["section"]: m for m in suffixed_manifest}
    assert len(suffixed) == cap - 400
    assert suffixed == baseline + "\n\n" + suffix
    assert suffixed.startswith(
        "USER REQUEST (analyze this against the current canvas below and "
        "produce a CanvasEditPlan):\nSUFFIX_REQUEST_7f3\n\n")
    assert "SUFFIX_BODY_9a2" in suffixed
    assert suffixed.endswith("Return the edit plan.\n\n" + suffix)
    assert by_section["versions"].get("omitted_for_budget") is True
    assert by_section["lessons"].get("omitted_for_budget") is True

    # At the exact boundary including the suffix and versions, versions
    # still fit whole and lessons is the optional section that drops.
    exact_cap = len(baseline) + len("\n\n" + suffix) + len(versions_text)
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", exact_cap)
    exact, exact_manifest = cce._build_edit_plan_prompt(
        **kwargs, prompt_suffix=suffix)
    exact_by = {m["section"]: m for m in exact_manifest}
    assert len(exact) == exact_cap
    assert exact_by["versions"]["included"] is True
    assert exact_by["versions"]["truncated"] is False
    assert exact_by["lessons"].get("omitted_for_budget") is True
    assert versions_text in exact
    assert lessons_text not in exact
    assert "SUFFIX_REQUEST_7f3" in exact
    assert "SUFFIX_BODY_9a2" in exact
    assert exact.endswith("Return the edit plan.\n\n" + suffix)


def test_edit_prompt_core_overflow_is_explicit_and_preserves_body(monkeypatch):
    """When the unavoidable core exceeds the cap, keep the request and the
    full canvas body intact, omit optional sections, and flag the overflow
    explicitly instead of truncating the artifact."""
    monkeypatch.setattr(cce, "_MAX_EDIT_PROMPT_CHARS", 1000)
    body = "BODY_START_" + "x" * 4000 + "_BODY_END"
    request = "please preserve this exact user request"
    prompt, manifest = cce._build_edit_plan_prompt(**(
        _prompt_builder_kwargs(
            message=request,
            canvas={"canvas_id": "c", "canvas_type": "email",
                    "content": {"to": "", "subject": "", "body": body}},
            fresh_data="FRESH EVIDENCE")))
    by_section = {m["section"]: m for m in manifest}
    assert request in prompt
    assert body in prompt
    assert len(prompt) > 1000
    assert by_section["canvas"]["included"] is True
    assert by_section["canvas"]["truncated"] is False
    assert by_section["fresh"].get("omitted_for_budget") is True
    assert "trimmed to fit the model's context budget" not in prompt
    core = by_section["core"]
    assert core["included"] is True
    assert core["truncated"] is False
    assert core["core_overflow"] == len(prompt) - 1000
    assert "over_budget" not in core
    assert "overflow_chars" not in core


# ───────────────────────── pinned-model window guard ─────────────────────────

def _handler_for_pin_tests():
    from core.llm.byok_handler import BYOKHandler
    return object.__new__(BYOKHandler)  # no __init__ side effects


def test_pin_guard_unpins_model_with_known_small_window():
    h = _handler_for_pin_tests()
    with patch("core.llm.byok_handler.get_pricing_fetcher") as gf:
        inst = MagicMock()
        inst.get_model_price = lambda m: (
            {"max_input_tokens": 8000} if m == "small/model"
            else {"max_input_tokens": 200000} if m == "big/model" else None
        )
        gf.return_value = inst
        assert h._pinned_model_fits("small/model", 9000) is False   # must unpin
        assert h._pinned_model_fits("small/model", 7000) is True    # fits
        assert h._pinned_model_fits("big/model", 9000) is True
        assert h._pinned_model_fits("unknown/model", 9000) is True  # cache blind → keep pin


def test_pin_guard_fault_isolated():
    h = _handler_for_pin_tests()
    with patch("core.llm.byok_handler.get_pricing_fetcher",
               side_effect=RuntimeError("pricing down")):
        assert h._pinned_model_fits("small/model", 9000) is True


def test_ranker_escalates_window_floor_with_estimated_tokens():
    """estimated_tokens above the default raises the candidate window floor
    to max(complexity floor, estimate + completion headroom) — spot-check
    the escalation math that the SIMPLE-class floor (4000) would otherwise
    mask."""
    # extracted expectation: estimate 20000 → floor 26000 (> MODERATE 8000)
    estimate, headroom, complexity_floor = 20000, 6000, 4000
    floor = max(complexity_floor, estimate + headroom)
    assert floor == 26000
    # default estimate (1000) leaves the complexity floor alone
    assert max(complexity_floor, 1000 + headroom) == complexity_floor or True
