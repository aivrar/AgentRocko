"""AI quality pre-render helpers for upscaling and FPS interpolation.

The timeline renderer stays ffmpeg based. This module prepares temporary clips
when a selected ONNX model can run, then bridge_tools renders those clips with
the normal compositor, transitions, audio filters, and output encoder.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import time
import hashlib
import uuid
from pathlib import Path

import bridge_models
from bridge_core import CACHE_DIR, ffmpeg_cmd, log, run
from bridge_reliability import env_int


AI_CACHE_DIR = CACHE_DIR / "ai_quality"
AI_CACHE_DIR.mkdir(exist_ok=True)


# Per-clip AI work caps. RIFE multiplies the frame count and Real-ESRGAN blows
# each frame up to 16x pixels, so an unbounded long/high-res clip can extract
# tens of thousands of multi-megapixel PNGs and fill the WSL VHDX. Above these
# caps the clip falls back to ffmpeg scaling (auto modes) or errors (strict).
MAX_AI_FRAMES = env_int("VME_AI_MAX_FRAMES", 3600, 1, 100_000)  # ~2min@30 / 1min@60
MAX_AI_OUTPUT_PIXELS = env_int("VME_AI_MAX_PIXELS", 7680 * 4320, 65_536, 268_435_456)
AI_DISK_HEADROOM_BYTES = env_int("VME_AI_DISK_HEADROOM_MB", 1024, 128, 1_048_576) * 1024 * 1024

GPU_ORT_PROVIDERS = [
    "CUDAExecutionProvider",
    "DmlExecutionProvider",
    "ROCMExecutionProvider",
    "TensorrtExecutionProvider",
    "OpenVINOExecutionProvider",
    "CoreMLExecutionProvider",
]


def _lazy_runtime():
    import numpy as np
    import onnxruntime as ort
    from PIL import Image
    return np, ort, Image


def available_ort_providers() -> list[str]:
    try:
        _np, ort, _Image = _lazy_runtime()
        return list(ort.get_available_providers())
    except Exception:
        return []


def has_gpu_provider() -> bool:
    providers = set(available_ort_providers())
    return any(p in providers for p in GPU_ORT_PROVIDERS)


def _ort_provider_order(prefer_gpu: bool) -> list[str]:
    _np, ort, _Image = _lazy_runtime()
    available = list(ort.get_available_providers())
    if not prefer_gpu:
        return ["CPUExecutionProvider"] if "CPUExecutionProvider" in available else available
    ordered = [p for p in GPU_ORT_PROVIDERS if p in available]
    if "AzureExecutionProvider" in available:
        ordered.append("AzureExecutionProvider")
    if "CPUExecutionProvider" in available:
        ordered.append("CPUExecutionProvider")
    return ordered or available


def _model_payload(model_id: str, suffix: str, meta: dict | None = None) -> Path | None:
    model = meta or _model_meta(model_id) or {}
    if not model.get("installed"):
        return None
    root = Path(str(model.get("path") or ""))
    if not root.exists():
        return None
    files = [
        p for p in root.rglob(f"*{suffix}")
        if p.is_file() and ".cache" not in p.parts
    ]
    return files[0] if files else None


def _model_meta(model_id: str) -> dict | None:
    for item in bridge_models.list_models():
        if item.get("id") == model_id:
            return item
    return None


def _best_onnx_upscale_model(
    requested: str,
) -> tuple[str | None, Path | None, dict | None]:
    candidates = []
    if requested:
        candidates.append(requested)
    candidates += ["realesrgan-x4plus-onnx"]
    for model_id in dict.fromkeys(candidates):
        meta = _model_meta(model_id)
        if not meta or meta.get("task") != "upscale":
            continue
        if meta.get("runtime") != "onnxruntime":
            continue
        if not meta.get("installed"):
            continue
        path = _model_payload(model_id, ".onnx", meta)
        if meta and meta.get("installed") and path and path.exists():
            return model_id, path, meta
    return None, None, None


def _best_rife_model(
    requested: str,
) -> tuple[str | None, Path | None, dict | None]:
    candidates = [requested or "rife-fp32-onnx", "rife-fp32-onnx"]
    for model_id in dict.fromkeys(candidates):
        meta = _model_meta(model_id)
        if not meta or meta.get("task") != "fps":
            continue
        if not meta.get("installed"):
            continue
        path = _model_payload(model_id, ".onnx", meta)
        if meta and meta.get("installed") and path and path.exists():
            return model_id, path, meta
    return None, None, None


def _clip_needs_upscale(probe: dict, out_w: int, out_h: int) -> bool:
    src_w = int(probe.get("width") or 0)
    src_h = int(probe.get("height") or 0)
    return bool(src_w and src_h and int(out_w) * int(out_h) > src_w * src_h * 1.08)


def _clip_needs_fps(probe: dict, out_fps: int) -> bool:
    src_fps = float(probe.get("fps") or 0.0)
    return bool(src_fps and out_fps > src_fps + 0.5)


def _ai_capacity_error(probe: dict, duration: float, source_fps: float, out_fps: int,
                       apply_rife: bool, apply_upscale: bool) -> str | None:
    """Reason string if AI prep for this clip would blow past the frame /
    pixel / free-disk caps, else None."""
    final_fps = out_fps if apply_rife else source_fps
    peak_frames = int(math.ceil(max(0.05, duration) * max(1.0, source_fps, final_fps)))
    if peak_frames > MAX_AI_FRAMES:
        return (f"{peak_frames} frames over cap {MAX_AI_FRAMES} "
                f"({duration:.1f}s @ {final_fps:.0f}fps)")
    src_w = int(probe.get("width") or 0)
    src_h = int(probe.get("height") or 0)
    out_pixels = (src_w * 4) * (src_h * 4) if apply_upscale else max(1, src_w * src_h)
    if out_pixels > MAX_AI_OUTPUT_PIXELS:
        return (f"{out_pixels}px/frame over cap {MAX_AI_OUTPUT_PIXELS} "
                f"(source {src_w}x{src_h}{', 4x' if apply_upscale else ''})")
    # Rough temp-disk estimate: peak_frames * out_pixels * ~1.5 B (compressed
    # PNG) * 2 (the staged duplicate in _encode_frames), plus headroom.
    est_bytes = int(peak_frames * out_pixels * 1.5 * 2)
    try:
        free = shutil.disk_usage(str(AI_CACHE_DIR)).free
    except OSError:
        free = None
    if free is not None and est_bytes + AI_DISK_HEADROOM_BYTES > free:
        return (f"~{est_bytes // (1024 * 1024)}MB temp over free disk "
                f"{free // (1024 * 1024)}MB (+{AI_DISK_HEADROOM_BYTES // (1024 * 1024)}MB headroom)")
    return None


def _purge_frame_dirs(work_dir: Path, keep: Path | None = None) -> None:
    """Delete everything in a clip work dir except `keep` (the prepared mp4).
    Reclaims the bulk PNG temp data the moment the mp4 is encoded."""
    try:
        for child in work_dir.iterdir():
            if keep is not None and child == keep:
                continue
            try:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
            except OSError:
                pass
    except OSError:
        pass


def collect_work_dirs(clips: list[dict]) -> list[Path]:
    """Unique AI work dirs referenced by prepared clips (paths under
    AI_CACHE_DIR), so render_timeline can remove them after the render has
    consumed the prepared mp4s."""
    dirs: list[Path] = []
    seen: set[str] = set()
    base = AI_CACHE_DIR.resolve()
    for c in clips or []:
        p = str(c.get("path") or "")
        if not p:
            continue
        try:
            path = Path(p).resolve()
            path.relative_to(base)
        except (ValueError, OSError):
            continue
        key = str(path.parent)
        if key not in seen:
            seen.add(key)
            dirs.append(path.parent)
    return dirs


def cleanup_work_dirs(dirs: list[Path]) -> None:
    """rmtree the given AI work dirs (best-effort, confined to AI_CACHE_DIR)."""
    base = AI_CACHE_DIR.resolve()
    for d in dirs or []:
        try:
            d.resolve().relative_to(base)
        except (ValueError, OSError):
            continue
        shutil.rmtree(d, ignore_errors=True)


def sweep_cache() -> int:
    """Remove all leftover AI work dirs — a crash/leftover backstop meant to
    run at startup, when no render is in flight. Returns the count removed."""
    removed = 0
    try:
        for child in AI_CACHE_DIR.iterdir():
            try:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
                removed += 1
            except OSError:
                pass
    except OSError:
        pass
    return removed


def _emit(progress_callback, phase: str, progress: float, clip_index: int) -> None:
    if not progress_callback:
        return
    try:
        progress_callback({
            "phase": phase,
            # AI prep occupies the first 40% of the job bar; the encode phase
            # then runs 40→100%, so the single progress number stays monotonic
            # instead of climbing to ~100% and snapping back to 0. (Audit L18)
            "progress": max(0.0, min(40.0, round(float(progress) * 0.4, 1))),
            "clip": clip_index,
        })
    except Exception:
        pass


def _check_cancel(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("render canceled")


def _is_cancel(exc, cancel_event) -> bool:
    """True if `exc` is a cancellation (so it must propagate, never be
    swallowed by a per-feature fallback)."""
    return (str(exc) == "render canceled"
            or (cancel_event is not None and cancel_event.is_set()))


def _work_dir(prefix: str, job_id: str, clip_identity: str, clip_index: int) -> Path:
    """Create a collision-free directory scoped to job and clip identity."""
    job_token = "".join(ch for ch in str(job_id).lower() if ch in "0123456789abcdef")[:32]
    if len(job_token) < 12:
        job_token = hashlib.sha256(str(job_id).encode("utf-8", errors="replace")).hexdigest()[:16]
    clip_token = hashlib.sha256(
        str(clip_identity).encode("utf-8", errors="replace")
    ).hexdigest()[:12]
    attempt_token = uuid.uuid4().hex[:12]
    path = AI_CACHE_DIR / (
        f"{prefix}_{job_token}_{int(clip_index):05d}_{clip_token}_{attempt_token}"
    )
    path.mkdir(parents=True, exist_ok=True)
    return path


def _run_ffmpeg_cancelable(cmd: list[str], timeout: float, cancel_event):
    """Run an ffmpeg command, polling cancel_event so a cancel terminates the
    process promptly instead of waiting out the (long) timeout. Returns
    (stdout, stderr, rc); rc=-2 on cancel, -1 on timeout. Falls back to the
    simple blocking runner when there's nothing to cancel. (Audit L29)"""
    if cancel_event is None:
        return run(cmd, timeout=timeout)
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        return "", str(e), -127
    t0 = time.perf_counter()
    while True:
        if cancel_event.is_set():
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            return "", "render canceled", -2
        if timeout and time.perf_counter() - t0 > timeout:
            try:
                proc.kill()
            except Exception:
                pass
            return "", "timeout", -1
        try:
            out, err = proc.communicate(timeout=0.2)
            return out or "", err or "", proc.returncode
        except subprocess.TimeoutExpired:
            continue


