"""End-to-end FFmpeg execution test for VME Pro Motion, Broadcast Graphics, focus_rect zoom, and sidechain audio ducking."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_rocko.artifact_budget import budget_status, budget_update
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan
from agent_rocko.vme_graphics import render_vme_graphic_png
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


def test_real_ffmpeg_end_to_end_render_with_graphic_focus_rect_and_ducking(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    pil_image = pytest.importorskip("PIL.Image")

    store = _make_store(tmp_path)
    vid_path = tmp_path / "src.mp4"
    vo_path = tmp_path / "vo.wav"
    mus_path = tmp_path / "mus.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid_path)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5", str(vo_path)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=3.0", str(mus_path)],
        check=True,
        capture_output=True,
    )

    m_vid = store.put_bytes(vid_path.read_bytes(), media_type="video/mp4", producer="test")
    m_vo = store.put_bytes(vo_path.read_bytes(), media_type="audio/wav", producer="test")
    m_mus = store.put_bytes(mus_path.read_bytes(), media_type="audio/wav", producer="test")

    # Verify full 1920x1080 2x-supersampled lower_third PNG rendering as well
    hd_bytes, hd_meta = render_vme_graphic_png({
        "template": "lower_third",
        "kicker": "ROCKO APPS",
        "title": "Build and run isolated apps inside Canvas",
        "subtitle": "Share native libraries without bloating the core.",
        "position": "bottom_left",
    })
    assert (hd_meta["width"], hd_meta["height"]) == (1920, 1080)
    assert pil_image.open(io.BytesIO(hd_bytes)).size == (1920, 1080)

    lt_bytes, _ = render_vme_graphic_png({
        "template": "lower_third",
        "width": 640,
        "height": 360,
        "kicker": "LIVE DEMO",
        "title": "Real VME Pro Render",
    })
    m_lt = store.put_bytes(lt_bytes, media_type="image/png", producer="test")

    project = empty_vme_project()
    project["output"].update({"width": 640, "height": 360, "fps": 24})
    project["media_bin"] = [
        {"media_id": "m-vid", "artifact_id": m_vid.artifact_id, "media_type": "video/mp4"},
        {"media_id": "m-lt", "artifact_id": m_lt.artifact_id, "media_type": "image/png"},
        {"media_id": "m-vo", "artifact_id": m_vo.artifact_id, "media_type": "audio/wav"},
        {"media_id": "m-mus", "artifact_id": m_mus.artifact_id, "media_type": "audio/wav"},
    ]
    project["timeline"]["tracks"] = [
        {"track": 0, "type": "video", "name": "Graphic Overlay"},
        {"track": 1, "type": "video", "name": "Base Video"},
        {"track": 2, "type": "audio", "name": "Voice", "quality": "voice"},
        {"track": 3, "type": "audio", "name": "Music", "quality": "music"},
    ]
    project["timeline"]["audio_ducking"] = {"enabled": True, "threshold": 0.03, "ratio": 8.0, "attack_ms": 20, "release_ms": 150}
    project["timeline"]["clips"] = [
        {
            "id": "v1",
            "type": "video",
            "media_id": "m-vid",
            "track": 1,
            "timeline_start": 0.0,
            "in_time": 0.0,
            "out_time": 2.0,
            "duration": 2.0,
            "speed": 1.5,
            "focus_rect": {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5, "ease_in_s": 0.4, "ease_out_s": 0.4},
        },
        {
            "id": "g1",
            "type": "image",
            "media_id": "m-lt",
            "track": 0,
            "timeline_start": 0.2,
            "in_time": 0.0,
            "out_time": 1.6,
            "duration": 1.6,
            "intro": {"type": "fade", "duration": 0.2},
            "outro": {"type": "fade", "duration": 0.2},
        },
        {
            "id": "vo1",
            "type": "audio",
            "media_id": "m-vo",
            "track": 2,
            "timeline_start": 0.25,
            "in_time": 0.0,
            "out_time": 1.25,
            "duration": 1.25,
        },
        {
            "id": "mus1",
            "type": "audio",
            "media_id": "m-mus",
            "track": 3,
            "timeline_start": 0.0,
            "in_time": 0.0,
            "out_time": 2.0,
            "duration": 2.0,
        },
    ]
    probes = {
        "m-vid": VmeMediaProbe(m_vid.artifact_id, True, False, 640, 360, 4.0, 24.0),
        "m-lt": VmeMediaProbe(m_lt.artifact_id, True, False, 640, 360, None, None),
        "m-vo": VmeMediaProbe(m_vo.artifact_id, False, True, 0, 0, 1.5, None),
        "m-mus": VmeMediaProbe(m_mus.artifact_id, False, True, 0, 0, 3.0, None),
    }
    paths = {
        "m-vid": str(store.resolve_verified_path(m_vid.artifact_id)[1]),
        "m-lt": str(store.resolve_verified_path(m_lt.artifact_id)[1]),
        "m-vo": str(store.resolve_verified_path(m_vo.artifact_id)[1]),
        "m-mus": str(store.resolve_verified_path(m_mus.artifact_id)[1]),
    }
    out_mp4 = tmp_path / "rendered.mp4"
    plan = compile_vme_ffmpeg_plan(project, probes=probes, source_paths=paths, output_path=out_mp4)
    proc = subprocess.run(plan.arguments, capture_output=True, text=True)
    assert proc.returncode == 0, f"FFmpeg failed: {proc.stderr}"
    assert out_mp4.exists()
    assert out_mp4.stat().st_size > 10_000
