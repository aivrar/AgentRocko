"""Path-free VME production assembly and service integration tests."""

from __future__ import annotations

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
from agent_rocko.vme_production import (
    VME_PRODUCTION_SCHEMA,
    build_vme_production_project,
)
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore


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
    }["vme.projects"]
    context = ApplicationServiceContext(
        "production-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:projects",)),
    )
    return projects, artifacts, binding, context


def _artifacts(store: ProductArtifactStore):
    image = store.put_bytes(
        b"\x89PNG\r\n\x1a\nproduction-image",
        media_type="image/png",
        producer="omni",
    )
    video = store.put_bytes(
        b"\x00\x00\x00\x18ftypmp42production-video",
        media_type="video/mp4",
        producer="comfy",
    )
    audio = store.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEproduction-audio",
        media_type="audio/wav",
        producer="tts",
    )
    return image, video, audio


def _plan(store: ProductArtifactStore) -> dict:
    image, video, audio = _artifacts(store)
    return {
        "schema": VME_PRODUCTION_SCHEMA,
        "title": "A Complete AR Production",
        "summary": "Omni, Comfy, TTS, and VME share one artifact authority.",
        "mood": "cinematic",
        "soundtrack_style": "dark_trailer",
        "source_operation_id": "operation:creative-1",
        "shots": [
            {
                "id": "shot-01",
                "artifact_id": image.artifact_id,
                "duration": 4.0,
                "caption": "One product",
                "prompt": "A portable AI studio coming together.",
                "motion": "push_in",
                "look": "cinematic",
                "transition": "cut",
            },
            {
                "id": "shot-02",
                "artifact_id": video.artifact_id,
                "duration": 5.0,
                "caption": "One authority",
                "narration": "Every creative engine contributes immutable media.",
                "motion": "pan_right",
                "look": "clean",
                "transition": "smoothleft",
                "transition_duration": 0.6,
            },
        ],
        "audio_tracks": [
            {
                "id": "narration-01",
                "artifact_id": audio.artifact_id,
                "display_name": "Narration",
                "start": 0.2,
                "duration": 7.5,
                "role": "narration",
                "volume": 0.92,
                "fade_in": 0.08,
                "fade_out": 0.12,
            }
        ],
        "output": {
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "filename": "complete-ar-production.mp4",
            "scale_quality": "lanczos",
        },
    }


def _assert_no_private_paths(value) -> None:
    forbidden = {"path", "source_path", "source_file", "file_path", "file", "relative_path"}
    if isinstance(value, dict):
        assert forbidden.isdisjoint({str(key).casefold() for key in value})
        for item in value.values():
            _assert_no_private_paths(item)
    elif isinstance(value, list):
        for item in value:
            _assert_no_private_paths(item)


def test_production_builder_preserves_editable_donor_features_without_paths(tmp_path):
    projects, artifacts, _binding, _context = _runtime(tmp_path)
    built = build_vme_production_project(
        artifacts,
        _plan(artifacts),
        project_name="Complete AR Production",
    )
    project = built["project"]

    assert built["summary"] == {
        "schema": VME_PRODUCTION_SCHEMA,
        "plan_sha256": project["production"]["plan_sha256"],
        "duration_seconds": 9.0,
        "shot_count": 2,
        "audio_track_count": 1,
        "transition_count": 1,
        "media_count": 3,
    }
    assert len(project["media_bin"]) == 3
    assert project["timeline"]["transition_pairs"] == [
        {
            "schema": "vme.transition-pair/1",
            "from_clip_id": "shot-01",
            "to_clip_id": "shot-02",
            "type": "smoothleft",
            "duration": 0.6,
        }
    ]
    first = next(item for item in project["timeline"]["clips"] if item["id"] == "shot-01")
    assert first["keyframes"][0]["property"] == "transform.scale"
    assert first["effects"][0] == {
        "type": "cinematic",
        "enabled": True,
        "strength": 0.62,
    }
    assert any(item["id"] == "production-title" for item in project["timeline"]["clips"])
    assert any(item["id"] == "caption-shot-02" for item in project["timeline"]["clips"])
    assert any(item["id"] == "narration-01" for item in project["timeline"]["clips"])
    assert project["production"]["shots"][1]["narration"].startswith("Every creative")
    _assert_no_private_paths(project)

    saved = projects.save_named(project, name="Complete AR Production", expected_revision=0)
    assert saved["revision"] == 1


