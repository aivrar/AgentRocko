import io
import json
import shutil
import subprocess
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceRegistry,
    declare_application_service_catalog,
    load_application_service_catalog,
)
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.finished_media_contracts import FinishedMediaPlan, compile_finished_media_arguments
from agent_rocko.finished_media_runtime import FinishedMediaRuntime
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import (
    PRODUCT_LIFECYCLE_PHASES,
    ProductOperationProjectionDirectory,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from agent_rocko.finished_media_application_services import (
    build_finished_media_application_service_bindings,
)
import agent_rocko.finished_media_runtime as finished_media_runtime_module
from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry


class _ForeignOperationSource:
    def __init__(self, operation_id: str) -> None:
        self.operation_id = operation_id

    def snapshot(self):
        return None

    def events(self, *, after_cursor: int, limit: int, generation: str | None):
        raise AssertionError("foreign source events are not used by this test")


def _artifact_id(character: str = "a") -> str:
    return "sha256:" + character * 64


def _plan(artifact_id: str | None = None) -> FinishedMediaPlan:
    return FinishedMediaPlan.from_dict(
        {
            "schema_version": 1,
            "mode": "audio_finish",
            "input_artifact_id": artifact_id or _artifact_id(),
            "secondary_audio_artifact_id": None,
            "trim": {"start_seconds": 0.05, "duration_seconds": 0.5},
            "audio": {
                "fade_in_seconds": 0.03,
                "fade_out_seconds": 0.03,
                "gain_db": -1.0,
                "limiter_db": -1.0,
                "highpass_hz": 40,
            },
            "video": {},
            "output": {
                "container": "wav",
                "audio_codec": "pcm_s16le",
                "video_codec": None,
                "sample_rate_hz": 16_000,
                "channels": 1,
            },
            "execution": {
                "threads": 1,
                "timeout_seconds": 30,
                "overwrite_audio_duration_policy": "shortest",
            },
        }
    )


def _wav_bytes() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16_000)
        frames = bytearray()
        for index in range(16_000):
            sample = int(8_000 * ((index % 80) / 40 - 1))
            frames.extend(sample.to_bytes(2, "little", signed=True))
        stream.writeframes(bytes(frames))
    return output.getvalue()


def _runtime(tmp_path: Path, artifacts=None) -> tuple[FinishedMediaRuntime, ProductArtifactStore, GlobalResourceBroker]:
    total = ResourceVector(8_000, 2 * 1024**3, 16, 256 * 1024**2, 256 * 1024**2, {})
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "resources.sqlite3", ResourceBudget(total, zero, zero)
    )
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="media-tests"
    )
    artifacts = artifacts or ProductArtifactStore(tmp_path / "artifacts")  # Source215: may share a browser's store.
    runtime = FinishedMediaRuntime(
        DurableJobDocumentStore(tmp_path / "media.sqlite3"),
        artifacts,
        process_runner=ResourceGovernedNativeProcessRunner(
            broker, tmp_path / "native-logs", containment=containment
        ),
        owner_instance_id="media-tests",
        operation_directory=ProductOperationProjectionDirectory(),
    )
    return runtime, artifacts, broker


def _video_plan(artifact_id: str) -> FinishedMediaPlan:
    return FinishedMediaPlan.from_dict(
        {
            "schema_version": 1,
            "mode": "video_finish",
            "input_artifact_id": artifact_id,
            "secondary_audio_artifact_id": None,
            "trim": {"duration_seconds": 0.75},
            "audio": {"gain_db": -1.0},
            "video": {
                "width": 128,
                "height": 72,
                "fit": "cover",
                "fps": 10,
                "sharpen": 0.2,
            },
            "output": {
                "container": "mp4",
                "audio_codec": "aac",
                "video_codec": "libx264",
                "sample_rate_hz": 16_000,
                "channels": 1,
                "pixel_format": "yuv420p",
            },
            "execution": {
                "threads": 1,
                "timeout_seconds": 30,
                "overwrite_audio_duration_policy": "shortest",
            },
        }
    )


