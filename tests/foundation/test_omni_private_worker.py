"""No-weight qualification for the AR-owned generic Omni worker boundary."""

from __future__ import annotations

from pathlib import Path
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request

import pytest

import agent_rocko.omni_private_worker as worker_module
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.omni_engine_catalog import load_omni_engine_catalog
from agent_rocko.omni_private_worker import (
    MAX_OMNI_WORKER_RESPONSE_BYTES,
    OMNI_GENERIC_PORT_MAX,
    OMNI_GENERIC_PORT_MIN,
    OmniPrivateWorkerClient,
    OmniPrivateWorkerCancelledBeforeEffect,
    OmniPrivateWorkerConflict,
    OmniPrivateWorkerManager,
    OmniPrivateWorkerProtocolError,
    OmniPrivateWorkerSupervisor,
    OmniPrivateWorkerUnavailable,
    OmniPrivateWorkerUnsupported,
    OmniWorkerLaunchConfiguration,
    require_omni_runtime_definition,
    validate_omni_runtime_definitions,
)
from agent_rocko.private_worker_lifecycle import PrivateWorkerLifecycleAuthority
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


GIB = 1024**3

_FAKE_WORKER = r"""
import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument("--model", required=True)
parser.add_argument("--port", type=int, required=True)
parser.add_argument("--device", required=True)
parser.add_argument("--variant", required=True)
parser.add_argument("--precision")
parser.add_argument("--variant-weights-dir")
args = parser.parse_args()

TOKEN = os.environ["AR_OMNI_WORKER_TOKEN"]
LOCK = threading.Lock()
LOADED = False
CANCEL = threading.Event()
LORAS = []

class Server(ThreadingHTTPServer):
    daemon_threads = True

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        return

    def _authorized(self):
        return self.headers.get("X-AR-Worker-Token", "") == TOKEN

    def _json(self, status, value):
        body = json.dumps(value, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _payload(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 32 * 1024 * 1024:
            raise ValueError("request too large")
        raw = self.rfile.read(length)
        return {} if not raw else json.loads(raw)

    def do_GET(self):
        if not self._authorized():
            self._json(401, {"detail": "unauthorized"})
            return
        if self.path == "/ace_step/lora/list":
            with LOCK:
                loras = list(LORAS)
            self._json(200, {"loras": loras})
            return
        if self.path == "/ace_step/state":
            self._json(200, {"model_variant": args.variant, "model_loaded": LOADED,
                "model_format": "native", "model_supported_tasks": ["text2music", "cover", "repaint", "extract", "lego", "complete"],
                "lm_ready": False, "mode_lora_ready": {"lyric2vocal": False, "text2samples": False}})
            return
        if self.path == "/audio_lab/state":
            with LOCK:
                loaded = LOADED
                cancelled = CANCEL.is_set()
            self._json(200, {
                "device": args.device,
                "sa": None if not loaded else {
                    "variant_id": args.variant,
                    "format": "native",
                    "sample_rate": 16000,
                    "max_duration_s": 120.0,
                    "valid_samplers": ["dpmpp-3m-sde"],
                },
                "clap": None if not loaded else {"variant_id": "laion-clap-htsat"},
                "cancelled": cancelled,
            })
            return
        if self.path != "/health":
            self._json(404, {"detail": "unknown"})
            return
        with LOCK:
            loaded = LOADED
        self._json(200, {
            "status": "ready" if loaded else "idle",
            "model": args.model,
            "variant": args.variant,
            "device": args.device,
            "loaded": loaded,
        })

    def do_POST(self):
        global LOADED
        if not self._authorized():
            self._json(401, {"detail": "unauthorized"})
            return
        try:
            payload = self._payload()
        except Exception:
            self._json(400, {"detail": "invalid request"})
            return
        if self.path == "/load":
            with LOCK:
                LOADED = True
            self._json(200, {"status": "ok", "model": args.model})
            return
        if self.path in {
            "/ace_step/load_model", "/ace_step/load_lm",
            "/audio_lab/load_sa", "/audio_lab/load_clap",
        }:
            self._json(200, {"status": "loaded"})
            return
        if self.path in {"/ace_step/cancel/clear", "/audio_lab/cancel/clear"}:
            CANCEL.clear()
            self._json(200, {"cleared": True})
            return
        if self.path in {"/abort", "/ace_step/cancel", "/audio_lab/cancel"}:
            CANCEL.set()
            self._json(200, {"status": "abort_requested", "cancelled": True})
            return
        if self.path in {"/ace_step/unload", "/audio_lab/unload"}:
            self._json(200, {"status": "unloaded"})
            return
        if self.path == "/ace_step/lora/attach":
            item = {
                "name": payload["name"],
                "multiplier": payload.get("multiplier", 1.0),
                "adapter_file": payload.get("adapter_file"),
                "tier": "test",
                "enables_mode": None,
            }
            with LOCK:
                LORAS.append(item)
                loras = list(LORAS)
            self._json(200, {"loras": loras})
            return
        if self.path == "/ace_step/lora/detach":
            with LOCK:
                LORAS[:] = [item for item in LORAS if item["name"] != payload["name"]]
                loras = list(LORAS)
            self._json(200, {"loras": loras})
            return
        if self.path == "/unload":
            with LOCK:
                LOADED = False
            self._json(200, {"status": "ok"})
            return
        with LOCK:
            loaded = LOADED
        if not loaded:
            self._json(503, {"detail": "model not loaded"})
            return
        if self.path == "/infer/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for index in range(100):
                if CANCEL.is_set():
                    self.wfile.write(b'data: {"cancelled":true}\n\n')
                    self.wfile.flush()
                    return
                event = json.dumps({"delta": str(index)}).encode("utf-8")
                self.wfile.write(b"data: " + event + b"\n\n")
                self.wfile.flush()
                time.sleep(0.01)
            self.wfile.write(b'data: {"done":true}\n\n')
            self.wfile.flush()
            return
        if self.path == "/infer" and payload.get("text") == "fail":
            self._json(500, {"detail": "deterministic failure"})
            return
        if self.path == "/infer/audio_gen" and payload.get("prompt") == "slow":
            for _index in range(200):
                if CANCEL.is_set():
                    self._json(200, {"cancelled": True})
                    return
                time.sleep(0.005)
            self._json(200, {"status": "ok"})
            return
        allowed_infer = self.path == "/infer" or self.path == "/infer/tts"
        allowed_infer = allowed_infer or self.path.startswith("/infer/ace_")
        allowed_infer = allowed_infer or self.path.startswith("/infer/audio_")
        allowed_infer = allowed_infer or self.path.startswith("/infer/vae_")
        if not allowed_infer:
            self._json(404, {"detail": "unknown"})
            return
        self._json(200, {"status": "ok", "received_fields": sorted(payload)})

Server(("127.0.0.1", args.port), Handler).serve_forever()
"""


