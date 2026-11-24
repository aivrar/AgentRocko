from __future__ import annotations

import hashlib
import copy
import json
from dataclasses import replace

import pytest

from vme_core.audio_beat_attachments import (
    AUDIO_BEAT_ARTIFACT_PRODUCER,
    AUDIO_BEAT_MAP_MEDIA_TYPE,
    AUDIO_BEAT_RECEIPT_MEDIA_TYPE,
    AudioBeatArtifactFacts,
    AudioBeatArtifactPairFacts,
    AudioBeatAttachmentError,
    MAX_AUDIO_BEAT_ATTACHMENT_SOURCES,
    collect_audio_beat_attachment_requests,
    qualify_audio_beat_attachment,
)


SOURCE_ID = "sha256:" + "a" * 64
MAP_ID = "sha256:" + "b" * 64
RECEIPT_ID = "sha256:" + "c" * 64
OPERATION_ID = "beat-operation-1"
RESOURCE_REQUEST_SHA256 = "d" * 64


def _canonical_hash(value):
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _descriptor(mode="audio_clip", *, source_id="beat-source-1"):
    value = {
        "id": source_id,
        "mode": mode,
        "beat_map_artifact_id": MAP_ID,
        "processing_receipt_artifact_id": RECEIPT_ID,
        "offset": 0.125,
    }
    if mode == "audio_clip":
        value["audio_clip_id"] = "music-clip"
    elif mode == "audio_track":
        value["audio_track"] = 1
    return value


def _project(mode="audio_clip"):
    return {
        "schema": "vme.project",
        "version": 1,
        "revision": 1,
        "output": {"width": 1280, "height": 720, "fps": 30, "filename": "x.mp4"},
        "media_bin": [
            {
                "media_id": "music",
                "artifact_id": SOURCE_ID,
                "sha256": SOURCE_ID.removeprefix("sha256:"),
                "size_bytes": 4096,
                "media_type": "audio/wav",
            }
        ],
        "timeline": {
            "tracks": [
                {"track": 0, "type": "video"},
                {"track": 1, "type": "audio"},
            ],
            "clips": [
                {
                    "id": "music-clip",
                    "type": "audio",
                    "track": 1,
                    "media_id": "music",
                    "timeline_start": 2.0,
                    "in_time": 0.25,
                    "out_time": 2.25,
                }
            ],
            "transitions": [],
            "transition_pairs": [],
            "beat_sources": [
                {
                    "id": "manual-source",
                    "mode": "manual_bpm",
                    "bpm": 120,
                },
                _descriptor(mode),
            ],
        },
    }


