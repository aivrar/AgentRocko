from __future__ import annotations

import importlib.util
import json
import math
import struct
import wave
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.vme_project_store import AgentRockoVmeProjectStore
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.media_audio_application_services import (
    MediaAudioOperationAuthority,
    MediaAudioRuntime,
    build_media_audio_application_service_binding,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.vme_application_services import (
    VmeApplicationAuthority,
    build_vme_application_service_bindings,
)
from agent_rocko.product_operation_identity import (
    ProductOperationIdentityConflict,
    ProductOperationIdentityRegistry,
)
from agent_rocko.shared_media import SHARED_MEDIA_INSTALL_MESSAGE


ROOT = Path(__file__).resolve().parents[2]


def _context(owner: str = "media-audio-owner") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "media-audio-request",
        ApplicationPrincipal.internal(owner, ("media:process",)),
    )


def _wave_file(path: Path, *, duration: float = 0.2) -> None:
    sample_rate = 16_000
    frames = int(sample_rate * duration)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(
            b"".join(
                struct.pack(
                    "<h", int(math.sin(2 * math.pi * 440 * index / sample_rate) * 9000)
                )
                for index in range(frames)
            )
        )


def _system(tmp_path: Path):
    pytest.importorskip("soundfile")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    source_path = tmp_path / "source.wav"
    _wave_file(source_path)
    source = artifacts.put_file(
        source_path, media_type="audio/wav", producer="agent-rocko.test"
    )
    operations = DurableJobDocumentStore(tmp_path / "media-audio.sqlite3")
    runtime = MediaAudioRuntime(artifacts, operations)
    registry = build_application_service_registry(
        (build_media_audio_application_service_binding(runtime),)
    )
    return registry, runtime, artifacts, operations, source


def _payload(source_artifact_id: str) -> dict:
    return {
        "action": "render",
        "operation_id": "media-audio-operation-1",
        "idempotency_key": "media-audio-key-1",
        "source_artifact_id": source_artifact_id,
        "output_format": "wav",
        "edits": [
            {"type": "gain", "params": {"db": -3}},
            {"type": "normalize_peak", "params": {"target": 0.8}},
        ],
    }


def test_strict_editor_publishes_exactly_once_with_source_lineage(tmp_path):
    registry, _runtime, artifacts, operations, source = _system(tmp_path)
    payload = _payload(source.artifact_id)
    first = registry.invoke("media.audio", _context(), payload)
    replay = registry.invoke("media.audio", _context(), payload)

    assert first.ok and replay.ok
    assert first.result == replay.result
    output = artifacts.verify(first.result["artifact"]["artifact_id"])
    assert output.media_type == "audio/wav"
    assert output.producer == "agent-rocko.tts.audio-editor"
    assert output.parent_artifact_ids == (source.artifact_id,)
    assert first.result["technical_validation"]["strict_effect_application"] is True
    assert "relative_path" not in repr(first.result)
    assert str(artifacts.root) not in repr(first.result)

    snapshot = operations.load("media-audio:media-audio-operation-1")
    schema = json.loads(
        (ROOT / "contracts/product/media-audio-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(
        json.loads(json.dumps(dict(snapshot.document)))
    )


def test_media_audio_render_refuses_missing_packages_before_reading_the_source(tmp_path, monkeypatch):
    runtime = MediaAudioRuntime(ProductArtifactStore(tmp_path / "artifacts"),
                                DurableJobDocumentStore(tmp_path / "media-audio.sqlite3"))
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name == "numpy" else find_spec(name))
    monkeypatch.setattr(runtime, "_source_path", lambda *_: pytest.fail("read the source before the dependency check"))
    with pytest.raises(ApplicationServiceError) as raised:
        runtime.render(_context(), _payload("sha256:" + "a" * 64))
    assert raised.value.code == "media.audio.runtime_unavailable"
    assert str(raised.value) == SHARED_MEDIA_INSTALL_MESSAGE


def test_dry_run_peaks_and_strict_validation_execute_no_model(tmp_path):
    registry, _runtime, _artifacts, operations, source = _system(tmp_path)
    planned = registry.invoke(
        "media.audio",
        _context(),
        {
            "action": "dry_run",
            "source_artifact_id": source.artifact_id,
            "output_format": "wav",
            "edits": [
                {"type": "fade_out", "params": {"start_sec": 0.1, "end_sec": 0.2}}
            ],
        },
    )
    assert planned.ok
    assert planned.result["executes"] is False
    assert planned.result["plan"]["loads_models"] is False

    peaks = registry.invoke(
        "media.audio",
        _context(),
        {"action": "peaks", "source_artifact_id": source.artifact_id, "buckets": 64},
    )
    assert peaks.ok
    assert peaks.result["waveform"]["buckets"] == 64

    rejected = registry.invoke(
        "media.audio",
        _context(),
        {
            "action": "dry_run",
            "source_artifact_id": source.artifact_id,
            "edits": [{"type": "unknown", "params": {}}],
        },
    )
    assert rejected.error_code == "media.audio.effect_unsupported"
    with pytest.raises(KeyError):
        operations.load("media-audio:media-audio-operation-1")


