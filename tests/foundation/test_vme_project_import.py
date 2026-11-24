import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.vme_project_import import inspect_donor_project, MAX_DONOR_JSON_BYTES
from .test_vme_application_services import _runtime


def donor():
    return {
        "schema": "vme.project",
        "version": 1,
        "output": {"width": 640, "height": 480, "fps": 24, "filename": "film.mp4"},
        "timeline": {
            "clips": [
                {
                    "id": "one",
                    "type": "image",
                    "path": "media/same.png",
                    "start": 0,
                    "end": 2,
                    "track": 0,
                    "effects": [{"type": "blur", "radius": 2}],
                    "transform_keyframes": {"x": [{"time": 0, "value": 0.1}]},
                },
                {
                    "id": "two",
                    "type": "image",
                    "source_path": "other/same.png",
                    "start": 0,
                    "end": 1,
                    "track": 0,
                },
                {
                    "id": "three",
                    "type": "image",
                    "path": "media/same.png",
                    "start": 0,
                    "end": 2,
                    "start_at": 8,
                    "track": 0,
                },
            ],
            "tracks": [{"track": 0, "type": "video", "name": "Visuals"}],
        },
    }


def test_donor_import_retains_original_replays_then_relinks_atomically_with_conflict_protection(
    tmp_path,
):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    handle = bindings["vme.projects"].handler
    text = json.dumps(donor())
    review = handle(context, {"action": "import_preview", "source_text": text})
    assert review["missing_count"] == 2
    assert [
        row["timeline_start"] for row in review["project"]["timeline"]["clips"]
    ] == [0, 2, 8]
    assert review["sources"][0]["source_key"] != review["sources"][1]["source_key"]
    assert (
        review["project"]["timeline"]["clips"][0]["effects"]
        == donor()["timeline"]["clips"][0]["effects"]
    )
    assert review["reads_source_paths"] is False
    payload = {
        "action": "import_donor",
        "project": {"kind": "named", "name": "Imported"},
        "source_text": text,
        "expected_source_sha256": review["source_sha256"],
        "command_id": "import-one",
        "idempotency_key": "import-one",
    }
    first = handle(context, payload)
    assert handle(context, payload) == first
    loaded = projects.load_named("Imported")["project"]
    original_id = loaded["donor_import"]["original_artifact_id"]
    assert b"".join(artifacts.iter_range(original_id)).decode("utf-8") == text
    from agent_rocko.product_artifacts import ProductArtifactConflict

    with pytest.raises(ProductArtifactConflict):
        artifacts.delete(original_id, confirmation="delete:" + original_id)
    image = artifacts.put_bytes(b"replacement", media_type="image/png", producer="test")
    command = {
        "action": "apply",
        "project": payload["project"],
        "expected_revision": 1,
        "command_id": "relink-one",
        "idempotency_key": "relink-one",
        "command": {
            "type": "compound",
            "commands": [
                {
                    "type": "register_artifact",
                    "media_id": "replacement",
                    "artifact_id": image.artifact_id,
                },
                {
                    "type": "resolve_placeholder",
                    "clip_id": "one",
                    "media_id": "replacement",
                },
                {
                    "type": "resolve_placeholder",
                    "clip_id": "three",
                    "media_id": "replacement",
                },
            ],
        },
    }
    result = bindings["vme.timeline"].handler(context, command)
    assert result["revision"] == 2
    updated = projects.load_named("Imported")["project"]
    assert updated["timeline"]["clips"][1]["placeholder"]["state"] == "pending"
    assert "placeholder" not in updated["timeline"]["clips"][0]
    assert updated["timeline"]["clips"][2]["timeline_start"] == 8
    with pytest.raises(ApplicationServiceError, match="changed"):
        bindings["vme.timeline"].handler(
            context,
            {
                **command,
                "command_id": "stale-relink",
                "idempotency_key": "stale-relink",
            },
        )
    with pytest.raises(ApplicationServiceError, match="already exists"):
        handle(
            context,
            {
                **payload,
                "command_id": "second-import",
                "idempotency_key": "second-import",
            },
        )


