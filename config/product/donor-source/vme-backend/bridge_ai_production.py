"""Bounded full-video production coordinator.

One job can use a saved AI connection to direct a strict multi-shot plan, route
shot assets through the existing xAI/OpenAI media service, assemble a native
editable VME project, generate local score/sound-design, and optionally render
the result. Paid API work remains behind the existing explicit confirmation
gate and successful assets survive partial failures for resume.
"""
from __future__ import annotations

import copy
import hashlib
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import bridge_ai_media
import bridge_llm_providers
import bridge_llm_settings
import bridge_project
import bridge_tools
import bridge_tts_providers
from bridge_core import DATA_DIR, EXPORTS_DIR, SCRIPT_DIR, log, register_ref, resolve_ref
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    atomic_write_json,
    bounded_payload,
    redact_text,
    run_process,
    standardize_job_snapshot,
)


PRODUCTION_SCHEMA = "vme.ai.full-video-plan.v1"
PRODUCTION_RECORD_SCHEMA = "vme.ai.full-video-production.v1"
STRATEGIES = frozenset({
    "plan-only", "existing-media", "still-motion", "video-first", "image-to-video",
})
RENDER_QUALITIES = frozenset({"fast", "hq", "auto"})
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled", "timed-out"})
MAX_BRIEF_CHARS = 16_000
MAX_SHOTS = 12
MIN_SHOTS = 3
_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_FUTURES: dict[str, Any] = {}
_CANCEL: dict[str, threading.Event] = {}
_LATEST_JOB_ID = ""
_EXECUTOR = BoundedExecutor(
    f"ai-production-{id(_JOBS):x}",
    max_workers=1,
    max_queue=2,
)


PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "summary", "mood", "soundtrack_style", "shots"],
    "properties": {
        "title": {"type": "string", "maxLength": 160},
        "summary": {"type": "string", "maxLength": 1200},
        "mood": {"type": "string", "maxLength": 120},
        "soundtrack_style": {
            "type": "string",
            "enum": ["cinematic_ambient", "dark_trailer", "synthwave", "drone", "chiptune"],
        },
        "shots": {
            "type": "array",
            "minItems": MIN_SHOTS,
            "maxItems": MAX_SHOTS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "id", "duration", "prompt", "caption", "narration",
                    "transition", "motion", "look",
                ],
                "properties": {
                    "id": {"type": "string", "maxLength": 64},
                    "duration": {"type": "number", "minimum": 1, "maximum": 20},
                    "prompt": {"type": "string", "maxLength": 4000},
                    "caption": {"type": "string", "maxLength": 240},
                    "narration": {"type": "string", "maxLength": 600},
                    "transition": {
                        "type": "string",
                        "enum": ["cut", "fade", "dissolve", "smoothleft", "smoothright", "zoomin"],
                    },
                    "motion": {
                        "type": "string",
                        "enum": ["static", "push_in", "push_out", "pan_left", "pan_right"],
                    },
                    "look": {
                        "type": "string",
                        "enum": ["clean", "cinematic", "noir", "dreamy", "vintage"],
                    },
                },
            },
        },
    },
}


def _safe_text(value: Any, default: str = "", limit: int = 1000) -> str:
    text = str(value if value is not None else default).strip()
    return (text or default)[:limit]


def _safe_error(value: Any, default: str = "", limit: int = 1000) -> str:
    text = _safe_text(value, default, max(limit * 2, 64))
    return redact_text(text, max_chars=limit)


def _safe_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError, OverflowError):
        parsed = default
    return max(lo, min(hi, parsed))


