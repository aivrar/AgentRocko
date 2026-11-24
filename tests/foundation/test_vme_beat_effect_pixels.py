"""Real compositor checks for independently gated donor beat effects."""

from __future__ import annotations

import shutil
import subprocess
import io
import wave

import pytest

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_ffmpeg_compiler import (
    VmeMediaProbe, compile_vme_ffmpeg_plan, vme_temporal_buffer_bytes,
)
from agent_rocko.vme_project_store import empty_vme_project
from vme_core.audio_beat_attachments import AudioBeatEvent, QualifiedAudioBeatAttachment
from vme_core.bridge_anim import beat_target_defaults


@pytest.mark.parametrize("property_name", [
    "glitch.strength", "vhs_damage.strength",
    "camera_shake.strength", "camera_shake.amount",
    "camera_push_in.strength", "camera_push_in.amount", "camera_push_out.strength",
    "chromatic_aberration.strength", "chromatic_aberration.offset",
    "zoom_blur.strength",
])
def test_donor_pixel_effects_follow_their_beat_values(tmp_path, property_name):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    size = 64
    pixels = bytes(
        channel
        for y in range(size)
        for x in range(size)
        for channel in ((x * 17) % 256, (y * 13) % 256, ((x + y) * 7) % 256)
    )
    store = ProductArtifactStore(tmp_path / "artifacts")
    source = store.put_bytes(
        f"P6\n{size} {size}\n255\n".encode() + pixels,
        media_type="image/x-portable-pixmap", producer="beat-damage-fixture",
    )
    project = empty_vme_project()
    project["output"].update(width=size, height=size, fps=20, threads=1)
    project["media_bin"] = [{
        "media_id": "pattern", "artifact_id": source.artifact_id,
        "sha256": source.sha256, "size_bytes": source.size_bytes,
        "media_type": source.media_type, "created_at_ns": source.created_at_ns,
        "status": "ready",
    }]
    defaults = beat_target_defaults(property_name)
    assert defaults is not None
    project["timeline"]["clips"] = [{
        "id": "pattern", "type": "image", "media_id": "pattern", "track": 0,
        "timeline_start": 0, "duration": 1, "blend_mode": "normal", "opacity": 1,
        "beat_sources": [{"id": "pulse", "mode": "manual_bpm", "bpm": 60, "offset": 0.15}],
        "beat_reactors": [{
            "id": "pulse", "source_id": "pulse", "scope": "clip",
            "response": {"attack": 0.05, "release": 0.25,
                         "intensity": 0 if property_name in {"glitch.strength", "vhs_damage.strength"} else 1},
            "targets": [{"property": property_name,
                         **{key: defaults[key] for key in ("base", "amount", "min", "max")},
                         "mix_mode": "override"}],
        }],
    }]
    output = tmp_path / "damage.mp4"
    plan = compile_vme_ffmpeg_plan(
        project, source_paths={"pattern": store.root / source.relative_path},
        probes={"pattern": VmeMediaProbe(
            source.artifact_id, True, False, size, size, None, None,
        )}, output_path=output, ffmpeg_executable=ffmpeg,
    )
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
        "-i", str(output), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors="replace")[-2000:]
    frame_bytes = size * size * 3
    assert len(decoded.stdout) == 20 * frame_bytes
    def frame(index):
        return decoded.stdout[index * frame_bytes:(index + 1) * frame_bytes]
    def mean_difference(left, right):
        return sum(abs(a - b) for a, b in zip(frame(left), frame(right))) / frame_bytes
    assert mean_difference(5, 13) > 5
    assert mean_difference(13, 16) < 2


