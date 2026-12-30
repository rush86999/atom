# -*- coding: utf-8 -*-
"""Target-set resolution + comparison planning (2026-09-30).

Owner directive after the 'check the other machinery' incident: the app
mistook "related to the previous task" for "repeat the previous task."
The regression must assert WHICH items were investigated and WHAT
comparison occurred — not merely that the turn entered the research
lane. Fixtures are synthetic and domain-independent (house style): the
incident's eight-machine quote shape is rebuilt with abstract labels.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TESTING", "1")

import pytest

T8 = ["M-1", "M-2", "M-3", "M-4", "M-5", "M-6", "M-7", "M-8"]
INCIDENT = ("check the other machinery from price list and verify if "
            "any pricing needs to be updated from latest pricing data")


class TestContrastiveDetection:
    def test_incident_shape_is_detected(self):
        from core.target_set_resolution import detect_contrastive_reference

        got = detect_contrastive_reference(INCIDENT)
        assert got is not None and got["marker"] == "other"

    def test_generic_contrastive_family(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text in ("update the rest of the machines",
                     "check the remaining parts",
                     "everything except the M-1",
                     "all rows besides M-2 and M-3"):
            assert detect_contrastive_reference(text) is not None, text

    def test_non_contrastive_shapes_stay_out(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text in ("check those results again",
                     "find M-1 in the workbook",
                     "show me the alpha sheet",
                     "research quantum physics"):
            assert detect_contrastive_reference(text) is None, text

    def test_negated_other_phrases_are_not_contrastive(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text in (
            "Prepare 3 CLEAN-VISIT visits. No freight or other fees. "
            "Draft a reply.",
            "No other work.",
            "Submit the form without any other attachments.",
            "Do not add other charges.",
            "There is no parking or other charges.",
            "No rush",
        ):
            assert detect_contrastive_reference(text) is None, text

    def test_contracted_negations_are_not_contrastive(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text in (
            "Don't add other charges.",
            "We don't need other options.",
            "The form doesn't include other fields.",
            "They didn't request other items.",
            "Won't accept other terms.",
            "Wouldn't cover other costs.",
            "Couldn't find other records.",
            "Shouldn't list other names.",
            "Can't include other attachments.",
            "Cannot add other charges.",
            "Mustn't leave other items.",
            "Don’t add other charges.",
        ):
            assert detect_contrastive_reference(text) is None, text

    def test_negated_other_does_not_hide_a_later_contrast(self):
        from core.target_set_resolution import detect_contrastive_reference

        got = detect_contrastive_reference(
            "No other work. Check the other machines.")
        assert got == {
            "marker": "other",
            "category": "machines",
            "excluded_text": "",
        }

    def test_no_freight_or_other_fees_does_not_hide_a_positive_check(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text, category in (
            ("No freight or other fees. Check the other machines.",
             "machines"),
            ("No freight or other fees; check the other items.", "items"),
        ):
            assert detect_contrastive_reference(text) == {
                "marker": "other",
                "category": category,
                "excluded_text": "",
            }

    def test_negated_excl2_other_marker_is_not_an_exclusion(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text in (
            "Submit the form without the other fees.",
            "Use these items and not the other ones.",
        ):
            assert detect_contrastive_reference(text) is None, text

        got = detect_contrastive_reference(
            "Submit the form without the other fees. Check the other machines.")
        assert got == {
            "marker": "other",
            "category": "machines",
            "excluded_text": "",
        }

    def test_true_explicit_exclusions_are_kept(self):
        from core.target_set_resolution import detect_contrastive_reference

        got = detect_contrastive_reference("check the machines without the M-1")
        assert got == {
            "marker": "except",
            "category": "",
            "excluded_text": "the M-1",
        }
        got = detect_contrastive_reference("everything except M-1")
        assert got == {
            "marker": "except",
            "category": "",
            "excluded_text": "M-1",
        }

    def test_negated_omission_verbs_keep_contrastive_request(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text, category in (
            ("Do not skip the other machines.", "machines"),
            ("Do not ignore remaining records.", "records"),
            ("Do not omit the other charges.", "charges"),
            ("Do not exclude the other items.", "items"),
            ("Do not forget the other records.", "records"),
            ("Don't skip the other machines.", "machines"),
        ):
            assert detect_contrastive_reference(text) == {
                "marker": "other",
                "category": category,
                "excluded_text": "",
            }, text

    def test_skipped_negated_other_advances_past_its_marker(self):
        from core.target_set_resolution import detect_contrastive_reference

        assert detect_contrastive_reference(
            "Do not add any of the other charges.") is None
        assert detect_contrastive_reference(
            "Do not add any of the other charges. Check the other machines."
        ) == {
            "marker": "other",
            "category": "machines",
            "excluded_text": "",
        }
        assert detect_contrastive_reference(
            "Do not add any of the other charges and check the other machines"
        ) == {
            "marker": "other",
            "category": "machines",
            "excluded_text": "",
        }

    def test_no_x_or_other_is_capped_at_six_words(self):
        from core.target_set_resolution import detect_contrastive_reference

        assert detect_contrastive_reference(
            "No a b c d e f or other fees.") is None
        got = detect_contrastive_reference(
            "No a b c d e f g or other fees.")
        assert got is not None
        assert got["marker"] == "other"
        assert got["category"] == "fees"

    def test_negation_scope_is_bounded_and_word_safe(self):
        from core.target_set_resolution import detect_contrastive_reference

        got = detect_contrastive_reference(
            "No other work. " + "filler " * 30
            + "Check the other machines.")
        assert got is not None and got["category"] == "machines"

        got = detect_contrastive_reference(
            "prefix " + "a" * 154 + "no other items")
        assert got is not None and got["category"] == "items"

    def test_negation_word_does_not_hide_separate_positives(self):
        from core.target_set_resolution import detect_contrastive_reference

        for text, category in (
            ("No rush, check the other machines", "machines"),
            ("Do not wait; check the other items", "items"),
            ("Don't wait; check the other items", "items"),
        ):
            got = detect_contrastive_reference(text)
            assert got is not None, text
            assert got["marker"] == "other", text
            assert got["category"] == category, text

        got = detect_contrastive_reference("everything except M-1")
        assert got is not None
        assert got["marker"] == "except"
        assert got["excluded_text"] == "M-1"


class TestTargetSetResolution:
    def test_incident_with_draft_resolves_to_the_OTHERS(self):
        """The exact incident: draft holds 8 items, the conversation just
        served M-1. 'The other machinery' must investigate the OTHER
        SEVEN — never inherit M-1."""
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            INCIDENT, canvas_items=T8, prior_items=["M-1"],
            last_served_items=["M-1"])
        assert got["kind"] == "resolved", got
        assert got["items"] == T8[1:], got["items"]
        assert got["excluded"] == ["M-1"]

    def test_incident_without_any_list_clarifies(self):
        """A NEW conversation whose only prior item is the one being
        moved past: no 'others' exist to check — ask, never read the
        inherited item."""
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            INCIDENT, prior_items=["M-1"], last_served_items=["M-1"])
        assert got["kind"] == "clarify", got
        assert "Which items" in got["question"]

    def test_canvas_outranks_a_stale_prior_objective(self):
        """2026-10-01 live finding: a stale ledger objective (written by
        an earlier, noisier extraction) must NOT outrank the live draft
        — 'larger set wins' re-imported the old junk ('36', '22').
        With a draft list present, the draft IS the base, even when the
        prior objective is larger or disjoint."""
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery",
            canvas_items=["A-1", "A-2", "A-3"],
            prior_items=["B-1", "B-2", "B-9"])
        assert got["kind"] == "resolved", got
        assert got["origin"] == "canvas"
        assert got["items"] == ["A-1", "A-2", "A-3"]

    def test_superset_base_wins_without_asking(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery",
            canvas_items=T8, prior_items=T8[:2],
            last_served_items=["M-1"])
        assert got["kind"] == "resolved"
        assert got["origin"] == "canvas"
        assert "M-1" not in got["items"]

    def test_explicit_exclusion_is_honored(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check everything in the quote except the M-1",
            canvas_items=T8)
        assert got["kind"] == "resolved"
        assert got["items"] == T8[1:]

    def test_one_item_set_has_no_others_so_clarify(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery", canvas_items=["M-1", "M-2"],
            last_served_items=["M-1", "M-2"])
        assert got["kind"] == "clarify", got

    def test_repeated_reference_still_repeats(self):
        """Non-contrastive follow-ups keep the inheritance path — 'check
        those again' is a repeat, and must stay one."""
        from core.target_set_resolution import resolve_target_set

        assert resolve_target_set(
            "check those again", prior_items=T8)["kind"] == "none"


