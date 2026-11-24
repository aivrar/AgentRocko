from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko.donor_feature_dispositions import (
    DonorFeatureDispositionError,
    DonorFeatureDispositionLedger,
)
from agent_rocko.donor_source_archive import DonorSourceArchive


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _fixture(tmp_path: Path, *, paths: list[str]) -> tuple[DonorSourceArchive, Path]:
    root = tmp_path / "archive"
    payload = root / "sample"
    payload.mkdir(parents=True)
    source = b"def retained():\n    return True\n"
    (payload / "one.py").write_bytes(source)
    sha256 = hashlib.sha256(source).hexdigest()
    aggregate = hashlib.sha256(b"one.py\0" + sha256.encode("ascii") + b"\n").hexdigest()
    archive_manifest = {
        "schema_version": 1,
        "archive_id": "fixture.archive/1",
        "policy": {
            "source_preservation_only": True,
            "production_import_enabled": False,
            "execution_enabled": False,
            "installer_execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
            "adaptation_required": True,
            "ui_assets_included": False,
        },
        "payloads": [
            {
                "payload_id": "sample",
                "donor": "fixture",
                "repository_path_at_transfer": "X:/fixture",
                "source_subpath": ".",
                "root": "sample",
                "git_head_at_transfer": None,
                "dirty_tree_at_transfer": None,
                "file_count": 1,
                "total_bytes": len(source),
                "aggregate_sha256": aggregate,
                "extensions": {".py": 1},
                "preserved_feature_families": ["fixture"],
                "current_ar_truth": "Fixture source is inert.",
            }
        ],
    }
    (root / "source-manifests.json").write_text(
        json.dumps(archive_manifest), encoding="utf-8"
    )
    disposition = {
        "schema_version": 1,
        "ledger_id": "fixture.dispositions/1",
        "archive_id": "fixture.archive/1",
        "policy": {
            "exactly_once_source_coverage": True,
            "production_import_enabled": False,
            "donor_execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
            "unresolved_features_visible": True,
        },
        "groups": [
            {
                "group_id": "fixture-group",
                "payload_id": "sample",
                "feature_family": "fixture",
                "status": "preserved_unbound",
                "source_paths": paths,
                "ar_paths": [],
                "production_enabled": False,
                "reason": "Fixture source remains retained and unbound.",
            }
        ],
    }
    disposition_path = root / "feature-dispositions.json"
    disposition_path.write_text(json.dumps(disposition), encoding="utf-8")
    return DonorSourceArchive(root), disposition_path


def test_production_ledger_accounts_for_every_retained_file_exactly_once() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    summary = ledger.summary()

    assert summary["complete_source_coverage"] is True
    assert summary["covered_file_count"] == summary["archive_file_count"] == 185
    assert summary["group_count"] == 40
    assert summary["group_status_counts"] == {
        "adapted_bound": 1,
        "adapted_partial": 18,
        "installer_evidence_only": 2,
        "preserved_unbound": 10,
        "superseded_by_unified_ar": 9,
    }
    assert summary["file_status_counts"] == {
        "adapted_bound": 3,
        "adapted_partial": 93,
        "installer_evidence_only": 9,
        "preserved_unbound": 69,
        "superseded_by_unified_ar": 11,
    }
    assert summary["unresolved_file_count"] == 171
    assert summary["production_import_enabled"] is False
    assert summary["donor_execution_enabled"] is False
    assert summary["skill_import_enabled"] is False
    assert summary["prompt_activation_enabled"] is False
    assert summary["production_routing_enabled"] is False


def test_creative_behavior_assets_have_explicit_inert_dispositions() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    expected = {
        "tts-donor-skill-package": ("tts-skills", 6),
        "omni-audio-api-skill-package": ("omni-skills", 4),
        "omni-capability-audit-skill-package": ("omni-skills", 3),
        "omni-comfy-api-skill-package": ("omni-skills", 6),
        "omni-comfy-testing-skill-package": ("omni-skills", 4),
        "omni-gpu-orchestration-skill-package": ("omni-skills", 3),
        "omni-model-api-skill-package": ("omni-skills", 2),
        "vme-linux-ai-role-prompts": ("vme-ai-prompts", 9),
    }
    for group_id, (payload_id, source_file_count) in expected.items():
        group = ledger.group_map[group_id]
        assert group.payload_id == payload_id
        assert group.status == "preserved_unbound"
        assert group.production_enabled is False
        assert group.ar_paths == ()
        assert len(group.source_paths) == source_file_count


