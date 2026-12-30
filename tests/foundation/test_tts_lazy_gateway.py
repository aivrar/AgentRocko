"""Explicit gateway loading uses the public registry and inert private processes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import threading
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceRegistry,
    declare_application_service_catalog,
    load_application_service_catalog,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.tts_application_services import build_tts_application_service_bindings

from .test_runtime_supervisor_lifecycle import _runtime
from .test_tts_application_services import _context


def _setup(tmp_path, monkeypatch, *, starter_override=None, operation_log=None):
    containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    script = runtime.engine_script
    source = script.read_text(encoding="utf-8")
    source = source.replace(
        'if self.path != "/api/shutdown":',
        '''if self.path.startswith("/api/models/speecht5/load?"):
            import json
            assert self.headers.get("X-TTS-API-Token") == "fixture-token"
            log = token_path.parent / "load-requests.jsonl"
            with log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"path": self.path}) + "\\n")
            body = json.dumps({"status": "loading", "model": "speecht5"}).encode()
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path != "/api/shutdown":''',
    )
    script.write_text(source, encoding="utf-8")
    store = DurableJobDocumentStore(tmp_path / "operations.sqlite3")
    starters = []

    def starter(context):
        starters.append(context.request_id)
        if starter_override is not None:
            return starter_override(context)
        return runtime.start(
            cancelled=context.cancelled,
            deadline_monotonic_ns=context.deadline_monotonic_ns,
        )

    bindings = build_tts_application_service_bindings(
        runtime, ProductArtifactStore(tmp_path / "artifacts"), store,
        runtime_starter=starter,
        operation_log=operation_log,
    )
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in bindings:
        registry.bind(binding.capability_id, binding.handler,
                      binding.status_provider, binding.stream_handler)
    registry.freeze()
    return runtime, containment, lifecycle, registry, bindings, store, starters


def _load(name="load-1"):
    return {"action": "load", "model": "speecht5", "dry_run": False,
            "operation_id": name, "idempotency_key": name}


def test_idle_catalog_planning_invalid_denied_and_read_paths_do_not_start(tmp_path, monkeypatch):
    import agent_rocko.tts_application_services as services
    from agent_rocko.tts_capacity_preflight import review_tts_capacity

    # Capacity review reads live GPUs; pin a GPU-free host so the result does not
    # depend on whether the machine running the tests has nvidia-smi.
    monkeypatch.setattr(services, "review_tts_capacity",
                        lambda model, device: review_tts_capacity(model, device, observe_devices=lambda: []))
    runtime, _containment, _lifecycle, registry, bindings, _store, starters = _setup(tmp_path, monkeypatch)
    observed = {item.capability_id: item.status_provider().as_dict() for item in bindings}
    assert observed["tts.manage"]["lifecycle_state"] == "stopped"
    assert observed["tts.synthesize"]["partial"]
    assert observed["tts.transcribe"]["accepts_requests"] and observed["tts.transcribe"]["partial"]
    catalog = registry.invoke("tts.manage", _context(), {"action": "catalog"})
    assert catalog.ok
    assert dict(catalog.result["runtime_control"]) == {"managed_start_on_load": True, "state": "stopped"}
    load_plan = registry.invoke("tts.manage", _context(), {**_load(), "dry_run": True})
    assert load_plan.ok
    assert load_plan.result["capacity_preflight"]["status"] == "ready"
    assert load_plan.result["capacity_preflight"]["device"] == "cpu"
    invalid = registry.invoke("tts.manage", _context(), {**_load(), "wait": "wrong"})
    assert not invalid.ok
    for request in ({"action": "status"}, {**_load(), "action": "scale"},
                    {**_load(), "action": "unload", "confirmation": "unload:speecht5"}):
        result = registry.invoke("tts.manage", _context(), request)
        assert not result.ok
    denied = replace(_context(), principal=ApplicationPrincipal.internal("reader", ("tts:invoke",)))
    assert not registry.invoke("tts.manage", denied, _load("denied")).ok
    synthesis = {"model": "speecht5", "request": {"text": "No startup while planning."}}
    assert registry.invoke("tts.synthesize", _context(), {"action": "dry_run", **synthesis}).ok
    assert not registry.invoke("tts.synthesize", _context(), {
        **_load("synthesis"), **synthesis, "action": "submit"
    }).ok
    assert starters == []
    assert not runtime.gateway_running
    assert not runtime.engines_running
    assert runtime._process is None
    assert not runtime.engine_log_path.exists()
    assert not runtime.token_path.exists()
    runtime.stop()


def test_concurrent_explicit_loads_share_gateway_and_exact_replay_does_not_load_again(tmp_path, monkeypatch):
    runtime, containment, lifecycle, registry, _bindings, _store, starters = _setup(tmp_path, monkeypatch)
    requests = [_load("first"), _load("second")]
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(registry.invoke, "tts.manage", _context(), request) for request in requests]
            results = [future.result(timeout=15) for future in futures]
        assert all(result.ok for result in results), [result.as_dict() for result in results]
        assert [result.result["upstream"]["status"] for result in results] == ["loading", "loading"]
        assert len(starters) == 2
        owned = containment.active(component_id="tts-engine")
        assert len(owned) == 1
        assert runtime.gateway_running
        assert runtime.engines_running
        catalog = registry.invoke("tts.manage", _context(), {"action": "catalog"})
        assert dict(catalog.result["runtime_control"]) == {"managed_start_on_load": True, "state": "running"}
        assert lifecycle.get("tts-gateway").process.pid == owned[0].pid
        replay = registry.invoke("tts.manage", _context(), requests[0])
        assert replay.ok and replay.result == results[0].result
        assert len(starters) == 2
        calls = [json.loads(line) for line in (runtime.engine_run_root / "load-requests.jsonl").read_text().splitlines()]
        assert len(calls) == 2
        assert all("wait=false" in call["path"] for call in calls)
    finally:
        runtime.stop()
    assert not runtime.gateway_running
    assert not runtime.engines_running
    assert containment.active(component_id="tts-engine") == ()
    assert lifecycle.get("tts-gateway").state == "stopped"
    with pytest.raises(RuntimeError, match="shutting down"):
        runtime.start()


def test_shutdown_interrupts_pending_start_and_prevents_a_queued_start(tmp_path, monkeypatch):
    _containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    probing = threading.Event()

    def pending_health():
        probing.set()
        return False

    monkeypatch.setattr(runtime, "_health_ready", pending_health)
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(runtime.start)
        assert probing.wait(5)
        second = pool.submit(runtime.start)
        stopping = pool.submit(runtime.stop)
        for future in (first, second):
            with pytest.raises(RuntimeError, match="shutting down"):
                future.result(timeout=5)
        stopping.result(timeout=5)
    assert not runtime.gateway_running
    assert lifecycle.get("tts-gateway").state == "stopped"


def test_gateway_start_failure_is_a_definite_rejection_and_fresh_request_can_retry(tmp_path, monkeypatch):
    from agent_rocko.operation_debug_log import OperationDebugLog

    attempts = []
    log = OperationDebugLog(tmp_path / "operation-log")

    def failed_start(_context):
        attempts.append(True)
        raise RuntimeError("fixture gateway unavailable at /private/engines/logs/engine.log")

    runtime, _containment, _lifecycle, registry, _bindings, store, _starters = _setup(
        tmp_path, monkeypatch, starter_override=failed_start, operation_log=log
    )
    first = registry.invoke("tts.manage", _context(), _load())
    assert first.error_code == "tts.gateway_start_failed", first.as_dict()
    assert "/private/" not in json.dumps(first.as_dict())
    failure = next(item for item in log.tail(limit=10) if item["event_type"] == "tts.gateway_start.failed")
    assert failure["details"]["exception"]["type"] == "RuntimeError"
    assert "fixture gateway unavailable" in failure["details"]["exception"]["message"]
    assert store.load("tts:load-1").document["state"] == "rejected"
    replay = registry.invoke("tts.manage", _context(), _load())
    assert replay.error_code == "tts.prior_request_rejected"
    assert len(attempts) == 1
    fresh = registry.invoke("tts.manage", _context(), _load("new-attempt"))
    assert fresh.error_code == "tts.gateway_start_failed"
    assert len(attempts) == 2
    runtime.stop()


@pytest.mark.parametrize("expired", [False, True])
def test_request_cancel_or_deadline_prevents_start(tmp_path, monkeypatch, expired):
    runtime, _containment, _lifecycle, registry, _bindings, _store, starters = _setup(tmp_path, monkeypatch)
    cancellation = threading.Event()
    cancellation.set()
    context = replace(_context(), deadline_monotonic_ns=time.monotonic_ns() - 1) if expired else replace(_context(), cancel_event=cancellation)
    result = registry.invoke("tts.manage", context, _load())
    assert not result.ok
    assert starters == []
    assert not runtime.gateway_running
    runtime.stop()


def test_waiting_request_deadline_does_not_stop_another_start(tmp_path, monkeypatch):
    _containment, _lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    with runtime._lifecycle_lock:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(runtime.start, deadline_monotonic_ns=time.monotonic_ns() + 30_000_000)
            with pytest.raises(TimeoutError, match="deadline expired"):
                result.result(timeout=1)
    assert not runtime._shutdown_requested.is_set()
    runtime.stop()


def test_failed_spawn_can_retry_without_leaving_a_worker_or_listener(tmp_path, monkeypatch):
    from agent_rocko import runtime_supervisor as module

    containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    spawn = module.subprocess.Popen
    attempts = []

    def fail_once(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("fixture spawn refusal")
        return spawn(*args, **kwargs)

    monkeypatch.setattr(module.subprocess, "Popen", fail_once)
    with pytest.raises(OSError, match="fixture spawn refusal"):
        runtime.start()
    assert containment.active(component_id="tts-engine") == ()
    assert lifecycle.get("tts-gateway").state == "stopped"
    try:
        assert runtime.start().ready
        assert len(attempts) == 2
        assert len(containment.active(component_id="tts-engine")) == 1
    finally:
        runtime.stop()
    assert containment.active(component_id="tts-engine") == ()


def test_failed_gateway_start_preserves_separately_loaded_omni_worker(tmp_path, monkeypatch):
    from agent_rocko import runtime_supervisor as module
    from .test_omni_runtime_supervisor import _FakeMiniMaxSupervisor

    _containment, _lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    child = _FakeMiniMaxSupervisor(placement_plan={})
    child.start()
    runtime._minimax = child
    cleanup_scopes = []

    def cleanup(*, include_omni=True):
        cleanup_scopes.append(include_omni)
        return ()

    def fail_spawn(*_args, **_kwargs):
        raise OSError("fixture spawn refusal")

    monkeypatch.setattr(runtime, "cleanup_owned_processes", cleanup)
    monkeypatch.setattr(module.subprocess, "Popen", fail_spawn)
    with pytest.raises(OSError, match="fixture spawn refusal"):
        runtime.start()
    assert runtime._minimax is child
    assert not child.stopped
    assert cleanup_scopes == [False]
    runtime.stop()
    assert child.stopped
    assert cleanup_scopes == [False, True]


def test_shutdown_after_omni_publish_prevents_child_start_and_resource_acquisition(tmp_path, monkeypatch):
    from agent_rocko import runtime_supervisor as module
    from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor
    from agent_rocko.distro_containment import DistroProcessContainment
    from .test_omni_runtime_supervisor import _runtime as omni_runtime

    runtime = omni_runtime(tmp_path, monkeypatch)
    runtime.containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="lazy-omni-race"
    )
    published = threading.Event()
    resume = threading.Event()
    children = []

    class PausedChild(MiniMaxMusic3Supervisor):
        def start(self):
            children.append(self)
            published.set()
            assert resume.wait(5)
            return super().start()

        def _validate(self):
            pytest.fail("Stopped child must not validate GPU state, acquire resources or spawn")

    monkeypatch.setattr(module, "MiniMaxMusic3Supervisor", PausedChild)
    with ThreadPoolExecutor(max_workers=1) as pool:
        loading = pool.submit(runtime.minimax_load, {"device": "GPU-stable"})
        try:
            assert published.wait(5)
            assert runtime._minimax is children[0]
            runtime.stop()
            assert runtime._minimax is None
        finally:
            resume.set()
        with pytest.raises(RuntimeError, match="shutting down"):
            loading.result(timeout=5)
    assert children[0]._process is None
    assert children[0]._resource_receipt is None
    with pytest.raises(RuntimeError, match="shutting down"):
        runtime.minimax_load({"device": "GPU-stable"})
    assert len(children) == 1


def test_gateway_log_open_failure_releases_reserved_listener_and_can_retry(tmp_path, monkeypatch):
    from pathlib import Path

    containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    original_open = Path.open
    attempts = []

    def fail_log_once(path, *args, **kwargs):
        if path == runtime.engine_log_path:
            attempts.append(True)
            if len(attempts) == 1:
                assert lifecycle.get("tts-gateway").state == "reserved"
                raise PermissionError("fixture cannot open gateway log")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_log_once)
    with pytest.raises(PermissionError, match="cannot open gateway log"):
        runtime.start()
    first_generation = lifecycle.get("tts-gateway").generation
    assert lifecycle.get("tts-gateway").state == "stopped"
    assert lifecycle.get("tts-gateway").cleanup_verified
    assert containment.active(component_id="tts-engine") == ()
    assert runtime._log_stream is None
    try:
        assert runtime.start().ready
        assert lifecycle.get("tts-gateway").generation > first_generation
        assert len(attempts) == 2
    finally:
        runtime.stop()
    assert containment.active(component_id="tts-engine") == ()


def test_minimax_directory_failure_releases_listener_and_resource_lease_then_retries(tmp_path, monkeypatch):
    from pathlib import Path
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor
    from agent_rocko.resource_contracts import ResourceBudget
    from .test_omni_private_resource_lifecycle import GIB, _vector

    containment, lifecycle, fixture = _runtime(tmp_path, monkeypatch)
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", ResourceBudget(
        total=_vector(cpu=4000, ram=32 * GIB, processes=16, io=128 * 1024**2,
                      vram={"GPU-stable": 24 * GIB}),
        interactive_reserve=_vector(cpu=100, ram=GIB, processes=1),
        recovery_reserve=_vector(cpu=100, ram=GIB, processes=1),
    ))
    child = MiniMaxMusic3Supervisor(
        source_root=fixture.source_root, python_executable=fixture.python_executable,
        placement_plan={}, state_root=fixture.state_root, cache_root=fixture.cache_root,
        run_root=fixture.run_root, log_root=fixture.log_root, port=fixture.minimax_port,
        containment=containment, worker_lifecycle=lifecycle, resource_broker=broker,
        resource_owner_instance_id=lifecycle.instance_id,
        resource_cpu_memory_mb=2048, resource_vram_mb=22 * 1024,
    )
    source = fixture.engine_script.read_text().replace(
        'parser.parse_args()', 'parser.parse_known_args()[0]'
    ).replace(
        'os.environ["AR_RUN_ROOT"]', repr(str(fixture.run_root))
    ).replace('/api/shutdown', '/shutdown').replace(
        'self.send_response(200)\n        self.end_headers()',
        'self.send_response(200)\n        self.send_header("Content-Type", "application/json")\n'
        '        self.send_header("Content-Length", "2")\n        self.end_headers()\n'
        '        self.wfile.write(b"{}")',
    )
    child.worker_script.parent.mkdir(parents=True, exist_ok=True)
    child.worker_script.write_text(source)
    monkeypatch.setattr(child, "_validate", lambda: "GPU-stable")
    original_mkdir = Path.mkdir
    attempts = []

    def fail_directory_once(path, *args, **kwargs):
        if path == child.output_root:
            attempts.append(True)
            if len(attempts) == 1:
                assert broker.snapshot()["active_count"] == 1
                assert lifecycle.get("omni-minimax-music3").state == "reserved"
                raise PermissionError("fixture cannot create output directory")
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", fail_directory_once)
    with pytest.raises(PermissionError, match="cannot create output directory"):
        child.start()
    first_generation = lifecycle.get("omni-minimax-music3").generation
    assert lifecycle.get("omni-minimax-music3").state == "stopped"
    assert lifecycle.get("omni-minimax-music3").cleanup_verified
    assert broker.snapshot()["active_count"] == 0
    assert child._resource_receipt is None
    assert containment.active(component_id="omni-minimax-music3") == ()
    try:
        assert child.start() == {}
        assert lifecycle.get("omni-minimax-music3").generation > first_generation
        assert broker.snapshot()["active_count"] == 1
        assert broker.snapshot()["active_process_count"] == 1
    finally:
        child.stop()
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_process_count"] == 0
    assert containment.active(component_id="omni-minimax-music3") == ()
