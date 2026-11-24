"""Pure VME-to-FFmpeg compiler qualification without running FFmpeg or a GPU."""

from __future__ import annotations

import shutil
import subprocess
import array
import io
import math
import wave
from pathlib import Path

import pytest

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_ffmpeg_compiler import (
    VmeFfmpegCompileError,
    VmeMediaProbe,
    compile_vme_ffmpeg_plan,
    referenced_vme_media_ids,
    vme_ffmpeg_compiler_capabilities,
)
from agent_rocko.vme_production import (
    VME_PRODUCTION_SCHEMA,
    build_vme_production_project,
)
from agent_rocko.vme_project_store import empty_vme_project
from vme_core.bridge_render_contract import TRANSITIONS


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
@pytest.mark.parametrize("normalized", [False, True])
def test_rendered_volume_preserves_music_gain_with_and_without_normalization(tmp_path, normalized):
    """Normalization establishes source level; the user's mix gain still applies."""
    samples = array.array('h', (round(2500 * math.sin(2 * math.pi * 440 * n / 48000))
                               for n in range(48000 * 4)))
    stream = io.BytesIO()
    with wave.open(stream, 'wb') as audio:
        audio.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
        audio.writeframes(samples.tobytes())
    store = ProductArtifactStore(tmp_path / 'artifacts')
    tone = store.put_bytes(stream.getvalue(), media_type='audio/wav', producer='mix-gain-test')
    background = store.put_bytes(b'P6\n8 8\n255\n' + bytes(8 * 8 * 3),
        media_type='image/x-portable-pixmap', producer='mix-gain-test')
    project = empty_vme_project()
    project['output'].update(width=32, height=32, fps=1, threads=1)
    project['media_bin'] = [{'media_id': 'tone', 'artifact_id': tone.artifact_id,
                            'sha256': tone.sha256, 'size_bytes': tone.size_bytes,
                            'media_type': tone.media_type},
        {'media_id': 'background', 'artifact_id': background.artifact_id,
         'sha256': background.sha256, 'size_bytes': background.size_bytes,
         'media_type': background.media_type}]
    project['timeline']['clips'] = [{'id': 'tone', 'type': 'audio', 'track': 0,
        'media_id': 'tone', 'timeline_start': 0, 'duration': 4,
        'normalize_audio': normalized},
        {'id': 'background', 'type': 'image', 'track': 0, 'media_id': 'background',
         'timeline_start': 0, 'duration': 4}]
    ffmpeg = shutil.which('ffmpeg')
    levels = []
    for label, gain in [('full', 1.0), ('quiet', 0.15)]:
        project['timeline']['clips'][0]['volume'] = gain
        output = tmp_path / (label + '.mp4')
        plan = compile_vme_ffmpeg_plan(project, source_paths={'tone': store.root / tone.relative_path,
            'background': store.root / background.relative_path},
            probes={'tone': VmeMediaProbe(tone.artifact_id, False, True, 0, 0, 4, None),
                    'background': VmeMediaProbe(background.artifact_id, True, False, 8, 8, None, None)},
            output_path=output, ffmpeg_executable=ffmpeg)
        result = subprocess.run(plan.arguments, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr[-2000:]
        decoded = subprocess.run([ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error',
            '-i', str(output), '-vn', '-ac', '1', '-f', 'f32le', 'pipe:1'],
            capture_output=True, check=True, timeout=30).stdout
        values = array.array('f')
        values.frombytes(decoded)
        levels.append(math.sqrt(sum(value * value for value in values) / len(values)))
    observed_db = 20 * math.log10(levels[1] / levels[0])
    assert observed_db == pytest.approx(20 * math.log10(0.15), abs=0.75)


def _production(store: ProductArtifactStore, transition: str = "smoothleft") -> dict:
    image = store.put_bytes(b"image-one", media_type="image/png", producer="omni")
    video = store.put_bytes(b"video-two", media_type="video/mp4", producer="comfy")
    audio = store.put_bytes(b"audio-three", media_type="audio/wav", producer="tts")
    return {
        "schema": VME_PRODUCTION_SCHEMA,
        "title": "One Agent Rocko",
        "shots": [
            {
                "id": "shot-01",
                "artifact_id": image.artifact_id,
                "duration": 4.0,
                "caption": "One product",
                "motion": "push_in",
                "look": "cinematic",
                "transition": "cut",
            },
            {
                "id": "shot-02",
                "artifact_id": video.artifact_id,
                "duration": 5.0,
                "caption": "One authority",
                "motion": "pan_right",
                "look": "clean",
                "transition": transition,
                "transition_duration": 0.6,
            },
        ],
        "audio_tracks": [
            {
                "id": "narration",
                "artifact_id": audio.artifact_id,
                "start": 0.2,
                "duration": 7.5,
                "role": "narration",
                "volume": 0.9,
                "fade_in": 0.08,
                "fade_out": 0.12,
            }
        ],
        "output": {
            "width": 1280,
            "height": 720,
            "fps": 30,
            "filename": "complete.mp4",
            "scale_quality": "lanczos",
        },
    }


def _compiler_inputs(project: dict, tmp_path: Path):
    paths = {}
    probes = {}
    for item in project["media_bin"]:
        media_id = item["media_id"]
        family = item["media_type"].split("/", 1)[0]
        paths[media_id] = tmp_path / "private-cas" / item["sha256"]
        probes[media_id] = VmeMediaProbe(
            artifact_id=item["artifact_id"],
            has_video=family in {"image", "video"},
            has_audio=family in {"audio", "video"},
            width=1920 if family in {"image", "video"} else 0,
            height=1080 if family in {"image", "video"} else 0,
            duration_seconds=None if family == "image" else 20.0,
            fps=30.0 if family == "video" else None,
        )
    return paths, probes


def test_speech_sidecars_are_dependencies_not_ffmpeg_inputs(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    audio_clip = next(clip for clip in project["timeline"]["clips"] if clip["type"] == "audio")
    audio_id = next(item["artifact_id"] for item in project["media_bin"]
                    if item["media_id"] == audio_clip["media_id"])
    captions = store.put_bytes(
        b"1\n00:00:00,000 --> 00:00:01,000\nHello\n",
        media_type="application/x-subrip", producer="agent-rocko.tts",
        parent_artifact_ids=(audio_id,), metadata={"artifact_kind": "captions"},
    )
    timing = store.put_bytes(
        b'{"words":[]}', media_type="application/json", producer="agent-rocko.tts",
        parent_artifact_ids=(audio_id,), metadata={"artifact_kind": "timing"},
    )
    audio_clip["sidecars"] = {"srt": captions.artifact_id, "timing": timing.artifact_id}
    paths, probes = _compiler_inputs(project, tmp_path)
    plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                   output_path=tmp_path / "output.mp4")
    assert captions.artifact_id in plan.dependency_artifact_ids
    assert timing.artifact_id in plan.dependency_artifact_ids
    assert captions.artifact_id not in plan.input_artifact_ids
    assert timing.artifact_id not in plan.input_artifact_ids

    audio_clip["sidecars"]["srt"] = "/private/captions.srt"
    with pytest.raises(VmeFfmpegCompileError, match="CAS artifact identity"):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                output_path=tmp_path / "output.mp4")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_animated_anchor_moves_a_clip_without_changing_its_pixels(tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    store = ProductArtifactStore(tmp_path / "artifacts")
    red = store.put_bytes(
        b"P6\n8 8\n255\n" + bytes((255, 0, 0)) * 64,
        media_type="image/x-portable-pixmap", producer="anchor-test",
    )
    project = empty_vme_project()
    project["output"].update(width=32, height=32, fps=2, threads=1)
    project["media_bin"] = [{"media_id": "red", "artifact_id": red.artifact_id,
                              "sha256": red.sha256, "size_bytes": red.size_bytes,
                              "media_type": red.media_type}]
    project["timeline"]["clips"] = [{
        "id": "red", "type": "image", "track": 0, "media_id": "red",
        "timeline_start": 0, "duration": 2,
        "keyframes": [{"property": "transform.anchor_x", "points": [
            {"time": 0, "value": 0, "ease": "hold"},
            {"time": 1, "value": 1, "ease": "hold"},
        ]}],
    }]
    output = tmp_path / "animated-anchor.mp4"
    plan = compile_vme_ffmpeg_plan(
        project, source_paths={"red": store.root / red.relative_path},
        probes={"red": VmeMediaProbe(red.artifact_id, True, False, 8, 8, None, None)},
        output_path=output, ffmpeg_executable=ffmpeg,
    )
    completed = subprocess.run(plan.arguments, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr[-2000:]
    decoded = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(output),
         "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    frame_bytes = 32 * 32 * 3
    assert len(decoded) == 4 * frame_bytes

    def red_at(frame: int, x: int) -> int:
        return decoded[frame * frame_bytes + (16 * 32 + x) * 3]

    assert red_at(0, 19) > 160 and red_at(0, 11) < 80
    assert red_at(3, 11) > 160 and red_at(3, 19) < 80


def test_echo_transition_preroll_is_rejected_before_unbudgeted_filters(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / 'artifacts')
    project = build_vme_production_project(store, _production(store))["project"]
    paths, probes = _compiler_inputs(project, tmp_path)
    incoming = next(clip for clip in project['timeline']['clips'] if clip['id'] == 'shot-02')
    incoming['effects'] = [{'type': 'echo_trails', 'frames': 5, 'trail_mode': 'ghost'}]
    with pytest.raises(VmeFfmpegCompileError, match="incoming temporal effect 'echo_trails'"):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                output_path=tmp_path / 'output.mp4')


def test_compiles_complete_ar_production_without_execution_or_public_paths(
    tmp_path: Path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    paths, probes = _compiler_inputs(project, tmp_path)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "managed-output.mp4",
    )
    descriptor = plan.public_descriptor()

    assert plan.transition_count == 1
    assert plan.text_layer_count >= 2
    assert "xfade=transition=smoothleft" in plan.filter_complex
    assert "acrossfade=d=0.600000:c1=tri:c2=tri" in plan.filter_complex
    assert "drawtext=" in plan.filter_complex
    assert "amix=" in plan.filter_complex
    assert "libx264" in plan.arguments
    assert descriptor["gpu_required"] is False
    assert descriptor["executes_ffmpeg"] is False
    assert descriptor["source_paths_exposed"] is False
    assert descriptor["manual_beat_source_count"] == 0
    assert descriptor["manual_beat_reactor_count"] == 0
    assert descriptor["manual_beat_enabled_reactor_count"] == 0
    assert descriptor["manual_beat_applied_reactor_count"] == 0
    assert descriptor["manual_beat_target_binding_count"] == 0
    assert descriptor["dependency_artifact_ids"] == list(
        plan.dependency_artifact_ids
    )
    assert plan.dependency_artifact_ids == tuple(
        dict.fromkeys(plan.input_artifact_ids)
    )
    assert descriptor["dependency_count"] <= descriptor["input_count"]
    assert "private-cas" not in str(descriptor)
    assert "managed-output" not in str(descriptor)


def test_compiler_requires_only_timeline_referenced_media(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    paths, probes = _compiler_inputs(project, tmp_path)
    unused_sha256 = "f" * 64
    project["media_bin"].append(
        {
            "media_id": "unused-library-item",
            "artifact_id": f"sha256:{unused_sha256}",
            "media_type": "video/mp4",
            "size_bytes": 1,
            "sha256": unused_sha256,
        }
    )

    assert "unused-library-item" not in referenced_vme_media_ids(project)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "managed-output.mp4",
    )

    assert f"sha256:{unused_sha256}" not in plan.input_artifact_ids


def test_compiler_renders_text_only_timeline_without_media_bindings(
    tmp_path: Path,
):
    project = empty_vme_project()
    project["output"].update(width=320, height=180, fps=24, threads=1)
    project["timeline"]["clips"] = [
        {
            "id": "title-only",
            "type": "text",
            "track": 2,
            "timeline_start": 0,
            "duration": 1.0,
            "text": "Agent Rocko",
        }
    ]

    assert referenced_vme_media_ids(project) == ()
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths={},
        probes={},
        output_path=tmp_path / "managed-output.mp4",
    )

    assert plan.input_artifact_ids == ()
    assert plan.visual_layer_count == 0
    assert plan.text_layer_count == 1
    assert "drawtext=" in plan.filter_complex
    assert "-i" not in plan.arguments


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_donor_text_rotation_keyframes_change_rendered_frames(tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    font = next((path for path in (
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ) if path.is_file()), None)
    if font is None:
        pytest.skip("No text font is installed")
    shutil.copyfile(font, tmp_path / "qa-font.ttf")
    project = empty_vme_project()
    project["output"].update(width=160, height=120, fps=2, threads=1)
    project["timeline"]["clips"] = [{
        "id": "rotating-title", "type": "text", "track": 2,
        "timeline_start": 0, "duration": 2, "text": "ROCKO",
        "text_style": {"font_size": 42, "color": "#ffffff"},
        "keyframes": [{"property": "text.rotation", "points": [
            {"time": 0, "value": 0, "ease": "hold"},
            {"time": 1, "value": 90, "ease": "hold"},
        ]}],
    }]
    output = tmp_path / "rotating-title.mp4"
    plan = compile_vme_ffmpeg_plan(
        project, source_paths={}, probes={}, output_path=output,
        ffmpeg_executable=ffmpeg, font_paths={"*": "qa-font.ttf"},
    )
    assert "rotate=" in plan.filter_complex
    arguments = list(plan.arguments)
    for auxiliary in plan.auxiliary_files:
        (tmp_path / auxiliary.filename).write_bytes(auxiliary.content)
        arguments = [part.replace(auxiliary.token, auxiliary.filename) for part in arguments]
    for token, path in plan.required_file_bindings:
        arguments = [part.replace(token, path) for part in arguments]
    completed = subprocess.run(
        arguments, cwd=tmp_path, capture_output=True, text=True, timeout=30
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    decoded = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(output),
         "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    frame_bytes = 160 * 120 * 3
    assert len(decoded) == 4 * frame_bytes
    first = decoded[:frame_bytes]
    rotated = decoded[3 * frame_bytes:]
    assert sum(first) > 20_000 and sum(rotated) > 20_000
    assert sum(abs(a - b) for a, b in zip(first, rotated)) > 100_000


def test_text_rotation_keyframes_require_a_text_clip(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    visual = next(clip for clip in project["timeline"]["clips"]
                  if clip["type"] in {"image", "video"})
    visual["keyframes"] = [{"property": "text.rotation", "points": [
        {"time": 0, "value": 45, "ease": "hold"},
    ]}]
    paths, probes = _compiler_inputs(project, tmp_path)
    with pytest.raises(VmeFfmpegCompileError, match="requires a text clip"):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                output_path=tmp_path / "invalid.mp4")


def test_compiler_resolves_auto_output_modes_to_cpu_without_execution(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    project["output"].update(
        acceleration="auto",
        scale_quality="auto",
        fps_interpolation="auto",
    )
    paths, probes = _compiler_inputs(project, tmp_path)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "managed-output.mp4",
    )

    descriptor = plan.public_descriptor()
    assert descriptor["encoder"] == "libx264"
    assert descriptor["gpu_required"] is False
    assert "flags=lanczos" in plan.filter_complex


@pytest.mark.parametrize(
    ("fit_mode", "expected_filter"),
    (
        ("letterbox", "force_original_aspect_ratio=decrease"),
        ("fill", "force_original_aspect_ratio=increase"),
        ("stretch", "scale=1280:720:flags="),
    ),
)
def test_output_fit_modes_preserve_donor_aliases_and_stretch_semantics(
    tmp_path: Path, fit_mode: str, expected_filter: str
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    project["output"]["fit_mode"] = fit_mode
    for clip in project["timeline"]["clips"]:
        if clip.get("type") in {"image", "video"}:
            clip["transform"]["fit"] = "output"
    paths, probes = _compiler_inputs(project, tmp_path)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "output.mp4",
    )
    assert expected_filter in plan.filter_complex


@pytest.mark.parametrize("fit_mode", ("original", "manual"))
def test_clip_original_and_manual_fit_keep_source_dimensions(
    tmp_path: Path, fit_mode: str
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    for clip in project["timeline"]["clips"]:
        if clip.get("type") in {"image", "video"}:
            clip["transform"]["fit"] = fit_mode
    paths, probes = _compiler_inputs(project, tmp_path)
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes,
        output_path=tmp_path / "source-space.mp4",
    )
    assert "scale=ceil(iw/2)*2:ceil(ih/2)*2:flags=" in plan.filter_complex
    assert "force_original_aspect_ratio" not in plan.filter_complex


def test_unknown_output_fit_mode_fails_before_render(tmp_path: Path):
    project = empty_vme_project()
    project["output"]["fit_mode"] = "unknown"
    with pytest.raises(VmeFfmpegCompileError, match=r"output\.fit_mode"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths={},
            probes={},
            output_path=tmp_path / "output.mp4",
        )


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("acceleration", "gpu"),
        ("scale_quality", "ai"),
        ("fps_interpolation", "rife"),
    ),
)
def test_compiler_fails_closed_on_unqualified_output_modes(
    tmp_path: Path, field: str, value: str
):
    store = ProductArtifactStore(tmp_path / field / value / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    project["output"][field] = value

    with pytest.raises(VmeFfmpegCompileError, match=rf"output\.{field}"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths={},
            probes={},
            output_path=tmp_path / field / value / "output.mp4",
        )


@pytest.mark.parametrize("transition", sorted(set(TRANSITIONS) - {"cut"}))
def test_compiles_every_noncut_render_contract_transition(
    tmp_path: Path, transition: str
):
    store = ProductArtifactStore(tmp_path / transition / "artifacts")
    project = build_vme_production_project(store, _production(store, transition))[
        "project"
    ]
    paths, probes = _compiler_inputs(project, tmp_path / transition)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / transition / "output.mp4",
    )

    assert plan.transition_count == 1
    if transition in {"fadeblack", "fadewhite"}:
        assert "xfade=transition=custom" in plan.filter_complex
    else:
        assert (
            f"xfade=transition={TRANSITIONS[transition]['xfade']}"
            in plan.filter_complex
        )