def test_omni_gateway_families_have_explicit_truthful_dispositions() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    expected = {
        "omni-gateway-plumbing": (
            "superseded_by_unified_ar",
            {"helpers.py", "routers/__init__.py", "tools_compat.py"},
        ),
        "omni-ace-step-routes": ("adapted_partial", {"routers/ace_step.py"}),
        "omni-audio-routes": (
            "superseded_by_unified_ar",
            {"routers/audio.py"},
        ),
        "omni-chat-session-routes": (
            "adapted_partial",
            {"routers/chat_sessions_routes.py"},
        ),
        "omni-device-routes": (
            "superseded_by_unified_ar",
            {"routers/devices.py"},
        ),
        "omni-job-routes": (
            "superseded_by_unified_ar",
            {"routers/jobs_routes.py"},
        ),
        "omni-key-routes": (
            "superseded_by_unified_ar",
            {"routers/keys.py"},
        ),
        "omni-log-routes": ("adapted_partial", {"routers/logs.py"}),
        "omni-maintenance-routes": (
            "adapted_partial",
            {"routers/maintenance_routes.py"},
        ),
        "omni-minimax-music3-routes": (
            "adapted_partial",
            {"routers/minimax_music3.py"},
        ),
        "omni-moss-sfx-routes": ("adapted_partial", {"routers/moss.py"}),
        "omni-comfy-preview-routes": (
            "preserved_unbound",
            {"routers/previews.py"},
        ),
        "omni-session-routes": (
            "superseded_by_unified_ar",
            {"routers/sessions.py"},
        ),
        "omni-worker-routes": ("adapted_partial", {"routers/workers.py"}),
    }
    seen: set[str] = set()
    for group_id, (status, source_paths) in expected.items():
        group = ledger.group_map[group_id]
        assert group.status == status
        assert set(group.source_paths) == source_paths
        assert not (seen & source_paths)
        seen.update(source_paths)
        if status == "preserved_unbound":
            assert group.ar_paths == ()
            assert group.production_enabled is False
        else:
            assert group.ar_paths
            assert group.production_enabled is (
                status == "superseded_by_unified_ar"
            )

    assert seen == {
        "helpers.py",
        "routers/__init__.py",
        "routers/ace_step.py",
        "routers/audio.py",
        "routers/chat_sessions_routes.py",
        "routers/devices.py",
        "routers/jobs_routes.py",
        "routers/keys.py",
        "routers/logs.py",
        "routers/maintenance_routes.py",
        "routers/minimax_music3.py",
        "routers/moss.py",
        "routers/previews.py",
        "routers/sessions.py",
        "routers/workers.py",
        "tools_compat.py",
    }


@pytest.mark.parametrize(
    "unsafe_key",
    (
        "skill_import_enabled",
        "prompt_activation_enabled",
        "production_routing_enabled",
    ),
)
def test_disposition_ledger_rejects_behavior_activation_policy(
    tmp_path: Path,
    unsafe_key: str,
) -> None:
    archive, disposition_path = _fixture(tmp_path, paths=["one.py"])
    manifest = json.loads(disposition_path.read_text(encoding="utf-8"))
    manifest["policy"][unsafe_key] = True
    disposition_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DonorFeatureDispositionError, match="policy is unsafe"):
        DonorFeatureDispositionLedger(archive, disposition_path)


def test_omni_output_curation_subset_has_one_exact_partial_disposition() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    curation = ledger.group_map["omni-output-curation-subset"]
    assert curation.status == "adapted_partial"
    assert curation.source_paths == ("output_meta.py", "routers/outputs.py")
    assert curation.production_enabled is False
    assert "principal-derived" in curation.reason
    assert "port 10190" in curation.reason
    assert "product-state projections remain untouched" in curation.reason
    assert "parsed in memory with the standard library" in curation.reason
    assert "finite duration, channel count, sample rate, and sample width" in (
        curation.reason
    )
    assert set(curation.ar_paths) >= {
        "src/agent_rocko/comfy_workflow_runtime.py",
        "src/agent_rocko/omni_generic_generation.py",
        "tests/foundation/test_comfy_workflow_runtime.py",
        "tests/foundation/test_omni_application_services.py",
    }
    assert "fixed 33-byte header and 12-byte tail reads" in curation.reason
    assert "at-most-256 output batch" in curation.reason
    assert "expected size and SHA-256" in curation.reason
    assert "does not decode IDAT" in curation.reason
    assert "broader output-router behavior remain unresolved" in curation.reason
    assert (
        "output_meta.py"
        not in ledger.group_map["omni-control-authorities"].source_paths
    )
    assert (
        "routers/outputs.py"
        not in ledger.group_map["omni-comfy-preview-routes"].source_paths
    )