def test_echo_beat_blends_moving_frames_and_reserves_its_buffers(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    source_path = tmp_path / "moving.mp4"
    generated = subprocess.run([
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=20:duration=1",
        "-threads", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source_path),
    ], capture_output=True, timeout=20)
    assert generated.returncode == 0, generated.stderr.decode(errors="replace")[-2000:]
    store = ProductArtifactStore(tmp_path / "artifacts")
    source = store.put_bytes(source_path.read_bytes(), media_type="video/mp4", producer="beat-echo-fixture")
    project = empty_vme_project()
    project["output"].update(width=64, height=64, fps=20, threads=1)
    project["media_bin"] = [{
        "media_id": "moving", "artifact_id": source.artifact_id,
        "sha256": source.sha256, "size_bytes": source.size_bytes,
        "media_type": source.media_type, "created_at_ns": source.created_at_ns,
        "status": "ready",
    }]
    clip = {
        "id": "moving", "type": "video", "media_id": "moving", "track": 0,
        "timeline_start": 0, "in_time": 0, "out_time": 1, "blend_mode": "normal", "opacity": 1,
        "beat_sources": [{"id": "pulse", "mode": "manual_bpm", "bpm": 60, "offset": 0.15}],
        "beat_reactors": [{
            "id": "pulse", "source_id": "pulse", "scope": "clip",
            "response": {"attack": 0.05, "release": 0.25, "intensity": 0},
            "targets": [{"property": "echo_trails.strength", "base": 0,
                         "amount": 1, "min": 0, "max": 1.5, "mix_mode": "override"}],
        }],
    }
    project["timeline"]["clips"] = [clip]
    probe = VmeMediaProbe(source.artifact_id, True, False, 64, 64, 1, 20)
    def render(name):
        output = tmp_path / f"{name}.mp4"
        plan = compile_vme_ffmpeg_plan(
            project, source_paths={"moving": store.root / source.relative_path},
            probes={"moving": probe}, output_path=output, ffmpeg_executable=ffmpeg,
        )
        result = subprocess.run(plan.arguments, capture_output=True, timeout=20)
        assert result.returncode == 0, result.stderr.decode(errors="replace")[-2000:]
        decoded = subprocess.run([
            ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
            "-i", str(output), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
        ], capture_output=True, timeout=20)
        assert decoded.returncode == 0, decoded.stderr.decode(errors="replace")[-2000:]
        assert len(decoded.stdout) == 20 * 64 * 64 * 3
        return plan, decoded.stdout
    beat_plan, beat_pixels = render("beat")
    assert beat_plan.beat_echo_instance_count == 1
    assert vme_temporal_buffer_bytes(project, beat_echo_instances=1) == 7 * 64 * 64 * 4
    clip["beat_reactors"] = []
    _plain_plan, plain_pixels = render("plain")
    frame_bytes = 64 * 64 * 3
    def mean_difference(index):
        start = index * frame_bytes
        return sum(abs(a - b) for a, b in zip(
            beat_pixels[start:start + frame_bytes],
            plain_pixels[start:start + frame_bytes],
        )) / frame_bytes
    active_difference = mean_difference(5)
    inactive_difference = mean_difference(13)
    assert active_difference > 3
    assert inactive_difference < 4 and inactive_difference < active_difference / 3

    clip["effects"] = [{"type": "echo_trails", "effect_id": "animated-echo",
                        "strength": 0, "frames": 5}]
    clip["keyframes"] = [{"property": "echo_trails.strength",
                          "effect_id": "animated-echo", "points": [
                              {"time": 0, "value": 0, "ease": "hold"},
                              {"time": 0.5, "value": 1, "ease": "hold"},
                          ]}]
    for mode, retained_frames in (("mix", 7), ("ghost", 9), ("darken", 8)):
        clip["effects"][0]["trail_mode"] = mode
        assert vme_temporal_buffer_bytes(project) == retained_frames * 64 * 64 * 4
        _key_plan, keyed_pixels = render(f"keyed-{mode}")
        def keyed_difference(index):
            start = index * frame_bytes
            return sum(abs(a - b) for a, b in zip(
                keyed_pixels[start:start + frame_bytes],
                plain_pixels[start:start + frame_bytes],
            )) / frame_bytes
        assert keyed_difference(3) < 4
        assert keyed_difference(13) > 3


