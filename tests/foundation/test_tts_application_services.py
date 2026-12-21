import hashlib
import io
import json
import os
import threading
import time
import wave
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

import agent_rocko.tts_application_services as tts_application_services_module
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
from agent_rocko.creative_resource_monitor import CreativeResourceLifecycleMonitor
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
)
from agent_rocko.product_operation_identity import (
    ProductOperationIdentityConflict,
    ProductOperationIdentityRegistry,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.tts_application_services import (
    TTS_APPLICATION_OPERATION_PROFILE,
    TTS_VIBEVOICE_REFERENCE_RETENTION_NS,
    TtsApplicationOperationAuthority,
)
from agent_rocko.tts_private_api import (
    TtsPrivateApiClient,
    TtsPrivateApiError,
    TtsPrivateReferenceArtifact,
    tts_vibevoice_audio_filename,
)
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceRegistry,
    declare_application_service_catalog,
    load_application_service_catalog,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.tts_application_services import build_tts_application_service_bindings


def _wav_bytes(sample_count: int = 160) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16_000)
        stream.writeframes(b"\x00\x00" * sample_count)
    return output.getvalue()


def _zip_bytes() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", "{}")
    return output.getvalue()


@pytest.mark.parametrize("media_type", ["audio/mp4", "audio/mpeg", "audio/ogg"])
def test_vibevoice_reference_filename_rejects_unqualified_decode_formats(
    media_type: str,
) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        tts_vibevoice_audio_filename(media_type, f"sha256:{'a' * 64}")


class _TtsHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        return None

    def _read(self) -> bytes:
        size = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(size)

    def _json(self, status: int, value: dict) -> None:
        body = json.dumps(value, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        if self.headers.get("X-TTS-API-Token") == "private-secret":
            return True
        self._json(403, {"detail": "forbidden"})
        return False

    def do_GET(self):
        if not self._authorized():
            return
        if self.path == "/api/schema/tts":
            return self._json(
                200,
                {
                    "models": {
                        "speecht5": {
                            "name": "SpeechT5",
                            "save_path": "/private/output",
                        }
                    }
                },
            )
        if self.path.startswith("/api/jobs?"):
            return self._json(
                200,
                {
                    "jobs": [{"job_id": "job-1", "path": "/private/jobs/job-1"}],
                    "total": 1,
                },
            )
        if self.path in {
            "/api/jobs/job-1",
            "/api/jobs/job-1/resource-lifecycle",
        }:
            if self.server.job_missing:
                return self._json(404, {"detail": "not found"})
            return self._json(
                200,
                {
                    "job_id": "job-1",
                    "status": "completed",
                    "chunks_completed": 1,
                    "total_chunks": 1,
                    "path": "/private/jobs/job-1",
                    "parameters": self.server.job_private_parameters,
                    "failure_reason": self.server.job_failure_reason,
                    "resource_worker_bindings": self.server.resource_worker_bindings,
                },
            )
        if self.path == "/api/jobs/job-1/verification":
            return self._json(200, {"job_id": "job-1", "status": "completed", "chunks": []})
        if self.path == "/api/jobs/job-1/output":
            body = _wav_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/jobs/job-1/output/info":
            return self._json(
                200,
                {"job_id": "job-1", "path": "/private/jobs/job-1/final.wav"},
            )
        if self.path == "/api/jobs/job-1/chunks/0/audio":
            body = _wav_bytes(80)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in {"/api/jobs/job-1/zip", "/api/projects/project-1/zip"}:
            body = _zip_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/jobs/job-1/srt":
            body = b"1\n00:00:00,000 --> 00:00:00,200\nhello\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/x-subrip")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/jobs/job-1/srt/timing":
            body = b'{"words":[{"word":"hello","start":0.0,"end":0.2}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/capabilities":
            return self._json(200, {"capabilities": ["text_to_speech"]})
        if self.path == "/api/models/status":
            return self._json(200, {"models": {"speecht5": {"loaded": True}}})
        if self.path == "/api/devices":
            return self._json(200, {"devices": []})
        if self.path == "/api/diagnostics":
            self.server.diagnostics_count = getattr(self.server, "diagnostics_count", 0) + 1
            return self._json(200, {"status": "ok", "gateway": "ready"})
        if self.path == "/api/workers":
            return self._json(200, {"workers": []})
        if self.path == "/api/voices":
            return self._json(200, {"voices": []})
        if self.path == "/api/projects":
            return self._json(
                200,
                {"projects": [{"name": "project-1", "path": "/private/project-1"}]},
            )
        if self.path == "/api/projects/project-1":
            return self._json(
                200,
                {"name": "project-1", "path": "/private/project-1", "jobs": []},
            )
        if self.path == "/api/voices/voice.wav/info":
            return self._json(
                200,
                {"filename": "voice.wav", "path": "/private/voices/voice.wav"},
            )
        if self.path == "/api/voices/voice.wav/audio":
            body = _wav_bytes(80)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            return
        return self._json(404, {"detail": "not found"})

    def do_POST(self):
        if not self._authorized():
            return
        body = self._read()
        if self.path == "/api/jobs/job-1/output/acknowledge":
            self.server.output_ack = json.loads(body)
            if self.server.on_output_ack is not None:
                self.server.on_output_ack(self.server.output_ack)
            return self._json(self.server.output_ack_status, {"acknowledged": True, "retention_hours": 72})
        if self.path == "/api/tts/speecht5/dryrun":
            self.server.dry_run_count += 1
            request = json.loads(body)
            return self._json(
                200, {"model": "speecht5", "text_chars": len(request["text"])}
            )
        if self.path == "/api/tts/speecht5/submit":
            self.server.submit_count += 1
            request = json.loads(body)
            self.server.last_synthesis = request
            return self._json(
                202,
                {
                    "status": "submitted",
                    "job_id": "job-1",
                    "model": "speecht5",
                    "poll_url": "/api/jobs/job-1",
                },
            )
        if self.path == "/api/tts/vibevoice/artifacts/submit":
            self.server.vibe_submit_count += 1
            self.server.vibe_upload = body
            if self.server.vibe_raw_response is not None:
                raw = self.server.vibe_raw_response
                self.send_response(self.server.vibe_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)
                return
            return self._json(
                self.server.vibe_status,
                (
                    self.server.vibe_response_override
                    or {
                        "status": "submitted",
                        "job_id": "job-1",
                        "model": "vibevoice",
                        "_reference_job_dir": "/private/jobs/job-1",
                        "_reference_job_id": "job-1",
                        "storage_name": "private-reference.wav",
                    }
                    if self.server.vibe_status < 400
                    else {"detail": "VibeVoice submission rejected"}
                ),
            )
        if self.path == "/api/tts/vibevoice/cancel":
            self.server.vibe_cancel_count += 1
            return self._json(
                200,
                {"status": "cancel_requested", "job_id": json.loads(body)["job_id"]},
            )
        if self.path == "/api/voices/upload":
            self.server.voice_upload = body
            return self._json(
                200, {"name": "artifact.wav", "path": "/private/voices/artifact.wav"}
            )
        if self.path.startswith("/api/voices/voice.wav/transcribe?"):
            self.server.voice_transcribe_count += 1
            self.server.last_voice_transcribe_path = self.path
            status = self.server.voice_transcribe_status
            if status >= 400:
                return self._json(
                    status,
                    {
                        "detail": (
                            "voice transcription failed at "
                            "/private/voices/voice.wav"
                        )
                    },
                )
            return self._json(
                status,
                {
                    "filename": "voice.wav",
                    "text": "hello from the saved voice",
                    "language": "pt",
                    "words": [
                        {"word": "hello", "start": 0.0, "end": 0.2}
                    ],
                    "path": "/private/voices/voice.wav",
                    "diagnostic": {
                        "source_path": "/private/voices/voice.wav"
                    },
                },
            )
        if self.path == "/api/transcribe/upload":
            self.server.transcription_upload = body
            return self._json(
                200,
                {
                    "text": "hello",
                    "language": "en",
                    "words": [{"word": "hello", "start": 0.0, "end": 0.2}],
                    "path": "/private/transcription-input.wav",
                },
            )
        if self.path == "/api/jobs/job-1/chunks/0/rerun":
            self.server.rerun_count += 1
            return self._json(200, {"status": "recovering", "job_id": "job-1"})
        if self.path == "/api/jobs/job-1/srt":
            self.server.srt_count += 1
            return self._json(
                200,
                {
                    "status": "ok",
                    "job_id": "job-1",
                    "srt": "1\\n00:00:00,000 --> 00:00:00,200\\nhello",
                    "srt_path": "/private/job-1.srt",
                },
            )
        if self.path == "/api/jobs/job-1/recover":
            self.server.recover_count += 1
            return self._json(200, {"status": "recovering", "job_id": "job-1"})
        if self.path == "/api/jobs/delete":
            self.server.job_delete_count += 1
            self.server.last_job_delete = json.loads(body)
            return self._json(200, {"deleted": 1, "total": 1})
        if self.path == "/api/voices/voice.wav/rename":
            self.server.rename_count += 1
            self.server.last_rename = json.loads(body)
            return self._json(200, {"old": "voice.wav", "new": "renamed.wav"})
        return self._json(404, {"detail": "not found"})

    def do_PUT(self):
        if not self._authorized():
            return
        body = self._read()
        if self.path == "/api/jobs/job-1/chunks/0":
            self.server.edit_count += 1
            self.server.last_edit = json.loads(body)
            return self._json(200, {"status": "updated", "job_id": "job-1"})
        return self._json(404, {"detail": "not found"})

    def do_DELETE(self):
        if not self._authorized():
            return
        if self.path == "/api/projects/project-1":
            self.server.project_delete_count += 1
            return self._json(200, {"name": "project-1", "deleted": True})
        if self.path == "/api/voices/voice.wav":
            self.server.voice_delete_count += 1
            return self._json(200, {"deleted": "voice.wav"})
        return self._json(404, {"detail": "not found"})


