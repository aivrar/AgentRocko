"""Regression tests for Wave 8 verified fixes (VME, ExLlamaV3, SGLang, Stem Separation, Dependabot pins)."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import threading
import time
from types import SimpleNamespace
import wave

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.component_packs import validate_component_pack_lock
from agent_rocko.exllamav3_launch_bridge import configuration as exl3_bridge_configuration
from agent_rocko.inference_model_contracts import (
    ExllamaV3EngineOptions,
    InferenceModelContractError,
    SglangEngineOptions,
    compile_inference_engine_launch,
)
from agent_rocko.inference_model_worker import (
    InferenceModelWorkerProtocolError,
    InferencePrivateClient,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.media_audio_stem_separation import (
    StemSeparationRuntime,
    _discover_isolated_separator_python,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import VmeApplicationAuthority
from agent_rocko.vme_ffmpeg_compiler import (
    VmeMediaProbe,
    compile_vme_ffmpeg_plan,
    vme_ffmpeg_compiler_capabilities,
)
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, empty_vme_project
from agent_rocko.vme_speech_runtime import VmeSpeechBatchRuntime
from agent_rocko.vme_subtitles import (
    VmeSubtitleError,
    build_subtitle_clips,
    normalize_subtitle_cues,
    normalize_subtitle_style,
)
from agent_rocko.vme_track_mix import apply_track_mix

from .test_inference_model_contracts import _cache, _model, _runtime
from .test_specialized_inference_options import specialized


ROOT = Path(__file__).resolve().parents[2]


def _wav_bytes(frames: int = 800, sample_rate: int = 16_000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(sample_rate)
        stream.writeframes(struct.pack("<" + "h" * frames, *([0] * frames)))
    return buf.getvalue()


def _stem_ctx(*, cancel_event: threading.Event | None = None) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id="req-wave8-1",
        principal=ApplicationPrincipal.internal("owner-wave8", ("media:audio",)),
        cancel_event=cancel_event,
    )


def _two_clip_transition_project(
    tmp_path: Path,
    *,
    incoming_speed: float,
    incoming_in: float,
    transition_duration: float = 1.0,
    fps: int = 30,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    a = store.put_bytes(b"video-a", media_type="video/mp4", producer="test")
    b = store.put_bytes(b"video-b", media_type="video/mp4", producer="test")
    project = empty_vme_project()
    project["output"].update(width=320, height=180, fps=fps, threads=1)
    project["media_bin"] = [
        {
            "media_id": "m-a",
            "artifact_id": a.artifact_id,
            "sha256": a.sha256,
            "size_bytes": a.size_bytes,
            "media_type": a.media_type,
        },
        {
            "media_id": "m-b",
            "artifact_id": b.artifact_id,
            "sha256": b.sha256,
            "size_bytes": b.size_bytes,
            "media_type": b.media_type,
        },
    ]
    project["timeline"]["clips"] = [
        {
            "id": "clip-a",
            "type": "video",
            "track": 0,
            "media_id": "m-a",
            "timeline_start": 0.0,
            "duration": 3.0,
            "in_time": 0.0,
        },
        {
            "id": "clip-b",
            "type": "video",
            "track": 0,
            "media_id": "m-b",
            "timeline_start": 3.0,
            "duration": 3.0,
            "in_time": incoming_in,
            "speed": incoming_speed,
        },
    ]
    project["timeline"]["transition_pairs"] = [
        {
            "schema": "vme.transition-pair/1",
            "from_clip_id": "clip-a",
            "to_clip_id": "clip-b",
            "type": "dissolve",
            "duration": transition_duration,
        }
    ]
    paths = {
        "m-a": store.root / a.relative_path,
        "m-b": store.root / b.relative_path,
    }
    probes = {
        "m-a": VmeMediaProbe(a.artifact_id, True, True, 320, 180, 12.0, float(fps)),
        "m-b": VmeMediaProbe(b.artifact_id, True, True, 320, 180, 12.0, float(fps)),
    }
    return compile_vme_ffmpeg_plan(
        project,
        source_paths=paths,
        probes=probes,
        output_path=tmp_path / "out.mp4",
    )


# ---------------------------------------------------------------------------
# 1. CRITICAL (#2): VME transition preroll speed scaling
# ---------------------------------------------------------------------------


def test_vme_transition_preroll_scales_source_duration_for_fast_and_slow_speed(tmp_path: Path):
    # speed=2.0, full preroll available (source_in=3.0, duration=1.0 -> needs 2.0s source [1.0, 3.0])
    fast_full = _two_clip_transition_project(tmp_path / "fast_full", incoming_speed=2.0, incoming_in=3.0)
    assert "[2:v]trim=start=1.000000:end=3.000000,setpts=PTS-STARTPTS,setpts=PTS/2.000000,trim=duration=1.000000" in fast_full.filter_complex
    assert "[2:a]atrim=start=1.000000:end=3.000000,asetpts=PTS-STARTPTS,atempo=2.000000" in fast_full.filter_complex
    assert "[ain0silence]" not in fast_full.filter_complex

    # speed=2.0, partial preroll (source_in=1.0, duration=1.0 -> 1.0s source = 0.5s timeline + 0.5s prepad)
    fast_partial = _two_clip_transition_project(tmp_path / "fast_partial", incoming_speed=2.0, incoming_in=1.0)
    assert (
        "[2:v]trim=start=0.000000:end=1.000000,setpts=PTS-STARTPTS,"
        "setpts=PTS/2.000000,tpad=start_mode=clone:start_duration=0.500000,"
        "trim=duration=1.000000"
    ) in fast_partial.filter_complex
    assert "[2:a]atrim=start=0.000000:end=1.000000,asetpts=PTS-STARTPTS,atempo=2.000000" in fast_partial.filter_complex
    assert "anullsrc=r=48000:cl=stereo:d=0.500000[ain0silence]" in fast_partial.filter_complex

    # speed=0.5, full preroll (source_in=1.0, duration=1.0 -> needs 0.5s source [0.5, 1.0], no jump cut)
    slow_full = _two_clip_transition_project(tmp_path / "slow_full", incoming_speed=0.5, incoming_in=1.0)
    assert (
        "[2:v]trim=start=0.500000:end=1.000000,setpts=PTS-STARTPTS,"
        "setpts=PTS/0.500000,trim=duration=1.000000"
    ) in slow_full.filter_complex
    assert "[2:a]atrim=start=0.500000:end=1.000000,asetpts=PTS-STARTPTS,atempo=0.500000" in slow_full.filter_complex
    assert "[ain0silence]" not in slow_full.filter_complex


def test_vme_transition_preroll_fallback_minimal_slice_scales_by_speed(tmp_path: Path):
    # speed=2.0, source_in=0.0, fps=30 -> min_source = 0.05 * 2.0 = 0.10 -> 0.05s timeline + 0.95s prepad
    fast_zero = _two_clip_transition_project(tmp_path / "fast_zero", incoming_speed=2.0, incoming_in=0.0, fps=30)
    assert (
        "[2:v]trim=start=0.000000:end=0.100000,setpts=PTS-STARTPTS,"
        "setpts=PTS/2.000000,tpad=start_mode=clone:start_duration=0.950000,"
        "trim=duration=1.000000"
    ) in fast_zero.filter_complex
    assert "[2:a]atrim=start=0.000000:end=0.100000,asetpts=PTS-STARTPTS,atempo=2.000000" in fast_zero.filter_complex
    assert "anullsrc=r=48000:cl=stereo:d=0.950000[ain0silence]" in fast_zero.filter_complex

    # speed=0.5, source_in=0.0, fps=30 -> min_source = 0.05 * 0.5 = 0.025 -> 0.05s timeline + 0.95s prepad
    slow_zero = _two_clip_transition_project(tmp_path / "slow_zero", incoming_speed=0.5, incoming_in=0.0, fps=30)
    assert (
        "[2:v]trim=start=0.000000:end=0.025000,setpts=PTS-STARTPTS,"
        "setpts=PTS/0.500000,tpad=start_mode=clone:start_duration=0.950000,"
        "trim=duration=1.000000"
    ) in slow_zero.filter_complex
    assert "anullsrc=r=48000:cl=stereo:d=0.950000[ain0silence]" in slow_zero.filter_complex


# ---------------------------------------------------------------------------
# 2. HIGH (#3) & MEDIUM (#12): ExLlamaV3 cache_size multiple of 256 & cache env
# ---------------------------------------------------------------------------


def test_exllamav3_enforces_256_multiple_cache_size_and_sets_engine_caches(tmp_path: Path):
    base = specialized("exllamav3")
    with pytest.raises(InferenceModelContractError, match="multiple of 256"):
        replace(base, context_tokens=1000, capacity=1)
    with pytest.raises(InferenceModelContractError, match="multiple of 256"):
        replace(base, context_tokens=600, capacity=1)

    # context_tokens * capacity = 640 * 2 = 1280 (multiple of 256) is allowed
    valid = replace(base, context_tokens=640, capacity=2)
    assert (valid.context_tokens * valid.capacity) % 256 == 0

    runtime = _runtime(tmp_path, engine="exllamav3", build="exllamav3", component_id="inference.exllamav3")
    model = _model(tmp_path, valid)
    cache_root = _cache(tmp_path, "exllamav3")
    launch = compile_inference_engine_launch(valid, runtime, model, cache_root=cache_root)
    engine_cache = (cache_root / "inference" / "exllamav3").resolve()
    assert launch.environment["CUDA_MODULE_LOADING"] == "LAZY"
    assert launch.environment["XDG_CACHE_HOME"] == str(engine_cache / "xdg")
    assert launch.environment["TORCH_EXTENSIONS_DIR"] == str(engine_cache / "torch-extensions")
    assert launch.environment["TRITON_CACHE_DIR"] == str(engine_cache / "triton")
    assert launch.environment["TORCHINDUCTOR_CACHE_DIR"] == str(engine_cache / "torchinductor")

    # Launch bridge also rejects non-256 cache_size fail-closed before TabbyAPI Pydantic
    snap = tmp_path / "exl3-snap"
    snap.mkdir()
    bad_args = SimpleNamespace(
        model=str(snap),
        gpu_reserve_mib=2048,
        vram_budget_mib=12288,
        port=18500,
        context=1000,
        capacity=1,
        chunk_size=512,
        model_id="exl3-test",
    )
    with pytest.raises(ValueError, match="multiple of 256"):
        exl3_bridge_configuration(bad_args, total_vram_bytes=24 * 1024**3)

    good_args = SimpleNamespace(**{**bad_args.__dict__, "context": 640, "capacity": 2})
    cfg = exl3_bridge_configuration(good_args, total_vram_bytes=24 * 1024**3)
    assert cfg["model"]["cache_size"] == 1280
    assert isinstance(valid.engine_options, ExllamaV3EngineOptions)


# ---------------------------------------------------------------------------
# 3. HIGH (#4) & MEDIUM (#11): SGLang bundled launcher & sglang_context lower bound
# ---------------------------------------------------------------------------


def test_sglang_0521_bundled_launcher_and_pack_lock_use_launch_server():
    blob_path = ROOT / "config/product/component-pack-assets/sglang-0.5.21-portable-cli-launcher-jit-fixed.blob"
    pack_path = ROOT / "config/product/component-packs/inference.sglang-linux-x86_64.json"
    expected_sha = "7aaf657a8026a5b7a8bd23de99eebb8b399e332bbb9977aa2d2db55171c5d0ec"
    expected_size = 690

    lock = validate_component_pack_lock(json.loads(pack_path.read_text(encoding="utf-8")))
    row = next(item for item in lock["files"] if item["relative_path"] == "bin/sglang")
    assert row["size_bytes"] == expected_size
    assert row["sha256"] == expected_sha

    if blob_path.exists():
        raw = blob_path.read_bytes()
        assert b"\r\n" not in raw
        assert raw.endswith(b'exec "$runtime/python/bin/python3.12" -I -B -m sglang.launch_server "$@"\n')
        assert b'exec "$runtime/python/bin/sglang"' not in raw
        assert row["size_bytes"] == len(raw)
        assert row["sha256"] == hashlib.sha256(raw).hexdigest()


def test_sglang_launch_isolates_flashinfer_workspace_and_sets_wsl_library_path(tmp_path: Path, monkeypatch):
    cfg = replace(
        specialized("exllamav3"),
        engine="sglang",
        runtime_build="sglang",
        preset_ref="local.sglang-throughput",
        engine_options=SglangEngineOptions(),
    )
    cache = _cache(tmp_path, "sglang")
    monkeypatch.setattr("agent_rocko.inference_model_contracts.platform.system", lambda: "Linux")
    orig_is_file = Path.is_file

    def fake_is_file(self: Path) -> bool:
        if str(self).replace("\\", "/") == "/usr/lib/wsl/lib/libcuda.so":
            return True
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    compiled = compile_inference_engine_launch(
        cfg,
        runtime=_runtime(tmp_path, engine="sglang", build="sglang", component_id="inference.sglang"),
        model=_model(tmp_path, cfg),
        cache_root=cache,
        require_provisioned_cache=False,
    )
    engine_cache = (cache / "inference" / "sglang").resolve()
    assert compiled.environment["FLASHINFER_WORKSPACE_BASE"] == str(engine_cache / "flashinfer")
    assert compiled.environment["LIBRARY_PATH"] == "/usr/lib/wsl/lib"


@pytest.mark.parametrize("ctx_len,input_limit", [(512, 507), (516, 511), (520, 515), (32768, 32762)])
def test_sglang_context_readback_accepts_legal_small_contexts(monkeypatch, ctx_len, input_limit):
    client = InferencePrivateClient(port=18501, served_model_id="test/model")
    monkeypatch.setattr(
        client,
        "_get_json",
        lambda _: {
            "status": "ready",
            "served_model_name": "test/model",
            "context_length": ctx_len,
            "max_req_input_len": input_limit,
            "max_total_num_tokens": ctx_len * 2,
            "max_running_requests": 2,
            "internal_states": [{"effective_max_running_requests_per_dp": 2}],
        },
    )
    info = client.sglang_context(capacity=2)
    assert info["runtime_slot_context_tokens"] == input_limit
    assert info["runtime_capacity"] == 2


@pytest.mark.parametrize("ctx_len,bad_limit", [(512, 495), (512, 0), (32768, 256), (512, 513)])
def test_sglang_context_readback_still_rejects_invalid_input_limits(monkeypatch, ctx_len, bad_limit):
    client = InferencePrivateClient(port=18501, served_model_id="test/model")
    monkeypatch.setattr(
        client,
        "_get_json",
        lambda _: {
            "status": "ready",
            "served_model_name": "test/model",
            "context_length": ctx_len,
            "max_req_input_len": bad_limit,
            "max_total_num_tokens": max(ctx_len * 2, 1024),
            "max_running_requests": 2,
            "internal_states": [{"effective_max_running_requests_per_dp": 2}],
        },
    )
    with pytest.raises(InferenceModelWorkerProtocolError, match="SGLang context readback"):
        client.sglang_context(capacity=2)


# ---------------------------------------------------------------------------
# 4. HIGH (#8): Stem separation runtime discovery, op_id validation, env, cancel
# ---------------------------------------------------------------------------


def test_stem_separation_discovers_canonical_isolated_python_and_fallback(tmp_path: Path):
    # Canonical components/audio-separator/runtime/python/bin/python3.12
    state_a = tmp_path / "state_a"
    py_a = state_a / "components" / "audio-separator" / "runtime" / "python" / "bin" / "python3.12"
    py_a.parent.mkdir(parents=True)
    py_a.write_bytes(b"#!/bin/sh\n")
    assert _discover_isolated_separator_python(state_a) == py_a

    # Fallback components/audio.separator/runtime/python/bin/python3.12
    state_b = tmp_path / "state_b"
    py_b = state_b / "components" / "audio.separator" / "runtime" / "python" / "bin" / "python3.12"
    py_b.parent.mkdir(parents=True)
    py_b.write_bytes(b"#!/bin/sh\n")
    assert _discover_isolated_separator_python(state_b) == py_b


@pytest.mark.parametrize("bad_op", ["", "../escape", "a/b", "a\\b", "..", ".", "bad space", "x" * 161])
def test_stem_separation_rejects_invalid_operation_id_before_creating_job(tmp_path: Path, bad_op: str):
    store = ProductArtifactStore(tmp_path / "artifacts")
    src = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")
    models_root = tmp_path / "models"
    (models_root / "bs_roformer_vocals").mkdir(parents=True)
    (models_root / "bs_roformer_vocals" / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").write_bytes(b"w")

    rt = StemSeparationRuntime(
        artifact_store=store,
        work_root=tmp_path / "work",
        models_root=models_root,
        worker_runner=lambda *_: pytest.fail("worker must not run for invalid operation_id"),
    )
    with pytest.raises(ValueError, match="operation_id"):
        rt.separate(
            _stem_ctx(),
            {
                "source_artifact_id": src.artifact_id,
                "model_id": "bs_roformer_vocals",
                "operation_id": bad_op,
                "idempotency_key": "idem-bad-op",
            },
        )
    assert not (tmp_path / "work" / ".stem-scratch").exists()
    assert not (tmp_path / "work" / "stem-separation-jobs.sqlite3").exists()


def test_stem_separation_worker_env_and_cooperative_cancel(tmp_path: Path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    src = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")
    models_root = tmp_path / "models"
    (models_root / "bs_roformer_vocals").mkdir(parents=True)
    (models_root / "bs_roformer_vocals" / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").write_bytes(b"w")

    # 1. Verify worker env preserves LD_LIBRARY_PATH / Windows vars / XDG_CACHE_HOME / TORCH_HOME
    monkeypatch.setenv("LD_LIBRARY_PATH", "/usr/lib/wsl/lib:/opt/cuda/lib64")
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.delenv("TORCH_HOME", raising=False)
    captured_env: dict[str, str] = {}

    class _FakeProc:
        returncode = 0
        pid = 12345

        def __init__(self, cmd, **kwargs):
            captured_env.update(kwargs["env"])

        def poll(self):
            return 0

        def communicate(self, input=None, timeout=None):
            return json.dumps({"ok": True, "stems": {}}), ""

    rt = StemSeparationRuntime(
        artifact_store=store,
        work_root=tmp_path / "work",
        models_root=models_root,
        python_executable=Path(sys.executable),
    )
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr("agent_rocko.media_audio_stem_separation.subprocess.Popen", _FakeProc)
    rt._run_worker("op-env", {"device": "auto"}, scratch, timeout_seconds=10.0)
    assert captured_env["LD_LIBRARY_PATH"] == "/usr/lib/wsl/lib:/opt/cuda/lib64"
    assert Path(captured_env["XDG_CACHE_HOME"]).is_relative_to(scratch)
    assert Path(captured_env["TORCH_HOME"]).is_relative_to(scratch)
    for win_var in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT"):
        if os.environ.get(win_var):
            assert captured_env.get(win_var) == os.environ.get(win_var)

    # 2. Verify cooperative cancellation stops a slow real subprocess promptly
    monkeypatch.undo()
    slow_worker = tmp_path / "slow_worker.py"
    slow_worker.write_text(
        "import sys, time\nsys.stdin.readline()\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    real_popen = __import__("subprocess").Popen

    def _spawn_slow(cmd, **kwargs):
        return real_popen([sys.executable, "-I", "-B", str(slow_worker)], **kwargs)

    monkeypatch.setattr("agent_rocko.media_audio_stem_separation.subprocess.Popen", _spawn_slow)
    cancel_event = threading.Event()
    timer = threading.Timer(0.35, cancel_event.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(ApplicationServiceError) as exc:
            rt.separate(
                _stem_ctx(cancel_event=cancel_event),
                {
                    "source_artifact_id": src.artifact_id,
                    "model_id": "bs_roformer_vocals",
                    "stems": ["vocals"],
                    "operation_id": "op-coop-cancel",
                    "idempotency_key": "idem-coop-cancel",
                },
            )
    finally:
        timer.cancel()
    elapsed = time.monotonic() - started
    assert exc.value.code == "media.audio.stem_cancelled"
    assert exc.value.status == 409
    assert elapsed < 5.0
    assert "op-coop-cancel" not in rt._active_procs
    assert rt.status(_stem_ctx(), "op-coop-cancel")["state"] == "cancelled"


# ---------------------------------------------------------------------------
# 5. HIGH (#9): VME subtitle text_style parity with compiler
# ---------------------------------------------------------------------------


def test_vme_subtitle_style_accepts_all_compiler_text_style_fields(tmp_path: Path):
    style = normalize_subtitle_style(
        {
            "font_weight": "Bold",
            "line_spacing": 12,
            "max_chars_per_line": 42,
            "box_padding": 16,
            "shadow_offset": 4,
            "shadow_opacity": 0.75,
        }
    )
    assert style["font_weight"] == "bold"
    assert style["line_spacing"] == 12
    assert style["max_chars_per_line"] == 42
    assert style["box_padding"] == 16
    assert style["shadow_offset"] == 4
    assert style["shadow_opacity"] == 0.75

    # Every compiler-advertised text_style field is accepted by normalize_subtitle_style
    compiler_fields = set(vme_ffmpeg_compiler_capabilities()["text_style_fields"])
    assert set(style) == compiler_fields

    cues = normalize_subtitle_cues([{"start": 0.0, "end": 2.0, "text": "Styled subtitle line"}])
    clips = build_subtitle_clips(
        cues,
        track=2,
        start_offset_seconds=0.0,
        text_style=style,
        identity_namespace="a" * 16,
    )
    project = empty_vme_project()
    project["timeline"]["clips"] = list(clips)
    plan = compile_vme_ffmpeg_plan(project, source_paths={}, probes={}, output_path=tmp_path / "sub.mp4")
    assert "line_spacing=12" in plan.filter_complex
    assert "boxborderw=16" in plan.filter_complex
    assert "shadowx=4:shadowy=4" in plan.filter_complex
    assert "shadowcolor=0x000000@0.75" in plan.filter_complex


@pytest.mark.parametrize(
    "patch",
    [
        {"font_weight": "extrabold"},
        {"font_weight": 700},
        {"line_spacing": -1},
        {"line_spacing": 49},
        {"line_spacing": True},
        {"max_chars_per_line": 11},
        {"max_chars_per_line": 121},
        {"box_padding": -1},
        {"box_padding": 49},
        {"shadow_offset": 0},
        {"shadow_offset": 13},
        {"shadow_opacity": -0.01},
        {"shadow_opacity": 1.01},
        {"shadow_opacity": float("nan")},
    ],
)
def test_vme_subtitle_style_rejects_invalid_new_fields(patch):
    with pytest.raises(VmeSubtitleError):
        normalize_subtitle_style(patch)


# ---------------------------------------------------------------------------
# 6. MEDIUM (#17): VME speech runtime _duration handles N/A and zero-frame WAV
# ---------------------------------------------------------------------------


def test_vme_speech_duration_skips_na_stream_and_zero_frame_wav(tmp_path: Path, monkeypatch):
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    authority = VmeApplicationAuthority(
        projects, artifacts, tmp_path / "state" / "jobs" / "vme-app.sqlite3"
    )
    log_file = tmp_path / "probe.json"

    class _FakeRunner:
        def __init__(self):
            self.calls = 0

        def run(self, request, command, **kwargs):
            self.calls += 1
            return SimpleNamespace(status="completed", log_path=log_file)

    runner = _FakeRunner()
    runtime = VmeSpeechBatchRuntime(
        authority,
        DurableJobDocumentStore(tmp_path / "batches.sqlite3"),
        process_runner=runner,
        ffprobe_executable="ffprobe",
    )
    monkeypatch.setattr("agent_rocko.vme_speech_runtime.shutil.which", lambda _: "/usr/bin/ffprobe")
    ctx = ApplicationServiceContext(
        "req-dur", ApplicationPrincipal.internal("vme-owner", ("vme:timeline",))
    )

    # 1. Compressed audio where stream.duration == "N/A" and format.duration == "2.75"
    ogg = artifacts.put_bytes(b"OggS\x00dummy", media_type="audio/ogg", producer="test")
    log_file.write_text(
        json.dumps({"streams": [{"duration": "N/A"}], "format": {"duration": "2.75"}}),
        encoding="utf-8",
    )
    assert runtime._duration(ogg.artifact_id, ctx) == pytest.approx(2.75)

    # 2. Non-finite stream duration falls back to format duration
    log_file.write_text(
        json.dumps({"streams": [{"duration": "nan"}], "format": {"duration": "1.5"}}),
        encoding="utf-8",
    )
    assert runtime._duration(ogg.artifact_id, ctx) == pytest.approx(1.5)

    # 3. Both N/A raises timeline limit ValueError
    log_file.write_text(
        json.dumps({"streams": [{"duration": "N/A"}], "format": {"duration": "N/A"}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="timeline limit"):
        runtime._duration(ogg.artifact_id, ctx)

    # 4. Zero-frame WAV (nframes == 0) must NOT accept 0.0; falls through to ffprobe
    zero_wav = artifacts.put_bytes(_wav_bytes(frames=0, sample_rate=16_000), media_type="audio/wav", producer="test")
    log_file.write_text(
        json.dumps({"streams": [{"duration": "3.25"}], "format": {"duration": "3.25"}}),
        encoding="utf-8",
    )
    before = runner.calls
    assert runtime._duration(zero_wav.artifact_id, ctx) == pytest.approx(3.25)
    assert runner.calls == before + 1


# ---------------------------------------------------------------------------
# 7. MEDIUM (#18): VME track mix preserves donor clip track_muted on visual solo
# ---------------------------------------------------------------------------


def test_apply_track_mix_preserves_donor_clip_track_muted_under_visual_solo():
    timeline = {
        "tracks": [
            {"track": 0, "type": "video", "solo": True},
            {"track": 1, "type": "video"},
            {"track": 2, "type": "audio"},  # omits "muted"
            {"track": 3, "type": "audio", "muted": False},  # explicitly unmuted
        ]
    }
    clips = [
        {"id": "v-solo", "type": "video", "track": 0, "track_muted": True},
        {"id": "v-other", "type": "video", "track": 1},
        {"id": "a-donor-muted", "type": "audio", "track": 2, "track_muted": True},
        {"id": "a-explicit-unmute", "type": "audio", "track": 3, "track_muted": True},
    ]
    apply_track_mix(timeline, clips)
    assert clips[0]["track_muted"] is True
    assert clips[1]["track_muted"] is True
    assert clips[2]["track_muted"] is True
    assert clips[3]["track_muted"] is False


# ---------------------------------------------------------------------------
# 8. Dependabot candidate pins
# ---------------------------------------------------------------------------


def test_dependabot_candidate_requirement_pins():
    speecht5 = (ROOT / "packaging/linux/requirements/speecht5-engine-candidates.txt").read_text(encoding="utf-8")
    vllm = (ROOT / "packaging/linux/requirements/vllm-candidates.txt").read_text(encoding="utf-8")
    assert "pyarrow>=26.0.1,<27" in speecht5
    assert "vllm>=0.34.0,<0.35" in vllm
