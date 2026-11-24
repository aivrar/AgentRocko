"""Precision survives public review, worker admission and private load recovery."""

import ast
import asyncio
import json
import logging
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from typing import Annotated, Optional

from fastapi import Body, HTTPException
from fastapi.responses import JSONResponse
import pytest

from agent_rocko.tts_capacity_preflight import review_tts_capacity
from agent_rocko.tts_precision import normalize_precision
from agent_rocko.tts_placement import normalize_part_placement
from agent_rocko.tts_private_api import TtsPrivateApiClient
from tests.foundation.test_tts_application_services import _context, _registry, _Runtime
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env

SERVER = Path(__file__).parents[2] / "engines/tts_server/server"


def test_review_forwards_precision_and_unsupported_load_has_no_effect(tmp_path, monkeypatch):
    calls = []

    def request(_self, method, path, **kwargs):
        calls.append((method, path))
        return {"status": "loading", "model": "bark"}

    monkeypatch.setattr(TtsPrivateApiClient, "request_json", request)
    services, _, _ = _registry(tmp_path, _Runtime(1))
    request = {"action": "load", "model": "bark", "device": "cpu", "precision": "fp32"}
    review = services.invoke("tts.manage", _context(), {**request, "dry_run": True})
    assert review.ok and review.result["plan"]["precision"] == "fp32"
    assert not calls
    effect = {**request, "dry_run": False, "operation_id": "precision-load",
              "idempotency_key": "precision-load-key"}
    result = services.invoke("tts.manage", _context(), effect)
    assert result.ok, result
    assert len(calls) == 1 and "precision=fp32" in calls[0][1]
    replay = services.invoke("tts.manage", _context(), effect)
    assert replay.ok and len(calls) == 1
    for patch in ({"model": "kokoro"}, {"precision": "int8"}):
        denied = services.invoke("tts.manage", _context(), {**request, **patch, "dry_run": False})
        assert not denied.ok
    assert len(calls) == 1


def test_capacity_review_matches_worker_fp32_admission(manager_env, monkeypatch):
    manager, _ = manager_env
    monkeypatch.setenv("TTS_SERVER_GPU_RESERVE_GB", "1.5")
    devices = [{"id": "cuda:0", "vram_free_mb": 100_000}]
    monkeypatch.setattr(manager, "detect_devices", lambda **_: devices)
    for precision in ("auto", "fp16", "bf16", "fp32"):
        public = review_tts_capacity("bark", "cuda:0", precision=precision,
                                     observe_devices=lambda: devices)
        private = manager.assess_device_capacity("bark", "cuda:0", precision)
        assert public["estimate_mb"] == private["estimate_mb"]
        assert public["required_mb"] == private["required_mb"]
    half = manager.assess_device_capacity("bark", "cuda:0", "fp16")["estimate_mb"]
    assert manager.assess_device_capacity("bark", "cuda:0", "fp32")["estimate_mb"] == half * 2
    devices[0]["vram_free_mb"] = half + 1600
    assert manager.assess_device_capacity("bark", "cuda:0", "fp16")["status"] == "ready"
    assert manager.assess_device_capacity("bark", "cuda:0", "fp32")["status"] == "blocked"


def test_process_precision_is_exact_and_rejected_before_allocation(manager_env, monkeypatch):
    manager, processes = manager_env
    module = sys.modules[manager.__class__.__module__]
    spawn = module.subprocess.Popen
    commands = []

    def capture(command, **kwargs):
        commands.append(command)
        return spawn(command, **kwargs)

    monkeypatch.setattr(module.subprocess, "Popen", capture)

    async def run():
        initial_ports = set(manager.registry._port_pool)
        with pytest.raises(ValueError, match="internally"):
            await manager.spawn_worker("kokoro", "cpu", "fp16")
        assert manager.registry._port_pool == initial_ports and not processes
        for precision in ("fp32", "auto"):
            worker = await manager._spawn_worker_unlocked("bark", "cpu", precision)
            try:
                assert worker.precision == precision
                assert next(w for w in manager.registry.to_dict_list()
                            if w["worker_id"] == worker.worker_id)["precision"] == precision
                if precision == "auto":
                    assert "--precision" not in commands[-1]
                else:
                    assert tuple(commands[-1][-2:]) == ("--precision", "fp32")
            finally:
                await manager._force_kill(worker)

    asyncio.run(run())


def gateway(manager):
    """Execute the real routes without importing unrelated GPU/codec SDKs."""
    names = {"_load_precision", "_load_placement", "_check_explicit_capacity", "_model_load_key", "_matching_workers", "_placement_acknowledgment", "_loading_response",
             "_finish_model_load_task", "load_model", "ready", "models_status", "restart_worker", "_stop_owned_worker"}
    nodes = [n for n in ast.parse((SERVER / "tts_api_server.py").read_text(encoding="utf-8")).body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    for node in nodes:
        node.decorator_list = []
    namespace = dict(asyncio=asyncio, time=time, Optional=Optional, Annotated=Annotated, Body=Body, json=json,
                     normalize_part_placement=normalize_part_placement, HTTPException=HTTPException,
                     JSONResponse=JSONResponse, normalize_precision=normalize_precision,
                     WorkerManager=SimpleNamespace(normalize_device=lambda d: d),
                     worker_manager=manager, registry=manager.registry, WORKER_DEFAULT_DEVICE="cpu",
                     MODEL_SETUP={"bark": {}}, _model_load_tasks={}, _model_load_states={},
                     _ensure_known_model=lambda _: None, _require_runtime_content_http=lambda _: None,
                     logger=logging.getLogger(__name__))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "tts_api_server.py", "exec"), namespace)
    return namespace


def test_load_readiness_and_restart_do_not_reuse_wrong_precision():
    workers = [SimpleNamespace(worker_id="half", model="bark", device="cpu", precision="fp16",
                               status="ready", port=8001)]
    calls = []

    async def spawn(model, device, precision):
        calls.append((model, device, precision))
        worker = SimpleNamespace(worker_id="new-" + str(len(calls)), model=model, device=device,
                                 precision=precision, status="ready", port=8002)
        workers.append(worker)
        return worker

    async def kill(worker_id):
        workers[:] = [w for w in workers if w.worker_id != worker_id]
        return True

    registry = SimpleNamespace(workers_for_model=lambda _: workers, get_ready_workers=lambda _: workers,
                               all_workers=lambda: workers,
                               begin_stop=lambda _: "ready",
                               get=lambda key: next((w for w in workers if w.worker_id == key), None))
    ns = gateway(SimpleNamespace(registry=registry, spawn_worker=spawn, kill_worker=kill))

    async def run():
        before = await ns["ready"]("bark", precision="fp32")
        assert before.status_code == 503
        pending = await ns["load_model"]("bark", "cpu", wait=False, precision="fp32")
        assert pending.status_code == 202
        assert "precision=fp32" in json.loads(pending.body)["poll_url"]
        loaded = await ns["load_model"]("bark", "cpu", precision="fp32")
        assert loaded["worker_id"] == "new-1" and calls == [("bark", "cpu", "fp32")]
        assert (await ns["ready"]("bark", precision="fp32"))["workers"] == ["new-1"]
        assert (await ns["load_model"]("bark", "cpu", precision="fp16"))["workers"] == ["half"]
        status = await ns["models_status"]()
        assert {w["precision"] for w in status["models"]["bark"]["workers"]} == {"fp16", "fp32"}
        restarted = await ns["restart_worker"]("new-1")
        assert restarted["precision"] == "fp32" and calls[-1] == ("bark", "cpu", "fp32")

    asyncio.run(run())