def test_disposition_page_is_bounded_and_filterable() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    page = ledger.page(payload_id="vme-backend", status="preserved_unbound", limit=1)

    assert page["total"] == 1
    assert page["has_more"] is False
    assert page["groups"][0]["source_file_count"] == 31
    with pytest.raises(ValueError, match="limit"):
        ledger.page(limit=257)
    with pytest.raises(KeyError):
        ledger.page(payload_id="unknown")


def test_qualified_beat_subsets_have_one_truthful_partial_bridge_disposition() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    beats = ledger.group_map["vme-manual-bpm-beat-reactor-subset"]
    assert beats.status == "adapted_partial"
    assert beats.source_paths == ("bridge_beats.py",)
    assert beats.production_enabled is False
    assert set(beats.ar_paths) == {
        "contracts/product/vme-beat-analysis-receipt.schema.json",
        "contracts/product/vme-beat-map.schema.json",
        "src/agent_rocko/creative_resource_leases.py",
        "src/agent_rocko/vme_application_services.py",
        "src/agent_rocko/vme_beat_analysis.py",
        "src/agent_rocko/vme_beat_artifacts.py",
        "src/agent_rocko/vme_ffmpeg_compiler.py",
        "src/agent_rocko/vme_project_store.py",
        "src/agent_rocko/vme_render_runtime.py",
        "src/vme_core/audio_beat_analysis.py",
        "src/vme_core/audio_beat_attachments.py",
        "src/vme_core/manual_beat_reactors.py",
    }
    assert "production-bound" in beats.reason
    assert "eight expression-safe effect targets" in beats.reason
    assert "canonical base 0, amount 1, bounds 0..2" in beats.reason
    assert "generalized vignette.radius controls" in beats.reason
    assert "strobe.strength" in beats.reason
    assert "min(0.95,0.65*value)" in beats.reason
    assert "club_flash" in beats.reason
    assert "vignette.strength" in beats.reason
    assert "max(0.35,1.05-value*0.250)" in beats.reason
    assert "enabled above 0.025" in beats.reason
    assert "vignette.radius" in beats.reason
    assert "Canonical light_flash.strength" in beats.reason
    assert "base 0, amount 1, min 0, max 1.5" in beats.reason
    assert "at most one applicable binding per target clip" in beats.reason
    assert "brightness 0.450*value" in beats.reason
    assert "identical value/envelope exceeds 0.025" in beats.reason
    assert "color/black/invert/cyclic light-flash modes" in beats.reason
    assert "club_strobe" in beats.reason
    assert "remaining effect/background targets" in beats.reason
    assert "rolling_mapmul_rms_v1" in beats.reason
    assert "vme.beats" in beats.reason
    assert "exactly four fixed frequency profiles" in beats.reason
    assert "lowpass=f=220" in beats.reason
    assert "highpass=f=200,lowpass=f=2500" in beats.reason
    assert "source/map/receipt chain" in beats.reason
    assert "no zero/BPM fallback" in beats.reason
    assert "without becoming FFmpeg positional inputs" in beats.reason
    assert "zero- or multi-clip audio_track" in beats.reason
    assert "Low/mid/high focus" not in beats.reason
    assert "full-file parity" in beats.reason
    render_runtime = ledger.group_map[
        "vme-project-render-runtime-and-contract-evidence"
    ]
    assert "bridge_tools.py" in render_runtime.source_paths
    assert "beat_flash emission" in render_runtime.reason
    assert "fixed capped brightness expression" in render_runtime.reason
    assert "dynamic dark/forward centered vignette" in render_runtime.reason
    assert "canonical white light_flash emission" in render_runtime.reason
    assert "fixed compiler-owned white light-flash expression" in render_runtime.reason
    assert "bridge_project.py static pixelate bounds" in render_runtime.reason
    assert "bridge_tools.py pixelize emission" in render_runtime.reason
    assert "1 + round((pixel_size - 1) * strength * mix)" in render_runtime.reason
    assert "caller expressions out of filter grammar" in render_runtime.reason
    assert "static posterize bounds and elbg emission" in render_runtime.reason
    assert "ordered clip/track effects" in render_runtime.reason
    assert (
        "max(2, min(256, round(256 - (256 - requested) * strength * mix)))"
        in render_runtime.reason
    )
    assert "color fallback" in render_runtime.reason
    assert "luma's fixed hue=s=0 prefix" in render_runtime.reason
    assert "excluding caller expressions and all beat/keyframe behavior" in (
        render_runtime.reason
    )
    assert "static edge_detect bounds and edgedetect emission" in render_runtime.reason
    assert "strength at or below 0.01 is inert" in render_runtime.reason
    assert "strength-derived runtime defaults" in render_runtime.reason
    assert "high raised to low" in render_runtime.reason
    assert "wires/color/canny with wires fallback" in render_runtime.reason
    assert "fixed colormix mapping" in render_runtime.reason
    assert "mix below 0.999" in render_runtime.reason
    assert "without accepting caller grammar" in render_runtime.reason
    assert "static emboss bounds and edge-plus-contrast emission" in (
        render_runtime.reason
    )
    assert "strength at or below 0.01 is inert and otherwise only gates" in (
        render_runtime.reason
    )
    assert "low/high default to 0.08/0.36" in render_runtime.reason
    assert "color fallback and fixed colormix mapping" in render_runtime.reason
    assert "contrast defaults to 1.12 and clamps to 0.1..3.0" in (
        render_runtime.reason
    )
    assert "fixed post-edge contrast is contrast * max(0.1, mix)" in (
        render_runtime.reason
    )
    assert "directional convolution, beat, keyframes, and dynamics" in (
        render_runtime.reason
    )
    assert "static lens_distortion bounds and lenscorrection emission" in (
        render_runtime.reason
    )
    assert "strength at or below 0.001 is inert" in render_runtime.reason
    assert "distortion and edge stretch retain their defaults, bounds" in (
        render_runtime.reason
    )
    assert "barrel/pincushion alone select fixed -1/+1 signs" in (
        render_runtime.reason
    )
    assert "centers clamp to 0..1" in render_runtime.reason
    assert "0.65/0.35 factors and -1..1 clamps" in render_runtime.reason
    assert "fixed bilinear/black@0 emission" in render_runtime.reason
    assert "excludes caller interpolation, custom fill, presets" in (
        render_runtime.reason
    )
    assert "static mirror bounds and fixed RGBA GEQ emission" in (
        render_runtime.reason
    )
    assert "otherwise only gates emission" in render_runtime.reason
    assert "split center defaults to 0.5 and clamps to 0..1" in (
        render_runtime.reason
    )
    assert "horizontal/vertical/quadrant modes alone" in render_runtime.reason
    assert "alpha follows the same sampled coordinates" in render_runtime.reason
    assert "caller coordinate/channel expressions, presets, beat" in (
        render_runtime.reason
    )
    assert "static glow bounds and gblur/eq/colorize emission" in (
        render_runtime.reason
    )
    assert "radius defaults to 10, clamps to 0..32" in render_runtime.reason
    assert "fixed sigma radius * 0.45 and two steps" in render_runtime.reason
    assert "intensity defaults to 0.65, clamps to 0..2" in render_runtime.reason
    assert "fixed bounded brightness/contrast/saturation" in render_runtime.reason
    assert "color mix defaults to 0, clamps to 0..1" in render_runtime.reason
    assert "accepting exact #RRGGBB only, falling back to white" in (
        render_runtime.reason
    )
    assert "donor-exact HSL colorize grammar" in render_runtime.reason
    assert "all inactive gates emit nothing" in render_runtime.reason
    assert "caller enable, expressions, keyframes, beats, and presets" in (
        render_runtime.reason
    )
    assert "static grain fine controls preserve the existing branch" in (
        render_runtime.reason
    )
    assert "only supplies missing-noise default strength*10" in (
        render_runtime.reason
    )
    assert "explicit noise may emit at strength 0" in render_runtime.reason
    assert "blend_opacity clamp and second rounding" in render_runtime.reason
    assert "temporal/uniform use >=0.5 in fixed t then u order" in (
        render_runtime.reason
    )
    assert "both false fallback u" in render_runtime.reason
    assert "positive clamp/rounded seed alone appends all_seed" in (
        render_runtime.reason
    )
    assert "noise=alls={amount}:allf={flags}{seed_part}" in render_runtime.reason
    assert "excludes direct flags, caller enable expressions, beat" in (
        render_runtime.reason
    )
    assert "static sharpen fine controls preserve the existing branch" in (
        render_runtime.reason
    )
    assert "omitted sharpness uses bounded strength" in render_runtime.reason
    assert "present invalid/nonfinite sharpness defaults 1.0" in (
        render_runtime.reason
    )
    assert "kernel default 5 clamps/rounds to odd 3..11" in render_runtime.reason
    assert "threshold above 0.001 attenuates sharpness by 1-0.45*threshold" in (
        render_runtime.reason
    )
    assert "chroma by 1-0.70*threshold" in render_runtime.reason
    assert "strength 0 remains active" in render_runtime.reason
    assert "unsharp=7:7:1.085:7:7:0.390" in render_runtime.reason
    assert "dynamic/keyframe/beat/caller grammar stays excluded" in (
        render_runtime.reason
    )
    assert "static cinematic parity" in render_runtime.reason
    assert "cinematic omitted=1+.16s/1-.14s/-.025s" in render_runtime.reason
    assert "cinematic invalid=1.16/.86/-.025" in render_runtime.reason
    assert "valid overrides stay unscaled" in render_runtime.reason
    assert "strength 0 emits neutral" in render_runtime.reason
    assert "eq=contrast=1.400:saturation=0.750:brightness=-0.080" in (
        render_runtime.reason
    )
    assert "film looks fixed; dynamic excluded" in render_runtime.reason
    assert "static scanlines parity" in render_runtime.reason
    assert "omitted/invalid opacity defaults to clamp(strength*.16,0,.35)" in (
        render_runtime.reason
    )
    assert "explicit opacity may emit at strength 0" in render_runtime.reason
    assert "spacing/thickness clamp/round 2..24/1..6" in render_runtime.reason
    assert "opacity <=0 is inert" in render_runtime.reason
    assert "fixed scroll/flicker grammar" in render_runtime.reason
    assert "positive rounded rgb_split: fixed RGBA rgbashift with the same enable" in (
        render_runtime.reason
    )
    assert "caller/beat/keyframe/preset/enable grammar excluded" in (
        render_runtime.reason
    )
    assert "static blur parity" in render_runtime.reason
    assert "radius/default5*strength round/clamp0..32" in render_runtime.reason
    assert "R0 inert" in render_runtime.reason
    assert "P1..3" in render_runtime.reason
    assert "box fallback" in render_runtime.reason
    assert "boxblur/gblur/dblur" in render_runtime.reason
    assert "zoom/radial=dblur" in render_runtime.reason
    assert "caller grammar excluded" in render_runtime.reason
    assert "static vignette parity" in render_runtime.reason
    assert "angle/mode/center/color mix" in render_runtime.reason
    assert "black HSL" in render_runtime.reason
    assert "strength0 color-only" in render_runtime.reason
    assert "static saturate parity" in render_runtime.reason
    assert "temperature 3dp" in render_runtime.reason
    assert "brightness_contrast" in render_runtime.reason
    assert "chromatic_aberration" in render_runtime.reason
    assert "static matte parity" in render_runtime.reason
    assert "omitted=1-.10s/1-.08s/.04s" in render_runtime.reason
    assert "invalid=.9/.92/.04" in render_runtime.reason
    assert "valid unscaled" in render_runtime.reason
    assert "strength0 neutral" in render_runtime.reason
    assert "3dp eq" in render_runtime.reason
    assert "transparent key_color emission" in render_runtime.reason
    assert "fixed format=rgba,colorkey grammar" in render_runtime.reason
    assert "normal/cut, transition-free composition" in render_runtime.reason
    assert "strength is canonical 1 because the donor ignores it" in (
        render_runtime.reason
    )
    assert "matte/inverse/invert modes" in render_runtime.reason
    assert "bounded two-layer CPU render" in render_runtime.reason
    broad = ledger.group_map["vme-ai-beats-models-providers-and-orchestration"]
    assert "bridge_beats.py" not in broad.source_paths


