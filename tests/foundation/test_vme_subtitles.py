"""Focused VME subtitle-import adaptation and render-fit tests."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import (
    VmeApplicationAuthority,
    build_vme_application_service_bindings,
)
from agent_rocko.vme_ffmpeg_compiler import compile_vme_ffmpeg_plan
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore
from agent_rocko.vme_subtitles import (
    VmeSubtitleError,
    normalize_subtitle_cues,
    parse_srt_subtitles,
)


def _runtime(tmp_path: Path):
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "state" / "jobs" / "vme-application.sqlite3",
    )
    binding = {
        item.capability_id: item
        for item in build_vme_application_service_bindings(authority)
    }["vme.timeline"]
    context = ApplicationServiceContext(
        "subtitle-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:timeline",)),
    )
    return projects, authority, binding, context


def _payload(projects: AgentRockoVmeProjectStore, **values):
    current = projects.load_current()
    command_id = values.pop("command_id", "subtitle-import-1")
    return {
        "action": "import_subtitles",
        "project": {"kind": "current"},
        "expected_change_token": current["change_token"],
        "command_id": command_id,
        "idempotency_key": command_id + "-idempotency",
        **values,
    }


def test_srt_parser_preserves_donor_fraction_semantics_and_rejects_partial_loss():
    cues = parse_srt_subtitles(
        "1\n00:00:00,50 --> 00:00:01,250\nFirst line\ncontinued\n\n"
        "2\n00:00:02.5 --> 00:00:03.75 align:center\nSecond line\n"
    )

    assert [(cue.start_seconds, cue.end_seconds, cue.text) for cue in cues] == [
        (0.5, 1.25, "First line continued"),
        (2.5, 3.75, "Second line"),
    ]
    with pytest.raises(VmeSubtitleError, match="invalid timestamp"):
        parse_srt_subtitles(
            "1\nnot-a-time --> 00:00:01,000\nThis must not be silently dropped\n"
        )


def test_explicit_cues_are_strict_and_bounded():
    cues = normalize_subtitle_cues(
        [{"start": 1, "end": 2.25, "text": "  bounded caption  "}]
    )
    assert cues[0].text == "bounded caption"

    with pytest.raises(VmeSubtitleError, match="only start, end, and text"):
        normalize_subtitle_cues(
            [{"start": 1, "end": 2, "text": "caption", "path": "/private"}]
        )
    with pytest.raises(VmeSubtitleError, match="at least 1 ms"):
        normalize_subtitle_cues([{"start": 1, "end": 1, "text": "caption"}])


def test_srt_import_is_durable_idempotent_path_free_and_renderable(tmp_path: Path):
    projects, authority, binding, context = _runtime(tmp_path)
    payload = _payload(
        projects,
        srt_text=(
            "1\n00:00:00,000 --> 00:00:01,500\nAgent Rocko\n\n"
            "2\n00:00:02,000 --> 00:00:03,000\nOne Linux product\n"
        ),
    )

    first = binding.handler(context, payload)
    replay = binding.handler(context, payload)

    assert replay == first
    assert first["subtitle_import"] == {
        "input_format": "srt_text",
        "cue_count": 2,
        "clip_count": 2,
        "track": 2,
        "start_offset_seconds": 0.0,
        "replace_existing": False,
        "filesystem_paths_accepted": False,
        "urls_accepted": False,
        "stored_as": "typed_text_clips",
    }
    project = authority.load({"kind": "current"})["project"]
    clips = project["timeline"]["clips"]
    assert [clip["text"] for clip in clips] == ["Agent Rocko", "One Linux product"]
    assert all(clip["source"] == "subtitle" for clip in clips)
    assert all(clip["text_style"]["font_family"] == "DejaVu Sans" for clip in clips)
    assert not any("path" in clip or "url" in clip for clip in clips)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths={},
        probes={},
        output_path=tmp_path / "managed-output.mp4",
    )
    assert plan.text_layer_count == 2
    assert plan.input_artifact_ids == ()
    assert [item.content.decode("utf-8") for item in plan.auxiliary_files] == [
        "Agent Rocko",
        "One Linux product",
    ]
    events = authority.events(
        {"kind": "current"}, after_cursor=0, limit=10, generation=None
    )["events"]
    assert [event["event_type"] for event in events] == ["vme.subtitles.imported"]


def test_saved_tts_srt_artifact_imports_as_typed_clips_without_private_path(tmp_path: Path):
    projects, authority, binding, context = _runtime(tmp_path)
    audio = authority.artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEdata", media_type="audio/wav",
        producer="agent-rocko.tts", operation_id="speech-1",
        metadata={"artifact_kind": "audio"},
    )
    captions = authority.artifacts.put_bytes(
        b"1\n00:00:00,000 --> 00:00:01,000\nHello from Speech\n",
        media_type="application/x-subrip", producer="agent-rocko.tts",
        operation_id="speech-1", parent_artifact_ids=(audio.artifact_id,),
        metadata={"artifact_kind": "captions"},
    )
    request = _payload(projects, srt_artifact_id=captions.artifact_id)
    first = binding.handler(context, request)
    assert binding.handler(context, request) == first
    assert first["subtitle_import"]["input_format"] == "srt_artifact_id"
    clips = authority.load({"kind": "current"})["project"]["timeline"]["clips"]
    assert [clip["text"] for clip in clips] == ["Hello from Speech"]
    assert all("path" not in clip and "url" not in clip for clip in clips)

    wrong_type = authority.artifacts.put_bytes(
        b"same bytes", media_type="text/plain", producer="fixture"
    )
    with pytest.raises(ApplicationServiceError, match="wrong type"):
        binding.handler(context, _payload(
            projects, command_id="bad-type", srt_artifact_id=wrong_type.artifact_id
        ))
    invalid_utf8 = authority.artifacts.put_bytes(
        b"\xff", media_type="application/x-subrip", producer="fixture"
    )
    with pytest.raises(ApplicationServiceError, match="UTF-8"):
        binding.handler(context, _payload(
            projects, command_id="bad-utf8", srt_artifact_id=invalid_utf8.artifact_id
        ))


def test_replace_updates_only_subtitles_on_target_track_and_inverse_restores(tmp_path):
    projects, authority, binding, context = _runtime(tmp_path)
    original = projects.load_current()
    binding.handler(
        context,
        {
            "action": "apply",
            "project": {"kind": "current"},
            "expected_change_token": original["change_token"],
            "command_id": "add-title",
            "idempotency_key": "add-title-idempotency",
            "command": {
                "type": "add_clip",
                "clip": {
                    "id": "permanent-title",
                    "type": "text",
                    "track": 2,
                    "timeline_start": 0,
                    "duration": 10,
                    "text": "Permanent title",
                },
            },
        },
    )
    binding.handler(
        context,
        _payload(
            projects,
            command_id="subtitle-old",
            cues=[{"start": 1, "end": 2, "text": "Old caption"}],
        ),
    )
    after_old = projects.load_current()
    binding.handler(
        context,
        {
            "action": "apply",
            "project": {"kind": "current"},
            "expected_change_token": after_old["change_token"],
            "command_id": "add-later-title",
            "idempotency_key": "add-later-title-idempotency",
            "command": {
                "type": "add_clip",
                "clip": {
                    "id": "later-title",
                    "type": "text",
                    "track": 2,
                    "timeline_start": 5,
                    "duration": 2,
                    "text": "Later title",
                },
            },
        },
    )
    replaced = binding.handler(
        context,
        _payload(
            projects,
            command_id="subtitle-new",
            cues=[{"start": 3, "end": 4, "text": "New caption"}],
            replace_existing=True,
        ),
    )
    project = authority.load({"kind": "current"})["project"]
    assert [clip["text"] for clip in project["timeline"]["clips"]] == [
        "Permanent title",
        "Later title",
        "New caption",
    ]

    current = projects.load_current()
    binding.handler(
        context,
        {
            "action": "apply",
            "project": {"kind": "current"},
            "expected_change_token": current["change_token"],
            "command_id": "subtitle-undo",
            "idempotency_key": "subtitle-undo-idempotency",
            "command": replaced["inverse"],
        },
    )
    restored = authority.load({"kind": "current"})["project"]
    assert [clip["text"] for clip in restored["timeline"]["clips"]] == [
        "Permanent title",
        "Old caption",
        "Later title",
    ]


def test_subtitle_import_rejects_paths_and_honors_cancellation_without_mutation(
    tmp_path,
):
    projects, authority, binding, _context = _runtime(tmp_path)
    with pytest.raises(ApplicationServiceError) as unsupported:
        binding.handler(
            ApplicationServiceContext(
                "subtitle-path",
                ApplicationPrincipal.internal("vme-owner", ("vme:timeline",)),
            ),
            _payload(projects, srt_path="/private/captions.srt"),
        )
    assert unsupported.value.code == "vme.invalid_request"

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(ApplicationServiceError) as stopped:
        binding.handler(
            ApplicationServiceContext(
                "subtitle-cancelled",
                ApplicationPrincipal.internal("vme-owner", ("vme:timeline",)),
                cancel_event=cancelled,
            ),
            _payload(
                projects,
                command_id="subtitle-cancelled",
                cues=[{"start": 0, "end": 1, "text": "Not persisted"}],
            ),
        )
    assert stopped.value.code == "vme.request_cancelled"
    assert authority.load({"kind": "current"})["project"]["timeline"]["clips"] == []