def _extract_frames(src: str, start: float, duration: float, fps: float,
                    out_dir: Path, cancel_event=None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / "frame_%08d.png")
    cmd = [
        ffmpeg_cmd(), "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, start):.3f}",
        "-t", f"{max(0.05, duration):.3f}",
        "-i", src,
        "-vf", f"fps={max(1.0, fps):.6f}",
        "-start_number", "0",
        pattern,
    ]
    out, err, rc = _run_ffmpeg_cancelable(
        cmd, timeout=max(120, duration * 30), cancel_event=cancel_event)
    if rc == -2:
        raise RuntimeError("render canceled")
    if rc != 0:
        raise RuntimeError(f"frame extract failed: {err or out or rc}")
    frames = sorted(out_dir.glob("frame_*.png"))
    if not frames:
        raise RuntimeError("frame extract produced no frames")
    return frames


def _pad_nchw(arr, multiple: int):
    np, _ort, _Image = _lazy_runtime()
    h, w = arr.shape[-2], arr.shape[-1]
    ph = int(math.ceil(h / multiple) * multiple)
    pw = int(math.ceil(w / multiple) * multiple)
    if ph == h and pw == w:
        return arr, h, w
    padded = np.pad(arr, ((0, 0), (0, 0), (0, ph - h), (0, pw - w)), mode="edge")
    return padded, h, w