def test_compiler_is_deterministic_and_fails_closed_on_unqualified_effect(
    tmp_path: Path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    paths, probes = _compiler_inputs(project, tmp_path)
    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "out.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "different-private-name.mp4",
    )
    assert first.plan_sha256 == second.plan_sha256

    project["timeline"]["clips"][0]["effects"].append(
        {"type": "unqualified_magic", "enabled": True}
    )
    with pytest.raises(VmeFfmpegCompileError, match="unqualified_magic"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "out.mp4",
        )


def _static_effect_project(tmp_path: Path, effect: dict):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(
        store, _production(store, transition="cut")
    )["project"]
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = [effect]
    paths, probes = _compiler_inputs(project, tmp_path)
    return project, paths, probes


def _key_color_project(tmp_path: Path, effect: dict):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["keyframes"] = []
    visual["intro"] = {"type": "cut"}
    visual["outro"] = {"type": "cut"}
    project["timeline"]["intro"] = {"type": "cut"}
    project["timeline"]["outro"] = {"type": "cut"}
    return project, paths, probes


@pytest.mark.parametrize("mode", ["white", "black", "color", "invert"])
def test_cyclic_light_flash_modes_reach_project_render_plan(tmp_path: Path, mode: str):
    project, paths, probes = _static_effect_project(tmp_path, {
        "type": "light_flash", "flash_mode": mode, "rate": 2,
        "duty": 0.25, "phase": 0.1, "decay": 0.5,
        "brightness": 0.4, "flash_color": "#ff0000", "color_mix": 0.6,
        "_beat_strength_expr": "UNTRUSTED(t)", "enable": "UNTRUSTED(t)",
    })
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes, output_path=tmp_path / "flash.mp4",
    )
    graph = plan.filter_complex
    assert "UNTRUSTED" not in graph
    assert "mod(t*2.000+0.100" in graph
    if mode == "invert":
        assert "negate=enable=" in graph
    else:
        assert ("-0.400*" if mode == "black" else "0.400*") in graph
        assert ("colorize=hue=0.000:saturation=1.000:lightness=0.500:mix=0.600" in graph) == (mode == "color")


def test_cyclic_light_flash_is_inert_when_disabled_or_zero(tmp_path: Path):
    for effect in ({"type": "light_flash", "enabled": False}, {"type": "light_flash", "strength": 0}):
        project, paths, probes = _static_effect_project(tmp_path, effect)
        plan = compile_vme_ffmpeg_plan(
            project, source_paths=paths, probes=probes, output_path=tmp_path / "inert.mp4",
        )
        assert "mod(t*" not in plan.filter_complex


def test_cyclic_light_flash_bounds_values_and_rejects_caller_grammar(tmp_path: Path):
    project, paths, probes = _static_effect_project(tmp_path, {
        "type": "light_flash", "flash_mode": "invert';evil", "rate": 999,
        "duty": -5, "phase": 999, "decay": -1, "brightness": "evil(t)",
    })
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes, output_path=tmp_path / "bounded.mp4",
    )
    assert "evil" not in plan.filter_complex
    assert "mod(t*30.000+1.000" in plan.filter_complex
    assert "0.020)" in plan.filter_complex
    assert "0.450*(1-0.000*" in plan.filter_complex


def test_static_transparent_key_color_compiles_exact_donor_grammar_and_order(
    tmp_path: Path,
):
    project, paths, probes = _key_color_project(
        tmp_path,
        {
            "type": "key_color",
            "enabled": True,
            "strength": 1.0,
            "key_mode": "transparent",
            "color": "#aBcDeF",
            "similarity": -4.0,
            "blend": 9.0,
            "spill_suppression": 0.0,
        },
    )

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    token = "format=rgba,colorkey=0xABCDEF:0.010:1.000"
    assert first.filter_complex.count(token) == 1
    assert first.plan_sha256 == second.plan_sha256
    assert "key_color" in vme_ffmpeg_compiler_capabilities()["effect_types"]


def test_static_transparent_key_color_uses_donor_defaults_and_track_order(
    tmp_path: Path,
):
    project, paths, probes = _key_color_project(tmp_path, {"type": "key_color"})
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [{"type": "sepia"}]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "track-key.mp4",
    )

    key_token = "format=rgba,colorkey=0x00FF00:0.250:0.050"
    sepia_token = "colorchannelmixer=.393:.769:.189"
    assert key_token in plan.filter_complex
    assert sepia_token in plan.filter_complex
    assert plan.filter_complex.index(sepia_token) < plan.filter_complex.index(key_token)

    visual["track_effects"] = [{"type": "key_color"}]
    visual["effects"] = []
    inherited = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inherited-key.mp4",
    )
    assert inherited.filter_complex.count(key_token) == 1


def test_disabled_static_key_color_is_inert_even_when_unqualified(tmp_path: Path):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "key_color",
            "enabled": False,
            "key_mode": "matte",
            "caller_expression": "evil(t)",
        },
    )

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "disabled.mp4",
    )

    assert "colorkey=" not in plan.filter_complex
    assert "evil(t)" not in plan.filter_complex


@pytest.mark.parametrize(
    ("effect", "message"),
    [
        ({"type": "key_color", "key_mode": "inverse"}, "key_mode"),
        ({"type": "key_color", "color": "green"}, "six-digit"),
        ({"type": "key_color", "color": "#00ff00:evil"}, "six-digit"),
        ({"type": "key_color", "strength": 0.5}, "canonical value 1"),
        ({"type": "key_color", "similarity": "evil(t)"}, "finite numeric"),
        ({"type": "key_color", "blend": float("nan")}, "finite numeric"),
        ({"type": "key_color", "_beat_enable_expr": "evil(t)"}, "not qualified"),
        ({"type": "key_color", "keyframes": []}, "not qualified"),
    ],
)
def test_static_transparent_key_color_rejects_unqualified_parameters(
    tmp_path: Path,
    effect: dict,
    message: str,
):
    project, paths, probes = _key_color_project(tmp_path, effect)

    with pytest.raises(VmeFfmpegCompileError, match=message):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "rejected.mp4",
        )


def test_static_transparent_key_color_supports_transitions_and_rejects_later_effects(
    tmp_path: Path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = [{"type": "key_color"}]
    visual["keyframes"] = []
    visual["intro"] = {"type": "cut"}
    visual["outro"] = {"type": "cut"}
    project["timeline"]["intro"] = {"type": "cut"}
    project["timeline"]["outro"] = {"type": "cut"}
    paths, probes = _compiler_inputs(project, tmp_path)

    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes,
        output_path=tmp_path / "transition.mp4",
    )
    assert plan.transition_count == 1
    assert "premultiply=inplace=1:planes=7" in plan.filter_complex

    project, paths, probes = _key_color_project(tmp_path, {"type": "key_color"})
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"].append({"type": "sepia"})
    with pytest.raises(VmeFfmpegCompileError, match="final enabled"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "later-effect.mp4",
        )


def test_static_cinematic_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "cinematic", "strength": 2.0},
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "cinematic",
            "strength": 1.0,
            "contrast": 1.4,
            "saturation": 0.75,
            "brightness": -0.08,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "eq=contrast=1.400:saturation=0.750:brightness=-0.080"
    clip = "eq=contrast=1.320:saturation=0.720:brightness=-0.050"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "cinematic" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "cinematic"},
            "eq=contrast=1.160:saturation=0.860:brightness=-0.025",
        ),
        (
            {"type": "cinematic", "strength": 0.0},
            "eq=contrast=1.000:saturation=1.000:brightness=-0.000",
        ),
        (
            {
                "type": "cinematic",
                "strength": 0.0,
                "contrast": 2.0,
                "saturation": 3.0,
                "brightness": 0.2,
            },
            "eq=contrast=2.000:saturation=3.000:brightness=0.200",
        ),
        (
            {
                "type": "cinematic",
                "strength": 2.0,
                "contrast": "nan",
                "saturation": "inf",
                "brightness": "evil(t)",
                "expression": "evil(t)",
                "enable": "evil(t)",
                "preset": "evil(t)",
                "keyframes": "evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            "eq=contrast=1.160:saturation=0.860:brightness=-0.025",
        ),
        (
            {
                "type": "cinematic",
                "contrast": 99,
                "saturation": -99,
                "brightness": 99,
            },
            "eq=contrast=3.000:saturation=0.000:brightness=0.300",
        ),
    ],
)
def test_static_cinematic_preserves_defaults_overrides_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-cinematic.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


def test_static_cinematic_enabled_false_skips(tmp_path: Path):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "cinematic", "enabled": False, "strength": 2.0},
    )

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "disabled-cinematic.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "film_warm"},
            "eq=contrast=1.080:saturation=0.960,colorbalance=rs=0.060:bs=-0.042",
        ),
        (
            {"type": "film_cool"},
            "eq=contrast=1.080:saturation=0.950,colorbalance=rs=-0.042:bs=0.060",
        ),
        (
            {"type": "film_warm", "strength": 0.0},
            "eq=contrast=1.000:saturation=1.000,colorbalance=rs=0.060:bs=-0.042",
        ),
        (
            {
                "type": "film_cool",
                "strength": 2.0,
                "contrast": 1.5,
                "saturation": 0.75,
                "temperature_shift": 0.25,
            },
            "eq=contrast=1.500:saturation=0.750,colorbalance=rs=0.018:bs=-0.025",
        ),
        (
            {
                "type": "film_warm",
                "strength": 2.0,
                "contrast": "evil(t)",
                "saturation": "nan",
                "temperature_shift": "inf",
                "enable": "evil(t)",
            },
            "eq=contrast=1.080:saturation=0.960,colorbalance=rs=0.060:bs=-0.042",
        ),
    ],
)
def test_static_film_looks_preserve_donor_formulas_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "film-look.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert {"film_warm", "film_cool"} <= set(
        vme_ffmpeg_compiler_capabilities()["effect_types"]
    )


def test_static_matte_preserves_order_preset_vector_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "matte", "strength": 2.0},
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "matte",
            "strength": 0.9,
            "contrast": 0.86,
            "saturation": 0.88,
            "brightness": 0.05,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "eq=contrast=0.860:saturation=0.880:brightness=0.050"
    clip = "eq=contrast=0.800:saturation=0.840:brightness=0.080"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "matte" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "matte"},
            "eq=contrast=0.900:saturation=0.920:brightness=0.040",
        ),
        (
            {"type": "matte", "strength": 0.0},
            "eq=contrast=1.000:saturation=1.000:brightness=0.000",
        ),
        (
            {
                "type": "matte",
                "strength": 2.0,
                "contrast": "nan",
                "saturation": "inf",
                "brightness": "evil(t)",
                "expression": "evil(t)",
                "enable": "evil(t)",
                "preset": "evil(t)",
                "keyframes": "evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            "eq=contrast=0.900:saturation=0.920:brightness=0.040",
        ),
        (
            {
                "type": "matte",
                "strength": 0.0,
                "contrast": 0.82,
                "saturation": 0.70,
                "brightness": 0.08,
            },
            "eq=contrast=0.820:saturation=0.700:brightness=0.080",
        ),
        (
            {
                "type": "matte",
                "contrast": 99,
                "saturation": -99,
                "brightness": 99,
            },
            "eq=contrast=3.000:saturation=0.000:brightness=0.300",
        ),
    ],
)
def test_static_matte_preserves_defaults_overrides_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-matte.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


def test_static_matte_enabled_false_skips(tmp_path: Path):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "matte", "enabled": False, "strength": 2.0},
    )

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "disabled-matte.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_vme_production_cinematic_look_reaches_compiler_with_donor_formula(
    tmp_path: Path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    visual = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["id"] == "shot-01"
    )
    assert visual["effects"][0] == {
        "type": "cinematic",
        "enabled": True,
        "strength": 0.62,
    }
    paths, probes = _compiler_inputs(project, tmp_path)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "production-cinematic.mp4",
    )

    expected = "eq=contrast=1.099:saturation=0.913:brightness=-0.015"
    assert plan.filter_complex.count(expected) == 1


