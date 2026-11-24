"""TTS-to-project workflow helpers.

This module turns generated speech into editor-ready media items and optional
timeline clips. It deliberately keeps HTTP details out so bridge routes and
tests can exercise the same code path.
"""
from __future__ import annotations

import copy
import concurrent.futures
import contextlib
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import bridge_project
import bridge_storage
import bridge_tts
import bridge_tts_providers
import bridge_tts_settings
from bridge_core import CACHE_DIR, log, register_ref
from bridge_reliability import (
    BoundedExecutor,
    bounded_payload,
    env_float,
    env_int,
    redact_text,
    standardize_job_snapshot,
    utc_now,
)


def _safe_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    if value is None:
        return default
    return bool(value)


def _float_value(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int_value(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _safe_message(value: Any, max_chars: int = 2_048) -> str:
    if isinstance(value, BaseException):
        value = f"{type(value).__name__}: {value}"
    return redact_text(value, max_chars=max_chars)


def _load_project(body: dict[str, Any]) -> tuple[dict[str, Any], Path | None, bool]:
    if isinstance(body.get("project"), dict):
        project = copy.deepcopy(body["project"])
        project_dir = bridge_project.project_dir_for_locator(
            body.get("project_path") or body.get("path"),
            body.get("name"),
        )
        return project, project_dir, False
    if body.get("name") or body.get("path") or body.get("project_path"):
        project, recovered = bridge_project.load_project_with_recovery(
            body.get("path") or body.get("project_path"),
            body.get("name"),
        )
        project_dir = bridge_project.project_dir_for_locator(
            body.get("path") or body.get("project_path"),
            body.get("name"),
        )
        return copy.deepcopy(project), project_dir, recovered
    project, recovered = bridge_project.load_project_with_recovery()
    return copy.deepcopy(project), None, recovered


def _timeline(project: dict[str, Any]) -> dict[str, Any]:
    timeline = project.setdefault("timeline", {})
    if not isinstance(timeline, dict):
        timeline = {}
        project["timeline"] = timeline
    timeline.setdefault("clips", [])
    timeline.setdefault("tracks", [])
    return timeline


def _find_text_source(project: dict[str, Any], body: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    text = str(body.get("text") or body.get("script") or "").strip()
    if text:
        return text, None
    timeline = _timeline(project)
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    clip_id = str(body.get("text_clip_id") or body.get("clip_id") or "").strip()
    if clip_id:
        for clip in clips:
            if isinstance(clip, dict) and str(clip.get("id") or "") == clip_id:
                text = str(clip.get("text") or "").strip()
                if clip.get("type") == "text" and text:
                    return text, clip
                raise ValueError(f"text clip has no script: {clip_id}")
        raise ValueError(f"text clip not found: {clip_id}")
    if body.get("clip_index") is not None:
        idx = _int_value(body.get("clip_index"), -1)
        if 0 <= idx < len(clips) and isinstance(clips[idx], dict):
            clip = clips[idx]
            text = str(clip.get("text") or "").strip()
            if clip.get("type") == "text" and text:
                return text, clip
        raise ValueError(f"text clip index not found or invalid: {idx}")
    raise ValueError("provide text, script, text_clip_id, clip_id, or clip_index")


def _placement(body: dict[str, Any]) -> dict[str, Any]:
    placement = body.get("placement") if isinstance(body.get("placement"), dict) else {}
    merged = dict(placement)
    for key in (
        "add_audio_clip", "audio_track", "start_at", "timeline_start",
        "import_srt_as_text", "subtitle_track", "replace_subtitles",
        "replace_source_text", "replace_subtitles_scope", "keep_source_text",
        "text_style", "save_current",
    ):
        if key in body:
            merged[key] = body[key]
    return merged


def _track_by_id(project: dict[str, Any]) -> dict[int, dict[str, Any]]:
    tracks = _timeline(project).setdefault("tracks", [])
    if not isinstance(tracks, list):
        tracks = []
        _timeline(project)["tracks"] = tracks
    out: dict[int, dict[str, Any]] = {}
    for track in tracks:
        if isinstance(track, dict):
            out[_int_value(track.get("track"), 0)] = track
    return out


def _choose_audio_track(project: dict[str, Any], placement: dict[str, Any]) -> tuple[int, bool]:
    if placement.get("audio_track") not in (None, ""):
        return max(0, min(200, _int_value(placement.get("audio_track"), 0))), True
    tracks = _track_by_id(project)
    for track_id, track in sorted(tracks.items()):
        if track.get("type") == "audio":
            return track_id, False
    return (max(tracks.keys()) + 1 if tracks else 0), False


def _ensure_track(project: dict[str, Any], track_id: int, track_type: str, explicit: bool = False) -> None:
    timeline = _timeline(project)
    tracks = timeline.setdefault("tracks", [])
    for track in tracks:
        if not isinstance(track, dict):
            continue
        if _int_value(track.get("track"), 0) == track_id:
            existing = str(track.get("type") or "").lower()
            if existing and existing != track_type:
                if explicit:
                    raise ValueError(f"track {track_id} is {existing}, not {track_type}")
                return
            track["type"] = track_type
            return
    tracks.append({"track": track_id, "type": track_type})


def _asset_policy(project: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if isinstance(body.get("asset_policy"), dict):
        raw = {"asset_policy": body["asset_policy"]}
    else:
        raw = project.get("tts") if isinstance(project.get("tts"), dict) else {}
    return bridge_tts_settings.normalize_project_tts(raw)["asset_policy"]


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _unique_dest(dest_dir: Path, src: Path, stable_stem: str = "") -> Path:
    if stable_stem:
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stable_stem).strip("._")[:96]
        if not safe_stem:
            raise ValueError("stable TTS asset identity is invalid")
        return dest_dir / f"{safe_stem}{src.suffix.lower()}"
    dest = dest_dir / src.name
    if not dest.exists():
        return dest
    try:
        if dest.is_file() and dest.stat().st_size == src.stat().st_size and _sha1(dest) == _sha1(src):
            return dest
    except OSError:
        pass
    return dest_dir / f"{src.stem}_{uuid.uuid4().hex[:8]}{src.suffix}"


def _copy_asset(
    src_raw: str | None,
    project_dir: Path,
    directory: str,
    *,
    stable_stem: str = "",
) -> Path | None:
    if not src_raw:
        return None
    src = Path(str(src_raw)).resolve()
    if not src.is_file():
        return None
    dest_dir = (project_dir / directory).resolve()
    dest_dir.relative_to(project_dir.resolve())
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        src.relative_to(project_dir.resolve())
        return src
    except ValueError:
        pass
    dest = _unique_dest(dest_dir, src, stable_stem)
    if dest.exists() and stable_stem:
        # A stable request owns one stable published path. Reuse identical
        # content, but atomically repair a stale/corrupt artifact in place.
        try:
            if (
                dest.is_file()
                and dest.stat().st_size == src.stat().st_size
                and _sha1(dest) == _sha1(src)
            ):
                return dest
        except OSError:
            pass
    if not dest.exists() or dest.resolve() != src:
        required = int(src.stat().st_size)
        if shutil.disk_usage(dest_dir).free < bridge_tts.TTS_MIN_FREE_BYTES + required:
            raise bridge_tts.TtsServerError(
                "not enough free space to publish the generated TTS project asset", 507)
        temporary = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.part")
        try:
            shutil.copy2(src, temporary)
            os.replace(temporary, dest)
        finally:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)
    return dest


def _project_relative(project_dir: Path | None, path: Path | None) -> str:
    if not path:
        return ""
    if project_dir is not None:
        try:
            return path.resolve().relative_to(project_dir.resolve()).as_posix()
        except (OSError, ValueError):
            pass
    return str(path.resolve())


_TTS_ASSET_SUFFIXES = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".srt", ".json"}


def _resolve_asset_reference(value: Any, project_dir: Path | None) -> Path | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        path = Path(raw)
        if not path.is_absolute():
            if project_dir is None:
                return None
            path = project_dir / raw
        return path.resolve()
    except (OSError, ValueError):
        return None


def _path_key(path: Path) -> str:
    try:
        return str(path.resolve()).replace("\\", "/").lower()
    except OSError:
        return str(path).replace("\\", "/").lower()


def _clip_is_tts_asset_clip(clip: dict[str, Any]) -> bool:
    if not isinstance(clip, dict) or clip.get("type") != "audio":
        return False
    source = str(clip.get("source") or "").strip().lower()
    if source == "tts" or bool(clip.get("generated")):
        return True
    candidates = [clip.get("path")]
    sidecars = clip.get("sidecars") if isinstance(clip.get("sidecars"), dict) else {}
    candidates.extend(sidecars.values())
    for value in candidates:
        normalized = str(value or "").replace("\\", "/").lower()
        if "/media/tts/" in f"/{normalized}" or "/cache/generated/tts/" in f"/{normalized}":
            return True
    return False


def _clip_tts_asset_refs(clip: dict[str, Any]) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    audio = str(clip.get("path") or "").strip()
    if audio:
        refs.append(("audio", audio))
    sidecars = clip.get("sidecars") if isinstance(clip.get("sidecars"), dict) else {}
    for role in ("audio", "srt", "timing"):
        value = str(sidecars.get(role) or "").strip()
        if value and (role, value) not in refs:
            refs.append((role, value))
    return refs


def _asset_dir_for_project(project: dict[str, Any], project_dir: Path | None) -> Path | None:
    if project_dir is None:
        return None
    policy = _asset_policy(project, {})
    directory = str(policy.get("directory") or "media/tts")
    path = (project_dir / directory).resolve()
    path.relative_to(project_dir.resolve())
    return path


def audit_tts_assets(
    body: dict[str, Any], *, delete_orphans: bool = False,
    _cleanup_guarded: bool = False,
) -> dict[str, Any]:
    if delete_orphans and not _cleanup_guarded:
        # Re-read the project and select/delete candidates while reference
        # publication and new active leases are excluded by the shared cleanup
        # coordinator. Existing project saves hold an overlapping directory
        # lease and are rejected below.
        with bridge_storage.reference_update_guard():
            return audit_tts_assets(
                body, delete_orphans=True, _cleanup_guarded=True
            )
    body = body if isinstance(body, dict) else {}
    project, project_dir, recovered = _load_project(body)
    normalized, errors = bridge_project.normalize_project(
        project,
        allow_empty=True,
        require_sources=False,
        project_dir=project_dir,
    )
    if not errors:
        project = normalized

    timeline = _timeline(project)
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    assets: list[dict[str, Any]] = []
    referenced: set[str] = set()
    for idx, clip in enumerate(clips):
        if not _clip_is_tts_asset_clip(clip):
            continue
        seen_roles: set[tuple[str, str]] = set()
        for role, ref_value in _clip_tts_asset_refs(clip):
            if (role, ref_value) in seen_roles:
                continue
            seen_roles.add((role, ref_value))
            resolved = _resolve_asset_reference(ref_value, project_dir)
            exists = bool(resolved and resolved.is_file())
            inside_project = False
            if resolved and project_dir is not None:
                try:
                    resolved.relative_to(project_dir.resolve())
                    inside_project = True
                except ValueError:
                    inside_project = False
            if resolved and exists:
                referenced.add(_path_key(resolved))
            assets.append({
                "clip_index": idx,
                "clip_id": str(clip.get("id") or ""),
                "role": role,
                "path": ref_value,
                "resolved_path": str(resolved) if resolved else "",
                "exists": exists,
                "inside_project": inside_project,
            })

    missing = [asset for asset in assets if not asset["exists"]]
    external = [
        asset for asset in assets
        if asset["exists"] and not asset["inside_project"]
    ]
    orphaned: list[dict[str, Any]] = []
    deleted_orphans: list[dict[str, Any]] = []
    orphan_delete_errors: list[dict[str, Any]] = []
    asset_dir = _asset_dir_for_project(project, project_dir)
    if asset_dir and asset_dir.exists():
        try:
            asset_dir.relative_to(project_dir.resolve() if project_dir else asset_dir)
            walk = bridge_storage.WalkState()
            candidates: list[tuple[Path, dict[str, Any]]] = []
            for child, is_dir in bridge_storage.bounded_walk(asset_dir, walk):
                if is_dir or not child.is_file() or child.suffix.lower() not in _TTS_ASSET_SUFFIXES:
                    continue
                if _path_key(child) in referenced:
                    continue
                entry = {
                    "path": _project_relative(project_dir, child),
                    "resolved_path": str(child.resolve()),
                    "size": child.stat().st_size,
                }
                orphaned.append(entry)
                candidates.append((child, entry))
            if walk.truncated or walk.errors:
                details = "; ".join(walk.errors[:3])
                errors.append(
                    "tts asset directory audit was incomplete"
                    + (f": {details}" if details else " (entry bound reached)")
                )
            elif delete_orphans:
                for child, entry in candidates:
                    if bridge_storage.path_is_active(child):
                        entry["delete_error"] = "asset is active or reserved"
                        orphan_delete_errors.append(entry)
                        continue
                    try:
                        child.unlink()
                        deleted_orphans.append(entry)
                    except OSError as exc:
                        entry["delete_error"] = str(exc)
                        orphan_delete_errors.append(entry)
        except (OSError, ValueError) as exc:
            errors.append(f"tts asset directory audit failed: {exc}")

    return {
        "ok": not errors,
        "errors": errors,
        "recovered": recovered,
        "project_dir": str(project_dir) if project_dir else "",
        "asset_dir": str(asset_dir) if asset_dir else "",
        "assets": assets,
        "missing": missing,
        "missing_count": len(missing),
        "external_project_refs": external,
        "external_project_ref_count": len(external),
        "orphaned": orphan_delete_errors if delete_orphans else orphaned,
        "orphaned_count": len(orphan_delete_errors) if delete_orphans else len(orphaned),
        "deleted_orphans": deleted_orphans,
        "deleted_orphan_count": len(deleted_orphans),
    }


def _retarget_item(item: dict[str, Any], audio_path: Path) -> dict[str, Any]:
    meta = {
        "filename": audio_path.name,
        "size": audio_path.stat().st_size,
        "duration": float(item.get("duration") or 0.0),
        "width": int(item.get("width") or 0),
        "height": int(item.get("height") or 0),
        "codec": item.get("codec") or item.get("audio_codec") or "",
        "audio_codec": item.get("audio_codec") or item.get("codec") or "",
        "fps": 0,
        "has_audio": True,
        "media_type": "audio",
    }
    ref = register_ref(str(audio_path.resolve()), meta)
    out = dict(item)
    out.update(meta)
    out.update({
        "ref": ref,
        "path": str(audio_path.resolve()),
        "original": str(audio_path.resolve()),
        "filename": audio_path.name,
    })
    return out


def _audio_clip(item: dict[str, Any], path_value: str, placement: dict[str, Any],
                source_clip: dict[str, Any] | None, track_id: int) -> dict[str, Any]:
    start_at = placement.get("timeline_start", placement.get("start_at", None))
    if start_at in (None, "") and source_clip:
        start_at = source_clip.get("start_at", source_clip.get("timeline_start", 0.0))
    start = max(0.0, _float_value(start_at, 0.0))
    duration = float(item.get("duration") or 0.0)
    clip = {
        "id": str(placement.get("audio_clip_id") or f"tts_audio_{uuid.uuid4().hex[:10]}")[:96],
        "type": "audio",
        "path": path_value,
        "filename": item.get("filename") or Path(path_value).name,
        "start": 0.0,
        "end": round(duration, 6) if duration > 0 else None,
        "start_at": round(start, 6),
        "track": track_id,
        "volume": _float_value(placement.get("volume"), 1.0),
    }
    return clip


def _subtitle_text_style(raw: Any) -> dict[str, Any]:
    style = {
        "font_family": "Arial",
        "font_size": 48,
        "color": "#ffffff",
        "box": True,
        "box_color": "#000000",
        "box_opacity": 0.35,
        "align": "center",
        "valign": "bottom",
        "stroke": True,
        "stroke_color": "#000000",
        "stroke_width": 2,
        "shadow": True,
    }
    if isinstance(raw, dict):
        style.update(raw)
    return style


def _cues_to_text_clips(
    cues: list[dict[str, Any]],
    *,
    track: int,
    start_offset_s: float,
    style: dict[str, Any] | None,
    source_clip_id: str = "",
    id_prefix: str = "",
) -> list[dict[str, Any]]:
    text_style = _subtitle_text_style(style)
    clips: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues):
        start = _float_value(cue.get("start"), 0.0) + start_offset_s
        end = _float_value(cue.get("end"), 0.0) + start_offset_s
        text = str(cue.get("text") or "").strip()
        if not text or end <= start:
            continue
        clips.append({
            "id": (
                f"{id_prefix}_{idx:04d}"[:96]
                if id_prefix
                else f"tts_caption_{uuid.uuid4().hex[:10]}"
            ),
            "type": "text",
            "text": text,
            "start": round(start, 3),
            "end": round(end, 3),
            "start_at": round(start, 3),
            "track": track,
            "text_style": dict(text_style),
            "source": "tts_srt",
            "source_clip_id": source_clip_id[:96] if source_clip_id else "",
            "subtitle_index": idx,
        })
    return clips


