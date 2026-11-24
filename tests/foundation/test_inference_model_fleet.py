from __future__ import annotations

import hashlib
import json
import socket
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import agent_rocko.inference_model_worker as worker_module
import agent_rocko.inference_model_fleet as fleet_module
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.inference_model_contracts import (
    HuggingFaceSnapshotBinding,
    InferenceModelLaunchConfiguration,
    InferenceResolvedRuntime,
    LlamaCppEngineOptions,
    ProductArtifactBinding,
    VllmEngineOptions,
)
from agent_rocko.inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetConflict,
    InferenceModelFleetGenerationChanged,
    InferenceModelFleetManager,
    InferenceModelFleetUnhealthy,
)
from agent_rocko.inference_model_resolution import InferenceModelResolver
from agent_rocko.private_worker_lifecycle import PrivateWorkerConflict, PrivateWorkerLifecycleAuthority
from agent_rocko.model_provider import ModelExecutionResult, ModelMessage, ModelRequest
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


GPU_UUID = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
HF_REVISION = "1" * 40
GIB = 1024**3


def _port() -> int:
    for port in range(18_500, 18_564):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("inference test port pool is occupied")


def _vector(*, cpu: int, ram: int, processes: int, vram: int, io: int):
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=processes,
        io_read_bytes_per_second=io,
        io_write_bytes_per_second=io,
        vram_bytes_by_device={GPU_UUID: vram},
    )


def _configuration(port: int) -> InferenceModelLaunchConfiguration:
    return InferenceModelLaunchConfiguration(
        instance_id="fleet-model",
        preset_ref="local.vllm-throughput",
        engine="vllm",
        runtime_build="vllm",
        port=port,
        served_model_id="test/fleet-model",
        model_binding=HuggingFaceSnapshotBinding(
            repository_id="Test/FleetModel",
            revision=HF_REVISION,
        ),
        supported_roles=("worker", "coder"),
        capacity=4,
        context_tokens=4_096,
        resource_request=_vector(
            cpu=1_000,
            ram=4 * GIB,
            processes=1,
            vram=4 * GIB,
            io=64 * 1024**2,
        ),
        gpu_uuids=(GPU_UUID,),
        engine_options=VllmEngineOptions(gpu_memory_utilization_basis_points=1_000),
    )


@pytest.mark.parametrize('batch', [256, 2048])
def test_cpu_prefill_plan_advises_without_changing_the_reviewed_configuration(tmp_path, monkeypatch, batch):
    from dataclasses import replace
    import hashlib
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    runtime = composition[4].resolve(_configuration(_port()))
    monkeypatch.setattr(composition[4], 'resolve', lambda cfg: replace(runtime,
        component_id='inference.llama-cpp.stock', engine='llama_cpp', runtime_build='stock'))
    raw = b'GGUF' + b'fixture only; no inference is executed' * 8
    path = tmp_path/'hub'/'models--Test--FleetModel'/'snapshots'/HF_REVISION/'fixture.gguf'
    path.write_bytes(raw)
    data = _configuration(_port()).as_dict()
    data.update(engine='llama_cpp',runtime_build='stock',preset_ref='local.llama-cpp-stock',capacity=1,
        gpu_uuids=[], model_binding={'kind':'huggingface_file','repository_id':'Test/FleetModel',
        'revision':HF_REVISION,'filename':'fixture.gguf','sha256':hashlib.sha256(raw).hexdigest()},
        engine_options={'kv_cache_dtype':None,'tool_template':True,'reasoning':'off',
        'reasoning_budget':None,'threads':1,'batch_size':batch,'gpu_layers':0,'tensor_split':[]})
    data['resource_request']['vram_bytes_by_device'] = {}
    configuration = InferenceModelLaunchConfiguration.from_dict(data)
    before = configuration.as_dict()
    try:
        plan = manager.plan_load(configuration)
        assert plan['configuration'] == before == configuration.as_dict()
        assert plan['configuration_sha256'] == configuration.semantic_sha256
        assert any('CPU-only llama.cpp' in x for x in plan['qualification_warnings']) == (batch > 256)
        assert plan['executes_effects'] is False and composition[3].snapshot()['active_count'] == 0
    finally:
        manager.shutdown()


class _RuntimeResolver:
    def __init__(self, tmp_path: Path):
        self.tmp_path = tmp_path
        self.identity = "2" * 64

    def resolve(self, _configuration):
        return InferenceResolvedRuntime(
            component_id="inference.vllm",
            engine="vllm",
            runtime_build="vllm",
            executable=Path(sys.executable),
            version_ref="0.28.0",
            runtime_identity_sha256=self.identity,
            working_directory=self.tmp_path,
        )