def test_global_identity_collision_tombstones_before_media_execution(tmp_path: Path):
    identity_registry = ProductOperationIdentityRegistry(
        tmp_path / "operation-identities.sqlite3"
    )
    identity_registry.claim(
        "media-collision",
        source_authority="comfy.workflow",
        source_locator="media-collision",
        claimed_at_ns=100,
    )
    store = DurableJobDocumentStore(tmp_path / "media.sqlite3")
    runtime = FinishedMediaRuntime(
        store,
        ProductArtifactStore(tmp_path / "artifacts"),
        process_runner=None,
        owner_instance_id="media-tests",
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=identity_registry
        ),
    )
    runtime.analyze = lambda _plan_value: {
        "execution_ready": True,
        "availability": {"blockers": []},
    }

    def execution_must_not_start(*_args, **_kwargs):
        raise AssertionError("media execution started after identity collision")

    runtime._execute = execution_must_not_start

    with pytest.raises(
        finished_media_runtime_module.FinishedMediaConflict,
        match="another product authority",
    ):
        runtime.submit(
            _plan(),
            operation_id="media-collision",
            owner_id="test-owner",
            idempotency_key="collision-request",
        )

    tombstone = store.load("media-collision", include_deleted=True)
    assert tombstone.deleted is True


def _interrupted_document(
    plan: FinishedMediaPlan, operation_id: str
) -> dict[str, object]:
    lifecycle = {
        phase: {"state": "pending", "observed_at_ns": None, "reason_code": None}
        for phase in PRODUCT_LIFECYCLE_PHASES
    }
    lifecycle["validate"] = {
        "state": "completed",
        "observed_at_ns": time.time_ns(),
        "reason_code": None,
    }
    lifecycle["progress"] = {
        "state": "in_progress",
        "observed_at_ns": time.time_ns(),
        "reason_code": None,
    }
    return {
        "schema_version": 1,
        "operation_id": operation_id,
        "job_id": f"media:{operation_id}",
        "owner_id": "test-owner",
        "idempotency_key": f"idem-{operation_id}",
        "plan": plan.as_dict(),
        "plan_sha256": plan.plan_sha256,
        "state": "running",
        "phase": "progress",
        "attempt": 1,
        "progress_truth": "unknown",
        "progress_fraction": None,
        "timeout_truth": "known",
        "cancellation_truth": "known",
        "cleanup_truth": "unknown",
        "resource_request": {},
        "artifact_ids": [],
        "donor_provenance": {},
        "failure": None,
        "final_receipt": None,
        "lifecycle": lifecycle,
    }


def _projection_only_media_runtime(
    root: Path,
    directory: ProductOperationProjectionDirectory,
) -> FinishedMediaRuntime:
    return FinishedMediaRuntime(
        DurableJobDocumentStore(root / "media.sqlite3"),
        ProductArtifactStore(root / "artifacts"),
        process_runner=None,
        owner_instance_id="media-projection-tests",
        operation_directory=directory,
    )


def test_restart_reconstructs_finished_media_sources_across_bounded_pages(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "media.sqlite3")
    plan = _plan()
    operation_ids = tuple(f"media-restart-{index:03d}" for index in range(101))
    for operation_id in operation_ids:
        store.create(
            operation_id,
            _interrupted_document(plan, operation_id),
            document_schema=(
                finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
            ),
            document_schema_version=(
                finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
            ),
            command_id=f"create-{operation_id}",
        )
    deleted_id = "media-restart-deleted"
    deleted = store.create(
        deleted_id,
        _interrupted_document(plan, deleted_id),
        document_schema=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
        ),
        document_schema_version=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
        ),
        command_id="create-media-restart-deleted",
    )
    store.delete(
        deleted_id,
        expected_revision=deleted.revision,
        command_id="delete-media-restart-deleted",
        confirmation=f"delete:{deleted_id}:{deleted.revision}",
    )
    store.create(
        "media-restart-foreign",
        {"operation_id": "media-restart-foreign"},
        document_schema="creator.foreign.operation",
        document_schema_version=1,
        command_id="create-media-restart-foreign",
    )

    directory = ProductOperationProjectionDirectory()
    restarted = _projection_only_media_runtime(tmp_path, directory)
    first = directory.operation_ids(limit=100)
    second = directory.operation_ids(after_operation_id=first[-1], limit=100)

    assert first + second == operation_ids
    restored = directory.snapshot(operation_ids[-1])
    assert restored.operation_id == operation_ids[-1]
    assert restored.state == "indeterminate"
    assert restored.failure.code == "media.process_liveness_unconfirmed"
    assert directory.snapshot(deleted_id) is None
    assert restarted._registered_sources == set(operation_ids)


