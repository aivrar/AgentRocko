"""Bounded xAI Imagine and OpenAI GPT Image/Sora media jobs.

Provider credentials remain request-only. Completed assets are copied into the
normal project/cache storage surface and registered with the editor before a
job can report success.
"""
from __future__ import annotations

import base64
import copy
import math
import mimetypes
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import bridge_llm_credentials
import bridge_llm_settings
import bridge_openai_transport
import bridge_project
import bridge_storage
import bridge_tools
import bridge_xai_transport
from bridge_core import (
    CACHE_DIR,
    PROJECTS_DIR,
    list_refs,
    log,
    register_ref,
    resolve_ref,
    unregister_ref,
)
from bridge_reliability import AdmissionRejected, BoundedExecutor, bounded_payload, standardize_job_snapshot
from bridge_xai_transport import AiMediaError


PROVIDER_IDS = ("xai_api", "openai_api")
PROVIDER_ID = "xai_api"  # Backward-compatible alias for the original capability slice.
IMAGE_MODELS = ("grok-imagine-image-quality", "grok-imagine-image")
VIDEO_MODELS = ("grok-imagine-video", "grok-imagine-video-1.5")
OPENAI_IMAGE_MODELS = ("gpt-image-2", "gpt-image-1.5", "gpt-image-1", "gpt-image-1-mini")
OPENAI_VIDEO_MODELS = ("sora-2", "sora-2-pro")
VIDEO_ASPECT_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3")
IMAGE_ASPECT_RATIOS = VIDEO_ASPECT_RATIOS + (
    "2:1", "1:2", "19.5:9", "9:19.5", "20:9", "9:20", "auto",
)
IMAGE_RESOLUTIONS = ("1k", "2k")
VIDEO_RESOLUTIONS = ("480p", "720p")
OPENAI_IMAGE_SIZES = (
    "auto", "1024x1024", "1536x1024", "1024x1536", "2048x2048",
    "2048x1152", "3840x2160", "2160x3840",
)
OPENAI_IMAGE_QUALITIES = ("auto", "low", "medium", "high")
OPENAI_IMAGE_FORMATS = ("png", "jpeg", "webp")
OPENAI_VIDEO_SECONDS = (4, 8, 12, 16, 20)
OPENAI_SORA_2_SIZES = ("1280x720", "720x1280")
OPENAI_SORA_2_PRO_SIZES = OPENAI_SORA_2_SIZES + (
    "1792x1024", "1024x1792", "1920x1080", "1080x1920",
)
OPENAI_SORA_SHUTDOWN_DATE = "2026-09-24"
OPENAI_SORA_DEPRECATION_NOTICE = (
    "OpenAI has deprecated the Sora 2 models and Videos API."
)
IMAGE_MODES = ("generate", "edit")
VIDEO_MODES = ("generate", "image_to_video", "reference_to_video", "edit", "extend")
MAX_PROMPT_CHARS = 8_000
MAX_IMAGE_BYTES = 64 * 1024 * 1024
MAX_VIDEO_BYTES = 1024 * 1024 * 1024
MAX_SOURCE_REFS = 16
POLL_INTERVAL_SECONDS = 5.0
TERMINAL_STATES = {"succeeded", "failed", "cancelled", "timed-out"}

# Compatibility aliases are intentionally retained for the recovered phase-16
# offline smoke test and for small embedders that patched these call seams.
_request_json = bridge_xai_transport.request_json
_download_asset = bridge_xai_transport.download_asset
_xai_upload_file = bridge_xai_transport.upload_file
_xai_delete_file = bridge_xai_transport.delete_file
_openai_request_json = bridge_openai_transport.request_json
_openai_request_multipart = bridge_openai_transport.request_multipart
_openai_download_video = bridge_openai_transport.download_video

_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_CANCEL: dict[str, threading.Event] = {}
_FUTURES: dict[str, Any] = {}
_LATEST_JOB_ID = ""
_EXECUTOR = BoundedExecutor(f"ai-media-{id(_JOBS):x}", max_workers=2, max_queue=6)


def _xai_capabilities() -> dict[str, Any]:
    return {
        "id": "xai_api",
        "label": "xAI Imagine API",
        "requires_api_key": True,
        "billing_confirmation_required": True,
        "account_credit_policy": "linked_xai_account",
        "images": {
            "models": list(IMAGE_MODELS),
            "modes": list(IMAGE_MODES),
            "aspect_ratios": list(IMAGE_ASPECT_RATIOS),
            "resolutions": list(IMAGE_RESOLUTIONS),
            "qualities": [],
            "output_formats": ["provider_default"],
            "max_count": 4,
            "max_source_images": 3,
            "model_details": {
                model: {"modes": list(IMAGE_MODES), "resolutions": list(IMAGE_RESOLUTIONS)}
                for model in IMAGE_MODELS
            },
        },
        "videos": {
            "models": list(VIDEO_MODELS),
            "modes": list(VIDEO_MODES),
            "aspect_ratios": list(VIDEO_ASPECT_RATIOS),
            "resolutions": ["480p", "720p", "1080p"],
            "duration_seconds": {"min": 1, "max": 15},
            "duration_values": list(range(1, 16)),
            "max_reference_images": 7,
            "model_details": {
                "grok-imagine-video": {
                    "modes": list(VIDEO_MODES),
                    "resolutions": ["480p", "720p"],
                    "duration_values": list(range(1, 16)),
                },
                "grok-imagine-video-1.5": {
                    "modes": ["image_to_video"],
                    "resolutions": ["480p", "720p", "1080p"],
                    "duration_values": list(range(1, 16)),
                },
            },
            "asynchronous": True,
        },
    }


