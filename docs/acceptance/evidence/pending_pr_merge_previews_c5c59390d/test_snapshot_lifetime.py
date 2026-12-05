import asyncio
from hashlib import sha256
import tempfile
from pathlib import Path

import pytest

from api.assignment_routes import _snapshot_verified_deliverable, _VerifiedDeliverableResponse

@pytest.mark.parametrize("range_header,abort,status", [
    (None, False, 200),
    (b"bytes=0-1023", False, 206),
    (b"bytes=8388608-", False, 416),
    (None, True, 200),
    (b"bytes=0-1023", True, 206),
])
def test_verified_snapshot_is_removed_after_response(tmp_path, monkeypatch,
                                                        range_header, abort, status):
    temp_root = tmp_path / "snapshots"
    temp_root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp_root))
    source = tmp_path / "artifact.bin"
    content = bytes(range(256)) * 32768
    source.write_bytes(content)
    digest = sha256(content).hexdigest()
    directory = _snapshot_verified_deliverable(source, digest)
    snapshot = Path(directory.name)
    assert snapshot.is_dir()
    response = _VerifiedDeliverableResponse(directory, media_type="application/octet-stream",
                                            filename=source.name, digest=digest)
    messages = []
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(message):
        messages.append(message)
        if abort and message["type"] == "http.response.body":
            raise OSError("synthetic transport close")
    scope = {"type": "http", "method": "GET", "extensions": {},
             "headers": [] if not range_header else [(b"range", range_header)]}
    if abort:
        with pytest.raises(OSError, match="synthetic transport close"):
            asyncio.run(response(scope, receive, send))
    else:
        asyncio.run(response(scope, receive, send))
    assert messages[0]["status"] == status
    assert not snapshot.exists() and not list(temp_root.iterdir())
    if not abort and status in (200, 206):
        body = b"".join(item.get("body", b"") for item in messages[1:])
        assert body == (content if status == 200 else content[:1024])
    assert source.read_bytes() == content