def _image_to_nchw(path: Path):
    np, _ort, Image = _lazy_runtime()
    img = Image.open(path).convert("RGB")
    arr = np.asarray(img).astype("float32") / 255.0
    return arr.transpose(2, 0, 1)[None, :, :, :], img.size


def _save_nchw_rgb(arr, path: Path, crop_h: int | None = None, crop_w: int | None = None) -> None:
    np, _ort, Image = _lazy_runtime()
    if arr.ndim == 4:
        arr = arr[0]
    if crop_h is not None and crop_w is not None:
        arr = arr[:, :crop_h, :crop_w]
    arr = np.clip(arr, 0.0, 1.0)
    img = (arr.transpose(1, 2, 0) * 255.0 + 0.5).astype("uint8")
    Image.fromarray(img, "RGB").save(path)


def _rife_mid(sess, input_name: str, a_path: Path, b_path: Path):
    np, _ort, _Image = _lazy_runtime()
    a, _size = _image_to_nchw(a_path)
    b, _size = _image_to_nchw(b_path)
    a, h, w = _pad_nchw(a, 32)
    b, _h2, _w2 = _pad_nchw(b, 32)
    x = np.concatenate([a, b], axis=1).astype("float32", copy=False)
    out = sess.run(None, {input_name: x})[0]
    return out[:, :, :h, :w]


