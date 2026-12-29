"""Swarm P0/P1 regression tests for Creative Engines (Core-05), Core Runtime (Core-11/Cross), and Mediated Context (Core-03)."""

from __future__ import annotations

import ast
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
import urllib.request

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest


# ---------------------------------------------------------------------------
# 1. CRIT-12: Project Maya recipe dispatch in OptionalRuntimePreparer
# ---------------------------------------------------------------------------


def test_crit12_optional_runtime_preparer_routes_maya_cmake_to_native_pack(
    monkeypatch, tmp_path: Path
):
    from agent_rocko import python_release_preparation as prp

    preparer = prp.OptionalRuntimePreparer(runner=object(), request_factory=object())
    calls: list[str] = []
    monkeypatch.setattr(prp, "validate_current_preparation_review", lambda r: r)
    monkeypatch.setattr(
        preparer.native_pack,
        "prepare",
        lambda review, directory, **kw: calls.append("native_pack") or {"ok": True},
    )
    monkeypatch.setattr(
        preparer.python,
        "prepare",
        lambda review, directory, **kw: (_ for _ in ()).throw(
            AssertionError("maya-cmake must not route to PythonReleasePreparer")
        ),
    )

    result = preparer.prepare({"recipe": "maya-cmake", "component_id": "inference.maya"}, tmp_path)
    assert result == {"ok": True}
    assert calls == ["native_pack"]


# ---------------------------------------------------------------------------
# 2. CRIT-13 & Core-05 HIGH-06 & HIGH-01 & LOW-01: TTS gateway / worker / audio_io
# ---------------------------------------------------------------------------


def _load_tts_api_functions(names: set[str], extra_ns: dict) -> dict:
    tree = ast.parse(Path("engines/tts_server/server/tts_api_server.py").read_text(encoding="utf-8"))
    nodes = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
    ]
    for node in nodes:
        node.decorator_list = []
    ns = dict(extra_ns)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "tts_api_extract", "exec"), ns)
    return ns


def test_crit13_resolve_deliver_to_confines_to_safe_roots(tmp_path: Path):
    import re as _re

    projects = tmp_path / "projects"
    output = tmp_path / "output"
    outside = tmp_path / "outside"
    projects.mkdir()
    output.mkdir()
    outside.mkdir()

    def _is_rel(path: Path, base: Path) -> bool:
        try:
            path.relative_to(base)
            return True
        except ValueError:
            return False

    ns = _load_tts_api_functions(
        {"_has_symlink_component", "_resolve_deliver_to"},
        {
            "Path": Path,
            "re": _re,
            "HTTPException": HTTPException,
            "PROJECTS_OUTPUT": projects,
            "OUTPUT_DIR": output,
            "_OUTPUT_FORMATS": {"wav", "mp3", "flac"},
            "_path_is_relative_to": _is_rel,
        },
    )
    resolve_deliver_to = ns["_resolve_deliver_to"]

    # Reject C:, /mnt/c, traversal, outside roots
    for bad in (
        "C:\\Windows\\Temp\\evil.wav",
        "c:/Users/test/evil.wav",
        "/mnt/c/Users/test/evil.wav",
        str(output / ".." / "outside" / "escape.wav"),
        str(outside / "escape.wav"),
        str(output),
    ):
        with pytest.raises(HTTPException) as exc:
            resolve_deliver_to(bad, "wav")
        assert exc.value.status_code == 400

    # Accept valid path inside OUTPUT_DIR
    good_target = output / "subdir" / "clip.wav"
    resolved, fmt = resolve_deliver_to(str(good_target), "wav")
    assert resolved == good_target.resolve(strict=False)
    assert fmt == "wav"


def test_core05_high06_whisper_endpoints_never_mark_failed_or_dead_worker_ready(tmp_path: Path):
    import uuid as _uuid

    marked_ready: list[str] = []
    finalized: list[tuple] = []

    class FailingClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, *args, **kwargs):
            raise TimeoutError("whisper timed out")

    worker = SimpleNamespace(
        worker_id="whisper-1",
        port=19101,
        status="busy",
        current_job="srt",
        process=SimpleNamespace(pid=12345),
        process_start_token="tok-1",
    )

    ns = _load_tts_api_functions(
        {"_generate_srt_in_pipeline"},
        {
            "Path": Path,
            "os": os,
            "json": json,
            "uuid": _uuid,
            "_validate_transcription_choice": lambda *a, **k: None,
            "require_observed_runtime_content": lambda *a: None,
            "_subtitle_source_text": lambda m, t: t,
            "_ensure_pipeline_worker_ready_sync": lambda *a: None,
            "_reserve_worker": lambda *a: worker,
            "httpx": SimpleNamespace(Client=FailingClient),
            "logger": SimpleNamespace(warning=lambda *a: None),
            "registry": SimpleNamespace(mark_ready=marked_ready.append),
            "_finalize_worker": lambda *a, **k: finalized.append((a, k)) or True,
        },
    )

    res = ns["_generate_srt_in_pipeline"](tmp_path / "a.wav", tmp_path, "a", 3, "base")
    assert "error" in res
    assert marked_ready == []
    assert len(finalized) == 1
    assert finalized[0][1]["ambiguous"] is True