def test_static_vignette_preserves_order_donor_sample_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(tmp_path, {"type": "vignette"})
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "vignette",
            "strength": 1.0,
            "vignette_mode": "light",
            "vignette_color": "#3366ff",
            "color_mix": 0.2,
            "angle": 0.72,
            "center_x": 0.35,
            "center_y": 0.6,
            "intensity": 1.4,
            "_beat_enable_expr": "evil(t)",
            "_beat_strength_expr": "evil(t)",
            "enable": "evil(t)",
            "expression": "evil(t)",
            "keyframes": "evil(t)",
            "preset": "evil(t)",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = (
        "vignette=angle=0.720:eval=frame:mode=backward:"
        "x0=w*0.350:y0=h*0.600"
    )
    color = (
        "colorize=hue=225.000:saturation=1.000:"
        "lightness=0.600:mix=0.200"
    )
    clip = (
        "vignette=angle=0.800:eval=frame:mode=forward:"
        "x0=w*0.500:y0=h*0.500"
    )
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(color) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(color)
    assert first.filter_complex.index(color) < first.filter_complex.index(clip)
    assert "evil(t)" not in first.filter_complex
    assert all("evil(t)" not in argument for argument in first.arguments)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "vignette" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {
                "type": "vignette",
                "strength": 0.5,
                "vignette_mode": "spotlight",
                "intensity": 2.0,
            },
            "vignette=angle=0.560:eval=frame:mode=forward:"
            "x0=w*0.500:y0=h*0.500",
        ),
        (
            {
                "type": "vignette",
                "strength": 0.5,
                "vignette_mode": "spotlight",
                "intensity": 2.0,
                "angle": "nan",
            },
            "vignette=angle=0.800:eval=frame:mode=forward:"
            "x0=w*0.500:y0=h*0.500",
        ),
        (
            {
                "type": "vignette",
                "strength": 0.2,
                "vignette_mode": "spotlight",
                "intensity": 2.0,
                "angle": 0.72,
            },
            "vignette=angle=0.720:eval=frame:mode=forward:"
            "x0=w*0.500:y0=h*0.500",
        ),
        (
            {
                "type": "vignette",
                "strength": 1.0,
                "vignette_mode": "evil",
                "intensity": "inf",
                "angle": 99,
                "center_x": -9,
                "center_y": 9,
            },
            "vignette=angle=1.250:eval=frame:mode=forward:"
            "x0=w*0.000:y0=h*1.000",
        ),
        (
            {
                "type": "vignette",
                "strength": 2.0,
                "vignette_mode": "spotlight",
                "intensity": 2.0,
            },
            "vignette=angle=0.350:eval=frame:mode=forward:"
            "x0=w*0.500:y0=h*0.500",
        ),
        (
            {
                "type": "vignette",
                "strength": "nan",
                "vignette_mode": "light",
            },
            "vignette=angle=0.800:eval=frame:mode=backward:"
            "x0=w*0.500:y0=h*0.500",
        ),
    ],
)
def test_static_vignette_preserves_defaults_clamps_and_angle_distinctions(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "bounded-vignette.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "colorize=" not in plan.filter_complex


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {
                "type": "vignette",
                "strength": 0.0,
                "color_mix": 0.2,
                "vignette_color": "#3366ff",
            },
            "colorize=hue=225.000:saturation=1.000:"
            "lightness=0.600:mix=0.200",
        ),
        (
            {
                "type": "vignette",
                "strength": 0.0,
                "color_mix": 9,
                "vignette_color": "not-a-color",
            },
            "colorize=hue=0.000:saturation=0.000:"
            "lightness=0.000:mix=1.000",
        ),
    ],
)
def test_static_vignette_color_mix_is_strength_independent_and_closed(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "color-vignette.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )
    assert plan.filter_complex.count("vignette=angle=") == baseline.filter_complex.count(
        "vignette=angle="
    )


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "vignette", "strength": 0.0},
        {"type": "vignette", "strength": 0.0, "color_mix": "nan"},
        {
            "type": "vignette",
            "enabled": False,
            "strength": 1.0,
            "color_mix": 1.0,
        },
    ],
)
def test_static_vignette_disabled_or_inactive_gates_emit_nothing(
    tmp_path: Path,
    effect: dict,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-vignette.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_saturate_preserves_order_donor_sample_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "saturate", "strength": 0.0},
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "saturate",
            "strength": 1.0,
            "saturation": 2.2,
            "_beat_enable_expr": "evil(t)",
            "_beat_strength_expr": "evil(t)",
            "enable": "evil(t)",
            "expression": "evil(t)",
            "keyframes": "evil(t)",
            "preset": "evil(t)",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "eq=saturation=2.200"
    clip = "eq=saturation=1.000"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert "evil(t)" not in first.filter_complex
    assert all("evil(t)" not in argument for argument in first.arguments)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "saturate" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        ({"type": "saturate"}, "eq=saturation=2.000"),
        ({"type": "saturate", "strength": 0.0}, "eq=saturation=1.000"),
        ({"type": "saturate", "strength": 2.0}, "eq=saturation=3.000"),
        ({"type": "saturate", "strength": "nan"}, "eq=saturation=2.000"),
        (
            {"type": "saturate", "strength": 0.0, "saturation": "invalid"},
            "eq=saturation=2.000",
        ),
        (
            {"type": "saturate", "strength": 2.0, "saturation": "nan"},
            "eq=saturation=2.000",
        ),
        (
            {"type": "saturate", "strength": 2.0, "saturation": 0.0},
            "eq=saturation=0.000",
        ),
        (
            {"type": "saturate", "strength": 0.0, "saturation": 99},
            "eq=saturation=4.000",
        ),
    ],
)
def test_static_saturate_preserves_omitted_invalid_and_explicit_semantics(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "bounded-saturate.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1


def test_static_saturate_disabled_skips_without_an_inert_strength_rule(
    tmp_path: Path,
):
    effect = {
        "type": "saturate",
        "enabled": False,
        "strength": 0.0,
        "saturation": 4.0,
    }
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "disabled-saturate.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_temperature_preserves_order_donor_sample_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "temperature", "strength": 0.0},
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "temperature",
            "strength": 1.0,
            "temperature_shift": 0.8,
            "tint": -0.4,
            "_beat_enable_expr": "evil(t)",
            "_beat_strength_expr": "evil(t)",
            "enable": "evil(t)",
            "expression": "evil(t)",
            "keyframes": "evil(t)",
            "preset": "evil(t)",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "colorbalance=rs=0.080:bs=-0.080:gs=-0.032:gm=-0.020"
    clip = "colorbalance=rs=-0.100:bs=0.100:gs=0.000:gm=0.000"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert "evil(t)" not in first.filter_complex
    assert all("evil(t)" not in argument for argument in first.arguments)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "temperature" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "temperature"},
            "colorbalance=rs=0.000:bs=-0.000:gs=0.000:gm=0.000",
        ),
        (
            {"type": "temperature", "strength": 0.0},
            "colorbalance=rs=-0.100:bs=0.100:gs=0.000:gm=0.000",
        ),
        (
            {"type": "temperature", "strength": 2.0},
            "colorbalance=rs=0.100:bs=-0.100:gs=0.000:gm=0.000",
        ),
        (
            {"type": "temperature", "strength": "nan"},
            "colorbalance=rs=0.000:bs=-0.000:gs=0.000:gm=0.000",
        ),
        (
            {
                "type": "temperature",
                "strength": 0.0,
                "temperature_shift": "invalid",
            },
            "colorbalance=rs=0.000:bs=-0.000:gs=0.000:gm=0.000",
        ),
        (
            {
                "type": "temperature",
                "strength": 2.0,
                "temperature_shift": "nan",
                "tint": "inf",
            },
            "colorbalance=rs=0.000:bs=-0.000:gs=0.000:gm=0.000",
        ),
        (
            {
                "type": "temperature",
                "temperature_shift": 99,
                "tint": -99,
            },
            "colorbalance=rs=0.100:bs=-0.100:gs=-0.080:gm=-0.050",
        ),
        (
            {
                "type": "temperature",
                "strength": 2.0,
                "temperature_shift": -0.25,
                "tint": 0.5,
            },
            "colorbalance=rs=-0.025:bs=0.025:gs=0.040:gm=0.025",
        ),
    ],
)
def test_static_temperature_preserves_omitted_invalid_and_explicit_semantics(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "bounded-temperature.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1


def test_static_temperature_disabled_skips_without_an_inert_strength_rule(
    tmp_path: Path,
):
    effect = {
        "type": "temperature",
        "enabled": False,
        "strength": 0.0,
        "temperature_shift": 1.0,
        "tint": 1.0,
    }
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "disabled-temperature.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_brightness_contrast_preserves_order_sample_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "brightness_contrast", "strength": 0.0},
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "brightness_contrast",
            "strength": 1.0,
            "brightness": 0.3,
            "contrast": 1.8,
            "_beat_enable_expr": "evil(t)",
            "_beat_strength_expr": "evil(t)",
            "enable": "evil(t)",
            "expression": "evil(t)",
            "keyframes": "evil(t)",
            "preset": "evil(t)",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "eq=brightness=0.300:contrast=1.800"
    clip = "eq=brightness=-0.180:contrast=0.550"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert "evil(t)" not in first.filter_complex
    assert all("evil(t)" not in argument for argument in first.arguments)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "brightness_contrast" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "brightness_contrast"},
            "eq=brightness=0.000:contrast=1.000",
        ),
        (
            {"type": "brightness_contrast", "strength": 0.0},
            "eq=brightness=-0.180:contrast=0.550",
        ),
        (
            {"type": "brightness_contrast", "strength": 2.0},
            "eq=brightness=0.180:contrast=1.450",
        ),
        (
            {"type": "brightness_contrast", "strength": "nan"},
            "eq=brightness=0.000:contrast=1.000",
        ),
        (
            {
                "type": "brightness_contrast",
                "strength": 0.0,
                "brightness": "invalid",
            },
            "eq=brightness=0.000:contrast=0.550",
        ),
        (
            {
                "type": "brightness_contrast",
                "strength": 2.0,
                "brightness": "nan",
                "contrast": "inf",
            },
            "eq=brightness=0.000:contrast=1.000",
        ),
        (
            {
                "type": "brightness_contrast",
                "brightness": 99,
                "contrast": -99,
            },
            "eq=brightness=0.600:contrast=0.100",
        ),
        (
            {
                "type": "brightness_contrast",
                "strength": 0.0,
                "brightness": -0.25,
                "contrast": 2.2,
            },
            "eq=brightness=-0.250:contrast=2.200",
        ),
    ],
)
def test_static_brightness_contrast_preserves_field_presence_and_bounds(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "bounded-brightness-contrast.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1


def test_static_brightness_contrast_disabled_skips_without_strength_inertness(
    tmp_path: Path,
):
    effect = {
        "type": "brightness_contrast",
        "enabled": False,
        "strength": 0.0,
        "brightness": 0.6,
        "contrast": 3.0,
    }
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "disabled-brightness-contrast.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_chromatic_aberration_preserves_order_sample_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "chromatic_aberration",
            "strength": 1.0,
            "offset": 10,
            "angle": 0,
            "red_scale": 1.5,
            "blue_scale": 0.5,
            "edge_wrap": 1,
            "jitter": 0.35,
            "jitter_rate": 11,
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "chromatic_aberration",
            "strength": 1.0,
            "offset": 11,
            "angle": 45,
            "edge_wrap": 1,
            "_beat_enable_expr": "evil(t)",
            "_beat_strength_expr": "evil(t)",
            "_beat_generated": True,
            "enable": "evil(t)",
            "expression": "evil(t)",
            "keyframes": "evil(t)",
            "preset": "evil(t)",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "format=rgba,rgbashift=rh=8:rv=8:bh=-8:bv=-8:edge=wrap"
    clip = (
        "format=rgba,rgbashift=rh=15:rv=0:bh=-5:bv=0:edge=wrap:"
        "enable='gt(lt(mod(t*11.000\\,1)\\,0.350)\\,0.025)'"
    )
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert "evil(t)" not in first.filter_complex
    assert "geq=" not in first.filter_complex
    assert all("evil(t)" not in argument for argument in first.arguments)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "chromatic_aberration" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_chromatic_strength_offset_and_angle_curves_render_with_wrap_and_jitter(
    tmp_path: Path,
):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    store = ProductArtifactStore(tmp_path / "artifacts")
    pixels = bytes(channel for y in range(32) for x in range(32)
                   for channel in (255 if x < 16 else 0, 255 if y < 16 else 0,
                                   255 if x >= 16 else 0))
    image = store.put_bytes(b"P6\n32 32\n255\n" + pixels,
                            media_type="image/x-portable-pixmap", producer="chromatic-test")
    project = empty_vme_project()
    project["output"].update(width=32, height=32, fps=2, threads=1)
    project["media_bin"] = [{"media_id": "checker", "artifact_id": image.artifact_id,
                              "sha256": image.sha256, "size_bytes": image.size_bytes,
                              "media_type": image.media_type}]
    project["timeline"]["clips"] = [{
        "id": "chromatic", "type": "image", "track": 0, "media_id": "checker",
        "timeline_start": 0, "duration": 2,
        "effects": [{"type": "chromatic_aberration", "effect_id": "split",
                     "strength": 1, "offset": 8, "edge_wrap": 1,
                     "jitter": 0.4, "jitter_rate": 1}],
        "keyframes": [
            {"property": f"chromatic_aberration.{parameter}", "effect_id": "split",
             "points": [{"time": 0, "value": first, "ease": "hold"},
                        {"time": 1, "value": second, "ease": "hold"}]}
            for parameter, first, second in (("strength", 0, 1),
                                             ("offset", 0, 8), ("angle", 0, 90))
        ],
    }]
    output = tmp_path / "animated-chromatic.mp4"
    plan = compile_vme_ffmpeg_plan(
        project, source_paths={"checker": store.root / image.relative_path},
        probes={"checker": VmeMediaProbe(image.artifact_id, True, False, 32, 32,
                                          None, None)},
        output_path=output, ffmpeg_executable=ffmpeg,
    )
    assert "geq=" in plan.filter_complex
    assert "rgbashift" not in plan.filter_complex
    completed = subprocess.run(plan.arguments, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr[-2000:]
    decoded = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(output),
         "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    frame_bytes = 32 * 32 * 3
    assert len(decoded) == 4 * frame_bytes
    frames = [decoded[index * frame_bytes:(index + 1) * frame_bytes]
              for index in range(4)]
    # At one second the curve shifts the channels; at 1.5 seconds the jitter
    # gate removes the shift without altering the saved effect or input image.
    assert sum(abs(a - b) for a, b in zip(frames[2], frames[3])) > 5_000
    assert sum(abs(a - b) for a, b in zip(frames[0], frames[3])) < 8_000


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
@pytest.mark.parametrize("effect", [
    {"type": "strobe", "rate": 2, "duty": 0.4},
    {"type": "zoom_blur", "zoom": 0.3, "radius": 8},
    {"type": "camera_push_in"},
    {"type": "camera_push_out"},
    {"type": "camera_shake", "amplitude": 8},
    {"type": "glow", "glow_radius": 8},
])
def test_donor_strength_curves_change_effect_frames(
    tmp_path: Path, effect: dict,
):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    store = ProductArtifactStore(tmp_path / "artifacts")
    pixels = bytes(channel for y in range(32) for x in range(32)
                   for channel in (255 if x < 16 else 0, 255 if y < 16 else 0,
                                   255 if x >= 16 else 0))
    image = store.put_bytes(b"P6\n32 32\n255\n" + pixels,
                            media_type="image/x-portable-pixmap", producer="strength-test")
    project = empty_vme_project()
    project["output"].update(width=32, height=32, fps=2, threads=1)
    project["media_bin"] = [{"media_id": "checker", "artifact_id": image.artifact_id,
                              "sha256": image.sha256, "size_bytes": image.size_bytes,
                              "media_type": image.media_type}]
    project["timeline"]["clips"] = [{
        "id": "animated", "type": "image", "track": 0, "media_id": "checker",
        "timeline_start": 0, "duration": 2,
        "effects": [{**effect, "effect_id": "animated", "strength": 1}],
        "keyframes": [{"property": f"{effect['type']}.strength", "effect_id": "animated",
                       "points": [{"time": 0, "value": 0, "ease": "hold"},
                                  {"time": 1, "value": 1, "ease": "hold"}]}],
    }]
    output = tmp_path / "strength.mp4"
    plan = compile_vme_ffmpeg_plan(
        project, source_paths={"checker": store.root / image.relative_path},
        probes={"checker": VmeMediaProbe(image.artifact_id, True, False, 32, 32,
                                          None, None)},
        output_path=output, ffmpeg_executable=ffmpeg,
    )
    completed = subprocess.run(plan.arguments, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr[-2000:]
    decoded = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(output),
         "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    frame_bytes = 32 * 32 * 3
    assert len(decoded) == 4 * frame_bytes
    first, second, _third, last = [
        decoded[index * frame_bytes:(index + 1) * frame_bytes]
        for index in range(4)
    ]
    assert sum(abs(a - b) for a, b in zip(first, second)) < 8_000
    minimum_change = 2_000 if effect["type"] in {"camera_push_in", "camera_push_out"} else 5_000
    assert sum(abs(a - b) for a, b in zip(first, last)) > minimum_change


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
@pytest.mark.parametrize("effect", [
    {"type": "blur", "radius": 5},
    {"type": "grain", "noise": 20},
    {"type": "pixelate", "pixel_size": 16},
    {"type": "glitch", "rate": 1, "line_tears": 1},
    {"type": "vhs_damage"},
    {"type": "rgb_jitter", "jitter_rate": 1, "burst_width": 0.8},
])
def test_donor_effect_strength_gate_renders_idle_then_active(
    tmp_path: Path, effect: dict,
):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    store = ProductArtifactStore(tmp_path / "artifacts")
    pixels = bytes(channel for y in range(32) for x in range(32)
                   for channel in ((x * 37 + y * 19) % 256,
                                   (x * 11 + y * 53) % 256,
                                   (x * 47 + y * 7) % 256))
    image = store.put_bytes(b"P6\n32 32\n255\n" + pixels,
                            media_type="image/x-portable-pixmap", producer="gate-test")
    project = empty_vme_project()
    project["output"].update(width=32, height=32, fps=2, threads=1)
    project["media_bin"] = [{"media_id": "pattern", "artifact_id": image.artifact_id,
                              "sha256": image.sha256, "size_bytes": image.size_bytes,
                              "media_type": image.media_type}]
    project["timeline"]["clips"] = [{
        "id": "animated", "type": "image", "track": 0, "media_id": "pattern",
        "timeline_start": 0, "duration": 2,
        "effects": [{**effect, "effect_id": "animated", "strength": 1}],
        "keyframes": [{"property": f"{effect['type']}.strength", "effect_id": "animated",
                       "points": [{"time": 0, "value": 0, "ease": "hold"},
                                  {"time": 1, "value": 1, "ease": "hold"}]}],
    }]
    plan = compile_vme_ffmpeg_plan(
        project, source_paths={"pattern": store.root / image.relative_path},
        probes={"pattern": VmeMediaProbe(image.artifact_id, True, False, 32, 32,
                                          None, None)},
        output_path=tmp_path / "gate.mp4", ffmpeg_executable=ffmpeg,
    )
    completed = subprocess.run(plan.arguments, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr[-2000:]
    decoded = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i",
         str(tmp_path / "gate.mp4"), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    frame_bytes = 32 * 32 * 3
    assert len(decoded) == 4 * frame_bytes
    frames = [decoded[index * frame_bytes:(index + 1) * frame_bytes]
              for index in range(4)]
    assert sum(abs(a - b) for a, b in zip(frames[0], frames[1])) < 8_000
    assert sum(abs(a - b) for a, b in zip(frames[0], frames[3])) > 5_000


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "chromatic_aberration"},
            "format=rgba,rgbashift=rh=8:rv=0:bh=-8:bv=0:edge=smear",
        ),
        (
            {
                "type": "chromatic_aberration",
                "strength": "nan",
                "offset": "invalid",
                "angle": "inf",
                "red_scale": "invalid",
                "blue_scale": "nan",
                "edge_wrap": "inf",
                "jitter": "nan",
                "jitter_rate": "evil(t)",
                "_beat_enable_expr": "evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            "format=rgba,rgbashift=rh=8:rv=0:bh=-8:bv=0:edge=smear",
        ),
        (
            {
                "type": "chromatic_aberration",
                "strength": 2.0,
                "offset": 99,
                "angle": 90,
                "red_scale": 99,
                "blue_scale": 99,
                "edge_wrap": 99,
            },
            "format=rgba,rgbashift=rh=0:rv=128:bh=0:bv=-128:edge=wrap",
        ),
        (
            {
                "type": "chromatic_aberration",
                "offset": 2.5,
                "angle": 0,
            },
            "format=rgba,rgbashift=rh=2:rv=0:bh=-2:bv=0:edge=smear",
        ),
        (
            {
                "type": "chromatic_aberration",
                "offset": 8,
                "angle": -180,
            },
            "format=rgba,rgbashift=rh=-8:rv=0:bh=8:bv=0:edge=smear",
        ),
        (
            {
                "type": "chromatic_aberration",
                "offset": 8,
                "red_scale": 0,
                "blue_scale": 0,
                "edge_wrap": 0.5,
            },
            "format=rgba,rgbashift=rh=0:rv=0:bh=0:bv=0:edge=wrap",
        ),
        (
            {
                "type": "chromatic_aberration",
                "offset": 8,
                "edge_wrap": 0.499,
                "jitter": 0.001,
            },
            "format=rgba,rgbashift=rh=8:rv=0:bh=-8:bv=0:edge=smear",
        ),
        (
            {
                "type": "chromatic_aberration",
                "offset": 8,
                "jitter": 0.0011,
                "jitter_rate": -99,
            },
            "format=rgba,rgbashift=rh=8:rv=0:bh=-8:bv=0:edge=smear:"
            "enable='gt(lt(mod(t*1.000\\,1)\\,0.020)\\,0.025)'",
        ),
        (
            {
                "type": "chromatic_aberration",
                "offset": 8,
                "jitter": 99,
                "jitter_rate": 99,
            },
            "format=rgba,rgbashift=rh=8:rv=0:bh=-8:bv=0:edge=smear:"
            "enable='gt(lt(mod(t*30.000\\,1)\\,1.000)\\,0.025)'",
        ),
    ],
)
def test_static_chromatic_aberration_preserves_bounds_rounding_and_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "bounded-chromatic-aberration.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert "geq=" not in plan.filter_complex


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "chromatic_aberration", "strength": 0.0},
        {"type": "chromatic_aberration", "offset": 0.0, "jitter": 1.0},
        {
            "type": "chromatic_aberration",
            "enabled": False,
            "offset": 48,
            "jitter": 1.0,
        },
    ],
)
def test_static_chromatic_aberration_disabled_or_zero_shift_is_inert(
    tmp_path: Path,
    effect: dict,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-chromatic-aberration.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_blur_preserves_order_donor_sample_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(tmp_path, {"type": "blur"})
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "blur",
            "strength": 1.0,
            "radius": 6,
            "passes": 2,
            "blur_mode": "directional",
            "angle": 30,
            "_beat_enable_expr": "evil(t)",
            "_beat_strength_expr": "evil(t)",
            "enable": "evil(t)",
            "expression": "evil(t)",
            "keyframes": "evil(t)",
            "preset": "evil(t)",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "dblur=angle=30.000:radius=6.000"
    clip = "boxblur=5:1"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert "evil(t)" not in first.filter_complex
    assert all("evil(t)" not in argument for argument in first.arguments)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "blur" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter", "forbidden_filters"),
    [
        (
            {"type": "blur"},
            "boxblur=5:1",
            ("gblur=", "dblur="),
        ),
        (
            {
                "type": "blur",
                "strength": "nan",
                "radius": "inf",
                "passes": "evil(t)",
                "blur_mode": "evil",
                "angle": "evil(t)",
                "center_x": "nan",
                "center_y": "inf",
                "_beat_enable_expr": "evil(t)",
                "_beat_strength_expr": "evil(t)",
                "enable": "evil(t)",
                "expression": "evil(t)",
                "keyframes": "evil(t)",
                "preset": "evil(t)",
            },
            "boxblur=5:1",
            ("gblur=", "dblur=", "evil(t)"),
        ),
        (
            {
                "type": "blur",
                "strength": 2.0,
                "radius": 99,
                "passes": 99,
                "blur_mode": "gaussian",
            },
            "gblur=sigma=14.400:steps=3",
            ("boxblur=", "dblur="),
        ),
        (
            {
                "type": "blur",
                "radius": 2.5,
                "passes": 2.5,
                "blur_mode": "box",
            },
            "boxblur=2:2",
            ("gblur=", "dblur="),
        ),
        (
            {
                "type": "blur",
                "radius": 6,
                "passes": 3,
                "blur_mode": "zoom",
                "angle": 123,
                "center_x": 0.5,
                "center_y": 0.5,
            },
            "dblur=angle=123.000:radius=6.000",
            ("boxblur=", "gblur=", "steps=3"),
        ),
        (
            {
                "type": "blur",
                "radius": 6,
                "blur_mode": "zoom",
                "angle": 123,
                "center_x": 1.0,
                "center_y": 0.5,
            },
            "dblur=angle=0.000:radius=6.000",
            ("boxblur=", "gblur="),
        ),
        (
            {
                "type": "blur",
                "radius": 6,
                "blur_mode": "radial",
                "angle": 123,
                "center_x": 0.5,
                "center_y": 0.0,
            },
            "dblur=angle=270.000:radius=6.000",
            ("boxblur=", "gblur="),
        ),
        (
            {
                "type": "blur",
                "radius": 6,
                "blur_mode": "radial",
                "angle": 999,
                "center_x": "nan",
                "center_y": "inf",
            },
            "dblur=angle=360.000:radius=6.000",
            ("boxblur=", "gblur="),
        ),
    ],
)
def test_static_blur_preserves_modes_defaults_clamps_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
    forbidden_filters: tuple[str, ...],
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-blur.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    for forbidden in forbidden_filters:
        assert forbidden not in plan.filter_complex
        assert all(forbidden not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "blur", "strength": 0.0, "radius": 32},
        {"type": "blur", "strength": 0.5, "radius": 1.0},
        {"type": "blur", "strength": 2.0, "radius": 0.0},
        {
            "type": "blur",
            "enabled": False,
            "strength": 2.0,
            "radius": 32,
            "blur_mode": "gaussian",
        },
    ],
)
def test_static_blur_disabled_or_zero_effective_radius_is_inert(
    tmp_path: Path,
    effect: dict,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-blur.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_scanlines_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "scanlines", "strength": 2.0},
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "scanlines",
            "strength": 1.0,
            "spacing": 6,
            "line_opacity": 0.3,
            "thickness": 2,
            "scroll_speed": 12,
            "flicker": 0.4,
            "rgb_split": 2,
            "_beat_enable_expr": "evil(t)",
            "enable": "evil(t)",
            "expression": "evil(t)",
            "keyframes": "evil(t)",
            "preset": "evil(t)",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    flicker = "(gt(1-0.400+0.400*sin(t*47.31)\\,0.18))"
    track = "format=gbrap,geq="
    assert "(Y-T*12.000)" in first.filter_complex
    assert f"rgbashift=rh=2:bh=-2:edge=smear:enable='{flicker}'" in first.filter_complex
    clip = (
        "drawgrid=x=0:y=0:width=iw:height=4:"
        "thickness=1:color=black@0.320"
    )
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert "evil(t)" not in first.filter_complex
    assert all("evil(t)" not in argument for argument in first.arguments)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "scanlines" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter", "forbidden_filters"),
    [
        (
            {"type": "scanlines"},
            "drawgrid=x=0:y=0:width=iw:height=4:thickness=1:color=black@0.160",
            ("rgbashift=", "sin(t*47.31)"),
        ),
        (
            {
                "type": "scanlines",
                "strength": 0.0,
                "spacing": 3.6,
                "line_opacity": 0.3,
                "thickness": 2.6,
                "rgb_split": 1.6,
            },
            (
                "drawgrid=x=0:y=0:width=iw:height=4:"
                "thickness=3:color=black@0.300,format=rgba,"
                "rgbashift=rh=2:bh=-2:edge=smear"
            ),
            ("sin(t*47.31)",),
        ),
        (
            {
                "type": "scanlines",
                "strength": 2.0,
                "spacing": "nan",
                "line_opacity": "evil(t)",
                "thickness": "inf",
                "scroll_speed": "nan",
                "flicker": "inf",
                "rgb_split": "nan",
                "enable": "evil(t)",
                "expression": "evil(t)",
                "keyframes": "evil(t)",
                "preset": "evil(t)",
                "_beat_enable_expr": "evil(t)",
            },
            "drawgrid=x=0:y=0:width=iw:height=4:thickness=1:color=black@0.320",
            ("rgbashift=", "sin(t*47.31)", "evil(t)"),
        ),
        (
            {
                "type": "scanlines",
                "spacing": 99,
                "line_opacity": 99,
                "thickness": 99,
                "scroll_speed": -99,
                "flicker": 99,
                "rgb_split": 99,
            },
            (
                "rgbashift=rh=16:bh=-16:edge=smear:enable='"
                "(gt(1-1.000+1.000*sin(t*47.31)\\,0.18))'"
            ),
            (),
        ),
        (
            {
                "type": "scanlines",
                "line_opacity": 0.2,
                "scroll_speed": 0.001,
                "flicker": 0.001,
                "rgb_split": 0.49,
            },
            "drawgrid=x=0:y=0:width=iw:height=4:thickness=1:color=black@0.200",
            ("rgbashift=", "sin(t*47.31)", "mod(t*"),
        ),
    ],
)
def test_static_scanlines_preserves_defaults_clamps_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
    forbidden_filters: tuple[str, ...],
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-scanlines.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    for forbidden in forbidden_filters:
        assert forbidden not in plan.filter_complex
        assert all(forbidden not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {
            "type": "scanlines",
            "line_opacity": 0.0,
            "scroll_speed": 12,
            "flicker": 0.4,
            "rgb_split": 16,
        },
        {
            "type": "scanlines",
            "enabled": False,
            "line_opacity": 0.8,
            "scroll_speed": 12,
            "flicker": 1.0,
            "rgb_split": 16,
        },
    ],
)
def test_static_scanlines_disabled_or_zero_opacity_is_inert(
    tmp_path: Path,
    effect: dict,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-scanlines.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_sharpen_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "sharpen",
            "strength": 0.0,
            "sharpness": 2.0,
            "kernel": 8,
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "sharpen",
            "strength": 1.0,
            "sharpness": 1.4,
            "kernel": 7,
            "chroma": 0.6,
            "threshold": 0.5,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "unsharp=7:7:1.085:7:7:0.390"
    clip = "unsharp=9:9:2.000:9:9:0.000"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "sharpen" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "sharpen", "strength": 0.0},
            "unsharp=5:5:0.100:5:5:0.000",
        ),
        (
            {
                "type": "sharpen",
                "strength": 0.0,
                "sharpness": 1.4,
                "kernel": 4.5,
            },
            "unsharp=5:5:1.400:5:5:0.000",
        ),
        (
            {
                "type": "sharpen",
                "strength": 2.0,
                "sharpness": "nan",
                "kernel": "evil(t)",
                "chroma": "evil(t)",
                "threshold": "inf",
                "expression": "evil(t)",
                "enable": "evil(t)",
                "preset": "evil(t)",
                "keyframes": "evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            "unsharp=5:5:1.000:5:5:0.000",
        ),
        (
            {
                "type": "sharpen",
                "sharpness": 99,
                "kernel": 99,
                "chroma": 99,
                "threshold": 99,
            },
            "unsharp=11:11:1.650:11:11:0.900",
        ),
        (
            {
                "type": "sharpen",
                "sharpness": -99,
                "kernel": -99,
                "chroma": -99,
                "threshold": 0.001,
            },
            "unsharp=3:3:0.100:3:3:0.000",
        ),
    ],
)
def test_static_sharpen_preserves_fine_controls_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-sharpen.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


