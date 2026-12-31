from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import agent_rocko.inference_model_worker as worker_module
from agent_rocko.bounded_subprocess_output import (
    BoundedSubprocessLogFile,
    BoundedSubprocessOutputError,
)
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.inference_model_contracts import (
    HuggingFaceSnapshotBinding,
    InferenceModelLaunchConfiguration,
    InferenceResolvedModel,
    InferenceResolvedRuntime,
    VllmEngineOptions,
)
from agent_rocko.inference_model_worker import (
    InferenceModelWorkerProtocolError,
    InferenceModelWorkerSupervisor,
    InferencePrivateClient,
    inference_model_worker_definition,
)
from agent_rocko.private_worker_lifecycle import PrivateWorkerLifecycleAuthority, DEFAULT_PRIVATE_WORKER_LEASE_NS
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


GPU_UUID = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
HF_REVISION = "1" * 40
RUNTIME_IDENTITY = "2" * 64
MODEL_IDENTITY = "3" * 64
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


def _vector(
    *,
    cpu: int,
    ram: int,
    processes: int,
    vram: int,
    io_read: int = 128 * 1024**2,
    io_write: int = 64 * 1024**2,
) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=processes,
        io_read_bytes_per_second=io_read,
        io_write_bytes_per_second=io_write,
        vram_bytes_by_device={GPU_UUID: vram},
    )


def _configuration(port: int) -> InferenceModelLaunchConfiguration:
    return InferenceModelLaunchConfiguration(
        instance_id="integration-model",
        preset_ref="local.vllm-throughput",
        engine="vllm",
        runtime_build="vllm",
        port=port,
        served_model_id="test/model",
        model_binding=HuggingFaceSnapshotBinding(
            repository_id="Test/Model",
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
        ),
        gpu_uuids=(GPU_UUID,),
        engine_options=VllmEngineOptions(
            gpu_memory_utilization_basis_points=8_000
        ),
    )


def _runtime_and_model(tmp_path: Path, configuration):
    model_path = tmp_path / "model snapshot"
    if configuration.engine == "llama_cpp":
        model_path.write_bytes(b"GGUF-test")
    else:
        model_path.mkdir()
    runtime = InferenceResolvedRuntime(
        component_id=configuration.required_component_id,
        engine=configuration.engine,
        runtime_build=configuration.runtime_build,
        executable=Path(sys.executable),
        version_ref="0.28.0",
        runtime_identity_sha256=RUNTIME_IDENTITY,
        working_directory=tmp_path,
    )
    model = InferenceResolvedModel(
        binding=configuration.model_binding,
        private_path=model_path,
        size_bytes=1,
        content_identity_sha256=MODEL_IDENTITY,
    )
    return runtime, model


def _owners(tmp_path: Path):
    instance_id = "distro-inference-worker-test"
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
    budget = ResourceBudget(
        total=_vector(
            cpu=8_000,
            ram=64 * GIB,
            processes=32,
            vram=24 * GIB,
            io_read=512 * 1024**2,
            io_write=256 * 1024**2,
        ),
        interactive_reserve=_vector(
            cpu=500,
            ram=2 * GIB,
            processes=1,
            vram=GIB,
        ),
        recovery_reserve=_vector(
            cpu=500,
            ram=2 * GIB,
            processes=1,
            vram=GIB,
        ),
    )
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", budget)
    return instance_id, containment, lifecycle, broker


