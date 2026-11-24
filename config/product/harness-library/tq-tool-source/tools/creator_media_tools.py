"""Small, domain-oriented tools over the creator-suite endpoint contract."""
from __future__ import annotations

import copy
import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

from agent.agent_errors import CODE_UPSTREAM, CODE_VALIDATION, ToolError
from agent.agent_tools import register_tool
from tools.creator_suite_tools import creator_suite_request
from tools.media_mesh_tools import _companion_instance_catalog, _resolve_app


def _params(params_json: str) -> dict[str, Any]:
    raw = str(params_json or "").strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ToolError(
            CODE_VALIDATION, "params_json must be valid JSON", {"error": str(exc)},
        ) from exc
    if not isinstance(value, dict):
        raise ToolError(CODE_VALIDATION, "params_json must decode to an object")
    return value


def _canonicalize_video_clip(clip: Any) -> Any:
    """Normalize common model aliases into Video Maker's clip contract."""
    if not isinstance(clip, dict):
        return clip
    normalized = copy.deepcopy(clip)
    if not any(normalized.get(key) for key in ("path", "source_path", "file", "ref")):
        source = normalized.pop("source", None)
        if isinstance(source, str) and source.strip():
            normalized["path"] = source

    source_start = normalized.pop("source_start", None)
    source_duration = normalized.pop("source_duration", None)
    if source_start is not None:
        # Models often use start for timeline placement alongside explicit
        # source_* fields. Preserve that intent before canonicalizing trim.
        if "timeline_start" not in normalized and "start_at" not in normalized:
            timeline_start = normalized.pop("start", None)
            if timeline_start is not None:
                normalized["timeline_start"] = timeline_start
        normalized.setdefault("in_time", source_start)
    if source_duration is not None and "out_time" not in normalized:
        try:
            normalized["out_time"] = float(normalized.get("in_time", 0)) + float(source_duration)
        except (TypeError, ValueError):
            pass

    if str(normalized.get("type") or "").strip().lower() == "text":
        if "text_style" not in normalized and isinstance(normalized.get("style"), dict):
            normalized["text_style"] = normalized.pop("style")
        text_style = normalized.get("text_style")
        if isinstance(text_style, dict) and "align" not in text_style and "alignment" in text_style:
            text_style["align"] = text_style.pop("alignment")

    keyframes = normalized.get("keyframes")
    if isinstance(keyframes, dict):
        groups = []
        for prop, points in keyframes.items():
            if isinstance(points, dict) and "points" in points:
                group = copy.deepcopy(points)
                group.setdefault("property", str(prop))
            else:
                group = {"property": str(prop), "points": copy.deepcopy(points)}
            groups.append(group)
        normalized["keyframes"] = groups
    if isinstance(normalized.get("keyframes"), list):
        for group in normalized["keyframes"]:
            if not isinstance(group, dict) or not isinstance(group.get("points"), list):
                continue
            for point in group["points"]:
                if isinstance(point, dict) and "ease" not in point and "easing" in point:
                    point["ease"] = point.pop("easing")
    return normalized


def _canonicalize_video_editor_params(action: str, params: dict[str, Any]) -> dict[str, Any]:
    if action in {"project_render", "queue_render", "render"}:
        normalized = copy.deepcopy(params)
        render_aliases = {
            "scale": "scale_quality",
            "interpolation": "fps_interpolation",
        }
        for source, target in render_aliases.items():
            if target not in normalized and source in normalized:
                normalized[target] = normalized.pop(source)
        if normalized.get("fps_interpolation") is False:
            normalized["fps_interpolation"] = "off"
        elif normalized.get("fps_interpolation") is True:
            normalized["fps_interpolation"] = "auto"
        output_fields = {
            "width", "height", "fps", "filename", "fit_mode",
            "acceleration", "gpu_index", "threads", "scale_quality",
            "fps_interpolation", "auto_download_models", "upscale_model",
            "rife_model", "background",
        }
        flat_output = {
            key: normalized.pop(key)
            for key in tuple(normalized)
            if key in output_fields
        }
        if flat_output:
            existing = normalized.get("output")
            normalized["output"] = {
                **flat_output,
                **(copy.deepcopy(existing) if isinstance(existing, dict) else {}),
            }
        return normalized
    if action != "add_clips":
        return params
    normalized = copy.deepcopy(params)
    if "clip" in normalized:
        normalized["clip"] = _canonicalize_video_clip(normalized["clip"])
    if isinstance(normalized.get("clips"), list):
        normalized["clips"] = [
            _canonicalize_video_clip(clip) for clip in normalized["clips"]
        ]
    clips = []
    if isinstance(normalized.get("clip"), dict):
        clips.append(normalized["clip"])
    if isinstance(normalized.get("clips"), list):
        clips.extend(clip for clip in normalized["clips"] if isinstance(clip, dict))
    tracks = normalized.get("tracks")
    if not isinstance(tracks, list):
        tracks = []
        normalized["tracks"] = tracks
    track_fields = {
        "blend_mode": "blend_mode",
        "track_opacity": "opacity",
        "track_effects": "effects",
        "track_locked": "locked",
        "track_muted": "muted",
        "track_volume": "volume",
        "normalize_audio": "normalize_audio",
        "normalize_target": "normalize_target",
        "audio_quality": "audio_quality",
    }
    for clip in clips:
        projected = {
            target: copy.deepcopy(clip[source])
            for source, target in track_fields.items()
            if source in clip or (source == "blend_mode" and source in clip)
        }
        if not projected:
            continue
        projected["track"] = clip.get("track", 0)
        existing = next(
            (track for track in tracks if isinstance(track, dict)
             and track.get("track") == projected["track"]),
            None,
        )
        if existing is None:
            tracks.append(projected)
        else:
            existing.update(projected)
    return normalized


