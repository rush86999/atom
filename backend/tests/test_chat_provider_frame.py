"""Standalone tests for the provider-failure stream frame helper."""

from integrations.chat_orchestrator import (
    _BUSY_STREAM_ERROR_TEXT,
    _PROVIDER_FAILURE_STREAM_ERROR_TEXT,
    _provider_failure_frame_response,
)


EXPECTED_FAILURE_RESPONSE = {
    "success": False,
    "content": (
        "The available models could not complete this reply. "
        "Please try again."
    ),
    "model": None,
    "provider": None,
    "provider_stream_failed": True,
}


def test_exact_provider_failure_frame_matches():
    assert (
        _provider_failure_frame_response(_PROVIDER_FAILURE_STREAM_ERROR_TEXT)
        == EXPECTED_FAILURE_RESPONSE
    )


def test_provider_failure_frame_matches_after_whitespace_normalization():
    spaced_frame = (
        "  [Error: All LLM providers failed.\n"
        "Please check your API key configuration and try again.]  "
    )
    assert (
        _provider_failure_frame_response(spaced_frame)
        == EXPECTED_FAILURE_RESPONSE
    )


def test_nonmatching_prose_does_not_match():
    prose = (
        "The providers failed, so please check your API key configuration "
        "and try again."
    )
    assert _provider_failure_frame_response(prose) is None


def test_busy_frame_does_not_match_provider_failure_helper():
    assert _provider_failure_frame_response(_BUSY_STREAM_ERROR_TEXT) is None


def test_quoted_provider_failure_frame_does_not_match():
    quoted_frame = '"' + _PROVIDER_FAILURE_STREAM_ERROR_TEXT + '"'
    assert _provider_failure_frame_response(quoted_frame) is None


def test_empty_text_does_not_match():
    assert _provider_failure_frame_response("") is None
    assert _provider_failure_frame_response(None) is None
