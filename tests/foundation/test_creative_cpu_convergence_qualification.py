"""One no-weight CPU journey across the unified creative foundation."""

from __future__ import annotations

import io
import threading
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.comfy_api import ComfyPrivateInstance
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.omni_application_services import (
    build_omni_generation_application_service_binding,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import (
    VmeApplicationAuthority,
    build_vme_application_service_bindings,
)
from agent_rocko.vme_ffmpeg_compiler import (
    VmeMediaProbe,
    compile_vme_ffmpeg_plan,
)
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore

from .test_comfy_api import PNG, WORKFLOW, _server as comfy_server
from .test_tts_application_services import _TtsHandler
from agent_rocko.tts_application_services import build_tts_application_service_bindings


def _wav_bytes(sample_count: int = 160) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16_000)
        stream.writeframes(b"\x00\x00" * sample_count)
    return output.getvalue()


class _TtsRuntime:
    def __init__(self, port: int) -> None:
        self.endpoint = f"http://127.0.0.1:{port}"

    @staticmethod
    def status():
        return SimpleNamespace(running=True, ready=True)

    @staticmethod
    def proxy_headers():
        return {"X-TTS-API-Token": "private-secret"}


class _ComfyInstances:
    def __init__(self, port: int) -> None:
        self.instance = ComfyPrivateInstance(
            "comfyui.cpu-qualification",
            "comfyui.cpu-qualification",
            "127.0.0.1",
            port,
            1,
            True,
        )

    def instances(self):
        return (self.instance,)

    def resolve(self, instance_id=None):
        if instance_id not in {None, self.instance.instance_id}:
            raise KeyError(instance_id)
        return self.instance


class _OmniRuntime:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.generate_count = 0

    @staticmethod
    def minimax_status():
        return {
            "engine": "minimax_music3",
            "content_installed": True,
            "running": True,
            "model_loaded": True,
            "status": "ready",
        }

    def minimax_generate(self, payload):
        self.generate_count += 1
        target = self.root / payload["job_id"] / "01.wav"
        target.parent.mkdir(parents=True, exist_ok=False)
        target.write_bytes(_wav_bytes())
        return {
            "job_id": payload["job_id"],
            "output_url": "/private/output.wav",
            "duration_s": 0.01,
            "sample_rate": 16_000,
            "seed": payload["seed"],
        }

    def minimax_output_path(self, job_id, filename):
        target = self.root / job_id / filename
        if filename != "01.wav" or not target.is_file():
            raise FileNotFoundError(filename)
        return target


def _context(request_id: str, scopes: tuple[str, ...]) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id,
        ApplicationPrincipal.internal("creative-operator", scopes),
    )