def _upsert_clip(clips: list[dict[str, Any]], clip: dict[str, Any]) -> None:
    clip_id = str(clip.get("id") or "")
    if clip_id:
        for index, existing in enumerate(clips):
            if isinstance(existing, dict) and str(existing.get("id") or "") == clip_id:
                clips[index] = clip
                return
    clips.append(clip)


def _build_generation_body(body: dict[str, Any], project: dict[str, Any], text: str) -> dict[str, Any]:
    generation = copy.deepcopy(body)
    generation["text"] = text
    if isinstance(project.get("tts"), dict) and "project_tts" not in generation and "tts" not in generation:
        generation["project_tts"] = project["tts"]
    if _safe_bool(_placement(body).get("import_srt_as_text"), False):
        generation["generate_srt"] = True
    return generation


def generate_timeline_tts(body: dict[str, Any]) -> dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    project, project_dir, recovered = _load_project(body)
    text, source_clip = _find_text_source(project, body)
    placement = _placement(body)
    completed_job = body.get("_completed_job")
    if isinstance(completed_job, dict):
        job = copy.deepcopy(completed_job)
    else:
        generation_body = _build_generation_body(body, project, text)
        job = bridge_tts_providers.generate_sync(generation_body)
    if job.get("status") != "done" or not isinstance(job.get("item"), dict):
        raise RuntimeError(job.get("error") or "TTS generation did not return a media item")

    timeline = _timeline(project)
    clips = timeline.setdefault("clips", [])
    if not isinstance(clips, list):
        raise ValueError("project timeline.clips must be a list")

    policy = _asset_policy(project, body)
    warnings: list[str] = []
    audio_path = Path(str(job.get("audio_path") or job["item"].get("path") or "")).resolve()
    srt_path = Path(str(job.get("srt_path") or "")).resolve() if job.get("srt_path") else None
    timing_path = Path(str(job.get("timing_path") or "")).resolve() if job.get("timing_path") else None
    copied_audio = audio_path
    copied_srt = srt_path
    copied_timing = timing_path
    if _safe_bool(policy.get("save_generated_to_project"), True):
        if project_dir is None:
            warnings.append("project asset copy skipped because no named project/path was provided")
        else:
            directory = str(policy.get("directory") or "media/tts")
            item_identity = str(body.get("_tts_item_identity") or "").strip()
            copied_audio = _copy_asset(
                str(audio_path), project_dir, directory,
                stable_stem=f"tts_{item_identity}_audio" if item_identity else "",
            ) or audio_path
            copied_srt = _copy_asset(
                str(srt_path), project_dir, directory,
                stable_stem=f"tts_{item_identity}_captions" if item_identity else "",
            ) if srt_path else None
            copied_timing = _copy_asset(
                str(timing_path), project_dir, directory,
                stable_stem=f"tts_{item_identity}_timing" if item_identity else "",
            ) if timing_path else None

    item = _retarget_item(job["item"], copied_audio)
    audio_path_value = _project_relative(project_dir, copied_audio)
    audio_clip: dict[str, Any] | None = None
    subtitle_clips: list[dict[str, Any]] = []

    if _safe_bool(placement.get("add_audio_clip"), True):
        track_id, explicit_track = _choose_audio_track(project, placement)
        _ensure_track(project, track_id, "audio", explicit=explicit_track)
        audio_clip = _audio_clip(item, audio_path_value, placement, source_clip, track_id)
        audio_clip["source"] = "tts"
        audio_clip["generated"] = True
        if source_clip and source_clip.get("id"):
            audio_clip["source_clip_id"] = str(source_clip.get("id") or "")[:96]
        if body.get("_tts_item_identity"):
            audio_clip["tts_request_id"] = str(body["_tts_item_identity"])[:96]
        if body.get("_tts_batch_job_id"):
            audio_clip["tts_batch_job_id"] = str(body["_tts_batch_job_id"])[:96]
        if job.get("id"):
            audio_clip["tts_provider_job_id"] = str(job.get("id"))[:96]
        audio_clip["sidecars"] = {
            key: value for key, value in {
                "audio": _project_relative(project_dir, copied_audio),
                "srt": _project_relative(project_dir, copied_srt),
                "timing": _project_relative(project_dir, copied_timing),
            }.items() if value
        }
        _upsert_clip(clips, audio_clip)

    if _safe_bool(placement.get("import_srt_as_text"), False):
        if copied_srt and copied_srt.is_file():
            cues = bridge_tts.parse_srt(copied_srt)
            start_offset = _float_value(placement.get("start_at", placement.get("timeline_start", 0.0)), 0.0)
            if source_clip and placement.get("start_at", placement.get("timeline_start", None)) in (None, ""):
                start_offset = _float_value(source_clip.get("start_at", 0.0), 0.0)
            subtitle_track = max(0, min(200, _int_value(placement.get("subtitle_track"), 0)))
            subtitle_track_explicit = placement.get("subtitle_track") not in (None, "")
            if _safe_bool(placement.get("replace_subtitles"), False):
                source_id = str((source_clip or {}).get("id") or "")
                replace_scope = str(placement.get("replace_subtitles_scope") or "track").strip().lower()
                source_scoped = replace_scope in ("source", "source_clip", "clip") and bool(source_id)
                replace_source = (
                    not _safe_bool(placement.get("keep_source_text"), False)
                    and _safe_bool(
                        placement.get("replace_source_text"),
                        _safe_bool(placement.get("replace_subtitles"), False),
                    )
                )
                clips[:] = [
                    clip for clip in clips
                    if not (
                        isinstance(clip, dict)
                        and clip.get("type") == "text"
                        and _int_value(clip.get("track"), 0) == subtitle_track
                        and (
                            (
                                clip.get("source") in ("subtitle", "tts_srt")
                                and (
                                    not source_scoped
                                    or str(clip.get("source_clip_id") or "") == source_id
                                )
                            )
                            or (
                                replace_source
                                and source_clip is not None
                                and (
                                    clip is source_clip
                                    or (source_id and str(clip.get("id") or "") == source_id)
                                )
                            )
                        )
                    )
                ]
            subtitle_clips = _cues_to_text_clips(
                cues,
                track=subtitle_track,
                start_offset_s=start_offset,
                style=placement.get("text_style") if isinstance(placement.get("text_style"), dict)
                else (source_clip.get("text_style") if isinstance(source_clip, dict) else None),
                source_clip_id=str((source_clip or {}).get("id") or ""),
                id_prefix=(
                    f"tts_caption_{str(body.get('_tts_item_identity'))[:64]}"
                    if body.get("_tts_item_identity") else ""
                ),
            )
            if subtitle_clips:
                _ensure_track(project, subtitle_track, "text", explicit=subtitle_track_explicit)
                for subtitle_clip in subtitle_clips:
                    _upsert_clip(clips, subtitle_clip)
        else:
            warnings.append("subtitle import requested but no SRT sidecar was produced")

    normalized, errors = bridge_project.normalize_project(
        project,
        allow_empty=True,
        require_sources=False,
        project_dir=project_dir,
    )
    resp: dict[str, Any] = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "recovered": recovered,
        "job": job,
        "item": item,
        "audio_clip": audio_clip,
        "subtitle_clips": subtitle_clips,
        "project": normalized,
        "asset_policy": policy,
        "asset_paths": {
            "audio": _project_relative(project_dir, copied_audio),
            "srt": _project_relative(project_dir, copied_srt),
            "timing": _project_relative(project_dir, copied_timing),
        },
    }
    if errors:
        return resp

    if _safe_bool(body.get("save_current", placement.get("save_current")), False):
        saved = bridge_project.save_current_project(normalized)
        resp["saved_current"] = True
        resp["current_path"] = saved.get("path")

    if _safe_bool(body.get("save"), False):
        name = str(body.get("name") or normalized.get("name") or "").strip()
        if not name:
            raise ValueError("save=true requires a project name")
        expected_revision = body.get("expected_revision")
        if expected_revision is not None:
            expected_revision = _int_value(expected_revision, 0)
        saved = bridge_project.save_named_project(
            normalized,
            name,
            expected_revision=expected_revision,
            require_sources=False,
        )
        resp["project"] = saved.get("project", normalized)
        resp["saved"] = True
        resp["name"] = saved.get("name")
        resp["revision"] = saved.get("revision")
        resp["path"] = saved.get("path")
    return resp