def test_core05_high01_tts_worker_token_middleware(monkeypatch):
    # Extract middleware + app registration without importing heavy ML deps
    src = Path("engines/tts_server/server/tts_worker.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    assert any(
        isinstance(n, ast.AsyncFunctionDef) and n.name == "_require_tts_worker_token"
        for n in tree.body
    )
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    import hmac

    ns = {"os": os, "hmac": hmac, "FastAPI": FastAPI, "Request": Request, "JSONResponse": JSONResponse}
    app = FastAPI()
    ns["worker_app"] = app
    ns["_WORKER_TOKEN_ENV"] = "AR_TTS_WORKER_TOKEN"
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {
            "_configured_worker_token",
            "_require_tts_worker_token",
        }:
            exec(compile(ast.Module(body=[node], type_ignores=[]), "tts_worker_mw", "exec"), ns)

    @app.post("/infer")
    async def _infer():
        return {"ok": True}

    client = TestClient(app)
    # Without env token configured -> allowed
    monkeypatch.delenv("AR_TTS_WORKER_TOKEN", raising=False)
    monkeypatch.delenv("AR_WORKER_TOKEN", raising=False)
    assert client.post("/infer").status_code == 200

    # With env token configured -> unauthorized without token, authorized with Bearer or X-AR-Worker-Token
    monkeypatch.setenv("AR_TTS_WORKER_TOKEN", "secret-tts-worker-tok-123456")
    assert client.post("/infer").status_code == 401
    assert client.post("/infer", headers={"X-AR-Worker-Token": "wrong"}).status_code == 401
    assert (
        client.post("/infer", headers={"X-AR-Worker-Token": "secret-tts-worker-tok-123456"}).status_code
        == 200
    )
    assert (
        client.post(
            "/infer", headers={"Authorization": "Bearer secret-tts-worker-tok-123456"}
        ).status_code
        == 200
    )