def test_artifact_import_interruption_recovers_without_rerender(tmp_path, monkeypatch):
    registry, runtime, artifacts, operations, source = _system(tmp_path)
    original = runtime._import_output
    observed_outputs: list[Path] = []

    def fail_once(snapshot, output, metrics):
        del snapshot, metrics
        observed_outputs.append(output)
        raise OSError("simulated durable-store interruption")

    monkeypatch.setattr(runtime, "_import_output", fail_once)
    failed = registry.invoke("media.audio", _context(), _payload(source.artifact_id))
    assert failed.status == 503
    assert operations.load("media-audio:media-audio-operation-1").document["state"] == (
        "indeterminate"
    )
    assert observed_outputs[0].is_file()

    monkeypatch.setattr(runtime, "_import_output", original)
    recovered = registry.invoke(
        "media.audio",
        _context(),
        {"action": "recover", "operation_id": "media-audio-operation-1"},
    )
    assert recovered.ok
    assert artifacts.verify(recovered.result["artifact"]["artifact_id"])
    assert not observed_outputs[0].exists()


def test_edited_artifact_flows_directly_into_vme_render_preflight(tmp_path):
    registry, _runtime, artifacts, _operations, source = _system(tmp_path)
    edited = registry.invoke("media.audio", _context(), _payload(source.artifact_id))
    assert edited.ok

    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "vme-state/jobs/vme-application.sqlite3",
    )
    timeline = {
        item.capability_id: item
        for item in build_vme_application_service_bindings(authority)
    }["vme.timeline"]
    vme_context = ApplicationServiceContext(
        "vme-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:timeline",)),
    )
    current = projects.load_current()
    timeline.handler(
        vme_context,
        {
            "action": "apply",
            "project": {"kind": "current"},
            "expected_change_token": current["change_token"],
            "command_id": "insert-edited-audio",
            "idempotency_key": "insert-edited-audio-key",
            "command": {
                "type": "insert_artifact_clip",
                "artifact_id": edited.result["artifact"]["artifact_id"],
                "media_id": "edited-narration",
                "clip": {
                    "id": "edited-narration-clip",
                    "type": "audio",
                    "track": 1,
                    "timeline_start": 0,
                    "duration": 0.2,
                },
            },
        },
    )
    preflight = timeline.handler(
        vme_context, {"action": "render_preflight", "project": {"kind": "current"}}
    )
    assert preflight["preflight"]["ok"] is True
    assert preflight["source_paths_exposed"] is False
    assert preflight["executes_ffmpeg"] is False


def _projection_reservation(
    authority: MediaAudioOperationAuthority,
    operation_id: str,
):
    return authority.reserve(
        operation_id=operation_id,
        owner_id="media-audio-owner",
        idempotency_key=f"key-{operation_id}",
        request={"operation_id": operation_id, "action": "render"},
        plan={
            "source_artifact_id": "sha256:" + "a" * 64,
            "edits": [],
            "estimated_working_bytes": 1024,
        },
    )


def test_media_audio_projection_restores_events_generation_and_cancel_mapping(tmp_path):
    database = tmp_path / "projection.sqlite3"
    store = DurableJobDocumentStore(database)
    directory = ProductOperationProjectionDirectory()
    authority = MediaAudioOperationAuthority(
        store,
        operation_directory=directory,
    )

    reserved, fresh = _projection_reservation(authority, "media-projection-operation")
    assert fresh is True
    initial = directory.snapshot("media-projection-operation")
    assert initial is not None
    assert initial.generation == reserved.generation
    assert initial.mode == "immediate"
    assert initial.source_authority == "media.audio_operation"
    assert initial.state == "indeterminate"

    authority.transition(
        reserved,
        "failed",
        failure_code="media.audio.cancelled_before_render",
    )
    cancelled = directory.snapshot("media-projection-operation")
    assert cancelled is not None
    assert cancelled.generation == initial.generation
    assert cancelled.state == "cancelled"
    assert cancelled.phase == "cancel"
    page = directory.events(
        "media-projection-operation",
        after_cursor=0,
        limit=10,
        generation=cancelled.generation,
    )
    assert tuple(event.cursor for event in page.events) == (1, 2)
    assert tuple(event.phase for event in page.events) == ("submit", "cancel")
    replacement = directory.events(
        "media-projection-operation",
        after_cursor=2,
        limit=10,
        generation="stale-generation",
    )
    assert replacement.events == ()
    assert replacement.replacement_snapshot == cancelled

    restarted_directory = ProductOperationProjectionDirectory()
    restarted_runtime = MediaAudioRuntime(
        ProductArtifactStore(tmp_path / "restart-artifacts"),
        DurableJobDocumentStore(database),
        operation_directory=restarted_directory,
    )
    restarted = restarted_runtime.operations
    assert restarted._projected_operation_ids == {"media-projection-operation"}
    assert restarted_directory.operation_ids() == ("media-projection-operation",)
    assert restarted_directory.snapshot("media-projection-operation") == cancelled