def test_static_sharpen_enabled_false_skips(tmp_path: Path):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {"type": "sharpen", "enabled": False, "sharpness": 3.0},
    )

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "disabled-sharpen.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_pixelate_compiles_exact_donor_grammar_and_is_deterministic(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "pixelate",
            "enabled": True,
            "strength": 1.0,
            "pixel_size": 18,
            "mix": 1.0,
            "pixel_mode": "max",
        },
    )

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    assert first.filter_complex.count("pixelize=w=18:h=18:m=max") == 1
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "pixelate" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {
                "type": "pixelate",
                "strength": 0.5,
                "pixel_size": 21,
                "mix": 0.5,
                "pixel_mode": "min",
            },
            "pixelize=w=6:h=6:m=min",
        ),
        (
            {
                "type": "pixelate",
                "strength": 1.0,
                "pixel_size": 999,
                "mix": 99,
                "pixel_mode": "max:enable='evil(t)'",
                "_beat_enable_expr": "evil(t)",
            },
            "pixelize=w=128:h=128:m=avg",
        ),
        (
            {
                "type": "pixelate",
                "strength": 2.0,
                "pixel_size": 128,
                "mix": 1.0,
                "pixel_mode": "avg",
            },
            "pixelize=w=255:h=255:m=avg",
        ),
    ],
)
def test_static_pixelate_preserves_donor_scaling_clamps_and_closed_mode(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "pixelate.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "pixelate", "strength": 0.0, "pixel_size": 128, "mix": 1.0},
        {"type": "pixelate", "strength": 0.001, "pixel_size": 128, "mix": 1.0},
        {"type": "pixelate", "strength": 1.0, "pixel_size": 1, "mix": 1.0},
        {"type": "pixelate", "strength": 1.0, "pixel_size": 128, "mix": 0.0},
    ],
)
def test_static_pixelate_is_inert_at_donor_bounds(tmp_path: Path, effect: dict):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert.mp4",
    )

    assert "pixelize=" not in plan.filter_complex