def _documents(request):
    settings = {
        "algorithm": "onset_energy_v1",
        "frequency_focus": "full",
        "sensitivity": 0.65,
        "min_interval": 0.18,
        "max_beats": 20_000,
    }
    events = [
        {"time": 0.5, "strength": 0.9, "bar": 1, "beat": 1, "kind": "downbeat"},
        {"time": 1.0, "strength": 0.5, "bar": 1, "beat": 2, "kind": "beat"},
        {"time": 1.5, "strength": 0.8, "bar": 1, "beat": 3, "kind": "strong"},
        {"time": 2.0, "strength": 0.6, "bar": 1, "beat": 4, "kind": "beat"},
    ]
    beat_map = {
        "schema": "vme.beat-map/2",
        "engine_version": "onset_energy_streaming_v2-ar2",
        "analysis_backend": "rolling_mapmul_rms_v1",
        "source": {
            "mode": "audio_clip",
            "analysis": settings,
            "artifact_id": request.source_artifact_id,
            "input_bytes": request.source_size_bytes,
            "analysis_window_seconds": 3.0,
        },
        "algorithm": "onset_energy_v1",
        "sample_rate": 11_025,
        "channels": 1,
        "sample_format": "f32le",
        "duration": 3.0,
        "estimated_bpm": 120.0,
        "beat_count": len(events),
        "truncated": False,
        "streaming": {"energy_frames": 100, "peak_pcm_buffer_samples": 1400},
        "beats": events,
        "truncation": {
            "beat_limit_reached": False,
            "analysis_window_reached": False,
        },
    }
    request_sha256 = _canonical_hash(
        {
            "source_artifact_id": request.source_artifact_id,
            "settings": settings,
            "max_duration_seconds": 3.0,
        }
    )
    receipt = {
        "schema_version": 1,
        "service": "vme.beats",
        "operation_id": OPERATION_ID,
        "request_sha256": request_sha256,
        "source_artifact_id": request.source_artifact_id,
        "beat_map_artifact_id": MAP_ID,
        "settings": settings,
        "analysis": {
            "engine_version": "onset_energy_streaming_v2-ar2",
            "analysis_backend": "rolling_mapmul_rms_v1",
            "frequency_focus": "full",
            "sample_rate": 11_025,
            "duration": 3.0,
            "beat_count": len(events),
            "estimated_bpm": 120.0,
            "truncated": False,
        },
        "outer_resource_activity": {
            "authority": "agent-rocko.global-resource-broker/creative-activity-v1",
            "resource_operation_id": "beat-operation-1:activity",
            "capability_id": "vme.beats",
            "activity_kind": "media_job",
            "status": "active",
            "lease_id": "lease:beat-operation-1",
            "request_sha256": RESOURCE_REQUEST_SHA256,
            "scope": "source_verify_decode_analyze_persist_cleanup",
            "external_job_attached": True,
        },
        "decode_process": {
            "status": "completed",
            "command_sha256": "e" * 64,
            "returncode": 0,
            "started_at_ns": 10,
            "completed_at_ns": 20,
            "log_sha256": "f" * 64,
            "log_bytes": 0,
            "log_truncated": False,
            "lease_id": "lease:beat-operation-1",
            "request_sha256": RESOURCE_REQUEST_SHA256,
        },
        "h2_governed": True,
        "contained": True,
        "cas_persisted": True,
        "gpu_used": False,
        "paths_exposed": False,
    }
    return beat_map, receipt


def _pair(request, *, beat_map=None, receipt=None):
    default_map, default_receipt = _documents(request)
    beat_map = default_map if beat_map is None else beat_map
    receipt = default_receipt if receipt is None else receipt
    return AudioBeatArtifactPairFacts(
        beat_map=AudioBeatArtifactFacts(
            MAP_ID,
            AUDIO_BEAT_MAP_MEDIA_TYPE,
            len(json.dumps(beat_map).encode()),
            AUDIO_BEAT_ARTIFACT_PRODUCER,
            OPERATION_ID,
            (SOURCE_ID,),
            beat_map,
        ),
        processing_receipt=AudioBeatArtifactFacts(
            RECEIPT_ID,
            AUDIO_BEAT_RECEIPT_MEDIA_TYPE,
            len(json.dumps(receipt).encode()),
            AUDIO_BEAT_ARTIFACT_PRODUCER,
            OPERATION_ID,
            (MAP_ID,),
            receipt,
        ),
    )


@pytest.mark.parametrize("mode", ["audio_clip", "audio_track"])
def test_collector_resolves_both_strict_descriptor_forms(mode):
    requests = collect_audio_beat_attachment_requests(_project(mode))

    assert len(requests) == 1
    request = requests[0]
    assert request.mode == mode
    assert request.source_clip_id == "music-clip"
    assert request.source_track == 1
    assert request.source_media_id == "music"
    assert request.source_artifact_id == SOURCE_ID
    assert request.source_size_bytes == 4096
    assert request.source_timeline_start == 2.0
    assert request.source_in_time == 0.25
    assert request.source_out_time == 2.25
    assert request.beat_map_artifact_id == MAP_ID
    assert request.processing_receipt_artifact_id == RECEIPT_ID
    assert request.offset == 0.125

    without_offset = _project(mode)
    without_offset["timeline"]["beat_sources"][1].pop("offset")
    assert collect_audio_beat_attachment_requests(without_offset)[0].offset == 0.0


def _combined_track_project():
    project = _project("audio_track")
    timeline = project["timeline"]
    second = {**timeline["clips"][0], "id": "music-second", "timeline_start": 6.0, "in_time": 1.0}
    timeline["clips"].append(second)
    timeline["beat_sources"] = [{"id": "combined", "mode": "audio_track", "audio_track": 1, "offset": 0.125,
        "attachments": [{"audio_clip_id": clip["id"], "beat_map_artifact_id": MAP_ID,
                         "processing_receipt_artifact_id": RECEIPT_ID} for clip in timeline["clips"]]}]
    return project


