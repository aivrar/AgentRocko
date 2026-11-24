"""Distinguish exact command output from its trusted worker JSON envelope."""
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import self_build_behavioral_qualification as sandbox
from agent_rocko import workspace_commands as commands
from .test_workspace_commands import fixture, run


def _sandbox_result(tmp_path, monkeypatch, raw, *, limit=1024 * 1024, setup_error=False,
                    cleanup_complete=True, wait_timeout=False):
    """Exercise the real result construction with no OS process or cgroup call."""
    fake_usr = tmp_path / "usr"
    fake_usr.mkdir()
    fake_python = fake_usr / "python"
    fake_python.touch()
    fake_bwrap = fake_usr / "bwrap"
    fake_bwrap.touch()
    workspace = tmp_path / "copy"
    workspace.mkdir()

    def paths(value):
        text = str(value)
        if text == "/usr":
            return fake_usr
        if text == "/usr/bin/bwrap":
            return fake_bwrap
        return Path(value)

    class Aggregate:
        enforced = False
        cleanup_outcome = None

        def __init__(self, limits=None):
            self.limits = limits

        def setup(self):
            if setup_error:
                raise RuntimeError("fixture setup refused")
            self.enforced = True

        def counters(self):
            return {}

        def _members(self):  # Source306: the run's progress watch reads the cgroup's processes.
            return set()

        def attach(self):
            raise AssertionError("Fake Popen must never execute child hooks")

        def cleanup(self):
            self.cleanup_outcome = {"complete": cleanup_complete,
                                    "errors": [] if cleanup_complete else ["fixture survivor"],
                                    "remaining_leaves": [] if cleanup_complete else ["fixture-leaf"],
                                    "counters": {}}

        def receipt(self):
            return {"enforced": self.enforced, "cleanup": self.cleanup_outcome}

    calls = []

    def wait(**ignored):
        if wait_timeout:
            raise sandbox.subprocess.TimeoutExpired("fixture", 5)
        return 0

    def popen(argv, **kwargs):
        calls.append(argv)
        os.write(int(argv[argv.index("ROCKO_COPY_FD") + 1]), b"1")
        kwargs["stdout"].write(raw)
        kwargs["stdout"].flush()
        return SimpleNamespace(pid=12345, returncode=None if wait_timeout else 0,
                               poll=lambda: None if wait_timeout else 0, wait=wait)

    monkeypatch.setattr(sandbox, "Path", paths)
    monkeypatch.setattr(sandbox, "sys", SimpleNamespace(platform="linux", executable=str(fake_python)))
    monkeypatch.setattr(sandbox, "_base_interpreter", lambda: str(fake_python))  # sw21: the lookup it uses now
    monkeypatch.setattr(sandbox, "subprocess", SimpleNamespace(
        Popen=popen, DEVNULL=sandbox.subprocess.DEVNULL,
        TimeoutExpired=sandbox.subprocess.TimeoutExpired))
    monkeypatch.setattr(sandbox, "_AggregateContainment", Aggregate)
    monkeypatch.setattr(sandbox, "MAX_WORKSPACE_LOG_BYTES", limit)
    monkeypatch.setattr(sandbox, "os", SimpleNamespace(
        access=lambda *args: True, X_OK=sandbox.os.X_OK, fstat=sandbox.os.fstat,
        killpg=lambda *args: None, pipe=os.pipe, close=os.close, read=os.read,
        set_blocking=os.set_blocking))
    monkeypatch.setattr(sandbox, "signal", SimpleNamespace(SIGKILL=9))
    result = sandbox.qualify(workspace, workspace_command=["python", "-m", "unittest"],
                             cancellation=lambda: wait_timeout and bool(calls))
    assert len(calls) == (0 if setup_error else 1), result
    return result


@pytest.mark.parametrize("raw", [b"Ran 4 tests\nOK\n", b"invalid UTF8: \xff\n", b"unique prefix\n" + b"x" * 13000, b""],
                         ids=["complete", "raw_non_utf8", "bounded_tail", "empty"])
