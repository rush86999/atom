def is_known_non_chat_model_id(model_id: str) -> bool:
    """True when the final id component is an exact/anchored non-chat family."""
    name = str(model_id or "").rsplit("/", 1)[-1].strip().lower()
    name = name.split(":", 1)[0]
    families = (
        "text-embedding", "whisper-1", "tts-1", "dall-e", "gpt-image",
        "nomic-embed-text", "mxbai-embed", "rerank", "embed",
        "omni-moderation", "qwen3-embedding", "all-minilm", "bge-m3",
        "gpt-4o-transcribe", "gpt-4o-mini-transcribe", "gpt-4o-mini-tts",
    )
    return any(
        name == family or name.startswith(f"{family}-") for family in families)