def _helper_script(tmp_path: Path) -> Path:
    script = tmp_path / "fake_openai_model_server.py"
    script.write_text(
        """
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[1])
model_id = sys.argv[2]

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ('/v1/models', '/props'):
            self.send_response(404)
            self.end_headers()
            return
        payload = ({'default_generation_settings': {'n_ctx': 2048}, 'total_slots': 4}
                   if self.path == '/props' else {'object': 'list', 'data': [{'id': model_id}]})
        body = json.dumps(payload).encode()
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


def test_worker_definition_is_private_loadable_and_resource_governed():
    definition = inference_model_worker_definition(_configuration(_port()))
    assert definition.host == "127.0.0.1"
    assert definition.readiness_target == "/v1/models"
    assert definition.supports_load
    assert definition.supports_unload
    assert definition.supports_hard_release
    assert definition.supported_placement_families == (
        "dedicated_single_device",
    )
    assert definition.declared_blockers == ()


def test_private_client_requires_exact_advertised_model(monkeypatch):
    class Response:
        status = 200

        @staticmethod
        def read(_maximum):
            return json.dumps({"data": [{"id": "another/model"}]}).encode()

    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, *_args, **_kwargs):
            pass

        @staticmethod
        def getresponse():
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(worker_module.http.client, "HTTPConnection", Connection)
    client = InferencePrivateClient(port=18_500, served_model_id="expected/model")
    with pytest.raises(InferenceModelWorkerProtocolError, match="reserved model id"):
        client.models()


@pytest.mark.parametrize("context, slots", [(None, 4), (True, 4), (256, 4), (4096, 3), (4096, True), (2_097_153, 4)])
def test_private_client_rejects_invalid_runtime_context(monkeypatch, context, slots):
    client = InferencePrivateClient(port=18501, served_model_id="test/model")
    monkeypatch.setattr(client, "_get_json", lambda _: {
        "default_generation_settings": {"n_ctx": context}, "total_slots": slots,
    })
    with pytest.raises(InferenceModelWorkerProtocolError, match="context readback"):
        client.llama_context(capacity=4)


def test_bounded_subprocess_log_retains_newest_window_and_truncates_live_file(
    tmp_path: Path,
):
    path = tmp_path / "engine.log"
    path.write_bytes(b"a" * 2_000 + b"b" * 3_000)
    owner = BoundedSubprocessLogFile(path, max_file_bytes=4_096)
    assert owner.check_now()
    assert path.read_bytes() == b""
    retained = (tmp_path / "engine.log.1").read_bytes()
    assert len(retained) == 4_096
    assert retained.endswith(b"b" * 3_000)
    assert owner.status()["rotations"] == 1


def test_bounded_subprocess_log_stop_rejects_a_surviving_monitor(tmp_path: Path):
    class SurvivingThread:
        @staticmethod
        def join(_timeout: float) -> None:
            return None

        @staticmethod
        def is_alive() -> bool:
            return True

    owner = BoundedSubprocessLogFile(tmp_path / "engine.log")
    owner._thread = SurvivingThread()  # type: ignore[assignment]
    with pytest.raises(BoundedSubprocessOutputError, match="survived shutdown"):
        owner.stop(timeout_seconds=0)


@pytest.mark.parametrize("engine", ["vllm", "llama_cpp"])
def test_supervisor_starts_adopts_and_stops_exact_owned_worker(
    tmp_path: Path,
    monkeypatch,
    engine,
):
    import os

    monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: {0, 1, 2, 3}, raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    port = _port()
    configuration = _configuration(port)
    if engine == "llama_cpp":
        from .test_inference_model_contracts import _llama_config
        value = _llama_config().as_dict()
        value["port"] = port
        configuration = InferenceModelLaunchConfiguration.from_dict(value)
    runtime, model = _runtime_and_model(tmp_path, configuration)
    instance_id, containment, lifecycle, broker = _owners(tmp_path)
    helper = _helper_script(tmp_path)
    real_popen = subprocess.Popen

    def fake_engine_popen(argv, **kwargs):
        if "serve" not in argv and "--model" not in argv:
            return real_popen(argv, **kwargs)
        assert kwargs["env"]["OMP_THREAD_LIMIT"] == ("2" if engine == "llama_cpp" else "1")
        assert kwargs["env"]["OPENBLAS_NUM_THREADS"] == ("2" if engine == "llama_cpp" else "1")
        return real_popen(
            [sys.executable, str(helper), str(port), configuration.served_model_id],
            **kwargs,
        )

    monkeypatch.setattr(worker_module.subprocess, "Popen", fake_engine_popen)
    first = InferenceModelWorkerSupervisor(
        configuration,
        runtime=runtime,
        model=model,
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        containment=containment,
        worker_lifecycle=lifecycle,
        resource_broker=broker,
        resource_owner_instance_id=instance_id,
        startup_timeout_seconds=10,
        require_linux=False,
    )
    # Startup must retain ownership through the configured startup deadline
    # plus the current recovery lease, rather than the old 30s default.
    assert first.startup_listener_lease_duration_ns == 10_000_000_000 + DEFAULT_PRIVATE_WORKER_LEASE_NS
    cleanup_owner = first
    try:
        started = first.start()
        assert started["state"] == "loaded"
        assert started["healthy"]
        if engine == "llama_cpp":
            assert started["context_readback"]["request_context_tokens"] == 2048
            assert first.context_status(generation=started["generation"] + 1) is None
        assert started["resource_lease"]["admitted"]
        assert broker.snapshot()["active_count"] == 1
        assert broker.snapshot()["active_process_count"] == 1
        binding, = broker.process_bindings(active_only=True)
        assert binding.process_group_id == (binding.pid if worker_module.os.name == "posix" else None)
        assert not broker.activity_bindings(active_only=True)

        # Simulate loss of the control-plane object while the exact child remains.
        assert first._heartbeat is not None
        first._heartbeat.stop()
        first._heartbeat = None
        first._engine_log.stop()
        first._process = None

        adopted_owner = InferenceModelWorkerSupervisor(
            configuration,
            runtime=runtime,
            model=model,
            cache_root=tmp_path / "cache",
            run_root=tmp_path / "run",
            log_root=tmp_path / "logs",
            containment=containment,
            worker_lifecycle=lifecycle,
            resource_broker=broker,
            resource_owner_instance_id=instance_id,
            startup_timeout_seconds=10,
            require_linux=False,
        )
        cleanup_owner = adopted_owner
        adopted = adopted_owner.adopt_existing()
        assert adopted["state"] == "loaded"
        assert adopted["healthy"]
        if engine == "llama_cpp":
            assert adopted["context_readback"] == started["context_readback"]
        assert adopted["process"]["pid"] == started["process"]["pid"]

        stopped = adopted_owner.stop()
        assert stopped["state"] == "stopped"
        assert stopped["process"] is None
        assert not stopped["resource_lease"]["admitted"]
        assert containment.active() == ()
        assert broker.snapshot()["active_count"] == 0
        assert broker.snapshot()["active_process_count"] == 0
        assert lifecycle.integrity_check()["status"] == "ok"
    finally:
        cleanup_owner.stop(raise_on_survivors=True)


@pytest.mark.parametrize("modalities,accepted", [(None,False), ({"vision":False},False), ({"vision":1},False), ({"vision":True},True)])
def test_projector_load_requires_runtime_vision_readback(monkeypatch, modalities, accepted):
    client = InferencePrivateClient(port=18501, served_model_id="test/model")
    monkeypatch.setattr(client, "_get_json", lambda _: {
        "default_generation_settings":{"n_ctx":8192}, "total_slots":2, "modalities":modalities,
    })
    if accepted:
        assert client.llama_context(capacity=2, require_vision=True)["runtime_vision"] is True
    else:
        with pytest.raises(InferenceModelWorkerProtocolError, match="vision support"):
            client.llama_context(capacity=2, require_vision=True)
    assert "runtime_vision" not in client.llama_context(capacity=2)
