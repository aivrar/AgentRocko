"""Checkpoint bootstrap behavior in a fresh, isolated interpreter."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko.contract_spine.session import SessionIdentity
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging/linux/initialize_state.py"
# The candidate is uninstalled. Supply its source explicitly inside the test
# interpreter; -I still excludes the hostile cwd/PYTHONPATH fixture. Product
# startup itself continues to use only installed packages.
RUN_INITIALIZER = """
import json
from pathlib import Path
import runpy
import sys

source, script, checkpoint = sys.argv[1:]
sys.path.insert(0, source)
sys.argv = [script, '--checkpoint', checkpoint]
try:
    runpy.run_path(script, run_name='__main__')
except SystemExit as exc:
    if exc.code not in (None, 0):
        raise
import agent_rocko
assert Path(agent_rocko.__file__).resolve() == Path(source) / 'agent_rocko' / '__init__.py'
assert 'agent_rocko.legacy_api' not in sys.modules
print(json.dumps({'isolated': sys.flags.isolated, 'legacy_api_loaded': False}))
"""


def _initialize(checkpoint: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    hostile = tmp_path / "hostile-imports"
    hostile.mkdir(exist_ok=True)
    (hostile / "agent_rocko.py").write_text(
        "raise AssertionError('ambient package must not be imported')\n",
        encoding="utf-8",
    )
    environment = dict(os.environ, PYTHONPATH=str(hostile))
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", RUN_INITIALIZER,
         str(ROOT / "src"), str(SCRIPT), str(checkpoint)],
        cwd=hostile,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def _assert_success(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"isolated": 1, "legacy_api_loaded": False}


def test_initializer_creates_primary_checkpoint_without_product_graph(tmp_path: Path):
    checkpoint = tmp_path / "state" / "checkpoint.json"
    _assert_success(_initialize(checkpoint, tmp_path))

    state = RepositoryVerticalSliceOperation.reconstruct(checkpoint).state
    assert state.session == SessionIdentity(1, "agent_rocko", "0.1.0", "portable", "primary")
    assert state.path.operation_status == "idle"
    assert state.worker is None
    assert state.artifacts == ()
    assert state.workspace.workspace_id == "agent-rocko-primary"


def test_initializer_validates_existing_checkpoint_without_rewriting(tmp_path: Path):
    checkpoint = tmp_path / "checkpoint.json"
    operation = RepositoryVerticalSliceOperation.create(
        checkpoint,
        SessionIdentity(1, "tq", "custom-build", "custom-instance", "custom-session"),
        repository_root="/retained/repository",
        workspace_id="retained-workspace",
    )
    before = checkpoint.read_bytes()
    modified_at = checkpoint.stat().st_mtime_ns

    _assert_success(_initialize(checkpoint, tmp_path))

    assert checkpoint.read_bytes() == before
    assert checkpoint.stat().st_mtime_ns == modified_at
    assert RepositoryVerticalSliceOperation.reconstruct(checkpoint) == operation


@pytest.mark.parametrize("corruption", ["malformed_json", "stale_projection"])
def test_initializer_rejects_invalid_checkpoint_without_replacing_it(
    tmp_path: Path, corruption: str,
):
    checkpoint = tmp_path / "checkpoint.json"
    operation = RepositoryVerticalSliceOperation.create(
        checkpoint,
        SessionIdentity(1, "tq", "build", "instance", "session"),
        repository_root="/retained/repository",
    )
    if corruption == "malformed_json":
        checkpoint.write_bytes(b'{"schema_version":')
        error = "checkpoint is not valid JSON"
    else:
        payload = operation.state.to_dict()
        payload["connection"]["state"]["operation_status"] = "completed"
        checkpoint.write_text(json.dumps(payload), encoding="utf-8")
        error = "projection is stale"
    before = checkpoint.read_bytes()
    modified_at = checkpoint.stat().st_mtime_ns

    result = _initialize(checkpoint, tmp_path)

    assert result.returncode != 0
    assert error in result.stderr
    assert checkpoint.read_bytes() == before
    assert checkpoint.stat().st_mtime_ns == modified_at