@pytest.fixture
def tts_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TtsHandler)
    server.dry_run_count = 0
    server.submit_count = 0
    server.vibe_submit_count = 0
    server.vibe_cancel_count = 0
    server.vibe_status = 202
    server.vibe_upload = None
    server.vibe_raw_response = None
    server.vibe_response_override = None
    server.job_missing = False
    server.output_ack = None
    server.on_output_ack = None
    server.output_ack_status = 200
    server.job_private_parameters = {}
    server.job_failure_reason = None
    server.last_synthesis = None
    server.voice_upload = None
    server.voice_transcribe_count = 0
    server.voice_transcribe_status = 200
    server.last_voice_transcribe_path = None
    server.transcription_upload = None
    server.edit_count = 0
    server.last_edit = None
    server.rerun_count = 0
    server.srt_count = 0
    server.recover_count = 0
    server.job_delete_count = 0
    server.last_job_delete = None
    server.rename_count = 0
    server.last_rename = None
    server.project_delete_count = 0
    server.voice_delete_count = 0
    server.resource_worker_bindings = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class _Runtime:
    def __init__(self, port: int):
        self.endpoint = f"http://127.0.0.1:{port}"

    @staticmethod
    def status():
        return SimpleNamespace(running=True, ready=True)

    @staticmethod
    def proxy_headers():
        return {"X-TTS-API-Token": "private-secret"}


def _registry(tmp_path: Path, runtime: _Runtime | None, *, runtime_starter=None):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "tts-operations.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_tts_application_service_bindings(
        runtime, artifacts, operations, runtime_starter=runtime_starter
    ):
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
        )
    registry.freeze()
    return registry, artifacts, operations


def _resource_registry(tmp_path: Path, runtime: _Runtime):
    vector = ResourceVector(200, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "global-resource.sqlite3",
        ResourceBudget(
            ResourceVector(4_000, 0, 0, 0, 0, {}),
            ResourceVector(100, 0, 0, 0, 0, {}),
            ResourceVector(100, 0, 0, 0, 0, {}),
        ),
    )
    resource_authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resource.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "tts-operations.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_tts_application_service_bindings(
        runtime,
        artifacts,
        operations,
        resource_authority=resource_authority,
        resource_vector=vector,
    ):
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
        )
    registry.freeze()
    return registry, artifacts, operations, resource_authority, broker


def _context() -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "tts-request",
        ApplicationPrincipal.internal("tts-owner", ("tts:invoke", "tts:manage")),
    )


def _reserve_tts_operation(
    authority: TtsApplicationOperationAuthority,
    operation_id: str,
):
    return authority.reserve(
        operation_id=operation_id,
        owner_id="projection-owner",
        idempotency_key=f"idempotency-{operation_id}",
        capability_id="tts.synthesize",
        action="submit",
        request={
            "action": "submit",
            "operation_id": operation_id,
            "idempotency_key": f"idempotency-{operation_id}",
            "model": "speecht5",
            "request": {"text": "projection-only test"},
        },
        model="speecht5",
    )


def test_private_client_refuses_public_or_credentialed_endpoints():
    with pytest.raises(ValueError, match="private loopback"):
        TtsPrivateApiClient("http://example.com:18190", {"X-Test": "x"})
    with pytest.raises(ValueError, match="private loopback"):
        TtsPrivateApiClient("http://user:pass@127.0.0.1:18190", {"X-Test": "x"})
    with pytest.raises(ValueError, match="private loopback"):
        TtsPrivateApiClient("http://127.0.0.1:10190", {"X-Test": "x"})


def test_private_client_refuses_the_port_this_server_listens_on(monkeypatch):
    # A copy of AR on another port: its own ingress is the one that is refused.
    monkeypatch.setenv("AR_PORT", "10191")
    with pytest.raises(ValueError, match="private loopback"):
        TtsPrivateApiClient("http://127.0.0.1:10191", {"X-Test": "x"})
    assert TtsPrivateApiClient("http://127.0.0.1:18190", {"X-Test": "x"}).port == 18190
    # A damaged value falls back to the default port, as the other readers of AR_PORT do.
    monkeypatch.setenv("AR_PORT", "not-a-port")
    with pytest.raises(ValueError, match="private loopback"):
        TtsPrivateApiClient("http://127.0.0.1:10190", {"X-Test": "x"})


def test_ready_runtime_dry_run_stays_inside_static_product_authority(
    tmp_path: Path, tts_server
):
    registry, _artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )

    result = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "dry_run",
            "model": "speecht5",
            "request": {"text": "One sentence. Another sentence."},
        },
    )

    assert result.ok is True
    assert result.result["upstream"]["planning_authority"] == (
        "agent_rocko.tts_static_planning"
    )
    assert tts_server.dry_run_count == 0


def test_model_load_review_uses_local_capacity_without_starting_gateway_or_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        tts_application_services_module, "review_tts_capacity",
        lambda model, device: {
            "status": "blocked", "device": device, "free_mb": 4096,
            "required_mb": 6144, "estimate_mb": 4608,
            "reason": "The selected GPU has too little free VRAM.",
        },
    )
    registry, _artifacts, _operations = _registry(
        tmp_path, None
    )
    reviewed = registry.invoke(
        "tts.manage", _context(),
        {"action": "load", "model": "speecht5", "device": "cuda:0", "dry_run": True},
    )
    assert reviewed.ok is True
    assert reviewed.result["starts_process"] is False
    assert reviewed.result["capacity_preflight"] == {
        "status": "blocked", "device": "cuda:0", "free_mb": 4096,
        "required_mb": 6144, "estimate_mb": 4608,
        "reason": "The selected GPU has too little free VRAM.",
    }


def test_named_project_dry_run_is_path_free_and_gateway_independent(
    tmp_path: Path, tts_server
):
    registry, _artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )

    result = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "dry_run",
            "model": "speecht5",
            "request": {
                "text": "Project narration.",
                "project_name": "documentary-01",
                "output_stem": "opening_take",
            },
        },
    )

    assert result.ok is True
    assert result.result["upstream"]["project_assignment"] == {
        "project_name": "documentary-01",
        "output_stem": "opening_take",
        "storage_role": "private_compatibility_grouping",
    }
    serialized = json.dumps(result.as_dict()["result"], sort_keys=True)
    assert "save_path" not in serialized
    assert "project_dir" not in serialized
    assert tts_server.dry_run_count == 0
    assert tts_server.submit_count == 0


def test_invalid_static_request_is_rejected_before_dry_run_or_live_effect(
    tmp_path: Path, tts_server
):
    registry, _artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    invalid_requests = {
        "path-like-voice": {
            "text": "hello",
            "voice": "/private/voices/not-a-public-identifier.wav",
        },
        "invalid-range": {"text": "hello", "top_p": 2.0},
        "unknown-field": {"text": "hello", "mystery": True},
        "unsafe-project": {"text": "hello", "project_name": r"C:\private"},
        "orphan-output-stem": {"text": "hello", "output_stem": "take-1"},
        "vibe-project-reference": {
            "text": "Speaker 1: hello",
            "project_name": "project",
            "reference_artifact_ids": [f"sha256:{'1' * 64}"],
        },
    }

    for case, request in invalid_requests.items():
        dry_run = registry.invoke(
            "tts.synthesize",
            _context(),
            {"action": "dry_run", "model": "speecht5", "request": request},
        )
        submit = registry.invoke(
            "tts.synthesize",
            _context(),
            {
                "action": "submit",
                "model": "speecht5",
                "operation_id": f"{case}-submit",
                "idempotency_key": f"{case}-submit-key",
                "request": request,
            },
        )

        assert dry_run.error_code == "tts.invalid_request"
        assert submit.error_code == "tts.invalid_request"
        with pytest.raises(KeyError, match="missing"):
            operations.load(f"tts:{case}-submit")

    assert tts_server.dry_run_count == 0
    assert tts_server.submit_count == 0


def test_submission_is_exactly_once(
    tmp_path: Path, tts_server
):
    registry, _artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )

    request = {
        "action": "submit",
        "model": "speecht5",
        "operation_id": "tts-synthesis-1",
        "idempotency_key": "same-synthesis",
        "request": {"text": "hello world", "voice": " awb "},
    }
    first = registry.invoke("tts.synthesize", _context(), request)
    replay = registry.invoke("tts.synthesize", _context(), request)

    assert first.ok is True
    assert replay.result == first.result
    assert tts_server.submit_count == 1
    assert tts_server.last_synthesis == {"text": "hello world", "voice": "awb"}
    stored = operations.load("tts:tts-synthesis-1")
    assert stored.document["state"] == "completed"
    assert stored.document["donor_job_id"] == "job-1"
    assert "request" not in stored.document
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts"
            / "product"
            / "tts-application-operation.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(dict(stored.document))


