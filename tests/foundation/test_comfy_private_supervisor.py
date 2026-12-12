"""Exact private ComfyUI process lifecycle checks without GPU/model loads."""

from __future__ import annotations

import socket
import hashlib
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import agent_rocko.comfy_private_supervisor as comfy_module

from agent_rocko.comfy_private_supervisor import (
    COMFY_DEFAULT_PORT_MAX,
    COMFY_DEFAULT_PORT_MIN,
    ComfyLaunchConfiguration,
    ComfyPrivateSupervisor,
    ComfySupervisorDirectory,
    ComfySupervisorError,
)
from agent_rocko.comfy_workflow_runtime import PrivateWorkerComfyInstanceProvider
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.private_worker_lifecycle import PrivateWorkerLifecycleAuthority
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

from .test_comfy_api import PNG


FAKE_COMFY = r'''import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--listen", default="127.0.0.1")
parser.add_argument("--port", type=int, required=True)
args, _unknown = parser.parse_known_args()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return
    def do_GET(self):
        if self.path == "/system_stats":
            value = {"devices": [{"name": "cpu-fixture", "vram_total": 0}]}
        elif self.path == "/object_info":
            value = {"SaveImage": {"input": {}}}
        elif self.path == "/models":
            value = []
        else:
            self.send_response(404)
            self.end_headers()
            return
        content = json.dumps(value).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

ThreadingHTTPServer((args.listen, args.port), Handler).serve_forever()
'''


def _managed_port() -> int:
    for port in range(COMFY_DEFAULT_PORT_MIN, COMFY_DEFAULT_PORT_MAX + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("managed Comfy test port pool is occupied")


def _authorities(tmp_path):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="comfy-supervisor-test",
    )
    lifecycle = PrivateWorkerLifecycleAuthority(
        tmp_path / "private-workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id="comfy-supervisor-test",
    )
    return containment, lifecycle