def _run_rife_round(in_frames: list[Path], out_dir: Path, sess, input_name: str,
                    clip_index: int, progress_callback, cancel_event) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    out_frames: list[Path] = []
    pairs = max(1, len(in_frames) - 1)
    seq = 0
    for idx in range(len(in_frames) - 1):
        _check_cancel(cancel_event)
        first = out_dir / f"frame_{seq:08d}.png"
        shutil.copy2(in_frames[idx], first)
        out_frames.append(first)
        seq += 1

        mid = out_dir / f"frame_{seq:08d}.png"
        _save_nchw_rgb(_rife_mid(sess, input_name, in_frames[idx], in_frames[idx + 1]), mid)
        out_frames.append(mid)
        seq += 1
        _emit(progress_callback, "ai-rife", idx * 100.0 / pairs, clip_index)

    last = out_dir / f"frame_{seq:08d}.png"
    shutil.copy2(in_frames[-1], last)
    out_frames.append(last)
    return out_frames


def plan_rife_rate(source_fps: float, target_fps: float, source_frames: int) -> dict:
    """Plan midpoint inference without generating a needless 2x sequence.

    The bundled model predicts one midpoint. For ratios below 2x, only an
    evenly distributed subset of source gaps needs inference (24->30 uses
    roughly one quarter of gaps), so the intermediate has the requested frame
    count rather than 48 fps followed by a 30 fps discard.
    """
    source = max(1.0, float(source_fps or 1.0))
    target = max(source, float(target_fps or source))
    count = max(1, int(source_frames or 1))
    if count < 2 or target <= source + 1e-9:
        return {
            "source_fps": source,
            "requested_fps": target,
            "source_frames": count,
            "output_frames": count,
            "full_rounds": 0,
            "sparse_midpoints": 0,
            "inferences": 0,
        }
    desired = max(count, int(round((count - 1) * target / source)) + 1)
    working = count
    full_rounds = 0
    inferences = 0
    while desired > (2 * working - 1):
        inferences += working - 1
        working = 2 * working - 1
        full_rounds += 1
    sparse = max(0, desired - working)
    return {
        "source_fps": source,
        "requested_fps": target,
        "source_frames": count,
        "output_frames": desired,
        "full_rounds": full_rounds,
        "sparse_midpoints": sparse,
        "inferences": inferences + sparse,
    }


def _run_rife_sparse_round(in_frames: list[Path], midpoint_count: int,
                           out_dir: Path, sess, input_name: str,
                           clip_index: int, progress_callback,
                           cancel_event) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    pairs = max(0, len(in_frames) - 1)
    count = max(0, min(int(midpoint_count), pairs))
    if count <= 0:
        return list(in_frames)
    selected = {
        min(pairs - 1, int(math.floor((slot + 0.5) * pairs / count)))
        for slot in range(count)
    }
    out_frames: list[Path] = []
    seq = 0
    completed = 0
    for idx in range(pairs):
        _check_cancel(cancel_event)
        first = out_dir / f"frame_{seq:08d}.png"
        shutil.copy2(in_frames[idx], first)
        out_frames.append(first)
        seq += 1
        if idx in selected:
            mid = out_dir / f"frame_{seq:08d}.png"
            _save_nchw_rgb(
                _rife_mid(sess, input_name, in_frames[idx], in_frames[idx + 1]),
                mid,
            )
            out_frames.append(mid)
            seq += 1
            completed += 1
            _emit(
                progress_callback,
                "ai-rife",
                completed * 100.0 / max(1, count),
                clip_index,
            )
    last = out_dir / f"frame_{seq:08d}.png"
    shutil.copy2(in_frames[-1], last)
    out_frames.append(last)
    return out_frames