def _openai_capabilities() -> dict[str, Any]:
    deprecated_image_models = set(OPENAI_IMAGE_MODELS) - {"gpt-image-2"}
    image_details = {}
    for model in OPENAI_IMAGE_MODELS:
        detail: dict[str, Any] = {
            "modes": list(IMAGE_MODES),
            "resolutions": list(OPENAI_IMAGE_SIZES),
        }
        if model in deprecated_image_models:
            detail["lifecycle"] = {
                "state": "deprecated",
                "notice": "OpenAI lists this as a previous-generation image model; prefer gpt-image-2.",
            }
        image_details[model] = detail
    sora_lifecycle = {
        "state": "deprecated",
        "shutdown_date": OPENAI_SORA_SHUTDOWN_DATE,
        "notice": OPENAI_SORA_DEPRECATION_NOTICE,
    }
    return {
        "id": "openai_api",
        "label": "OpenAI GPT Image + Sora API",
        "requires_api_key": True,
        "billing_confirmation_required": True,
        "account_credit_policy": "openai_api_project",
        "images": {
            "models": list(OPENAI_IMAGE_MODELS),
            "modes": list(IMAGE_MODES),
            "aspect_ratios": ["auto"],
            "resolutions": list(OPENAI_IMAGE_SIZES),
            "qualities": list(OPENAI_IMAGE_QUALITIES),
            "output_formats": list(OPENAI_IMAGE_FORMATS),
            "max_count": 4,
            "max_source_images": 16,
            "model_details": image_details,
        },
        "videos": {
            "models": list(OPENAI_VIDEO_MODELS),
            "modes": ["generate", "image_to_video", "edit", "extend"],
            "aspect_ratios": [],
            "resolutions": list(OPENAI_SORA_2_PRO_SIZES),
            "duration_seconds": {"values": list(OPENAI_VIDEO_SECONDS)},
            "duration_values": list(OPENAI_VIDEO_SECONDS),
            "max_reference_images": 1,
            "native_audio": True,
            "lifecycle": copy.deepcopy(sora_lifecycle),
            "model_details": {
                "sora-2": {
                    "modes": ["generate", "image_to_video", "edit", "extend"],
                    "resolutions": list(OPENAI_SORA_2_SIZES),
                    "duration_values": list(OPENAI_VIDEO_SECONDS),
                    "lifecycle": copy.deepcopy(sora_lifecycle),
                },
                "sora-2-pro": {
                    "modes": ["generate", "image_to_video", "edit", "extend"],
                    "resolutions": list(OPENAI_SORA_2_PRO_SIZES),
                    "duration_values": list(OPENAI_VIDEO_SECONDS),
                    "lifecycle": copy.deepcopy(sora_lifecycle),
                },
            },
            "asynchronous": True,
        },
    }


def capabilities() -> dict[str, Any]:
    xai = _xai_capabilities()
    openai = _openai_capabilities()
    return {
        "schema": "vme.ai.media.capabilities",
        "version": 2,
        "providers": {"xai_api": xai, "openai_api": openai},
        "provider_order": ["xai_api", "openai_api"],
        # Version-1 compatibility fields expose the original xAI defaults.
        "provider": "xai_api",
        "requires_api_key": True,
        "billing_confirmation_required": True,
        "subscription_entitlement_is_api_credit": None,
        "account_credit_policy": "provider_account_dependent",
        "images": copy.deepcopy(xai["images"]),
        "videos": copy.deepcopy(xai["videos"]),
        "cancellation": {
            "local_job": True,
            "stops_polling_and_download": True,
            "provider_request": False,
            "billing_may_continue_after_submit": True,
        },
        "storage": {
            "cache_root": str((CACHE_DIR / "generated" / "ai").resolve()),
            "projects_root": str(Path(PROJECTS_DIR).resolve()),
            "mutable_paths_inside_data_dir": True,
        },
    }


def _safe_text(value: Any, default: str = "", limit: int = 1000) -> str:
    text = str(value if value is not None else default).strip()
    return (text or default)[:limit]


def _safe_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        parsed = default
    return max(lo, min(hi, parsed))


def _request_int(value: Any, default: int, field: str) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field} must be an integer")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{field} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be an integer") from exc


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(default)
    return parsed if math.isfinite(parsed) else float(default)


def _credential(profile: dict[str, Any], api_key: str | None) -> str:
    direct = _safe_text(api_key, "", 32_768)
    key = direct or bridge_llm_credentials.get_session_secret(profile.get("id"))
    if not key:
        ref = _safe_text(profile.get("credential_ref"), "", 96)
        if ref.lower().startswith("env:"):
            name = ref[4:].strip()
            if name and all(ch.isalnum() or ch == "_" for ch in name):
                key = _safe_text(os.environ.get(name), "", 32_768)
    return key if key and not any(ord(ch) <= 32 or ord(ch) == 127 for ch in key) else ""


def _asset_policy(body: dict[str, Any]) -> dict[str, Any]:
    if isinstance(body.get("asset_policy"), dict):
        source = {"asset_policy": body["asset_policy"]}
    else:
        project = body.get("project") if isinstance(body.get("project"), dict) else {}
        source = project.get("ai") if isinstance(project.get("ai"), dict) else {}
    return bridge_llm_settings.normalize_project_ai_v2(source).get("asset_policy") or {
        "save_generated_to_project": True, "directory": "media/ai",
    }


def _target_directory(body: dict[str, Any]) -> tuple[Path, str, dict[str, Any]]:
    policy = _asset_policy(body)
    project = body.get("project") if isinstance(body.get("project"), dict) else {}
    name = _safe_text(body.get("name") or project.get("name"), "", 160)
    if policy.get("save_generated_to_project", True) and name:
        root = bridge_project.project_dir_for_locator(name=name)
        directory = _safe_text(policy.get("directory"), "media/ai", 160).replace("\\", "/")
        parts = [part for part in directory.split("/") if part not in {"", ".", ".."}]
        target = (root / "/".join(parts)).resolve()
        target.relative_to(root.resolve())
        return target, "projects", policy
    target = (CACHE_DIR / "generated" / "ai").resolve()
    target.relative_to(Path(CACHE_DIR).resolve())
    return target, "cache", policy