class TestComparisonPlanning:
    def _record(self, m1_value, m2_value=1777):
        def target(item, value, col, basis):
            return {
                "item": item, "aliases": [],
                "identity": {"status": "single", "candidates": [{
                    "ref": f"S!R1", "identity": {},
                    "values": [{"col": col, "basis": basis,
                                "kind": "number", "value": value,
                                "display": f"{value:,}"}]}]},
                "field": {},
            }
        return {
            "requested_items": ["M-1", "M-2"],
            "targets": [target("M-1", m1_value, "E1", "PRICE"),
                        target("M-2", m2_value, "C2", "List Price")],
        }

    def test_comparison_reports_changed_and_unchanged_per_item(self):
        from core.answer_presentation import compare_item_values

        got = compare_item_values(
            self._record(3254), self._record(3400))
        by_item = {i["item"]: i for i in got["items"]}
        assert by_item["M-1"]["outcome"] == "changed"
        assert by_item["M-1"]["baseline"] == "3,254 (PRICE)"
        assert by_item["M-1"]["current"] == "3,400 (PRICE)"
        assert by_item["M-2"]["outcome"] == "unchanged"

    def test_identical_records_are_all_unchanged(self):
        from core.answer_presentation import compare_item_values

        got = compare_item_values(
            self._record(3254), self._record(3254))
        assert all(i["outcome"] == "unchanged" for i in got["items"])

    def test_items_missing_on_a_side_are_stated_not_dropped(self):
        from core.answer_presentation import compare_item_values

        import copy

        base = self._record(3254)
        cur = self._record(3400)
        cur["requested_items"] = ["M-1"]
        cur["targets"] = [copy.deepcopy(base["targets"][0])]
        cur["targets"][0]["identity"]["candidates"][0]["values"][0][
            "value"] = 3400
        cur["targets"][0]["identity"]["candidates"][0]["values"][0][
            "display"] = "3,400"
        got = compare_item_values(base, cur)
        by_item = {i["item"]: i for i in got["items"]}
        assert by_item["M-1"]["outcome"] == "changed"
        assert by_item["M-2"]["outcome"] == "only_in_baseline"