def test_finished_media_restart_rejects_identity_mismatch_and_global_collision(
    tmp_path,
):
    plan = _plan()
    mismatched_store = DurableJobDocumentStore(tmp_path / "mismatch" / "media.sqlite3")
    mismatched_store.create(
        "media-mismatched-document",
        _interrupted_document(plan, "media-different-operation"),
        document_schema=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
        ),
        document_schema_version=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
        ),
        command_id="create-mismatched-media-operation",
    )
    # One saved record that does not fit no longer stops the start: it stays saved and unlisted.
    mismatch_directory = ProductOperationProjectionDirectory()
    _projection_only_media_runtime(tmp_path / "mismatch", mismatch_directory)
    assert mismatch_directory.operation_ids() == ()
    assert mismatched_store.load("media-mismatched-document").deleted is False

    shared_id = "media-global-operation"
    collision_root = tmp_path / "collision"
    collision_store = DurableJobDocumentStore(collision_root / "media.sqlite3")
    collision_store.create(
        shared_id,
        _interrupted_document(plan, shared_id),
        document_schema=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
        ),
        document_schema_version=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
        ),
        command_id="create-global-media-operation",
    )
    occupied = ProductOperationProjectionDirectory(
        (_ForeignOperationSource(shared_id),)
    )
    restarted = _projection_only_media_runtime(collision_root, occupied)
    assert shared_id not in restarted._registered_sources
    saved = collision_store.load(shared_id)
    assert saved.deleted is False
    # Acting on it later needs the registration too: recover and cancel are refused and the
    # interrupted record is unchanged.
    for act in (restarted.recover, restarted.cancel):
        with pytest.raises(finished_media_runtime_module.FinishedMediaConflict):
            act(shared_id)
    after = collision_store.load(shared_id)
    assert (after.revision, after.document) == (saved.revision, saved.document)
    assert shared_id not in restarted._registered_sources


def test_finished_media_lazy_source_registration_is_concurrency_safe(tmp_path):
    directory = ProductOperationProjectionDirectory()
    runtime = _projection_only_media_runtime(tmp_path, directory)

    with ThreadPoolExecutor(max_workers=8) as executor:
        sources = tuple(
            executor.map(
                lambda _index: runtime._register_source("media-concurrent-operation"),
                range(32),
            )
        )

    assert all(source.operation_id == "media-concurrent-operation" for source in sources)
    assert directory.operation_ids() == ("media-concurrent-operation",)


def test_plan_compiles_only_reviewed_arguments_and_rejects_command_tunnels():
    plan = _plan()
    arguments = compile_finished_media_arguments(
        plan,
        ffmpeg_executable="/qualified/ffmpeg",
        input_path="/managed/input",
        output_path="/managed/output.wav",
        input_duration_seconds=1.0,
        input_has_audio=True,
        input_has_video=False,
    )

    assert arguments[0] == "/qualified/ffmpeg"
    assert "-af" in arguments
    filters = arguments[arguments.index("-af") + 1]
    assert "afade=" in filters
    assert "alimiter=" in filters
    assert arguments[-1] == "/managed/output.wav"
    assert all(";" not in value for value in arguments)

    malformed = plan.as_dict()
    malformed["ffmpeg_arguments"] = ["-f", "lavfi"]
    with pytest.raises(ValueError, match="unsupported fields"):
        FinishedMediaPlan.from_dict(malformed)


@pytest.mark.parametrize(
    "mutation,match",
    [
        (lambda value: value["audio"].update(tempo=1.2), "pitch_policy"),
        (
            lambda value: value["output"].update(
                container="mp4", audio_codec="aac", video_codec="libx264"
            ),
            "audio_finish",
        ),
        (lambda value: value.update(mode="remux"), "remux cannot"),
    ],
)
def test_plan_rejects_ambiguous_or_incompatible_combinations(mutation, match):
    value = _plan().as_dict()
    mutation(value)
    with pytest.raises(ValueError, match=match):
        FinishedMediaPlan.from_dict(value)


