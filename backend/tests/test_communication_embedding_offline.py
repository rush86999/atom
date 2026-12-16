import sys
from unittest.mock import Mock

import pytest
from integrations import atom_communication_ingestion_pipeline as pipeline

MODEL = "BAAI/bge-small-en-v1.5"
FLAGS = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")


@pytest.fixture
def manager(tmp_path, monkeypatch):
    fastembed = Mock(TextEmbedding=Mock(return_value=object()))
    monkeypatch.setitem(sys.modules, "fastembed", fastembed)
    monkeypatch.setattr(pipeline, "lancedb", Mock())
    monkeypatch.setattr(pipeline, "_get_sentence_transformer", lambda: None)
    inst = pipeline.LanceDBMemoryManager(db_path=str(tmp_path))
    for name in ("_create_connections_table", "_create_metadata_table", "_heal_duplicate_rows"):
        monkeypatch.setattr(inst, name, Mock())
    return inst, fastembed


@pytest.mark.parametrize(
    ("flag", "value", "offline"),
    [
        (None, None, False), ("HF_HUB_OFFLINE", "", False), ("HF_HUB_OFFLINE", "0", False),
        ("HF_HUB_OFFLINE", "false", False), ("TRANSFORMERS_OFFLINE", "0", False),
        ("TRANSFORMERS_OFFLINE", "false", False), ("HF_HUB_OFFLINE", "1", True),
        ("HF_HUB_OFFLINE", "true", True), ("HF_HUB_OFFLINE", "yes", True),
        ("HF_HUB_OFFLINE", "on", True), ("TRANSFORMERS_OFFLINE", "1", True),
        ("TRANSFORMERS_OFFLINE", "true", True), ("TRANSFORMERS_OFFLINE", "yes", True),
        ("TRANSFORMERS_OFFLINE", "on", True),
    ],
)
def test_initialize_fastembed_offline_flags(manager, monkeypatch, flag, value, offline):
    inst, fastembed = manager
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)
    if flag:
        monkeypatch.setenv(flag, value)
    assert inst.initialize() is True
    fastembed.TextEmbedding.assert_called_once_with(model_name=MODEL, **({"local_files_only": True} if offline else {}))
    assert inst._fastembed is fastembed.TextEmbedding.return_value
    for name in ("_create_connections_table", "_create_metadata_table", "_heal_duplicate_rows"):
        getattr(inst, name).assert_called_once_with()