class TestOrchestratorWiring:
    """The ask lane consults the resolver before the read (typed fields
    on the task; unresolved turns clarify instead of reading)."""

    def test_revised_targets_flow_to_the_read_task(self):
        """resolve_target_set's output is consumed as revised_targets —
        the seam the ask lane stamps — verified against the source the
        orchestrator executes."""
        import inspect

        import integrations.chat_orchestrator as orch

        src = inspect.getsource(orch.ChatOrchestrator.process_chat_message)
        assert "resolve_target_set" in src
        assert '"revised_targets"] = list(' in src
        # UNRESOLVED TARGET SETS MUST NOT FALL THROUGH TO A READ
        assert "clarifying, NO read ran" in src

    def test_refresh_failure_reframes_as_unable_to_verify(self):
        import inspect

        import integrations.chat_orchestrator as orch

        src = inspect.getsource(orch.ChatOrchestrator.process_chat_message)
        assert '"refresh_failed"' in src
        assert "verify against the latest" in src
        assert "possible. What the saved copy shows follows" in src

    def test_refresh_success_carries_per_item_comparison(self):
        import inspect

        import integrations.chat_orchestrator as orch

        src = inspect.getsource(orch.ChatOrchestrator.process_chat_message)
        assert "compare_item_values" in src
        assert "Compared with the earlier saved copy" in src