def test_combined_track_requests_keep_each_trim_placement_and_verified_source():
    project = _combined_track_project()
    requests = collect_audio_beat_attachment_requests(project)
    assert [(item.source_clip_id, item.source_timeline_start, item.source_in_time, item.source_out_time)
            for item in requests] == [("music-clip", 2.0, 0.25, 2.25), ("music-second", 6.0, 1.0, 2.25)]
    qualified = [qualify_audio_beat_attachment(item, _pair(item)) for item in requests]
    assert [event.time for event in qualified[1].events] == [1.0, 1.5, 2.0]
    project["media_bin"].append({**project["media_bin"][0], "media_id": "different",
        "artifact_id": "sha256:" + "e" * 64, "sha256": "e" * 64})
    project["timeline"]["clips"][1]["media_id"] = "different"
    unproved = collect_audio_beat_attachment_requests(project)[1]
    with pytest.raises(AudioBeatAttachmentError, match="lineage"):
        qualify_audio_beat_attachment(unproved, _pair(requests[0]))


def test_combined_track_keeps_verified_silent_trim_inactive_without_changing_legacy_rules():
    project = _combined_track_project()
    project["timeline"]["clips"][0].update(in_time=2.25, out_time=2.5)
    request = collect_audio_beat_attachment_requests(project)[0]
    assert qualify_audio_beat_attachment(request, _pair(request)).events == ()
    with pytest.raises(AudioBeatAttachmentError, match="no qualified analyzed"):
        qualify_audio_beat_attachment(replace(request, combined_events=False), _pair(request))


@pytest.mark.parametrize("mutation", [
    lambda p: p["timeline"]["beat_sources"][0]["attachments"].pop(),
    lambda p: p["timeline"]["beat_sources"][0]["attachments"].append(copy.deepcopy(p["timeline"]["beat_sources"][0]["attachments"][0])),
    lambda p: p["timeline"]["beat_sources"][0]["attachments"][0].update(audio_clip_id="unknown"),
    lambda p: p["timeline"]["beat_sources"][0]["attachments"][0].pop("processing_receipt_artifact_id"),
    lambda p: p["timeline"]["clips"][0].update(placeholder={"state": "pending"}),
    lambda p: p["timeline"]["beat_sources"][0].update(beat_map_artifact_id=MAP_ID),
])
def test_combined_track_rejects_incomplete_ambiguous_or_unresolved_members(mutation):
    project = _combined_track_project()
    mutation(project)
    with pytest.raises(AudioBeatAttachmentError):
        collect_audio_beat_attachment_requests(project)


def test_empty_existing_track_is_distinct_from_unknown_track_and_attachment_overflow():
    project = _combined_track_project()
    project["timeline"]["clips"] = []
    project["timeline"]["beat_sources"][0]["attachments"] = []
    assert collect_audio_beat_attachment_requests(project) == ()
    project["timeline"]["beat_sources"][0]["audio_track"] = 99
    with pytest.raises(AudioBeatAttachmentError, match="audio track"):
        collect_audio_beat_attachment_requests(project)
    project = _combined_track_project()
    original = project["timeline"]["beat_sources"][0]
    project["timeline"]["beat_sources"] = [{**original, "id": f"source-{i}"} for i in range(9)]
    with pytest.raises(AudioBeatAttachmentError, match="attachment count"):
        collect_audio_beat_attachment_requests(project)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda row: row.update(path="C:/private/map.json"),
        lambda row: row.update(audio_track=1),
        lambda row: row.update(mode="generated"),
        lambda row: row.update(mode="mix"),
        lambda row: row.update(mode="future_mode"),
    ],
)
def test_collector_rejects_extra_ambiguous_and_unqualified_descriptors(mutation):
    project = _project()
    mutation(project["timeline"]["beat_sources"][1])

    with pytest.raises(AudioBeatAttachmentError):
        collect_audio_beat_attachment_requests(project)


