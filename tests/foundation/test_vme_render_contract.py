from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_rocko.vme_project_store import AgentRockoVmeProjectStore
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import (
    VmeApplicationAuthority,
    build_vme_application_service_bindings,
)
from vme_core import (
    CONTRACT_ID,
    DONOR_COMMIT,
    build_preflight,
    contract_digest,
    plan_transitions,
    public_contract,
)


def _pure_preflight(output_overrides: dict | None = None) -> dict:
    output = {
        "width": 1280,
        "height": 720,
        "fps": 30,
        "acceleration": "auto",
        "scale_quality": "auto",
        "fps_interpolation": "auto",
    }
    output.update(output_overrides or {})
    return build_preflight(
        [
            {
                "id": "title",
                "type": "text",
                "track": 2,
                "timeline_start": 0,
                "duration": 1,
                "text": "Agent Rocko",
            }
        ],
        output,
    )


def _runtime(tmp_path: Path):
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    authority = VmeApplicationAuthority(
        projects, artifacts, tmp_path / "state/jobs/vme-application.sqlite3"
    )
    binding = {
        item.capability_id: item
        for item in build_vme_application_service_bindings(authority)
    }["vme.timeline"]
    context = ApplicationServiceContext(
        "vme-render-contract-request",
        ApplicationPrincipal.internal("vme-render-owner", ("vme:timeline",)),
    )
    return projects, artifacts, binding, context


def test_transferred_contract_preserves_22_transitions_and_timing_semantics():
    contract = public_contract()
    assert CONTRACT_ID == "vme.render-contract/2"
    assert DONOR_COMMIT == "189789d69f07392d7876077d41658c2a35747a5d"
    assert len(contract["transitions"]["types"]) == 22
    assert contract["transitions"]["duration"] == {
        "minimum_seconds": 0.04,
        "maximum_seconds": 5.0,
        "clip_fraction_limit": 0.45,
        "clamp_reporting": (
            "effective duration and a warning are recorded in the render manifest"
        ),
    }
    assert len(contract_digest()) == 64


def test_transition_plan_preserves_absolute_timeline_and_fails_closed():
    clips = [
        {
            "id": "outgoing",
            "type": "image",
            "track": 0,
            "timeline_start": 0,
            "in_time": 0,
            "out_time": 4,
        },
        {
            "id": "incoming",
            "type": "image",
            "track": 0,
            "timeline_start": 4,
            "in_time": 0,
            "out_time": 4,
        },
    ]
    planned = plan_transitions(
        clips,
        transition_pairs=[
            {
                "schema": "vme.transition-pair/1",
                "from_clip_id": "outgoing",
                "to_clip_id": "incoming",
                "type": "fadeblack",
                "duration": 1,
            }
        ],
    )
    assert planned["ok"] is True
    assert planned["transitions"][0]["boundary"] == 4
    assert planned["transitions"][0]["start"] == 3
    assert planned["transitions"][0]["preview"] == "fade-color"

    clips[1]["effects"] = [{"type": "glitch", "enabled": True}]
    rejected = plan_transitions(
        clips,
        transition_pairs=[
            {
                "schema": "vme.transition-pair/1",
                "from_clip_id": "outgoing",
                "to_clip_id": "incoming",
                "type": "fade",
                "duration": 1,
            }
        ],
    )
    assert rejected["ok"] is False
    assert "cannot be frozen" in rejected["errors"][0]


def test_preflight_resolves_auto_modes_to_the_qualified_cpu_path():
    preflight = _pure_preflight()

    assert preflight["ok"] is True
    assert preflight["estimates"]["ai_requested"] is False
    assert preflight["estimates"]["ai_may_run"] is False
    quality = preflight["quality_preflight"]
    assert quality["qualified"] is True
    assert quality["acceleration_mode"] == "auto"
    assert quality["effective_acceleration"] == "cpu"
    assert quality["scale_mode"] == "auto"
    assert quality["effective_scale_mode"] == "lanczos"
    assert quality["fps_mode"] == "auto"
    assert quality["effective_fps_mode"] == "off"
    assert quality["upscale_may_run"] is False
    assert quality["rife_may_run"] is False
    assert quality["upscale_model"] is None
    assert quality["rife_model"] is None


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("scale_quality", "ai"),
        ("fps_interpolation", "rife"),
    ),
)
def test_preflight_fails_closed_on_unqualified_output_modes(field: str, value: str):
    preflight = _pure_preflight({field: value})

    assert preflight["ok"] is False
    assert preflight["quality_preflight"]["qualified"] is False
    assert preflight["quality_preflight"]["upscale_may_run"] is False
    assert preflight["quality_preflight"]["rife_may_run"] is False
    effective_key = {
        "acceleration": "effective_acceleration",
        "scale_quality": "effective_scale_mode",
        "fps_interpolation": "effective_fps_mode",
    }[field]
    assert preflight["quality_preflight"][effective_key] is None
    assert any(f"output.{field}" in error for error in preflight["errors"])


def test_gpu_preflight_requires_runtime_encoder_selection_without_enabling_ai():
    preflight = _pure_preflight({"acceleration": "gpu"})
    assert preflight["ok"] is True
    assert preflight["quality_preflight"]["effective_acceleration"] == "runtime_selected"
    assert preflight["quality_preflight"]["upscale_may_run"] is False
    assert preflight["quality_preflight"]["rife_may_run"] is False


def test_ar_project_preflight_resolves_cas_privately_and_executes_nothing(tmp_path):
    projects, artifacts, binding, context = _runtime(tmp_path)
    source = artifacts.put_bytes(
        b"RIFF\x04\x00\x00\x00WAVE", media_type="audio/wav", producer="tts"
    )
    current = projects.load_current()
    binding.handler(
        context,
        {
            "action": "apply",
            "project": {"kind": "current"},
            "expected_change_token": current["change_token"],
            "command_id": "insert-generated-audio",
            "idempotency_key": "insert-generated-audio-key",
            "command": {
                "type": "insert_artifact_clip",
                "artifact_id": source.artifact_id,
                "media_id": "narration",
                "clip": {
                    "id": "narration-clip",
                    "type": "audio",
                    "track": 1,
                    "timeline_start": 0,
                    "duration": 2,
                },
            },
        },
    )
    result = binding.handler(
        context,
        {"action": "render_preflight", "project": {"kind": "current"}},
    )
    assert result["preflight"]["ok"] is True
    assert result["preflight"]["renderer"] == "positioned-v2"
    assert result["preflight"]["estimates"]["timeline_seconds"] == 2
    assert result["render_manifest"]["contract"] == CONTRACT_ID
    assert result["source_paths_exposed"] is False
    assert result["executes_ffmpeg"] is False
    assert result["loads_models"] is False
    encoded = json.dumps(result)
    assert str(artifacts.root) not in encoded
    assert "relative_path" not in encoded


def test_render_contract_is_available_without_loading_a_project(tmp_path):
    _projects, _artifacts, binding, context = _runtime(tmp_path)
    result = binding.handler(context, {"action": "render_contract"})
    assert result["contract"]["identifier"] == CONTRACT_ID
    assert result["sha256"] == contract_digest()
    capabilities = binding.handler(context, {"action": "capabilities"})
    assert capabilities["transition_types"] == 22
    assert capabilities["render_preflight_executes_ffmpeg"] is False