def _batch_settings(body: dict[str, Any]) -> dict[str, Any]:
    raw = body.get("batch") if isinstance(body.get("batch"), dict) else {}
    merged = dict(raw)
    for key in (
        "scope", "text_clip_ids", "text_track", "continue_on_error",
        "max_items",
    ):
        if key in body:
            merged[key] = body[key]
    return merged


def _batch_text_clip_ids(project: dict[str, Any], body: dict[str, Any]) -> list[str]:
    batch = _batch_settings(body)
    timeline = _timeline(project)
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    text_clips = [
        clip for clip in clips
        if isinstance(clip, dict)
        and clip.get("type") == "text"
        and str(clip.get("id") or "").strip()
        and str(clip.get("text") or "").strip()
    ]
    raw_ids = batch.get("text_clip_ids")
    if raw_ids is None:
        raw_ids = body.get("clip_ids")
    if raw_ids is None and body.get("text_clip_id"):
        raw_ids = [body.get("text_clip_id")]
    if isinstance(raw_ids, str):
        raw_ids = [part.strip() for part in raw_ids.split(",") if part.strip()]
    if isinstance(raw_ids, list):
        wanted: list[str] = []
        seen: set[str] = set()
        valid = {str(clip.get("id") or "") for clip in text_clips}
        for raw in raw_ids:
            clip_id = str(raw or "").strip()
            if clip_id and clip_id in valid and clip_id not in seen:
                seen.add(clip_id)
                wanted.append(clip_id)
        return wanted

    scope = str(batch.get("scope") or "").strip().lower()
    if batch.get("text_track") not in (None, ""):
        track = max(0, min(200, _int_value(batch.get("text_track"), 0)))
        return [
            str(clip.get("id") or "")
            for clip in text_clips
            if _int_value(clip.get("track"), 0) == track
        ]
    if scope in ("all", "all_text", "all_text_clips", "timeline"):
        return [str(clip.get("id") or "") for clip in text_clips]
    raise ValueError("provide text_clip_ids, text_track, or scope=all_text_clips")


TTS_BATCH_SCHEMA = "vme.tts.timeline-batch-job"
TTS_BATCH_VERSION = 1
TTS_BATCH_ROOT = CACHE_DIR / "generated" / "tts-batches"
TTS_BATCH_ROOT.mkdir(parents=True, exist_ok=True)
TTS_BATCH_MAX_ITEMS = env_int("VME_TTS_BATCH_MAX_ITEMS", 100, 1, 1_000)
TTS_BATCH_MAX_TOTAL_CHARS = env_int(
    "VME_TTS_BATCH_TOTAL_CHARS", 200_000, 1_000, 2_000_000)
TTS_BATCH_MAX_ATTEMPTS = env_int("VME_TTS_BATCH_ATTEMPTS", 4, 1, 16)
TTS_BATCH_MAX_WALL_SECONDS = env_float(
    "VME_TTS_BATCH_WALL_SECONDS", 1_800.0, 10.0, 7_200.0)
TTS_BATCH_MAX_OUTPUT_BYTES = env_int(
    "VME_TTS_BATCH_OUTPUT_MB", 512, 1, 8_192) * 1024 * 1024
TTS_BATCH_HISTORY_TTL_SECONDS = env_float(
    "VME_TTS_BATCH_HISTORY_DAYS", 7.0, 0.04, 365.0) * 24.0 * 3600.0
TTS_BATCH_MAX_RETAINED = env_int("VME_TTS_BATCH_HISTORY", 100, 10, 1_000)
TTS_BATCH_CACHE_QUOTA_BYTES = env_int(
    "VME_TTS_CACHE_QUOTA_MB", 2_048, 64, 131_072) * 1024 * 1024
_BATCH_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
_BATCH_TERMINAL_STATES = {"succeeded", "failed", "canceled", "timed-out"}
_BATCH_LOCK = threading.RLock()
_BATCH_JOBS: dict[str, dict[str, Any]] = {}
_BATCH_REQUEST_TO_JOB: dict[str, str] = {}
_BATCH_PRIVATE: dict[str, dict[str, Any]] = {}
_BATCH_FUTURES: dict[str, concurrent.futures.Future[Any]] = {}
_BATCH_CANCEL: dict[str, threading.Event] = {}
_BATCH_RESERVED_BYTES: dict[str, int] = {}
_BATCH_STORAGE_RESERVATIONS: dict[
    str,
    list[bridge_storage.StorageReservation | bridge_storage.StorageReservationGroup],
] = {}
_BATCH_ADMISSION_LOCKS: dict[str, dict[str, Any]] = {}
_BATCH_EXECUTOR = BoundedExecutor(
    f"tts-timeline-batches-{id(_BATCH_JOBS):x}",
    max_workers=env_int("VME_TTS_BATCH_WORKERS", 1, 1, 4),
    max_queue=env_int("VME_TTS_BATCH_QUEUE", 2, 0, 16),
)


@contextlib.contextmanager
def _batch_admission_guard(request_id: str):
    """Single-flight one request identity without blocking batch status/cancel."""

    with _BATCH_LOCK:
        entry = _BATCH_ADMISSION_LOCKS.get(request_id)
        if entry is None:
            entry = {"lock": threading.Lock(), "users": 0}
            _BATCH_ADMISSION_LOCKS[request_id] = entry
        entry["users"] = int(entry.get("users") or 0) + 1
        lock = entry["lock"]
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _BATCH_LOCK:
            entry["users"] = max(0, int(entry.get("users") or 0) - 1)
            if entry["users"] == 0 and _BATCH_ADMISSION_LOCKS.get(request_id) is entry:
                _BATCH_ADMISSION_LOCKS.pop(request_id, None)