def _safe_float(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        parsed = default
    if not math.isfinite(parsed):
        parsed = default
    return max(lo, min(hi, parsed))


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _require_e_local(path: Path, label: str) -> Path:
    resolved = path.resolve()
    allowed = (Path(SCRIPT_DIR).resolve(), Path(DATA_DIR).resolve())
    if not any(_inside(resolved, root) for root in allowed):
        raise ValueError(f"{label} must stay inside the E-local app or data directory")
    if os.name == "nt" and resolved.drive.casefold() != Path(DATA_DIR).resolve().drive.casefold():
        raise ValueError(f"{label} must stay on the portable data drive")
    return resolved


def _slug(value: Any, fallback: str = "video") -> str:
    words = re.findall(r"[A-Za-z0-9]+", str(value or "").lower())
    return "-".join(words)[:80] or fallback


def _profile_summary(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": _safe_text(profile.get("id"), "", 160),
        "name": _safe_text(profile.get("name"), "", 160),
        "provider": _safe_text(profile.get("provider"), "", 80),
        "model": _safe_text(profile.get("model"), "", 160),
        "credential_ref": _safe_text(profile.get("credential_ref"), "", 96),
    }


def _public_job(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    public = {key: copy.deepcopy(value) for key, value in job.items() if not key.startswith("_")}
    public["lifecycle"] = standardize_job_snapshot(public)
    return bounded_payload(public, max_bytes=4 * 1024 * 1024)


def _reap_locked() -> None:
    terminal = [
        (job_id, job) for job_id, job in _JOBS.items() if job.get("state") in TERMINAL_STATES
    ]
    terminal.sort(key=lambda row: float(row[1].get("finished_at") or 0.0))
    for job_id, _job in terminal[:-30]:
        _JOBS.pop(job_id, None)
        _FUTURES.pop(job_id, None)
        _CANCEL.pop(job_id, None)


def _set_job(job_id: str, **updates: Any) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        for key, value in updates.items():
            job[key] = bounded_payload(
                value,
                max_bytes=3 * 1024 * 1024 if key in {"plan", "shots", "result"} else 256 * 1024,
            )
        job["updated_at"] = time.time()
        if job.get("state") in TERMINAL_STATES:
            job["terminal"] = True
            job["finished_at"] = time.time()
            job.pop("_director_api_key", None)
            job.pop("_media_api_key", None)
        _reap_locked()


def get_job(job_id: str = "") -> dict[str, Any] | None:
    with _LOCK:
        _reap_locked()
        return _public_job(_JOBS.get(job_id or _LATEST_JOB_ID))


def list_jobs(*, limit: int = 30) -> list[dict[str, Any]]:
    with _LOCK:
        _reap_locked()
        rows = sorted(_JOBS.values(), key=lambda item: float(item.get("created_at") or 0), reverse=True)
        return [_public_job(item) for item in rows[:max(1, min(100, int(limit or 30)))] if item]


def _default_plan(brief: str, title: str, shot_count: int, duration: float) -> dict[str, Any]:
    motions = ["push_in", "pan_left", "push_out", "pan_right", "push_in", "static"]
    transitions = ["dissolve", "smoothleft", "fade", "smoothright", "dissolve", "cut"]
    per_shot = duration / shot_count
    shots = []
    phases = [
        "an arresting wide establishing image",
        "a close detail revealing texture and stakes",
        "a dynamic side angle with strong foreground parallax",
        "a dramatic turning point at peak visual intensity",
        "a resolving hero image with a memorable silhouette",
        "a clean final image that leaves space for the closing title",
    ]
    for index in range(shot_count):
        phase = phases[index % len(phases)]
        shots.append({
            "id": f"shot-{index + 1:02d}",
            "duration": round(per_shot, 3),
            "prompt": (
                f"{phase}. Creative brief: {brief}. Consistent subjects and world across shots, "
                "cinematic lighting, physically coherent detail, premium film composition, no text, "
                "no logos, no watermark."
            )[:4000],
            "caption": "" if index not in {0, shot_count - 1} else (title if index == 0 else "MADE WITH AI + VME"),
            "narration": "",
            "transition": "cut" if index == 0 else transitions[index % len(transitions)],
            "motion": motions[index % len(motions)],
            "look": "cinematic",
        })
    return {
        "title": title,
        "summary": brief[:1200],
        "mood": "cinematic",
        "soundtrack_style": "dark_trailer",
        "shots": shots,
    }


def _normalize_plan(raw: Any, *, title: str, shot_count: int, duration: float, brief: str) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else _default_plan(brief, title, shot_count, duration)
    normalized_title = _safe_text(source.get("title"), title, 160)
    style = _safe_text(source.get("soundtrack_style"), "dark_trailer", 40)
    if style not in {"cinematic_ambient", "dark_trailer", "synthwave", "drone", "chiptune"}:
        style = "dark_trailer"
    rows = source.get("shots") if isinstance(source.get("shots"), list) else []
    if len(rows) < MIN_SHOTS:
        rows = _default_plan(brief, normalized_title, shot_count, duration)["shots"]
    rows = list(rows[:shot_count])
    if len(rows) < shot_count:
        defaults = _default_plan(brief, normalized_title, shot_count, duration)["shots"]
        rows.extend(defaults[len(rows):shot_count])
    transitions = {"cut", "fade", "dissolve", "smoothleft", "smoothright", "zoomin"}
    motions = {"static", "push_in", "push_out", "pan_left", "pan_right"}
    looks = {"clean", "cinematic", "noir", "dreamy", "vintage"}
    shots: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        item = row if isinstance(row, dict) else {}
        shot_id = _slug(item.get("id"), f"shot-{index + 1:02d}")[:64]
        if shot_id in seen:
            shot_id = f"{shot_id[:54]}-{index + 1:02d}"
        seen.add(shot_id)
        prompt = _safe_text(item.get("prompt"), "", 4000)
        if not prompt:
            prompt = f"Cinematic shot {index + 1}. Creative brief: {brief}. No text, logo, or watermark."
        transition = _safe_text(item.get("transition"), "cut" if index == 0 else "dissolve", 30).lower()
        motion = _safe_text(item.get("motion"), "push_in", 30).lower()
        look = _safe_text(item.get("look"), "cinematic", 30).lower()
        shots.append({
            "id": shot_id,
            "duration": _safe_float(item.get("duration"), duration / len(rows), 1.0, 20.0),
            "prompt": prompt,
            "caption": _safe_text(item.get("caption"), "", 240),
            "narration": _safe_text(item.get("narration"), "", 600),
            "transition": transition if transition in transitions else ("cut" if index == 0 else "dissolve"),
            "motion": motion if motion in motions else "push_in",
            "look": look if look in looks else "cinematic",
        })
    # Preserve the requested running time while retaining the director's pacing
    # as weights and respecting the 1..20 second per-shot provider envelope.
    remaining = duration
    remaining_weight = sum(item["duration"] for item in shots) or float(len(shots))
    for index, item in enumerate(shots):
        if index == len(shots) - 1:
            item["duration"] = round(remaining, 3)
        else:
            rows_left = len(shots) - index - 1
            minimum = max(1.0, remaining - rows_left * 20.0)
            maximum = min(20.0, remaining - rows_left * 1.0)
            weight = item["duration"]
            ideal = remaining * (weight / remaining_weight)
            value = round(max(minimum, min(maximum, ideal)), 3)
            item["duration"] = value
            remaining -= value
            remaining_weight -= max(0.001, weight)
    return {
        "schema": PRODUCTION_SCHEMA,
        "title": normalized_title,
        "summary": _safe_text(source.get("summary"), brief, 1200),
        "mood": _safe_text(source.get("mood"), "cinematic", 120),
        "soundtrack_style": style,
        "shots": shots,
        "duration_seconds": round(sum(item["duration"] for item in shots), 3),
    }


def _director_prompt(request: dict[str, Any]) -> str:
    return (
        "Act as a senior film director and editor. Turn the following brief into a coherent, "
        f"visually consistent {request['shot_count']}-shot video lasting exactly "
        f"{request['duration_seconds']:.1f} seconds. Each prompt must stand alone for an image/video "
        "generator while preserving subject identity, wardrobe, geography, lighting continuity, and "
        "screen direction. Use captions sparingly. Do not request copyrighted logos, visible text, or "
        "watermarks inside generated media. The editor will add typography later.\n\n"
        f"TITLE: {request['title']}\nCREATIVE BRIEF:\n{request['brief']}"
    )


def _create_plan(request: dict[str, Any], cancel: threading.Event) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    warnings: list[str] = []
    raw_plan = request.get("plan")
    director_result: dict[str, Any] = {"used": False, "fallback": False}
    profile = request.get("director_profile") or {}
    if not isinstance(raw_plan, dict) and profile:
        if cancel.is_set():
            raise InterruptedError("production cancelled before planning")
        _provider = _safe_text(profile.get("provider"), "", 80)
        options: dict[str, Any] = {
            "cwd": str(Path(SCRIPT_DIR).resolve()),
            "sandbox": "read_only",
            "approval_mode": "deny_all",
            "thread_scope": f"ai-full-video:{request['project_name']}",
        }
        if _provider in {"codex_sdk", "grok_build"}:
            options["_cancel_event"] = cancel
        result = bridge_llm_providers.structured_completion(
            profile,
            prompt=_director_prompt(request),
            schema=PLAN_SCHEMA,
            options=options,
            api_key=request.get("_director_api_key") or None,
        )
        director_result = {
            "used": True,
            "ok": bool(result.get("ok")),
            "provider": result.get("provider") or _provider,
            "model": result.get("model") or profile.get("model"),
            "usage": result.get("usage") or {},
            "elapsed_ms": result.get("elapsed_ms") or 0,
            "error": _safe_error(result.get("error"), "", 1200),
            "fallback": not bool(result.get("ok")),
        }
        if result.get("ok") and isinstance(result.get("json"), dict):
            raw_plan = result["json"]
        elif request.get("require_director"):
            raise RuntimeError(director_result["error"] or "AI director did not return a valid plan")
        else:
            warnings.append(
                "AI director was unavailable; a deterministic editable fallback plan was used: "
                + (director_result["error"] or "unknown director error")
            )
    plan = _normalize_plan(
        raw_plan,
        title=request["title"],
        shot_count=request["shot_count"],
        duration=request["duration_seconds"],
        brief=request["brief"],
    )
    return plan, director_result, warnings


def _resolve_existing_items(refs: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for ref in refs:
        path_raw = resolve_ref(ref)
        if not path_raw:
            raise ValueError(f"existing media reference is no longer registered: {ref}")
        path = _require_e_local(Path(path_raw), "existing media")
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"existing media is missing or unsafe: {ref}")
        info = bridge_tools.probe_video(str(path), timeout=60.0)
        if info.get("error"):
            raise ValueError(f"existing media probe failed for {ref}: {info['error']}")
        media_type = _safe_text(info.get("media_type"), "", 20)
        if media_type not in {"image", "video"}:
            raise ValueError(f"existing media must be an image or video: {ref}")
        items.append({
            "ref": ref,
            "path": str(path),
            "filename": path.name,
            "media_type": media_type,
            "duration": info.get("duration", 0.0),
            "width": info.get("width", 0),
            "height": info.get("height", 0),
            "generated": False,
        })
    return items


def _media_dimensions(profile: dict[str, Any], kind: str, vertical: bool) -> dict[str, Any]:
    provider = profile.get("provider")
    if provider == "xai_api":
        return {"aspect_ratio": "9:16" if vertical else "16:9", "resolution": "1k" if kind == "image" else "720p"}
    if kind == "image":
        return {"resolution": "1024x1536" if vertical else "1536x1024", "quality": "high", "output_format": "png"}
    return {"resolution": "720x1280" if vertical else "1280x720"}


def _provider_duration(profile: dict[str, Any], requested: float) -> int:
    value = max(1, int(math.ceil(requested)))
    if profile.get("provider") == "openai_api":
        return next((item for item in (4, 8, 12, 16, 20) if item >= value), 20)
    return min(15, value)


def _prepare_openai_video_source(
    item: dict[str, Any],
    request: dict[str, Any],
    cancel: threading.Event,
) -> dict[str, Any]:
    """Create the exact E-local 1280x720/720x1280 still required by Sora."""

    source = _require_e_local(Path(str(item.get("path") or "")), "image-to-video source")
    if not source.is_file() or source.is_symlink():
        raise ValueError("image-to-video source is missing or unsafe")
    vertical = request["height"] > request["width"]
    width, height = ((720, 1280) if vertical else (1280, 720))
    known_width = _safe_int(item.get("width"), 0, 0, 16384)
    known_height = _safe_int(item.get("height"), 0, 0, 16384)
    if known_width == width and known_height == height and item.get("ref"):
        return copy.deepcopy(item)

    stat = source.stat()
    identity = hashlib.sha256(
        f"{source.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{width}x{height}".encode("utf-8")
    ).hexdigest()[:32]
    cache_dir = _require_e_local(
        Path(DATA_DIR) / "cache" / "ai-production-prepared", "prepared media cache"
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    destination = cache_dir / f"sora-source-{identity}-{width}x{height}.png"
    if not destination.is_file() or destination.stat().st_size <= 0:
        part = cache_dir / f".sora-source-{identity}-{uuid.uuid4().hex[:8]}.part.png"
        command = [
            bridge_tools.ffmpeg_cmd(), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-i", str(source),
            "-vf", (
                f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=bicubic,"
                f"crop={width}:{height}"
            ),
            "-frames:v", "1", "-compression_level", "6", "-y", str(part),
        ]
        result = run_process(
            command,
            timeout=120.0,
            cancel=cancel,
            max_output_bytes=512 * 1024,
            terminate_grace=2.0,
            owner="ai-production-image-prepare",
            cleanup_paths=(part,),
            env=dict(os.environ),
            cwd=str(Path(DATA_DIR).resolve()),
        )
        if result.canceled or cancel.is_set():
            raise InterruptedError("production cancelled while preparing image-to-video source")
        if result.timed_out:
            raise TimeoutError("image-to-video source preparation timed out")
        if result.returncode != 0 or not part.is_file() or part.stat().st_size <= 0:
            raise RuntimeError(
                "image-to-video source preparation failed: "
                + _safe_error(result.stderr, "FFmpeg returned no output", 900)
            )
        part.replace(destination)
    probe = bridge_tools.probe_video(str(destination), timeout=60.0, cancel_event=cancel)
    if probe.get("error") or int(probe.get("width") or 0) != width or int(probe.get("height") or 0) != height:
        raise RuntimeError("prepared image-to-video source failed dimension verification")
    metadata = {
        "filename": destination.name,
        "media_type": "image",
        "width": width,
        "height": height,
        "generated": bool(item.get("generated")),
        "prepared_for": "openai_video",
    }
    prepared = copy.deepcopy(item)
    prepared.update(metadata)
    prepared.update({"path": str(destination), "ref": register_ref(str(destination), metadata)})
    return prepared


def _wait_media_job(
    parent_job_id: str,
    shot_index: int,
    child_job_id: str,
    cancel: threading.Event,
) -> dict[str, Any]:
    while True:
        child = bridge_ai_media.get_job(child_job_id)
        if not child:
            raise RuntimeError("AI media job disappeared before completion")
        with _LOCK:
            parent = _JOBS.get(parent_job_id)
            shots = copy.deepcopy(parent.get("shots") or []) if parent else []
        if shot_index < len(shots):
            shots[shot_index]["media_state"] = child.get("state")
            shots[shot_index]["media_progress"] = child.get("progress", 0.0)
            _set_job(parent_job_id, shots=shots)
        if cancel.is_set():
            bridge_ai_media.cancel_job(child_job_id)
            raise InterruptedError("production cancelled during media generation")
        if child.get("state") in bridge_ai_media.TERMINAL_STATES:
            if child.get("state") != "succeeded" or not child.get("items"):
                raise RuntimeError(_safe_error(child.get("error"), "AI media generation failed", 1500))
            return copy.deepcopy(child["items"][0])
        time.sleep(0.25)


def _submit_media(
    parent_job_id: str,
    shot_index: int,
    shot: dict[str, Any],
    request: dict[str, Any],
    cancel: threading.Event,
    *,
    kind: str,
    mode: str,
    source_refs: list[str] | None = None,
) -> dict[str, Any]:
    profile = request["media_profile"]
    payload: dict[str, Any] = {
        "profile": profile,
        "api_key": request.get("_media_api_key") or "",
        "prompt": shot["prompt"],
        "kind": kind,
        "mode": mode,
        "name": request["project_name"],
        "project": {
            "name": request["project_name"],
            "ai": {"asset_policy": {"save_generated_to_project": True, "directory": "media/ai"}},
        },
        "asset_policy": {"save_generated_to_project": True, "directory": "media/ai"},
        "confirm_paid_api": request.get("confirm_paid_api") is True,
        "overall_timeout_seconds": request["media_timeout_seconds"],
        **_media_dimensions(profile, kind, request["height"] > request["width"]),
    }
    if kind == "video":
        payload["duration"] = _provider_duration(profile, shot["duration"])
    if source_refs:
        payload["source_refs"] = list(source_refs)
    submitted = bridge_ai_media.submit_generation(payload)
    child = submitted.get("job") or {}
    if not submitted.get("ok") or not child.get("id"):
        raise RuntimeError(_safe_error(submitted.get("error"), "AI media job was rejected", 1500))
    child_id = str(child["id"])
    with _LOCK:
        parent = _JOBS.get(parent_job_id)
        shots = copy.deepcopy(parent.get("shots") or []) if parent else []
    if shot_index < len(shots):
        shots[shot_index]["media_job_id"] = child_id
        shots[shot_index]["media_state"] = "queued"
        _set_job(parent_job_id, shots=shots)
    return _wait_media_job(parent_job_id, shot_index, child_id, cancel)


def _shot_assets(
    job_id: str,
    plan: dict[str, Any],
    request: dict[str, Any],
    cancel: threading.Event,
) -> tuple[list[dict[str, Any] | None], list[dict[str, Any]], list[str]]:
    existing = _resolve_existing_items(request["existing_refs"])
    strategy = request["strategy"]
    resume_assets = request.get("resume_assets") if isinstance(request.get("resume_assets"), dict) else {}
    results: list[dict[str, Any] | None] = []
    shot_states: list[dict[str, Any]] = []
    warnings: list[str] = []
    for index, shot in enumerate(plan["shots"]):
        state = {
            "id": shot["id"],
            "index": index,
            "state": "queued",
            "media_state": "not-started",
            "media_progress": 0.0,
            "media_job_id": "",
            "fallback_used": False,
            "error": "",
            "item": None,
        }
        shot_states.append(state)
    _set_job(job_id, shots=shot_states)
    for index, shot in enumerate(plan["shots"]):
        if cancel.is_set():
            raise InterruptedError("production cancelled before completing shot assets")
        fallback = existing[index % len(existing)] if existing else None
        preserved = resume_assets.get(shot["id"]) if isinstance(resume_assets, dict) else None
        item: dict[str, Any] | None = None
        intermediate_source: dict[str, Any] | None = None
        error = ""
        try:
            if isinstance(preserved, dict) and preserved.get("path"):
                preserved_path = _require_e_local(Path(str(preserved["path"])), "resumed media")
                if preserved_path.is_file():
                    item = copy.deepcopy(preserved)
            if item is None and strategy == "existing-media":
                if not fallback:
                    raise RuntimeError("existing-media strategy requires at least one registered source")
                item = copy.deepcopy(fallback)
            elif item is None and strategy == "still-motion":
                item = _submit_media(job_id, index, shot, request, cancel, kind="image", mode="generate")
            elif item is None and strategy == "video-first":
                item = _submit_media(job_id, index, shot, request, cancel, kind="video", mode="generate")
            elif item is None and strategy == "image-to-video":
                source = copy.deepcopy(fallback) if fallback and fallback.get("media_type") == "image" else None
                if source is None:
                    source = _submit_media(job_id, index, shot, request, cancel, kind="image", mode="generate")
                if request["media_profile"].get("provider") == "openai_api":
                    source = _prepare_openai_video_source(source, request, cancel)
                intermediate_source = copy.deepcopy(source)
                source_ref = _safe_text(source.get("ref"), "", 100)
                if not source_ref:
                    source_path = _require_e_local(Path(str(source.get("path") or "")), "image-to-video source")
                    source_ref = register_ref(str(source_path), {"media_type": "image", "filename": source_path.name})
                item = _submit_media(
                    job_id, index, shot, request, cancel,
                    kind="video", mode="image_to_video", source_refs=[source_ref],
                )
        except InterruptedError:
            raise
        except Exception as exc:
            error = _safe_error(exc, "shot media generation failed", 1500)
            if intermediate_source:
                item = copy.deepcopy(intermediate_source)
                warnings.append(f"{shot['id']} retained its source image as a still-motion fallback: {error}")
            elif fallback:
                item = copy.deepcopy(fallback)
                warnings.append(f"{shot['id']} used existing-media fallback: {error}")
            else:
                warnings.append(f"{shot['id']} remains an editable placeholder: {error}")
        results.append(item)
        with _LOCK:
            parent = _JOBS.get(job_id)
            states = copy.deepcopy(parent.get("shots") or []) if parent else []
        if index < len(states):
            states[index].update({
                "state": "ready" if item else "placeholder",
                "media_state": "succeeded" if item else "failed",
                "media_progress": 1.0 if item else 0.0,
                "fallback_used": bool(error and item),
                "error": error,
                "item": copy.deepcopy(item),
            })
            _set_job(
                job_id,
                shots=states,
                progress=0.18 + (index + 1) / len(plan["shots"]) * 0.48,
                message=f"Prepared shot {index + 1} of {len(plan['shots'])}",
            )
    return results, shot_states, warnings


def _points(prop: str, values: list[tuple[float, float, str]]) -> dict[str, Any]:
    return {"property": prop, "points": [
        {"time": round(time_value, 4), "value": value, "ease": ease}
        for time_value, value, ease in values
    ]}


def _visual_clip(shot: dict[str, Any], item: dict[str, Any], start: float, duration: float) -> dict[str, Any]:
    path = _require_e_local(Path(str(item.get("path") or "")), "shot media")
    media_type = _safe_text(item.get("media_type"), "", 20)
    if media_type not in {"image", "video"}:
        media_type = "image" if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} else "video"
    actual_duration = duration
    if media_type == "video":
        source_duration = _safe_float(item.get("duration"), 0.0, 0.0, 24 * 3600.0)
        if source_duration <= 0:
            info = bridge_tools.probe_video(str(path), timeout=60.0)
            source_duration = _safe_float(info.get("duration"), duration, 0.0, 24 * 3600.0)
        actual_duration = min(duration, source_duration) if source_duration > 0 else duration
    motion = shot["motion"]
    keyframes: list[dict[str, Any]] = []
    transform = {"fit": "cover", "x": 0.5, "y": 0.5, "scale": 1.0}
    if motion == "push_in":
        keyframes.append(_points("transform.scale", [(0, 1.0, "ease_in_out"), (actual_duration, 1.09, "ease_in_out")]))
    elif motion == "push_out":
        transform["scale"] = 1.09
        keyframes.append(_points("transform.scale", [(0, 1.09, "ease_in_out"), (actual_duration, 1.0, "ease_in_out")]))
    elif motion == "pan_left":
        transform.update({"scale": 1.1, "x": 0.56})
        keyframes.append(_points("transform.x", [(0, 0.56, "ease_in_out"), (actual_duration, 0.44, "ease_in_out")]))
    elif motion == "pan_right":
        transform.update({"scale": 1.1, "x": 0.44})
        keyframes.append(_points("transform.x", [(0, 0.44, "ease_in_out"), (actual_duration, 0.56, "ease_in_out")]))
    strength = {"clean": 0.24, "cinematic": 0.62, "noir": 0.78, "dreamy": 0.46, "vintage": 0.52}[shot["look"]]
    return {
        "id": shot["id"],
        "type": media_type,
        "path": str(path),
        "timeline_start": round(start, 4),
        "duration": round(actual_duration, 4),
        "in_time": 0.0,
        "out_time": round(actual_duration, 4),
        "track": 2,
        "transform": transform,
        "keyframes": keyframes,
        "effects": [
            {"type": "cinematic", "enabled": True, "strength": strength},
            {"type": "vignette", "enabled": True, "strength": 0.16, "radius": 0.74},
        ],
    }


def _text_clip(clip_id: str, text: str, start: float, duration: float, track: int, *, title: bool = False) -> dict[str, Any]:
    fade_end = max(0.5, duration - 0.45)
    return {
        "id": clip_id,
        "type": "text",
        "text": text,
        "timeline_start": round(start, 4),
        "duration": round(duration, 4),
        "track": track,
        "text_style": {
            "font_family": "Impact",
            "font_size": 58 if title else 38,
            "color": "#F4F8FF",
            "box": not title,
            "box_color": "#06101F",
            "align": "center",
            "valign": "middle",
            "stroke": True,
            "stroke_color": "#020812",
            "stroke_width": 2,
            "shadow": True,
        },
        "keyframes": [
            _points("text.opacity", [(0, 0.0, "linear"), (min(0.35, duration / 4), 1.0, "ease_out"), (fade_end, 1.0, "linear"), (duration, 0.0, "ease_in")]),
            _points("text.scale", [(0, 0.97, "ease_out"), (duration, 1.025 if title else 1.0, "ease_in_out")]),
            _points("text.x", [(0, 0.5, "linear"), (duration, 0.5, "linear")]),
            _points("text.y", [(0, 0.5 if title else 0.83, "linear"), (duration, 0.5 if title else 0.83, "linear")]),
        ],
    }


def _audio_clip(clip_id: str, path: Path, start: float, duration: float, track: int, volume: float) -> dict[str, Any]:
    return {
        "id": clip_id,
        "type": "audio",
        "path": str(_require_e_local(path, "generated audio")),
        "timeline_start": round(start, 4),
        "duration": round(duration, 4),
        "in_time": 0.0,
        "out_time": round(duration, 4),
        "track": track,
        "volume": volume,
        "normalize_audio": False,
        "audio_quality": "neutral",
    }


def _generate_local_audio(
    project_name: str,
    total: float,
    style: str,
    *,
    duck_for_voice: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    clips: list[dict[str, Any]] = []
    try:
        import audiogen

        stem = _slug(project_name, "ai-video")
        score = audiogen.generate(
            style,
            duration=total,
            key="Dm" if style == "dark_trailer" else None,
            tempo=108 if style == "dark_trailer" else None,
            seed=731900,
            name=f"{stem}-score.wav",
        )
        score_path = Path(str(score["path"]))
        score_clip = _audio_clip(
            "production-score", score_path, 0.0, total, 3, 0.46 if duck_for_voice else 0.62
        )
        score_clip["intro"] = {"type": "fade", "duration": 0.45}
        score_clip["outro"] = {"type": "fade", "duration": min(1.5, total / 5)}
        clips.append(score_clip)
        impact = audiogen.generate(
            "impact", duration=min(2.6, total), seed=731901, name=f"{stem}-impact.wav"
        )
        impact_path = Path(str(impact["path"]))
        clips.append(_audio_clip("production-impact-open", impact_path, 0.15, min(2.6, total), 4, 0.66))
        if total > 6:
            clips.append(_audio_clip(
                "production-impact-close", impact_path, max(0.0, total - 2.7), min(2.6, total), 4, 0.52
            ))
        whoosh = audiogen.generate(
            "whoosh", duration=2.2, seed=731902, name=f"{stem}-whoosh.wav"
        )
        clips.append(_audio_clip("production-whoosh", Path(str(whoosh["path"])), max(0.0, total * 0.48), 2.2, 5, 0.35))
    except Exception as exc:
        warnings.append("Local soundtrack generation was unavailable: " + _safe_error(exc, "unknown error", 1000))
    return clips, warnings


def _generate_narration(
    request: dict[str, Any],
    shot_ranges: list[tuple[dict[str, Any], float, float]],
    cancel: threading.Event | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    if not request.get("include_narration"):
        return [], []
    warnings: list[str] = []
    clips: list[dict[str, Any]] = []
    for shot, start, duration in shot_ranges:
        text = _safe_text(shot.get("narration"), "", 600)
        if not text:
            continue
        if cancel is not None and cancel.is_set():
            raise InterruptedError("production cancelled during narration generation")
        profile: dict[str, Any] = {
            "provider": "windows",
            "fallback_order": ["windows"],
            "allow_online": False,
            "output_format": "wav",
        }
        if request.get("narration_voice"):
            profile["voice"] = request["narration_voice"]
        timeout = float(request.get("narration_timeout_seconds") or 120)
        try:
            result = bridge_tts_providers.generate_controlled(
                {"text": text, "profile": profile, "timeout": timeout},
                cancel=cancel,
                deadline=time.monotonic() + timeout,
                max_attempts=1,
            )
            item = result.get("item") if isinstance(result, dict) else None
            path_raw = (item or {}).get("path") or result.get("audio_path")
            path = _require_e_local(Path(str(path_raw or "")), "generated narration")
            source_duration = _safe_float(
                (item or {}).get("duration") or result.get("duration"), duration, 0.1, 3600.0
            )
            clip_duration = min(source_duration, max(0.25, duration - 0.3))
            clip = _audio_clip(
                f"narration-{shot['id']}", path, start + 0.15, clip_duration, 6, 0.92
            )
            clip["intro"] = {"type": "fade", "duration": min(0.08, clip_duration / 4)}
            clip["outro"] = {"type": "fade", "duration": min(0.12, clip_duration / 4)}
            clips.append(clip)
        except InterruptedError:
            raise
        except Exception as exc:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("production cancelled during narration generation") from exc
            warnings.append(
                f"Narration for {shot['id']} was skipped; the editable narration text remains in the plan: "
                + _safe_error(exc, "Windows narration unavailable", 900)
            )
    return clips, warnings


def _build_project(
    request: dict[str, Any],
    plan: dict[str, Any],
    items: list[dict[str, Any] | None],
    cancel: threading.Event | None = None,
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    clips: list[dict[str, Any]] = []
    visual_clips: list[dict[str, Any]] = []
    text_specs: list[dict[str, Any]] = []
    shot_ranges: list[tuple[dict[str, Any], float, float]] = []
    warnings: list[str] = []
    cursor = 0.0
    for index, shot in enumerate(plan["shots"]):
        duration = shot["duration"]
        item = items[index] if index < len(items) else None
        if item:
            visual = _visual_clip(shot, item, cursor, duration)
            clips.append(visual)
            visual_clips.append(visual)
            duration = float(visual["duration"])
        else:
            placeholder = shot["caption"] or f"SHOT {index + 1} — MEDIA PENDING"
            text_specs.append({
                "id": f"placeholder-{shot['id']}",
                "text": placeholder,
                "start": cursor,
                "end": cursor + duration,
                "duration": duration,
            })
        if shot["caption"] and item:
            caption_duration = min(duration, max(1.2, min(3.0, duration - 0.2)))
            text_specs.append({
                "id": f"caption-{shot['id']}",
                "text": shot["caption"],
                "start": cursor + min(0.25, duration / 8),
                "end": cursor + duration,
                "duration": caption_duration,
            })
        shot_ranges.append((shot, cursor, duration))
        cursor += duration
    total = round(cursor, 4)
    title_duration = min(3.2, max(1.8, total / 5))
    clips.append(_text_clip("production-title", plan["title"], 0.2, title_duration, 0, title=True))
    text_cursor = 0.2 + title_duration
    for spec in sorted(text_specs, key=lambda item: (float(item["start"]), str(item["id"]))):
        start = max(float(spec["start"]), text_cursor + 0.05)
        available = float(spec["end"]) - start
        if available < 0.75:
            warnings.append(f"Skipped overlapping caption {spec['id']} because its shot had no free text window")
            continue
        duration = min(float(spec["duration"]), available)
        clips.append(_text_clip(str(spec["id"]), str(spec["text"]), start, duration, 0))
        text_cursor = start + duration
    narration, narration_warnings = _generate_narration(request, shot_ranges, cancel)
    clips.extend(narration)
    warnings.extend(narration_warnings)
    if request["include_audio"]:
        audio, audio_warnings = _generate_local_audio(
            request["project_name"], total, plan["soundtrack_style"],
            duck_for_voice=bool(narration),
        )
        clips.extend(audio)
        warnings.extend(audio_warnings)

    transitions: list[dict[str, Any]] = []
    for previous, current in zip(visual_clips, visual_clips[1:]):
        previous_end = float(previous["timeline_start"]) + float(previous["duration"])
        if abs(float(current["timeline_start"]) - previous_end) > 0.05:
            continue
        shot_index = next((idx for idx, shot in enumerate(plan["shots"]) if shot["id"] == current["id"]), 0)
        transition = plan["shots"][shot_index]["transition"]
        if transition == "cut":
            continue
        transitions.append({
            "schema": "vme.transition-pair/1",
            "from_clip_id": previous["id"],
            "to_clip_id": current["id"],
            "type": transition,
            "duration": min(0.75, float(previous["duration"]) * 0.2, float(current["duration"]) * 0.2),
        })
    project = {
        "schema": "vme.project",
        "version": 1,
        "name": request["project_name"],
        "output": {
            "width": request["width"],
            "height": request["height"],
            "fps": request["fps"],
            "filename": request["output_filename"],
            "fit_mode": "fill",
            "acceleration": "auto",
            "gpu_index": "auto",
            "threads": 0,
            "scale_quality": request["scale_quality"],
            "fps_interpolation": "off",
            "auto_download_models": False,
        },
        "ai": {
            "schema": "vme.project.ai",
            "version": 2,
            "mode": "global",
            "asset_policy": {"save_generated_to_project": True, "directory": "media/ai"},
            "orchestrator_defaults": {
                "max_subagents": 4,
                "default_skill_set": ["video_builder"],
                "plan_only_by_default": True,
            },
            "routing_mode": "inherit",
            "routing_preset_id": "",
            "routing": {},
        },
        "timeline": {
            "clips": clips,
            "transitions": [],
            "transition_pairs": transitions,
            "render_contract": "vme.render-contract/2",
            "tracks": [
                {"track": 0, "type": "text", "name": "Main Titles"},
                {"track": 2, "type": "video", "name": "AI Picture"},
                {"track": 3, "type": "audio", "name": "Score", "volume": 1.0},
                {"track": 4, "type": "audio", "name": "Impacts", "volume": 1.0},
                {"track": 5, "type": "audio", "name": "Whooshes", "volume": 1.0},
                {"track": 6, "type": "audio", "name": "Narration", "volume": 1.0},
            ],
            "background": {
                "color": "#020712", "opacity": 1.0, "pattern": "none",
                "pattern_opacity": 0.0, "grain": 0.0, "animation": "none", "speed": 0.35,
            },
            "beat_sources": [],
            "beat_reactors": [],
            "intro": {"type": "fadeblack", "duration": min(0.8, total / 6)},
            "outro": {"type": "fadeblack", "duration": min(1.1, total / 5)},
        },
    }
    normalized, errors = bridge_project.normalize_project(project, allow_empty=False, require_sources=True)
    if errors:
        raise RuntimeError("assembled project failed validation: " + "; ".join(errors[:12]))
    return normalized, warnings, transitions


def _choose_project_name(requested: str, overwrite: bool) -> str:
    candidate = bridge_project.named_project_file(requested).parent.name
    if overwrite or not bridge_project.named_project_file(candidate).exists():
        return candidate
    base = candidate
    for serial in range(2, 1000):
        candidate = bridge_project.named_project_file(f"{base}-{serial}").parent.name
        if not bridge_project.named_project_file(candidate).exists():
            return candidate
    raise RuntimeError("could not allocate a unique project name")


def _save_project(project: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    expected_revision = 0
    pfile = bridge_project.named_project_file(request["project_name"])
    if pfile.is_file() and request["overwrite_existing"]:
        existing = bridge_project.load_project_file(name=request["project_name"])
        expected_revision = int(existing.get("revision") or 0)
    return bridge_project.save_named_project(
        project,
        request["project_name"],
        expected_revision=expected_revision,
        require_sources=True,
        import_media=True,
    )


def _render_project(saved: dict[str, Any], cancel: threading.Event) -> tuple[dict[str, Any], str]:
    project_name = str(saved["name"])
    loaded = bridge_project.load_project_file(name=project_name)
    payload = bridge_project.project_to_render_payload(
        loaded,
        project_dir=bridge_project.named_project_dir(project_name),
    )
    result = bridge_tools.render_timeline(
        payload["clips"],
        payload["transitions"],
        payload["output"],
        intro=payload.get("intro"),
        outro=payload.get("outro"),
        transition_pairs=payload.get("transition_pairs"),
        cancel_event=cancel,
    )
    if result.get("error"):
        raise RuntimeError("render failed: " + _safe_error(result.get("error"), "unknown render error", 1800))
    export = _require_e_local(Path(EXPORTS_DIR) / str(result.get("file") or ""), "render export")
    if not export.is_file() or export.stat().st_size <= 0:
        raise RuntimeError("render completed without a valid export file")
    return result, str(export)


def _production_record(
    request: dict[str, Any],
    plan: dict[str, Any],
    director: dict[str, Any],
    shots: list[dict[str, Any]],
    saved: dict[str, Any],
    warnings: list[str],
    render_result: dict[str, Any] | None,
    export_path: str,
    *,
    state: str,
    placeholder_count: int,
    transition_count: int,
) -> dict[str, Any]:
    return {
        "schema": PRODUCTION_RECORD_SCHEMA,
        "created_at": time.time(),
        "state": state,
        "strategy": request["strategy"],
        "project_name": saved["name"],
        "project_path": saved["path"],
        "export_path": export_path,
        "all_mutable_artifacts_inside_data_dir": True,
        "billing_confirmation": bool(request.get("confirm_paid_api")),
        "render_requested": bool(request.get("render")),
        "render_completed": bool(export_path),
        "scale_quality": request["scale_quality"],
        "include_audio": bool(request.get("include_audio")),
        "include_narration": bool(request.get("include_narration")),
        "placeholder_count": int(placeholder_count),
        "partial": bool(placeholder_count),
        "transition_count": int(transition_count),
        "director": director,
        "director_profile": _profile_summary(request.get("director_profile") or {}),
        "media_profile": _profile_summary(request.get("media_profile") or {}),
        "plan": plan,
        "shots": shots,
        "warnings": warnings,
        "render_result": render_result or {},
    }


def _run_job(job_id: str) -> None:
    with _LOCK:
        job = _JOBS[job_id]
        request = copy.deepcopy(job["_request"])
        request["_director_api_key"] = job.get("_director_api_key", "")
        request["_media_api_key"] = job.get("_media_api_key", "")
    cancel = _CANCEL[job_id]
    warnings: list[str] = []
    try:
        request["project_name"] = _choose_project_name(
            request["project_name"], request["overwrite_existing"]
        )
        request["output_filename"] = f"{request['project_name']}.mp4"
        with _LOCK:
            _JOBS[job_id]["_request"]["project_name"] = request["project_name"]
            _JOBS[job_id]["_request"]["output_filename"] = request["output_filename"]
        _set_job(
            job_id,
            state="running",
            stage="planning",
            progress=0.04,
            project_name=request["project_name"],
            message="Creating the shot plan",
        )
        plan, director, plan_warnings = _create_plan(request, cancel)
        warnings.extend(plan_warnings)
        _set_job(job_id, plan=plan, director=director, progress=0.16)
        if request["strategy"] == "plan-only":
            _set_job(
                job_id,
                state="succeeded",
                stage="completed",
                progress=1.0,
                message="Production plan completed; no media or project was created",
                result={"plan_only": True, "plan": plan, "warnings": warnings},
                warnings=warnings,
            )
            return

        _set_job(job_id, state="running", stage="generating-media", message="Preparing shot assets")
        items, _initial_states, media_warnings = _shot_assets(job_id, plan, request, cancel)
        warnings.extend(media_warnings)
        if cancel.is_set():
            raise InterruptedError("production cancelled after media preparation")

        _set_job(job_id, state="running", stage="assembling", progress=0.70, message="Building the editable timeline")
        project, project_warnings, transition_pairs = _build_project(request, plan, items, cancel)
        warnings.extend(project_warnings)
        _set_job(job_id, state="running", stage="saving", progress=0.78, message="Saving the named editable project")
        saved = _save_project(project, request)
        with _LOCK:
            public_shots = copy.deepcopy(_JOBS.get(job_id, {}).get("shots") or [])
        placeholders = sum(1 for item in items if item is None)
        project_dir = bridge_project.named_project_dir(saved["name"])
        record_path = project_dir / "ai-production.json"
        checkpoint = {
            "project": {
                "name": saved["name"],
                "path": saved["path"],
                "revision": saved["revision"],
                "directory": str(project_dir),
            },
            "export_path": "",
            "render": {},
            "production_record": str(record_path),
            "shot_count": len(plan["shots"]),
            "placeholder_count": placeholders,
            "partial": bool(placeholders),
            "transition_count": len(transition_pairs),
            "editable": True,
            "warnings": warnings,
        }
        atomic_write_json(
            record_path,
            _production_record(
                request, plan, director, public_shots, saved, warnings, None, "",
                state="saved", placeholder_count=placeholders,
                transition_count=len(transition_pairs),
            ),
            backup_count=1,
            sort_keys=True,
            max_bytes=8 * 1024 * 1024,
        )
        _set_job(job_id, result=checkpoint, resumable=True)
        if cancel.is_set():
            raise InterruptedError("production cancelled after the editable project was saved")

        render_result: dict[str, Any] | None = None
        export_path = ""
        if request["render"]:
            _set_job(job_id, state="running", stage="rendering", progress=0.84, message="Rendering the final video")
            render_result, export_path = _render_project(saved, cancel)
        record = _production_record(
            request, plan, director, public_shots, saved, warnings, render_result, export_path,
            state="completed-with-placeholders" if placeholders else "completed",
            placeholder_count=placeholders,
            transition_count=len(transition_pairs),
        )
        atomic_write_json(
            record_path,
            record,
            backup_count=1,
            sort_keys=True,
            max_bytes=8 * 1024 * 1024,
        )
        result = dict(checkpoint)
        result.update({
            "export_path": export_path,
            "render": render_result or {},
            "warnings": warnings,
        })
        _set_job(
            job_id,
            state="succeeded",
            stage="completed-with-placeholders" if placeholders else "completed",
            progress=1.0,
            message=("Editable draft completed with replacement slots" if placeholders else "Full video completed"),
            result=result,
            warnings=warnings,
            resumable=bool(placeholders),
        )
    except InterruptedError as exc:
        _set_job(job_id, state="cancelled", error=str(exc), message="Production cancelled; completed assets were preserved")
    except TimeoutError as exc:
        _set_job(job_id, state="timed-out", error=_safe_error(exc, "production timed out", 1800), resumable=True)
    except Exception as exc:
        safe = _safe_error(exc, "full-video production failed", 2000)
        log.warning("AI full-video production failed id=%s error=%s", job_id, safe)
        _set_job(job_id, state="failed", error=safe, warnings=warnings, resumable=True)


def _normalize_request(body: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    if not isinstance(body, dict):
        raise ValueError("production request must be an object")
    raw_brief = body.get("brief")
    if not isinstance(raw_brief, str):
        raise ValueError("brief must be a string")
    if len(raw_brief) > MAX_BRIEF_CHARS:
        raise ValueError(f"brief must be no longer than {MAX_BRIEF_CHARS} characters")
    brief = raw_brief.strip()
    if not brief:
        raise ValueError("brief is required")
    title = _safe_text(body.get("title"), "AI FULL VIDEO", 160)
    duration = _safe_float(body.get("duration_seconds"), 24.0, 9.0, 180.0)
    shot_count = _safe_int(body.get("shot_count"), 5, MIN_SHOTS, MAX_SHOTS)
    shot_count = max(shot_count, int(math.ceil(duration / 20.0)))
    shot_count = min(shot_count, max(MIN_SHOTS, int(math.floor(duration))))
    strategy = _safe_text(body.get("strategy"), "existing-media", 40).lower().replace("_", "-")
    if strategy not in STRATEGIES:
        raise ValueError("unsupported full-video strategy")
    width = _safe_int(body.get("width"), 1280, 320, 3840)
    height = _safe_int(body.get("height"), 720, 320, 3840)
    fps = _safe_int(body.get("fps"), 30, 12, 60)
    raw_refs = body.get("existing_refs") if isinstance(body.get("existing_refs"), list) else []
    if len(raw_refs) > 32:
        raise ValueError("existing_refs may contain at most 32 media references")
    refs: list[str] = []
    for value in raw_refs[:32]:
        ref = _safe_text(value, "", 100)
        if not re.fullmatch(r"ref_[A-Za-z0-9_-]+", ref):
            raise ValueError("existing_refs must contain registered opaque media references")
        if ref not in refs:
            refs.append(ref)
    director_profile = (
        bridge_llm_settings.normalize_profile(body.get("director_profile"))
        if isinstance(body.get("director_profile"), dict) and body.get("director_profile")
        else {}
    )
    media_profile = (
        bridge_llm_settings.normalize_profile(body.get("media_profile"))
        if isinstance(body.get("media_profile"), dict) and body.get("media_profile")
        else {}
    )
    confirm_paid = body.get("confirm_paid_api") is True
    supplied_plan = isinstance(body.get("plan"), dict)
    director_class = (
        bridge_llm_settings._provider_class(director_profile)  # noqa: SLF001 - shared provider policy
        if director_profile else ""
    )
    if director_profile and director_class == "online" and not supplied_plan and not confirm_paid:
        raise ValueError("confirm_paid_api=true is required for an online API director")
    if body.get("require_director") is True and not director_profile and not supplied_plan:
        raise ValueError("require_director=true requires a director connection or supplied plan")
    if strategy in {"still-motion", "video-first", "image-to-video"}:
        if not media_profile or media_profile.get("provider") not in {"xai_api", "openai_api"}:
            raise ValueError(f"{strategy} requires an xAI or OpenAI media connection")
        if not confirm_paid:
            raise ValueError("confirm_paid_api=true is required before media generation")
    if strategy == "existing-media" and not refs:
        raise ValueError("existing-media strategy requires at least one registered media reference")
    scale_quality = _safe_text(body.get("scale_quality"), "fast", 20).lower()
    if scale_quality not in RENDER_QUALITIES:
        raise ValueError("scale_quality must be fast, hq, or auto")
    project_requested = _safe_text(body.get("project_name"), _slug(title, "ai-full-video"), 160)
    request = {
        "brief": brief,
        "title": title,
        "duration_seconds": duration,
        "shot_count": shot_count,
        "strategy": strategy,
        "width": width,
        "height": height,
        "fps": fps,
        "scale_quality": scale_quality,
        "project_name": project_requested,
        "output_filename": f"{_slug(project_requested, 'ai-full-video')}.mp4",
        "existing_refs": refs,
        "director_profile": director_profile,
        "media_profile": media_profile,
        "confirm_paid_api": confirm_paid,
        "render": body.get("render") is not False,
        "include_audio": body.get("include_audio") is not False,
        "include_narration": body.get("include_narration") is True,
        "narration_voice": _safe_text(body.get("narration_voice"), "", 240),
        "narration_timeout_seconds": _safe_int(
            body.get("narration_timeout_seconds"), 120, 10, 300
        ),
        "overwrite_existing": body.get("overwrite_existing") is True,
        "require_director": body.get("require_director") is True,
        "media_timeout_seconds": _safe_int(body.get("media_timeout_seconds"), 1200, 60, 3600),
        "plan": copy.deepcopy(body.get("plan")) if supplied_plan else None,
        "resume_assets": copy.deepcopy(body.get("resume_assets")) if isinstance(body.get("resume_assets"), dict) else {},
        "resumed_from": _safe_text(body.get("resumed_from"), "", 100),
    }
    return (
        request,
        _safe_text(body.get("director_api_key"), "", 32_768),
        _safe_text(body.get("media_api_key") or body.get("api_key"), "", 32_768),
    )


def submit_production(body: dict[str, Any]) -> dict[str, Any]:
    global _LATEST_JOB_ID
    request, director_key, media_key = _normalize_request(body)
    job_id = "ai_production_" + uuid.uuid4().hex[:16]
    now = time.time()
    job = {
        "id": job_id,
        "state": "queued",
        "stage": "queued",
        "terminal": False,
        "progress": 0.0,
        "created_at": now,
        "updated_at": now,
        "finished_at": None,
        "project_name": request["project_name"],
        "strategy": request["strategy"],
        "brief": request["brief"][:1200],
        "director_profile": _profile_summary(request["director_profile"]),
        "media_profile": _profile_summary(request["media_profile"]),
        "billing_confirmed": request["confirm_paid_api"],
        "render_requested": request["render"],
        "message": "",
        "error": "",
        "warnings": [],
        "plan": None,
        "director": {},
        "shots": [],
        "result": {},
        "resumable": False,
        "resumed_from": request.get("resumed_from", ""),
        "_request": request,
        "_director_api_key": director_key,
        "_media_api_key": media_key,
    }
    with _LOCK:
        _JOBS[job_id] = job
        _CANCEL[job_id] = threading.Event()
        _LATEST_JOB_ID = job_id
    try:
        future = _EXECUTOR.submit(_run_job, job_id, owner=f"ai-production:{job_id}")
    except AdmissionRejected as exc:
        _set_job(job_id, state="failed", error=str(exc))
        return {
            "ok": False,
            "status": exc.status,
            "error": str(exc),
            "retry_after": exc.retry_after,
            "job": get_job(job_id),
        }
    with _LOCK:
        _FUTURES[job_id] = future
    future.add_done_callback(lambda _future: _forget_future(job_id))
    return {"ok": True, "job": _public_job(job)}


def _forget_future(job_id: str) -> None:
    with _LOCK:
        _FUTURES.pop(job_id, None)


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
        for shot in job.get("shots") or []:
            child_id = str((shot or {}).get("media_job_id") or "") if isinstance(shot, dict) else ""
            if child_id:
                bridge_ai_media.cancel_job(child_id)
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
        job.pop("_director_api_key", None)
        job.pop("_media_api_key", None)
        return _public_job(job)


def resume_job(job_id: str, body: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        prior = _JOBS.get(str(job_id))
        if not prior:
            return {"ok": False, "status": 404, "error": "unknown full-video production job"}
        if prior.get("state") not in TERMINAL_STATES:
            return {"ok": False, "status": 409, "error": "production is still running"}
        request = copy.deepcopy(prior.get("_request") or {})
        plan = copy.deepcopy(prior.get("plan"))
        shot_rows = copy.deepcopy(prior.get("shots") or [])
    if not request or not isinstance(plan, dict):
        return {"ok": False, "status": 409, "error": "production has no resumable plan"}
    preserved: dict[str, Any] = {}
    for shot in shot_rows:
        if isinstance(shot, dict) and isinstance(shot.get("item"), dict) and shot["item"].get("path"):
            preserved[str(shot.get("id") or "")] = copy.deepcopy(shot["item"])
    payload = dict(request)
    payload.update({
        "plan": plan,
        "resume_assets": preserved,
        "resumed_from": str(job_id),
        "confirm_paid_api": body.get("confirm_paid_api") is True,
        "director_api_key": body.get("director_api_key") or "",
        "media_api_key": body.get("media_api_key") or body.get("api_key") or "",
        "overwrite_existing": False,
    })
    if isinstance(body.get("media_profile"), dict):
        payload["media_profile"] = body["media_profile"]
    if isinstance(body.get("director_profile"), dict):
        payload["director_profile"] = body["director_profile"]
    return submit_production(payload)


def capabilities() -> dict[str, Any]:
    return {
        "schema": "vme.ai.full-video.capabilities.v1",
        "strategies": sorted(STRATEGIES),
        "director_providers": ["codex_sdk", "grok_build", "openai_api", "xai_api", "openrouter", "lm_studio", "tq_server"],
        "media_providers": ["xai_api", "openai_api"],
        "shot_count": {"minimum": MIN_SHOTS, "maximum": MAX_SHOTS, "default": 5},
        "duration_seconds": {"minimum": 9, "maximum": 180, "default": 24},
        "render_qualities": ["fast", "hq", "auto"],
        "editable_project": True,
        "optional_render": True,
        "native_features": [
            "titles", "captions", "camera_motion", "looks", "transitions",
            "local_score", "sound_design", "optional_windows_narration",
        ],
        "partial_failure": "preserve-assets-and-save-replacement-slots",
        "resume": True,
        "billing_confirmation_required_for_online_api_work": True,
        "storage_root": str(Path(DATA_DIR).resolve()),
        "mutable_paths_inside_data_dir": True,
    }


def metrics() -> dict[str, Any]:
    with _LOCK:
        active = sum(1 for job in _JOBS.values() if job.get("state") not in TERMINAL_STATES)
    return {"active": active, "history": len(_JOBS), "executor": _EXECUTOR.metrics()}


def shutdown_jobs(timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.0, float(timeout))
    with _LOCK:
        for event in _CANCEL.values():
            event.set()
        for job in _JOBS.values():
            job.pop("_director_api_key", None)
            job.pop("_media_api_key", None)
        futures = list(_FUTURES.values())
    for future in futures:
        future.cancel()
    while any(not future.done() for future in futures) and time.monotonic() < deadline:
        time.sleep(0.025)
    _EXECUTOR.shutdown(wait=False, cancel_futures=True)
    pending = sum(1 for future in futures if not future.done())
    return {"ok": pending == 0, "pending": pending, "metrics": metrics()}