def _supervisor(tmp_path, *, configuration=None):
    source = tmp_path / "comfy-source"
    source.mkdir()
    (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
    containment, lifecycle = _authorities(tmp_path)
    config = configuration or ComfyLaunchConfiguration(
        instance_id="fixture",
        port=_managed_port(),
        gpu_uuids=(),
        vram_budget_mb_by_gpu={},
        cpu_memory_mb=1024,
        vram_mode="cpu",
        preview_method="none",
    )
    supervisor = ComfyPrivateSupervisor(
        config,
        source_root=source,
        data_root=tmp_path / "state" / "comfy",
        cache_root=tmp_path / "cache" / "comfy",
        log_root=tmp_path / "logs" / "comfy",
        containment=containment,
        lifecycle=lifecycle,
        python_executable=sys.executable,
        startup_timeout_seconds=10,
        require_linux=False,
    )
    return supervisor, containment, lifecycle


def test_direct_python_comfy_process_is_reserved_ready_discoverable_and_exactly_stopped(
    tmp_path,
):
    supervisor, containment, lifecycle = _supervisor(tmp_path)
    instance = supervisor.start()
    try:
        assert instance.instance_id == "comfyui.fixture"
        assert supervisor.status()["ready"]
        assert supervisor._engine_log.running, "the instance log stays bounded while it runs"
        assert supervisor._engine_log.path == supervisor.log_path.resolve()
        assert len(containment.active(component_id="comfyui.fixture")) == 1
        assert PrivateWorkerComfyInstanceProvider(lifecycle).instances() == (instance,)
        snapshot = lifecycle.get("comfyui.fixture")
        assert snapshot is not None
        assert snapshot.state == "ready"
        assert snapshot.definition.readiness_target == "/system_stats"
        assert snapshot.definition.declared_blockers == (
            "resource-admission-before-process-start",
        )
    finally:
        receipt = supervisor.stop()
    assert receipt["cleanup_verified"]
    assert not supervisor._engine_log.running
    assert containment.active(component_id="comfyui.fixture") == ()
    assert lifecycle.discover(observed_at_ns=sys.maxsize) == ()


def test_gpu_launch_fails_closed_without_h2_and_cleans_reserved_listener(tmp_path):
    configuration = ComfyLaunchConfiguration(
        instance_id="gpu-fixture",
        port=_managed_port(),
        gpu_uuids=("GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",),
        vram_budget_mb_by_gpu={
            "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee": 4096
        },
        cpu_memory_mb=1024,
    )
    supervisor, containment, lifecycle = _supervisor(
        tmp_path, configuration=configuration
    )
    with pytest.raises(ComfySupervisorError, match="requires the global H2"):
        supervisor.start()
    snapshot = lifecycle.get("comfyui.gpu-fixture")
    assert snapshot is None
    assert containment.active() == ()


@pytest.mark.parametrize("startup_case", ["immediate", "delayed", "renewal-denied", "cancelled"])
def test_gpu_process_listener_and_h2_lease_release_as_one_exact_lifecycle(tmp_path, monkeypatch, startup_case):
    gpu_uuid = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    monkeypatch.setattr(comfy_module, "observe_nvidia_devices", lambda: [{"uuid": gpu_uuid, "vram_total_mb": 8192}])
    configuration = ComfyLaunchConfiguration(
        instance_id="gpu-governed",
        port=_managed_port(),
        gpu_uuids=(gpu_uuid,),
        vram_budget_mb_by_gpu={gpu_uuid: 4096},
        cpu_memory_mb=1024,
        preview_method="none",
    )
    source = tmp_path / "comfy-source"
    source.mkdir()
    (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
    containment, lifecycle = _authorities(tmp_path)
    broker = GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(
            total=ResourceVector(
                cpu_millicores=4000,
                ram_bytes=8 * 1024**3,
                process_slots=16,
                io_read_bytes_per_second=1024**3,
                io_write_bytes_per_second=1024**3,
                vram_bytes_by_device={gpu_uuid: 8 * 1024**3},
            ),
            interactive_reserve=ResourceVector(
                cpu_millicores=100,
                ram_bytes=256 * 1024**2,
                process_slots=1,
                io_read_bytes_per_second=0,
                io_write_bytes_per_second=0,
                vram_bytes_by_device={},
            ),
            recovery_reserve=ResourceVector(
                cpu_millicores=100,
                ram_bytes=256 * 1024**2,
                process_slots=1,
                io_read_bytes_per_second=0,
                io_write_bytes_per_second=0,
                vram_bytes_by_device={},
            ),
        ),
    )
    supervisor = ComfyPrivateSupervisor(
        configuration,
        source_root=source,
        data_root=tmp_path / "state" / "comfy",
        cache_root=tmp_path / "cache" / "comfy",
        log_root=tmp_path / "logs" / "comfy",
        containment=containment,
        lifecycle=lifecycle,
        resource_broker=broker,
        python_executable=sys.executable,
        startup_timeout_seconds=10,
        require_linux=False,
    )
    if startup_case in {"delayed", "renewal-denied"}:
        # Exercise actual expiry/renewal and a real child, using shorter leases
        # so a cold-start regression does not add a minute to the test suite.
        lease_ns = 3_000_000_000
        monkeypatch.setattr(comfy_module, "COMFY_RESOURCE_LEASE_DURATION_NS", lease_ns)
        monkeypatch.setattr(comfy_module, "DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS", 0.5)
        reserve, heartbeat = lifecycle.reserve, lifecycle.heartbeat
        monkeypatch.setattr(lifecycle, "reserve", lambda *a, **kw: reserve(*a, **(kw | {"lease_duration_ns": lease_ns})))
        monkeypatch.setattr(lifecycle, "heartbeat", lambda *a, **kw: heartbeat(*a, **(kw | {"lease_duration_ns": lease_ns})))
        (source / "main.py").write_text("import time; time.sleep(7)\n" + FAKE_COMFY, encoding="utf-8")
        if startup_case == "renewal-denied":
            def denied(**_kwargs):
                raise RuntimeError("test resource renewal revoked")
            monkeypatch.setattr(broker, "renew", denied)
    try:
        if startup_case == "cancelled":
            probing = threading.Event()
            ready = supervisor._ready

            def still_starting():
                probing.set()
                return False

            monkeypatch.setattr(supervisor, "_ready", still_starting)
            with ThreadPoolExecutor(max_workers=2) as threads:
                starting = threads.submit(supervisor.start)
                assert probing.wait(timeout=3), "child never reached readiness polling"
                process = supervisor._process
                assert process is not None
                stopped = threads.submit(supervisor.stop).result(timeout=4)
                assert stopped["cleanup_verified"]
                with pytest.raises(ComfySupervisorError, match="startup was cancelled"):
                    starting.result(timeout=1)
            assert process.poll() is not None
            assert containment.active() == ()
            assert broker.snapshot()["active_count"] == 0
            assert broker.snapshot()["active_process_count"] == 0
            assert lifecycle.discover(observed_at_ns=sys.maxsize) == ()
            # Cancellation must not poison a later explicit start of this worker.
            monkeypatch.setattr(supervisor, "_ready", ready)
            supervisor.start()
            assert supervisor.status()["ready"]
            assert broker.snapshot()["active_count"] == 1
        elif startup_case == "renewal-denied":
            with pytest.raises(RuntimeError, match="resource renewal revoked"):
                supervisor.start()
        else:
            supervisor.start()
            assert broker.snapshot()["active_count"] == 1
            assert broker.snapshot()["active_process_count"] == 1
            assert broker.active_leases()[0].receipt.expires_at_ns > time.time_ns()
            assert lifecycle.get("comfyui.gpu-governed").definition.declared_blockers == ()
    finally:
        supervisor.stop()
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_process_count"] == 0
    assert containment.active() == ()


def test_launch_configuration_rejects_unmanaged_ports_and_unstable_gpu_ids():
    with pytest.raises(ValueError, match="private pool"):
        ComfyLaunchConfiguration("bad-port", 10190, (), {}, 1024, vram_mode="cpu")
    with pytest.raises(ValueError, match="stable NVIDIA UUID"):
        ComfyLaunchConfiguration(
            "bad-gpu",
            COMFY_DEFAULT_PORT_MIN,
            ("cuda-0",),
            {"cuda-0": 1024},
            1024,
        )


@pytest.mark.parametrize("suffix", [".png", ".jpg", ".wav", ".mp4"])
def test_directory_stages_exact_owned_input_atomically_and_cleans_idempotently(tmp_path, suffix):
    source = tmp_path / "comfy-source"
    source.mkdir()
    (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
    containment, lifecycle = _authorities(tmp_path)
    directory = ComfySupervisorDirectory(
        source_root=source,
        state_root=tmp_path / "state" / "comfyui",
        cache_root=tmp_path / "cache",
        log_root=tmp_path / "logs",
        containment=containment,
        lifecycle=lifecycle,
        python_executable=sys.executable,
        require_linux=False,
    )
    configuration = ComfyLaunchConfiguration(
        "input-fixture",
        _managed_port(),
        (),
        {},
        1024,
        vram_mode="cpu",
        preview_method="none",
    )
    directory._save_configuration(configuration)
    (directory.state_root / "input-fixture" / "input").mkdir(parents=True)
    directory.lifecycle.get = lambda worker_id: SimpleNamespace(
        worker_id=worker_id,
        generation=7,
        state="ready",
        process=object(),
    )
    digest = hashlib.sha256(PNG).hexdigest()
    operation_id = "comfy-stage-operation"
    relative, created = directory.stage_input(
            instance_id="comfyui.input-fixture",
            generation=7,
            operation_id=operation_id,
            sha256=digest,
            size_bytes=len(PNG),
            suffix=suffix,
            chunks=iter((PNG,)),
    )
    assert created is True
    assert relative == directory.relative_input_name(operation_id, digest, suffix=suffix)
    target = directory.state_root / "input-fixture" / "input" / relative
    assert target.read_bytes() == PNG
    replay_relative, replay_created = directory.stage_input(
            instance_id="comfyui.input-fixture",
            generation=7,
            operation_id=operation_id,
            sha256=digest,
            size_bytes=len(PNG),
            suffix=suffix,
            chunks=iter((b"must-not-be-read",)),
    )
    assert (replay_relative, replay_created) == (relative, False)

    directory.cleanup_inputs(
            instance_id="comfyui.input-fixture",
            generation=7,
            operation_id=operation_id,
            sha256_values=(digest,),
    )
    directory.cleanup_inputs(
            instance_id="comfyui.input-fixture",
            generation=7,
            operation_id=operation_id,
            sha256_values=(digest,),
    )
    assert not target.exists()
    assert containment.active() == ()


def test_directory_input_staging_rejects_symlink_containment_and_hash_mismatch(tmp_path):
    source = tmp_path / "comfy-source"
    source.mkdir()
    (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
    containment, lifecycle = _authorities(tmp_path)
    directory = ComfySupervisorDirectory(
        source_root=source,
        state_root=tmp_path / "state" / "comfyui",
        cache_root=tmp_path / "cache",
        log_root=tmp_path / "logs",
        containment=containment,
        lifecycle=lifecycle,
        python_executable=sys.executable,
        require_linux=False,
    )
    configuration = ComfyLaunchConfiguration(
        "unsafe-input-fixture",
        _managed_port(),
        (),
        {},
        1024,
        vram_mode="cpu",
        preview_method="none",
    )
    directory._save_configuration(configuration)
    (directory.state_root / "unsafe-input-fixture" / "input").mkdir(parents=True)
    directory.lifecycle.get = lambda worker_id: SimpleNamespace(
        worker_id=worker_id,
        generation=7,
        state="ready",
        process=object(),
    )
    digest = hashlib.sha256(PNG).hexdigest()
    with pytest.raises(ComfySupervisorError, match="immutable CAS identity"):
        directory.stage_input(
                instance_id="comfyui.unsafe-input-fixture",
                generation=7,
                operation_id="hash-mismatch",
                sha256=digest,
                size_bytes=len(PNG),
                chunks=iter((PNG[:-1] + bytes([PNG[-1] ^ 1]),)),
        )
    input_root = directory.state_root / "unsafe-input-fixture" / "input"
    outside = tmp_path / "outside"
    outside.mkdir()
    segment = directory.relative_input_name("symlink-case", digest).split("/", 1)[0]
    try:
        (input_root / segment).symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks are unavailable on this test host")
    with pytest.raises(ComfySupervisorError, match="safely contained"):
        directory.stage_input(
                instance_id="comfyui.unsafe-input-fixture",
                generation=7,
                operation_id="symlink-case",
                sha256=digest,
                size_bytes=len(PNG),
                chunks=iter((PNG,)),
        )
    assert tuple(outside.iterdir()) == ()
    assert containment.active() == ()


def test_gateway_restart_reconciles_only_exact_probe_ready_comfy_process(tmp_path):
    source = tmp_path / "comfy-source"
    source.mkdir()
    (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
    containment, lifecycle = _authorities(tmp_path)
    configuration = ComfyLaunchConfiguration(
        "restart-fixture",
        _managed_port(),
        (),
        {},
        1024,
        vram_mode="cpu",
        preview_method="none",
    )

    def directory(authority):
        return ComfySupervisorDirectory(
            source_root=source,
            state_root=tmp_path / "state" / "comfyui",
            cache_root=tmp_path / "cache",
            log_root=tmp_path / "logs",
            containment=containment,
            lifecycle=authority,
            python_executable=sys.executable,
            require_linux=False,
        )

    first = directory(lifecycle)
    instance = first.start(configuration)
    original = first._supervisors[instance.worker_id]
    original._heartbeat.stop()
    original._heartbeat = None

    restarted_lifecycle = PrivateWorkerLifecycleAuthority(
        tmp_path / "private-workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id="comfy-supervisor-test",
    )
    assert restarted_lifecycle.get(instance.worker_id).state == "reserved"
    second = directory(restarted_lifecycle)
    result = second.reconcile()
    assert result["adopted_worker_ids"] == [instance.worker_id]
    assert result["quarantined_worker_ids"] == []
    assert PrivateWorkerComfyInstanceProvider(restarted_lifecycle).instances() == (
        instance,
    )
    receipt = second.stop("restart-fixture")
    assert receipt["cleanup_verified"]
    original.stop()
    assert containment.active() == ()


def test_stop_all_skips_terminal_worker_with_deleted_launch_config(tmp_path):
    source = tmp_path / "comfy-source"
    source.mkdir()
    (source / "main.py").write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    containment, lifecycle = _authorities(tmp_path)
    configuration = ComfyLaunchConfiguration(
        "failed-start-fixture",
        _managed_port(),
        (),
        {},
        1024,
        vram_mode="cpu",
        preview_method="none",
    )
    directory = ComfySupervisorDirectory(
        source_root=source,
        state_root=tmp_path / "state" / "comfyui",
        cache_root=tmp_path / "cache",
        log_root=tmp_path / "logs",
        containment=containment,
        lifecycle=lifecycle,
        python_executable=sys.executable,
        require_linux=False,
    )
    with pytest.raises(ComfySupervisorError):
        directory.start(configuration)
    workers = lifecycle.list(include_terminal=True)
    assert len(workers) == 1
    assert not directory._configuration_path(workers[0].worker_id).exists()
    directory.optional_releases = object()
    result = directory.stop_all()
    assert result["stopped_count"] == 0
    assert result["receipts"] == []