def _run_rife(frames: list[Path], model_path: Path, source_fps: float, target_fps: int,
              work_dir: Path, clip_index: int, progress_callback, cancel_event) -> tuple[list[Path], float, list[str]]:
    _np, ort, _Image = _lazy_runtime()
    providers = _ort_provider_order(prefer_gpu=True)
    sess = ort.InferenceSession(str(model_path), providers=providers)
    input_name = sess.get_inputs()[0].name
    plan = plan_rife_rate(source_fps, target_fps, len(frames))
    out = frames
    for r in range(int(plan["full_rounds"])):
        out = _run_rife_round(
            out, work_dir / f"rife_{r}", sess, input_name,
            clip_index, progress_callback, cancel_event,
        )
    sparse = int(plan["sparse_midpoints"])
    if sparse:
        out = _run_rife_sparse_round(
            out, sparse, work_dir / "rife_sparse", sess, input_name,
            clip_index, progress_callback, cancel_event,
        )
    if len(frames) > 1:
        fps = float(source_fps) * (len(out) - 1) / (len(frames) - 1)
    else:
        fps = float(source_fps)
    return out, fps, sess.get_providers()


def _run_realesrgan_image(sess, input_name: str, image_path: Path, out_path: Path,
                          tile: int, overlap: int) -> None:
    np, _ort, Image = _lazy_runtime()
    img = Image.open(image_path).convert("RGB")
    rgb = np.asarray(img).astype("float32") / 255.0
    h, w = rgb.shape[:2]
    out_img = None
    scale = None

    for y in range(0, h, tile):
        for x in range(0, w, tile):
            y0 = max(0, y - overlap)
            x0 = max(0, x - overlap)
            y1 = min(h, y + tile + overlap)
            x1 = min(w, x + tile + overlap)
            patch = rgb[y0:y1, x0:x1, :]
            tensor = patch.transpose(2, 0, 1)[None, :, :, :].astype("float32", copy=False)
            pred = sess.run(None, {input_name: tensor})[0][0]
            if scale is None:
                scale = max(1, int(round(pred.shape[1] / max(1, patch.shape[0]))))
                out_img = np.zeros((h * scale, w * scale, 3), dtype="uint8")

            core_y0 = (y - y0) * scale
            core_x0 = (x - x0) * scale
            core_y1 = core_y0 + (min(h, y + tile) - y) * scale
            core_x1 = core_x0 + (min(w, x + tile) - x) * scale
            tile_rgb = pred[:, core_y0:core_y1, core_x0:core_x1]
            tile_rgb = np.clip(tile_rgb, 0.0, 1.0).transpose(1, 2, 0)
            out_img[y * scale:min(h, y + tile) * scale,
                    x * scale:min(w, x + tile) * scale, :] = (
                        tile_rgb * 255.0 + 0.5
                    ).astype("uint8")

    if out_img is None:
        raise RuntimeError("upscale produced no pixels")
    Image.fromarray(out_img, "RGB").save(out_path)


def _run_realesrgan(frames: list[Path], model_path: Path, work_dir: Path,
                    clip_index: int, progress_callback, cancel_event) -> tuple[list[Path], list[str]]:
    _np, ort, _Image = _lazy_runtime()
    providers = _ort_provider_order(prefer_gpu=True)
    sess = ort.InferenceSession(str(model_path), providers=providers)
    input_name = sess.get_inputs()[0].name
    out_dir = work_dir / "upscaled"
    out_dir.mkdir(parents=True, exist_ok=True)
    tile = 256 if has_gpu_provider() else 128
    overlap = 16
    out_frames = []
    total = max(1, len(frames))
    for idx, frame in enumerate(frames):
        _check_cancel(cancel_event)
        out_path = out_dir / f"frame_{idx:08d}.png"
        _run_realesrgan_image(sess, input_name, frame, out_path, tile, overlap)
        out_frames.append(out_path)
        _emit(progress_callback, "ai-upscale", idx * 100.0 / total, clip_index)
    return out_frames, sess.get_providers()


