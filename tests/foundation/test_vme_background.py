"""Real frame checks for background patterns, motion, curves and composition."""

import copy
import shutil
import subprocess

import pytest

from agent_rocko.vme_background import BACKGROUND_PATTERNS, compile_background_source
from agent_rocko.vme_ffmpeg_compiler import compile_vme_ffmpeg_plan
from .test_vme_effect_keyframes import _fixture


def frames(background, *, duration=1, size=144):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is not installed")
    graph = compile_background_source(background, width=size, height=size, fps=10,
        duration=duration, beat_values={})
    result = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
        "-filter_complex_threads", "1", "-filter_complex", graph, "-map", "[basev0]",
        "-threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors="replace")[-2500:]
    frame_size = size * size * 3
    assert len(result.stdout) == round(duration * 10) * frame_size
    return [result.stdout[i:i + frame_size] for i in range(0, len(result.stdout), frame_size)]


@pytest.mark.parametrize("pattern", BACKGROUND_PATTERNS[1:])
def test_patterns_are_visible_stationary_without_motion_and_move_with_frame_time(pattern):
    settings = {"color": "#606060", "opacity": 1, "pattern": pattern, "pattern_opacity": 1}
    static = frames(settings)
    assert static[0] == static[-1]
    channels = static[0][::3]
    assert max(channels) - min(channels) >= 8
    moving = frames({**settings, "animation": "slow_drift", "speed": 1})
    assert moving[0] == static[0]
    assert sum(a != b for a, b in zip(moving[0], moving[-1])) > 100
    if pattern == "dots":
        # Dots are separated points, not the donor's blurred grid alias.
        def red(x, y):
            return static[0][(y * 144 + x) * 3]
        assert red(14, 14) > red(14, 7) + 20
    if pattern == "diagonal":
        assert static[0][(36 * 144 + 36) * 3] > static[0][(35 * 144 + 35) * 3] + 20


def test_opacity_curves_use_absolute_pattern_opacity_not_a_second_maximum_scale():
    settings = {"color": "#606060", "opacity": 1, "pattern": "grid", "pattern_opacity": 0.2}
    reference = frames({**settings, "pattern_opacity": 0.5})[0]
    output = frames({**settings, "keyframes": [
        {"property": "background.pattern_opacity", "points": [
            {"time": 0, "value": 0, "ease": "hold"}, {"time": .3, "value": .5}]},
        {"property": "background.opacity", "points": [
            {"time": 0, "value": 1, "ease": "hold"}, {"time": .6, "value": 0}]},
    ]})
    assert max(output[0]) - min(output[0]) <= 2
    assert output[4] == reference
    assert max(output[8]) <= 2
    # Each donor motion choice must affect frames; pulse needs frame evaluation.
    for animation in ("horizontal_scroll", "vertical_scroll", "pulse", "shimmer"):
        result = frames({**settings, "animation": animation, "speed": 1})
        assert result[2] != result[0], animation
    assert frames({**settings, "pattern": "none", "grain": .5})[0] != frames({**settings, "pattern": "none"})[0]


@pytest.mark.parametrize("patch", [
    {"color": "red;movie=secret"}, {"pattern": "grid,negate"}, {"animation": "unknown"},
    {"speed": float("nan")}, {"grain": True}, {"opacity": -1},
    {"keyframes": [{"property": "background.opacity", "points": [{"time": 0, "value": 2}]}]},
    {"keyframes": [{"property": "background.opacity", "points": [{"time": 0, "value": 1, "ease": {}}]}]},
    {"keyframes": [{"property": "background.opacity", "points": [{"time": 0, "value": 1}, {"time": .0001, "value": 0}]}]},
    {"keyframes": [{"property": "background.opacity", "points": [{"time": 2, "value": 1}]}]},
    {"keyframes": [{"property": "background.opacity", "points": [{"time": 0, "value": 1}]}] * 3},
])
def test_background_rejects_unsafe_or_ambiguous_controls_before_execution(patch):
    with pytest.raises(ValueError):
        compile_background_source(patch, width=64, height=64, fps=10, duration=1, beat_values={})


def test_background_compiles_through_normal_project_with_no_extra_inputs(tmp_path):
    _store, project, paths, probes = _fixture(tmp_path)
    project["timeline"]["background"].update(pattern="checker", animation="shimmer", grain=.1)
    project["timeline"]["background"]["keyframes"] = [
        {"property": "background.opacity", "points": [{"time": 0, "value": .5}, {"time": 1, "value": 1}]}]
    before = copy.deepcopy(project)
    plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes, output_path=tmp_path / "out.mp4")
    assert project == before
    assert plan.arguments.count("-i") == 1
    assert "[basev0]" in plan.filter_complex and "[abase]" in plan.filter_complex
    assert "geq=" in plan.filter_complex and "drawtext=" not in plan.filter_complex
