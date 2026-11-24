"""The actual beat inspector's commands must survive save/compile/undo."""

import copy
import json
import subprocess
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationServiceRegistry,
    declare_application_service_catalog,
    load_application_service_catalog,
)
from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan
from tests.foundation.test_vme_application_services import _runtime
from vme_core.bridge_anim import beat_target_defaults
from vme_core.manual_beat_reactors import MANUAL_BEAT_BACKGROUND_TARGETS, MANUAL_BEAT_TARGETS


@pytest.mark.parametrize("inspector", ["beat", "key_color"])
def test_qualified_clip_controls_from_inspector_review_save_compile_and_undo(tmp_path, inspector):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    visual = artifacts.put_bytes(b"image-fixture", media_type="image/png", producer="test")
    bindings["vme.timeline"].handler(context, {
        "action": "apply", "project": {"kind": "current"},
        "expected_change_token": projects.load_current()["change_token"],
        "command_id": "visual", "idempotency_key": "visual",
        "command": {"type": "insert_artifact_clip", "artifact_id": visual.artifact_id,
            "media_id": "visual", "clip": {"id": "visual", "type": "image", "track": 0,
                "timeline_start": 1, "duration": 2}},
    })
    bindings["vme.timeline"].handler(context, {
        "action": "apply", "project": {"kind": "current"},
        "expected_change_token": projects.load_current()["change_token"],
        "command_id": "title", "idempotency_key": "title",
        "command": {"type": "add_clip", "clip": {"id": "title", "type": "text", "track": 2,
            "timeline_start": 0, "duration": 2, "text": "Keep this title"}},
    })
    before = copy.deepcopy(projects.load_current()["project"])
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in bindings.values():
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    fixture = tmp_path / "project.json"
    fixture.write_text(json.dumps(authority.load({"kind": "current"})["project"]), encoding="utf8")
    root = Path(__file__).resolve().parents[2]
    generated = subprocess.run([
        "node", str(root / "tests/ui/fixtures/vme-beat-effects-payloads.mjs"), str(fixture), inspector,
    ], cwd=root, capture_output=True, text=True, check=True, timeout=10)
    commands = json.loads(generated.stdout)
    supported = {"transparent", "invert", "matte", "inverse_matte"} if inspector == "key_color" else MANUAL_BEAT_TARGETS - MANUAL_BEAT_BACKGROUND_TARGETS
    assert {command["patch"]["effects"][0]["key_mode"] if inspector == "key_color" else
            command["patch"]["beat_reactors"][0]["targets"][0]["property"] for command in commands} == supported
    assert len(commands) == len(supported)
    for index, command in enumerate(commands):
        target = command["patch"]["beat_reactors"][0]["targets"][0] if inspector == "beat" else None
        if target and not target["property"].endswith(".strength"):
            defaults = beat_target_defaults(target["property"])
            assert all(target[key] == defaults[key] for key in ("base", "amount", "min", "max"))
            assert target["mix_mode"] == defaults.get("mix_mode", "override")
        current = projects.load_current()
        base = {"project": {"kind": "current"}, "expected_change_token": current["change_token"], "command": command}
        preview = registry.invoke("vme.timeline", context, {"action": "preview", **base})
        assert preview.ok, preview.as_dict()
        assert projects.load_current()["change_token"] == current["change_token"]
        applied = registry.invoke("vme.timeline", context, {"action": "apply", **base,
            "command_id": f"beat-{index}", "idempotency_key": f"beat-{index}"})
        assert applied.ok, applied.as_dict()
        saved = projects.load_current()["project"]
        plan = compile_vme_ffmpeg_plan(saved,
            source_paths={"visual": artifacts.root / visual.relative_path},
            probes={"visual": VmeMediaProbe(visual.artifact_id, True, False, 32, 32, None, None)},
            output_path=tmp_path / "beat.mp4")
        assert plan.manual_beat_target_binding_count == (1 if inspector == "beat" else 0)
        assert plan.filter_complex
        undone = registry.invoke("vme.timeline", context, {"action": "apply", "project": {"kind": "current"},
            "expected_change_token": projects.load_current()["change_token"], "command": applied.as_dict()["result"]["inverse"],
            "command_id": f"undo-{index}", "idempotency_key": f"undo-{index}"})
        assert undone.ok, undone.as_dict()
        restored = projects.load_current()["project"]
        for field in ("timeline", "media_bin", "output"):
            assert restored[field] == before[field]