@pytest.mark.parametrize("property_name", ["light_flash.strength", "vignette.radius"])
def test_repeated_effects_keep_independent_gates_numeric_controls_and_zero_intensity(
    tmp_path, property_name,
):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    size = 32
    store = ProductArtifactStore(tmp_path / "artifacts")
    source = store.put_bytes(
        f"P6\n{size} {size}\n255\n".encode() + bytes([96, 96, 96]) * size * size,
        media_type="image/x-portable-pixmap", producer="beat-effect-pixel-fixture",
    )
    project = empty_vme_project()
    project["output"].update(width=size, height=size, fps=20, threads=1)
    project["media_bin"] = [{
        "media_id": "gray", "artifact_id": source.artifact_id,
        "sha256": source.sha256, "size_bytes": source.size_bytes,
        "media_type": source.media_type, "created_at_ns": source.created_at_ns,
        "status": "ready",
    }]
    flash = property_name == "light_flash.strength"
    clip = {
        "id": "gray", "type": "image", "media_id": "gray", "track": 0,
        "timeline_start": 0.0, "duration": 1.0, "blend_mode": "normal",
        "effects": [], "track_effects": [], "opacity": 1.0,
        "beat_sources": [], "beat_reactors": [],
    }
    # Distinct grids ensure the second effect cannot reuse the first one's gate.
    # A nonzero base must be inactive between beats, even with zero intensity.
    for index, offset in enumerate((0.0, 0.5)):
        identifier = f"pulse-{index}"
        clip["beat_sources"].append({
            "id": identifier, "mode": "manual_bpm", "bpm": 60.0, "offset": offset,
        })
        clip["beat_reactors"].append({
            "id": identifier, "source_id": identifier, "scope": "clip",
            "response": {
                "attack": 0.1, "release": 0.1,
                "intensity": (0.5 if flash else 0.75) if index == 0 else 0.0,
            },
            "targets": [{
                "property": property_name, "mix_mode": "override",
                "base": (0.2 if index == 0 else 0.3) if flash else 0.3,
                "amount": 0.8 if flash else 2.0, "min": 0.0,
                "max": 1.5 if flash else 2.0,
            }],
        })
    project["timeline"]["clips"] = [clip]
    output = tmp_path / "beat-effects.mp4"
    plan = compile_vme_ffmpeg_plan(
        project, source_paths={"gray": store.root / source.relative_path},
        probes={"gray": VmeMediaProbe(
            artifact_id=source.artifact_id, has_video=True, has_audio=False,
            width=size, height=size, duration_seconds=None, fps=None,
        )},
        output_path=output, ffmpeg_executable=ffmpeg,
    )
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
        "-i", str(output), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors="replace")[-2000:]
    frame_bytes = size * size * 3
    assert len(decoded.stdout) == frame_bytes * 20

    def pixel(frame, x=3, y=3):
        start = frame * frame_bytes + (y * size + x) * 3
        return sum(decoded.stdout[start:start + 3]) / 3

    first, second, inactive, late = (pixel(frame) for frame in (2, 12, 6, 18))
    assert abs(inactive - 96) <= 5 and abs(late - 96) <= 5
    if flash:
        assert first > second + 20 > inactive + 35, (first, second, inactive)
    else:
        # A larger radius leaves the edge brighter; both independent pulses act.
        assert inactive > first + 4 > second + 12, (first, second, inactive)
        assert pixel(2, 16, 16) > first + 5


def test_combined_track_flash_pixels_follow_trim_placement_and_stay_inactive_in_gap(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    size = 32
    store = ProductArtifactStore(tmp_path / "artifacts")
    image = store.put_bytes(f"P6\n{size} {size}\n255\n".encode() + bytes([96]) * size * size * 3,
        media_type="image/x-portable-pixmap", producer="track-pixel-fixture")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(bytes(16000))
    audio = store.put_bytes(buffer.getvalue(), media_type="audio/wav", producer="track-pixel-fixture")
    project = empty_vme_project()
    project["output"].update(width=size, height=size, fps=20, threads=1)
    project["media_bin"] = [{"media_id": name, "artifact_id": artifact.artifact_id,
        "sha256": artifact.sha256, "size_bytes": artifact.size_bytes, "media_type": artifact.media_type}
        for name, artifact in (("gray", image), ("audio", audio))]
    project["timeline"]["clips"] = [{"id": "gray", "type": "image", "media_id": "gray", "track": 0,
        "timeline_start": 0, "duration": 1.2}]
    beat_map, receipt = "sha256:" + "b" * 64, "sha256:" + "c" * 64
    source = {"id": "track-events", "mode": "audio_track", "audio_track": 1, "attachments": []}
    attachments = []
    # Each member uses a different source trim. Actual event peaks must land
    # at timeline .10 and .75, with no base flash in the intervening silence.
    for index, (start, source_in, event_time, strength) in enumerate(((0, 0.1, 0.15, 1.0), (0.6, 0.2, 0.3, 0.5))):
        clip_id = f"audio-{index}"
        project["timeline"]["clips"].append({"id": clip_id, "type": "audio", "track": 1,
            "media_id": "audio", "timeline_start": start, "in_time": source_in, "out_time": source_in + 0.4})
        source["attachments"].append({"audio_clip_id": clip_id, "beat_map_artifact_id": beat_map, "processing_receipt_artifact_id": receipt})
        attachments.append(QualifiedAudioBeatAttachment(source_id="track-events", mode="audio_track", source_clip_id=clip_id,
            source_track=1, source_media_id="audio", source_artifact_id=audio.artifact_id, source_size_bytes=audio.size_bytes,
            source_timeline_start=start, source_in_time=source_in, source_out_time=source_in + 0.4,
            beat_map_artifact_id=beat_map, processing_receipt_artifact_id=receipt, analysis_operation_id="fixture",
            analysis_request_sha256="d" * 64, map_duration=1, offset=0,
            events=(AudioBeatEvent(event_time, strength, 1, 1, "downbeat"),)))
    project["timeline"]["beat_sources"] = [source]
    project["timeline"]["beat_reactors"] = [{"id": "flash", "source_id": "track-events", "scope": "project",
        "response": {"attack": 0.05, "release": 0.1},
        "targets": [{"property": "light_flash.strength", "base": 0.3, "amount": 0.7, "min": 0, "max": 2, "mix_mode": "override"}]}]
    output = tmp_path / "combined-track.mp4"
    plan = compile_vme_ffmpeg_plan(project, output_path=output, ffmpeg_executable=ffmpeg,
        source_paths={"gray": store.root / image.relative_path, "audio": store.root / audio.relative_path},
        probes={"gray": VmeMediaProbe(image.artifact_id, True, False, size, size, None, None),
                "audio": VmeMediaProbe(audio.artifact_id, False, True, 0, 0, 1, None)},
        audio_beat_attachments=tuple(attachments))
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
        "-i", str(output), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors="replace")[-2000:]
    frame_bytes = size * size * 3
    assert len(decoded.stdout) == frame_bytes * 24
    def pixel(frame):
        start = frame * frame_bytes + (16 * size + 16) * 3
        return sum(decoded.stdout[start:start + 3]) / 3
    first, second = pixel(2), pixel(15)
    inactive = [pixel(frame) for frame in (0, 8, 12, 21)]
    assert all(abs(value - 96) <= 5 for value in inactive), inactive
    assert first > second + 20 and second > max(inactive) + 50, (first, second, inactive)