def test_named_project_submission_is_exactly_once_and_path_free(
    tmp_path: Path, tts_server
):
    registry, _artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    request = {
        "action": "submit",
        "model": "speecht5",
        "operation_id": "tts-project-synthesis-1",
        "idempotency_key": "same-project-synthesis",
        "request": {
            "text": "hello project",
            "project_name": "documentary-01",
            "output_stem": "opening_take",
        },
    }

    first = registry.invoke("tts.synthesize", _context(), request)
    replay = registry.invoke("tts.synthesize", _context(), request)

    assert first.ok is True
    assert replay.result == first.result
    assert tts_server.submit_count == 1
    assert tts_server.last_synthesis == request["request"]
    assert first.result["project_assignment"] == {
        "project_name": "documentary-01",
        "output_stem": "opening_take",
        "storage_role": "private_compatibility_grouping",
    }
    serialized = json.dumps(first.as_dict()["result"], sort_keys=True)
    assert "save_path" not in serialized
    assert "project_dir" not in serialized
    stored = operations.load("tts:tts-project-synthesis-1")
    assert stored.document["state"] == "completed"
    assert "request" not in stored.document
    assert "hello project" not in json.dumps(
        stored.as_dict()["document"], sort_keys=True
    )


def test_tts_submit_job_and_exact_reusable_worker_share_one_h2_activity_lease(
    tmp_path: Path, tts_server
):
    def vector(cpu: int) -> ResourceVector:
        return ResourceVector(cpu, 0, 0, 0, 0, {})

    broker = GlobalResourceBroker(
        tmp_path / "global-resource.sqlite3",
        ResourceBudget(vector(4_000), vector(100), vector(100)),
    )
    resource_authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resource.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    identity = observe_process_identity(
        os.getpid(), observed_at_ns=max(time.time_ns(), 1)
    )
    assert identity.exact_identity is not None
    pid, token = identity.exact_identity
    assigned_at = max(time.time_ns(), 1)
    tts_server.resource_worker_bindings = [
        {
            "worker_id": "speecht5-1",
            "pid": pid,
            "process_start_token": token,
            "first_assigned_at_ns": assigned_at,
            "last_assigned_at_ns": assigned_at,
            "released_at_ns": assigned_at + 1,
            "assignment_count": 1,
            "status": "released",
        }
    ]
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_tts_application_service_bindings(
        _Runtime(tts_server.server_port),
        ProductArtifactStore(tmp_path / "artifacts"),
        DurableJobDocumentStore(tmp_path / "tts-operations.sqlite3"),
        resource_authority=resource_authority,
        resource_vector=vector(200),
    ):
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
        )
    registry.freeze()
    submitted = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "speecht5",
            "operation_id": "tts-resource-operation",
            "idempotency_key": "tts-resource-request",
            "request": {"text": "resource governed speech"},
        },
    )
    record = resource_authority.get("tts-resource-operation")
    assert submitted.ok is True
    assert submitted.result["resource"]["status"] == "active"
    assert record.external_job_id == "job-1"
    assert len(broker.activity_bindings(active_only=True)) == 1
    assert broker.process_bindings(active_only=True) == ()

    completed = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "status", "operation_id": "tts-resource-operation"},
    )
    assert completed.ok is True
    assert completed.result["resource"]["status"] == "released"
    assert "resource_worker_bindings" not in completed.result["upstream"]
    assert resource_authority.worker_binding_count("tts-resource-operation") == 1
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.lease_view(record.receipt.lease_id).status == "released"
    # The reusable worker PID remains live and was never falsely broker-owned.
    assert observe_process_identity(
        pid, observed_at_ns=max(time.time_ns(), 1)
    ).exact_identity == (
        pid,
        token,
    )

    recovery = registry.invoke(
        "tts.manage",
        _context(),
        {
            "action": "job_recover",
            "job_id": "job-1",
            "operation_id": "tts-resource-recovery",
            "idempotency_key": "tts-resource-recovery-request",
        },
    )
    recovery_record = resource_authority.get("tts-resource-recovery")
    assert recovery.ok is True
    assert recovery.result["resource"]["status"] == "active"
    assert recovery_record.external_job_id == "job-1"

    monitor = CreativeResourceLifecycleMonitor(
        resource_authority,
        tts_runtime=_Runtime(tts_server.server_port),
    )
    reconciled = monitor.reconcile_once()["tts"]
    assert reconciled["released"] == 1
    assert resource_authority.get("tts-resource-recovery").status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_tts_resource_rejection_is_pre_effect_and_closes_local_ownership(
    tmp_path: Path, tts_server
):
    def vector(cpu: int) -> ResourceVector:
        return ResourceVector(cpu, 0, 0, 0, 0, {})

    broker = GlobalResourceBroker(
        tmp_path / "global-resource.sqlite3",
        ResourceBudget(vector(100), vector(10), vector(10)),
    )
    resource_authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resource.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    operations = DurableJobDocumentStore(tmp_path / "tts-operations.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_tts_application_service_bindings(
        _Runtime(tts_server.server_port),
        ProductArtifactStore(tmp_path / "artifacts"),
        operations,
        resource_authority=resource_authority,
        resource_vector=vector(200),
    ):
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
        )
    registry.freeze()

    rejected = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "speecht5",
            "operation_id": "tts-resource-rejected",
            "idempotency_key": "tts-resource-rejected-request",
            "request": {"text": "do not submit without ownership"},
        },
    )

    assert rejected.status == 409
    assert rejected.error_code == "tts.resource_backpressure"
    assert tts_server.submit_count == 0
    assert operations.load("tts:tts-resource-rejected").document["state"] == "rejected"
    assert resource_authority.get("tts-resource-rejected").status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_reference_voice_requires_consent_and_streams_artifact_without_base64(
    tmp_path: Path, tts_server
):
    registry, artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    source = artifacts.put_bytes(
        _wav_bytes(), media_type="audio/wav", producer="voice-fixture"
    )
    base = {
        "action": "voice_import",
        "artifact_id": source.artifact_id,
        "operation_id": "voice-import-1",
        "idempotency_key": "voice-import-idem",
    }

    denied = registry.invoke("tts.manage", _context(), base)
    accepted = registry.invoke(
        "tts.manage",
        _context(),
        {**base, "consent": {"confirmed": True, "basis": "self"}},
    )

    assert denied.status == 409
    assert denied.error_code == "tts.voice_consent_required"
    assert accepted.ok is True
    assert accepted.result["consent_receipt"]["basis"] == "self"
    assert b"RIFF" in tts_server.voice_upload
    assert source.artifact_id.encode() not in tts_server.voice_upload


def test_vibevoice_dry_run_is_path_free_and_does_not_touch_cas_or_gateway(
    tmp_path: Path, tts_server, monkeypatch
):
    registry, artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    monkeypatch.setattr(
        artifacts,
        "require",
        lambda _artifact_id: pytest.fail("dry-run must not inspect CAS content"),
    )

    result = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "dry_run",
            "model": "vibevoice",
            "request": {
                "text": "Speaker 1: hello",
                "reference_artifact_ids": [f"sha256:{'a' * 64}"],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )

    assert result.ok is True
    assert result.result["upstream"]["reference_artifact_count"] == 1
    assert "reference_artifact_ids" not in result.result["upstream"]
    assert tts_server.vibe_submit_count == 0


def test_vibevoice_ordered_references_are_exactly_once_private_and_releasable(
    tmp_path: Path, tts_server
):
    (
        registry,
        artifacts,
        operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    first = artifacts.put_bytes(
        _wav_bytes(40), media_type="audio/wav", producer="vibevoice-fixture"
    )
    second = artifacts.put_bytes(
        _wav_bytes(80), media_type="audio/wav", producer="vibevoice-fixture"
    )
    ordered = [second.artifact_id, first.artifact_id, second.artifact_id]
    request = {
        "action": "submit",
        "model": "vibevoice",
        "operation_id": "vibe-ordered-operation",
        "idempotency_key": "vibe-ordered-request",
        "request": {
            "text": "Speaker 1: one\nSpeaker 2: two\nSpeaker 3: three",
            "reference_artifact_ids": ordered,
        },
        "consent": {"confirmed": True, "basis": "self"},
    }

    first_result = registry.invoke("tts.synthesize", _context(), request)
    replay = registry.invoke("tts.synthesize", _context(), request)

    assert first_result.ok is True
    assert replay.result == first_result.result
    assert tts_server.vibe_submit_count == 1
    upload = tts_server.vibe_upload
    first_bytes = _wav_bytes(40)
    second_bytes = _wav_bytes(80)
    second_first = upload.index(second_bytes)
    first_position = upload.index(first_bytes, second_first + len(second_bytes))
    second_again = upload.index(second_bytes, first_position + len(first_bytes))
    assert second_first < first_position < second_again
    assert b"reference_artifact_ids" not in upload
    assert "/private/" not in str(first_result.result)
    stored = operations.load("tts:vibe-ordered-operation")
    stored_text = str(stored.document)
    assert "/private/" not in stored_text
    assert "_reference_job_dir" not in stored_text
    assert "_reference_job_id" not in stored_text
    assert "storage_name" not in stored_text
    events = []
    streamed = registry.stream(
        "tts.synthesize",
        _context(),
        {"operation_id": "vibe-ordered-operation", "max_events": 1},
        lambda event: events.append(event) or True,
    )
    assert streamed.ok is True
    assert len(events) == 1
    assert "/private/" not in str(events[0].data)
    assert "_reference_job_dir" not in str(events[0].data)
    assert "storage_name" not in str(events[0].data)

    pins = (*artifacts.references(first.artifact_id), *artifacts.references(second.artifact_id))
    assert len(pins) == 3
    assert all(pin.reference_id.startswith("tts-vibevoice-pin:") for pin in pins)
    assert all("vibe-ordered-operation" not in pin.reference_id for pin in pins)
    assert len({pin.reference_id for pin in pins}) == 3

    cancelled = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "cancel", "operation_id": "vibe-ordered-operation"},
    )
    assert cancelled.ok is True
    assert tts_server.vibe_cancel_count == 1
    assert len(artifacts.references(first.artifact_id)) == 1
    assert len(artifacts.references(second.artifact_id)) == 2

    tts_server.job_private_parameters = {
        "reference_artifacts": [
            {
                "storage_name": "private-reference.wav",
                "_reference_job_dir": "/private/jobs/job-1",
            }
        ],
        "safe_count": 3,
    }
    status = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "status", "operation_id": "vibe-ordered-operation"},
    )
    assert status.ok is True
    assert status.result["upstream"]["parameters"] == {"safe_count": 3}
    assert resource_authority.get("vibe-ordered-operation").status == "released"

    retained = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "reference_cleanup",
            "operation_id": "vibe-ordered-operation",
            "command_id": "vibe-cleanup-retained",
            "idempotency_key": "vibe-cleanup-retained-request",
            "confirmation": "release-vibevoice-references:vibe-ordered-operation",
        },
    )
    assert retained.error_code == "tts.reference_job_retained"
    assert len(artifacts.references(second.artifact_id)) == 2

    tts_server.job_missing = True
    cleanup_request = {
        "action": "reference_cleanup",
        "operation_id": "vibe-ordered-operation",
        "command_id": "vibe-cleanup-confirmed",
        "idempotency_key": "vibe-cleanup-confirmed-request",
        "confirmation": "release-vibevoice-references:vibe-ordered-operation",
    }
    cleanup = registry.invoke("tts.synthesize", _context(), cleanup_request)
    cleanup_replay = registry.invoke("tts.synthesize", _context(), cleanup_request)
    assert cleanup.ok is True
    assert cleanup_replay.result == cleanup.result
    assert cleanup.result["reference_pins_released"] == 3
    assert cleanup.result["private_job_absent"] is True
    assert artifacts.references(first.artifact_id) == ()
    assert artifacts.references(second.artifact_id) == ()
    assert broker.activity_bindings(active_only=True) == ()


