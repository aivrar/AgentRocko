"""A model server's unregistered descendants must retain its reservation."""
import os
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor
from agent_rocko import inference_model_worker as worker
from tests.foundation.test_inference_model_worker import _configuration, _owners, _port, _runtime_and_model


@pytest.mark.skipif(os.name != "posix", reason="POSIX descendant group")
def test_exited_unregistered_leader_does_not_prove_its_group_is_gone(tmp_path):
    # Keep the parent alive until the child has written its own PID. No engines,
    # network listeners, GPU allocation or arbitrary processes are involved.
    marker = tmp_path / "descendant.pid"
    child = (
        "import os,time; from pathlib import Path; "
        f"Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(20)"
    )
    program = (
        "import subprocess,sys,time; from pathlib import Path; "
        f"subprocess.Popen([sys.executable,'-B','-c',{child!r}]); "
        f"p=Path({str(marker)!r}); "
        "\nwhile not p.exists(): time.sleep(.01)"
    )
    leader = subprocess.Popen([sys.executable, "-B", "-c", program], start_new_session=True)
    try:
        leader.wait(timeout=5)
        assert marker.is_file()
        assert os.getpgid(int(marker.read_text())) == leader.pid
        assert not InferenceModelWorkerSupervisor._terminate_unregistered_process(leader)
    finally:
        # This test owns the still-live group and confirms its membership above.
        try:
            os.killpg(leader.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        leader.wait(timeout=5)


@pytest.mark.skipif(os.name != "posix", reason="POSIX group probe")
@pytest.mark.parametrize("probe_error", [PermissionError(), OSError()])
def test_unregistered_group_unknown_is_not_clean(monkeypatch, probe_error):
    class ReapedChild:
        pid = 424242

        def poll(self):
            return 0

    def probe(pid, sig):
        assert (pid, sig) == (424242, 0)
        raise probe_error

    monkeypatch.setattr(os, "killpg", probe)
    assert not InferenceModelWorkerSupervisor._terminate_unregistered_process(ReapedChild())


@pytest.mark.skipif(os.name != "posix", reason="POSIX leader-exit race")
def test_leader_exit_during_lookup_still_checks_surviving_group(monkeypatch):
    states = iter([None, 0])
    child = SimpleNamespace(pid=424242, poll=lambda: next(states))
    probes = []

    def vanished(pid):
        raise ProcessLookupError()

    import agent_rocko.process_identity as process_identity
    monkeypatch.setattr(os, "getpgid", vanished)
    monkeypatch.setattr(os, "killpg", lambda pid, sig: probes.append((pid, sig)))
    monkeypatch.setattr(process_identity, "_linux_session_absent", lambda _sid: False)
    assert not InferenceModelWorkerSupervisor._terminate_unregistered_process(child)
    assert probes == [(424242, 0)]


@pytest.mark.parametrize("outcome", ["no_child", "cleanup_confirmed", "cleanup_unknown"])
def test_launch_guard_covers_spawn_until_binding_or_proven_cleanup(tmp_path, monkeypatch, outcome):
    config = _configuration(_port())
    runtime, model = _runtime_and_model(tmp_path, config)
    owner, containment, lifecycle, broker = _owners(tmp_path)
    supervisor = InferenceModelWorkerSupervisor(
        config, runtime=runtime, model=model, cache_root=tmp_path / "cache",
        run_root=tmp_path / "run", log_root=tmp_path / "logs", containment=containment,
        worker_lifecycle=lifecycle, resource_broker=broker,
        resource_owner_instance_id=owner, require_linux=False,
    )
    child = SimpleNamespace(pid=424242, poll=lambda: None)
    real_popen = worker.subprocess.Popen

    def spawn(arguments, **kwargs):
        if "serve" not in arguments:
            return real_popen(arguments, **kwargs)
        guard, = broker.activity_bindings(active_only=True)
        assert guard.activity_kind == "native_process_launch"
        if outcome == "no_child":
            raise OSError("test spawn refused")
        return child

    def register(**kwargs):
        raise OSError("test identity unavailable")

    monkeypatch.setattr(worker.subprocess, "Popen", spawn)
    monkeypatch.setattr(containment, "register", register)
    if worker.os.name == "posix":
        monkeypatch.setattr(worker.os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(supervisor, "_terminate_unregistered_process",
                        lambda process: outcome != "cleanup_unknown")
    with pytest.raises(OSError, match="test"):
        supervisor.start()
    unknown = outcome == "cleanup_unknown"
    assert broker.snapshot()["active_count"] == int(unknown)
    assert len(broker.activity_bindings(active_only=True)) == int(unknown)
    if unknown:
        receipt = supervisor._resource_receipt
        assert receipt is not None
        assert broker.model_load_phase(receipt) is not None
        # An expired lease or a generic recovery pass must not guess the child.
        broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
        assert not broker.recover_stopped_local_requests(broker.lease_view(receipt.lease_id).receipt, now_ns=receipt.expires_at_ns + 2)
        assert broker.lease_view(receipt.lease_id).status == "cleanup_required"