def _segment(value: str, name: str) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 240 or any(ch in text for ch in ("/", "\\", "\x00")):
        raise ToolError(CODE_VALIDATION, f"{name} is required and must be one path segment")
    return urllib.parse.quote(text, safe="-._~")


def _query_path(path: str, values: dict[str, Any]) -> str:
    query = {
        str(key): value for key, value in values.items()
        if value is not None and str(value) != ""
    }
    if not query:
        return path
    return path + "?" + urllib.parse.urlencode(query, doseq=True)


def _creator_capture_target(group: str, filename: str) -> Path:
    safe_filename = str(filename or "").strip()
    _segment(safe_filename, "filename")
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in {
        ".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a",
        ".srt", ".json", ".zip",
    }:
        raise ToolError(CODE_VALIDATION, "filename must be a supported creator artifact")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(safe_filename).stem)[:80] or "audio"
    root = Path(__file__).resolve().parents[1] / ".codex_tmp" / group
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    return root / f"{stem}_{stamp}_{time.time_ns() % 1_000_000:06d}{suffix}"


def _request(app: str, method: str, path: str, body: dict[str, Any] | None,
             *, allow_mutation: bool, allow_destructive: bool,
             timeout_s: float, form: dict[str, Any] | None = None,
             files: dict[str, Any] | None = None, save_to: str = "",
             overwrite: bool = False, instance_id: str = "") -> str:
    return creator_suite_request(
        app,
        method,
        path,
        body_json=json.dumps(body, ensure_ascii=False) if body is not None else "",
        form_json=json.dumps(form, ensure_ascii=False) if form is not None else "",
        files_json=json.dumps(files, ensure_ascii=False) if files is not None else "",
        save_to=save_to,
        overwrite=overwrite,
        allow_mutation=allow_mutation,
        allow_destructive=allow_destructive,
        instance_id=instance_id,
        timeout_s=timeout_s,
    )


def _require_success(raw: str, operation: str) -> str:
    """Turn a specialized app's non-2xx envelope into a real tool failure."""
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return raw
    if not isinstance(payload, dict) or payload.get("ok") is not False:
        return raw
    response = payload.get("response") if isinstance(payload.get("response"), dict) else {}
    data = response.get("data")
    detail = data.get("detail") if isinstance(data, dict) else data
    raise ToolError(
        CODE_UPSTREAM,
        f"{operation} failed",
        {
            "status": response.get("status"),
            "detail": detail,
            "path": payload.get("path"),
            "app_type": payload.get("app_type"),
        },
        retryable=False,
    )


