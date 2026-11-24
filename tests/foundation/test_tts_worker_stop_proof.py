"""Speech cleanup retains exact ownership when process/group proof is missing."""
import asyncio
from types import SimpleNamespace
import sys

import pytest
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


@pytest.mark.parametrize("failure", ["surviving_group", "group_unknown", "identity_unknown"])
def test_unconfirmed_stop_keeps_identity_log_registry_and_port_for_retry(manager_env, monkeypatch, failure):
    manager, processes = manager_env
    module = sys.modules["worker_manager"]
    original_observe, original_killpg = module.observe_process_identity, module.os.killpg
    monkeypatch.setattr(manager, "_STOP_VERIFY_SECONDS", 0)
    signals = []
    def killpg(group, signal):
        signals.append(signal)
        if signal == 0 and failure == "group_unknown":
            raise PermissionError("cannot inspect group")
        if signal == 0 and failure in {"surviving_group", "reused_pid"}:
            return
        return original_killpg(group, signal)

    async def run():
        worker = await manager._spawn_worker_unlocked("kokoro", "cpu")
        process, monitor = worker.process, worker.log_monitor
        monkeypatch.setattr(module.os, "killpg", killpg)
        if failure in {"reused_pid", "identity_unknown"}:
            monkeypatch.setattr(module, "observe_process_identity", lambda *a, **kw: SimpleNamespace(
                state="running" if failure == "reused_pid" else "inaccessible",
                process_start_token="different-token"))
        try:
            with pytest.raises(RuntimeError, match="cleanup"):
                await manager._cleanup_dead_worker(worker)
            assert manager.registry.get(worker.worker_id) is worker
            assert worker.process is process and worker.process_start_token == "test-token"
            assert worker.port not in manager.registry._port_pool
            assert worker.log_monitor is monitor and monitor.running
            assert not processes[0].stdout.closed
            if failure in {"reused_pid", "identity_unknown"}:
                assert all(signal == 0 for signal in signals)  # no unrelated process signalled
        finally:
            monkeypatch.setattr(module, "observe_process_identity", original_observe)
            monkeypatch.setattr(module.os, "killpg", original_killpg)
            await manager._cleanup_dead_worker(worker)
        assert manager.registry.get(worker.worker_id) is None
        assert worker.port in manager.registry._port_pool
        assert worker.process is None and not monitor.running
        assert processes[0].stdout.closed
    asyncio.run(run())


def test_exited_leader_does_not_hide_a_live_child_group(manager_env, monkeypatch):
    manager, _ = manager_env
    module = sys.modules["worker_manager"]
    original_killpg = module.os.killpg
    signals = []
    async def run():
        worker = await manager._spawn_worker_unlocked("kokoro", "cpu")
        # Leader may have exited, but is retained unreaped before the group signal.
        monkeypatch.setattr(manager, "_STOP_VERIFY_SECONDS", 0)
        def live_group(group, signal):
            signals.append(signal)
        monkeypatch.setattr(module.os, "killpg", live_group)
        try:
            with pytest.raises(RuntimeError, match="cleanup is incomplete"):
                await manager._cleanup_dead_worker(worker)
            assert manager.registry.get(worker.worker_id) is worker
            assert 9 in signals and 0 in signals
        finally:
            monkeypatch.setattr(module.os, "killpg", original_killpg)
            await manager._cleanup_dead_worker(worker)
    asyncio.run(run())