def _vector(*, cpu=0, ram=0, processes=0, io=0, vram=None):
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=processes,
        io_read_bytes_per_second=io,
        io_write_bytes_per_second=io,
        vram_bytes_by_device=vram or {},
    )


def _budget(*, ram=32 * GIB):
    return ResourceBudget(
        total=_vector(
            cpu=8_000,
            ram=ram,
            processes=32,
            io=256 * 1024**2,
        ),
        interactive_reserve=_vector(cpu=100, ram=256 * 1024**2, processes=1),
        recovery_reserve=_vector(cpu=100, ram=256 * 1024**2, processes=1),
    )


def _free_managed_port():
    import socket

    for port in range(OMNI_GENERIC_PORT_MIN, OMNI_GENERIC_PORT_MAX + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("no managed Omni test port is free")


def _placement(engine_id="qwen_omni_3b", variant_id="base", *, memory_mb=8192):
    engine = load_omni_engine_catalog().require(engine_id)
    return {
        "valid": True,
        "model": engine_id,
        "variant": variant_id,
        "placement_family": engine.placement_family,
        "mode": "single",
        "estimated_vram_mb": engine.variant(variant_id).estimated_vram_mb,
        "primary_device": "cpu",
        "gpu_pool": [],
        "gpu_uuids": [],
        "gpu_device_map": {},
        "budgets_mb": {},
        "logical_max_memory_mb": {"cpu": memory_mb},
        "hf_device_map": "cpu",
        "worker_device": "cpu",
        "component_devices": [],
        "component_device_map": {},
        "allow_cpu": True,
        "cpu_memory_mb": memory_mb,
        "external_compute_pids": {},
        "blockers": [],
        "warnings": ["no-weight test placement"],
    }


def _configuration(*, instance_id="test-one", port=None):
    return OmniWorkerLaunchConfiguration(
        instance_id=instance_id,
        engine_id="qwen_omni_3b",
        variant_id="base",
        port=_free_managed_port() if port is None else port,
        placement_plan=_placement(),
    )


def _ace_configuration(*, instance_id="ace-one", port=None):
    return OmniWorkerLaunchConfiguration(
        instance_id=instance_id,
        engine_id="ace_step",
        variant_id="ace-1.5",
        port=_free_managed_port() if port is None else port,
        placement_plan=_placement("ace_step", "ace-1.5"),
    )


def _audio_lab_configuration(*, instance_id="audio-lab-one", port=None):
    return OmniWorkerLaunchConfiguration(
        instance_id=instance_id,
        engine_id="audio_lab",
        variant_id="sao-open-small",
        port=_free_managed_port() if port is None else port,
        placement_plan=_placement("audio_lab", "sao-open-small"),
    )


def _authorities(tmp_path, *, ram=32 * GIB, instance_id="omni-generic-test"):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id=instance_id,
    )
    lifecycle = PrivateWorkerLifecycleAuthority(
        tmp_path / "workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id=instance_id,
    )
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget(ram=ram))
    return containment, lifecycle, broker