def _moss_status_summary(raw: str) -> str:
    """Keep the MOSS status response focused instead of injecting every model."""
    try:
        payload = json.loads(raw)
        status = payload["response"]["data"]["status"]
    except (KeyError, TypeError, json.JSONDecodeError):
        return raw
    payload["response"]["data"] = {
        "status": {
            key: status.get(key)
            for key in ("moss_sfx", "moss_tts")
            if key in status
        }
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _moss_workers_summary(raw: str) -> str:
    try:
        payload = json.loads(raw)
        workers = payload["response"]["data"]["workers"]
    except (KeyError, TypeError, json.JSONDecodeError):
        return raw
    payload["response"]["data"]["workers"] = [
        worker for worker in workers
        if isinstance(worker, dict) and str(worker.get("model") or "").startswith("moss_")
    ]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _enrich_download_with_media_detail(
    raw: str, timeout_s: float, instance_id: str = "",
) -> str:
    """Attach MediaBuddy's absolute Canvas path to a completed download."""
    try:
        payload = json.loads(raw)
        record = payload["response"]["data"]["data"]
        media_id = str(record.get("id") or "").strip()
    except (KeyError, TypeError, json.JSONDecodeError):
        return raw
    if not media_id:
        return raw
    detail_raw = _request(
        "mediabuddy", "GET", f"/api/v1/images/{_segment(media_id, 'media_id')}", None,
        allow_mutation=False, allow_destructive=False,
        instance_id=instance_id, timeout_s=timeout_s,
    )
    try:
        detail = json.loads(detail_raw)
        record["artifact_detail"] = detail["response"]["data"]["data"]
        canvas_paths = detail.get("canvas_paths")
        if isinstance(canvas_paths, list) and canvas_paths:
            payload["canvas_paths"] = canvas_paths
    except (KeyError, TypeError, json.JSONDecodeError):
        return raw
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


@register_tool(
    "real_media",
    "Search, inspect, download, organize, and AI-describe real images or videos "
    "through Media Buddy while preserving source and inferred-metadata provenance.",
    category="apps",
    parallel_safe=False,
)
def real_media(
    action: str,
    instance_id: str = "",
    query: str = "",
    media_id: str = "",
    task_id: str = "",
    topic_id: str = "",
    kind: str = "",
    url: str = "",
    source: str = "",
    source_id: str = "",
    source_page_url: str = "",
    author_name: str = "",
    author_url: str = "",
    params_json: str = "",
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 120.0,
) -> str:
    """Perform one reviewed Media Buddy workflow operation."""
    selected = str(action or "").strip().lower()
    params = _params(params_json)
    method = "GET"
    path = ""
    body: dict[str, Any] | None = None
    if selected == "status":
        path = "/api/v1/status"
    elif selected == "stats":
        path = "/api/v1/stats"
    elif selected == "quota":
        path = "/api/v1/quota"
    elif selected == "list":
        path = _query_path("/api/v1/images", {**params, "kind": kind or params.get("kind")})
    elif selected == "get":
        path = f"/api/v1/images/{_segment(media_id, 'media_id')}"
    elif selected == "update":
        method, path, body = "PUT", f"/api/v1/images/{_segment(media_id, 'media_id')}", params
    elif selected == "batch_delete":
        method, path, body = "POST", "/api/v1/images/delete", params
    elif selected == "search":
        method, path = "POST", "/api/v1/search"
        body = {**params, "query": query or params.get("query", "")}
        if kind:
            body["kind"] = kind
    elif selected == "source_search":
        source_name = str(source or params.pop("source", "")).strip().lower()
        params.pop("source", None)
        _segment(source_name, "source")
        if source_name not in {"pixabay", "pexels", "unsplash"}:
            raise ToolError(CODE_VALIDATION, "unsupported MediaBuddy search source", {
                "source": source_name,
                "allowed": ["pixabay", "pexels", "unsplash"],
            })
        filters = params.pop("filters", {})
        if not isinstance(filters, dict):
            raise ToolError(CODE_VALIDATION, "params_json.filters must be an object")
        filters = {**filters, **params}
        method, path = "POST", "/api/v1/search"
        body = {
            "query": query or filters.pop("query", ""),
            "sources": {source_name: 1},
            "kind": kind or filters.pop("kind", "photo"),
            "filters": filters,
        }
    elif selected == "query_library":
        method, path, body = "POST", "/api/v1/images/query", params
        if query:
            body.setdefault("query", query)
        if kind:
            body.setdefault("kind", kind)
    elif selected == "download":
        method, path, body = "POST", "/api/v1/download", dict(params)
        selected_url = str(url or body.get("url") or "").strip()
        if not selected_url:
            raise ToolError(CODE_VALIDATION, (
                "url is required for a single MediaBuddy download; pass the selected "
                "search result's download URL, not its library media_id"
            ))
        body["url"] = selected_url
        for key, value in {
            "source": source,
            "source_id": source_id,
            "source_page_url": source_page_url,
            "author_name": author_name,
            "author_url": author_url,
            "kind": kind,
            "query": query,
        }.items():
            if str(value or "").strip():
                body[key] = value
    elif selected == "download_batch":
        method, path, body = "POST", "/api/v1/download/batch", params
    elif selected == "task":
        path = f"/api/v1/tasks/{_segment(task_id, 'task_id')}"
    elif selected == "topics":
        path = "/api/v1/topics"
    elif selected == "create_topic":
        method, path, body = "POST", "/api/v1/topics", params
    elif selected == "topic":
        path = f"/api/v1/topics/{_segment(topic_id, 'topic_id')}"
    elif selected == "topic_more":
        method = "POST"
        path = f"/api/v1/topics/{_segment(topic_id, 'topic_id')}/more"
        body = params
    elif selected == "topic_rename":
        method, path, body = "PUT", f"/api/v1/topics/{_segment(topic_id, 'topic_id')}", params
    elif selected == "topic_reset":
        method, path, body = "POST", f"/api/v1/topics/{_segment(topic_id, 'topic_id')}/reset", params
    elif selected == "topic_delete":
        method, path = "DELETE", f"/api/v1/topics/{_segment(topic_id, 'topic_id')}"
    elif selected == "topic_images":
        path = f"/api/v1/topics/{_segment(topic_id, 'topic_id')}/images"
    elif selected == "vision_status":
        path = "/api/v1/vision/status"
    elif selected == "vision_load":
        method, path, body = "POST", "/api/v1/vision/load", params
    elif selected == "vision_unload":
        method, path, body = "POST", "/api/v1/vision/unload", params
    elif selected == "analyze":
        method = "POST"
        path = f"/api/v1/vision/analyze/{_segment(media_id, 'media_id')}"
        body = params
    elif selected == "analyze_path":
        method, path, body = "POST", "/api/v1/vision/analyze", params
    elif selected in {
        "search_download", "download_analyze", "analyze_unprocessed",
        "smart_analyze", "search_download_analyze",
    }:
        method = "POST"
        path = "/api/v1/combo/" + selected.replace("_", "-")
        body = params
        if query:
            body.setdefault("query", query)
        if kind:
            body.setdefault("kind", kind)
    elif selected == "delete":
        method = "DELETE"
        path = f"/api/v1/images/{_segment(media_id, 'media_id')}"
    else:
        raise ToolError(CODE_VALIDATION, "unsupported real-media action", {
            "action": action,
            "allowed": [
                "status", "stats", "quota", "list", "get", "update",
                "batch_delete", "search", "source_search", "query_library",
                "download", "download_batch", "task",
                "topics", "create_topic", "topic", "topic_more",
                "topic_rename", "topic_reset", "topic_delete",
                "topic_images", "vision_status", "vision_load",
                "vision_unload", "analyze", "analyze_path",
                "search_download", "download_analyze", "analyze_unprocessed",
                "smart_analyze", "search_download_analyze", "delete",
            ],
        })
    raw = _request(
        "mediabuddy", method, path, body,
        allow_mutation=allow_mutation,
        allow_destructive=allow_destructive,
        instance_id=instance_id,
        timeout_s=timeout_s,
    )
    if selected == "download" and str(raw or "").strip():
        return _enrich_download_with_media_detail(raw, timeout_s, instance_id)
    return raw


@register_tool(
    "speech_media",
    "Inspect models and voices, synthesize or transcribe speech, process audio, "
    "and track outputs through TTS Server. The speech specialist may compare "
    "Omni separately when both backends fit.",
    category="apps",
    parallel_safe=False,
)
def speech_media(
    action: str,
    instance_id: str = "",
    backend: str = "tts",
    model: str = "",
    text: str = "",
    voice: str = "",
    job_id: str = "",
    filename: str = "",
    file_path: str = "",
    save_to: str = "",
    overwrite: bool = False,
    params_json: str = "",
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 600.0,
) -> str:
    """Perform one typed TTS Server or Omni speech/audio operation."""
    selected = str(action or "").strip().lower()
    selected_backend = str(backend or "tts").strip().lower().replace("-", "_")
    params = _params(params_json)
    if selected_backend in {"omni", "omni_studio"}:
        if selected == "status":
            return _request(
                "omni", "GET", "/api/capabilities", None,
                allow_mutation=allow_mutation,
                allow_destructive=allow_destructive,
                instance_id=instance_id,
                timeout_s=timeout_s,
            )
        if selected in {"generate", "openai_speech"}:
            path = "/v1/audio/speech" if selected == "openai_speech" else (
                f"/api/tts/{_segment(model, 'model')}"
            )
            body = dict(params)
            if text:
                body.setdefault("input" if selected == "openai_speech" else "text", text)
            if voice:
                body.setdefault("voice", voice)
            return _request(
                "omni", "POST", path, body,
                allow_mutation=allow_mutation,
                allow_destructive=allow_destructive,
                instance_id=instance_id,
                timeout_s=timeout_s,
                save_to=save_to,
                overwrite=overwrite,
            )
        if selected in {"transcribe", "openai_transcribe"}:
            if not str(file_path or "").strip():
                raise ToolError(CODE_VALIDATION, "file_path is required for transcription")
            path = "/v1/audio/transcriptions" if selected == "openai_transcribe" else (
                f"/api/stt/{_segment(model, 'model')}"
            )
            return _request(
                "omni", "POST", path, None,
                allow_mutation=allow_mutation,
                allow_destructive=allow_destructive,
                instance_id=instance_id,
                timeout_s=timeout_s,
                form=params,
                files={"file": file_path},
            )
        raise ToolError(CODE_VALIDATION, "unsupported Omni speech action", {
            "action": action,
            "allowed": ["status", "generate", "openai_speech", "transcribe", "openai_transcribe"],
        })
    if selected_backend not in {"tts", "tts_server"}:
        raise ToolError(CODE_VALIDATION, "backend must be tts or omni")
    method = "GET"
    path = ""
    body: dict[str, Any] | None = None
    if selected == "status":
        path = "/api/capabilities"
    elif selected == "ready":
        path = "/api/ready"
    elif selected == "models":
        path = "/api/models/status"
    elif selected == "voices":
        path = "/api/voices"
    elif selected == "model_voices":
        path = f"/api/tts/{_segment(model, 'model')}/voices"
    elif selected == "model_schema":
        path = f"/api/schema/tts/{_segment(model, 'model')}"
    elif selected in {"model_capabilities", "capabilities"}:
        path = f"/api/tts/{_segment(model, 'model')}/capabilities"
    elif selected == "schema":
        path = "/api/schema/tts"
    elif selected == "workers":
        path = "/api/workers"
    elif selected in {"generate", "submit"}:
        method = "POST"
        suffix = "/submit" if selected == "submit" else ""
        path = f"/api/tts/{_segment(model, 'model')}{suffix}"
        body = dict(params)
        if text:
            body["text"] = text
        if voice:
            body.setdefault("voice", voice)
    elif selected == "jobs":
        path = "/api/jobs"
    elif selected == "job":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}"
    elif selected == "output":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/output"
    elif selected == "output_info":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/output/info"
    elif selected == "verification":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/verification"
    elif selected == "job_manifest":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/manifest"
    elif selected == "job_zip":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/zip"
    elif selected == "job_srt":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/srt"
    elif selected == "job_srt_timing":
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/srt/timing"
    elif selected in {"capture", "capture_srt", "capture_timing"}:
        safe_job = _segment(job_id, "job_id")
        if selected == "capture":
            path = f"/api/jobs/{safe_job}/output"
            chosen_name = filename or f"speech_{safe_job}.wav"
        elif selected == "capture_srt":
            path = f"/api/jobs/{safe_job}/srt"
            chosen_name = filename or f"speech_{safe_job}.srt"
        else:
            path = f"/api/jobs/{safe_job}/srt/timing"
            chosen_name = filename or f"speech_{safe_job}_timing.json"
        target = _creator_capture_target("tts_outputs", chosen_name)
        raw = _request(
            "tts", "GET", path, None,
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            instance_id=instance_id,
            timeout_s=timeout_s,
            save_to=str(target),
        )
        return _require_success(raw, f"TTS Server {selected}")
    elif selected == "generate_srt":
        method, path, body = "POST", f"/api/jobs/{_segment(job_id, 'job_id')}/srt", params
    elif selected == "recover_job":
        method, path, body = "POST", f"/api/jobs/{_segment(job_id, 'job_id')}/recover", params
    elif selected == "rerun_chunk":
        chunk_idx = params.pop("chunk_idx", None)
        if not isinstance(chunk_idx, int) or chunk_idx < 0:
            raise ToolError(CODE_VALIDATION, "params_json.chunk_idx must be a non-negative integer")
        method = "POST"
        path = f"/api/jobs/{_segment(job_id, 'job_id')}/chunks/{chunk_idx}/rerun"
        body = params
    elif selected == "delete_job":
        method, path = "POST", "/api/jobs/delete"
        body = {**params, "job_ids": [_segment(job_id, "job_id")]}
    elif selected == "delete_jobs":
        method, path, body = "POST", "/api/jobs/delete", params
    elif selected == "cancel":
        method = "POST"
        path = f"/api/tts/{_segment(model, 'model')}/cancel"
        body = params
    elif selected == "transcribe":
        if not str(file_path or "").strip():
            raise ToolError(CODE_VALIDATION, "file_path is required for transcription")
        method, path, body = "POST", "/api/transcribe", None
    elif selected == "voice_transcribe":
        method = "POST"
        path = f"/api/voices/{_segment(voice, 'voice')}/transcribe"
        body = params
    elif selected == "audio_effects":
        path = "/api/audio/effects"
    elif selected == "audio_peaks":
        method, path, body = "POST", "/api/audio/peaks", params
    elif selected == "audio_render":
        method, path, body = "POST", "/api/audio/render", params
    elif selected == "audio_edit":
        path = f"/api/audio/edits/{_segment(job_id, 'job_id')}"
    elif selected == "voice_info":
        path = f"/api/voices/{_segment(voice, 'voice')}/info"
    elif selected == "voice_rename":
        method, path, body = "POST", f"/api/voices/{_segment(voice, 'voice')}/rename", params
    elif selected == "dryrun":
        method = "POST"
        path = f"/api/tts/{_segment(model, 'model')}/dryrun"
        body = dict(params)
        if text:
            body["text"] = text
        if voice:
            body.setdefault("voice", voice)
    elif selected == "whisper":
        path = "/api/whisper"
    elif selected in {"load_whisper", "unload_whisper"}:
        method = "POST"
        path = f"/api/whisper/{_segment(model, 'model')}/" + (
            "load" if selected == "load_whisper" else "unload"
        )
        body = params
    elif selected == "load_model":
        method = "POST"
        path = f"/api/models/{_segment(model, 'model')}/load"
        body = params
    elif selected == "unload_model":
        method = "POST"
        path = f"/api/models/{_segment(model, 'model')}/unload"
        body = params
    else:
        raise ToolError(CODE_VALIDATION, "unsupported speech action", {
            "action": action,
            "allowed": [
                "status", "ready", "models", "voices", "model_voices",
                "workers", "generate", "submit", "jobs", "job", "output",
                "output_info", "verification", "job_manifest", "job_zip",
                "job_srt", "job_srt_timing", "capture", "capture_srt",
                "capture_timing", "generate_srt", "recover_job",
                "rerun_chunk", "delete_job", "delete_jobs", "cancel", "transcribe",
                "voice_transcribe", "audio_effects", "audio_peaks",
                "audio_render", "audio_edit", "voice_info", "voice_rename",
                "schema", "model_schema", "model_capabilities", "capabilities", "dryrun",
                "whisper", "load_whisper", "unload_whisper",
                "load_model", "unload_model",
            ],
        })
    form = None
    files = None
    if selected == "transcribe":
        form, files = params, {"file": file_path}
    elif selected in {"generate", "submit"} and str(file_path or "").strip():
        form, files, body = dict(body or {}), {"reference_audio": file_path}, None
    raw = _request(
        "tts", method, path, body,
        allow_mutation=allow_mutation,
        allow_destructive=allow_destructive,
        instance_id=instance_id,
        timeout_s=timeout_s,
        form=form,
        files=files,
        save_to=(save_to if selected in {
            "output", "job_srt", "job_srt_timing", "job_zip",
        } else ""),
        overwrite=overwrite,
    )
    return _require_success(raw, f"TTS Server {selected}")