def test_subtitle_subset_has_one_truthful_partial_bridge_disposition() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    subtitles = ledger.group_map["vme-bridge-subtitle-import-subset"]
    assert subtitles.status == "adapted_partial"
    assert subtitles.source_paths == ("bridge.py",)
    assert subtitles.production_enabled is False
    assert set(subtitles.ar_paths) == {
        "src/agent_rocko/vme_application_services.py",
        "src/agent_rocko/vme_ffmpeg_compiler.py",
        "src/agent_rocko/vme_subtitles.py",
    }
    assert "production-bound" in subtitles.reason
    assert "whole-file disposition" in subtitles.reason
    broad = ledger.group_map["vme-ai-beats-models-providers-and-orchestration"]
    assert "bridge.py" not in broad.source_paths


def test_tts_runtime_disposition_names_exact_job_h2_without_full_parity() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    runtime = ledger.group_map["tts-backend-runtime"]
    assert runtime.status == "adapted_partial"
    assert runtime.production_enabled is False
    assert {
        "src/agent_rocko/creative_resource_leases.py",
        "src/agent_rocko/creative_resource_monitor.py",
        "src/agent_rocko/tts_static_planning.py",
    } <= set(runtime.ar_paths)
    assert "fenced H2 ownership" in runtime.reason
    assert "false process ownership" in runtime.reason
    assert "side-effect-free dry runs" in runtime.reason
    assert "46 safe public fields" in runtime.reason
    assert "Catalog version 1.5.1" in runtime.reason
    assert "Path-free project_name plus optional output_stem" in runtime.reason
    assert "AR operation/CAS ownership is unchanged" in runtime.reason
    assert "existing JOBS_DIR staging/recovery seam" in runtime.reason
    assert "audio_profiles module is a compatibility export" in runtime.reason
    assert "nine editable audio-profile defaults" in runtime.reason
    assert "read-only sample_rate" in runtime.reason
    assert "Bark-private history_reset_every" in runtime.reason
    assert "ten safe donor text examples" in runtime.reason
    assert "five validated default voice identifiers" in runtime.reason
    assert "donor free-form notes" in runtime.reason
    assert "ordered one-to-four speaker references" in runtime.reason
    assert "fail-closed lost-202 handling" in runtime.reason
    assert "Saved-voice transcription is also bound through tts.manage" in runtime.reason
    assert "exact-replay fenced" in runtime.reason
    assert "optional Whisper qualification remains the execution gate" in runtime.reason