def test_plan_and_operation_contract_schemas_are_valid_and_accept_runtime_shapes():
    root = Path(__file__).resolve().parents[2] / "contracts" / "product"
    plan_schema = json.loads((root / "finished-media-plan.schema.json").read_text())
    operation_schema = json.loads(
        (root / "finished-media-operation.schema.json").read_text()
    )
    Draft202012Validator.check_schema(plan_schema)
    Draft202012Validator.check_schema(operation_schema)
    Draft202012Validator(plan_schema).validate(_plan().as_dict())
    registry = Registry().with_resource(
        "finished-media-plan.schema.json",
        Resource.from_contents(plan_schema, default_specification=DRAFT202012),
    )
    validator = Draft202012Validator(operation_schema, registry=registry)
    assert validator.is_valid(
        {
            "schema_version": 1,
            "operation_id": "media-schema",
            "job_id": "media:media-schema",
            "owner_id": "owner",
            "idempotency_key": "idem",
            "plan": _plan().as_dict(),
            "plan_sha256": _plan().plan_sha256,
            "state": "pending",
            "phase": "submit",
            "attempt": 1,
            "progress_truth": "known",
            "progress_fraction": 0.1,
            "timeout_truth": "known",
            "cancellation_truth": "known",
            "cleanup_truth": "known",
            "resource_request": {},
            "artifact_ids": [],
            "donor_provenance": {},
            "failure": None,
            "final_receipt": None,
            "lifecycle": {
                phase: {"state": "pending", "observed_at_ns": None, "reason_code": None}
                for phase in (
                    "validate", "dry_run", "submit", "admit", "start", "progress",
                    "persist", "verify", "review", "complete", "cancel", "fail",
                    "recover", "drain", "unload", "cleanup",
                )
            },
        }
    )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg tools are not installed",
)
def test_real_cpu_audio_finish_is_resource_governed_durable_and_immutable(tmp_path: Path):
    runtime, artifacts, broker = _runtime(tmp_path)
    source = artifacts.put_bytes(
        _wav_bytes(), media_type="audio/wav", producer="test-fixture"
    )
    plan = _plan(source.artifact_id)

    analysis = runtime.analyze(plan)
    assert analysis["execution_ready"] is True
    assert analysis["loads_weights"] is False
    assert analysis["starts_process"] is False

    completed = runtime.submit(
        plan,
        operation_id="media-audio-real",
        owner_id="test-owner",
        idempotency_key="same-request",
    )

    assert completed.state == "completed"
    assert completed.jobs[0].progress_fraction == 1.0
    assert completed.jobs[0].cleanup_truth == "known"
    assert len(completed.jobs[0].output_artifact_ids) == 2
    output = artifacts.verify(completed.jobs[0].output_artifact_ids[0])
    receipt = artifacts.verify(completed.jobs[0].output_artifact_ids[1])
    assert output.media_type == "audio/wav"
    assert output.parent_artifact_ids == (source.artifact_id,)
    assert receipt.media_type == "application/vnd.agent-rocko.media-processing+json"
    receipt_bytes = b"".join(artifacts.iter_range(receipt.artifact_id))
    processing = json.loads(receipt_bytes)
    assert processing["validation"]["valid"] is True
    assert processing["gpu_used"] is False
    assert processing["generative_transformation"] is False
    assert processing["transcode_process"]["resource_lease_id"]
    assert broker.snapshot()["active_count"] == 0

    replay = runtime.submit(
        plan,
        operation_id="media-audio-real",
        owner_id="test-owner",
        idempotency_key="same-request",
    )
    assert replay.as_dict() == completed.as_dict()
    assert runtime.events("media-audio-real", limit=10_000).events


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg tools are not installed",
)
def test_interrupted_operation_requires_explicit_recovery_and_inactive_cancel_is_exact(
    tmp_path: Path,
):
    runtime, artifacts, broker = _runtime(tmp_path)
    source = artifacts.put_bytes(
        _wav_bytes(), media_type="audio/wav", producer="test-fixture"
    )
    plan = _plan(source.artifact_id)
    runtime.operation_store.create(
        "media-interrupted",
        _interrupted_document(plan, "media-interrupted"),
        document_schema="creator.finished-media.operation",
        document_schema_version=1,
        command_id="media-interrupted-create",
    )
    runtime.operation_store.create(
        "media-inactive-cancel",
        _interrupted_document(plan, "media-inactive-cancel"),
        document_schema="creator.finished-media.operation",
        document_schema_version=1,
        command_id="media-inactive-cancel-create",
    )

    assert runtime.operation("media-interrupted").state == "indeterminate"
    completed = runtime.recover("media-interrupted")
    cancelled = runtime.cancel("media-inactive-cancel")

    assert completed.state == "completed"
    assert completed.jobs[0].attempt == 2
    assert cancelled.state == "cancelled"
    assert cancelled.jobs[0].cleanup_truth == "known"
    assert broker.snapshot()["active_count"] == 0