@register_tool(
    "omni_audio",
    "Create and manage music, sound effects, and audio through Omni Audio Lab, "
    "ACE Step, or MOSS using one bounded engine/action contract.",
    category="apps",
    parallel_safe=False,
)
def omni_audio(
    action: str,
    instance_id: str = "",
    engine: str = "audio_lab",
    job_id: str = "",
    worker_id: str = "",
    filename: str = "",
    sa_variant: str = "",
    clap_variant: str = "",
    vae_variant: str = "",
    device: str = "",
    prompt: str = "",
    negative_prompt: str = "",
    duration_s: float = 0.0,
    steps: int = 0,
    cfg_scale: float = -1.0,
    sampler: str = "",
    seed: int = -1,
    params_json: str = "",
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 900.0,
) -> str:
    """Perform one typed Omni audio-generation operation."""
    selected = str(action or "").strip().lower()
    selected_engine = str(engine or "audio_lab").strip().lower().replace("-", "_")
    params = _params(params_json)
    for key, value in {
        "sa_variant": sa_variant,
        "clap_variant": clap_variant,
        "vae_variant": vae_variant,
        "device": device,
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "sampler": sampler,
    }.items():
        if str(value or "").strip():
            params[key] = value
    if float(duration_s or 0) > 0:
        params["duration_s"] = float(duration_s)
    if int(steps or 0) > 0:
        params["steps"] = int(steps)
    if float(cfg_scale) >= 0:
        params["cfg_scale"] = float(cfg_scale)
    if int(seed) >= 0:
        params["seed"] = int(seed)
    if selected_engine == "moss":
        if selected == "status":
            raw = _require_success(_request(
                "omni", "GET", "/api/setup/status", None,
                allow_mutation=False,
                allow_destructive=False,
                instance_id=instance_id,
                timeout_s=timeout_s,
            ), "Omni MOSS installation status")
            return _moss_status_summary(raw)
        if selected == "workers":
            raw = _require_success(_request(
                "omni", "GET", "/api/workers", None,
                allow_mutation=False,
                allow_destructive=False,
                instance_id=instance_id,
                timeout_s=timeout_s,
            ), "Omni MOSS worker listing")
            return _moss_workers_summary(raw)
        if selected == "unload":
            selected_worker = _segment(worker_id, "worker_id")
            return _require_success(_request(
                "omni", "DELETE", f"/api/workers/{selected_worker}", None,
                allow_mutation=allow_mutation,
                allow_destructive=allow_destructive,
                instance_id=instance_id,
                timeout_s=timeout_s,
            ), "Omni MOSS worker unload")
        if selected not in {"sfx", "generate"}:
            raise ToolError(
                CODE_VALIDATION,
                "MOSS supports status, workers, unload, sfx, and generate actions",
                {"allowed": ["status", "workers", "unload", "sfx", "generate"]},
            )
        if "duration_s" in params:
            params["seconds"] = params.pop("duration_s")
        target = _creator_capture_target("omni_audio_outputs", filename or "moss_sfx.wav")
        return _require_success(_request(
            "omni", "POST", "/api/moss/sfx", params,
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            instance_id=instance_id,
            timeout_s=timeout_s,
            save_to=str(target),
        ), "Omni MOSS sound-effect generation")
    if selected_engine not in {"audio_lab", "ace_step"}:
        raise ToolError(CODE_VALIDATION, "engine must be audio_lab, ace_step, or moss")
    prefix = "/api/" + selected_engine
    method = "GET"
    path = ""
    body: dict[str, Any] | None = None
    simple_get = {"status", "state", "jobs", "progress"}
    common_post = {"load", "unload", "cancel", "generate", "generate-ranked", "a2a"}
    engine_post = {
        "audio_lab": common_post | {"inpaint", "uncond", "score"},
        "ace_step": common_post | {
            "analyze", "edit", "extend", "cover", "repaint",
            "vocal2bgm", "lyric2vocal", "text2samples",
        },
    }
    engine_extra = {
        "audio_lab": {
            "workers", "samplers", "vae_encode", "vae_decode", "vae_reconstruct",
        },
        "ace_step": {"enums", "lora_list", "lora_attach", "lora_detach"},
    }
    if selected in simple_get:
        path = f"{prefix}/{selected}"
    elif selected in engine_post[selected_engine]:
        method, path, body = "POST", f"{prefix}/{selected}", params
    elif selected in {"output", "outputs"}:
        path = f"{prefix}/outputs/{_segment(job_id, 'job_id')}"
    elif selected in {"capture", "output_file"}:
        safe_job = _segment(job_id, "job_id")
        safe_filename = _segment(filename, "filename")
        target = _creator_capture_target("omni_audio_outputs", filename)
        return _require_success(_request(
            "omni", "GET", f"{prefix}/outputs/{safe_job}/{safe_filename}", None,
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            instance_id=instance_id,
            timeout_s=timeout_s,
            save_to=str(target),
        ), f"Omni {selected_engine} artifact capture")
    elif selected == "delete_job":
        method = "DELETE"
        path = f"{prefix}/jobs/{_segment(job_id, 'job_id')}"
    elif selected == "zip":
        path = f"{prefix}/zip/{_segment(job_id, 'job_id')}"
    elif selected_engine == "audio_lab" and selected in {"workers", "samplers"}:
        path = f"{prefix}/{selected}"
    elif selected_engine == "audio_lab" and selected in {
        "vae_encode", "vae_decode", "vae_reconstruct",
    }:
        method = "POST"
        path, body = f"{prefix}/vae/{selected.removeprefix('vae_')}", params
    elif selected_engine == "ace_step" and selected in {"enums", "lora_list"}:
        path = f"{prefix}/enums" if selected == "enums" else f"{prefix}/lora/list"
    elif selected_engine == "ace_step" and selected in {"lora_attach", "lora_detach"}:
        method = "POST"
        path, body = f"{prefix}/lora/{selected.removeprefix('lora_')}", params
    else:
        raise ToolError(CODE_VALIDATION, "unsupported Omni audio action", {
            "action": action,
            "allowed": sorted(
                simple_get | engine_post[selected_engine] | engine_extra[selected_engine]
                | {"output", "outputs", "capture", "output_file", "delete_job", "zip"}
            ),
            "engine": selected_engine,
        })
    return _require_success(_request(
        "omni", method, path, body,
        allow_mutation=allow_mutation,
        allow_destructive=allow_destructive,
        instance_id=instance_id,
        timeout_s=timeout_s,
    ), f"Omni {selected_engine} {selected}")