def test_core05_low01_tempfile_calls_pin_dir():
    for rel_path in (
        "engines/tts_server/server/audio_io.py",
        "engines/omni/server/moss_tts_loaders.py",
    ):
        tree = ast.parse(Path(rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in {"TemporaryDirectory", "TemporaryFile", "NamedTemporaryFile"}:
                    kw_names = {kw.arg for kw in node.keywords}
                    assert "dir" in kw_names, f"{rel_path}:{node.lineno} missing dir= on {node.func.attr}"


# ---------------------------------------------------------------------------
# 3. CRIT-14: local_media_client SSRF, port blocking, redirect & byte cap
# ---------------------------------------------------------------------------


def test_crit14_local_media_client_blocks_ports_private_ips_and_redirects(monkeypatch):
    from agent_rocko import local_media_client as lmc

    monkeypatch.setenv("AR_PORT", "17777")
    for blocked_url in (
        "http://127.0.0.1:10190/api/v1/health",
        "http://127.0.0.1:17777/api/v1/health",
        "http://127.0.0.1:18190/api/health",
        "http://127.0.0.1:19100/infer",
        "http://127.0.0.1:19999/load",
        "http://10.0.0.1/secret.png",
        "http://192.168.1.10/secret.png",
        "http://172.16.0.5/secret.png",
        "http://169.254.169.254/latest/meta-data/",
        "http://224.0.0.1/multicast.png",
        "http://[64:ff9b::127.0.0.1]/nat64.png",
    ):
        with pytest.raises(ValueError):
            lmc._validate_and_resolve_url(blocked_url)

    # Confirm curl.exe command does NOT include -L
    src = Path("src/agent_rocko/local_media_client.py").read_text(encoding="utf-8")
    assert '"-L"' not in src and "'-L'" not in src

    # Test redirect from loopback server to control port is blocked + streaming byte cap enforced
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect-control":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:10190/api/v1/health")
                self.end_headers()
            elif self.path == "/redirect-meta":
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                self.end_headers()
            elif self.path == "/big":
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(b"x" * 2048)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(ValueError):
            lmc._http_call(f"http://127.0.0.1:{port}/redirect-control", max_bytes=1024, timeout=5)
        with pytest.raises(ValueError):
            lmc._http_call(f"http://127.0.0.1:{port}/redirect-meta", max_bytes=1024, timeout=5)
        with pytest.raises(ValueError, match="size limit"):
            lmc._http_call(f"http://127.0.0.1:{port}/big", max_bytes=512, timeout=5)
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 4. Core-05 HIGH-02..08 & MED-01, MED-03
# ---------------------------------------------------------------------------


def test_core05_high02_stem_worker_sets_cuda_visible_devices_before_import(monkeypatch, tmp_path: Path):
    from agent_rocko import media_audio_stem_worker as worker

    src_audio = tmp_path / "in.wav"
    src_audio.write_bytes(b"RIFF")
    model_file = tmp_path / "model.ckpt"
    model_file.write_bytes(b"ckpt")
    observed_env: list[str | None] = []

    class _FakeSepMod:
        class Separator:
            def __init__(self, **kwargs):
                observed_env.append(os.environ.get("CUDA_VISIBLE_DEVICES"))

            def load_model(self, **kwargs):
                pass

            def separate(self, path):
                out = tmp_path / "out" / "in_(Vocals).wav"
                out.write_bytes(b"RIFF")
                return [str(out)]

    # Hook import to check CUDA_VISIBLE_DEVICES AT IMPORT TIME!
    import builtins

    real_import = builtins.__import__

    def _spy_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "audio_separator.separator":
            observed_env.append(os.environ.get("CUDA_VISIBLE_DEVICES"))
            return _FakeSepMod
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1")
    monkeypatch.setattr(builtins, "__import__", _spy_import)
    res = worker.run_job(
        {
            "source_path": str(src_audio),
            "output_dir": str(tmp_path / "out"),
            "model_dir": str(tmp_path),
            "model_filename": "model.ckpt",
            "stems": ["vocals"],
            "device": "cpu",
        }
    )
    assert res["ok"] is True
    assert observed_env[0] == ""


def test_core05_high03_stem_separation_stream_hash_and_concurrent_cancel(tmp_path: Path):
    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        ApplicationServiceError,
    )
    from agent_rocko.media_audio_stem_separation import (
        StemSeparationRuntime,
        _stream_file_sha256,
    )
    from agent_rocko.product_artifacts import ProductArtifactStore

    # Streaming SHA-256 matches hashlib.sha256
    blob = tmp_path / "weights.ckpt"
    payload = b"abc123" * 20000
    blob.write_bytes(payload)
    assert _stream_file_sha256(blob, chunk_size=1024) == hashlib.sha256(payload).hexdigest()

    # Concurrent cancel during worker run must not crash with unhandled JobDocumentConflict
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    src_file = tmp_path / "track.wav"
    src_file.write_bytes(b"RIFF" + b"\x00" * 64)
    manifest = artifacts.put_file(src_file, media_type="audio/wav", producer="test")

    models_root = tmp_path / "models"
    model_dir = models_root / "bs_roformer_vocals"
    model_dir.mkdir(parents=True)
    (model_dir / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").write_bytes(b"fake-ckpt")

    ctx = ApplicationServiceContext(
        "req-stem-1", ApplicationPrincipal.internal("op-1", ("media:stem",))
    )
    service_holder: dict[str, StemSeparationRuntime] = {}

    def _runner_that_gets_cancelled(job_spec, scratch_dir, timeout_seconds):
        service_holder["svc"].cancel(ctx, "stem-op-1")
        raise RuntimeError("worker killed by cancel")

    svc = StemSeparationRuntime(
        artifact_store=artifacts,
        work_root=tmp_path / "work",
        models_root=models_root,
        python_executable=Path(sys.executable),
        worker_runner=_runner_that_gets_cancelled,
    )
    service_holder["svc"] = svc

    with pytest.raises(ApplicationServiceError) as err:
        svc.separate(
            ctx,
            {
                "operation_id": "stem-op-1",
                "idempotency_key": "idem-stem-1",
                "source_artifact_id": manifest.artifact_id,
                "model_id": "bs_roformer_vocals",
                "stems": ["vocals"],
            },
        )
    assert err.value.code == "media.audio.stem_cancelled"
    assert svc.status(ctx, "stem-op-1")["state"] == "cancelled"


def test_core05_high04_high05_omni_worker_lock_and_idempotent_unload():
    src = Path("engines/omni/server/omni_worker.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    funcs = {
        n.name: n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for name in (
        "audio_lab_unload",
        "infer_audio_gen",
        "minimax_music3_unload",
        "infer_minimax_music3_generate",
        "ace_step_unload",
        "infer_ace_generate",
        "infer_ace_train_lora",
    ):
        assert isinstance(funcs[name], ast.AsyncFunctionDef), f"{name} must be async def under _INFER_LOCK"
        body_src = ast.get_source_segment(src, funcs[name]) or ""
        assert "_INFER_LOCK" in body_src or "_ace_call_locked" in body_src
    assert "already_unloaded" in (ast.get_source_segment(src, funcs["ace_step_unload"]) or "")
    assert "already_unloaded" in (ast.get_source_segment(src, funcs["audio_lab_unload"]) or "")


def test_core05_med01_omni_worker_unload_fails_closed_on_unverified_status(tmp_path: Path):
    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        ApplicationServiceError,
    )
    from agent_rocko.omni_application_services import (
        build_omni_management_application_service_binding,
    )
    from agent_rocko.optional_components import OptionalComponentStateAuthority

    class _BadStatusManager:
        def __init__(self, status_fn):
            self._status_fn = status_fn

        def start(self, *a, **k):
            return {}

        def list(self, *a, **k):
            return []

        def load(self, *a, **k):
            return {}

        def ace_step_loras(self, *a, **k):
            return []

        def ace_step_lora_attach(self, *a, **k):
            return {}

        def ace_step_lora_detach(self, *a, **k):
            return {}

        def abort(self, *a, **k):
            return {}

        def stop(self, *a, **k):
            return {}

        def unload(self, worker_id):
            return {"worker_id": worker_id, "unloaded": True, "replayed": False}

        def status(self, worker_id):
            return self._status_fn(worker_id)

    ctx = ApplicationServiceContext(
        "omni-verify", ApplicationPrincipal.internal("op-1", ("omni:manage",))
    )

    for bad_status in (
        lambda wid: (_ for _ in ()).throw(RuntimeError("boom")),
        lambda wid: {"worker_id": wid, "state": "degraded", "loaded": False},
        lambda wid: {"worker_id": wid, "state": "ready", "loaded": True},
        lambda wid: {"worker_id": wid, "state": "ready", "loaded": None},
    ):
        binding = build_omni_management_application_service_binding(
            component_state=OptionalComponentStateAuthority(tmp_path / "state"),
            generic_manager=_BadStatusManager(bad_status),
            device_provider=lambda: [],
            memory_provider=lambda: 32768,
        )
        with pytest.raises(ApplicationServiceError) as err:
            binding.handler(
                ctx,
                {
                    "action": "worker_unload",
                    "worker_id": "omni.ace_step.w1",
                    "confirmation": "unload:omni.ace_step.w1",
                },
            )
        assert err.value.status == 503
        assert err.value.code in {"omni.unload_unverified", "omni.observation_failed"}


def test_core05_high07_yue2_crash_reaps_child_clears_running_and_not_409():
    from agent_rocko import yue2_worker

    child = object.__new__(yue2_worker.NativeChild)
    child.args = SimpleNamespace(variant="q8", device="cuda:0", weights="/tmp/w", port=19500)
    child.lock = threading.RLock()
    child.io_lock = threading.Lock()
    child.stop_lock = threading.Lock()
    child.pending_cancels = set()
    child.job = None
    closed = []

    class _FakeProc:
        def __init__(self):
            self.waited = False
            self.crashed = False

        def poll(self):
            return -9 if self.crashed else None

        def wait(self, timeout=None):
            self.waited = True
            return -9

    proc = _FakeProc()

    class _FakeSock:
        def settimeout(self, t):
            pass

        def sendall(self, data):
            proc.crashed = True
            raise ConnectionResetError("child OOM killed")

        def shutdown(self, how):
            pass

        def close(self):
            closed.append(True)

    child.process = proc
    child.channel = _FakeSock()
    child.state = "ready"
    child.prepare = lambda value, plan_only=False: ("job-crash-1", {}, {})

    with pytest.raises(RuntimeError) as err:
        child.infer({"job_id": "job-crash-1"}, plan_only=False)
    assert "cancelled_model_unloaded" not in str(err.value)
    assert "yue2_child_crashed" in str(err.value)
    assert child.state == "idle"
    assert child.process is None
    assert child.channel is None
    assert closed == [True]


def test_core05_high08_creative_lease_releases_on_terminal_tts_with_dead_worker_pid(
    monkeypatch, tmp_path: Path
):
    from agent_rocko import creative_resource_leases as crl
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.global_resource_contracts import (
        AdmissionClass,
        GlobalResourceRequest,
    )
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    from agent_rocko.process_identity import ProcessIdentityObservation

    zero = ResourceVector(0, 0, 0, 0, 0, {})
    budget = ResourceBudget(
        total=ResourceVector(
            cpu_millicores=8000,
            ram_bytes=64 * 1024**3,
            process_slots=16,
            io_read_bytes_per_second=10**9,
            io_write_bytes_per_second=10**9,
            vram_bytes_by_device={"cuda:0": 16 * 1024**3},
        ),
        interactive_reserve=zero,
        recovery_reserve=zero,
    )
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", budget)
    authority = crl.CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3", broker, owner_instance_id="ar-test"
    )
    now = max(time.time_ns(), 1)
    request = GlobalResourceRequest(
        schema_version=1,
        request_id="req-dead-1",
        operation_id="tts-dead-worker-op",
        workload_id="tts-worker-1",
        workload_kind="tts",
        owner_instance_id="ar-test",
        admission_class=AdmissionClass("interactive"),
        requested=ResourceVector(100, 128 * 1024**2, 1, 0, 0, {}),
        submitted_at_ns=now,
        lease_duration_ns=60_000_000_000,
        priority=50,
        preemptible=False,
    )
    authority.admit(
        request,
        capability_id="tts.synthesize",
        activity_kind="tts_job",
        activity_id=crl.creative_activity_id("tts.synthesize", request.operation_id),
        now_ns=now,
    )
    # Simulate dead worker PID observation
    monkeypatch.setattr(
        crl,
        "observe_process_identity",
        lambda pid, observed_at_ns=None, **kw: ProcessIdentityObservation(
            pid=pid,
            state="absent",
            observed_at_ns=observed_at_ns or now,
            method="procfs",
            process_start_token=None,
        ),
    )
    dead_binding = {
        "worker_id": "kokoro-dead",
        "pid": 999999,
        "process_start_token": "tok-dead",
        "first_assigned_at_ns": now + 1,
        "last_assigned_at_ns": now + 2,
        "released_at_ns": None,
        "assignment_count": 1,
        "status": "active",
    }
    rec = authority.observe_external_status(
        "tts-dead-worker-op",
        "failed",
        now_ns=now + 5,
        worker_bindings=[dead_binding],
    )
    assert rec.status == "released"
    assert broker.active_leases() == ()


