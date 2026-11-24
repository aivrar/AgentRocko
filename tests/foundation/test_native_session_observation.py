"""A missing leader group must not hide live or unknown Linux session members."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko import process_identity as identity
from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor
from tests.foundation.test_local_inference_group_cleanup import _program, orphan_owner  # noqa: F401


def _stat(root, pid, session, start=123, *, state='S', group=None):
    folder = root / str(pid)
    folder.mkdir(exist_ok=True)
    fields = [state, "1", str(pid if group is None else group), str(session)] + ["0"] * 15 + [str(start)]
    (folder / "stat").write_text(f"{pid} (name ) with spaces) " + " ".join(fields))
    (folder / "status").write_text('Threads:\t1\n')


def test_session_observation_checks_membership_not_group(tmp_path):
    _stat(tmp_path, 100, 77)
    assert not identity._linux_session_absent(77, proc_root=tmp_path)
    assert identity._linux_session_absent(88, proc_root=tmp_path)


@pytest.mark.parametrize('state,absent', [('Z', True), ('X', True), ('x', True), ('S', False), ('T', False), ('?', False)])
def test_session_observation_separates_retained_status_from_execution(tmp_path, state, absent):
    _stat(tmp_path, 77, 77, state=state)
    assert identity._linux_session_absent(77, proc_root=tmp_path) is absent
    _stat(tmp_path, 100, 77, state='S')
    assert not identity._linux_session_absent(77, proc_root=tmp_path)


def test_group_member_still_blocks_even_with_a_different_session_value(tmp_path):
    _stat(tmp_path, 100, 88, group=77)
    assert not identity._linux_session_absent(77, proc_root=tmp_path)


@pytest.mark.parametrize('threads', ['2', '0', 'unknown', None])
def test_zombie_leader_does_not_hide_live_or_unconfirmed_threads(tmp_path, threads):
    _stat(tmp_path, 77, 77, state='Z')
    status=tmp_path/'77'/'status'
    if threads is None:
        status.unlink()
    else:
        status.write_text(f'Threads:\t{threads}\n')
    # sw29: a zombie whose status is gone when it is opened was reaped meanwhile: gone (None). Every other count stays.
    assert identity._linux_session_absent(77, proc_root=tmp_path) is (threads is None)


@pytest.mark.skipif(sys.platform != 'linux', reason='retained Linux zombie')
def test_retained_zombie_group_alone_is_finished_execution():
    from agent_rocko.process_identity import observe_unreaped_child_exit
    import time
    process = subprocess.Popen([sys.executable, '-B', '-c', 'pass'], start_new_session=True)
    try:
        deadline=time.monotonic()+3
        while observe_unreaped_child_exit(process) is None:
            assert time.monotonic()<deadline
            time.sleep(0.01)
        assert process.returncode is None  # Original parent has not reaped it.
        assert identity.process_group_execution_absent(process.pid)
        assert process.returncode is None  # Observation must not consume status.
    finally:
        process.wait(timeout=5)


# sw29: "missing" (a listed pid whose stat is gone) and "changed" (a new pid listed between listings) pinned the
# old rule that any change anywhere in /proc is unknown. A process gone when its stat is opened has ended, and a new
# pid is read like any other, so both now prove absence for a session they are not in (test below), while every
# other unreadable record stays unknown here.
@pytest.mark.parametrize("condition", ["malformed", "permission", "limit", "deadline"])
def test_unknown_session_observation_never_proves_absence(tmp_path, monkeypatch, condition):
    _stat(tmp_path, 100, 77)
    stat = tmp_path / "100" / "stat"
    if condition == "malformed":
        stat.write_text("not a process record")
    elif condition == "permission":
        original = Path.open
        def blocked(path, *args, **kwargs):
            if path == stat:
                raise PermissionError("fixture")
            return original(path, *args, **kwargs)
        monkeypatch.setattr(Path, "open", blocked)
    elif condition == "limit":
        monkeypatch.setattr(identity, "MAX_SESSION_PROCESS_ENTRIES", 0)
    else:
        ticks = iter([0, 2])
        monkeypatch.setattr(identity.time, "monotonic", lambda: next(ticks))
    assert not identity._linux_session_absent(88, proc_root=tmp_path)


@pytest.mark.parametrize("member", [False, True])
@pytest.mark.parametrize("condition", ["missing", "changed"])
def test_churn_is_read_not_counted_as_unknown(tmp_path, monkeypatch, condition, member):
    # sw29: a vanished pid is gone; a pid new in a later listing is read: only an executing member answers False.
    _stat(tmp_path, 100, 77)
    if condition == "missing":
        (tmp_path / "100" / "stat").unlink()
        session = 77 if member else 88
    else:
        original = os.scandir
        calls = 0
        def changed(path):
            nonlocal calls
            calls += 1
            if calls == 2:
                _stat(tmp_path, 101, 88 if member else 99)
            return original(path)
        monkeypatch.setattr(os, "scandir", changed)
        session = 88
    assert identity._linux_session_absent(session, proc_root=tmp_path) is (condition == "missing" or not member)


@pytest.mark.parametrize("state,absent", [("X", True), ("S", False), ("Z", False)])
def test_a_dead_process_that_no_longer_reports_its_group_is_gone(tmp_path, state, absent):
    # sw29 (variant): seen under churn, a /bin/true being released reads "X" with group and session -1. Only that
    # exact shape counts as gone; the same -1 fields in any other state stay an unrecognized record (unknown).
    folder = tmp_path / "100"
    folder.mkdir()
    (folder / "stat").write_text("100 (true) " + " ".join([state, "0", "-1", "-1"] + ["0"] * 16 + ["4227076"]))
    (folder / "status").write_text("Threads:\t1\n")
    assert identity._linux_session_absent(77, proc_root=tmp_path) is absent


@pytest.mark.parametrize("before", ["non_member", "gone"])
def test_a_recycled_pid_is_read_again_in_the_last_pass(tmp_path, monkeypatch, before):
    # sw29: pass 2 reads pid 100 as a non-member (or finds it gone); as listing 3 is taken the number is given to an
    # executing member. Every pid of every listing is read, so the last pass reads it again and answers running.
    if before == "non_member":
        _stat(tmp_path, 100, 99)
    else:
        (tmp_path / "100").mkdir()
    assert identity._linux_session_absent(77, proc_root=tmp_path)  # Unchanged, it proves absence.
    original = os.scandir
    calls = 0
    def listing(path):
        nonlocal calls
        calls += 1
        if calls == 3:
            _stat(tmp_path, 100, 77)
        return original(path)
    monkeypatch.setattr(os, "scandir", listing)
    assert not identity._linux_session_absent(77, proc_root=tmp_path)


@pytest.mark.skipif(sys.platform != "linux", reason="real Linux session subgroups")
def test_unregistered_model_child_in_other_group_retains_cleanup(tmp_path, orphan_owner):  # noqa: F811
    marker = tmp_path / "child.pid"
    leader = subprocess.Popen([sys.executable, "-B", "-c", _program(marker, separate_group=True)], start_new_session=True)
    try:
        leader.wait(timeout=5)
        child = int(marker.read_text())
        assert os.getpgid(child) == child and os.getsid(child) == leader.pid
        assert not InferenceModelWorkerSupervisor._terminate_unregistered_process(leader)
    finally:
        if marker.exists():
            orphan_owner(marker)
        leader.wait(timeout=5)
    assert InferenceModelWorkerSupervisor._terminate_unregistered_process(leader)


@pytest.mark.parametrize("target_survives", [False, True])
def test_recycled_pid_names_do_not_prove_session_absence(tmp_path, monkeypatch, target_survives):
    from contextlib import contextmanager
    import io

    _stat(tmp_path, 100, 88)
    _stat(tmp_path, 101, 77)
    original = Path.open
    reads = []

    @contextmanager
    def replaced(path, *args, **kwargs):
        if path.parent.parent != tmp_path or path.name != "stat" or ("w" in (args[0] if args else kwargs.get("mode", "r"))):
            with original(path, *args, **kwargs) as stream:
                yield stream
            return
        # Whichever numeric PID the implementation reads first is unrelated.
        # Between reads, the original target moves into that recycled number.
        pid = int(path.parent.name)
        if not reads:
            _stat(tmp_path, pid, 88, 123)
            other = 101 if pid == 100 else 100
            _stat(tmp_path, other, 77, 123)
            with original(path, 'rb') as stream:
                saved = stream.read()
            reads.append(pid)
            yield io.BytesIO(saved)
            _stat(tmp_path, pid, 77 if target_survives else 88, 124)
            _stat(tmp_path, other, 88, 125)
        else:
            with original(path, *args, **kwargs) as stream:
                yield stream

    monkeypatch.setattr(Path, "open", replaced)
    # sw29: each read is judged as what the pid is then. When the target member survives (moved into the recycled
    # number) it is read and blocks; when it did not, every pid is now a non-member and that proves absence. Before
    # sw29 any change of incarnation between two observations was unknown.
    assert identity._linux_session_absent(77, proc_root=tmp_path) is (not target_survives)
