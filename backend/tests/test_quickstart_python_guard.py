"""COMPAT-01 — quickstart interpreter guard.

The quickstart dependency set (torch>=2,<3 and compiled wheels) supports
CPython 3.11–3.13. The guard must accept that range and reject 3.14 with the
documented actionable message BEFORE creating a venv or installing anything.

The test drives the real ``scripts/quickstart.sh --check-python`` path with a
fake interpreter, so it covers the script's own guard wiring rather than a
copy of the predicate. The first-use sample test guards its upload boundary.
"""
from __future__ import annotations

import json
import os
import runpy
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import requests


REPO_ROOT = Path(__file__).resolve().parents[2]
SUPPORTED = ("3.11", "3.12", "3.13")
UNSUPPORTED = ("3.10", "3.14")


def _fake_python(tmp_path: Path, version: str, *, system: str = "linux",
                 machine: str = "x86_64") -> Path:
    """An executable that answers quickstart's three -c probes.

    ``system`` models ``sys.platform`` and ``machine`` models
    ``platform.machine()`` for the selected interpreter (for example, an
    x86_64 interpreter under Rosetta reports ``darwin x86_64``).
    """
    script = tmp_path / "fake-python"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'if [ "${1:-}" != "-c" ]; then echo "unexpected argv" >&2; exit 2; fi\n'
        'code="${2:-}"\n'
        'case "$code" in\n'
        "  *version_info.major*)\n"
        f'    echo "{version}"\n'
        "    exit 0\n"
        "    ;;\n"
        "  *assert*)\n"
        f'    case "{version}" in\n'
        "      3.11|3.12|3.13) exit 0 ;;\n"
        "      *) exit 1 ;;\n"
        "    esac\n"
        "    ;;\n"
        "  *platform.machine*)\n"
        f'    echo "{system} {machine}"\n'
        "    exit 0\n"
        "    ;;\n"
        "  *)\n"
        '    echo "unexpected -c payload" >&2\n'
        "    exit 2\n"
        "    ;;\n"
        "esac\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _run_guard(fake_python: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHON"] = str(fake_python)
    return subprocess.run(
        ["bash", "scripts/quickstart.sh", "--check-python"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize("version", SUPPORTED)
@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_quickstart_accepts_supported_python_on_linux(version, machine, tmp_path):
    result = _run_guard(
        _fake_python(tmp_path, version, system="linux", machine=machine))
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert f"✅ Python {version}" in output
    # --check-python must be side-effect free: no venv/dependency phase.
    assert "📦 Setting up backend" not in output


@pytest.mark.parametrize("version", UNSUPPORTED)
@pytest.mark.parametrize("system,machine", [
    ("linux", "x86_64"),
    ("darwin", "arm64"),
    ("darwin", "x86_64"),
])
def test_quickstart_rejects_unsupported_python_with_actionable_message(
        version, system, machine, tmp_path):
    result = _run_guard(
        _fake_python(tmp_path, version, system=system, machine=machine))
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "❌ Python 3.11–3.13 required" in output
    assert f"found {version}" in output
    assert "torch<3 publishes no wheels for 3.14." in output
    assert "python3.11 -m venv backend/venv" in output
    assert "📦 Setting up backend" not in output


@pytest.mark.parametrize("version", SUPPORTED)
def test_quickstart_accepts_supported_python_on_native_macos_arm(
        version, tmp_path):
    result = _run_guard(
        _fake_python(tmp_path, version, system="darwin", machine="arm64"))
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert f"✅ Python {version}" in output
    assert "📦 Setting up backend" not in output


@pytest.mark.parametrize("version", ("3.11", "3.12"))
def test_quickstart_accepts_intel_or_rosetta_macos_python(version, tmp_path):
    result = _run_guard(
        _fake_python(tmp_path, version, system="darwin", machine="x86_64"))
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert f"✅ Python {version}" in output
    assert "📦 Setting up backend" not in output


def test_quickstart_rejects_macos_x86_64_python_313_with_actionable_message(
        tmp_path):
    fake_python = _fake_python(
        tmp_path, "3.13", system="darwin", machine="x86_64")
    result = _run_guard(fake_python)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "❌ Python 3.13 on Darwin x86_64 is not supported" in output
    assert f"found 3.13 via {fake_python}" in output
    assert (
        "torch 2.x Intel macOS wheels end at 2.4.1 and cover CPython only "
        "through 3.12." in output
    )
    assert "Use Python 3.11 or 3.12." in output
    assert "PYTHON=python3.12 make setup" in output
    assert "On Apple Silicon, use a native arm64 Python 3.13 (not Rosetta)." in output
    assert "✅ Python" not in output
    assert "📦 Setting up backend" not in output


def test_sample_upload_failure_does_not_create_or_teach_an_agent(monkeypatch):
    sample = runpy.run_path(str(REPO_ROOT / "scripts" / "load_sample_workspace.py"))
    main = sample["main"]
    base = "http://sample.test"
    calls = []
    responses = {
        ("POST", "/api/auth/login"): (200, {"access_token": "test-token"}),
        ("GET", "/api/auth/me"): (200, {"workspace_id": "test-workspace"}),
        ("POST", "/api/documents/upload"): (500, {"error": {"code": "INTERNAL_ERROR"}}),
    }

    def request(_session, method, url, **_kwargs):
        key = (method, url.removeprefix(base))
        calls.append(key)
        assert key in responses, f"Unexpected request before upload completed: {key}"
        return responses[key]

    monkeypatch.setitem(main.__globals__, "request", request)
    monkeypatch.setattr(sys, "argv", ["load_sample_workspace.py", "--backend", base,
                                       "--password", "fixture-password"])

    with pytest.raises(SystemExit, match="upload returned 500") as caught:
        main()

    assert "FastEmbed files" in str(caught.value)
    assert "rerun make sample" in str(caught.value)
    assert calls == list(responses)



def test_sample_retry_reuses_existing_source_lessons_and_launch(monkeypatch, tmp_path):
    sample = runpy.run_path(str(REPO_ROOT / "scripts" / "load_sample_workspace.py"))
    main = sample["main"]
    base = "http://sample.test"
    csv = tmp_path / "sample_quote.csv"
    csv.write_text("Price\n5.00\n")
    catalog = []
    lessons = []
    submitted_keys = []
    launch_timeouts = []
    fail_launch = [True]
    uploads = []
    upload_names = []
    runs = {}

    def request(_session, method, url, **kwargs):
        path = url.removeprefix(base)
        if path == "/api/auth/login":
            return 200, {"access_token": "fixture"}
        if path == "/api/auth/me":
            return 200, {"workspace_id": "sample"}
        if path == "/api/assignments/sources":
            return 200, catalog
        if path == "/api/documents/upload":
            from hashlib import sha1
            name, data, _ = kwargs["files"]["file"]
            uploads.append(data)
            upload_names.append(name)
            entry = {"file_name": name, "source_version": sha1(data).hexdigest(),
                     "dataset_name": "sample", "external_id": "fixture"}
            if entry not in catalog:
                catalog.append(entry)
            return 201, {}
        if path == "/api/agents/":
            return 200, {"data": [{"id": "sample-agent", "name": "Sample Quote Analyst"}]}
        if path == "/api/maturity/agents/sample-agent/lessons":
            return 200, {"lessons": lessons}
        if path == "/api/agents/sample-agent/teach":
            lessons.append({"scope": "global", **kwargs["json"]})
            return 200, {}
        if path == "/api/assignments" and method == "POST":
            key = kwargs["json"]["idempotency_key"]
            submitted_keys.append(key)
            launch_timeouts.append(kwargs.get("timeout"))
            run = runs.setdefault(key, f"sample-run-{len(runs) + 1}")
            if fail_launch[0]:
                fail_launch[0] = False
                raise requests.exceptions.ReadTimeout("fixture")
            return 200, {"run_id": run}
        if path.startswith("/api/assignments/sample-run-"):
            return 200, {"assignment": {"status": "completed"}}
        pytest.fail(f"Unexpected request {method} {path}")

    monkeypatch.setitem(main.__globals__, "request", request)
    monkeypatch.setitem(main.__globals__, "verify_sample_document", lambda *_: {"sha256": "fixture"})
    monkeypatch.setattr(sys, "argv", ["load_sample_workspace.py", "--backend", base,
                                       "--csv", str(csv), "--password", "fixture-password"])
    with pytest.raises(SystemExit) as caught:
        main()
    assert str(caught.value) == (
        "The assignment may still be running. Rerun make sample with the same input to check its status.")
    assert submitted_keys and len(submitted_keys) == 1 and len(runs) == 1
    assert launch_timeouts == [(120, 180)]
    assert main() == 0
    assert main() == 0
    assert len(uploads) == 3
    assert upload_names == ["sample_quote.csv", "sample_quote.csv", "sample_quote.csv"]
    assert len(catalog) == 1 and len(lessons) == 2 and len(runs) == 1
    assert submitted_keys[0] == submitted_keys[1] == submitted_keys[2]
    assert launch_timeouts == [(120, 180)] * 3

    csv.write_text("Price\n7.00\n")
    assert main() == 0
    assert len(catalog) == 2 and len(lessons) == 2 and len(runs) == 2
    assert submitted_keys[3] != submitted_keys[0]
    assert upload_names == ["sample_quote.csv"] * 4
    assert launch_timeouts == [(120, 180)] * 4


BUNDLED_STEP = {
    "step_id": "source-1",
    "result_measure": "Price",
    "result_unit": "USD",
    "result_value": "232990.00",
}
BUNDLED_STEP_WITHOUT_VALUE = {
    key: value for key, value in BUNDLED_STEP.items() if key != "result_value"
}


def _load_strict_json(text):
    def reject_constant(constant):
        raise AssertionError(f"non-standard JSON constant {constant}")
    return json.loads(text, parse_constant=reject_constant)


def _run_bundled_sample(monkeypatch, capsys, *, rows=5, steps=(BUNDLED_STEP,),
                        run_id="bundled-run", frontend="http://sample.test",
                        capture=None):
    from hashlib import sha1

    sample = runpy.run_path(str(REPO_ROOT / "scripts" / "load_sample_workspace.py"))
    main = sample["main"]
    base = "http://sample.test"
    bundled = REPO_ROOT / "sample-workspace" / "sample_quote.csv"
    catalog = []
    lessons = []
    uploads = []

    def request(_session, method, url, **kwargs):
        path = url.removeprefix(base)
        if path == "/api/auth/login":
            return 200, {"access_token": "fixture"}
        if path == "/api/auth/me":
            return 200, {"workspace_id": "sample"}
        if path == "/api/assignments/sources":
            return 200, catalog
        if path == "/api/documents/upload":
            name, data, _ = kwargs["files"]["file"]
            uploads.append((name, data))
            entry = {"file_name": name, "source_version": sha1(data).hexdigest(),
                     "dataset_name": "sample", "external_id": "fixture",
                     "row_count": rows}
            if entry not in catalog:
                catalog.append(entry)
            return 201, {}
        if path == "/api/agents/":
            return 200, {"data": [{"id": "sample-agent",
                                   "name": "Sample Quote Analyst"}]}
        if path == "/api/maturity/agents/sample-agent/lessons":
            return 200, {"lessons": lessons}
        if path == "/api/agents/sample-agent/teach":
            lessons.append({"scope": "global", **kwargs["json"]})
            return 200, {}
        if path == "/api/assignments" and method == "POST":
            return 200, {"run_id": run_id}
        if path.startswith(f"/api/assignments/{run_id}"):
            return 200, {"assignment": {"status": "completed",
                                        "steps": steps}}
        pytest.fail(f"Unexpected request {method} {path}")

    monkeypatch.setitem(main.__globals__, "request", request)
    monkeypatch.setitem(main.__globals__, "verify_sample_document",
                        lambda *_: {"sha256": "fixture"})
    monkeypatch.setattr(sys, "argv", [
        "load_sample_workspace.py", "--backend", base, "--frontend", frontend,
        "--csv", str(bundled), "--password", "fixture-password"])
    code = main()
    output = _load_strict_json(capsys.readouterr().out)
    if capture is not None:
        capture["catalog"] = catalog
        capture["lessons"] = lessons
        capture["uploads"] = uploads
    return code, output


def test_sample_bundled_upload_uses_collision_free_filename(monkeypatch, capsys):
    from hashlib import sha1

    base = "http://sample.test"
    bundled = REPO_ROOT / "sample-workspace" / "sample_quote.csv"
    assert sha1(bundled.read_bytes()).hexdigest() == (
        "1e02e1384baa9af5c53d37b0ab7d993ff1f87182")
    capture = {}
    code, output = _run_bundled_sample(
        monkeypatch, capsys, frontend=base, capture=capture)
    assert code == 0
    assert output["status"] == "passed"
    assert output["open_in_ui"] == f"{base}/assignments?run=bundled-run"
    uploads = capture["uploads"]
    assert [name for name, _ in uploads] == ["atom_sample_1e02e1384baa.csv"]
    assert uploads[0][1] == bundled.read_bytes()
    assert capture["catalog"][0]["file_name"] == "atom_sample_1e02e1384baa.csv"


@pytest.mark.parametrize("rows,steps,error_fragment", [
    (None, [BUNDLED_STEP], "five source rows"),
    (4, [BUNDLED_STEP], "five source rows"),
    (6, [BUNDLED_STEP], "five source rows"),
    (5, [], "source-1"),
    (5, [BUNDLED_STEP, BUNDLED_STEP], "exactly one source-1"),
    (5, [{**BUNDLED_STEP, "result_measure": "Revenue"}], "Price"),
    (5, [{**BUNDLED_STEP, "result_unit": "EUR"}], "USD"),
    (5, [{**BUNDLED_STEP, "result_value": "232990.01"}], "232990.00"),
    (5, [BUNDLED_STEP_WITHOUT_VALUE], "result_value"),
    (5, [{**BUNDLED_STEP, "result_value": True}], "result_value"),
    (5, [{**BUNDLED_STEP, "result_value": "not-a-number"}], "result_value"),
    (5, [{**BUNDLED_STEP, "result_value": float("nan")}], "result_value"),
    (5, [{**BUNDLED_STEP, "result_value": float("inf")}], "result_value"),
])
def test_sample_bundled_facts_fail_even_with_verified_download(
        monkeypatch, capsys, rows, steps, error_fragment):
    code, output = _run_bundled_sample(
        monkeypatch, capsys, rows=rows, steps=steps)
    assert code == 1
    assert output["status"] == "failed"
    assert output["assignment_status"] == "completed"
    assert output["artifacts"] == [{"sha256": "fixture"}]
    assert error_fragment in output["error"]
    assert output["open_in_ui"] == (
        "http://sample.test/assignments?run=bundled-run")


@pytest.mark.parametrize("value", [
    True,
    "not-a-number",
    "NaN",
    "Infinity",
    "-Infinity",
    float("nan"),
    float("inf"),
    float("-inf"),
])
def test_sample_bundled_malformed_result_value_is_json_null(
        monkeypatch, capsys, value):
    code, output = _run_bundled_sample(
        monkeypatch, capsys, steps=[{**BUNDLED_STEP, "result_value": value}])
    assert code == 1
    assert output["status"] == "failed"
    assert output["result_value"] is None


@pytest.mark.parametrize("steps", [
    5,
    "source-1",
    {"step_id": "source-1"},
    None,
])
def test_sample_bundled_bad_steps_collection_is_reported_without_raising(
        monkeypatch, capsys, steps):
    code, output = _run_bundled_sample(monkeypatch, capsys, steps=steps)
    assert code == 1
    assert output["status"] == "failed"
    assert output["result_value"] is None
    assert "source-1" in output["error"]


@pytest.mark.parametrize("frontend", ["http://ui.test", "http://ui.test/"])
def test_sample_open_in_ui_is_an_encoded_deep_link(monkeypatch, capsys, frontend):
    code, output = _run_bundled_sample(
        monkeypatch, capsys, run_id="run 1/2?x=1", frontend=frontend)
    assert code == 0
    assert output["status"] == "passed"
    assert output["open_in_ui"] == (
        "http://ui.test/assignments?run=run+1%2F2%3Fx%3D1")


def test_sample_source_uses_the_uploaded_revision(monkeypatch):
    sample = runpy.run_path(str(REPO_ROOT / "scripts" / "load_sample_workspace.py"))
    find_source = sample["find_source"]
    old = {"file_name": "sample_quote.csv", "source_version": "old-revision"}
    uploaded = {**old, "source_version": "uploaded-revision"}
    unrelated = {**uploaded, "file_name": "other.csv"}
    catalog = iter([[old, unrelated], [old, unrelated, uploaded]])

    def request(_session, method, url, **kwargs):
        assert method == "GET"
        assert url.endswith("/api/assignments/sources")
        assert kwargs["params"]["query"] == uploaded["file_name"]
        return 200, next(catalog)

    monkeypatch.setitem(find_source.__globals__, "request", request)
    monkeypatch.setattr(sample["time"], "sleep", lambda _: None)

    assert find_source(None, "http://sample.test", uploaded["file_name"],
                       uploaded["source_version"]) == uploaded


@pytest.mark.parametrize("status,content,verified", [
    (200, b"sample document", True),
    (200, b"wrong bytes", False),
    (404, b"", False),
])
def test_sample_checks_document_download(status, content, verified):
    from hashlib import sha256
    from types import SimpleNamespace

    sample = runpy.run_path(str(REPO_ROOT / "scripts" / "load_sample_workspace.py"))
    digest = sha256(b"sample document").hexdigest()
    assignment = {"deliverables": [{
        "kind": "document", "status": "applied", "deliverable_id": "doc-1",
        "sha256": digest,
    }]}

    def download(url, *, timeout):
        assert url == "http://sample.test/api/assignments/run-1/deliverables/doc-1/download"
        assert timeout == 120
        return SimpleNamespace(status_code=status, content=content)

    artifact = sample["verify_sample_document"](
        SimpleNamespace(get=download), "http://sample.test", "run-1", assignment)
    assert (artifact is not None) == verified