@pytest.mark.parametrize("property_name", ["background.opacity", "background.pattern_opacity"])
def test_background_pulse_pixels_follow_timeline_and_never_modify_foreground(tmp_path, property_name):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    size = 32
    store = ProductArtifactStore(tmp_path / "artifacts")
    image = store.put_bytes(f"P6\n{size} {size}\n255\n".encode() + bytes([96]) * size * size * 3,
        media_type="image/x-portable-pixmap", producer="background-pixel-fixture")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(bytes(16000))
    audio = store.put_bytes(buffer.getvalue(), media_type="audio/wav", producer="background-pixel-fixture")
    project = empty_vme_project()
    project["output"].update(width=size, height=size, fps=20, threads=1)
    project["timeline"]["background"].update(color="#606060", opacity=1)
    project["media_bin"] = [{"media_id": name, "artifact_id": artifact.artifact_id,
        "sha256": artifact.sha256, "size_bytes": artifact.size_bytes, "media_type": artifact.media_type}
        for name, artifact in (("gray", image), ("audio", audio))]
    project["timeline"]["clips"] = [
        {"id": "gray", "type": "image", "media_id": "gray", "track": 0,
         "timeline_start": 0.3, "duration": 0.4, "transform": {"scale": 0.5}},
        {"id": "music", "type": "audio", "media_id": "audio", "track": 1,
         "timeline_start": 0, "in_time": 0, "out_time": 1},
    ]
    project["timeline"]["beat_sources"] = [
        {"id": f"grid-{i}", "mode": "manual_bpm", "bpm": 60, "offset": offset}
        for i, offset in enumerate((0.4, 0.0))
    ]
    project["timeline"]["beat_reactors"] = [
        {"id": f"pulse-{i}", "source_id": f"grid-{i}", "scope": "background",
         "response": {"attack": 0.1, "release": 0.1},
         "targets": [{"property": property_name, "base": 0, "amount": 0.65, "min": 0, "max": 1}]}
        for i in range(2)
    ]
    output = tmp_path / "background.mp4"
    plan = compile_vme_ffmpeg_plan(project,
        source_paths={"gray": store.root / image.relative_path, "audio": store.root / audio.relative_path},
        probes={"gray": VmeMediaProbe(image.artifact_id, True, False, size, size, None, None),
                "audio": VmeMediaProbe(audio.artifact_id, False, True, 0, 0, 1.0, None)},
        output_path=output, ffmpeg_executable=ffmpeg)
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
        "-i", str(output), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors="replace")[-2000:]
    assert len(decoded.stdout) == 20 * size * size * 3
    def pixel(frame, x, y):
        start = (frame * size * size + y * size + x) * 3
        return sum(decoded.stdout[start:start + 3]) / 3
    baseline, pulse, tail = (pixel(frame, 2, 2) for frame in (2, 10, 18))
    assert abs(baseline - 96) <= 5 and abs(tail - 96) <= 5, (baseline, pulse, tail)
    assert pulse > baseline + 10, (baseline, pulse)
    assert abs(pixel(10, 16, 16) - 96) <= 5, "opaque foreground must remain unchanged"
