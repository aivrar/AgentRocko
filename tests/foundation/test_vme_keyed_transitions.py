"""Pixel regression: keyed paired transitions must preserve lower layers."""
import copy
import subprocess

import pytest

from agent_rocko.vme_ffmpeg_compiler import compile_vme_ffmpeg_plan
from .test_vme_key_color_modes import SIZE, _project, _pixel, _near, ffmpeg


@pytest.mark.parametrize("transition,blend,midpoint", [
    ("fade", "normal", (128, 0, 128)),
    ("fade", "screen", (128, 0, 255)),
    ("fadeblack", "normal", (0, 0, 128)),
    ("fadewhite", "normal", (128, 128, 255)),
])
def test_keyed_pair_keeps_alpha_color_and_blend_at_transition_midpoint(tmp_path, ffmpeg, transition, blend, midpoint):
    project, paths, probes = _project(tmp_path, {"type": "key_color"}, blend_mode=blend)
    project["output"]["fps"] = 8
    background, outgoing = project["timeline"]["clips"]
    background["duration"] = 4
    outgoing["duration"] = 2
    incoming = copy.deepcopy(outgoing)
    incoming.update(id="incoming", timeline_start=2, transform={"x": 0.9, "y": 0.5})
    project["timeline"]["clips"].append(incoming)
    project["timeline"]["transition_pairs"] = [{
        "from_clip_id": outgoing["id"], "to_clip_id": incoming["id"], "type": transition, "duration": 0.5,
    }]
    output = tmp_path / "transition.mp4"
    plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                  output_path=output, ffmpeg_executable=ffmpeg)
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(output),
                              "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors="replace")[-1000:]
    size = SIZE * SIZE * 3
    assert len(decoded.stdout) == 32 * size
    frames = [decoded.stdout[index * size:(index + 1) * size] for index in range(32)]
    for frame in frames:
        _near(_pixel(frame, 2, 2), (0, 0, 255), tolerance=12)
    _near(_pixel(frames[4], 16, 16), (255, 0, 255) if blend == "screen" else (255, 0, 0), tolerance=12)
    # The 0.5s pair occupies 1.5–2.0s without donor duration clamping.
    _near(_pixel(frames[14], 16, 16), midpoint, tolerance=16)
    _near(_pixel(frames[20], 16, 16), (0, 0, 255), tolerance=12)
