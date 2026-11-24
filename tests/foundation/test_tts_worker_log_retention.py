"""Exercise real log files with a model-free TTS worker process stand-in."""

import asyncio
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.bounded_subprocess_output import (
    BoundedSubprocessLogFile,
    BoundedSubprocessOutputError,
)


@pytest.fixture
def manager_env(tmp_path, monkeypatch):
    server = Path(__file__).resolve().parents[2] / "engines/tts_server/server"
    monkeypatch.syspath_prepend(str(server))
    for name in ("config", "model_content", "worker_registry", "worker_manager"):
        spec = importlib.util.spec_from_file_location(name, server / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
    monkeypatch.setattr(module, "WORKER_LOG_DIR", tmp_path)
    monkeypatch.setattr(module, "component_content_root", lambda _: tmp_path)
    monkeypatch.setattr(module, "app_environment", lambda: {})
    monkeypatch.setattr(module, "place_process_in_workload_cgroup", lambda _: {})
    monkeypatch.setattr(module, "observe_process_identity", lambda *a, **kw: SimpleNamespace(
        state="absent" if processes and processes[-1].waited else "running",
        exact_identity=(123456, "test-token"), process_start_token="test-token"
    ))
    monkeypatch.setattr(module.os, "getpgid", lambda _: 123456, raising=False)
    monkeypatch.setattr(module.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(module, "observe_unreaped_child_exit", lambda p: 0 if p.waited else None)
    monkeypatch.setattr("agent_rocko.process_identity.observe_unreaped_child_exit", lambda p: 0 if p.waited else None)
    monkeypatch.setattr(module, "signal_owned_child_group", lambda p, token, sig: module.os.killpg(p.pid, sig))

    def killpg(_pgid, _signal):
        if _signal == 0:
            raise ProcessLookupError()

    monkeypatch.setattr(module.os, "killpg", killpg, raising=False)
    processes = []

    class Process:
        pid = 123456

        def __init__(self, *args, stdout, **kwargs):
            self.stdout = stdout
            self.waited = False
            processes.append(self)

        def wait(self, timeout=None):
            self.waited = True
            return 0

    monkeypatch.setattr(module.subprocess, "Popen", Process)

    class SmallLog(BoundedSubprocessLogFile):
        def __init__(self, path):
            super().__init__(path, max_file_bytes=4096, retained_archives=2)

    monkeypatch.setattr(module, "BoundedSubprocessLogFile", SmallLog)
    manager = module.WorkerManager()

    async def ready(_worker):
        return None

    monkeypatch.setattr(manager, "_wait_for_healthy", ready)
    monkeypatch.setattr(manager, "_load_model", ready)
    return manager, processes


def test_worker_log_stays_bounded_and_append_survives_rotation(manager_env):
    manager, processes = manager_env

    async def run():
        worker = await manager._spawn_worker_unlocked("kokoro", "cpu")
        monitor = worker.log_monitor
        try:
            assert monitor.running
            for _ in range(3):
                processes[0].stdout.write(b"x" * 5000)
                assert monitor.check_now()
            # The inherited descriptor must append after same-inode truncation.
            processes[0].stdout.write(b"after rotation")
            assert monitor.path.read_bytes() == b"after rotation"
            assert len(list(monitor.path.parent.glob(monitor.path.name + ".*"))) == 2
            assert sum(p.stat().st_size for p in monitor.path.parent.iterdir()) <= 3 * 4096
        finally:
            await manager._force_kill(worker)
        assert processes[0].waited and processes[0].stdout.closed
        assert not monitor.running and worker.log_monitor is None

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["startup", "monitor"])
def test_failed_worker_start_releases_log_owner_and_port(manager_env, monkeypatch, failure):
    manager, processes = manager_env
    monitors = []
    start = BoundedSubprocessLogFile.start

    def observe_start(self):
        monitors.append(self)
        if failure == "monitor":
            raise RuntimeError("thread exhaustion")
        start(self)

    async def unhealthy(_worker):
        raise RuntimeError("worker startup failed")

    monkeypatch.setattr(BoundedSubprocessLogFile, "start", observe_start)
    monkeypatch.setattr(manager, "_wait_for_healthy", unhealthy)
    initial_ports = set(manager.registry._port_pool)
    with pytest.raises(RuntimeError):
        asyncio.run(manager._spawn_worker_unlocked("kokoro", "cpu"))
    assert manager.registry.all_workers() == []
    assert manager.registry._port_pool == initial_ports
    assert processes[0].waited and processes[0].stdout.closed
    assert monitors and not monitors[0].running


def test_monitor_stop_failure_keeps_exact_owner_for_retry(manager_env, monkeypatch):
    manager, _processes = manager_env

    async def run():
        worker = await manager._spawn_worker_unlocked("kokoro", "cpu")
        monitor = worker.log_monitor
        stop = monitor.stop

        def unfinished():
            raise BoundedSubprocessOutputError("monitor still stopping")

        monkeypatch.setattr(monitor, "stop", unfinished)
        try:
            with pytest.raises(BoundedSubprocessOutputError):
                await manager._force_kill(worker)
            assert manager.registry.get(worker.worker_id) is worker
            assert worker.log_monitor is monitor
            assert worker.port not in manager.registry._port_pool
        finally:
            monkeypatch.setattr(monitor, "stop", stop)
            await manager._force_kill(worker)
        assert not monitor.running and worker.log_monitor is None

    asyncio.run(run())
