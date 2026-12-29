import pytest

from ai.nlp_engine import CommandType, NaturalLanguageEngine


def _pattern_matcher() -> NaturalLanguageEngine:
    engine = NaturalLanguageEngine.__new__(NaturalLanguageEngine)
    engine.command_patterns = engine._initialize_command_patterns()
    return engine


@pytest.mark.parametrize(
    "command",
    [
        "What if I move the launch to Friday?",
        "What happens if I delay the renewal?",
    ],
)
def test_conditional_what_if_commands_are_business_health(command):
    engine = _pattern_matcher()

    assert engine._extract_command_type(command) == CommandType.BUSINESS_HEALTH


def test_quoted_what_title_is_not_business_health():
    engine = _pattern_matcher()
    command = (
        "Prepare a draft titled What to gather before requesting a repair. "
        "Ask the mentor for company-specific intake details."
    )

    assert engine._extract_command_type(command) != CommandType.BUSINESS_HEALTH