# ---------------------------------------------------------------------------
# 5. Core-11 H-01..H-11 & Cross-01 RED-06 & Cross-02 HIGH-04
# ---------------------------------------------------------------------------


def test_core11_h01_job_document_store_idempotent_replays(tmp_path: Path):
    from agent_rocko.job_document_store import (
        DurableJobDocumentStore,
        JobDocumentConflict,
        JobDocumentMigrationRegistry,
    )

    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    s1 = store.create(
        "doc-1",
        {"step": 1},
        document_schema="test.job",
        document_schema_version=1,
        command_id="cmd-create",
    )

    # mark_last_known_good replay
    lkg1 = store.mark_last_known_good("doc-1", expected_revision=s1.revision, command_id="cmd-lkg")
    lkg2 = store.mark_last_known_good("doc-1", expected_revision=s1.revision, command_id="cmd-lkg")
    assert lkg2.revision == lkg1.revision == 2
    assert lkg2.last_known_good_revision == 1

    # save rev 3, then recover replay
    s3 = store.save("doc-1", {"step": 3}, expected_revision=lkg1.revision, command_id="cmd-save3")
    rec1 = store.recover("doc-1", expected_revision=s3.revision, command_id="cmd-recover")
    rec2 = store.recover("doc-1", expected_revision=s3.revision, command_id="cmd-recover")
    assert rec2.revision == rec1.revision == 4
    assert rec2.document == {"step": 1}

    # migrate replay
    reg = JobDocumentMigrationRegistry()
    reg.register("test.job", 1, 2, "m-1-2", lambda doc: {**doc, "v": 2})
    m1 = store.migrate(
        "doc-1",
        expected_revision=rec1.revision,
        target_schema_version=2,
        command_id="cmd-mig",
        migrations=reg,
    )
    m2 = store.migrate(
        "doc-1",
        expected_revision=rec1.revision,
        target_schema_version=2,
        command_id="cmd-mig",
        migrations=reg,
    )
    assert m2.revision == m1.revision == 5
    assert m2.document_schema_version == 2

    # delete replay
    d1 = store.delete(
        "doc-1",
        expected_revision=m1.revision,
        command_id="cmd-del",
        confirmation=f"delete:doc-1:{m1.revision}",
    )
    d2 = store.delete(
        "doc-1",
        expected_revision=m1.revision,
        command_id="cmd-del",
        confirmation=f"delete:doc-1:{m1.revision}",
    )
    assert d2.deleted is True and d2.revision == d1.revision == 6

    # Reusing command_id with different expected_revision still conflicts
    with pytest.raises(JobDocumentConflict):
        store.mark_last_known_good("doc-1", expected_revision=2, command_id="cmd-lkg")


