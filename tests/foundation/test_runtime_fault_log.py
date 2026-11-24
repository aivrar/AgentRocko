from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko.runtime_fault_log import MAX_ARCHIVED_TRACE_BYTES, RuntimeFaultLog

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Linux service entry point")
SOURCE = Path(__file__).resolve().parents[2] / "src"


def test_fatal_child_trace_survives_service_log_truncation_and_clean_restarts(tmp_path):
    child = subprocess.run([
        sys.executable, "-I", "-B", "-c",
        "import sys,os,faulthandler,resource; from pathlib import Path; "
        "sys.path.insert(0,sys.argv[1]); "
        "from agent_rocko.runtime_fault_log import RuntimeFaultLog; "
        "resource.setrlimit(resource.RLIMIT_CORE,(0,0)); "
        "log=RuntimeFaultLog(Path(sys.argv[2])); "
        "faulthandler.enable(file=log.stream,all_threads=True); os.abort()",
        str(SOURCE), str(tmp_path),
    ], capture_output=True, timeout=15)
    assert child.returncode < 0
    current = tmp_path / "python-faults/python-fault.log"
    raw = current.read_bytes()
    modified = current.stat().st_mtime_ns
    assert b"Fatal Python error: Aborted" in raw
    assert b"<module>" in raw
    (tmp_path / "svc_app.log").write_bytes(b"")
    for _ in range(2):
        with RuntimeFaultLog(tmp_path) as log:
            assert log.path.read_bytes() == b""
    archive = current.with_name("python-fault.log.1")
    assert archive.read_bytes() == raw
    assert archive.stat().st_mtime_ns == modified
    assert not current.with_name("python-fault.log.2").exists()


def test_archives_are_bounded_and_keep_the_last_three_faults(tmp_path):
    for marker in range(5):
        with RuntimeFaultLog(tmp_path) as log:
            log.stream.write(bytes([marker]) * (MAX_ARCHIVED_TRACE_BYTES + 17))
    with RuntimeFaultLog(tmp_path) as log:
        directory = log.path.parent
        for index, marker in enumerate((4, 3, 2), 1):
            path = directory / f"python-fault.log.{index}"
            assert path.read_bytes() == bytes([marker]) * MAX_ARCHIVED_TRACE_BYTES
        assert set(p.name for p in directory.iterdir()) == {
            ".lock", "python-fault.log", "python-fault.log.1",
            "python-fault.log.2", "python-fault.log.3",
        }


@pytest.mark.parametrize("name", [".lock", "python-fault.log", "python-fault.log.1"])
@pytest.mark.parametrize("link_kind", ["symlink", "hardlink"])
def test_trace_links_are_rejected_without_touching_the_target(tmp_path, name, link_kind):
    target = tmp_path / "outside.txt"
    target.write_bytes(b"keep this evidence")
    directory = tmp_path / "python-faults"
    directory.mkdir()
    path = directory / name
    if link_kind == "symlink":
        path.symlink_to(target)
    else:
        os.link(target, path)
    with pytest.raises((OSError, ValueError)):
        RuntimeFaultLog(tmp_path)
    assert target.read_bytes() == b"keep this evidence"


def test_second_owner_cannot_rotate_a_live_trace_and_close_releases_ownership(tmp_path):
    first = RuntimeFaultLog(tmp_path)
    first.stream.write(b"first owner")
    try:
        with pytest.raises(BlockingIOError):
            RuntimeFaultLog(tmp_path)
        assert first.path.read_bytes() == b"first owner"
    finally:
        first.close()
        first.close()
    with RuntimeFaultLog(tmp_path) as second:
        assert second.path.with_name("python-fault.log.1").read_bytes() == b"first owner"


def test_service_wrapper_preserves_cli_arguments_and_exits_cleanly(tmp_path):
    wrapper = SOURCE.parent / "packaging/linux/run_service.py"
    child = subprocess.run([
        sys.executable, "-I", "-B", "-c",
        "import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); "
        "script=sys.argv.pop(1); sys.argv[0]=script; runpy.run_path(script,run_name='__main__')",
        str(SOURCE), str(wrapper), "--help",
    ], env={**os.environ, "AR_LOG_ROOT": str(tmp_path)}, capture_output=True, timeout=30)
    assert child.returncode == 0, child.stderr.decode(errors="replace")
    assert b"usage:" in child.stdout
    assert (tmp_path / "python-faults/python-fault.log").read_bytes() == b""
    with RuntimeFaultLog(tmp_path):
        pass
