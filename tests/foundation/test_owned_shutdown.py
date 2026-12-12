from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import agent_rocko.distro_containment as containment_module
from agent_rocko.distro_containment import DistroContainmentError, DistroProcessContainment
from agent_rocko.guardian_runtime import GuardianRuntimeError

from .test_guardian_runtime import _controller


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux process identity and zombie regressions")
CHILD = (sys.executable, "-c", "import time; time.sleep(60)")


def _now():
    return max(time.time_ns(), 1)


def _containment(root):
    return DistroProcessContainment(root / "containment.sqlite3", distro_instance_id="owned-shutdown-test")


def _launch(containment, root, argv=CHILD):
    return containment.launch(
        argv, component_id="owned-child", operation_id="owned-operation",
        cwd=root, observed_at_ns=_now(),
    )


def _state(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return None


def _until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return
        assert time.monotonic() < deadline, "process condition did not become true before deadline"
        time.sleep(0.01)


def _cleanup(process):
    try:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            process.kill()
        except ProcessLookupError:
            pass
    finally:
        process.wait(timeout=10)


@pytest.mark.parametrize("method", ["stop_exact", "stop_all"])
def test_first_stop_reaps_owned_child_before_caller_wait(tmp_path, method):
    containment = _containment(tmp_path)
    process, record = _launch(containment, tmp_path)
    try:
        if method == "stop_exact":
            terminal, survivor = containment.stop_exact(
                record, observed_at_ns=_now(), graceful_timeout_seconds=0.05,
                force_timeout_seconds=2,
            )
            assert terminal is not None
            assert survivor is None
        else:
            terminal, survivors, cgroup_pids = containment.stop_all(
                observed_at_ns=_now(), graceful_timeout_seconds=0.05,
                force_timeout_seconds=2,
            )
            assert len(terminal) == 1
            assert survivors == ()
            assert cgroup_pids == ()
        # Inspect without poll/wait: the containment owner must already have reaped.
        assert process.returncode is not None
        assert _state(process.pid) is None
        assert containment.active() == ()
        assert containment._owned_processes == {}
        assert containment._launch_slots == {}
        assert process.wait(timeout=1) == process.returncode
    finally:
        _cleanup(process)


@pytest.mark.parametrize("recreated", [False, True])
def test_nonowner_stop_preserves_actual_owners_wait(tmp_path, recreated):
    owner = _containment(tmp_path)
    if recreated:
        process, record = _launch(owner, tmp_path)
    else:
        process = subprocess.Popen(CHILD, start_new_session=True)
    try:
        if not recreated:
            record = owner.register(
                component_id="owned-child", operation_id="owned-operation",
                pid=process.pid, process_group_id=os.getpgid(process.pid),
                observed_at_ns=_now(),
            )
        stopper = _containment(tmp_path) if recreated else owner
        terminal, survivor = stopper.stop_exact(
            record, observed_at_ns=_now(), graceful_timeout_seconds=0.05,
            force_timeout_seconds=0.1,
        )
        _until(lambda: _state(process.pid) == "Z")
        assert terminal is not None
        assert terminal.terminal_reason == "exact_process_stop"
        assert survivor is None
        assert process.returncode is None
        assert stopper._owned_processes == {}
        assert stopper.active() == ()
        process.wait(timeout=5)
        repeat_active, survivor = stopper.stop_exact(
            record, observed_at_ns=_now(), graceful_timeout_seconds=0,
            force_timeout_seconds=0,
        )
        assert repeat_active is None
        assert survivor is None
        repeat_terminal, survivor = stopper.stop_exact(
            terminal, observed_at_ns=_now(), graceful_timeout_seconds=0,
            force_timeout_seconds=0,
        )
        assert repeat_terminal == terminal
        assert survivor is None
        assert stopper.active() == ()
        if recreated:
            owner.stop_exact(record, observed_at_ns=_now(), graceful_timeout_seconds=0, force_timeout_seconds=0)
            assert owner._owned_processes == {}
    finally:
        _cleanup(process)


def test_zero_force_timeout_reaps_an_already_zombie_owned_child(tmp_path):
    containment = _containment(tmp_path)
    process, record = _launch(containment, tmp_path)
    try:
        os.kill(process.pid, signal.SIGKILL)
        _until(lambda: _state(process.pid) == "Z")
        assert process.returncode is None
        terminal, survivor = containment.stop_exact(
            record, observed_at_ns=_now(), graceful_timeout_seconds=0,
            force_timeout_seconds=0,
        )
        assert terminal is not None
        assert survivor is None
        assert process.returncode == -signal.SIGKILL
        assert _state(process.pid) is None
        assert containment._owned_processes == {}
    finally:
        _cleanup(process)


def test_group_force_kills_term_ignoring_descendant_before_leader_identity_is_lost(tmp_path):
    containment = _containment(tmp_path)
    ready = tmp_path / "descendant-ready"
    descendant_script = (
        "import os, signal, sys, time; from pathlib import Path; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)"
    )
    leader_script = (
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]]); "
        "time.sleep(60)"
    )
    process, record = _launch(
        containment, tmp_path,
        (sys.executable, "-c", leader_script, descendant_script, str(ready)),
    )
    try:
        _until(lambda: ready.exists() and bool(ready.read_text()))
        descendant_pid = int(ready.read_text())
        assert os.getpgid(descendant_pid) == record.process_group_id
        assert _state(descendant_pid) not in (None, "Z")
        # Leave the leader observable as a zombie, with a proven live descendant.
        os.kill(process.pid, signal.SIGTERM)
        _until(lambda: _state(process.pid) == "Z")
        assert _state(descendant_pid) not in (None, "Z")
        terminal, survivor = containment.stop_exact(
            record, observed_at_ns=_now(), graceful_timeout_seconds=0.05,
            force_timeout_seconds=2,
        )
        assert terminal is not None
        assert survivor is None
        assert process.returncode is not None
        _until(lambda: _state(descendant_pid) in (None, "Z"))
        assert containment._owned_processes == {}
    finally:
        # Also clean the descendant if a regression reaped the leader too early.
        try:
            os.killpg(record.process_group_id, signal.SIGKILL)
        except ProcessLookupError:
            pass
        finally:
            _cleanup(process)