def test_static_posterize_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "posterize",
            "enabled": True,
            "strength": 1.0,
            "levels": 24,
            "steps": 3,
            "mix": 1.0,
            "seed": 3,
            "posterize_mode": "color",
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "posterize",
            "strength": 1.0,
            "levels": 24,
            "steps": 2,
            "mix": 0.9,
            "seed": 11,
            "posterize_mode": "luma",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    luma = "hue=s=0,elbg=codebook_length=47:nb_steps=2:seed=11"
    color = "elbg=codebook_length=24:nb_steps=3:seed=3"
    assert first.filter_complex.count(luma) == 1
    assert first.filter_complex.count(color) == 1
    assert first.filter_complex.index(luma) < first.filter_complex.index(color)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "posterize" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter", "expect_luma"),
    [
        (
            {
                "type": "posterize",
                "strength": 2.0,
                "levels": 32,
                "steps": 99,
                "mix": 1.0,
                "seed": 9_999_999,
                "posterize_mode": "luma",
            },
            "elbg=codebook_length=2:nb_steps=8:seed=999999",
            True,
        ),
        (
            {
                "type": "posterize",
                "strength": "not-numeric",
                "levels": "not-numeric",
                "steps": "not-numeric",
                "mix": "not-numeric",
                "seed": "not-numeric",
                "posterize_mode": "color:evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            "elbg=codebook_length=32:nb_steps=2:seed=0",
            False,
        ),
    ],
)
def test_static_posterize_clamps_defaults_and_keeps_grammar_closed(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
    expect_luma: bool,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "posterize.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert ("hue=s=0" in plan.filter_complex) is expect_luma
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "posterize", "strength": 0.0, "levels": 2, "mix": 1.0},
        {"type": "posterize", "strength": 0.001, "levels": 2, "mix": 1.0},
        {"type": "posterize", "strength": 1.0, "levels": 2, "mix": 0.0},
        {"type": "posterize", "strength": 1.0, "levels": 2, "mix": 0.001},
        {
            "type": "posterize",
            "enabled": False,
            "strength": 1.0,
            "levels": 2,
            "mix": 1.0,
        },
    ],
)
def test_static_posterize_is_inert_at_donor_bounds(
    tmp_path: Path, effect: dict
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-posterize.mp4",
    )

    assert "elbg=" not in plan.filter_complex


def test_static_edge_detect_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "edge_detect",
            "enabled": True,
            "strength": 1.0,
            "edge_mode": "color",
            "low_threshold": 0.06,
            "high_threshold": 0.5,
            "mix": 0.6,
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "edge_detect",
            "strength": 1.0,
            "edge_mode": "wires",
            "low_threshold": 0.09,
            "high_threshold": 0.34,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "edgedetect=mode=wires:low=0.090:high=0.340"
    clip = (
        "edgedetect=mode=colormix:low=0.060:high=0.500,"
        "eq=contrast=0.600:brightness=0.016"
    )
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "edge_detect" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "edge_detect", "strength": 1.0},
            "edgedetect=mode=wires:low=0.080:high=0.300",
        ),
        (
            {
                "type": "edge_detect",
                "strength": 1.0,
                "edge_mode": "color",
                "low_threshold": 0.08,
                "high_threshold": 0.42,
            },
            "edgedetect=mode=colormix:low=0.080:high=0.420",
        ),
        (
            {
                "type": "edge_detect",
                "strength": 1.0,
                "edge_mode": "canny",
                "low_threshold": 0.5,
                "high_threshold": 0.05,
            },
            "edgedetect=mode=canny:low=0.500:high=0.500",
        ),
    ],
)
def test_static_edge_detect_preserves_modes_runtime_defaults_and_threshold_order(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "edge-detect.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {
                "type": "edge_detect",
                "strength": "not-numeric",
                "edge_mode": "color:evil(t)",
                "low_threshold": "0.2:evil(t)",
                "high_threshold": "nan",
                "mix": "0.4:evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            "edgedetect=mode=wires:low=0.080:high=0.300",
        ),
        (
            {
                "type": "edge_detect",
                "strength": 1.0,
                "edge_mode": "color",
                "low_threshold": -99,
                "high_threshold": 99,
                "mix": -99,
            },
            (
                "edgedetect=mode=colormix:low=0.010:high=1.000,"
                "eq=contrast=0.100:brightness=0.040"
            ),
        ),
    ],
)
def test_static_edge_detect_clamps_and_keeps_grammar_closed(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-edge-detect.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "edge_detect", "strength": 0.0},
        {"type": "edge_detect", "strength": 0.01},
        {"type": "edge_detect", "enabled": False, "strength": 1.0},
    ],
)
def test_static_edge_detect_is_inert_at_donor_bounds(
    tmp_path: Path, effect: dict
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-edge-detect.mp4",
    )

    assert "edgedetect=" not in plan.filter_complex


def test_static_emboss_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "emboss",
            "enabled": True,
            "strength": 1.0,
            "edge_mode": "canny",
            "low_threshold": 0.07,
            "high_threshold": 0.4,
            "contrast": 1.3,
            "mix": 0.75,
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "emboss",
            "strength": 1.0,
            "edge_mode": "color",
            "contrast": 1.28,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = (
        "edgedetect=mode=colormix:low=0.080:high=0.360,"
        "eq=contrast=1.280"
    )
    clip = "edgedetect=mode=canny:low=0.070:high=0.400,eq=contrast=0.975"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "emboss" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "emboss", "strength": 1.0},
            (
                "edgedetect=mode=colormix:low=0.080:high=0.360,"
                "eq=contrast=1.120"
            ),
        ),
        (
            {
                "type": "emboss",
                "strength": 1.0,
                "edge_mode": "wires",
                "low_threshold": 0.09,
                "high_threshold": 0.34,
                "contrast": 2.0,
                "mix": 0.5,
            },
            "edgedetect=mode=wires:low=0.090:high=0.340,eq=contrast=1.000",
        ),
        (
            {
                "type": "emboss",
                "strength": 1.0,
                "edge_mode": "canny",
                "low_threshold": 0.5,
                "high_threshold": 0.05,
                "contrast": 1.3,
                "mix": 0.75,
            },
            "edgedetect=mode=canny:low=0.500:high=0.500,eq=contrast=0.975",
        ),
    ],
)
def test_static_emboss_preserves_modes_defaults_and_threshold_order(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "emboss.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {
                "type": "emboss",
                "strength": "not-numeric",
                "edge_mode": "canny:evil(t)",
                "low_threshold": "0.2:evil(t)",
                "high_threshold": "nan",
                "contrast": "3:evil(t)",
                "mix": "0.4:evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            (
                "edgedetect=mode=colormix:low=0.080:high=0.360,"
                "eq=contrast=1.120"
            ),
        ),
        (
            {
                "type": "emboss",
                "strength": 1.0,
                "edge_mode": "color",
                "low_threshold": -99,
                "high_threshold": 99,
                "contrast": 99,
                "mix": -99,
            },
            (
                "edgedetect=mode=colormix:low=0.010:high=1.000,"
                "eq=contrast=0.300"
            ),
        ),
    ],
)
def test_static_emboss_clamps_and_keeps_grammar_closed(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-emboss.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "emboss", "strength": 0.0},
        {"type": "emboss", "strength": 0.01},
        {"type": "emboss", "enabled": False, "strength": 1.0},
    ],
)
def test_static_emboss_is_inert_at_donor_bounds(tmp_path: Path, effect: dict):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-emboss.mp4",
    )

    assert "edgedetect=" not in plan.filter_complex


def test_static_lens_distortion_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "lens_distortion",
            "enabled": True,
            "strength": 1.0,
            "lens_mode": "barrel",
            "distortion": 0.3,
            "edge_stretch": 0.2,
            "center_x": 0.5,
            "center_y": 0.5,
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "lens_distortion",
            "strength": 1.0,
            "lens_mode": "pincushion",
            "distortion": 0.4,
            "edge_stretch": -0.2,
            "center_x": 0.25,
            "center_y": 0.75,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = (
        "lenscorrection=cx=0.250:cy=0.750:k1=0.260:k2=-0.070:"
        "i=bilinear:fc=black@0"
    )
    clip = (
        "lenscorrection=cx=0.500:cy=0.500:k1=-0.195:k2=-0.070:"
        "i=bilinear:fc=black@0"
    )
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "lens_distortion" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {
                "type": "lens_distortion",
                "strength": 2.0,
                "lens_mode": "pincushion",
                "distortion": 1.0,
                "edge_stretch": 1.0,
                "center_x": -99,
                "center_y": 99,
            },
            (
                "lenscorrection=cx=0.000:cy=1.000:k1=1.000:k2=0.700:"
                "i=bilinear:fc=black@0"
            ),
        ),
        (
            {
                "type": "lens_distortion",
                "strength": "nan",
                "lens_mode": "barrel:evil(t)",
                "distortion": "nan",
                "edge_stretch": "evil(t)",
                "center_x": "evil(t)",
                "center_y": "inf",
                "interpolation": "evil(t)",
                "fill_color": "evil(t)",
                "preset": "evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            (
                "lenscorrection=cx=0.500:cy=0.500:k1=-0.163:k2=-0.000:"
                "i=bilinear:fc=black@0"
            ),
        ),
    ],
)
def test_static_lens_distortion_clamps_defaults_and_keeps_grammar_closed(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-lens-distortion.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "lens_distortion", "strength": 0.0},
        {"type": "lens_distortion", "strength": 0.001},
        {
            "type": "lens_distortion",
            "strength": 1.0,
            "distortion": 0.0,
            "edge_stretch": 0.0,
        },
        {"type": "lens_distortion", "enabled": False, "strength": 1.0},
    ],
)
def test_static_lens_distortion_is_inert_at_donor_bounds(
    tmp_path: Path, effect: dict
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-lens-distortion.mp4",
    )

    assert "lenscorrection=" not in plan.filter_complex