def test_core11_h02_python_environment_use_repair_staleness_guard(monkeypatch, tmp_path: Path):
    from agent_rocko import python_environment, python_environment_use as peu

    env_root = tmp_path / "envs"
    env_root.mkdir()
    lock = tmp_path / "lock.json"
    lock.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(peu, "set_lock_path", lambda env: lock)
    monkeypatch.setattr(peu, "environments_root", lambda env: env_root)
    monkeypatch.setattr(
        python_environment,
        "selected",
        lambda root: {"environment": "new-healthy-env", "groups": ["core"]},
    )

    act = peu.Activation(environ={"AR_STATE_ROOT": str(tmp_path / "state")})
    ran: list[bool] = []
    monkeypatch.setattr(act, "_run_locked", lambda *a, **k: ran.append(True))

    # Queued repair for OLD folder must short-circuit because selected['environment'] is 'new-healthy-env'
    act.repair(env_root / "old-broken-env", "stale_problem")
    assert ran == []


def test_core11_h05_python_environment_full_check_rejects_record_traversal(tmp_path: Path):
    from agent_rocko import python_environment as pe

    env_dir = tmp_path / "env"
    lib = env_dir / "lib"
    dist = lib / "evil-1.0.dist-info"
    dist.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    digest = hashlib.sha256(b"secret").digest()
    import base64

    b64 = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    (dist / "RECORD").write_text(
        f"../../outside.txt,sha256={b64},6\n"
        f"{outside.as_posix()},sha256={b64},6\n"
        f"evil-1.0.dist-info/RECORD,,\n",
        encoding="utf-8",
    )
    expected = pe._record_digest(lib)
    res = pe.full_check(env_dir, expected=expected)
    assert "../../outside.txt" in res["problems"]
    assert outside.as_posix() in res["problems"]


def test_core11_h03_connection_bounds_and_parse_caching(monkeypatch):
    from agent_rocko import job_tool_server as jts

    class _FakeSock:
        def __init__(self, chunks):
            self._chunks = list(chunks)

        def has_data(self):
            return bool(self._chunks)

        def recv(self, n):
            return self._chunks.pop(0) if self._chunks else b""

        def close(self):
            pass

    monkeypatch.setattr(
        jts.select,
        "select",
        lambda r, w, x, t: ([s for s in r if s.has_data()], [], []),
    )

    # 1. Parse caching in poll(): json.loads called once per queued line across multiple polls
    lines_payload = b"".join(
        json.dumps({"jsonrpc": "2.0", "id": i, "method": "ping"}).encode() + b"\n"
        for i in range(10)
    )
    conn = jts._Connection(_FakeSock([lines_payload]))
    parse_calls = 0
    real_loads = jts.json.loads

    def _counting_loads(s):
        nonlocal parse_calls
        parse_calls += 1
        return real_loads(s)

    monkeypatch.setattr(jts.json, "loads", _counting_loads)
    assert conn.poll(999) is None
    assert parse_calls == 10
    assert conn.poll(999) is None
    assert parse_calls == 10  # Cached — zero re-parses!

    # 2. Bounding MAX_QUEUED_LINES closes connection on flood
    flood = b"".join(b'{"a":1}\n' for _ in range(jts._Connection.MAX_QUEUED_LINES + 5))
    conn2 = jts._Connection(_FakeSock([flood]))
    conn2._read(0)
    assert conn2.closed is True
    assert len(conn2.lines) <= jts._Connection.MAX_QUEUED_LINES