def _start_tts_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TtsHandler)
    server.submit_count = 0
    server.last_synthesis = None
    server.voice_upload = None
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
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_tts_omni_comfy_outputs_share_one_cas_and_compile_one_vme_plan(tmp_path: Path):
    artifacts = ProductArtifactStore(tmp_path / "shared-artifacts")
    tts_server, tts_thread = _start_tts_server()
    try:
        tts_registry = build_application_service_registry(
            build_tts_application_service_bindings(
                _TtsRuntime(tts_server.server_port),
                artifacts,
                DurableJobDocumentStore(tmp_path / "tts-operations.sqlite3"),
            )
        )
        tts_context = _context("tts-request", ("tts:invoke", "tts:manage"))
        submitted = tts_registry.invoke(
            "tts.synthesize",
            tts_context,
            {
                "action": "submit",
                "model": "speecht5",
                "operation_id": "creative-tts",
                "idempotency_key": "creative-tts-once",
                "request": {"text": "One unified creative product."},
            },
        )
        assert submitted.ok
        tts_output = tts_registry.invoke(
            "tts.synthesize",
            tts_context,
            {"action": "output_import", "operation_id": "creative-tts"},
        )
        assert tts_output.ok
    finally:
        tts_server.shutdown()
        tts_server.server_close()
        tts_thread.join(timeout=5)
    assert not tts_thread.is_alive()

    omni_runtime = _OmniRuntime(tmp_path / "omni-private")
    omni_registry = build_application_service_registry(
        (
            build_omni_generation_application_service_binding(
                omni_runtime,
                artifacts,
                DurableJobDocumentStore(tmp_path / "omni-operations.sqlite3"),
                operation_log=OperationDebugLog(tmp_path / "logs"),
            ),
        )
    )
    omni_output = omni_registry.invoke(
        "omni.generate",
        _context("omni-request", ("omni:invoke",)),
        {
            "action": "generate",
            "engine_id": "minimax_music3",
            "operation_id": "creative-omni",
            "idempotency_key": "creative-omni-once",
            "request": {
                "prompt": "A short instrumental underscore.",
                "lyrics": "Instrumental pulse.",
                "duration_s": 12,
                "seed": 7,
            },
        },
    )
    assert omni_output.ok
    assert omni_runtime.generate_count == 1

    with comfy_server() as (comfy_state, comfy_port):
        comfy_runtime = ComfyWorkflowRuntime(
            DurableJobDocumentStore(tmp_path / "comfy-operations.sqlite3"),
            artifacts,
            _ComfyInstances(comfy_port),
        )
        comfy_runtime.submit(
            WORKFLOW,
            operation_id="creative-comfy",
            owner_id="creative-operator",
            idempotency_key="creative-comfy-once",
        )
        comfy_runtime.refresh("creative-comfy")
        comfy_state.running = []
        comfy_state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "result.png", "subfolder": "", "type": "output"}
                    ]
                }
            },
        }
        comfy_completed = comfy_runtime.refresh("creative-comfy")
    comfy_artifact_id = comfy_completed.jobs[0].output_artifact_ids[0]
    assert b"".join(artifacts.iter_range(comfy_artifact_id)) == PNG

    tts_artifact_id = tts_output.result["artifact"]["artifact_id"]
    omni_artifact_id = omni_output.result["artifact"]["artifact_id"]
    vme_projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    vme_authority = VmeApplicationAuthority(
        vme_projects,
        artifacts,
        tmp_path / "vme-operations.sqlite3",
    )
    vme_binding = {
        item.capability_id: item
        for item in build_vme_application_service_bindings(vme_authority)
    }["vme.projects"]
    created = vme_binding.handler(
        _context("vme-request", ("vme:projects",)),
        {
            "action": "production_create",
            "project": {"kind": "named", "name": "Unified CPU Qualification"},
            "command_id": "creative-vme-create",
            "idempotency_key": "creative-vme-create-once",
            "production": {
                "title": "Unified CPU Qualification",
                "shots": [
                    {
                        "id": "visual-one",
                        "artifact_id": comfy_artifact_id,
                        "duration": 1.0,
                        "caption": "One shared creative foundation",
                    }
                ],
                "audio_tracks": [
                    {
                        "id": "narration",
                        "artifact_id": tts_artifact_id,
                        "duration": 0.01,
                        "role": "narration",
                    },
                    {
                        "id": "music",
                        "artifact_id": omni_artifact_id,
                        "duration": 0.01,
                        "role": "music",
                    },
                ],
                "output": {
                    "width": 320,
                    "height": 180,
                    "fps": 24,
                    "filename": "unified-cpu.mp4",
                },
            },
        },
    )
    assert created["revision"] == 1
    project = vme_projects.load_named("Unified CPU Qualification")["project"]
    paths = {}
    probes = {}
    for media in project["media_bin"]:
        manifest = artifacts.verify(media["artifact_id"])
        media_id = media["media_id"]
        paths[media_id] = artifacts.root / manifest.relative_path
        is_visual = manifest.media_type == "image/png"
        probes[media_id] = VmeMediaProbe(
            manifest.artifact_id,
            is_visual,
            not is_visual,
            1 if is_visual else 0,
            1 if is_visual else 0,
            None if is_visual else 0.01,
            None,
        )
    compiled = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "managed-output.mp4",
    )
    descriptor = compiled.public_descriptor()
    assert descriptor["input_count"] == 3
    assert descriptor["visual_layer_count"] == 1
    assert descriptor["audio_layer_count"] == 3  # two sources plus the master mix
    assert descriptor["gpu_required"] is False
    assert descriptor["executes_ffmpeg"] is False
    assert descriptor["source_paths_exposed"] is False
    assert all(artifacts.references(item) for item in descriptor["input_artifact_ids"])