def test_static_mirror_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "mirror",
            "enabled": True,
            "strength": 2.0,
            "mirror_mode": "vertical",
            "split_center": 0.75,
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "mirror",
            "strength": 0.002,
            "mirror_mode": "horizontal",
            "split_center": 0.25,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track_x = "clip(if(lte(X\\,W*0.250)\\,X\\,2*W*0.250-X)\\,0\\,W-1)"
    track = (
        "format=rgba,"
        f"geq=r='r({track_x}\\,Y)':"
        f"g='g({track_x}\\,Y)':"
        f"b='b({track_x}\\,Y)':"
        f"a='alpha({track_x}\\,Y)'"
    )
    clip_y = "clip(if(lte(Y\\,H*0.750)\\,Y\\,2*H*0.750-Y)\\,0\\,H-1)"
    clip = (
        "format=rgba,"
        f"geq=r='r(X\\,{clip_y})':"
        f"g='g(X\\,{clip_y})':"
        f"b='b(X\\,{clip_y})':"
        f"a='alpha(X\\,{clip_y})'"
    )
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "mirror" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "x_expression", "y_expression"),
    [
        (
            {
                "type": "mirror",
                "mirror_mode": "quadrant",
                "split_center": 0.37,
            },
            "clip(if(lte(X\\,W*0.370)\\,X\\,2*W*0.370-X)\\,0\\,W-1)",
            "clip(if(lte(Y\\,H*0.370)\\,Y\\,2*H*0.370-Y)\\,0\\,H-1)",
        ),
        (
            {"type": "mirror"},
            "clip(if(lte(X\\,W*0.500)\\,X\\,2*W*0.500-X)\\,0\\,W-1)",
            "Y",
        ),
        (
            {
                "type": "mirror",
                "strength": "nan",
                "mirror_mode": "horizontal:evil(t)",
                "split_center": "evil(t)",
                "preset": "evil(t)",
                "x_expression": "evil(t)",
                "channel_expression": "evil(t)",
                "_beat_strength_expr": "evil(t)",
                "keyframes": "evil(t)",
            },
            "clip(if(lte(X\\,W*0.500)\\,X\\,2*W*0.500-X)\\,0\\,W-1)",
            "Y",
        ),
        (
            {
                "type": "mirror",
                "mirror_mode": "horizontal",
                "split_center": -99,
            },
            "clip(if(lte(X\\,W*0.000)\\,X\\,2*W*0.000-X)\\,0\\,W-1)",
            "Y",
        ),
        (
            {
                "type": "mirror",
                "mirror_mode": "vertical",
                "split_center": 99,
            },
            "X",
            "clip(if(lte(Y\\,H*1.000)\\,Y\\,2*H*1.000-Y)\\,0\\,H-1)",
        ),
    ],
)
def test_static_mirror_preserves_modes_clamps_defaults_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    x_expression: str,
    y_expression: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-mirror.mp4",
    )

    expected = (
        "format=rgba,"
        f"geq=r='r({x_expression}\\,{y_expression})':"
        f"g='g({x_expression}\\,{y_expression})':"
        f"b='b({x_expression}\\,{y_expression})':"
        f"a='alpha({x_expression}\\,{y_expression})'"
    )
    assert plan.filter_complex.count(expected) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "mirror", "strength": 0.0},
        {"type": "mirror", "strength": 0.001},
        {"type": "mirror", "enabled": False, "strength": 1.0},
    ],
)
def test_static_mirror_is_inert_at_donor_bounds(tmp_path: Path, effect: dict):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-mirror.mp4",
    )

    assert "geq=" not in plan.filter_complex


def test_static_grain_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "grain",
            "strength": 1.0,
            "noise": 14,
            "seed": 2,
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "grain",
            "strength": 1.0,
            "noise": 12,
            "temporal": 0,
            "uniform": 1,
            "seed": 123,
            "blend_opacity": 0.5,
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = "noise=alls=6:allf=u:all_seed=123"
    clip = "noise=alls=14:allf=t+u:all_seed=2"
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "grain" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {
                "type": "grain",
                "strength": 0.55,
                "blend_opacity": 0.58,
            },
            "noise=alls=3:allf=t+u",
        ),
        (
            {
                "type": "grain",
                "strength": 0.0,
                "noise": 14,
                "blend_opacity": 0.5,
                "temporal": 1,
                "uniform": 0,
                "seed": 9_999_999,
            },
            "noise=alls=7:allf=t:all_seed=999999",
        ),
        (
            {
                "type": "grain",
                "noise": 2.6,
                "blend_opacity": 0.5,
                "temporal": 0,
                "uniform": 0,
            },
            "noise=alls=2:allf=u",
        ),
        (
            {
                "type": "grain",
                "noise": 3,
                "temporal": 0.5,
                "uniform": 0.499,
                "seed": 2,
            },
            "noise=alls=3:allf=t:all_seed=2",
        ),
        (
            {
                "type": "grain",
                "noise": 3,
                "temporal": 0.499,
                "uniform": 0.5,
            },
            "noise=alls=3:allf=u",
        ),
        (
            {
                "type": "grain",
                "strength": "nan",
                "noise": "evil(t)",
                "blend_opacity": "inf",
                "temporal": "evil(t)",
                "uniform": "nan",
                "seed": "evil(t)",
                "allf": "evil(t)",
                "flags": "evil(t)",
                "enable": "evil(t)",
                "preset": "evil(t)",
                "keyframes": "evil(t)",
                "_beat_enable_expr": "evil(t)",
            },
            "noise=alls=10:allf=t+u",
        ),
    ],
)
def test_static_grain_preserves_fine_controls_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-grain.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "grain", "strength": 0.0},
        {"type": "grain", "noise": 0.4},
        {"type": "grain", "noise": 1.0, "blend_opacity": 0.4},
        {"type": "grain", "enabled": False, "noise": 30},
    ],
)
def test_static_grain_is_inert_at_donor_bounds(tmp_path: Path, effect: dict):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-grain.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_static_glow_preserves_order_exact_grammar_and_determinism(
    tmp_path: Path,
):
    project, paths, probes = _static_effect_project(
        tmp_path,
        {
            "type": "glow",
            "strength": 0.5,
            "glow_radius": 4.0,
            "glow_intensity": 1.2,
            "color_mix": 0.8,
            "glow_color": "#336699",
        },
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["track_effects"] = [
        {
            "type": "glow",
            "enabled": True,
            "strength": 1.0,
            "glow_radius": 8.0,
            "glow_intensity": 0.7,
            "color_mix": 0.2,
            "glow_color": "#ffeeaa",
        }
    ]

    first = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "first.mp4",
    )
    second = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "second.mp4",
    )

    track = (
        "gblur=sigma=3.600:steps=2,"
        "eq=brightness=0.112:contrast=1.126:saturation=1.084,"
        "colorize=hue=48.000:saturation=1.000:lightness=0.833:mix=0.200"
    )
    clip = (
        "gblur=sigma=0.900:steps=2,"
        "eq=brightness=0.096:contrast=1.108:saturation=1.072,"
        "colorize=hue=210.000:saturation=0.500:lightness=0.400:mix=0.400"
    )
    assert first.filter_complex.count(track) == 1
    assert first.filter_complex.count(clip) == 1
    assert first.filter_complex.index(track) < first.filter_complex.index(clip)
    assert first.plan_sha256 == second.plan_sha256
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert "glow" in capabilities["effect_types"]
    assert capabilities["accepts_filter_expressions"] is False


@pytest.mark.parametrize(
    ("effect", "expected_filter"),
    [
        (
            {"type": "glow"},
            (
                "gblur=sigma=4.500:steps=2,"
                "eq=brightness=0.104:contrast=1.117:saturation=1.078"
            ),
        ),
        (
            {
                "type": "glow",
                "strength": 2.0,
                "glow_radius": 99,
                "glow_intensity": 99,
                "color_mix": 99,
                "glow_color": "#00ff00",
            },
            (
                "gblur=sigma=28.800:steps=2,"
                "eq=brightness=0.320:contrast=1.360:saturation=1.240,"
                "colorize=hue=120.000:saturation=1.000:lightness=0.500:mix=1.000"
            ),
        ),
        (
            {
                "type": "glow",
                "strength": "nan",
                "glow_radius": "evil(t)",
                "glow_intensity": "inf",
                "color_mix": 99,
                "glow_color": "#fff;evil(t)",
                "enable": "evil(t)",
                "preset": "evil(t)",
                "keyframes": "evil(t)",
                "_beat_strength_expr": "evil(t)",
            },
            (
                "gblur=sigma=4.500:steps=2,"
                "eq=brightness=0.104:contrast=1.117:saturation=1.078,"
                "colorize=hue=0.000:saturation=0.000:lightness=1.000:mix=1.000"
            ),
        ),
        (
            {
                "type": "glow",
                "glow_radius": 0,
                "glow_intensity": 0,
                "color_mix": 1,
                "glow_color": "#808080",
            },
            "colorize=hue=0.000:saturation=0.000:lightness=0.502:mix=1.000",
        ),
    ],
)
def test_static_glow_preserves_defaults_clamps_hsl_and_closed_grammar(
    tmp_path: Path,
    effect: dict,
    expected_filter: str,
):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "closed-glow.mp4",
    )

    assert plan.filter_complex.count(expected_filter) == 1
    assert "evil(t)" not in plan.filter_complex
    assert all("evil(t)" not in argument for argument in plan.arguments)


@pytest.mark.parametrize(
    "effect",
    [
        {
            "type": "glow",
            "strength": 0.0,
            "glow_radius": 32,
            "glow_intensity": 2,
            "color_mix": 1,
        },
        {
            "type": "glow",
            "strength": 0.001,
            "glow_radius": 32,
            "glow_intensity": 2,
            "color_mix": 1,
        },
        {"type": "glow", "enabled": False, "strength": 1.0},
        {
            "type": "glow",
            "strength": 1.0,
            "glow_radius": 0.0,
            "glow_intensity": 0.0,
            "color_mix": 0.0,
        },
    ],
)
def test_static_glow_is_inert_at_donor_bounds(tmp_path: Path, effect: dict):
    project, paths, probes = _static_effect_project(tmp_path, effect)

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "inert-glow.mp4",
    )
    visual = next(
        clip for clip in project["timeline"]["clips"] if clip["type"] != "text"
    )
    visual["effects"] = []
    baseline = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "baseline.mp4",
    )

    assert plan.filter_complex == baseline.filter_complex


def test_compiler_rejects_probe_identity_mismatch(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store))["project"]
    paths, probes = _compiler_inputs(project, tmp_path)
    media_id = next(iter(probes))
    probe = probes[media_id]
    probes[media_id] = VmeMediaProbe(
        artifact_id="sha256:" + "0" * 64,
        has_video=probe.has_video,
        has_audio=probe.has_audio,
        width=probe.width,
        height=probe.height,
        duration_seconds=probe.duration_seconds,
        fps=probe.fps,
    )
    with pytest.raises(VmeFfmpegCompileError, match="probe identity differs"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "out.mp4",
        )


def _manual_source(source_id: str, bpm: float = 120.0) -> dict:
    return {
        "id": source_id,
        "mode": "manual_bpm",
        "bpm": bpm,
        "offset": 0.0,
        "time_signature": [4, 4],
        "duration": 0.0,
        "analysis": {
            "algorithm": "manual_grid_v1",
            "sensitivity": 0.65,
            "min_interval": 0.18,
            "frequency_focus": "full",
        },
    }


def _manual_target(
    property_name: str,
    *,
    amount: float,
    mix_mode: str = "add",
) -> dict:
    defaults = {
        "brightness_contrast.strength": (1.0, 0.0, 2.0),
        "exposure.strength": (1.0, 0.0, 2.0),
        "hue_shift.strength": (1.0, 0.0, 2.0),
        "light_flash.strength": (0.0, 0.0, 1.5),
        "opacity": (1.0, 0.0, 1.0),
        "saturate.strength": (0.2, 0.0, 2.0),
        "strobe.strength": (0.0, 0.0, 2.0),
        "vignette.radius": (0.0, 0.0, 2.0),
        "vignette.strength": (0.0, 0.0, 2.0),
        "text.opacity": (0.82, 0.0, 1.0),
        "text.scale": (1.0, 0.5, 1.8),
        "transform.opacity": (1.0, 0.0, 1.0),
        "transform.rotation": (0.0, -45.0, 45.0),
        "transform.scale": (1.0, 0.5, 1.6),
        "transform.x": (0.5, -2.0, 3.0),
        "transform.y": (0.5, -2.0, 3.0),
    }
    base, minimum, maximum = defaults[property_name]
    return {
        "property": property_name,
        "base": base,
        "amount": amount,
        "min": minimum,
        "max": maximum,
        "mix_mode": mix_mode,
    }


def _manual_reactor(
    reactor_id: str,
    source_id: str,
    target: dict,
    *,
    scope: str = "clip",
    target_clip_id: str = "",
    target_track: int = 0,
) -> dict:
    return {
        "id": reactor_id,
        "enabled": True,
        "source_id": source_id,
        "scope": scope,
        "mix_mode": "stack",
        "target_track": target_track,
        "target_clip_id": target_clip_id,
        "preset": "",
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
        "targets": [target],
    }


def _manual_project(tmp_path: Path, transition: str = "cut"):
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, _production(store, transition))[
        "project"
    ]
    paths, probes = _compiler_inputs(project, tmp_path)
    return project, paths, probes


def test_beat_reactor_capability_contract_is_exact_and_caller_expression_free():
    capabilities = vme_ffmpeg_compiler_capabilities()
    beats = capabilities["manual_beat_reactors"]

    assert beats["source_modes"] == ["manual_bpm", "audio_clip", "audio_track"]
    assert beats["scopes"] == ["background", "clip", "project", "track"]
    assert {
        "brightness_contrast.strength",
        "exposure.strength",
        "hue_shift.strength",
        "light_flash.strength",
        "saturate.strength",
        "strobe.strength",
        "vignette.radius",
        "vignette.strength",
    } <= set(beats["targets"])
    assert set(beats["target_fixed_controls"]) == {"rgb_jitter.strength"}
    assert set(beats["ordered_effect_targets"]) == {
        "light_flash.strength", "vignette.radius", "blur.strength", "grain.strength",
        "scanlines.line_opacity", "pixelate.strength", "glow.strength",
        "camera_push_in.amount", "camera_push_in.strength", "camera_push_out.strength",
        "camera_shake.amount", "camera_shake.strength",
        "chromatic_aberration.offset", "chromatic_aberration.strength",
        "echo_trails.strength", "glitch.strength", "vhs_damage.strength",
        "zoom_blur.strength",
    }
    for controls in beats["ordered_effect_targets"].values():
        assert controls["response_intensity"] == [0.0, 2.0]
        assert controls["independent_beat_enable_envelope"] is True
    assert {"club_flash", "kick_flash", "kick_punch_zoom", "soft_pulse"} <= set(
        beats["presets"]
    )
    assert beats["caller_expressions_accepted"] is False
    assert beats["deterministic"] is True
    assert beats["analyzed_event_semantics"] == "exact_verified_cas_events"
    assert beats["analyzed_event_fallback"] == "none"
    assert beats["manual_bpm_fixed_controls"]["minimum_strength"] == 0.0
    assert beats["manual_bpm_response_windows_clamped_to_period"] is True
    assert beats["analyzed_numeric_ranges"]["minimum_strength"] == [0.0, 1.0]
    assert beats["analyzed_response_windows"] == "exact_attack_release_unclamped"
    assert beats["manual_only_divisions"] == ["half"]
    assert beats["analyzed_only_filters"] == ["strong"]
    assert beats["bounds"]["reactors_per_clip"] == 16
    assert beats["bounds"]["analyzed_events_per_target_clip"] == 48
    assert capabilities["accepts_filter_expressions"] is False
    assert capabilities["output_modes"] == {
        "acceleration": {"qualified": ["auto", "cpu", "gpu"], "auto_effective": "checked_gpu_or_cpu"},
        "scale_quality": {
            "qualified": [
                "auto",
                "bicubic",
                "bilinear",
                "fast",
                "hq",
                "lanczos",
                "spline",
            ],
            "auto_effective": "lanczos",
        },
        "fps_interpolation": {
            "qualified": ["auto", "minterpolate", "off"],
            "auto_effective": "off",
        },
    }
    assert (
        "donor_generated_and_mix_source_enums_without_verified_semantics"
        in capabilities["fail_closed_deferred"]
    )
    assert beats["audio_track_combined_events"]["analyzes_mixed_waveforms"] is False
    assert beats["audio_track_combined_events"]["empty_valid_track"] == "inactive"
    assert "remaining_effect_beat_targets" not in capabilities["fail_closed_deferred"]