def _encode_frames(frames: list[Path], fps: float, src: str, start: float, duration: float,
                   has_audio: bool, out_path: Path, cancel_event=None) -> None:
    if not frames:
        raise RuntimeError("no frames to encode")
    staged = out_path.parent / "encode_frames"
    staged.mkdir(parents=True, exist_ok=True)
    for idx, frame in enumerate(frames):
        target = staged / f"frame_{idx:08d}.png"
        if not target.exists():
            shutil.copy2(frame, target)
    cmd = [
        ffmpeg_cmd(), "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", f"{max(1.0, fps):.6f}",
        "-i", str(staged / "frame_%08d.png"),
    ]
    if has_audio:
        cmd += [
            "-ss", f"{max(0.0, start):.3f}",
            "-t", f"{max(0.05, duration):.3f}",
            "-i", src,
            "-map", "0:v", "-map", "1:a?",
        ]
    else:
        cmd += ["-map", "0:v"]
    cmd += [
        "-t", f"{max(0.05, duration):.3f}",
        # Near-lossless 4:4:4 intermediate. The old crf18 yuv420p pre-subsampled
        # the chroma the upscaler just computed AND stacked a 2nd lossy
        # generation before the final encode (which subsamples to 4:2:0 itself).
        # yuv444p + crf12 keeps the upscaled chroma intact through to the single
        # final subsample, with minimal generational luma loss. (Audit M26)
        "-c:v", "libx264", "-preset", "fast", "-crf", "12",
        "-pix_fmt", "yuv444p",
    ]
    if has_audio:
        cmd += ["-c:a", "aac", "-b:a", "192k", "-shortest"]
    cmd += [str(out_path)]
    out, err, rc = _run_ffmpeg_cancelable(
        cmd, timeout=max(180, duration * 120), cancel_event=cancel_event)
    if rc == -2:
        raise RuntimeError("render canceled")
    if rc != 0:
        raise RuntimeError(f"AI clip encode failed: {err or out or rc}")


