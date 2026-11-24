"""Whisper size controls use owned files, exact reservations and durable effects."""
import ast
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Optional

from fastapi import HTTPException
import httpx
import pytest

from agent_rocko.tts_private_api import TtsPrivateApiClient
from tests.foundation.test_tts_application_services import _context, _registry, _Runtime
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env

ID = "whisper-" + "a" * 32


def gateway(registry, *, installed=("base",), client):
    path = Path("engines/tts_server/server/tts_api_server.py")
    nodes = [n for n in ast.parse(path.read_text(encoding="utf-8")).body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
             and n.name in {"whisper_info", "_whisper_size_action", "load_whisper", "unload_whisper"}]
    for node in nodes:
        node.decorator_list = []

    def owned(size, **kwargs):
        if size not in installed:
            raise FileNotFoundError(size)
        return Path("owned") / (size + ".pt")

    namespace = dict(registry=registry, asyncio=asyncio, Optional=Optional, HTTPException=HTTPException,
                     httpx=SimpleNamespace(AsyncClient=client, HTTPError=httpx.HTTPError),
                     WHISPER_AVAILABLE_MODELS={k: {} for k in ("tiny", "base", "small", "medium", "large")},
                     WHISPER_MODEL_SIZE="base", WHISPER_ENABLED=True,
                     whisper_model_path=owned, component_content_root=lambda _: Path("owned"),
                     TtsRuntimeContentError=RuntimeError, _require_runtime_content_http=lambda _: None)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def test_exact_size_changes_reject_busy_missing_and_missing_content_before_effect(manager_env):
    manager, _ = manager_env
    module = sys.modules[manager.registry.__class__.__module__]
    worker = module.WorkerInfo(ID, "whisper", 19001, "cpu", status="ready")
    manager.registry.register(worker)
    calls = []

    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url):
            calls.append(url)
            result = {"status": "loaded", "size": "base"}
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: result)

    ns = gateway(manager.registry, client=Client)

    async def run():
        for size, target in (("base", None), ("small", ID), ("base", "whisper-" + "b" * 32)):
            with pytest.raises(HTTPException):
                await ns["load_whisper"](size, target)
        worker.status = "busy"
        with pytest.raises(HTTPException) as error:
            await ns["load_whisper"]("base", ID)
        assert error.value.status_code == 409 and not calls
        worker.status = "ready"
        assert await ns["load_whisper"]("base", ID) == {"status": "loaded", "size": "base", "worker_id": ID}
        assert len(calls) == 1 and worker.status == "ready"
        # A mismatched reply after an unload must quarantine the worker, not release it.
        with pytest.raises(HTTPException) as error:
            await ns["unload_whisper"]("base", ID)
        assert error.value.status_code == 502 and worker.status == "maintenance_failed"
        assert manager.registry.get_ready_workers("whisper") == []

    asyncio.run(run())


def test_status_preserves_unknown_and_limits_concurrent_worker_reads(manager_env):
    manager, _ = manager_env
    module = sys.modules[manager.registry.__class__.__module__]
    for index in range(6):
        manager.registry.register(module.WorkerInfo("whisper-" + f"{index:032x}", "whisper", 19000 + index, "cpu", status="ready"))
    active = peak = 0

    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            if ":19000/" in url:
                raise httpx.ReadTimeout("unknown")
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"loaded_sizes": ["base"]})

    ns = gateway(manager.registry, client=Client)
    status = asyncio.run(ns["whisper_info"]())
    assert status["installed_sizes"] == ["base"]
    assert status["workers"][0]["loaded_sizes"] is None and status["workers"][0]["observation"] == "unknown"
    assert status["loaded"] == ["base"] and 1 < peak <= 4


def test_public_size_review_confirmation_and_replay(tmp_path, monkeypatch):
    calls = []

    def request(_self, method, path, **kwargs):
        calls.append((method, path))
        if method == "GET":
            return {"installed_sizes": ["base"], "workers": [{"worker_id": ID, "device": "cpu", "status": "ready", "observation": "observed", "loaded_sizes": []}]}
        return {"status": "loaded", "size": "base", "worker_id": ID}

    monkeypatch.setattr(TtsPrivateApiClient, "request_json", request)
    services, _, _ = _registry(tmp_path, _Runtime(1))
    payload = {"action": "whisper_load", "worker_id": ID, "size": "base"}
    review = services.invoke("tts.manage", _context(), payload)
    assert review.ok and review.result["plan"]["allowed"] and not review.result["plan"]["downloads"]
    missing = services.invoke("tts.manage", _context(), {**payload, "size": "large"})
    assert missing.ok and not missing.result["plan"]["allowed"]
    effect = {**payload, "dry_run": False, "operation_id": "size-load", "idempotency_key": "size-load-key"}
    assert not services.invoke("tts.manage", _context(), effect).ok
    assert len(calls) == 2
    effect["confirmation"] = "whisper_load:" + ID + ":base"
    for _ in range(2):
        result = services.invoke("tts.manage", _context(), effect)
        assert result.ok, result
    assert calls[-1] == ("POST", "/api/whisper/base/load?worker_id=" + ID) and len(calls) == 3