def test_workspace_worker_hashes_complete_raw_output_not_decoded_tail(tmp_path, monkeypatch, raw):
    result = _sandbox_result(tmp_path, monkeypatch, raw)
    assert result["outcome"] == "completed"
    assert result["log_bytes"] == len(raw)
    assert result["log_sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["log_tail"] == raw.decode("utf-8", errors="replace")[-12000:]


def test_a_workspace_run_saves_the_whole_logs_failure_lines(tmp_path, monkeypatch):
    raw = (b"FAIL: test_b (test_names.Names.test_b)\nAssertionError: False is not true\n"
           + b"printed page\n" * 2000 + b"Ran 3 tests in 0.1s\nFAILED (failures=1)\n")
    result = _sandbox_result(tmp_path, monkeypatch, raw)
    assert "FAIL: test_b" not in result["log_tail"]
    assert result["failure_lines"] == ["FAIL: test_b (test_names.Names.test_b)", "AssertionError: False is not true",
                                       "Ran 3 tests in 0.1s", "FAILED (failures=1)"]


@pytest.mark.parametrize("setup_error", [False, True])
def test_incomplete_or_unobserved_log_has_no_fabricated_full_digest(tmp_path, monkeypatch, setup_error):
    result = _sandbox_result(tmp_path, monkeypatch, b"x" * 65, limit=64, setup_error=setup_error)
    assert result["outcome"] == "failed"
    assert result["log_sha256"] is None
    assert result["log_bytes"] == (0 if setup_error else 65)


def test_at_file_size_limit_never_claims_a_complete_output_digest(tmp_path, monkeypatch):
    raw = b"x" * 64
    result = _sandbox_result(tmp_path, monkeypatch, raw, limit=64)
    assert result["outcome"] == "failed"
    assert result["reason"] == "sandbox log limit reached"
    assert result["log_bytes"] == 64
    assert result["log_sha256"] is None


@pytest.mark.parametrize("unconfirmed", ["cleanup", "reaping"])
def test_potential_remaining_writer_prevents_full_log_digest(tmp_path, monkeypatch, unconfirmed):
    result = _sandbox_result(tmp_path, monkeypatch, b"currently visible\n",
                             cleanup_complete=unconfirmed != "cleanup",
                             wait_timeout=unconfirmed == "reaping")
    assert result["outcome"] == "failed"
    assert result["log_tail"] == "currently visible\n"
    assert result["log_bytes"] == len(b"currently visible\n")
    assert result["log_sha256"] is None
    assert result["reason"] == ("aggregate containment cleanup incomplete" if unconfirmed == "cleanup"
                                else "sandbox process could not be reaped within deadline")


def _rewrite_envelope(native, *, worker_result=None, raw=None, status="completed"):
    original = native.run
    observed = {}

    def wrapped(*args, **kwargs):
        receipt = original(*args, **kwargs)
        encoded = json.dumps(worker_result, ensure_ascii=True).encode() if raw is None else raw
        Path(receipt.log_path).write_bytes(encoded)
        receipt.log_bytes = len(encoded)
        receipt.log_sha256 = hashlib.sha256(encoded).hexdigest()
        receipt.status = status
        observed.update(sha256=receipt.log_sha256, size_bytes=receipt.log_bytes)
        return receipt

    native.run = wrapped
    return observed


@pytest.mark.parametrize("returncode", [0, 3])
def test_saved_result_preserves_inner_hash_and_distinct_verified_envelope(tmp_path, monkeypatch, returncode):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    raw_output = b"command output\n"
    inner_hash = hashlib.sha256(raw_output).hexdigest()
    outer = _rewrite_envelope(native, worker_result={
        "schema_version": 1, "outcome": "completed", "returncode": returncode,
        "log_bytes": len(raw_output), "log_tail": raw_output.decode(), "log_sha256": inner_hash,
        "native_log_sha256": "0" * 64, "native_log_bytes": 999,
    })
    fresh = run(services, context)
    assert fresh.ok
    saved = commands.command_result(fabric.workspace_experiments, fabric, "project-copy", "run", principal_id="user")
    replayed = run(services, context).result
    for result in (fresh.result, saved, replayed):
        assert result["log_sha256"] == inner_hash
        assert result["log_bytes"] == len(raw_output)
        assert result["native_log_sha256"] == outer["sha256"] != inner_hash
        assert result["native_log_bytes"] == outer["size_bytes"]
        assert result["record_sha256"] == fresh.result["record_sha256"]
        assert result["state"] == ("completed" if returncode == 0 else "failed")
    assert replayed["replayed"] is True and len(native.calls) == 1


@pytest.mark.parametrize("status", ["cancelled", "timeout", "output_limit"])
def test_unstructured_terminal_envelope_never_becomes_test_output_hash(tmp_path, monkeypatch, status):
    _, native, services, context = fixture(tmp_path, monkeypatch)
    outer = _rewrite_envelope(native, raw=b"incomplete JSON envelope", status=status)
    result = run(services, context).result
    assert result["state"] == status
    assert "log_sha256" not in result and "log_bytes" not in result
    assert result["native_log_sha256"] == outer["sha256"]
    assert result["native_log_bytes"] == outer["size_bytes"]


def test_legacy_ambiguous_hash_record_is_not_rewritten_or_rerun(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    assert run(services, context).ok
    connection = fabric.workspace_experiments._connect()
    try:
        legacy = {"schema_version": 1, "state": "completed", "returncode": 0,
                  "log_bytes": 4, "log_tail": "old\n", "log_sha256": "f" * 64}
        connection.execute("UPDATE workspace_command_runs SET result_json=? WHERE run_id=?",
                           (json.dumps(legacy).encode(), "run"))
        before = dict(connection.execute("SELECT * FROM workspace_command_runs WHERE run_id='run'").fetchone())
        saved = commands.command_result(fabric.workspace_experiments, fabric, "project-copy", "run", principal_id="user")
        replayed = run(services, context).result
        for result in (saved, replayed):
            assert result["log_sha256"] == legacy["log_sha256"]
            assert "native_log_sha256" not in result and "native_log_bytes" not in result
            assert result["record_sha256"] == commands._record_sha(before)
        after = dict(connection.execute("SELECT * FROM workspace_command_runs WHERE run_id='run'").fetchone())
        assert before == after and len(native.calls) == 1
    finally:
        connection.close()