def test_collector_rejects_nested_ambiguous_and_overbound_sources():
    nested = _project()
    nested["timeline"]["clips"][0]["beat_sources"] = [_descriptor()]
    with pytest.raises(AudioBeatAttachmentError, match="timeline level"):
        collect_audio_beat_attachment_requests(nested)

    ambiguous = _project("audio_track")
    second = dict(ambiguous["timeline"]["clips"][0], id="music-clip-2")
    ambiguous["timeline"]["clips"].append(second)
    with pytest.raises(AudioBeatAttachmentError, match="exactly one"):
        collect_audio_beat_attachment_requests(ambiguous)

    overbound = _project()
    overbound["timeline"]["beat_sources"] = [
        _descriptor(source_id=f"source-{index}")
        for index in range(MAX_AUDIO_BEAT_ATTACHMENT_SOURCES + 1)
    ]
    with pytest.raises(AudioBeatAttachmentError, match="count"):
        collect_audio_beat_attachment_requests(overbound)


def test_qualifier_returns_only_immutable_path_free_semantic_facts():
    request = collect_audio_beat_attachment_requests(_project())[0]
    pair = _pair(request)

    qualified = qualify_audio_beat_attachment(request, pair)

    assert qualified.source_clip_id == "music-clip"
    assert qualified.source_timeline_start == 2.0
    assert qualified.source_in_time == 0.25
    assert qualified.source_out_time == 2.25
    assert qualified.map_duration == 3.0
    assert [event.time for event in qualified.events] == [0.5, 1.0, 1.5, 2.0]
    assert qualified.analysis_request_sha256 != RESOURCE_REQUEST_SHA256
    assert not hasattr(qualified, "path")
    assert not hasattr(qualified, "estimated_bpm")
    assert not hasattr(qualified, "document")
    pair.beat_map.document["beats"].clear()
    assert len(qualified.events) == 4


@pytest.mark.parametrize(
    "mutation",
    [
        lambda beat_map, receipt: beat_map.update(path="/private/map.json"),
        lambda beat_map, receipt: beat_map.update(truncated=True),
        lambda beat_map, receipt: beat_map["truncation"].update(
            beat_limit_reached=True
        ),
        lambda beat_map, receipt: beat_map.update(beat_count=3),
        lambda beat_map, receipt: beat_map["beats"][1].update(time=0.5),
        lambda beat_map, receipt: beat_map["beats"][0].update(time=float("nan")),
        lambda beat_map, receipt: beat_map["source"].update(
            artifact_id="sha256:" + "9" * 64
        ),
        lambda beat_map, receipt: receipt["analysis"].update(duration=2.5),
        lambda beat_map, receipt: receipt.update(relative_path="private.json"),
        lambda beat_map, receipt: receipt["decode_process"].update(
            request_sha256="9" * 64
        ),
    ],
)
def test_qualifier_rejects_nonexact_map_and_receipt_documents(mutation):
    request = collect_audio_beat_attachment_requests(_project())[0]
    beat_map, receipt = _documents(request)
    mutation(beat_map, receipt)

    with pytest.raises(AudioBeatAttachmentError):
        qualify_audio_beat_attachment(
            request, _pair(request, beat_map=beat_map, receipt=receipt)
        )


def test_qualifier_rejects_crossed_lineage_empty_selection_and_event_overflow():
    request = collect_audio_beat_attachment_requests(_project())[0]
    pair = _pair(request)
    crossed = AudioBeatArtifactPairFacts(
        beat_map=replace(pair.beat_map, parent_artifact_ids=(RECEIPT_ID,)),
        processing_receipt=pair.processing_receipt,
    )
    with pytest.raises(AudioBeatAttachmentError, match="lineage"):
        qualify_audio_beat_attachment(request, crossed)

    beat_map, receipt = _documents(request)
    beat_map["beats"] = []
    beat_map["beat_count"] = 0
    beat_map["estimated_bpm"] = None
    receipt["analysis"]["beat_count"] = 0
    receipt["analysis"]["estimated_bpm"] = None
    with pytest.raises(AudioBeatAttachmentError, match="no qualified"):
        qualify_audio_beat_attachment(
            request, _pair(request, beat_map=beat_map, receipt=receipt)
        )

    beat_map, receipt = _documents(request)
    beat_map["beats"] = [beat_map["beats"][0]] * 20_001
    beat_map["beat_count"] = 20_001
    with pytest.raises(AudioBeatAttachmentError, match="count"):
        qualify_audio_beat_attachment(
            request, _pair(request, beat_map=beat_map, receipt=receipt)
        )