def test_production_service_preview_and_create_are_bounded_and_idempotent(tmp_path):
    projects, artifacts, binding, context = _runtime(tmp_path)
    plan = _plan(artifacts)
    selector = {"kind": "named", "name": "Service Production"}
    preview = binding.handler(
        context,
        {"action": "production_preview", "project": selector, "production": plan},
    )
    assert preview["dry_run"] is True
    assert preview["project"]["name"] == "Service Production"
    with pytest.raises(FileNotFoundError):
        projects.load_named("Service Production")

    request = {
        "action": "production_create",
        "project": selector,
        "command_id": "production-create-1",
        "idempotency_key": "production-create-idempotency-1",
        "production": plan,
    }
    first = binding.handler(context, request)
    replay = binding.handler(context, request)
    assert replay == first
    assert first["revision"] == 1
    assert first["production_summary"]["shot_count"] == 2
    loaded = projects.load_named("Service Production")["project"]
    assert loaded["production"]["schema"] == VME_PRODUCTION_SCHEMA
    assert len(loaded["media_bin"]) == 3
    for manifest in _artifacts_from_project(artifacts, loaded):
        assert len(artifacts.references(manifest.artifact_id)) == 1


def _artifacts_from_project(store: ProductArtifactStore, project: dict):
    return [store.verify(item["artifact_id"]) for item in project["media_bin"]]


def test_production_rejects_wrong_media_family_and_does_not_create_project(tmp_path):
    projects, artifacts, binding, context = _runtime(tmp_path)
    audio = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEwrong-family",
        media_type="audio/wav",
        producer="tts",
    )
    request = {
        "action": "production_create",
        "project": {"kind": "named", "name": "Wrong Family"},
        "command_id": "wrong-family-1",
        "idempotency_key": "wrong-family-idempotency-1",
        "production": {
            "title": "Wrong Family",
            "shots": [{"artifact_id": audio.artifact_id, "duration": 2.0}],
        },
    }
    with pytest.raises(ApplicationServiceError) as raised:
        binding.handler(context, request)
    assert raised.value.code == "vme.invalid_request"
    with pytest.raises(FileNotFoundError):
        projects.load_named("Wrong Family")
    assert artifacts.references(audio.artifact_id) == ()


def test_invalid_general_project_create_rolls_back_artifact_retention(tmp_path):
    _projects, artifacts, binding, context = _runtime(tmp_path)
    image = artifacts.put_bytes(b"image", media_type="image/png", producer="test")
    invalid = {
        "schema": "vme.project",
        "version": 1,
        "revision": 0,
        "output": {"width": 1, "height": 1080, "fps": 30, "filename": "bad.mp4"},
        "media_bin": [
            {
                "media_id": "bad-media",
                "artifact_id": image.artifact_id,
                "sha256": image.sha256,
                "size_bytes": image.size_bytes,
                "media_type": image.media_type,
            }
        ],
        "timeline": {
            "clips": [],
            "tracks": [],
            "transitions": [],
            "transition_pairs": [],
        },
    }
    with pytest.raises(ApplicationServiceError) as raised:
        binding.handler(
            context,
            {
                "action": "create",
                "project": {"kind": "named", "name": "Invalid"},
                "command_id": "invalid-create-1",
                "idempotency_key": "invalid-create-idempotency-1",
                "document": invalid,
            },
        )
    assert raised.value.code == "vme.invalid_request"
    assert artifacts.references(image.artifact_id) == ()


@pytest.mark.parametrize(
    ("project_name", "shot"),
    [
        ("bad/name", {}),
        ("Valid Name", {"id": "production-title"}),
        ("Valid Name", {"duration": 0.5}),
    ],
)
def test_production_rejects_invalid_names_reserved_ids_and_tiny_shots(
    tmp_path, project_name, shot
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    image = artifacts.put_bytes(b"image", media_type="image/png", producer="test")
    with pytest.raises(ValueError):
        build_vme_production_project(
            artifacts,
            {
                "title": "Invalid",
                "shots": [
                    {
                        "artifact_id": image.artifact_id,
                        "duration": 2.0,
                        **shot,
                    }
                ],
            },
            project_name=project_name,
        )


@pytest.mark.parametrize("size", [512, 1080])
def test_small_output_titles_and_labels_keep_a_readable_canvas_scale(tmp_path, size):
    _projects, artifacts, _binding, _context = _runtime(tmp_path)
    plan = _plan(artifacts)
    plan["title"] = "Observatory Story"
    plan["output"].update(width=size, height=size)
    project = build_vme_production_project(artifacts, plan, project_name="Square film")["project"]
    title = next(c for c in project["timeline"]["clips"] if c["id"] == "production-title")
    label = next(c for c in project["timeline"]["clips"] if c["id"] == "caption-shot-02")
    if size == 512:
        # The old 58-pixel title was clipped, and 38-pixel labels dominated this canvas.
        assert 24 <= title["text_style"]["font_size"] <= 30
        assert 16 <= label["text_style"]["font_size"] <= 20
    else:
        assert title["text_style"]["font_size"] == 58
        assert label["text_style"]["font_size"] == 38
