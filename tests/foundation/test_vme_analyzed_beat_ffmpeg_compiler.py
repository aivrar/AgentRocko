"""Pure analyzed-beat integration at the VME FFmpeg compiler boundary."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from agent_rocko.vme_ffmpeg_compiler import (
    VmeFfmpegCompileError,
    VmeMediaProbe,
    compile_vme_ffmpeg_plan,
)
from agent_rocko.vme_project_store import empty_vme_project
from vme_core.audio_beat_attachments import (
    AudioBeatEvent,
    QualifiedAudioBeatAttachment,
)


IMAGE_ARTIFACT_ID = "sha256:" + "a" * 64
AUDIO_ARTIFACT_ID = "sha256:" + "b" * 64
BEAT_MAP_ARTIFACT_ID = "sha256:" + "c" * 64
RECEIPT_ARTIFACT_ID = "sha256:" + "d" * 64


def _attachment() -> QualifiedAudioBeatAttachment:
    return QualifiedAudioBeatAttachment(
        source_id="analyzed-music",
        mode="audio_clip",
        source_clip_id="music-clip",
        source_track=1,
        source_media_id="music-media",
        source_artifact_id=AUDIO_ARTIFACT_ID,
        source_size_bytes=512,
        source_timeline_start=0.0,
        source_in_time=0.0,
        source_out_time=3.0,
        beat_map_artifact_id=BEAT_MAP_ARTIFACT_ID,
        processing_receipt_artifact_id=RECEIPT_ARTIFACT_ID,
        analysis_operation_id="beat-analysis-1",
        analysis_request_sha256="e" * 64,
        map_duration=3.0,
        offset=0.0,
        events=(
            AudioBeatEvent(time=0.5, strength=0.75, bar=1, beat=1, kind="downbeat"),
            AudioBeatEvent(time=1.75, strength=0.625, bar=1, beat=2, kind="beat"),
        ),
    )


def _project() -> dict:
    project = empty_vme_project()
    project["output"].update(width=320, height=180, fps=24, threads=1)
    project["media_bin"] = [
        {
            "media_id": "image-media",
            "artifact_id": IMAGE_ARTIFACT_ID,
            "sha256": IMAGE_ARTIFACT_ID.removeprefix("sha256:"),
            "size_bytes": 256,
            "media_type": "image/png",
        },
        {
            "media_id": "music-media",
            "artifact_id": AUDIO_ARTIFACT_ID,
            "sha256": AUDIO_ARTIFACT_ID.removeprefix("sha256:"),
            "size_bytes": 512,
            "media_type": "audio/wav",
        },
    ]
    project["timeline"]["clips"] = [
        {
            "id": "visual-clip",
            "type": "image",
            "track": 0,
            "media_id": "image-media",
            "timeline_start": 0.0,
            "duration": 3.0,
        },
        {
            "id": "music-clip",
            "type": "audio",
            "track": 1,
            "media_id": "music-media",
            "timeline_start": 0.0,
            "in_time": 0.0,
            "out_time": 3.0,
            "duration": 3.0,
        },
    ]
    project["timeline"]["beat_sources"] = [
        {
            "id": "analyzed-music",
            "mode": "audio_clip",
            "audio_clip_id": "music-clip",
            "beat_map_artifact_id": BEAT_MAP_ARTIFACT_ID,
            "processing_receipt_artifact_id": RECEIPT_ARTIFACT_ID,
            "offset": 0.0,
        }
    ]
    project["timeline"]["beat_reactors"] = [
        {
            "id": "analyzed-brightness",
            "enabled": True,
            "source_id": "analyzed-music",
            "scope": "clip",
            "mix_mode": "stack",
            "target_track": 0,
            "target_clip_id": "visual-clip",
            "preset": "",
            "triggers": {
                "beat_filter": "all",
                "division": "beat",
                "phase_offset": 0.0,
                "min_strength": 0.0,
            },
            "response": {
                "attack": 0.1,
                "release": 0.2,
                "smooth": 0.2,
                "intensity": 1.0,
                "randomness": 0.0,
            },
            "targets": [
                {
                    "property": "brightness_contrast.strength",
                    "base": 1.0,
                    "amount": 0.4,
                    "min": 0.0,
                    "max": 2.0,
                    "mix_mode": "override",
                }
            ],
        }
    ]
    return project


def _compiler_inputs(tmp_path: Path):
    return (
        {
            "image-media": tmp_path / "private" / "image.png",
            "music-media": tmp_path / "private" / "music.wav",
        },
        {
            "image-media": VmeMediaProbe(
                artifact_id=IMAGE_ARTIFACT_ID,
                has_video=True,
                has_audio=False,
                width=320,
                height=180,
                duration_seconds=None,
                fps=None,
            ),
            "music-media": VmeMediaProbe(
                artifact_id=AUDIO_ARTIFACT_ID,
                has_video=False,
                has_audio=True,
                width=0,
                height=0,
                duration_seconds=3.0,
                fps=None,
            ),
        },
    )


def _compile(
    tmp_path: Path,
    attachments: tuple[QualifiedAudioBeatAttachment, ...],
):
    paths, probes = _compiler_inputs(tmp_path)
    return compile_vme_ffmpeg_plan(
        _project(),
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "output.mp4",
        audio_beat_attachments=attachments,
    )


def test_exact_analyzed_events_reach_plan_as_lineage_not_positional_inputs(tmp_path):
    plan = _compile(tmp_path, (_attachment(),))
    descriptor = plan.public_descriptor()

    assert plan.input_artifact_ids == (IMAGE_ARTIFACT_ID, AUDIO_ARTIFACT_ID)
    assert plan.dependency_artifact_ids == (
        IMAGE_ARTIFACT_ID,
        AUDIO_ARTIFACT_ID,
        BEAT_MAP_ARTIFACT_ID,
        RECEIPT_ARTIFACT_ID,
    )
    assert plan.arguments.count("-i") == len(plan.input_artifact_ids) == 2
    assert BEAT_MAP_ARTIFACT_ID not in plan.input_artifact_ids
    assert RECEIPT_ARTIFACT_ID not in plan.input_artifact_ids
    assert all(
        artifact_id not in plan.arguments
        for artifact_id in (BEAT_MAP_ARTIFACT_ID, RECEIPT_ARTIFACT_ID)
    )

    assert "(0.75)*(if(lt((t-0.5)\\,0)" in plan.filter_complex
    assert "(0.625)*(if(lt((t-1.75)\\,0)" in plan.filter_complex
    assert "if(lt((t-0.5)\\,0.1)" in plan.filter_complex
    assert "if(lt((t-1.75)\\,0.1)" in plan.filter_complex
    assert "if(lt((t-0)\\,0)" not in plan.filter_complex
    assert "mod(" not in plan.filter_complex

    assert descriptor["manual_beat_source_count"] == 0
    assert descriptor["manual_beat_reactor_count"] == 0
    assert descriptor["manual_beat_enabled_reactor_count"] == 0
    assert descriptor["manual_beat_applied_reactor_count"] == 0
    assert descriptor["manual_beat_target_binding_count"] == 0
    assert descriptor["analyzed_beat_source_count"] == 1
    assert descriptor["analyzed_beat_reactor_count"] == 1
    assert descriptor["analyzed_beat_enabled_reactor_count"] == 1
    assert descriptor["analyzed_beat_applied_reactor_count"] == 1
    assert descriptor["analyzed_beat_target_binding_count"] == 1
    assert descriptor["analyzed_beat_selected_event_count"] == 2


def test_canonical_analyzed_vignette_radius_uses_exact_events(tmp_path):
    project = _project()
    project["timeline"]["beat_reactors"][0]["targets"] = [
        {
            "property": "vignette.radius",
            "base": 0.0,
            "amount": 1.0,
            "min": 0.0,
            "max": 2.0,
            "mix_mode": "override",
        }
    ]
    paths, probes = _compiler_inputs(tmp_path)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "radius.mp4",
        audio_beat_attachments=(_attachment(),),
    )

    assert plan.analyzed_beat_target_binding_count == 1
    assert plan.analyzed_beat_selected_event_count == 2
    assert "vignette=angle='max(0.35\\,1.05-(min(max(" in plan.filter_complex
    assert "enable='gt(" in plan.filter_complex
    assert "if(lt((t-0.5)\\,0)" in plan.filter_complex
    assert "if(lt((t-1.75)\\,0)" in plan.filter_complex
    assert "mod(" not in plan.filter_complex


def test_canonical_analyzed_light_flash_uses_exact_events(tmp_path):
    project = _project()
    project["timeline"]["beat_reactors"][0]["targets"] = [
        {
            "property": "light_flash.strength",
            "base": 0.0,
            "amount": 1.0,
            "min": 0.0,
            "max": 1.5,
            "mix_mode": "override",
        }
    ]
    paths, probes = _compiler_inputs(tmp_path)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "light-flash.mp4",
        audio_beat_attachments=(_attachment(),),
    )

    assert plan.analyzed_beat_target_binding_count == 1
    assert plan.analyzed_beat_selected_event_count == 2
    assert "eq=brightness='if(gt(" in plan.filter_complex
    assert "\\,0.025)\\,0.450*(min(max(" in plan.filter_complex
    assert "if(lt((t-0.5)\\,0)" in plan.filter_complex
    assert "if(lt((t-1.75)\\,0)" in plan.filter_complex
    assert "mod(" not in plan.filter_complex


def test_missing_or_mismatched_qualified_attachment_fails_closed(tmp_path):
    with pytest.raises(
        VmeFfmpegCompileError, match="no exact qualified artifact attachment"
    ):
        _compile(tmp_path / "missing", ())

    mismatched = replace(
        _attachment(), beat_map_artifact_id="sha256:" + "f" * 64
    )
    with pytest.raises(
        VmeFfmpegCompileError,
        match="differs from its qualified artifact attachment",
    ):
        _compile(tmp_path / "mismatched", (mismatched,))

    paths, probes = _compiler_inputs(tmp_path / "wrong-container")
    with pytest.raises(VmeFfmpegCompileError, match="must be a tuple"):
        compile_vme_ffmpeg_plan(
            _project(),
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "wrong-container" / "output.mp4",
            audio_beat_attachments=[_attachment()],  # type: ignore[arg-type]
        )
