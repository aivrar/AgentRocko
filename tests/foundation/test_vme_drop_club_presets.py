"""Whole donor presets retain independent beat gating and bounded native filters."""
import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_rocko.vme_ffmpeg_compiler import (
    VmeFfmpegCompileError, _manual_beat_effect_filter, _manual_beat_effect_filters,
    compile_vme_ffmpeg_plan, vme_ffmpeg_compiler_capabilities,
)
from vme_core.manual_beat_reactors import MANUAL_BEAT_PRESETS, compile_manual_beat_reactor_plan
from .test_vme_ffmpeg_compiler import _manual_project, _manual_source, _manual_reactor
from .test_vme_analyzed_beat_ffmpeg_compiler import _project, _attachment, _compiler_inputs


def _manual(tmp_path, preset, transition="cut"):
    project, paths, probes = _manual_project(tmp_path, transition=transition)
    visual = next(clip for clip in project["timeline"]["clips"] if clip["type"] in {"image", "video"})
    reactor = _manual_reactor("preset-reactor", "grid", {}, target_clip_id=visual["id"])
    reactor.update(preset=preset, targets=[])
    project["timeline"].update(beat_sources=[_manual_source("grid")], beat_reactors=[reactor])
    return project, paths, probes


def _compile(tmp_path, project, paths, probes, **kwargs):
    return compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                   output_path=tmp_path / "preset.mp4", **kwargs)


@pytest.mark.parametrize("preset", ["club_strobe", "drop_flash"])
@pytest.mark.parametrize("analyzed", [False, True])
def test_whole_donor_presets_compile_for_both_qualified_sources(tmp_path, preset, analyzed):
    if analyzed:
        project = _project()
        paths, probes = _compiler_inputs(tmp_path)
        project["timeline"]["beat_reactors"][0].update(preset=preset, targets=[])
        plan = _compile(tmp_path, project, paths, probes, audio_beat_attachments=(_attachment(),))
        assert plan.analyzed_beat_target_binding_count == 3
        assert "if(lt((t-0.5)\\,0)" in plan.filter_complex
    else:
        project, paths, probes = _manual(tmp_path, preset)
        plan = _compile(tmp_path, project, paths, probes)
        assert plan.manual_beat_target_binding_count == 3
    if preset == "club_strobe":
        assert "eq=saturation='1+" in plan.filter_complex
        assert "0.65*(" in plan.filter_complex
        assert "rgbashift=rh=20:rv=6:bh=-20:bv=-6:edge=smear:" in plan.filter_complex
        assert "enable='(lt(mod(t*12.000\\,1)\\,0.350))*(gt(" in plan.filter_complex
    else:
        assert "(1.25)*(" in plan.filter_complex
        assert "(1.05)*(" in plan.filter_complex
        assert "(-0.18)*(" in plan.filter_complex
        assert "eq=brightness='if(gt(" in plan.filter_complex
        assert "vignette=angle=" in plan.filter_complex
    capabilities = vme_ffmpeg_compiler_capabilities()["manual_beat_reactors"]
    assert preset in capabilities["presets"]
    expected_intensity = 1.0 if preset == "club_strobe" else [0.0, 2.0]
    assert capabilities["preset_fixed_controls"][preset]["response_intensity"] == expected_intensity


@pytest.mark.parametrize("preset", ["club_strobe", "drop_flash", "focus_blur", "grain_kick"])
def test_presets_match_the_preserved_donor_contract(preset):
    root = Path(__file__).resolve().parents[2]
    donor = json.loads((root / "config/product/donor-source/vme-backend/contracts/generated/editor_catalog.v1.json").read_text(encoding="utf-8"))
    assert list(MANUAL_BEAT_PRESETS[preset]) == donor["beat"]["presets"][preset]


@pytest.mark.parametrize("preset,filter_name", [("focus_blur", "boxblur="), ("grain_kick", "noise=")])
@pytest.mark.parametrize("analyzed", [False, True])
def test_gated_presets_compile_complete_targets_for_both_sources(tmp_path, preset, filter_name, analyzed):
    if analyzed:
        project = _project()
        paths, probes = _compiler_inputs(tmp_path)
        project["timeline"]["beat_reactors"][0].update(preset=preset, targets=[])
        plan = _compile(tmp_path, project, paths, probes, audio_beat_attachments=(_attachment(),))
        assert plan.analyzed_beat_target_binding_count == 2
    else:
        project, paths, probes = _manual(tmp_path, preset)
        plan = _compile(tmp_path, project, paths, probes)
        assert plan.manual_beat_target_binding_count == 2
    assert filter_name in plan.filter_complex
    assert ("hue=h=" if preset == "focus_blur" else "(-0.18)*(") in plan.filter_complex
    assert preset in vme_ffmpeg_compiler_capabilities()["manual_beat_reactors"]["presets"]