@register_tool(
    "video_media",
    "Generate or edit images and generate, animate, edit, or extend video "
    "through Video Maker Editor's saved xAI/OpenAI media connections.",
    category="apps",
    parallel_safe=False,
)
def video_media(
    action: str,
    instance_id: str = "",
    job_id: str = "",
    params_json: str = "",
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 900.0,
) -> str:
    """Perform one narrow Video Maker AI-media operation."""
    selected = str(action or "").strip().lower()
    params = _params(params_json)
    if selected == "capabilities":
        method, path, body = "GET", "/api/ai/media/capabilities", None
    elif selected == "jobs":
        method, path, body = "GET", "/api/ai/media/jobs", None
    elif selected == "generate":
        method, path, body = "POST", "/api/ai/media/generate", params
    elif selected in {"job", "cancel"}:
        path = f"/api/ai/media/jobs/{_segment(job_id, 'job_id')}"
        if selected == "job":
            method, body = "GET", None
        else:
            method, path, body = "POST", path + "/cancel", params
    else:
        raise ToolError(CODE_VALIDATION, "unsupported Video Maker media action", {
            "action": action,
            "allowed": ["capabilities", "jobs", "generate", "job", "cancel"],
        })
    return _request(
        "video", method, path, body,
        allow_mutation=allow_mutation,
        allow_destructive=allow_destructive,
        instance_id=instance_id,
        timeout_s=timeout_s,
    )


