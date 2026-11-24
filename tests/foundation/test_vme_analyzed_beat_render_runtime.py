"""No-effect render analysis over persisted artifact-backed beat sources."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import VmeApplicationAuthority
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, empty_vme_project
from agent_rocko.vme_render_runtime import (
    VmeProjectRenderRuntime,
    VmeRenderRuntimeError,
)
from vme_core.audio_beat_analysis import (
    BEAT_ANALYSIS_BACKEND,
    BEAT_ANALYSIS_ENGINE_VERSION,
)


BEAT_MAP_MEDIA_TYPE = "application/vnd.agent-rocko.vme-beat-map+json"
BEAT_RECEIPT_MEDIA_TYPE = (
    "application/vnd.agent-rocko.vme-beat-analysis-receipt+json"
)
BEAT_PRODUCER = "agent-rocko.vme.beat-analysis"


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _string_values(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, dict):
        return tuple(
            item
            for nested in value.values()
            for item in _string_values(nested)
        )
    if isinstance(value, (list, tuple)):
        return tuple(item for nested in value for item in _string_values(nested))
    return ()


def _put_chain(store: ProductArtifactStore):
    source = store.put_bytes(
        b"RIFF\x04\x00\x00\x00WAVE",
        media_type="audio/wav",
        producer="render-analysis.fixture",
    )
    settings = {
        "algorithm": "onset_energy_v1",
        "frequency_focus": "full",
        "sensitivity": 0.65,
        "min_interval": 0.18,
        "max_beats": 16,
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
            "analysis_window_seconds": 1.0,
        },
        "algorithm": "onset_energy_v1",
        "sample_rate": 11025,
        "channels": 1,
        "sample_format": "f32le",
        "duration": 1.0,
        "estimated_bpm": 120.0,
        "beat_count": 2,
        "truncated": False,
        "streaming": {"energy_frames": 61, "peak_pcm_buffer_samples": 704},
        "beats": [
            {
                "time": 0.2,
                "strength": 0.95,
                "bar": 1,
                "beat": 1,
                "kind": "downbeat",
            },
            {
                "time": 0.7,
                "strength": 0.7,
                "bar": 1,
                "beat": 2,
                "kind": "beat",
            },
        ],
        "truncation": {
            "beat_limit_reached": False,
            "analysis_window_reached": False,
        },
    }
    request_sha256 = hashlib.sha256(
        _canonical_bytes(
            {
                "source_artifact_id": source.artifact_id,
                "settings": settings,
                "max_duration_seconds": 1.0,
            }
        )
    ).hexdigest()
    beat_artifact = store.put_bytes(
        _canonical_bytes(beat_map),
        media_type=BEAT_MAP_MEDIA_TYPE,
        producer=BEAT_PRODUCER,
        operation_id="beat-operation-render-analysis",
        job_id="vme-beats:beat-operation-render-analysis",
        parent_artifact_ids=(source.artifact_id,),
        provenance={
            "service": "vme.beats",
            "request_sha256": request_sha256,
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": BEAT_ANALYSIS_BACKEND,
        },
        metadata={
            "artifact_kind": "vme_beat_map",
            "beat_count": 2,
            "duration_seconds": 1.0,
            "source_mode": "audio_clip",
        },
    )
    resource_request_sha256 = "b" * 64
    receipt = {
        "schema_version": 1,
        "service": "vme.beats",
        "operation_id": "beat-operation-render-analysis",
        "request_sha256": request_sha256,
        "source_artifact_id": source.artifact_id,
        "beat_map_artifact_id": beat_artifact.artifact_id,
        "settings": settings,
        "analysis": {
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": BEAT_ANALYSIS_BACKEND,
            "frequency_focus": "full",
            "sample_rate": 11025,
            "duration": 1.0,
            "beat_count": 2,
            "estimated_bpm": 120.0,
            "truncated": False,
        },
        "outer_resource_activity": {
            "authority": "agent-rocko.global-resource-broker/creative-activity-v1",
            "resource_operation_id": "vme-beats-resource:" + "d" * 64,
            "capability_id": "vme.beats",
            "activity_kind": "media_job",
            "status": "active",
            "lease_id": "resource-lease-render-analysis",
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
            "lease_id": "resource-lease-render-analysis",
            "request_sha256": resource_request_sha256,
        },
        "h2_governed": True,
        "contained": True,
        "cas_persisted": True,
        "gpu_used": False,
        "paths_exposed": False,
    }
    receipt_artifact = store.put_bytes(
        _canonical_bytes(receipt),
        media_type=BEAT_RECEIPT_MEDIA_TYPE,
        producer=BEAT_PRODUCER,
        operation_id="beat-operation-render-analysis",
        job_id="vme-beats:beat-operation-render-analysis",
        parent_artifact_ids=(beat_artifact.artifact_id,),
        provenance={"service": "vme.beats", "request_sha256": request_sha256},
        metadata={"document_kind": "processing_receipt"},
    )

    tampered_receipt = json.loads(_canonical_bytes(receipt))
    tampered_receipt["contained"] = False
    tampered_receipt_artifact = store.put_bytes(
        _canonical_bytes(tampered_receipt),
        media_type=BEAT_RECEIPT_MEDIA_TYPE,
        producer=BEAT_PRODUCER,
        operation_id="beat-operation-render-analysis",
        job_id="vme-beats:beat-operation-render-analysis",
        # The document names the map, but its immutable manifest falsely
        # claims the source as parent. The consumer must reject this chain.
        parent_artifact_ids=(source.artifact_id,),
        provenance={"service": "vme.beats", "request_sha256": request_sha256},
        metadata={"document_kind": "processing_receipt"},
    )
    return source, beat_artifact, receipt_artifact, tampered_receipt_artifact


def _project(source: Any, beat_map_id: str, receipt_id: str) -> dict[str, Any]:
    project = empty_vme_project()
    project["output"].update(
        width=320,
        height=180,
        fps=24,
        filename="analyzed-beats.mp4",
        threads=1,
    )
    project["media_bin"] = [
        {
            "media_id": "beat-audio",
            "artifact_id": source.artifact_id,
            "sha256": source.sha256,
            "size_bytes": source.size_bytes,
            "media_type": source.media_type,
        }
    ]
    project["timeline"]["clips"] = [
        {
            "id": "beat-audio-clip",
            "type": "audio",
            "track": 1,
            "media_id": "beat-audio",
            "timeline_start": 0.0,
            "in_time": 0.0,
            "out_time": 1.0,
        }
    ]
    project["timeline"]["beat_sources"] = [
        {
            "id": "artifact-beats",
            "mode": "audio_clip",
            "audio_clip_id": "beat-audio-clip",
            "beat_map_artifact_id": beat_map_id,
            "processing_receipt_artifact_id": receipt_id,
            "offset": 0.0,
        }
    ]
    return project


def test_persisted_analyzed_beat_render_analysis_is_path_free_and_lineage_strict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    source, beat_map, receipt, tampered_receipt = _put_chain(artifacts)
    projects = AgentRockoVmeProjectStore(tmp_path / "projects")
    valid = projects.save_named(
        _project(source, beat_map.artifact_id, receipt.artifact_id),
        name="Qualified Beats",
        expected_revision=0,
    )
    tampered = projects.save_named(
        _project(source, beat_map.artifact_id, tampered_receipt.artifact_id),
        name="Tampered Beats",
        expected_revision=0,
    )
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "vme-application.sqlite3",
    )
    runtime = VmeProjectRenderRuntime(
        authority.load,
        artifacts,
        DurableJobDocumentStore(tmp_path / "vme-render.sqlite3"),
        process_runner=None,
        owner_instance_id="vme-analyzed-beat-render-test",
        ffmpeg_executable=str(tmp_path / "absent-ffmpeg"),
        ffprobe_executable=str(tmp_path / "absent-ffprobe"),
    )
    original_verify = artifacts.verify
    verify_counts: Counter[str] = Counter()

    def counted_verify(artifact_id: str, **kwargs: Any):
        verify_counts[artifact_id] += 1
        return original_verify(artifact_id, **kwargs)

    monkeypatch.setattr(artifacts, "verify", counted_verify)

    analyzed = runtime.analyze(
        {"kind": "named", "name": "Qualified Beats"},
        expected_revision=valid["revision"],
        expected_change_token=None,
    )

    assert analyzed["starts_process"] is False
    assert analyzed["execution_ready"] is False
    assert "vme.render.global_resource_broker_unavailable" in analyzed[
        "availability"
    ]["blockers"]
    assert runtime.process_runner is None
    assert analyzed["input_artifact_ids"] == (source.artifact_id,)
    assert analyzed["dependency_artifact_ids"] == (
        source.artifact_id,
        beat_map.artifact_id,
        receipt.artifact_id,
    )
    assert [item["artifact_id"] for item in analyzed["inputs"]] == [
        source.artifact_id
    ]
    assert beat_map.artifact_id not in analyzed["input_artifact_ids"]
    assert receipt.artifact_id not in analyzed["input_artifact_ids"]
    assert verify_counts == Counter(
        {
            source.artifact_id: 1,
            beat_map.artifact_id: 1,
            receipt.artifact_id: 1,
        }
    )

    summary = analyzed["analyzed_beat_attachments"]
    assert summary["attachment_count"] == 1
    assert summary["dependency_artifact_ids"] == [
        source.artifact_id,
        beat_map.artifact_id,
        receipt.artifact_id,
    ]
    assert summary["beat_content_inlined"] is False
    assert summary["paths_exposed"] is False
    assert summary["attachments"][0]["beat_map_artifact_id"] == beat_map.artifact_id
    assert summary["attachments"][0]["processing_receipt_artifact_id"] == (
        receipt.artifact_id
    )
    serialized = json.dumps(analyzed, sort_keys=True)
    assert all(str(tmp_path) not in value for value in _string_values(analyzed))
    assert '"beats"' not in serialized
    assert '"events"' not in serialized
    assert "relative_path" not in serialized
    assert "fencing_token" not in serialized

    with pytest.raises(VmeRenderRuntimeError, match="incorrect map lineage"):
        runtime.analyze(
            {"kind": "named", "name": "Tampered Beats"},
            expected_revision=tampered["revision"],
            expected_change_token=None,
        )
