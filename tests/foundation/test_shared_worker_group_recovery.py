"""Shared worker launch/stop paths retain exact groups through recovery."""
import ctypes
import os
import signal
import sys
import threading
import time

import pytest

from agent_rocko.comfy_private_supervisor import ComfyPrivateSupervisor
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.omni_private_worker import OmniPrivateWorkerSupervisor
from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor
from agent_rocko.private_worker_lifecycle import (
    PrivateWorkerLifecycleAuthority, minimax_music3_worker_definition,
    tts_gateway_worker_definition,
)
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from tests.foundation.test_resource_governed_native_process import _broker, _request


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="exact Linux group recovery")


@pytest.mark.parametrize("kind", ["comfy", "minimax", "omni"])
def test_sibling_binding_recovers_after_lost_stop_ack(tmp_path, kind):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request(kind), now_ns=time.time_ns()).receipt
    phase = broker.acquire_model_load(receipt, now_ns=time.time_ns())
    containment = DistroProcessContainment(tmp_path / "process.db", distro_instance_id="test")
    process, record = containment.launch(
        [sys.executable, "-B", "-c", "import time; time.sleep(30)"],
        component_id="test", operation_id="test", cwd=tmp_path, observed_at_ns=time.time_ns(),
    )
    cls, method, record_name = {
        "comfy": (ComfyPrivateSupervisor, "_bind_resources", "_record"),
        "minimax": (MiniMaxMusic3Supervisor, "_bind_resource_process", "_contained_record"),
        "omni": (OmniPrivateWorkerSupervisor, "_bind_resource_process", "_contained_record"),
    }[kind]
    worker = object.__new__(cls)
    worker.resource_broker = broker
    worker._resource_receipt = receipt
    worker._resource_lock = threading.RLock()
    setattr(worker, record_name, record)
    try:
        getattr(worker, method)()
        assert not broker.recover_stopped_local_requests(receipt, now_ns=time.time_ns())
        assert broker.model_load_phase(receipt) == phase
        stopped, survivor = containment.stop_exact(record, observed_at_ns=time.time_ns(),
                                                   graceful_timeout_seconds=0)
        assert stopped is not None and survivor is None
        # Simulate the owner disappearing before it writes its resource stop ACK.
        assert broker.recover_stopped_local_requests(receipt, now_ns=time.time_ns())
        assert broker.model_load_phase(receipt) is None
        assert broker.snapshot()["active_count"] == 0
    finally:
        process.kill()
        process.wait(timeout=5)


@pytest.mark.parametrize("kind", ["tts", "minimax"])
@pytest.mark.parametrize("with_lifecycle", [True, False])
def test_graceful_callback_does_not_reap_group_leader(tmp_path, monkeypatch, kind, with_lifecycle):
    # This fixture owns and reaps its orphan; no zombie is left to distro init.
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    assert libc.prctl(37, ctypes.byref(previous), 0, 0, 0) == 0
    assert libc.prctl(36, 1, 0, 0, 0) == 0
    marker = tmp_path / "child.pid"
    stop = tmp_path / "shutdown"
    child = ("import os,signal,time; from pathlib import Path; "
             "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
             f"Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(30)")
    program = ("import subprocess,sys,time; from pathlib import Path; "
               f"subprocess.Popen([sys.executable,'-B','-c',{child!r}]); "
               f"p=Path({str(stop)!r})\nwhile not p.exists(): time.sleep(.01)\n")
    containment = DistroProcessContainment(tmp_path / "process.db", distro_instance_id="test")
    lifecycle = PrivateWorkerLifecycleAuthority(tmp_path / "workers.db", containment=containment,
                                                build_id="test", instance_id="test") if with_lifecycle else None
    common = dict(source_root=tmp_path, state_root=tmp_path / "state", cache_root=tmp_path / "cache",
                  run_root=tmp_path / "run", log_root=tmp_path / "logs", containment=containment,
                  worker_lifecycle=lifecycle)
    if kind == "tts":
        worker = AgentRockoRuntimeSupervisor(**common)
        definition = tts_gateway_worker_definition(worker.tts_port)
        monkeypatch.setattr(worker, "_token", lambda: "test")
        monkeypatch.setattr(worker, "_request_graceful_shutdown", lambda: stop.touch())
    else:
        worker = MiniMaxMusic3Supervisor(**common, placement_plan={})
        definition = minimax_music3_worker_definition(worker.port)
        monkeypatch.setattr(worker, "_request", lambda *args, **kwargs: stop.touch())
    monkeypatch.setattr(worker, "cleanup_owned_processes", lambda **kwargs: ())
    snapshot = None if lifecycle is None else lifecycle.reserve(
        definition, holder_id="test", operation_id="test", command_id="reserve", observed_at_ns=time.time_ns())
    process, record = containment.launch([sys.executable, "-B", "-c", program],
        component_id=definition.component_id, operation_id="test", cwd=tmp_path, observed_at_ns=time.time_ns())
    worker._process = process
    worker._contained_record = record
    if snapshot is not None:
        worker._worker_snapshot = lifecycle.attach_process(definition.worker_id, record,
            expected_generation=snapshot.generation, command_id="attach", observed_at_ns=time.time_ns())
    deadline = time.monotonic() + 5
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(.01)
    assert marker.exists()
    child_pid = int(marker.read_text())
    reaped = threading.Event()

    def reap():
        while time.monotonic() < deadline + 10:
            try:
                result = os.waitpid(child_pid, os.WNOHANG)
            except ChildProcessError:  # Its live parent has not exited yet.
                time.sleep(.01)
                continue
            if result[0] == child_pid:
                reaped.set()
                return
            time.sleep(.01)

    reaper = threading.Thread(target=reap)
    reaper.start()
    try:
        worker.stop()
        assert not containment.active()
        assert process.returncode is not None
        assert reaped.wait(1)
        if lifecycle is not None:
            assert lifecycle.get(definition.worker_id).cleanup_verified
    finally:
        stop.touch()
        process.kill()
        process.wait(timeout=5)
        if not reaped.is_set():
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        reaper.join(timeout=5)
        assert reaped.is_set()
        assert libc.prctl(36, previous.value, 0, 0, 0) == 0
