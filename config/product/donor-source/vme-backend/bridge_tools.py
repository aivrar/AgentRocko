"""bridge_tools - tool registry and video operations.

Registered tools:
  video/probe       - ffprobe a file, return duration/w/h/fps/codec/has_audio
  video/thumbnail   - extract one JPEG frame, return as base64 data URL
  video/render      - render the timeline into one output file

Tools register via @tool("group/name") and become /api/tool/<name>.
"""
from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import copy
from collections import OrderedDict
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from array import array
from pathlib import Path
from typing import Any

import bridge_ai
import bridge_anim
import bridge_beats
import bridge_models
import bridge_render_contract
import bridge_storage
from bridge_core import (CACHE_DIR, EXPORTS_DIR, MEDIA_PROBE_SEM, detect_caps,
                         env_int, ffmpeg_cmd, ffprobe_cmd, is_wsl, log, run,
                         to_wsl_path)
from bridge_cache import enforce as _cache_enforce, policy_from_env as _cache_policy
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    atomic_write_json,
    bounded_diagnostic,
    project_complexity_limits,
    run_process,
)


_PROBE_EXECUTOR = BoundedExecutor(
    "media-probe",
    max_workers=env_int("VME_MEDIA_PROBE_JOBS", 4, 1, 4),
    max_queue=env_int("VME_MEDIA_PROBE_QUEUE", 32, 0, 128),
)
_RENDER_ATOMIC_TOKEN = object()
_RENDER_STORAGE_TOKEN = object()


@contextlib.contextmanager
def render_storage_reservation_handoff(output: dict):
    """Mark a render output as covered by its manager-owned reservation."""

    missing = object()
    prior = output.get("_render_storage_token", missing)
    output["_render_storage_token"] = _RENDER_STORAGE_TOKEN
    try:
        yield
    finally:
        if prior is missing:
            output.pop("_render_storage_token", None)
        else:
            output["_render_storage_token"] = prior


def background_worker_metrics() -> dict:
    return {"media_probe": _PROBE_EXECUTOR.metrics()}


def shutdown_background_workers() -> dict:
    before = _PROBE_EXECUTOR.metrics()
    _PROBE_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    return {"media_probe": before}


def probe_video_batch(
    paths: list[str],
    *,
    timeout: float = 60.0,
    overall_timeout: float | None = None,
    cancel_event=None,
) -> list[dict]:
    """Probe independent paths on the one process-wide bounded probe pool.

    Unlike :func:`probe_videos`, this registration helper preserves per-item
    error results instead of failing the complete batch.
    """
    if not paths:
        return []
    internal_cancel = threading.Event()
    combined_cancel = _CombinedCancel(cancel_event, internal_cancel)
    results: list[dict | None] = [None] * len(paths)
    workers = min(len(paths), env_int("VME_MEDIA_PROBE_JOBS", 4, 1, 4))
    overall = float(overall_timeout) if overall_timeout is not None else max(
        float(timeout) + 5.0,
        math.ceil(len(paths) / max(1, workers)) * float(timeout),
    )
    started = time.monotonic()
    source = iter(enumerate(paths))
    pending: dict[concurrent.futures.Future, int] = {}

    def fill() -> None:
        while len(pending) < workers:
            try:
                index, path = next(source)
            except StopIteration:
                return
            while True:
                if combined_cancel.is_set():
                    raise RuntimeError("media registration probe cancelled")
                remaining = overall - (time.monotonic() - started)
                if remaining <= 0:
                    raise RuntimeError("media registration probe deadline exceeded")
                try:
                    future = _PROBE_EXECUTOR.submit(
                        probe_video,
                        path,
                        timeout=timeout,
                        cancel_event=combined_cancel,
                        admission_timeout=min(0.25, remaining),
                        owner="media-registration-probe",
                    )
                    pending[future] = index
                    break
                except AdmissionRejected as exc:
                    if exc.status == 503:
                        raise RuntimeError("media probe admission is closed") from exc

    try:
        fill()
        while pending:
            remaining = overall - (time.monotonic() - started)
            if remaining <= 0:
                raise RuntimeError("media registration probe deadline exceeded")
            done, _ = concurrent.futures.wait(
                list(pending),
                timeout=min(0.1, remaining),
                return_when=concurrent.futures.FIRST_COMPLETED,
            )
            for future in done:
                index = pending.pop(future)
                try:
                    value = future.result()
                    results[index] = dict(value) if isinstance(value, dict) else {
                        "error": "media probe returned a non-object result"
                    }
                except Exception as exc:
                    results[index] = {"error": str(exc)[:1000]}
            fill()
    finally:
        unfinished = [future for future in pending if not future.done()]
        if unfinished:
            internal_cancel.set()
        for future in unfinished:
            future.cancel()
        if unfinished:
            concurrent.futures.wait(
                unfinished,
                timeout=min(15.0, max(1.0, float(timeout) + 2.0)),
            )
    return [dict(row or {"error": "media probe produced no result"}) for row in results]


# ── On-disk caches for thumbnail + waveform probes ──────────────
# Computing these from scratch via ffmpeg is expensive (50-300 ms each)
# and the UI re-asks for them every time the timeline scrolls. Cache to
# disk keyed by (source_mtime, source_size, params) so any change to the
# underlying file invalidates the cache automatically.
_THUMBS_DIR = CACHE_DIR / "thumbnails"
_WAVES_DIR = CACHE_DIR / "waveforms"
_PROBES_DIR = CACHE_DIR / "media_probes"
for _d in (_THUMBS_DIR, _WAVES_DIR, _PROBES_DIR):
    _d.mkdir(parents=True, exist_ok=True)

_THUMBS_POLICY = _cache_policy(
    "thumbnails", _THUMBS_DIR,
    default_bytes=100 * 1024 * 1024,    # 100 MB → ~10k thumbnails
    default_files=5000,
    glob="*.jpg",
)
_WAVES_POLICY = _cache_policy(
    "waveforms", _WAVES_DIR,
    default_bytes=50 * 1024 * 1024,     # 50 MB → ~50k waveforms
    default_files=5000,
    glob="*.json",
)
_PROBES_POLICY = _cache_policy(
    "media_probes", _PROBES_DIR,
    default_bytes=32 * 1024 * 1024,
    default_files=10_000,
    glob="*.json",
)