def test_comfy_workflow_library_subset_is_bound_without_router_or_install_claims() -> (
    None
):
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    workflows = ledger.group_map["omni-comfy-workflow-library-and-static-assets"]
    assert workflows.status == "adapted_partial"
    assert workflows.production_enabled is False
    assert workflows.source_paths == ("routers/assets.py", "routers/workflows.py")
    assert {
        "contracts/product/comfy-workflow-materialization.schema.json",
        "config/product/api-examples-v1.json",
        "contracts/product/agent-rocko-openapi-v1.json",
        "src/agent_rocko/comfy_workflow_catalog.py",
        "src/agent_rocko/comfy_workflow_parameters.py",
        "src/agent_rocko/comfy_workflow_runtime.py",
        "tests/foundation/test_comfy_api.py",
        "tests/foundation/test_comfy_workflow_catalog.py",
        "tests/foundation/test_comfy_workflow_parameters.py",
        "tests/foundation/test_comfy_workflow_runtime.py",
    } <= set(workflows.ar_paths)
    assert "singular product CAS" in workflows.reason
    assert "strict no-effect materializer" in workflows.reason
    assert "read-only catalog_search" in workflows.reason
    assert "saved AR API-format CAS graphs" in workflows.reason
    assert "Case-insensitive query plus all-of tags" in workflows.reason
    assert "100 rows" in workflows.reason
    assert "16 MiB graph bytes" in workflows.reason
    assert "2 MiB searchable text" in workflows.reason
    assert "64 KiB per entry" in workflows.reason
    assert "4 KiB per value" in workflows.reason
    assert "depth 24" in workflows.reason
    assert "10,000 visited items" in workflows.reason
    assert "never raw graphs, snippets, paths, Note text, or secrets" in workflows.reason
    assert "corrupt CAS fails closed" in workflows.reason
    assert "nested traversal stops immediately" in workflows.reason
    assert "cooperatively checks cancellation and deadlines" in workflows.reason
    assert "index daemon" in workflows.reason
    assert "24 focused tests plus Ruff" in workflows.reason
    assert "comfy-workflow-catalog-search" in workflows.reason
    assert "50 capabilities across 51 paths" in workflows.reason
    assert "68 examples" in workflows.reason
    assert "19 fixed field mappings" in workflows.reason
    assert "never its recursive walker" in workflows.reason
    assert "Unknown weight-looking fields remain explicitly unclassified" in (
        workflows.reason
    )
    assert "one bounded models(category) read per distinct recognized category" in (
        workflows.reason
    )
    assert "exact display names remain visible" in workflows.reason
    assert "blocks execution_ready" in workflows.reason
    assert "No host path, URL, install action, hash, loadability claim" in (
        workflows.reason
    )
    assert "83 API/runtime tests plus targeted Ruff" in workflows.reason
    assert "parameterized runs" not in workflows.reason
    assert "download/install/delete operations" in workflows.reason
    remaining_routes = ledger.group_map["omni-comfy-preview-routes"]
    assert "routers/previews.py" in remaining_routes.source_paths
    assert "routers/assets.py" not in remaining_routes.source_paths
    assert "routers/workflows.py" not in remaining_routes.source_paths