def test_core11_h04_internal_listener_authority_rejects_expired_idempotent():
    from agent_rocko.internal_listener_authority import (
        InternalListenerAuthorityState,
        ListenerLease,
        ReadyEvidence,
        commit_listener,
        release_listener,
        reserve_listener,
    )

    lease = ListenerLease(
        schema_version=1,
        service_id="agent_rocko",
        build_id="build-1",
        instance_id="inst-1",
        capability_id="cap",
        generation=1,
        expiry=100,
        endpoint={"host": "127.0.0.1", "port": 18443},
    )
    out, state = reserve_listener(InternalListenerAuthorityState(), "L1", "holder-a", lease, now=10)
    assert out.accepted

    # Commit while active
    ev = ReadyEvidence("L1", 1, 20)
    out_c, state = commit_listener(state, "L1", "holder-a", ev, now=20)
    assert out_c.accepted

    # After expiry (now=150), neither reserve_listener nor commit_listener may return accepted=True
    expired_res, _ = reserve_listener(state, "L1", "holder-a", lease, now=150)
    assert expired_res.accepted is False
    expired_com, _ = commit_listener(state, "L1", "holder-a", ev, now=150)
    assert expired_com.accepted is False
    assert expired_com.reason == "lease_not_active"

    # Released lease also rejected on reserve retry
    _, released_state = release_listener(state, "L1", "holder-a", now=30)
    rel_res, _ = reserve_listener(released_state, "L1", "holder-a", lease, now=40)
    assert rel_res.accepted is False


def test_core11_h07_h09_lm_studio_autofit_and_harness_settings_https():
    from agent_rocko.harness_settings import normalize_settings
    from agent_rocko.lm_studio import LMStudioManagement
    from agent_rocko.lm_studio_load_options import context_matches, request_context_tokens

    # context_matches supports autoFit without explicit contextLength
    assert (
        context_matches(
            {"autoFit": True},
            {"context_length": 4096, "load_config": {"contextLength": 4096}},
        )
        is True
    )
    assert (
        context_matches(
            {"autoFit": True},
            {"context_length": 128, "load_config": {"contextLength": 128}},
        )
        is False
    )

    # Typo fixed in request_context_tokens
    with pytest.raises(ValueError, match="less than 512 tokens"):
        request_context_tokens(
            {"context_length": 512, "load_config": {"maxParallelPredictions": 2}}
        )

    # LMStudioManagement.load allows autoFit=True with extended_sdk
    class _FakeSdk:
        def call(self, method, endpoint, payload, **kw):
            return {"identifier": payload["instance_id"], "config": payload["config"]}

    mgmt = LMStudioManagement("http://127.0.0.1:1234", extended_sdk=_FakeSdk())
    res = mgmt.load("my-model", "inst-1", config={"autoFit": True})
    assert res["identifier"] == "inst-1"

    # harness_settings rejects https:// for lm_studio.endpoint
    from agent_rocko.harness_settings import defaults as harness_defaults

    base_settings = harness_defaults()
    with pytest.raises(ValueError):
        normalize_settings({**base_settings, "lm_studio": {"endpoint": "https://127.0.0.1:1234", "windows_python": ""}})
    ok = normalize_settings({**base_settings, "lm_studio": {"endpoint": "http://127.0.0.1:1234", "windows_python": ""}})
    assert ok["lm_studio"]["endpoint"] == "http://127.0.0.1:1234"


def test_core11_h08_h10_env_roots_and_hyperqwen_patch_directives(monkeypatch, tmp_path: Path):
    from agent_rocko import hyperqwen_release_preparation as hq
    from agent_rocko import installed_runtime, optional_native_build_tools as onbt

    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path / "custom-state"))
    assert installed_runtime._application_updates_root() == (
        tmp_path / "custom-state" / "application-updates"
    )

    cache_root = tmp_path / "custom-cache"
    blob_dir = cache_root / "component-pack-artifacts" / "sha256"
    blob_dir.mkdir(parents=True)
    data = b"wheel-bytes"
    digest = hashlib.sha256(data).hexdigest()
    blob_path = blob_dir / digest
    blob_path.write_bytes(data)
    monkeypatch.setenv("AR_CACHE_ROOT", str(cache_root))
    assert onbt._cached_pack_blob(digest, len(data)) == blob_path

    # HyperQwen patch_inputs rejects git extended directives
    for bad_patch in (
        "--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+b\nrename from a/ok.py\nrename to b/evil.sh\n",
        "--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+b\nnew file mode 120000\n",
        "Index: ../evil.sh\n--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+b\n",
        "--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+b\nGIT binary patch\n",
    ):
        source = tmp_path / f"hq-{hashlib.sha256(bad_patch.encode()).hexdigest()[:8]}"
        (source / "patches").mkdir(parents=True)
        (source / "kvarn").mkdir(parents=True)
        (source / "patches" / "series").write_text("p1.patch\n", encoding="utf-8")
        (source / "patches" / "p1.patch").write_text(bad_patch, encoding="utf-8")
        for kname in hq.KVARN:
            (source / "kvarn" / kname).write_text(
                "--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+b\n", encoding="utf-8"
            )
        with pytest.raises(ValueError):
            hq.patch_inputs(source)


