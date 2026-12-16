import pytest

from core.chat_tool_planner import explicit_prior_inputs_excluded


@pytest.mark.parametrize(
    "message",
    [
        "No earlier figures apply.",
        "No previous numbers apply.",
        "No earlier prices apply.",
        "Prior values do not apply.",
        "Ignore all previous amounts.",
        "Ignore previous numbers.",
        "Ignore all prior context.",
        "Do not reuse earlier figures.",
        "  No earlier figures apply.  ",
        "Ignore all prior context.\nDo not reuse earlier figures.",
        "Earlier figures don't apply.",
        "Prior values don’t apply.",
        "Disregard all earlier values!",
        "Please ignore all previous amounts.",
        "Ignore previous prices. Calculate the freight charge for this shipment. Email the total to billing.",
    ],
)
def test_direct_unquoted_discard_directives_match(message):
    assert explicit_prior_inputs_excluded(message) is True


@pytest.mark.parametrize(
    "message",
    [
        None,
        "",
        "   ",
        "No earlier figures apply?",
        "Ignore all prior context?",
        "Do not reuse earlier figures?",
        "Can you ignore all previous amounts?",
        '"No earlier figures apply."',
        "'Ignore all prior context.'",
        "“Prior values do not apply.”",
        "‘No earlier figures apply.’",
        "The note said 'Do not reuse earlier figures.'",
        "The note said ‘No earlier prices apply.’",
        'The user wrote "Ignore all previous amounts."',
        "The note says ignore all previous amounts.",
        "He said do not reuse earlier figures.",
        'Ignore "only some" previous numbers.',
        "Ignore ‘only some’ previous numbers.",
        "Ignore all previous amounts but keep the totals.",
        "Do not reuse earlier figures; retain the earlier totals.",
        "Ignore all prior context except the current request.",
        "Actually, ignore all previous amounts.",
        "Correction: no earlier figures apply.",
        "Ignore all previous amounts, and use the new ones.",
        "No earlier figures apply, so keep the current totals.",
        "If no earlier figures apply, use the defaults.",
        "Ignore previous amounts. Keep the same freight.",
        "Ignore previous amounts. Retain the earlier totals.",
        "Ignore previous amounts. Reuse the same values.",
        "Keep the earlier prices. Ignore previous amounts.",
        "Erase all previous figures.",
        "Delete all earlier numbers.",
        "Clear all prior context.",
        "The earlier figures do not apply to this quarter.",
        "Previous numbers are not relevant here.",
        "Let's discuss why earlier figures do not apply.",
        "Use no earlier figures.",
        "Ignore all previous amounts and start over.",
    ],
)
def test_non_direct_quoted_reported_or_qualified_text_does_not_match(message):
    assert explicit_prior_inputs_excluded(message) is False