@register_tool(
    "video_editor",
    "Inspect, validate, compile, mutate, save, and render Video Maker Editor "
    "projects through a small timeline-oriented action surface. Media probes "
    "use register_media {paths:[...]}, thumbnail {ref,time,width?}, waveform "
    "{ref,count}, and audio_analysis {ref}; copy returned ref values exactly. Use action=instances and "
    "bind instance_id when multiple Video Maker runtimes are open.",
    category="apps",
    parallel_safe=False,
)
def video_editor(
    action: str,
    project_id: str = "",
    job_id: str = "",
    instance_id: str = "",
    params_json: str = "",
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 900.0,
) -> str:
    """Perform one reviewed Video Maker Editor project/render operation."""
    selected = str(action or "").strip().lower()
    if selected == "instances":
        app = _resolve_app("video")
        return json.dumps({
            "ok": True,
            "app_type": "video",
            "instances": _companion_instance_catalog(app, "video"),
        }, ensure_ascii=False, separators=(",", ":"))
    params = _canonicalize_video_editor_params(selected, _params(params_json))
    method = "GET"
    path = ""
    body: dict[str, Any] | None = None
    get_paths = {
        "status": "/api/live",
        "ready": "/api/ready",
        "capabilities": "/api/capabilities",
        "project_schema": "/api/project/schema",
        "project_catalog": "/api/project/catalog",
        "current": "/api/project/current",
        "project_files": "/api/project/files",
        "render_jobs": "/api/render/jobs",
        "media_refs": "/api/media/refs",
        "exports": "/api/exports",
        "production_capabilities": "/api/ai/production/capabilities",
        "production_jobs": "/api/ai/production/jobs",
        "ai_media_capabilities": "/api/ai/media/capabilities",
        "ai_media_jobs": "/api/ai/media/jobs",
        "beat_jobs": "/api/beats/analyze/jobs",
        "audio_styles": "/api/audio/styles",
        "audio_setup_status": "/api/audio/setup_status",
        "audio_install_status": "/api/audio/install_status",
        "audio_soundfonts": "/api/audio/soundfonts",
        "ai_skills": "/api/ai/skills",
        "ai_orchestrator_tools": "/api/ai/orchestrator/tools",
        "ai_orchestrator_jobs": "/api/ai/orchestrator/jobs",
    }
    post_paths = {
        "validate": "/api/project/validate",
        "draft": "/api/project/draft",
        "set_current": "/api/project/current",
        "save": "/api/project/save",
        "patch": "/api/project/patch",
        "load": "/api/project/load",
        "import_project": "/api/project/import",
        "relink": "/api/project/relink",
        "add_clips": "/api/project/clips/add",
        "import_subtitles": "/api/project/subtitles/import",
        "project_render": "/api/project/render",
        "render": "/api/render",
        "queue_render": "/api/render/jobs",
        "register_media": "/api/media/register",
        "thumbnail": "/api/media/thumbnail",
        "waveform": "/api/media/waveform",
        "audio_analysis": "/api/media/audio-analysis",
        "production_start": "/api/ai/production",
        "ai_media_generate": "/api/ai/media/generate",
        "beats_manual": "/api/beats/manual",
        "beats_analyze": "/api/beats/analyze",
        "beat_reactors_apply": "/api/project/beat_reactors/apply",
        "audio_generate": "/api/audio/generate",
        "audio_generate_random": "/api/audio/generate_random",
        "ai_plan": "/api/ai/orchestrator/plan",
        "ai_apply": "/api/ai/orchestrator/apply",
        "ai_orchestrator_start": "/api/ai/orchestrator/jobs",
        "shutdown": "/api/shutdown",
    }
    if selected in get_paths:
        path = get_paths[selected]
        if project_id:
            path = _query_path(path, {"project_id": project_id})
    elif selected in post_paths:
        method, path, body = "POST", post_paths[selected], params
        if project_id:
            body.setdefault("project_id", project_id)
            if selected in {
                "load", "save", "relink", "add_clips", "import_subtitles",
                "validate", "project_render", "render", "queue_render",
                "beat_reactors_apply",
            }:
                # Video Maker's named-project routes use `name`; keep the
                # generic project_id too for forward compatibility, but make
                # the typed field effective against the current API instead
                # of silently falling back to the current project.
                body.setdefault("name", project_id)
    elif selected == "render_job":
        path = f"/api/render/jobs/{_segment(job_id, 'job_id')}"
    elif selected in {"cancel_render", "retry_render"}:
        method = "POST"
        suffix = "cancel" if selected == "cancel_render" else "retry"
        path = f"/api/render/jobs/{_segment(job_id, 'job_id')}/{suffix}"
        body = params
    elif selected in {"production_job", "cancel_production", "resume_production"}:
        production_job = _segment(job_id, "job_id")
        path = f"/api/ai/production/jobs/{production_job}"
        if selected != "production_job":
            method = "POST"
            path += "/cancel" if selected == "cancel_production" else "/resume"
            body = params
    elif selected in {"ai_media_job", "cancel_ai_media"}:
        media_job = _segment(job_id, "job_id")
        path = f"/api/ai/media/jobs/{media_job}"
        if selected == "cancel_ai_media":
            method, path, body = "POST", path + "/cancel", params
    elif selected in {"beat_job", "cancel_beat_job"}:
        beat_job = _segment(job_id, "job_id")
        path = f"/api/beats/analyze/jobs/{beat_job}"
        if selected == "cancel_beat_job":
            method, path, body = "POST", path + "/cancel", params
    elif selected in {"ai_orchestrator_job", "cancel_ai_orchestrator"}:
        orchestrator_job = _segment(job_id, "job_id")
        path = f"/api/ai/orchestrator/jobs/{orchestrator_job}"
        if selected == "cancel_ai_orchestrator":
            method, path, body = "POST", path + "/cancel", params
    elif selected == "delete_project":
        method, path, body = "POST", "/api/project/delete", params
        if project_id:
            body.setdefault("project_id", project_id)
            body.setdefault("name", project_id)
    else:
        raise ToolError(CODE_VALIDATION, "unsupported video-editor action", {
            "action": action,
            "allowed": sorted(set(get_paths) | set(post_paths) | {
                "render_job", "cancel_render", "retry_render", "delete_project",
                "production_job", "cancel_production", "resume_production",
                "ai_media_job", "cancel_ai_media", "beat_job", "cancel_beat_job",
                "ai_orchestrator_job", "cancel_ai_orchestrator",
            }),
        })
    # These are read-only POSTs in Video Maker Editor. Validation normalizes and
    # checks a project copy, while thumbnail and waveform probe media (and may
    # populate rebuildable caches); none changes the user's project or source
    # media. The generic creator-suite transport conservatively gates every
    # non-GET request, so authorize these reviewed probes internally instead of
    # falsely requiring the caller to opt into mutation.
    read_only_posts = {"validate", "thumbnail", "waveform", "audio_analysis"}
    transport_allow_mutation = allow_mutation or selected in read_only_posts
    return _request(
        "video", method, path, body,
        allow_mutation=transport_allow_mutation,
        allow_destructive=allow_destructive,
        instance_id=instance_id,
        timeout_s=timeout_s,
    )


__all__ = ["omni_audio", "real_media", "speech_media", "video_editor", "video_media"]
