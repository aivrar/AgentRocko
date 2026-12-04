"""Production binding for VME project-to-FFmpeg execution."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from jsonschema import Draft202012Validator
import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import (
    ProductArtifactStore,
)
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)
from agent_rocko.vme_application_services import (
    VmeApplicationAuthority,
    build_vme_render_application_service_binding,
)
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, empty_vme_project
from agent_rocko.vme_render_runtime import (
    VmeProjectRenderRuntime,
    VmeRenderConflict,
    VmeRenderRuntimeError,
    VmeRenderShutdownParticipant,
    _input_reference_id,
)


ROOT = Path(__file__).resolve().parents[2]


def _wait_for_operation(
    runtime: VmeProjectRenderRuntime,
    operation_id: str,
    predicate,
    *,
    timeout_seconds: float = 5.0,
):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        operation = runtime.operation(operation_id, "vme-owner")
        if predicate(operation):
            return operation
        time.sleep(0.01)
    raise AssertionError(
        f"VME render operation did not reach expected state: "
        f"{runtime.operation(operation_id, 'vme-owner')}"
    )


def _wait_terminal(runtime: VmeProjectRenderRuntime, operation_id: str):
    _wait_for_operation(
        runtime,
        operation_id,
        lambda operation: operation["state"] in {"completed", "failed", "cancelled"},
    )
    _wait_idle(runtime, operation_id)
    return runtime.operation(operation_id, "vme-owner")


def _wait_idle(
    runtime: VmeProjectRenderRuntime,
    operation_id: str,
    *,
    timeout_seconds: float = 5.0,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        with runtime._condition:
            if (
                operation_id not in runtime._queued
                and operation_id not in runtime._active
            ):
                return
        time.sleep(0.01)
    raise AssertionError(f"VME render operation retained runtime ownership: {operation_id}")


class _FakeH2Runner(ResourceGovernedNativeProcessRunner):
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir()
        self.containment = object()
        self.calls = []
        self.requests = []
        self.render_graph = None

    def _result(self, request, status: str, log_path: Path):
        payload = log_path.read_bytes() if log_path.is_file() else b""
        return SimpleNamespace(
            status=status,
            receipt=SimpleNamespace(lease_id="lease-" + str(len(self.calls))),
            command_sha256=hashlib.sha256(str(self.calls[-1]).encode()).hexdigest(),
            pid=123,
            process_start_token="fake-start",
            returncode=0 if status == "completed" else 1,
            started_at_ns=100,
            completed_at_ns=200,
            log_path=str(log_path),
            log_bytes=len(payload),
            log_sha256=hashlib.sha256(payload).hexdigest(),
            log_truncated=False,
        )

    def run(
        self,
        resource_request,
        arguments,
        *,
        cwd,
        timeout_seconds,
        cancellation=None,
        environment_overrides=None,
    ):
        del cwd, timeout_seconds, environment_overrides
        assert resource_request.workload_kind == "vme"
        assert resource_request.requested.process_slots == 1
        assert cancellation is None or not cancellation.is_set()
        self.requests.append(resource_request)
        arguments = tuple(arguments)
        self.calls.append(arguments)
        log_path = self.root / f"call-{len(self.calls)}.log"
        if "-show_streams" in arguments:
            target = Path(arguments[-1])
            is_output = target.name.startswith("vme-render-")
            is_audio = not is_output and target.read_bytes().startswith(b"RIFF")
            probe = {
                "streams": ([{
                    "codec_type": "audio", "codec_name": "pcm_s16le",
                    "channels": 1, "sample_rate": "16000", "duration": "1.0",
                }] if is_audio else [
                    {
                        "codec_type": "video",
                        "codec_name": "h264" if is_output else "png",
                        "width": 320,
                        "height": 180,
                        "avg_frame_rate": "24/1",
                        "duration": "1.0" if is_output else None,
                    },
                    *(
                        [
                            {
                                "codec_type": "audio",
                                "codec_name": "aac",
                                "channels": 2,
                                "sample_rate": "48000",
                                "duration": "1.0",
                            }
                        ]
                        if is_output
                        else []
                    ),
                ]),
                "format": {
                    "duration": "1.0" if is_output or is_audio else None,
                    "size": str(target.stat().st_size),
                },
            }
            log_path.write_text(json.dumps(probe), encoding="utf-8")
            return self._result(resource_request, "completed", log_path)
        assert "-filter_complex_script" in arguments
        graph_path = Path(arguments[arguments.index("-filter_complex_script") + 1])
        assert graph_path.is_file()
        self.render_graph = graph_path.read_text(encoding="utf-8")
        output = Path(arguments[-1])
        output.write_bytes(b"fake-contained-mp4")
        log_path.write_bytes(b"")
        return self._result(resource_request, "completed", log_path)


class _BlockingH2Runner(_FakeH2Runner):
    """Hold the first native call until released or its exact owner cancels it."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.cancelled = threading.Event()
        self._gate_lock = threading.Lock()
        self._gated = False

    def run(
        self,
        resource_request,
        arguments,
        *,
        cwd,
        timeout_seconds,
        cancellation=None,
        environment_overrides=None,
    ):
        with self._gate_lock:
            gate_this_call = not self._gated
            self._gated = True
        if gate_this_call:
            self.entered.set()
            while not self.release.wait(0.01):
                if cancellation is not None and cancellation.is_set():
                    self.requests.append(resource_request)
                    self.calls.append(tuple(arguments))
                    log_path = self.root / f"call-{len(self.calls)}.log"
                    log_path.write_bytes(b"")
                    self.cancelled.set()
                    return self._result(resource_request, "cancelled", log_path)
        result = super().run(
            resource_request,
            arguments,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            cancellation=cancellation,
            environment_overrides=environment_overrides,
        )
        if "-filter_complex_script" in tuple(arguments):
            Path(arguments[-1]).write_bytes(
                b"fake-contained-mp4:" + resource_request.operation_id.encode("utf-8")
            )
        return result


def _text_render_runtime(tmp_path: Path, *, owner_instance_id: str):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    project = empty_vme_project()
    project["output"].update(
        width=320, height=180, fps=24, filename="title.mp4", threads=1
    )
    project["timeline"]["clips"] = [
        {
            "id": "title-only",
            "type": "text",
            "track": 2,
            "timeline_start": 0,
            "duration": 1.0,
            "text": "Agent Rocko",
        }
    ]
    saved = projects.save_named(project, name="Title", expected_revision=0)
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "vme-application.sqlite3",
    )
    ffmpeg = tmp_path / "ffmpeg"
    ffprobe = tmp_path / "ffprobe"
    ffmpeg.write_bytes(b"fake executable")
    ffprobe.write_bytes(b"fake executable")
    runtime = VmeProjectRenderRuntime(
        authority.load,
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=_FakeH2Runner(tmp_path / "native-logs"),
        owner_instance_id=owner_instance_id,
        ffmpeg_executable=str(ffmpeg),
        ffprobe_executable=str(ffprobe),
    )
    return runtime, artifacts, saved


# What the normal path saves once the encoder returned: the planned length and a completed attempt.
_FINISHED_ENCODE_PLAN = {
    "plan_sha256": "3" * 64,
    "duration_seconds": 1.0,
    "encoding_attempts": [{"encoder": "libx264", "process": {"status": "completed", "returncode": 0}}],
}