def test_finished_media_projects_active_only_while_exact_local_execution_is_live(
    tmp_path,
):
    directory = ProductOperationProjectionDirectory()
    runtime = _projection_only_media_runtime(tmp_path, directory)
    operation_id = "media-liveness-projection"
    runtime.operation_store.create(
        operation_id,
        _interrupted_document(_plan(), operation_id),
        document_schema=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
        ),
        document_schema_version=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
        ),
        command_id="create-media-liveness-projection",
    )

    assert runtime.operation(operation_id).state == "indeterminate"
    with runtime._lock:
        runtime._active[operation_id] = threading.Event()
    try:
        assert runtime.operation(operation_id).state == "active"
    finally:
        with runtime._lock:
            runtime._active.pop(operation_id, None)
    assert runtime.operation(operation_id).state == "indeterminate"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda document: document.update(attempt="1"),
        lambda document: document.update(progress_fraction="0.5"),
        lambda document: document.update(idempotency_key="line\nbreak"),
        lambda document: document.update(resource_request=[]),
        lambda document: document.update(
            failure={
                "code": "media.invalid",
                "message": "invalid durable boolean",
                "retryable": "false",
                "truth_state": "known",
            }
        ),
        lambda document: document["lifecycle"]["progress"].update(
            observed_at_ns=True
        ),
    ],
)
def test_finished_media_projection_rejects_malformed_durable_scalar_types(
    tmp_path, mutate
):
    directory = ProductOperationProjectionDirectory()
    runtime = _projection_only_media_runtime(tmp_path, directory)
    operation_id = "media-malformed-projection"
    document = _interrupted_document(_plan(), operation_id)
    mutate(document)
    runtime.operation_store.create(
        operation_id,
        document,
        document_schema=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
        ),
        document_schema_version=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
        ),
        command_id="create-media-malformed-projection",
    )

    with pytest.raises(
        finished_media_runtime_module.FinishedMediaRuntimeError,
        match="document is malformed",
    ):
        runtime.operation(operation_id)


def test_finished_media_projection_preserves_printable_unicode_idempotency_key(
    tmp_path,
):
    runtime = _projection_only_media_runtime(
        tmp_path, ProductOperationProjectionDirectory()
    )
    operation_id = "media-unicode-idempotency"
    document = _interrupted_document(_plan(), operation_id)
    document["idempotency_key"] = "same request — único"
    runtime.operation_store.create(
        operation_id,
        document,
        document_schema=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA
        ),
        document_schema_version=(
            finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION
        ),
        command_id="create-media-unicode-idempotency",
    )

    assert runtime.operation(operation_id).idempotency_key == "same request — único"