def _fake_script(tmp_path):
    path = tmp_path / "fake_omni_worker.py"
    path.write_text(textwrap.dedent(_FAKE_WORKER), encoding="utf-8")
    return path


def _manager(tmp_path, *, ram=32 * GIB, instance_id="omni-generic-test"):
    containment, lifecycle, broker = _authorities(
        tmp_path, ram=ram, instance_id=instance_id
    )
    manager = OmniPrivateWorkerManager(
        source_root=tmp_path,
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        containment=containment,
        worker_lifecycle=lifecycle,
        resource_broker=broker,
        resource_owner_instance_id=instance_id,
        python_executable=sys.executable,
        worker_script=_fake_script(tmp_path),
        startup_timeout_seconds=10,
        require_linux=False,
    )
    config = tmp_path / "engines" / "omni" / "server" / "config.py"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_bytes((Path(__file__).resolve().parents[2] / "engines/omni/server/config.py").read_bytes())
    audio = manager.state_root / "models" / "audio_lab" / "sao-open-small"
    audio.mkdir(parents=True, exist_ok=True)
    (audio / "model_config.json").write_text("{}", encoding="utf-8")
    (audio / "model.safetensors").write_bytes(b"test-only fake worker weights")
    return manager, containment, lifecycle, broker


def test_runtime_matrix_covers_exactly_thirteen_engines_without_false_support():
    definitions = validate_omni_runtime_definitions()
    assert len(definitions) == 13
    assert "minimax_music3" not in definitions
    assert definitions["ace_step"].expected_output_kinds == ("audio", "metadata")
    assert require_omni_runtime_definition("moshi").operation("chat").supported is False
    ranked = require_omni_runtime_definition("audio_lab").operation("generate_ranked")
    assert ranked.supported is False
    assert "retired donor gateway" in ranked.unsupported_reason
    assert all(
        operation.as_dict()["route_exposed"] is False
        for definition in definitions.values()
        for operation in definition.operations
    )


def test_launch_configuration_rejects_wrong_engine_variant_port_and_placement():
    with pytest.raises(OmniPrivateWorkerUnsupported, match="not a generic"):
        OmniWorkerLaunchConfiguration(
            "bad",
            "minimax_music3",
            "official-diffusers",
            18400,
            _placement(),
        )
    with pytest.raises(ValueError, match="variant"):
        OmniWorkerLaunchConfiguration("bad", "qwen_omni_3b", "awq", 18400, _placement())
    with pytest.raises(ValueError, match="managed pool"):
        OmniWorkerLaunchConfiguration(
            "bad", "qwen_omni_3b", "base", 10190, _placement()
        )
    wrong = _placement()
    wrong["model"] = "qwen_omni_7b"
    with pytest.raises(ValueError, match="identity"):
        OmniWorkerLaunchConfiguration("bad", "qwen_omni_3b", "base", 18400, wrong)


def test_private_client_rejects_oversized_declared_response(monkeypatch):
    client = OmniPrivateWorkerClient(18400, "x" * 48)

    class Response:
        headers = {"Content-Length": str(MAX_OMNI_WORKER_RESPONSE_BYTES + 1)}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _maximum):
            raise AssertionError("oversized response must not be read")

    monkeypatch.setattr(
        worker_module.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: Response(),
    )
    with pytest.raises(OmniPrivateWorkerProtocolError, match="byte bound"):
        client.health()