def test_audio_lab_ranked_has_one_truthful_partial_router_disposition() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    ranked = ledger.group_map["omni-audio-lab-ranked-subset"]
    assert ranked.status == "adapted_partial"
    assert ranked.production_enabled is False
    assert ranked.source_paths == ("routers/audio_lab.py",)
    assert {
        "src/agent_rocko/omni_application_services.py",
        "src/agent_rocko/omni_generic_generation.py",
        "src/agent_rocko/omni_private_worker.py",
    } <= set(ranked.ar_paths)
    assert "private worker still refuses direct generate_ranked" in ranked.reason
    assert "bounded exclusive per-worker session" in ranked.reason
    assert "one to sixteen existing generate calls" in ranked.reason
    assert "immediate product-CAS import" in ranked.reason
    assert "abort and process stop do not wait for that session" in ranked.reason
    assert "exact replay fencing" in ranked.reason
    assert "fixed-reference recovery" in ranked.reason
    assert "never prompts" in ranked.reason
    assert "adapted_partial" in ranked.reason
    remaining_routes = ledger.group_map["omni-comfy-preview-routes"]
    assert "routers/audio_lab.py" not in remaining_routes.source_paths
    assert "routers/previews.py" in remaining_routes.source_paths


def test_live_comfy_node_search_has_one_truthful_partial_router_disposition() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    search = ledger.group_map["omni-live-comfy-node-search-subset"]
    assert search.status == "adapted_partial"
    assert search.production_enabled is False
    assert search.source_paths == ("routers/comfy.py",)
    assert {
        "src/agent_rocko/comfy_api.py",
        "src/agent_rocko/comfy_application_services.py",
        "src/agent_rocko/comfy_private_supervisor.py",
        "src/agent_rocko/comfy_workflow_runtime.py",
        "src/agent_rocko/product_artifacts.py",
    } <= set(search.ar_paths)
    assert "exactly one bounded object_info read" in search.reason
    assert "sorted before" in search.reason
    assert "private absolute paths" in search.reason
    assert "does not start Comfy" in search.reason
    assert "path-free immutable product-CAS PNG bindings" in search.reason
    assert "LoadImage.image targets only" in search.reason
    assert "pins before atomic digest-named per-operation staging" in search.reason
    assert "ambiguous submission retains them" in search.reason
    assert "durable terminal/restart reconciliation owns cleanup" in search.reason
    assert "without returning private paths" in search.reason
    assert "adapted_partial" in search.reason
    remaining_routes = ledger.group_map["omni-comfy-preview-routes"]
    assert "routers/comfy.py" not in remaining_routes.source_paths
    assert "routers/previews.py" in remaining_routes.source_paths


