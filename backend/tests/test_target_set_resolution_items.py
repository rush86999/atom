"""Item extraction must keep identity-shaped codes that carry no digit.

A user asked Chat to quote a hyphenated, mixed-case SKU with no digit. The
workbook read received no subject: ``extract_items_from_text`` returned
``[]`` and a downstream fallback query became fields-only, so the row was
never read. Digit-bearing codes (``U-22``, ``GSL48-16``) are returned today.
"""
from __future__ import annotations

import pytest

from core.target_set_resolution import extract_items_from_text

NATURAL = ("Quote one DAKE-TEST-A from the attached price list and draft a "
           "reply for review. Leave it unsent.")


class TestDigitlessCodeIsAnItem:
    def test_natural_quote_names_the_digitless_sku(self):
        assert "DAKE-TEST-A" in extract_items_from_text(NATURAL)

    @pytest.mark.parametrize("message, code", [
        ("Prepare a review-only CAD quote before tax for one DAKE-TEST-A machinery item.", "DAKE-TEST-A"),
        ("Quote DAKE-TEST-A from the attached price list.", "DAKE-TEST-A"),
        ("DAKE-TEST-A price", "DAKE-TEST-A"),
        ("What does Acme-Reagent-Kit cost?", "Acme-Reagent-Kit"),
        ("Find item ABC-DEF in the catalog.", "ABC-DEF"),
    ])
    def test_hyphenated_code_without_digit_is_an_item(self, message, code):
        assert code in extract_items_from_text(message)

    def test_fallback_query_carries_the_subject(self):
        subjects = extract_items_from_text(NATURAL)
        assert any("DAKE-TEST-A" in s for s in subjects), subjects


class TestExistingExclusionsSurvive:
    """Rules the fix must NOT relax (the function's own live findings)."""
    @pytest.mark.parametrize("message, must_not", [
        # '36' in 'Roper Whitney 36" No. 381' is a SPECIFICATION, not an item.
        ('Find the price for the Roper Whitney 36" press brake, No. 381.', "36"),
        # '10'/'12' are pack counts, never item codes.
        ("Price the packs of 10 and cartons of 12.", "10"),
        # lowercase prose fragments are never identifiers.
        ("the official price list updated yesterday", "official"),
        # a year is not an item.
        ("Send me the 2026 price list.", "2026"),
    ])
    def test_specs_counts_prose_years_stay_out(self, message, must_not):
        assert must_not not in extract_items_from_text(message)

    @pytest.mark.parametrize("message", [
        "Please follow-up on the e-mail about the so-called delay.",
        "This is an up-to-date and well-known part.",
    ])
    def test_lowercase_hyphenated_prose_words_stay_out(self, message):
        items = extract_items_from_text(message)
        assert items == [], items

    def test_digit_bearing_controls_unchanged(self):
        assert "U-22" in extract_items_from_text("Quote one U-22 from the list.")
        assert "GSL48-16" in extract_items_from_text("Quote one GSL48-16 from the list.")
        assert "381" in extract_items_from_text(
            'Find the price for the Roper Whitney 36" press brake, No. 381.')


class TestCorrectionEdges:
    """Withheld edges found by the lead after the first patch."""

    def test_uppercase_hyphenated_filename_is_not_an_item(self):
        out = extract_items_from_text("Read PRICE-LIST-DAKE.xlsx and quote DAKE-TEST-A.")
        assert "PRICE-LIST-DAKE" not in out, out
        assert "DAKE-TEST-A" in out, out

    def test_single_letter_segments_are_not_items(self):
        assert extract_items_from_text("Rotate the A-B axis by 5 degrees.") == []

    @pytest.mark.parametrize("message, prose", [
        ("Well-Known issues aside, quote DAKE-TEST-A.", "Well-Known"),
        ("Follow-Up needed on order DAKE-TEST-A.", "Follow-Up"),
    ])
    def test_title_cased_hyphenated_prose_stays_out(self, message, prose):
        out = extract_items_from_text(message)
        assert prose not in out, out
        assert "DAKE-TEST-A" in out, out

    def test_mixed_codes_keep_text_order(self):
        assert extract_items_from_text("Quote DAKE-TEST-A and U-22 please.") == [
            "DAKE-TEST-A", "U-22"]

    @pytest.mark.parametrize("message, code", [
        ("DAKE-TEST-A price", "DAKE-TEST-A"),
        ("Find item ABC-DEF in the catalog.", "ABC-DEF"),
        ("SKU DAKE-TEST-A please", "DAKE-TEST-A"),
    ])
    def test_coverage_does_not_depend_on_extract_targets_phrasing(self, message, code):
        # extract_targets returns [] for these; the digit-less scanner must
        # still find the code.
        assert code in extract_items_from_text(message)
