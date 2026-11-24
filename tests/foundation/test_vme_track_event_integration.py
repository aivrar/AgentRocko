"""Actual track editor payload through frozen registry, CAS lineage, and compiler."""
from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceRegistry,
    declare_application_service_catalog, load_application_service_catalog,
)
from agent_rocko.vme_application_services import VmeApplicationAuthority, build_vme_application_service_bindings
from agent_rocko.vme_beat_artifacts import load_vme_beat_attachments
from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, VME_PROJECT_FOUNDATION_SCHEMA, empty_vme_project
from .test_vme_beat_artifacts import _fixture


def test_actual_track_editor_commands_preserve_registry_cas_and_undo_boundaries(tmp_path):
    artifacts, fixture, audio, beat_map, receipt = _fixture(tmp_path)
    picture = artifacts.put_bytes(b"image", media_type="image/png", producer="test")
    project = empty_vme_project()
    project["media_bin"] = fixture["media_bin"] + [{"media_id": "picture", "artifact_id": picture.artifact_id,
        "sha256": picture.sha256, "size_bytes": picture.size_bytes, "media_type": picture.media_type}]
    first = {**fixture["timeline"]["clips"][0], "timeline_start": 0.5, "in_time": 0.25}
    second = {**first, "id": "audio-clip-2", "timeline_start": 3, "in_time": 0.5}
    project["timeline"]["clips"] = [{"id": "visual", "type": "image", "track": 0,
        "media_id": "picture", "timeline_start": 0, "duration": 6}, first, second]
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    projects.save_current(project, expected_change_token=projects.load_current()["change_token"])
    authority = VmeApplicationAuthority(projects, artifacts, tmp_path / "authority.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_vme_application_service_bindings(authority):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    context = ApplicationServiceContext("track-events", ApplicationPrincipal.internal("track-owner", ("vme:projects", "vme:timeline")))
    payload_path = tmp_path / "editor.json"
    payload_path.write_text(json.dumps({"project": projects.load_current()["project"],
        "beat_map_artifact_id": beat_map.artifact_id, "processing_receipt_artifact_id": receipt.artifact_id}), encoding="utf8")
    root = Path(__file__).resolve().parents[2]
    generated = subprocess.run(["node", str(root / "tests/ui/fixtures/vme-track-events-payload.mjs"), str(payload_path)],
        cwd=root, capture_output=True, text=True, check=True)
    commands = json.loads(generated.stdout)
    inverses = []
    for index, command in enumerate(commands):
        before = projects.load_current()
        base = {"project": {"kind": "current"}, "expected_change_token": before["change_token"], "command": command}
        preview = registry.invoke("vme.timeline", context, {"action": "preview", **base})
        assert preview.ok, preview.as_dict()
        assert projects.load_current()["change_token"] == before["change_token"]
        result = registry.invoke("vme.timeline", context, {"action": "apply", **base,
            "command_id": f"track-{index}", "idempotency_key": f"track-{index}"})
        assert result.ok, result.as_dict()
        inverses.append(result.as_dict()["result"]["inverse"])
    loaded = projects.load_current()["project"]
    Draft202012Validator(VME_PROJECT_FOUNDATION_SCHEMA).validate(loaded)
    attachments = load_vme_beat_attachments(loaded, artifacts)
    assert len(attachments.attachments) == 2
    assert {item.source_clip_id for item in attachments.attachments} == {first["id"], second["id"]}
    assert len(artifacts.references(beat_map.artifact_id)) == len(artifacts.references(receipt.artifact_id)) == 2
    plan = compile_vme_ffmpeg_plan(loaded,
        source_paths={"audio-media-1": tmp_path / "audio.wav", "picture": tmp_path / "image.png"},
        probes={"audio-media-1": VmeMediaProbe(audio.artifact_id, False, True, 0, 0, 2, None),
                "picture": VmeMediaProbe(picture.artifact_id, True, False, 320, 180, None, None)},
        output_path=tmp_path / "output.mp4", audio_beat_attachments=attachments.attachments)
    assert plan.public_descriptor()["analyzed_beat_target_binding_count"] == 1
    assert beat_map.artifact_id in plan.dependency_artifact_ids
    assert receipt.artifact_id in plan.dependency_artifact_ids
    missing = copy.deepcopy(loaded)
    missing["timeline"]["clips"].remove(missing["timeline"]["clips"][2])
    with pytest.raises(ValueError, match="cover exactly"):
        projects.save_current(missing, expected_change_token=projects.load_current()["change_token"])
    for index, command in enumerate(reversed(inverses)):
        result = registry.invoke("vme.timeline", context, {"action": "apply", "project": {"kind": "current"},
            "expected_change_token": projects.load_current()["change_token"], "command": command,
            "command_id": f"track-undo-{index}", "idempotency_key": f"track-undo-{index}"})
        assert result.ok, result.as_dict()
    assert projects.load_current()["project"]["timeline"] == project["timeline"]
    assert artifacts.references(beat_map.artifact_id) == artifacts.references(receipt.artifact_id) == ()
