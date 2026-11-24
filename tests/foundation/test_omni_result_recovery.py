"""Recover a captured private result without repeating inference or needing a model."""

import sqlite3

import pytest

import agent_rocko.omni_application_services as services
import agent_rocko.omni_result_spool as spool_module
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.omni_result_spool import OmniResultSpool

from .test_omni_application_services import _context, _generic_payload, _generic_system
from .test_omni_private_worker import _configuration, _manager


@pytest.mark.parametrize("fault", ["artifact_import", "completion_commit", "worker_log"])
def test_generic_result_survives_failure_and_restart_without_loaded_worker(tmp_path, monkeypatch, fault):
    registry, manager, artifacts, operations, source = _generic_system(tmp_path)
    request = _generic_payload(source.artifact_id)
    if fault == "artifact_import":
        original = services.import_generic_omni_result
        monkeypatch.setattr(services, "import_generic_omni_result", lambda **k: (_ for _ in ()).throw(OSError("import failed")))
    elif fault == "completion_commit":
        original = operations.save
        def fail(*args, **kwargs):
            if args[1]["state"] == "completed":
                raise OSError("commit failed")
            return original(*args, **kwargs)
        monkeypatch.setattr(operations, "save", fail)
    else:
        original = manager.invoke
        def fail(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("worker logging failed after captured result")
        monkeypatch.setattr(manager, "invoke", fail)
    assert not registry.invoke("omni.generate", _context(), request).ok
    assert manager.invoke_count == 1
    document = operations.load("omni:" + request["operation_id"]).document
    spool = OmniResultSpool(operations.database_path.with_suffix(".private-results.sqlite3"))
    assert spool.load(document)[0]["audio_base64"]
    if fault == "artifact_import":
        monkeypatch.setattr(services, "import_generic_omni_result", original)
    elif fault == "completion_commit":
        monkeypatch.setattr(operations, "save", original)
    # Fresh binding with no worker manager: recovery must not query/load/invoke one.
    restarted = build_application_service_registry((services.build_omni_generation_application_service_binding(
        None, artifacts, operations, generic_manager=None),))
    recovery = {"action": "recover", "operation_id": request["operation_id"]}
    assert not restarted.invoke("omni.generate", _context("other-owner"), recovery).ok
    result = restarted.invoke("omni.generate", _context(), recovery)
    assert result.ok, result.as_dict()
    assert result.result["artifacts"]
    assert manager.invoke_count == 1
    assert restarted.invoke("omni.generate", _context(), recovery).result == result.result
    with pytest.raises(FileNotFoundError):
        spool.load(document)


def test_spool_capacity_blocks_inference_and_integrity_failure_never_regenerates(tmp_path, monkeypatch):
    registry, manager, _, operations, source = _generic_system(tmp_path)
    monkeypatch.setattr(spool_module, "MAX_PENDING_RESULTS", 1)
    original = services.import_generic_omni_result
    monkeypatch.setattr(services, "import_generic_omni_result", lambda **k: (_ for _ in ()).throw(OSError("import failed")))
    request = _generic_payload(source.artifact_id)
    assert not registry.invoke("omni.generate", _context(), request).ok
    second = _generic_payload(source.artifact_id, operation_id="second-operation", idempotency_key="second-request")
    blocked = registry.invoke("omni.generate", _context(), second)
    assert not blocked.ok and blocked.error_code == "omni.result_retention_unavailable"
    assert manager.invoke_count == 1

    monkeypatch.setattr(services, "import_generic_omni_result", original)
    with sqlite3.connect(operations.database_path.with_suffix(".private-results.sqlite3")) as connection:
        connection.execute("UPDATE results SET result=?", (b'{"audio_base64":"tampered"}',))
    result = registry.invoke("omni.generate", _context(), {"action": "recover", "operation_id": request["operation_id"]})
    assert not result.ok
    assert manager.invoke_count == 1


def test_private_worker_captures_response_before_logging_without_degrading_loaded_model(tmp_path, monkeypatch):
    manager, containment, lifecycle, _ = _manager(tmp_path)
    configuration = _configuration()
    captured = []
    try:
        manager.start(configuration)
        manager.load(configuration.worker_id)
        worker = manager._require_worker(configuration.worker_id)
        emit = worker._emit
        def fail_completed_log(**kwargs):
            if kwargs.get("event_type") == "omni.worker.invoke.completed":
                raise OSError("log unavailable")
            return emit(**kwargs)
        monkeypatch.setattr(worker, "_emit", fail_completed_log)
        with pytest.raises(OSError, match="log unavailable"):
            manager.invoke(configuration.worker_id, invocation_id="retained-chat", mode="chat",
                           payload={"text": "hello"}, result_sink=captured.append)
        assert captured[0]["status"] == "ok"
        assert lifecycle.get(configuration.worker_id).state == "loaded"
    finally:
        manager.stop_all()
    assert not containment.active()


def test_ended_invocation_without_a_response_releases_empty_slot_but_never_replays(tmp_path):
    registry, manager, _, operations, source = _generic_system(tmp_path)
    manager.raise_on_call = 1
    request = _generic_payload(source.artifact_id)
    assert not registry.invoke("omni.generate", _context(), request).ok
    with sqlite3.connect(operations.database_path.with_suffix(".private-results.sqlite3")) as connection:
        assert connection.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0
    retry = registry.invoke("omni.generate", _context(), request)
    assert not retry.ok and retry.error_code == "omni.indeterminate_prior_attempt"
    assert manager.invoke_count == 1
