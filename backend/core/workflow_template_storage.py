"""Low-level filesystem primitives shared by workflow-template storage paths.

These helpers intentionally depend only on the standard library so both the
template manager and the verified write service can reuse the same path
validation, locking and atomic replacement behaviour without importing each
other.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional

_SAFE_TEMPLATE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _safe_template_id(template_id: str) -> Optional[str]:
    value = str(template_id or "").strip()
    if not _SAFE_TEMPLATE_ID_RE.fullmatch(value):
        return None
    return value


def _template_path(directory: Path, template_id: str) -> Optional[Path]:
    safe = _safe_template_id(template_id)
    if safe is None:
        return None
    return directory / f"{safe}.json"


def _template_bytes(payload: Dict[str, Any]) -> bytes:
    return (json.dumps(payload, indent=2, default=str) + "\n").encode(
        "utf-8")


def _read_payload(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None or not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return None
        return data
    except Exception:  # noqa: BLE001 — unreadable is not a valid payload
        return None


@contextmanager
def _template_lock(directory: Path, template_id: str):
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / f".{template_id}.lock"
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_replace(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