def test_cross01_red06_and_cross02_high04_nofollow_and_sqlite_closing(tmp_path: Path):
    from agent_rocko.product_artifacts import ProductArtifactStore
    from agent_rocko.product_operation_contracts import _operation_graph_directory_state

    # Verify ensure_file uses O_NOFOLLOW in source and imports regular files cleanly
    pa_src = Path("src/agent_rocko/product_artifacts.py").read_text(encoding="utf-8")
    assert "O_NOFOLLOW" in pa_src

    store = ProductArtifactStore(tmp_path / "cas")
    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"hello-cas")
    manifest, created = store.ensure_file(sample, media_type="application/octet-stream", producer="test")
    assert created is True
    assert manifest.size_bytes == 9

    # Verify _operation_graph_directory_state wraps sqlite3.connect in closing()
    db_path = tmp_path / "events.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE harness_events (event_type TEXT)")
    conn.commit()
    conn.close()
    fake_store = SimpleNamespace(
        database_path=db_path,
        context_history_revision=lambda: ("tok", 1, 2, 3),
    )
    state = _operation_graph_directory_state(fake_store)
    assert state is not None
    assert state["core_sig"] == ["tok", 0, 0]
    # File can be unlinked immediately on Windows -> proves connection was closed!
    db_path.unlink()


# ---------------------------------------------------------------------------
# 6. Core-03 H-01..H-04, H-07, H-08
# ---------------------------------------------------------------------------


def test_core03_h01_context_history_window_uses_per_stream_revision():
    from agent_rocko.context_checkpoint import ContextCheckpointIntegrityError
    from agent_rocko.context_history_window import ContextHistoryWindows

    revs = iter([10, 11])  # stream_history_revision changes while core stays constant!
    event = SimpleNamespace(
        sequence=1,
        event_id="e1",
        event_hash="h1",
        event_type="context.system",
        payload={},
    )
    fake_events = SimpleNamespace(
        context_history_revision=lambda: 1,  # core stays constant!
        stream_history_revision=lambda stream_id: next(revs),
        read_stream_page=lambda sid, limit=1: SimpleNamespace(
            events=(event,), stream_sequence=1, stream_head_hash="h1"
        ),
    )
    fake_checkpoints = SimpleNamespace(event_store=fake_events)
    win = ContextHistoryWindows(fake_checkpoints)
    with pytest.raises(ContextCheckpointIntegrityError):
        win.read_policy_snapshot("branch-stream-1")


def test_core03_h02_h03_web_and_model_hub_ip_filters_and_gaierror(monkeypatch):
    from agent_rocko import mediated_web_requests as mwr
    from agent_rocko import model_hub, model_hub_download_worker as mhdw

    # Multicast and NAT64 loopback rejected in both modules
    for bad_ip in ("224.0.0.1", "64:ff9b::127.0.0.1", "64:ff9b:1::10.0.0.1", "169.254.169.254"):
        with pytest.raises(mwr.MediatedWebRequestError):
            mwr._public_address(bad_ip)
        monkeypatch.setattr(
            mhdw.socket,
            "getaddrinfo",
            lambda h, p, type=None, _ip=bad_ip: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (_ip, p))],
        )
        with pytest.raises(mhdw.DownloadRejected):
            mhdw._public_https_url("https://huggingface.co/model/file")

    # PinnedHttpsWebTransport preserves resolver order (does not sort IPv6 ahead of IPv4)
    transport = mwr.PinnedHttpsWebTransport(
        resolver=lambda host, port: ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"]
    )
    assert transport._resolve_addresses("example.com") == (
        "93.184.216.34",
        "2606:2800:220:1:248:1893:25c8:1946",
    )

    # socket.gaierror is caught as MediatedWebRequestError
    failing = mwr.PinnedHttpsWebTransport(
        resolver=lambda host, port: (_ for _ in ()).throw(socket.gaierror("DNS fail"))
    )
    target = mwr.ReviewedWebTarget(
        target_id="t1",
        version="1",
        description="test",
        endpoint_url="https://example.com/",
        query_parameter=None,
        allowed_redirect_hosts=("example.com",),
        allowed_content_types=("text/plain",),
        max_response_bytes=1024,
        max_redirects=1,
        timeout_seconds=5,
    )
    with pytest.raises(mwr.MediatedWebRequestError):
        failing.fetch(target, "https://example.com/")

    # model_hub._public_hf_opener wires ProxyHandler({}) + _PublicHttpsHandler
    captured_handlers: list[tuple] = []
    monkeypatch.setattr(
        model_hub.urllib.request,
        "build_opener",
        lambda *handlers: captured_handlers.append(handlers) or object(),
    )
    model_hub._public_hf_opener(None)
    assert any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in captured_handlers[0])
    assert any(isinstance(h, mhdw._PublicHttpsHandler) for h in captured_handlers[0])


