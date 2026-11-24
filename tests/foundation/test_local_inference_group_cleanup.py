"""Cleanup retains capacity until the recorded child group is really gone."""
import ctypes
import os
import signal
import subprocess
import sys
import time

import pytest

from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.inference_model_worker import (
    InferenceModelWorkerSupervisor, inference_model_worker_definition,
)
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from tests.foundation.test_inference_model_worker import _configuration, _owners, _port, _runtime_and_model
from tests.foundation.test_resource_governed_native_process import _broker, _request


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="real Linux orphan groups")


@pytest.fixture
def orphan_owner():
    # Reap only this fixture's descendants; do not leave zombies to WSL's init.
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    assert libc.prctl(37, ctypes.byref(previous), 0, 0, 0) == 0
    assert libc.prctl(36, 1, 0, 0, 0) == 0
    children = []

    def reap(marker):
        pid = int(marker.read_text())
        if pid in children:
            return
        os.kill(pid, signal.SIGKILL)
        assert os.waitpid(pid, 0)[0] == pid
        children.append(pid)

    yield reap
    assert libc.prctl(36, previous.value, 0, 0, 0) == 0


def _program(marker, *, stay=False, separate_group=False):
    child = ("import os,signal,time; from pathlib import Path; "
             + ("os.setpgrp(); " if separate_group else "") +
             "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
             f"Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(30)")
    return ("import subprocess,sys,time; from pathlib import Path; "
            f"subprocess.Popen([sys.executable,'-B','-c',{child!r}]); "
            f"p=Path({str(marker)!r})\n"
            "while not p.exists(): time.sleep(.01)\n"
            f"time.sleep({30 if stay else .3})")


@pytest.mark.parametrize("mode", ["normal", "timeout", "cancel"])
@pytest.mark.parametrize("borrowed", [False, True])
@pytest.mark.parametrize("separate_group", [False, True], ids=["same-group", "new-group"])
def test_runner_never_releases_a_surviving_group(tmp_path, orphan_owner, mode, borrowed, separate_group):
    marker = tmp_path / "child.pid"
    broker = _broker(tmp_path)
    request = _request("orphan")
    receipt = broker.admit(request, now_ns=time.time_ns()).receipt if borrowed else None
    phase = broker.acquire_model_load(receipt, now_ns=time.time_ns()) if borrowed else None
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")

    class CancelAfterSpawn:
        def is_set(self):
            return marker.exists()

    try:
        arguments = [sys.executable, "-B", "-c", _program(marker, stay=mode != "normal", separate_group=separate_group)]
        options = dict(cwd=tmp_path, timeout_seconds=.8 if mode == "timeout" else 5,
                       cancellation=CancelAfterSpawn() if mode == "cancel" else None)
        with pytest.raises(RuntimeError, match="group|cleanup"):
            if borrowed:
                runner.run_borrowed(receipt, arguments, execution_id="orphan", **options)
            else:
                runner.run(request, arguments, **options)
        view, = broker.active_leases()
        binding, = broker.process_bindings(active_only=True)
        child_pid = int(marker.read_text())
        assert os.getsid(child_pid) == binding.process_group_id
        assert os.getpgid(child_pid) == (child_pid if separate_group else binding.process_group_id)
        if borrowed:
            assert broker.model_load_phase(receipt) == phase
        assert not broker.recover_stopped_local_requests(view.receipt, now_ns=time.time_ns())
    finally:
        if marker.exists():
            orphan_owner(marker)
    view, = broker.active_leases()
    assert broker.recover_stopped_local_requests(view.receipt, now_ns=time.time_ns())
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("whole_distro", [False, True])
@pytest.mark.parametrize("separate_group", [False, True], ids=["same-group", "new-group"])
def test_containment_retains_orphan_after_leader_exit(tmp_path, orphan_owner, whole_distro, separate_group):
    marker = tmp_path / "child.pid"
    containment = DistroProcessContainment(tmp_path / "containment.db", distro_instance_id="test-group")
    process, record = containment.launch(
        [sys.executable, "-B", "-c", _program(marker, separate_group=separate_group)], component_id="test-component",
        operation_id="test-operation", cwd=tmp_path, observed_at_ns=time.time_ns(),
    )
    process.wait(timeout=5)
    try:
        if whole_distro:
            stopped, survivors, _ = containment.stop_all(observed_at_ns=time.time_ns(), graceful_timeout_seconds=0)
            assert stopped == ()
            assert survivors == (record,)
        else:
            assert containment.stop_exact(record, observed_at_ns=time.time_ns()) == (None, record)
        assert containment.active() == (record,)
    finally:
        orphan_owner(marker)
    _, survivor = containment.stop_exact(record, observed_at_ns=time.time_ns())
    assert survivor is None
    assert not containment.active()