def test_vibevoice_output_import_links_ordered_unique_lineage_then_releases_pins(
    tmp_path: Path, tts_server
):
    (
        registry,
        artifacts,
        _operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    first = artifacts.put_bytes(
        _wav_bytes(41), media_type="audio/wav", producer="vibevoice-fixture"
    )
    second = artifacts.put_bytes(
        _wav_bytes(81), media_type="audio/wav", producer="vibevoice-fixture"
    )
    submitted = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-output-lineage",
            "idempotency_key": "vibe-output-lineage-request",
            "request": {
                "text": "Speaker 1: one\nSpeaker 2: two\nSpeaker 3: three",
                "reference_artifact_ids": [
                    first.artifact_id,
                    second.artifact_id,
                    first.artifact_id,
                ],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )
    imported = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "output_import", "operation_id": "vibe-output-lineage"},
    )

    assert submitted.ok is True
    assert imported.ok is True
    assert imported.result["source_resource_released"] is True
    assert imported.result["reference_pins_released"] == 3
    output = artifacts.verify(imported.result["artifact"]["artifact_id"])
    assert output.parent_artifact_ids == (first.artifact_id, second.artifact_id)
    assert artifacts.references(first.artifact_id) == ()
    assert artifacts.references(second.artifact_id) == ()
    # storage-engine piece 4: the output names the job that made it, so the cleanup reads it as generated work.
    assert [(ref.owner_kind, ref.owner_id, ref.purpose) for ref in artifacts.references(output.artifact_id)] == [
        ("operation", "vibe-output-lineage", "tts-output")]
    assert resource_authority.get("vibe-output-lineage").status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_vibevoice_verification_failure_occurs_after_h2_and_closes_ownership(
    tmp_path: Path, tts_server, monkeypatch
):
    (
        registry,
        artifacts,
        operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    source = artifacts.put_bytes(
        _wav_bytes(60), media_type="audio/wav", producer="vibevoice-fixture"
    )
    observed: list[str] = []

    def fail_after_admission(artifact_id, *, cancel_check=None):
        assert artifact_id == source.artifact_id
        assert cancel_check is not None
        assert operations.load("tts:vibe-verify-failure").document["state"] == (
            "reserved"
        )
        assert resource_authority.get("vibe-verify-failure").status == "active"
        assert len(broker.activity_bindings(active_only=True)) == 1
        observed.append(artifact_id)
        raise RuntimeError("forced integrity failure")

    monkeypatch.setattr(artifacts, "verify", fail_after_admission)
    failed = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-verify-failure",
            "idempotency_key": "vibe-verify-failure-request",
            "request": {
                "text": "Speaker 1: verify",
                "reference_artifact_ids": [source.artifact_id],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )

    assert failed.status == 409
    assert failed.error_code == "tts.private_failed"
    assert observed == [source.artifact_id]
    assert tts_server.vibe_submit_count == 0
    assert operations.load("tts:vibe-verify-failure").document["state"] == "rejected"
    assert artifacts.references(source.artifact_id) == ()
    assert resource_authority.get("vibe-verify-failure").status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_vibevoice_definite_rejection_cleans_pins_and_h2(
    tmp_path: Path, tts_server
):
    tts_server.vibe_status = 400
    (
        registry,
        artifacts,
        operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    source = artifacts.put_bytes(
        _wav_bytes(70), media_type="audio/wav", producer="vibevoice-fixture"
    )
    rejected = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-private-rejection",
            "idempotency_key": "vibe-private-rejection-request",
            "request": {
                "text": "Speaker 1: reject",
                "reference_artifact_ids": [source.artifact_id],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )

    assert rejected.status == 400
    assert tts_server.vibe_submit_count == 1
    assert operations.load("tts:vibe-private-rejection").document["state"] == (
        "rejected"
    )
    assert artifacts.references(source.artifact_id) == ()
    assert resource_authority.get("vibe-private-rejection").status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_vibevoice_private_precommit_validation_failure_cleans_pins_and_h2(
    tmp_path: Path, tts_server, monkeypatch
):
    (
        registry,
        artifacts,
        operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    source = artifacts.put_bytes(
        _wav_bytes(75), media_type="audio/wav", producer="vibevoice-fixture"
    )

    def reject_before_connection(_client, _request, _artifacts, **_kwargs):
        raise ValueError("forced private contract rejection")

    monkeypatch.setattr(
        TtsPrivateApiClient,
        "submit_vibevoice_reference_artifacts",
        reject_before_connection,
    )
    rejected = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-precommit-rejection",
            "idempotency_key": "vibe-precommit-rejection-request",
            "request": {
                "text": "Speaker 1: reject",
                "reference_artifact_ids": [source.artifact_id],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )

    assert rejected.status == 409
    assert tts_server.vibe_submit_count == 0
    assert operations.load("tts:vibe-precommit-rejection").document["state"] == (
        "rejected"
    )
    assert artifacts.references(source.artifact_id) == ()
    assert resource_authority.get("vibe-precommit-rejection").status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_vibevoice_malformed_success_is_ambiguous_and_retains_recovery_pins(
    tmp_path: Path, tts_server
):
    tts_server.vibe_status = 202
    tts_server.vibe_raw_response = b"{"
    content = _wav_bytes(85)
    digest = hashlib.sha256(content).hexdigest()
    private_client = TtsPrivateApiClient.from_runtime(
        _Runtime(tts_server.server_port), timeout_seconds=5
    )
    with pytest.raises(TtsPrivateApiError) as captured:
        private_client.submit_vibevoice_reference_artifacts(
            {"text": "Speaker 1: ambiguous"},
            (
                TtsPrivateReferenceArtifact(
                    artifact_id=f"sha256:{digest}",
                    filename=f"artifact-{digest[:24]}.wav",
                    media_type="audio/wav",
                    size_bytes=len(content),
                    chunks=(content,),
                ),
            ),
        )
    assert captured.value.status == 202
    assert captured.value.ambiguous is True

    (
        registry,
        artifacts,
        operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    source = artifacts.put_bytes(
        content, media_type="audio/wav", producer="vibevoice-fixture"
    )
    submission = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-malformed-success",
            "idempotency_key": "vibe-malformed-success-request",
            "request": {
                "text": "Speaker 1: ambiguous",
                "reference_artifact_ids": [source.artifact_id],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )

    assert submission.status == 502
    assert operations.load("tts:vibe-malformed-success").document["state"] == (
        "indeterminate"
    )
    assert len(artifacts.references(source.artifact_id)) == 1
    assert resource_authority.get("vibe-malformed-success").status == "active"
    assert len(broker.activity_bindings(active_only=True)) == 1


def test_vibevoice_semantically_mismatched_success_is_ambiguous_and_retained(
    tmp_path: Path, tts_server
):
    tts_server.vibe_response_override = {
        "status": "submitted",
        "job_id": "job-1",
        "model": "speecht5",
    }
    content = _wav_bytes(86)
    digest = hashlib.sha256(content).hexdigest()
    private_client = TtsPrivateApiClient.from_runtime(
        _Runtime(tts_server.server_port), timeout_seconds=5
    )
    with pytest.raises(TtsPrivateApiError) as captured:
        private_client.submit_vibevoice_reference_artifacts(
            {"text": "Speaker 1: mismatch"},
            (
                TtsPrivateReferenceArtifact(
                    artifact_id=f"sha256:{digest}",
                    filename=f"artifact-{digest[:24]}.wav",
                    media_type="audio/wav",
                    size_bytes=len(content),
                    chunks=(content,),
                ),
            ),
        )
    assert captured.value.status == 202
    assert captured.value.ambiguous is True

    (
        registry,
        artifacts,
        operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    source = artifacts.put_bytes(
        content, media_type="audio/wav", producer="vibevoice-fixture"
    )
    submission = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-semantic-mismatch",
            "idempotency_key": "vibe-semantic-mismatch-request",
            "request": {
                "text": "Speaker 1: mismatch",
                "reference_artifact_ids": [source.artifact_id],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )
    assert submission.status == 502
    assert operations.load("tts:vibe-semantic-mismatch").document["state"] == (
        "indeterminate"
    )
    assert len(artifacts.references(source.artifact_id)) == 1
    assert resource_authority.get("vibe-semantic-mismatch").status == "active"
    assert len(broker.activity_bindings(active_only=True)) == 1


def test_tts_status_redacts_private_path_strings_conservatively(
    tmp_path: Path, tts_server
):
    registry, _artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    submitted = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "speecht5",
            "operation_id": "tts-private-error-redaction",
            "idempotency_key": "tts-private-error-redaction-request",
            "request": {"text": "safe request"},
        },
    )
    assert submitted.ok is True
    tts_server.job_failure_reason = (
        r"decode failed at C:\private\jobs\job-1\references\reference.wav"
    )
    status = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "status", "operation_id": "tts-private-error-redaction"},
    )
    assert status.ok is True
    assert status.result["upstream"]["failure_reason"] == "[private path redacted]"
    assert "C:\\private" not in str(status.result)

    tts_server.job_failure_reason = "reference decoder rejected unsupported media"
    ordinary = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "status", "operation_id": "tts-private-error-redaction"},
    )
    assert ordinary.result["upstream"]["failure_reason"] == (
        "reference decoder rejected unsupported media"
    )