def _recoverable_runtime(
    tmp_path: Path,
    *,
    operation_id: str,
    operation_log: OperationDebugLog | None = None,
    with_inputs: bool = False,
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    input_ids = ()
    dependency_ids = ()
    if with_inputs:
        clip = artifacts.put_bytes(b"input clip", media_type="video/mp4", producer="test")
        sidecar = artifacts.put_bytes(b"input sidecar", media_type="application/json", producer="test")
        input_ids = (clip.artifact_id,)
        dependency_ids = (*input_ids, sidecar.artifact_id)
    ffprobe = tmp_path / "ffprobe"
    ffprobe.write_bytes(b"fake executable")
    runner = _FakeH2Runner(tmp_path / "native-logs")
    runtime = VmeProjectRenderRuntime(
        lambda _selector: {},
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=runner,
        owner_instance_id="vme-recovery-test",
        operation_log=operation_log,
        ffmpeg_executable=str(tmp_path / "unused-ffmpeg"),
        ffprobe_executable=str(ffprobe),
    )
    reserved, fresh = runtime.operations.reserve(
        operation_id=operation_id,
        owner_id="vme-owner",
        idempotency_key=operation_id + "-idempotency",
        request_sha256="1" * 64,
        selector={"kind": "current"},
        project_sha256="2" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=input_ids,
        dependency_artifact_ids=dependency_ids,
        estimated_working_bytes=1,
    )
    assert fresh is True
    planned = runtime.operations.record_plan(reserved, _FINISHED_ENCODE_PLAN)
    runtime._acquire_input_references(planned)
    output, work = runtime._temporary_paths(operation_id)
    output.write_bytes(b"recoverable output")
    return runtime, artifacts, runner, planned, output, work


def test_render_operation_replay_binds_media_and_dependency_identities(
    tmp_path: Path,
):
    runtime, _artifacts, _saved = _text_render_runtime(
        tmp_path, owner_instance_id="vme-dependency-replay-test"
    )
    common = {
        "operation_id": "vme-dependency-replay-operation",
        "owner_id": "vme-owner",
        "idempotency_key": "vme-dependency-replay-idempotency",
        "request_sha256": "1" * 64,
        "selector": {"kind": "current"},
        "project_sha256": "2" * 64,
        "project_revision": 0,
        "project_change_token": "change-token",
        "input_artifact_ids": ("sha256:" + "3" * 64,),
        "dependency_artifact_ids": (
            "sha256:" + "3" * 64,
            "sha256:" + "4" * 64,
        ),
        "estimated_working_bytes": 1,
    }

    first, fresh = runtime.operations.reserve(**common)
    assert fresh is True
    replay, fresh = runtime.operations.reserve(**common)
    assert fresh is False
    assert replay == first
    assert runtime.operations.project(first)["dependency_artifact_ids"] == list(
        common["dependency_artifact_ids"]
    )

    changed = dict(common)
    changed["dependency_artifact_ids"] = (
        "sha256:" + "3" * 64,
        "sha256:" + "5" * 64,
    )
    with pytest.raises(VmeRenderConflict, match="different immutable render input"):
        runtime.operations.reserve(**changed)


def test_vme_render_binding_compiles_persisted_project_runs_h2_and_imports_cas(
    tmp_path: Path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    image = artifacts.put_bytes(b"fake-png", media_type="image/png", producer="test")
    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    project = empty_vme_project()
    project["output"].update(
        width=320, height=180, fps=24, filename="production.mp4", threads=1
    )
    project["media_bin"] = [
        {
            "media_id": "visual-one",
            "artifact_id": image.artifact_id,
            "media_type": image.media_type,
            "size_bytes": image.size_bytes,
            "sha256": image.sha256,
        },
        {
            "media_id": "unused-library-item",
            "artifact_id": "sha256:" + "f" * 64,
            "media_type": "video/mp4",
            "size_bytes": 1,
            "sha256": "f" * 64,
        },
        {
            "media_id": "visual-alias",
            "artifact_id": image.artifact_id,
            "media_type": image.media_type,
            "size_bytes": image.size_bytes,
            "sha256": image.sha256,
        },
    ]
    project["timeline"]["clips"] = [
        {
            "id": "clip-one",
            "type": "image",
            "track": 0,
            "media_id": "visual-one",
            "timeline_start": 0,
            "duration": 1.0,
        },
        {
            "id": "clip-alias",
            "type": "image",
            "track": 0,
            "media_id": "visual-alias",
            "timeline_start": 0,
            "duration": 1.0,
        },
    ]
    saved = projects.save_named(project, name="Production", expected_revision=0)
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "vme-application.sqlite3",
    )
    ffmpeg = tmp_path / "ffmpeg"
    ffprobe = tmp_path / "ffprobe"
    ffmpeg.write_bytes(b"fake executable")
    ffprobe.write_bytes(b"fake executable")
    runner = _FakeH2Runner(tmp_path / "native-logs")
    runtime = VmeProjectRenderRuntime(
        authority.load,
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=runner,
        owner_instance_id="vme-render-test",
        ffmpeg_executable=str(ffmpeg),
        ffprobe_executable=str(ffprobe),
    )
    binding = build_vme_render_application_service_binding(runtime)
    context = ApplicationServiceContext(
        "vme-render-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:render",)),
    )
    verify_calls: list[str] = []
    original_verify = artifacts.verify

    def counted_verify(artifact_id, *args, **kwargs):
        verify_calls.append(artifact_id)
        return original_verify(artifact_id, *args, **kwargs)

    monkeypatch.setattr(artifacts, "verify", counted_verify)

    analyzed = binding.handler(
        context,
        {
            "action": "analyze",
            "project": {"kind": "named", "name": "Production"},
            "expected_revision": saved["revision"],
        },
    )
    assert analyzed["execution_ready"] is True
    assert analyzed["starts_process"] is False
    assert analyzed["input_artifact_ids"] == (image.artifact_id,)
    assert len(analyzed["inputs"]) == 2
    assert "project_document" not in analyzed
    temporary_output, _temporary_work = runtime._temporary_paths("vme-render-one")
    original_unlink = Path.unlink

    def refuse_completed_output_cleanup(path, *args, **kwargs):
        if path == temporary_output:
            raise PermissionError("temporary output is briefly busy")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse_completed_output_cleanup)

    accepted = binding.handler(
        context,
        {
            "action": "submit",
            "project": {"kind": "named", "name": "Production"},
            "expected_revision": saved["revision"],
            "operation_id": "vme-render-one",
            "idempotency_key": "vme-render-one-idempotency",
        },
    )["operation"]

    assert accepted["state"] == "reserved"
    assert accepted["execution_phase"] == "queued"
    rendered = _wait_terminal(runtime, "vme-render-one")
    assert rendered["state"] == "completed"
    assert rendered["plan_descriptor"]["executes_ffmpeg"] is True
    assert rendered["plan_descriptor"]["h2_governed"] is True
    assert rendered["result"]["technical_validation"]["valid"] is True
    # Source238: the measured facts reach the result the model reads.
    assert rendered["result"]["output_facts"] == {
        "measured_by": "ffprobe", "duration_seconds": 1.0, "video_stream_count": 1, "audio_stream_count": 1,
        "width": 320, "height": 180, "audio_channels": 2, "audio_sample_rate_hz": 48000,
        "size_bytes": len(b"fake-contained-mp4"), "audio_silence": "not_measured"}
    output_id = rendered["result"]["output_artifact"]["artifact_id"]
    assert b"".join(artifacts.iter_range(output_id)) == b"fake-contained-mp4"
    assert runner.render_graph is not None and "overlay=" in runner.render_graph
    assert len(runner.calls) == 3
    assert verify_calls.count(image.artifact_id) == 3
    assert all(artifacts.references(item) for item in rendered["artifact_ids"])
    operation_document = runtime.operations.store.load(
        "vme-render:vme-render-one"
    ).document
    schema = json.loads(
        (ROOT / "contracts/product/vme-render-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(
        json.loads(json.dumps(dict(operation_document)))
    )

    replay = binding.handler(
        context,
        {
            "action": "submit",
            "project": {"kind": "named", "name": "Production"},
            "expected_revision": saved["revision"],
            "operation_id": "vme-render-one",
            "idempotency_key": "vme-render-one-idempotency",
        },
    )["operation"]
    assert replay == rendered
    assert len(runner.calls) == 3
    assert runtime._active == {}
    assert temporary_output.is_file()
    original_unlink(temporary_output)
    assert runtime.shutdown()["clean"] is True


def test_render_execution_retains_verified_speech_sidecars_as_dependencies(tmp_path: Path, monkeypatch):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    audio = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVE", media_type="audio/wav",
        producer="agent-rocko.tts", metadata={"artifact_kind": "audio"},
    )
    srt = artifacts.put_bytes(
        b"1\n00:00:00,000 --> 00:00:01,000\nHello\n",
        media_type="application/x-subrip", producer="agent-rocko.tts",
        parent_artifact_ids=(audio.artifact_id,),
        metadata={"artifact_kind": "captions"},
    )
    timing = artifacts.put_bytes(
        b'{"words":[]}', media_type="application/json",
        producer="agent-rocko.tts", parent_artifact_ids=(audio.artifact_id,),
        metadata={"artifact_kind": "timing"},
    )
    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    project = empty_vme_project()
    project["output"].update(width=320, height=180, fps=24, threads=1)
    project["media_bin"] = [{
        "media_id": "speech", "artifact_id": audio.artifact_id,
        "media_type": audio.media_type, "size_bytes": audio.size_bytes,
        "sha256": audio.sha256,
    }]
    project["timeline"]["clips"] = [
        {"id": "title", "type": "text", "track": 2,
         "timeline_start": 0, "duration": 1, "text": "Speech test"},
        {"id": "speech-clip", "type": "audio", "track": 1,
         "media_id": "speech", "timeline_start": 0, "duration": 1,
         "sidecars": {"srt": srt.artifact_id, "timing": timing.artifact_id}},
    ]
    saved = projects.save_named(project, name="Speech", expected_revision=0)
    authority = VmeApplicationAuthority(
        projects, artifacts, tmp_path / "vme-application.sqlite3",
    )
    ffmpeg = tmp_path / "ffmpeg"
    ffprobe = tmp_path / "ffprobe"
    ffmpeg.write_bytes(b"fake executable")
    ffprobe.write_bytes(b"fake executable")
    runner = _FakeH2Runner(tmp_path / "native-logs")
    runtime = VmeProjectRenderRuntime(
        authority.load, artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=runner, owner_instance_id="vme-speech-sidecar-test",
        ffmpeg_executable=str(ffmpeg), ffprobe_executable=str(ffprobe),
    )
    errors = []
    original_execute = runtime._execute

    def capture_failure(*args, **kwargs):
        try:
            return original_execute(*args, **kwargs)
        except Exception as error:
            errors.append(repr(error))
            raise

    monkeypatch.setattr(runtime, "_execute", capture_failure)
    selector = {"kind": "named", "name": "Speech"}
    analysis = runtime.analyze(
        selector, expected_revision=saved["revision"], expected_change_token=None,
    )
    expected = [audio.artifact_id, srt.artifact_id, timing.artifact_id]
    assert analysis["dependency_artifact_ids"] == tuple(expected)
    runtime.render(
        selector, expected_revision=saved["revision"],
        expected_change_token=None, operation_id="vme-speech-sidecar-render",
        owner_id="vme-owner", idempotency_key="vme-speech-sidecar-render",
    )
    rendered = _wait_terminal(runtime, "vme-speech-sidecar-render")
    assert rendered["state"] == "completed", errors
    assert rendered["result"]["dependency_artifact_ids"] == expected
    assert rendered["result"]["input_artifact_ids"] == [audio.artifact_id]
    assert len(runner.calls) == 3
    assert runtime.shutdown()["clean"] is True