@pytest.mark.parametrize("separate_group", [False, True], ids=["same-group", "new-group"])
def test_restarted_worker_cleans_expired_cold_lease_only_after_group_exit(tmp_path, orphan_owner, separate_group):
    config = _configuration(_port())
    runtime, model = _runtime_and_model(tmp_path, config)
    owner, containment, lifecycle, broker = _owners(tmp_path)
    options = dict(runtime=runtime, model=model, cache_root=tmp_path / "cache",
                   run_root=tmp_path / "run", log_root=tmp_path / "logs",
                   containment=containment, worker_lifecycle=lifecycle,
                   resource_broker=broker, resource_owner_instance_id=owner, require_linux=False)
    first = InferenceModelWorkerSupervisor(config, **options)
    snapshot = lifecycle.reserve(
        inference_model_worker_definition(config), holder_id="inference-model-manager",
        operation_id=config.operation_id, command_id="reserve-test", observed_at_ns=time.time_ns(),
        lease_duration_ns=60_000_000_000,
    )
    first._admit_resources(snapshot, deadline=time.monotonic() + 10, cancellation_requested=None)
    receipt = first._resource_receipt
    phase = broker.acquire_model_load(receipt, now_ns=time.time_ns())
    marker = tmp_path / "child.pid"
    process, record = containment.launch(
        [sys.executable, "-B", "-c", _program(marker, separate_group=separate_group)], component_id=config.component_id,
        operation_id=config.operation_id, cwd=tmp_path, observed_at_ns=time.time_ns(),
    )
    snapshot = lifecycle.attach_process(first.worker_id, record, expected_generation=snapshot.generation,
                                       command_id="attach-test", observed_at_ns=time.time_ns())
    first._bind_resource_process(record)
    process.wait(timeout=5)
    broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
    restarted = InferenceModelWorkerSupervisor(config, **options)
    assert restarted._recover_resource_receipt(snapshot) is None  # Never adopt an expired lease.
    try:
        restarted.stop(raise_on_survivors=False)
        assert broker.lease_view(receipt.lease_id).status == "cleanup_required"
        assert broker.model_load_phase(receipt) == phase
        assert containment.active() == (record,)
    finally:
        orphan_owner(marker)
    restarted.stop()
    assert not containment.active()
    assert broker.snapshot()["active_count"] == 0
    assert broker.model_load_phase(broker.lease_view(receipt.lease_id).receipt) is None


def test_external_launcher_retains_original_wait_owner_for_clean_stop(tmp_path):
    containment = DistroProcessContainment(tmp_path / "containment.db", distro_instance_id="test-owned")
    process = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        with pytest.raises(RuntimeError, match="differs"):
            containment.register(component_id="test", operation_id="test", pid=process.pid + 1,
                                 process_group_id=process.pid, process_owner=process, observed_at_ns=time.time_ns())
        assert not containment.active()
        record = containment.register(component_id="test", operation_id="test", pid=process.pid,
                                      process_group_id=process.pid, process_owner=process, observed_at_ns=time.time_ns())
        stopped, survivor = containment.stop_exact(record, observed_at_ns=time.time_ns(),
                                                   graceful_timeout_seconds=0, force_timeout_seconds=1)
        assert survivor is None and stopped is not None
        assert process.returncode is not None
        assert not containment.active()
    finally:
        process.kill()
        process.wait(timeout=5)


def test_unknown_group_is_retained_after_leader_is_reaped(tmp_path, monkeypatch):
    containment = DistroProcessContainment(tmp_path / "containment.db", distro_instance_id="test-unknown")
    process, record = containment.launch(
        [sys.executable, "-B", "-c", "import time; time.sleep(.2)"],
        component_id="test", operation_id="test", cwd=tmp_path, observed_at_ns=time.time_ns())
    process.wait(timeout=5)
    def unreadable(group, sig):
        assert (group, sig) == (process.pid, 0)
        raise PermissionError()
    with monkeypatch.context() as patch:
        patch.setattr(os, "killpg", unreadable)
        assert containment.stop_exact(record, observed_at_ns=time.time_ns()) == (None, record)
    assert containment.stop_exact(record, observed_at_ns=time.time_ns())[1] is None