def test_manager_owns_h1_h2_process_load_invoke_abort_unload_and_stop(tmp_path):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    configuration = _configuration()
    started = manager.start(configuration)
    assert started["state"] == "ready"
    assert started["loaded"] is False
    assert started["loopback_only"] is True
    assert started["weighted_runtime_qualified"] is False
    assert started["resource_lease"]["status"] == "active"
    assert broker.snapshot()["active_count"] == 1
    assert broker.snapshot()["active_process_count"] == 1
    assert lifecycle.get(configuration.worker_id).state == "ready"
    assert len(containment.active(component_id=configuration.component_id)) == 1

    with pytest.raises(urllib.error.HTTPError) as unauthenticated:
        urllib.request.urlopen(
            started_url := f"http://127.0.0.1:{configuration.port}/health"
        )
    assert started_url.endswith("/health")
    assert unauthenticated.value.code == 401

    loaded = manager.load(configuration.worker_id)
    assert loaded["loaded"] is True
    batch = manager.invoke(
        configuration.worker_id,
        invocation_id="batch-1",
        mode="chat",
        payload={"text": "hello", "max_new_tokens": 4},
    )
    assert batch["result"]["status"] == "ok"

    result_box = {}

    def invoke_stream():
        result_box["result"] = manager.invoke(
            configuration.worker_id,
            invocation_id="stream-1",
            mode="chat",
            payload={"text": "hello"},
            streaming=True,
            timeout_seconds=10,
        )

    thread = threading.Thread(target=invoke_stream)
    thread.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        active = manager.status(configuration.worker_id)["active_invocation"]
        if active is not None:
            break
        time.sleep(0.01)
    else:
        raise AssertionError("stream invocation did not become active")
    aborted = manager.abort(configuration.worker_id, "stream-1")
    assert aborted["abort_requested"] is True
    thread.join(timeout=10)
    assert not thread.is_alive()
    events = result_box["result"]["result"]["events"]
    assert events[-1] == {"cancelled": True}

    assert manager.start(configuration)["state"] == "loaded"
    collision = _configuration(instance_id="test-two", port=configuration.port)
    with pytest.raises(OmniPrivateWorkerConflict, match="port"):
        manager.start(collision)
    assert manager.unload(configuration.worker_id)["unloaded"] is True
    stopped = manager.stop(configuration.worker_id)
    assert stopped["clean"] is True
    assert stopped["resource_released"] is True
    assert manager.stop(configuration.worker_id)["replayed"] is True
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_process_count"] == 0
    assert containment.active(component_id=configuration.component_id) == ()
    assert lifecycle.get(configuration.worker_id).cleanup_verified is True


def test_two_ace_workers_keep_transition_command_ids_distinct(tmp_path):
    manager, _containment, lifecycle, broker = _manager(tmp_path)
    first = _ace_configuration(instance_id="ace-first")
    try:
        assert manager.start(first)["state"] == "ready"
        assert lifecycle.get(first.worker_id).generation == 1
        assert manager.load(first.worker_id, {"bf16": True})["loaded"] is True
    finally:
        assert manager.stop(first.worker_id)["clean"] is True
    assert broker.snapshot()["active_count"] == 0
    # Retained command history survives a new distro instance. Its capability
    # generation restarts at one, so the next worker must not reuse the prior
    # worker's transition IDs.
    next_manager, _next_containment, next_lifecycle, next_broker = _manager(
        tmp_path, instance_id="omni-generic-next"
    )
    second = _ace_configuration(instance_id="ace-second")
    try:
        assert next_manager.start(second)["state"] == "ready"
        assert next_lifecycle.get(second.worker_id).generation == 1
        assert next_manager.load(second.worker_id, {"bf16": True})["loaded"] is True
    finally:
        assert next_manager.stop(second.worker_id)["clean"] is True
    assert next_broker.snapshot()["active_count"] == 0


def test_ace_step_lora_controls_stay_inside_exact_loaded_worker_and_h2_lease(
    tmp_path,
):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    configuration = _ace_configuration()
    manager.start(configuration)
    try:
        with pytest.raises(OmniPrivateWorkerConflict, match="loaded"):
            manager.ace_step_loras(configuration.worker_id)
        manager.load(configuration.worker_id)

        assert manager.ace_step_loras(configuration.worker_id)["loras"] == []
        attached = manager.ace_step_lora_attach(
            configuration.worker_id,
            "lyric2vocal",
            multiplier=0.75,
            adapter_file="adapter_model.safetensors",
        )
        assert attached["loras"] == [
            {
                "name": "lyric2vocal",
                "multiplier": 0.75,
                "adapter_file": "adapter_model.safetensors",
                "tier": "test",
                "enables_mode": None,
            }
        ]
        detached = manager.ace_step_lora_detach(
            configuration.worker_id, "lyric2vocal"
        )
        assert detached["loras"] == []
        assert broker.snapshot()["active_count"] == 1
        assert lifecycle.get(configuration.worker_id).state == "loaded"

        with pytest.raises(ValueError, match="safetensors basename"):
            manager.ace_step_lora_attach(
                configuration.worker_id,
                "unsafe",
                adapter_file="../unsafe.safetensors",
            )
    finally:
        stopped = manager.stop(configuration.worker_id)
    assert stopped["clean"] is True
    assert broker.snapshot()["active_count"] == 0
    assert containment.active(component_id=configuration.component_id) == ()
    assert lifecycle.get(configuration.worker_id).cleanup_verified is True