def test_vme_render_binding_runs_text_only_project_without_input_probe(
    tmp_path: Path,
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    project = empty_vme_project()
    project["output"].update(
        width=320, height=180, fps=24, filename="title.mp4", threads=1
    )
    project["timeline"]["clips"] = [
        {
            "id": "title-only",
            "type": "text",
            "track": 2,
            "timeline_start": 0,
            "duration": 1.0,
            "text": "Agent Rocko",
        }
    ]
    saved = projects.save_named(project, name="Title", expected_revision=0)
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "vme-application.sqlite3",
    )
    ffmpeg = tmp_path / "ffmpeg"
    ffprobe = tmp_path / "ffprobe"
    ffmpeg.write_bytes(b"fake executable")
    ffprobe.write_bytes(b"fake executable")
    runner = _FakeH2Runner(tmp_path / "native-logs")
    runtime = VmeProjectRenderRuntime(
        authority.load,
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=runner,
        owner_instance_id="vme-render-text-test",
        ffmpeg_executable=str(ffmpeg),
        ffprobe_executable=str(ffprobe),
    )
    binding = build_vme_render_application_service_binding(runtime)
    context = ApplicationServiceContext(
        "vme-render-text-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:render",)),
    )

    analyzed = binding.handler(
        context,
        {
            "action": "analyze",
            "project": {"kind": "named", "name": "Title"},
            "expected_revision": saved["revision"],
        },
    )
    assert analyzed["execution_ready"] is True
    assert analyzed["inputs"] == []
    assert analyzed["input_artifact_ids"] == ()

    accepted = binding.handler(
        context,
        {
            "action": "submit",
            "project": {"kind": "named", "name": "Title"},
            "expected_revision": saved["revision"],
            "operation_id": "vme-render-text-only",
            "idempotency_key": "vme-render-text-only-idempotency",
        },
    )["operation"]

    assert accepted["execution_phase"] == "queued"
    rendered = _wait_terminal(runtime, "vme-render-text-only")
    assert rendered["state"] == "completed"
    assert runner.render_graph is not None and "drawtext=" in runner.render_graph
    assert len(runner.calls) == 2
    assert "-i" not in runner.calls[0]
    assert not tuple(artifacts.temporary_root.glob("vme-render-*.work"))
    assert runtime.shutdown()["clean"] is True


def test_identical_render_bytes_keep_original_artifact_and_new_operation_lineage(tmp_path):
    runtime, artifacts, saved = _text_render_runtime(tmp_path, owner_instance_id="duplicate-output-test")
    try:
        outputs = []
        for number in (1, 2):
            operation_id = f"duplicate-render-{number}"
            runtime.render({"kind": "named", "name": "Title"}, expected_revision=saved["revision"],
                expected_change_token=None, operation_id=operation_id, owner_id="vme-owner",
                idempotency_key=operation_id)
            completed = _wait_terminal(runtime, operation_id)
            assert completed["state"] == "completed", completed
            outputs.append(completed["result"])
        first, second = outputs
        assert first["output_artifact"] == second["output_artifact"]
        assert second["output_artifact"]["operation_id"] == "duplicate-render-1"
        assert first["processing_receipt_artifact_id"] != second["processing_receipt_artifact_id"]
        references = artifacts.references(first["output_artifact"]["artifact_id"])
        assert {ref.owner_id for ref in references if ref.purpose == "vme.render.output"} == {
            "duplicate-render-1", "duplicate-render-2"}
        _, receipt = artifacts.resolve_verified_path(second["processing_receipt_artifact_id"])
        assert json.loads(receipt.read_bytes())["operation_id"] == "duplicate-render-2"
        assert not tuple(artifacts.temporary_root.glob("vme-render-*"))
    finally:
        assert runtime.shutdown()["clean"]


@pytest.mark.parametrize("mode", ["wrong_type", "corrupt", "cancel"])
def test_duplicate_render_reuse_rejects_incompatible_content_and_honors_cancel(tmp_path, monkeypatch, mode):
    runtime, artifacts, saved = _text_render_runtime(tmp_path, owner_instance_id="duplicate-rejection-test")
    existing = artifacts.put_bytes(b"fake-contained-mp4",
        media_type="audio/wav" if mode == "wrong_type" else "video/mp4", producer="test")
    if mode == "corrupt":
        _, blob = artifacts.resolve_verified_path(existing.artifact_id)
        blob.write_bytes(b"bad-contained-mp4!")
    if mode == "cancel":
        original_verify = artifacts.verify
        def cancel_reuse(artifact_id, **kwargs):
            runtime.cancel("duplicate-rejected", "vme-owner")
            return original_verify(artifact_id, **kwargs)
        monkeypatch.setattr(artifacts, "verify", cancel_reuse)
    try:
        runtime.render({"kind": "named", "name": "Title"}, expected_revision=saved["revision"],
            expected_change_token=None, operation_id="duplicate-rejected", owner_id="vme-owner",
            idempotency_key="duplicate-rejected")
        expected = "cancelled" if mode == "cancel" else "indeterminate"
        result = _wait_for_operation(runtime, "duplicate-rejected", lambda value: value["state"] == expected)
        _wait_idle(runtime, "duplicate-rejected")
        assert result["state"] == expected, result
        if mode != "cancel":
            assert result["execution_phase"] == "recovery_required"
            assert tuple(artifacts.temporary_root.glob("vme-render-*.mp4"))
        assert not artifacts.references(existing.artifact_id)
    finally:
        assert runtime.shutdown()["clean"]


def test_async_queue_is_bounded_replay_safe_and_detaches_request_cancellation(
    tmp_path: Path,
):
    runtime, _artifacts, saved = _text_render_runtime(
        tmp_path, owner_instance_id="vme-render-queue-test"
    )
    runner = _BlockingH2Runner(tmp_path / "blocking-native-logs")
    runtime.process_runner = runner

    def submit(operation_id: str, *, request_cancellation=None):
        return runtime.render(
            {"kind": "named", "name": "Title"},
            expected_revision=saved["revision"],
            expected_change_token=None,
            operation_id=operation_id,
            owner_id="vme-owner",
            idempotency_key=operation_id + "-idempotency",
            request_cancellation=request_cancellation,
        )

    request_cancellation = threading.Event()
    first = submit("vme-render-queue-0", request_cancellation=request_cancellation)
    assert first["execution_phase"] == "queued"
    assert runner.entered.wait(2.0)
    request_cancellation.set()

    queued = [submit(f"vme-render-queue-{index}") for index in range(1, 4)]
    assert all(operation["execution_phase"] == "queued" for operation in queued)
    replay = submit("vme-render-queue-1")
    assert replay == queued[0]
    with runtime._condition:
        assert len(runtime._active) == 1
        assert len(runtime._queued) == 3

    binding = build_vme_render_application_service_binding(runtime)
    context = ApplicationServiceContext(
        "vme-render-capacity-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:render",)),
    )
    capabilities = binding.handler(context, {"action": "capabilities"})
    assert capabilities["asynchronous_submit"] is True
    assert capabilities["poll_action"] == "operation"
    with pytest.raises(ApplicationServiceError) as rejected:
        binding.handler(
            context,
            {
                "action": "submit",
                "project": {"kind": "named", "name": "Title"},
                "expected_revision": saved["revision"],
                "operation_id": "vme-render-queue-4",
                "idempotency_key": "vme-render-queue-4-idempotency",
            },
        )
    assert rejected.value.code == "vme.render_capacity_reached"
    assert rejected.value.status == 429
    rejected_operation = runtime.operation("vme-render-queue-4", "vme-owner")
    assert rejected_operation["state"] == "failed"
    assert rejected_operation["failure_code"] == "vme.render.queue_capacity_exceeded"

    cancelled = runtime.cancel("vme-render-queue-1", "vme-owner")
    assert cancelled["state"] == "cancelled"
    assert cancelled["failure_code"] == "vme.render.cancelled_before_start"
    replacement = submit("vme-render-queue-5")
    assert replacement["execution_phase"] == "queued"
    with runtime._condition:
        assert len(runtime._queued) == 3
        assert len(runtime._queue) == 3
    runner.release.set()

    for operation_id in (
        "vme-render-queue-0",
        "vme-render-queue-2",
        "vme-render-queue-3",
        "vme-render-queue-5",
    ):
        assert _wait_terminal(runtime, operation_id)["state"] == "completed"
    assert len(runner.calls) == 8
    assert runtime.shutdown()["clean"] is True