def test_media_audio_identity_conflict_tombstones_only_a_fresh_reservation(tmp_path):
    identity = ProductOperationIdentityRegistry(tmp_path / "identity.sqlite3")
    identity.claim(
        "media-collision",
        source_authority="foreign.audio_operation",
        source_locator="foreign:media-collision",
    )
    directory = ProductOperationProjectionDirectory(identity_registry=identity)
    store = DurableJobDocumentStore(tmp_path / "fresh.sqlite3")
    authority = MediaAudioOperationAuthority(store, operation_directory=directory)

    with pytest.raises(ApplicationServiceError) as captured:
        _projection_reservation(authority, "media-collision")
    assert captured.value.code == "media.audio.operation_identity_conflict"
    assert captured.value.status == 409
    with pytest.raises(KeyError):
        store.load("media-audio:media-collision")
    tombstone = store.load("media-audio:media-collision", include_deleted=True)
    assert tombstone.deleted is True
    assert tuple(change.action for change in store.history(tombstone.document_id)) == (
        "create",
        "delete",
    )
    with pytest.raises(ApplicationServiceError) as replay:
        _projection_reservation(authority, "media-collision")
    assert replay.value.code == "media.audio.operation_identity_conflict"
    assert len(store.history(tombstone.document_id)) == 2

    restart_store = DurableJobDocumentStore(tmp_path / "restart.sqlite3")
    seeded = MediaAudioOperationAuthority(restart_store)
    _projection_reservation(seeded, "media-startup-collision")
    restart_identity = ProductOperationIdentityRegistry(
        tmp_path / "restart-identity.sqlite3"
    )
    restart_identity.claim(
        "media-startup-collision",
        source_authority="foreign.audio_operation",
        source_locator="foreign:media-startup-collision",
    )
    # A saved record whose identity another owner holds no longer stops the start: it stays
    # saved and unlisted, and the other owner keeps the identity.
    restarted_with_collision = MediaAudioOperationAuthority(
        DurableJobDocumentStore(tmp_path / "restart.sqlite3"),
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=restart_identity
        ),
    )
    assert not restarted_with_collision._projected_operation_ids
    preserved = restart_store.load("media-audio:media-startup-collision")
    assert preserved.deleted is False

    # Acting on it later needs the registration too: recovery is refused and changes nothing.
    restarted_runtime = MediaAudioRuntime(
        ProductArtifactStore(tmp_path / "restart-artifacts"),
        DurableJobDocumentStore(tmp_path / "restart.sqlite3"),
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=restart_identity
        ),
    )
    imported = []
    restarted_runtime._import_output = lambda *args: imported.append(args)
    registry = build_application_service_registry(
        (build_media_audio_application_service_binding(restarted_runtime),)
    )
    refused = registry.invoke(
        "media.audio",
        _context(),
        {"action": "recover", "operation_id": "media-startup-collision"},
    )
    assert refused.status == 409
    assert refused.error_code == "media.audio.operation_identity_conflict"
    assert imported == []
    after = restart_store.load("media-audio:media-startup-collision")
    assert (after.revision, after.document) == (preserved.revision, preserved.document)
    assert not restarted_runtime.operations._projected_operation_ids


def test_piece4_the_render_holds_its_source_until_it_ends(tmp_path, monkeypatch):
    """storage-engine piece 4: the job's reference on its source is there while the render reads it and goes at
    every end; a hold a dead process left goes at recover; a source gone before the hold fails the job plainly."""
    registry, runtime, artifacts, operations, source = _system(tmp_path)
    original = runtime._source_path
    seen = []

    def watched(artifact_id):
        seen.append([(ref.owner_id, ref.purpose) for ref in artifacts.references(artifact_id)])
        return original(artifact_id)

    monkeypatch.setattr(runtime, "_source_path", watched)
    done = registry.invoke("media.audio", _context(), _payload(source.artifact_id))
    assert done.ok
    assert ("media-audio-operation-1", "media-audio-source") in seen[-1]
    assert list(artifacts.references(source.artifact_id)) == []

    from agent_rocko.product_artifacts import ProductArtifactReference
    artifacts.add_reference(ProductArtifactReference(
        "media-audio:media-audio-operation-1:source", source.artifact_id, "operation", "media-audio-operation-1",
        "media-audio-source", 1, None))  # As a process that died mid-render leaves it.
    recovered = registry.invoke("media.audio", _context(),
                                {"action": "recover", "operation_id": "media-audio-operation-1"})
    assert recovered.ok and list(artifacts.references(source.artifact_id)) == []

    def gone(reference):
        raise KeyError("artifact is missing")
    monkeypatch.setattr(artifacts, "ensure_reference", gone)
    missing = registry.invoke("media.audio", _context(), {
        **_payload(source.artifact_id), "operation_id": "media-audio-operation-2", "idempotency_key": "key-2"})
    assert missing.error_code == "media.audio.source_not_found" and missing.status == 404
    assert operations.load("media-audio:media-audio-operation-2").document["state"] == "failed"