def _composition(tmp_path: Path):
    instance_id = "distro-inference-fleet-test"
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id=instance_id,
    )
    lifecycle = PrivateWorkerLifecycleAuthority(
        tmp_path / "private-workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id=instance_id,
    )
    broker = GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(
            total=_vector(
                cpu=8_000,
                ram=64 * GIB,
                processes=32,
                vram=24 * GIB,
                io=512 * 1024**2,
            ),
            interactive_reserve=_vector(
                cpu=500,
                ram=2 * GIB,
                processes=1,
                vram=GIB,
                io=64 * 1024**2,
            ),
            recovery_reserve=_vector(
                cpu=500,
                ram=2 * GIB,
                processes=1,
                vram=GIB,
                io=64 * 1024**2,
            ),
        ),
    )
    hub = tmp_path / "hub"
    snapshot = hub / "models--Test--FleetModel" / "snapshots" / HF_REVISION
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_text('{"model_type":"test"}', encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(b"local-test-weights")
    artifact_store = ProductArtifactStore(tmp_path / "artifacts")
    model_resolver = InferenceModelResolver(
        artifact_store=artifact_store,
        huggingface_hub_root=hub,
    )
    runtime_resolver = _RuntimeResolver(tmp_path)
    return (
        instance_id,
        containment,
        lifecycle,
        broker,
        runtime_resolver,
        model_resolver,
    )


def _manager(tmp_path: Path, composition) -> InferenceModelFleetManager:
    (
        instance_id,
        containment,
        lifecycle,
        broker,
        runtime_resolver,
        model_resolver,
    ) = composition
    return InferenceModelFleetManager(
        tmp_path / "state",
        runtime_resolver=runtime_resolver,
        model_resolver=model_resolver,
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        containment=containment,
        worker_lifecycle=lifecycle,
        resource_broker=broker,
        resource_owner_instance_id=instance_id,
        require_linux=False,
        gpu_inventory_provider=lambda: [{"uuid": device, "vram_total_mb": size // 1024**2}
            for device, size in broker.budget.total.vram_bytes_by_device.items()],
    )


def test_fleet_status_batches_twenty_routes_without_changing_single_route_truth(tmp_path, monkeypatch):
    from dataclasses import replace
    import time
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    identifiers = []
    for number in range(20):
        configuration = replace(_configuration(18500), instance_id=f'batch-{number:02}')
        identifiers.append(configuration.instance_id)
        manager._save_record({'schema_version':fleet_module.INFERENCE_MODEL_FLEET_SCHEMA_VERSION,
            'instance_id':configuration.instance_id,'route_ref':configuration.route_ref,'state':'stopped',
            'configuration':configuration.as_dict(),'configuration_sha256':configuration.semantic_sha256,
            'runtime_identity_sha256':'a'*64,'model_content_identity_sha256':'b'*64,
            'worker_generation':None,'principal_id':'test-operator','load_operation_id':'load-'+str(number),
            'release_operation_id':'release-'+str(number),'failure_code':None,
            'created_at_ns':1,'updated_at_ns':3,'loaded_at_ns':None,'released_at_ns':3})
    expected = tuple(manager.status(identifier, probe_health=False) for identifier in identifiers)
    original_connect = sqlite3.connect
    connections = []
    def counted(*args, **kwargs):
        connections.append(str(args[0]));return original_connect(*args, **kwargs)
    monkeypatch.setattr(sqlite3, 'connect', counted)
    started = time.monotonic()
    actual = manager.list_status(probe_health=False)
    elapsed = time.monotonic()-started
    assert actual == expected
    assert len(connections) == 3, connections
    assert all(not row['published'] and row['contained_process_count']==0 for row in actual)
    print(json.dumps({'route_count':len(actual),'sqlite_connections':len(connections),'elapsed_seconds':elapsed,
        'scope':'Isolated unit state; not a native disk latency benchmark'}))


def _helper_script(tmp_path: Path) -> Path:
    script = tmp_path / "fleet_test_server.py"
    script.write_text(
        """
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[1])
model_id = sys.argv[2]

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/v1/models':
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps({'object': 'list', 'data': [{'id': model_id}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return

ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()
""".lstrip(),
        encoding="utf-8",
    )
    return script


def _ready_record(configuration: InferenceModelLaunchConfiguration):
    return {
        "schema_version": 1,
        "instance_id": configuration.instance_id,
        "route_ref": configuration.route_ref,
        "state": "ready",
        "configuration": configuration.as_dict(),
        "configuration_sha256": configuration.semantic_sha256,
        "runtime_identity_sha256": "2" * 64,
        "model_content_identity_sha256": "3" * 64,
        "worker_generation": 1,
        "principal_id": "operator-local",
        "load_operation_id": "load-operation",
        "release_operation_id": None,
        "failure_code": None,
        "created_at_ns": 1,
        "updated_at_ns": 1,
        "loaded_at_ns": 1,
        "released_at_ns": None,
    }


def _model_result(request: ModelRequest) -> ModelExecutionResult:
    return ModelExecutionResult(
        request_id=request.request_id,
        provider_id="agent-rocko-local",
        endpoint_origin="http://127.0.0.1:18500",
        requested_model="test/fleet-model",
        observed_model="test/fleet-model",
        privacy="local_only",
        content="ready",
        finish_reason="stop",
        usage=None,
        started_at_ns=1,
        completed_at_ns=2,
        latency_ms=1,
        time_to_first_token_ms=None,
        stream_event_count=0,
        response_sha256=hashlib.sha256(b"ready").hexdigest(),
    )


def _patch_engine(monkeypatch, helper, port, served_model_id):
    real_popen = subprocess.Popen

    def fake_engine_popen(argv, **kwargs):
        if "serve" not in argv:
            return real_popen(argv, **kwargs)
        return real_popen(
            [sys.executable, str(helper), str(port), served_model_id],
            **kwargs,
        )

    monkeypatch.setattr(worker_module.subprocess, "Popen", fake_engine_popen)


def test_inference_receipt_replays_without_a_second_provider_call(
    tmp_path: Path, monkeypatch
):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(configuration)
    calls: list[ModelRequest] = []

    class _Adapter:
        def __init__(self, _route, *, timeout_seconds, context_tokens):
            assert context_tokens == configuration.request_context_tokens
            assert timeout_seconds == fleet_module.LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS

        def execute(self, request, *, cancellation=None, on_stream_event=None):
            calls.append(request)
            return _model_result(request)

    monkeypatch.setattr(manager, "_record_for_route", lambda _route_ref: record)
    monkeypatch.setattr(
        manager,
        "status",
        lambda _instance_id, *, probe_health=True: {
            "published": True,
            "active_health": True if probe_health else None,
            "request_context_tokens": configuration.request_context_tokens,
            "worker_generation": record["worker_generation"],
            "configuration_sha256": record["configuration_sha256"],
        },
    )
    monkeypatch.setattr(fleet_module, "OpenAICompatibleModelAdapter", _Adapter)
    request = ModelRequest(
        "request-one",
        (ModelMessage("user", "respond"),),
        stream=False,
    )

    first = manager.infer(
        configuration.route_ref,
        request,
        idempotency_scope="session-one",
    )
    replay = manager.infer(
        configuration.route_ref,
        request,
        idempotency_scope="session-one",
    )

    assert first.result.content == "ready" and not first.replayed
    assert replay.result == first.result and replay.replayed
    assert calls == [request]
    with pytest.raises(InferenceModelFleetConflict, match="conflicts"):
        manager.infer(
            configuration.route_ref,
            ModelRequest(
                "request-one",
                (ModelMessage("user", "different"),),
                stream=False,
            ),
            idempotency_scope="session-one",
        )


def test_failed_inference_releases_every_capacity_permit(tmp_path: Path, monkeypatch):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(configuration)

    class _Adapter:
        def __init__(self, _route, *, timeout_seconds, context_tokens):
            assert context_tokens == configuration.request_context_tokens
            assert timeout_seconds == fleet_module.LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS

        def execute(self, _request, *, cancellation=None, on_stream_event=None):
            raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(manager, "_record_for_route", lambda _route_ref: record)
    monkeypatch.setattr(
        manager,
        "status",
        lambda _instance_id, *, probe_health=True: {
            "published": True,
            "active_health": True if probe_health else None,
            "request_context_tokens": configuration.request_context_tokens,
            "worker_generation": record["worker_generation"],
            "configuration_sha256": record["configuration_sha256"],
        },
    )
    monkeypatch.setattr(fleet_module, "OpenAICompatibleModelAdapter", _Adapter)
    request = ModelRequest(
        "request-failed",
        (ModelMessage("user", "respond"),),
        stream=False,
    )

    with pytest.raises(RuntimeError, match="simulated provider failure"):
        manager.infer(
            configuration.route_ref,
            request,
            idempotency_scope="session-failed",
        )

    slot = manager._route_slots[configuration.instance_id]
    acquired = [slot.acquire(blocking=False) for _ in range(configuration.capacity)]
    assert acquired == [True] * configuration.capacity
    for _ in acquired:
        slot.release()


def test_status_projects_exact_live_occupancy_without_starting_a_process(
    tmp_path: Path,
    monkeypatch,
):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(configuration)
    record["launch_contract_sha256"] = "4" * 64
    process = SimpleNamespace(
        pid=42_424,
        process_start_token="linux-proc-startticks-42424",
    )
    worker = SimpleNamespace(generation=1, state="loaded", process=process)
    contained = SimpleNamespace(
        pid=process.pid,
        process_start_token=process.process_start_token,
    )
    entered = threading.Event()
    release = threading.Event()
    health_entered = threading.Event()
    release_health = threading.Event()
    health_calls: list[str] = []
    failures: list[BaseException] = []

    class _Adapter:
        def __init__(self, _route, *, timeout_seconds, context_tokens):
            assert context_tokens == configuration.request_context_tokens
            assert timeout_seconds == fleet_module.LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS

        def execute(self, request, *, cancellation=None, on_stream_event=None):
            entered.set()
            if not release.wait(timeout=5):
                raise RuntimeError("test did not release the bounded invocation")
            return _model_result(request)

    monkeypatch.setattr(manager, "_record_for_route", lambda _route_ref: record)
    monkeypatch.setattr(manager, "_get_record", lambda _instance_id: record)
    monkeypatch.setattr(manager.worker_lifecycle, "get", lambda _component_id: worker)
    monkeypatch.setattr(
        manager.containment,
        "active",
        lambda *, component_id=None: (contained,),
    )

    def health_status():
        health_calls.append("probe")
        health_entered.set()
        if not release_health.wait(timeout=5):
            raise RuntimeError("test did not release the bounded health probe")
        return {"healthy": True, "resource_lease": {"admitted": True}}

    manager._supervisors[configuration.instance_id] = SimpleNamespace(
        status=health_status, resource_status=lambda: {"admitted": True},
        launch_identity=lambda *, generation: "4" * 64 if generation == 1 else None,
    )
    monkeypatch.setattr(fleet_module, "OpenAICompatibleModelAdapter", _Adapter)
    request = ModelRequest(
        "request-live-occupancy",
        (ModelMessage("user", "respond"),),
        stream=False,
    )

    def invoke() -> None:
        try:
            manager.infer(
                configuration.route_ref,
                request,
                idempotency_scope="live-occupancy",
            )
        except BaseException as error:
            failures.append(error)

    thread = threading.Thread(target=invoke, name="fleet-occupancy-test")
    thread.start()
    assert health_entered.wait(timeout=5)

    lock_acquired = threading.Event()

    def observe_lifecycle_lock() -> None:
        with manager._lock:
            lock_acquired.set()

    lock_observer = threading.Thread(
        target=observe_lifecycle_lock,
        name="fleet-health-lock-observer",
    )
    lock_observer.start()
    assert lock_acquired.wait(timeout=1)
    lock_observer.join(timeout=1)
    assert not lock_observer.is_alive()
    release_health.set()
    assert entered.wait(timeout=5)
    active = manager.status(configuration.instance_id, probe_health=False)
    assert active["active_invocation_count"] == 1
    assert active["available_capacity"] == configuration.capacity - 1
    assert active["queued_invocation_count"] == 0
    assert active["queueing_enabled"] is True
    assert active["capacity_state"] == "available"

    release.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert failures == []
    assert health_calls == ["probe"]
    idle = manager.status(configuration.instance_id, probe_health=False)
    assert idle["active_invocation_count"] == 0
    assert idle["available_capacity"] == configuration.capacity
    assert idle["capacity_state"] == "available"


@pytest.mark.parametrize("readback,source", [(None,"configured_per_sequence"), ({"request_context_tokens":4096},"loaded_per_sequence")])
def test_picker_context_is_per_sequence_without_health_probe(readback, source):
    calls=[]
    def statuses(*, probe_health):
        calls.append(probe_health)
        return [{"route_ref":"local:one", "published":True, "context_tokens":16384,
                 "request_context_tokens":4096, "context_readback":readback},
                {"route_ref":"local:unavailable", "published":False, "request_context_tokens":4096},
                {"route_ref":"local:unknown", "published":True, "request_context_tokens":None}]
    result=InferenceModelFleetManager.model_route_display_metadata(SimpleNamespace(list_status=statuses))
    assert calls == [False]
    assert result == {"local:one":{"context_tokens":4096,"context_budget_source":source}}


@pytest.mark.parametrize("capacity, readback, expected", [(1, 16384, 16384), (4, 4096, 4096), (4, 2048, 2048), (64, 256, None)])
def test_llama_execution_binding_limits_each_request_to_its_slot(tmp_path, monkeypatch, capacity, readback, expected):
    from .test_inference_model_contracts import _llama_config

    value = _llama_config().as_dict()
    value["capacity"] = capacity
    configuration = InferenceModelLaunchConfiguration.from_dict(value)
    manager = _manager(tmp_path, _composition(tmp_path))
    monkeypatch.setattr(manager, "_record_for_route", lambda _: _ready_record(configuration))
    monkeypatch.setattr(manager, "status", lambda *args, **kwargs: {
        "published": True, "worker_generation": 1, "request_context_tokens": readback,
    })
    if expected is None:
        with pytest.raises(fleet_module.InferenceModelFleetError, match="512 tokens per concurrent slot"):
            manager.execution_binding(configuration.route_ref)
    else:
        binding = manager.execution_binding(configuration.route_ref)
        assert binding.context_tokens == expected
        assert binding.configuration_sha256 == configuration.semantic_sha256


def test_execution_binding_rechecks_generation_health_and_nonblocking_capacity(
    tmp_path: Path,
    monkeypatch,
):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(configuration)
    status = {
        "published": True,
        "active_health": True,
        "worker_generation": 1,
        "configuration_sha256": configuration.semantic_sha256,
    }
    status_calls: list[bool] = []
    provider_calls = []

    class _Adapter:
        def __init__(self, _route, *, timeout_seconds, context_tokens):
            assert context_tokens == configuration.request_context_tokens
            assert timeout_seconds == fleet_module.LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS
            provider_calls.append("constructed")

        def execute(self, request, *, cancellation=None, on_stream_event=None):
            provider_calls.append(request.request_id)
            return _model_result(request)

    monkeypatch.setattr(manager, "_record_for_route", lambda _route_ref: record)

    def read_status(_instance_id, *, probe_health=True):
        status_calls.append(probe_health)
        result = dict(status)
        if not probe_health:
            result["active_health"] = None
        return result

    monkeypatch.setattr(manager, "status", read_status)
    monkeypatch.setattr(fleet_module, "OpenAICompatibleModelAdapter", _Adapter)
    binding = manager.execution_binding(configuration.route_ref)
    assert binding.route_ref == configuration.route_ref
    assert binding.instance_id == configuration.instance_id
    assert binding.worker_generation == 1
    assert binding.configuration_sha256 == configuration.semantic_sha256
    assert binding.route.endpoint == f"http://127.0.0.1:{configuration.port}/v1"
    assert binding.context_tokens == configuration.context_tokens  # vLLM is per request.
    assert status_calls == [False]
    request = ModelRequest(
        "request-generation-bound",
        (ModelMessage("user", "respond"),),
        stream=False,
    )

    status["published"] = False
    status_calls.clear()
    with pytest.raises(InferenceModelFleetGenerationChanged):
        manager.execution_binding(configuration.route_ref)
    assert status_calls == [False]
    status["published"] = True
    status["active_health"] = False
    status_calls.clear()
    manager.execution_binding(configuration.route_ref)
    assert status_calls == [False]
    status["active_health"] = True
    record["worker_generation"] = 2
    status_calls.clear()
    with pytest.raises(InferenceModelFleetGenerationChanged):
        manager.infer(
            configuration.route_ref,
            request,
            idempotency_scope="generation-changed",
            expected_worker_generation=binding.worker_generation,
            expected_configuration_sha256=binding.configuration_sha256,
        )
    assert status_calls == []
    record["worker_generation"] = 1

    status["published"] = False
    status_calls.clear()
    with pytest.raises(InferenceModelFleetGenerationChanged):
        manager.infer(
            configuration.route_ref,
            request,
            idempotency_scope="generation-unpublished",
            expected_worker_generation=binding.worker_generation,
            expected_configuration_sha256=binding.configuration_sha256,
        )
    assert status_calls == [False]
    status["published"] = True
    status["active_health"] = False
    status_calls.clear()
    with pytest.raises(InferenceModelFleetUnhealthy):
        manager.infer(
            configuration.route_ref,
            request,
            idempotency_scope="route-unhealthy",
            expected_worker_generation=binding.worker_generation,
            expected_configuration_sha256=binding.configuration_sha256,
        )
    assert status_calls == [False, True]
    status["active_health"] = True

    class _NoCapacity:
        def __init__(self):
            self.acquire_calls = []

        def acquire(self, *, blocking):
            self.acquire_calls.append(blocking)
            return False

    slot = _NoCapacity()
    manager._route_slots[configuration.instance_id] = slot
    status_calls.clear()
    with pytest.raises(InferenceModelFleetBusy):
        manager.infer(
            configuration.route_ref,
            request,
            idempotency_scope="capacity-exhausted",
            expected_worker_generation=binding.worker_generation,
            expected_configuration_sha256=binding.configuration_sha256,
        )
    assert slot.acquire_calls == [False]
    assert status_calls == [False, True, False]
    assert provider_calls == []


def test_missing_route_after_durable_claim_records_failure_and_releases_its_permit(tmp_path, monkeypatch):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(configuration)
    claimed = []
    original = manager._begin_invocation
    def begin(**kwargs):
        result = original(**kwargs)
        if not kwargs.get('read_only'):
            claimed.append(True)
        return result
    def route(_ref):
        if claimed:
            raise fleet_module.InferenceModelFleetRouteNotFound('removed after claim')
        return record
    monkeypatch.setattr(manager, '_record_for_route', route)
    monkeypatch.setattr(manager, '_begin_invocation', begin)
    monkeypatch.setattr(manager, 'status', lambda *a, **k: {
        'published': True, 'active_health': True, 'worker_generation': 1,
        'configuration_sha256': configuration.semantic_sha256})
    candidate = ModelRequest('disappeared-after-claim', (ModelMessage('user', 'Read result'),), stream=False)
    with pytest.raises(fleet_module.InferenceModelFleetRouteNotFound, match='after claim'):
        manager.infer(configuration.route_ref, candidate, idempotency_scope='claim-refusal')
    with manager._connection() as connection:
        row = connection.execute('SELECT state FROM inference_model_invocations WHERE request_id=?',
                                 (candidate.request_id,)).fetchone()
    assert row['state'] == 'failed'
    assert not manager._active_invocations_by_instance and not manager._pending_inference_admissions
    slot = manager._route_slots[configuration.instance_id]
    assert slot.acquire(blocking=False)
    slot.release()


def test_shutdown_uses_exact_fallback_before_declaring_a_route_survivor(
    tmp_path: Path,
    monkeypatch,
):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(configuration)
    fallback_calls: list[str] = []

    class SlowExitSupervisor:
        @staticmethod
        def stop():
            raise RuntimeError("process crossed the first verification window")

    manager._supervisors[configuration.instance_id] = SlowExitSupervisor()
    monkeypatch.setattr(
        manager,
        "list_status",
        lambda: ({"state": "ready", "instance_id": configuration.instance_id},),
    )
    monkeypatch.setattr(manager, "_get_record", lambda _instance_id: record)
    monkeypatch.setattr(manager, "_save_record", lambda _record: None)
    monkeypatch.setattr(
        manager,
        "_fallback_stop",
        lambda selected: fallback_calls.append(selected.instance_id),
    )
    monkeypatch.setattr(manager, "_remove_artifact_reference", lambda _selected: None)

    result = manager.shutdown()

    assert result["clean"] is True
    assert result["stopped_instance_ids"] == [configuration.instance_id]
    assert fallback_calls == [configuration.instance_id]
    assert record["state"] == "stopped"
    assert configuration.instance_id not in manager._supervisors


def test_release_uses_exact_fallback_when_worker_crosses_first_stop_window(
    tmp_path: Path,
    monkeypatch,
):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    manager._save_record(_ready_record(configuration))
    fallback_calls: list[str] = []

    class SlowExitSupervisor:
        @staticmethod
        def stop():
            raise RuntimeError("process crossed the first verification window")

    manager._supervisors[configuration.instance_id] = SlowExitSupervisor()
    monkeypatch.setattr(
        manager,
        "_fallback_stop",
        lambda selected: fallback_calls.append(selected.instance_id),
    )
    monkeypatch.setattr(manager, "_remove_artifact_reference", lambda _selected: None)

    released = manager.release(
        configuration.instance_id,
        idempotency_key="release-after-slow-exit",
        operation_id="release-after-slow-exit",
        confirmed=True,
    )

    assert released["route"]["state"] == "stopped"
    assert released["route"]["contained_process_count"] == 0
    assert fallback_calls == [configuration.instance_id]
    assert configuration.instance_id not in manager._supervisors


def test_release_rejects_active_invocation_before_state_or_process_change(
    tmp_path: Path,
):
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    manager._save_record(_ready_record(configuration))
    slot = threading.BoundedSemaphore(configuration.capacity)
    manager._route_slots[configuration.instance_id] = slot
    assert slot.acquire(blocking=False)
    try:
        with pytest.raises(InferenceModelFleetBusy, match="active invocations"):
            manager.release(
                configuration.instance_id,
                idempotency_key="release-while-busy",
                operation_id="release-while-busy",
                confirmed=True,
            )
        record = manager._get_record(configuration.instance_id)
        assert record is not None
        assert record["state"] == "ready"
        assert record["release_operation_id"] is None
    finally:
        slot.release()


def test_operation_log_failure_is_reported_without_corrupting_lifecycle(
    tmp_path: Path,
):
    manager = _manager(tmp_path, _composition(tmp_path))

    class _FailingLog:
        def emit(self, **_kwargs):
            raise OSError("simulated log failure")

    manager.operation_log = _FailingLog()
    manager._emit(
        level="INFO",
        event_type="inference.fleet.test",
        message="test",
        correlation={"operation_id": "test-operation"},
    )

    assert manager._operation_log_failure_count == 1
    assert manager._last_operation_log_failure_type == "OSError"


def test_store_v2_migrates_only_released_stock_cpu_route_gpu_placement(
    tmp_path: Path,
):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    cpu_configuration = InferenceModelLaunchConfiguration(
        instance_id="released-stock-cpu",
        preset_ref="local.llama-cpp-stock",
        engine="llama_cpp",
        runtime_build="stock",
        port=_port(),
        served_model_id="test/released-stock-cpu",
        model_binding=ProductArtifactBinding(artifact_id=f"sha256:{'7' * 64}"),
        supported_roles=("worker",),
        capacity=1,
        context_tokens=4_096,
        resource_request=ResourceVector(
            cpu_millicores=1_000,
            ram_bytes=4 * GIB,
            process_slots=1,
            io_read_bytes_per_second=0,
            io_write_bytes_per_second=0,
            vram_bytes_by_device={},
        ),
        gpu_uuids=(),
        engine_options=LlamaCppEngineOptions(gpu_layers=0),
    )
    record = _ready_record(cpu_configuration)
    legacy_configuration = cpu_configuration.as_dict()
    legacy_configuration["gpu_uuids"] = [GPU_UUID]
    legacy_configuration["resource_request"]["vram_bytes_by_device"] = {
        GPU_UUID: 4 * GIB
    }
    legacy_configuration["engine_options"]["gpu_layers"] = "all"
    record.update(
        {
            "state": "stopped",
            "configuration": legacy_configuration,
            "configuration_sha256": fleet_module._digest(legacy_configuration),
            "release_operation_id": "released-before-store-v3",
            "released_at_ns": 2,
            "updated_at_ns": 2,
        }
    )
    with sqlite3.connect(manager.database_path) as connection:
        connection.execute("PRAGMA user_version=2")
        connection.execute(
            "INSERT INTO inference_model_routes(instance_id,record_json) VALUES(?,?)",
            (
                cpu_configuration.instance_id,
                json.dumps(record, sort_keys=True, separators=(",", ":")).encode(),
            ),
        )

    restarted = _manager(tmp_path, composition)
    migrated = restarted._get_record(cpu_configuration.instance_id)
    assert migrated is not None
    assert migrated["state"] == "stopped"
    assert migrated["configuration"]["gpu_uuids"] == []
    assert migrated["configuration"]["resource_request"]["vram_bytes_by_device"] == {}
    assert migrated["configuration"]["engine_options"]["gpu_layers"] == 0
    assert migrated["configuration"]["engine_options"]["tensor_split"] == []
    assert migrated["configuration_sha256"] == cpu_configuration.semantic_sha256
    assert migrated["configuration_sha256"] != record["configuration_sha256"]
    with sqlite3.connect(manager.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3


def test_reviewed_load_restart_adoption_route_publication_and_release(
    tmp_path: Path,
    monkeypatch,
):
    configuration = _configuration(_port())
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    helper = _helper_script(tmp_path)
    _patch_engine(
        monkeypatch,
        helper,
        configuration.port,
        configuration.served_model_id,
    )
    cleanup_manager = manager
    try:
        plan = manager.plan_load(configuration)
        assert plan["status"] == "review_ready"
        assert not plan["executes_effects"]
        assert not plan["automatic_download"]

        loaded = manager.load(
            configuration,
            reviewed_plan_sha256=plan["plan_sha256"],
            idempotency_key="load-fleet-model-1",
            principal_id="operator-local",
            operation_id="load-operation-1",
            confirmed=True,
        )
        assert loaded["route"]["published"]
        assert loaded["route"]["active_health"]
        assert manager.configured_model_routes() == [
            {
                "route_ref": "local.fleet-model",
                "provider_id": "agent-rocko-local",
                "model": "test/fleet-model",
                "privacy": "local",
                "transport": "OpenAICompatiblePrivateWorker",
                "supported_roles": ["coder", "worker"],
                "capacity": 4,
                # localtools1: vLLM started without a tool-call parser: a firm "no" from AR's own options.
                "agent_tools": "no",
                "agent_tools_reason": "started_without_tool_parser",
            }
        ]
        replay = manager.load(
            configuration,
            reviewed_plan_sha256=plan["plan_sha256"],
            idempotency_key="load-fleet-model-1",
            principal_id="operator-local",
            operation_id="load-operation-1",
            confirmed=True,
        )
        assert replay == loaded

        # Simulate a control-plane restart while the exact child survives.
        first_supervisor = manager._supervisors[configuration.instance_id]
        assert first_supervisor._heartbeat is not None
        first_supervisor._heartbeat.stop()
        first_supervisor._heartbeat = None
        first_supervisor._engine_log.stop()
        first_supervisor._process = None
        restarted = _manager(tmp_path, composition)
        cleanup_manager = restarted
        recovery = restarted.reconcile()
        assert recovery["adopted_instance_ids"] == [configuration.instance_id]
        assert restarted.status(configuration.instance_id)["published"]

        released = restarted.release(
            configuration.instance_id,
            idempotency_key="release-fleet-model-1",
            operation_id="release-operation-1",
            confirmed=True,
        )
        assert released["route"]["state"] == "stopped"
        assert not released["route"]["published"]
        # A replay returns the durable command, without stopping the worker a
        # second time; reusing its key for another target is a conflict even
        # when that other target does not exist.
        assert restarted.release(
            configuration.instance_id,
            idempotency_key="release-fleet-model-1",
            operation_id="release-operation-1",
            confirmed=True,
        ) == released
        with pytest.raises(InferenceModelFleetConflict):
            restarted.release(
                "another-owned-target",
                idempotency_key="release-fleet-model-1",
                operation_id="release-operation-1",
                confirmed=True,
            )
        assert restarted.configured_model_routes() == []
        assert composition[1].active() == ()
        assert composition[3].snapshot()["active_count"] == 0
        assert composition[3].snapshot()["active_process_count"] == 0
        assert composition[2].integrity_check()["status"] == "ok"
    finally:
        cleanup_manager.shutdown()


@pytest.mark.parametrize("loss", ["elapsed", "cleanup_required", "read_error"])
def test_lost_resource_lease_unpublishes_live_worker_before_inference(
    tmp_path, monkeypatch, loss,
):
    configuration = _configuration(_port())
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    broker = composition[3]
    _patch_engine(monkeypatch, _helper_script(tmp_path), configuration.port,
                  configuration.served_model_id)
    try:
        plan = manager.plan_load(configuration)
        loaded = manager.load(configuration, reviewed_plan_sha256=plan["plan_sha256"],
            idempotency_key="load-lease-loss", principal_id="operator-local",
            operation_id="load-lease-loss", confirmed=True)
        assert loaded["route"]["published"] and loaded["route"]["active_health"]
        supervisor = manager._supervisors[configuration.instance_id]
        supervisor._heartbeat.stop()
        receipt = supervisor._resource_receipt
        assert receipt is not None

        def unexpected_probe():
            pytest.fail("ownership loss or hot discovery must not probe HTTP")

        with monkeypatch.context() as patch:
            patch.setattr(supervisor._client, "ready", unexpected_probe)
            assert manager.configured_model_routes()  # hot discovery has no HTTP
            if loss == "elapsed":
                # lease_view is intentionally read-only; persisted state still active.
                patch.setattr(worker_module, "time", SimpleNamespace(
                    time_ns=lambda: receipt.expires_at_ns + 1))
                assert broker.lease_view(receipt.lease_id).status == "active"
            elif loss == "cleanup_required":
                broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
                assert broker.lease_view(receipt.lease_id).status == "cleanup_required"
            else:
                def unreadable(_lease_id):
                    raise RuntimeError("lease store unavailable")
                patch.setattr(broker, "lease_view", unreadable)

            worker = supervisor.status()
            assert worker["process"]["live"]
            assert not worker["healthy"] and not worker["resource_lease"]["admitted"]
            assert worker["health_error_type"] == "resource_lease_unavailable"
            for probe_health in (False, True):
                route = manager.status(configuration.instance_id, probe_health=probe_health)
                assert route["state"] == "cleanup_incomplete"
                assert route["failure_code"] == "model.resource_lease_unavailable"
                assert not route["published"] and route["available_capacity"] == 0
                assert route["capacity_state"] == "not_accepting"
                assert route["active_health"] is (False if probe_health else None)
            assert manager.configured_model_routes() == []
            with pytest.raises(InferenceModelFleetGenerationChanged):
                manager.execution_binding(configuration.route_ref)
            with pytest.raises(InferenceModelFleetGenerationChanged):
                manager.infer(configuration.route_ref,
                    ModelRequest("lease-loss", (ModelMessage("user", "respond"),)),
                    idempotency_scope="lease-loss")

        released = manager.release(configuration.instance_id,
            idempotency_key="release-lease-loss", operation_id="release-lease-loss",
            confirmed=True)
        assert released["route"]["state"] == "stopped"
        assert composition[1].active() == ()
        counts = broker.snapshot()
        assert all(counts[key] == 0 for key in (
            "active_count", "active_process_count", "active_activity_count",
            "cleanup_required_count"))
    finally:
        manager.shutdown()


def test_stale_reviewed_plan_is_rejected_before_any_effect(tmp_path: Path):
    configuration = _configuration(_port())
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    plan = manager.plan_load(configuration)
    composition[4].identity = "9" * 64

    with pytest.raises(InferenceModelFleetConflict, match="stale"):
        manager.load(
            configuration,
            reviewed_plan_sha256=plan["plan_sha256"],
            idempotency_key="load-stale-model-1",
            principal_id="operator-local",
            operation_id="load-operation-stale",
            confirmed=True,
        )
    assert manager.list_status() == ()
    assert composition[1].active() == ()
    assert composition[3].snapshot()["active_count"] == 0


def test_listener_conflict_is_typed_after_verified_compensation(tmp_path, monkeypatch):
    configuration = _configuration(_port())
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    plan = manager.plan_load(configuration)
    def conflict(*args, **kwargs):
        raise PrivateWorkerConflict("listener reservation failed: endpoint_already_reserved")
    monkeypatch.setattr(composition[2], "reserve", conflict)
    with pytest.raises(InferenceModelFleetConflict, match="endpoint_already_reserved"):
        manager.load(configuration, reviewed_plan_sha256=plan["plan_sha256"],
            idempotency_key="load-conflict", principal_id="operator-local",
            operation_id="conflict-operation", confirmed=True)
    status = manager.status(configuration.instance_id)
    assert status["state"] == "start_failed" and not status["published"]
    assert composition[1].active() == ()
    assert composition[3].snapshot()["active_count"] == 0


def test_launch_failure_compensates_listener_process_and_resource_ownership(
    tmp_path: Path,
    monkeypatch,
):
    configuration = _configuration(_port())
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    plan = manager.plan_load(configuration)
    real_popen = subprocess.Popen

    def failed_engine_popen(argv, **kwargs):
        if "serve" in argv:
            raise OSError("simulated engine launch failure")
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(worker_module.subprocess, "Popen", failed_engine_popen)
    with pytest.raises(OSError, match="simulated"):
        manager.load(
            configuration,
            reviewed_plan_sha256=plan["plan_sha256"],
            idempotency_key="load-failed-model-1",
            principal_id="operator-local",
            operation_id="load-operation-failed",
            confirmed=True,
        )
    status = manager.status(configuration.instance_id)
    assert status["state"] == "start_failed"
    assert not status["published"]
    assert composition[1].active() == ()
    assert composition[3].snapshot()["active_count"] == 0
    assert composition[3].snapshot()["active_process_count"] == 0
    assert composition[2].get(configuration.component_id).cleanup_verified


def test_projector_and_model_artifact_references_have_independent_owned_lifetimes(tmp_path):
    from agent_rocko.inference_model_contracts import ProductArtifactBinding
    from types import SimpleNamespace
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    store = composition[-1].artifact_store
    model = store.put_bytes(b"GGUF-model", media_type="application/octet-stream", producer="test")
    projector = store.put_bytes(b"GGUF-projector", media_type="application/octet-stream", producer="test")
    config = SimpleNamespace(instance_id="projector-test", component_id="inference.model.projector-test",
        model_binding=ProductArtifactBinding(model.artifact_id), projector_binding=ProductArtifactBinding(projector.artifact_id))
    manager._add_artifact_reference(config, created_at_ns=1)
    assert len(store.references(model.artifact_id)) == 1
    assert len(store.references(projector.artifact_id)) == 1
    manager._remove_artifact_reference(config)
    manager._remove_artifact_reference(config)
    assert not store.references(model.artifact_id)
    assert not store.references(projector.artifact_id)


def test_saved_load_setups_are_durable_owner_scoped_and_conflict_checked(tmp_path):
    from dataclasses import replace
    from agent_rocko.inference_model_contracts import InferenceModelContractError
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _configuration(_port())
    with pytest.raises(InferenceModelContractError, match="confirmation"):
        manager.save_load_preset(config, principal_id="owner", name="Two slots")
    first = manager.save_load_preset(config, principal_id="owner", name="Two slots", confirmed=True)
    assert first["starts_models"] is False
    assert manager.load_presets(principal_id="someone-else")["presets"] == []
    restarted = _manager(tmp_path, composition)
    rows = restarted.load_presets(principal_id="owner")["presets"]
    assert rows[0]["configuration"] == config.as_dict()
    changed = replace(config, capacity=2)
    with pytest.raises(InferenceModelFleetConflict, match="changed"):
        restarted.save_load_preset(changed, principal_id="owner", name="Two slots", confirmed=True)
    saved = restarted.save_load_preset(changed, principal_id="owner", name="Two slots", confirmed=True, expected_sha256=first["configuration_sha256"])
    assert saved["configuration_sha256"] != first["configuration_sha256"]
    with pytest.raises(InferenceModelFleetConflict, match="changed"):
        restarted.delete_load_preset(principal_id="owner", name="Two slots", expected_sha256=first["configuration_sha256"], confirmed=True)
    assert restarted.delete_load_preset(principal_id="someone-else", name="Two slots", expected_sha256=saved["configuration_sha256"], confirmed=True)["deleted"] is False
    assert restarted.delete_load_preset(principal_id="owner", name="Two slots", expected_sha256=saved["configuration_sha256"], confirmed=True)["deleted"] is True
    assert not restarted.list_status()


def test_saved_load_setup_capacity_and_corrupt_payload_fail_closed(tmp_path):
    from agent_rocko.inference_model_fleet import InferenceModelFleetError
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _configuration(_port())
    for index in range(64):
        manager.save_load_preset(config, principal_id="owner", name=f"setup-{index}", confirmed=True)
    with pytest.raises(InferenceModelFleetError, match="capacity"):
        manager.save_load_preset(config, principal_id="owner", name="overflow", confirmed=True)
    # An exact replay is still permitted when the store is full.
    manager.save_load_preset(config, principal_id="owner", name="setup-0", confirmed=True)
    with manager._connection() as connection:
        connection.execute("UPDATE inference_load_presets SET configuration_json=? WHERE name=?",(b"x"*65537,"setup-0"))
        connection.commit()
    with pytest.raises(InferenceModelFleetError, match="size bound"):
        manager.load_presets(principal_id="owner")


@pytest.mark.parametrize('engine', ['llama_cpp', 'vllm'])
def test_stopped_configuration_exposes_planned_slot_budget_without_claiming_runtime_readback(tmp_path, monkeypatch, engine):
    if engine == 'llama_cpp':
        from .test_inference_model_contracts import _llama_config
        value = _llama_config().as_dict()
        value.update(capacity=2, context_tokens=16384)
        configuration = InferenceModelLaunchConfiguration.from_dict(value)
    else:
        configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = {**_ready_record(configuration), 'state': 'stopped'}
    monkeypatch.setattr(manager, '_get_record', lambda _: record)
    monkeypatch.setattr(manager.worker_lifecycle, 'get', lambda _: None)
    monkeypatch.setattr(manager.containment, 'active', lambda **kwargs: ())
    ordinary = manager.status(configuration.instance_id, probe_health=False)
    assert 'configured_request_context_tokens' not in ordinary
    detailed = manager.status(configuration.instance_id, probe_health=False, include_configuration=True)
    expected = 8192 if engine == 'llama_cpp' else 4096
    assert detailed['configured_request_context_tokens'] == expected
    assert detailed['configuration'] == configuration.as_dict()
    assert detailed['published'] is False and detailed['available_capacity'] == 0
    assert detailed['context_readback'] is None
    if engine == 'llama_cpp': assert detailed['request_context_tokens'] is None
