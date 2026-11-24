from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from agent_rocko.product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactStore,
)
from agent_rocko.vme_beat_artifacts import (
    VME_BEAT_ARTIFACT_PRODUCER,
    VME_BEAT_MAP_MAX_BYTES,
    VME_BEAT_MAP_MEDIA_TYPE,
    VME_BEAT_RECEIPT_MEDIA_TYPE,
    VmeBeatArtifactError,
    load_vme_beat_attachments,
)
from vme_core.audio_beat_analysis import (
    BEAT_ANALYSIS_BACKEND,
    BEAT_ANALYSIS_ENGINE_VERSION,
)
from vme_core.audio_beat_attachments import AudioBeatAttachmentError


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _fixture(
    tmp_path: Path,
    *,
    source_count: int = 1,
    map_bytes: bytes | None = None,
    mutate_map: Any = None,
    mutate_receipt: Any = None,
) -> tuple[ProductArtifactStore, dict[str, Any], Any, Any, Any]:
    store = ProductArtifactStore(
        tmp_path / "artifacts",
        max_artifact_bytes=16 * 1024 * 1024,
    )
    source = store.put_bytes(
        b"RIFF\x04\x00\x00\x00WAVE",
        media_type="audio/wav",
        producer="fixture.audio",
    )
    settings = {
        "algorithm": "onset_energy_v1",
        "frequency_focus": "mid",
        "sensitivity": 0.65,
        "min_interval": 0.18,
        "max_beats": 128,
    }
    beat_map = {
        "schema": "vme.beat-map/2",
        "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
        "analysis_backend": BEAT_ANALYSIS_BACKEND,
        "source": {
            "mode": "audio_clip",
            "analysis": settings,
            "artifact_id": source.artifact_id,
            "input_bytes": source.size_bytes,
            "analysis_window_seconds": 2.0,
        },
        "algorithm": "onset_energy_v1",
        "sample_rate": 11_025,
        "channels": 1,
        "sample_format": "f32le",
        "duration": 2.0,
        "estimated_bpm": 120.0,
        "beat_count": 4,
        "truncated": False,
        "streaming": {"energy_frames": 124, "peak_pcm_buffer_samples": 704},
        "beats": [
            {"time": 0.2, "strength": 0.95, "bar": 1, "beat": 1, "kind": "downbeat"},
            {"time": 0.7, "strength": 0.70, "bar": 1, "beat": 2, "kind": "beat"},
            {"time": 1.2, "strength": 0.80, "bar": 1, "beat": 3, "kind": "strong"},
            {"time": 1.7, "strength": 0.65, "bar": 1, "beat": 4, "kind": "beat"},
        ],
        "truncation": {
            "beat_limit_reached": False,
            "analysis_window_reached": False,
        },
    }
    if mutate_map is not None:
        mutate_map(beat_map)
    request_sha256 = hashlib.sha256(
        _json_bytes(
            {
                "source_artifact_id": source.artifact_id,
                "settings": settings,
                "max_duration_seconds": 2.0,
            }
        )
    ).hexdigest()
    beat_artifact = store.put_bytes(
        _json_bytes(beat_map) if map_bytes is None else map_bytes,
        media_type=VME_BEAT_MAP_MEDIA_TYPE,
        producer=VME_BEAT_ARTIFACT_PRODUCER,
        operation_id="beat-operation-1",
        job_id="vme-beats:beat-operation-1",
        parent_artifact_ids=(source.artifact_id,),
        provenance={
            "service": "vme.beats",
            "request_sha256": request_sha256,
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": BEAT_ANALYSIS_BACKEND,
        },
        metadata={
            "artifact_kind": "vme_beat_map",
            "beat_count": beat_map["beat_count"],
            "duration_seconds": beat_map["duration"],
            "source_mode": "audio_clip",
        },
    )
    resource_request_sha256 = "b" * 64
    receipt = {
        "schema_version": 1,
        "service": "vme.beats",
        "operation_id": "beat-operation-1",
        "request_sha256": request_sha256,
        "source_artifact_id": source.artifact_id,
        "beat_map_artifact_id": beat_artifact.artifact_id,
        "settings": settings,
        "analysis": {
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": BEAT_ANALYSIS_BACKEND,
            "frequency_focus": "mid",
            "sample_rate": 11_025,
            "duration": 2.0,
            "beat_count": 4,
            "estimated_bpm": 120.0,
            "truncated": False,
        },
        "outer_resource_activity": {
            "authority": "agent-rocko.global-resource-broker/creative-activity-v1",
            "resource_operation_id": "vme-beats-resource:" + "d" * 64,
            "capability_id": "vme.beats",
            "activity_kind": "media_job",
            "status": "active",
            "lease_id": "resource-lease-1",
            "request_sha256": resource_request_sha256,
            "scope": "source_verify_decode_analyze_persist_cleanup",
            "external_job_attached": True,
        },
        "decode_process": {
            "status": "completed",
            "command_sha256": "c" * 64,
            "returncode": 0,
            "started_at_ns": 1,
            "completed_at_ns": 2,
            "log_sha256": "e" * 64,
            "log_bytes": 0,
            "log_truncated": False,
            "lease_id": "resource-lease-1",
            "request_sha256": resource_request_sha256,
        },
        "h2_governed": True,
        "contained": True,
        "cas_persisted": True,
        "gpu_used": False,
        "paths_exposed": False,
    }
    if mutate_receipt is not None:
        mutate_receipt(receipt)
    receipt_artifact = store.put_bytes(
        _json_bytes(receipt),
        media_type=VME_BEAT_RECEIPT_MEDIA_TYPE,
        producer=VME_BEAT_ARTIFACT_PRODUCER,
        operation_id="beat-operation-1",
        job_id="vme-beats:beat-operation-1",
        parent_artifact_ids=(beat_artifact.artifact_id,),
        provenance={"service": "vme.beats", "request_sha256": request_sha256},
        metadata={"document_kind": "processing_receipt"},
    )
    project = {
        "media_bin": [
            {
                "media_id": "audio-media-1",
                "artifact_id": source.artifact_id,
                "sha256": source.sha256,
                "size_bytes": source.size_bytes,
                "media_type": source.media_type,
            }
        ],
        "timeline": {
            "tracks": [{"track": 1, "type": "audio"}],
            "clips": [
                {
                    "id": "audio-clip-1",
                    "type": "audio",
                    "track": 1,
                    "media_id": "audio-media-1",
                    "timeline_start": 0.0,
                    "in_time": 0.0,
                    "out_time": 2.0,
                }
            ],
            "beat_sources": [
                {
                    "id": f"analyzed-{index + 1}",
                    "mode": "audio_clip",
                    "audio_clip_id": "audio-clip-1",
                    "beat_map_artifact_id": beat_artifact.artifact_id,
                    "processing_receipt_artifact_id": receipt_artifact.artifact_id,
                    "offset": index * 0.1,
                }
                for index in range(source_count)
            ],
        },
    }
    return store, project, source, beat_artifact, receipt_artifact