def test_live_comfy_model_search_has_one_truthful_partial_router_disposition() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    search = ledger.group_map["omni-live-comfy-model-search-subset"]
    assert search.status == "adapted_partial"
    assert search.production_enabled is False
    assert search.source_paths == ("routers/registry.py",)
    assert {
        "src/agent_rocko/comfy_api.py",
        "src/agent_rocko/comfy_application_services.py",
        "src/agent_rocko/comfy_workflow_runtime.py",
    } <= set(search.ar_paths)
    assert "exactly one bounded models request" in search.reason
    assert "sorted before" in search.reason
    assert "No host filesystem path" in search.reason
    assert "does not start Comfy" in search.reason
    assert "adapted_partial" in search.reason
    remaining_routes = ledger.group_map["omni-comfy-preview-routes"]
    assert "routers/registry.py" not in remaining_routes.source_paths
    assert "routers/previews.py" in remaining_routes.source_paths
    controls = ledger.group_map["omni-control-authorities"]
    assert {"comfy_manager.py", "proxy.py"} <= set(controls.source_paths)
    assert "existing private /models/<folder> client" in controls.reason
    assert {
        "src/agent_rocko/comfy_api.py",
        "src/agent_rocko/comfy_private_supervisor.py",
        "src/agent_rocko/comfy_workflow_runtime.py",
        "src/agent_rocko/product_artifacts.py",
    } <= set(controls.ar_paths)
    assert "path-free product-CAS PNG bindings" in controls.reason
    assert "pins before atomic streaming" in controls.reason
    assert "Exact replay does not stage twice" in controls.reason
    assert "ambiguous submission retains them" in controls.reason
    assert "durable terminal/restart reconciliation" in controls.reason