def test_shutdown_cancels_running_and_queued_work_and_joins_worker(tmp_path: Path):
    runtime, _artifacts, saved = _text_render_runtime(
        tmp_path, owner_instance_id="vme-render-shutdown-test"
    )
    runner = _BlockingH2Runner(tmp_path / "shutdown-native-logs")
    runtime.process_runner = runner

    common = {
        "selector": {"kind": "named", "name": "Title"},
        "expected_revision": saved["revision"],
        "expected_change_token": None,
        "owner_id": "vme-owner",
    }
    runtime.render(
        **common,
        operation_id="vme-render-shutdown-running",
        idempotency_key="vme-render-shutdown-running-idempotency",
    )
    assert runner.entered.wait(2.0)
    runtime.render(
        **common,
        operation_id="vme-render-shutdown-queued",
        idempotency_key="vme-render-shutdown-queued-idempotency",
    )

    participant = VmeRenderShutdownParticipant(runtime, timeout_seconds=2.0)
    assert participant.participant_id < "resource-creative-activities"
    assert participant.participant_id < "resources-finalizer"
    receipt = participant.stop()

    assert receipt["clean"] is True
    assert receipt["worker_alive"] is False
    assert receipt["queued_cancelled_operation_ids"] == [
        "vme-render-shutdown-queued"
    ]
    assert receipt["cancellation_requested_operation_ids"] == [
        "vme-render-shutdown-running"
    ]
    assert runner.cancelled.is_set()
    assert runtime.operation("vme-render-shutdown-running", "vme-owner")[
        "state"
    ] == "cancelled"
    assert runtime.operation("vme-render-shutdown-queued", "vme-owner")[
        "state"
    ] == "cancelled"


def test_restart_reconciliation_never_rerenders_abandoned_operations(tmp_path: Path):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    store_path = tmp_path / "vme-render.sqlite3"

    def runtime(instance_id: str):
        return VmeProjectRenderRuntime(
            lambda _selector: {},
            artifacts,
            DurableJobDocumentStore(store_path),
            process_runner=None,
            owner_instance_id=instance_id,
            ffmpeg_executable=str(tmp_path / "missing-ffmpeg"),
            ffprobe_executable=str(tmp_path / "missing-ffprobe"),
        )

    before_restart = runtime("vme-render-before-restart")
    queued, fresh = before_restart.operations.reserve(
        operation_id="vme-render-abandoned-queued",
        owner_id="vme-owner",
        idempotency_key="vme-render-abandoned-queued-idempotency",
        request_sha256="1" * 64,
        selector={"kind": "current"},
        project_sha256="2" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    before_restart.operations.mark_execution_phase(
        queued, "queued"
    )

    after_queued_restart = runtime("vme-render-after-queued-restart")
    queued_projection = after_queued_restart.operation(
        "vme-render-abandoned-queued", "vme-owner"
    )
    assert queued_projection["state"] == "cancelled"
    assert queued_projection["failure_code"] == "vme.render.restart_before_execution"

    running, fresh = after_queued_restart.operations.reserve(
        operation_id="vme-render-abandoned-running",
        owner_id="vme-owner",
        idempotency_key="vme-render-abandoned-running-idempotency",
        request_sha256="3" * 64,
        selector={"kind": "current"},
        project_sha256="4" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    queued_running = after_queued_restart.operations.mark_execution_phase(
        running, "queued"
    )
    after_queued_restart.operations.mark_execution_phase(
        queued_running,
        "running",
    )
    output, _work = after_queued_restart._temporary_paths(
        "vme-render-abandoned-running"
    )
    output.write_bytes(b"recoverable-output")

    after_running_restart = runtime("vme-render-after-running-restart")
    running_projection = after_running_restart.operation(
        "vme-render-abandoned-running", "vme-owner"
    )
    assert running_projection["state"] == "indeterminate"
    assert running_projection["execution_phase"] == "recovery_required"
    assert running_projection["failure_code"] == (
        "vme.render.restart_recovery_required"
    )
    assert output.read_bytes() == b"recoverable-output"
    assert before_restart._worker is None
    assert after_queued_restart._worker is None
    assert after_running_restart._worker is None
    assert before_restart.shutdown()["clean"] is True
    assert after_queued_restart.shutdown()["clean"] is True
    assert after_running_restart.shutdown()["clean"] is True


@pytest.mark.parametrize(
    ("stop_reason", "expected_code", "expected_status"),
    (
        ("cancelled", "vme.request_cancelled", 409),
        ("deadline", "vme.deadline_exceeded", 408),
    ),
)
def test_standalone_analysis_propagates_context_stop_with_typed_error(
    tmp_path: Path,
    monkeypatch,
    stop_reason: str,
    expected_code: str,
    expected_status: int,
):
    runtime, _artifacts, saved = _text_render_runtime(
        tmp_path, owner_instance_id="vme-render-analyze-stop-test"
    )
    cancel_event = threading.Event()
    deadline = None
    if stop_reason == "cancelled":
        cancel_event.set()
    else:
        deadline = time.monotonic_ns() - 1
    context = ApplicationServiceContext(
        "vme-render-analyze-stop-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:render",)),
        deadline_monotonic_ns=deadline,
        cancel_event=cancel_event,
    )
    callback_observed = False

    def stopped_analysis(*_args, cancel_check, **_kwargs):
        nonlocal callback_observed
        callback_observed = True
        assert cancel_check() is True
        raise VmeRenderRuntimeError("analysis stopped at the request boundary")

    monkeypatch.setattr(runtime, "analyze", stopped_analysis)
    binding = build_vme_render_application_service_binding(runtime)

    with pytest.raises(ApplicationServiceError) as stopped:
        binding.handler(
            context,
            {
                "action": "analyze",
                "project": {"kind": "named", "name": "Title"},
                "expected_revision": saved["revision"],
            },
        )

    assert callback_observed is True
    assert stopped.value.code == expected_code
    assert stopped.value.status == expected_status


def test_render_cancellation_propagates_through_cas_persistence(
    tmp_path: Path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    project = empty_vme_project()
    project["output"].update(
        width=320, height=180, fps=24, filename="title.mp4", threads=1
    )
    project["timeline"]["clips"] = [
        {
            "id": "title-only",
            "type": "text",
            "track": 2,
            "timeline_start": 0,
            "duration": 1.0,
            "text": "Agent Rocko",
        }
    ]
    saved = projects.save_named(project, name="Title", expected_revision=0)
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "vme-application.sqlite3",
    )
    ffmpeg = tmp_path / "ffmpeg"
    ffprobe = tmp_path / "ffprobe"
    ffmpeg.write_bytes(b"fake executable")
    ffprobe.write_bytes(b"fake executable")
    runtime = VmeProjectRenderRuntime(
        authority.load,
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=_FakeH2Runner(tmp_path / "native-logs"),
        owner_instance_id="vme-render-cas-cancel-test",
        ffmpeg_executable=str(ffmpeg),
        ffprobe_executable=str(ffprobe),
    )
    cancellation = threading.Event()
    original_put_file = artifacts.put_file

    def cancel_at_cas(source, **kwargs):
        cancel_check = kwargs.get("cancel_check")
        assert callable(cancel_check)
        cancellation.set()
        runtime.cancel("vme-render-cas-cancel", "vme-owner")
        return original_put_file(source, **kwargs)

    monkeypatch.setattr(artifacts, "put_file", cancel_at_cas)

    accepted = runtime.render(
        {"kind": "named", "name": "Title"},
        expected_revision=saved["revision"],
        expected_change_token=None,
        operation_id="vme-render-cas-cancel",
        owner_id="vme-owner",
        idempotency_key="vme-render-cas-cancel-idempotency",
    )
    assert accepted["execution_phase"] == "queued"
    assert _wait_terminal(runtime, "vme-render-cas-cancel")["state"] == "cancelled"
    assert runtime._active == {}
    assert not tuple(artifacts.temporary_root.glob("vme-render-*"))
    assert runtime.shutdown()["clean"] is True


