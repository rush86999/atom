import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


def _makefile():
    here = Path(__file__).resolve()
    root = here.parents[2]
    return root / "Makefile"


def _checkout_with_spaces(tmp_path):
    checkout = tmp_path / "checkout with spaces"
    (checkout / "scripts").mkdir(parents=True)
    (checkout / "sample-workspace").mkdir()
    shutil.copyfile(_makefile(), checkout / "Makefile")
    (checkout / "sample-workspace" / "sample_quote.csv").write_text(
        "id\n1\n", encoding="utf-8"
    )

    venv_bin = checkout / "backend" / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    os.symlink(Path(sys.executable).resolve(), venv_bin / "python")

    log = checkout / "invocation.json"
    (checkout / "scripts" / "load_sample_workspace.py").write_text(
        "import json, os, sys\n"
        "with open(os.environ['MAKE_SAMPLE_LOG'], 'w', encoding='utf-8') as f:\n"
        "    json.dump(sys.argv[1:], f)\n",
        encoding="utf-8",
    )
    return checkout, log


def _run_sample(checkout, log, *make_args):
    subprocess.run(
        ["make", "sample", *make_args],
        cwd=checkout,
        env={**os.environ, "MAKE_SAMPLE_LOG": str(log)},
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return json.loads(log.read_text(encoding="utf-8"))


def test_make_sample_supports_checkout_path_with_spaces(tmp_path):
    checkout, log = _checkout_with_spaces(tmp_path)
    assert _run_sample(checkout, log) == [
        "--backend", "http://127.0.0.1:8001",
        "--frontend", "http://localhost:3001",
        "--csv", "sample-workspace/sample_quote.csv",
    ]


def test_make_sample_preserves_py_command_override(tmp_path):
    checkout, log = _checkout_with_spaces(tmp_path)
    wrapper = checkout / "scripts" / "py_wrapper.py"
    wrapper.write_text(
        "import json, os, sys\n"
        "with open(os.environ['MAKE_SAMPLE_LOG'], 'w', encoding='utf-8') as f:\n"
        "    json.dump(sys.argv[1:], f)\n",
        encoding="utf-8",
    )
    override = f"{shlex.quote(sys.executable)} {shlex.quote(str(wrapper))}"
    args = _run_sample(checkout, log, f"PY={override}")
    assert args == [
        "scripts/load_sample_workspace.py",
        "--backend", "http://127.0.0.1:8001",
        "--frontend", "http://localhost:3001",
        "--csv", "sample-workspace/sample_quote.csv",
    ]