def test_audio_lab_state_is_bounded_path_free_and_forwarded_by_manager(tmp_path):
    manager, _containment, _lifecycle, _broker = _manager(tmp_path)
    configuration = _audio_lab_configuration()
    manager.start(configuration)
    try:
        manager.load(
            configuration.worker_id,
            {"load_clap": True, "clap_variant": "laion-clap-htsat"},
        )
        state = manager.audio_lab_state(configuration.worker_id)
        assert state == {
            "schema_version": 1,
            "worker_id": configuration.worker_id,
            "engine_id": "audio_lab",
            "sa": {
                "variant_id": "sao-open-small",
                "format": "native",
                "sample_rate": 16_000,
                "max_duration_s": 120.0,
                "valid_samplers": ["dpmpp-3m-sde"],
            },
            "clap": {"variant_id": "laion-clap-htsat"},
            "cancelled": False,
        }
        assert "device" not in state
        assert "path" not in str(state).lower()
    finally:
        manager.stop_all()


def test_audio_lab_ranked_session_is_bounded_exclusive_and_releases_on_error(
    tmp_path, request,
):
    manager, _containment, _lifecycle, _broker = _manager(tmp_path)
    configuration = _audio_lab_configuration(instance_id="ranked-exclusive")
    manager.start(configuration)
    request.addfinalizer(manager.stop_all)
    manager.load(
        configuration.worker_id,
        {"load_clap": True, "clap_variant": "laion-clap-htsat"},
    )
    acquired = threading.Event()
    release = threading.Event()
    invoked = threading.Event()
    failures = []

    def hold_session():
        try:
            with manager.audio_lab_ranked_session(
                configuration.worker_id, timeout_seconds=2
            ):
                acquired.set()
                assert release.wait(timeout=5)
        except BaseException as exc:
            failures.append(exc)

    def invoke_after_session():
        try:
            manager.invoke(
                configuration.worker_id,
                invocation_id="ranked-after-session",
                mode="generate",
                payload={"prompt": "after exclusive owner"},
                timeout_seconds=2,
            )
            invoked.set()
        except BaseException as exc:
            failures.append(exc)

    holder = threading.Thread(target=hold_session)
    waiter = threading.Thread(target=invoke_after_session)
    holder.start()
    assert acquired.wait(timeout=5)
    waiter.start()
    assert not invoked.wait(timeout=0.05)
    with pytest.raises(OmniPrivateWorkerConflict, match="acquisition timed out"):
        with manager.audio_lab_ranked_session(
            configuration.worker_id, timeout_seconds=0.05
        ):
            raise AssertionError("contended ranked session must not be entered")
    release.set()
    holder.join(timeout=5)
    waiter.join(timeout=5)
    assert not holder.is_alive() and not waiter.is_alive()
    assert invoked.is_set()
    assert failures == []

    load_finished = threading.Event()
    load_failures = []

    def load_while_loaded():
        try:
            manager.load(configuration.worker_id, {})
        except BaseException as exc:
            load_failures.append(exc)
        finally:
            load_finished.set()

    with manager.audio_lab_ranked_session(
        configuration.worker_id, timeout_seconds=1
    ):
        loader = threading.Thread(target=load_while_loaded)
        loader.start()
        assert not load_finished.wait(timeout=0.05)
    loader.join(timeout=5)
    assert not loader.is_alive()
    assert len(load_failures) == 1
    assert isinstance(load_failures[0], OmniPrivateWorkerConflict)

    with pytest.raises(RuntimeError, match="session body failed"):
        with manager.audio_lab_ranked_session(
            configuration.worker_id, timeout_seconds=1
        ):
            assert manager.audio_lab_state(configuration.worker_id)["sa"] is not None
            raise RuntimeError("session body failed")
    with manager.audio_lab_ranked_session(
        configuration.worker_id, timeout_seconds=1
    ) as session:
        assert session["exclusive"] is True

    unload_finished = threading.Event()
    unload_results = []

    def unload_after_session():
        unload_results.append(manager.unload(configuration.worker_id))
        unload_finished.set()

    with manager.audio_lab_ranked_session(
        configuration.worker_id, timeout_seconds=1
    ):
        unloader = threading.Thread(target=unload_after_session)
        unloader.start()
        assert not unload_finished.wait(timeout=0.05)
    unloader.join(timeout=5)
    assert not unloader.is_alive()
    assert unload_results == [
        {"worker_id": configuration.worker_id, "unloaded": True, "replayed": False}
    ]