def test_output_cas_commit_fences_late_cancellation_and_completes(
    tmp_path: Path, monkeypatch
):
    runtime, artifacts, saved = _text_render_runtime(
        tmp_path, owner_instance_id="vme-render-post-commit-cancel-test"
    )
    cancellation = threading.Event()
    original_put_file = artifacts.put_file

    def cancel_after_output_commit(source, **kwargs):
        manifest = original_put_file(source, **kwargs)
        cancellation.set()
        runtime.cancel("vme-render-post-commit-cancel", "vme-owner")
        return manifest

    monkeypatch.setattr(artifacts, "put_file", cancel_after_output_commit)

    accepted = runtime.render(
        {"kind": "named", "name": "Title"},
        expected_revision=saved["revision"],
        expected_change_token=None,
        operation_id="vme-render-post-commit-cancel",
        owner_id="vme-owner",
        idempotency_key="vme-render-post-commit-cancel-idempotency",
    )

    assert accepted["execution_phase"] == "queued"
    rendered = _wait_terminal(runtime, "vme-render-post-commit-cancel")
    assert cancellation.is_set()
    assert rendered["state"] == "completed"
    assert rendered["result"]["output_artifact"]["artifact_id"].startswith("sha256:")
    assert runtime._active == {}
    assert not tuple(artifacts.temporary_root.glob("vme-render-*"))
    assert runtime.shutdown()["clean"] is True


def test_post_output_cas_failure_is_indeterminate_even_when_cancelled(
    tmp_path: Path, monkeypatch
):
    runtime, artifacts, saved = _text_render_runtime(
        tmp_path, owner_instance_id="vme-render-post-commit-failure-test"
    )
    cancellation = threading.Event()
    original_put_file = artifacts.put_file

    def commit_output_then_cancel(source, **kwargs):
        manifest = original_put_file(source, **kwargs)
        cancellation.set()
        runtime.cancel("vme-render-post-commit-failure", "vme-owner")
        return manifest

    def fail_receipt_commit(*_args, **_kwargs):
        raise RuntimeError("simulated post-output-CAS receipt failure")

    monkeypatch.setattr(artifacts, "put_file", commit_output_then_cancel)
    monkeypatch.setattr(artifacts, "put_bytes", fail_receipt_commit)

    accepted = runtime.render(
        {"kind": "named", "name": "Title"},
        expected_revision=saved["revision"],
        expected_change_token=None,
        operation_id="vme-render-post-commit-failure",
        owner_id="vme-owner",
        idempotency_key="vme-render-post-commit-failure-idempotency",
    )
    assert accepted["execution_phase"] == "queued"
    operation = _wait_for_operation(
        runtime,
        "vme-render-post-commit-failure",
        lambda value: value["state"] == "indeterminate"
        and value["failure_code"] == "vme.render.persistence_indeterminate",
    )
    _wait_idle(runtime, "vme-render-post-commit-failure")
    assert operation["state"] == "indeterminate"
    assert operation["failure_code"] == "vme.render.persistence_indeterminate"
    output, _work = runtime._temporary_paths("vme-render-post-commit-failure")
    assert output.read_bytes() == b"fake-contained-mp4"
    assert runtime._active == {}
    assert runtime.shutdown()["clean"] is True