def _batch_job_dir(job_id: str) -> Path:
    if not re.fullmatch(r"tts_batch_[a-f0-9]{20}", str(job_id or "")):
        raise ValueError("invalid TTS batch job id")
    path = (TTS_BATCH_ROOT / job_id).resolve()
    path.relative_to(TTS_BATCH_ROOT.resolve())
    return path


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def _read_json_file(path: Path, *, max_bytes: int) -> dict[str, Any]:
    size = path.stat().st_size
    if size <= 0 or size > max_bytes:
        raise ValueError(f"{path.name} size {size} is outside its {max_bytes}-byte contract")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def _request_id(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        raw = "timeline-" + uuid.uuid4().hex
    if not _BATCH_REQUEST_ID_RE.fullmatch(raw):
        raise ValueError(
            "request_id must be 8-128 characters using letters, numbers, '.', '_', ':', or '-'")
    return raw


def _request_fingerprint(body: dict[str, Any]) -> str:
    public = {
        key: value for key, value in body.items()
        if not str(key).startswith("_") and key not in {"request_id"}
    }
    encoded = json.dumps(public, sort_keys=True, ensure_ascii=False, default=str,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _batch_job_id(request_id: str) -> str:
    return "tts_batch_" + hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:20]


def _compat_status(state: str) -> str:
    return {
        "queued": "queued",
        "running": "running",
        "cancel-requested": "cancel_requested",
        "succeeded": "done",
        "failed": "error",
        "canceled": "cancelled",
        "timed-out": "error",
    }.get(state, "error")


def _public_batch_job(job: dict[str, Any]) -> dict[str, Any]:
    public = {
        str(key): copy.deepcopy(value)
        for key, value in job.items()
        if not str(key).startswith("_")
    }
    public["status"] = _compat_status(str(public.get("state") or "failed"))
    public["terminal"] = str(public.get("state") or "") in _BATCH_TERMINAL_STATES
    public["lifecycle"] = standardize_job_snapshot(public)
    return bounded_payload(public, max_bytes=256 * 1024, max_items=5_000)


def _persist_batch_manifest(job: dict[str, Any]) -> None:
    _atomic_json(_batch_job_dir(str(job["id"])) / "manifest.json", _public_batch_job(job))


def _batch_set(job_id: str, *, state: str | None = None, **changes: Any) -> dict[str, Any] | None:
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(job_id)
        if not job:
            return None
        current = str(job.get("state") or "queued")
        if current in _BATCH_TERMINAL_STATES and state and state != current:
            return _public_batch_job(job)
        if state:
            job["state"] = state
            if state == "running":
                job["started_at"] = job.get("started_at") or utc_now()
            if state == "cancel-requested":
                job["cancel_requested_at"] = job.get("cancel_requested_at") or utc_now()
            if state in _BATCH_TERMINAL_STATES:
                job["finished_at"] = job.get("finished_at") or utc_now()
                job["progress"] = 100.0
        for key, value in changes.items():
            if str(key).startswith("_"):
                continue
            if key in {"error", "message"} and value is not None:
                value = _safe_message(value, 2_048)
            job[key] = bounded_payload(value, max_bytes=160 * 1024, max_items=2_000)
        job["updated_at"] = utc_now()
        snapshot = copy.deepcopy(job)
        # Persist while holding the same lock that orders state transitions.
        # Otherwise a slower, older writer can replace a newer terminal
        # manifest after the in-memory transition has already completed.
        _persist_batch_manifest(snapshot)
    return _public_batch_job(snapshot)


def _batch_clip_texts(project: dict[str, Any], clip_ids: list[str]) -> dict[str, str]:
    clips = _timeline(project).get("clips") or []
    lookup = {
        str(clip.get("id") or ""): str(clip.get("text") or "").strip()
        for clip in clips
        if isinstance(clip, dict) and clip.get("type") == "text"
    }
    out: dict[str, str] = {}
    for clip_id in clip_ids:
        text = lookup.get(clip_id, "")
        if not text:
            raise ValueError(f"text clip is missing or empty: {clip_id}")
        if len(text) > bridge_tts.TTS_MAX_TEXT_CHARS:
            raise ValueError(
                f"text clip {clip_id} has {len(text)} characters; "
                f"limit is {bridge_tts.TTS_MAX_TEXT_CHARS}")
        out[clip_id] = text
    total = sum(len(text) for text in out.values())
    if total > TTS_BATCH_MAX_TOTAL_CHARS:
        raise ValueError(
            f"batch contains {total} text characters; limit is {TTS_BATCH_MAX_TOTAL_CHARS}")
    return out


def _validated_batch_request(body: dict[str, Any]) -> dict[str, Any]:
    project, project_dir, recovered = _load_project(body)
    clip_ids = _batch_text_clip_ids(project, body)
    batch = _batch_settings(body)
    requested_max = _int_value(batch.get("max_items"), TTS_BATCH_MAX_ITEMS)
    if requested_max < 1 or requested_max > TTS_BATCH_MAX_ITEMS:
        raise ValueError(f"batch max_items must be between 1 and {TTS_BATCH_MAX_ITEMS}")
    if not clip_ids:
        raise ValueError("no text clips matched the batch TTS request")
    if len(clip_ids) > requested_max:
        raise ValueError(
            f"batch matched {len(clip_ids)} text clips; request limit is {requested_max}")
    texts = _batch_clip_texts(project, clip_ids)
    per_timeout = _float_value(body.get("timeout"), 120.0)
    if not (5.0 <= per_timeout <= 300.0):
        raise ValueError("per-item TTS timeout must be between 5 and 300 seconds")
    wall = _float_value(batch.get("total_timeout"), min(
        TTS_BATCH_MAX_WALL_SECONDS, max(30.0, per_timeout * len(clip_ids))))
    if not (10.0 <= wall <= TTS_BATCH_MAX_WALL_SECONDS):
        raise ValueError(
            f"batch total_timeout must be between 10 and {TTS_BATCH_MAX_WALL_SECONDS:g} seconds")
    attempts = _int_value(batch.get("max_attempts"), TTS_BATCH_MAX_ATTEMPTS)
    if not (1 <= attempts <= TTS_BATCH_MAX_ATTEMPTS):
        raise ValueError(f"batch max_attempts must be between 1 and {TTS_BATCH_MAX_ATTEMPTS}")
    return {
        "project": project,
        "project_dir": project_dir,
        "recovered": recovered,
        "clip_ids": clip_ids,
        "texts": texts,
        "per_item_timeout": per_timeout,
        "wall_seconds": wall,
        "max_attempts": attempts,
        "continue_on_error": _safe_bool(batch.get("continue_on_error"), True),
    }


def _item_identity(root_request_id: str, clip_id: str, text: str, body: dict[str, Any]) -> str:
    settings = {
        "root": root_request_id,
        "clip_id": clip_id,
        "text": text,
        "tts": body.get("tts"),
        "project_tts": body.get("project_tts"),
        "provider": body.get("provider"),
        "model": body.get("model"),
        "params": body.get("params"),
        "placement": _placement(body),
    }
    encoded = json.dumps(settings, sort_keys=True, ensure_ascii=False, default=str,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def _release_batch_reservation(job_id: str) -> None:
    with _BATCH_LOCK:
        _BATCH_RESERVED_BYTES.pop(job_id, None)
        reservations = _BATCH_STORAGE_RESERVATIONS.pop(job_id, [])
        _BATCH_PRIVATE.pop(job_id, None)
        _BATCH_CANCEL.pop(job_id, None)
    for reservation in reservations:
        reservation.release()


def _batch_result_path(job_id: str) -> Path:
    return _batch_job_dir(job_id) / "result.json"


def _batch_checkpoint_path(job_id: str) -> Path:
    return _batch_job_dir(job_id) / "checkpoint.json"


def _save_batch_checkpoint(
    job_id: str,
    *,
    project: dict[str, Any],
    results: list[dict[str, Any]],
    output_bytes: int,
) -> None:
    _atomic_json(_batch_checkpoint_path(job_id), {
        "schema": "vme.tts.timeline-batch-checkpoint",
        "version": 1,
        "job_id": job_id,
        "project": project,
        "results": results,
        "output_bytes": output_bytes,
        "updated_at": utc_now(),
    })


def _save_batch_result(job_id: str, result: dict[str, Any]) -> None:
    _atomic_json(_batch_result_path(job_id), result)


def _provider_artifact_bytes(provider_job: dict[str, Any], audio_path: Path) -> int:
    """Count every provider artifact against the aggregate batch ceiling."""
    seen = {_path_key(audio_path)}
    total = int(audio_path.stat().st_size)
    for key in ("srt_path", "timing_path"):
        raw = str(provider_job.get(key) or "").strip()
        if not raw:
            continue
        path = Path(raw).resolve()
        path_key = _path_key(path)
        if path_key in seen:
            continue
        seen.add(path_key)
        if not path.is_file():
            raise RuntimeError(f"provider {key} is missing")
        size = int(path.stat().st_size)
        if size <= 0 or size > bridge_tts.TTS_MAX_CONTROL_RESPONSE_BYTES:
            raise RuntimeError(
                f"provider {key} size {size} is outside the "
                f"1..{bridge_tts.TTS_MAX_CONTROL_RESPONSE_BYTES} byte contract")
        total += size
    return total


def _batch_reservation_bytes(body: dict[str, Any], validated: dict[str, Any]) -> int:
    per_item = (
        bridge_tts.TTS_MAX_AUDIO_BYTES
        + (2 * bridge_tts.TTS_MAX_CONTROL_RESPONSE_BYTES)
    )
    generated = min(
        TTS_BATCH_MAX_OUTPUT_BYTES,
        len(validated["clip_ids"]) * per_item,
    )
    policy = _asset_policy(validated["project"], body)
    project_copy = bool(
        validated.get("project_dir") is not None
        and _safe_bool(policy.get("save_generated_to_project"), True)
    )
    return generated + 4 * 1024 * 1024 + (generated if project_copy else 0)


def _acquire_batch_storage_reservations(
    job_id: str,
    body: dict[str, Any],
    validated: dict[str, Any],
) -> list[bridge_storage.StorageReservation | bridge_storage.StorageReservationGroup]:
    per_item = (
        bridge_tts.TTS_MAX_AUDIO_BYTES
        + (2 * bridge_tts.TTS_MAX_CONTROL_RESPONSE_BYTES)
    )
    generated = min(
        TTS_BATCH_MAX_OUTPUT_BYTES,
        len(validated["clip_ids"]) * per_item,
    )
    allocations: list[tuple[str, Path, int]] = [(
        "cache",
        _batch_job_dir(job_id),
        generated + 4 * 1024 * 1024,
    )]
    policy = _asset_policy(validated["project"], body)
    project_dir = validated.get("project_dir")
    if (
        project_dir is not None
        and _safe_bool(policy.get("save_generated_to_project"), True)
    ):
        allocations.append(("projects", Path(project_dir), generated))
    reservation = bridge_storage.reserve_storage_many(
        allocations,
        owner=f"tts:{job_id}",
    )
    try:
        reservation.acquire()
        return [reservation]
    except bridge_storage.StorageQuotaError as exc:
        reservation.release()
        # Preserve the public TTS admission contract: callers and the HTTP
        # boundary treat all validated resource-budget rejections as a
        # request error, regardless of which storage category was exhausted.
        raise ValueError(f"TTS storage budget rejected: {exc}") from exc
    except Exception:
        reservation.release()
        raise


def _run_timeline_tts_batch(job_id: str) -> None:
    with bridge_storage.active_path_lease(
        f"tts:{job_id}",
        (_batch_job_dir(job_id), bridge_tts.OUT_DIR),
    ):
        _run_timeline_tts_batch_impl(job_id)


def _run_timeline_tts_batch_impl(job_id: str) -> None:
    with _BATCH_LOCK:
        private = copy.deepcopy(_BATCH_PRIVATE.get(job_id) or {})
        cancel = _BATCH_CANCEL.get(job_id)
    if not private or cancel is None:
        return
    body = private["body"]
    validated = private["validated"]
    root_request_id = str(private["root_request_id"])
    clip_ids = list(validated["clip_ids"])
    texts = dict(validated["texts"])
    current_project = copy.deepcopy(validated["project"])
    base_placement = _placement(body)
    base_placement.setdefault("replace_subtitles_scope", "source")
    started = time.monotonic()
    deadline = started + float(validated["wall_seconds"])
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    output_bytes = 0
    cancellation_unconfirmed = False
    _batch_set(job_id, state="running", phase="preparing", message="Preparing timeline speech")
    try:
        for index, clip_id in enumerate(clip_ids):
            if cancel.is_set():
                break
            if time.monotonic() >= deadline:
                _batch_set(job_id, phase="timed-out", message="Batch wall-clock deadline expired")
                break
            text = texts[clip_id]
            identity = _item_identity(root_request_id, clip_id, text, body)
            item_summary = {
                "text_clip_id": clip_id,
                "request_identity": identity,
                "state": "running",
                "attempts": [],
                "message": "Generating speech",
            }
            public_items = [
                {
                    "text_clip_id": row.get("text_clip_id"),
                    "request_identity": row.get("request_identity"),
                    "state": "succeeded" if row.get("ok") else row.get("state", "failed"),
                    "message": row.get("error") or "ready",
                    "provider": row.get("provider"),
                    "audio_clip_id": (row.get("audio_clip") or {}).get("id"),
                    "attempts": row.get("attempts") or [],
                }
                for row in results
            ] + [item_summary]
            _batch_set(
                job_id,
                phase="generating",
                current_item=index + 1,
                current_text_clip_id=clip_id,
                items=public_items,
                progress=round((index / len(clip_ids)) * 100.0, 3),
                message=f"Generating item {index + 1} of {len(clip_ids)}",
            )

            per_body = copy.deepcopy(body)
            per_body["project"] = current_project
            per_body["text_clip_id"] = clip_id
            for key in ("text_clip_ids", "clip_ids", "clip_index", "text", "script"):
                per_body.pop(key, None)
            per_body["save"] = False
            per_body["save_current"] = False
            per_body["timeout"] = min(
                float(validated["per_item_timeout"]), max(5.0, deadline - time.monotonic()))
            placement = copy.deepcopy(base_placement)
            placement["audio_clip_id"] = f"tts_audio_{identity}"[:96]
            placement.setdefault("replace_subtitles_scope", "source")
            per_body["placement"] = placement
            generation_body = _build_generation_body(per_body, current_project, text)
            generation_body["request_id"] = identity
            bridge_tts_providers.mark_storage_reserved(generation_body)

            def on_attempt(provider: str, number: int, state: str, message: str) -> None:
                _batch_set(
                    job_id,
                    current_provider=provider,
                    provider_attempt=number,
                    phase="provider-" + state,
                    message=message or f"{provider}: {state}",
                )

            try:
                provider_job = bridge_tts_providers.generate_controlled(
                    generation_body,
                    cancel=cancel,
                    deadline=min(deadline, time.monotonic() + float(validated["per_item_timeout"])),
                    max_attempts=int(validated["max_attempts"]),
                    on_attempt=on_attempt,
                )
                audio_path = Path(str(
                    provider_job.get("audio_path")
                    or (provider_job.get("item") or {}).get("path")
                    or ""
                )).resolve()
                bridge_tts.validate_audio_file(
                    audio_path, max_bytes=bridge_tts.TTS_MAX_AUDIO_BYTES)
                proposed_bytes = output_bytes + _provider_artifact_bytes(
                    provider_job, audio_path)
                if proposed_bytes > TTS_BATCH_MAX_OUTPUT_BYTES:
                    raise RuntimeError(
                        f"batch output would exceed {TTS_BATCH_MAX_OUTPUT_BYTES} bytes")
                per_body["_completed_job"] = provider_job
                per_body["_tts_item_identity"] = identity
                per_body["_tts_batch_job_id"] = job_id
                item_resp = generate_timeline_tts(per_body)
                if not item_resp.get("ok"):
                    raise RuntimeError(
                        "; ".join(str(x) for x in item_resp.get("errors") or [])
                        or "timeline application failed")
                current_project = item_resp.get("project") or current_project
                output_bytes = proposed_bytes
                item_warnings = [str(value) for value in item_resp.get("warnings") or []]
                warnings.extend(item_warnings)
                results.append({
                    "ok": True,
                    "state": "succeeded",
                    "text_clip_id": clip_id,
                    "request_identity": identity,
                    "provider": provider_job.get("provider"),
                    "provider_job_id": provider_job.get("id"),
                    "attempts": provider_job.get("attempts") or [],
                    "item": item_resp.get("item"),
                    "audio_clip": item_resp.get("audio_clip"),
                    "subtitle_clips": item_resp.get("subtitle_clips") or [],
                    "asset_paths": item_resp.get("asset_paths") or {},
                    "warnings": item_warnings,
                })
                _save_batch_checkpoint(
                    job_id,
                    project=current_project,
                    results=results,
                    output_bytes=output_bytes,
                )
            except bridge_tts_providers.TtsCancellationUnconfirmed as exc:
                message = _safe_message(exc, 1_024)
                errors.append(f"{clip_id}: {message}")
                results.append({
                    "ok": False,
                    "state": "cancel-unconfirmed",
                    "text_clip_id": clip_id,
                    "request_identity": identity,
                    "error": message,
                    "attempts": getattr(exc, "attempts", []),
                })
                _save_batch_checkpoint(
                    job_id,
                    project=current_project,
                    results=results,
                    output_bytes=output_bytes,
                )
                cancellation_unconfirmed = True
                break
            except bridge_tts_providers.TtsGenerationCanceled as exc:
                results.append({
                    "ok": False,
                    "state": "canceled",
                    "text_clip_id": clip_id,
                    "request_identity": identity,
                    "error": "generation canceled",
                    "attempts": getattr(exc, "attempts", []),
                })
                _save_batch_checkpoint(
                    job_id,
                    project=current_project,
                    results=results,
                    output_bytes=output_bytes,
                )
                break
            except Exception as exc:
                message = _safe_message(exc, 1_024)
                errors.append(f"{clip_id}: {message}")
                results.append({
                    "ok": False,
                    "state": "failed",
                    "text_clip_id": clip_id,
                    "request_identity": identity,
                    "error": message,
                    "attempts": getattr(exc, "attempts", []),
                })
                _save_batch_checkpoint(
                    job_id,
                    project=current_project,
                    results=results,
                    output_bytes=output_bytes,
                )
                if not validated["continue_on_error"]:
                    break

        completed_ids = {str(row.get("text_clip_id") or "") for row in results}
        remaining_state = "canceled" if cancel.is_set() else "not-started"
        for clip_id in clip_ids:
            if clip_id not in completed_ids:
                results.append({
                    "ok": False,
                    "state": remaining_state,
                    "text_clip_id": clip_id,
                    "request_identity": _item_identity(root_request_id, clip_id, texts[clip_id], body),
                    "error": "not started because the batch stopped",
                    "attempts": [],
                })

        generated = sum(1 for row in results if row.get("ok"))
        failed = sum(
            1 for row in results
            if row.get("state") in {"failed", "cancel-unconfirmed"}
        )
        canceled_count = sum(1 for row in results if row.get("state") == "canceled")
        if cancellation_unconfirmed:
            result_state = "failed"
            outcome = "cancel-unconfirmed"
        elif generated and not cancel.is_set():
            result_state = "succeeded"
            outcome = "complete" if generated == len(clip_ids) else "partial"
        elif cancel.is_set():
            result_state = "canceled"
            outcome = "canceled"
        elif time.monotonic() >= deadline:
            result_state = "timed-out"
            outcome = "timed-out"
        else:
            result_state = "failed"
            outcome = "failed"

        response: dict[str, Any] = {
            "schema": "vme.tts.timeline-batch-result",
            "version": 1,
            "job_id": job_id,
            "request_id": private["request_id"],
            "idempotency_root": root_request_id,
            "ok": result_state == "succeeded",
            "outcome": outcome,
            "errors": errors,
            "warnings": warnings,
            "recovered": bool(validated["recovered"]),
            "results": results,
            "generated": generated,
            "failed": failed,
            "canceled": canceled_count,
            "requested": len(clip_ids),
            "output_bytes": output_bytes,
            "project": current_project,
            "created_at": utc_now(),
        }

        if result_state == "succeeded" and _safe_bool(
            body.get("save_current", base_placement.get("save_current")), False
        ):
            saved = bridge_project.save_current_project(current_project)
            response["saved_current"] = True
            response["current_path"] = saved.get("path")
        if result_state == "succeeded" and _safe_bool(body.get("save"), False):
            name = str(body.get("name") or current_project.get("name") or "").strip()
            if not name:
                raise ValueError("save=true requires a project name")
            expected_revision = body.get("expected_revision")
            saved = bridge_project.save_named_project(
                current_project,
                name,
                expected_revision=(
                    _int_value(expected_revision, 0) if expected_revision is not None else None),
                require_sources=False,
            )
            response["project"] = saved.get("project", current_project)
            response.update({
                "saved": True,
                "name": saved.get("name"),
                "revision": saved.get("revision"),
                "path": saved.get("path"),
            })

        _save_batch_result(job_id, response)
        with contextlib.suppress(OSError):
            _batch_checkpoint_path(job_id).unlink(missing_ok=True)
        public_items = [
            {
                "text_clip_id": row.get("text_clip_id"),
                "request_identity": row.get("request_identity"),
                "state": row.get("state"),
                "message": row.get("error") or "ready",
                "provider": row.get("provider"),
                "provider_job_id": row.get("provider_job_id"),
                "audio_clip_id": (row.get("audio_clip") or {}).get("id"),
                "attempts": row.get("attempts") or [],
            }
            for row in results
        ]
        _batch_set(
            job_id,
            state=result_state,
            phase=outcome,
            outcome=outcome,
            message=(
                f"Generated {generated}/{len(clip_ids)} timeline speech clips"
                if generated else "No timeline speech clips were generated"
            ),
            error=("; ".join(errors) if errors and not generated else None),
            items=public_items,
            completed=len(results),
            succeeded=generated,
            failed=failed,
            canceled=canceled_count,
            output_bytes=output_bytes,
            result_available=True,
            retryable_clip_ids=[
                str(row.get("text_clip_id") or "")
                for row in results if not row.get("ok")
            ],
            diagnostics_export={
                "schema": TTS_BATCH_SCHEMA,
                "version": TTS_BATCH_VERSION,
                "job_id": job_id,
                "state": result_state,
                "outcome": outcome,
                "requested": len(clip_ids),
                "succeeded": generated,
                "failed": failed,
                "canceled": canceled_count,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "output_bytes": output_bytes,
                "items": public_items,
            },
        )
    except Exception as exc:
        message = _safe_message(exc, 2_048)
        log.warning("timeline TTS batch failed (%s): %s", job_id, message)
        fallback_result = {
            "schema": "vme.tts.timeline-batch-result",
            "version": 1,
            "job_id": job_id,
            "request_id": private.get("request_id"),
            "ok": False,
            "outcome": "canceled" if cancel.is_set() else "failed",
            "errors": [message],
            "warnings": warnings,
            "results": results,
            "generated": sum(1 for row in results if row.get("ok")),
            "requested": len(clip_ids),
            "project": current_project,
            "created_at": utc_now(),
        }
        with contextlib.suppress(Exception):
            _save_batch_result(job_id, fallback_result)
            _batch_checkpoint_path(job_id).unlink(missing_ok=True)
        _batch_set(
            job_id,
            state="canceled" if cancel.is_set() else "failed",
            phase="canceled" if cancel.is_set() else "failed",
            error="batch canceled" if cancel.is_set() else message,
            result_available=True,
            succeeded=sum(1 for row in results if row.get("ok")),
            failed=max(0, len(clip_ids) - sum(1 for row in results if row.get("ok"))),
        )
    finally:
        _release_batch_reservation(job_id)
        with contextlib.suppress(Exception):
            audit_generated_tts_cache(
                delete_unreferenced=True, protected_job_ids={job_id})


def submit_timeline_tts_batch(body: dict[str, Any]) -> dict[str, Any]:
    body = copy.deepcopy(body) if isinstance(body, dict) else {}
    request_id = _request_id(body.get("request_id"))
    body["request_id"] = request_id
    fingerprint = _request_fingerprint(body)
    with _batch_admission_guard(request_id):
        return _submit_timeline_tts_batch_admitted(body, request_id, fingerprint)


def _submit_timeline_tts_batch_admitted(
    body: dict[str, Any], request_id: str, fingerprint: str
) -> dict[str, Any]:
    with _BATCH_LOCK:
        existing_id = _BATCH_REQUEST_TO_JOB.get(request_id)
        existing = _BATCH_JOBS.get(existing_id or "")
        if existing:
            if str(existing.get("request_fingerprint") or "") != fingerprint:
                raise ValueError("request_id is already bound to a different TTS batch payload")
            return _public_batch_job(existing)

    validated = _validated_batch_request(body)
    job_id = _batch_job_id(request_id)
    reserve = _batch_reservation_bytes(body, validated)
    # Storage admission can scan several filesystem surfaces. Keep that work
    # outside the batch-state lock so status and cancellation remain responsive.
    # A concurrent idempotent submit can win while this reservation is acquired;
    # the second check below then releases this unused reservation.
    storage_reservations = _acquire_batch_storage_reservations(
        job_id, body, validated
    )
    reservation_transferred = False
    try:
        now = utc_now()
        job = {
            "schema": TTS_BATCH_SCHEMA,
            "version": TTS_BATCH_VERSION,
            "kind": "timeline-batch",
            "id": job_id,
            "request_id": request_id,
            "request_fingerprint": fingerprint,
            "state": "queued",
            "progress": 0.0,
            "phase": "queued",
            "message": "Queued for timeline speech generation",
            "queued_at": now,
            "created_at": now,
            "started_at": None,
            "cancel_requested_at": None,
            "finished_at": None,
            "updated_at": now,
            "requested": len(validated["clip_ids"]),
            "completed": 0,
            "succeeded": 0,
            "failed": 0,
            "canceled": 0,
            "current_item": 0,
            "current_text_clip_id": None,
            "current_provider": None,
            "provider_attempt": 0,
            "items": [],
            "error": None,
            "outcome": None,
            "result_available": False,
            "result_ref": f"/api/tts/jobs/{job_id}/result",
            "diagnostics_ref": f"/api/tts/jobs/{job_id}/diagnostics",
            "retry_ref": f"/api/tts/jobs/{job_id}/retry",
            "retryable_clip_ids": [],
            "limits": {
                "items": TTS_BATCH_MAX_ITEMS,
                "item_text_chars": bridge_tts.TTS_MAX_TEXT_CHARS,
                "total_text_chars": TTS_BATCH_MAX_TOTAL_CHARS,
                "item_timeout_seconds": validated["per_item_timeout"],
                "wall_seconds": validated["wall_seconds"],
                "attempts": validated["max_attempts"],
                "item_output_bytes": bridge_tts.TTS_MAX_AUDIO_BYTES,
                "batch_output_bytes": TTS_BATCH_MAX_OUTPUT_BYTES,
                "reserved_bytes": reserve,
            },
        }
        with _BATCH_LOCK:
            # Validation and storage admission intentionally happen outside the
            # lock, so repeat the idempotency check to close the submit race.
            existing_id = _BATCH_REQUEST_TO_JOB.get(request_id)
            existing = _BATCH_JOBS.get(existing_id or "")
            if existing:
                if str(existing.get("request_fingerprint") or "") != fingerprint:
                    raise ValueError(
                        "request_id is already bound to a different TTS batch payload"
                    )
                return _public_batch_job(existing)
            collision = _BATCH_JOBS.get(job_id)
            if collision:
                raise ValueError("TTS batch job identity collision")
            _BATCH_JOBS[job_id] = job
            _BATCH_REQUEST_TO_JOB[request_id] = job_id
            _BATCH_PRIVATE[job_id] = {
                "body": body,
                "validated": validated,
                "request_id": request_id,
                "root_request_id": str(body.get("_idempotency_root") or request_id),
            }
            _BATCH_CANCEL[job_id] = threading.Event()
            _BATCH_RESERVED_BYTES[job_id] = reserve
            _BATCH_STORAGE_RESERVATIONS[job_id] = storage_reservations
            reservation_transferred = True
    finally:
        if not reservation_transferred:
            for storage_reservation in storage_reservations:
                storage_reservation.release()
    job_dir = _batch_job_dir(job_id)
    try:
        _atomic_json(job_dir / "request.json", {
            "schema": "vme.tts.timeline-batch-request",
            "version": 1,
            "request_id": request_id,
            "root_request_id": str(body.get("_idempotency_root") or request_id),
            "body": {key: value for key, value in body.items() if not str(key).startswith("_")},
        })
        _persist_batch_manifest(job)
        future = _BATCH_EXECUTOR.submit(
            _run_timeline_tts_batch,
            job_id,
            owner=f"tts-timeline-batch:{job_id}",
        )
    except Exception:
        with _BATCH_LOCK:
            if _BATCH_JOBS.get(job_id) is job:
                _BATCH_JOBS.pop(job_id, None)
                _BATCH_REQUEST_TO_JOB.pop(request_id, None)
        _release_batch_reservation(job_id)
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    with _BATCH_LOCK:
        _BATCH_FUTURES[job_id] = future

    def release(_future: concurrent.futures.Future[Any]) -> None:
        with _BATCH_LOCK:
            _BATCH_FUTURES.pop(job_id, None)

    future.add_done_callback(release)
    return get_timeline_tts_batch_job(job_id) or _public_batch_job(job)


def generate_timeline_tts_batch(body: dict[str, Any]) -> dict[str, Any]:
    """Compatibility name for the now-asynchronous batch submission API."""
    return {"accepted": True, "job": submit_timeline_tts_batch(body)}


def get_timeline_tts_batch_job(job_id: str) -> dict[str, Any] | None:
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(str(job_id))
        return _public_batch_job(job) if job else None


def list_timeline_tts_batch_jobs() -> list[dict[str, Any]]:
    with _BATCH_LOCK:
        rows = sorted(
            _BATCH_JOBS.values(),
            key=lambda row: str(row.get("created_at") or ""),
            reverse=True,
        )
        return [_public_batch_job(row) for row in rows[:TTS_BATCH_MAX_RETAINED]]


def _terminalize_queued_batch_cancel(
    job_id: str,
    job: dict[str, Any],
    *,
    message: str,
    phase: str = "canceled",
) -> dict[str, Any] | None:
    with _BATCH_LOCK:
        private = copy.deepcopy(_BATCH_PRIVATE.get(job_id) or {})
    validated = private.get("validated") if isinstance(private.get("validated"), dict) else {}
    clip_ids = [str(value) for value in validated.get("clip_ids") or [] if str(value)]
    project = copy.deepcopy(validated.get("project")) if isinstance(
        validated.get("project"), dict) else None
    rows = [
        {
            "ok": False,
            "state": "canceled",
            "text_clip_id": clip_id,
            "error": "canceled before synthesis started",
            "attempts": [],
        }
        for clip_id in clip_ids
    ]
    result = {
        "schema": "vme.tts.timeline-batch-result",
        "version": 1,
        "job_id": job_id,
        "request_id": job.get("request_id"),
        "idempotency_root": private.get("root_request_id") or job.get("request_id"),
        "ok": False,
        "outcome": "canceled",
        "errors": [],
        "warnings": [],
        "results": rows,
        "generated": 0,
        "failed": 0,
        "canceled": len(rows),
        "requested": int(job.get("requested") or len(rows)),
        "output_bytes": 0,
        "project": project,
        "created_at": utc_now(),
    }
    _save_batch_result(job_id, result)
    public_items = [
        {
            "text_clip_id": row["text_clip_id"],
            "state": "canceled",
            "message": row["error"],
            "attempts": [],
        }
        for row in rows
    ]
    snapshot = _batch_set(
        job_id,
        state="canceled",
        phase=phase,
        message=message,
        items=public_items,
        completed=len(rows),
        canceled=len(rows),
        result_available=True,
        retryable_clip_ids=clip_ids,
        diagnostics_export={
            "schema": TTS_BATCH_SCHEMA,
            "version": TTS_BATCH_VERSION,
            "job_id": job_id,
            "state": "canceled",
            "outcome": "canceled",
            "requested": int(job.get("requested") or len(rows)),
            "succeeded": 0,
            "failed": 0,
            "canceled": len(rows),
            "output_bytes": 0,
            "items": public_items,
        },
    )
    _release_batch_reservation(job_id)
    return snapshot


def cancel_timeline_tts_batch_job(job_id: str) -> dict[str, Any] | None:
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(str(job_id))
        if not job:
            return None
        if str(job.get("state") or "") in _BATCH_TERMINAL_STATES:
            return _public_batch_job(job)
        cancel = _BATCH_CANCEL.get(str(job_id))
        future = _BATCH_FUTURES.get(str(job_id))
    if cancel is not None:
        cancel.set()
    if future is not None and future.cancel():
        return _terminalize_queued_batch_cancel(
            str(job_id), job, message="Canceled before batch work started")
    return _batch_set(
        str(job_id), state="cancel-requested", phase="cancelling",
        message="Stopping active provider work and skipping queued items")


def get_timeline_tts_batch_result(job_id: str) -> dict[str, Any] | None:
    job = get_timeline_tts_batch_job(job_id)
    if not job or not job.get("result_available"):
        return None
    path = _batch_result_path(job_id)
    if not path.is_file():
        return None
    return _read_json_file(path, max_bytes=32 * 1024 * 1024)


def get_timeline_tts_batch_diagnostics(job_id: str) -> dict[str, Any] | None:
    job = get_timeline_tts_batch_job(job_id)
    if not job:
        return None
    return {
        "schema": TTS_BATCH_SCHEMA,
        "version": TTS_BATCH_VERSION,
        "job_id": job_id,
        "diagnostics": job.get("diagnostics_export") or {
            "state": job.get("state"),
            "phase": job.get("phase"),
            "requested": job.get("requested"),
            "completed": job.get("completed"),
            "items": job.get("items") or [],
        },
    }


def retry_timeline_tts_batch_job(job_id: str, body: dict[str, Any]) -> dict[str, Any] | None:
    parent = get_timeline_tts_batch_job(job_id)
    if not parent:
        return None
    if not parent.get("terminal"):
        raise ValueError("wait for the original TTS batch to finish before retrying")
    retryable = [str(value) for value in parent.get("retryable_clip_ids") or [] if str(value)]
    requested = body.get("text_clip_ids") if isinstance(body, dict) else None
    if requested is None:
        selected = retryable
    elif isinstance(requested, list):
        selected = [str(value) for value in requested if str(value) in retryable]
    else:
        raise ValueError("text_clip_ids must be a list")
    if not selected:
        raise ValueError("no failed or canceled TTS items were selected for retry")
    request_record = _read_json_file(
        _batch_job_dir(job_id) / "request.json", max_bytes=16 * 1024 * 1024)
    original_body = request_record.get("body")
    if not isinstance(original_body, dict):
        raise ValueError("original TTS batch request is unavailable")
    supplied_project = body.get("project") if isinstance(body, dict) else None
    result = get_timeline_tts_batch_result(job_id)
    result_project = supplied_project if isinstance(supplied_project, dict) else (
        result.get("project") if isinstance(result, dict) else None)
    if not isinstance(result_project, dict):
        result_project = original_body.get("project")
    if not isinstance(result_project, dict):
        loaded, _directory, _recovered = _load_project(original_body)
        result_project = loaded
    retry_body = copy.deepcopy(original_body)
    retry_body["project"] = result_project
    retry_body["save"] = False
    retry_body["save_current"] = False
    batch = retry_body.get("batch") if isinstance(retry_body.get("batch"), dict) else {}
    batch = dict(batch)
    batch["text_clip_ids"] = selected
    batch.pop("scope", None)
    batch.pop("text_track", None)
    retry_body["batch"] = batch
    supplied_id = (body or {}).get("request_id") if isinstance(body, dict) else None
    retry_body["request_id"] = _request_id(
        supplied_id or f"retry-{uuid.uuid4().hex}")
    retry_body["_idempotency_root"] = str(request_record.get("root_request_id") or parent.get("request_id"))
    return submit_timeline_tts_batch(retry_body)


def _collect_cache_paths(value: Any, root: Path, output: set[str]) -> None:
    if isinstance(value, dict):
        for child in value.values():
            _collect_cache_paths(child, root, output)
        return
    if isinstance(value, list):
        for child in value:
            _collect_cache_paths(child, root, output)
        return
    if not isinstance(value, str) or len(value) > 32_000:
        return
    try:
        candidate = Path(value)
        if not candidate.is_absolute():
            return
        resolved = candidate.resolve()
        resolved.relative_to(root)
        output.add(_path_key(resolved))
    except (OSError, RuntimeError, ValueError):
        return


def _cache_directory_referenced(directory: Path, references: set[str]) -> bool:
    prefix = _path_key(directory).rstrip("/") + "/"
    return any(reference == prefix[:-1] or reference.startswith(prefix) for reference in references)


def audit_generated_tts_cache(
    *,
    delete_unreferenced: bool = False,
    protected_job_ids: set[str] | None = None,
    _cleanup_guarded: bool = False,
) -> dict[str, Any]:
    """Audit global generated TTS ownership without deleting project references."""
    if delete_unreferenced and not _cleanup_guarded:
        with bridge_storage.reference_update_guard():
            return audit_generated_tts_cache(
                delete_unreferenced=True,
                protected_job_ids=protected_job_ids,
                _cleanup_guarded=True,
            )
    protected_jobs = {str(value) for value in (protected_job_ids or set()) if str(value)}
    audio_root = bridge_tts.OUT_DIR.resolve()
    batch_root = TTS_BATCH_ROOT.resolve()
    project_references: set[str] = set()
    reference_snapshot = bridge_storage.reference_snapshot()
    project_errors = [
        _safe_message(error, 512)
        for error in reference_snapshot.get("errors") or []
    ]
    audio_key = _path_key(audio_root).rstrip("/")
    for reference in reference_snapshot.get("paths") or set():
        key = str(reference).rstrip("/")
        if key == audio_key or key.startswith(audio_key + "/"):
            project_references.add(key)

    now = time.time()
    batch_directories: list[dict[str, Any]] = []
    batch_walk = bridge_storage.WalkState()
    batches = [
        path
        for path, is_dir in bridge_storage.bounded_walk(
            batch_root, batch_walk, recursive=False
        )
        if is_dir
    ]
    batch_read_errors: list[str] = []
    batch_read_errors.extend(_safe_message(error, 512) for error in batch_walk.errors)
    if batch_walk.truncated:
        batch_read_errors.append("TTS batch directory scan reached its safety bound")
    for directory in batches:
        manifest: dict[str, Any] = {}
        result: dict[str, Any] | None = None
        manifest_path = directory / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = _read_json_file(manifest_path, max_bytes=512 * 1024)
            except Exception as exc:
                batch_read_errors.append(_safe_message(exc, 512))
        result_path = directory / "result.json"
        if result_path.is_file():
            try:
                result = _read_json_file(result_path, max_bytes=32 * 1024 * 1024)
            except Exception as exc:
                batch_read_errors.append(_safe_message(exc, 512))
        result_references: set[str] = set()
        if result is not None:
            _collect_cache_paths(result, audio_root, result_references)
        checkpoint_path = directory / "checkpoint.json"
        if checkpoint_path.is_file():
            try:
                checkpoint = _read_json_file(
                    checkpoint_path, max_bytes=32 * 1024 * 1024)
                _collect_cache_paths(checkpoint, audio_root, result_references)
            except Exception as exc:
                batch_read_errors.append(_safe_message(exc, 512))
        try:
            stat = directory.stat()
            age = max(0.0, now - stat.st_mtime)
            usage = bridge_storage._tree_usage(directory)
            size = int(usage.get("bytes") or 0)
            batch_read_errors.extend(
                _safe_message(error, 512) for error in usage.get("errors") or []
            )
            if usage.get("truncated"):
                batch_read_errors.append(
                    f"TTS batch {directory.name} size scan reached its safety bound"
                )
        except OSError as exc:
            age, size = 0.0, 0
            batch_read_errors.append(_safe_message(exc, 512))
        state = str(manifest.get("state") or "unknown")
        terminal = state in _BATCH_TERMINAL_STATES
        batch_directories.append({
            "path": str(directory),
            "job_id": str(manifest.get("id") or directory.name),
            "state": state,
            "age_seconds": round(age, 3),
            "size": size,
            "terminal": terminal,
            "active": bridge_storage.path_is_active(directory),
            "expired": terminal and age > TTS_BATCH_HISTORY_TTL_SECONDS,
            "references": result_references,
        })

    active_dirs: set[str] = set()
    provider_references: set[str] = set()
    for job in bridge_tts_providers.list_jobs():
        if not isinstance(job, dict):
            continue
        state = str(job.get("status") or "")
        job_id = str(job.get("id") or "")
        if job_id and state not in bridge_tts_providers.TERMINAL_STATUSES:
            active_dirs.add(_path_key(audio_root / job_id))
        _collect_cache_paths(job.get("item"), audio_root, provider_references)

    audio_walk = bridge_storage.WalkState()
    audio_dirs = [
        path
        for path, is_dir in bridge_storage.bounded_walk(
            audio_root, audio_walk, recursive=False
        )
        if is_dir
    ]
    batch_read_errors.extend(_safe_message(error, 512) for error in audio_walk.errors)
    if audio_walk.truncated:
        batch_read_errors.append("TTS audio directory scan reached its safety bound")
    rows: list[dict[str, Any]] = []
    audio_bytes = 0
    for directory in audio_dirs:
        try:
            resolved = directory.resolve()
            resolved.relative_to(audio_root)
            stat = directory.stat()
            usage = bridge_storage._tree_usage(directory)
            size = int(usage.get("bytes") or 0)
            batch_read_errors.extend(
                _safe_message(error, 512) for error in usage.get("errors") or []
            )
            if usage.get("truncated"):
                batch_read_errors.append(
                    f"TTS audio {directory.name} size scan reached its safety bound"
                )
            age = max(0.0, now - stat.st_mtime)
        except (OSError, ValueError) as exc:
            batch_read_errors.append(_safe_message(exc, 512))
            continue
        audio_bytes += size
        active = (
            _path_key(directory) in active_dirs
            or bridge_storage.path_is_active(directory)
        )
        rows.append({
            "path": str(directory),
            "job_id": directory.name,
            "size": size,
            "age_seconds": round(age, 3),
            "referenced": False,
            "active": active,
        })

    batch_bytes = sum(int(row["size"]) for row in batch_directories)
    combined_bytes = audio_bytes + batch_bytes
    selected_batch: dict[str, dict[str, Any]] = {}
    for row in batch_directories:
        if (
            row["expired"]
            and not row["active"]
            and str(row["job_id"]) not in protected_jobs
        ):
            row["reason"] = "expired"
            selected_batch[str(row["path"])] = row
    terminal_rows = sorted(
        [row for row in batch_directories if row["terminal"]],
        key=lambda row: float(row["age_seconds"]),
    )
    for row in terminal_rows[TTS_BATCH_MAX_RETAINED:]:
        if row["active"]:
            continue
        if str(row["job_id"]) in protected_jobs:
            continue
        row["reason"] = row.get("reason") or "history-count"
        selected_batch[str(row["path"])] = row
    batch_freed = sum(int(row["size"]) for row in selected_batch.values())
    quota_remaining = max(0, combined_bytes - TTS_BATCH_CACHE_QUOTA_BYTES - batch_freed)
    for row in reversed(terminal_rows):
        if quota_remaining <= 0:
            break
        if str(row["path"]) in selected_batch:
            continue
        if row["active"]:
            continue
        if str(row["job_id"]) in protected_jobs:
            continue
        row["reason"] = "quota"
        selected_batch[str(row["path"])] = row
        batch_freed += int(row["size"])
        quota_remaining = max(0, quota_remaining - int(row["size"]))

    references = set(project_references) | set(provider_references)
    for row in batch_directories:
        if str(row["path"]) not in selected_batch:
            references.update(row.pop("references", set()))
        else:
            row.pop("references", None)
    for row in rows:
        row["referenced"] = _cache_directory_referenced(Path(str(row["path"])), references)

    quota_remaining = max(0, combined_bytes - TTS_BATCH_CACHE_QUOTA_BYTES - batch_freed)
    reclaim_candidates = sorted(
        [row for row in rows if not row["referenced"] and not row["active"]],
        key=lambda row: float(row["age_seconds"]),
        reverse=True,
    )
    selected: list[dict[str, Any]] = []
    for row in reclaim_candidates:
        expired = float(row["age_seconds"]) > TTS_BATCH_HISTORY_TTL_SECONDS
        if expired or quota_remaining > 0:
            row["reason"] = "expired" if expired else "quota"
            selected.append(row)
            quota_remaining = max(0, quota_remaining - int(row["size"]))

    deleted: list[str] = []
    delete_errors: list[dict[str, str]] = []
    deletion_blocked = bool(project_errors or batch_read_errors)
    if delete_unreferenced and not deletion_blocked:
        for row in selected:
            lexical = Path(str(row["path"]))
            try:
                path = lexical.resolve()
                is_junction = getattr(lexical, "is_junction", None)
                if lexical.is_symlink() or bool(is_junction and is_junction()):
                    continue
                if bridge_storage.path_is_active(path):
                    continue
                path.relative_to(audio_root)
                shutil.rmtree(path)
                deleted.append(str(path))
            except (OSError, ValueError) as exc:
                delete_errors.append({"path": str(lexical), "error": _safe_message(exc, 512)})
        for row in selected_batch.values():
            lexical = Path(str(row["path"]))
            try:
                path = lexical.resolve()
                is_junction = getattr(lexical, "is_junction", None)
                if lexical.is_symlink() or bool(is_junction and is_junction()):
                    continue
                if bridge_storage.path_is_active(path):
                    continue
                path.relative_to(batch_root)
                shutil.rmtree(path)
                deleted.append(str(path))
                with _BATCH_LOCK:
                    job_id = str(row["job_id"])
                    old = _BATCH_JOBS.pop(job_id, None)
                    if old:
                        _BATCH_REQUEST_TO_JOB.pop(str(old.get("request_id") or ""), None)
            except (OSError, ValueError) as exc:
                delete_errors.append({"path": str(lexical), "error": _safe_message(exc, 512)})

    return {
        "ok": not delete_errors,
        "audio_root": str(audio_root),
        "batch_root": str(batch_root),
        "quota_bytes": TTS_BATCH_CACHE_QUOTA_BYTES,
        "total_bytes": combined_bytes,
        "audio_bytes": audio_bytes,
        "batch_bytes": batch_bytes,
        "referenced_paths": len(references),
        "audio_directories": rows,
        "batch_directories": [
            {key: value for key, value in row.items() if key != "references"}
            for row in batch_directories
        ],
        "reclaimable_batch_directories": [
            {key: value for key, value in row.items() if key != "references"}
            for row in selected_batch.values()
        ],
        "reclaimable": selected,
        "reclaimable_bytes": (
            sum(int(row["size"]) for row in selected)
            + sum(int(row["size"]) for row in selected_batch.values())
        ),
        "unreclaimed_quota_bytes": quota_remaining,
        "deleted": deleted,
        "deleted_count": len(deleted),
        "delete_errors": delete_errors,
        "project_read_errors": project_errors[:20],
        "batch_read_errors": batch_read_errors[:20],
        "deletion_blocked": deletion_blocked,
        "protected_job_ids": sorted(protected_jobs),
    }


def _load_persisted_batch_jobs() -> None:
    walk = bridge_storage.WalkState()
    directories = [
        path
        for path, is_dir in bridge_storage.bounded_walk(
            TTS_BATCH_ROOT, walk, recursive=False
        )
        if is_dir
    ]
    if walk.errors:
        log.warning(
            "TTS batch startup scan had %d bounded filesystem error(s): %s",
            len(walk.errors), _safe_message(walk.errors[0], 512),
        )
    if walk.truncated:
        log.warning("TTS batch startup scan reached its bounded directory limit")
    def directory_mtime(path: Path) -> float:
        try:
            return float(path.stat().st_mtime)
        except OSError:
            return 0.0

    directories.sort(key=directory_mtime, reverse=True)
    for directory in directories[:TTS_BATCH_MAX_RETAINED]:
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            job = _read_json_file(manifest_path, max_bytes=512 * 1024)
            job_id = str(job.get("id") or "")
            _batch_job_dir(job_id)
            if str(job.get("schema") or "") != TTS_BATCH_SCHEMA:
                continue
            state = str(job.get("state") or "failed")
            if state not in _BATCH_TERMINAL_STATES:
                state = "failed"
                request_record = _read_json_file(
                    directory / "request.json", max_bytes=16 * 1024 * 1024)
                request_body = request_record.get("body")
                if not isinstance(request_body, dict):
                    raise ValueError("persisted TTS batch request body is unavailable")
                checkpoint: dict[str, Any] = {}
                with contextlib.suppress(Exception):
                    checkpoint = _read_json_file(
                        directory / "checkpoint.json", max_bytes=32 * 1024 * 1024)
                recovered_project = checkpoint.get("project")
                if not isinstance(recovered_project, dict):
                    recovered_project = request_body.get("project")
                if not isinstance(recovered_project, dict):
                    recovered_project, _project_dir, _recovered = _load_project(request_body)
                recovered_results = checkpoint.get("results")
                if not isinstance(recovered_results, list):
                    recovered_results = []
                original_project = request_body.get("project")
                if not isinstance(original_project, dict):
                    original_project, _project_dir, _recovered = _load_project(request_body)
                clip_ids = _batch_text_clip_ids(original_project, request_body)
                completed_ids = {
                    str(row.get("text_clip_id") or "")
                    for row in recovered_results if isinstance(row, dict)
                }
                for clip_id in clip_ids:
                    if clip_id not in completed_ids:
                        recovered_results.append({
                            "ok": False,
                            "state": "not-started",
                            "text_clip_id": clip_id,
                            "error": "application stopped before this item started",
                            "attempts": [],
                        })
                generated = sum(
                    1 for row in recovered_results
                    if isinstance(row, dict) and row.get("ok"))
                retryable = [
                    str(row.get("text_clip_id") or "")
                    for row in recovered_results
                    if isinstance(row, dict) and not row.get("ok")
                ]
                public_items = [
                    {
                        "text_clip_id": row.get("text_clip_id"),
                        "request_identity": row.get("request_identity"),
                        "state": row.get("state"),
                        "message": row.get("error") or "ready",
                        "provider": row.get("provider"),
                        "provider_job_id": row.get("provider_job_id"),
                        "audio_clip_id": (row.get("audio_clip") or {}).get("id"),
                        "attempts": row.get("attempts") or [],
                    }
                    for row in recovered_results if isinstance(row, dict)
                ]
                _save_batch_result(job_id, {
                    "schema": "vme.tts.timeline-batch-result",
                    "version": 1,
                    "job_id": job_id,
                    "request_id": job.get("request_id"),
                    "idempotency_root": request_record.get("root_request_id"),
                    "ok": False,
                    "outcome": "interrupted",
                    "errors": ["application stopped before this TTS batch finished"],
                    "warnings": [],
                    "results": recovered_results,
                    "generated": generated,
                    "failed": len(retryable),
                    "canceled": 0,
                    "requested": len(clip_ids),
                    "output_bytes": int(checkpoint.get("output_bytes") or 0),
                    "project": recovered_project,
                    "created_at": utc_now(),
                })
                job.update({
                    "state": state,
                    "phase": "interrupted",
                    "error": "application stopped before this TTS batch finished; retry failed items",
                    "finished_at": utc_now(),
                    "updated_at": utc_now(),
                    "result_available": True,
                    "items": public_items,
                    "completed": len(recovered_results),
                    "succeeded": generated,
                    "failed": len(retryable),
                    "retryable_clip_ids": retryable,
                })
                _persist_batch_manifest(job)
            if bool(job.get("result_available")):
                try:
                    _read_json_file(
                        directory / "result.json", max_bytes=32 * 1024 * 1024)
                except Exception:
                    request_record = _read_json_file(
                        directory / "request.json", max_bytes=16 * 1024 * 1024)
                    request_body = request_record.get("body")
                    if not isinstance(request_body, dict):
                        raise ValueError("persisted TTS batch request body is unavailable")
                    project, _project_dir, _recovered = _load_project(request_body)
                    retryable = _batch_text_clip_ids(project, request_body)
                    job.update({
                        "state": "failed",
                        "phase": "result-missing",
                        "error": (
                            "the persisted TTS result is missing or unreadable; "
                            "retry the affected items"
                        ),
                        "finished_at": job.get("finished_at") or utc_now(),
                        "updated_at": utc_now(),
                        "result_available": False,
                        "retryable_clip_ids": retryable,
                    })
                    _persist_batch_manifest(job)
            _BATCH_JOBS[job_id] = job
            request_id = str(job.get("request_id") or "")
            if request_id:
                _BATCH_REQUEST_TO_JOB[request_id] = job_id
        except Exception as exc:
            log.warning("ignoring invalid persisted TTS batch manifest %s: %s", manifest_path, exc)


def timeline_tts_batch_metrics() -> dict[str, Any]:
    with _BATCH_LOCK:
        states: dict[str, int] = {}
        for job in _BATCH_JOBS.values():
            state = str(job.get("state") or "failed")
            states[state] = states.get(state, 0) + 1
        return {
            "schema": TTS_BATCH_SCHEMA,
            "version": TTS_BATCH_VERSION,
            "retained": len(_BATCH_JOBS),
            "states": states,
            "futures": len(_BATCH_FUTURES),
            "reserved_bytes": sum(_BATCH_RESERVED_BYTES.values()),
            "executor": _BATCH_EXECUTOR.metrics(),
            "limits": {
                "items": TTS_BATCH_MAX_ITEMS,
                "item_text_chars": bridge_tts.TTS_MAX_TEXT_CHARS,
                "total_text_chars": TTS_BATCH_MAX_TOTAL_CHARS,
                "wall_seconds": TTS_BATCH_MAX_WALL_SECONDS,
                "attempts": TTS_BATCH_MAX_ATTEMPTS,
                "item_output_bytes": bridge_tts.TTS_MAX_AUDIO_BYTES,
                "batch_output_bytes": TTS_BATCH_MAX_OUTPUT_BYTES,
                "cache_quota_bytes": TTS_BATCH_CACHE_QUOTA_BYTES,
            },
        }


def shutdown_timeline_tts_batches(timeout: float = 5.0) -> dict[str, Any]:
    with _BATCH_LOCK:
        rows = [
            (job_id, _BATCH_CANCEL.get(job_id), _BATCH_FUTURES.get(job_id))
            for job_id, job in _BATCH_JOBS.items()
            if str(job.get("state") or "") not in _BATCH_TERMINAL_STATES
        ]
    _BATCH_EXECUTOR.close_admission()
    queued = 0
    for job_id, cancel, future in rows:
        if cancel is not None:
            cancel.set()
        if future is not None and future.cancel():
            queued += 1
            with _BATCH_LOCK:
                job = copy.deepcopy(_BATCH_JOBS.get(job_id) or {})
            _terminalize_queued_batch_cancel(
                job_id,
                job,
                message="Canceled before batch work started during application shutdown",
                phase="shutdown",
            )
        else:
            _batch_set(job_id, state="cancel-requested", phase="shutdown-cancelling")
    deadline = time.monotonic() + max(0.1, float(timeout))
    for _job_id, _cancel, future in rows:
        if future is None or future.done():
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        with contextlib.suppress(Exception):
            future.result(timeout=remaining)
    _BATCH_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    return {
        "cancel_requested": len(rows),
        "queued_cancelled": queued,
        "unfinished": sum(1 for _jid, _cancel, future in rows if future and not future.done()),
    }


_load_persisted_batch_jobs()


__all__ = [
    "generate_timeline_tts",
    "generate_timeline_tts_batch",
    "submit_timeline_tts_batch",
    "get_timeline_tts_batch_job",
    "list_timeline_tts_batch_jobs",
    "cancel_timeline_tts_batch_job",
    "get_timeline_tts_batch_result",
    "get_timeline_tts_batch_diagnostics",
    "retry_timeline_tts_batch_job",
    "timeline_tts_batch_metrics",
    "shutdown_timeline_tts_batches",
    "audit_tts_assets",
    "audit_generated_tts_cache",
]