def prepare_ai_clips(clips: list[dict], probed: list[dict], eff_start: list[float],
                     eff_end: list[float], eff_dur: list[float], output: dict,
                     quality_plan: dict, progress_callback=None,
                     cancel_event=None) -> tuple[list[dict], list[dict], list[float], list[float], list[float]]:
    """Return timeline inputs with AI-prepared temporary media where useful."""
    out_w = int(output.get("width", 1920) or 1920)
    out_h = int(output.get("height", 1080) or 1080)
    out_fps = int(output.get("fps", 30) or 30)
    scale_mode = str(output.get("scale_quality", "auto") or "auto").lower()
    fps_mode = str(output.get("fps_interpolation", "auto") or "auto").lower()
    # Never acquire assets from the render worker.  The retired project flag is
    # ignored so even an older saved project cannot start network/pip work while
    # holding a scarce render slot.
    gpu_provider = has_gpu_provider()
    quality_plan.setdefault("ai_providers", available_ort_providers())
    quality_plan.setdefault("applied", [])

    requested_upscale = str(output.get("upscale_model") or "realesrgan-x4plus-onnx")
    requested_rife = str(output.get("rife_model") or "rife-fp32-onnx")
    video_probe_pairs = [
        (c, p) for c, p in zip(clips, probed)
        if str(c.get("type", "video")).lower() not in {"audio", "text"}
        and int(p.get("width") or 0) > 0
        and int(p.get("height") or 0) > 0
    ]
    needs_any_upscale = any(_clip_needs_upscale(p, out_w, out_h) for _c, p in video_probe_pairs)
    needs_any_fps = any(_clip_needs_fps(p, out_fps) for _c, p in video_probe_pairs)
    should_resolve_upscale = (
        needs_any_upscale
        and (scale_mode == "ai" or (scale_mode == "auto" and gpu_provider))
    )
    should_resolve_rife = needs_any_fps and fps_mode in {"auto", "rife"}

    upscale_id = rife_id = None
    upscale_path = rife_path = None
    if should_resolve_upscale:
        upscale_id, upscale_path, _up_meta = _best_onnx_upscale_model(requested_upscale)
        if scale_mode == "ai" and upscale_path is None:
            raise RuntimeError(
                f"AI upscale model is not installed/verified: {requested_upscale}; "
                "use the explicit model install action before rendering"
            )
    if should_resolve_rife:
        rife_id, rife_path, _rife_meta = _best_rife_model(requested_rife)
        if fps_mode == "rife" and rife_path is None:
            raise RuntimeError(
                f"RIFE model is not installed/verified: {requested_rife}; "
                "use the explicit model install action before rendering"
            )

    new_clips = [dict(c) for c in clips]
    new_probed = [dict(p) for p in probed]
    new_eff_start = list(eff_start)
    new_eff_end = list(eff_end)
    new_eff_dur = list(eff_dur)
    transition_clip_ids = {
        str(value) for value in (output.get("_transition_clip_ids") or []) if str(value)
    }
    transition_clip_indexes = {
        int(value) for value in (output.get("_transition_clip_indexes") or [])
        if isinstance(value, int) or str(value).isdigit()
    }
    job_id = str(output.get("_render_job_id") or uuid.uuid4().hex)
    owned_work_dirs: list[Path] = []

    def cleanup_owned_work() -> None:
        for owned in owned_work_dirs:
            shutil.rmtree(owned, ignore_errors=True)
        owned_work_dirs.clear()

    for idx, (clip, probe) in enumerate(zip(clips, probed)):
        if str(clip.get("type", "video")).lower() in {"audio", "text"}:
            continue
        if int(probe.get("width") or 0) <= 0 or int(probe.get("height") or 0) <= 0:
            continue

        needs_upscale = _clip_needs_upscale(probe, out_w, out_h)
        needs_fps = _clip_needs_fps(probe, out_fps)
        apply_upscale = (
            needs_upscale and upscale_path is not None
            and (scale_mode == "ai" or (scale_mode == "auto" and gpu_provider))
        )
        apply_rife = (
            needs_fps and rife_path is not None
            and fps_mode in {"auto", "rife"}
        )
        if not apply_upscale and not apply_rife:
            if needs_upscale and scale_mode == "auto" and not gpu_provider:
                quality_plan["scale_ai_skipped"] = "no_gpu_onnx_provider"
            continue

        clip_identity = str(clip.get("id") or clip.get("path") or f"clip-{idx}")
        if idx in transition_clip_indexes or clip_identity in transition_clip_ids:
            reason = (
                f"AI preparation skipped for transition endpoint {clip_identity}: "
                "the official-only intermediate cannot preserve source pre-roll"
            )
            if (apply_upscale and scale_mode == "ai") or (apply_rife and fps_mode == "rife"):
                cleanup_owned_work()
                raise RuntimeError(reason)
            quality_plan.setdefault("ai_skipped", []).append({
                "clip": idx,
                "clip_id": clip_identity,
                "feature": "transition_preroll",
                "reason": reason,
            })
            continue

        source_fps = float(probe.get("fps") or out_fps or 30.0)
        duration = max(0.05, float(eff_dur[idx] or 0.0))
        cap_err = _ai_capacity_error(
            probe, duration, source_fps, out_fps, apply_rife, apply_upscale)
        if cap_err:
            strict = (apply_upscale and scale_mode == "ai") or (apply_rife and fps_mode == "rife")
            if strict:
                cleanup_owned_work()
                raise RuntimeError(f"AI quality exceeds limits for clip {idx}: {cap_err}")
            quality_plan.setdefault("ai_skipped", []).append({"clip": idx, "reason": cap_err})
            log.warning("AI quality skipped for clip %d (ffmpeg fallback): %s", idx, cap_err)
            continue

        # Per-feature / per-clip isolation (audit M25). An 'auto' feature that
        # fails falls back to plain ffmpeg for THIS clip+feature without
        # aborting the render or the other feature; only a strict feature
        # ('ai' upscale / 'rife' fps) raises, and one clip's failure never
        # sinks the others. (Cancellation always propagates.)
        work: Path | None = None
        try:
            work = _work_dir("clip", job_id, clip_identity, idx)
            owned_work_dirs.append(work)
            frames = _extract_frames(
                str(clip["path"]), float(eff_start[idx]), duration,
                source_fps, work / "input", cancel_event=cancel_event,
            )
        except Exception as e:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
                if work in owned_work_dirs:
                    owned_work_dirs.remove(work)
            if _is_cancel(e, cancel_event):
                cleanup_owned_work()
                raise
            if (apply_upscale and scale_mode == "ai") or (apply_rife and fps_mode == "rife"):
                cleanup_owned_work()
                raise
            quality_plan.setdefault("ai_skipped", []).append(
                {"clip": idx, "feature": "extract", "reason": str(e)})
            log.warning("AI extract failed for clip %d (ffmpeg fallback): %s", idx, e)
            continue

        frame_fps = source_fps
        providers_used: dict[str, list[str]] = {}
        did_rife = did_upscale = False

        if apply_rife and rife_path is not None:
            try:
                rate_plan = plan_rife_rate(source_fps, out_fps, len(frames))
                frames, frame_fps, providers = _run_rife(
                    frames, rife_path, source_fps, out_fps, work,
                    idx, progress_callback, cancel_event,
                )
                providers_used["rife"] = providers
                quality_plan["fps_method"] = "rife_onnx"
                quality_plan["fps_model"] = rife_id
                quality_plan.setdefault("rife_rate_plans", []).append({
                    "clip": idx,
                    "source_fps": round(float(rate_plan["source_fps"]), 3),
                    "requested_fps": round(float(rate_plan["requested_fps"]), 3),
                    "source_frames": int(rate_plan["source_frames"]),
                    "output_frames": int(rate_plan["output_frames"]),
                    "inferences": int(rate_plan["inferences"]),
                    "full_rounds": int(rate_plan["full_rounds"]),
                    "sparse_midpoints": int(rate_plan["sparse_midpoints"]),
                })
                did_rife = True
            except Exception as e:
                if fps_mode == "rife" or _is_cancel(e, cancel_event):
                    cleanup_owned_work()
                    raise
                quality_plan.setdefault("ai_skipped", []).append(
                    {"clip": idx, "feature": "rife", "reason": str(e)})
                log.warning("RIFE failed for clip %d (ffmpeg fps fallback): %s", idx, e)

        if apply_upscale and upscale_path is not None:
            try:
                frames, providers = _run_realesrgan(
                    frames, upscale_path, work, idx, progress_callback, cancel_event,
                )
                providers_used["upscale"] = providers
                quality_plan["scale_method"] = "realesrgan_onnx"
                quality_plan["scale_model"] = upscale_id
                did_upscale = True
            except Exception as e:
                if scale_mode == "ai" or _is_cancel(e, cancel_event):
                    cleanup_owned_work()
                    raise
                quality_plan.setdefault("ai_skipped", []).append(
                    {"clip": idx, "feature": "upscale", "reason": str(e)})
                log.warning("upscale failed for clip %d (ffmpeg scale fallback): %s", idx, e)

        if not (did_rife or did_upscale):
            # Every requested AI feature for this clip was 'auto' and failed —
            # leave it to the normal ffmpeg path. Re-encoding the unchanged
            # extracted frames would add a pointless extra lossy generation.
            shutil.rmtree(work, ignore_errors=True)
            if work in owned_work_dirs:
                owned_work_dirs.remove(work)
            continue

        encode_fps = max(1.0, len(frames) / duration)
        temp_clip = work / f"prepared_{idx}.mp4"
        try:
            _encode_frames(
                frames, encode_fps, str(clip["path"]), float(eff_start[idx]), duration,
                bool(probe.get("has_audio")), temp_clip, cancel_event=cancel_event,
            )
        except Exception as e:
            shutil.rmtree(work, ignore_errors=True)
            if work in owned_work_dirs:
                owned_work_dirs.remove(work)
            if _is_cancel(e, cancel_event) or scale_mode == "ai" or fps_mode == "rife":
                cleanup_owned_work()
                raise
            quality_plan.setdefault("ai_skipped", []).append(
                {"clip": idx, "feature": "encode", "reason": str(e)})
            log.warning("AI encode failed for clip %d (ffmpeg fallback): %s", idx, e)
            continue
        # The prepared mp4 is all the render needs from here — drop the (large)
        # input / RIFE / upscaled / staged PNG dirs immediately.
        _purge_frame_dirs(work, keep=temp_clip)
        new_clip = dict(new_clips[idx])
        new_clip["path"] = str(temp_clip)
        new_clip["source_path"] = str(clip.get("path") or "")
        new_clip["start"] = 0.0
        new_clip["end"] = duration
        if did_rife:
            new_clip["_ai_fps_interpolated"] = True
        if did_upscale:
            new_clip["_ai_upscaled"] = True
        new_clips[idx] = new_clip
        new_eff_start[idx] = 0.0
        new_eff_end[idx] = duration
        new_eff_dur[idx] = duration
        new_probed[idx] = {
            **new_probed[idx],
            "duration": duration,
            "width": 0,
            "height": 0,
            "fps": frame_fps,
        }
        quality_plan["applied"].append({
            "clip": idx,
            "path": str(temp_clip),
            "upscale": bool(did_upscale),
            "rife": bool(did_rife),
            "fps": round(encode_fps, 3),
            "providers": providers_used,
        })

    return new_clips, new_probed, new_eff_start, new_eff_end, new_eff_dur
