"""gpufix1 (A): a worker run row says whether the job had AR's tools ("ar_tools": "given"), or which check failed."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner

STEP = SimpleNamespace(operation_id="op-1", attempt=1, workload=SimpleNamespace(request=SimpleNamespace(
    workload_id="w-1")), receipt=SimpleNamespace(lease_id="lease-1", fencing_token=3))
COMFY = SimpleNamespace(installed=lambda: True)  # markfix1: the job tools are offered only with ComfyUI.
FABRIC = SimpleNamespace(task_execution_authority=object(), _application_services=object(), comfy_supervisors=COMFY)


@pytest.fixture
def python_here(monkeypatch):
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: "/usr/bin/python3")


def test_given(python_here):
    maker, reason = fab.job_tools_given(FABRIC, "claude-sdk", "w1", (STEP, "binding"))
    assert callable(maker) and reason == "offered"


def test_no_step_context(python_here):
    assert fab.job_tools_given(FABRIC, "codex", "w1", None) == (None, "no_step_context")


def test_provider(python_here):
    for provider in ("grok", "codex", "antigravity"):
        maker, reason = fab.job_tools_given(FABRIC, provider, "w1", (STEP, "binding"))
        assert callable(maker) and reason == "offered"
    assert fab.job_tools_given(FABRIC, "unsupported-cli", "w1", (STEP, "binding")) == (None, "provider")


def test_no_python(monkeypatch):
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: None)
    assert fab.job_tools_given(FABRIC, "claude-sdk", "w1", (STEP, "binding")) == (None, "no_python")


@pytest.mark.parametrize("fabric,context,missing", [
    (SimpleNamespace(_application_services=object(), comfy_supervisors=COMFY), (STEP, "binding"),
     "task_execution_authority"),
    (SimpleNamespace(task_execution_authority=object(), comfy_supervisors=COMFY), (STEP, "binding"),
     "application_services"),
    (FABRIC, (STEP, None), "binding"),
    (FABRIC, (object(), "binding"), "step_context")])
def test_no_hooks_names_the_missing_hook(python_here, fabric, context, missing):
    assert fab.job_tools_given(fabric, "claude-sdk", "w1", context) == (None, "no_hooks:" + missing)


def test_job_tools_still_gives_only_the_maker(python_here):
    assert callable(fab.job_tools(FABRIC, "claude-sdk", "w1", (STEP, "binding")))
    assert callable(fab.job_tools(FABRIC, "grok", "w1", (STEP, "binding")))
    assert callable(fab.job_tools(FABRIC, "codex", "w1", (STEP, "binding")))
    assert fab.job_tools(FABRIC, "unsupported-cli", "w1", (STEP, "binding")) is None


def test_the_worker_run_row_carries_the_reason():
    tree = ast.parse(Path(fab.__file__).read_text(encoding="utf-8"))
    worker = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_worker_job")
    rows = [node for node in ast.walk(worker) if isinstance(node, ast.Dict)
            and any(isinstance(key, ast.Constant) and key.value == "role" for key in node.keys)]
    (row,) = [node for node in rows if any(isinstance(v, ast.Constant) and v.value == "worker" for v in node.values)]
    keys = {key.value: value for key, value in zip(row.keys, row.values) if isinstance(key, ast.Constant)}
    assert isinstance(keys["ar_tools"], ast.Name) and keys["ar_tools"].id == "ar_tools"


class _Server:
    def __init__(self, fails=False):
        self.fails, self.started, self.stopped = fails, False, False

    def start(self):
        if self.fails:
            raise OSError("the socket could not be bound")
        self.started = True

    def stop(self, timeout=15.0):
        self.stopped = True


def test_the_end_row_says_given_only_once_the_server_started():
    run = {"ar_tools": "offered"}
    server = fab._tools_watched(lambda *args: _Server(), run)("sock", "copy", 1.0)
    assert run["ar_tools"] == "start_failed"  # Made, not yet started.
    server.start()
    server.stop()
    assert run["ar_tools"] == "given" and fab._tools_end(run) == {}


def test_a_server_that_fails_to_start_or_be_made_says_start_failed():
    run = {"ar_tools": "offered"}
    server = fab._tools_watched(lambda *args: _Server(fails=True), run)("sock", "copy", 1.0)
    with pytest.raises(OSError):
        server.start()
    assert run["ar_tools"] == "start_failed"
    run = {"ar_tools": "offered"}
    with pytest.raises(RuntimeError):
        fab._tools_watched(lambda *args: (_ for _ in ()).throw(RuntimeError("no sandbox")), run)("s", "c", 1.0)
    assert run["ar_tools"] == "start_failed"


def test_no_server_made_ends_not_started():
    assert fab._tools_watched(None, {}) is None
    assert fab._tools_end({"ar_tools": "offered"}) == {"ar_tools": "not_started"}
    assert fab._tools_end({"ar_tools": "provider"}) == {}