def _cache_key_for(path: str, *params: object) -> str | None:
    """Build a stable cache key from source mtime+size + extra params.
    Returns None if the source file isn't stat-able."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    h = hashlib.sha1()
    h.update(path.encode("utf-8", errors="replace"))
    h.update(b"\0")
    h.update(f"{int(st.st_mtime_ns)}:{st.st_size}".encode("ascii"))
    for p in params:
        h.update(b"\0")
        h.update(repr(p).encode("utf-8", errors="replace"))
    return h.hexdigest()

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
DEFAULT_IMAGE_DURATION = 4.0
FILTER_COMPLEX_SCRIPT_CHARS = 12_000
FFMPEG_CMD_WARN_CHARS = 28_000
TRANSFORM_BEAT_RENDER_TARGETS = set(bridge_anim.BEAT_TRANSFORM_RENDER_TARGETS)
TRANSFORM_BEAT_SCALE_TARGETS = {
    "transform.scale",
    "transform.scale_x",
    "transform.scale_y",
}


# ── Registry ────────────────────────────────────────────────────
TOOLS: dict[str, dict] = {}


def tool(name: str, description: str = ""):
    def deco(fn):
        TOOLS[name] = {"fn": fn, "description": description}
        return fn
    return deco


# ── Transitions ─────────────────────────────────────────────────
# Single transition catalog loaded from the versioned render contract.
TRANSITIONS = bridge_render_contract.TRANSITIONS


# ── ffprobe ─────────────────────────────────────────────────────
_PROBE_SAFE_FIELDS = {
    "duration", "width", "height", "fps", "codec", "audio_codec",
    "has_audio", "media_type", "source_size", "source_mtime_ns",
}
_PROBE_LOCK = threading.RLock()
class _ProbeFlight:
    def __init__(self) -> None:
        self.future: concurrent.futures.Future = concurrent.futures.Future()
        self.waiters: dict[object, object] = {}

    def is_set(self) -> bool:
        # The shared subprocess is canceled only when every remaining caller
        # asked to cancel. One render cannot poison another render's probe.
        with _PROBE_LOCK:
            events = list(self.waiters.values())
        return bool(events) and all(
            event is not None and event.is_set() for event in events
        )


_PROBE_INFLIGHT: dict[str, _ProbeFlight] = {}
_PROBE_METRICS = {
    "requests": 0,
    "processes": 0,
    "memory_hits": 0,
    "disk_hits": 0,
    "hint_hits": 0,
    "inflight_hits": 0,
    "errors": 0,
}
_PROBE_MEMORY_MAX = env_int("VME_MEDIA_PROBE_MEMORY_ENTRIES", 2048, 64, 10_000)
_PROBE_MEMORY: OrderedDict[str, dict] = OrderedDict()
_PROBE_CACHE_WRITES = 0


def _probe_memory_put(key: str, value: dict) -> None:
    _PROBE_MEMORY[key] = dict(value)
    _PROBE_MEMORY.move_to_end(key)
    while len(_PROBE_MEMORY) > _PROBE_MEMORY_MAX:
        _PROBE_MEMORY.popitem(last=False)


def _probe_identity(path: str) -> tuple[str | None, dict | None]:
    try:
        resolved = Path(path).resolve(strict=True)
        stat = resolved.stat()
    except (OSError, RuntimeError):
        return None, None
    identity = {
        "path": os.path.normcase(str(resolved)),
        "source_size": int(stat.st_size),
        "source_mtime_ns": int(stat.st_mtime_ns),
    }
    raw = f"{identity['path']}\0{identity['source_size']}\0{identity['source_mtime_ns']}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest(), identity


def _safe_probe_result(value: dict, identity: dict | None = None) -> dict:
    out = {key: value[key] for key in _PROBE_SAFE_FIELDS if key in value}
    if identity:
        out["source_size"] = identity["source_size"]
        out["source_mtime_ns"] = identity["source_mtime_ns"]
    return out


def _probe_from_hint(path: str, hint: dict | None) -> dict | None:
    if not isinstance(hint, dict) or hint.get("error"):
        return None
    _key, identity = _probe_identity(path)
    if not identity:
        return None
    try:
        matches = (
            int(hint.get("source_size", -1)) == identity["source_size"]
            and int(hint.get("source_mtime_ns", -1)) == identity["source_mtime_ns"]
        )
    except (TypeError, ValueError):
        matches = False
    required = {"duration", "width", "height", "fps", "codec", "has_audio", "media_type"}
    if not matches or not required.issubset(hint):
        return None
    with _PROBE_LOCK:
        _PROBE_METRICS["hint_hits"] += 1
    return _safe_probe_result(hint, identity)


def _probe_uncached(path: str, identity: dict | None, *, timeout: float,
                    cancel_event=None) -> dict:
    log.info("probe: %s", path)
    is_image = Path(path).suffix.lower() in IMAGE_EXTS
    # `--` ends option parsing so a path beginning with '-' is treated as a
    # filename, not an ffprobe flag (argument-confusion guard, audit L3).
    cmd = [ffprobe_cmd(), "-v", "error", "-show_streams", "-show_format",
           "-of", "json", "--", path]
    # 60s, not 20s: drvfs-mounted Windows files (codex/video/...) can take
    # 30-40s for a cold ffprobe on first access. Audit log captured the
    # original 20s timeout firing on small-but-cold files; users see "media
    # timeout" with no clue what happened. 60s leaves margin for cold I/O.
    try:
        with MEDIA_PROBE_SEM:
            result = run_process(
                cmd,
                timeout=max(0.05, float(timeout)),
                cancel=cancel_event,
                max_output_bytes=2 * 1024 * 1024,
                terminate_grace=1.0,
                owner="media-probe",
            )
    except FileNotFoundError as exc:
        return {"error": str(exc)}
    with _PROBE_LOCK:
        _PROBE_METRICS["processes"] += 1
    if result.canceled:
        return {"error": "media probe canceled", "canceled": True}
    if result.timed_out:
        return {"error": f"media probe timed out after {float(timeout):.1f}s", "timed_out": True}
    out, err, rc = result.stdout, result.stderr, result.returncode
    if rc != 0:
        log.warning("probe failed: %s (%s)", path, err or f"rc={rc}")
        return {"error": err or f"ffprobe rc={rc}"}
    try:
        data = json.loads(out)
    except Exception as e:
        return {"error": f"ffprobe bad json: {e}"}

    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v and not a:
        return {"error": "no audio or video stream"}

    def _duration_from(src: dict | None) -> float:
        if not src or not src.get("duration"):
            return 0.0
        try:
            value = float(src["duration"])
        except (TypeError, ValueError):
            return 0.0
        return value if math.isfinite(value) and value > 0 else 0.0

    # Container duration is the value browsers normally expose for MP4s.
    # Some files under-report the video stream duration while the format
    # duration is correct; taking the first stream duration clipped those
    # videos on the timeline and effect refreshes made playback appear to
    # stop after about a second. Prefer the container, but keep stream
    # durations as fallbacks when the format omits duration.
    format_duration = _duration_from(data.get("format", {}))
    video_duration = _duration_from(v)
    audio_duration = _duration_from(a)
    if v:
        duration = max(format_duration, video_duration)
        if duration <= 0:
            duration = audio_duration
    else:
        duration = max(format_duration, audio_duration)
    if is_image and duration <= 0:
        duration = DEFAULT_IMAGE_DURATION

    fps = 0.0
    if v:
        rate = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
        if "/" in rate:
            num, den = rate.split("/")
            try:
                den_f = float(den)
                if den_f > 0:
                    fps = float(num) / den_f
            except ValueError:
                fps = 0.0

    parsed = {
        "duration": duration,
        "width": int(v.get("width", 0)) if v else 0,
        "height": int(v.get("height", 0)) if v else 0,
        "fps": fps,
        "codec": (v or a or {}).get("codec_name", ""),
        "audio_codec": a.get("codec_name", "") if a else "",
        "has_audio": a is not None,
        "media_type": "image" if is_image and v else ("video" if v else "audio"),
    }
    if v:
        log.info("probe ok: %s %dx%d @ %.2ffps %s audio=%s dur=%.2fs",
                 path.rsplit("/", 1)[-1],
                 parsed["width"], parsed["height"], parsed["fps"],
                 parsed["codec"], parsed["has_audio"], parsed["duration"])
    else:
        log.info("probe ok: %s audio-only codec=%s dur=%.2fs",
                 path.rsplit("/", 1)[-1], parsed["codec"], parsed["duration"])
    return _safe_probe_result(parsed, identity)


def probe_video(path: str, *, timeout: float = 60.0, cancel_event=None,
                metadata_hint: dict | None = None) -> dict:
    """Return identity-cached media metadata, or ``{error}``.

    Concurrent callers for the same unchanged source share one ffprobe future.
    Cache identity is canonical path + size + nanosecond mtime; a changed file
    therefore cannot reuse stale metadata.
    """
    with _PROBE_LOCK:
        _PROBE_METRICS["requests"] += 1
    hinted = _probe_from_hint(path, metadata_hint)
    if hinted is not None:
        return hinted
    key, identity = _probe_identity(path)
    if key is None or identity is None:
        with _PROBE_LOCK:
            _PROBE_METRICS["errors"] += 1
        return {"error": "source not found or unreadable"}
    cache_path = _PROBES_DIR / f"{key}.json"
    with _PROBE_LOCK:
        memory = _PROBE_MEMORY.get(key)
        if memory is not None:
            _PROBE_MEMORY.move_to_end(key)
            _PROBE_METRICS["memory_hits"] += 1
            return dict(memory)
    if cache_path.is_file():
        try:
            record = json.loads(cache_path.read_text(encoding="utf-8"))
            if record.get("identity") == key and isinstance(record.get("metadata"), dict):
                cached = _safe_probe_result(record["metadata"], identity)
                with _PROBE_LOCK:
                    _probe_memory_put(key, cached)
                    _PROBE_METRICS["disk_hits"] += 1
                try:
                    cache_path.touch()
                except OSError:
                    pass
                return dict(cached)
        except (OSError, ValueError, TypeError):
            cache_path.unlink(missing_ok=True)

    owner = False
    waiter_token = object()
    with _PROBE_LOCK:
        flight = _PROBE_INFLIGHT.get(key)
        if flight is None:
            flight = _ProbeFlight()
            _PROBE_INFLIGHT[key] = flight
            owner = True
        else:
            _PROBE_METRICS["inflight_hits"] += 1
        flight.waiters[waiter_token] = cancel_event
    if not owner:
        deadline = time.monotonic() + max(0.05, float(timeout)) + 2.0
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    return {"error": "media probe canceled", "canceled": True}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"error": "media probe shared wait timed out", "timed_out": True}
                try:
                    return dict(flight.future.result(timeout=min(0.1, remaining)))
                except concurrent.futures.TimeoutError:
                    continue
        finally:
            with _PROBE_LOCK:
                flight.waiters.pop(waiter_token, None)

    try:
        parsed = _probe_uncached(
            path, identity, timeout=max(0.05, float(timeout)), cancel_event=flight
        )
        if not parsed.get("error"):
            safe = _safe_probe_result(parsed, identity)
            with _PROBE_LOCK:
                _probe_memory_put(key, safe)
            try:
                atomic_write_json(
                    cache_path,
                    {"schema": "vme.media-probe", "version": 1,
                     "identity": key, "metadata": safe},
                    backup_count=0,
                    max_bytes=64 * 1024,
                )
                global _PROBE_CACHE_WRITES
                with _PROBE_LOCK:
                    _PROBE_CACHE_WRITES += 1
                    enforce_now = _PROBE_CACHE_WRITES == 1 or _PROBE_CACHE_WRITES % 64 == 0
                if enforce_now:
                    _cache_enforce(_PROBES_POLICY)
            except (OSError, ValueError) as exc:
                log.debug("media probe cache write skipped: %s", exc)
        else:
            with _PROBE_LOCK:
                _PROBE_METRICS["errors"] += 1
        flight.future.set_result(dict(parsed))
        if cancel_event is not None and cancel_event.is_set():
            return {"error": "media probe canceled", "canceled": True}
        return parsed
    except BaseException as exc:
        flight.future.set_exception(exc)
        raise
    finally:
        with _PROBE_LOCK:
            flight.waiters.pop(waiter_token, None)
            _PROBE_INFLIGHT.pop(key, None)


class _CombinedCancel:
    def __init__(self, *events):
        self._events = events

    def is_set(self) -> bool:
        return any(event is not None and event.is_set() for event in self._events)


def probe_videos(clips: list[dict], *, width: int, height: int, fps: int,
                 cancel_event=None, per_file_timeout: float = 60.0,
                 overall_timeout: float | None = None) -> list[dict]:
    """Probe a render payload through a bounded, identity-deduplicated pool."""
    results: list[dict | None] = [None] * len(clips)
    indexes_by_path: dict[str, list[int]] = {}
    hints: dict[str, dict | None] = {}
    for index, clip in enumerate(clips):
        if _is_text_clip(clip):
            results[index] = {
                "duration": _text_clip_duration(clip), "width": width, "height": height,
                "fps": fps, "codec": "text", "audio_codec": "", "has_audio": False,
                "media_type": "text", "source_size": 0, "source_mtime_ns": 0,
            }
            continue
        path = str(clip.get("path", "") or "")
        indexes_by_path.setdefault(path, []).append(index)
        hint = clip.get("media_metadata") if isinstance(clip.get("media_metadata"), dict) else None
        if path not in hints or hints[path] is None:
            hints[path] = hint
    if not indexes_by_path:
        return [dict(item or {}) for item in results]
    unique_count = len(indexes_by_path)
    overall = float(overall_timeout) if overall_timeout is not None else max(
        float(per_file_timeout) + 5.0,
        math.ceil(unique_count / max(1, env_int("VME_MEDIA_PROBE_JOBS", 4, 1, 4))) * float(per_file_timeout),
    )
    internal_cancel = threading.Event()
    combined = _CombinedCancel(cancel_event, internal_cancel)
    started = time.monotonic()
    # Phase-00's measured resource envelope permits at most four concurrent
    # probes.  Keep the environment override useful for reducing parallelism,
    # but never let it expand beyond that durable budget.
    workers = min(unique_count, env_int("VME_MEDIA_PROBE_JOBS", 4, 1, 4))
    paths = iter(indexes_by_path)
    futures: dict[concurrent.futures.Future, str] = {}
    pending: set[concurrent.futures.Future] = set()

    def fill_window() -> None:
        while len(pending) < workers:
            try:
                path = next(paths)
            except StopIteration:
                return
            while True:
                if combined.is_set():
                    raise RuntimeError("render canceled during media probe")
                remaining = overall - (time.monotonic() - started)
                if remaining <= 0:
                    raise RuntimeError(
                        f"media probe overall deadline exceeded ({overall:.1f}s) during admission"
                    )
                try:
                    future = _PROBE_EXECUTOR.submit(
                        probe_video,
                        path,
                        timeout=per_file_timeout,
                        cancel_event=combined,
                        metadata_hint=hints.get(path),
                        admission_timeout=min(0.25, remaining),
                        owner="media-probe",
                    )
                    break
                except AdmissionRejected as exc:
                    if exc.status == 503:
                        raise RuntimeError("media probe admission is closed") from exc
                    continue
            futures[future] = path
            pending.add(future)

    try:
        fill_window()
        while pending:
            if combined.is_set():
                internal_cancel.set()
                raise RuntimeError("render canceled during media probe")
            remaining = overall - (time.monotonic() - started)
            if remaining <= 0:
                internal_cancel.set()
                paths = [Path(futures[item]).name for item in pending]
                raise RuntimeError(
                    f"media probe overall deadline exceeded ({overall:.1f}s); pending: {', '.join(paths[:8])}"
                )
            done, pending = concurrent.futures.wait(
                pending, timeout=min(0.1, remaining),
                return_when=concurrent.futures.FIRST_COMPLETED,
            )
            for future in done:
                path = futures[future]
                value = future.result()
                if value.get("error"):
                    positions = ",".join(str(i) for i in indexes_by_path[path][:12])
                    raise RuntimeError(
                        f"probe clip index(es) {positions} ({Path(path).name}): {value['error']}"
                    )
                for index in indexes_by_path[path]:
                    results[index] = dict(value)
            fill_window()
    finally:
        unfinished = [future for future in futures if not future.done()]
        if unfinished:
            internal_cancel.set()
            for future in unfinished:
                future.cancel()
            concurrent.futures.wait(unfinished, timeout=max(1.0, per_file_timeout + 2.0))
    return [dict(item or {}) for item in results]


def media_probe_metrics() -> dict:
    with _PROBE_LOCK:
        return {
            "counters": dict(_PROBE_METRICS),
            "memory_entries": len(_PROBE_MEMORY),
            "memory_limit": _PROBE_MEMORY_MAX,
            "inflight": len(_PROBE_INFLIGHT),
            "cache_dir": str(_PROBES_DIR),
        }


# ffmpeg/ffprobe treat an input string with a protocol prefix (http://,
# concat:, pipe:, data:, subfile:, …) as a network/pseudo source rather than a
# local file. The probe/thumbnail/waveform tool routes hand the caller's
# `path` straight to ffmpeg, so without this guard a token-bearing caller could
# turn them into an SSRF / arbitrary-input primitive. Require a plain local
# path: no protocol prefix, and no leading '-' (which ffprobe would parse as an
# option). Windows drive paths (C:\…, C:/…) and WSL paths (/mnt/…) pass.
_URL_PROTOCOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://")
_UNC_PATH_RE = re.compile(r"^(\\\\\?\\UNC\\|\\\\(?!\?\\))", re.IGNORECASE)
_FFMPEG_PSEUDO_PROTOCOLS = (
    "concat:", "pipe:", "subfile:", "crypto:", "data:", "async:", "cache:",
    "fd:", "ffrtmphttp:", "gopher:", "hls:", "httpproxy:", "mmsh:", "mmst:",
    "rtp:", "srtp:", "tcp:", "tls:", "udp:", "unix:", "md5:", "ftp:", "sftp:",
)


def _input_path_error(raw: str) -> str | None:
    """Return an error string if `raw` is not a safe local-file input for
    ffmpeg/ffprobe, else None."""
    s = str(raw or "").strip()
    if not s:
        return "missing path"
    if s.startswith("-"):
        return "invalid path"
    if _URL_PROTOCOL_RE.match(s) or s.lower().startswith(_FFMPEG_PSEUDO_PROTOCOLS):
        return "unsupported path (only local files are allowed)"
    if is_wsl() and _UNC_PATH_RE.match(s):
        return "unsupported network path (copy the file to a local Windows drive)"
    return None


@tool("video/probe", "Probe a video file for duration/dimensions/fps/codec")
def tool_probe(params: dict) -> dict:
    path = params.get("path", "")
    err = _input_path_error(path)
    if err:
        return {"error": err}
    return probe_video(to_wsl_path(path))


# ── Thumbnail ───────────────────────────────────────────────────
def thumbnail_data_url(path: str, t: float = 0.0, width: int = 160) -> str:
    """Extract one JPEG frame → data URL. Returns error string on failure.

    Disk-cached at ``cache/thumbnails/{sha1}.jpg`` keyed by source
    mtime+size+(t,width). Cache hits skip ffmpeg entirely (~5-10 ms vs
    50-300 ms cold).
    """
    key = _cache_key_for(path, "thumb", round(float(t), 3), int(width))
    cache_path = _THUMBS_DIR / f"{key}.jpg" if key else None
    if cache_path is not None and cache_path.is_file():
        try:
            jpg = cache_path.read_bytes()
            # Touch atime so LRU sees this as recent. Path.touch() updates
            # mtime which we also use as the LRU fallback ranking key.
            try:
                os.utime(cache_path, None)
            except OSError:
                pass
            return f"data:image/jpeg;base64,{base64.b64encode(jpg).decode('ascii')}"
        except OSError as e:
            log.debug("thumb cache read failed: %s", e)
    cmd = [ffmpeg_cmd(), "-nostdin", "-hide_banner", "-loglevel", "error",
           "-ss", str(max(0.0, float(t))),
           "-i", path,
           "-frames:v", "1",
           "-vf", f"scale={width}:-1",
           "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
    try:
        # subprocess is already imported at module top — no need to reimport.
        # Cap concurrent ffmpeg probes (shared with probe/waveform + tool
        # routes); only the cache MISS path runs ffmpeg, so cache hits above
        # are never serialized.
        with MEDIA_PROBE_SEM:
            r = subprocess.run(cmd, capture_output=True, timeout=15,
                               stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            err = r.stderr.decode("utf-8", errors="replace")[:200]
            return f"ffmpeg rc={r.returncode}: {err}"
        jpg = r.stdout
        if cache_path is not None:
            try:
                tmp = cache_path.with_suffix(".jpg.part")
                tmp.write_bytes(jpg)
                tmp.replace(cache_path)
                _cache_enforce(_THUMBS_POLICY)
            except OSError as e:
                log.debug("thumb cache write failed: %s", e)
        return f"data:image/jpeg;base64,{base64.b64encode(jpg).decode('ascii')}"
    except Exception as e:
        return f"thumbnail error: {e}"


def waveform_peaks(path: str, count: int = 128) -> dict:
    """Return normalized mono audio peak buckets for timeline waveforms.

    Disk-cached at ``cache/waveforms/{sha1}.json`` keyed by source
    mtime+size+count.
    """
    try:
        count = max(16, min(512, int(count)))
    except (TypeError, ValueError):
        count = 128
    key = _cache_key_for(path, "wave", int(count))
    cache_path = _WAVES_DIR / f"{key}.json" if key else None
    if cache_path is not None and cache_path.is_file():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            try:
                os.utime(cache_path, None)
            except OSError:
                pass
            return data
        except (OSError, ValueError) as e:
            log.debug("waveform cache read failed: %s", e)
    cmd = [
        ffmpeg_cmd(), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", path,
        "-vn", "-ac", "1", "-ar", "8000",
        "-f", "f32le", "-",
    ]
    try:
        with MEDIA_PROBE_SEM:
            r = subprocess.run(cmd, capture_output=True, timeout=90,
                               stdin=subprocess.DEVNULL)
    except Exception as e:
        return {"error": f"waveform error: {e}"}
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", errors="replace")[:400]
        return {"error": f"ffmpeg rc={r.returncode}: {err}"}
    raw = r.stdout
    n = len(raw) // 4
    if n <= 0:
        return {"error": "no audio samples"}
    # Bucket the decoded PCM to `count` peak values. Vectorize with numpy when
    # available (orders of magnitude faster than the per-sample Python loop for
    # long sources); fall back to the pure-Python loop otherwise. (Audit L33)
    try:
        import numpy as _np
    except Exception:
        _np = None
    if _np is not None:
        arr = _np.abs(_np.frombuffer(raw[:n * 4], dtype="<f4"))
        idx = _np.minimum(_np.arange(n) * count // n, count - 1)
        peaks_arr = _np.zeros(count, dtype="float32")
        _np.maximum.at(peaks_arr, idx, arr)
        peaks = peaks_arr.tolist()
    else:
        samples = array("f")
        samples.frombytes(raw[:n * 4])
        peaks = [0.0] * count
        for i, sample in enumerate(samples):
            b = min(count - 1, int(i * count / n))
            v = abs(float(sample))
            if v > peaks[b]:
                peaks[b] = v
    max_peak = max(peaks) or 1.0
    # sqrt gives low-level audio enough visual height without clipping peaks.
    norm = [round(min(1.0, (p / max_peak) ** 0.5), 4) for p in peaks]
    result = {"peaks": norm, "count": count, "samples": n, "sample_rate": 8000}
    if cache_path is not None:
        try:
            tmp = cache_path.with_suffix(".json.part")
            tmp.write_text(json.dumps(result), encoding="utf-8")
            tmp.replace(cache_path)
            _cache_enforce(_WAVES_POLICY)
        except OSError as e:
            log.debug("waveform cache write failed: %s", e)
    return result


def audio_loudness_analysis(path: str) -> dict:
    """Measure EBU R128 loudness and true peak for one media file.

    Unlike ``waveform_peaks``, these values are not normalized for display and
    can therefore qualify a rendered mix. Results are cached against source
    path, mtime, and size just like the other read-only media probes.
    """
    key = _cache_key_for(path, "ebur128", 1)
    cache_path = _PROBES_DIR / f"{key}.audio.json" if key else None
    if cache_path is not None and cache_path.is_file():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            try:
                os.utime(cache_path, None)
            except OSError:
                pass
            return data
        except (OSError, ValueError) as exc:
            log.debug("audio analysis cache read failed: %s", exc)

    cmd = [
        ffmpeg_cmd(), "-nostdin", "-hide_banner", "-nostats",
        "-i", path,
        "-map", "0:a:0",
        "-filter_complex", "ebur128=peak=true",
        "-f", "null", "-",
    ]
    try:
        with MEDIA_PROBE_SEM:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                timeout=120,
                stdin=subprocess.DEVNULL,
            )
    except Exception as exc:
        return {"error": f"audio analysis error: {exc}"}
    stderr = completed.stderr.decode("utf-8", errors="replace")
    if completed.returncode != 0:
        return {"error": f"ffmpeg rc={completed.returncode}: {stderr[-600:]}"}
    summary = stderr.rsplit("Summary:", 1)[-1]

    def metric(pattern: str) -> float | None:
        match = re.search(pattern, summary, re.IGNORECASE | re.MULTILINE)
        if match is None:
            return None
        value = match.group(1).lower()
        if value in {"-inf", "inf", "+inf"}:
            return None
        try:
            return round(float(value), 3)
        except ValueError:
            return None

    integrated = metric(r"^\s*I:\s*(-?(?:inf|\d+(?:\.\d+)?))\s+LUFS")
    loudness_range = metric(r"^\s*LRA:\s*(-?(?:inf|\d+(?:\.\d+)?))\s+LU")
    lra_low = metric(r"^\s*LRA low:\s*(-?(?:inf|\d+(?:\.\d+)?))\s+LUFS")
    lra_high = metric(r"^\s*LRA high:\s*(-?(?:inf|\d+(?:\.\d+)?))\s+LUFS")
    true_peak = metric(r"^\s*Peak:\s*(-?(?:inf|\d+(?:\.\d+)?))\s+dBFS")
    if integrated is None and true_peak is None:
        return {"error": "ffmpeg ebur128 summary did not contain measurable audio"}
    result = {
        "standard": "EBU R128",
        "integrated_lufs": integrated,
        "loudness_range_lu": loudness_range,
        "lra_low_lufs": lra_low,
        "lra_high_lufs": lra_high,
        "true_peak_dbtp": true_peak,
        "true_peak_headroom_db": round(-true_peak, 3) if true_peak is not None else None,
        "sample_or_true_peak_clipping": bool(true_peak is not None and true_peak >= 0.0),
        "recommended_minus_1_dbtp_headroom": bool(
            true_peak is not None and true_peak <= -1.0
        ),
    }
    if cache_path is not None:
        try:
            temporary = cache_path.with_suffix(cache_path.suffix + ".part")
            temporary.write_text(json.dumps(result), encoding="utf-8")
            temporary.replace(cache_path)
            _cache_enforce(_PROBES_POLICY)
        except OSError as exc:
            log.debug("audio analysis cache write failed: %s", exc)
    return result


@tool("video/thumbnail", "Extract a thumbnail JPEG as base64 data URL")
def tool_thumbnail(params: dict) -> dict:
    path = params.get("path", "")
    err = _input_path_error(path)
    if err:
        return {"error": err}
    t = float(params.get("time", 0.0))
    width = int(params.get("width", 160))
    out = thumbnail_data_url(to_wsl_path(path), t, width)
    if out.startswith("data:"):
        return {"image": out}
    return {"error": out}


@tool("audio/waveform", "Extract normalized audio peak buckets")
def tool_waveform(params: dict) -> dict:
    path = params.get("path", "")
    err = _input_path_error(path)
    if err:
        return {"error": err}
    count = int(params.get("count", 128) or 128)
    return waveform_peaks(to_wsl_path(path), count)


@tool("audio/analyze", "Measure EBU R128 loudness and true peak")
def tool_audio_analyze(params: dict) -> dict:
    path = params.get("path", "")
    err = _input_path_error(path)
    if err:
        return {"error": err}
    return audio_loudness_analysis(to_wsl_path(path))


# ── Render: the xfade chain ─────────────────────────────────────
_SAFE_FILENAME = re.compile(r"^[A-Za-z0-9._\- ]+$")


def _sanitize_filename(name: str, default_prefix: str = "video") -> str:
    name = (name or "").strip()
    if not name:
        return f"{default_prefix}_{int(time.time())}.mp4"
    # strip directory parts
    name = name.replace("\\", "/").split("/")[-1]
    if not _SAFE_FILENAME.match(name):
        # aggressively clean
        name = re.sub(r"[^A-Za-z0-9._\- ]", "_", name)
    if not name.lower().endswith((".mp4", ".mov", ".mkv", ".webm")):
        name += ".mp4"
    return name


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _pick_fit(mode: str, clip_w: int, clip_h: int, out_w: int, out_h: int) -> str:
    """Decide 'cover' (crop to fill) or 'contain' (pad with bars) for
    a single clip given the output dimensions and the global fit_mode.

    Modes:
      letterbox → always 'contain' (preserve full frame, black bars)
      fill      → always 'cover'   (crop to fill, no bars)
      auto      → asymmetric default: scale to output height, then crop
                  width if larger, pad width if smaller. Equivalent to:
                    clip_aspect >= out_aspect → cover
                    clip_aspect <  out_aspect → contain
                  (horizontal clip → vertical out: crop L/R;
                   vertical clip   → horizontal out: pillarbox.)
    """
    if mode == "letterbox":
        return "contain"
    if mode == "fill":
        return "cover"
    if not clip_w or not clip_h or not out_w or not out_h:
        return "contain"
    return "cover" if (clip_w / clip_h) >= (out_w / out_h) else "contain"


def _scale_flags(output: dict | None) -> str:
    mode = str((output or {}).get("scale_quality", "auto") or "auto").lower()
    if mode == "fast":
        return "bicubic"
    return "lanczos+accurate_rnd+full_chroma_int"


def _hex_color(value: str, default: str = "#000000") -> str:
    s = str(value or "").strip()
    return s if re.match(r"^#[0-9A-Fa-f]{6}$", s) else default


def _blend_hex_over_black(value: str, opacity: float) -> str:
    s = _hex_color(value, "#000000").lstrip("#")
    try:
        alpha = _clamp(float(opacity), 0.0, 1.0)
        r = int(s[0:2], 16)
        g = int(s[2:4], 16)
        b = int(s[4:6], 16)
    except (TypeError, ValueError):
        alpha, r, g, b = 0.0, 0, 0, 0
    return f"0x{round(r * alpha):02X}{round(g * alpha):02X}{round(b * alpha):02X}"


def _background_spec(output: dict | None) -> dict:
    raw = (output or {}).get("background")
    raw = raw if isinstance(raw, dict) else {}
    patterns = raw.get("patterns") if isinstance(raw.get("patterns"), list) else []
    first = patterns[0] if patterns and isinstance(patterns[0], dict) else {}
    pattern = str(raw.get("pattern", raw.get("style", first.get("type", "none"))) or "none").lower()
    if pattern not in {"none", "grid", "diagonal", "dots", "checker", "scanlines"}:
        pattern = "none"
    animation = str(raw.get("animation", raw.get("motion", "none")) or "none").lower()
    if animation not in {"none", "slow_drift", "horizontal_scroll", "vertical_scroll", "pulse", "shimmer"}:
        animation = "none"
    pattern_opacity = raw.get("pattern_opacity", raw.get("patternOpacity", first.get("opacity", 0.2)))
    def f(value, default):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    spec = {
        "color": _hex_color(raw.get("color", "#000000"), "#000000"),
        "opacity": _clamp(f(raw.get("opacity", 0.0), 0.0), 0.0, 1.0),
        "pattern": pattern,
        "pattern_opacity": _clamp(f(pattern_opacity, 0.2), 0.0, 1.0),
        "grain": _clamp(f(raw.get("grain", 0.0), 0.0), 0.0, 1.0),
        "animation": animation,
        "speed": _clamp(f(raw.get("speed", 0.35), 0.35), 0.05, 2.0),
    }
    raw_keyframes = raw.get(bridge_anim.KEYFRAMES_JSON_FIELD, raw.get("keyFrames", None))
    keyframes = bridge_anim.normalize_keyframe_groups(raw_keyframes, duration=None)
    background_props = set(bridge_anim.BACKGROUND_KEYFRAME_TARGET_DEFAULTS)
    keyframes = [
        group for group in keyframes
        if isinstance(group, dict) and str(group.get("property", "") or "") in background_props
    ]
    if keyframes:
        spec[bridge_anim.KEYFRAMES_JSON_FIELD] = keyframes
    return spec


def _background_pad_color(output: dict | None) -> str:
    bg = _background_spec(output)
    return _blend_hex_over_black(bg["color"], bg["opacity"])


def _background_needs_base(output: dict | None) -> bool:
    bg = _background_spec(output)
    pattern_visible = bg["pattern"] != "none" and bg["pattern_opacity"] > 0.001
    visible = bg["opacity"] > 0.001 or pattern_visible or bg["grain"] > 0.001
    return visible or bridge_beats.background_has_reactors(output) or _background_has_keyframes(output)


def _background_keyframes(output: dict | None) -> list[dict]:
    raw = _background_spec(output).get(bridge_anim.KEYFRAMES_JSON_FIELD)
    return raw if isinstance(raw, list) else []


def _background_keyframe_points(output: dict | None, prop: str) -> list[dict]:
    group = bridge_anim.find_keyframe_group(_background_keyframes(output), prop)
    if not isinstance(group, dict):
        return []
    points = group.get("points")
    return points if isinstance(points, list) else []


def _background_has_keyframes(output: dict | None) -> bool:
    return any(
        _background_keyframe_points(output, prop)
        for prop in bridge_anim.BACKGROUND_KEYFRAME_TARGET_DEFAULTS
    )


def _background_keyframe_expr(
    output: dict | None,
    prop: str,
    default: float,
    duration: float | None,
    *,
    time_var: str = "t",
) -> tuple[str, bool]:
    points = _background_keyframe_points(output, prop)
    if not points:
        return _expr_number(default), False
    return (
        bridge_anim.ffmpeg_keyframe_expr(
            prop,
            points,
            default_value=default,
            duration=duration,
            time_var=time_var,
        ),
        True,
    )


def _background_keyframe_max(output: dict | None, prop: str, default: float) -> float:
    values = [default]
    for point in _background_keyframe_points(output, prop):
        try:
            value = float(point.get("value"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values.append(value)
    return _clamp(max(values), 0.0, 1.0)


def _background_motion_expr(animation: str, speed: float, cell: int) -> tuple[str, str]:
    step_x = speed * 18.0
    step_y = speed * 10.0
    if animation == "horizontal_scroll":
        step_y = 0.0
    elif animation == "vertical_scroll":
        step_x = 0.0
        step_y = speed * 18.0
    elif animation in {"slow_drift", "shimmer"}:
        step_x = speed * 10.0
        step_y = speed * 7.0
    else:
        step_x = 0.0
        step_y = 0.0
    x_expr = f"'mod(t*{step_x:.3f}\\,{cell})'" if step_x else "0"
    y_expr = f"'mod(t*{step_y:.3f}\\,{cell})'" if step_y else "0"
    return x_expr, y_expr


def _background_source_chain(w: int, h: int, fps: int, total: float, output: dict | None, label: str) -> str:
    bg = _background_spec(output)
    beat_exprs = bridge_beats.background_value_exprs(output, total)
    bg_opacity_key_expr, bg_opacity_keyed = _background_keyframe_expr(
        output, "background.opacity", bg["opacity"], total, time_var="T"
    )
    bg_pattern_key_expr, bg_pattern_keyed = _background_keyframe_expr(
        output, "background.pattern_opacity", bg["pattern_opacity"], total
    )
    bg_pattern_key_expr_T, _bg_pattern_keyed_T = _background_keyframe_expr(
        output, "background.pattern_opacity", bg["pattern_opacity"], total, time_var="T"
    )
    base_opacity = 1.0 if bg_opacity_keyed else bg["opacity"]
    source_filter = f"color=c={_blend_hex_over_black(bg['color'], base_opacity)}:s={w}x{h}:r={fps}:d={max(0.1, total):.3f}"
    alpha = _background_keyframe_max(output, "background.pattern_opacity", bg["pattern_opacity"]) if bg_pattern_keyed else bg["pattern_opacity"]
    pattern = bg["pattern"]
    animation = bg["animation"]
    speed = bg["speed"]

    def drawgrid(cell: int, thick: int, color: str) -> str:
        x_expr, y_expr = _background_motion_expr(animation, speed, cell)
        return (
            f"drawgrid=x={x_expr}:y={y_expr}:width={cell}:height={cell}:"
            f"thickness={thick}:color={color}"
        )

    def append_pattern_filters(items: list[str], pattern_alpha: float) -> None:
        if pattern == "grid" and pattern_alpha > 0:
            items.append(drawgrid(64, 1, f"white@{pattern_alpha * 0.35:.3f}"))
        elif pattern == "scanlines" and pattern_alpha > 0:
            y_expr = _background_motion_expr(animation, speed, 4)[1]
            items.append(f"drawgrid=x=0:y={y_expr}:width=iw:height=4:thickness=1:color=black@{pattern_alpha * 0.45:.3f}")
        elif pattern == "checker" and pattern_alpha > 0:
            items.append(drawgrid(48, 24, f"white@{pattern_alpha * 0.08:.3f}"))
        elif pattern == "dots" and pattern_alpha > 0:
            items.append(drawgrid(28, 1, f"white@{pattern_alpha * 0.20:.3f}"))
            items.append("boxblur=1:1")
        elif pattern == "diagonal" and pattern_alpha > 0:
            items.append(drawgrid(72, 1, f"white@{pattern_alpha * 0.22:.3f}"))

    filters = [source_filter, "format=yuv420p"]
    pattern_blend = bool(bg_pattern_keyed and pattern != "none" and alpha > 0)
    if not pattern_blend:
        append_pattern_filters(filters, alpha)

    tail_filters: list[str] = []
    if bg["grain"] > 0:
        amount = int(round(bg["grain"] * 28))
        if amount > 0:
            tail_filters.append(f"noise=alls={amount}:allf=t+u")
    if animation in {"pulse", "shimmer"} and (alpha > 0 or bg["opacity"] > 0 or bg["grain"] > 0):
        pulse = f"sin(2*PI*t*{speed:.3f})"
        tail_filters.append(f"eq=brightness='0.035*{pulse}':contrast='1+0.035*{pulse}'")
    if bg_opacity_keyed:
        opacity_expr = _clamped_ff_expr(bg_opacity_key_expr, 0.0, 1.0)
        tail_filters.append(
            "format=rgb24,"
            f"geq=r='r(X,Y)*({opacity_expr})':"
            f"g='g(X,Y)*({opacity_expr})':"
            f"b='b(X,Y)*({opacity_expr})'"
        )
    if bg_pattern_keyed and not pattern_blend:
        pattern_expr = _clamped_ff_expr(bg_pattern_key_expr, 0.0, 1.0)
        tail_filters.append(
            "eq=brightness='min(0.25\\,0.12*("
            f"{pattern_expr}"
            "))':saturation='1+0.20*("
            f"{pattern_expr}"
            ")':eval=frame"
        )
    bg_opacity_expr = beat_exprs.get("background.opacity")
    if bg_opacity_expr:
        tail_filters.append(
            "eq=brightness='min(0.35\\,0.20*("
            f"{bg_opacity_expr}"
            "))':contrast='1+0.12*("
            f"{bg_opacity_expr}"
            ")':eval=frame"
        )
    bg_pattern_expr = beat_exprs.get("background.pattern_opacity")
    if bg_pattern_expr:
        tail_filters.append(
            "eq=brightness='min(0.25\\,0.12*("
            f"{bg_pattern_expr}"
            "))':saturation='1+0.20*("
            f"{bg_pattern_expr}"
            ")':eval=frame"
        )
    if pattern_blend:
        stem = re.sub(r"[^A-Za-z0-9_]", "", label.strip("[]")) or "bg"
        base_label = f"[{stem}base]"
        pattern_label = f"[{stem}pattern]"
        pattern_filters = [source_filter, "format=yuv420p"]
        append_pattern_filters(pattern_filters, alpha)
        pattern_expr = _clamped_ff_expr(bg_pattern_key_expr_T, 0.0, 1.0)
        blend = (
            f"{base_label}{pattern_label}"
            f"blend=all_expr='A*(1-({pattern_expr}))+B*({pattern_expr})'"
        )
        tail = ("," + ",".join(tail_filters)) if tail_filters else ""
        return ";".join([
            ",".join(filters) + base_label,
            ",".join(pattern_filters) + pattern_label,
            f"{blend}{tail}{label}",
        ])
    filters.extend(tail_filters)
    return ",".join(filters) + label


def _scale_chain(fit: str, w: int, h: int, output: dict | None = None,
                 transparent_pad: bool = False) -> str:
    """Build the ffmpeg scale/pad/crop filter for one clip given an
    already-chosen fit ('cover' or 'contain') and target dims."""
    if fit == "cover":
        # Scale to cover (at least one dim matches, the other overflows),
        # then crop the overflow from the center.
        return (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags={_scale_flags(output)},"
                f"crop={w}:{h}")
    # contain — scale down to fit, pad the remainder with black
    if transparent_pad:
        return (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags={_scale_flags(output)},"
                f"format=rgba,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black@0")
    return (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags={_scale_flags(output)},"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:{_background_pad_color(output)}")


def _render_transform(clip: dict) -> dict:
    raw = clip.get(bridge_anim.TRANSFORM_JSON_FIELD)
    return bridge_anim.normalize_transform(raw if isinstance(raw, dict) else None)


def _scale_chain_for_transform(transform: dict, global_fit: str, clip_w: int, clip_h: int,
                               out_w: int, out_h: int, output: dict | None = None,
                               transparent_pad: bool = False) -> tuple[str, str]:
    fit = str(transform.get("fit", "output") or "output").lower()
    flags = _scale_flags(output)
    if fit == "output":
        picked = _pick_fit(global_fit, clip_w, clip_h, out_w, out_h)
        return _scale_chain(picked, out_w, out_h, output, transparent_pad=transparent_pad), f"output:{picked}"
    if fit == "contain":
        return (
            f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:flags={flags}",
            "contain",
        )
    if fit == "cover":
        return (
            f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase:flags={flags},"
            f"crop={out_w}:{out_h}",
            "cover",
        )
    if fit == "stretch":
        return f"scale={out_w}:{out_h}:flags={flags}", "stretch"
    # original/manual: keep source-space dimensions, then apply the transform
    # scale and output-position fields below.
    return "scale=ceil(iw/2)*2:ceil(ih/2)*2:flags=" + flags, fit if fit in {"original", "manual"} else "manual"


def _crop_pair(a: float, b: float) -> tuple[float, float]:
    a = _clamp(float(a or 0.0), 0.0, 0.95)
    b = _clamp(float(b or 0.0), 0.0, 0.95)
    total = a + b
    if total > 0.98:
        scale = 0.98 / total
        a *= scale
        b *= scale
    return a, b


def _transform_float(transform: dict, key: str, default: float,
                     lo: float, hi: float) -> float:
    try:
        value = float(transform.get(key, default))
    except (TypeError, ValueError):
        value = default
    if not math.isfinite(value):
        value = default
    return _clamp(value, lo, hi)


def _expr_number(value: float) -> str:
    return f"{float(value):.6f}".rstrip("0").rstrip(".") or "0"


def _clip_keyframes(clip: dict | None) -> list[dict]:
    if not isinstance(clip, dict):
        return []
    raw = clip.get(bridge_anim.KEYFRAMES_JSON_FIELD)
    return raw if isinstance(raw, list) else []


def _keyframe_points(clip: dict | None, prop: str, effect_id: str = "") -> list[dict]:
    group = bridge_anim.find_keyframe_group(_clip_keyframes(clip), prop, effect_id)
    if not isinstance(group, dict):
        return []
    points = group.get("points")
    return points if isinstance(points, list) else []


def _has_keyframe_points(clip: dict | None, prop: str) -> bool:
    return bool(_keyframe_points(clip, prop))


def _keyframe_numeric_values(clip: dict | None, prop: str, static_value: float) -> list[float]:
    values = [static_value]
    for point in _keyframe_points(clip, prop):
        try:
            value = float(point.get("value"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values.append(value)
    return values


def _effect_keyframe_id(effect: dict | None) -> str:
    if not isinstance(effect, dict):
        return ""
    return bridge_anim.normalize_effect_id(
        effect.get("effect_id", effect.get("effectId", effect.get("id", "")))
    )


def _effect_keyframe_points(clip: dict | None, effect: dict, prop: str) -> list[dict]:
    if (
        isinstance(effect, dict)
        and effect.get("_beat_generated")
        and not effect.get("_keyframe_generated")
        and not _effect_keyframe_id(effect)
    ):
        return []
    effect_id = _effect_keyframe_id(effect)
    points = _keyframe_points(clip, prop, effect_id)
    if not points and effect_id:
        # API callers may omit effect_id when a clip has a single matching
        # effect. Treat that as a predictable fallback, not a hard render miss.
        points = _keyframe_points(clip, prop, "")
    return points


def _freeze_clip_at_zero(clip: dict, duration: float) -> dict:
    """Materialize the official local-time-zero state for transition pre-roll."""
    frozen = copy.deepcopy(clip)
    transform = dict(frozen.get("transform") or {})
    effect_lists = [
        frozen.get("effects") if isinstance(frozen.get("effects"), list) else [],
        frozen.get("track_effects") if isinstance(frozen.get("track_effects"), list) else [],
    ]
    for group in _clip_keyframes(frozen):
        if not isinstance(group, dict):
            continue
        prop = str(group.get("property", "") or "")
        points = group.get("points")
        if not prop or not isinstance(points, list) or not points:
            continue
        usable = []
        for point in points:
            try:
                when = float(point.get("time", 0.0)) if isinstance(point, dict) else float(point[0])
                value = float(point.get("value")) if isinstance(point, dict) else float(point[1])
            except (TypeError, ValueError, IndexError):
                continue
            if math.isfinite(when) and math.isfinite(value):
                usable.append((when, value))
        if not usable:
            continue
        usable.sort(key=lambda item: item[0])
        initial = usable[0][1]
        if prop.startswith("transform."):
            transform[prop.split(".", 1)[1]] = initial
            continue
        if "." not in prop:
            continue
        effect_type, field = prop.split(".", 1)
        wanted_id = bridge_anim.normalize_effect_id(
            group.get("effect_id", group.get("effectId", ""))
        )
        for values in effect_lists:
            candidates = [
                effect for effect in values
                if isinstance(effect, dict)
                and str(effect.get("type", "") or "").lower() == effect_type.lower()
                and (
                    not wanted_id
                    or _effect_keyframe_id(effect) == wanted_id
                )
            ]
            if candidates:
                candidates[0][field] = initial
                break
    frozen["transform"] = transform
    frozen.pop(bridge_anim.KEYFRAMES_JSON_FIELD, None)
    volume_points = _clip_volume_keyframes(frozen, duration)
    if volume_points:
        initial_volume = float(volume_points[0]["value"])
        frozen["volume_keyframes"] = [
            {"time": 0.0, "value": initial_volume},
            {"time": max(0.04, float(duration)), "value": initial_volume},
        ]
        frozen.pop("volumeKeyframes", None)
    for key in ("beat_reactors", "timeline_beat_reactors", "track_beat_reactors"):
        frozen.pop(key, None)
    return frozen


def _effect_keyframe_numeric_values(
    clip: dict | None,
    effect: dict,
    prop: str,
    static_value: float,
) -> list[float]:
    values = [static_value]
    for point in _effect_keyframe_points(clip, effect, prop):
        try:
            value = float(point.get("value"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values.append(value)
    return values


def _effect_keyframe_expr(
    clip: dict | None,
    effect: dict,
    prop: str,
    static_value: float,
    duration: float | None,
    *,
    time_var: str = "t",
) -> str | None:
    points = _effect_keyframe_points(clip, effect, prop)
    if not points:
        return None
    return bridge_anim.ffmpeg_keyframe_expr(
        prop,
        points,
        default_value=static_value,
        duration=duration,
        time_var=time_var,
    )


def _beat_expr_for_time_var(expr: str, time_var: str) -> str:
    if time_var == "t":
        return expr
    if time_var == "T":
        return _geq_time_expr(expr)
    # Perspective keyframes use output frame number (`on`) rather than
    # timeline seconds. Accept only the exact compiler-owned shape used by
    # `_transform_scale_filter`; never splice an arbitrary filter expression.
    if re.fullmatch(r"\(on/[1-9][0-9]*\)", str(time_var or "")):
        return re.sub(r"(?<![A-Za-z_])t(?![A-Za-z_])", time_var, expr)
    return expr


def _beat_transform_details(clip: dict | None, prop: str, duration: float | None) -> list[dict]:
    if not isinstance(clip, dict) or prop not in TRANSFORM_BEAT_RENDER_TARGETS:
        return []
    details = bridge_beats.target_value_expr_details_for_clip(
        clip,
        duration,
        properties={prop},
        target_kind="clip",
    )
    return list(details.get(prop, []))[:8]


def _transform_has_beat_target(clip: dict | None, props: set[str]) -> bool:
    return bool(
        isinstance(clip, dict)
        and bridge_beats.has_reactor_target(
            clip,
            props & TRANSFORM_BEAT_RENDER_TARGETS,
            target_kind="clip",
        )
    )


def _combine_transform_beat_expr(
    clip: dict | None,
    prop: str,
    base_expr: str,
    lo: float,
    hi: float,
    duration: float | None,
    *,
    time_var: str,
) -> tuple[str, bool]:
    details = _beat_transform_details(clip, prop, duration)
    if not details:
        return base_expr, False
    expr = base_expr
    for item in details:
        mix_mode = str(item.get("mix_mode", "override") or "override").lower()
        if mix_mode == "add":
            delta_expr = _beat_expr_for_time_var(str(item.get("delta_expr", "0") or "0"), time_var)
            expr = f"({expr})+({delta_expr})"
        elif mix_mode == "multiply":
            delta_expr = _beat_expr_for_time_var(str(item.get("delta_expr", "0") or "0"), time_var)
            expr = f"({expr})*(1+({delta_expr}))"
        else:
            value_expr = _beat_expr_for_time_var(str(item.get("value_expr", base_expr) or base_expr), time_var)
            expr = value_expr
    return _clamped_ff_expr(expr, lo, hi), True


def _transform_value_expr(
    clip: dict | None,
    transform: dict,
    field: str,
    default: float,
    lo: float,
    hi: float,
    duration: float | None,
    *,
    time_var: str = "t",
) -> tuple[str, bool, float]:
    static_value = _transform_float(transform, field, default, lo, hi)
    prop = f"transform.{field}"
    points = _keyframe_points(clip, prop)
    if points:
        base_expr = bridge_anim.ffmpeg_keyframe_expr(
            prop,
            points,
            default_value=static_value,
            duration=duration,
            time_var=time_var,
        )
        beat_expr, beat_dynamic = _combine_transform_beat_expr(
            clip, prop, base_expr, lo, hi, duration, time_var=time_var
        )
        return beat_expr, True, static_value
    base_expr = _expr_number(static_value)
    beat_expr, beat_dynamic = _combine_transform_beat_expr(
        clip, prop, base_expr, lo, hi, duration, time_var=time_var
    )
    return beat_expr, beat_dynamic, static_value


def _clamped_ff_expr(expr: str, lo: float, hi: float) -> str:
    return f"min({_expr_number(hi)}\\,max({_expr_number(lo)}\\,({expr})))"


def _even_dimension(value: float) -> int:
    if not math.isfinite(value):
        value = 2.0
    return max(2, int(math.ceil(max(1.0, value) / 2.0) * 2))


def _transform_base_dimensions(
    transform: dict,
    global_fit: str,
    clip_w: int,
    clip_h: int,
    out_w: int,
    out_h: int,
    crop_w: float,
    crop_h: float,
) -> tuple[int, int]:
    fit = str(transform.get("fit", "output") or "output").lower()
    if fit == "output":
        return _even_dimension(out_w * crop_w), _even_dimension(out_h * crop_h)
    if fit in {"cover", "stretch"}:
        return _even_dimension(out_w * crop_w), _even_dimension(out_h * crop_h)
    if fit == "contain":
        src_w = max(1.0, float(clip_w or 1))
        src_h = max(1.0, float(clip_h or 1))
        ratio = min(out_w / src_w, out_h / src_h)
        return _even_dimension(src_w * ratio * crop_w), _even_dimension(src_h * ratio * crop_h)
    return _even_dimension(float(clip_w or 1) * crop_w), _even_dimension(float(clip_h or 1) * crop_h)


def _beat_scale_max(clip: dict | None, prop: str, base_max: float) -> float:
    out = base_max
    for item in _beat_transform_details(clip, prop, None):
        mix_mode = str(item.get("mix_mode", "override") or "override").lower()
        try:
            delta = float(item.get("delta", 0.0) or 0.0)
            target_max = float(item.get("max", base_max) or base_max)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(delta) or not math.isfinite(target_max):
            continue
        if mix_mode == "multiply":
            out = max(out, base_max * max(1.0, 1.0 + abs(delta)), target_max)
        elif mix_mode == "add":
            out = max(out, base_max + abs(delta), target_max)
        else:
            out = max(out, target_max)
    return _clamp(out, 0.01, 64.0)


def _transform_scale_maxima(clip: dict | None, transform: dict) -> tuple[float, float]:
    scale_static = _transform_float(transform, "scale", 1.0, 0.01, 8.0)
    scale_x_static = _transform_float(transform, "scale_x", 1.0, 0.01, 8.0)
    scale_y_static = _transform_float(transform, "scale_y", 1.0, 0.01, 8.0)
    scale_values = _keyframe_numeric_values(clip, "transform.scale", scale_static)
    scale_x_values = _keyframe_numeric_values(clip, "transform.scale_x", scale_x_static)
    scale_y_values = _keyframe_numeric_values(clip, "transform.scale_y", scale_y_static)
    scale_max = _beat_scale_max(clip, "transform.scale", max(scale_values))
    scale_x_max = _beat_scale_max(clip, "transform.scale_x", max(scale_x_values))
    scale_y_max = _beat_scale_max(clip, "transform.scale_y", max(scale_y_values))
    max_sx = scale_max * scale_x_max
    max_sy = scale_max * scale_y_max
    return _clamp(max_sx, 0.01, 64.0), _clamp(max_sy, 0.01, 64.0)


def _transform_scale_ratios(
    clip: dict | None,
    transform: dict,
    duration: float | None,
) -> tuple[str, str, bool]:
    if not any(
        _has_keyframe_points(clip, prop)
        for prop in ("transform.scale", "transform.scale_x", "transform.scale_y")
    ) and not _transform_has_beat_target(clip, TRANSFORM_BEAT_SCALE_TARGETS):
        return "1", "1", False
    scale_expr, _scale_dynamic, _scale_static = _transform_value_expr(
        clip, transform, "scale", 1.0, 0.01, 8.0, duration
    )
    scale_x_expr, _scale_x_dynamic, _scale_x_static = _transform_value_expr(
        clip, transform, "scale_x", 1.0, 0.01, 8.0, duration
    )
    scale_y_expr, _scale_y_dynamic, _scale_y_static = _transform_value_expr(
        clip, transform, "scale_y", 1.0, 0.01, 8.0, duration
    )
    max_sx, max_sy = _transform_scale_maxima(clip, transform)
    sx_ratio = _clamped_ff_expr(
        f"(({scale_expr})*({scale_x_expr}))/{_expr_number(max_sx)}",
        0.0001,
        1.0,
    )
    sy_ratio = _clamped_ff_expr(
        f"(({scale_expr})*({scale_y_expr}))/{_expr_number(max_sy)}",
        0.0001,
        1.0,
    )
    return sx_ratio, sy_ratio, True


def _transform_scale_filter(
    clip: dict | None,
    transform: dict,
    output: dict | None,
    duration: float | None,
    base_w: int,
    base_h: int,
) -> tuple[str | None, bool]:
    dynamic = any(
        _has_keyframe_points(clip, prop)
        for prop in ("transform.scale", "transform.scale_x", "transform.scale_y")
    ) or _transform_has_beat_target(clip, TRANSFORM_BEAT_SCALE_TARGETS)
    scale_static = _transform_float(transform, "scale", 1.0, 0.01, 8.0)
    scale_x_static = _transform_float(transform, "scale_x", 1.0, 0.01, 8.0)
    scale_y_static = _transform_float(transform, "scale_y", 1.0, 0.01, 8.0)
    if dynamic:
        max_sx, max_sy = _transform_scale_maxima(clip, transform)
        fps = max(1, int((output or {}).get("fps", 30) or 30))

        def _on_expr(field: str, default_value: float) -> str:
            static_value = _transform_float(transform, field, default_value, 0.01, 8.0)
            points = _keyframe_points(clip, f"transform.{field}")
            if points:
                frame_points = [
                    {**point, "time": float(point.get("time", 0.0) or 0.0) * fps}
                    for point in points
                ]
                base_expr = bridge_anim.ffmpeg_keyframe_expr(
                    f"transform.{field}", frame_points,
                    default_value=static_value,
                    duration=(float(duration) * fps if duration is not None else None),
                    time_var="on",
                )
            else:
                base_expr = _expr_number(static_value)
            combined, _ = _combine_transform_beat_expr(
                clip, f"transform.{field}", base_expr, 0.01, 8.0, duration,
                time_var=f"(on/{fps})",
            )
            return combined

        scale_on_expr = _on_expr("scale", 1.0)
        scale_x_on_expr = _on_expr("scale_x", 1.0)
        scale_y_on_expr = _on_expr("scale_y", 1.0)
        sx_on = _clamped_ff_expr(f"({scale_on_expr})*({scale_x_on_expr})", 0.01, 64.0)
        sy_on = _clamped_ff_expr(f"({scale_on_expr})*({scale_y_on_expr})", 0.01, 64.0)
        ratio_x_on = f"({sx_on})/{_expr_number(max_sx)}"
        ratio_y_on = f"({sy_on})/{_expr_number(max_sy)}"
        # Keep a fixed maximum-size layer so downstream overlay geometry is
        # stable.  FFmpeg's compiled perspective resampler performs the
        # animated resize. A one-pixel transparent border supplies the
        # perspective filter with transparent edge samples, so pixels outside
        # the animated destination remain transparent without an interpreted
        # per-pixel GEQ mask. The former implementation repeated the full
        # keyframe expression and coordinate resampling independently for R,
        # G, B and A, which was catastrophically slow at HD resolutions.
        return (
            f"scale=ceil(iw*{max_sx:.6f}/2)*2:ceil(ih*{max_sy:.6f}/2)*2:"
            f"flags={_scale_flags(output)},format=rgba,"
            "pad=iw+2:ih+2:1:1:color=black@0,"
            "perspective=x0=0:y0=0:"
            f"x1='W*({ratio_x_on})':y1=0:x2=0:y2='H*({ratio_y_on})':"
            f"x3='W*({ratio_x_on})':y3='H*({ratio_y_on})':"
            "sense=destination:eval=frame:interpolation=cubic"
        ), True

    sx = _clamp(scale_static * scale_x_static, 0.01, 64.0)
    sy = _clamp(scale_static * scale_y_static, 0.01, 64.0)
    if abs(sx - 1.0) > 0.0005 or abs(sy - 1.0) > 0.0005:
        return (
            f"scale=ceil(iw*{sx:.6f}/2)*2:ceil(ih*{sy:.6f}/2)*2:"
            f"flags={_scale_flags(output)}"
        ), False
    return None, False


def _transform_rotation_filter(
    clip: dict | None,
    transform: dict,
    duration: float | None,
) -> tuple[str | None, bool, float]:
    rotation_expr, rotation_dynamic, rotation_static = _transform_value_expr(
        clip, transform, "rotation", 0.0, -720.0, 720.0, duration
    )
    if rotation_dynamic:
        return (
            "format=rgba,"
            f"rotate='({rotation_expr})*PI/180':ow=rotw(iw):oh=roth(ih):c=black@0"
        ), True, rotation_static
    if abs(rotation_static) > 0.0005:
        radians = math.radians(rotation_static)
        return (
            "format=rgba,"
            f"rotate={radians:.8f}:ow=rotw(iw):oh=roth(ih):c=black@0"
        ), False, rotation_static
    return None, False, rotation_static


def _transform_geometry_filters(transform: dict, global_fit: str, clip_w: int, clip_h: int,
                                out_w: int, out_h: int, output: dict | None = None,
                                transparent_pad: bool = False,
                                clip: dict | None = None,
                                duration: float | None = None) -> tuple[list[str], str]:
    filters: list[str] = []
    scale_chain, fit_label = _scale_chain_for_transform(
        transform, global_fit, clip_w, clip_h, out_w, out_h,
        output, transparent_pad=transparent_pad,
    )
    filters.extend(part for part in scale_chain.split(",") if part)

    left, right = _crop_pair(float(transform.get("crop_left", 0.0)), float(transform.get("crop_right", 0.0)))
    top, bottom = _crop_pair(float(transform.get("crop_top", 0.0)), float(transform.get("crop_bottom", 0.0)))
    if left > 0.0005 or right > 0.0005 or top > 0.0005 or bottom > 0.0005:
        crop_w = max(0.02, 1.0 - left - right)
        crop_h = max(0.02, 1.0 - top - bottom)
        filters.append(
            f"crop=iw*{crop_w:.6f}:ih*{crop_h:.6f}:"
            f"iw*{left:.6f}:ih*{top:.6f}"
        )
    else:
        crop_w = 1.0
        crop_h = 1.0

    base_w, base_h = _transform_base_dimensions(
        transform, global_fit, clip_w, clip_h, out_w, out_h, crop_w, crop_h
    )
    scale_filter, scale_dynamic = _transform_scale_filter(
        clip, transform, output, duration, base_w, base_h
    )
    if scale_filter:
        filters.append(scale_filter)
    elif left > 0.0005 or right > 0.0005 or top > 0.0005 or bottom > 0.0005:
        filters.append(f"scale=ceil(iw/2)*2:ceil(ih/2)*2:flags={_scale_flags(output)}")

    rotation_filter, rotation_dynamic, _rotation_static = _transform_rotation_filter(
        clip, transform, duration
    )
    if rotation_filter:
        filters.append(rotation_filter)
    if rotation_filter and not rotation_dynamic:
        filters.append(f"scale=ceil(iw/2)*2:ceil(ih/2)*2:flags={_scale_flags(output)}")

    return filters, fit_label


def _transform_overlay_xy(transform: dict, clip: dict | None = None,
                          duration: float | None = None) -> tuple[str, str]:
    x_expr, _x_dynamic, _x_static = _transform_value_expr(
        clip, transform, "x", 0.5, -2.0, 3.0, duration
    )
    y_expr, _y_dynamic, _y_static = _transform_value_expr(
        clip, transform, "y", 0.5, -2.0, 3.0, duration
    )
    ax_expr, _ax_dynamic, _ax_static = _transform_value_expr(
        clip, transform, "anchor_x", 0.5, 0.0, 1.0, duration
    )
    ay_expr, _ay_dynamic, _ay_static = _transform_value_expr(
        clip, transform, "anchor_y", 0.5, 0.0, 1.0, duration
    )
    sx_ratio, sy_ratio, scale_dynamic = _transform_scale_ratios(clip, transform, duration)
    anchor_w = f"overlay_w*({sx_ratio})*({ax_expr})" if scale_dynamic else f"overlay_w*({ax_expr})"
    anchor_h = f"overlay_h*({sy_ratio})*({ay_expr})" if scale_dynamic else f"overlay_h*({ay_expr})"
    return (
        f"main_w*({x_expr})-({anchor_w})",
        f"main_h*({y_expr})-({anchor_h})",
    )


def _transform_opacity(transform: dict) -> float:
    return _transform_float(transform, "opacity", 1.0, 0.0, 1.0)


def _transform_opacity_expr(transform: dict, clip: dict | None = None,
                            duration: float | None = None) -> tuple[str, bool, float]:
    return _transform_value_expr(
        clip,
        transform,
        "opacity",
        1.0,
        0.0,
        1.0,
        duration,
        time_var="T",
    )


def _canvas_color(output: dict | None, transparent: bool) -> str:
    return "black@0" if transparent else _background_pad_color(output)


def _fps_chain(target_fps: int, source_fps: float, output: dict,
               ai_interpolated: bool = False) -> str:
    mode = str(output.get("fps_interpolation", "auto") or "auto").lower()
    if mode not in {"auto", "off", "minterpolate", "rife"}:
        mode = "auto"
    if ai_interpolated or mode == "off" or not source_fps or target_fps <= source_fps + 0.5:
        return f"fps={target_fps}"
    return (
        f"minterpolate=fps={target_fps}:mi_mode=mci:"
        "mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    )


# ── Endpoint (intro / outro) transitions ────────────────────────
# Applied to a clip edge (fade in from color and/or fade out to color).
# Unlike between-clip xfades, these use ffmpeg's single-source `fade` /
# `afade` filters on the video/audio chain before it is joined into the
# xfade graph or positioned compositor.
_ENDPOINT_TRANSITIONS = set(bridge_render_contract.ENDPOINT_TRANSITIONS)


def _endpoint_color(ttype: str) -> str | None:
    """Return the color ffmpeg should fade to/from, or None for 'cut'."""
    if ttype in ("fade", "fadeblack"):
        return "black"
    if ttype == "fadewhite":
        return "white"
    return None  # cut — no filter


def _endpoint_spec(spec: dict | None) -> tuple[str, float]:
    """Normalize a preflight-validated intro/outro spec."""
    if spec is None:
        return ("cut", 0.5)
    if not isinstance(spec, dict):
        raise ValueError("endpoint transition must be an object")
    t = str(spec.get("type", "cut")).lower()
    if t not in _ENDPOINT_TRANSITIONS:
        raise ValueError(f"unsupported endpoint transition: {t}")
    try:
        d = float(spec.get("duration", 0.5))
    except (TypeError, ValueError):
        raise ValueError("endpoint transition duration must be numeric")
    if not math.isfinite(d) or d <= 0:
        raise ValueError("endpoint transition duration must be greater than zero")
    return (t, max(0.04, min(5.0, d)))


def _clip_endpoint_spec(clip: dict, keys: tuple[str, ...]) -> tuple[str, float] | None:
    for key in keys:
        if key not in clip or clip.get(key) is None:
            continue
        return _endpoint_spec(clip.get(key))
    return None


def _clip_endpoint_maps(
    clips: list[dict],
    eff_dur: list[float],
    first_i: int,
    last_i: int,
    intro_type: str,
    intro_D: float,
    outro_type: str,
    outro_D: float,
) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """Return per-clip (type, effective duration) maps for edge fades.

    New timelines can send `intro` / `outro` on every clip. The older
    timeline-level intro/outro fields still apply to the first/last clip
    when a clip has no explicit edge spec.
    """
    ins: list[tuple[str, float]] = []
    outs: list[tuple[str, float]] = []
    for i, clip in enumerate(clips):
        in_spec = _clip_endpoint_spec(clip, ("intro", "fade_in"))
        out_spec = _clip_endpoint_spec(clip, ("outro", "fade_out"))
        if in_spec is None:
            in_spec = (intro_type, intro_D) if i == first_i else ("cut", 0.5)
        if out_spec is None:
            out_spec = (outro_type, outro_D) if i == last_i else ("cut", 0.5)

        in_type, in_D = in_spec
        out_type, out_D = out_spec
        in_eff = min(in_D, eff_dur[i] * 0.45) if in_type != "cut" else 0.0
        out_eff = min(out_D, eff_dur[i] * 0.45) if out_type != "cut" else 0.0
        ins.append((in_type, in_eff))
        outs.append((out_type, out_eff))
    return ins, outs


def _cpu_encode_args(output: dict, caps: dict) -> tuple[list[str], list[str]]:
    """libx264 CPU encoder args + thread args (also the GPU fallback path)."""
    enc = ["-c:v", "libx264", "-preset", "fast", "-crf", "20"]
    try:
        threads = int(output.get("threads") or 0)
    except (TypeError, ValueError):
        threads = 0
    if threads <= 0:
        threads = caps.get("recommended_threads") or 2
    threads = max(1, min(threads, caps.get("cpus") or threads))
    return enc, ["-threads", str(threads)]


def _encoder_config(output: dict):
    """Return (encoder_args, thread_args, encoder_name, use_gpu, caps,
    cpu_fallback). cpu_fallback=(libx264_args, thread_args) lets a render retry
    on CPU when a GPU encoder that passed the boot probe fails at actual render
    time (e.g. NVENC session cap) — audit L17."""
    caps = detect_caps()
    accel = str(output.get("acceleration", "auto")).lower()
    use_gpu = (accel == "gpu") or (accel == "auto" and caps.get("has_gpu"))
    cpu_fallback = _cpu_encode_args(output, caps)
    encoder_args: list[str] = []
    encoder_name = "libx264"
    thread_args: list[str] = []

    if use_gpu and caps.get("best_gpu_encoder"):
        encoder_name = caps["best_gpu_encoder"]
        gpu_idx_raw = output.get("gpu_index", "auto")
        gpu_idx = None
        if gpu_idx_raw not in (None, "", "auto"):
            try:
                gpu_idx = int(gpu_idx_raw)
            except (TypeError, ValueError):
                gpu_idx = None

        if encoder_name == "h264_nvenc":
            encoder_args = ["-c:v", "h264_nvenc", "-preset", "p4",
                            "-rc", "vbr", "-cq", "23", "-b:v", "0",
                            "-rc-lookahead", "20"]
            if gpu_idx is not None:
                encoder_args += ["-gpu", str(gpu_idx)]
        elif encoder_name == "hevc_nvenc":
            encoder_args = ["-c:v", "hevc_nvenc", "-preset", "p4",
                            "-rc", "vbr", "-cq", "26", "-b:v", "0"]
            if gpu_idx is not None:
                encoder_args += ["-gpu", str(gpu_idx)]
        elif encoder_name == "h264_qsv":
            encoder_args = ["-c:v", "h264_qsv", "-preset", "medium",
                            "-global_quality", "23"]
        elif encoder_name == "h264_amf":
            encoder_args = ["-c:v", "h264_amf", "-quality", "balanced",
                            "-rc", "cqp", "-qp_i", "22", "-qp_p", "23"]
        elif encoder_name == "h264_vaapi":
            encoder_args = ["-c:v", "h264_vaapi", "-qp", "23"]
        else:
            encoder_args = ["-c:v", encoder_name]
    else:
        encoder_name = "libx264"
        encoder_args, thread_args = cpu_fallback

    return encoder_args, thread_args, encoder_name, use_gpu, caps, cpu_fallback


def _positioned_needed(clips: list[dict], eff_dur: list[float]) -> bool:
    expected = 0.0
    for i, c in enumerate(clips):
        if _is_text_clip(c):
            return True
        if _is_audio_clip(c):
            return True
        start_at = float(c.get("start_at") or 0.0)
        track = int(c.get("track") or 0)
        gap = float(c.get("gap_before") or 0.0)
        opacity = _clip_opacity(c)
        blend = str(c.get("blend_mode", "normal") or "normal").lower()
        if (track != 0 or gap > 0.02 or abs(start_at - expected) > 0.05
                or opacity < 0.999 or blend != "normal"):
            return True
        if bridge_beats.has_reactor_target(
            c,
            {"opacity"} | TRANSFORM_BEAT_RENDER_TARGETS,
            target_kind="clip",
        ):
            return True
        expected = start_at + (eff_dur[i] if i < len(eff_dur) else 0.0)
    return False


def _clip_opacity(clip: dict) -> float:
    try:
        raw = clip.get("track_opacity", clip.get("opacity", 1.0))
        value = float(raw)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value):
        return 1.0
    return _clamp(value, 0.0, 1.0)


def _clip_blend_mode(clip: dict) -> str:
    mode = str(clip.get("blend_mode", "normal") or "normal").lower()
    return mode if mode in {"normal", "multiply", "screen", "overlay", "darken", "lighten"} else "normal"


def _effect_color(v: str) -> str:
    s = str(v or "#00ff00").strip()
    if not re.match(r"^#[0-9A-Fa-f]{6}$", s):
        s = "#00ff00"
    return "0x" + s[1:].upper()


def _effect_hex(v: str, default: str = "#ffffff") -> str:
    return _hex_color(str(v or default), default)


def _effect_choice(effect: dict, key: str, allowed: set[str], default: str) -> str:
    value = str(effect.get(key, default) or default).lower()
    return value if value in allowed else default


def _hex_rgb(value: str, default: str = "#ffffff") -> tuple[int, int, int]:
    s = _effect_hex(value, default).lstrip("#")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def _hex_hsl(value: str, default: str = "#ffffff") -> tuple[float, float, float]:
    r, g, b = (channel / 255.0 for channel in _hex_rgb(value, default))
    hi = max(r, g, b)
    lo = min(r, g, b)
    lightness = (hi + lo) / 2.0
    if abs(hi - lo) < 1e-9:
        return 0.0, 0.0, lightness
    delta = hi - lo
    saturation = delta / (2.0 - hi - lo) if lightness > 0.5 else delta / (hi + lo)
    if hi == r:
        hue = ((g - b) / delta + (6 if g < b else 0)) / 6.0
    elif hi == g:
        hue = ((b - r) / delta + 2) / 6.0
    else:
        hue = ((r - g) / delta + 4) / 6.0
    return hue * 360.0, _clamp(saturation, 0.0, 1.0), _clamp(lightness, 0.0, 1.0)


def _effect_float(effect: dict, key: str, default: float, lo: float, hi: float) -> float:
    try:
        return _clamp(float(effect.get(key, default)), lo, hi)
    except (TypeError, ValueError):
        return default


def _effect_dynamic_expr(effect: dict, key: str = "_beat_strength_expr") -> str | None:
    if not isinstance(effect, dict) or not effect.get("_beat_generated"):
        return None
    expr = effect.get(key)
    if not isinstance(expr, str):
        return None
    expr = expr.strip()
    if not expr or len(expr) > 6000:
        return None
    return expr


def _enable_when_expr(expr: str | None, threshold: float = 0.025) -> str | None:
    if not expr:
        return None
    return f"gt({expr}\\,{threshold:.3f})"


def _combine_enable_expr(*exprs: str | None) -> str | None:
    valid = [expr for expr in exprs if expr]
    if not valid:
        return None
    return "*".join(f"({expr})" for expr in valid)


def _enable_option(expr: str | None) -> str:
    return f":enable='{expr}'" if expr else ""


def _geq_time_expr(expr: str) -> str:
    return re.sub(r"(?<![A-Za-z_])t(?![A-Za-z_])", "T", expr)


def _zoompan_time_expr(expr: str) -> str:
    return re.sub(r"(?<![A-Za-z_])t(?![A-Za-z_])", "in_time", expr)


def _zoompan_ease_expr(progress: str, easing: str) -> str:
    if easing == "ease_in":
        return f"pow({progress}\\,2)"
    if easing == "ease_out":
        return f"1-pow(1-({progress})\\,2)"
    if easing == "ease_in_out":
        return f"if(lte({progress}\\,0.5)\\,2*pow({progress}\\,2)\\,1-2*pow(1-({progress})\\,2))"
    return progress


def _spill_suppression_filter(color: str, amount: float) -> str | None:
    amount = _clamp(amount, 0.0, 1.0)
    if amount <= 0.001:
        return None
    r, g, b = _hex_rgb(color, "#00ff00")
    if g >= r and g >= b:
        return f"colorbalance=gs={-0.10 * amount:.3f}:gm={-0.05 * amount:.3f}"
    if r >= g and r >= b:
        return f"colorbalance=rs={-0.10 * amount:.3f}:rm={-0.05 * amount:.3f}"
    return f"colorbalance=bs={-0.10 * amount:.3f}:bm={-0.05 * amount:.3f}"


def _tmix_weights(frames: int, decay: float, mix: float) -> tuple[str, float]:
    frames = max(2, min(12, int(frames)))
    decay = _clamp(decay, 0.0, 1.0)
    mix = _clamp(mix, 0.0, 1.0)
    weights = [1.0]
    for idx in range(1, frames):
        weights.append(max(0.02, (decay ** idx) * mix))
    return " ".join(f"{w:.3f}" for w in weights), sum(weights)


def _mirror_geq_filter(mode: str, split_center: float) -> str:
    c = _clamp(split_center, 0.0, 1.0)
    x_expr = "X"
    y_expr = "Y"
    if mode in {"horizontal", "quadrant"}:
        x_expr = f"clip(if(lte(X\\,W*{c:.3f})\\,X\\,2*W*{c:.3f}-X)\\,0\\,W-1)"
    if mode in {"vertical", "quadrant"}:
        y_expr = f"clip(if(lte(Y\\,H*{c:.3f})\\,Y\\,2*H*{c:.3f}-Y)\\,0\\,H-1)"
    return (
        "format=rgba,"
        f"geq=r='r({x_expr}\\,{y_expr})':"
        f"g='g({x_expr}\\,{y_expr})':"
        f"b='b({x_expr}\\,{y_expr})':"
        f"a='alpha({x_expr}\\,{y_expr})'"
    )


def _effect_with_keyframes(
    clip: dict | None,
    effect: dict,
    etype: str,
    strength: float,
    duration: float | None,
) -> tuple[dict, float]:
    prop = f"{etype}.strength"
    expr = _effect_keyframe_expr(clip, effect, prop, strength, duration)
    if not expr:
        return effect, strength
    peak = max(_effect_keyframe_numeric_values(clip, effect, prop, strength))
    next_effect = dict(effect)
    next_effect["_beat_generated"] = True
    next_effect["_keyframe_generated"] = True
    next_effect["_beat_strength_expr"] = expr
    next_effect["_beat_enable_expr"] = expr
    return next_effect, _clamp(peak, 0.0, 2.0)


def _chromatic_geq_filter(
    offset_expr: str,
    angle_expr: str,
    strength_expr: str,
    red_scale: float,
    blue_scale: float,
) -> str:
    amount = f"min(64\\,max(0\\,({offset_expr})*({strength_expr})))"
    radians = f"(({angle_expr})*0.017453293)"
    red_dx = f"(({amount})*{red_scale:.6f}*cos({radians}))"
    red_dy = f"(({amount})*{red_scale:.6f}*sin({radians}))"
    blue_dx = f"(-({amount})*{blue_scale:.6f}*cos({radians}))"
    blue_dy = f"(-({amount})*{blue_scale:.6f}*sin({radians}))"
    red_x = f"clip(X+({red_dx})\\,0\\,W-1)"
    red_y = f"clip(Y+({red_dy})\\,0\\,H-1)"
    blue_x = f"clip(X+({blue_dx})\\,0\\,W-1)"
    blue_y = f"clip(Y+({blue_dy})\\,0\\,H-1)"
    return (
        "format=rgba,"
        f"geq=r='r({red_x}\\,{red_y})':"
        "g='g(X\\,Y)':"
        f"b='b({blue_x}\\,{blue_y})':"
        "a='alpha(X\\,Y)'"
    )


def _video_effect_chain(
    clip: dict,
    width: int | None = None,
    height: int | None = None,
    fps: int | float | None = None,
    duration: float | None = None,
) -> str:
    """Return ffmpeg filters applied to this clip/layer before compositing.

    Clip effects and layer effects are deliberately applied inside the clip's
    own stream. Nothing here touches the already-composited layers below it.
    """
    raw = []
    if isinstance(clip.get("effects"), list):
        raw.extend(clip.get("effects") or [])
    if isinstance(clip.get("track_effects"), list):
        raw.extend(clip.get("track_effects") or [])
    beat_effects = bridge_beats.effects_for_clip(clip, duration)
    raw = raw[:24] + beat_effects[:24]
    filters: list[str] = []
    for effect in raw:
        if not isinstance(effect, dict) or not effect.get("enabled", True):
            continue
        etype = str(effect.get("type", "none") or "none").lower()
        try:
            strength = _clamp(float(effect.get("strength", 1.0) or 0.0), 0.0, 2.0)
        except (TypeError, ValueError):
            strength = 1.0
        effect, strength = _effect_with_keyframes(clip, effect, etype, strength, duration)
        if etype == "strobe":
            rate = _effect_float(effect, "rate", 6.0, 0.5, 30.0)
            rate_expr = _effect_keyframe_expr(clip, effect, "strobe.rate", rate, duration)
            duty = _effect_float(effect, "duty", 0.18, 0.02, 0.80)
            phase = _effect_float(effect, "phase", 0.0, 0.0, 1.0)
            flash_mode = _effect_choice(effect, "flash_mode", {"white", "black", "color", "invert"}, "white")
            strength_expr = _effect_dynamic_expr(effect)
            high_default = _clamp(strength * 0.65, 0.0, 0.95)
            high = _effect_float(effect, "high_brightness", high_default, -0.95, 0.95)
            low = _effect_float(effect, "low_brightness", 0.0, -0.95, 0.95)
            flicker = _effect_float(effect, "flicker", 0.0, 0.0, 1.0)
            rate_term = f"({rate_expr})" if rate_expr else f"{rate:.3f}"
            flash = f"lt(mod(t*{rate_term}+{phase:.3f}\\,1)\\,{duty:.3f})"
            if flash_mode == "black" and "high_brightness" not in effect:
                high = -abs(high_default)
            strobe_active = bool(strength_expr) or strength > 0.001 or abs(high) > 0.001 or abs(low) > 0.001
            if flash_mode in {"white", "black", "color"} and (abs(high) > 0.001 or abs(low) > 0.001):
                if strength_expr and "high_brightness" not in effect:
                    sign = "-1" if flash_mode == "black" else "1"
                    high_expr = f"{sign}*min(0.95\\,max(0\\,({strength_expr})*0.65))"
                else:
                    high_expr = f"{high:.3f}"
                if flicker > 0.001:
                    high_expr = (
                        f"({high_expr})*(1-{0.35 * flicker:.3f}+"
                        f"{0.35 * flicker:.3f}*sin(t*({rate_term})*17.131))"
                    )
                filters.append(
                    "eq=brightness='"
                    f"if({flash}\\,{high_expr}\\,{low:.3f})"
                    "'"
                )
            if flash_mode == "color" and strobe_active:
                hue, sat, light = _hex_hsl(effect.get("flash_color", "#ffffff"), "#ffffff")
                color_intensity = _clamp(max(strength, abs(high), abs(low)), 0.0, 1.0)
                filters.append(
                    f"colorize=hue={hue:.3f}:saturation={sat:.3f}:"
                    f"lightness={light:.3f}:mix={_clamp(0.35 + 0.30 * color_intensity, 0.0, 1.0):.3f}:"
                    f"enable='{flash}'"
                )
            elif flash_mode == "invert" and strobe_active:
                filters.append(f"negate=enable='{flash}'")
        elif etype == "chromatic_aberration":
            offset = _effect_float(effect, "offset", 8.0, 0.0, 48.0)
            angle_degrees = _effect_float(effect, "angle", 0.0, -180.0, 180.0)
            angle = math.radians(angle_degrees)
            offset_expr = _effect_keyframe_expr(clip, effect, "chromatic_aberration.offset", offset, duration, time_var="T")
            angle_expr = _effect_keyframe_expr(clip, effect, "chromatic_aberration.angle", angle_degrees, duration, time_var="T")
            strength_expr = _effect_dynamic_expr(effect)
            px = max(0, min(64, int(round(offset * strength))))
            dynamic_chromatic = bool(offset_expr or angle_expr or strength_expr)
            if dynamic_chromatic:
                red_scale = _effect_float(effect, "red_scale", 1.0, 0.0, 2.0)
                blue_scale = _effect_float(effect, "blue_scale", 1.0, 0.0, 2.0)
                filters.append(_chromatic_geq_filter(
                    offset_expr or _expr_number(offset),
                    angle_expr or _expr_number(angle_degrees),
                    _geq_time_expr(strength_expr) if strength_expr else _expr_number(strength),
                    red_scale,
                    blue_scale,
                ))
            elif px > 0:
                red_scale = _effect_float(effect, "red_scale", 1.0, 0.0, 2.0)
                blue_scale = _effect_float(effect, "blue_scale", 1.0, 0.0, 2.0)
                red_dx = int(round(math.cos(angle) * px * red_scale))
                red_dy = int(round(math.sin(angle) * px * red_scale))
                blue_dx = int(round(-math.cos(angle) * px * blue_scale))
                blue_dy = int(round(-math.sin(angle) * px * blue_scale))
                enable_expr = _effect_dynamic_expr(effect, "_beat_enable_expr")
                edge = "wrap" if _effect_float(effect, "edge_wrap", 0.0, 0.0, 1.0) >= 0.5 else "smear"
                chain = f"format=rgba,rgbashift=rh={red_dx}:rv={red_dy}:bh={blue_dx}:bv={blue_dy}:edge={edge}"
                jitter = _effect_float(effect, "jitter", 0.0, 0.0, 1.0)
                if jitter > 0.001:
                    jitter_rate = _effect_float(effect, "jitter_rate", 12.0, 1.0, 30.0)
                    jitter_expr = f"lt(mod(t*{jitter_rate:.3f}\\,1)\\,{_clamp(jitter, 0.02, 1.0):.3f})"
                    enable_expr = f"({enable_expr})*({jitter_expr})" if enable_expr else jitter_expr
                if enable_expr:
                    chain += f":enable='gt({enable_expr}\\,0.025)'"
                filters.append(chain)
        elif etype == "key_color":
            sim = _effect_float(effect, "similarity", 0.25, 0.01, 1.0)
            blend = _effect_float(effect, "blend", 0.05, 0.0, 1.0)
            key_mode = _effect_choice(
                effect, "key_mode",
                {"transparent", "invert", "matte", "inverse_matte"},
                "transparent",
            )
            filters.append(f"format=rgba,colorkey={_effect_color(effect.get('color'))}:{sim:.3f}:{blend:.3f}")
            spill = _spill_suppression_filter(effect.get("color", "#00ff00"), _effect_float(effect, "spill_suppression", 0.0, 0.0, 1.0))
            if spill and key_mode in {"transparent", "invert"}:
                filters.append(spill)
            if key_mode in {"invert", "inverse_matte"}:
                filters.append("geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='255-alpha(X,Y)'")
            if key_mode in {"matte", "inverse_matte"}:
                filters.append("alphaextract,format=rgba")
        elif etype == "vignette":
            center_x = _effect_float(effect, "center_x", 0.5, 0.0, 1.0)
            center_y = _effect_float(effect, "center_y", 0.5, 0.0, 1.0)
            intensity = _effect_float(effect, "intensity", 1.0, 0.0, 2.0)
            mode = _effect_choice(effect, "vignette_mode", {"dark", "spotlight", "light"}, "dark")
            ff_mode = "backward" if mode == "light" else "forward"
            center = f":x0=w*{center_x:.3f}:y0=h*{center_y:.3f}"
            expr = _effect_dynamic_expr(effect)
            if expr:
                enable_expr = _effect_dynamic_expr(effect, "_beat_enable_expr") or expr
                angle_expr = f"max(0.35\\,1.05-({expr})*{0.25 * intensity:.3f})"
                filters.append(
                    f"vignette=angle='{angle_expr}':eval=frame:mode={ff_mode}:"
                    f"enable='gt({enable_expr}\\,0.025)'{center}"
                )
            elif strength > 0.001:
                default_angle = max(0.35, 1.05 - strength * 0.25 * intensity)
                if mode == "spotlight":
                    default_angle = max(0.35, default_angle - 0.12 * intensity)
                angle = _effect_float(effect, "angle", default_angle, 0.35, 1.25)
                filters.append(f"vignette=angle={angle:.3f}:eval=frame:mode={ff_mode}{center}")
            color_mix = _effect_float(effect, "color_mix", 0.0, 0.0, 1.0)
            if color_mix > 0.001:
                hue, sat, light = _hex_hsl(effect.get("vignette_color", "#000000"), "#000000")
                filters.append(
                    f"colorize=hue={hue:.3f}:saturation={sat:.3f}:"
                    f"lightness={light:.3f}:mix={color_mix:.3f}"
                )
        elif etype == "sharpen":
            amount = _effect_float(effect, "sharpness", strength, 0.1, 3.0)
            kernel = int(round(_effect_float(effect, "kernel", 5.0, 3.0, 11.0)))
            if kernel % 2 == 0:
                kernel += 1
            kernel = max(3, min(11, kernel))
            chroma = _effect_float(effect, "chroma", 0.0, 0.0, 3.0)
            threshold = _effect_float(effect, "threshold", 0.0, 0.0, 1.0)
            if threshold > 0.001:
                amount *= 1.0 - 0.45 * threshold
                chroma *= 1.0 - 0.70 * threshold
            filters.append(f"unsharp={kernel}:{kernel}:{amount:.3f}:{kernel}:{kernel}:{chroma:.3f}")
        elif etype == "blur":
            radius = max(0, min(32, int(round(_effect_float(effect, "radius", 5.0, 0.0, 32.0) * strength))))
            if radius > 0:
                passes = max(1, min(3, int(round(_effect_float(effect, "passes", 1.0, 1.0, 3.0)))))
                enable_expr = _effect_dynamic_expr(effect, "_beat_enable_expr")
                enable = f":enable='gt({enable_expr}\\,0.025)'" if enable_expr else ""
                mode = _effect_choice(effect, "blur_mode", {"box", "gaussian", "directional", "zoom", "radial"}, "box")
                if enable_expr:
                    enable = f":enable='gt({enable_expr}\\,0.025)'"
                if mode == "gaussian":
                    filters.append(f"gblur=sigma={max(0.1, radius * 0.45):.3f}:steps={passes}{enable}")
                elif mode in {"directional", "zoom", "radial"}:
                    angle = _effect_float(effect, "angle", 45.0, 0.0, 360.0)
                    if mode in {"zoom", "radial"}:
                        cx = _effect_float(effect, "center_x", 0.5, 0.0, 1.0) - 0.5
                        cy = _effect_float(effect, "center_y", 0.5, 0.0, 1.0) - 0.5
                        if abs(cx) > 0.001 or abs(cy) > 0.001:
                            angle = (math.degrees(math.atan2(cy, cx)) + 360.0) % 360.0
                    filters.append(f"dblur=angle={angle:.3f}:radius={radius:.3f}{enable}")
                else:
                    filters.append(f"boxblur={radius}:{passes}{enable}")
        elif etype == "grayscale":
            filters.append("hue=s=0")
        elif etype == "sepia":
            filters.append("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131")
        elif etype == "invert":
            filters.append("negate")
        elif etype == "saturate":
            expr = _effect_dynamic_expr(effect)
            if expr:
                filters.append(f"eq=saturation='1+({expr})':eval=frame")
            else:
                saturation = _effect_float(effect, "saturation", 1.0 + strength, 0.0, 4.0)
                filters.append(f"eq=saturation={saturation:.3f}")
        elif etype == "brightness_contrast":
            expr = _effect_dynamic_expr(effect)
            if expr:
                filters.append(
                    f"eq=brightness='0.18*(({expr})-1)':"
                    f"contrast='max(0.1\\,1+0.45*(({expr})-1))':eval=frame"
                )
            else:
                k = strength - 1.0
                brightness = _effect_float(effect, "brightness", 0.18 * k, -0.6, 0.6)
                contrast = _effect_float(effect, "contrast", max(0.1, 1.0 + 0.45 * k), 0.1, 3.0)
                filters.append(f"eq=brightness={brightness:.3f}:contrast={contrast:.3f}")
        elif etype == "exposure":
            expr = _effect_dynamic_expr(effect)
            if expr:
                filters.append(f"eq=brightness='0.28*(({expr})-1)':eval=frame")
            else:
                brightness = _effect_float(effect, "brightness", 0.28 * (strength - 1.0), -0.8, 0.8)
                filters.append(f"eq=brightness={brightness:.3f}")
        elif etype == "gamma":
            gamma = _effect_float(effect, "gamma", max(0.1, 0.65 + strength * 0.35), 0.1, 3.0)
            filters.append(f"eq=gamma={gamma:.3f}")
        elif etype == "hue_shift":
            expr = _effect_dynamic_expr(effect)
            if expr:
                filters.append(f"hue=h='180.0*(({expr})-1)'")
            else:
                degrees = _effect_float(effect, "degrees", 180.0 * (strength - 1.0), -360.0, 360.0)
                filters.append(f"hue=h={degrees:.3f}")
        elif etype == "temperature":
            k = _effect_float(effect, "temperature_shift", _clamp(strength - 1.0, -1.0, 1.0), -1.0, 1.0)
            tint = _effect_float(effect, "tint", 0.0, -1.0, 1.0)
            filters.append(
                f"colorbalance=rs={0.10 * k:.3f}:bs={-0.10 * k:.3f}:"
                f"gs={0.08 * tint:.3f}:gm={0.05 * tint:.3f}"
            )
        elif etype == "grain":
            amount = int(round(_effect_float(effect, "noise", _clamp(strength, 0.0, 2.0) * 10, 0.0, 30.0)))
            amount = int(round(amount * _effect_float(effect, "blend_opacity", 1.0, 0.0, 1.0)))
            if amount > 0:
                flag_parts: list[str] = []
                if _effect_float(effect, "temporal", 1.0, 0.0, 1.0) >= 0.5:
                    flag_parts.append("t")
                if _effect_float(effect, "uniform", 1.0, 0.0, 1.0) >= 0.5:
                    flag_parts.append("u")
                flags = "+".join(flag_parts) if flag_parts else "u"
                seed = int(round(_effect_float(effect, "seed", 0.0, 0.0, 999999.0)))
                seed_part = f":all_seed={seed}" if seed > 0 else ""
                enable_expr = _effect_dynamic_expr(effect, "_beat_enable_expr")
                if enable_expr:
                    filters.append(f"noise=alls={amount}:allf={flags}{seed_part}:enable='gt({enable_expr}\\,0.025)'")
                else:
                    filters.append(f"noise=alls={amount}:allf={flags}{seed_part}")
        elif etype == "scanlines":
            spacing = max(2, min(24, int(round(_effect_float(effect, "spacing", 4.0, 2.0, 24.0)))))
            alpha = _effect_float(effect, "line_opacity", _clamp(strength * 0.16, 0.0, 0.35), 0.0, 0.8)
            if alpha > 0:
                thickness = max(1, min(6, int(round(_effect_float(effect, "thickness", 1.0, 1.0, 6.0)))))
                speed = _effect_float(effect, "scroll_speed", 0.0, -60.0, 60.0)
                flicker = _effect_float(effect, "flicker", 0.0, 0.0, 1.0)
                y = f"'mod(t*{speed:.3f}\\,{spacing})'" if abs(speed) > 0.001 else "0"
                beat_enable = _enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr"))
                flicker_enable = None
                if flicker > 0.001:
                    flicker_enable = f"gt(1-{flicker:.3f}+{flicker:.3f}*sin(t*47.31)\\,0.18)"
                enable = _enable_option(_combine_enable_expr(beat_enable, flicker_enable))
                filters.append(f"drawgrid=x=0:y={y}:width=iw:height={spacing}:thickness={thickness}:color=black@{alpha:.3f}{enable}")
                split_px = int(round(_effect_float(effect, "rgb_split", 0.0, 0.0, 16.0)))
                if split_px > 0:
                    filters.append(f"format=rgba,rgbashift=rh={split_px}:bh={-split_px}:edge=smear{enable}")
        elif etype == "edge_detect":
            if strength > 0.01:
                low = _effect_float(effect, "low_threshold", _clamp(0.04 + strength * 0.04, 0.01, 0.30), 0.01, 0.5)
                high = _effect_float(effect, "high_threshold", _clamp(0.18 + strength * 0.12, 0.05, 0.80), 0.05, 1.0)
                if high < low:
                    high = low
                mode = _effect_choice(effect, "edge_mode", {"wires", "color", "canny"}, "wires")
                ff_mode = "colormix" if mode == "color" else mode
                filters.append(f"edgedetect=mode={ff_mode}:low={low:.3f}:high={high:.3f}")
                mix = _effect_float(effect, "mix", 1.0, 0.0, 1.0)
                if mix < 0.999:
                    filters.append(f"eq=contrast={max(0.1, mix):.3f}:brightness={0.04 * (1 - mix):.3f}")
        elif etype == "emboss":
            if strength > 0.01:
                low = _effect_float(effect, "low_threshold", 0.08, 0.01, 0.5)
                high = _effect_float(effect, "high_threshold", 0.36, 0.05, 1.0)
                if high < low:
                    high = low
                contrast = _effect_float(effect, "contrast", 1.12, 0.1, 3.0)
                mode = _effect_choice(effect, "edge_mode", {"wires", "color", "canny"}, "color")
                ff_mode = "colormix" if mode == "color" else mode
                mix = _effect_float(effect, "mix", 1.0, 0.0, 1.0)
                filters.append(f"edgedetect=mode={ff_mode}:low={low:.3f}:high={high:.3f},eq=contrast={contrast * max(0.1, mix):.3f}")
        elif etype == "film_warm":
            k = _clamp(strength, 0.0, 2.0)
            contrast = _effect_float(effect, "contrast", 1.0 + 0.08 * k, 0.1, 3.0)
            saturation = _effect_float(effect, "saturation", 1.0 - 0.04 * k, 0.0, 4.0)
            temp = _effect_float(effect, "temperature_shift", 0.6, -1.0, 1.0)
            filters.append(f"eq=contrast={contrast:.3f}:saturation={saturation:.3f},colorbalance=rs={0.10 * temp:.3f}:bs={-0.07 * temp:.3f}")
        elif etype == "film_cool":
            k = _clamp(strength, 0.0, 2.0)
            contrast = _effect_float(effect, "contrast", 1.0 + 0.08 * k, 0.1, 3.0)
            saturation = _effect_float(effect, "saturation", 1.0 - 0.05 * k, 0.0, 4.0)
            temp = _effect_float(effect, "temperature_shift", -0.6, -1.0, 1.0)
            filters.append(f"eq=contrast={contrast:.3f}:saturation={saturation:.3f},colorbalance=rs={0.07 * temp:.3f}:bs={-0.10 * temp:.3f}")
        elif etype == "cinematic":
            k = _clamp(strength, 0.0, 2.0)
            contrast = _effect_float(effect, "contrast", 1.0 + 0.16 * k, 0.1, 3.0)
            saturation = _effect_float(effect, "saturation", 1.0 - 0.14 * k, 0.0, 4.0)
            brightness = _effect_float(effect, "brightness", -0.025 * k, -0.3, 0.3)
            filters.append(f"eq=contrast={contrast:.3f}:saturation={saturation:.3f}:brightness={brightness:.3f}")
        elif etype == "matte":
            k = _clamp(strength, 0.0, 2.0)
            contrast = _effect_float(effect, "contrast", 1.0 - 0.10 * k, 0.1, 3.0)
            saturation = _effect_float(effect, "saturation", 1.0 - 0.08 * k, 0.0, 4.0)
            brightness = _effect_float(effect, "brightness", 0.04 * k, -0.3, 0.3)
            filters.append(f"eq=contrast={contrast:.3f}:saturation={saturation:.3f}:brightness={brightness:.3f}")
        elif etype in {
            "camera_push_in", "camera_push_out", "camera_pan_left",
            "camera_pan_right", "camera_pan_up", "camera_pan_down",
            "camera_shake",
        }:
            w = max(16, int(width or 0))
            h = max(16, int(height or 0))
            frame_rate = _clamp(float(fps or 30), 1.0, 240.0)
            dur = max(0.1, float(duration or 1.0))
            frames = max(1.0, dur * frame_rate)
            easing = _effect_choice(effect, "easing", {"linear", "ease_in", "ease_out", "ease_in_out"}, "linear")
            prog = _zoompan_ease_expr(f"min(on\\,{frames:.3f})/{frames:.3f}", easing)
            smear = _effect_float(effect, "smear", 0.0, 0.0, 1.0)
            if etype == "camera_shake":
                rate = _effect_float(effect, "rate", 8.0, 0.5, 30.0)
                margin_x = max(1, int(round(w * 0.055)))
                margin_y = max(1, int(round(h * 0.055)))
                amplitude = _effect_float(effect, "amplitude", 8.0, 0.0, 32.0)
                expr = _effect_dynamic_expr(effect)
                if expr:
                    amp = f"min({min(margin_x, margin_y):.3f}\\,max(0\\,({expr})*{amplitude:.3f}))"
                else:
                    amp = str(max(0, min(margin_x, margin_y, int(round(amplitude * max(0.0, strength))))))
                filters.append(
                    "scale=ceil(iw*1.12/2)*2:ceil(ih*1.12/2)*2,"
                    f"crop={w}:{h}:"
                    f"x='(in_w-out_w)/2+sin(t*{rate * 6.283:.3f})*{amp}':"
                    f"y='(in_h-out_h)/2+cos(t*{rate * 5.121:.3f})*{amp}'"
                )
                if smear > 0.001:
                    smear_frames = max(2, min(5, 2 + int(round(smear * 3))))
                    filters.append(f"tmix=frames={smear_frames}:weights='{' '.join(['1'] * smear_frames)}':scale={smear_frames}")
            else:
                expr = _effect_dynamic_expr(effect)
                cx = _effect_float(effect, "center_x", 0.5, 0.0, 1.0)
                cy = _effect_float(effect, "center_y", 0.5, 0.0, 1.0)
                center_x = f"(iw-iw/zoom)*{cx:.3f}"
                center_y = f"(ih-ih/zoom)*{cy:.3f}"
                if expr:
                    zoom_expr = _zoompan_time_expr(expr)
                    if etype == "camera_push_out":
                        pull_max = _effect_float(effect, "_beat_pull_max", 1.0, 0.0, 2.0)
                        zoom_expr = f"max(0\\,{pull_max:.6f}-({zoom_expr}))"
                    if effect.get("_beat_amount_target"):
                        amount_expr = f"min(0.50\\,max(0\\,{zoom_expr}))"
                    else:
                        amount_expr = f"min(0.24\\,max(0\\,({zoom_expr})*0.12))"
                    z_expr = f"1+{amount_expr}"
                    x_expr, y_expr = center_x, center_y
                else:
                    amount = _effect_float(effect, "zoom", 0.04 + strength * 0.10, 0.0, 0.5)
                    zoom = 1.0 + amount
                    if etype == "camera_push_in":
                        z_expr = f"1+{amount:.5f}*{prog}"
                        x_expr, y_expr = center_x, center_y
                    elif etype == "camera_push_out":
                        z_expr = f"{zoom:.5f}-{amount:.5f}*{prog}"
                        x_expr, y_expr = center_x, center_y
                    else:
                        z_expr = f"{zoom:.5f}"
                        if etype == "camera_pan_left":
                            x_expr = f"(iw-iw/zoom)*(1-{prog})"
                            y_expr = center_y
                        elif etype == "camera_pan_right":
                            x_expr = f"(iw-iw/zoom)*{prog}"
                            y_expr = center_y
                        elif etype == "camera_pan_up":
                            x_expr = center_x
                            y_expr = f"(ih-ih/zoom)*(1-{prog})"
                        else:
                            x_expr = center_x
                            y_expr = f"(ih-ih/zoom)*{prog}"
                filters.append(
                    f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':"
                    f"d=1:s={w}x{h}:fps={frame_rate:.3f}"
                )
                if smear > 0.001:
                    smear_frames = max(2, min(5, 2 + int(round(smear * 3))))
                    filters.append(f"tmix=frames={smear_frames}:weights='{' '.join(['1'] * smear_frames)}':scale={smear_frames}")
        elif etype == "glitch":
            if strength > 0.001:
                rate = _effect_float(effect, "rate", 9.0, 0.5, 30.0)
                seed = int(round(_effect_float(effect, "seed", 0.0, 0.0, 999999.0)))
                phase = (seed % 997) / 997.0
                burst = _clamp(_effect_float(effect, "line_tears", 0.45, 0.0, 1.0) * strength, 0.02, 0.95)
                enable = f"lt(mod(t*{rate:.3f}+{phase:.3f}\\,1)\\,{burst:.3f})"
                beat_enable = _enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr"))
                enable = _combine_enable_expr(enable, beat_enable) or enable
                chroma = int(round(_effect_float(effect, "chroma_shift", 12.0, 0.0, 64.0) * strength))
                block = max(1, int(round(_effect_float(effect, "block_shift", 18.0, 0.0, 64.0) * strength)))
                dropout = _effect_float(effect, "dropout", 0.25, 0.0, 1.0) * min(1.0, strength)
                if chroma > 0:
                    filters.append(f"format=rgba,rgbashift=rh={chroma}:bh={-chroma}:edge=wrap:enable='{enable}'")
                filters.append(
                    f"drawbox=x='mod(t*{rate * 37.17:.3f}\\,iw)-iw/2':"
                    f"y='mod(t*{rate * 97.13 + phase * 23.0:.3f}\\,ih)':"
                    f"w=iw:h={block}:color=white@{0.20 + dropout * 0.55:.3f}:t=fill:enable='{enable}'"
                )
                if dropout > 0.001:
                    filters.append(f"noise=alls={int(round(dropout * 24))}:allf=t+u:enable='{enable}'")
        elif etype == "vhs_damage":
            if strength > 0.001:
                enable = _enable_option(_enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr")))
                noise_amount = int(round(_effect_float(effect, "noise", 12.0, 0.0, 30.0) * min(1.0, strength)))
                if noise_amount > 0:
                    filters.append(f"noise=alls={noise_amount}:allf=t+u{enable}")
                opacity = _effect_float(effect, "line_opacity", 0.18, 0.0, 0.8) * min(1.0, strength)
                roll = _effect_float(effect, "roll_speed", 12.0, -60.0, 60.0)
                y = f"'mod(t*{roll:.3f}\\,4)'" if abs(roll) > 0.001 else "0"
                if opacity > 0.001:
                    filters.append(f"drawgrid=x=0:y={y}:width=iw:height=4:thickness=1:color=black@{opacity:.3f}{enable}")
                smear = int(round(_effect_float(effect, "chroma_smear", 10.0, 0.0, 64.0) * strength))
                wobble = _effect_float(effect, "tape_wobble", 0.35, 0.0, 1.0) * strength
                if smear > 0:
                    filters.append(f"format=rgba,rgbashift=rh={smear}:bh={-max(1, smear // 2)}:edge=smear{enable}")
                bars = _effect_float(effect, "tracking_bars", 0.25, 0.0, 1.0) * min(1.0, strength)
                if bars > 0.001:
                    filters.append(
                        f"drawbox=x=0:y='mod(t*{18.0 + wobble * 35.0:.3f}\\,ih)':"
                        f"w=iw:h={max(2, int(round(4 + 16 * bars)))}:color=white@{0.10 + bars * 0.35:.3f}:t=fill{enable}"
                    )
                filters.append(f"eq=saturation={max(0.1, 1.0 - 0.18 * strength):.3f}:contrast={1.0 + 0.08 * strength:.3f}{enable}")
        elif etype == "rgb_jitter":
            if strength > 0.001:
                amount = int(round(_effect_float(effect, "split_amount", 12.0, 0.0, 48.0) * strength))
                if amount > 0:
                    rate = _effect_float(effect, "jitter_rate", 12.0, 1.0, 30.0)
                    burst = _effect_float(effect, "burst_width", 0.35, 0.02, 1.0)
                    edge = "wrap" if _effect_float(effect, "edge_wrap", 0.0, 0.0, 1.0) >= 0.5 else "smear"
                    enable = f"lt(mod(t*{rate:.3f}\\,1)\\,{burst:.3f})"
                    beat_enable = _enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr"))
                    enable = _combine_enable_expr(enable, beat_enable) or enable
                    filters.append(f"format=rgba,rgbashift=rh={amount}:rv={max(0, amount // 3)}:bh={-amount}:bv={-max(0, amount // 3)}:edge={edge}:enable='{enable}'")
        elif etype == "zoom_blur":
            if strength > 0.001:
                w = max(16, int(width or 0))
                h = max(16, int(height or 0))
                frame_rate = _clamp(float(fps or 30), 1.0, 240.0)
                expr = _effect_dynamic_expr(effect)
                zoom_base = _effect_float(effect, "zoom", 0.14, 0.0, 0.5)
                zoom_key_expr = _effect_keyframe_expr(clip, effect, "zoom_blur.zoom", zoom_base, duration, time_var="in_time")
                zoom = zoom_base * strength
                pulse = _effect_float(effect, "pulse", 0.0, 0.0, 1.0) * strength
                pulse_rate = _effect_float(effect, "pulse_rate", 4.0, 0.5, 30.0)
                cx = _effect_float(effect, "center_x", 0.5, 0.0, 1.0)
                cy = _effect_float(effect, "center_y", 0.5, 0.0, 1.0)
                if expr or zoom_key_expr:
                    strength_term = _zoompan_time_expr(expr) if expr else _expr_number(strength)
                    zoom_term = zoom_key_expr or _expr_number(zoom_base)
                    amount_expr = f"min(0.50\\,max(0\\,({strength_term})*({zoom_term})))"
                    pulse_expr = f"{0.08 * pulse:.5f}*(0.5+0.5*sin(on*{2 * math.pi * pulse_rate / frame_rate:.6f}))"
                    z_expr = f"1+{amount_expr}+({pulse_expr})"
                else:
                    z_expr = f"1+{zoom:.5f}+{0.08 * pulse:.5f}*(0.5+0.5*sin(on*{2 * math.pi * pulse_rate / frame_rate:.6f}))"
                filters.append(
                    f"zoompan=z='{z_expr}':x='(iw-iw/zoom)*{cx:.3f}':"
                    f"y='(ih-ih/zoom)*{cy:.3f}':d=1:s={w}x{h}:fps={frame_rate:.3f}"
                )
                radius = _effect_float(effect, "radius", 8.0, 0.0, 32.0) * strength
                if radius > 0.05:
                    enable = _enable_option(_enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr") or expr))
                    filters.append(f"gblur=sigma={radius * 0.35:.3f}:steps=2{enable}")
        elif etype == "pixelate":
            mix = _effect_float(effect, "mix", 1.0, 0.0, 1.0)
            size = 1 + int(round((_effect_float(effect, "pixel_size", 16.0, 1.0, 128.0) - 1.0) * strength * mix))
            if strength > 0.001 and size > 1:
                mode = _effect_choice(effect, "pixel_mode", {"avg", "min", "max"}, "avg")
                enable = _enable_option(_enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr")))
                filters.append(f"pixelize=w={size}:h={size}:m={mode}{enable}")
        elif etype == "posterize":
            mix = _effect_float(effect, "mix", 1.0, 0.0, 1.0)
            if strength > 0.001 and mix > 0.001:
                requested = int(round(_effect_float(effect, "levels", 32.0, 2.0, 256.0)))
                levels = max(2, min(256, int(round(256 - (256 - requested) * strength * mix))))
                steps = max(1, min(8, int(round(_effect_float(effect, "steps", 2.0, 1.0, 8.0)))))
                seed = int(round(_effect_float(effect, "seed", 0.0, 0.0, 999999.0)))
                mode = _effect_choice(effect, "posterize_mode", {"color", "luma"}, "color")
                if mode == "luma":
                    filters.append("hue=s=0")
                filters.append(f"elbg=codebook_length={levels}:nb_steps={steps}:seed={seed}")
        elif etype == "echo_trails":
            mix = _effect_float(effect, "mix", 0.75, 0.0, 1.0) * min(1.0, strength)
            if strength > 0.001 and mix > 0.001:
                enable = _enable_option(_enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr")))
                frames = max(2, min(12, int(round(_effect_float(effect, "frames", 5.0, 2.0, 12.0)))))
                decay = _effect_float(effect, "decay", 0.65, 0.0, 1.0)
                weights, scale = _tmix_weights(frames, decay, mix)
                filters.append(f"tmix=frames={frames}:weights='{weights}':scale={scale:.3f}{enable}")
                mode = _effect_choice(effect, "trail_mode", {"mix", "ghost", "darken"}, "mix")
                if mode == "ghost":
                    filters.append(f"tblend=all_mode=screen:all_opacity={min(0.85, mix):.3f}{enable}")
                elif mode == "darken":
                    filters.append(f"lagfun=decay={max(0.01, decay):.3f}{enable}")
        elif etype == "light_flash":
            if strength > 0.001:
                rate = _effect_float(effect, "rate", 6.0, 0.5, 30.0)
                duty = _effect_float(effect, "duty", 0.18, 0.02, 0.80)
                phase = _effect_float(effect, "phase", 0.0, 0.0, 1.0)
                decay = _effect_float(effect, "decay", 0.4, 0.0, 1.0)
                expr = _effect_dynamic_expr(effect)
                beat_enable = _enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr") or expr)
                cyclic_flash = f"lt(mod(t*{rate:.3f}+{phase:.3f}\\,1)\\,{duty:.3f})"
                flash = beat_enable or cyclic_flash
                falloff = f"(1-{decay:.3f}*mod(t*{rate:.3f}+{phase:.3f}\\,1))"
                mode = _effect_choice(effect, "flash_mode", {"white", "black", "color", "invert"}, "white")
                brightness = _effect_float(effect, "brightness", 0.45, -0.8, 0.8) * min(1.0, strength)
                if mode == "black":
                    brightness = -abs(brightness)
                if mode in {"white", "black", "color"} and abs(brightness) > 0.001:
                    brightness_expr = f"{brightness:.3f}*({expr})" if expr else f"{brightness:.3f}*{falloff}"
                    filters.append(f"eq=brightness='if({flash}\\,{brightness_expr}\\,0)':eval=frame")
                if mode == "color":
                    hue, sat, light = _hex_hsl(effect.get("flash_color", "#ffffff"), "#ffffff")
                    color_mix = _effect_float(effect, "color_mix", 0.35, 0.0, 1.0) * min(1.0, strength)
                    if color_mix > 0.001:
                        filters.append(
                            f"colorize=hue={hue:.3f}:saturation={sat:.3f}:"
                            f"lightness={light:.3f}:mix={color_mix:.3f}:enable='{flash}'"
                        )
                elif mode == "invert":
                    filters.append(f"negate=enable='{flash}'")
        elif etype == "glow":
            if strength > 0.001:
                expr = _effect_dynamic_expr(effect)
                enable = _enable_option(_enable_when_expr(_effect_dynamic_expr(effect, "_beat_enable_expr") or expr))
                radius = _effect_float(effect, "glow_radius", 10.0, 0.0, 32.0) * strength
                intensity_base = _effect_float(effect, "glow_intensity", 0.65, 0.0, 2.0)
                intensity_key_expr = _effect_keyframe_expr(clip, effect, "glow.glow_intensity", intensity_base, duration)
                intensity = intensity_base * min(1.0, strength)
                if radius > 0.05:
                    filters.append(f"gblur=sigma={radius * 0.45:.3f}:steps=2{enable}")
                if intensity > 0.001 or intensity_key_expr:
                    if expr or intensity_key_expr:
                        intensity_expr = intensity_key_expr or _expr_number(intensity_base)
                        strength_term = f"min(1\\,({expr}))" if expr else _expr_number(min(1.0, strength))
                        combined_intensity = f"(({intensity_expr})*({strength_term}))"
                        filters.append(
                            f"eq=brightness='min(0.45\\,0.16*({combined_intensity}))':"
                            f"contrast='1+0.18*({combined_intensity})':"
                            f"saturation='1+0.12*({combined_intensity})':eval=frame"
                        )
                    else:
                        filters.append(f"eq=brightness={min(0.45, 0.16 * intensity):.3f}:contrast={1.0 + 0.18 * intensity:.3f}:saturation={1.0 + 0.12 * intensity:.3f}")
                color_mix = _effect_float(effect, "color_mix", 0.0, 0.0, 1.0) * min(1.0, strength)
                if color_mix > 0.001:
                    hue, sat, light = _hex_hsl(effect.get("glow_color", "#ffffff"), "#ffffff")
                    filters.append(f"colorize=hue={hue:.3f}:saturation={sat:.3f}:lightness={light:.3f}:mix={color_mix:.3f}{enable}")
        elif etype == "mirror":
            if strength > 0.001:
                mode = _effect_choice(effect, "mirror_mode", {"horizontal", "vertical", "quadrant"}, "horizontal")
                center = _effect_float(effect, "split_center", 0.5, 0.0, 1.0)
                filters.append(_mirror_geq_filter(mode, center))
        elif etype == "lens_distortion":
            if strength > 0.001:
                amount = _effect_float(effect, "distortion", 0.25, 0.0, 1.0) * strength
                edge = _effect_float(effect, "edge_stretch", 0.0, -1.0, 1.0) * strength
                if amount > 0.001 or abs(edge) > 0.001:
                    mode = _effect_choice(effect, "lens_mode", {"barrel", "pincushion"}, "barrel")
                    sign = -1.0 if mode == "barrel" else 1.0
                    cx = _effect_float(effect, "center_x", 0.5, 0.0, 1.0)
                    cy = _effect_float(effect, "center_y", 0.5, 0.0, 1.0)
                    k1 = _clamp(sign * amount * 0.65, -1.0, 1.0)
                    k2 = _clamp(sign * edge * 0.35, -1.0, 1.0)
                    filters.append(f"lenscorrection=cx={cx:.3f}:cy={cy:.3f}:k1={k1:.3f}:k2={k2:.3f}:i=bilinear:fc=black@0")
        elif etype == "beat_flash":
            expr = _effect_dynamic_expr(effect)
            if expr:
                filters.append(f"eq=brightness='min(0.95\\,0.65*({expr}))':eval=frame")
        elif etype == "beat_opacity":
            expr = _effect_dynamic_expr(effect)
            if expr:
                alpha_expr = _geq_time_expr(expr)
                filters.append(
                    "format=rgba,"
                    f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*({alpha_expr})'"
                )
    opacity_points = _keyframe_points(clip, "opacity")
    if opacity_points:
        opacity_expr = bridge_anim.ffmpeg_keyframe_expr(
            "opacity",
            opacity_points,
            default_value=1.0,
            duration=duration,
            time_var="T",
        )
        opacity_expr = f"min(1\\,max(0\\,({opacity_expr})))"
        filters.append(
            "format=rgba,"
            f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*({opacity_expr})'"
        )
    return ("," + ",".join(filters)) if filters else ""


def _clip_volume_keyframes(clip: dict, duration: float | None = None) -> list[dict]:
    raw = clip.get("volume_keyframes", clip.get("volumeKeyframes", []))
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    upper_t = duration if duration is not None and duration > 0 else 24 * 3600.0
    for item in raw[:64]:
        try:
            if isinstance(item, dict):
                t = float(item.get("time", item.get("t", item.get("at", 0.0))) or 0.0)
                v = float(item.get("value", item.get("v", 1.0)) or 0.0)
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                t = float(item[0] or 0.0)
                v = float(item[1] or 0.0)
            else:
                continue
        except (TypeError, ValueError):
            continue
        out.append({"time": round(_clamp(t, 0.0, upper_t), 3),
                    "value": round(_clamp(v, 0.0, 4.0), 4)})
    out.sort(key=lambda k: (k["time"], k["value"]))
    deduped: list[dict] = []
    for k in out:
        if deduped and abs(deduped[-1]["time"] - k["time"]) <= 0.001:
            deduped[-1] = k
        else:
            deduped.append(k)
    if len(deduped) < 2:
        return []
    return deduped


def _volume_keyframe_expr(points: list[dict]) -> str:
    """Build an ffmpeg expression that linearly interpolates volume points."""
    if len(points) < 2:
        return "1"
    expr = f"{points[-1]['value']:.4f}"
    for i in range(len(points) - 2, -1, -1):
        a = points[i]
        b = points[i + 1]
        t0 = float(a["time"])
        t1 = float(b["time"])
        v0 = float(a["value"])
        v1 = float(b["value"])
        if t1 <= t0 + 0.001:
            segment = f"{v1:.4f}"
        else:
            segment = f"({v0:.4f}+({v1:.4f}-{v0:.4f})*(t-{t0:.3f})/{(t1 - t0):.3f})"
        expr = f"if(lt(t,{t1:.3f}),{segment},{expr})"
    first = points[0]
    return f"if(lte(t,{float(first['time']):.3f}),{float(first['value']):.4f},{expr})"


def _is_text_clip(clip: dict) -> bool:
    return str(clip.get("type", "video") or "video").lower() == "text"


def _is_image_clip(clip: dict) -> bool:
    ctype = str(clip.get("type", clip.get("media_type", "video")) or "video").lower()
    if ctype == "image":
        return True
    return Path(str(clip.get("path", "") or "")).suffix.lower() in IMAGE_EXTS


def _is_audio_clip(clip: dict) -> bool:
    return str(clip.get("type", "video") or "video").lower() == "audio"


def _text_clip_duration(clip: dict) -> float:
    try:
        start = float(clip.get("start") or 0.0)
        end = clip.get("end")
        if end is None:
            return _clamp(float(clip.get("duration", 4.0) or 4.0), 0.1, 24 * 3600.0)
        return _clamp(float(end) - start, 0.1, 24 * 3600.0)
    except (TypeError, ValueError):
        return 4.0


def _clip_input_args(clip: dict, duration: float | None = None) -> list[str]:
    path = str(clip.get("path", "") or "")
    if _is_image_clip(clip):
        dur = DEFAULT_IMAGE_DURATION
        if duration is not None and duration > 0:
            dur = max(0.1, float(duration) + 0.25)
        return ["-loop", "1", "-t", f"{dur:.3f}", "-i", path]
    return ["-i", path]


def _write_cache_temp_text(prefix: str, content: str, cache_dir: Path | None = None) -> Path:
    target_dir = cache_dir or CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(prefix or "render")).strip("._")
    safe_prefix = safe_prefix or "render"
    fd, raw_path = tempfile.mkstemp(
        prefix=f"{safe_prefix}_{os.getpid()}_",
        suffix=".txt",
        dir=str(target_dir),
        text=True,
    )
    path = Path(raw_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def _filter_complex_args(filter_complex: str, label: str) -> tuple[list[str], Path | None, list[str]]:
    """Return ffmpeg args for a filter graph, spilling large graphs to disk.

    Windows has a practical CreateProcess command-line ceiling around 32k
    chars. Beat-reactive expressions can make filter graphs large, so use
    ffmpeg's script mode before the command line reaches that danger zone.
    """
    max_chars = project_complexity_limits().filter_graph_chars
    if len(filter_complex) > max_chars:
        raise ValueError(
            f"FFmpeg filter graph has {len(filter_complex)} characters; limit is {max_chars}. "
            "Reduce clips, effects, or keyframes."
        )
    if len(filter_complex) < FILTER_COMPLEX_SCRIPT_CHARS:
        return ["-filter_complex", filter_complex], None, []
    path = _write_cache_temp_text(f"render_filter_{label}", filter_complex)
    cmd_path = to_wsl_path(str(path)) if is_wsl() else str(path)
    return ["-filter_complex_script", cmd_path], path, [
        f"Large FFmpeg filter graph ({len(filter_complex)} chars) was written "
        "to a filter_complex_script to avoid command-line length limits."
    ]


def _cleanup_filter_script(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        log.debug("could not remove render filter script %s: %s", path, e)


def _cleanup_render_text_files(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            log.debug("could not remove render text file %s: %s", path, e)


def _cleanup_render_temp_dir(path: Path | None) -> None:
    if path is None:
        return
    try:
        resolved = path.resolve()
        resolved.relative_to(CACHE_DIR.resolve())
        if resolved.is_symlink() or not re.fullmatch(
            r"render_positioned_\d+_[A-Za-z0-9_-]+", resolved.name
        ):
            raise ValueError(f"not an owned positioned-render directory: {resolved}")
        shutil.rmtree(resolved)
    except (OSError, ValueError) as e:
        log.debug("could not remove render temp dir %s: %s", path, e)


def _render_performance_result(clips: list[dict], output: dict,
                               filter_complex: str, cmd: list[str],
                               filter_script_path: Path | None) -> tuple[dict, list[str]]:
    summary = bridge_beats.render_performance_summary(clips, output)
    summary["filter_complex_chars"] = len(filter_complex)
    summary["filter_complex_sha256"] = hashlib.sha256(
        filter_complex.encode("utf-8", errors="replace")
    ).hexdigest()
    summary["ffmpeg_command_chars"] = len(" ".join(cmd))
    summary["filter_complex_script"] = filter_script_path is not None
    summary["correlation_id"] = str(output.get("_render_job_id") or "direct")[:64]
    warnings = list(summary.get("warnings") or [])
    if summary["ffmpeg_command_chars"] > FFMPEG_CMD_WARN_CHARS:
        warnings.append(
            f"Large FFmpeg command line ({summary['ffmpeg_command_chars']} chars) "
            "is near Windows process limits; shorten media paths or reduce layer count "
            "if this render fails to launch."
        )
    return summary, warnings


def _filter_path(path: Path | str) -> str:
    return str(path).replace("\\", "/").replace(":", "\\:")


_TEXT_FONT_FILES = {
    "arial": "arial.ttf",
    "segoe ui": "segoeui.ttf",
    "calibri": "calibri.ttf",
    "times new roman": "times.ttf",
    "georgia": "georgia.ttf",
    "verdana": "verdana.ttf",
    "tahoma": "tahoma.ttf",
    "trebuchet ms": "trebuc.ttf",
    "courier new": "cour.ttf",
    "impact": "impact.ttf",
}

_TEXT_FONT_CACHE: dict[str, Path | None] = {}
_TEXT_FONT_FALLBACKS = {
    "arial": (
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ),
    "segoe ui": (
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ),
    "calibri": (
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ),
    "times new roman": (
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    ),
    "georgia": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
    ),
    "verdana": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ),
    "tahoma": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ),
    "trebuchet ms": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ),
    "courier new": (
        "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ),
    "impact": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ),
}


def _font_file_for_family(family: str) -> Path | None:
    key = str(family or "Arial").strip().lower() or "arial"
    if key in _TEXT_FONT_CACHE:
        return _TEXT_FONT_CACHE[key]

    filename = _TEXT_FONT_FILES.get(key, "arial.ttf")
    candidates = [
        Path("C:/Windows/Fonts") / filename,
        Path("/mnt/c/Windows/Fonts") / filename,
        Path("/usr/share/fonts/truetype/msttcorefonts") / filename,
    ]
    candidates.extend(Path(p) for p in _TEXT_FONT_FALLBACKS.get(key, ()))
    for path in candidates:
        if path.exists():
            _TEXT_FONT_CACHE[key] = path
            return path

    out, _err, rc = run(["fc-match", "-f", "%{file}", family or "Arial"], timeout=5)
    path = Path(out.strip()) if rc == 0 and out.strip() else None
    if path and path.exists():
        _TEXT_FONT_CACHE[key] = path
        return path

    _TEXT_FONT_CACHE[key] = None
    return None


def _hex_to_ff_color(value: str, default: str = "#ffffff", alpha: float = 1.0) -> str:
    s = str(value or "").strip()
    if not re.match(r"^#[0-9A-Fa-f]{6}$", s):
        s = default
    return f"0x{s[1:]}@{_clamp(float(alpha), 0.0, 1.0):.3f}"


def _text_expr_position(style: dict, axis: str) -> str:
    if axis == "x":
        align = str(style.get("align", "center") or "center").lower()
        if align == "left":
            return "w*0.08"
        if align == "right":
            return "w-text_w-w*0.08"
        return "(w-text_w)/2"
    valign = str(style.get("valign", "middle") or "middle").lower()
    if valign == "top":
        return "h*0.12"
    if valign == "bottom":
        return "h-text_h-h*0.12"
    return "(h-text_h)/2"


def _text_keyframe_expr(
    clip: dict | None,
    prop: str,
    default: float,
    duration: float,
    start_at: float,
) -> tuple[str, bool]:
    points = _keyframe_points(clip, prop)
    if not points:
        return _expr_number(default), False
    return (
        bridge_anim.ffmpeg_keyframe_expr(
            prop,
            points,
            default_value=default,
            duration=duration,
            time_var="t",
            time_offset=start_at,
        ),
        True,
    )


def _text_position_expr(style: dict, axis: str, clip: dict, duration: float, start_at: float) -> str:
    prop = "text.x" if axis == "x" else "text.y"
    expr, keyed = _text_keyframe_expr(clip, prop, 0.5, duration, start_at)
    if not keyed:
        return _text_expr_position(style, axis)
    if axis == "x":
        return f"(w*({expr})-text_w/2)"
    return f"(h*({expr})-text_h/2)"


def _text_scale_expr(clip: dict, duration: float, start_at: float, beat_scale: str | None) -> str:
    scale_expr, keyed = _text_keyframe_expr(clip, "text.scale", 1.0, duration, start_at)
    if beat_scale:
        scale_expr = f"({scale_expr})*({beat_scale})" if keyed else beat_scale
    return f"max(0.05\\,({scale_expr}))" if (keyed or beat_scale) else "1"


def _text_opacity_expr(clip: dict, duration: float, start_at: float, beat_opacity: str | None) -> str:
    opacity_expr, keyed = _text_keyframe_expr(clip, "text.opacity", 1.0, duration, start_at)
    if beat_opacity:
        opacity_expr = f"({opacity_expr})*({beat_opacity})" if keyed else beat_opacity
        keyed = True
    return _clamped_ff_expr(opacity_expr, 0.0, 1.0) if keyed else "1"


def _drawtext_filter(
    prev_label: str,
    out_label: str,
    clip: dict,
    idx: int,
    start_at: float,
    duration: float,
    in_type: str,
    in_d: float,
    out_type: str,
    out_d: float,
    w: int,
    h: int,
    text_files: list[Path] | None = None,
    text_cache_dir: Path | None = None,
    fps: int = 30,
) -> str:
    cache_dir = text_cache_dir or (EXPORTS_DIR.parent / "cache")
    text_path = _write_cache_temp_text(
        f"render_text_{idx}",
        str(clip.get("text", "") or ""),
        cache_dir,
    )
    if text_files is not None:
        text_files.append(text_path)

    style = clip.get("text_style") if isinstance(clip.get("text_style"), dict) else {}
    font_size = int(_clamp(float(style.get("font_size", max(28, h * 0.07)) or 72), 12, 240))
    beat_exprs = bridge_beats.target_value_exprs_for_clip(
        clip,
        duration,
        properties={"text.opacity", "text.scale", "opacity"},
        timeline_time=True,
        target_kind="text",
    )
    font_path = _font_file_for_family(str(style.get("font_family", "Arial") or "Arial"))
    font_part = f"fontfile='{_filter_path(font_path)}':" if font_path and font_path.exists() else ""
    opacity = _clip_opacity(clip)

    fade = f"{opacity:.3f}"
    expr = "1"
    if in_type != "cut" and in_d > 0:
        expr = f"if(lt(t,{start_at + in_d:.3f}),(t-{start_at:.3f})/{in_d:.3f},{expr})"
    if out_type != "cut" and out_d > 0:
        end_at = start_at + duration
        expr = f"if(gt(t,{end_at - out_d:.3f}),({end_at:.3f}-t)/{out_d:.3f},{expr})"
    fade = f"({expr})*{opacity:.3f}"
    beat_opacity = beat_exprs.get("text.opacity") or beat_exprs.get("opacity")
    text_opacity = _text_opacity_expr(clip, duration, start_at, beat_opacity)
    if text_opacity != "1":
        fade = f"({fade})*({text_opacity})"
    beat_scale = beat_exprs.get("text.scale")
    text_scale = _text_scale_expr(clip, duration, start_at, beat_scale)
    font_size_expr = str(font_size) if text_scale == "1" else f"'max(1\\,{font_size}*({text_scale}))'"

    box = bool(style.get("box", True))
    box_alpha = _clamp(float(style.get("box_opacity", 0.35) or 0.0), 0.0, 1.0)
    box_color = _hex_to_ff_color(str(style.get("box_color", "#000000")), "#000000", box_alpha)
    font_color = _hex_to_ff_color(str(style.get("color", "#ffffff")), "#ffffff", 1.0)
    stroke = bool(style.get("stroke", False))
    stroke_color = _hex_to_ff_color(str(style.get("stroke_color", "#000000")), "#000000", 1.0)
    stroke_width = int(_clamp(float(style.get("stroke_width", 2) or 2), 1, 16))
    shadow = bool(style.get("shadow", False))
    x = _text_position_expr(style, "x", clip, duration, start_at)
    y = _text_position_expr(style, "y", clip, duration, start_at)
    rotation_expr, has_rotation = _text_keyframe_expr(clip, "text.rotation", 0.0, duration, start_at)
    input_label = prev_label
    if has_rotation:
        input_label = f"[textlayer{idx}]"
    opts = (
        f"{input_label}drawtext={font_part}"
        f"textfile='{_filter_path(text_path)}':"
        f"fontcolor={font_color}:fontsize={font_size_expr}:line_spacing={max(2, int(font_size * 0.16))}:"
        f"x={x}:y={y}:alpha='{fade}':"
        f"enable='between(t,{start_at:.3f},{start_at + duration:.3f})'"
    )
    if box:
        opts += f":box=1:boxcolor={box_color}:boxborderw={max(6, int(font_size * 0.22))}"
    if stroke:
        opts += f":borderw={stroke_width}:bordercolor={stroke_color}"
    if shadow:
        opts += ":shadowcolor=0x000000@0.550:shadowx=2:shadowy=2"
    if not has_rotation:
        return f"{opts}{out_label}"

    layer_label = f"[textlayer{idx}]"
    draw_label = f"[textdraw{idx}]"
    rotate_label = f"[textrot{idx}]"
    source_duration = max(0.1, start_at + duration)
    return ";".join([
        (
            f"color=c=black@0:s={w}x{h}:r={max(1, int(fps or 30))}:"
            f"d={source_duration:.3f},format=rgba{layer_label}"
        ),
        f"{opts}{draw_label}",
        (
            f"{draw_label}rotate='(({rotation_expr})*PI/180)':ow=iw:oh=ih:"
            f"c=black@0,format=rgba{rotate_label}"
        ),
        f"{prev_label}{rotate_label}overlay=x=0:y=0:eof_action=pass:shortest=0:format=auto{out_label}",
    ])


def _audio_quality_tail(quality: str) -> str:
    quality = str(quality or "neutral").lower()
    if quality == "voice":
        return ",highpass=f=80,lowpass=f=12000"
    if quality == "music":
        return ",alimiter=limit=0.95"
    return ""


def _apply_clip_audio_filters(a_chain: str, clip: dict, has_source_audio: bool,
                              duration: float | None = None) -> str:
    """Apply clip normalization, clip gain, and layer gain in render order."""
    normalize = bool(clip.get("normalize_audio"))
    if normalize and has_source_audio:
        target = float(clip.get("normalize_target", -16.0) or -16.0)
        target = _clamp(target, -24.0, -8.0)
        a_chain += f",loudnorm=I={target:.1f}:TP=-1.5:LRA=11"

    muted = bool(clip.get("muted")) or bool(clip.get("track_muted"))
    clip_vol = float(clip.get("volume", 1.0) or 0.0)
    track_vol = float(clip.get("track_volume", 1.0) or 0.0)
    gain = max(0.0, min(8.0, clip_vol * track_vol))
    if muted:
        a_chain += ",volume=0"
    elif abs(gain - 1.0) > 1e-3:
        a_chain += f",volume={gain:.3f}"
    if not muted:
        points = _clip_volume_keyframes(clip, duration)
        if points:
            a_chain += f",volume='{_volume_keyframe_expr(points)}':eval=frame"

    a_chain += _audio_quality_tail(str(clip.get("audio_quality", "neutral")))
    return a_chain


def _parse_ffmpeg_progress_time(key: str, value: str) -> float | None:
    value = str(value or "").strip()
    if not value:
        return None
    if key in ("out_time_ms", "out_time_us"):
        try:
            return max(0.0, float(value) / 1_000_000.0)
        except ValueError:
            return None
    if key != "out_time":
        return None
    parts = value.split(":")
    if len(parts) != 3:
        return None
    try:
        h = float(parts[0])
        m = float(parts[1])
        s = float(parts[2])
    except ValueError:
        return None
    return max(0.0, h * 3600.0 + m * 60.0 + s)


def _emit_progress(progress_callback, seconds: float, total: float,
                   phase: str = "encoding", lo: float = 0.0,
                   hi: float = 99.0) -> None:
    if not progress_callback:
        return
    total = max(0.0, float(total or 0.0))
    seconds = max(0.0, float(seconds or 0.0))
    # Map encode progress into [lo, hi]. When AI prep ran it consumed 0–40%, so
    # the encode is told lo=40 and the single job bar stays monotonic. (L18)
    frac = (seconds / total) if total > 0 else 0.0
    pct = max(lo, min(hi, lo + (hi - lo) * frac))
    try:
        progress_callback({
            "phase": phase,
            "progress": round(pct, 1),
            "processed_seconds": round(seconds, 3),
            "total_seconds": round(total, 3) if total > 0 else None,
        })
    except Exception as e:
        log.debug("progress callback ignored: %s", e)


def _run_render_cmd(cmd: list[str], timeout: float, total_seconds: float,
                    progress_callback=None, cancel_event=None,
                    progress_lo: float = 0.0):
    """Run ffmpeg with optional progress parsing and cancellation.

    progress_lo lets the caller reserve the bottom of the 0–100 bar for a prior
    phase (AI prep uses 0–40, so the encode reports 40→100). (Audit L18)"""
    if not progress_callback and cancel_event is None:
        return run(cmd, timeout=timeout)

    monitored = list(cmd)
    if monitored:
        monitored[1:1] = ["-nostats", "-progress", "pipe:1"]

    t0 = time.perf_counter()
    last_seconds = 0.0
    last_emit = 0.0
    _emit_progress(progress_callback, 0.0, total_seconds, "encoding", lo=progress_lo)
    progress_lock = threading.Lock()

    def on_line(stream: str, line: str) -> None:
        nonlocal last_seconds, last_emit
        if stream != "stdout" or "=" not in line:
            return
        key, value = line.split("=", 1)
        seconds = _parse_ffmpeg_progress_time(key, value)
        with progress_lock:
            if seconds is not None:
                last_seconds = max(last_seconds, seconds)
            now = time.perf_counter()
            if key == "progress" or now - last_emit >= 0.7:
                _emit_progress(
                    progress_callback,
                    last_seconds,
                    total_seconds,
                    "encoding",
                    lo=progress_lo,
                )
                last_emit = now

    try:
        result = run_process(
            monitored,
            timeout=timeout,
            cancel=cancel_event,
            max_output_bytes=2 * 1024 * 1024,
            terminate_grace=2.0,
            owner="ffmpeg-render",
            line_callback=on_line,
        )
    except FileNotFoundError as e:
        log.error("ffmpeg missing: %s", e)
        return "", str(e), -127

    elapsed = (time.perf_counter() - t0) * 1000
    log.debug("ffmpeg monitored [%.0fms] rc=%d %s", elapsed, result.returncode, " ".join(cmd)[:160])
    if result.canceled:
        log.info("ffmpeg canceled; cleanup latency=%.3fs", result.termination_seconds or 0.0)
        return result.stdout, "render canceled", -2
    if result.timed_out:
        log.error("ffmpeg TIMEOUT after %ss: %s", timeout, " ".join(cmd)[:160])
        return result.stdout, "timeout", -1
    if result.returncode == 0:
        _emit_progress(progress_callback, total_seconds or last_seconds,
                       total_seconds or last_seconds, "completed", lo=progress_lo)
    else:
        log.warning("ffmpeg rc=%d stderr=%s", result.returncode, result.stderr[-300:])
    return result.stdout, result.stderr, result.returncode


def _render_timeout_seconds(total_seconds: float, clip_count: int) -> float:
    """Budget enough wall time for long, layered timelines."""
    total = max(1.0, float(total_seconds or 0.0))
    clips = max(1, int(clip_count or 0))
    budget = total * 12.0 + clips * 10.0
    return max(1800.0, min(8 * 3600.0, budget))


def _render_positioned_timeline_impl(
    clips: list[dict],
    output: dict,
    intro_type: str,
    intro_D: float,
    outro_type: str,
    outro_D: float,
    probed: list[dict],
    eff_start: list[float],
    eff_end: list[float],
    eff_dur: list[float],
    transition_plan: list[dict] | None = None,
    progress_callback=None,
    cancel_event=None,
    progress_lo: float = 0.0,
    _cleanup_token: str = "",
    _owned_temp_dirs: list[Path] | None = None,
    _owned_text_files: list[Path] | None = None,
    _owned_filter_scripts: list[Path] | None = None,
) -> dict:
    """Render clips at absolute timeline positions with video tracks."""
    W = int(output.get("width", 1920))
    H = int(output.get("height", 1080))
    FPS = int(output.get("fps", 30))
    fit_mode = str(output.get("fit_mode", "auto")).lower()
    if fit_mode not in ("auto", "letterbox", "fill"):
        fit_mode = "auto"
    filename = _sanitize_filename(output.get("filename", ""))
    final_out_path = EXPORTS_DIR / filename
    out_path = (
        Path(str(output.get("_render_work_path")))
        if output.get("_render_atomic_token") is _RENDER_ATOMIC_TOKEN
        else final_out_path
    )

    starts = [max(0.0, float(c.get("start_at") or 0.0)) for c in clips]
    tracks = [max(0, int(c.get("track") or 0)) for c in clips]
    opacities = [_clip_opacity(c) for c in clips]
    blend_modes = [_clip_blend_mode(c) for c in clips]
    # Positioned clips are always RGBA layers over the separately-rendered
    # background. Opaque per-clip padding would hide lower visual tracks and
    # would make a transition reveal black instead of the layers below it.
    transparent_pad = True
    transition_plan = [row for row in (transition_plan or []) if isinstance(row, dict)]
    outgoing_transition = {int(row["from_index"]): row for row in transition_plan}
    outgoing_transition_index = {
        int(row["from_index"]): transition_index
        for transition_index, row in enumerate(transition_plan)
    }
    total = max((starts[i] + eff_dur[i] for i in range(len(clips))), default=0.0)
    total = max(0.1, total)

    first_i = min(range(len(clips)), key=lambda i: starts[i])
    last_i = max(range(len(clips)), key=lambda i: starts[i] + eff_dur[i])
    clip_ins, clip_outs = _clip_endpoint_maps(
        clips, eff_dur, first_i, last_i, intro_type, intro_D, outro_type, outro_D
    )

    inputs: list[str] = []
    input_index: dict[int, int] = {}
    for i, c in enumerate(clips):
        if _is_text_clip(c):
            continue
        input_index[i] = len(input_index)
        inputs += _clip_input_args(c, eff_dur[i] if i < len(eff_dur) else None)

    transition_input_index: dict[int, int] = {}
    for transition_index, row in enumerate(transition_plan):
        incoming_index = int(row["to_index"])
        transition_input_index[transition_index] = len(input_index) + len(transition_input_index)
        inputs += _clip_input_args(clips[incoming_index], float(row["duration"]))

    parts: list[str] = [
        _background_source_chain(W, H, FPS, total, output, "[basev0]"),
        f"anullsrc=r=48000:cl=stereo:d={total:.3f}[abase]",
    ]
    render_temp_dir = Path(tempfile.mkdtemp(
        prefix=f"render_positioned_{os.getpid()}_{_cleanup_token}_",
        dir=str(CACHE_DIR),
    ))
    if _owned_temp_dirs is not None:
        _owned_temp_dirs.append(render_temp_dir)
    render_text_files = _owned_text_files if _owned_text_files is not None else []
    audio_labels = ["[abase]"]
    visual_layers: list[dict] = []
    clip_fits: list[str] = [
        "text" if _is_text_clip(c) else ("audio" if _is_audio_clip(c) else "contain")
        for c in clips
    ]
    clip_transforms = [_render_transform(c) for c in clips]

    for i, c in enumerate(clips):
        if _is_text_clip(c):
            continue
        s, e = eff_start[i], eff_end[i]
        src_i = input_index[i]
        start_at = starts[i]
        has_video = (
            not _is_audio_clip(c)
            and int(probed[i].get("width") or 0) > 0
            and int(probed[i].get("height") or 0) > 0
            and str(probed[i].get("media_type", "video")) != "audio"
        )

        in_type, in_D = clip_ins[i]
        out_type, out_D = clip_outs[i]
        if has_video:
            transform = clip_transforms[i]
            geom_filters, fit_label = _transform_geometry_filters(
                transform, fit_mode, probed[i]["width"], probed[i]["height"],
                W, H, output, transparent_pad=transparent_pad,
                clip=c, duration=eff_dur[i],
            )
            clip_fits[i] = fit_label
            fps_chain = _fps_chain(
                FPS, float(probed[i].get("fps") or 0.0), output,
                bool(c.get("_ai_fps_interpolated")),
            )

            v_chain = (
                f"[{src_i}:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS,"
                f"{fps_chain},{','.join(geom_filters)},setsar=1"
            )
            v_chain += _video_effect_chain(c, W, H, FPS, eff_dur[i])
            if in_type != "cut":
                color = _endpoint_color(in_type)
                v_chain += f",fade=t=in:st=0:d={in_D:.3f}"
                if color:
                    v_chain += f":color={color}"
            if out_type != "cut":
                color = _endpoint_color(out_type)
                st_out = max(0.0, eff_dur[i] - out_D)
                v_chain += f",fade=t=out:st={st_out:.3f}:d={out_D:.3f}"
                if color:
                    v_chain += f":color={color}"
            transform_opacity_expr, transform_opacity_dynamic, transform_opacity = (
                _transform_opacity_expr(transform, c, eff_dur[i])
            )
            if transform_opacity_dynamic:
                v_chain += (
                    ",format=rgba,"
                    "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
                    f"a='alpha(X,Y)*({transform_opacity_expr})'"
                )
            elif transform_opacity < 0.999:
                v_chain += f",format=rgba,colorchannelmixer=aa={transform_opacity:.3f}"
            if blend_modes[i] == "normal" and opacities[i] < 0.999:
                v_chain += f",format=yuva420p,colorchannelmixer=aa={opacities[i]:.3f}"
            v_chain += f"[vt{i}]"
            parts.append(v_chain)
            x_expr, y_expr = _transform_overlay_xy(transform, c, eff_dur[i])
            parts.append(
                f"color=c={_canvas_color(output, True)}:s={W}x{H}:r={FPS}:d={eff_dur[i]:.3f},"
                f"format=rgba[vc{i}]"
            )
            parts.append(
                f"[vc{i}][vt{i}]overlay=x='{x_expr}':y='{y_expr}':"
                f"eof_action=pass:format=auto,setsar=1,format=yuva444p[vl{i}]"
            )
            outgoing = outgoing_transition.get(i)
            if outgoing:
                transition_index = outgoing_transition_index[i]
                transition_duration = float(outgoing["duration"])
                base_duration = max(0.0, eff_dur[i] - transition_duration)
                parts.append(f"[vl{i}]split=2[vbase{i}][voutgoing{i}]")
                parts.append(
                    f"[vbase{i}]trim=start=0:end={base_duration:.6f},"
                    f"setpts=PTS-STARTPTS+{start_at:.6f}/TB[v{i}]"
                )
                parts.append(
                    f"[voutgoing{i}]trim=start={base_duration:.6f}:end={eff_dur[i]:.6f},"
                    f"setpts=PTS-STARTPTS[vo{transition_index}]"
                )
                visual_layers.append({
                    "label": f"[v{i}]", "track": tracks[i], "start": start_at,
                    "end": start_at + base_duration, "blend": blend_modes[i],
                    "opacity": opacities[i], "sequence": i,
                })
            else:
                parts.append(f"[vl{i}]setpts=PTS+{start_at:.6f}/TB[v{i}]")
                visual_layers.append({
                    "label": f"[v{i}]", "track": tracks[i], "start": start_at,
                    "end": start_at + eff_dur[i], "blend": blend_modes[i],
                    "opacity": opacities[i], "sequence": i,
                })
        else:
            clip_fits[i] = "audio"

        if probed[i]["has_audio"]:
            a_chain = (
                f"[{src_i}:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
            )
        else:
            a_chain = (
                f"anullsrc=r=48000:cl=stereo:d={eff_dur[i]:.3f},"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo"
            )

        a_chain = _apply_clip_audio_filters(a_chain, c, probed[i]["has_audio"], eff_dur[i])
        if in_type != "cut":
            a_chain += f",afade=t=in:st=0:d={in_D:.3f}"
        if out_type != "cut":
            st_out = max(0.0, eff_dur[i] - out_D)
            a_chain += f",afade=t=out:st={st_out:.3f}:d={out_D:.3f}"
        a_chain += f"[al{i}]"
        parts.append(a_chain)
        outgoing = outgoing_transition.get(i)
        delay_ms = int(round(start_at * 1000))
        if outgoing:
            transition_index = outgoing_transition_index[i]
            transition_duration = float(outgoing["duration"])
            base_duration = max(0.0, eff_dur[i] - transition_duration)
            parts.append(f"[al{i}]asplit=2[abase{i}][aoutgoing{i}]")
            parts.append(
                f"[abase{i}]atrim=start=0:end={base_duration:.6f},asetpts=PTS-STARTPTS,"
                f"adelay={delay_ms}|{delay_ms}[a{i}]"
            )
            parts.append(
                f"[aoutgoing{i}]atrim=start={base_duration:.6f}:end={eff_dur[i]:.6f},"
                f"asetpts=PTS-STARTPTS[ao{transition_index}]"
            )
        else:
            parts.append(f"[al{i}]adelay={delay_ms}|{delay_ms}[a{i}]")
        audio_labels.append(f"[a{i}]")

    # Build one absolute-time replacement layer per junction. The outgoing
    # official layer was split above at boundary-D. The incoming duplicate
    # reads source pre-roll; missing pre-roll is first-frame clone + silence.
    for transition_index, row in enumerate(transition_plan):
        incoming_index = int(row["to_index"])
        incoming = clips[incoming_index]
        src_i = transition_input_index[transition_index]
        duration = float(row["duration"])
        boundary = float(row["boundary"])
        transition_start = float(row["start"])
        # Guard against frame quantization in trim/fps/overlay. The incoming
        # source can end one frame before its transparent canvas; padding only
        # after that overlay would clone the canvas's transparent EOF frame.
        frame_tail = 2.0 / max(1, FPS)
        source_in = max(0.0, float(eff_start[incoming_index]))
        actual_preroll = min(duration, source_in)
        missing_preroll = max(0.0, duration - actual_preroll)

        # Pre-roll holds animation/effect state at local t=0 while source
        # frames may move. This avoids evaluating keyframes at negative time.
        preroll_clip = _freeze_clip_at_zero(incoming, duration)
        transform = _render_transform(preroll_clip)
        geom_filters, _fit_label = _transform_geometry_filters(
            transform, fit_mode,
            int(probed[incoming_index].get("width") or W),
            int(probed[incoming_index].get("height") or H),
            W, H, output, transparent_pad=True,
            clip=preroll_clip, duration=duration,
        )
        fps_chain = _fps_chain(
            FPS, float(probed[incoming_index].get("fps") or 0.0), output, False
        )
        if _is_image_clip(incoming):
            pre_chain = (
                f"[{src_i}:v]trim=start=0:end={duration:.6f},setpts=PTS-STARTPTS"
            )
        elif actual_preroll > 1.0 / max(1, FPS):
            pre_chain = (
                f"[{src_i}:v]trim=start={source_in - actual_preroll:.6f}:end={source_in:.6f},"
                "setpts=PTS-STARTPTS"
            )
            if missing_preroll > 1e-6:
                pre_chain += (
                    f",tpad=start_mode=clone:start_duration={missing_preroll:.6f}"
                )
            pre_chain += f",trim=duration={duration:.6f},setpts=PTS-STARTPTS"
        else:
            frame_span = max(0.05, 1.0 / max(1, FPS))
            pre_chain = (
                f"[{src_i}:v]trim=start={source_in:.6f}:end={source_in + frame_span:.6f},"
                f"setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={duration:.6f},"
                f"trim=duration={duration:.6f},setpts=PTS-STARTPTS"
            )
        pre_chain += f",{fps_chain},{','.join(geom_filters)},setsar=1"
        pre_chain += _video_effect_chain(preroll_clip, W, H, FPS, duration)
        pre_chain += (
            f",tpad=stop_mode=clone:stop_duration={frame_tail:.6f},"
            f"trim=duration={duration + frame_tail:.6f},setpts=PTS-STARTPTS"
        )
        transform_opacity_expr, transform_opacity_dynamic, transform_opacity = (
            _transform_opacity_expr(transform, preroll_clip, duration)
        )
        if transform_opacity_dynamic:
            pre_chain += (
                ",format=rgba,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
                f"a='alpha(X,Y)*({transform_opacity_expr})'"
            )
        elif transform_opacity < 0.999:
            pre_chain += f",format=rgba,colorchannelmixer=aa={transform_opacity:.3f}"
        if blend_modes[incoming_index] == "normal" and opacities[incoming_index] < 0.999:
            pre_chain += f",format=yuva444p,colorchannelmixer=aa={opacities[incoming_index]:.3f}"
        pre_chain += f"[vtip{transition_index}]"
        parts.append(pre_chain)
        x_expr, y_expr = _transform_overlay_xy(transform, preroll_clip, duration)
        parts.append(
            f"color=c=black@0:s={W}x{H}:r={FPS}:d={duration + frame_tail:.6f},"
            f"format=rgba[vtipc{transition_index}]"
        )
        parts.append(
            f"[vtipc{transition_index}][vtip{transition_index}]"
            f"overlay=x='{x_expr}':y='{y_expr}':eof_action=pass:format=auto,"
            f"setsar=1,format=yuva444p[vi{transition_index}]"
        )
        parts.append(
            f"[vo{transition_index}]format=yuva444p,"
            f"tpad=stop_mode=clone:stop_duration={frame_tail:.6f}[vof{transition_index}]"
        )
        parts.append(
            f"[vi{transition_index}]tpad=stop_mode=clone:"
            f"stop_duration={frame_tail:.6f}[vif{transition_index}]"
        )
        if row["type"] in {"fadeblack", "fadewhite"}:
            # The built-in color-fade curves are asymmetric. Use the
            # contract's deterministic two-half fade in YUVA. xfade's P runs
            # from 1 to 0, and the middle color remains fully opaque.
            y_value = 16 if row["type"] == "fadeblack" else 235
            color_plane = (
                f"if(eq(PLANE,0),{y_value},if(eq(PLANE,3),255,128))"
            )
            expression = (
                f"if(gt(P,0.5),A*(2*P-1)+({color_plane})*(2-2*P),"
                f"({color_plane})*(2*P)+B*(1-2*P))"
            )
            xfade_filter = (
                f"xfade=transition=custom:duration={duration:.6f}:offset=0:"
                f"expr='{expression}'"
            )
        else:
            xfade_filter = (
                f"xfade=transition={row['xfade']}:duration={duration:.6f}:offset=0"
            )
        parts.append(
            f"[vof{transition_index}][vif{transition_index}]"
            f"{xfade_filter},trim=duration={duration + frame_tail:.6f},"
            f"format=yuva444p,setpts=PTS+{transition_start:.6f}/TB[vx{transition_index}]"
        )
        outgoing_index = int(row["from_index"])
        visual_layers.append({
            "label": f"[vx{transition_index}]",
            "track": int(row["track"]),
            "start": transition_start,
            "end": boundary,
            "blend": blend_modes[outgoing_index],
            "opacity": opacities[outgoing_index],
            "sequence": len(clips) + transition_index,
            "transition": True,
        })

        if probed[incoming_index].get("has_audio") and actual_preroll > 1e-6:
            audio_chain = (
                f"[{src_i}:a]atrim=start={source_in - actual_preroll:.6f}:end={source_in:.6f},"
                "asetpts=PTS-STARTPTS,aresample=48000,"
                "aformat=sample_fmts=fltp:channel_layouts=stereo"
                f"[aipseg{transition_index}]"
            )
            parts.append(audio_chain)
            if missing_preroll > 1e-6:
                parts.append(
                    f"anullsrc=r=48000:cl=stereo:d={missing_preroll:.6f}"
                    f"[aipsil{transition_index}]"
                )
                incoming_audio = (
                    f"[aipsil{transition_index}][aipseg{transition_index}]"
                    "concat=n=2:v=0:a=1"
                )
            else:
                incoming_audio = f"[aipseg{transition_index}]anull"
        else:
            incoming_audio = f"anullsrc=r=48000:cl=stereo:d={duration:.6f}"
        incoming_audio = _apply_clip_audio_filters(
            incoming_audio, preroll_clip,
            bool(probed[incoming_index].get("has_audio")), duration,
        )
        incoming_audio += f",atrim=duration={duration:.6f}[ai{transition_index}]"
        parts.append(incoming_audio)
        transition_delay = int(round(transition_start * 1000))
        parts.append(
            f"[ao{transition_index}][ai{transition_index}]"
            f"acrossfade=d={duration:.6f}:c1=tri:c2=tri,"
            f"adelay={transition_delay}|{transition_delay}[ax{transition_index}]"
        )
        audio_labels.append(f"[ax{transition_index}]")

    # Bottom tracks first, upper tracks last. Track 0 is the visible top lane.
    order = sorted(
        visual_layers,
        key=lambda layer: (-layer["track"], layer["start"], layer["sequence"]),
    )
    prev = "[basev0]"
    stage = 0
    for layer in order:
        stage += 1
        out = f"[basev{stage}]"
        if layer["blend"] == "normal":
            parts.append(
                f"{prev}{layer['label']}overlay=x=0:y=0:eof_action=pass:"
                f"enable='between(t,{layer['start']:.6f},{layer['end']:.6f})'{out}"
            )
        else:
            parts.append(
                f"{prev}{layer['label']}blend=all_mode={layer['blend']}:"
                f"all_opacity={layer['opacity']:.3f}:shortest=0:repeatlast=0:"
                f"enable='between(t,{layer['start']:.6f},{layer['end']:.6f})'{out}"
            )
        prev = out

    text_order = sorted(
        (i for i, clip in enumerate(clips) if _is_text_clip(clip)),
        key=lambda i: (starts[i], i),
    )
    for i in text_order:
        stage += 1
        out = f"[basev{stage}]"
        parts.append(_drawtext_filter(
            prev, out, clips[i], i, starts[i], eff_dur[i],
            clip_ins[i][0], clip_ins[i][1], clip_outs[i][0], clip_outs[i][1],
            W, H, render_text_files, render_temp_dir, FPS
        ))
        prev = out

    parts.append(f"{prev}null[vout]")

    # amix scales each input by 1/inputs unless normalize=0. The [abase]
    # silence track is always present purely as a duration anchor (so the mix
    # spans the full timeline even when the longest real audio ends before
    # `total`), so the default normalization would attenuate every real clip
    # by 1/N — at least -6 dB for one clip + silence, worse with more layers,
    # and unrecoverable since per-clip gain is applied before the mix. Sum at
    # unity (normalize=0) so levels match the source/preview, then tame any
    # overlap peaks with a true-peak limiter (level=0 disables alimiter's
    # auto-leveling so quiet mixes are left alone) instead of blanket-quieting.
    parts.append(
        "".join(audio_labels) +
        f"amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0:normalize=0,"
        f"atrim=start=0:end={total:.3f},alimiter=limit=0.95:level=0,"
        f"aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
    )
    filter_complex = ";".join(parts)
    filter_args, filter_script_path, filter_warnings = _filter_complex_args(
        filter_complex, f"positioned_{_cleanup_token}"
    )
    if filter_script_path is not None and _owned_filter_scripts is not None:
        _owned_filter_scripts.append(filter_script_path)

    encoder_args, thread_args, encoder_name, use_gpu, caps, cpu_fallback = \
        _encoder_config(output)
    accel = str(output.get("acceleration", "auto")).lower()

    def _mk(enc_args, thr_args):
        return [ffmpeg_cmd(), "-nostdin", "-y", "-hide_banner",
                *thr_args,
                *inputs,
                *filter_args,
                "-map", "[vout]", "-map", "[aout]",
                *enc_args,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                "-f", "mp4", str(out_path)]

    cmd = _mk(encoder_args, thread_args)
    render_perf, render_warnings = _render_performance_result(
        clips, output, filter_complex, cmd, filter_script_path
    )
    render_warnings = filter_warnings + render_warnings

    def _finish(result: dict) -> dict:
        try:
            if isinstance(result, dict) and not result.get("error"):
                if render_warnings:
                    result.setdefault("warnings", []).extend(render_warnings)
                result["render_performance"] = render_perf
            return result
        finally:
            _cleanup_filter_script(filter_script_path)
            _cleanup_render_text_files(render_text_files)
            _cleanup_render_temp_dir(render_temp_dir)

    log.info("render positioned using encoder=%s (accel requested=%s, gpu available=%s)",
             encoder_name, accel, caps.get("has_gpu"))
    log.info("rendering positioned %d clip(s) -> %s (%dx%d @ %dfps, fit=%s, total=%.2fs)",
             len(clips), filename, W, H, FPS, fit_mode, total)
    for i, c in enumerate(clips):
        label = "text:" + str(c.get("text", "") or "")[:24] if _is_text_clip(c) else c["path"].rsplit("/", 1)[-1]
        log.info("  clip[%d]: track=%d start_at=%.2f %s start=%.2f end=%.2f eff=%.2fs fit=%s opacity=%.2f blend=%s in=%s@%.2fs out=%s@%.2fs",
                 i, tracks[i], starts[i], label,
                 eff_start[i], eff_end[i], eff_dur[i], clip_fits[i],
                 opacities[i], blend_modes[i],
                 clip_ins[i][0], clip_ins[i][1], clip_outs[i][0], clip_outs[i][1])
    log.info(
        "  render[%s] filter chars=%d sha256=%s excerpt=%s",
        render_perf["correlation_id"], render_perf["filter_complex_chars"],
        render_perf["filter_complex_sha256"][:16],
        bounded_diagnostic(filter_complex, max_chars=512),
    )
    log.info(
        "  render[%s] ffmpeg command chars=%d excerpt=%s",
        render_perf["correlation_id"], render_perf["ffmpeg_command_chars"],
        bounded_diagnostic(cmd, max_chars=1000),
    )

    t0 = time.perf_counter()
    out, err, rc = _run_render_cmd(
        cmd, timeout=_render_timeout_seconds(total, len(clips)), total_seconds=total,
        progress_callback=progress_callback, cancel_event=cancel_event,
        progress_lo=progress_lo)
    elapsed = time.perf_counter() - t0
    if rc == -2:
        log.info("positioned render canceled in %.1fs", elapsed)
        out_path.unlink(missing_ok=True)   # partial mp4 has no moov → unplayable
        return _finish({"error": "render canceled", "canceled": True})
    if rc != 0 and use_gpu and accel == "auto":
        # A GPU encoder that passed the boot probe can still fail at render
        # time (NVENC session cap, driver state). Auto-selected GPU → retry
        # once on CPU instead of failing the whole render. (Audit L17)
        log.warning("positioned: GPU encoder %s failed (rc=%d) — retrying on CPU "
                    "libx264", encoder_name, rc)
        out_path.unlink(missing_ok=True)
        cmd = _mk(*cpu_fallback)
        t0 = time.perf_counter()
        out, err, rc = _run_render_cmd(
            cmd, timeout=_render_timeout_seconds(total, len(clips)),
            total_seconds=total, progress_callback=progress_callback,
            cancel_event=cancel_event, progress_lo=progress_lo)
        elapsed = time.perf_counter() - t0
        encoder_name = "libx264 (cpu fallback)"
        if rc == -2:
            out_path.unlink(missing_ok=True)
            return _finish({"error": "render canceled", "canceled": True})
    if rc != 0:
        log.error(
            "positioned render[%s] failed in %.1fs rc=%d stderr_tail=%s",
            render_perf["correlation_id"], elapsed, rc,
            bounded_diagnostic("\n".join(err.splitlines()[-12:]), max_chars=4000)
            if err else "(empty)",
        )
        tail = bounded_diagnostic("\n".join(err.splitlines()[-8:]), max_chars=2000) if err else ""
        out_path.unlink(missing_ok=True)   # partial/unplayable output
        return _finish({"error": f"ffmpeg rc={rc}\n{tail}"})
    if not out_path.exists():
        return _finish({"error": "ffmpeg produced no file"})
    size = out_path.stat().st_size
    render_perf["elapsed_seconds"] = round(elapsed, 3)
    render_perf["encoder"] = encoder_name
    render_perf["requested_acceleration"] = accel
    render_perf["requested_gpu_index"] = output.get("gpu_index", "auto")
    render_perf["filter_acceleration"] = "software"
    log.info("positioned render ok in %.1fs -> %s (%s bytes)", elapsed, filename, size)
    return _finish({
        "output": f"/exports/{filename}",
        "file": filename,
        "size": size,
        "elapsed_seconds": round(elapsed, 3),
        "encoder": encoder_name,
        "artifact": {
            "path": f"/exports/{filename}",
            "ref": f"vme://exports/{filename}",
            "media_type": "video",
            "mime": "video/mp4",
            "duration": round(total, 3) if total else None,
            "dimensions": {
                "width": output.get("width"),
                "height": output.get("height"),
                "fps": output.get("fps"),
            },
            "metadata": {
                "filename": filename,
                "size_bytes": size,
                "elapsed_seconds": round(elapsed, 3),
                "encoder": encoder_name,
                "quality": output.get("_quality_plan"),
            },
        },
        "quality": output.get("_quality_plan"),
    })


def _render_positioned_timeline(
    clips: list[dict],
    output: dict,
    intro_type: str,
    intro_D: float,
    outro_type: str,
    outro_D: float,
    probed: list[dict],
    eff_start: list[float],
    eff_end: list[float],
    eff_dur: list[float],
    transition_plan: list[dict] | None = None,
    progress_callback=None,
    cancel_event=None,
    progress_lo: float = 0.0,
) -> dict:
    """Own every positioned-render temporary even if graph building raises."""

    token = uuid.uuid4().hex[:16]
    owned_temp_dirs: list[Path] = []
    owned_text_files: list[Path] = []
    owned_filter_scripts: list[Path] = []
    try:
        return _render_positioned_timeline_impl(
            clips,
            output,
            intro_type,
            intro_D,
            outro_type,
            outro_D,
            probed,
            eff_start,
            eff_end,
            eff_dur,
            transition_plan=transition_plan,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            progress_lo=progress_lo,
            _cleanup_token=token,
            _owned_temp_dirs=owned_temp_dirs,
            _owned_text_files=owned_text_files,
            _owned_filter_scripts=owned_filter_scripts,
        )
    finally:
        for path in owned_filter_scripts:
            _cleanup_filter_script(path)
        _cleanup_render_text_files(owned_text_files)
        for path in owned_temp_dirs:
            _cleanup_render_temp_dir(path)


def _attach_render_manifest(result: dict, manifest: dict, out_path: Path) -> dict:
    """Attach and durably persist the bounded, path-redacted manifest."""
    if not isinstance(result, dict) or result.get("error"):
        return result
    value = copy.deepcopy(manifest)
    for warning in value.get("warnings") or []:
        if warning not in result.setdefault("warnings", []):
            result["warnings"].append(warning)
    manifest_path = out_path.with_suffix(out_path.suffix + ".render-manifest.json")
    try:
        atomic_write_json(
            manifest_path,
            value,
            backup_count=0,
            max_bytes=2 * 1024 * 1024,
        )
        value["file"] = manifest_path.name
        value["path"] = f"/exports/{manifest_path.name}"
    except (OSError, ValueError) as exc:
        result.setdefault("warnings", []).append(
            f"render completed but its manifest could not be persisted: {exc}"
        )
    result["render_manifest"] = value
    artifact = result.get("artifact")
    if isinstance(artifact, dict):
        metadata = artifact.setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata["render_contract"] = value.get("contract")
            if value.get("path"):
                metadata["render_manifest"] = value["path"]
    return result


def _render_timeline_impl(clips: list[dict], transitions: list[dict], output: dict,
                          intro: dict | None = None, outro: dict | None = None,
                           progress_callback=None, cancel_event=None,
                           transition_pairs: list[dict] | None = None,
                           _cleanup_token: str = "",
                           _owned_filter_scripts: list[Path] | None = None) -> dict:
    """Render N clips with N-1 transitions into one file.

    clips:       [{path, start, end}]  end=None means "to end of source"
    transitions: [{type, duration}]    len = len(clips)-1
    output:      {width, height, fps, filename, fit_mode}
    clip intro/outro:
                 each clip may include {intro,outro:{type,duration}} for
                 single-source edge fades. Legacy top-level intro/outro still
                 apply to the first/last clip when clip fields are absent.

    fit_mode ∈ {'auto', 'letterbox', 'fill'} — controls how each clip is
    adapted when its aspect doesn't match the output aspect. Default 'auto'.

    Returns {output: "/exports/<name>", size} or {error}.
    """
    if not clips:
        return {"error": "no clips"}

    W = int(output.get("width", 1920))
    H = int(output.get("height", 1080))
    FPS = int(output.get("fps", 30))
    fit_mode = str(output.get("fit_mode", "auto")).lower()
    if fit_mode not in ("auto", "letterbox", "fill"):
        fit_mode = "auto"
    filename = _sanitize_filename(output.get("filename", ""))
    final_out_path = EXPORTS_DIR / filename
    out_path = (
        Path(str(output.get("_render_work_path")))
        if output.get("_render_atomic_token") is _RENDER_ATOMIC_TOKEN
        else final_out_path
    )

    # Structural validation happens before any probe/AI/FFmpeg subprocess.
    # The async manager supplies this object before a worker/slot is claimed;
    # direct tool callers receive the same guard here.
    preflight = (
        output.get("_render_preflight")
        if isinstance(output.get("_render_preflight"), dict)
        else bridge_render_contract.build_preflight(
            clips,
            output,
            transition_pairs=transition_pairs,
            legacy_transitions=transitions,
            intro=intro,
            outro=outro,
        )
    )
    if not preflight.get("ok"):
        return {
            "error": "render preflight failed: "
            + "; ".join(preflight.get("errors") or ["invalid render payload"]),
            "preflight": preflight,
        }

    # Endpoint specs are parsed only after the no-subprocess preflight has
    # accepted them. Keep a defensive conversion guard for callers that pass
    # an internally cached/stale preflight object with mismatched endpoint
    # fields; even that path must fail before probing rather than degrade to a
    # hard cut.
    try:
        intro_type, intro_D = _endpoint_spec(intro)
        outro_type, outro_D = _endpoint_spec(outro)
        for clip_index, clip in enumerate(clips):
            for key in ("intro", "fade_in", "outro", "fade_out"):
                if key not in clip or clip.get(key) is None:
                    continue
                try:
                    _endpoint_spec(clip.get(key))
                except ValueError as exc:
                    raise ValueError(f"clip[{clip_index}] {key}: {exc}") from exc
    except ValueError as exc:
        return {"error": f"render preflight failed: {exc}", "preflight": preflight}

    try:
        probed = probe_videos(
            clips,
            width=W,
            height=H,
            fps=FPS,
            cancel_event=cancel_event,
        )
    except RuntimeError as exc:
        if "canceled" in str(exc).lower():
            return {"error": "render canceled", "canceled": True}
        return {"error": str(exc), "preflight": preflight}
    for c, p in zip(clips, probed):
        if p.get("media_type") == "audio":
            c["type"] = "audio"
        elif p.get("media_type") == "image":
            c["type"] = "image"

    eff_start = []
    eff_end = []
    eff_dur = []
    for c, p in zip(clips, probed):
        if _is_text_clip(c):
            d = _text_clip_duration(c)
            eff_start.append(0.0)
            eff_end.append(d)
            eff_dur.append(d)
            continue
        full = p["duration"]
        s = float(c.get("start") or 0.0)
        e = c.get("end")
        e = float(e) if e is not None else full
        if _is_image_clip(c) and e > full:
            full = e
        s = _clamp(s, 0.0, max(0.0, full - 0.1))
        e = _clamp(e, s + 0.1, full if full > 0 else s + 0.1)
        eff_start.append(s)
        eff_end.append(e)
        eff_dur.append(e - s)

    resolved_plan = bridge_render_contract.plan_transitions(
        clips,
        transition_pairs=transition_pairs,
        legacy_transitions=transitions,
        durations=eff_dur,
    )
    if not resolved_plan["ok"]:
        return {
            "error": "render transition validation failed: "
            + "; ".join(resolved_plan["errors"]),
            "preflight": preflight,
        }
    preflight = copy.deepcopy(preflight)
    preflight["transition_plan"] = resolved_plan
    preflight["warnings"] = list(dict.fromkeys(
        list(preflight.get("warnings") or [])
        + list(resolved_plan.get("warnings") or [])
    ))
    preflight["renderer"] = (
        "positioned-v2"
        if resolved_plan["transitions"] or _positioned_needed(clips, eff_dur)
        else "contiguous-v1"
    )
    manifest = bridge_render_contract.new_manifest(preflight, clips)

    # AI-prepared clips currently contain only the official trim window. They
    # cannot replace transition endpoints, whose duplicate input must retain
    # source pre-roll. Auto modes skip those endpoints; strict modes were
    # rejected by structural preflight.
    output["_transition_clip_ids"] = sorted({
        str(row[key])
        for row in resolved_plan["transitions"]
        for key in ("from_clip_id", "to_clip_id")
    })
    output["_transition_clip_indexes"] = sorted({
        int(row[key])
        for row in resolved_plan["transitions"]
        for key in ("from_index", "to_index")
    })

    quality_plan = bridge_models.prepare_quality_assets(clips, probed, output, W, H, FPS)
    output["_quality_plan"] = quality_plan
    if quality_plan.get("upscale_needed") or quality_plan.get("fps_needed"):
        log.info("quality plan: %s", json.dumps(quality_plan, default=str)[:1200])
    prepared_work_dirs: list[Path] = []
    try:
        old_paths = [str(c.get("path", "")) for c in clips]
        clips, probed, eff_start, eff_end, eff_dur = bridge_ai.prepare_ai_clips(
            clips, probed, eff_start, eff_end, eff_dur, output, quality_plan,
            progress_callback=progress_callback, cancel_event=cancel_event,
        )
        prepared_work_dirs = bridge_ai.collect_work_dirs(clips)
        for i, c in enumerate(clips):
            if str(c.get("path", "")) != old_paths[i]:
                p = probe_video(c["path"])
                if p.get("error"):
                    bridge_ai.cleanup_work_dirs(prepared_work_dirs)
                    return {"error": f"probe AI prepared clip {c['path']}: {p['error']}"}
                probed[i] = p
    except Exception as e:
        if str(e) == "render canceled":
            return {"error": "render canceled", "canceled": True}
        strict_ai = (
            str(output.get("scale_quality", "auto") or "auto").lower() == "ai"
            or str(output.get("fps_interpolation", "auto") or "auto").lower() == "rife"
        )
        quality_plan.setdefault("errors", []).append(f"AI quality preparation failed: {e}")
        log.warning("AI quality preparation failed: %s", e)
        if strict_ai:
            return {"error": f"AI quality preparation failed: {e}"}

    # Temp dirs holding AI-prepared clips (under cache/ai_quality). They must
    # survive until the render below has read the prepared mp4s, then be
    # removed — otherwise every AI render permanently leaks frame/clip temp
    # data into the WSL VHDX.
    ai_work_dirs = prepared_work_dirs or bridge_ai.collect_work_dirs(clips)
    # If AI prep ran it reported progress as 0–40% of the job bar, so the
    # encode reports 40→100 to keep the single bar monotonic. (Audit L18)
    enc_lo = 40.0 if ai_work_dirs else 0.0

    if resolved_plan["transitions"] or _positioned_needed(clips, eff_dur):
        try:
            result = _render_positioned_timeline(
                clips, output, intro_type, intro_D, outro_type, outro_D,
                probed, eff_start, eff_end, eff_dur,
                transition_plan=resolved_plan["transitions"],
                progress_callback=progress_callback, cancel_event=cancel_event,
                progress_lo=enc_lo)
            if isinstance(result, dict) and not result.get("error"):
                ai_warnings = [
                    str(item.get("reason"))
                    for item in quality_plan.get("ai_skipped", [])
                    if isinstance(item, dict) and item.get("reason")
                ]
                manifest["warnings"] = list(dict.fromkeys(
                    list(manifest.get("warnings") or []) + ai_warnings
                ))[:256]
                if output.get("_render_atomic_token") is _RENDER_ATOMIC_TOKEN:
                    result["_pending_render_manifest"] = copy.deepcopy(manifest)
                else:
                    result = _attach_render_manifest(result, manifest, out_path)
            return result
        finally:
            bridge_ai.cleanup_work_dirs(ai_work_dirs)

    # Build ffmpeg inputs. Each clip is one -i. Silent clips get an extra
    # anullsrc input appended. We track which audio stream index serves each clip.
    inputs: list[str] = []
    for i, c in enumerate(clips):
        inputs += _clip_input_args(c, eff_dur[i] if i < len(eff_dur) else None)

    # For clips without audio, append an anullsrc input scaled to the clip duration.
    silence_map: dict[int, int] = {}  # clip index → extra input index
    silence_base = len(clips)
    for i, p in enumerate(probed):
        if not p["has_audio"]:
            silence_map[i] = silence_base + len(silence_map)
            # duration with small margin so atrim doesn't go past silence end
            sil_dur = max(0.5, eff_dur[i] + 0.5)
            inputs += ["-f", "lavfi",
                       "-t", f"{sil_dur:.3f}",
                       "-i", "anullsrc=r=48000:cl=stereo"]

    # Clamp edge-fade durations so fade-in and fade-out on one clip do not
    # consume the whole clip. Generous 45% caps keep a stable middle segment.
    last_i = len(clips) - 1
    clip_ins, clip_outs = _clip_endpoint_maps(
        clips, eff_dur, 0, last_i, intro_type, intro_D, outro_type, outro_D
    )

    # Build filter_complex: per-clip normalize + trim, then the xfade/acrossfade chain.
    transparent_pad = _background_needs_base(output)
    clip_fits: list[str] = []  # remember per-clip decision for logging
    clip_transforms = [_render_transform(c) for c in clips]
    parts: list[str] = []
    for i in range(len(clips)):
        s, e = eff_start[i], eff_end[i]
        transform = clip_transforms[i]
        geom_filters, fit_label = _transform_geometry_filters(
            transform, fit_mode, probed[i]["width"], probed[i]["height"],
            W, H, output, transparent_pad=transparent_pad,
            clip=clips[i], duration=eff_dur[i],
        )
        clip_fits.append(fit_label)
        fps_chain = _fps_chain(
            FPS, float(probed[i].get("fps") or 0.0), output,
            bool(clips[i].get("_ai_fps_interpolated")),
        )

        # Base video chain (trim -> fps -> scale/crop/pad -> sar); endpoint
        # fades are stitched in below so they apply before the [v{i}]
        # label that feeds into the xfade graph.
        v_chain = (
            f"[{i}:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS,"
            f"{fps_chain},{','.join(geom_filters)},setsar=1"
        )
        v_chain += _video_effect_chain(clips[i], W, H, FPS, eff_dur[i])
        in_type, in_D = clip_ins[i]
        out_type, out_D = clip_outs[i]
        if in_type != "cut":
            c = _endpoint_color(in_type)
            v_chain += f",fade=t=in:st=0:d={in_D:.3f}"
            if c:
                v_chain += f":color={c}"
        if out_type != "cut":
            c = _endpoint_color(out_type)
            st_out = max(0.0, eff_dur[i] - out_D)
            v_chain += f",fade=t=out:st={st_out:.3f}:d={out_D:.3f}"
            if c:
                v_chain += f":color={c}"
        transform_opacity_expr, transform_opacity_dynamic, transform_opacity = (
            _transform_opacity_expr(transform, clips[i], eff_dur[i])
        )
        if transform_opacity_dynamic:
            v_chain += (
                ",format=rgba,"
                "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
                f"a='alpha(X,Y)*({transform_opacity_expr})'"
            )
        elif transform_opacity < 0.999:
            v_chain += f",format=rgba,colorchannelmixer=aa={transform_opacity:.3f}"
        v_chain += f"[vt{i}]"
        parts.append(v_chain)
        x_expr, y_expr = _transform_overlay_xy(transform, clips[i], eff_dur[i])
        out_format = "yuva420p" if transparent_pad else "yuv420p"
        parts.append(
            f"color=c={_canvas_color(output, transparent_pad)}:s={W}x{H}:r={FPS}:d={eff_dur[i]:.3f},"
            f"format=rgba[vc{i}]"
        )
        parts.append(
            f"[vc{i}][vt{i}]overlay=x='{x_expr}':y='{y_expr}':"
            f"eof_action=pass:format=auto,setsar=1,format={out_format}[v{i}]"
        )

        if probed[i]["has_audio"]:
            a_chain = (
                f"[{i}:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
            )
        else:
            a_chain = (
                f"[{silence_map[i]}:a]atrim=start=0:end={eff_dur[i]:.3f},asetpts=PTS-STARTPTS,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo"
            )
        # Clip/layer audio filters. Normalization runs before gain so the
        # layer fader remains a predictable final mix control.
        a_chain = _apply_clip_audio_filters(a_chain, clips[i], probed[i]["has_audio"], eff_dur[i])
        if in_type != "cut":
            a_chain += f",afade=t=in:st=0:d={in_D:.3f}"
        if out_type != "cut":
            st_out = max(0.0, eff_dur[i] - out_D)
            a_chain += f",afade=t=out:st={st_out:.3f}:d={out_D:.3f}"
        a_chain += f"[a{i}]"
        parts.append(a_chain)

    # Chain xfades. For len=1, just alias [v0]/[a0] to [vout]/[aout].
    final_video_label = "[vfg]" if transparent_pad else "[vout]"
    if len(clips) == 1:
        parts.append(f"[v0]null{final_video_label}")
        parts.append("[a0]anull[aout]")
        total_duration = eff_dur[0]
    else:
        prev_v, prev_a = "[v0]", "[a0]"
        running = eff_dur[0]
        for i in range(1, len(clips)):
            t = transitions[i-1] if (i-1) < len(transitions) else None
            t = t if isinstance(t, dict) else {}
            # Absence of a junction spec means an exact hard edit. The old
            # default of `fade@0.5s` silently shortened ordinary timelines;
            # even an explicit cut used a 40 ms xfade. Use concat for both so
            # every official frame and the absolute duration are preserved.
            t_type = str(t.get("type", "cut") or "cut").lower()
            is_last = (i == len(clips) - 1)
            lbl_v = final_video_label if is_last else f"[vx{i}]"
            lbl_a = "[aout]" if is_last else f"[ax{i}]"
            if t_type == "cut":
                parts.append(f"{prev_v}[v{i}]concat=n=2:v=1:a=0{lbl_v}")
                parts.append(f"{prev_a}[a{i}]concat=n=2:v=0:a=1{lbl_a}")
                D = 0.0
            else:
                transition_meta = TRANSITIONS.get(t_type)
                if not transition_meta:
                    bridge_ai.cleanup_work_dirs(ai_work_dirs)
                    return {"error": f"unsupported transition type reached renderer: {t_type}"}
                xfade_name = transition_meta["xfade"]
                D = float(t.get("duration", 0.5))
                # Safety clamp: transition can't exceed either clip
                D = _clamp(D, 0.04, max(0.04, min(running * 0.95, eff_dur[i] * 0.95)))
                offset = max(0.0, running - D)
                parts.append(
                    f"{prev_v}[v{i}]xfade=transition={xfade_name}:"
                    f"duration={D:.3f}:offset={offset:.3f}{lbl_v}"
                )
                parts.append(f"{prev_a}[a{i}]acrossfade=d={D:.3f}{lbl_a}")
            prev_v, prev_a = lbl_v, lbl_a
            running = running + eff_dur[i] - D
        total_duration = running

    if transparent_pad:
        parts.append(_background_source_chain(W, H, FPS, total_duration, output, "[bgv]"))
        parts.append(f"[bgv]{final_video_label}overlay=x=0:y=0:eof_action=pass[vout]")

    filter_complex = ";".join(parts)
    filter_args, filter_script_path, filter_warnings = _filter_complex_args(
        filter_complex, f"contiguous_{_cleanup_token}"
    )
    if filter_script_path is not None and _owned_filter_scripts is not None:
        _owned_filter_scripts.append(filter_script_path)

    encoder_args, thread_args, encoder_name, use_gpu, caps, cpu_fallback = \
        _encoder_config(output)

    def _mk(enc_args, thr_args):
        return [ffmpeg_cmd(), "-nostdin", "-y", "-hide_banner",
                *thr_args,
                *inputs,
                *filter_args,
                "-map", "[vout]", "-map", "[aout]",
                *enc_args,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                "-f", "mp4", str(out_path)]

    cmd = _mk(encoder_args, thread_args)
    render_perf, render_warnings = _render_performance_result(
        clips, output, filter_complex, cmd, filter_script_path
    )
    render_warnings = filter_warnings + render_warnings

    def _finish(result: dict) -> dict:
        try:
            if isinstance(result, dict) and not result.get("error"):
                if render_warnings:
                    result.setdefault("warnings", []).extend(render_warnings)
                result["render_performance"] = render_perf
            return result
        finally:
            _cleanup_filter_script(filter_script_path)
    accel = str(output.get("acceleration", "auto")).lower()
    thread_desc = f" threads={thread_args[1]}" if len(thread_args) >= 2 and thread_args[0] == "-threads" else ""
    log.info("render using encoder=%s%s (accel requested=%s, gpu available=%s)",
             encoder_name, thread_desc, accel, caps.get("has_gpu"))

    log.info("rendering %d clip(s) -> %s (%dx%d @ %dfps, fit=%s)",
             len(clips), filename, W, H, FPS, fit_mode)
    for i, c in enumerate(clips):
        vol_desc = "muted" if c.get("muted") else f"{float(c.get('volume', 1.0)):.2f}x"
        log.info("  clip[%d]: %s %dx%d start=%.2f end=%.2f eff=%.2fs audio=%s fit=%s vol=%s in=%s@%.2fs out=%s@%.2fs",
                 i, c["path"].rsplit("/", 1)[-1],
                 probed[i]["width"], probed[i]["height"],
                 eff_start[i], eff_end[i], eff_dur[i],
                 probed[i]["has_audio"], clip_fits[i], vol_desc,
                 clip_ins[i][0], clip_ins[i][1], clip_outs[i][0], clip_outs[i][1])
    if transitions:
        log.info("  transitions: %s",
                 ", ".join(f"{t.get('type','fade')}@{t.get('duration',0.5)}s" for t in transitions))
    log.info(
        "  render[%s] filter chars=%d sha256=%s excerpt=%s",
        render_perf["correlation_id"], render_perf["filter_complex_chars"],
        render_perf["filter_complex_sha256"][:16],
        bounded_diagnostic(filter_complex, max_chars=512),
    )
    log.info(
        "  render[%s] ffmpeg command chars=%d excerpt=%s",
        render_perf["correlation_id"], render_perf["ffmpeg_command_chars"],
        bounded_diagnostic(cmd, max_chars=1000),
    )
    t0 = time.perf_counter()

    out, err, rc = _run_render_cmd(
        cmd, timeout=_render_timeout_seconds(total_duration, len(clips)),
        total_seconds=total_duration,
        progress_callback=progress_callback, cancel_event=cancel_event,
        progress_lo=enc_lo)
    elapsed = time.perf_counter() - t0
    if rc == -2:
        bridge_ai.cleanup_work_dirs(ai_work_dirs)
        log.info("render canceled in %.1fs", elapsed)
        out_path.unlink(missing_ok=True)   # partial mp4 has no moov → unplayable
        return _finish({"error": "render canceled", "canceled": True})
    if rc != 0 and use_gpu and accel == "auto":
        # Retry on CPU BEFORE the AI-prepared inputs are cleaned up — an
        # auto-selected GPU encoder that fails at render time shouldn't sink
        # the whole render. (Audit L17)
        log.warning("GPU encoder %s failed (rc=%d) — retrying on CPU libx264",
                    encoder_name, rc)
        out_path.unlink(missing_ok=True)
        cmd = _mk(*cpu_fallback)
        t0 = time.perf_counter()
        out, err, rc = _run_render_cmd(
            cmd, timeout=_render_timeout_seconds(total_duration, len(clips)),
            total_seconds=total_duration,
            progress_callback=progress_callback, cancel_event=cancel_event,
            progress_lo=enc_lo)
        elapsed = time.perf_counter() - t0
        encoder_name = "libx264 (cpu fallback)"
        if rc == -2:
            bridge_ai.cleanup_work_dirs(ai_work_dirs)
            out_path.unlink(missing_ok=True)
            return _finish({"error": "render canceled", "canceled": True})
    bridge_ai.cleanup_work_dirs(ai_work_dirs)
    if rc != 0:
        # Retain a bounded tail with enough nearby FFmpeg context for diagnosis
        # without allowing one failed filter graph to dominate rotated logs.
        log.error(
            "render[%s] failed in %.1fs rc=%d stderr_tail=%s",
            render_perf["correlation_id"], elapsed, rc,
            bounded_diagnostic("\n".join(err.splitlines()[-12:]), max_chars=4000)
            if err else "(empty)",
        )
        tail = bounded_diagnostic("\n".join(err.splitlines()[-8:]), max_chars=2000) if err else ""
        out_path.unlink(missing_ok=True)   # partial/unplayable output
        return _finish({"error": f"ffmpeg rc={rc}\n{tail}"})

    if not out_path.exists():
        log.error("render finished rc=0 but no output file at %s", out_path)
        return _finish({"error": "ffmpeg produced no file"})

    size = out_path.stat().st_size
    log.info("render ok in %.1fs → %s (%s bytes)", elapsed, filename, size)
    result = _finish({
        "output": f"/exports/{filename}",
        "file": filename,
        "size": size,
        "artifact": {
            "path": f"/exports/{filename}",
            "ref": f"vme://exports/{filename}",
            "media_type": "video",
            "mime": "video/mp4",
            "duration": round(total_duration, 3) if total_duration else None,
            "dimensions": {
                "width": W,
                "height": H,
                "fps": FPS,
            },
            "metadata": {
                "filename": filename,
                "size_bytes": size,
                "quality": output.get("_quality_plan"),
            },
        },
        "quality": output.get("_quality_plan"),
    })
    if output.get("_render_atomic_token") is _RENDER_ATOMIC_TOKEN:
        result["_pending_render_manifest"] = copy.deepcopy(manifest)
        return result
    return _attach_render_manifest(result, manifest, out_path)


def _retarget_render_result(result: dict, final_path: Path) -> dict:
    """Make every public reference identify the atomically committed export."""
    committed_name = final_path.name
    result["output"] = f"/exports/{committed_name}"
    result["file"] = committed_name
    artifact = result.get("artifact")
    if isinstance(artifact, dict):
        artifact["path"] = f"/exports/{committed_name}"
        artifact["ref"] = f"vme://exports/{committed_name}"
        metadata = artifact.get("metadata")
        if isinstance(metadata, dict):
            metadata["filename"] = committed_name
    return result


def render_timeline(clips: list[dict], transitions: list[dict], output: dict,
                    intro: dict | None = None, outro: dict | None = None,
                    progress_callback=None, cancel_event=None,
                    transition_pairs: list[dict] | None = None) -> dict:
    """Render through one owner and atomically publish the completed export."""

    token = uuid.uuid4().hex[:16]
    owned_filter_scripts: list[Path] = []
    filename = _sanitize_filename(output.get("filename", ""))
    final_path = EXPORTS_DIR / filename
    work_path = final_path.with_name(f".{final_path.name}.{token}.part")
    missing = object()
    prior_preflight = output.get("_render_preflight", missing)
    prior_work = output.get("_render_work_path", missing)
    prior_token = output.get("_render_atomic_token", missing)
    preflight = (
        prior_preflight
        if isinstance(prior_preflight, dict)
        else bridge_render_contract.build_preflight(
            clips,
            output,
            transition_pairs=transition_pairs,
            legacy_transitions=transitions,
            intro=intro,
            outro=outro,
        )
    )
    if prior_preflight is missing:
        output["_render_preflight"] = preflight
    output["_render_work_path"] = str(work_path)
    output["_render_atomic_token"] = _RENDER_ATOMIC_TOKEN
    reservation_context: Any = contextlib.nullcontext()
    if (
        output.get("_render_storage_token") is not _RENDER_STORAGE_TOKEN
        and isinstance(preflight, dict)
        and preflight.get("ok")
    ):
        estimates = preflight.get("estimates") if isinstance(preflight.get("estimates"), dict) else {}
        temporary_bytes = max(0, int(estimates.get("temporary_bytes") or 0))
        seconds = max(0.1, float(estimates.get("timeline_seconds") or 0.1))
        width = max(16, int(output.get("width") or 1920))
        height = max(16, int(output.get("height") or 1080))
        fps = max(1, int(output.get("fps") or 30))
        output_bytes = max(
            32 * 1024 * 1024,
            int(width * height * fps * seconds * 0.03)
            + int(seconds * 32 * 1024)
            + 16 * 1024 * 1024,
        )
        reservation_context = bridge_storage.reserve_storage_many(
            (
                ("cache", CACHE_DIR / f"render_direct_{token}",
                 max(8 * 1024 * 1024, temporary_bytes) + 1024 * 1024),
                ("exports", final_path, output_bytes),
            ),
            owner=f"render-direct:{token}",
        )
    try:
        with reservation_context, bridge_storage.active_path_lease(
            f"render-export:{token}", (CACHE_DIR, final_path, work_path)
        ):
            result = _render_timeline_impl(
                clips,
                transitions,
                output,
                intro=intro,
                outro=outro,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
                transition_pairs=transition_pairs,
                _cleanup_token=token,
                _owned_filter_scripts=owned_filter_scripts,
            )
            if not isinstance(result, dict) or result.get("error"):
                return result
            if not work_path.is_file():
                return {"error": "renderer completed without its owned work output"}
            with work_path.open("rb+") as rendered:
                os.fsync(rendered.fileno())
            os.replace(work_path, final_path)
            # The render manager may make a requested filename unique by
            # appending its job id. Treat the atomically committed path as the
            # sole authority: an inner renderer result can otherwise retain
            # the unsuffixed request and hand callers a vme:// ref that 404s.
            _retarget_render_result(result, final_path)
            pending_manifest = result.pop("_pending_render_manifest", None)
            if isinstance(pending_manifest, dict):
                result = _attach_render_manifest(result, pending_manifest, final_path)
            else:
                result.setdefault("warnings", []).append(
                    "render completed without its deterministic manifest payload"
                )
            return result
    finally:
        try:
            work_path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("render: could not remove work output %s: %s", work_path, exc)
        for path in owned_filter_scripts:
            _cleanup_filter_script(path)
        quality = output.get("_quality_plan") if isinstance(output, dict) else None
        applied = quality.get("applied") if isinstance(quality, dict) else None
        work_dirs: list[Path] = []
        for row in applied if isinstance(applied, list) else []:
            if isinstance(row, dict) and row.get("path"):
                work_dirs.append(Path(str(row["path"])).parent)
        bridge_ai.cleanup_work_dirs(work_dirs)
        if prior_work is missing:
            output.pop("_render_work_path", None)
        else:
            output["_render_work_path"] = prior_work
        if prior_token is missing:
            output.pop("_render_atomic_token", None)
        else:
            output["_render_atomic_token"] = prior_token
        if prior_preflight is missing:
            output.pop("_render_preflight", None)
        else:
            output["_render_preflight"] = prior_preflight


@tool("video/render", "Render timeline into a single video")
def tool_render(params: dict) -> dict:
    # The dispatcher injects a private cancel_event so the deadline path can
    # terminate ffmpeg and free the executor worker on timeout instead of
    # leaking both for hours after the 504 (audit M3). Passing it also routes
    # _run_render_cmd through the cancelable Popen path.
    return render_timeline(
        params.get("clips") or [],
        params.get("transitions") or [],
        params.get("output") or {},
        intro=params.get("intro"),
        outro=params.get("outro"),
        transition_pairs=params.get("transition_pairs"),
        cancel_event=params.get("_cancel_event"),
    )


@tool("video/transitions", "List supported transitions grouped by category")
def tool_transitions(params: dict) -> dict:
    grouped: dict[str, list[str]] = {}
    for name, meta in TRANSITIONS.items():
        grouped.setdefault(meta["group"], []).append(name)
    for g in grouped:
        grouped[g].sort()
    return {
        "groups": grouped,
        "all": sorted(TRANSITIONS.keys()),
        "contract": bridge_render_contract.public_contract(),
        "contract_sha256": bridge_render_contract.contract_digest(),
    }
