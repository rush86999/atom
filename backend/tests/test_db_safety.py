"""db_safety: storage-conscious snapshots + Lance version cleanup.

The box runs tight on disk (2026-09-04), so the safety net itself must not
become the storage problem: snapshots are gzipped, pruned per-label, skipped
under TESTING, and skip entirely when free space is under the floor.
"""
import gzip
import os
import sqlite3
import types

import pytest

from core import db_safety


@pytest.fixture()
def scratch_db(tmp_path, monkeypatch):
    """A tiny live-DB stand-in + isolated backup dir."""
    monkeypatch.setattr(db_safety, "_BACKUP_DIR", str(tmp_path / "backups"))
    db = tmp_path / "atom.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE users (id TEXT)")
    con.execute("INSERT INTO users VALUES ('u-1')")
    con.commit()
    con.close()
    monkeypatch.setattr(db_safety, "live_db_path", lambda: str(db))
    monkeypatch.delenv("TESTING", raising=False)
    return db


def test_snapshot_is_gzipped_and_restores_a_valid_db(scratch_db):
    dest = db_safety.snapshot_db("cycle")
    assert dest and dest.endswith(".db.gz")
    raw = dest + ".restored"
    with gzip.open(dest, "rb") as fin, open(raw, "wb") as fout:
        fout.write(fin.read())
    con = sqlite3.connect(raw)
    assert con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    con.close()
    os.remove(raw)


def test_snapshot_prunes_per_label_keep(scratch_db):
    for i in range(4):
        old = os.path.join(db_safety._BACKUP_DIR, f"atom-cycle-2026010{i}-000000.db.gz")
        os.makedirs(db_safety._BACKUP_DIR, exist_ok=True)
        with open(old, "wb") as f:
            f.write(b"stale")
    dest = db_safety.snapshot_db("cycle", keep=2)
    kept = sorted(f for f in os.listdir(db_safety._BACKUP_DIR) if f.endswith(".db.gz"))
    assert len(kept) == 2
    assert os.path.basename(dest) == kept[-1]  # newest survives


def test_snapshot_skips_under_testing(scratch_db, monkeypatch):
    monkeypatch.setenv("TESTING", "1")
    assert db_safety.snapshot_db("cycle") is None
    assert not os.path.exists(db_safety._BACKUP_DIR)


def test_snapshot_skips_when_disk_below_floor(scratch_db, monkeypatch):
    monkeypatch.setenv("ATOM_DB_SNAPSHOT_MIN_FREE_MB", "999999999")
    assert db_safety.snapshot_db("cycle") is None
    assert not os.path.exists(db_safety._BACKUP_DIR)


def test_lance_cleanup_walks_every_workspace_table(tmp_path, monkeypatch):
    monkeypatch.delenv("TESTING", raising=False)
    root = tmp_path / "atom_memory"
    for rel in ("default/documents.lance", "default/atom_communications.lance",
                "shared/t1.lance"):
        (root / rel / "_versions").mkdir(parents=True)
    calls = []

    fake_table = types.SimpleNamespace(
        cleanup_old_versions=lambda **kw: calls.append(kw))
    fake_lancedb = types.SimpleNamespace(
        connect=lambda parent: types.SimpleNamespace(
            open_table=lambda table: calls.append((parent, table)) or fake_table))

    import sys
    monkeypatch.setitem(sys.modules, "lancedb", fake_lancedb)
    summary = db_safety.lance_version_cleanup_step(retention_hours=24, root=str(root))

    assert summary["cleaned"] == 3
    assert summary["errors"] == 0
    assert {c[1] for c in calls if isinstance(c, tuple)} == {
        "documents", "atom_communications", "t1"}
    assert all("older_than" in kw for kw in calls if isinstance(kw, dict))


def test_lance_cleanup_survives_missing_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("TESTING", raising=False)
    summary = db_safety.lance_version_cleanup_step(root=str(tmp_path / "nope"))
    assert summary["cleaned"] == 0
    assert summary.get("reason") == "no_atom_memory_dir"


def test_lance_cleanup_isolated_env_root_isolation(tmp_path, monkeypatch):
    import json
    import sys
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.delenv("LANCEDB_URI_BASE", raising=False)
    monkeypatch.setenv("LANCEDB_URI", "relative-db")
    resolved = str(tmp_path / "env_db")
    seen = []

    handler = types.ModuleType("core.lancedb_handler")
    def resolve(path):
        seen.append(path)
        return resolved
    handler._resolve_local_db_path = resolve
    core = types.ModuleType("core")
    core.__path__ = []
    core.lancedb_handler = handler
    monkeypatch.setitem(sys.modules, "core", core)
    monkeypatch.setitem(sys.modules, "core.lancedb_handler", handler)

    calls = []
    marker = db_safety._LANCE_CLEANUP_SUMMARY_MARKER
    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return types.SimpleNamespace(
            returncode=0,
            stdout=marker + '{"tables": 2, "cleaned": 2, "errors": 0}\n',
            stderr="",
        )
    monkeypatch.setattr(db_safety.subprocess, "run", fake_run)
    before = dict(os.environ)
    result = db_safety.lance_version_cleanup_isolated_step(retention_hours=12)
    assert result == {"tables": 2, "cleaned": 2, "errors": 0}
    assert seen == ["relative-db"]
    assert dict(os.environ) == before
    assert len(calls) == 1
    cmd, _ = calls[0]
    assert json.loads(cmd[3]) == 12
    assert json.loads(cmd[4]) == resolved


