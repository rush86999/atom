import pytest

from integrations.chat_orchestrator import _prior_user_context_for_verification


PRIOR_MESSAGE = "Plan 24 guests with 6 seats at each table."
REFERENCE_MESSAGE = "Correct that to 25 guests with the same table size."
RESET_MESSAGE = "Separate unrelated request. No earlier figures apply. Plan 30 guests."
UNRELATED_MESSAGE = "Plan 30 guests with 6 seats at each table."


def paired_row(user_text, assistant_text="Use 4 tables with 6 seats each.", **extra):
    row = {
        "message": user_text,
        "response": {"message": assistant_text},
        "error": False,
    }
    row.update(extra)
    return row


def test_actual_paired_format_returns_only_stripped_prior_user_text():
    assistant_text = "Use 4 tables with 6 seats each."
    history = [paired_row(f"  {PRIOR_MESSAGE}  ", assistant_text)]

    result = _prior_user_context_for_verification(REFERENCE_MESSAGE, history)

    assert isinstance(result, str)
    assert result == PRIOR_MESSAGE
    assert assistant_text not in result


def test_explicit_reset_message_gets_no_prior_user_context():
    history = [paired_row(PRIOR_MESSAGE)]

    assert _prior_user_context_for_verification(RESET_MESSAGE, history) is None


def test_unrelated_message_gets_no_prior_user_context():
    history = [paired_row(PRIOR_MESSAGE)]

    assert _prior_user_context_for_verification(UNRELATED_MESSAGE, history) is None


def test_skips_assistant_only_and_explicit_assistant_rows_without_leaking_assistant_text():
    history = [
        paired_row(PRIOR_MESSAGE),
        {
            "message": "",
            "response": {"message": "Assistant-only frontend history text."},
        },
        paired_row(
            "Assistant row with nonempty message.",
            role="assistant",
        ),
    ]

    result = _prior_user_context_for_verification(REFERENCE_MESSAGE, history)

    assert result == PRIOR_MESSAGE


def test_only_assistant_rows_returns_none():
    history = [
        {"message": "", "response": {"message": "Assistant-only history."}, "error": False},
        paired_row("Assistant message.", role="assistant"),
    ]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None


@pytest.mark.parametrize(
    "malformed_row",
    [
        "not-a-row",
        None,
        {"response": {"message": "Missing user message."}, "error": False},
        {"message": 123, "response": {"message": "Non-string user message."}, "error": False},
    ],
)
def test_malformed_row_stops_without_searching_older_rows(malformed_row):
    history = [paired_row(PRIOR_MESSAGE), malformed_row]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None


def test_non_list_history_returns_none():
    history = (paired_row(PRIOR_MESSAGE),)

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None


def test_duplicate_current_message_stops_without_searching_older_rows():
    history = [
        paired_row(PRIOR_MESSAGE),
        paired_row(f"  {REFERENCE_MESSAGE}  "),
    ]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None


def test_error_row_stops_without_searching_older_rows():
    history = [
        paired_row(PRIOR_MESSAGE),
        paired_row("Plan 20 guests with 6 seats at each table.", error=True),
    ]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None


def test_nonuser_role_stops_without_searching_older_rows():
    history = [
        paired_row(PRIOR_MESSAGE),
        paired_row("System-provided guest count.", role="system"),
    ]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None


def test_oversized_row_stops_without_searching_older_rows():
    history = [
        paired_row(PRIOR_MESSAGE),
        paired_row("x" * 1501),
    ]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None


def test_exactly_1500_characters_is_accepted():
    prior_text = "x" * 1500
    history = [paired_row(prior_text)]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) == prior_text


def test_only_last_six_history_rows_are_searched():
    history = [paired_row(PRIOR_MESSAGE)] + [
        {"message": "", "response": {"message": f"Assistant-only row {index}."}}
        for index in range(6)
    ]

    assert _prior_user_context_for_verification(REFERENCE_MESSAGE, history) is None