def test_terminal_state_record_failure_is_durably_observed_without_process(
    tmp_path: Path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operation_store = DurableJobDocumentStore(tmp_path / "vme-render.sqlite3")
    operation_log = OperationDebugLog(tmp_path / "logs")
    runtime = VmeProjectRenderRuntime(
        lambda _selector: {},
        artifacts,
        operation_store,
        process_runner=None,
        owner_instance_id="vme-render-terminal-record-test",
        operation_log=operation_log,
        ffmpeg_executable=str(tmp_path / "missing-ffmpeg"),
        ffprobe_executable=str(tmp_path / "missing-ffprobe"),
    )
    classified, fresh = runtime.operations.reserve(
        operation_id="vme-render-preparation-classification",
        owner_id="vme-owner",
        idempotency_key="vme-render-preparation-classification-key",
        request_sha256="3" * 64,
        selector={"kind": "current"},
        project_sha256="4" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    with pytest.raises(VmeRenderRuntimeError, match="runtime is unavailable"):
        runtime._execute(
            classified,
            empty_vme_project(),
            request_cancellation=None,
            deadline_monotonic_ns=None,
        )
    assert runtime.operation("vme-render-preparation-classification", "vme-owner")[
        "failure_code"
    ] == "vme.render.preparation_failed"
    reserved, fresh = runtime.operations.reserve(
        operation_id="vme-render-terminal-record",
        owner_id="vme-owner",
        idempotency_key="vme-render-terminal-record-idempotency",
        request_sha256="1" * 64,
        selector={"kind": "current"},
        project_sha256="2" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    transition_calls = 0

    def fail_terminal_transition(*_args, **_kwargs):
        nonlocal transition_calls
        transition_calls += 1
        raise RuntimeError(
            "private transition content Bearer hidden-secret C:\\private\\media.mp4"
        )

    monkeypatch.setattr(runtime.operations, "transition", fail_terminal_transition)

    with pytest.raises(VmeRenderRuntimeError) as raised:
        runtime._execute(
            reserved,
            empty_vme_project(),
            request_cancellation=None,
            deadline_monotonic_ns=None,
        )

    assert "runtime is unavailable" in str(raised.value)
    assert transition_calls == 1
    assert any(
        "terminal-state recording failed during transition (RuntimeError)" in note
        for note in raised.value.__notes__
    )
    assert operation_store.load(reserved.document_id).document["state"] == "reserved"
    assert runtime._active == {}
    assert not tuple(artifacts.temporary_root.glob("vme-render-*"))

    terminal_events = tuple(
        event
        for event in operation_log.tail(limit=10)
        if event["event_type"] == "vme.render.terminal_state_record_failed"
    )
    assert len(terminal_events) == 1
    event = terminal_events[0]
    assert event["level"] == "CRITICAL"
    assert event["outcome"] == "indeterminate"
    assert event["correlation"] == {
        "operation_id": "vme-render-terminal-record",
        "capability_id": "vme.render",
    }
    assert event["details"] == {
        "execution_stage": "preflight",
        "recording_phase": "transition",
        "requested_terminal_state": "failed",
        "requested_failure_code": "vme.render.preparation_failed",
        "primary_error_type": "VmeRenderRuntimeError",
        "recording_error_type": "RuntimeError",
        "operation_state_uncertain": True,
        "original_failure_preserved": True,
    }
    raw_log = operation_log.path.read_text(encoding="utf-8")
    assert "hidden-secret" not in raw_log
    assert "private\\media.mp4" not in raw_log


def test_cleanup_failure_preserves_render_error_and_releases_active_entry(
    tmp_path: Path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operation_log = OperationDebugLog(tmp_path / "logs")
    runtime = VmeProjectRenderRuntime(
        lambda _selector: {},
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=None,
        owner_instance_id="vme-render-cleanup-test",
        operation_log=operation_log,
        ffmpeg_executable=str(tmp_path / "missing-ffmpeg"),
        ffprobe_executable=str(tmp_path / "missing-ffprobe"),
    )
    reserved, fresh = runtime.operations.reserve(
        operation_id="vme-render-cleanup-failure",
        owner_id="vme-owner",
        idempotency_key="vme-render-cleanup-failure-idempotency",
        request_sha256="1" * 64,
        selector={"kind": "current"},
        project_sha256="2" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    output, _work = runtime._temporary_paths("vme-render-cleanup-failure")
    original_unlink = Path.unlink

    def fail_exact_output(path, *args, **kwargs):
        if path == output:
            raise PermissionError("private cleanup path must not be logged")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_exact_output)

    with pytest.raises(VmeRenderRuntimeError) as raised:
        runtime._execute(
            reserved,
            empty_vme_project(),
            request_cancellation=None,
            deadline_monotonic_ns=None,
        )

    assert "runtime is unavailable" in str(raised.value)
    assert any(
        "cleanup also failed for temporary_output (PermissionError)" in note
        for note in raised.value.__notes__
    )
    assert runtime._active == {}
    cleanup_events = operation_log.tail(limit=5, event_type="vme.render.cleanup_failed")
    assert len(cleanup_events) == 1
    assert cleanup_events[0]["details"]["cleanup_target"] == "temporary_output"
    assert cleanup_events[0]["details"]["error_type"] == "PermissionError"
    raw_log = operation_log.path.read_text(encoding="utf-8")
    assert "private cleanup path" not in raw_log


def test_stale_reservations_cannot_acquire_execute_or_recovery_ownership(
    tmp_path: Path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    runtime = VmeProjectRenderRuntime(
        lambda _selector: {},
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=None,
        owner_instance_id="vme-render-stale-reservation-test",
        ffmpeg_executable=str(tmp_path / "missing-ffmpeg"),
        ffprobe_executable=str(tmp_path / "missing-ffprobe"),
    )
    reserved, fresh = runtime.operations.reserve(
        operation_id="vme-render-stale-reservation",
        owner_id="vme-owner",
        idempotency_key="vme-render-stale-reservation-idempotency",
        request_sha256="1" * 64,
        selector={"kind": "current"},
        project_sha256="2" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    planned = runtime.operations.record_plan(reserved, {"plan_sha256": "3" * 64})

    with pytest.raises(VmeRenderConflict, match="changed before active ownership"):
        runtime._execute(
            reserved,
            empty_vme_project(),
            request_cancellation=None,
            deadline_monotonic_ns=None,
        )

    cancelled = runtime.operations.transition(
        planned,
        "cancelled",
        failure_code="vme.render.cancelled_while_inactive",
    )
    executed = runtime._execute(
        planned,
        empty_vme_project(),
        request_cancellation=None,
        deadline_monotonic_ns=None,
    )
    assert executed["state"] == "cancelled"
    assert executed["revision"] == cancelled.revision

    monkeypatch.setattr(
        runtime.operations,
        "require_owned",
        lambda _operation_id, _owner_id: planned,
    )
    recovered = runtime.recover("vme-render-stale-reservation", "vme-owner")
    assert recovered["state"] == "cancelled"
    assert recovered["revision"] == cancelled.revision
    assert runtime._active == {}
    assert not tuple(artifacts.temporary_root.glob("vme-render-*"))


def test_recovery_fences_each_probe_with_a_new_durable_attempt(
    tmp_path: Path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    ffprobe = tmp_path / "ffprobe"
    ffprobe.write_bytes(b"fake executable")
    runner = _FakeH2Runner(tmp_path / "native-logs")
    runtime = VmeProjectRenderRuntime(
        lambda _selector: {},
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=runner,
        owner_instance_id="vme-render-recovery-test",
        ffmpeg_executable=str(tmp_path / "unused-ffmpeg"),
        ffprobe_executable=str(ffprobe),
    )
    reserved, fresh = runtime.operations.reserve(
        operation_id="vme-render-recovery-fence",
        owner_id="vme-owner",
        idempotency_key="vme-render-recovery-fence-idempotency",
        request_sha256="1" * 64,
        selector={"kind": "current"},
        project_sha256="2" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    runtime.operations.record_plan(reserved, _FINISHED_ENCODE_PLAN)
    output, _work = runtime._temporary_paths("vme-render-recovery-fence")
    output.write_bytes(b"recoverable output")
    cancellation_values = []

    def fail_after_probe(*_args, cancellation, **_kwargs):
        cancellation_values.append(cancellation)
        raise RuntimeError("simulated persistence interruption")

    monkeypatch.setattr(runtime, "_persist", fail_after_probe)

    for expected_attempt in range(1, 3):
        accepted = runtime.recover("vme-render-recovery-fence", "vme-owner")
        assert accepted["execution_phase"] == "recovery_queued"
        _wait_for_operation(
            runtime,
            "vme-render-recovery-fence",
            lambda value: value["execution_phase"] == "recovery_required"
            and value["recovery_attempt"] == expected_attempt,
        )
        _wait_idle(runtime, "vme-render-recovery-fence")

    request_ids = [request.request_id for request in runner.requests]
    assert len(request_ids) == 2
    assert len(set(request_ids)) == 2
    assert all(value.is_set() is False for value in cancellation_values)
    operation = runtime.operation("vme-render-recovery-fence", "vme-owner")
    assert operation["state"] == "indeterminate"
    assert operation["failure_code"] == (
        "vme.render.recovery_persistence_indeterminate"
    )
    assert operation["recovery_attempt"] == 2
    assert output.read_bytes() == b"recoverable output"
    assert runtime._active == {}
    assert runtime.shutdown()["clean"] is True


def test_recovery_completion_releases_input_holds_and_keeps_output_and_receipt(tmp_path: Path):
    operation_id = "vme-render-recovery-input-holds"
    runtime, artifacts, _runner, planned, _output, _work = _recoverable_runtime(
        tmp_path, operation_id=operation_id, with_inputs=True
    )
    input_refs = [
        _input_reference_id(operation_id, artifact_id)
        for artifact_id in planned.document["dependency_artifact_ids"]
    ]
    try:
        assert len(input_refs) == 2
        assert all(artifacts.get_reference(reference_id) is not None for reference_id in input_refs)
        accepted = runtime.recover(operation_id, "vme-owner")
        assert accepted["execution_phase"] == "recovery_queued"
        completed = _wait_terminal(runtime, operation_id)
        assert completed["state"] == "completed"
        assert all(artifacts.get_reference(reference_id) is None for reference_id in input_refs)
        result = completed["result"]
        for artifact_id, purpose in (
            (result["output_artifact"]["artifact_id"], "vme.render.output"),
            (result["processing_receipt_artifact_id"], "vme.render.receipt"),
        ):
            [reference] = artifacts.references(artifact_id)
            assert reference.reference_id.startswith("vme-render:")
            assert reference.purpose == purpose
            assert reference.owner_id == operation_id
    finally:
        assert runtime.shutdown()["clean"] is True


def test_recovery_probe_cancellation_is_durable_and_discards_output(
    tmp_path: Path, monkeypatch
):
    operation_id = "vme-render-recovery-probe-cancel"
    runtime, artifacts, _runner, planned, output, _work = _recoverable_runtime(
        tmp_path, operation_id=operation_id, with_inputs=True
    )
    cancellation = threading.Event()

    def cancel_during_probe(*_args, **_kwargs):
        cancellation.set()
        runtime.cancel(operation_id, "vme-owner")
        raise VmeRenderRuntimeError("simulated cancelled recovery probe")

    monkeypatch.setattr(runtime, "_probe", cancel_during_probe)
    input_refs = [
        _input_reference_id(operation_id, artifact_id)
        for artifact_id in planned.document["dependency_artifact_ids"]
    ]
    assert all(artifacts.get_reference(reference_id) is not None for reference_id in input_refs)

    accepted = runtime.recover(operation_id, "vme-owner")
    assert accepted["execution_phase"] == "recovery_queued"
    operation = _wait_terminal(runtime, operation_id)
    assert operation["state"] == "cancelled"
    assert operation["failure_code"] == "vme.render.recovery_cancelled"
    assert all(artifacts.get_reference(reference_id) is None for reference_id in input_refs)
    assert not output.exists()
    assert runtime._active == {}
    assert runtime.shutdown()["clean"] is True


def test_recovery_pre_output_cas_cancellation_is_durable_and_discards_output(
    tmp_path: Path, monkeypatch
):
    operation_id = "vme-render-recovery-persist-cancel"
    runtime, artifacts, _runner, _planned, output, _work = _recoverable_runtime(
        tmp_path, operation_id=operation_id
    )
    cancellation = threading.Event()
    original_put_file = artifacts.put_file

    def cancel_before_output_commit(source, **kwargs):
        cancellation.set()
        runtime.cancel(operation_id, "vme-owner")
        return original_put_file(source, **kwargs)

    monkeypatch.setattr(artifacts, "put_file", cancel_before_output_commit)

    accepted = runtime.recover(operation_id, "vme-owner")
    assert accepted["execution_phase"] == "recovery_queued"
    operation = _wait_terminal(runtime, operation_id)
    assert operation["state"] == "cancelled"
    assert operation["failure_code"] == "vme.render.recovery_cancelled"
    assert not output.exists()
    assert runtime._active == {}
    assert runtime.shutdown()["clean"] is True


def test_recovery_post_output_cas_failure_is_indeterminate_and_preserves_output(
    tmp_path: Path, monkeypatch
):
    operation_id = "vme-render-recovery-post-commit-failure"
    runtime, artifacts, _runner, _planned, output, _work = _recoverable_runtime(
        tmp_path, operation_id=operation_id
    )
    cancellation = threading.Event()
    original_put_file = artifacts.put_file

    def commit_output_then_cancel(source, **kwargs):
        manifest = original_put_file(source, **kwargs)
        cancellation.set()
        runtime.cancel(operation_id, "vme-owner")
        return manifest

    def fail_receipt_commit(*_args, **_kwargs):
        raise RuntimeError("simulated recovery receipt failure")

    monkeypatch.setattr(artifacts, "put_file", commit_output_then_cancel)
    monkeypatch.setattr(artifacts, "put_bytes", fail_receipt_commit)

    accepted = runtime.recover(operation_id, "vme-owner")
    assert accepted["execution_phase"] == "recovery_queued"
    operation = _wait_for_operation(
        runtime,
        operation_id,
        lambda value: value["execution_phase"] == "recovery_required"
        and value["failure_code"]
        == "vme.render.recovery_persistence_indeterminate",
    )
    _wait_idle(runtime, operation_id)
    assert operation["state"] == "indeterminate"
    assert operation["failure_code"] == (
        "vme.render.recovery_persistence_indeterminate"
    )
    assert output.read_bytes() == b"recoverable output"
    assert runtime._active == {}
    assert runtime.shutdown()["clean"] is True


def test_successful_recovery_cleanup_failure_does_not_mask_completion(
    tmp_path: Path, monkeypatch
):
    operation_id = "vme-render-recovery-cleanup"
    operation_log = OperationDebugLog(tmp_path / "logs")
    runtime, _artifacts, _runner, _planned, output, work = _recoverable_runtime(
        tmp_path,
        operation_id=operation_id,
        operation_log=operation_log,
    )
    work.mkdir()
    (work / "stale.txt").write_text("temporary", encoding="utf-8")
    original_unlink = Path.unlink

    def fail_recovery_output_cleanup(path, *args, **kwargs):
        if path == output:
            raise PermissionError("private recovery output path")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_recovery_output_cleanup)

    accepted = runtime.recover(operation_id, "vme-owner")

    assert accepted["execution_phase"] == "recovery_queued"
    recovered = _wait_terminal(runtime, operation_id)
    assert recovered["state"] == "completed"
    assert runtime.operation(operation_id, "vme-owner")["state"] == "completed"
    assert output.is_file()
    assert not work.exists()
    assert runtime._active == {}
    events = operation_log.tail(limit=5, event_type="vme.render.cleanup_failed")
    assert len(events) == 1
    assert events[0]["details"]["cleanup_target"] == "recovery_output"
    assert events[0]["details"]["error_type"] == "PermissionError"
    raw_log = operation_log.path.read_text(encoding="utf-8")
    assert "private recovery output path" not in raw_log
    assert runtime.shutdown()["clean"] is True


@pytest.mark.parametrize("plan", (
    # AR stopped during the encode: no attempt was saved.
    {"plan_sha256": "3" * 64, "duration_seconds": 1.0},
    # AR stopped during the CPU fallback: the last saved attempt is the failed GPU one.
    {**_FINISHED_ENCODE_PLAN, "encoding_attempts": [
        {"encoder": "h264_nvenc", "process": {"status": "failed", "returncode": 1}}]},
))
def test_recovery_keeps_an_output_without_a_recorded_finished_encode(tmp_path: Path, plan):
    operation_id = "vme-render-recovery-unfinished"
    runtime, artifacts, runner, planned, output, _work = _recoverable_runtime(
        tmp_path, operation_id=operation_id, with_inputs=True
    )
    runtime.operations.record_plan(planned, plan)
    try:
        runtime.recover(operation_id, "vme-owner")
        refused = _wait_for_operation(
            runtime, operation_id,
            lambda operation: operation["failure_code"] == "vme.render.output_not_recoverable",
        )
        _wait_idle(runtime, operation_id)
        assert refused["state"] == "indeterminate"
        assert refused["execution_phase"] == "recovery_required"
        assert refused["result"]["diagnostic"]["reason_code"] == "encode_completion_not_recorded"
        assert "cut short" in refused["result"]["diagnostic"]["guidance"]
        assert not refused["artifact_ids"]
        assert output.read_bytes() == b"recoverable output"
        assert runner.calls == []  # Not even probed.
        for artifact_id in planned.document["dependency_artifact_ids"]:
            assert artifacts.get_reference(_input_reference_id(operation_id, artifact_id)) is not None
    finally:
        assert runtime.shutdown()["clean"] is True


@pytest.mark.parametrize(("planned_seconds", "imported"), (
    (1.2, True),   # The kept file (probed at 1.0 s) is 0.2 s short: within the tolerance.
    (0.5, True),   # Longer than the plan: accepted.
    (3.0, False),  # 2 s short: it may be cut short.
))
def test_recovery_refuses_only_an_output_clearly_shorter_than_the_plan(
    tmp_path: Path, planned_seconds, imported
):
    operation_id = "vme-render-recovery-length"
    runtime, artifacts, runner, planned, output, _work = _recoverable_runtime(
        tmp_path, operation_id=operation_id
    )
    runtime.operations.record_plan(
        planned, {**_FINISHED_ENCODE_PLAN, "duration_seconds": planned_seconds}
    )
    try:
        runtime.recover(operation_id, "vme-owner")
        if imported:
            recovered = _wait_terminal(runtime, operation_id)
            assert recovered["state"] == "completed"
            assert recovered["result"]["output_artifact"]["artifact_id"] in recovered["artifact_ids"]
            return
        refused = _wait_for_operation(
            runtime, operation_id,
            lambda operation: operation["failure_code"] == "vme.render.output_not_recoverable",
        )
        _wait_idle(runtime, operation_id)
        assert refused["state"] == "indeterminate"
        diagnostic = refused["result"]["diagnostic"]
        assert diagnostic["reason_code"] == "output_shorter_than_plan"
        assert diagnostic["planned_duration_seconds"] == 3.0
        assert diagnostic["measured_duration_seconds"] == 1.0
        assert not refused["artifact_ids"]
        assert output.read_bytes() == b"recoverable output"
        assert len(runner.calls) == 1  # Probed once, never imported.
        assert artifacts.get("sha256:" + hashlib.sha256(b"recoverable output").hexdigest()) is None
    finally:
        assert runtime.shutdown()["clean"] is True


@pytest.mark.parametrize('media_type', ['video/mp4', 'audio/wav'])
def test_source_duration_failure_saves_repair_diagnostic_without_encoding(tmp_path, media_type):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    payload = b"RIFF\x00\x00\x00\x00WAVE" if media_type == "audio/wav" else b"short-video"
    source = artifacts.put_bytes(payload, media_type=media_type, producer="test")
    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    project = empty_vme_project()
    project["output"].update(width=320, height=180, fps=24, filename="short.mp4", threads=1)
    project["media_bin"] = [{"media_id": "short-source", "artifact_id": source.artifact_id,
        "media_type": source.media_type, "size_bytes": source.size_bytes, "sha256": source.sha256}]
    clip_type = media_type.split('/')[0]
    track = next(row['track'] for row in project['timeline']['tracks'] if row['type'] == clip_type)
    project["timeline"]["clips"] = [{"id": "overlong-clip", "type": clip_type,
        "track": track, "media_id": "short-source", "timeline_start": 0, "duration": 4.027}]
    if clip_type == 'audio':
        project['timeline']['clips'].append({'id': 'title', 'type': 'text', 'track': 2,
            'timeline_start': 0, 'duration': 4.027, 'text': 'Narrated scene'})
    saved = projects.save_named(project, name="Short source", expected_revision=0)
    authority = VmeApplicationAuthority(projects, artifacts, tmp_path / "vme-application.sqlite3")
    ffmpeg, ffprobe = tmp_path / "ffmpeg", tmp_path / "ffprobe"
    ffmpeg.write_bytes(b"fake executable")
    ffprobe.write_bytes(b"fake executable")

    class ShortRunner(_FakeH2Runner):
        def run(self, resource_request, arguments, **kwargs):
            result = super().run(resource_request, arguments, **kwargs)
            if "-show_streams" in arguments:
                log = Path(result.log_path)
                probe = json.loads(log.read_bytes())
                probe['format']['duration'] = '1.0625'
                for stream in probe['streams']:
                    stream['duration'] = '1.0625'
                log.write_text(json.dumps(probe), encoding='utf-8')
                return self._result(resource_request, result.status, log)
            return result

    runner = ShortRunner(tmp_path / "native-logs")
    runtime = VmeProjectRenderRuntime(authority.load, artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"), process_runner=runner,
        owner_instance_id="short-source-test", ffmpeg_executable=str(ffmpeg), ffprobe_executable=str(ffprobe))
    try:
        runtime.render({'kind': 'named', 'name': 'Short source'}, expected_revision=saved['revision'],
            expected_change_token=None, operation_id='short-source-render', owner_id='vme-owner',
            idempotency_key='short-source-render')
        failed = _wait_terminal(runtime, 'short-source-render')
        assert failed['state'] == 'failed'
        assert failed['failure_code'] == 'vme.render.preparation_failed'
        diagnostic = failed['result']['diagnostic']
        assert diagnostic['code'] == 'vme.render.source_duration_exceeded'
        assert diagnostic['clip_id'] == 'overlong-clip'
        assert diagnostic['required_source_seconds'] == pytest.approx(4.027)
        assert diagnostic['available_source_seconds'] == 1.0625
        assert 'output_artifact' not in failed['result'] and not failed['artifact_ids']
        assert len(runner.calls) == 1 and runner.render_graph is None
        assert str(tmp_path) not in json.dumps(failed['result'])
        document = runtime.operations.store.load('vme-render:short-source-render').document
        schema = json.loads((ROOT / 'contracts/product/vme-render-operation.schema.json').read_bytes())
        Draft202012Validator(schema).validate(json.loads(json.dumps(dict(document))))
        assert runtime.operation('short-source-render', 'vme-owner') == failed
    finally:
        assert runtime.shutdown()['clean'] is True


class _NoteLog:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)

    def failure_codes(self):
        return [row["details"]["failure"]["code"] for row in self.rows if "failure" in row.get("details", {})]


def _restart_runtime(tmp_path: Path, artifacts, *, operation_log=None, operation_directory=None):
    return VmeProjectRenderRuntime(
        lambda _selector: {},
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=None,
        owner_instance_id="vme-render-restart",
        operation_directory=operation_directory,
        operation_log=operation_log,
        ffmpeg_executable=str(tmp_path / "missing-ffmpeg"),
        ffprobe_executable=str(tmp_path / "missing-ffprobe"),
    )


def _saved_render(runtime, operation_id: str, *, phase: str = "queued", **document_changes):
    reserved, fresh = runtime.operations.reserve(
        operation_id=operation_id,
        owner_id="vme-owner",
        idempotency_key=operation_id + "-idempotency",
        request_sha256="1" * 64,
        selector={"kind": "current"},
        project_sha256="2" * 64,
        project_revision=0,
        project_change_token="change-token",
        input_artifact_ids=(),
        estimated_working_bytes=1,
    )
    assert fresh is True
    document = {**reserved.document, "execution_phase": phase, **document_changes}
    return runtime.operations.store.save(
        reserved.document_id, document, expected_revision=reserved.revision,
        command_id=operation_id + ":test-phase",
    )


def test_restart_marks_unsupported_phase_for_recovery_and_keeps_serving(tmp_path: Path):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    before = _restart_runtime(tmp_path, artifacts)
    _saved_render(before, "vme-render-unknown-step", phase="step-from-another-build")
    _saved_render(before, "vme-render-unknown-with-output", phase="step-from-another-build")
    _saved_render(before, "vme-render-plain-queued")
    output, work = before._temporary_paths("vme-render-unknown-with-output")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"finished temporary output")
    assert before.shutdown()["clean"] is True

    log = _NoteLog()
    after = _restart_runtime(tmp_path, artifacts, operation_log=log)
    try:
        unknown = after.operation("vme-render-unknown-step", "vme-owner")
        assert unknown["state"] == "indeterminate"
        assert unknown["failure_code"] == "vme.render.restart_phase_unsupported"
        assert unknown["execution_phase"] == "recovery_required"
        # The temporary output stays for recovery.
        assert output.read_bytes() == b"finished temporary output"
        # Recovery without a finished output says so.
        after.recover("vme-render-unknown-step", "vme-owner")
        recovered = _wait_for_operation(
            after, "vme-render-unknown-step",
            lambda operation: operation["failure_code"] == "vme.render.output_not_recoverable",
        )
        assert recovered["state"] == "indeterminate"
        _wait_idle(after, "vme-render-unknown-step")
        # Recovery with one needs the record of a finished encode, which a step from another
        # build does not have: the output is kept, not imported, and the record says why.
        after.recover("vme-render-unknown-with-output", "vme-owner")
        inspected = _wait_for_operation(
            after, "vme-render-unknown-with-output",
            lambda operation: operation["failure_code"] == "vme.render.output_not_recoverable",
        )
        assert inspected["state"] == "indeterminate"
        assert inspected["result"]["diagnostic"]["reason_code"] == "encode_completion_not_recorded"
        _wait_idle(after, "vme-render-unknown-with-output")
        assert output.read_bytes() == b"finished temporary output"
        queued = after.operation("vme-render-plain-queued", "vme-owner")
        assert queued["state"] == "cancelled"
        assert "vme.render.restart_phase_unsupported" in log.failure_codes()
        assert not any(b.startswith("vme.render.saved_operations") for b in after.availability()["blockers"])
        after._require_accepting()
        _saved_render(after, "vme-render-after-restart")  # New work is still admitted.
    finally:
        assert after.shutdown()["clean"] is True


def test_restart_skips_a_render_whose_reconcile_raises(tmp_path: Path, monkeypatch):
    from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
    from agent_rocko.vme_render_runtime import VmeRenderOperationAuthority

    from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry

    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    before = _restart_runtime(tmp_path, artifacts)
    _saved_render(before, "vme-render-broken-record", phase="running")
    _saved_render(before, "vme-render-good-record", phase="running")
    # Rejected by the operation listing (unsupported embedded schema version).
    unlisted = _saved_render(before, "vme-render-unlisted-record", phase="running", schema_version=99)
    # Rejected because another owner holds its operation identity.
    collided = _saved_render(before, "vme-render-collision-record", phase="running")
    # A second record that claims the registered good record's operation id.
    impostor = _saved_render(before, "vme-render-impostor-record", phase="running")
    impostor = before.operations.store.save(
        impostor.document_id, {**impostor.document, "operation_id": "vme-render-good-record"},
        expected_revision=impostor.revision, command_id="vme-render-impostor-record:claim",
    )
    assert before.shutdown()["clean"] is True
    identity = ProductOperationIdentityRegistry(tmp_path / "identity.sqlite3")
    identity.claim(
        "vme-render-collision-record",
        source_authority="foreign.render_operation",
        source_locator="foreign:vme-render-collision-record",
    )

    original = VmeRenderOperationAuthority.transition

    def transition(self, snapshot, state, **kwargs):
        if snapshot.document.get("operation_id") == "vme-render-broken-record":
            raise OSError("simulated store write failure")
        return original(self, snapshot, state, **kwargs)

    monkeypatch.setattr(VmeRenderOperationAuthority, "transition", transition)
    log = _NoteLog()
    directory = ProductOperationProjectionDirectory(identity_registry=identity)
    after = _restart_runtime(tmp_path, artifacts, operation_log=log, operation_directory=directory)
    try:
        assert after.operation("vme-render-broken-record", "vme-owner")["state"] == "reserved"
        good = after.operation("vme-render-good-record", "vme-owner")
        assert good["state"] == "indeterminate"
        assert good["failure_code"] == "vme.render.restart_recovery_required"
        assert after.operations._registered == {"vme-render-broken-record", "vme-render-good-record"}
        codes = log.failure_codes()
        assert "vme.render.restart_reconciliation_failed" in codes
        assert "job_document.saved_operation_not_listed" in codes
        # Records the restore rejected are left exactly as saved, by reconcile and by recover.
        for rejected in (unlisted, collided, impostor):
            operation_id = rejected.document_id.removeprefix("vme-render:")
            with pytest.raises(Exception):
                after.recover(operation_id, "vme-owner")
            current = after.operations.store.load(rejected.document_id)
            assert (current.revision, current.document) == (rejected.revision, rejected.document)
        assert after.operations._registered == {"vme-render-broken-record", "vme-render-good-record"}
        after._require_accepting()
    finally:
        assert after.shutdown()["clean"] is True


def test_unreadable_render_store_disables_rendering_without_stopping_start(tmp_path: Path, monkeypatch):
    import sqlite3

    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    before = _restart_runtime(tmp_path, artifacts)
    _saved_render(before, "vme-render-corrupt-row", phase="running")
    assert before.shutdown()["clean"] is True

    def unreadable(self, **_kwargs):
        raise sqlite3.DatabaseError("database disk image is malformed")

    # A page the store cannot read at all (one damaged row no longer does this; see the next test).
    monkeypatch.setattr(DurableJobDocumentStore, "enumerate_current_checked", unreadable)
    log = _NoteLog()
    after = _restart_runtime(tmp_path, artifacts, operation_log=log)
    try:
        assert "vme.render.saved_operations_unreadable" in after.availability()["blockers"]
        assert "vme.render.saved_operations_unreadable" in log.failure_codes()
        with pytest.raises(VmeRenderRuntimeError):
            after._require_accepting()
    finally:
        assert after.shutdown()["clean"] is True


def test_restart_skips_a_render_record_that_fails_its_integrity_check(tmp_path: Path, monkeypatch):
    import sqlite3

    from agent_rocko import log_failure_note
    from agent_rocko.job_document_store import JobDocumentIntegrityError
    from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory

    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    before = _restart_runtime(tmp_path, artifacts)
    _saved_render(before, "vme-render-a-good", phase="running")
    damaged = _saved_render(before, "vme-render-b-damaged", phase="running")
    _saved_render(before, "vme-render-c-good", phase="running")
    assert before.shutdown()["clean"] is True
    with sqlite3.connect(tmp_path / "vme-render.sqlite3") as connection:
        connection.execute(
            "UPDATE job_documents SET current_sha256=? WHERE document_id=?", ("0" * 64, damaged.document_id)
        )
    connection.close()

    log = _NoteLog()
    after = _restart_runtime(
        tmp_path, artifacts, operation_log=log, operation_directory=ProductOperationProjectionDirectory()
    )
    try:
        for operation_id in ("vme-render-a-good", "vme-render-c-good"):
            assert after.operation(operation_id, "vme-owner")["state"] == "indeterminate"
        assert after.operations._registered == {"vme-render-a-good", "vme-render-c-good"}
        # Seen by the restore and by the restart reconcile; noted once.
        assert log.failure_codes() == ["job_document.saved_record_damaged"]
        assert not any(b.startswith("vme.render.saved_operations") for b in after.availability()["blockers"])
        after._require_accepting()
        with pytest.raises(JobDocumentIntegrityError):
            after.operations.store.load(damaged.document_id)
    finally:
        assert after.shutdown()["clean"] is True