class TestRefreshOperativeRecheck:
    """2026-10-01 live (e2e replay): 'check the other machinery … verify if
    any pricing needs to be updated from latest pricing data' arrived
    right after the FULL set was served. 'Other' made it contrastive, the
    whole base was served, and the clarify branch answered 'which other
    items should I check?' — a question the user never asked, while their
    re-verification never ran. An explicit re-retrieval/freshness request
    over a fully-served set is a RE-CHECK of that set."""

    MACHINES = ["381", "U-22", "622", "SLE24-16", "1624", "GSL48-16"]

    def test_freshness_request_over_served_set_rechecks_it(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery from price list and verify if "
            "any pricing needs to be updated from latest pricing data",
            canvas_items=[], prior_items=list(self.MACHINES),
            last_served_items=list(self.MACHINES))
        assert got["kind"] == "resolved", got
        assert got["items"] == self.MACHINES
        assert got["origin"].endswith("_recheck")

    def test_rerun_wording_over_served_set_rechecks_it(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery again",
            canvas_items=[], prior_items=list(self.MACHINES),
            last_served_items=list(self.MACHINES))
        assert got["kind"] == "resolved", got
        assert got["items"] == self.MACHINES

    def test_plain_other_without_refresh_wording_still_clarifies(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery",
            canvas_items=[], prior_items=["381", "U-22"],
            last_served_items=["381", "U-22"])
        assert got["kind"] == "clarify", got


class TestBaseAwareExclusions:
    """2026-10-01 flagged gap: 'except 622' names a bare 3-digit code the
    item extractor deliberately drops (the canvas '36' junk rule) — but
    recognizing which KNOWN base items the user moved past is not mining:
    a word-boundary literal hit on a base item excludes it."""

    MACHINES = ["381", "U-22", "622", "SLE24-16"]

    def test_except_bare_code_excludes_it(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery except 622",
            canvas_items=[], prior_items=list(self.MACHINES),
            last_served_items=[])
        assert got["kind"] == "resolved", got
        assert got["items"] == ["381", "U-22", "SLE24-16"]

    def test_recheck_honors_except_bare_code(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "re-check the other machinery except 622 against the latest data",
            canvas_items=[], prior_items=list(self.MACHINES),
            last_served_items=list(self.MACHINES))
        assert got["kind"] == "resolved", got
        assert got["items"] == ["381", "U-22", "SLE24-16"]

    def test_named_code_in_plain_message_moves_past_it(self):
        from core.target_set_resolution import resolve_target_set

        got = resolve_target_set(
            "check the other machinery",
            canvas_items=[], prior_items=["381", "U-22", "622"],
            last_served_items=["381"])
        assert got["items"] == ["U-22", "622"]


class TestOutcomeReferencedSubsets:
    """'search email attachments for the ones not found' — the user
    points at a RESULT STATE, not at item codes."""

    def test_not_found_reference_resolves_absent_then_ambiguous(self):
        import uuid as _uuid

        from core import dialogue_state as ds
        from core.target_set_resolution import outcome_referenced_items

        cid = f"osub-{_uuid.uuid4().hex[:8]}"
        ds.append_event(ds.OBJECTIVE_SET, cid, {
            "items": ["381", "U-22", "622", "GSL24-16", "U-38"],
            "file": "f.xlsx"})
        ds.record_item_outcomes(cid, {
            "381": "found", "U-22": "found", "622": "multiple",
            "GSL24-16": "none", "U-38": "none"})
        got = outcome_referenced_items(
            "search email attachments for the ones not found", cid)
        assert got == ["GSL24-16", "U-38", "622"]  # absent in order, then ambiguous

    def test_plain_message_and_empty_ledger_fail_closed(self):
        from core.target_set_resolution import outcome_referenced_items

        assert outcome_referenced_items(
            "search the emails for quotes", "no-such-conv") == []
        assert outcome_referenced_items(
            "find U-22 in the workbook", "") == []