def test_audio_lab_abort_remains_callable_during_ranked_session(tmp_path, request):
    manager, _containment, _lifecycle, _broker = _manager(tmp_path)
    configuration = _audio_lab_configuration(instance_id="ranked-cancel")
    manager.start(configuration)
    request.addfinalizer(manager.stop_all)
    manager.load(
        configuration.worker_id,
        {"load_clap": True, "clap_variant": "laion-clap-htsat"},
    )
    result_box = {}

    def invoke_slow():
        with manager.audio_lab_ranked_session(
            configuration.worker_id, timeout_seconds=2
        ):
            result_box["result"] = manager.invoke(
                configuration.worker_id,
                invocation_id="ranked-cancel-active",
                mode="generate",
                payload={"prompt": "slow"},
                timeout_seconds=2,
            )

    thread = threading.Thread(target=invoke_slow)
    thread.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        active = manager.status(configuration.worker_id)["active_invocation"]
        if active is not None:
            break
        time.sleep(0.01)
    else:
        raise AssertionError("ranked invocation did not become active")
    aborted = manager.abort(configuration.worker_id, "ranked-cancel-active")
    assert aborted["abort_requested"] is True
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert result_box["result"]["result"] == {"cancelled": True}
    with manager.audio_lab_ranked_session(
        configuration.worker_id, timeout_seconds=1
    ):
        pass


def test_audio_lab_ranked_private_fence_deadline_and_direct_rejection(
    tmp_path, request, monkeypatch,
):
    manager, _containment, _lifecycle, _broker = _manager(tmp_path)
    configuration = _audio_lab_configuration(instance_id="ranked-fence")
    manager.start(configuration)
    request.addfinalizer(manager.stop_all)
    manager.load(
        configuration.worker_id,
        {"load_clap": True, "clap_variant": "laion-clap-htsat"},
    )
    worker = manager._require_worker(configuration.worker_id)
    original_get = worker._client.get
    original_post = worker._client.post
    state_timeouts = []
    invocation_timeouts = []

    def observed_get(path, *, timeout_seconds):
        state_timeouts.append((path, timeout_seconds))
        return original_get(path, timeout_seconds=timeout_seconds)

    def observed_post(path, payload, *, timeout_seconds):
        invocation_timeouts.append((path, timeout_seconds))
        if path == "/audio_lab/cancel/clear":
            time.sleep(0.01)
        return original_post(path, payload, timeout_seconds=timeout_seconds)

    monkeypatch.setattr(worker._client, "get", observed_get)
    monkeypatch.setattr(worker._client, "post", observed_post)

    state = manager.audio_lab_state(
        configuration.worker_id, timeout_seconds=0.25
    )
    assert state["sa"] is not None
    assert len(state_timeouts) == 1
    assert state_timeouts[0][0] == "/audio_lab/state"
    assert 0 < state_timeouts[0][1] <= 0.25

    observed_active = {}

    def cancel_after_identity_publication():
        active = manager.status(configuration.worker_id)["active_invocation"]
        if active is None:  # resource admission now checks cancellation too
            return False
        observed_active.update(active)
        manager.abort(configuration.worker_id, "ranked-fenced-invocation")
        return True

    with manager.audio_lab_ranked_session(
        configuration.worker_id, timeout_seconds=1
    ):
        with pytest.raises(
            OmniPrivateWorkerCancelledBeforeEffect,
            match="cancelled before private inference",
        ):
            manager.invoke(
                configuration.worker_id,
                invocation_id="ranked-fenced-invocation",
                mode="generate",
                payload={"prompt": "must never reach private inference"},
                timeout_seconds=0.25,
                cancel_check=cancel_after_identity_publication,
            )
    assert observed_active["invocation_id"] == "ranked-fenced-invocation"
    status = manager.status(configuration.worker_id)
    assert status["state"] == "loaded"
    assert status["active_invocation"] is None

    with pytest.raises(OmniPrivateWorkerUnsupported, match="retired donor gateway"):
        manager.invoke(
            configuration.worker_id,
            invocation_id="ranked-direct-rejected",
            mode="generate_ranked",
            payload={"prompt": "direct ranked must stay closed"},
            timeout_seconds=0.25,
        )

    invocation_timeouts.clear()
    with manager.audio_lab_ranked_session(
        configuration.worker_id, timeout_seconds=1
    ):
        completed = manager.invoke(
            configuration.worker_id,
            invocation_id="ranked-deadline-budget",
            mode="generate",
            payload={"prompt": "bounded ordinary round"},
            timeout_seconds=0.25,
            cancel_check=lambda: False,
        )
    assert completed["result"]["status"] == "ok"
    clear_timeout = next(
        timeout for path, timeout in invocation_timeouts
        if path == "/audio_lab/cancel/clear"
    )
    infer_timeout = next(
        timeout for path, timeout in invocation_timeouts
        if path == "/infer/audio_gen"
    )
    assert 0 < infer_timeout < clear_timeout <= 0.25


