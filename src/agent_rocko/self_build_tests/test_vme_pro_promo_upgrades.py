"""Tests for VME Pro Motion, Broadcast Graphics, UI Region-Zoom, Speed Ramps, and Sidechain Audio Ducking."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from agent_rocko.artifact_budget import budget_status, budget_update
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import _COMMAND_TYPES, _timeline_transform
from agent_rocko.vme_ffmpeg_compiler import (
    VmeFfmpegCompileError,
    VmeMediaProbe,
    compile_vme_ffmpeg_plan,
    vme_ffmpeg_compiler_capabilities,
)
from agent_rocko.vme_graphics import GRAPHIC_TEMPLATES, render_vme_graphic_png
from agent_rocko.vme_project_store import empty_vme_project


def _make_store(tmp_path: Path) -> ProductArtifactStore:
    store = ProductArtifactStore(tmp_path / "artifacts")
    current = budget_status(store)
    budget_update(
        store,
        {**current["policy"], "minimum_free_bytes": 0},
        expected_policy_sha256=current["policy_sha256"],
    )
    return store


def _dummy_project_with_clips(clips, media_bin, *, tracks=None, audio_ducking=None):
    project = empty_vme_project()
    project["media_bin"] = list(media_bin)
    project["timeline"]["clips"] = list(clips)
    if tracks is not None:
        project["timeline"]["tracks"] = list(tracks)
    if audio_ducking is not None:
        project["timeline"]["audio_ducking"] = dict(audio_ducking)
    return project


def _try_import_pil_image():
    try:
        from PIL import Image  # type: ignore[import-not-found]
        return Image
    except ImportError:
        return None


class VmeProPromoUpgradesTest(unittest.TestCase):
    def test_vme_graphics_all_four_templates_and_mascot_composite(self) -> None:
        Image = _try_import_pil_image()
        if Image is None:
            self.skipTest("Pillow (PIL) is not installed")
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            store = _make_store(tmp_path)
            mascot_img = Image.new("RGBA", (256, 256), (49, 89, 255, 255))
            buf = io.BytesIO()
            mascot_img.save(buf, format="PNG")
            mascot_manifest = store.put_bytes(buf.getvalue(), media_type="image/png", producer="test")

            # 1. lower_third (compact size for fast low-memory self-build sandbox qualification)
            lt_bytes, lt_meta = render_vme_graphic_png({
                "template": "lower_third",
                "width": 640,
                "height": 360,
                "kicker": "ROCKO APPS",
                "title": "Build and run isolated apps inside Canvas",
                "subtitle": "Share native libraries without bloating the core.",
                "position": "bottom_left",
            })
            self.assertEqual(lt_meta["template"], "lower_third")
            self.assertEqual((lt_meta["width"], lt_meta["height"]), (640, 360))
            lt_im = Image.open(io.BytesIO(lt_bytes))
            self.assertEqual(lt_im.mode, "RGBA")
            self.assertEqual(lt_im.size, (640, 360))
            self.assertEqual(lt_im.getpixel((10, 10))[3], 0)

            # 2. hero_card with real CAS image composited cleanly
            hc_bytes, hc_meta = render_vme_graphic_png(
                {
                    "template": "hero_card",
                    "width": 640,
                    "height": 360,
                    "badge_text": "LOCAL · MODULAR · OPEN",
                    "title": "AGENTS AT WORK.",
                    "subtitle": "Multi-agent teams, Canvas apps, and multi-GPU creative tools.",
                    "cta": "github.com/aivrar/AgentRocko",
                    "image_artifact_id": mascot_manifest.artifact_id,
                },
                artifacts=store,
            )
            self.assertEqual(hc_meta["template"], "hero_card")
            self.assertEqual(Image.open(io.BytesIO(hc_bytes)).size, (640, 360))

            # 3. spotlight_frame: outside rect is dimmed, inside cutout is fully transparent
            sp_bytes, sp_meta = render_vme_graphic_png({
                "template": "spotlight_frame",
                "width": 640,
                "height": 360,
                "rect": {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5},
                "dim_opacity": 0.7,
                "title": "Live Piano Roll",
                "subtitle": "Click notes to synthesize stereo WAV locally",
            })
            self.assertEqual(sp_meta["template"], "spotlight_frame")
            sp_im = Image.open(io.BytesIO(sp_bytes))
            self.assertGreater(sp_im.getpixel((10, 10))[3], 120)
            self.assertEqual(sp_im.getpixel((320, 180))[3], 0)

            # 4. flow_card
            fl_bytes, fl_meta = render_vme_graphic_png({
                "template": "flow_card",
                "width": 640,
                "height": 360,
                "title": "How Agent Rocko Ships Verified Work",
                "subtitle": "Isolated copies, independent review, automated tests",
                "steps": [
                    {"tag": "01", "title": "Plan", "description": "Break goals into scoped tasks"},
                    {"tag": "02", "title": "Parallel Build", "description": "Workers edit isolated copies"},
                    {"tag": "03", "title": "Cross-Review", "description": "Second provider verifies diffs"},
                    {"tag": "04", "title": "Ship Live", "description": "Tests pass and deploy atomically"},
                ],
            })
            self.assertEqual(fl_meta["template"], "flow_card")
            self.assertEqual(Image.open(io.BytesIO(fl_bytes)).size, (640, 360))

    def test_text_style_padding_wrapping_bold_and_shadow_compile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            project = _dummy_project_with_clips(
                clips=[
                    {
                        "id": "txt-1",
                        "type": "text",
                        "track": 2,
                        "timeline_start": 0.0,
                        "in_time": 0.0,
                        "out_time": 4.0,
                        "duration": 4.0,
                        "text": "Agent Rocko runs multi-agent teams and modular Canvas apps locally on Windows.",
                        "text_style": {
                            "font_family": "DejaVu Sans",
                            "font_weight": "bold",
                            "font_size": 44,
                            "color": "#ffffff",
                            "box": True,
                            "box_color": "#0b0d0f",
                            "box_opacity": 0.85,
                            "box_padding": 18,
                            "line_spacing": 10,
                            "max_chars_per_line": 26,
                            "shadow": True,
                            "shadow_offset": 4,
                            "shadow_opacity": 0.75,
                        },
                    }
                ],
                media_bin=[],
            )
            plan = compile_vme_ffmpeg_plan(
                project,
                probes={},
                source_paths={},
                output_path=tmp_path / "out.mp4",
            )
            fg = plan.filter_complex
            self.assertIn("font='DejaVu Sans Bold'", fg)
            self.assertIn("boxborderw=18", fg)
            self.assertIn("line_spacing=10", fg)
            self.assertIn("shadowx=4:shadowy=4", fg)
            self.assertIn("shadowcolor=0x000000@0.75", fg)
            self.assertEqual(len(plan.auxiliary_files), 1)
            wrapped = plan.auxiliary_files[0].content.decode("utf-8")
            self.assertIn("\n", wrapped)
            self.assertTrue(all(len(line) <= 26 for line in wrapped.splitlines()))

    def test_focus_rect_speed_ramp_and_audio_ducking_compile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            v_art = "sha256:" + "a" * 64
            voice_art = "sha256:" + "b" * 64
            music_art = "sha256:" + "c" * 64
            media_bin = [
                {"media_id": "m-vid", "artifact_id": v_art, "media_type": "video/mp4"},
                {"media_id": "m-vo", "artifact_id": voice_art, "media_type": "audio/wav"},
                {"media_id": "m-mus", "artifact_id": music_art, "media_type": "audio/wav"},
            ]
            tracks = [
                {"track": 0, "type": "video", "name": "Video"},
                {"track": 1, "type": "audio", "name": "Voice", "quality": "voice"},
                {"track": 2, "type": "audio", "name": "Music", "quality": "music"},
            ]
            clips = [
                {
                    "id": "v1",
                    "type": "video",
                    "media_id": "m-vid",
                    "track": 0,
                    "timeline_start": 0.0,
                    "in_time": 0.0,
                    "out_time": 4.0,
                    "duration": 4.0,
                    "speed": 2.0,
                    "focus_rect": {"x": 0.2, "y": 0.3, "w": 0.5, "h": 0.5, "ease_in_s": 0.5, "ease_out_s": 0.5},
                },
                {
                    "id": "vo1",
                    "type": "audio",
                    "media_id": "m-vo",
                    "track": 1,
                    "timeline_start": 0.5,
                    "in_time": 0.0,
                    "out_time": 2.5,
                    "duration": 2.5,
                },
                {
                    "id": "mus1",
                    "type": "audio",
                    "media_id": "m-mus",
                    "track": 2,
                    "timeline_start": 0.0,
                    "in_time": 0.0,
                    "out_time": 4.0,
                    "duration": 4.0,
                },
            ]
            probes = {
                "m-vid": VmeMediaProbe(v_art, True, True, 1920, 1080, 12.0, 30.0),
                "m-vo": VmeMediaProbe(voice_art, False, True, 0, 0, 5.0, None),
                "m-mus": VmeMediaProbe(music_art, False, True, 0, 0, 10.0, None),
            }
            paths = {
                "m-vid": str(tmp_path / "vid.mp4"),
                "m-vo": str(tmp_path / "vo.wav"),
                "m-mus": str(tmp_path / "mus.wav"),
            }

            project = _dummy_project_with_clips(
                clips,
                media_bin,
                tracks=tracks,
                audio_ducking={"enabled": True, "threshold": 0.03, "ratio": 8.0, "attack_ms": 30, "release_ms": 250},
            )
            plan = compile_vme_ffmpeg_plan(project, probes=probes, source_paths=paths, output_path=tmp_path / "out.mp4")
            fg = plan.filter_complex
            self.assertIn("setpts=PTS/2.000000", fg)
            self.assertIn("atempo=2.000000", fg)
            self.assertIn("crop=w=1920:h=1080:", fg)
            self.assertIn("sidechaincompress=threshold=0.0300:ratio=8.000:attack=30.00:release=250.00:makeup=1.000[amusic_ducked]", fg)

            project_off = _dummy_project_with_clips(clips, media_bin, tracks=tracks, audio_ducking={"enabled": False})
            plan_off = compile_vme_ffmpeg_plan(project_off, probes=probes, source_paths=paths, output_path=tmp_path / "out2.mp4")
            self.assertNotIn("sidechaincompress", plan_off.filter_complex)

            bad = _dummy_project_with_clips([{**clips[0], "speed": 9.0}], media_bin, tracks=tracks)
            with self.assertRaises(VmeFfmpegCompileError):
                compile_vme_ffmpeg_plan(bad, probes={"m-vid": probes["m-vid"]}, source_paths={"m-vid": paths["m-vid"]}, output_path=tmp_path / "bad.mp4")

    def test_timeline_commands_add_graphic_card_and_set_audio_ducking(self) -> None:
        self.assertIn("add_graphic_card", _COMMAND_TYPES)
        self.assertIn("set_audio_ducking", _COMMAND_TYPES)
        caps = vme_ffmpeg_compiler_capabilities()
        self.assertEqual(tuple(caps["graphics_templates"]), GRAPHIC_TEMPLATES)
        self.assertTrue(caps["focus_rect_supported"])
        self.assertTrue(caps["audio_ducking_supported"])

        with tempfile.TemporaryDirectory() as td:
            store = _make_store(Path(td))
            project = empty_vme_project()
            project, _affected_d, inv_d = _timeline_transform(
                {"type": "set_audio_ducking", "enabled": True, "ratio": 7.0},
                store,
            )(project)
            self.assertTrue(project["timeline"]["audio_ducking"]["enabled"])
            self.assertEqual(project["timeline"]["audio_ducking"]["ratio"], 7.0)
            project, _, _ = _timeline_transform(inv_d, store)(project)
            self.assertNotIn("audio_ducking", project["timeline"])

            if _try_import_pil_image() is None:
                return
            project, _affected, inverse = _timeline_transform(
                {
                    "type": "add_graphic_card",
                    "template": "lower_third",
                    "title": "Rocko DAW",
                    "subtitle": "Built-in synth + MIDI piano roll",
                    "track": 0,
                    "timeline_start": 1.0,
                    "duration": 3.0,
                },
                store,
            )(project)
            self.assertEqual(len(project["media_bin"]), 1)
            self.assertEqual(len(project["timeline"]["clips"]), 1)
            self.assertEqual(project["timeline"]["clips"][0]["type"], "image")
            self.assertEqual(inverse["type"], "remove_media")

    def test_studio_beat_presets_ease_out_curve_and_highlight_pop_compile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            media_bin = [{"media_id": "m-img", "artifact_id": "sha256:" + "d" * 64, "media_type": "image/png"}]
            clips = [
                {
                    "id": "c1",
                    "type": "image",
                    "media_id": "m-img",
                    "track": 0,
                    "timeline_start": 0.0,
                    "in_time": 0.0,
                    "out_time": 4.0,
                    "duration": 4.0,
                }
            ]
            project = _dummy_project_with_clips(clips, media_bin, tracks=[{"track": 0, "type": "video", "name": "V"}])
            project["timeline"]["beat_sources"] = [
                {"id": "grid", "mode": "manual_bpm", "bpm": 128.0, "offset": 0.0, "duration": 4.0, "time_signature": [4, 4]}
            ]
            project["timeline"]["beat_reactors"] = [
                {
                    "id": "br_studio",
                    "enabled": True,
                    "source_id": "grid",
                    "scope": "clip",
                    "target_clip_id": "c1",
                    "preset": "studio_punch",
                    "triggers": {"beat_filter": "all", "division": "beat", "phase_offset": 0.0, "min_strength": 0.0},
                    "response": {"attack": 0.06, "release": 0.28, "smooth": 0.2, "intensity": 1.0, "randomness": 0.0, "curve": "ease_out"},
                }
            ]
            probes = {"m-img": VmeMediaProbe("sha256:" + "d" * 64, True, False, 1920, 1080, None, None)}
            paths = {"m-img": str(tmp_path / "hero.png")}
            plan = compile_vme_ffmpeg_plan(project, probes=probes, source_paths=paths, output_path=tmp_path / "out.mp4")
            fg = plan.filter_complex
            self.assertIn("eq=gamma='1+0.28*(", fg)
            self.assertIn("flags=lanczos:eval=frame", fg)
            self.assertIn("*(3-2*", fg)
            self.assertNotIn("eq=brightness='min(0.95", fg)


if __name__ == "__main__":
    unittest.main()