def test_manual_bpm_merges_timeline_track_and_clip_contexts_with_exact_scope(
    tmp_path: Path,
):
    project, paths, probes = _manual_project(tmp_path)
    timeline = project["timeline"]
    visuals = [clip for clip in timeline["clips"] if clip["type"] in {"image", "video"}]
    first, second = visuals
    video_track = next(track for track in timeline["tracks"] if track["track"] == 0)

    # The highest qualified BPM also proves response windows are normalized to
    # the shorter period without accepting overlapping pulses.
    timeline["beat_sources"] = [_manual_source("timeline-grid", 320.0)]
    timeline["beat_reactors"] = [
        _manual_reactor(
            "timeline-x",
            "timeline-grid",
            _manual_target("transform.x", amount=0.11),
            target_clip_id=first["id"],
        ),
        _manual_reactor(
            "timeline-opacity",
            "timeline-grid",
            _manual_target("opacity", amount=-0.2, mix_mode="override"),
            target_clip_id=first["id"],
        ),
    ]
    video_track["beat_sources"] = [_manual_source("track-grid", 100.0)]
    video_track["beat_reactors"] = [
        _manual_reactor(
            "track-y",
            "track-grid",
            _manual_target("transform.y", amount=0.22),
            target_clip_id=second["id"],
        )
    ]
    first["beat_sources"] = [_manual_source("clip-grid", 90.0)]
    first["beat_reactors"] = [
        _manual_reactor(
            "clip-rotation",
            "clip-grid",
            _manual_target("transform.rotation", amount=3.0),
        )
    ]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "manual-context.mp4",
    )
    descriptor = plan.public_descriptor()

    assert descriptor["manual_beat_source_count"] == 3
    assert descriptor["manual_beat_reactor_count"] == 4
    assert descriptor["manual_beat_enabled_reactor_count"] == 4
    assert descriptor["manual_beat_applied_reactor_count"] == 4
    assert descriptor["manual_beat_target_binding_count"] == 4
    assert "mod(" in plan.filter_complex
    assert "(0.11)*(" in plan.filter_complex
    assert "(0.22)*(" in plan.filter_complex
    assert "(3)*(" in plan.filter_complex
    assert "alpha(X,Y)" in plan.filter_complex
    # The second clip begins at four seconds; visual beat time is local FFmpeg
    # t projected onto the absolute manual grid.
    assert "(t+4)" in plan.filter_complex


@pytest.mark.parametrize(
    ("property_name", "amount", "expected_filter"),
    [
        (
            "brightness_contrast.strength",
            0.32,
            "eq=brightness='0.18*(",
        ),
        (
            "exposure.strength",
            0.35,
            "eq=brightness='0.28*(",
        ),
        (
            "saturate.strength",
            0.35,
            "eq=saturation='1+(min(max(",
        ),
        (
            "hue_shift.strength",
            0.25,
            "hue=h='180.0*(",
        ),
        (
            "light_flash.strength",
            1.0,
            "eq=brightness='if(gt(",
        ),
        (
            "strobe.strength",
            1.1,
            "eq=brightness='min(0.95\\,0.65*(min(max(",
        ),
        (
            "vignette.radius",
            1.0,
            "vignette=angle='max(0.35\\,1.05-(min(max(",
        ),
        (
            "vignette.strength",
            1.1,
            "vignette=angle='max(0.35\\,1.05-(min(max(",
        ),
    ],
)
def test_manual_bpm_compiles_qualified_color_effect_targets_in_clip_local_time(
    tmp_path: Path,
    property_name: str,
    amount: float,
    expected_filter: str,
):
    project, paths, probes = _manual_project(tmp_path / property_name)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("effect-grid", 120.0)]
    project["timeline"]["beat_reactors"] = [
        _manual_reactor(
            "effect-reactor",
            "effect-grid",
            _manual_target(property_name, amount=amount, mix_mode="override"),
            target_clip_id=first["id"],
        )
    ]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / property_name / "effect.mp4",
    )

    assert plan.manual_beat_source_count == 1
    assert plan.manual_beat_applied_reactor_count == 1
    assert plan.manual_beat_target_binding_count == 1
    assert expected_filter in plan.filter_complex
    assert f"({amount:g})*(" in plan.filter_complex
    assert "mod((t-0)\\,0.5)" in plan.filter_complex


def test_manual_bpm_combines_repeated_color_targets_in_context_order(
    tmp_path: Path,
):
    project, paths, probes = _manual_project(tmp_path)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("mix-grid", 120.0)]
    project["timeline"]["beat_reactors"] = [
        _manual_reactor(
            "add-color",
            "mix-grid",
            _manual_target("brightness_contrast.strength", amount=0.1, mix_mode="add"),
            target_clip_id=first["id"],
        ),
        _manual_reactor(
            "multiply-color",
            "mix-grid",
            _manual_target(
                "brightness_contrast.strength", amount=0.2, mix_mode="multiply"
            ),
            target_clip_id=first["id"],
        ),
    ]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "mixed-effect.mp4",
    )

    assert plan.manual_beat_target_binding_count == 2
    assert plan.filter_complex.count("eq=brightness='0.18*") == 1
    assert "(1)+((0.1)*(" in plan.filter_complex
    assert "*(1+((0.2)*(" in plan.filter_complex


def test_manual_bpm_combines_repeated_strobe_targets_into_one_fixed_filter(
    tmp_path: Path,
):
    project, paths, probes = _manual_project(tmp_path)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("strobe-grid", 120.0)]
    project["timeline"]["beat_reactors"] = [
        _manual_reactor(
            "add-strobe-one",
            "strobe-grid",
            _manual_target("strobe.strength", amount=0.2, mix_mode="add"),
            target_clip_id=first["id"],
        ),
        _manual_reactor(
            "add-strobe-two",
            "strobe-grid",
            _manual_target("strobe.strength", amount=0.3, mix_mode="add"),
            target_clip_id=first["id"],
        ),
    ]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "combined-strobe.mp4",
    )

    assert plan.manual_beat_target_binding_count == 2
    assert plan.filter_complex.count("eq=brightness='min(0.95\\,0.65*(") == 1
    assert "(0)+((0.2)*(" in plan.filter_complex
    assert "(0.3)*(" in plan.filter_complex


def test_manual_bpm_combines_repeated_vignette_targets_into_one_fixed_filter(
    tmp_path: Path,
):
    project, paths, probes = _manual_project(tmp_path)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("vignette-grid", 120.0)]
    project["timeline"]["beat_reactors"] = [
        _manual_reactor(
            "add-vignette-one",
            "vignette-grid",
            _manual_target("vignette.strength", amount=0.2, mix_mode="add"),
            target_clip_id=first["id"],
        ),
        _manual_reactor(
            "add-vignette-two",
            "vignette-grid",
            _manual_target("vignette.strength", amount=0.3, mix_mode="add"),
            target_clip_id=first["id"],
        ),
    ]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "combined-vignette.mp4",
    )

    assert plan.manual_beat_target_binding_count == 2
    assert plan.filter_complex.count("vignette=angle='max(0.35\\,1.05-(") == 1
    assert "(0)+((0.2)*(" in plan.filter_complex
    assert "(0.3)*(" in plan.filter_complex
    assert "*0.250)':eval=frame:mode=forward:" in plan.filter_complex
    assert "enable='gt(" in plan.filter_complex
    assert "\\,0.025)':x0=w*0.500:y0=h*0.500" in plan.filter_complex


def test_manual_bpm_stacks_repeated_light_flash_for_one_target_clip(tmp_path: Path):
    project, paths, probes = _manual_project(tmp_path)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("flash-grid", 120.0)]
    project["timeline"]["beat_reactors"] = [
        _manual_reactor(
            "flash-one",
            "flash-grid",
            _manual_target("light_flash.strength", amount=1.0, mix_mode="override"),
            target_clip_id=first["id"],
        ),
        _manual_reactor(
            "flash-two",
            "flash-grid",
            _manual_target("light_flash.strength", amount=1.0, mix_mode="override"),
            target_clip_id=first["id"],
        ),
    ]

    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes,
        output_path=tmp_path / "repeated-flash.mp4",
    )
    assert plan.manual_beat_target_binding_count == 2
    assert plan.filter_complex.count("0.450*(") == 2


@pytest.mark.parametrize(
    ("preset", "binding_count", "expected_filters"),
    [
        (
            "club_flash",
            2,
            (
                "eq=brightness='min(0.95\\,0.65*(",
                "eq=saturation='1+",
            ),
        ),
        (
            "soft_pulse",
            2,
            ("eq=brightness='0.18*", "eq=saturation='1+"),
        ),
        ("kick_flash", 1, ("eq=brightness='0.28*",)),
        (
            "kick_punch_zoom",
            2,
            ("eval=frame", "eq=brightness='0.18*"),
        ),
    ],
)
def test_manual_bpm_compiles_only_whole_qualified_donor_presets(
    tmp_path: Path,
    preset: str,
    binding_count: int,
    expected_filters: tuple[str, ...],
):
    project, paths, probes = _manual_project(tmp_path / preset)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("preset-grid", 120.0)]
    reactor = _manual_reactor(
        "preset-reactor",
        "preset-grid",
        _manual_target("transform.x", amount=0.1),
        target_clip_id=first["id"],
    )
    reactor["preset"] = preset
    reactor["targets"] = []
    project["timeline"]["beat_reactors"] = [reactor]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / preset / "preset.mp4",
    )

    assert plan.manual_beat_applied_reactor_count == 1
    assert plan.manual_beat_target_binding_count == binding_count
    assert all(item in plan.filter_complex for item in expected_filters)
    if preset == "club_flash":
        assert plan.filter_complex.count("eq=brightness='min(0.95\\,0.65*(") == 1
        assert "(1.15)*(" in plan.filter_complex
        assert "(0.55)*(" in plan.filter_complex


def test_manual_bpm_text_preset_uses_timeline_time_and_bounded_drawtext(tmp_path: Path):
    project, paths, probes = _manual_project(tmp_path)
    timeline = project["timeline"]
    text_clip = next(clip for clip in timeline["clips"] if clip["type"] == "text")
    timeline["beat_sources"] = [_manual_source("text-grid", 128.0)]
    reactor = _manual_reactor(
        "text-bounce",
        "text-grid",
        _manual_target("text.scale", amount=0.22, mix_mode="override"),
        target_clip_id=text_clip["id"],
    )
    reactor["preset"] = "text_bounce"
    reactor["targets"] = []
    timeline["beat_reactors"] = [reactor]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "manual-text.mp4",
    )

    assert plan.manual_beat_target_binding_count == 2
    assert "fontsize='max(1\\," in plan.filter_complex
    assert "alpha='min(max" in plan.filter_complex
    assert "mod((t-0)\\,0.46875)" in plan.filter_complex


def test_clip_override_track_suppresses_only_inherited_track_reactors(tmp_path: Path):
    project, paths, probes = _manual_project(tmp_path)
    timeline = project["timeline"]
    first = next(
        clip for clip in timeline["clips"] if clip["type"] in {"image", "video"}
    )
    video_track = next(track for track in timeline["tracks"] if track["track"] == 0)
    timeline["beat_sources"] = [_manual_source("override-grid")]
    video_track["beat_reactors"] = [
        _manual_reactor(
            "inherited-track-x",
            "override-grid",
            _manual_target("transform.x", amount=0.33),
            target_clip_id=first["id"],
        )
    ]
    replacement = _manual_reactor(
        "clip-replacement-y",
        "override-grid",
        _manual_target("transform.y", amount=-0.17),
    )
    replacement["mix_mode"] = "override_track"
    first["beat_reactors"] = [replacement]

    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "override.mp4",
    )

    assert plan.manual_beat_reactor_count == 2
    assert plan.manual_beat_enabled_reactor_count == 2
    assert plan.manual_beat_applied_reactor_count == 1
    assert plan.manual_beat_target_binding_count == 1
    assert "(-0.17)*(" in plan.filter_complex
    assert "(0.33)*(" not in plan.filter_complex


def test_manual_bpm_reactive_incoming_transition_fails_closed(tmp_path: Path):
    project, paths, probes = _manual_project(tmp_path, transition="smoothleft")
    timeline = project["timeline"]
    incoming = [
        clip for clip in timeline["clips"] if clip["type"] in {"image", "video"}
    ][1]
    timeline["beat_sources"] = [_manual_source("transition-grid")]
    timeline["beat_reactors"] = [
        _manual_reactor(
            "incoming-scale",
            "transition-grid",
            _manual_target("transform.scale", amount=0.18, mix_mode="multiply"),
            target_clip_id=incoming["id"],
        )
    ]

    with pytest.raises(VmeFfmpegCompileError, match="incoming beat-reactive state"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "unsafe-transition.mp4",
        )


def test_manual_bpm_club_flash_incoming_transition_stays_fail_closed(
    tmp_path: Path,
):
    project, paths, probes = _manual_project(tmp_path, transition="smoothleft")
    timeline = project["timeline"]
    incoming = [
        clip for clip in timeline["clips"] if clip["type"] in {"image", "video"}
    ][1]
    timeline["beat_sources"] = [_manual_source("transition-flash-grid")]
    reactor = _manual_reactor(
        "incoming-club-flash",
        "transition-flash-grid",
        _manual_target("transform.scale", amount=0.1),
        target_clip_id=incoming["id"],
    )
    reactor["preset"] = "club_flash"
    reactor["targets"] = []
    timeline["beat_reactors"] = [reactor]

    with pytest.raises(VmeFfmpegCompileError, match="incoming beat-reactive state"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "unsafe-club-flash-transition.mp4",
        )