def test_stopped_gateway_connects_for_owned_status_without_loading_weights(
    tmp_path: Path, tts_server
):
    class ConnectableRuntime(_Runtime):
        def __init__(self, port):
            super().__init__(port)
            self.ready = True
            self.starts = 0

        @property
        def gateway_running(self):
            return self.ready

        def status(self):
            return SimpleNamespace(running=self.ready, ready=self.ready)

        def start(self):
            self.starts += 1
            self.ready = True

    runtime = ConnectableRuntime(tts_server.server_port)
    registry, _artifacts, _operations = _registry(
        tmp_path, runtime, runtime_starter=lambda _context: runtime.start()
    )
    operation_id = "tts-saved-work"
    submitted = registry.invoke("tts.synthesize", _context(), {
        "action": "submit", "model": "speecht5", "operation_id": operation_id,
        "idempotency_key": "tts-saved-work-request", "request": {"text": "saved work"},
    })
    assert submitted.ok is True
    runtime.ready = False
    request = {"action": "status", "operation_id": operation_id}
    assert registry.invoke("tts.synthesize", _context(), request).status == 503
    connect_request = {
        "action": "connect", "operation_id": "tts-connect-saved-work",
        "idempotency_key": "tts-connect-saved-work-key",
    }
    connected = registry.invoke("tts.manage", _context(), connect_request)
    assert connected.ok is True
    assert connected.result["upstream"] == {"status": "ready", "loads_weights": False}
    assert registry.invoke("tts.manage", _context(), connect_request).result == connected.result
    assert runtime.starts == 1
    assert registry.invoke("tts.synthesize", _context(), request).result["upstream"]["status"] == "completed"
    assert registry.invoke("tts.synthesize", _context(), {
        "action": "verification", "operation_id": operation_id,
    }).result["upstream"]["status"] == "completed"
    other = ApplicationServiceContext(
        "tts-other-request", ApplicationPrincipal.internal("other-owner", ("tts:invoke", "tts:manage"))
    )
    assert registry.invoke("tts.synthesize", other, request).status == 404


def test_tts_private_error_message_redacts_embedded_private_path(
    tmp_path: Path, tts_server
):
    tts_server.vibe_status = 400
    tts_server.vibe_raw_response = json.dumps(
        {"detail": r"decode failed at C:\private\jobs\reference.wav"}
    ).encode("utf-8")
    registry, artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    source = artifacts.put_bytes(
        _wav_bytes(72), media_type="audio/wav", producer="vibevoice-fixture"
    )

    rejected = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-private-error-redaction",
            "idempotency_key": "vibe-private-error-redaction-request",
            "request": {
                "text": "Speaker 1: reject safely",
                "reference_artifact_ids": [source.artifact_id],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )

    assert rejected.status == 400
    assert rejected.error_code == "tts.private_failed"
    assert "C:\\private" not in rejected.error_message
    assert "[private path redacted]" in rejected.error_message


def test_vibevoice_ambiguous_restart_retains_exact_pins_until_bounded_cleanup(
    tmp_path: Path, tts_server, monkeypatch
):
    tts_server.vibe_status = 500
    (
        registry,
        artifacts,
        operations,
        resource_authority,
        broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    source = artifacts.put_bytes(
        _wav_bytes(90), media_type="audio/wav", producer="vibevoice-fixture"
    )
    submission = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "vibevoice",
            "operation_id": "vibe-ambiguous-restart",
            "idempotency_key": "vibe-ambiguous-restart-request",
            "request": {
                "text": "Speaker 1: retain",
                "reference_artifact_ids": [source.artifact_id],
            },
            "consent": {"confirmed": True, "basis": "self"},
        },
    )

    snapshot = operations.load("tts:vibe-ambiguous-restart")
    assert submission.status == 502
    assert snapshot.document["state"] == "indeterminate"
    assert snapshot.document["donor_job_id"] is None
    pins = artifacts.references(source.artifact_id)
    assert len(pins) == 1
    assert pins[0].reference_id.startswith("tts-vibevoice-pin:")
    assert "vibe-ambiguous-restart" not in pins[0].reference_id
    assert resource_authority.get("vibe-ambiguous-restart").status == "active"
    assert len(broker.activity_bindings(active_only=True)) == 1

    (
        restarted,
        restarted_artifacts,
        restarted_operations,
        restarted_resources,
        restarted_broker,
    ) = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    future_ns = snapshot.updated_at_ns + TTS_VIBEVOICE_REFERENCE_RETENTION_NS + 1
    monkeypatch.setattr(tts_application_services_module.time, "time_ns", lambda: future_ns)
    cleanup_request = {
        "action": "reference_cleanup",
        "operation_id": "vibe-ambiguous-restart",
        "command_id": "vibe-ambiguous-cleanup",
        "idempotency_key": "vibe-ambiguous-cleanup-request",
        "confirmation": "release-vibevoice-references:vibe-ambiguous-restart",
    }
    cleanup = restarted.invoke("tts.synthesize", _context(), cleanup_request)
    cleanup_replay = restarted.invoke("tts.synthesize", _context(), cleanup_request)

    assert cleanup.ok is True
    assert cleanup_replay.result == cleanup.result
    assert cleanup.result["expired_indeterminate_submission"] is True
    assert cleanup.result["source_resource_released"] is True
    assert restarted_artifacts.references(source.artifact_id) == ()
    assert restarted_operations.load("tts:vibe-ambiguous-cleanup").document[
        "state"
    ] == "completed"
    assert restarted_resources.get("vibe-ambiguous-restart").status == "released"
    assert restarted_broker.activity_bindings(active_only=True) == ()


@pytest.mark.parametrize("media_type", ["video/mp4", "video/webm"])
def test_video_transcription_explains_audio_extraction_before_any_effect(
    tmp_path: Path, tts_server, monkeypatch, media_type: str
):
    registry, artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    source = artifacts.put_bytes(
        b"video-fixture", media_type=media_type, producer="rendered-mix-fixture"
    )

    def unexpected_upload(*args, **kwargs):
        raise AssertionError("Video rejection must not contact a speech worker")

    monkeypatch.setattr(TtsPrivateApiClient, "upload_audio_artifact", unexpected_upload)
    result = registry.invoke(
        "tts.transcribe", _context(), {
            "action": "transcribe", "input_artifact_id": source.artifact_id,
            "operation_id": "video-transcription", "idempotency_key": "video-transcription",
        },
    )
    assert result.status == 400
    assert result.error_code == "tts.audio_input_required"
    assert "media-extract-audio-for-transcription" in result.error_message
    assert "extract_audio" in result.error_message
    assert "WAV" in result.error_message
    with pytest.raises(KeyError, match="missing"):
        operations.load("tts:video-transcription")
    assert artifacts.verify(source.artifact_id) == source