def test_owned_capacity_refuses_before_spawn_and_recovers_after_stop(monkeypatch, tmp_path):
    containment = _containment(tmp_path)
    monkeypatch.setattr(containment_module, "MAX_CONTAINED_PROCESSES", 1)
    first, record = _launch(containment, tmp_path)
    second = None
    try:
        def forbidden_spawn(*args, **kwargs):
            pytest.fail("capacity rejection must happen before Popen")

        with monkeypatch.context() as scoped:
            scoped.setattr(containment_module.subprocess, "Popen", forbidden_spawn)
            with pytest.raises(DistroContainmentError, match="owned process handle limit"):
                _launch(containment, tmp_path)
        assert len(containment._owned_processes) == 1
        assert containment._launch_slots == {}
        terminal, survivor = containment.stop_exact(
            record, observed_at_ns=_now(), graceful_timeout_seconds=0.05,
            force_timeout_seconds=2,
        )
        assert terminal is not None and survivor is None
        assert first.returncode is not None
        assert containment._owned_processes == {}
        second, _ = _launch(containment, tmp_path)
        assert len(containment._owned_processes) == 1
        assert containment._launch_slots == {}
    finally:
        try:
            if second is not None:
                _cleanup(second)
        finally:
            _cleanup(first)


def test_registration_failure_reaps_actual_child_and_frees_slot(monkeypatch, tmp_path):
    containment = _containment(tmp_path)
    monkeypatch.setattr(containment_module, "MAX_CONTAINED_PROCESSES", 1)
    popen = subprocess.Popen
    children = []
    recovered = None

    def capture(*args, **kwargs):
        process = popen(*args, **kwargs)
        children.append(process)
        return process

    def reject_registration(**kwargs):
        raise DistroContainmentError("fixture registration failure")

    try:
        with monkeypatch.context() as scoped:
            scoped.setattr(containment_module.subprocess, "Popen", capture)
            scoped.setattr(containment, "register", reject_registration)
            with pytest.raises(DistroContainmentError, match="fixture registration failure"):
                _launch(containment, tmp_path)
        assert len(children) == 1
        assert children[0].returncode is not None
        assert _state(children[0].pid) is None
        assert containment._owned_processes == {}
        assert containment._launch_slots == {}
        recovered, _ = _launch(containment, tmp_path)
        assert len(containment._owned_processes) == 1
    finally:
        try:
            if recovered is not None:
                _cleanup(recovered)
        finally:
            for child in children:
                _cleanup(child)


def test_guardian_retains_handle_when_owner_wait_times_out(monkeypatch, tmp_path):
    containment, controller, active_root, _ = _controller(tmp_path)
    try:
        started = controller.start_active("promotion-timeout", "build-timeout", active_root, observed_at_ns=_now())
        assert started.status == "passed"
        record, = containment.active()
        key = (record.pid, record.process_start_token)
        process = controller._local_processes[key]

        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(CHILD, 5)

        with monkeypatch.context() as scoped:
            scoped.setattr(process, "wait", timeout)
            with pytest.raises(GuardianRuntimeError, match="could not be reaped"):
                controller.stop_active("promotion-timeout", "build-timeout", observed_at_ns=_now())
        assert controller._local_processes[key] is process
        assert controller.state_path.exists()
    finally:
        for child in tuple(controller._local_processes.values()):
            _cleanup(child)


def test_guardian_refreshes_survivor_after_actual_owner_wait(monkeypatch, tmp_path):
    containment, controller, active_root, _ = _controller(tmp_path)
    try:
        started = controller.start_active("promotion-refresh", "build-refresh", active_root, observed_at_ns=_now())
        assert started.status == "passed"
        record, = containment.active()
        key = (record.pid, record.process_start_token)
        process = controller._local_processes[key]
        # A new containment instance has the record but cannot reap this owner.
        observer = DistroProcessContainment(
            tmp_path / "containment.sqlite3",
            distro_instance_id="runtime-controller-distro",
        )
        observations = []

        def stop_as_nonowner(item, **kwargs):
            result = observer.stop_exact(
                item, observed_at_ns=kwargs["observed_at_ns"],
                graceful_timeout_seconds=0, force_timeout_seconds=0,
            )
            observations.append((process.returncode, result))
            return result

        with monkeypatch.context() as scoped:
            scoped.setattr(containment, "stop_exact", stop_as_nonowner)
            stopped = controller.stop_active("promotion-refresh", "build-refresh", observed_at_ns=_now())
        assert len(observations) == 2
        assert observations[0][0] is None
        assert observations[0][1][0] is None
        assert observations[0][1][1] is not None
        assert observations[1][0] is not None
        assert observations[1][1][0] is not None
        assert observations[1][1][1] is None
        assert stopped.status == "passed"
        assert process.returncode is not None
        assert key not in controller._local_processes
        assert not controller.state_path.exists()
        assert containment.active() == ()
    finally:
        # The controller may have released its handle on success.
        children = list(controller._local_processes.values())
        if "process" in locals() and process not in children:
            children.append(process)
        for child in children:
            _cleanup(child)