def test_manual_bpm_vignette_incoming_transition_stays_fail_closed(
    tmp_path: Path,
):
    project, paths, probes = _manual_project(tmp_path, transition="smoothleft")
    timeline = project["timeline"]
    incoming = [
        clip for clip in timeline["clips"] if clip["type"] in {"image", "video"}
    ][1]
    timeline["beat_sources"] = [_manual_source("transition-vignette-grid")]
    timeline["beat_reactors"] = [
        _manual_reactor(
            "incoming-vignette",
            "transition-vignette-grid",
            _manual_target("vignette.strength", amount=1.1),
            target_clip_id=incoming["id"],
        )
    ]

    with pytest.raises(VmeFfmpegCompileError, match="incoming beat-reactive state"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "unsafe-vignette-transition.mp4",
        )


@pytest.mark.parametrize("mode", ["audio_clip", "audio_track", "generated", "mix"])
def test_manual_bpm_compiler_rejects_nonmanual_source_modes(tmp_path: Path, mode: str):
    project, paths, probes = _manual_project(tmp_path / mode)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    source = _manual_source("wrong-source")
    source["mode"] = mode
    project["timeline"]["beat_sources"] = [source]
    project["timeline"]["beat_reactors"] = [
        _manual_reactor(
            "wrong-mode",
            "wrong-source",
            _manual_target("transform.x", amount=0.1),
            target_clip_id=first["id"],
        )
    ]

    with pytest.raises(VmeFfmpegCompileError, match="must be manual_bpm"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / mode / "wrong.mp4",
        )


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda reactor: reactor.update(scope="background"), "background scope requires"),
        (
            lambda reactor: reactor["targets"][0].update(property="unqualified_effect.strength"),
            "qualified transform/text/opacity/color-effect target",
        ),
        (
            lambda reactor: reactor["targets"][0].update(
                property="vignette.radius",
                base=0.0,
                amount=0.5,
                min=0.0,
                max=2.0,
                mix_mode="add",
            ),
            "mix_mode must be override",
        ),
        (
            lambda reactor: reactor["targets"][0].update(
                property="light_flash.strength",
                base=0.0,
                amount=0.5,
                min=0.0,
                max=1.5,
                mix_mode="add",
            ),
            "mix_mode must be override",
        ),
        (
            lambda reactor: reactor["targets"][0].update(property="background.opacity", min=0, max=1),
            "background targets require timeline",
        ),
        (
            lambda reactor: reactor["targets"][0].update(expression="evil(t)"),
            "unsupported fields: expression",
        ),
        (
            lambda reactor: (
                reactor.update(preset="bass_punch"),
                reactor.update(targets=[]),
            ),
            "unqualified effect/background targets",
        ),
    ],
)
def test_manual_bpm_compiler_rejects_unqualified_configuration(
    tmp_path: Path, mutation, message: str
):
    project, paths, probes = _manual_project(tmp_path)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("strict-grid")]
    reactor = _manual_reactor(
        "strict-reactor",
        "strict-grid",
        _manual_target("transform.x", amount=0.1),
        target_clip_id=first["id"],
    )
    mutation(reactor)
    project["timeline"]["beat_reactors"] = [reactor]

    with pytest.raises(VmeFfmpegCompileError, match=message):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "strict.mp4",
        )


@pytest.mark.parametrize(
    "property_name", ["light_flash.strength", "vignette.radius"]
)
def test_manual_bpm_ordered_effect_target_accepts_bounded_response_intensity(
    tmp_path: Path,
    property_name: str,
):
    project, paths, probes = _manual_project(tmp_path)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("radius-grid")]
    reactor = _manual_reactor(
        "fixed-effect-reactor",
        "radius-grid",
        _manual_target(property_name, amount=1.0, mix_mode="override"),
        target_clip_id=first["id"],
    )
    reactor["response"]["intensity"] = 0.5
    project["timeline"]["beat_reactors"] = [reactor]

    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes,
        output_path=tmp_path / "radius-intensity.mp4",
    )
    assert plan.manual_beat_target_binding_count == 1
    assert "(0.5)*(" in plan.filter_complex


def test_manual_bpm_compiler_rejects_over_bound_reactor_fanout(tmp_path: Path):
    project, paths, probes = _manual_project(tmp_path)
    first = next(
        clip
        for clip in project["timeline"]["clips"]
        if clip["type"] in {"image", "video"}
    )
    project["timeline"]["beat_sources"] = [_manual_source("fanout-grid")]
    project["timeline"]["beat_reactors"] = [
        _manual_reactor(
            f"fanout-{index}",
            "fanout-grid",
            _manual_target("transform.x", amount=0.01 * (index + 1)),
            target_clip_id=first["id"],
        )
        for index in range(17)
    ]

    with pytest.raises(VmeFfmpegCompileError, match="fanout for clip"):
        compile_vme_ffmpeg_plan(
            project,
            source_paths=paths,
            probes=probes,
            output_path=tmp_path / "fanout.mp4",
        )


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_compiled_plan_completes_a_small_cpu_only_render(tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    sources = []
    for index, color in enumerate(("red", "blue"), 1):
        path = tmp_path / f"source-{index}.mp4"
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c={color}:s=320x180:r=24:d=2",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={400 + index * 100}:sample_rate=48000:duration=2",
                "-shortest",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-threads",
                "1",
                str(path),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        sources.append(path)
    store = ProductArtifactStore(tmp_path / "artifacts")
    manifests = [
        store.put_file(path, media_type="video/mp4", producer="compiler-smoke")
        for path in sources
    ]
    production = {
        "schema": VME_PRODUCTION_SCHEMA,
        "title": "CPU compiler smoke",
        "shots": [
            {
                "id": "first",
                "artifact_id": manifests[0].artifact_id,
                "duration": 1.0,
                "transition": "cut",
                "motion": "push_in",
                "look": "cinematic",
            },
            {
                "id": "second",
                "artifact_id": manifests[1].artifact_id,
                "duration": 1.0,
                "transition": "smoothleft",
                "transition_duration": 0.2,
                "motion": "pan_right",
                "look": "clean",
            },
        ],
        "output": {
            "width": 320,
            "height": 180,
            "fps": 24,
            "filename": "smoke.mp4",
            "scale_quality": "fast",
        },
    }
    project = build_vme_production_project(store, production)["project"]
    paths = {}
    probes = {}
    for item in project["media_bin"]:
        manifest = store.verify(item["artifact_id"])
        paths[item["media_id"]] = store.root / manifest.relative_path
        probes[item["media_id"]] = VmeMediaProbe(
            artifact_id=item["artifact_id"],
            has_video=True,
            has_audio=True,
            width=320,
            height=180,
            duration_seconds=2.0,
            fps=24.0,
        )
    output = tmp_path / "rendered.mp4"
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=output,
        ffmpeg_executable=ffmpeg,
        font_paths={"Impact": Path("C:/Windows/Fonts/impact.ttf")},
    )
    auxiliary_paths = {}
    for auxiliary in plan.auxiliary_files:
        path = tmp_path / auxiliary.filename
        path.write_bytes(auxiliary.content)
        auxiliary_paths[auxiliary.token] = path
    arguments = plan.materialize_arguments(auxiliary_paths)
    completed = subprocess.run(
        arguments,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr[-2_000:]
    assert output.is_file() and output.stat().st_size > 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_static_transparent_key_color_survives_two_layer_cpu_render(tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    size = 32

    def ppm_bytes(background: tuple[int, int, int], *, red_center: bool) -> bytes:
        pixels = bytearray()
        for y in range(size):
            for x in range(size):
                color = (255, 0, 0) if red_center and 8 <= x < 24 and 8 <= y < 24 else background
                pixels.extend(color)
        return f"P6\n{size} {size}\n255\n".encode() + bytes(pixels)

    background_path = tmp_path / "blue-background.ppm"
    foreground_path = tmp_path / "green-key.ppm"
    background_path.write_bytes(ppm_bytes((0, 0, 255), red_center=False))
    foreground_path.write_bytes(ppm_bytes((0, 255, 0), red_center=True))
    store = ProductArtifactStore(tmp_path / "artifacts")
    manifests = [
        store.put_file(
            path,
            media_type="image/x-portable-pixmap",
            producer="compiler-key-smoke",
        )
        for path in (background_path, foreground_path)
    ]
    project = empty_vme_project()
    project["output"].update(width=size, height=size, fps=1, threads=1)
    project["timeline"]["background"].update(color="#000000", opacity=1.0)
    project["media_bin"] = [
        {
            "media_id": media_id,
            "artifact_id": manifest.artifact_id,
            "sha256": manifest.sha256,
            "size_bytes": manifest.size_bytes,
            "media_type": manifest.media_type,
            "created_at_ns": manifest.created_at_ns,
            "status": "ready",
        }
        for media_id, manifest in zip(
            ("background", "foreground"), manifests, strict=True
        )
    ]
    project["timeline"]["clips"] = [
        {
            "id": "background",
            "type": "image",
            "media_id": "background",
            "track": 1,
            "timeline_start": 0.0,
            "duration": 1.0,
            "effects": [],
        },
        {
            "id": "foreground",
            "type": "image",
            "media_id": "foreground",
            "track": 0,
            "timeline_start": 0.0,
            "duration": 1.0,
            "blend_mode": "normal",
            "track_effects": [{"type": "key_color"}],
            "effects": [],
        },
    ]
    paths = {
        media_id: store.root / manifest.relative_path
        for media_id, manifest in zip(
            ("background", "foreground"), manifests, strict=True
        )
    }
    probes = {
        media_id: VmeMediaProbe(
            artifact_id=manifest.artifact_id,
            has_video=True,
            has_audio=False,
            width=size,
            height=size,
            duration_seconds=None,
            fps=None,
        )
        for media_id, manifest in zip(
            ("background", "foreground"), manifests, strict=True
        )
    }
    output = tmp_path / "keyed.mp4"
    plan = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=output,
        ffmpeg_executable=ffmpeg,
    )

    completed = subprocess.run(
        plan.arguments,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr[-2_000:]
    decoded = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(output),
            "-frames:v",
            "1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    assert len(decoded.stdout) == size * size * 3

    def pixel(x: int, y: int) -> tuple[int, int, int]:
        offset = (y * size + x) * 3
        return tuple(decoded.stdout[offset : offset + 3])

    blue = pixel(3, 3)
    red = pixel(16, 16)
    assert blue[2] > 160 and blue[0] < 80 and blue[1] < 80
    assert red[0] > 160 and red[1] < 80 and red[2] < 80

    for clip in project["timeline"]["clips"]:
        clip["duration"] = 2.0
    foreground = project["timeline"]["clips"][1]
    foreground["intro"] = {"type": "fade", "duration": 1.0}
    foreground["outro"] = {"type": "fade", "duration": 1.0}
    project["output"]["fps"] = 4
    project["output"]["width"] = size + 16
    project["timeline"]["background"]["color"] = "#0000ff"
    faded_output = tmp_path / "keyed-faded.mp4"
    faded = compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=faded_output,
        ffmpeg_executable=ffmpeg,
    )
    assert "fade=t=in:st=0:d=1.000000:alpha=1" in faded.filter_complex
    assert "fade=t=out:st=1.000000:d=1.000000:alpha=1" in faded.filter_complex
    completed = subprocess.run(
        faded.arguments,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr[-2_000:]
    frames = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
            "-i", str(faded_output), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout
    frame_width = size + 16
    frame_bytes = frame_width * size * 3
    assert len(frames) >= 8 * frame_bytes

    def pixel_at(frame: int, x: int, y: int) -> tuple[int, int, int]:
        offset = frame * frame_bytes + (y * frame_width + x) * 3
        return tuple(frames[offset : offset + 3])

    start, middle, end = (pixel_at(frame, 24, 16) for frame in (0, 4, 7))
    assert start[2] > 150 and start[0] < 100
    assert middle[0] > 150 and middle[2] < 100
    assert end[2] > end[0]
    letterbox = pixel_at(4, 3, 16)
    assert letterbox[2] > 150 and letterbox[0] < 100


def test_background_pulse_compilation_keeps_first_binding_and_separate_canvas(tmp_path):
    project, paths, probes = _manual_project(tmp_path)
    timeline = project["timeline"]
    timeline["beat_sources"] = [{**_manual_source("background-grid"), "offset": 0.4, "duration": 3.0}]
    timeline["beat_reactors"] = [
        _manual_reactor(f"background-{index}", "background-grid", {
            "property": "background.opacity", "base": 0.0, "amount": amount,
            "min": 0, "max": 1, "mix_mode": "override",
        }, scope="background") for index, amount in enumerate((0.65, 0.25))
    ]
    timeline["beat_reactors"].append(_manual_reactor("background-color", "background-grid", {
        "property": "background.pattern_opacity", "base": 0.2, "amount": 0.45,
        "min": 0, "max": 1, "mix_mode": "override",
    }, scope="project"))
    plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes, output_path=tmp_path / "out.mp4")
    background = plan.filter_complex.split("[basev0]", 1)[0]
    assert "(0.65)*" in background and "(0.25)*" not in background
    assert "if(gt(t\\,3)" in background and "t-0.4" in background
    assert "brightness='min(0.35" in background and "contrast='1+0.12" in background
    assert "brightness='min(0.25" in background and "saturation='1+0.20" in background
    assert plan.manual_beat_target_binding_count == 3
    assert "(0.65)*" not in plan.filter_complex.split("[basev0]", 1)[1]
    timeline["beat_reactors"][0]["enabled"] = False
    disabled = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes, output_path=tmp_path / "off.mp4")
    background = disabled.filter_complex.split("[basev0]", 1)[0]
    assert "(0.65)*" not in background and "(0.25)*" in background


def test_background_pulses_preserve_bounds_and_reject_private_payloads(tmp_path):
    project, paths, probes = _manual_project(tmp_path)
    timeline = project["timeline"]
    timeline["beat_sources"] = [_manual_source("background-grid")]
    timeline["beat_reactors"] = [
        {"id": f"background-{index}", "source_id": "background-grid", "scope": "background",
         "targets": [{"property": "background.opacity"}]} for index in range(17)
    ]
    with pytest.raises(VmeFfmpegCompileError, match="background beat reactor count"):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes, output_path=tmp_path / "out.mp4")
    timeline["beat_reactors"] = timeline["beat_reactors"][:1]
    timeline["beat_reactors"][0]["targets"][0]["amount"] = 2
    with pytest.raises(VmeFfmpegCompileError, match="amount"):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes, output_path=tmp_path / "out.mp4")
    timeline["beat_reactors"][0]["targets"][0]["amount"] = 1
    project["output"]["_background_beat_reactors"] = []
    with pytest.raises(VmeFfmpegCompileError, match="donor render context"):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes, output_path=tmp_path / "out.mp4")
