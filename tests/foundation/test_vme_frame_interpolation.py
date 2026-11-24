"""Donor CPU motion interpolation, with actual frame and resource checks."""

from dataclasses import replace
import shutil
import subprocess

import pytest

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_ffmpeg_compiler import (
    VmeFfmpegCompileError, VmeMediaProbe, compile_vme_ffmpeg_plan,
    vme_temporal_buffer_bytes,
)
from agent_rocko.vme_project_store import empty_vme_project
from vme_core.bridge_render_contract import validate_render_output_modes


def _project(tmp_path, content=b"test-video"):
    store = ProductArtifactStore(tmp_path / "artifacts")
    video = store.put_bytes(content, media_type="video/mp4", producer="interpolation-test")
    project = empty_vme_project()
    project["output"].update(width=64, height=48, fps=16, threads=1,
                             fps_interpolation="minterpolate")
    project["media_bin"] = [{"media_id": "video", "artifact_id": video.artifact_id,
                              "sha256": video.sha256, "size_bytes": video.size_bytes,
                              "media_type": video.media_type}]
    project["timeline"]["clips"] = [{"id": "clip", "type": "video", "track": 0,
                                      "media_id": "video", "timeline_start": 0,
                                      "in_time": 0, "out_time": 1}]
    paths = {"video": store.root / video.relative_path}
    probes = {"video": VmeMediaProbe(video.artifact_id, True, False, 64, 48, 1, 8)}
    return project, paths, probes


def test_interpolation_is_explicit_and_source_buffers_are_reserved(tmp_path):
    project, paths, probes = _project(tmp_path)
    assert validate_render_output_modes(project["output"]).effective_fps_interpolation == "minterpolate"
    assert validate_render_output_modes({}).effective_fps_interpolation == "off"
    assert not validate_render_output_modes({"fps_interpolation": "rife"}).qualified
    plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                   output_path=tmp_path / "out.mp4")
    assert "minterpolate=fps=16.000000" in plan.filter_complex
    assert "tpad=stop_mode=clone:stop_duration=0.250000" in plan.filter_complex
    small = vme_temporal_buffer_bytes(project, probes=probes)
    assert small >= 32 * 64 * 48 * 4
    probes["video"] = replace(probes["video"], width=1920, height=1080)
    assert vme_temporal_buffer_bytes(project, probes=probes) > small * 100
    probes["video"] = replace(probes["video"], fps=30)
    assert vme_temporal_buffer_bytes(project, probes=probes) == 0
    plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                   output_path=tmp_path / "lower-fps.mp4")
    assert "minterpolate=" not in plan.filter_complex
    probes["video"] = replace(probes["video"], fps=None)
    with pytest.raises(VmeFfmpegCompileError, match="frame rate"):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                output_path=tmp_path / "unknown.mp4")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_motion_interpolation_generates_frames_and_keeps_the_last_frame(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    source = tmp_path / "source.mp4"
    subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=8:duration=1",
                    "-c:v", "libx264", "-threads", "1", "-crf", "0", str(source)],
                   capture_output=True, check=True, timeout=15)
    project, paths, probes = _project(tmp_path, source.read_bytes())
    decoded = {}
    for mode in ("off", "minterpolate"):
        project["output"]["fps_interpolation"] = mode
        output = tmp_path / f"{mode}.mp4"
        plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                       output_path=output, ffmpeg_executable=ffmpeg)
        result = subprocess.run(plan.arguments, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr[-2000:]
        decoded[mode] = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(output),
             "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
            capture_output=True, check=True, timeout=15,
        ).stdout
    frame_bytes = 64 * 48 * 3
    assert len(decoded["off"]) == len(decoded["minterpolate"]) == 16 * frame_bytes
    # Motion interpolation must alter intermediate frames, not just duplicate them.
    middle = slice(5 * frame_bytes, 6 * frame_bytes)
    assert sum(abs(a - b) for a, b in zip(decoded["off"][middle], decoded["minterpolate"][middle])) > 1000
    assert sum(decoded["minterpolate"][-frame_bytes:]) > 100000, "no black/truncated tail"