@pytest.mark.parametrize("preset", ["club_strobe", "drop_flash"])
@pytest.mark.parametrize("mutation", ["intensity", "repeat", "expressions"])
def test_preset_controls_enforce_remaining_rgb_and_expression_limits(tmp_path, preset, mutation):
    project, paths, probes = _manual(tmp_path, preset)
    reactor = project["timeline"]["beat_reactors"][0]
    if mutation == "intensity":
        reactor["response"]["intensity"] = 0.5
        expected = "intensity must be 1"
    elif mutation == "repeat":
        project["timeline"]["beat_reactors"].append({**copy.deepcopy(reactor), "id": "second"})
        expected = "one-binding bound"
    else:
        reactor["expression"] = "arbitrary(t)"
        expected = "unsupported fields"
    if preset == "drop_flash" and mutation != "expressions":
        plan = _compile(tmp_path, project, paths, probes)
        assert plan.manual_beat_target_binding_count == (6 if mutation == "repeat" else 3)
        return
    with pytest.raises(VmeFfmpegCompileError, match=expected):
        _compile(tmp_path, project, paths, probes)


def test_drop_flash_uses_unscaled_enable_envelope_for_both_effects(tmp_path):
    project, _paths, _probes = _manual(tmp_path, "drop_flash")
    clip = next(clip for clip in project["timeline"]["clips"] if clip["type"] == "image")
    plan = compile_manual_beat_reactor_plan(project["timeline"], [clip], [0.0], [4.0])
    projection = plan.projections[0]
    light, vignette = projection.expressions[:2]
    assert light.local_enable_expression == vignette.local_enable_expression
    assert light.local_enable_expression != light.local_value_expression
    assert "(1.25)*(" not in light.local_enable_expression
    filters = _manual_beat_effect_filters(projection)
    assert f"if(gt({light.local_enable_expression}\\,0.025)" in filters[0]
    assert f"enable='gt({vignette.local_enable_expression}\\,0.025)'" in filters[1]


def _pixels(filters):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    result = subprocess.run([
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
        "-filter_threads", "1", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=60:d=0.25",
        "-vf", filters, "-frames:v", "12", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ], capture_output=True, timeout=15, check=False)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert len(result.stdout) == 12 * 64 * 64 * 3
    return result.stdout


def test_ffmpeg_drop_flash_threshold_uses_envelope_before_scaled_value():
    baseline = _pixels("format=rgb24")
    for property_name, value in (("light_flash.strength", "0.030"), ("vignette.radius", "0.0252")):
        # At envelope0.024, both scaled values exceed0.025 but the donor gate is off.
        inactive = _manual_beat_effect_filter(property_name, value, enable_expression="0.024")
        assert _pixels(inactive) == baseline
        active = _manual_beat_effect_filter(property_name, value, enable_expression="0.026")
        assert _pixels(active) != baseline


def test_ffmpeg_club_strobe_rgb_burst_matches_fixed_donor_output():
    actual = _manual_beat_effect_filter("rgb_jitter.strength", "1.1", enable_expression="1")
    expected = "format=rgba,rgbashift=rh=20:rv=6:bh=-20:bv=-6:edge=smear:enable='lt(mod(t*12\\,1)\\,0.35)'"
    assert _pixels(actual) == _pixels(expected)
    off = _manual_beat_effect_filter("rgb_jitter.strength", "1.1", enable_expression="0")
    assert _pixels(off) == _pixels("format=rgba")
    assert _pixels(actual) != _pixels(off)


@pytest.mark.parametrize("preset", ["club_strobe", "drop_flash"])
def test_incoming_transition_cannot_silently_preroll_new_presets(tmp_path, preset):
    project, paths, probes = _manual(tmp_path, preset, transition="smoothleft")
    incoming = [clip for clip in project["timeline"]["clips"] if clip["type"] in {"image", "video"}][1]
    project["timeline"]["beat_reactors"][0]["target_clip_id"] = incoming["id"]
    with pytest.raises(VmeFfmpegCompileError, match="incoming beat-reactive state"):
        _compile(tmp_path, project, paths, probes)


def test_both_presets_complete_the_full_cpu_render_pipeline(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    source = tmp_path / "source.png"
    created = subprocess.run([
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi",
        "-i", "testsrc2=s=320x180:r=24", "-frames:v", "1", "-threads", "1", str(source),
    ], capture_output=True, timeout=15, check=False)
    assert created.returncode == 0, created.stderr.decode("utf-8", errors="replace")
    for preset in ("club_strobe", "drop_flash"):
        project = _project()
        project["media_bin"] = project["media_bin"][:1]
        project["timeline"]["clips"] = project["timeline"]["clips"][:1]
        project["timeline"]["beat_sources"] = [_manual_source("grid")]
        project["timeline"]["beat_reactors"][0].update(source_id="grid", preset=preset, targets=[])
        _paths, probes = _compiler_inputs(tmp_path)
        output = tmp_path / f"{preset}.mp4"
        plan = compile_vme_ffmpeg_plan(project, source_paths={"image-media": source}, probes={"image-media": probes["image-media"]},
                                      output_path=output, ffmpeg_executable=ffmpeg)
        assert plan.manual_beat_target_binding_count == 3
        rendered = subprocess.run(plan.materialize_arguments({}), capture_output=True, timeout=20, check=False)
        assert rendered.returncode == 0, rendered.stderr.decode("utf-8", errors="replace")[-3000:]
        assert output.stat().st_size > 0
