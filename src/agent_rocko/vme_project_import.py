"""Bounded donor JSON migration. File selection and CAS ingress stay explicit.

Source strings identify missing media; they are never opened or requested.
The original supplied JSON is archived separately from the portable project.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping
from pathlib import PurePosixPath

from .bounded_json import loads_bounded_json
from .vme_project_store import (
    MAX_VME_CLIPS,
    MAX_VME_MEDIA_ITEMS,
    _FORBIDDEN_SOURCE_FIELDS,
    _validated_project,
    empty_vme_project,
)

MAX_DONOR_JSON_BYTES = 4 * 1024**2
DONOR_PROJECT_MEDIA_TYPE = "application/vnd.agent-rocko.vme-donor-project+json"


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{label} must be a finite number")
    return value


def _label(value):
    return PurePosixPath(str(value).replace("\\", "/")).name[:255] or "Missing media"


def _source_label(value):
    parts = PurePosixPath(str(value).replace("\\", "/")).parts
    return (
        "/".join(
            part for part in parts[-2:] if part not in {"/", ".."} and ":" not in part
        )[-255:]
        or "Missing media"
    )


def _clean(value, removed, location="project"):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key.casefold() in _FORBIDDEN_SOURCE_FIELDS or key in {
                "ref",
                "agent_rocko_authority",
            }:
                if item not in (None, ""):
                    removed.append(f"{location}.{key}")
                continue
            result[key] = _clean(item, removed, f"{location}.{key}")
        return result
    if isinstance(value, list):
        return [
            _clean(item, removed, f"{location}[{index}]")
            for index, item in enumerate(value)
        ]
    return value


def inspect_donor_project(source_text, media_map, artifacts):
    if not isinstance(source_text, str):
        raise ValueError("source_text must contain the selected donor JSON")
    encoded = source_text.encode("utf-8")
    if len(encoded) > MAX_DONOR_JSON_BYTES:
        raise ValueError("Donor project exceeds the 4 MiB import limit")
    raw = loads_bounded_json(encoded, max_bytes=MAX_DONOR_JSON_BYTES)
    if not isinstance(raw, dict):
        raise ValueError("Donor project must be an object")
    if isinstance(raw.get("project"), dict):
        raw = raw["project"]
    if raw.get("schema", "vme.project") != "vme.project" or raw.get("version", 1) != 1:
        raise ValueError("Only donor vme.project version 1 can be imported")
    if not isinstance(media_map, Mapping) or len(media_map) > MAX_VME_MEDIA_ITEMS:
        raise ValueError("media_map must be a bounded source-key to artifact map")
    timeline = raw.get("timeline", raw)
    if not isinstance(timeline, dict) or not isinstance(
        timeline.get("clips", []), list
    ):
        raise ValueError("Donor timeline.clips must be an array")
    clips = timeline.get("clips", [])
    if len(clips) > MAX_VME_CLIPS:
        raise ValueError("Donor timeline has too many clips")
    removed, warnings = [], []
    project = empty_vme_project()
    # The durable create request must be identical on a lost-response retry.
    project["updated_at"] = "1970-01-01T00:00:00+00:00"
    project["output"].update(_clean(raw.get("output", {}), removed, "output"))
    project["output"]["filename"] = _label(project["output"]["filename"])
    project["timeline"].update(
        _clean({k: v for k, v in timeline.items() if k != "clips"}, removed, "timeline")
    )
    project["timeline"]["clips"] = []
    project["media_bin"] = []
    # Do not transfer provider credentials or donor-private worker settings.
    if raw.get("tts") or raw.get("ai"):
        warnings.append(
            "Donor Speech/AI settings remain in the archived JSON; choose AR engines and models separately."
        )
    tracks = project["timeline"].get("tracks", [])
    if clips and "tracks" not in timeline:
        tracks = []
    if not isinstance(tracks, list):
        raise ValueError("Donor tracks must be an array")
    track_map = {row.get("track"): row for row in tracks if isinstance(row, dict)}
    cursors, sources, media_by_id, manifests = {}, {}, {}, {}
    for index, original in enumerate(clips):
        if not isinstance(original, dict):
            raise ValueError(f"Clip {index + 1} must be an object")
        clip = _clean(original, removed, f"clips[{index}]")
        clip.setdefault("id", f"legacy-clip-{index + 1}")
        source = next(
            (
                original[key]
                for key in ("path", "source_path", "file", "ref")
                if original.get(key)
            ),
            "",
        )
        if not isinstance(source, str) or len(source) > 4096:
            raise ValueError(f"Clip {index + 1} source must be a bounded string")
        kind = original.get("type", "video")
        suffix = PurePosixPath(source.replace("\\", "/")).suffix.lower()
        if kind != "text":
            if suffix in {
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".bmp",
                ".gif",
                ".tif",
                ".tiff",
            }:
                kind = "image"
            elif suffix in {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".wma"}:
                kind = "audio"
        clip["type"] = kind
        track = clip.setdefault(
            "track", 0 if kind in {"image", "video"} else 1 if kind == "audio" else 2
        )
        if isinstance(track, bool) or not isinstance(track, int):
            raise ValueError(f"Clip {index + 1} track must be an integer")
        if track not in track_map:
            row = {
                "track": track,
                "type": "video" if kind == "image" else kind,
                "name": f"Layer {track}",
            }
            tracks.append(row)
            track_map[track] = row
        start = _number(
            original.get("in_time", original.get("start", original.get("in", 0))) or 0,
            "Source start",
        )
        end = original.get("out_time", original.get("end", original.get("out")))
        duration = original.get("duration")
        if end is not None:
            duration = _number(end, "Source end") - start
        elif duration is None and kind in {"text", "image"}:
            duration = 4
        needs_duration = duration is None
        if needs_duration:
            duration = 5
            warnings.append(
                f"Clip {clip['id']}: source duration is unknown; the five-second placeholder must be given a duration when relinking."
            )
        duration = _number(duration, "Duration")
        clip.update(in_time=start, duration=duration)
        if end is not None:
            clip["out_time"] = end
        position = original.get("timeline_start", original.get("start_at"))
        if position is None:
            position = cursors.get(track, 0) + _number(
                original.get("gap_before", 0), "Gap"
            )
        clip["timeline_start"] = _number(position, "Timeline start")
        cursors[track] = max(cursors.get(track, 0), position + duration)
        if clip.get("sidecars"):
            # Donor disk sidecars are not AR's verified audio-bound CAS sidecars.
            clip.pop("sidecars")
            warnings.append(
                f"Clip {clip['id']}: donor Speech sidecars remain in the original JSON; import subtitle files separately."
            )
        if kind != "text":
            identity = source.replace("\\", "/") or "missing-clip:" + str(clip["id"])
            key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            record = sources.setdefault(
                key,
                {
                    "source_key": key,
                    "label": _source_label(
                        source or original.get("filename", "Missing media")
                    ),
                    "clip_ids": [],
                    "missing": False,
                },
            )
            record["clip_ids"].append(clip["id"])
            clip["donor_source_key"] = key
            artifact_id = media_map.get(key)
            record["missing"] |= artifact_id is None or needs_duration
            if artifact_id is not None:
                if not isinstance(artifact_id, str):
                    raise ValueError("Replacement must be a CAS artifact identity")
                if artifact_id not in manifests:
                    manifests[artifact_id] = artifacts.verify(artifact_id)
                manifest = manifests[artifact_id]
                if not manifest.media_type.startswith(kind + "/"):
                    raise ValueError(
                        f"Replacement type does not match {record['label']}"
                    )
                media_id = "import-" + manifest.sha256[:24]
                media_by_id[media_id] = {
                    "media_id": media_id,
                    "artifact_id": manifest.artifact_id,
                    "sha256": manifest.sha256,
                    "size_bytes": manifest.size_bytes,
                    "media_type": manifest.media_type,
                    "display_name": record["label"],
                }
                clip["media_id"] = media_id
            if artifact_id is None or needs_duration:
                clip["placeholder"] = {
                    "state": "pending",
                    "reason": "donor_media_missing"
                    if not needs_duration
                    else "donor_duration_required",
                    "label": record["label"],
                    "needs_duration": needs_duration,
                }
            else:
                clip.pop("placeholder", None)
        project["timeline"]["clips"].append(clip)
    unknown = set(media_map) - set(sources)
    if unknown:
        raise ValueError("media_map contains source keys absent from this project")
    project["timeline"]["tracks"] = tracks
    project["media_bin"] = list(media_by_id.values())
    project = _validated_project(project)
    source_sha256 = hashlib.sha256(encoded).hexdigest()
    return {
        "schema_version": 1,
        "source_sha256": source_sha256,
        "project": project,
        "sources": list(sources.values()),
        "missing_count": sum(row["missing"] for row in sources.values()),
        "warnings": warnings[:100],
        "warning_count": len(warnings),
        "removed_source_field_count": len(removed),
        "reads_source_paths": False,
    }


def archive_donor_project(source_text, artifacts):
    return artifacts.put_bytes(
        source_text.encode("utf-8"),
        media_type=DONOR_PROJECT_MEDIA_TYPE,
        producer="agent-rocko.vme.project-import",
        metadata={"document_kind": "donor_project_original"},
    )