def test_core03_h04_capsule_memory_backup_transfer_and_fts_learnings(tmp_path: Path):
    from agent_rocko.capsule_memory import CapsuleMemoryStore

    legacy_path = tmp_path / "memory.sqlite3"
    # Create episode in legacy single DB first
    legacy_store = CapsuleMemoryStore(legacy_path)
    legacy_store.save(
        capsule_id="cap-mig",
        memory_id="ep-1",
        expected_revision=0,
        kind="episode",
        title="Run 1",
        content="body text only",
        tags=("auto-lesson",),
        source="auto",
        outcome="succeeded",
        archived=False,
        command_id="cmd-ep-1",
        actor="agent",
        check=lambda: None,
        episode={"score": 0.9, "learnings": "unique_learning_keyword_xyz", "session_id": "s1"},
    )

    # Open with per-capsule sharding enabled -> triggers legacy migration on access
    shard_dir = tmp_path / "shards"
    sharded = CapsuleMemoryStore(legacy_path, per_capsule_dir=shard_dir)
    # Trigger migration by writing a second note
    sharded.save(
        capsule_id="cap-mig",
        memory_id="note-2",
        expected_revision=0,
        kind="note",
        title="Note 2",
        content="other",
        tags=(),
        source="user",
        outcome="unknown",
        archived=False,
        command_id="cmd-n2",
        actor="user",
        check=lambda: None,
    )
    # Episode learnings must be searchable in FTS5 after legacy migration!
    found = sharded.search(
        capsule_id="cap-mig",
        query="unique_learning_keyword_xyz",
        check=lambda: None,
    )
    assert any(item["memory_id"] == "ep-1" for item in found["hits"])

    # transfer_capsule_db uses SQLite backup API and yields a valid DB
    dest_dir = tmp_path / "transferred"
    res = sharded.transfer_capsule_db("cap-mig", dest_dir, move=False)
    assert res["transferred"] is True
    dest_db = Path(res["path"])
    assert dest_db.is_file()
    con = sqlite3.connect(str(dest_db))
    try:
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert con.execute("SELECT COUNT(*) FROM records WHERE capsule_id='cap-mig'").fetchone()[0] == 2
    finally:
        con.close()


def test_core03_h07_auto_lesson_checks_per_capsule_quota_headroom(tmp_path: Path):
    from agent_rocko.auto_lesson_learning import (
        MAX_AUTO_LESSONS_PER_CAPSULE,
        save_bounded_auto_lesson,
    )
    from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryCapacityError

    # Allow exactly 31 revisions per capsule (30 initial + 1 room, NOT enough for 1 save + 1 archive = 2)
    store = CapsuleMemoryStore(
        tmp_path / "mem.sqlite3",
        max_capsule_revisions=MAX_AUTO_LESSONS_PER_CAPSULE + 1,
        unlimited_capsule_ids=(),
    )
    now = 1_700_000_000_000
    for i in range(MAX_AUTO_LESSONS_PER_CAPSULE):
        save_bounded_auto_lesson(
            store,
            capsule_id="agent-cap",
            memory_id=f"lesson-{i}",
            title=f"Lesson {i}",
            content="content",
            learnings="learning",
            tags=("t",),
            session_id=f"sess-{i}",
            now_ms=now + i,
            actor="agent",
            check=lambda: None,
        )

    # Attempting to save a 31st active lesson must fail BEFORE writing so cap stays at 30
    with pytest.raises(MemoryCapacityError):
        save_bounded_auto_lesson(
            store,
            capsule_id="agent-cap",
            memory_id="lesson-overflow",
            title="Overflow",
            content="content",
            learnings="learning",
            tags=("t",),
            session_id="sess-overflow",
            now_ms=now + 100,
            actor="agent",
            check=lambda: None,
        )
    active = store.search(
        capsule_id="agent-cap", archived=False, limit=50, check=lambda: None
    )
    assert len(active["hits"]) == MAX_AUTO_LESSONS_PER_CAPSULE


def test_core03_h08_chat_native_turn_passes_page_bindings_to_turn_prompt(monkeypatch, tmp_path: Path):
    from agent_rocko import chat_native_turn as cnt

    prompt_calls: list[dict] = []
    run_prompts: list[str] = []

    def _fake_turn_prompt(request, turn, *, capsule_id="", page_bindings=None):
        prompt_calls.append({"page_bindings": page_bindings})
        return f"prompt-with-{page_bindings}"

    monkeypatch.setattr(cnt, "turn_prompt", _fake_turn_prompt)
    monkeypatch.setattr(
        cnt,
        "first_page",
        lambda runner, request, cancellation, native_prompt="": (
            [{"name": "ar_impl"}],
            {"application.implementation.read": "ar_impl"},
            "visible",
            10,
        ),
    )
    monkeypatch.setattr(cnt, "turn_area", lambda fabric, cid: tmp_path / "area")
    monkeypatch.setattr(cnt, "_saved_fallback", lambda *a: False)
    monkeypatch.setattr(cnt, "_look_at_earlier_turns", lambda *a: None)
    monkeypatch.setattr(cnt, "_close_orphaned_records", lambda *a: None)
    monkeypatch.setattr(cnt, "_drop_if_settled", lambda *a: None)
    monkeypatch.setattr(
        cnt,
        "_run",
        lambda *a, **kw: run_prompts.append(kw["prompt"]) or {"ok": True},
    )

    fabric = SimpleNamespace()
    capsule = SimpleNamespace(capsule_id="rocko")
    request = SimpleNamespace(request_id="req-1")
    turn = SimpleNamespace(cli=SimpleNamespace(adapter=SimpleNamespace(own_tools_only=True)), mode="both")
    composition = SimpleNamespace(runner=SimpleNamespace())

    res = cnt._run_in_view(fabric, capsule, "req-1", request, composition, turn, None, None)
    assert res == {"ok": True}
    assert len(prompt_calls) == 2
    assert prompt_calls[1]["page_bindings"] == {"application.implementation.read": "ar_impl"}
    assert run_prompts == ["prompt-with-{'application.implementation.read': 'ar_impl'}"]