def test_lance_cleanup_isolated_absolute_env_root_avoids_handler(tmp_path, monkeypatch):
    import json
    import sys
    monkeypatch.delenv("TESTING", raising=False)
    base = str(tmp_path / "base_db")
    monkeypatch.setenv("LANCEDB_URI_BASE", base)
    monkeypatch.setenv("LANCEDB_URI", "relative-ignored")
    monkeypatch.setitem(sys.modules, "core.lancedb_handler", None)
    calls = []
    marker = db_safety._LANCE_CLEANUP_SUMMARY_MARKER
    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return types.SimpleNamespace(
            returncode=0,
            stdout=marker + '{"tables": 0, "cleaned": 0, "errors": 0}\n',
            stderr="",
        )
    monkeypatch.setattr(db_safety.subprocess, "run", fake_run)
    result = db_safety.lance_version_cleanup_isolated_step()
    assert result == {"tables": 0, "cleaned": 0, "errors": 0}
    assert json.loads(calls[0][4]) == base


def test_lance_cleanup_isolated_skips_remote_uri_and_filesystem_root(monkeypatch):
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.delenv("LANCEDB_URI", raising=False)
    monkeypatch.setattr(db_safety.subprocess, "run",
                        lambda *a, **k: pytest.fail("child launched"))
    for uri, reason in (("s3://bucket/db", "remote_uri"), ("/", "filesystem_root")):
        monkeypatch.setenv("LANCEDB_URI_BASE", uri)
        result = db_safety.lance_version_cleanup_isolated_step()
        assert result == {
            "tables": 0, "cleaned": 0, "errors": 0, "reason": reason}


def test_lance_cleanup_isolated_skips_blank_env(monkeypatch):
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.setattr(db_safety.subprocess, "run",
                        lambda *a, **k: pytest.fail("child launched"))
    for name, other in (("LANCEDB_URI_BASE", "LANCEDB_URI"),
                        ("LANCEDB_URI", "LANCEDB_URI_BASE")):
        monkeypatch.setenv(name, "   ")
        monkeypatch.delenv(other, raising=False)
        result = db_safety.lance_version_cleanup_isolated_step()
        assert result == {
            "tables": 0, "cleaned": 0, "errors": 0, "reason": "blank_uri"}


def test_lance_cleanup_isolated_skips_explicit_root_slash_and_root_symlink(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.setattr(db_safety.subprocess, "run",
                        lambda *a, **k: pytest.fail("child launched"))
    result = db_safety.lance_version_cleanup_isolated_step(root="/")
    assert result == {
        "tables": 0, "cleaned": 0, "errors": 0, "reason": "filesystem_root"}
    link = tmp_path / "root_link"
    link.symlink_to("/")
    result = db_safety.lance_version_cleanup_isolated_step(root=str(link))
    assert result == {
        "tables": 0, "cleaned": 0, "errors": 0, "reason": "filesystem_root"}


def test_lance_cleanup_isolated_child_success_parses_last_summary(tmp_path, monkeypatch):
    import json
    import sys
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.setenv("LANCEDB_URI_BASE", "s3://ignored-when-root-explicit")
    marker = db_safety._LANCE_CLEANUP_SUMMARY_MARKER
    stdout = "\n".join([
        "native import log",
        marker + '{"tables": 9, "cleaned": 9, "errors": 0}',
        "more log",
        marker + '{"tables": 1, "cleaned": 1, "errors": 0, "reason": "done"}',
        "trailing log",
    ]) + "\n"
    calls = []
    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return types.SimpleNamespace(returncode=0, stdout=stdout, stderr="")
    monkeypatch.setattr(db_safety.subprocess, "run", fake_run)
    explicit = str(tmp_path / "explicit")
    result = db_safety.lance_version_cleanup_isolated_step(
        retention_hours=48, root=explicit)
    assert result == {
        "tables": 1, "cleaned": 1, "errors": 0, "reason": "done"}
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert cmd[:3] == [sys.executable, "-c", db_safety._LANCE_CLEANUP_CHILD_CODE]
    assert "from core.db_safety import lance_version_cleanup_step" in cmd[2]
    assert json.loads(cmd[3]) == 48
    assert json.loads(cmd[4]) == explicit
    assert kwargs == {
        "cwd": os.path.dirname(os.path.dirname(os.path.abspath(db_safety.__file__))),
        "capture_output": True,
        "text": True,
        "timeout": 1800,
        "shell": False,
    }


def test_lance_cleanup_isolated_child_failure_raises_without_retry(tmp_path, monkeypatch):
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.setattr(db_safety, "lance_version_cleanup_step",
                        lambda *a, **k: pytest.fail("in-process retry"))
    root = str(tmp_path / "explicit")
    monkeypatch.setattr(
        db_safety.subprocess, "run",
        lambda cmd, **kwargs: types.SimpleNamespace(
            returncode=3, stdout="raw stdout", stderr="native crash"),
    )
    with pytest.raises(RuntimeError) as exc:
        db_safety.lance_version_cleanup_isolated_step(root=root)
    assert str(exc.value) == "isolated lance cleanup failed (exit 3)"
    monkeypatch.setattr(
        db_safety.subprocess, "run",
        lambda cmd, **kwargs: types.SimpleNamespace(
            returncode=0, stdout="only logs\n", stderr="raw stderr"),
    )
    with pytest.raises(RuntimeError) as exc:
        db_safety.lance_version_cleanup_isolated_step(root=root)
    assert str(exc.value) == "isolated lance cleanup produced no summary"


def test_lance_cleanup_isolated_testing_does_not_launch(monkeypatch):
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setattr(db_safety.subprocess, "run",
                        lambda *a, **k: pytest.fail("child launched"))
    result = db_safety.lance_version_cleanup_isolated_step(root="/")
    assert result == {
        "tables": 0, "cleaned": 0, "errors": 0, "reason": "testing"}
