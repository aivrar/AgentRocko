"""Pure, bounded timeline Speech selection and revision-safe placement plans."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from .contract_spine.json_value import thaw_json_value
from .vme_subtitles import build_subtitle_clips, normalize_subtitle_style, parse_srt_subtitles

MAX_SPEECH_BATCH_ITEMS = 100
MAX_SPEECH_BATCH_TEXT = 200_000


def canonical(value):
    return json.dumps(thaw_json_value(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def fingerprint(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value


def _options(value, label):
    if not isinstance(value, Mapping) or set(value) - {"model", "request", "consent"}:
        raise ValueError(f"{label} accepts model, request and optional reference consent")
    request = value.get("request", {})
    if not isinstance(request, Mapping) or "text" in request or len(canonical(request)) > 64 * 1024:
        raise ValueError(f"{label}.request must be a bounded settings object without text")
    return thaw_json_value(value)


def speech_batch_plan(project, payload):
    """Explicit selection; reject misspelled IDs instead of silently shrinking scope."""
    allowed = {"scope", "clip_ids", "text_track", "speech", "placement", "timeout_seconds", "continue_on_error"}
    if not isinstance(payload, Mapping) or set(payload) - allowed:
        raise ValueError("Timeline Speech options contain unsupported fields")
    scope = payload.get("scope", "selected")
    texts = [clip for clip in project["timeline"]["clips"] if clip["type"] == "text"]
    if scope == "selected":
        ids = payload.get("clip_ids")
        if not isinstance(ids, (list, tuple)) or not ids or len(ids) > MAX_SPEECH_BATCH_ITEMS or any(not isinstance(item, str) for item in ids) or len(set(ids)) != len(ids):
            raise ValueError("Select 1 to 100 unique text clip IDs")
        if set(ids) - {clip["id"] for clip in texts}:
            raise ValueError("Selected text clips are no longer present")
        selected = [clip for clip in texts if clip["id"] in ids]
    elif scope == "track":
        track = _integer(payload.get("text_track"), "Text track", 0, 200)
        selected = [clip for clip in texts if clip["track"] == track]
    elif scope == "all":
        selected = texts
    else:
        raise ValueError("Speech scope must be selected, track or all")
    if not 1 <= len(selected) <= MAX_SPEECH_BATCH_ITEMS:
        raise ValueError("Speech batches require 1 to 100 text clips")
    if sum(len(clip["text"]) for clip in selected) > MAX_SPEECH_BATCH_TEXT:
        raise ValueError("Speech batch exceeds 200,000 text characters")
    selected.sort(key=lambda clip: (clip.get("timeline_start", clip.get("start_at", 0)), clip["track"], clip["id"]))
    project_options = _options(project.get("speech", {}), "Project speech")
    overrides = _options(payload.get("speech", {}), "Speech overrides")
    items = []
    for clip in selected:
        clip_options = _options(clip.get("speech", {}), "Clip speech")
        combined = {**project_options, **clip_options, **overrides}
        model = combined.get("model")
        if not isinstance(model, str) or not model or len(model) > 64:
            raise ValueError("Choose a Speech model")
        request = {**project_options.get("request", {}), **clip_options.get("request", {}), **overrides.get("request", {}), "text": clip["text"]}
        items.append({"clip_id": clip["id"], "source_fingerprint": fingerprint(clip),
            "source_clip": thaw_json_value(clip), "model": model, "request": request,
            "consent": combined.get("consent")})
    tracks = {row["track"]: row for row in project["timeline"]["tracks"]}
    placement = payload.get("placement", {})
    defaults = {"audio_track": None, "subtitle_track": None, "captions": False,
        "replace_source_text": False, "replace_subtitles": "source", "text_style": None}
    if not isinstance(placement, Mapping) or set(placement) - (set(defaults) | {"normalize_audio"}):
        raise ValueError("Speech placement contains unsupported fields")
    placement = {**defaults, **thaw_json_value(placement)}
    if type(placement.get("normalize_audio", False)) is not bool:
        raise ValueError("normalize_audio must be boolean")
    for key in ("captions", "replace_source_text"):
        if type(placement[key]) is not bool:
            raise ValueError(f"{key} must be boolean")
    if placement["replace_source_text"] and not placement["captions"]:
        raise ValueError("Replacing source text requires generated captions")
    if placement["replace_subtitles"] not in {"none", "source", "track"}:
        raise ValueError("Caption replacement scope must be none, source or track")
    for key, kind in (("audio_track", "audio"), ("subtitle_track", "text")):
        if key == "subtitle_track" and not placement["captions"]:
            continue
        track = placement[key]
        if track is None:
            track = next(
                (key for key, row in sorted(tracks.items())
                 if row["type"] == kind and not row.get("locked", False)),
                None,
            )
            if track is None:
                track = next((key for key in range(201) if key not in tracks), None)
        _integer(track, key, 0, 200)
        if track in tracks and tracks[track]["type"] != kind:
            raise ValueError(f"{key} is not a compatible layer")
        tracks[track] = {"track": track, "type": kind}
        placement[key] = track
    if placement["text_style"] is not None:
        placement["text_style"] = normalize_subtitle_style(placement["text_style"])
    keep_going = payload.get("continue_on_error", False)
    if type(keep_going) is not bool:
        raise ValueError("continue_on_error must be boolean")
    return {"schema_version": 1, "items": items, "placement": placement,
        "timeout_seconds": _integer(payload.get("timeout_seconds", 1800), "Timeout", 30, 7200),
        "continue_on_error": keep_going, "provider_calls": False}


def placement_command(project, items, placement, batch_id, artifacts):
    """One compound command; completed generations survive a project conflict."""
    by_id = {clip["id"]: clip for clip in project["timeline"]["clips"]}
    for item in items:
        if item["clip_id"] not in by_id or fingerprint(by_id[item["clip_id"]]) != item["source_fingerprint"]:
            raise ValueError("A selected source clip changed; review the saved audio before placing it")
    commands = []
    tracks = {row["track"]: row for row in project["timeline"]["tracks"]}
    for track, kind in ((placement["audio_track"], "audio"), (placement["subtitle_track"], "text")):
        if track is None or (kind == "text" and not placement["captions"]):
            continue
        if track in tracks:
            if tracks[track]["type"] != kind:
                raise ValueError("A selected placement layer changed type")
        else:
            commands.append({"type": "add_track", "track": {"track": track, "type": kind, "name": "Speech" if kind == "audio" else "Captions"}})
    selected = {item["clip_id"] for item in items}
    remove = set()
    if placement["replace_source_text"]:
        remove.update(selected)
    if placement["captions"] and placement["replace_subtitles"] != "none":
        for clip in project["timeline"]["clips"]:
            if (clip["type"] == "text" and clip["track"] == placement["subtitle_track"]
                    and clip.get("source") in {"subtitle", "tts_srt"}
                    and (placement["replace_subtitles"] == "track" or clip.get("source_clip_id") in selected)):
                remove.add(clip["id"])
    commands.extend({"type": "remove_clip", "clip_id": clip_id} for clip_id in sorted(remove))
    for index, item in enumerate(items):
        result = item["result"]
        audio = artifacts.verify(result["audio_artifact_id"])
        namespace = fingerprint({"batch": batch_id, "clip": item["clip_id"]})[:16]
        media_id = "speech-media-" + namespace
        commands.append({"type": "register_artifact", "media_id": media_id, "artifact_id": audio.artifact_id,
            "display_name": "Speech: " + item["source_clip"]["text"][:120]})
        start = item["source_clip"].get("timeline_start", item["source_clip"].get("start_at", 0))
        clip = {"id": "speech-" + namespace, "type": "audio", "track": placement["audio_track"],
            "media_id": media_id, "timeline_start": start, "duration": result["duration_seconds"],
            "source": "tts", "source_clip_id": item["clip_id"], "speech_batch_id": batch_id}
        if placement.get("normalize_audio", False):
            clip["normalize_audio"] = True
        if result.get("sidecars"):
            clip["sidecars"] = dict(result["sidecars"])
        commands.append({"type": "add_clip", "clip": clip})
        if placement["captions"]:
            srt = artifacts.require(result["sidecars"]["srt"])
            if srt.size_bytes > 2 * 1024**2:
                raise ValueError("Generated captions exceed the timeline import limit")
            cues = parse_srt_subtitles(b"".join(artifacts.iter_range(srt.artifact_id)).decode("utf-8-sig"))
            captions = build_subtitle_clips(cues, track=placement["subtitle_track"], start_offset_seconds=start,
                text_style=placement["text_style"] or item["source_clip"].get("text_style", {}), identity_namespace=namespace)
            for caption in captions:
                commands.append({"type": "add_clip", "clip": {**caption, "source_clip_id": item["clip_id"], "speech_batch_id": batch_id}})
    return {"type": "compound", "commands": commands}
