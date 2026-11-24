"""Death between ASR identity validation and exact reservation release."""

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
from agent_rocko import process_identity as identity
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


@pytest.mark.parametrize("group_survives", [False, True])
def test_asr_release_preserves_child_for_group_cleanup_and_retains_uncertain_resources(
    manager_env, monkeypatch, group_survives
):
    manager, _ = manager_env
    module = sys.modules["worker_manager"]
    worker = asyncio.run(manager._spawn_worker_unlocked("whisper", "cpu"))
    manager.registry.mark_busy(worker.worker_id, "job-1")
    process, monitor = worker.process, worker.log_monitor
    state = SimpleNamespace(exited=False, survives=group_survives)

    def destructive_poll():
        process.waited = True
        return 0

    process.poll = destructive_poll
    monkeypatch.setattr(
        identity, "observe_unreaped_child_exit", lambda p: 0 if state.exited else None
    )
    held = ["allocation"]
    worker.resource_launch = SimpleNamespace(stopped=lambda: held.clear())
    signals = []

    def killpg(pid, sig):
        signals.append(sig)
        if sig == 0 and not state.survives:
            raise ProcessLookupError()

    monkeypatch.setattr(module.os, "killpg", killpg)
    monkeypatch.setattr(manager, "_STOP_VERIFY_SECONDS", 0)
    source = Path("engines/tts_server/server/tts_api_server.py")
    node = next(
        n
        for n in ast.parse(source.read_text(encoding="utf-8")).body
        if isinstance(n, ast.FunctionDef) and n.name == "_asr_release"
    )

    def final_identity(w, job):
        assert w is worker and job == "job-1"
        state.exited = (
            True  # after last gateway identity check, before registry release
        )
        return "reservation-digest"

    ns = dict(
        registry=manager.registry,
        _asr_worker_identity=final_identity,
        ReceiptError=RuntimeError,
    )
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), ns)
    try:
        assert not ns["_asr_release"](worker, "job-1", "reservation-digest")
        assert not process.waited and worker.current_job == "job-1"
        if group_survives:
            with pytest.raises(RuntimeError, match="cleanup is incomplete"):
                asyncio.run(manager._cleanup_dead_worker(worker))
            assert held and manager.registry.get(worker.worker_id) is worker
            assert monitor.running and not process.stdout.closed
            assert worker.port not in manager.registry._port_pool
        else:
            asyncio.run(manager._cleanup_dead_worker(worker))
            assert not held and manager.registry.get(worker.worker_id) is None
        assert 9 in signals  # original retained group could still be signalled
    finally:
        state.survives = False
        asyncio.run(manager._cleanup_dead_worker(worker))
    assert not held and not monitor.running and process.stdout.closed
