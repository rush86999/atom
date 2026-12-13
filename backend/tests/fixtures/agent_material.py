from unittest.mock import MagicMock

import pytest


_REVIEWED_SHA256 = "a" * 64
_EFFECTIVE_SHA256 = "b" * 64


@pytest.fixture
def approved_material(monkeypatch):
    """Install a fake approved-material loader for approved unit tests."""

    def _load_approved_material(action_id, **kwargs):
        return {
            "ok": True,
            "action_id": action_id,
            "effective_params": kwargs["reviewed_params"],
            "reviewed_sha256": _REVIEWED_SHA256,
            "effective_sha256": _EFFECTIVE_SHA256,
            "approved_by": "reviewer",
        }

    loader = MagicMock(side_effect=_load_approved_material)
    monkeypatch.setattr(
        "core.approved_action_material.load_approved_material",
        loader,
    )
    return loader
