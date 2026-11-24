"""Headless VME application-service and command-authority tests."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    declare_application_service_catalog,
    load_application_service_catalog,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import (
    MAX_VME_INLINE_MEDIA_BYTES,
    VmeApplicationAuthority,
    build_vme_application_service_bindings,
)
from agent_rocko.vme_media_upload import MAX_CHUNK_BYTES
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, empty_vme_project


def _runtime(tmp_path: Path):
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    authority = VmeApplicationAuthority(
        projects, artifacts, tmp_path / "state" / "jobs" / "vme-application.sqlite3"
    )
    bindings = {
        item.capability_id: item
        for item in build_vme_application_service_bindings(authority)
    }
    context = ApplicationServiceContext(
        "vme-request",
        ApplicationPrincipal.internal("vme-owner", ("vme:projects", "vme:timeline")),
    )
    return projects, artifacts, authority, bindings, context


def _current(projects: AgentRockoVmeProjectStore) -> dict:
    return projects.load_current()


def _media_ingress_payload(
    projects: AgentRockoVmeProjectStore,
    content: bytes,
    *,
    command_id: str = "ingest-image-1",
) -> dict:
    current = projects.load_current()
    return {
        "action": "ingest_media",
        "project": {"kind": "current"},
        "expected_change_token": current["change_token"],
        "command_id": command_id,
        "idempotency_key": command_id + "-idempotency",
        "media_id": "uploaded-image",
        "display_name": "still.png",
        "media_type": "image/png",
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "content_encoding": "base64",
        "content": base64.b64encode(content).decode("ascii"),
    }


def _insert_audio_clip(projects, artifacts, bindings, context):
    source = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEbeat-source",
        media_type="audio/wav",
        producer="test",
    )
    current = projects.load_current()
    bindings["vme.timeline"].handler(
        context,
        {
            "action": "apply",
            "project": {"kind": "current"},
            "expected_change_token": current["change_token"],
            "command_id": "insert-beat-audio",
            "idempotency_key": "insert-beat-audio-idempotency",
            "command": {
                "type": "insert_artifact_clip",
                "artifact_id": source.artifact_id,
                "media_id": "beat-audio-media",
                "clip": {
                    "id": "beat-audio-clip",
                    "type": "audio",
                    "track": 1,
                    "timeline_start": 0.0,
                    "duration": 4.0,
                },
            },
        },
    )
    return source


def _beat_attachment(map_artifact_id: str, receipt_artifact_id: str) -> dict:
    return {
        "id": "attached-beats",
        "mode": "audio_clip",
        "audio_clip_id": "beat-audio-clip",
        "beat_map_artifact_id": map_artifact_id,
        "processing_receipt_artifact_id": receipt_artifact_id,
        "offset": 0.0,
    }


def _replace_timeline_payload(projects, timeline, *, command_id: str) -> dict:
    current = projects.load_current()
    return {
        "action": "apply",
        "project": {"kind": "current"},
        "expected_change_token": current["change_token"],
        "command_id": command_id,
        "idempotency_key": command_id + "-idempotency",
        "command": {"type": "replace_timeline", "timeline": timeline},
    }


def test_large_media_upload_resumes_after_restart_and_registers_verified_artifact(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    upload = bindings["vme.media_upload"].handler
    content = b"\x89PNG\r\n\x1a\n" + b"p" * (MAX_VME_INLINE_MEDIA_BYTES + 1)
    upload_id = "vme-upload-" + "a" * 32
    request = {"action": "begin", "upload_id": upload_id, "media_type": "image/png", "size_bytes": len(content)}
    assert upload(context, request)["bytes_received"] == 0
    assert upload(context, request)["bytes_received"] == 0  # lost begin response

    first = content[:MAX_CHUNK_BYTES]
    first_chunk = {
        "action": "chunk", "upload_id": upload_id, "offset": 0,
        "content": base64.b64encode(first).decode("ascii"),
        "sha256": hashlib.sha256(first).hexdigest(),
    }
    with pytest.raises(ApplicationServiceError) as corrupt:
        upload(context, {**first_chunk, "sha256": "0" * 64})
    assert corrupt.value.code == "vme.upload_chunk_mismatch"
    assert upload(context, {"action": "status", "upload_id": upload_id})["bytes_received"] == 0
    assert upload(context, first_chunk)["bytes_received"] == len(first)
    assert upload(context, first_chunk)["bytes_received"] == len(first)  # lost chunk response
    with (authority.media_uploads.root / (upload_id + ".part")).open("ab") as stream:
        stream.write(b"uncommitted")  # interrupted write before its SQLite commit
    other = ApplicationServiceContext(
        "other-request", ApplicationPrincipal.internal("other-owner", ("vme:timeline",))
    )
    with pytest.raises(ApplicationServiceError) as denied:
        upload(other, {"action": "status", "upload_id": upload_id})
    assert denied.value.code == "vme.upload_not_found"

    restarted = VmeApplicationAuthority(
        projects, artifacts, tmp_path / "state" / "jobs" / "vme-application.sqlite3"
    )
    resumed = {item.capability_id: item for item in build_vme_application_service_bindings(restarted)}
    upload = resumed["vme.media_upload"].handler
    assert upload(context, {"action": "status", "upload_id": upload_id})["bytes_received"] == len(first)
    tail = content[len(first):]
    assert upload(context, {
        "action": "chunk", "upload_id": upload_id, "offset": len(first),
        "content": base64.b64encode(tail).decode("ascii"),
        "sha256": hashlib.sha256(tail).hexdigest(),
    })["bytes_received"] == len(content)
    complete = upload(context, {"action": "finish", "upload_id": upload_id})
    assert complete == upload(context, {"action": "finish", "upload_id": upload_id})
    assert complete["artifact_id"] == "sha256:" + hashlib.sha256(content).hexdigest()
    assert artifacts.require(complete["artifact_id"]).size_bytes == len(content)
    assert not (restarted.media_uploads.root / (upload_id + ".part")).exists()

    current = projects.load_current()
    receipt = resumed["vme.timeline"].handler(context, {
        "action": "apply", "project": {"kind": "current"},
        "expected_change_token": current["change_token"],
        "command_id": "large-media-register", "idempotency_key": "large-media-register-key",
        "command": {
            "type": "register_artifact", "artifact_id": complete["artifact_id"],
            "media_id": "large-image", "display_name": "large.png",
        },
    })
    assert receipt["command_id"] == "large-media-register"
    assert projects.load_current()["project"]["media_bin"][0]["artifact_id"] == complete["artifact_id"]


def test_bounded_media_ingress_stores_cas_registers_project_and_replays(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    content = b"\x89PNG\r\n\x1a\n" + b"bounded-agent-rocko-image"
    payload = _media_ingress_payload(projects, content)

    first = bindings["vme.timeline"].handler(context, payload)
    replay = bindings["vme.timeline"].handler(context, payload)

    assert replay == first
    expected_sha256 = hashlib.sha256(content).hexdigest()
    expected_artifact_id = "sha256:" + expected_sha256
    assert set(first["media"]) == {
        "media_id",
        "artifact_id",
        "sha256",
        "size_bytes",
        "media_type",
        "created_at_ns",
        "display_name",
        "status",
    }
    assert first["media"] == {
        "media_id": "uploaded-image",
        "artifact_id": expected_artifact_id,
        "sha256": expected_sha256,
        "size_bytes": len(content),
        "media_type": "image/png",
        "created_at_ns": first["media"]["created_at_ns"],
        "display_name": "still.png",
        "status": "ready",
    }
    assert first["ingress"] == {
        "content_encoding": "base64",
        "verified_size_bytes": len(content),
        "verified_sha256": expected_sha256,
        "content_returned": False,
        "source_paths_exposed": False,
        "read_capability_id": "artifacts.read",
        "content_capability_id": "artifacts.content",
    }
    manifest = artifacts.verify(expected_artifact_id)
    assert manifest.producer == "agent-rocko.vme.ingress"
    assert len(artifacts.references(expected_artifact_id)) == 1
    project = authority.load({"kind": "current"})["project"]
    assert project["media_bin"] == [first["media"]]
    encoded_result = json.dumps(first)
    assert payload["content"] not in encoded_result
    assert str(artifacts.root) not in encoded_result
    assert "relative_path" not in encoded_result

    events = authority.events(
        {"kind": "current"}, after_cursor=0, limit=10, generation=None
    )["events"]
    assert events[0]["event_type"] == "vme.media.ingested"

    other_context = ApplicationServiceContext(
        "vme-other-owner-ingress",
        ApplicationPrincipal.internal("other-vme-owner", ("vme:timeline",)),
    )
    with pytest.raises(ApplicationServiceError) as raised:
        bindings["vme.timeline"].handler(other_context, payload)
    assert raised.value.code == "vme.idempotency_conflict"
    assert len(artifacts.references(expected_artifact_id)) == 1


def test_media_ingress_save_failure_rolls_back_only_provisional_reference(
    tmp_path, monkeypatch
):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    content = b"\x89PNG\r\n\x1a\n" + b"save-failure-reference-rollback"
    payload = _media_ingress_payload(projects, content)
    artifact_id = "sha256:" + hashlib.sha256(content).hexdigest()

    def fail_save(*_args, **_kwargs):
        raise RuntimeError("simulated project persistence failure")

    monkeypatch.setattr(projects, "save_current", fail_save)

    with pytest.raises(RuntimeError, match="persistence failure"):
        bindings["vme.timeline"].handler(context, payload)

    assert projects.load_current()["project"]["media_bin"] == []
    assert artifacts.verify(artifact_id).artifact_id == artifact_id
    assert artifacts.references(artifact_id) == ()


def test_media_ingress_save_failure_preserves_preexisting_exact_reference(
    tmp_path, monkeypatch
):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    content = b"\x89PNG\r\n\x1a\n" + b"preexisting-reference"
    payload = _media_ingress_payload(projects, content)
    manifest = artifacts.put_bytes(
        content, media_type="image/png", producer="agent-rocko.vme.ingress"
    )
    reference = authority._reference("current", "uploaded-image", manifest.artifact_id)
    artifacts.add_reference(reference)

    def fail_save(*_args, **_kwargs):
        raise RuntimeError("simulated project persistence failure")

    monkeypatch.setattr(projects, "save_current", fail_save)

    with pytest.raises(RuntimeError, match="persistence failure"):
        bindings["vme.timeline"].handler(context, payload)

    assert artifacts.references(manifest.artifact_id) == (reference,)


def test_media_ingress_post_replace_failure_preserves_marker_and_recovers(
    tmp_path, monkeypatch
):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    content = b"\x89PNG\r\n\x1a\n" + b"post-replace-recovery-marker"
    payload = _media_ingress_payload(projects, content)
    artifact_id = "sha256:" + hashlib.sha256(content).hexdigest()
    original_save = projects.save_current

    def save_then_report_failure(*args, **kwargs):
        original_save(*args, **kwargs)
        raise OSError("simulated directory-fsync uncertainty")

    monkeypatch.setattr(projects, "save_current", save_then_report_failure)

    with pytest.raises(OSError, match="fsync uncertainty"):
        bindings["vme.timeline"].handler(context, payload)

    assert len(artifacts.references(artifact_id)) == 1
    assert projects.load_current()["project"]["media_bin"][0]["artifact_id"] == (
        artifact_id
    )

    monkeypatch.setattr(projects, "save_current", original_save)
    recovered = bindings["vme.timeline"].handler(context, payload)
    assert recovered["recovered_after_interruption"] is True
    assert len(artifacts.references(artifact_id)) == 1


@pytest.mark.parametrize(
    ("mutation", "error_code"),
    (
        (lambda payload: payload.update(sha256="0" * 64), "vme.media_hash_mismatch"),
        (
            lambda payload: payload.update(media_type="audio/wav"),
            "vme.media_type_mismatch",
        ),
        (
            lambda payload: payload.update(media_type="application/pdf"),
            "vme.media_type_unsupported",
        ),
        (
            lambda payload: payload.update(display_name="../still.png"),
            "vme.invalid_request",
        ),
    ),
)
def test_media_ingress_rejects_untrusted_declarations_without_cas_mutation(
    tmp_path, mutation, error_code
):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    content = b"\x89PNG\r\n\x1a\n" + b"untrusted-declaration"
    payload = _media_ingress_payload(projects, content)
    mutation(payload)

    with pytest.raises(ApplicationServiceError) as raised:
        bindings["vme.timeline"].handler(context, payload)

    assert raised.value.code == error_code
    assert projects.load_current()["project"]["media_bin"] == []
    assert artifacts.enumerate_manifests() == ()


@pytest.mark.parametrize("stop", ("cancelled", "deadline"))
def test_media_ingress_honors_request_stop_before_decode_or_cas_write(tmp_path, stop):
    projects, artifacts, _authority, bindings, _context = _runtime(tmp_path)
    content = b"\x89PNG\r\n\x1a\n" + b"stopped-ingress"
    payload = _media_ingress_payload(projects, content)
    cancellation = threading.Event()
    deadline = None
    expected_code = "vme.request_cancelled"
    if stop == "cancelled":
        cancellation.set()
    else:
        deadline = time.monotonic_ns() - 1
        expected_code = "vme.deadline_exceeded"
    context = ApplicationServiceContext(
        "vme-stopped-ingress",
        ApplicationPrincipal.internal("vme-owner", ("vme:timeline",)),
        deadline_monotonic_ns=deadline,
        cancel_event=cancellation,
    )

    with pytest.raises(ApplicationServiceError) as raised:
        bindings["vme.timeline"].handler(context, payload)

    assert raised.value.code == expected_code
    assert artifacts.enumerate_manifests() == ()
    assert projects.load_current()["project"]["media_bin"] == []


def test_artifact_registration_is_exactly_once_path_free_and_retained(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    source = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEfmt ", media_type="audio/wav", producer="test"
    )
    original = _current(projects)
    payload = {
        "action": "apply",
        "project": {"kind": "current"},
        "expected_change_token": original["change_token"],
        "command_id": "register-audio-1",
        "idempotency_key": "register-audio-idempotency",
        "command": {
            "type": "register_artifact",
            "artifact_id": source.artifact_id,
            "media_id": "media-audio-1",
            "display_name": "Narration",
        },
    }

    first = bindings["vme.timeline"].handler(context, payload)
    replay = bindings["vme.timeline"].handler(context, payload)
    assert replay == first
    assert first["event_sequence"] == 1
    loaded = authority.load({"kind": "current"})
    media = loaded["project"]["media_bin"][0]
    assert media["artifact_id"] == source.artifact_id
    assert "path" not in media and "relative_path" not in media
    assert "agent_rocko_authority" not in loaded["project"]
    assert len(artifacts.references(source.artifact_id)) == 1

    with pytest.raises(ApplicationServiceError) as raised:
        bindings["vme.timeline"].handler(
            context,
            {**payload, "command": {**payload["command"], "media_id": "different"}},
        )
    assert raised.value.code == "vme.idempotency_conflict"


def test_preview_then_atomic_insert_emits_ordered_event_and_inverse(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    source = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEdata", media_type="audio/wav", producer="tts"
    )
    original = _current(projects)
    base = {
        "project": {"kind": "current"},
        "expected_change_token": original["change_token"],
        "command": {
            "type": "insert_artifact_clip",
            "artifact_id": source.artifact_id,
            "media_id": "narration-1",
            "clip": {
                "id": "clip-narration-1",
                "type": "audio",
                "track": 1,
                "timeline_start": 0,
                "duration": 2.5,
            },
        },
    }
    preview = bindings["vme.timeline"].handler(context, {"action": "preview", **base})
    assert preview["dry_run"] is True
    assert _current(projects)["change_token"] == original["change_token"]

    applied = bindings["vme.timeline"].handler(
        context,
        {
            "action": "apply",
            **base,
            "command_id": "insert-1",
            "idempotency_key": "insert-idem-1",
        },
    )
    assert applied["inverse"]["type"] == "compound"
    loaded = authority.load({"kind": "current"})["project"]
    assert loaded["timeline"]["clips"][0]["media_id"] == "narration-1"

    page = bindings["vme.timeline"].handler(
        context,
        {"action": "events", "project": {"kind": "current"}},
    )["event_page"]
    assert page["next_cursor"] == 1
    assert page["events"][0]["event_type"] == "vme.timeline.changed"
    assert page["events"][0]["affected_entity_ids"] == [
        "narration-1",
        source.artifact_id,
        "clip-narration-1",
    ]


def test_inserting_clip_from_existing_media_keeps_media_on_inverse(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    source = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEdata", media_type="audio/wav", producer="tts"
    )

    def apply(command, number):
        return bindings["vme.timeline"].handler(context, {
            "action": "apply", "project": {"kind": "current"},
            "expected_change_token": projects.load_current()["change_token"],
            "command_id": f"existing-media-{number}",
            "idempotency_key": f"existing-media-{number}",
            "command": command,
        })

    apply({"type": "register_artifact", "artifact_id": source.artifact_id,
           "media_id": "voice-1"}, 1)
    added = apply({"type": "insert_artifact_clip", "artifact_id": source.artifact_id,
                   "media_id": "voice-1", "clip": {"id": "voice-clip", "type": "audio",
                   "track": 1, "timeline_start": 0, "duration": 1}}, 2)
    assert added["inverse"]["commands"] == [
        {"type": "remove_clip", "clip_id": "voice-clip"}
    ]
    apply(added["inverse"], 3)
    project = authority.load({"kind": "current"})["project"]
    assert project["timeline"]["clips"] == []
    assert project["media_bin"][0]["artifact_id"] == source.artifact_id


def test_speech_sidecars_are_project_referenced_and_released_with_clip(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    audio = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEdata", media_type="audio/wav",
        producer="agent-rocko.tts", metadata={"artifact_kind": "audio"},
    )
    srt = artifacts.put_bytes(
        b"1\n00:00:00,000 --> 00:00:01,000\nHello\n",
        media_type="application/x-subrip", producer="agent-rocko.tts",
        parent_artifact_ids=(audio.artifact_id,),
        metadata={"artifact_kind": "captions"},
    )
    timing = artifacts.put_bytes(
        b'{"words":[]}', media_type="application/json", producer="agent-rocko.tts",
        parent_artifact_ids=(audio.artifact_id,),
        metadata={"artifact_kind": "timing"},
    )

    def apply(command, number):
        return bindings["vme.timeline"].handler(context, {
            "action": "apply", "project": {"kind": "current"},
            "expected_change_token": projects.load_current()["change_token"],
            "command_id": f"speech-sidecar-{number}",
            "idempotency_key": f"speech-sidecar-{number}",
            "command": command,
        })

    inserted = apply({
        "type": "insert_artifact_clip", "artifact_id": audio.artifact_id,
        "media_id": "speech-audio", "clip": {
            "id": "speech-clip", "type": "audio", "track": 1,
            "timeline_start": 0, "duration": 1,
            "sidecars": {"srt": srt.artifact_id, "timing": timing.artifact_id},
        },
    }, 1)
    clip = authority.load({"kind": "current"})["project"]["timeline"]["clips"][0]
    assert clip["sidecars"] == {"srt": srt.artifact_id, "timing": timing.artifact_id}
    assert len(artifacts.references(srt.artifact_id)) == 1
    assert len(artifacts.references(timing.artifact_id)) == 1
    apply(inserted["inverse"], 2)
    assert artifacts.references(srt.artifact_id) == ()
    assert artifacts.references(timing.artifact_id) == ()

    with pytest.raises(ApplicationServiceError):
        apply({
            "type": "insert_artifact_clip", "artifact_id": audio.artifact_id,
            "clip": {"id": "bad-sidecar", "type": "audio", "track": 1,
                     "timeline_start": 0, "duration": 1,
                     "sidecars": {"srt": "/private/captions.srt"}},
        }, 3)
    assert artifacts.references(srt.artifact_id) == ()

    other_audio = artifacts.put_bytes(
        b"different audio", media_type="audio/wav", producer="agent-rocko.tts"
    )
    unrelated_srt = artifacts.put_bytes(
        b"unrelated captions", media_type="application/x-subrip",
        producer="agent-rocko.tts", parent_artifact_ids=(other_audio.artifact_id,),
        metadata={"artifact_kind": "captions"},
    )
    with pytest.raises(ApplicationServiceError, match="provenance"):
        apply({
            "type": "insert_artifact_clip", "artifact_id": audio.artifact_id,
            "clip": {"id": "wrong-parent", "type": "audio", "track": 1,
                     "timeline_start": 0, "duration": 1,
                     "sidecars": {"srt": unrelated_srt.artifact_id}},
        }, 4)
    assert artifacts.references(unrelated_srt.artifact_id) == ()


def _clip_patch_runtime(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    source = artifacts.put_bytes(b"image-fixture", media_type="image/png", producer="test")
    sequence = 0

    def apply(command):
        nonlocal sequence
        sequence += 1
        return bindings["vme.timeline"].handler(context, {
            "action": "apply", "project": {"kind": "current"},
            "expected_change_token": projects.load_current()["change_token"],
            "command_id": f"clip-patch-{sequence}", "idempotency_key": f"clip-patch-idem-{sequence}",
            "command": command,
        })

    apply({"type": "insert_artifact_clip", "artifact_id": source.artifact_id,
           "media_id": "picture", "clip": {"id": "visual", "type": "image", "track": 0,
           "timeline_start": 0, "duration": 2}})
    return projects, source, apply


def test_clip_update_inverse_restores_absent_beat_fields_and_renderability(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan

    projects, source, apply = _clip_patch_runtime(tmp_path)
    original = copy.deepcopy(projects.load_current()["project"]["timeline"]["clips"][0])
    assert "beat_sources" not in original and "beat_reactors" not in original
    changed = apply({"type": "update_clip", "clip_id": "visual", "patch": {
        "beat_sources": [{"id": "grid", "mode": "manual_bpm", "bpm": 120}],
        "beat_reactors": [{"id": "flash", "source_id": "grid", "scope": "clip",
                           "targets": [{"property": "light_flash.strength", "mix_mode": "override"}]}],
    }})

    def compile_current():
        return compile_vme_ffmpeg_plan(projects.load_current()["project"],
            source_paths={"picture": tmp_path / "source.png"},
            probes={"picture": VmeMediaProbe(artifact_id=source.artifact_id,
                has_video=True, has_audio=False, width=320, height=180,
                duration_seconds=None, fps=None)},
            output_path=tmp_path / "output.mp4").public_descriptor()

    assert compile_current()["manual_beat_target_binding_count"] == 1
    undone = apply(changed["inverse"])
    assert projects.load_current()["project"]["timeline"]["clips"][0] == original
    assert compile_current()["manual_beat_target_binding_count"] == 0
    apply(undone["inverse"])
    assert compile_current()["manual_beat_target_binding_count"] == 1


def test_clip_update_inverse_preserves_explicit_null_empty_arrays_and_other_metadata(tmp_path):
    projects, _source, apply = _clip_patch_runtime(tmp_path)
    apply({"type": "update_clip", "clip_id": "visual", "patch": {
        "beat_sources": None, "beat_reactors": [], "donor_metadata": {"keep": [1, None]},
    }})
    original = copy.deepcopy(projects.load_current()["project"]["timeline"]["clips"][0])
    changed = apply({"type": "update_clip", "clip_id": "visual",
        "patch": {"beat_sources": [], "introduced": None}, "remove_fields": ["beat_reactors"]})
    apply(changed["inverse"])
    restored = projects.load_current()["project"]["timeline"]["clips"][0]
    assert restored == original
    assert "beat_sources" in restored and restored["beat_sources"] is None
    assert restored["beat_reactors"] == [] and "introduced" not in restored


@pytest.mark.parametrize("remove_fields,patch", [
    (["id"], {}), (["type"], {}), (["beat_sources", "beat_sources"], {}),
    (["beat_sources"], {"beat_sources": []}), ([1], {}), (None, {}),
    ("beat_sources", {}), (["media_id"], {}),
])
def test_clip_remove_fields_cannot_bypass_identity_or_project_validation(tmp_path, remove_fields, patch):
    projects, _source, apply = _clip_patch_runtime(tmp_path)
    before = projects.load_current()
    with pytest.raises(ApplicationServiceError):
        apply({"type": "update_clip", "clip_id": "visual", "patch": patch, "remove_fields": remove_fields})
    after = projects.load_current()
    assert after["change_token"] == before["change_token"]
    assert after["project"] == before["project"]


def test_clip_inverse_removal_roundtrips_through_frozen_service_registry(tmp_path):
    projects, _artifacts, _authority, bindings, context = _runtime(tmp_path)
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in bindings.values():
        registry.bind(binding.capability_id, binding.handler, binding.status_provider,
                      binding.stream_handler)
    registry.freeze()

    def invoke(action, command, number):
        payload = {"action": action, "project": {"kind": "current"},
                   "expected_change_token": projects.load_current()["change_token"],
                   "command": command}
        if action == "apply":
            payload.update(command_id=f"registry-inverse-{number}",
                           idempotency_key=f"registry-inverse-{number}")
        response = registry.invoke("vme.timeline", context, payload)
        assert response.ok, response.as_dict()
        return response.as_dict()["result"]

    invoke("apply", {"type": "add_clip", "clip": {
        "id": "title", "type": "text", "track": 2, "timeline_start": 0,
        "duration": 2, "text": "Original"}}, 1)
    original = copy.deepcopy(projects.load_current()["project"]["timeline"]["clips"])
    applied = invoke("apply", {"type": "update_clip", "clip_id": "title",
                              "patch": {"beat_sources": [], "beat_reactors": []}}, 2)
    inverse = applied["inverse"]
    assert set(inverse["remove_fields"]) == {"beat_sources", "beat_reactors"}
    invoke("preview", inverse, 3)
    invoke("apply", inverse, 3)
    assert projects.load_current()["project"]["timeline"]["clips"] == original


def test_manual_bpm_color_effect_configuration_uses_normal_timeline_authority(
    tmp_path,
):
    projects, _artifacts, authority, bindings, context = _runtime(tmp_path)
    original = projects.load_current()
    timeline = copy.deepcopy(original["project"]["timeline"])
    timeline["beat_sources"] = [
        {
            "id": "manual-grid",
            "mode": "manual_bpm",
            "bpm": 120.0,
            "offset": 0.0,
            "time_signature": [4, 4],
            "duration": 0.0,
        }
    ]
    timeline["beat_reactors"] = [
        {
            "id": "color-pulse",
            "enabled": True,
            "source_id": "manual-grid",
            "scope": "project",
            "mix_mode": "stack",
            "target_track": 0,
            "target_clip_id": "",
            "preset": "soft_pulse",
            "triggers": {
                "beat_filter": "all",
                "division": "beat",
                "phase_offset": 0.0,
                "min_strength": 0.0,
            },
            "response": {
                "attack": 0.025,
                "release": 0.18,
                "smooth": 0.2,
                "intensity": 1.0,
                "randomness": 0.0,
            },
            "targets": [],
        }
    ]
    payload = {
        "action": "apply",
        "project": {"kind": "current"},
        "expected_change_token": original["change_token"],
        "command_id": "manual-color-effect-1",
        "idempotency_key": "manual-color-effect-idem-1",
        "command": {"type": "replace_timeline", "timeline": timeline},
    }

    first = bindings["vme.timeline"].handler(context, payload)
    replay = bindings["vme.timeline"].handler(context, payload)

    assert replay == first
    assert first["inverse"]["type"] == "replace_timeline"
    loaded = authority.load({"kind": "current"})["project"]
    assert loaded["timeline"]["beat_sources"] == timeline["beat_sources"]
    assert loaded["timeline"]["beat_reactors"] == timeline["beat_reactors"]
    page = bindings["vme.timeline"].handler(
        context,
        {"action": "events", "project": {"kind": "current"}},
    )["event_page"]
    assert page["next_cursor"] == 1
    assert page["events"][0]["affected_entity_ids"] == ["timeline"]


def test_analyzed_beat_attachments_retain_exact_map_and_receipt_until_removed(
    tmp_path,
):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    audio = _insert_audio_clip(projects, artifacts, bindings, context)
    map_artifact = artifacts.put_bytes(
        b'{"schema":"vme.beat-map/2"}',
        media_type="application/vnd.agent-rocko.vme-beat-map+json",
        producer="agent-rocko.vme.beat-analysis",
    )
    receipt_artifact = artifacts.put_bytes(
        b'{"schema_version":1}',
        media_type="application/vnd.agent-rocko.vme-beat-analysis-receipt+json",
        producer="agent-rocko.vme.beat-analysis",
        parent_artifact_ids=(map_artifact.artifact_id,),
    )
    timeline = copy.deepcopy(projects.load_current()["project"]["timeline"])
    timeline["beat_sources"] = [
        _beat_attachment(map_artifact.artifact_id, receipt_artifact.artifact_id)
    ]
    payload = _replace_timeline_payload(
        projects, timeline, command_id="attach-analyzed-beats"
    )

    attached = bindings["vme.timeline"].handler(context, payload)
    replay = bindings["vme.timeline"].handler(context, payload)

    assert replay == attached
    map_references = artifacts.references(map_artifact.artifact_id)
    receipt_references = artifacts.references(receipt_artifact.artifact_id)
    assert len(map_references) == len(receipt_references) == 1
    assert map_references[0].purpose == "vme-beat-map"
    assert receipt_references[0].purpose == "vme-beat-receipt"
    assert map_references[0].owner_kind == receipt_references[0].owner_kind == (
        "project"
    )
    assert map_references[0].reference_id.startswith("vme-beat-ref:")
    assert receipt_references[0].reference_id.startswith("vme-beat-ref:")
    assert map_references[0].reference_id != receipt_references[0].reference_id
    assert artifacts.references(audio.artifact_id) == (
        authority._reference("current", "beat-audio-media", audio.artifact_id),
    )

    without_attachment = copy.deepcopy(
        projects.load_current()["project"]["timeline"]
    )
    without_attachment.pop("beat_sources")
    bindings["vme.timeline"].handler(
        context,
        _replace_timeline_payload(
            projects,
            without_attachment,
            command_id="remove-analyzed-beats",
        ),
    )
    assert artifacts.references(map_artifact.artifact_id) == ()
    assert artifacts.references(receipt_artifact.artifact_id) == ()
    assert len(artifacts.references(audio.artifact_id)) == 1


def test_analyzed_beat_reference_verify_all_and_save_rollback_are_atomic(
    tmp_path, monkeypatch
):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _insert_audio_clip(projects, artifacts, bindings, context)
    map_artifact = artifacts.put_bytes(
        b'{"schema":"vme.beat-map/2"}',
        media_type="application/vnd.agent-rocko.vme-beat-map+json",
        producer="agent-rocko.vme.beat-analysis",
    )
    missing_receipt_id = "sha256:" + "f" * 64
    timeline = copy.deepcopy(projects.load_current()["project"]["timeline"])
    timeline["beat_sources"] = [
        _beat_attachment(map_artifact.artifact_id, missing_receipt_id)
    ]

    with pytest.raises(ApplicationServiceError) as missing:
        bindings["vme.timeline"].handler(
            context,
            _replace_timeline_payload(
                projects,
                timeline,
                command_id="attach-missing-beat-receipt",
            ),
        )
    assert missing.value.code == "vme.artifact_conflict"
    assert artifacts.references(map_artifact.artifact_id) == ()

    receipt_artifact = artifacts.put_bytes(
        b'{"schema_version":1}',
        media_type="application/vnd.agent-rocko.vme.beat-analysis-receipt+json",
        producer="agent-rocko.vme.beat-analysis",
        parent_artifact_ids=(map_artifact.artifact_id,),
    )
    timeline["beat_sources"] = [
        _beat_attachment(map_artifact.artifact_id, receipt_artifact.artifact_id)
    ]
    payload = _replace_timeline_payload(
        projects, timeline, command_id="attach-beats-save-failure"
    )

    def fail_save(*_args, **_kwargs):
        raise RuntimeError("simulated analyzed-beat save failure")

    monkeypatch.setattr(projects, "save_current", fail_save)
    with pytest.raises(RuntimeError, match="analyzed-beat save failure"):
        bindings["vme.timeline"].handler(context, payload)
    assert artifacts.references(map_artifact.artifact_id) == ()
    assert artifacts.references(receipt_artifact.artifact_id) == ()


def test_analyzed_beat_marker_recovery_preserves_exact_references(
    tmp_path, monkeypatch
):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _insert_audio_clip(projects, artifacts, bindings, context)
    map_artifact = artifacts.put_bytes(
        b'{"schema":"vme.beat-map/2"}',
        media_type="application/vnd.agent-rocko.vme.beat-map+json",
        producer="agent-rocko.vme.beat-analysis",
    )
    receipt_artifact = artifacts.put_bytes(
        b'{"schema_version":1}',
        media_type="application/vnd.agent-rocko.vme.beat-analysis-receipt+json",
        producer="agent-rocko.vme.beat-analysis",
        parent_artifact_ids=(map_artifact.artifact_id,),
    )
    timeline = copy.deepcopy(projects.load_current()["project"]["timeline"])
    timeline["beat_sources"] = [
        _beat_attachment(map_artifact.artifact_id, receipt_artifact.artifact_id)
    ]
    payload = _replace_timeline_payload(
        projects, timeline, command_id="attach-beats-uncertain-save"
    )
    original_save = projects.save_current

    def save_then_report_failure(*args, **kwargs):
        original_save(*args, **kwargs)
        raise OSError("simulated analyzed-beat fsync uncertainty")

    monkeypatch.setattr(projects, "save_current", save_then_report_failure)
    with pytest.raises(OSError, match="fsync uncertainty"):
        bindings["vme.timeline"].handler(context, payload)
    assert len(artifacts.references(map_artifact.artifact_id)) == 1
    assert len(artifacts.references(receipt_artifact.artifact_id)) == 1

    monkeypatch.setattr(projects, "save_current", original_save)
    recovered = bindings["vme.timeline"].handler(context, payload)

    assert recovered["recovered_after_interruption"] is True
    assert len(artifacts.references(map_artifact.artifact_id)) == 1
    assert len(artifacts.references(receipt_artifact.artifact_id)) == 1


def test_stale_revision_is_explicit_and_command_is_not_applied(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    source = artifacts.put_bytes(b"image", media_type="image/png", producer="test")
    original = _current(projects)
    changed = empty_vme_project()
    changed["label"] = "concurrent change"
    projects.save_current(changed, expected_change_token=original["change_token"])
    with pytest.raises(ApplicationServiceError) as raised:
        bindings["vme.timeline"].handler(
            context,
            {
                "action": "apply",
                "project": {"kind": "current"},
                "expected_change_token": original["change_token"],
                "command_id": "stale-1",
                "idempotency_key": "stale-idem-1",
                "command": {
                    "type": "register_artifact",
                    "artifact_id": source.artifact_id,
                },
            },
        )
    assert raised.value.code == "vme.project_conflict"
    assert _current(projects)["project"]["media_bin"] == []


def test_named_project_create_and_delete_are_durable_and_idempotent(tmp_path):
    projects, _artifacts, _authority, bindings, context = _runtime(tmp_path)
    create = {
        "action": "create",
        "project": {"kind": "named", "name": "My Film"},
        "command_id": "create-film-1",
        "idempotency_key": "create-film-idem",
    }
    first = bindings["vme.projects"].handler(context, create)
    assert first["revision"] == 1
    assert bindings["vme.projects"].handler(context, create) == first
    assert projects.load_named("My Film")["revision"] == 1

    delete = {
        "action": "delete",
        "project": {"kind": "named", "name": "My Film"},
        "expected_revision": 1,
        "confirm": True,
        "command_id": "delete-film-1",
        "idempotency_key": "delete-film-idem",
    }
    deleted = bindings["vme.projects"].handler(context, delete)
    assert deleted["deleted"] is True
    assert bindings["vme.projects"].handler(context, delete) == deleted
    with pytest.raises(FileNotFoundError):
        projects.load_named("My Film")


def test_project_validation_rejects_donor_filesystem_source_fields(tmp_path):
    projects, _artifacts, _authority, _bindings, _context = _runtime(tmp_path)
    project = empty_vme_project()
    project["timeline"]["clips"].append(
        {
            "id": "bad-clip",
            "type": "video",
            "track": 0,
            "duration": 1,
            "path": "C:\\private\\movie.mp4",
        }
    )
    with pytest.raises(ValueError, match="artifact identity"):
        projects.save_named(project, name="Unsafe", expected_revision=0)


def test_registry_project_create_media_import_and_delete_accept_frozen_requests(tmp_path):
    projects, _artifacts, authority, _bindings, context = _runtime(tmp_path)
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_vme_application_service_bindings(authority):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    selector = {"kind": "named", "name": "Registry media"}
    create = {"action": "create", "project": selector,
              "command_id": "registry-create", "idempotency_key": "registry-create-idem"}
    created = registry.invoke("vme.projects", context, create)
    assert created.ok, created.as_dict()
    assert registry.invoke("vme.projects", context, create).result == created.result
    content = b"RIFF\x00\x00\x00\x00WAVEregistry-test"
    payload = _media_ingress_payload(projects, content, command_id="registry-import")
    payload.pop("expected_change_token")
    payload.update(project=selector, expected_revision=created.result["revision"],
                   display_name="registry.wav", media_type="audio/wav")
    imported = registry.invoke("vme.timeline", context, payload)
    assert imported.ok, imported.as_dict()
    assert len(projects.load_named("Registry media")["project"]["media_bin"]) == 1
    deleted = registry.invoke("vme.projects", context, {
        "action": "delete", "project": selector, "expected_revision": imported.result["revision"],
        "confirm": True, "command_id": "registry-delete", "idempotency_key": "registry-delete-idem",
    })
    assert deleted.ok, deleted.as_dict()
    assert deleted.result["deleted"] is True


def test_vme_services_are_bound_to_the_shared_remote_capability_catalog(tmp_path):
    _projects, _artifacts, authority, bindings, context = _runtime(tmp_path)
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_vme_application_service_bindings(authority):
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
        )
    registry.freeze()

    result = registry.invoke("vme.timeline", context, {"action": "capabilities"})
    assert result.ok is True
    assert result.result["artifact_identity_required"] is True
    assert result.result["durable_idempotency"] is True
    assert result.result["media_ingress"]["maximum_decoded_bytes"] == (
        MAX_VME_INLINE_MEDIA_BYTES
    )
    assert result.result["media_ingress"]["filesystem_paths_allowed"] is False
    assert result.result["media_ingress"]["urls_allowed"] is False
    discovered = registry.catalog(principal=context.principal)
    vme = {
        item["capability_id"]: item
        for item in discovered["capabilities"]
        if item["capability_id"].startswith("vme.")
    }
    assert set(vme) == {
        "vme.audio",
        "vme.beats",
        "vme.media_upload",
        "vme.projects",
        "vme.production",
        "vme.render",
        "vme.speech",
        "vme.timeline",
        "vme.transcription",
    }
    assert vme["vme.timeline"]["remote_policy"] == "authenticated"
    assert vme["vme.timeline"]["supports_cancellation"] is True
    assert vme["vme.audio"]["remote_policy"] == "authenticated"


def test_core_timeline_command_families_compose_under_one_revision_stream(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    source = artifacts.put_bytes(
        b"RIFF\x00\x00\x00\x00WAVEvoice", media_type="audio/wav", producer="test"
    )
    command_number = 0

    def apply(command: dict) -> dict:
        nonlocal command_number
        command_number += 1
        current = projects.load_current()
        return dict(
            bindings["vme.timeline"].handler(
                context,
                {
                    "action": "apply",
                    "project": {"kind": "current"},
                    "expected_change_token": current["change_token"],
                    "command_id": f"family-{command_number}",
                    "idempotency_key": f"family-idem-{command_number}",
                    "command": command,
                },
            )
        )

    apply(
        {"type": "add_track", "track": {"track": 10, "type": "video", "name": "B roll"}}
    )
    apply({"type": "update_track", "track": 10, "patch": {"name": "B-roll"}})
    apply(
        {
            "type": "add_clip",
            "clip": {
                "id": "title-a",
                "type": "text",
                "track": 2,
                "timeline_start": 0,
                "duration": 2,
                "text": "Title A",
            },
        }
    )
    apply({"type": "move_clip", "clip_id": "title-a", "track": 2, "timeline_start": 1})
    apply(
        {
            "type": "add_clip",
            "clip": {
                "id": "title-b",
                "type": "text",
                "track": 2,
                "timeline_start": 3,
                "duration": 2,
                "text": "Title B",
            },
        }
    )
    apply(
        {
            "type": "add_transition",
            "collection": "transition_pairs",
            "transition": {
                "id": "transition-1",
                "from_clip_id": "title-a",
                "to_clip_id": "title-b",
                "type": "fade",
                "duration": 0.5,
            },
        }
    )
    apply(
        {
            "type": "update_transition",
            "collection": "transition_pairs",
            "transition_id": "transition-1",
            "patch": {"duration": 0.75},
        }
    )
    apply(
        {
            "type": "remove_transition",
            "collection": "transition_pairs",
            "transition_id": "transition-1",
        }
    )
    apply(
        {
            "type": "register_artifact",
            "artifact_id": source.artifact_id,
            "media_id": "voice-1",
        }
    )
    apply(
        {
            "type": "add_clip",
            "clip": {
                "id": "voice-placeholder",
                "type": "audio",
                "track": 1,
                "timeline_start": 0,
                "duration": 1,
                "placeholder": {"state": "pending", "job_id": "tts-job-1"},
            },
        }
    )
    apply(
        {
            "type": "resolve_placeholder",
            "clip_id": "voice-placeholder",
            "media_id": "voice-1",
        }
    )
    apply({"type": "remove_clip", "clip_id": "voice-placeholder"})
    apply({"type": "remove_media", "media_id": "voice-1"})
    apply({"type": "remove_track", "track": 10})
    output = authority.load({"kind": "current"})["project"]["output"]
    apply({"type": "set_output", "output": {**output, "width": 1280, "height": 720}})
    apply(
        {
            "type": "compound",
            "commands": [
                {"type": "add_track", "track": {"track": 11, "type": "video"}},
                {"type": "remove_track", "track": 11},
            ],
        }
    )

    project = authority.load({"kind": "current"})["project"]
    assert project["output"]["width"] == 1280
    assert {item["id"] for item in project["timeline"]["clips"]} == {
        "title-a",
        "title-b",
    }
    assert "voice-1" not in {item["media_id"] for item in project["media_bin"]}
    page = authority.events(
        {"kind": "current"}, after_cursor=0, limit=100, generation=None
    )
    assert page["next_cursor"] == command_number == 16


def test_background_pulses_review_save_and_inverse_preserve_unrelated_timeline(tmp_path):
    import subprocess
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan

    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    source = _insert_audio_clip(projects, artifacts, bindings, context)
    visual = artifacts.put_bytes(b"image-fixture", media_type="image/png", producer="test")
    bindings["vme.timeline"].handler(context, {
        "action": "apply", "project": {"kind": "current"},
        "expected_change_token": projects.load_current()["change_token"],
        "command_id": "background-visual", "idempotency_key": "background-visual",
        "command": {"type": "insert_artifact_clip", "artifact_id": visual.artifact_id,
            "media_id": "visual", "clip": {"id": "visual", "type": "image", "track": 0,
                "timeline_start": 1, "duration": 2}},
    })
    original = projects.load_current()
    before = copy.deepcopy(original["project"]["timeline"])
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in bindings.values():
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    fixture = tmp_path / "background-fixture.json"
    fixture.write_text(json.dumps(_authority.load({"kind": "current"})["project"]), encoding="utf8")
    root = Path(__file__).resolve().parents[2]
    generated = subprocess.run(["node", str(root / "tests/ui/fixtures/vme-background-pulse-payload.mjs"), str(fixture)],
        cwd=root, capture_output=True, text=True, check=True, timeout=10)
    command = json.loads(generated.stdout)
    base = {"project": {"kind": "current"}, "expected_change_token": original["change_token"], "command": command}
    preview = registry.invoke("vme.timeline", context, {"action": "preview", **base})
    assert preview.ok, preview.as_dict()
    assert projects.load_current()["change_token"] == original["change_token"]
    applied = registry.invoke("vme.timeline", context, {"action": "apply", **base,
        "command_id": "background-apply", "idempotency_key": "background-apply"})
    assert applied.ok, applied.as_dict()
    saved = projects.load_current()["project"]
    assert saved["timeline"]["clips"] == before["clips"]
    assert saved["timeline"] == command["timeline"]
    plan = compile_vme_ffmpeg_plan(saved,
        source_paths={"beat-audio-media": artifacts.root / source.relative_path, "visual": artifacts.root / visual.relative_path},
        probes={"beat-audio-media": VmeMediaProbe(source.artifact_id, False, True, 0, 0, 4.0, None),
                "visual": VmeMediaProbe(visual.artifact_id, True, False, 32, 32, None, None)},
        output_path=tmp_path / "background.mp4")
    assert plan.manual_beat_target_binding_count == 1
    assert "brightness='min(0.35" in plan.filter_complex
    stale = registry.invoke("vme.timeline", context, {"action": "apply", **base,
        "command_id": "stale-background", "idempotency_key": "stale-background"})
    assert not stale.ok
    undone = registry.invoke("vme.timeline", context, {"action": "apply", "project": {"kind": "current"},
        "expected_change_token": projects.load_current()["change_token"], "command": applied.as_dict()["result"]["inverse"],
        "command_id": "undo-background", "idempotency_key": "undo-background"})
    assert undone.ok, undone.as_dict()
    assert projects.load_current()["project"]["timeline"] == before


@pytest.mark.parametrize("selector_fields", [
    {"kind": "named", "name": "My Film"},
    {"project_name": "My Film"},
    {"project": "My Film"},
    {"project": {"kind": "current", "name": "My Film"}},
])
def test_project_load_bad_selector_explains_retry_without_read_or_write(tmp_path, monkeypatch, selector_fields):
    projects, _artifacts, authority, bindings, context = _runtime(tmp_path)
    bindings["vme.projects"].handler(context, {
        "action": "create", "project": {"kind": "named", "name": "My Film"},
        "command_id": "selector-film", "idempotency_key": "selector-film-idem",
    })
    before = projects.load_named("My Film")
    valid = {"action": "load", "project": {"kind": "named", "name": "My Film"}}
    loaded = bindings["vme.projects"].handler(context, valid)
    assert loaded["selector"] == valid["project"]
    assert loaded["change_token"] == before["change_token"]
    assert bindings["vme.projects"].handler(context, {"action": "load"})["selector"] == {"kind": "current"}
    def unexpected_read(_selector):
        pytest.fail("A malformed selector must not dispatch a project read")
    monkeypatch.setattr(authority, "load", unexpected_read)
    with pytest.raises(ApplicationServiceError) as raised:
        bindings["vme.projects"].handler(context, {"action": "load", **selector_fields})
    assert raised.value.code == "vme.invalid_request"
    assert raised.value.status == 400
    assert '{"action":"load","project":{"kind":"named","name":"<project name>"}}' in raised.value.message
    assert projects.load_named("My Film") == before