def test_status_stream_output_import_and_transcription_use_ar_identities(
    tmp_path: Path, tts_server, monkeypatch
):
    registry, artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    submitted = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "speecht5",
            "operation_id": "tts-synthesis-2",
            "idempotency_key": "synthesis-two",
            "request": {"text": "status test"},
        },
    )
    status = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "status", "operation_id": "tts-synthesis-2"},
    )
    events = []
    streamed = registry.stream(
        "tts.synthesize",
        _context(),
        {"operation_id": "tts-synthesis-2", "max_events": 5},
        lambda event: events.append(event) or True,
    )
    output = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "output_import", "operation_id": "tts-synthesis-2"},
    )
    edit_request = {
        "action": "edit_chunk",
        "operation_id": "tts-synthesis-2",
        "command_id": "tts-edit-1",
        "idempotency_key": "edit-one",
        "chunk_index": 0,
        "text": "corrected text",
    }
    edited = registry.invoke("tts.synthesize", _context(), edit_request)
    edit_replay = registry.invoke("tts.synthesize", _context(), edit_request)
    caption_timeouts = []
    original_request = TtsPrivateApiClient.request_json
    def observe_caption_timeout(api, method, path, **kwargs):
        if path.endswith('/srt') and method == 'POST':
            caption_timeouts.append(api.timeout_seconds)
        return original_request(api, method, path, **kwargs)
    monkeypatch.setattr(TtsPrivateApiClient, 'request_json', observe_caption_timeout)
    captions = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "generate_srt",
            "operation_id": "tts-synthesis-2",
            "command_id": "tts-srt-1",
            "idempotency_key": "srt-one",
            "words_per_line": 3,
        },
    )
    srt_artifact = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "srt_import", "operation_id": "tts-synthesis-2"},
    )
    timing_artifact = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "timing_import", "operation_id": "tts-synthesis-2"},
    )
    source = artifacts.put_bytes(
        _wav_bytes(320), media_type="audio/wav", producer="transcription-fixture"
    )
    transcription = registry.invoke(
        "tts.transcribe",
        _context(),
        {
            "action": "transcribe",
            "operation_id": "tts-transcription-1",
            "idempotency_key": "transcription-one",
            "input_artifact_id": source.artifact_id,
            "word_timestamps": True,
            "whisper_size": "base",
        },
    )

    assert submitted.ok is True
    assert status.ok is True
    assert "path" not in status.result["upstream"]
    assert streamed.ok is True
    assert len(events) == 1
    assert events[0].event_type == "tts.synthesis.snapshot"
    assert output.ok is True
    assert "relative_path" not in output.result["artifact"]
    output_manifest = artifacts.verify(output.result["artifact"]["artifact_id"])
    assert output_manifest.media_type == "audio/wav"
    assert output.result["perceptual_review"]["status"] == "not_run"
    assert edited.ok is True
    assert edit_replay.result == edited.result
    assert tts_server.edit_count == 1
    assert tts_server.last_edit == {"text": "corrected text"}
    assert captions.ok is True
    assert caption_timeouts == [870.0]
    assert tts_server.srt_count == 1
    assert srt_artifact.result["artifact_kind"] == "captions"
    assert timing_artifact.result["artifact_kind"] == "timing"
    assert artifacts.verify(
        srt_artifact.result["artifact"]["artifact_id"]
    ).parent_artifact_ids == (output_manifest.artifact_id,)
    assert transcription.ok is True
    transcript_manifest = artifacts.verify(
        transcription.result["transcript_artifact"]["artifact_id"]
    )
    assert transcript_manifest.parent_artifact_ids == (source.artifact_id,)
    assert "relative_path" not in transcription.result["transcript_artifact"]
    assert transcription.result["transcription"]["text"] == "hello"
    assert "path" not in transcription.result["transcription"]
    second = registry.invoke(
        "tts.transcribe", _context(),
        {
            "action": "transcribe",
            "operation_id": "tts-transcription-2",
            "idempotency_key": "transcription-two",
            "input_artifact_id": source.artifact_id,
            "word_timestamps": True,
            "whisper_size": "base",
        },
    )
    assert second.ok is True
    second_manifest = artifacts.verify(second.result["transcript_artifact"]["artifact_id"])
    assert second_manifest.artifact_id != transcript_manifest.artifact_id
    assert second_manifest.operation_id == "tts-transcription-2"
    assert second.result["transcription"] == transcription.result["transcription"]
    first_document = json.loads(b"".join(artifacts.iter_range(transcript_manifest.artifact_id)))
    second_document = json.loads(b"".join(artifacts.iter_range(second_manifest.artifact_id)))
    assert first_document["_agent_rocko_operation_id"] == "tts-transcription-1"
    assert second_document["_agent_rocko_operation_id"] == "tts-transcription-2"
    assert b"RIFF" in tts_server.transcription_upload


def test_disabled_runtime_accepts_static_plan_but_rejects_execution_before_reservation(
    tmp_path: Path,
):
    registry, _artifacts, operations = _registry(tmp_path, None)
    statuses = {
        item["capability_id"]: item["status"]
        for item in registry.catalog(principal=_context().principal)["capabilities"]
        if item["capability_id"] in {"tts.manage", "tts.synthesize"}
    }
    files_before = sorted(
        path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")
    )
    catalog = registry.invoke("tts.manage", _context(), {"action": "catalog"})
    files_after_catalog = sorted(
        path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")
    )
    voices = registry.invoke("tts.manage", _context(), {"action": "voices"})
    plan = registry.invoke(
        "tts.synthesize",
        _context(),
        {"action": "dry_run", "model": "speecht5", "request": {"text": "x"}},
    )
    submit = registry.invoke(
        "tts.synthesize",
        _context(),
        {
            "action": "submit",
            "model": "speecht5",
            "operation_id": "disabled-runtime-submit",
            "idempotency_key": "disabled-runtime-submit-key",
            "request": {"text": "x"},
        },
    )

    for status in statuses.values():
        assert status["lifecycle_state"] == "stopped"
        assert status["accepts_requests"] is True
        assert status["partial"] is True
    assert catalog.ok is True
    assert catalog.result["private_fields_redacted"] == 0
    from agent_rocko.tts_engine_registry import SYNTHESIS_ENGINE_IDS

    assert len(catalog.result["upstream"]["models"]) == len(SYNTHESIS_ENGINE_IDS)
    assert set(catalog.result["upstream"]["auxiliaries"]) == {"whisper"}
    assert catalog.result["upstream"]["requires_private_runtime"] is False
    assert catalog.result["upstream"]["dynamic_voices_included"] is False
    assert len(catalog.result["upstream"]["catalog_sha256"]) == 64
    assert files_after_catalog == files_before
    assert voices.status == 503
    assert voices.error_code == "tts.runtime_unavailable"
    assert plan.ok is True
    assert plan.result["upstream"]["requires_private_runtime"] is False
    assert plan.result["upstream"]["starts_process"] is False
    assert tuple(map(dict, plan.result["upstream"]["chunks"])) == (
        {"index": 0, "chars": 1, "text": "x"},
    )
    assert submit.status == 503
    assert submit.error_code == "tts.runtime_unavailable"
    with pytest.raises(KeyError, match="missing"):
        operations.load("tts:disabled-runtime-submit")


def test_catalog_does_not_observe_or_construct_the_private_runtime(tmp_path: Path) -> None:
    class CatalogPoisonRuntime(_Runtime):
        def __init__(self) -> None:
            self.endpoint = "private-runtime-must-not-be-read"

        @staticmethod
        def status():
            raise AssertionError("catalog must not observe private runtime state")

        @staticmethod
        def proxy_headers():
            raise AssertionError("catalog must not construct a private client")

    registry, _artifacts, _operations = _registry(tmp_path, CatalogPoisonRuntime())

    result = registry.invoke("tts.manage", _context(), {"action": "catalog"})

    assert result.ok is True
    assert result.result["private_fields_redacted"] == 0
    assert result.result["upstream"]["requires_private_runtime"] is False


def test_jobs_projects_voices_recovery_and_archives_use_the_unified_boundary(
    tmp_path: Path, tts_server
):
    registry, artifacts, _operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )

    jobs = registry.invoke(
        "tts.manage",
        _context(),
        {"action": "jobs", "status": "completed", "limit": 25, "offset": 0},
    )
    project = registry.invoke(
        "tts.manage", _context(), {"action": "project", "project_name": "project-1"}
    )
    voice = registry.invoke(
        "tts.manage", _context(), {"action": "voice_info", "filename": "voice.wav"}
    )
    recovered_request = {
        "action": "job_recover",
        "job_id": "job-1",
        "operation_id": "recover-job-1",
        "idempotency_key": "recover-job-once",
    }
    recovered = registry.invoke("tts.manage", _context(), recovered_request)
    recovered_replay = registry.invoke("tts.manage", _context(), recovered_request)
    denied_delete = registry.invoke(
        "tts.manage",
        _context(),
        {
            "action": "job_delete",
            "job_id": "job-1",
            "operation_id": "delete-job-1-denied",
            "idempotency_key": "delete-job-denied",
        },
    )
    deleted_job = registry.invoke(
        "tts.manage",
        _context(),
        {
            "action": "job_delete",
            "job_id": "job-1",
            "confirmation": "delete-job:job-1",
            "operation_id": "delete-job-1",
            "idempotency_key": "delete-job-once",
        },
    )
    renamed = registry.invoke(
        "tts.manage",
        _context(),
        {
            "action": "voice_rename",
            "filename": "voice.wav",
            "new_name": "renamed.wav",
            "operation_id": "rename-voice-1",
            "idempotency_key": "rename-voice-once",
        },
    )
    deleted_voice = registry.invoke(
        "tts.manage",
        _context(),
        {
            "action": "voice_delete",
            "filename": "voice.wav",
            "confirmation": "delete-voice:voice.wav",
            "operation_id": "delete-voice-1",
            "idempotency_key": "delete-voice-once",
        },
    )
    deleted_project = registry.invoke(
        "tts.manage",
        _context(),
        {
            "action": "project_delete",
            "project_name": "project-1",
            "confirmation": "delete-project:project-1",
            "operation_id": "delete-project-1",
            "idempotency_key": "delete-project-once",
        },
    )

    imports = [
        registry.invoke(
            "tts.manage",
            _context(),
            {
                "action": "chunk_audio_import",
                "job_id": "job-1",
                "chunk_index": 0,
                "operation_id": "import-chunk-1",
            },
        ),
        registry.invoke(
            "tts.manage",
            _context(),
            {
                "action": "job_zip_import",
                "job_id": "job-1",
                "operation_id": "import-job-zip-1",
            },
        ),
        registry.invoke(
            "tts.manage",
            _context(),
            {
                "action": "project_zip_import",
                "project_name": "project-1",
                "operation_id": "import-project-zip-1",
            },
        ),
        registry.invoke(
            "tts.manage",
            _context(),
            {
                "action": "voice_audio_import",
                "filename": "voice.wav",
                "operation_id": "import-voice-1",
            },
        ),
    ]

    assert jobs.ok and project.ok and voice.ok
    assert "path" not in jobs.result["upstream"]["jobs"][0]
    assert "path" not in project.result["upstream"]
    assert "path" not in voice.result["upstream"]
    assert recovered.ok and recovered_replay.result == recovered.result
    assert tts_server.recover_count == 1
    assert denied_delete.status == 409
    assert deleted_job.ok and tts_server.last_job_delete == {"job_ids": ["job-1"]}
    assert renamed.ok and tts_server.last_rename == {"new_name": "renamed.wav"}
    assert deleted_voice.ok and deleted_project.ok
    assert tts_server.voice_delete_count == 1
    assert tts_server.project_delete_count == 1
    for result in imports:
        assert result.ok, (result.status, result.error_code, result.error_message)
    assert [result.result["artifact_kind"] for result in imports] == [
        "audio_chunk",
        "job_archive",
        "project_archive",
        "voice_audio",
    ]
    for result in imports:
        assert "relative_path" not in result.result["artifact"]
        artifacts.verify(result.result["artifact"]["artifact_id"])