def test_loader_deduplicates_per_call_reverifies_between_calls_and_stays_content_free(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, project, source, beat_map, receipt = _fixture(tmp_path, source_count=2)
    original_verify = store.verify
    original_iter_verified_range = store.iter_verified_range
    verify_counts: Counter[str] = Counter()
    read_counts: Counter[str] = Counter()

    def counted_verify(artifact_id: str, **kwargs: Any):
        verify_counts[artifact_id] += 1
        return original_verify(artifact_id, **kwargs)

    def counted_iter_verified_range(manifest: Any, **kwargs: Any):
        read_counts[manifest.artifact_id] += 1
        yield from original_iter_verified_range(manifest, **kwargs)

    monkeypatch.setattr(store, "verify", counted_verify)
    monkeypatch.setattr(store, "iter_verified_range", counted_iter_verified_range)
    loaded = load_vme_beat_attachments(project, store)

    assert len(loaded.attachments) == 2
    assert len(loaded.attachments[0].events) == 4
    assert loaded.attachments[1].offset == 0.1
    assert verify_counts == Counter(
        {source.artifact_id: 1, beat_map.artifact_id: 1, receipt.artifact_id: 1}
    )
    assert read_counts == Counter(
        {beat_map.artifact_id: 1, receipt.artifact_id: 1}
    )
    assert loaded.dependency_artifact_ids == (
        source.artifact_id,
        beat_map.artifact_id,
        receipt.artifact_id,
    )
    public = loaded.public_summary()
    serialized = json.dumps(public, sort_keys=True)
    assert public["attachment_count"] == 2
    assert public["beat_content_inlined"] is False
    assert '"beats"' not in serialized
    assert '"events"' not in serialized
    assert "fencing_token" not in serialized
    assert "relative_path" not in serialized
    with pytest.raises(FrozenInstanceError):
        loaded.attachments = ()  # type: ignore[misc]

    assert load_vme_beat_attachments(project, store) == loaded
    assert verify_counts == Counter(
        {source.artifact_id: 2, beat_map.artifact_id: 2, receipt.artifact_id: 2}
    )
    assert read_counts == Counter(
        {beat_map.artifact_id: 2, receipt.artifact_id: 2}
    )


def test_already_verified_source_bypasses_source_store_but_pair_still_reverifies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, project, source, beat_map, receipt = _fixture(tmp_path, source_count=2)
    verified_source = store.verify(source.artifact_id)
    original_require = store.require
    original_verify = store.verify
    require_counts: Counter[str] = Counter()
    verify_counts: Counter[str] = Counter()

    def counted_require(artifact_id: str):
        require_counts[artifact_id] += 1
        return original_require(artifact_id)

    def counted_verify(artifact_id: str, **kwargs: Any):
        verify_counts[artifact_id] += 1
        return original_verify(artifact_id, **kwargs)

    monkeypatch.setattr(store, "require", counted_require)
    monkeypatch.setattr(store, "verify", counted_verify)
    loaded = load_vme_beat_attachments(
        project,
        store,
        verified_source_manifests=MappingProxyType(
            {source.artifact_id: verified_source}
        ),
    )

    assert len(loaded.attachments) == 2
    assert require_counts[source.artifact_id] == 0
    assert verify_counts[source.artifact_id] == 0
    assert verify_counts[beat_map.artifact_id] == 1
    assert verify_counts[receipt.artifact_id] == 1
    assert loaded.dependency_artifact_ids == (
        source.artifact_id,
        beat_map.artifact_id,
        receipt.artifact_id,
    )


@pytest.mark.parametrize(
    "case",
    (
        "mapping_type",
        "invalid_key",
        "key_identity",
        "wrong_manifest_type",
        "size_drift",
        "media_drift",
    ),
)
def test_already_verified_source_mapping_rejects_invalid_or_drifted_facts_without_io(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    store, project, source, _beat_map, _receipt = _fixture(tmp_path)
    verified_source = store.verify(source.artifact_id)
    if case == "mapping_type":
        supplied: Any = [(source.artifact_id, verified_source)]
    elif case == "invalid_key":
        supplied = {"not-an-artifact": verified_source}
    elif case == "key_identity":
        supplied = {"sha256:" + "0" * 64: verified_source}
    elif case == "wrong_manifest_type":
        supplied = {source.artifact_id: {"artifact_id": source.artifact_id}}
    elif case == "size_drift":
        supplied = {
            source.artifact_id: replace(
                verified_source,
                size_bytes=verified_source.size_bytes + 1,
            )
        }
    else:
        supplied = {
            source.artifact_id: replace(
                verified_source,
                media_type="application/octet-stream",
            )
        }

    def forbidden_io(*_args: Any, **_kwargs: Any):
        raise AssertionError("invalid supplied source facts must fail before store I/O")

    monkeypatch.setattr(store, "require", forbidden_io)
    monkeypatch.setattr(store, "verify", forbidden_io)
    expected_error = TypeError if case == "mapping_type" else VmeBeatArtifactError
    with pytest.raises(expected_error):
        load_vme_beat_attachments(
            project,
            store,
            verified_source_manifests=supplied,
        )


@pytest.mark.parametrize(
    "case",
    (
        "map_media_type",
        "map_producer",
        "map_job",
        "map_parent",
        "map_provenance",
        "map_metadata",
        "receipt_operation",
        "receipt_media_type",
    ),
)
def test_loader_rejects_each_exact_manifest_and_operation_lineage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    store, project, source, beat_map, receipt = _fixture(tmp_path)
    original_require = store.require

    def altered_require(artifact_id: str):
        manifest = original_require(artifact_id)
        if case.startswith("map_") and artifact_id == beat_map.artifact_id:
            changes: dict[str, Any]
            if case == "map_media_type":
                changes = {"media_type": "application/json"}
            elif case == "map_producer":
                changes = {"producer": "untrusted.producer"}
            elif case == "map_job":
                changes = {"job_id": "vme-beats:wrong-operation"}
            elif case == "map_parent":
                changes = {"parent_artifact_ids": ("sha256:" + "0" * 64,)}
            elif case == "map_provenance":
                changes = {"provenance": {**manifest.provenance, "extra": True}}
            else:
                changes = {"metadata": {**manifest.metadata, "extra": True}}
            return replace(manifest, **changes)
        if case.startswith("receipt_") and artifact_id == receipt.artifact_id:
            if case == "receipt_operation":
                return replace(manifest, operation_id="wrong-operation")
            return replace(manifest, media_type="application/json")
        return manifest

    monkeypatch.setattr(store, "require", altered_require)
    with pytest.raises(VmeBeatArtifactError):
        load_vme_beat_attachments(project, store)

    assert store.require(source.artifact_id) == source


def test_loader_rejects_project_source_size_drift_before_reading_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, project, _source, beat_map, receipt = _fixture(tmp_path)
    project["media_bin"][0]["size_bytes"] += 1
    verified: list[str] = []
    original_verify = store.verify

    def counted_verify(artifact_id: str, **kwargs: Any):
        verified.append(artifact_id)
        return original_verify(artifact_id, **kwargs)

    monkeypatch.setattr(store, "verify", counted_verify)
    with pytest.raises(VmeBeatArtifactError, match="project media identity"):
        load_vme_beat_attachments(project, store)
    assert beat_map.artifact_id not in verified
    assert receipt.artifact_id not in verified


def test_loader_rejects_duplicate_key_json_and_oversize_before_verification(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    duplicate_store, duplicate_project, *_ = _fixture(
        tmp_path / "duplicate",
        map_bytes=b'{"schema":"vme.beat-map/2","schema":"vme.beat-map/2"}',
    )
    with pytest.raises(VmeBeatArtifactError, match="strict bounded JSON"):
        load_vme_beat_attachments(duplicate_project, duplicate_store)

    oversize_store, oversize_project, _source, beat_map, _receipt = _fixture(
        tmp_path / "oversize",
        map_bytes=b"{" + b" " * VME_BEAT_MAP_MAX_BYTES,
    )
    original_verify = oversize_store.verify
    verified: list[str] = []

    def counted_verify(artifact_id: str, **kwargs: Any):
        verified.append(artifact_id)
        return original_verify(artifact_id, **kwargs)

    monkeypatch.setattr(oversize_store, "verify", counted_verify)
    with pytest.raises(VmeBeatArtifactError, match="exceeds its byte limit"):
        load_vme_beat_attachments(oversize_project, oversize_store)
    assert beat_map.artifact_id not in verified


@pytest.mark.parametrize(
    "private_key",
    ("fencing_token", "resource_fencing_token", "source_path", "binary_path"),
)
def test_loader_rejects_private_authority_and_path_keys_recursively(
    tmp_path: Path,
    private_key: str,
) -> None:
    if private_key.endswith("fencing_token"):

        def mutate_receipt(receipt: dict[str, Any]) -> None:
            receipt["outer_resource_activity"][private_key] = 7

        store, project, *_ = _fixture(
            tmp_path,
            mutate_receipt=mutate_receipt,
        )
    else:

        def mutate_map(beat_map: dict[str, Any]) -> None:
            beat_map["source"][private_key] = "private/source.wav"

        store, project, *_ = _fixture(tmp_path, mutate_map=mutate_map)

    with pytest.raises(VmeBeatArtifactError, match="forbidden private key"):
        load_vme_beat_attachments(project, store)


def test_loader_preserves_cancellation_and_core_rejects_partial_before_cas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, project, *_ = _fixture(tmp_path)
    with pytest.raises(ProductArtifactCancellationError):
        load_vme_beat_attachments(project, store, cancel_check=lambda: True)

    del project["timeline"]["beat_sources"][0][
        "processing_receipt_artifact_id"
    ]
    calls = 0

    def forbidden_verify(*_args: Any, **_kwargs: Any):
        nonlocal calls
        calls += 1
        raise AssertionError("CAS must not be touched for a partial descriptor")

    monkeypatch.setattr(store, "verify", forbidden_verify)
    with pytest.raises(AudioBeatAttachmentError, match="fields differ"):
        load_vme_beat_attachments(project, store)
    assert calls == 0