def test_resource_denial_fails_closed_before_process_launch(tmp_path):
    containment, lifecycle, broker = _authorities(tmp_path, ram=4 * GIB)
    configuration = _configuration(instance_id="denied")
    supervisor = OmniPrivateWorkerSupervisor(
        configuration,
        source_root=tmp_path,
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        containment=containment,
        worker_lifecycle=lifecycle,
        resource_broker=broker,
        resource_owner_instance_id="omni-generic-test",
        python_executable=sys.executable,
        worker_script=_fake_script(tmp_path),
        startup_timeout_seconds=5,
        require_linux=False,
    )
    with pytest.raises(OmniPrivateWorkerUnavailable, match="admission"):
        supervisor.start()
    assert containment.active(component_id=configuration.component_id) == ()
    assert broker.snapshot()["active_count"] == 0
    snapshot = lifecycle.get(configuration.worker_id)
    assert snapshot.state == "stopped"
    assert snapshot.cleanup_verified is True


def test_manager_commit_failure_retires_started_process_and_resource(
    tmp_path, monkeypatch
):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    configuration = _configuration(instance_id="commit-failure")

    def fail_commit(_configuration):
        raise OSError("deterministic configuration commit failure")

    monkeypatch.setattr(manager, "_save_configuration", fail_commit)
    with pytest.raises(OSError, match="configuration commit failure"):
        manager.start(configuration)
    assert manager.list() == ()
    assert containment.active(component_id=configuration.component_id) == ()
    assert broker.snapshot()["active_count"] == 0
    snapshot = lifecycle.get(configuration.worker_id)
    assert snapshot.state == "stopped"
    assert snapshot.cleanup_verified is True


def test_unsupported_mode_and_transport_fields_fail_before_worker_request(tmp_path):
    manager, _containment, _lifecycle, _broker = _manager(tmp_path)
    configuration = _configuration()
    manager.start(configuration)
    manager.load(configuration.worker_id)
    try:
        with pytest.raises(OmniPrivateWorkerUnsupported, match="does not declare"):
            manager.invoke(
                configuration.worker_id,
                invocation_id="unsupported-1",
                mode="speech",
                payload={"text": "hello"},
            )
        with pytest.raises(ValueError, match="transport boundary"):
            manager.invoke(
                configuration.worker_id,
                invocation_id="unsafe-1",
                mode="chat",
                payload={"text": "hello", "output_path": "/tmp/result"},
            )
        with pytest.raises(OmniPrivateWorkerConflict, match="exact active"):
            manager.abort(configuration.worker_id, "not-active")
    finally:
        manager.stop_all()


@pytest.mark.parametrize("backend", ("native", "diffusers"))
def test_audio_lab_bad_loaded_controls_do_not_dispatch_or_degrade(tmp_path, backend):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    script = manager.worker_script
    script.write_text(script.read_text().replace('"format": "native"', f'"format": "{backend}"'))
    configuration = _audio_lab_configuration()
    manager.start(configuration)
    try:
        manager.load(configuration.worker_id)
        supervisor = manager._workers[configuration.worker_id]
        before = lifecycle.get(configuration.worker_id)
        calls = []
        original_post = supervisor._client.post

        def observe(path, payload, *, timeout_seconds):
            calls.append(path)
            return original_post(path, payload, timeout_seconds=timeout_seconds)

        supervisor._client.post = observe
        invalid = [({"sampler": "euler"}, "sampler"), ({"duration_s": 121}, "duration_s")]
        if backend == "diffusers":
            invalid += [({"sampler": "dpmpp-3m-sde"}, "native"),
                        ({"sigma_min": 0.0}, "native"), ({"sigma_max": 1.0}, "native")]
        for index, (controls, message) in enumerate(invalid):
            with pytest.raises(ValueError, match=message):
                manager.invoke(configuration.worker_id, invocation_id=f"bad-controls-{index}",
                               mode="generate", payload={"prompt": "breeze", **controls})
            assert calls == []  # No cancel reset, inference, or other POST.
            after = lifecycle.get(configuration.worker_id)
            assert (after.state, after.generation, after.process) == (before.state, before.generation, before.process)
            assert manager.status(configuration.worker_id)["active_invocation"] is None
        if backend == "diffusers":
            with pytest.raises(ValueError, match="init_noise_level"):
                manager.invoke(configuration.worker_id, invocation_id="bad-a2a-controls", mode="audio_to_audio",
                               payload={"prompt": "breeze", "init_audio_base64": "AAAAAAAA", "init_noise_level": 0.0})
            assert calls == []
        # A corrected request uses the same loaded process, with no reload/restart.
        valid = {"prompt": "breeze", "duration_s": 3, "steps": 2}
        if backend == "native":
            valid["sampler"] = "dpmpp-3m-sde"
        result = manager.invoke(configuration.worker_id, invocation_id="corrected-controls", mode="generate", payload=valid)
        assert result["result"]["status"] == "ok"
        assert calls == ["/audio_lab/cancel/clear", "/infer/audio_gen"]
        assert lifecycle.get(configuration.worker_id).state == "loaded"
    finally:
        stopped = manager.stop(configuration.worker_id)
    assert stopped["clean"] and broker.snapshot()["active_count"] == 0
    assert containment.active(component_id=configuration.component_id) == ()


