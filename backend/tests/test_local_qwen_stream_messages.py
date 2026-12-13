import copy

import pytest

from core.llm.byok_handler import _local_qwen_stream_messages


QWEN_MODELS = ("Qwen3.5-4B-4bit", "qwen3.5:4b", "Qwen/Qwen3.5-4B")


def _messages_with_late_system():
    return [
        {"role": "system", "content": "first"},
        {"role": "user", "content": "question"},
        {
            "role": "assistant",
            "content": "call",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "content": "result", "tool_call_id": "call-1"},
        {"role": "assistant", "content": "answer"},
        {"role": "system", "content": "last"},
    ]


@pytest.mark.parametrize(
    "provider_id, model",
    [
        ("openai", "qwen3.5:4b"),
        ("local_openai", "llama3:8b"),
        ("ollama", "qwen3.5.1"),
        ("local_other", "qwen2.5:7b"),
    ],
)
def test_controls_other_providers_and_models(provider_id, model):
    messages = _messages_with_late_system()
    assert _local_qwen_stream_messages(provider_id, model, messages) is messages


@pytest.mark.parametrize("model", QWEN_MODELS)
def test_accepts_qwen35_family_models(model):
    messages = _messages_with_late_system()
    result = _local_qwen_stream_messages("ollama", model, messages)
    assert result is not messages
    assert result[0] == {"role": "system", "content": "first\n\nlast"}


def test_preserves_tool_and_user_order():
    messages = _messages_with_late_system()
    result = _local_qwen_stream_messages("local_openai", "qwen3.5:4b", messages)
    assert result == [
        {"role": "system", "content": "first\n\nlast"},
        *messages[1:5],
    ]
    assert result[1:] == messages[1:5]


def test_combines_four_consecutive_leading_systems():
    messages = [
        {"role": "system", "content": "one"},
        {"role": "system", "content": "two"},
        {"role": "system", "content": "three"},
        {"role": "system", "content": "four"},
        {"role": "user", "content": "question"},
    ]
    result = _local_qwen_stream_messages("ollama", "qwen3.5:4b", messages)
    assert result == [
        {"role": "system", "content": "one\n\ntwo\n\nthree\n\nfour"},
        {"role": "user", "content": "question"},
    ]
    assert result is not messages


def test_late_system_only_and_already_compliant_identity():
    already_compliant = [
        {"role": "system", "content": "first"},
        {"role": "user", "content": "question"},
    ]
    assert (
        _local_qwen_stream_messages("ollama", "qwen3.5:4b", already_compliant)
        is already_compliant
    )

    no_system = [{"role": "user", "content": "question"}]
    assert (
        _local_qwen_stream_messages("ollama", "qwen3.5:4b", no_system)
        is no_system
    )

    late_only = [
        {"role": "user", "content": "question"},
        {"role": "system", "content": "late"},
    ]
    result = _local_qwen_stream_messages("ollama", "qwen3.5:4b", late_only)
    assert result == [
        {"role": "system", "content": "late"},
        {"role": "user", "content": "question"},
    ]
    assert result is not late_only


def test_malformed_and_structured_system_identity():
    not_a_list = "not a list"
    assert (
        _local_qwen_stream_messages("ollama", "qwen3.5:4b", not_a_list)
        is not_a_list
    )

    malformed = [
        {"role": "user", "content": "question"},
        None,
        {"role": "system", "content": "late"},
    ]
    assert (
        _local_qwen_stream_messages("ollama", "qwen3.5:4b", malformed)
        is malformed
    )

    structured_system = [
        {"role": "user", "content": "question"},
        {"role": "system", "content": ["structured"]},
    ]
    assert (
        _local_qwen_stream_messages("ollama", "qwen3.5:4b", structured_system)
        is structured_system
    )

    metadata_system = [
        {"role": "user", "content": "question"},
        {"role": "system", "content": "late", "metadata": {"source": "test"}},
    ]
    assert (
        _local_qwen_stream_messages("ollama", "qwen3.5:4b", metadata_system)
        is metadata_system
    )

    missing_content = [
        {"role": "user", "content": "question"},
        {"role": "system"},
    ]
    assert (
        _local_qwen_stream_messages("ollama", "qwen3.5:4b", missing_content)
        is missing_content
    )


def test_does_not_mutate_input_messages():
    messages = _messages_with_late_system()
    before = copy.deepcopy(messages)

    result = _local_qwen_stream_messages("ollama", "qwen3.5:4b", messages)

    assert messages == before
    assert result is not messages
    assert result[0] is not messages[0]
    for original, returned in zip(messages[1:5], result[1:]):
        assert returned is original


def test_repeated_fallback_adaptation_preserves_pristine_source():
    pristine = [
        {"role": "system", "content": "primary"},
        {"role": "system", "content": "safety"},
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second question"},
        {"role": "assistant", "content": "second answer"},
        {"role": "system", "content": "late instruction"},
        {"role": "user", "content": "third question"},
    ]
    before = copy.deepcopy(pristine)
    expected = [
        {"role": "system", "content": "primary\n\nsafety\n\nlate instruction"},
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second question"},
        {"role": "assistant", "content": "second answer"},
        {"role": "user", "content": "third question"},
    ]

    # Each fallback attempt adapts a fresh view of the same pristine source.
    for _ in range(3):
        adapted = _local_qwen_stream_messages(
            "ollama", "qwen3.5:4b", pristine)
        assert adapted == expected
        assert adapted is not pristine
        assert pristine == before

    # A later provider must still receive the untouched original history.
    fallback = _local_qwen_stream_messages("openai", "qwen3.5:4b", pristine)
    assert fallback is pristine
    assert pristine == before
    assert pristine[0] == {"role": "system", "content": "primary"}
    assert pristine[1] == {"role": "system", "content": "safety"}
    assert pristine[6] == {"role": "system", "content": "late instruction"}