def _safe_stem(prompt: str, job_id: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", prompt)[:6]
    stem = "-".join(words).lower()[:64] or "generated"
    return f"{stem}-{job_id[-8:]}"


def _unique_path(directory: Path, stem: str, suffix: str, index: int = 0) -> Path:
    base = f"{stem}-{index + 1}" if index else stem
    candidate = directory / f"{base}{suffix}"
    serial = 2
    while candidate.exists():
        candidate = directory / f"{base}-{serial}{suffix}"
        serial += 1
    return candidate


def _image_suffix(data: bytes, fallback: str = ".jpg") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    return fallback if fallback in {".png", ".jpg", ".webp"} else ".jpg"


def _content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    known = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".mp4": "video/mp4",
    }
    return known.get(suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _register_asset(
    path: Path,
    *,
    generated_by: str,
    provider: str = PROVIDER_ID,
    model: str,
    prompt: str,
    mode: str = "generate",
    remote_id: str = "",
) -> dict[str, Any]:
    info = bridge_tools.probe_video(str(path), timeout=60.0)
    if info.get("error"):
        raise AiMediaError(f"generated asset probe failed: {info['error']}")
    stat = path.stat()
    meta = {
        "filename": path.name,
        "size": stat.st_size,
        "duration": info.get("duration", 0.0),
        "width": info.get("width", 0),
        "height": info.get("height", 0),
        "codec": info.get("codec", ""),
        "audio_codec": info.get("audio_codec", ""),
        "fps": info.get("fps", 0.0),
        "has_audio": info.get("has_audio", False),
        "media_type": info.get("media_type", "video"),
        "source_size": info.get("source_size", stat.st_size),
        "source_mtime_ns": str(info.get("source_mtime_ns", stat.st_mtime_ns)),
        "generated": True,
        "generated_by": generated_by,
        "ai_provider": provider,
        "ai_model": model,
        "ai_mode": mode,
        "ai_prompt": prompt[:1000],
    }
    if remote_id:
        meta["ai_remote_id"] = remote_id
    ref = register_ref(str(path), meta)
    return dict(meta, ref=ref, path=str(path))


def _rollback_assets(items: list[dict[str, Any]], paths: list[Path]) -> None:
    for item in reversed(items):
        ref = _safe_text(item.get("ref"), "", 100)
        if ref:
            unregister_ref(ref)
    for path in reversed(paths):
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("AI media rollback could not remove %s: %s", path, exc)


def _public_job(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    public = {key: copy.deepcopy(value) for key, value in job.items() if not key.startswith("_")}
    public["lifecycle"] = standardize_job_snapshot(public)
    return bounded_payload(public, max_bytes=2 * 1024 * 1024)


def _reap_locked() -> None:
    terminal = [(job_id, job) for job_id, job in _JOBS.items() if job.get("state") in TERMINAL_STATES]
    terminal.sort(key=lambda row: float(row[1].get("finished_at") or 0.0))
    for job_id, _job in terminal[:-50]:
        _JOBS.pop(job_id, None)
        _CANCEL.pop(job_id, None)
        _FUTURES.pop(job_id, None)


def _set_job(job_id: str, **updates: Any) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job.update(updates)
        job["updated_at"] = time.time()
        if job.get("state") in TERMINAL_STATES:
            job["terminal"] = True
            job["finished_at"] = time.time()
            for key in ("_request", "_profile", "_api_key"):
                job.pop(key, None)
        _reap_locked()


def _forget_future(job_id: str) -> None:
    with _LOCK:
        _FUTURES.pop(job_id, None)


def get_job(job_id: str = "") -> dict[str, Any] | None:
    with _LOCK:
        _reap_locked()
        selected = job_id or _LATEST_JOB_ID
        return _public_job(_JOBS.get(selected))


def list_jobs() -> list[dict[str, Any]]:
    with _LOCK:
        _reap_locked()
        rows = sorted(_JOBS.values(), key=lambda job: float(job.get("created_at") or 0), reverse=True)
        return [_public_job(job) for job in rows if job]


def _source_kind(path: Path, metadata: dict[str, Any]) -> str:
    declared = _safe_text(metadata.get("media_type") or metadata.get("type"), "", 24).lower()
    if declared in {"image", "video"}:
        return declared
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        return "image"
    if path.suffix.lower() == ".mp4":
        return "video"
    return ""


def _resolve_sources(raw: Any) -> list[dict[str, Any]]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ValueError("source_refs must be an array of Media Library refs")
    refs = [_safe_text(value, "", 100) for value in raw[:MAX_SOURCE_REFS + 1]]
    if len(refs) > MAX_SOURCE_REFS:
        raise ValueError(f"source_refs accepts at most {MAX_SOURCE_REFS} items")
    if any(not ref or not ref.startswith("ref_") for ref in refs) or len(set(refs)) != len(refs):
        raise ValueError("source_refs must contain unique opaque Media Library refs")
    metadata_by_ref = {str(row.get("ref")): row for row in list_refs() if isinstance(row, dict)}
    sources: list[dict[str, Any]] = []
    for ref in refs:
        resolved = resolve_ref(ref)
        if not resolved:
            raise ValueError(f"source media is no longer registered: {ref}")
        path = Path(resolved).resolve()
        if not path.is_file():
            raise ValueError(f"source media file is missing: {ref}")
        metadata = copy.deepcopy(metadata_by_ref.get(ref) or {})
        kind = _source_kind(path, metadata)
        if not kind:
            raise ValueError(f"source media type is unsupported: {ref}")
        if kind == "image" and path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise ValueError(f"AI media sources support PNG, JPEG, and WebP images: {ref}")
        sources.append({
            "ref": ref,
            "path": str(path),
            "kind": kind,
            "size": path.stat().st_size,
            "width": _safe_int(metadata.get("width"), 0, 0, 100_000),
            "height": _safe_int(metadata.get("height"), 0, 0, 100_000),
            "duration": max(0.0, _safe_float(metadata.get("duration"), 0.0)),
            "ai_provider": _safe_text(metadata.get("ai_provider"), "", 40),
            "ai_remote_id": _safe_text(metadata.get("ai_remote_id"), "", 240),
        })
    return sources


def _require_source_kinds(sources: list[dict[str, Any]], kind: str, lo: int, hi: int) -> None:
    if not lo <= len(sources) <= hi:
        expected = str(lo) if lo == hi else f"{lo}-{hi}"
        raise ValueError(f"this mode requires {expected} {kind} Media Library source(s)")
    if any(source.get("kind") != kind for source in sources):
        raise ValueError(f"this mode accepts only {kind} Media Library sources")


def _validate_sources(provider: str, kind: str, mode: str, sources: list[dict[str, Any]],
                      resolution: str) -> None:
    if mode == "generate":
        if sources:
            raise ValueError("generate mode does not accept source_refs")
        return
    if kind == "image":
        _require_source_kinds(sources, "image", 1, 3 if provider == "xai_api" else 16)
    elif mode == "image_to_video":
        _require_source_kinds(sources, "image", 1, 1)
    elif mode == "reference_to_video":
        _require_source_kinds(sources, "image", 1, 7)
    elif mode in {"edit", "extend"}:
        _require_source_kinds(sources, "video", 1, 1)
        source = sources[0]
        if Path(source["path"]).suffix.lower() != ".mp4":
            raise ValueError("video editing and extension require an MP4 source")
        duration = float(source.get("duration") or 0.0)
        if provider == "xai_api" and mode == "edit" and duration > 8.7:
            raise ValueError("xAI video editing accepts source clips no longer than 8.7 seconds")
        if provider == "xai_api" and mode == "extend" and duration and not 2.0 <= duration <= 15.0:
            raise ValueError("xAI video extension requires a 2-15 second source clip")
    if provider == "xai_api" and any(int(source.get("size") or 0) > bridge_xai_transport.MAX_FILE_BYTES
                                     for source in sources):
        raise ValueError("xAI source files must each be no larger than 50 MB")
    if provider == "openai_api" and mode == "image_to_video" and sources:
        source = sources[0]
        width, height = int(source.get("width") or 0), int(source.get("height") or 0)
        if width and height and resolution != f"{width}x{height}":
            raise ValueError(
                f"OpenAI Sora input reference is {width}x{height}; choose that exact video size"
            )
    upload_sources = sources
    if provider == "openai_api" and mode in {"edit", "extend"} and sources:
        source = sources[0]
        if source.get("ai_provider") == "openai_api" and source.get("ai_remote_id"):
            upload_sources = []
    if provider == "openai_api" and sum(int(source.get("size") or 0) for source in upload_sources) > (
        bridge_openai_transport.MAX_MULTIPART_BYTES - (1024 * 1024)
    ):
        raise ValueError("OpenAI media sources exceed the combined multipart upload limit")


def _usage(job_id: str, raw: dict[str, Any]) -> None:
    usage = raw.get("usage")
    if isinstance(usage, dict):
        _set_job(job_id, provider_usage=bounded_payload(copy.deepcopy(usage), max_bytes=64 * 1024))


def _publish_image_response(
    job_id: str,
    request: dict[str, Any],
    raw: dict[str, Any],
    cancel_event: threading.Event,
    *,
    generated_by: str,
) -> list[dict[str, Any]]:
    rows = raw.get("data") if isinstance(raw.get("data"), list) else []
    if not rows:
        raise AiMediaError(f"{request['provider']} image response contained no images")
    _usage(job_id, raw)
    directory, category, policy = _target_directory(request)
    directory.mkdir(parents=True, exist_ok=True)
    stem = _safe_stem(request["prompt"], job_id)
    items: list[dict[str, Any]] = []
    paths: list[Path] = []
    fallback = ".jpg" if request.get("output_format") == "jpeg" else f".{request.get('output_format', 'png')}"
    try:
        reserved = MAX_IMAGE_BYTES * min(len(rows), request["count"])
        with bridge_storage.reserve_storage(category, directory, reserved, owner=job_id):
            for index, row in enumerate(rows[:request["count"]]):
                if cancel_event.is_set():
                    raise InterruptedError("AI media generation cancelled")
                if not isinstance(row, dict):
                    raise AiMediaError("image response contained an invalid item")
                encoded = _safe_text(row.get("b64_json"), "", (MAX_IMAGE_BYTES * 4 // 3) + 16_384)
                if encoded:
                    try:
                        data = base64.b64decode(encoded, validate=True)
                    except (ValueError, TypeError) as exc:
                        raise AiMediaError("image response contained invalid base64") from exc
                    if not data or len(data) > MAX_IMAGE_BYTES:
                        raise AiMediaError("generated image exceeded the size limit")
                    path = _unique_path(directory, stem, _image_suffix(data, fallback), index)
                    tmp = path.with_suffix(path.suffix + ".tmp")
                    try:
                        tmp.write_bytes(data)
                        os.replace(tmp, path)
                    finally:
                        tmp.unlink(missing_ok=True)
                elif row.get("url") and request["provider"] == "xai_api":
                    tmp = _unique_path(directory, stem, ".image.tmp", index)
                    try:
                        _download_asset(str(row["url"]), tmp, max_bytes=MAX_IMAGE_BYTES,
                                        cancel_event=cancel_event)
                        with tmp.open("rb") as handle:
                            path = _unique_path(directory, stem, _image_suffix(handle.read(16), fallback), index)
                        os.replace(tmp, path)
                    finally:
                        tmp.unlink(missing_ok=True)
                else:
                    raise AiMediaError("image response contained neither supported base64 data nor a URL")
                paths.append(path)
                items.append(_register_asset(
                    path, generated_by=generated_by, provider=request["provider"],
                    model=request["model"], prompt=request["prompt"], mode=request["mode"],
                ))
    except Exception:
        _rollback_assets(items, paths)
        raise
    _set_job(job_id, asset_policy=policy)
    return items


def _upload_xai_sources(request: dict[str, Any], key: str,
                        cancel_event: threading.Event) -> tuple[list[dict[str, str]], list[str]]:
    inputs: list[dict[str, str]] = []
    file_ids: list[str] = []
    try:
        for source in request.get("sources") or []:
            if cancel_event.is_set():
                raise InterruptedError("AI media generation cancelled before source upload")
            path = Path(source["path"])
            uploaded = _xai_upload_file(
                path, key, content_type=_content_type(path), expires_after=3600,
                timeout=request["request_timeout_seconds"],
            )
            file_id = _safe_text(uploaded.get("id"), "", 240)
            if not file_id or not all(ch.isalnum() or ch in "-_" for ch in file_id):
                raise AiMediaError("xAI Files API response omitted a valid file id")
            file_ids.append(file_id)
            inputs.append({"file_id": file_id})
    except Exception:
        _cleanup_xai_sources(file_ids, key)
        raise
    return inputs, file_ids


def _cleanup_xai_sources(file_ids: list[str], key: str) -> None:
    for file_id in reversed(file_ids):
        try:
            _xai_delete_file(file_id, key, timeout=30.0)
        except Exception as exc:
            safe = str(exc).replace(key, "***") if key else str(exc)
            log.warning("Could not delete temporary xAI input %s: %s", file_id, safe)


def _write_xai_images(job_id: str, request: dict[str, Any], key: str,
                      cancel_event: threading.Event) -> list[dict[str, Any]]:
    inputs: list[dict[str, str]] = []
    file_ids: list[str] = []
    try:
        if request["mode"] == "edit":
            inputs, file_ids = _upload_xai_sources(request, key, cancel_event)
        if cancel_event.is_set():
            raise InterruptedError("AI media generation cancelled before provider submission")
        payload: dict[str, Any] = {
            "model": request["model"], "prompt": request["prompt"], "n": request["count"],
            "aspect_ratio": request["aspect_ratio"], "resolution": request["resolution"],
            "response_format": "b64_json",
        }
        endpoint = "/images/generations"
        if request["mode"] == "edit":
            endpoint = "/images/edits"
            payload["image" if len(inputs) == 1 else "images"] = inputs[0] if len(inputs) == 1 else inputs
        raw = _request_json("POST", endpoint, key, body=payload,
                            timeout=request["request_timeout_seconds"])
        return _publish_image_response(
            job_id, request, raw, cancel_event,
            generated_by="xai_imagine_image_edit" if request["mode"] == "edit" else "xai_imagine_image",
        )
    finally:
        _cleanup_xai_sources(file_ids, key)


def _write_openai_images(job_id: str, request: dict[str, Any], key: str,
                         cancel_event: threading.Event) -> list[dict[str, Any]]:
    if cancel_event.is_set():
        raise InterruptedError("AI media generation cancelled before provider submission")
    fields = [
        ("model", request["model"]), ("prompt", request["prompt"]),
        ("n", request["count"]), ("size", request["resolution"]),
        ("quality", request["quality"]), ("output_format", request["output_format"]),
    ]
    if request["mode"] == "edit":
        files = [
            ("image[]", Path(source["path"]), _content_type(Path(source["path"])))
            for source in request["sources"]
        ]
        raw = _openai_request_multipart(
            "/images/edits", key, fields=fields, files=files,
            timeout=request["request_timeout_seconds"],
        )
    else:
        raw = _openai_request_json(
            "POST", "/images/generations", key, body={name: value for name, value in fields},
            timeout=request["request_timeout_seconds"],
        )
    return _publish_image_response(
        job_id, request, raw, cancel_event,
        generated_by="openai_gpt_image_edit" if request["mode"] == "edit" else "openai_gpt_image",
    )


def _write_image_assets(job_id: str, request: dict[str, Any], key: str,
                        cancel_event: threading.Event) -> list[dict[str, Any]]:
    if cancel_event.is_set():
        raise InterruptedError("AI media generation cancelled before provider submission")
    if request.get("provider", PROVIDER_ID) == "openai_api":
        return _write_openai_images(job_id, request, key, cancel_event)
    return _write_xai_images(job_id, request, key, cancel_event)


def _poll_xai_video(job_id: str, request_id: str, request: dict[str, Any], key: str,
                    cancel_event: threading.Event) -> dict[str, Any]:
    deadline = time.monotonic() + request["overall_timeout_seconds"]
    poll_failures = 0
    while time.monotonic() < deadline:
        if cancel_event.wait(POLL_INTERVAL_SECONDS):
            raise InterruptedError("AI media generation cancelled")
        try:
            completed = _request_json(
                "GET", f"/videos/{request_id}", key,
                timeout=request["request_timeout_seconds"],
            )
        except AiMediaError as exc:
            if not exc.retryable:
                raise
            poll_failures += 1
            _set_job(job_id, message=f"Temporary xAI polling failure; retrying ({poll_failures})")
            if cancel_event.wait(min(30.0, POLL_INTERVAL_SECONDS * (2 ** min(poll_failures, 5)))):
                raise InterruptedError("AI media generation cancelled") from exc
            continue
        poll_failures = 0
        state = _safe_text(completed.get("status"), "pending", 40).lower()
        progress_value = completed.get("progress")
        if isinstance(progress_value, (int, float)):
            _set_job(job_id, progress=min(0.75, 0.2 + (float(progress_value) / 100.0 * 0.55)))
        if state == "done":
            return completed
        if state in {"failed", "expired"}:
            raise AiMediaError(f"xAI video generation {state}")
    raise TimeoutError("xAI video generation exceeded the configured timeout")


def _write_xai_video(job_id: str, request: dict[str, Any], key: str,
                     cancel_event: threading.Event) -> list[dict[str, Any]]:
    inputs: list[dict[str, str]] = []
    file_ids: list[str] = []
    try:
        if request["sources"]:
            inputs, file_ids = _upload_xai_sources(request, key, cancel_event)
        if cancel_event.is_set():
            raise InterruptedError("AI media generation cancelled before provider submission")
        payload: dict[str, Any] = {"model": request["model"], "prompt": request["prompt"]}
        mode = request["mode"]
        endpoint = "/videos/generations"
        if mode in {"generate", "image_to_video", "reference_to_video"}:
            payload.update({
                "duration": request["duration"], "aspect_ratio": request["aspect_ratio"],
                "resolution": request["resolution"],
            })
        if mode == "image_to_video":
            payload["image"] = inputs[0]
        elif mode == "reference_to_video":
            payload["reference_images"] = inputs
        elif mode == "edit":
            endpoint = "/videos/edits"
            payload["video"] = inputs[0]
        elif mode == "extend":
            endpoint = "/videos/extensions"
            payload["video"] = inputs[0]
            payload["duration"] = request["duration"]
        created = _request_json(
            "POST", endpoint, key, body=payload, timeout=request["request_timeout_seconds"],
        )
        request_id = _safe_text(created.get("request_id"), "", 200)
        if not request_id or not all(ch.isalnum() or ch in "-_" for ch in request_id):
            raise AiMediaError("xAI video response omitted a valid request_id")
        _set_job(job_id, state="polling", progress=0.2, remote_request_id=request_id)
        completed = _poll_xai_video(job_id, request_id, request, key, cancel_event)
        _usage(job_id, completed)
        video = completed.get("video") if isinstance(completed.get("video"), dict) else {}
        url = _safe_text(video.get("url"), "", 4000)
        if not url:
            raise AiMediaError("completed xAI video response omitted its temporary URL")
        directory, category, policy = _target_directory(request)
        directory.mkdir(parents=True, exist_ok=True)
        path = _unique_path(directory, _safe_stem(request["prompt"], job_id), ".mp4")
        tmp = path.with_suffix(".mp4.tmp")
        _set_job(job_id, state="downloading", progress=0.8)
        try:
            with bridge_storage.reserve_storage(category, directory, MAX_VIDEO_BYTES, owner=job_id):
                _download_asset(url, tmp, max_bytes=MAX_VIDEO_BYTES, cancel_event=cancel_event)
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        if cancel_event.is_set():
            path.unlink(missing_ok=True)
            raise InterruptedError("AI media generation cancelled")
        _set_job(job_id, asset_policy=policy)
        try:
            return [_register_asset(
                path, generated_by=f"xai_imagine_video_{mode}", provider="xai_api",
                model=request["model"], prompt=request["prompt"], mode=mode,
            )]
        except Exception:
            path.unlink(missing_ok=True)
            raise
    finally:
        # Keep temporary inputs alive until asynchronous generation finishes.
        _cleanup_xai_sources(file_ids, key)


def _openai_video_submission(request: dict[str, Any], key: str) -> dict[str, Any]:
    mode = request["mode"]
    fields: list[tuple[str, Any]] = [("prompt", request["prompt"])]
    files: list[tuple[str, Path, str]] = []
    endpoint = "/videos"
    if mode in {"generate", "image_to_video"}:
        fields.extend([
            ("model", request["model"]), ("size", request["resolution"]),
            ("seconds", str(request["duration"])),
        ])
        if mode == "image_to_video":
            source_path = Path(request["sources"][0]["path"])
            files.append(("input_reference", source_path, _content_type(source_path)))
    elif mode in {"edit", "extend"}:
        endpoint = "/videos/edits" if mode == "edit" else "/videos/extensions"
        source = request["sources"][0]
        remote_id = source.get("ai_remote_id") if source.get("ai_provider") == "openai_api" else ""
        if remote_id:
            body: dict[str, Any] = {"video": {"id": remote_id}, "prompt": request["prompt"]}
            if mode == "extend":
                body["seconds"] = str(request["duration"])
            return _openai_request_json(
                "POST", endpoint, key, body=body, timeout=request["request_timeout_seconds"],
            )
        source_path = Path(source["path"])
        if mode == "edit":
            # Uploaded-video edits require an explicit model. Extensions infer
            # their model from the source and do not accept a model field.
            fields.append(("model", request["model"]))
        if mode == "extend":
            fields.append(("seconds", str(request["duration"])))
        files.append(("video", source_path, "video/mp4"))
    if files:
        return _openai_request_multipart(
            endpoint, key, fields=fields, files=files,
            timeout=request["request_timeout_seconds"],
        )
    return _openai_request_json(
        "POST", endpoint, key, body={name: value for name, value in fields},
        timeout=request["request_timeout_seconds"],
    )


def _poll_openai_video(job_id: str, created: dict[str, Any], request: dict[str, Any], key: str,
                       cancel_event: threading.Event) -> tuple[str, dict[str, Any]]:
    video_id = _safe_text(created.get("id"), "", 240)
    if not video_id or not all(ch.isalnum() or ch in "-_" for ch in video_id):
        raise AiMediaError("OpenAI video response omitted a valid video id")
    _set_job(job_id, state="polling", progress=0.2, remote_request_id=video_id)
    deadline = time.monotonic() + request["overall_timeout_seconds"]
    current = created
    failures = 0
    while time.monotonic() < deadline:
        state = _safe_text(current.get("status"), "queued", 40).lower()
        progress_value = current.get("progress")
        if isinstance(progress_value, (int, float)):
            _set_job(job_id, progress=min(0.78, 0.2 + (float(progress_value) / 100.0 * 0.58)))
        if state == "completed":
            return video_id, current
        if state in {"failed", "cancelled", "expired"}:
            error = current.get("error") if isinstance(current.get("error"), dict) else {}
            detail = _safe_text(error.get("message"), "", 1000)
            raise AiMediaError(f"OpenAI video generation {state}{': ' + detail if detail else ''}")
        if cancel_event.wait(POLL_INTERVAL_SECONDS):
            raise InterruptedError("AI media generation cancelled")
        try:
            current = _openai_request_json(
                "GET", f"/videos/{video_id}", key,
                timeout=request["request_timeout_seconds"],
            )
            failures = 0
        except AiMediaError as exc:
            if not exc.retryable:
                raise
            failures += 1
            _set_job(job_id, message=f"Temporary OpenAI polling failure; retrying ({failures})")
            if cancel_event.wait(min(30.0, POLL_INTERVAL_SECONDS * (2 ** min(failures, 5)))):
                raise InterruptedError("AI media generation cancelled") from exc
    raise TimeoutError("OpenAI video generation exceeded the configured timeout")


def _write_openai_video(job_id: str, request: dict[str, Any], key: str,
                        cancel_event: threading.Event) -> list[dict[str, Any]]:
    if cancel_event.is_set():
        raise InterruptedError("AI media generation cancelled before provider submission")
    created = _openai_video_submission(request, key)
    video_id, completed = _poll_openai_video(job_id, created, request, key, cancel_event)
    _usage(job_id, completed)
    directory, category, policy = _target_directory(request)
    directory.mkdir(parents=True, exist_ok=True)
    path = _unique_path(directory, _safe_stem(request["prompt"], job_id), ".mp4")
    tmp = path.with_suffix(".mp4.tmp")
    _set_job(job_id, state="downloading", progress=0.82)
    try:
        with bridge_storage.reserve_storage(category, directory, MAX_VIDEO_BYTES, owner=job_id):
            _openai_download_video(
                video_id, tmp, key, max_bytes=MAX_VIDEO_BYTES, cancel_event=cancel_event,
            )
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    if cancel_event.is_set():
        path.unlink(missing_ok=True)
        raise InterruptedError("AI media generation cancelled")
    _set_job(job_id, asset_policy=policy)
    try:
        return [_register_asset(
            path, generated_by=f"openai_sora_video_{request['mode']}", provider="openai_api",
            model=request["model"], prompt=request["prompt"], mode=request["mode"],
            remote_id=video_id,
        )]
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _write_video_asset(job_id: str, request: dict[str, Any], key: str,
                       cancel_event: threading.Event) -> list[dict[str, Any]]:
    if cancel_event.is_set():
        raise InterruptedError("AI media generation cancelled before provider submission")
    if request.get("provider", PROVIDER_ID) == "openai_api":
        return _write_openai_video(job_id, request, key, cancel_event)
    return _write_xai_video(job_id, request, key, cancel_event)


def _run_job(job_id: str) -> None:
    with _LOCK:
        job = _JOBS[job_id]
        request = copy.deepcopy(job["_request"])
        profile = copy.deepcopy(job["_profile"])
        api_key = job.pop("_api_key", "") or ""
        cancel_event = _CANCEL[job_id]
    if cancel_event.is_set():
        _set_job(job_id, state="cancelled", error="AI media generation cancelled before provider submission")
        return
    _set_job(job_id, state="running", progress=0.05)
    key = _credential(profile, api_key)
    if not key:
        _set_job(job_id, state="failed", error=f"{request['provider']} API key is required")
        return
    try:
        if request["kind"] == "image":
            items = _write_image_assets(job_id, request, key, cancel_event)
        else:
            items = _write_video_asset(job_id, request, key, cancel_event)
        _set_job(
            job_id, state="succeeded", progress=1.0, items=items,
            message=f"Created {len(items)} {request['kind']} asset(s) and registered them with the Media Library",
        )
    except InterruptedError as exc:
        _set_job(job_id, state="cancelled", error=str(exc))
    except TimeoutError as exc:
        _set_job(job_id, state="timed-out", error=str(exc))
    except Exception as exc:
        safe = str(exc).replace(key, "***") if key else str(exc)
        log.warning(
            "AI media job failed id=%s provider=%s kind=%s mode=%s error=%s",
            job_id, request["provider"], request["kind"], request["mode"], safe,
        )
        _set_job(job_id, state="failed", error=safe[:2000])
    finally:
        with _LOCK:
            if job_id in _JOBS:
                _JOBS[job_id].pop("_api_key", None)


def _normalize_request(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
    profile = bridge_llm_settings.normalize_profile(body.get("profile"))
    provider = _safe_text(profile.get("provider"), "", 40)
    if provider not in PROVIDER_IDS:
        raise ValueError("AI media requires an xai_api or openai_api connection")
    if body.get("confirm_paid_api") is not True:
        raise ValueError("confirm_paid_api=true is required because provider API usage can consume credits or incur overage")
    raw_prompt = body.get("prompt")
    if not isinstance(raw_prompt, str):
        raise ValueError("prompt must be a string")
    prompt = raw_prompt.strip()
    if not prompt:
        raise ValueError("prompt is required")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"prompt must be no longer than {MAX_PROMPT_CHARS} characters")
    kind = _safe_text(body.get("kind"), "image", 20).lower()
    if kind not in {"image", "video"}:
        raise ValueError("kind must be image or video")
    aliases = {"text_to_video": "generate", "image_edit": "edit", "video_edit": "edit", "extension": "extend"}
    mode = aliases.get(_safe_text(body.get("mode"), "generate", 40).lower(),
                       _safe_text(body.get("mode"), "generate", 40).lower())
    provider_caps = _xai_capabilities() if provider == "xai_api" else _openai_capabilities()
    kind_caps = provider_caps["images" if kind == "image" else "videos"]
    if mode not in kind_caps["modes"]:
        raise ValueError(f"{provider} does not support {kind} mode {mode}")
    defaults = (
        IMAGE_MODELS[0] if provider == "xai_api" and kind == "image"
        else VIDEO_MODELS[0] if provider == "xai_api"
        else OPENAI_IMAGE_MODELS[0] if kind == "image"
        else OPENAI_VIDEO_MODELS[0]
    )
    model = _safe_text(body.get("model"), defaults, 160)
    if model not in kind_caps["models"]:
        raise ValueError(f"unsupported {provider} {kind} model")
    details = kind_caps.get("model_details", {}).get(model) or {}
    if mode not in (details.get("modes") or kind_caps["modes"]):
        raise ValueError(f"{model} does not support {mode} mode")

    if kind == "image" and provider == "xai_api":
        aspect = _safe_text(body.get("aspect_ratio"), "16:9", 20)
        resolution = _safe_text(body.get("resolution"), "1k", 24).lower()
        quality, output_format = "provider_default", "png"
    elif kind == "image":
        aspect = "auto"
        resolution = _safe_text(body.get("resolution"), "1024x1024", 24).lower()
        quality = _safe_text(body.get("quality"), "auto", 20).lower()
        output_format = _safe_text(body.get("output_format"), "png", 20).lower()
        if quality not in OPENAI_IMAGE_QUALITIES:
            raise ValueError("unsupported OpenAI image quality")
        if output_format not in OPENAI_IMAGE_FORMATS:
            raise ValueError("unsupported OpenAI image output format")
    elif provider == "xai_api":
        aspect = _safe_text(body.get("aspect_ratio"), "16:9", 20)
        resolution = _safe_text(body.get("resolution"), "720p", 24).lower()
        quality, output_format = "provider_default", "mp4"
    else:
        aspect = "size_defined"
        resolution = _safe_text(body.get("resolution"), "1280x720", 24).lower()
        quality, output_format = "provider_default", "mp4"

    allowed_resolutions = details.get("resolutions") or kind_caps.get("resolutions") or []
    if resolution not in allowed_resolutions:
        raise ValueError(f"unsupported {model} {kind} resolution/size")
    allowed_aspects = kind_caps.get("aspect_ratios") or []
    if allowed_aspects and aspect not in allowed_aspects:
        raise ValueError("unsupported aspect ratio")

    duration = 5
    if kind == "video":
        raw_duration = _request_int(
            body.get("duration"), 8 if provider == "openai_api" else 5, "duration",
        )
        if provider == "openai_api":
            if raw_duration not in OPENAI_VIDEO_SECONDS:
                raise ValueError("OpenAI Sora duration must be 4, 8, 12, 16, or 20 seconds")
            duration = raw_duration
        elif mode == "extend":
            if not 2 <= raw_duration <= 10:
                raise ValueError("xAI video extension duration must be 2-10 seconds")
            duration = raw_duration
        elif mode == "reference_to_video":
            if not 1 <= raw_duration <= 10:
                raise ValueError("xAI reference-to-video duration must be 1-10 seconds")
            duration = raw_duration
        else:
            if not 1 <= raw_duration <= 15:
                raise ValueError("xAI video duration must be 1-15 seconds")
            duration = raw_duration
    count = _request_int(body.get("count"), 1, "count") if kind == "image" else 1
    if kind == "image" and not 1 <= count <= 4:
        raise ValueError("image count must be 1-4")
    sources = _resolve_sources(body.get("source_refs"))
    _validate_sources(provider, kind, mode, sources, resolution)
    request = {
        "provider": provider,
        "kind": kind,
        "mode": mode,
        "model": model,
        "prompt": prompt,
        "aspect_ratio": aspect,
        "resolution": resolution,
        "quality": quality,
        "output_format": output_format,
        "count": count,
        "duration": duration,
        "sources": sources,
        "source_refs": [source["ref"] for source in sources],
        "request_timeout_seconds": min(180, _safe_int(profile.get("timeout_seconds"), 120, 5, 900)),
        "overall_timeout_seconds": _safe_int(body.get("overall_timeout_seconds"), 1200, 60, 3600),
        "project": copy.deepcopy(body.get("project")) if isinstance(body.get("project"), dict) else {},
        "name": _safe_text(body.get("name"), "", 160),
        "asset_policy": copy.deepcopy(body.get("asset_policy")) if isinstance(body.get("asset_policy"), dict) else None,
    }
    credential_profile = {
        "id": profile.get("id"), "provider": provider,
        "credential_ref": profile.get("credential_ref"),
    }
    return request, credential_profile, _safe_text(body.get("api_key"), "", 32_768)


def submit_generation(body: dict[str, Any]) -> dict[str, Any]:
    global _LATEST_JOB_ID
    request, profile, api_key = _normalize_request(body if isinstance(body, dict) else {})
    if not _credential(profile, api_key):
        raise ValueError(f"{request['provider']} API key is required before starting a billable media request")
    job_id = "ai_media_" + uuid.uuid4().hex[:16]
    now = time.time()
    job = {
        "id": job_id,
        "state": "queued",
        "terminal": False,
        "provider": request["provider"],
        "kind": request["kind"],
        "mode": request["mode"],
        "model": request["model"],
        "prompt": request["prompt"][:1000],
        "source_refs": request["source_refs"],
        "progress": 0.0,
        "created_at": now,
        "updated_at": now,
        "finished_at": None,
        "error": "",
        "message": "",
        "items": [],
        "remote_request_id": "",
        "billing_confirmed": True,
        "_request": request,
        "_profile": profile,
        "_api_key": api_key,
    }
    with _LOCK:
        _JOBS[job_id] = job
        _CANCEL[job_id] = threading.Event()
        _LATEST_JOB_ID = job_id
    try:
        future = _EXECUTOR.submit(_run_job, job_id, owner=f"ai-media:{job_id}")
    except AdmissionRejected as exc:
        _set_job(job_id, state="failed", error=str(exc))
        return {
            "ok": False, "status": exc.status, "error": str(exc),
            "retry_after": exc.retry_after, "job": get_job(job_id),
        }
    with _LOCK:
        _FUTURES[job_id] = future
    future.add_done_callback(lambda _future: _forget_future(job_id))
    return {"ok": True, "job": _public_job(job)}


def cancel_job(job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(str(job_id))
        event = _CANCEL.get(str(job_id))
        if not job:
            return None
        if job.get("state") in TERMINAL_STATES:
            return _public_job(job)
        if event:
            event.set()
        job.pop("_api_key", None)
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
        return _public_job(job)


def metrics() -> dict[str, Any]:
    with _LOCK:
        active = sum(1 for job in _JOBS.values() if job.get("state") not in TERMINAL_STATES)
    return {"active": active, "history": len(_JOBS), "executor": _EXECUTOR.metrics()}


def shutdown_jobs(timeout: float = 3.0) -> dict[str, Any]:
    del timeout
    with _LOCK:
        for event in _CANCEL.values():
            event.set()
        for job in _JOBS.values():
            job.pop("_api_key", None)
    _EXECUTOR.shutdown(wait=True, cancel_futures=True)
    return {"ok": True, "metrics": metrics()}