def test_tts_donor_regressions_are_narrowly_superseded_by_unified_ar() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )
    ledger = DonorFeatureDispositionLedger(archive)

    expected = {
        "tts-backend-shutdown-regression": "test_bridge_shutdown.py",
        "tts-backend-sidecar-path-regressions": "test_sidecar_paths.py",
        "tts-backend-text-chunking-regressions": "test_text_utils.py",
    }
    for group_id, source_path in expected.items():
        group = ledger.group_map[group_id]
        assert group.status == "superseded_by_unified_ar"
        assert group.production_enabled is True
        assert group.source_paths == (source_path,)
        assert "tests/foundation/test_tts_donor_regression_parity.py" in group.ar_paths
    assert (
        "broad TTS runtime parity"
        in ledger.group_map["tts-backend-shutdown-regression"].reason
    )


def test_ledger_rejects_missing_source_disposition(tmp_path: Path) -> None:
    archive, manifest = _fixture(tmp_path, paths=["unknown.py"])

    with pytest.raises(DonorFeatureDispositionError, match="unknown source"):
        DonorFeatureDispositionLedger(archive, manifest)


def test_ledger_rejects_duplicate_source_disposition(tmp_path: Path) -> None:
    archive, manifest = _fixture(tmp_path, paths=["one.py"])
    value = json.loads(manifest.read_text(encoding="utf-8"))
    duplicate = dict(value["groups"][0])
    duplicate["group_id"] = "duplicate-group"
    value["groups"].append(duplicate)
    manifest.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(DonorFeatureDispositionError, match="multiple dispositions"):
        DonorFeatureDispositionLedger(archive, manifest)


def test_ledger_rejects_missing_exact_coverage(tmp_path: Path) -> None:
    archive, manifest = _fixture(tmp_path, paths=["one.py"])
    value = json.loads(manifest.read_text(encoding="utf-8"))
    value["groups"] = [
        {
            **value["groups"][0],
            "source_paths": ["one.py"],
        }
    ]
    # Add a second archived file and update the exact archive manifest so the
    # disposition failure is coverage, not archive integrity.
    source = b"def second():\n    return False\n"
    (archive.archive_root / "sample" / "two.py").write_bytes(source)
    archive_value = json.loads(
        (archive.archive_root / "source-manifests.json").read_text(encoding="utf-8")
    )
    hashes = {
        "one.py": hashlib.sha256(
            (archive.archive_root / "sample" / "one.py").read_bytes()
        ).hexdigest(),
        "two.py": hashlib.sha256(source).hexdigest(),
    }
    digest = hashlib.sha256()
    for name in sorted(hashes):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashes[name].encode("ascii"))
        digest.update(b"\n")
    row = archive_value["payloads"][0]
    row["file_count"] = 2
    row["total_bytes"] += len(source)
    row["aggregate_sha256"] = digest.hexdigest()
    row["extensions"] = {".py": 2}
    (archive.archive_root / "source-manifests.json").write_text(
        json.dumps(archive_value), encoding="utf-8"
    )
    manifest.write_text(json.dumps(value), encoding="utf-8")

    refreshed = DonorSourceArchive(archive.archive_root)
    with pytest.raises(DonorFeatureDispositionError, match="no disposition"):
        DonorFeatureDispositionLedger(refreshed, manifest)