def test_import_mapping_verifies_once_per_asset_and_preserves_unknown_duration_as_pending(
    tmp_path, monkeypatch
):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    source = donor()
    source["timeline"]["clips"] = [
        {"id": "audio1", "type": "audio", "path": "sound.wav", "track": 1},
        {
            "id": "audio2",
            "type": "audio",
            "path": "sound.wav",
            "track": 1,
            "start": 0,
            "end": 2,
        },
    ]
    source["timeline"]["tracks"] = [{"track": 1, "type": "audio"}]
    text = json.dumps(source)
    initial = inspect_donor_project(text, {}, artifacts)
    audio = artifacts.put_bytes(b"fake-wav", media_type="audio/wav", producer="test")
    original_verify = artifacts.verify
    calls = []

    def verify(value):
        calls.append(value)
        return original_verify(value)

    monkeypatch.setattr(artifacts, "verify", verify)
    mapped = inspect_donor_project(
        text, {initial["sources"][0]["source_key"]: audio.artifact_id}, artifacts
    )
    assert calls == [audio.artifact_id]
    assert mapped["missing_count"] == 1
    assert (
        mapped["project"]["timeline"]["clips"][0]["placeholder"]["needs_duration"]
        is True
    )
    assert "placeholder" not in mapped["project"]["timeline"]["clips"][1]
    assert len(mapped["project"]["media_bin"]) == 1
    from agent_rocko.vme_ffmpeg_compiler import referenced_vme_media_ids

    with pytest.raises(ValueError, match="unresolved"):
        referenced_vme_media_ids(mapped["project"])
    created = authority.create_named(
        owner_id="vme-owner",
        payload={
            "project": {"kind": "named", "name": "Duration"},
            "command_id": "duration-import",
            "idempotency_key": "duration-import",
            "document": mapped["project"],
        },
    )
    request = {
        "action": "apply",
        "project": created["project"],
        "expected_revision": 1,
        "command_id": "duration-link",
        "idempotency_key": "duration-link",
        "command": {
            "type": "resolve_placeholder",
            "clip_id": "audio1",
            "media_id": mapped["project"]["media_bin"][0]["media_id"],
        },
    }
    with pytest.raises(ApplicationServiceError, match="explicit duration"):
        bindings["vme.timeline"].handler(context, request)
    request.update(command_id="duration-explicit", idempotency_key="duration-explicit")
    request["command"]["duration"] = 7
    bindings["vme.timeline"].handler(context, request)
    assert (
        projects.load_named("Duration")["project"]["timeline"]["clips"][0]["duration"]
        == 7
    )


def test_import_rejects_invalid_or_changed_document_without_creating_a_project(
    tmp_path,
):
    projects, artifacts, _, bindings, context = _runtime(tmp_path)
    text = json.dumps(donor())
    with pytest.raises(ValueError, match="limit"):
        inspect_donor_project("x" * (MAX_DONOR_JSON_BYTES + 1), {}, artifacts)
    with pytest.raises(ValueError, match="absent"):
        inspect_donor_project(text, {"a" * 64: "sha256:" + "b" * 64}, artifacts)
    source = donor()
    source["version"] = 999
    with pytest.raises(ValueError, match="version 1"):
        inspect_donor_project(json.dumps(source), {}, artifacts)
    with pytest.raises(ApplicationServiceError, match="changed after review"):
        bindings["vme.projects"].handler(
            context,
            {
                "action": "import_donor",
                "project": {"kind": "named", "name": "Never"},
                "source_text": text,
                "expected_source_sha256": "0" * 64,
                "command_id": "never",
                "idempotency_key": "never",
            },
        )
    with pytest.raises(FileNotFoundError):
        projects.load_named("Never")