def test_audio_lab_loaded_control_rejection_is_not_an_indeterminate_effect(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.omni_application_services import build_omni_generation_application_service_binding
    from agent_rocko.product_artifacts import ProductArtifactStore

    manager, _containment, lifecycle, broker = _manager(tmp_path)
    script = manager.worker_script
    script.write_text(script.read_text().replace('"format": "native"', '"format": "diffusers"'))
    configuration = _audio_lab_configuration()
    manager.start(configuration)
    try:
        manager.load(configuration.worker_id)
        artifacts = ProductArtifactStore(tmp_path/"artifacts")
        operations = DurableJobDocumentStore(tmp_path/"operations.sqlite3")
        binding = build_omni_generation_application_service_binding(None, artifacts, operations, generic_manager=manager)
        registry = build_application_service_registry((binding,))
        context = ApplicationServiceContext("test-controls", ApplicationPrincipal.internal("owner", ("omni:invoke",)))
        result = registry.invoke("omni.generate", context, dict(action="generate", engine_id="audio_lab",
            worker_id=configuration.worker_id, mode="generate", operation_id="bad-loaded-controls",
            idempotency_key="bad-loaded-controls-once", request={"prompt": "breeze", "sampler": "dpmpp-3m-sde"}))
        assert not result.ok and result.status == 400
        assert "native Stable Audio" in result.error_message
        assert operations.load("omni:bad-loaded-controls").document["state"] == "rejected"
        assert lifecycle.get(configuration.worker_id).state == "loaded"
        assert artifacts.enumerate_manifests() == ()
    finally:
        assert manager.stop(configuration.worker_id)["clean"]
    assert broker.snapshot()["active_count"] == 0


def test_audio_lab_absent_component_rejects_before_inference(tmp_path):
    from contextlib import closing
    import sqlite3

    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.omni_application_services import build_omni_generation_application_service_binding
    from agent_rocko.product_artifacts import ProductArtifactStore

    manager, containment, lifecycle, broker = _manager(tmp_path)
    script = manager.worker_script
    original = script.read_text()
    assert original.count('"sa": None if not loaded else {') == 1
    script.write_text(original.replace('"sa": None if not loaded else {', '"sa": None if True else {'))
    configuration = _audio_lab_configuration()
    manager.start(configuration)
    try:
        manager.load(configuration.worker_id)
        supervisor = manager._workers[configuration.worker_id]
        before = lifecycle.get(configuration.worker_id)
        posts = []
        original_post = supervisor._client.post

        def observe(path, payload, *, timeout_seconds):
            posts.append(path)
            return original_post(path, payload, timeout_seconds=timeout_seconds)

        supervisor._client.post = observe
        artifacts = ProductArtifactStore(tmp_path/"artifacts")
        operations = DurableJobDocumentStore(tmp_path/"operations.sqlite3")
        binding = build_omni_generation_application_service_binding(None, artifacts, operations, generic_manager=manager)
        registry = build_application_service_registry((binding,))
        context = ApplicationServiceContext("test-component-absence", ApplicationPrincipal.internal("owner", ("omni:invoke",)))
        result = registry.invoke("omni.generate", context, dict(action="generate", engine_id="audio_lab",
            worker_id=configuration.worker_id, mode="generate", operation_id="absent-stable-audio",
            idempotency_key="absent-stable-audio-once", request={"prompt": "breeze"}))
        assert not result.ok and result.status == 400
        assert "Stable Audio must be loaded" in result.error_message
        document = operations.load("omni:absent-stable-audio").document
        assert document["state"] == "rejected"
        assert document["failure_code"] == "omni.private_request_rejected"
        assert posts == []
        after = lifecycle.get(configuration.worker_id)
        assert (after.state, after.generation, after.process) == (before.state, before.generation, before.process)
        assert manager.status(configuration.worker_id)["active_invocation"] is None
        assert artifacts.enumerate_manifests() == ()
        with closing(sqlite3.connect(operations.database_path.with_suffix(".private-results.sqlite3"))) as connection:
            assert connection.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0
    finally:
        assert manager.stop(configuration.worker_id)["clean"]
    assert broker.snapshot()["active_count"] == 0
    assert containment.active(component_id=configuration.component_id) == ()