def test_job_delete_requires_durable_retention_decision_and_replays_once(
    tmp_path: Path, tts_server, monkeypatch
):
    registry, artifacts, operations = _registry(tmp_path, _Runtime(tts_server.server_port))
    output = artifacts.put_bytes(
        b"retained output", media_type="audio/wav", producer="retention-fixture"
    )
    request = {
        "action": "job_delete", "job_id": "job-1",
        "confirmation": "delete-job:job-1", "operation_id": "retention-decision",
        "idempotency_key": "retention-decision-once",
    }
    create = operations.create

    def disk_full(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(operations, "create", disk_full)
    rejected = registry.invoke("tts.manage", _context(), request)
    assert not rejected.ok
    assert tts_server.job_delete_count == 0
    monkeypatch.setattr(operations, "create", create)
    deleted = registry.invoke("tts.manage", _context(), request)
    assert deleted.ok
    restarted, _, _ = _registry(tmp_path, _Runtime(tts_server.server_port))
    replay = restarted.invoke("tts.manage", _context(), request)
    assert replay.ok and replay.result == deleted.result
    assert tts_server.job_delete_count == 1
    assert operations.load("tts:retention-decision").document["state"] == "completed"
    assert artifacts.verify(output.artifact_id).artifact_id == output.artifact_id


def test_saved_voice_transcription_is_exactly_once_encoded_and_path_free(
    tmp_path: Path, tts_server
):
    registry, _artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    request = {
        "action": "voice_transcribe",
        "filename": "voice.wav",
        "operation_id": "voice-transcription-1",
        "idempotency_key": "voice-transcription-once",
        "whisper_size": "small",
        "word_timestamps": True,
        "language": "pt BR",
        "task": "translate",
    }

    first = registry.invoke("tts.manage", _context(), request)
    replay = registry.invoke("tts.manage", _context(), request)
    conflict = registry.invoke(
        "tts.manage",
        _context(),
        {**request, "word_timestamps": False},
    )

    assert first.ok is True
    assert replay.result == first.result
    assert conflict.status == 409
    assert conflict.error_code == "tts.idempotency_conflict"
    assert tts_server.voice_transcribe_count == 1
    assert tts_server.last_voice_transcribe_path == (
        "/api/voices/voice.wav/transcribe?"
        "size=small&word_timestamps=true&task=translate&language=pt+BR"
    )
    assert first.as_dict()["result"]["upstream"] == {
        "filename": "voice.wav",
        "text": "hello from the saved voice",
        "language": "pt",
        "words": [{"word": "hello", "start": 0.0, "end": 0.2}],
        "diagnostic": {},
    }
    assert first.result["private_fields_redacted"] == 2
    serialized = json.dumps(first.as_dict(), sort_keys=True)
    assert "/private/" not in serialized
    assert "source_path" not in serialized

    stored = operations.load("tts:voice-transcription-1")
    assert stored.document["state"] == "completed"
    assert stored.document["action"] == "voice_transcribe"
    assert stored.document["model"] == "whisper"
    assert "/private/" not in json.dumps(stored.as_dict(), sort_keys=True)
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts"
            / "product"
            / "tts-application-operation.schema.json"
        ).read_text()
    )
    Draft202012Validator(schema).validate(dict(stored.document))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"filename": "../voice.wav"}, "filename is invalid"),
        ({"whisper_size": "giant"}, "whisper_size is unsupported"),
        ({"task": "summarize"}, "task must be transcribe or translate"),
        ({"word_timestamps": "yes"}, "word_timestamps must be boolean"),
        ({"path": "/private/voice.wav"}, "unsupported fields"),
    ],
)
def test_saved_voice_transcription_rejects_invalid_input_before_effect(
    tmp_path: Path, tts_server, overrides: dict, message: str
):
    registry, _artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    request = {
        "action": "voice_transcribe",
        "filename": "voice.wav",
        "operation_id": "invalid-voice-transcription",
        "idempotency_key": "invalid-voice-transcription",
        **overrides,
    }

    result = registry.invoke("tts.manage", _context(), request)

    assert result.status == 400
    assert result.error_code == "tts.invalid_request"
    assert message in result.error_message
    assert tts_server.voice_transcribe_count == 0
    with pytest.raises(KeyError, match="missing"):
        operations.load("tts:invalid-voice-transcription")


@pytest.mark.parametrize(
    ("private_status", "expected_state", "expected_replay_code"),
    [
        (400, "rejected", "tts.prior_request_rejected"),
        (500, "indeterminate", "tts.indeterminate_prior_attempt"),
    ],
)
def test_saved_voice_transcription_fences_private_failures(
    tmp_path: Path,
    tts_server,
    private_status: int,
    expected_state: str,
    expected_replay_code: str,
):
    tts_server.voice_transcribe_status = private_status
    registry, _artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    request = {
        "action": "voice_transcribe",
        "filename": "voice.wav",
        "operation_id": f"voice-transcription-{private_status}",
        "idempotency_key": f"voice-transcription-{private_status}",
    }

    first = registry.invoke("tts.manage", _context(), request)
    replay = registry.invoke("tts.manage", _context(), request)

    assert first.status == (400 if private_status == 400 else 502)
    assert first.error_code == "tts.private_failed"
    assert "/private/" not in first.error_message
    assert replay.status == 409
    assert replay.error_code == expected_replay_code
    assert tts_server.voice_transcribe_count == 1
    stored = operations.load(f"tts:voice-transcription-{private_status}")
    assert stored.document["state"] == expected_state
    assert stored.document["result"] is None


def test_saved_voice_transcription_timeout_is_indeterminate_and_not_retried(
    tmp_path: Path, tts_server, monkeypatch
):
    attempts = 0

    def timeout_once(_client, method, path, **_kwargs):
        nonlocal attempts
        attempts += 1
        assert method == "POST"
        assert path.startswith("/api/voices/voice.wav/transcribe?")
        raise TtsPrivateApiError(
            "timed out at /private/voices/voice.wav",
            ambiguous=True,
        )

    monkeypatch.setattr(TtsPrivateApiClient, "request_json", timeout_once)
    registry, _artifacts, operations = _registry(
        tmp_path, _Runtime(tts_server.server_port)
    )
    request = {
        "action": "voice_transcribe",
        "filename": "voice.wav",
        "operation_id": "voice-transcription-timeout",
        "idempotency_key": "voice-transcription-timeout",
    }

    first = registry.invoke("tts.manage", _context(), request)
    replay = registry.invoke("tts.manage", _context(), request)

    assert first.status == 502
    assert first.error_code == "tts.private_failed"
    assert "/private/" not in first.error_message
    assert replay.status == 409
    assert replay.error_code == "tts.indeterminate_prior_attempt"
    assert attempts == 1
    assert operations.load(
        "tts:voice-transcription-timeout"
    ).document["state"] == "indeterminate"


def test_tts_operation_projection_restores_generation_events_and_immediate_mode(
    tmp_path: Path,
):
    operation_path = tmp_path / "tts-projection.sqlite3"
    identity_path = tmp_path / "operation-identities.sqlite3"
    store = DurableJobDocumentStore(operation_path)
    identity_registry = ProductOperationIdentityRegistry(identity_path)
    directory = ProductOperationProjectionDirectory(identity_registry=identity_registry)
    authority = TtsApplicationOperationAuthority(
        store,
        operation_directory=directory,
    )

    reservation, fresh = _reserve_tts_operation(authority, "tts-projected-command")
    reserved = directory.snapshot("tts-projected-command")

    assert fresh is True
    assert reserved is not None
    assert reserved.mode == TTS_APPLICATION_OPERATION_PROFILE.mode == "immediate"
    assert reserved.state == "indeterminate"
    assert reserved.source_authority == "tts.application_operation"
    assert reserved.jobs[0].job_id == "tts:tts-projected-command"
    assert authority._registered_sources == {"tts-projected-command"}

    builder_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(identity_path)
    )
    bindings = build_tts_application_service_bindings(
        None,
        ProductArtifactStore(tmp_path / "builder-artifacts"),
        DurableJobDocumentStore(operation_path),
        operation_directory=builder_directory,
    )
    assert len(bindings) == 3
    assert builder_directory.snapshot("tts-projected-command").state == "indeterminate"

    restarted_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(identity_path)
    )
    restarted = TtsApplicationOperationAuthority(
        DurableJobDocumentStore(operation_path),
        operation_directory=restarted_directory,
    )
    restart_snapshot = restarted_directory.snapshot("tts-projected-command")

    assert restart_snapshot is not None
    assert restart_snapshot.generation == reservation.generation
    assert restart_snapshot.state == "indeterminate"
    assert restarted._registered_sources == {"tts-projected-command"}

    authority.transition(
        reservation,
        "completed",
        result={
            "status": "submitted",
            "upstream": {"job_id": "private-donor-job-17"},
        },
        donor_job_id="private-donor-job-17",
    )
    completed = restarted_directory.snapshot("tts-projected-command")
    events = restarted_directory.events(
        "tts-projected-command",
        after_cursor=0,
        limit=10,
        generation=reservation.generation,
    )

    assert completed is not None
    assert completed.generation == reservation.generation
    assert completed.mode == "immediate"
    assert completed.state == "completed"
    assert completed.donor_provenance["donor_job_linked"] is True
    assert set(completed.donor_provenance) == {
        "action",
        "capability_id",
        "donor_job_linked",
        "model",
    }
    assert "private-donor-job-17" not in json.dumps(completed.as_dict())
    assert "private-donor-job-17" not in json.dumps(events.as_dict())
    assert tuple(event.cursor for event in events.events) == (1, 2)
    assert tuple(event.event_type for event in events.events) == (
        "tts.application_operation.create",
        "tts.application_operation.save",
    )
    assert events.generation == reservation.generation
    assert events.next_cursor == 2
    assert events.has_more is False


