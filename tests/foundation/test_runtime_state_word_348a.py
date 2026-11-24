"""Source348a: the runtime state word the Windows guardian reads once the distro has stopped.

"serving <instance>" when the server begins to serve, "stopping <instance>" as the first act of `cli distro shutdown`.
The word is advisory: a word that cannot be written never stops a start or a shutdown, and leaves one row.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from agent_rocko import runtime_state_word
from agent_rocko.operation_debug_log import OperationDebugLog

SRC = Path(runtime_state_word.__file__).resolve().parent
INSTANCE = "launch-1794730825330547700-4242"


def _environ(tmp_path: Path, **changes: str) -> dict[str, str]:
    host = tmp_path / "application-source"
    host.mkdir(exist_ok=True)
    return {"AGENT_ROCKO_SOURCE_UPDATE_ROOT": str(host), "AR_DISTRO_INSTANCE_ID": INSTANCE, **changes}


def _rows(log_root: Path) -> list[dict]:
    return [json.loads(line) for line in (log_root / "operations.jsonl").read_text(encoding="utf-8").splitlines()]


def test_each_word_replaces_the_last_exactly_as_the_guardian_reads_it(tmp_path):
    environ = _environ(tmp_path)
    host = Path(environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"])
    assert runtime_state_word.write("serving", environ=environ).outcome == "written"
    assert (host / "runtime-state").read_bytes() == f"serving {INSTANCE}\n".encode("ascii")
    # The server's own instance wins over the environment when it is given.
    assert runtime_state_word.write("serving", "launch-9-9", environ=environ).outcome == "written"
    assert (host / "runtime-state").read_bytes() == b"serving launch-9-9\n"
    assert runtime_state_word.write("stopping", environ=environ).outcome == "written"
    assert (host / "runtime-state").read_bytes() == f"stopping {INSTANCE}\n".encode("ascii")
    assert sorted(path.name for path in host.iterdir()) == ["runtime-state"]


def test_a_word_that_cannot_be_written_says_why_and_never_raises(tmp_path, monkeypatch):
    environ = _environ(tmp_path)
    host = Path(environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"])
    cases = [
        ({"AGENT_ROCKO_SOURCE_UPDATE_ROOT": ""}, "no-folder"),
        ({"AGENT_ROCKO_SOURCE_UPDATE_ROOT": str(tmp_path / "missing")}, "no-folder"),
        ({"AR_DISTRO_INSTANCE_ID": ""}, "no-instance"),
        ({"AR_DISTRO_INSTANCE_ID": "../escape"}, "no-instance"),
        ({"AR_DISTRO_INSTANCE_ID": "a b"}, "no-instance"),
    ]
    for changes, outcome in cases:
        assert runtime_state_word.write("serving", environ={**environ, **changes}).outcome == outcome, changes
    assert runtime_state_word.write("restart", environ=environ) == runtime_state_word.WordResult("invalid", "failed", "ValueError")

    def refuse(*_args):
        raise PermissionError("drive went away")

    monkeypatch.setattr(runtime_state_word.os, "replace", refuse)
    assert runtime_state_word.write("stopping", environ=environ) == runtime_state_word.WordResult(
        "stopping", "failed-removed", "PermissionError")
    # Nothing half-written is left behind for the guardian to read.
    assert list(host.iterdir()) == []


def test_a_stopping_that_cannot_be_written_removes_the_old_serving_once(tmp_path, monkeypatch):
    environ = _environ(tmp_path)
    host = Path(environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"])
    assert runtime_state_word.write("serving", environ=environ).outcome == "written"

    def refuse(*_args, **_kwargs):
        raise PermissionError("drive went away")

    monkeypatch.setattr(runtime_state_word.os, "replace", refuse)
    # A failed "serving" leaves the old word alone; a failed "stopping" removes it.
    assert runtime_state_word.write("serving", environ=environ).outcome == "failed"
    assert (host / "runtime-state").read_bytes() == f"serving {INSTANCE}\n".encode("ascii")
    assert runtime_state_word.write("stopping", environ=environ) == runtime_state_word.WordResult(
        "stopping", "failed-removed", "PermissionError")
    assert list(host.iterdir()) == []
    # Both fail: the old word stays (a stated limit), the outcome says so, and nothing is raised.
    (host / "runtime-state").write_bytes(f"serving {INSTANCE}\n".encode("ascii"))
    monkeypatch.setattr(runtime_state_word.Path, "unlink", refuse)
    assert runtime_state_word.write("stopping", environ=environ) == runtime_state_word.WordResult(
        "stopping", "failed", "PermissionError")
    monkeypatch.undo()
    assert (host / "runtime-state").read_bytes() == f"serving {INSTANCE}\n".encode("ascii")


def test_one_row_per_word_and_a_row_that_cannot_be_written_is_dropped(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    runtime_state_word.record(log, runtime_state_word.write("serving", environ=_environ(tmp_path)), INSTANCE)
    runtime_state_word.record(log, runtime_state_word.WordResult("stopping", "failed", "PermissionError"), INSTANCE)
    rows = [row for row in _rows(tmp_path / "logs") if row["event_type"] == "distro.runtime.state_word"]
    assert [(row["outcome"], row["details"]["word"], row["level"]) for row in rows] == [
        ("written", "serving", "INFO"), ("failed", "stopping", "WARNING")]
    assert rows[1]["details"]["error_type"] == "PermissionError"

    class Broken:
        def emit(self, **_row):
            raise OSError("log disk full")

    runtime_state_word.record(Broken(), runtime_state_word.WordResult("serving", "written"))


def _shutdown(tmp_path: Path, environ: dict[str, str]) -> subprocess.CompletedProcess:
    # A real child process through the real `cli distro shutdown`, as stop.sh runs it.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("AR_", "AGENT_ROCKO_")) and key != "PYTHONPATH"}
    env.update(environ, AR_STATE_ROOT=str(tmp_path / "state"), AR_RUN_ROOT=str(tmp_path / "run"),
               AR_LOG_ROOT=str(tmp_path / "logs"), AR_ENABLE_GLOBAL_RESOURCE_BROKER="0",
               PYTHONPATH=os.pathsep.join(sys.path))
    return subprocess.run([sys.executable, "-B", "-m", "agent_rocko.cli", "distro", "shutdown"], env=env,
                          capture_output=True, text=True, timeout=120, check=False)


def test_a_real_shutdown_says_stopping_before_anything_is_stopped(tmp_path):
    environ = _environ(tmp_path)
    done = _shutdown(tmp_path, environ)
    assert done.returncode == 0, done.stderr
    host = Path(environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"])
    assert (host / "runtime-state").read_bytes() == f"stopping {INSTANCE}\n".encode("ascii")
    kinds = [row["event_type"] for row in _rows(tmp_path / "logs")]
    assert kinds.index("distro.runtime.state_word") < kinds.index("distro.shutdown.started")
    assert kinds.count("distro.runtime.state_word") == 1


def test_a_shutdown_whose_word_cannot_be_written_still_shuts_down(tmp_path):
    environ = _environ(tmp_path, AGENT_ROCKO_SOURCE_UPDATE_ROOT=str(tmp_path / "missing"))
    done = _shutdown(tmp_path, environ)
    assert done.returncode == 0, done.stderr
    rows = _rows(tmp_path / "logs")
    word = [row for row in rows if row["event_type"] == "distro.runtime.state_word"]
    assert [(row["outcome"], row["details"]["word"]) for row in word] == [("no-folder", "stopping")]
    assert any(row["event_type"] == "distro.shutdown.completed" for row in rows)


def test_the_server_says_serving_once_it_serves_and_only_there():
    text = (SRC / "cli.py").read_text(encoding="utf-8")
    serve = text.index("            server.serve_forever()")
    said = text.index('write_state_word("serving", composition.instance_id)')
    # After the listener is up and the log index released, right before serving; once.
    assert text.rindex("log_index.ready()", 0, serve) < said < serve
    assert text.count('write_state_word("serving"') == 1
    shutdown = text.index('if args.command == "distro":')
    stopping = text.index('write_state_word("stopping")')
    assert shutdown < stopping < text.index("DistroRuntimeComposition.from_environment()", shutdown)
    assert text.count('write_state_word("stopping")') == 1