@pytest.mark.parametrize(
    "fatal_type",
    [KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError],
)
def test_finished_media_reraises_fatal_exceptions_without_persisting_failure(
    tmp_path, monkeypatch, fatal_type
):
    runtime, artifacts, _broker = _runtime(tmp_path)
    source = artifacts.put_bytes(
        _wav_bytes(), media_type="audio/wav", producer="test-fixture"
    )
    plan = _plan(source.artifact_id)
    runtime.analyze = lambda _plan_value: {
        "execution_ready": True,
        "availability": {"blockers": []},
    }
    monkeypatch.setattr(
        finished_media_runtime_module,
        "_binary",
        lambda _value: Path(__file__).resolve(),
    )

    def raise_fatal(_artifact_id):
        raise fatal_type("fatal shutdown")

    runtime._artifact_path = raise_fatal

    with pytest.raises(fatal_type, match="fatal shutdown"):
        runtime.submit(
            plan,
            operation_id="media-fatal-exception",
            owner_id="test-owner",
            idempotency_key="fatal request",
        )

    assert runtime._active == {}
    stored = runtime.operation_store.load("media-fatal-exception")
    assert stored.document["state"] == "pending"
    assert runtime.operation("media-fatal-exception").state == "indeterminate"


def test_finished_media_persists_ordinary_execution_exception_as_failure(
    tmp_path, monkeypatch
):
    runtime, artifacts, _broker = _runtime(tmp_path)
    source = artifacts.put_bytes(
        _wav_bytes(), media_type="audio/wav", producer="test-fixture"
    )
    plan = _plan(source.artifact_id)
    runtime.analyze = lambda _plan_value: {
        "execution_ready": True,
        "availability": {"blockers": []},
    }
    monkeypatch.setattr(
        finished_media_runtime_module,
        "_binary",
        lambda _value: Path(__file__).resolve(),
    )

    def raise_ordinary(_artifact_id):
        raise RuntimeError("ordinary execution failure")

    runtime._artifact_path = raise_ordinary

    failed = runtime.submit(
        plan,
        operation_id="media-ordinary-exception",
        owner_id="test-owner",
        idempotency_key="ordinary request",
    )

    assert failed.state == "failed"
    assert failed.failure.code == "media.execution_failed"
    assert "ordinary execution failure" in failed.failure.message
    assert runtime._active == {}


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg tools are not installed",
)
def test_real_cpu_video_finish_preserves_audio_and_validates_sync(tmp_path: Path):
    source_path = tmp_path / "source.mp4"
    subprocess.run(
        (
            shutil.which("ffmpeg") or "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x90:d=1:r=12",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(source_path),
        ),
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    runtime, artifacts, broker = _runtime(tmp_path / "runtime")
    source = artifacts.put_file(
        source_path, media_type="video/mp4", producer="test-fixture"
    )

    completed = runtime.submit(
        _video_plan(source.artifact_id),
        operation_id="media-video-real",
        owner_id="test-owner",
        idempotency_key="video-request",
    )

    assert completed.state == "completed"
    output = artifacts.require(completed.jobs[0].output_artifact_ids[0])
    assert output.media_type == "video/mp4"
    receipt = artifacts.require(completed.jobs[0].output_artifact_ids[1])
    processing = json.loads(b"".join(artifacts.iter_range(receipt.artifact_id)))
    assert processing["output_probe"]["video_stream_count"] == 1
    assert processing["output_probe"]["audio_stream_count"] == 1
    video_stream = next(
        item
        for item in processing["output_probe"]["streams"]
        if item["codec_type"] == "video"
    )
    assert (video_stream["width"], video_stream["height"]) == (128, 72)
    assert processing["validation"]["valid"] is True
    assert broker.snapshot()["active_count"] == 0


def test_shared_and_vme_bindings_use_one_runtime_and_are_remote_discoverable(tmp_path: Path):
    runtime, artifacts, _broker = _runtime(tmp_path)
    source = artifacts.put_bytes(
        _wav_bytes(), media_type="audio/wav", producer="test-fixture"
    )
    registry = ApplicationServiceRegistry()
    definitions = load_application_service_catalog()
    declare_application_service_catalog(registry, definitions)
    for binding in build_finished_media_application_service_bindings(runtime):
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
        )
    registry.freeze()
    context = ApplicationServiceContext(
        "media-discovery-request",
        ApplicationPrincipal.internal(
            "media-test", ("media:finish", "vme:render")
        ),
    )

    native = registry.invoke("media.finish", context, {"action": "capabilities"})
    compatibility = registry.invoke(
        "vme.render", context, {"action": "analyze", "plan": _plan(source.artifact_id).as_dict()}
    )

    assert native.ok is True
    assert native.result["capability_matrix"]["accepts_filesystem_paths"] is False
    assert compatibility.ok is True
    expected_ready = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
    assert compatibility.result["execution_ready"] is expected_ready


