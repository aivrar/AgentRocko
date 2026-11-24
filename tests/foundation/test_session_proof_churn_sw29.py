"""sw29: the group/session absence proof under process churn, in the real /proc. The churn: 4 shell loops starting
/bin/true, each in its own session (none is a member of the sessions observed here). Before sw29 any process
starting or ending during the read made the proof answer unknown (False)."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import time

import pytest

from agent_rocko import process_identity as identity
from agent_rocko.process_identity import observe_unreaped_child_exit

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="real Linux /proc")
ROUNDS = 8


@pytest.fixture
def churn():
    loops = [subprocess.Popen(["sh", "-c", "while :; do /bin/true; done"], start_new_session=True)
             for _ in range(4)]
    try:
        time.sleep(0.2)
        yield
    finally:
        for loop in loops:
            try:
                os.killpg(loop.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            loop.wait(timeout=5)


def _until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _state(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_bytes()
    except (FileNotFoundError, ProcessLookupError):
        return None
    return raw[raw.rfind(b") ") + 2:].split()[0]


def _threads(pid):
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("Threads:"):
            return int(line.split(":", 1)[1])
    return None


def _leader(program, *args):
    return subprocess.Popen([sys.executable, "-B", "-c", program, *map(str, args)], start_new_session=True)


def _end(process, *pids):
    for pid in pids:
        if pid <= 0:
            continue  # Never 0 or below: os.kill(0, ...) signals this test's own process group.
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=5)


def test_a_an_exited_unreaped_session_leader_is_absent_under_churn(churn):
    answers = []
    for _ in range(ROUNDS):
        leader = _leader("pass")
        try:
            _until(lambda: observe_unreaped_child_exit(leader) is not None)
            assert leader.returncode is None and _state(leader.pid) == b"Z"  # Exited, kept unreaped.
            answers.append(identity.process_group_execution_absent(leader.pid))
            assert leader.returncode is None  # The proof reaps nothing.
        finally:
            leader.wait(timeout=5)
    assert answers == [True] * ROUNDS  # Before sw29: almost never True under churn.


def test_b_a_live_child_left_in_the_session_is_running_under_churn(churn, tmp_path):
    marker = tmp_path / "child.pid"
    leader = _leader("import subprocess, sys; from pathlib import Path; "
                     "Path(sys.argv[1]).write_text(str(subprocess.Popen(['sleep', '60']).pid))", marker)
    try:
        _until(lambda: marker.exists() and observe_unreaped_child_exit(leader) is not None)
        child = int(marker.read_text())
        assert os.getsid(child) == leader.pid and _state(child) in {b"S", b"R"}
        assert [identity.process_group_execution_absent(leader.pid) for _ in range(ROUNDS)] == [False] * ROUNDS
    finally:
        _end(leader, int(marker.read_text()) if marker.exists() else 0)


@pytest.mark.skipif(platform.machine() != "x86_64", reason="SYS_exit number is x86_64's")
def test_c_a_zombie_leader_with_a_live_second_thread_is_running_under_churn(churn):
    # The main thread ends alone (SYS_exit, not exit_group): the leader shows Z while its second thread runs.
    leader = _leader("import ctypes, threading, time; threading.Thread(target=time.sleep, args=(60,)).start(); "
                     "time.sleep(0.2); ctypes.CDLL(None).syscall(60, 0)")
    try:
        _until(lambda: _state(leader.pid) == b"Z")
        assert _threads(leader.pid) == 2
        assert [identity.process_group_execution_absent(leader.pid) for _ in range(ROUNDS)] == [False] * ROUNDS
    finally:
        _end(leader)


MEMBER = """
import os, signal, sys, time
from pathlib import Path
member_file, child_file, fork = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == "fork"
if os.fork() == 0:
    def go(*_):
        if fork:
            child = os.fork()
            if child == 0:
                time.sleep(60)
                os._exit(0)
            child_file.with_suffix(".tmp").write_text(str(child))
            os.replace(child_file.with_suffix(".tmp"), child_file)
        else:
            child_file.write_text("0")
        os._exit(0)
    signal.signal(signal.SIGUSR1, go)
    member_file.with_suffix(".tmp").write_text(str(os.getpid()))
    os.replace(member_file.with_suffix(".tmp"), member_file)
    while True:
        time.sleep(1)
os._exit(0)
"""


@pytest.mark.parametrize("fork", [True, False])
@pytest.mark.parametrize("after_listing", [1, 2])
def test_d_a_member_born_during_the_check_is_running(tmp_path, monkeypatch, after_listing, fork):
    # A member (not the leader) forks a child and exits right after listing 1 (or 2) is taken, before its own read;
    # the child, alive, is in no earlier listing. After 1: pass 2 must read listing 2. After 2 (the member first
    # listed in listing 2, as if born during pass 1): listing 3's new pids must be read. The deadline is widened so
    # it can never be the reason; without the fork the same steps prove absence.
    member_file, child_file = tmp_path / "member.pid", tmp_path / "child.pid"
    leader = _leader(MEMBER, member_file, child_file, "fork" if fork else "exit")
    child = 0
    try:
        _until(lambda: member_file.exists() and observe_unreaped_child_exit(leader) is not None)
        member = int(member_file.read_text())
        assert os.getsid(member) == leader.pid
        original, calls = os.scandir, []

        class Listing:
            def __init__(self, entries):
                self.entries = entries

            def __enter__(self):
                return iter(self.entries)

            def __exit__(self, *exc):
                return False

        def scandir(path):
            if str(path) != "/proc":
                return original(path)
            with original(path) as entries:
                listed = list(entries)
            calls.append(len(listed))
            if len(calls) == 1 and after_listing == 2:
                # The member is left out of listing 1: in this model it was born just after listing 1 was taken,
                # so pass 1 does not read it; it is first listed in listing 2.
                listed = [entry for entry in listed if entry.name != str(member)]
            if len(calls) == after_listing:
                os.kill(member, signal.SIGUSR1)
                _until(lambda: child_file.exists() and _state(member) in {None, b"Z"})
            return Listing(listed)

        monkeypatch.setattr(identity, "SESSION_OBSERVATION_SECONDS", 30)
        monkeypatch.setattr(os, "scandir", scandir)
        answer = identity.process_group_execution_absent(leader.pid)
        monkeypatch.undo()
        child = int(child_file.read_text())
        assert len(calls) >= after_listing
        if fork:
            assert _state(child) in {b"S", b"R"} and os.getsid(child) == leader.pid
        assert answer is (not fork)
    finally:
        _end(leader, child)
        try:
            os.waitpid(int(member_file.read_text()), os.WNOHANG)  # Only if this process became its subreaper.
        except (ChildProcessError, FileNotFoundError, ValueError):
            pass


def test_e_the_forced_speech_stop_under_churn_ends_stopped_and_connect_is_ready(tmp_path, monkeypatch, churn):
    from .test_speech_stop_sw23b import (
        test_a_forced_stop_ends_registered_workers_says_what_it_ended_and_connect_starts_again as forced_stop)
    forced_stop(tmp_path, monkeypatch)  # Asserts "stopped" after the stop and "ready" after Connect.


@pytest.mark.parametrize("swept", [False, True])
def test_e_the_forced_stop_of_a_silent_gateway_under_churn_then_connect_is_ready(tmp_path, monkeypatch, churn,
                                                                                   swept):
    from .test_speech_stop_sw23b import (
        test_a_forced_stop_of_a_gateway_that_does_not_answer_ends_it_within_the_limit_plus_the_stop as silent_stop)
    silent_stop(tmp_path, monkeypatch, swept)