def test_tts_projection_preserves_existing_bounded_text_idempotency_key(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "tts-text-idempotency.sqlite3")
    directory = ProductOperationProjectionDirectory()
    authority = TtsApplicationOperationAuthority(
        store,
        operation_directory=directory,
    )
    accepted_key = "legacy TTS request / café № 1"
    operation_id = "tts-text-idempotency"

    authority.reserve(
        operation_id=operation_id,
        owner_id="projection-owner",
        idempotency_key=accepted_key,
        capability_id="tts.synthesize",
        action="submit",
        request={
            "action": "submit",
            "operation_id": operation_id,
            "idempotency_key": accepted_key,
            "model": "speecht5",
            "request": {"text": "projection-only test"},
        },
        model="speecht5",
    )

    assert directory.snapshot(operation_id).idempotency_key == accepted_key


def test_tts_new_identity_collision_tombstones_only_the_no_effect_reservation(
    tmp_path: Path,
):
    operation_id = "tts-identity-collision"
    store = DurableJobDocumentStore(tmp_path / "tts-collision.sqlite3")
    identity_registry = ProductOperationIdentityRegistry(
        tmp_path / "operation-identities.sqlite3"
    )
    identity_registry.claim(
        operation_id,
        source_authority="foreign.operation",
        source_locator="foreign:tts-identity-collision",
    )
    authority = TtsApplicationOperationAuthority(
        store,
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=identity_registry
        ),
    )

    with pytest.raises(ApplicationServiceError) as caught:
        _reserve_tts_operation(authority, operation_id)

    assert caught.value.status == 409
    assert caught.value.code == "tts.operation_identity_conflict"
    assert str(caught.value) == (
        "The operation identifier belongs to another product operation"
    )
    with pytest.raises(KeyError):
        store.load("tts:" + operation_id)
    tombstone = store.load("tts:" + operation_id, include_deleted=True)
    assert tombstone.deleted is True
    assert tuple(change.action for change in store.history(tombstone.document_id)) == (
        "create",
        "save",
        "delete",
    )

    with pytest.raises(ApplicationServiceError) as replay:
        _reserve_tts_operation(authority, operation_id)
    assert replay.value.status == 409
    assert replay.value.code == "tts.operation_identity_conflict"

    restarted_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(
            tmp_path / "operation-identities.sqlite3"
        )
    )
    restarted = TtsApplicationOperationAuthority(
        DurableJobDocumentStore(tmp_path / "tts-collision.sqlite3"),
        operation_directory=restarted_directory,
    )
    assert restarted._registered_sources == set()
    assert restarted_directory.operation_ids() == ()
    with pytest.raises(ApplicationServiceError) as restarted_replay:
        _reserve_tts_operation(restarted, operation_id)
    assert restarted_replay.value.status == 409
    assert restarted_replay.value.code == "tts.operation_identity_conflict"
    assert tuple(change.action for change in store.history(tombstone.document_id)) == (
        "create",
        "save",
        "delete",
    )


def test_tts_startup_preserves_uncertainty_but_new_registration_failure_is_rejected(
    tmp_path: Path,
):
    operation_id = "tts-persisted-collision"
    persisted_store = DurableJobDocumentStore(tmp_path / "persisted.sqlite3")
    persisted, fresh = _reserve_tts_operation(
        TtsApplicationOperationAuthority(persisted_store), operation_id
    )
    assert fresh is True

    identity_registry = ProductOperationIdentityRegistry(
        tmp_path / "operation-identities.sqlite3"
    )
    identity_registry.claim(
        operation_id,
        source_authority="foreign.operation",
        source_locator="foreign:tts-persisted-collision",
    )
    # A saved record whose identity another owner holds no longer stops the start: it stays
    # saved and unlisted, and the other owner keeps the identity.
    restarted_with_collision = TtsApplicationOperationAuthority(
        DurableJobDocumentStore(tmp_path / "persisted.sqlite3"),
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=identity_registry
        ),
    )
    assert not restarted_with_collision._registered_sources
    assert persisted_store.load(persisted.document_id).deleted is False
    # Acting on it later needs the registration too: the replay that would carry the saved
    # request on, and every owner lookup that recover/cancel/status start from, are refused.
    with pytest.raises(ApplicationServiceError) as replay:
        _reserve_tts_operation(restarted_with_collision, operation_id)
    assert replay.value.code == "tts.operation_identity_conflict"
    with pytest.raises(ApplicationServiceError) as lookup:
        restarted_with_collision.require_owned(operation_id, persisted.document["owner_id"])
    assert lookup.value.code == "tts.operation_identity_conflict"
    after = persisted_store.load(persisted.document_id)
    assert (after.revision, after.document) == (persisted.revision, persisted.document)
    assert not restarted_with_collision._registered_sources

    occupied_directory = ProductOperationProjectionDirectory()
    _reserve_tts_operation(
        TtsApplicationOperationAuthority(
            DurableJobDocumentStore(tmp_path / "first.sqlite3"),
            operation_directory=occupied_directory,
        ),
        "tts-local-duplicate",
    )
    second_store = DurableJobDocumentStore(tmp_path / "second.sqlite3")
    second = TtsApplicationOperationAuthority(
        second_store,
        operation_directory=occupied_directory,
    )
    with pytest.raises(ApplicationServiceError) as registration:
        _reserve_tts_operation(second, "tts-local-duplicate")
    assert registration.value.code == "tts.operation_registration_failed"
    rejected = second_store.load("tts:tts-local-duplicate", include_deleted=True)
    assert rejected.deleted and rejected.document["state"] == "rejected"


def test_diagnostics_reports_structured_readiness_when_disabled_stopped_or_ready(
    tmp_path: Path, tts_server
):
    # 1. Disabled runtime -> structured HTTP 200 without starting or calling gateway.
    disabled_registry, _, _ = _registry(tmp_path / "disabled", None)
    disabled = disabled_registry.invoke("tts.manage", _context(), {"action": "diagnostics"})
    assert disabled.ok is True and disabled.status == 200
    assert disabled.result["upstream"]["available"] is False
    assert disabled.result["upstream"]["runtime_state"] == "disabled"
    assert disabled.result["upstream"]["reason"] == "runtime_disabled"
    assert disabled.result["upstream"]["managed_start_on_load"] is False

    # 2. Stopped managed runtime -> structured HTTP 200, zero starter or gateway calls;
    #    synthesis still fails closed with HTTP 503.
    class StoppedRuntime(_Runtime):
        def __init__(self, port):
            super().__init__(port)
            self.ready = False
            self.starts = 0

        @property
        def gateway_running(self):
            return self.ready

        def status(self):
            return SimpleNamespace(running=self.ready, ready=self.ready)

        def start(self):
            self.starts += 1
            self.ready = True

    runtime = StoppedRuntime(tts_server.server_port)
    registry, _, _ = _registry(
        tmp_path / "managed", runtime, runtime_starter=lambda _context: runtime.start()
    )
    before_calls = getattr(tts_server, "diagnostics_count", 0)
    stopped = registry.invoke("tts.manage", _context(), {"action": "diagnostics"})
    assert stopped.ok is True and stopped.status == 200
    assert stopped.result["upstream"]["available"] is False
    assert stopped.result["upstream"]["runtime_state"] == "stopped"
    assert stopped.result["upstream"]["reason"] == "runtime_not_ready"
    assert stopped.result["upstream"]["managed_start_on_load"] is True
    assert stopped.result["upstream"]["next_step"] == {
        "tool_id": "application.tts.manage",
        "action": "connect",
        "covered": False,
    }
    assert runtime.starts == 0
    assert getattr(tts_server, "diagnostics_count", 0) == before_calls
    assert registry.invoke("tts.manage", _context(), {"action": "voices"}).status == 503

    # 3. Ready runtime -> forwards to gateway /api/diagnostics as before.
    runtime.ready = True
    ready = registry.invoke("tts.manage", _context(), {"action": "diagnostics"})
    assert ready.ok is True and ready.status == 200
    assert ready.result["upstream"] == {"status": "ok", "gateway": "ready"}
    assert getattr(tts_server, "diagnostics_count", 0) == before_calls + 1