def test_analysis_blocks_when_managed_temporary_space_is_insufficient(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    runtime, artifacts, _broker = _runtime(tmp_path)
    source = artifacts.put_bytes(
        _wav_bytes(), media_type="audio/wav", producer="test-fixture"
    )
    monkeypatch.setattr(
        finished_media_runtime_module.shutil,
        "disk_usage",
        lambda _path: shutil._ntuple_diskusage(total=1024, used=1024, free=0),
    )

    analysis = runtime.analyze(_plan(source.artifact_id))

    assert analysis["execution_ready"] is False
    assert "media.temporary_space_insufficient" in analysis["availability"]["blockers"]
    assert analysis["temporary_space"]["available_bytes"] == 0


def test_finished_media_restart_skips_a_record_that_fails_its_integrity_check(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setattr(finished_media_runtime_module, "MAX_JOB_DOCUMENT_ENUMERATION_PAGE", 2)
    notes = []
    monkeypatch.setattr(finished_media_runtime_module, "note_failure",
                        lambda event, words, **fields: notes.append((event, fields["correlation"])))
    store = DurableJobDocumentStore(tmp_path / "media.sqlite3")
    plan = _plan()
    operation_ids = tuple(f"media-damage-{index}" for index in range(5))
    for operation_id in operation_ids:
        store.create(
            operation_id,
            _interrupted_document(plan, operation_id),
            document_schema=finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA,
            document_schema_version=finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION,
            command_id=f"create-{operation_id}",
        )
    # The last row of the first page: the next page starts after it all the same.
    with sqlite3.connect(tmp_path / "media.sqlite3") as connection:
        connection.execute("UPDATE job_documents SET current_sha256=? WHERE document_id=?", ("0" * 64, "media-damage-1"))
    connection.close()

    directory = ProductOperationProjectionDirectory()
    restarted = _projection_only_media_runtime(tmp_path, directory)

    kept = tuple(operation_id for operation_id in operation_ids if operation_id != "media-damage-1")
    assert directory.operation_ids() == kept
    assert restarted._registered_sources == set(kept)
    assert notes == [("job_document.saved_record_damaged", {"document_id": "media-damage-1"})]


def test_recover_honors_cancel_requested_without_reexecuting(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "media.sqlite3")
    plan = _plan()
    doc = _interrupted_document(plan, "media-cancel-recover")
    doc["state"] = "cancel_requested"
    store.create(
        "media-cancel-recover",
        doc,
        document_schema=finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA,
        document_schema_version=finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION,
        command_id="create-cancel-recover",
    )
    directory = ProductOperationProjectionDirectory()
    runtime = _projection_only_media_runtime(tmp_path, directory)
    runtime._execute = lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("cancelled job must not re-execute"))

    snapshot = runtime.recover("media-cancel-recover")

    assert snapshot.state == "cancelled"
    assert store.load("media-cancel-recover").document["state"] == "cancelled"


def test_cancelled_persists_artifact_ids_when_artifacts_already_written(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "media.sqlite3")
    plan = _plan()
    doc = _interrupted_document(plan, "media-cancel-artifacts")
    doc["state"] = "cancel_requested"
    created = store.create(
        "media-cancel-artifacts",
        doc,
        document_schema=finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_SCHEMA,
        document_schema_version=finished_media_runtime_module.FINISHED_MEDIA_OPERATION_DOCUMENT_VERSION,
        command_id="create-cancel-artifacts",
    )
    directory = ProductOperationProjectionDirectory()
    runtime = _projection_only_media_runtime(tmp_path, directory)
    persisted_ids = [_artifact_id("1"), _artifact_id("2")]

    snapshot = runtime._cancelled(created, "media.request_cancelled", artifact_ids=persisted_ids)

    assert snapshot.state == "cancelled"
    assert store.load("media-cancel-artifacts").document["artifact_ids"] == persisted_ids
