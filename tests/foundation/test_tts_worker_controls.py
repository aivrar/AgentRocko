"""Exact worker maintenance, durable public effects and bounded diagnostics."""

import asyncio
import ast
from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from agent_rocko.tts_diagnostics import read_speech_log, MAX_TAIL_BYTES
from agent_rocko.tts_private_api import TtsPrivateApiClient
from agent_rocko.tts_static_planning import plan_tts_synthesis, TtsStaticPlanningError
from tests.foundation.test_tts_application_services import _context, _registry, _Runtime
from tests.foundation.test_tts_precision import gateway
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env

ID = "bark-" + "a" * 32


def test_uncertain_unload_is_not_advertised_as_ready(manager_env):
    manager, _ = manager_env
    module = sys.modules[manager.registry.__class__.__module__]
    worker = module.WorkerInfo(ID, "bark", 19001, "cpu", status="ready")
    manager.registry.register(worker)

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, _url):
            def bad_json():
                raise ValueError("Unparseable reply after unload")
            return SimpleNamespace(content=b"broken", raise_for_status=lambda: None, json=bad_json)

    path = Path(__file__).parents[2] / "engines/tts_server/server/tts_api_server.py"
    function = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
                    if isinstance(n, ast.AsyncFunctionDef) and n.name == "unload_worker")
    function.decorator_list = []
    ns = dict(registry=manager.registry, asyncio=asyncio, HTTPException=HTTPException,
              httpx=SimpleNamespace(AsyncClient=Client, HTTPError=RuntimeError))
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), ns)
    with pytest.raises(HTTPException) as error:
        asyncio.run(ns["unload_worker"](ID))
    assert error.value.status_code == 502
    assert worker.status == "maintenance_failed"
    assert manager.registry.get_ready_workers("bark") == []
    assert manager.registry.begin_stop(ID) == "maintenance_failed"


def test_worker_identity_and_claim_survive_restart_without_reuse(manager_env):
    manager, _ = manager_env
    module = sys.modules[manager.registry.__class__.__module__]
    first = manager.registry.next_worker_id("bark")
    replacement = module.WorkerRegistry().next_worker_id("bark")
    assert first != replacement
    worker = module.WorkerInfo(first, "bark", 19001, "cpu", status="ready")
    manager.registry.register(worker)
    assert manager.registry.begin_stop(first) == "ready"
    assert manager.registry.begin_stop(first) is None
    assert manager.registry.atomic_pick_and_mark_busy("bark", "job") is None
    manager.registry.update_health(first, status="ready")
    assert worker.status == "stopping"
    worker.status = "busy"
    assert manager.registry.begin_stop(first) is None
    worker.status = "maintenance_failed"
    assert manager.registry.begin_stop(first) == "maintenance_failed"


def test_private_failed_stop_stays_unavailable_and_can_be_explicitly_recovered(manager_env):
    manager, _ = manager_env
    module = sys.modules[manager.registry.__class__.__module__]
    worker = module.WorkerInfo(ID, "bark", 19001, "cpu", status="busy")
    manager.registry.register(worker)
    calls = []

    async def kill(key):
        calls.append(key)
        if len(calls) == 1:
            raise OSError("cleanup could not finish")
        manager.registry.unregister(key)
        return True

    ns = gateway(SimpleNamespace(registry=manager.registry, kill_worker=kill))

    async def run():
        with pytest.raises(HTTPException) as error:
            await ns["_stop_owned_worker"](ID)
        assert error.value.status_code == 409 and not calls
        worker.status = "ready"
        with pytest.raises(OSError):
            await ns["_stop_owned_worker"](ID)
        assert worker.status == "maintenance_failed"
        assert manager.registry.atomic_pick_and_mark_busy("bark", "job") is None
        await ns["_stop_owned_worker"](ID)
        with pytest.raises(HTTPException) as missing:
            await ns["_stop_owned_worker"](ID)
        assert missing.value.status_code == 404 and calls == [ID, ID]

    asyncio.run(run())


def test_worker_review_effect_confirmation_replay_and_synthesis_forwarding(tmp_path, monkeypatch):
    calls = []

    def request(_self, method, path, *, payload=None, **kwargs):
        calls.append((method, path, payload))
        if path == "/api/workers":
            return {"workers": [{"worker_id": ID, "model": "bark", "device": "cpu", "status": "ready", "precision": "fp32"}]}
        if method == "DELETE":
            return {"status": "killed", "worker_id": ID}
        if "/api/tts/" in path:
            assert payload["worker_id"] == ID
            return {"status": "completed"}
        raise AssertionError((method, path))

    monkeypatch.setattr(TtsPrivateApiClient, "request_json", request)
    services, _, _ = _registry(tmp_path, _Runtime(1))
    reviewed = services.invoke("tts.manage", _context(), {
        "action": "worker_review", "worker_action": "worker_stop", "worker_ids": [ID]})
    assert reviewed.ok and reviewed.result["allowed"]
    assert reviewed.result["plans"][0]["precision"] == "fp32"
    assert len(calls) == 1
    effect = {"action": "worker_stop", "worker_id": ID, "dry_run": False,
              "operation_id": "stop-worker", "idempotency_key": "stop-worker-key"}
    denied = services.invoke("tts.manage", _context(), effect)
    assert not denied.ok and len(calls) == 1
    effect["confirmation"] = "worker_stop:" + ID
    assert services.invoke("tts.manage", _context(), effect).ok
    assert services.invoke("tts.manage", _context(), effect).ok
    assert len(calls) == 2 and calls[-1][0] == "DELETE"
    result = services.invoke("tts.synthesize", _context(), {"action": "submit", "model": "bark",
        "request": {"text": "Worker selection", "worker_id": ID},
        "operation_id": "selected-speech", "idempotency_key": "selected-speech-key"})
    assert result.ok, result
    assert calls[-1][2]["worker_id"] == ID
    with pytest.raises(TtsStaticPlanningError):
        plan_tts_synthesis("bark", {"text": "Old handle", "worker_id": "bark-1"})


def test_diagnostic_tail_is_byte_bounded_redacted_and_handles_missing_file(tmp_path):
    path = tmp_path / "engine.log"
    assert read_speech_log(path)["exists"] is False
    path.write_bytes(b"Bearer " + b"x" * (MAX_TAIL_BYTES * 2) + b"\nlast token=private-token\n" +
                     b"hf_abcdefghijklmno\nready\n")
    tail = read_speech_log(path, 3)
    assert tail["truncated"] and len(tail["lines"]) == 3
    assert "private-token" not in str(tail) and "hf_abcdef" not in str(tail)
    assert tail["lines"][-1] == "ready"
    path.write_bytes(b"x" * (MAX_TAIL_BYTES * 2))
    assert read_speech_log(path)["lines"] == []
    with pytest.raises(ValueError):
        read_speech_log(path, 501)
    with pytest.raises(ValueError):
        read_speech_log(path, True)
