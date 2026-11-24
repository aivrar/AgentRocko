"""Claude audit 3 (2026-09-27) regressions in Codex C013-C044 source work."""

import ast
import logging
import os
from pathlib import Path
import sqlite3

import pytest

import agent_rocko.omni_application_services as services
import agent_rocko.omni_result_spool as spool_module
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.bounded_subprocess_output import BoundedSubprocessLogFile

from .test_omni_application_services import _context, _generic_payload, _generic_system
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


def _slots(operations):
    with sqlite3.connect(operations.database_path.with_suffix(".private-results.sqlite3")) as connection:
        return connection.execute("SELECT COUNT(*) FROM results").fetchone()[0]


def _fail_import(monkeypatch):
    monkeypatch.setattr(services, "import_generic_omni_result",
                        lambda **k: (_ for _ in ()).throw(OSError("import failed")))


def test_cancelling_an_unfinished_generic_operation_releases_its_result_slot(tmp_path, monkeypatch):
    registry, manager, _, operations, source = _generic_system(tmp_path)
    monkeypatch.setattr(spool_module, "MAX_PENDING_RESULTS", 1)
    _fail_import(monkeypatch)
    request = _generic_payload(source.artifact_id)
    assert not registry.invoke("omni.generate", _context(), request).ok
    blocked = registry.invoke("omni.generate", _context(), _generic_payload(
        source.artifact_id, operation_id="second-operation", idempotency_key="second-request"))
    assert blocked.error_code == "omni.result_retention_unavailable"
    # The refusal tells the user to cancel; cancelling must actually free capacity.
    cancelled = registry.invoke("omni.generate", _context(), {
        "action": "cancel", "operation_id": request["operation_id"], "engine_id": "audio_lab"})
    assert cancelled.ok, cancelled.as_dict()
    assert operations.load("omni:" + request["operation_id"]).document["state"] == "cancelled"
    assert _slots(operations) == 0
    third = registry.invoke("omni.generate", _context(), _generic_payload(
        source.artifact_id, operation_id="third-operation", idempotency_key="third-request"))
    assert third.error_code == "omni.output_persistence_failed"
    assert manager.invoke_count == 2


def test_cancel_that_races_a_returning_invocation_reports_cancelled(tmp_path):
    registry, manager, _, operations, source = _generic_system(tmp_path)
    request = _generic_payload(source.artifact_id)

    def cancel_during_call(*_args):
        cancelled = registry.invoke("omni.generate", _context(), {
            "action": "cancel", "operation_id": request["operation_id"], "engine_id": "audio_lab"})
        assert cancelled.ok, cancelled.as_dict()

    manager.on_invoke = cancel_during_call
    result = registry.invoke("omni.generate", _context(), request)
    assert result.ok, result.as_dict()
    assert operations.load("omni:" + request["operation_id"]).document["state"] == "cancelled"
    assert _slots(operations) == 0


def test_recover_releases_a_slot_left_by_an_invocation_interrupted_by_restart(tmp_path, monkeypatch):
    registry, manager, artifacts, operations, source = _generic_system(tmp_path)
    monkeypatch.setattr(spool_module, "MAX_PENDING_RESULTS", 1)
    request = _generic_payload(source.artifact_id)

    def process_dies(*_args):
        raise KeyboardInterrupt  # Nothing after this point runs in the dying process.

    manager.on_invoke = process_dies
    with pytest.raises(KeyboardInterrupt):
        registry.invoke("omni.generate", _context(), request)
    manager.on_invoke = None
    key = "omni:" + request["operation_id"]
    assert operations.load(key).document["state"] == "reserved" and _slots(operations) == 1
    recovery = {"action": "recover", "operation_id": request["operation_id"]}
    # In the same service instance the invocation might still be live: leave it.
    assert registry.invoke("omni.generate", _context(), recovery).error_code == "omni.output_not_recoverable"
    assert operations.load(key).document["state"] == "reserved" and _slots(operations) == 1

    restarted = build_application_service_registry((services.build_omni_generation_application_service_binding(
        None, artifacts, operations, generic_manager=manager),))
    result = restarted.invoke("omni.generate", _context(), recovery)
    assert result.error_code == "omni.output_not_recoverable"
    assert operations.load(key).document["state"] == "indeterminate"
    assert _slots(operations) == 0
    fresh = restarted.invoke("omni.generate", _context(), _generic_payload(
        source.artifact_id, operation_id="after-restart", idempotency_key="after-restart"))
    assert fresh.ok, fresh.as_dict()
    assert manager.invoke_count == 2  # The interrupted request was never replayed.


def _gateway_finalize(namespace):
    path = Path(__file__).parents[2] / "engines/tts_server/server/tts_api_server.py"
    body = [node for node in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name in {"_stop_worker_log", "_finalize_worker"}]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), namespace)
    return namespace["_finalize_worker"]


@pytest.mark.parametrize("monitor_stops", [True, False])
def test_worker_that_dies_during_inference_stops_its_log_monitor(manager_env, monkeypatch, monitor_stops):
    import asyncio
    manager, _ = manager_env
    async def setup():
        return await manager._spawn_worker_unlocked("kokoro", "cpu")
    worker = asyncio.run(setup())
    # Source237: finalize settles one exact reservation (tts_api_server._finalize_worker).
    manager.registry.mark_busy(worker.worker_id, "dying-request")
    pid, token = worker.process.pid, worker.process_start_token
    worker.process.wait()  # simulated dead child, with recorded identity
    monitor, handle = worker.log_monitor, worker.log_fh
    if not monitor_stops:
        def unfinished():
            raise RuntimeError("monitor still stopping")
        monkeypatch.setattr(monitor, "stop", unfinished)
    import urllib.request
    from types import SimpleNamespace
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: SimpleNamespace(close=lambda: None))
    finalize = _gateway_finalize({"registry": manager.registry, "logger": logging.getLogger("audit3"),
                                  "os": os, "worker_manager": manager})
    try:
        settled = finalize(worker, "dying-request", pid, token, ambiguous=True)
        assert handle.closed
        if monitor_stops:
            assert settled and not monitor.running and worker.log_monitor is None
            assert manager.registry.get(worker.worker_id) is None
        else:
            # Ownership kept for a later cleanup, as the old status == "dead" check meant.
            assert not settled and manager.registry.get(worker.worker_id) is worker
    finally:
        BoundedSubprocessLogFile.stop(monitor)
    assert not monitor.running
