"""Versioned preview/export contract, transition planning, and render preflight.

The JSON asset is the single transition identifier/semantics source consumed by
the Python renderer and exposed to the browser.  This module deliberately does
not import bridge_tools or bridge_project, which keeps it safe to use from both
without a cycle.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import bridge_anim


ROOT = Path(__file__).resolve().parent
CONTRACT_PATH = ROOT / "contracts" / "render_contract.v2.json"


def _load_contract() -> dict[str, Any]:
    value = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    if value.get("schema") != "vme.render-contract" or int(value.get("version") or 0) != 2:
        raise RuntimeError(f"unsupported render contract asset: {CONTRACT_PATH}")
    types = value.get("transitions", {}).get("types")
    if not isinstance(types, dict) or "cut" not in types:
        raise RuntimeError(f"render contract has no transition catalog: {CONTRACT_PATH}")
    return value


CONTRACT = _load_contract()
CONTRACT_ID = str(CONTRACT["identifier"])
CONTRACT_VERSION = int(CONTRACT["version"])
TRANSITIONS: dict[str, dict[str, Any]] = copy.deepcopy(
    CONTRACT["transitions"]["types"]
)
ENDPOINT_TRANSITIONS = frozenset(
    str(value) for value in CONTRACT["transitions"].get("endpoint_types", [])
)
if not ENDPOINT_TRANSITIONS or not ENDPOINT_TRANSITIONS.issubset(TRANSITIONS):
    raise RuntimeError(f"render contract has invalid endpoint transition types: {CONTRACT_PATH}")
TRANSITION_PAIR_SCHEMA = str(CONTRACT["transitions"]["pair_schema"])
MANIFEST_SCHEMA = str(CONTRACT["manifest"]["schema"])
MANIFEST_VERSION = int(CONTRACT["manifest"]["version"])
MIN_TRANSITION_SECONDS = float(CONTRACT["transitions"]["duration"]["minimum_seconds"])
MAX_TRANSITION_SECONDS = float(CONTRACT["transitions"]["duration"]["maximum_seconds"])
TRANSITION_CLIP_FRACTION = float(CONTRACT["transitions"]["duration"]["clip_fraction_limit"])

_VISUAL_BEAT_TARGETS = (
    set(bridge_anim.BEAT_EFFECT_RENDER_TARGETS)
    | set(bridge_anim.BEAT_TRANSFORM_RENDER_TARGETS)
)

QUALIFIED_ACCELERATION_MODES = frozenset({"auto", "cpu", "gpu"})
QUALIFIED_SCALE_QUALITY_MODES = frozenset(
    {"auto", "fast", "bilinear", "bicubic", "lanczos", "spline", "hq"}
)
QUALIFIED_FPS_INTERPOLATION_MODES = frozenset({"auto", "off", "minterpolate"})


@dataclass(frozen=True, slots=True)
class VmeRenderOutputModeQualification:
    """Output mode policy; actual GPU qualification belongs to the runtime."""

    requested_acceleration: str
    effective_acceleration: str | None
    requested_scale_quality: str
    effective_scale_quality: str | None
    requested_fps_interpolation: str
    effective_fps_interpolation: str | None
    errors: tuple[str, ...]

    @property
    def qualified(self) -> bool:
        return not self.errors


def _output_mode(output: Mapping[str, Any], key: str, default: str) -> str:
    raw = output.get(key, default)
    if raw is None:
        return default
    normalized = str(raw).strip().lower()
    return normalized or default


def validate_render_output_modes(
    output: Mapping[str, Any],
) -> VmeRenderOutputModeQualification:
    """Return one fail-closed qualification decision for render output modes.

    Auto remains CPU without a host-qualified encoder selection. GPU encoding
    requires a real runtime probe and resource binding; filters stay on CPU.
    AI-upscale and RIFE remain unavailable.
    """

    if not isinstance(output, Mapping):
        raise TypeError("render output must be an object")
    acceleration = _output_mode(output, "acceleration", "auto")
    scale_quality = _output_mode(output, "scale_quality", "auto")
    fps_interpolation = _output_mode(output, "fps_interpolation", "auto")
    errors: list[str] = []
    if acceleration not in QUALIFIED_ACCELERATION_MODES:
        errors.append(
            "output.acceleration is not qualified; use 'auto', 'cpu', or 'gpu'"
        )
    if scale_quality not in QUALIFIED_SCALE_QUALITY_MODES:
        errors.append(
            "output.scale_quality is not qualified; AI scaling is unavailable "
            "and a qualified CPU scaling mode is required"
        )
    if fps_interpolation not in QUALIFIED_FPS_INTERPOLATION_MODES:
        errors.append(
            "output.fps_interpolation is not qualified; RIFE is unavailable, "
            "so use 'auto', 'off', or 'minterpolate'"
        )
    effective_scale_quality = None
    if scale_quality in QUALIFIED_SCALE_QUALITY_MODES:
        effective_scale_quality = {
            "auto": "lanczos",
            "hq": "lanczos",
        }.get(scale_quality, scale_quality)
    return VmeRenderOutputModeQualification(
        requested_acceleration=acceleration,
        effective_acceleration=(
            ("runtime_selected" if acceleration == "gpu" else "cpu") if acceleration in QUALIFIED_ACCELERATION_MODES else None
        ),
        requested_scale_quality=scale_quality,
        effective_scale_quality=effective_scale_quality,
        requested_fps_interpolation=fps_interpolation,
        effective_fps_interpolation=(
            ("minterpolate" if fps_interpolation == "minterpolate" else "off")
            if fps_interpolation in QUALIFIED_FPS_INTERPOLATION_MODES
            else None
        ),
        errors=tuple(errors),
    )


def public_contract() -> dict[str, Any]:
    """Return an isolated contract copy suitable for API responses."""
    return copy.deepcopy(CONTRACT)


def contract_digest() -> str:
    canonical = json.dumps(CONTRACT, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _visual(clip: dict) -> bool:
    return str(clip.get("type", clip.get("media_type", "video")) or "video").lower() in {
        "video", "image"
    }


def _clip_id(clip: dict, index: int) -> str:
    value = str(clip.get("id", "") or "").strip()
    return value or f"legacy-clip-{index}"


def _duration(clip: dict, fallback: float | None = None) -> float | None:
    if fallback is not None:
        try:
            value = float(fallback)
            if math.isfinite(value):
                return max(0.0, value)
        except (TypeError, ValueError):
            pass
    start = clip.get("start", clip.get("in_time", 0.0))
    end = clip.get("end", clip.get("out_time"))
    if end not in (None, ""):
        try:
            value = float(end) - float(start or 0.0)
            return max(0.0, value) if math.isfinite(value) else None
        except (TypeError, ValueError):
            return None
    for key in ("duration", "src_duration", "srcDuration"):
        if clip.get(key) not in (None, ""):
            try:
                value = float(clip[key])
                return max(0.0, value) if math.isfinite(value) else None
            except (TypeError, ValueError):
                return None
    metadata = clip.get("media_metadata", clip.get("mediaMetadata"))
    if isinstance(metadata, dict) and metadata.get("duration") not in (None, ""):
        try:
            value = float(metadata["duration"])
            return max(0.0, value) if math.isfinite(value) else None
        except (TypeError, ValueError):
            return None
    return None


def _start_at(clip: dict) -> float:
    try:
        value = float(clip.get("start_at", clip.get("timeline_start", 0.0)) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, value) if math.isfinite(value) else 0.0


def _track_opacity(clip: dict) -> float:
    raw = clip.get(
        "track_opacity",
        clip.get("trackOpacity", clip.get("opacity", 1.0)),
    )
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value):
        return 1.0
    return max(0.0, min(1.0, value))


def _endpoint_noncut(clip: dict, key: str) -> bool:
    raw = clip.get(key)
    return isinstance(raw, dict) and str(raw.get("type", "cut") or "cut").lower() != "cut"


def _endpoint_validation_error(spec: Any, label: str) -> str | None:
    if spec is None:
        return None
    if not isinstance(spec, dict):
        return f"{label} endpoint must be an object"
    transition_type = str(spec.get("type", "cut") or "cut").lower()
    if transition_type not in ENDPOINT_TRANSITIONS:
        return f"{label} endpoint has unsupported transition '{transition_type}'"
    try:
        duration = float(spec.get("duration", 0.5))
    except (TypeError, ValueError):
        return f"{label} endpoint duration must be numeric"
    if not math.isfinite(duration) or duration <= 0:
        return f"{label} endpoint duration must be greater than zero"
    return None


def _incoming_preroll_conflict(clip: dict) -> str | None:
    """Return an explicitly unsupported incoming negative-time state."""
    def number(value: Any) -> float:
        try:
            parsed = float(value or 0.0)
            return parsed if math.isfinite(parsed) else 0.0
        except (TypeError, ValueError):
            return 0.0

    clip_id = str(clip.get("id", "") or "")
    try:
        clip_track = int(clip.get("track", 0) or 0)
    except (TypeError, ValueError):
        clip_track = 0
    raw_sources = clip.get("beat_sources")
    source_ids = {
        str(item.get("id", "") or "")
        for item in (raw_sources if isinstance(raw_sources, list) else [])
        if isinstance(item, dict) and str(item.get("id", "") or "")
    }

    def reactor_applies(origin: str, reactor: Any) -> bool:
        if not isinstance(reactor, dict) or reactor.get("enabled", True) is False:
            return False
        scope = str(reactor.get("scope", "track") or "track").lower()
        if scope == "background":
            return False
        target_clip_id = str(reactor.get("target_clip_id", "") or "")
        if target_clip_id and target_clip_id != clip_id:
            return False
        # Timeline/track reactors with clip scope require an explicit clip;
        # an item stored directly on a clip implicitly targets that clip.
        if scope == "clip" and not target_clip_id and origin != "beat_reactors":
            return False
        if scope == "track":
            try:
                target_track = int(reactor.get("target_track", clip_track))
            except (TypeError, ValueError):
                target_track = clip_track
            if target_track != clip_track:
                return False
        source_id = str(reactor.get("source_id", "") or "")
        if source_id:
            if source_id not in source_ids:
                return False
        elif not source_ids:
            return False
        targets = reactor.get("targets")
        if isinstance(targets, list) and targets:
            if not any(
                isinstance(target, dict)
                and str(target.get("property", target.get("target", "")) or "").lower()
                in _VISUAL_BEAT_TARGETS
                for target in targets
            ):
                return False
        elif not str(reactor.get("preset", "") or ""):
            return False
        return True

    for key in ("timeline_beat_reactors", "track_beat_reactors", "beat_reactors"):
        for reactor in clip.get(key) if isinstance(clip.get(key), list) else []:
            if reactor_applies(key, reactor):
                return "incoming beat-reactive state cannot be frozen at official local time zero"
    autonomous = {
        "strobe", "camera_push_in", "camera_push_out", "camera_pan_left",
        "camera_pan_right", "camera_pan_up", "camera_pan_down", "camera_shake",
        "glitch", "vhs_damage", "rgb_jitter", "echo_trails", "light_flash",
    }
    effects = list(clip.get("effects") or []) + list(clip.get("track_effects") or [])
    for effect in effects:
        if not isinstance(effect, dict) or effect.get("enabled", True) is False:
            continue
        effect_type = str(effect.get("type", "") or "").lower()
        keyframed_flash = False
        if effect_type == "light_flash":
            identity = bridge_anim.normalize_effect_id(
                effect.get("effect_id", effect.get("effectId", effect.get("id", ""))))
            group = bridge_anim.find_keyframe_group(clip.get("keyframes"), "light_flash.strength", identity)
            matching = [item for item in effects if isinstance(item, dict)
                        and str(item.get("type", "")).lower() == "light_flash"]
            if group is None and len(matching) == 1:
                group = bridge_anim.find_keyframe_group(clip.get("keyframes"), "light_flash.strength")
            points = group.get("points") if group else None
            group_identity = bridge_anim.normalize_effect_id(
                group.get("effect_id", group.get("effectId", ""))) if group else ""
            exact_matches = [item for item in matching if not group_identity or
                bridge_anim.normalize_effect_id(item.get("effect_id", item.get("effectId", item.get("id", "")))) == group_identity]
            # Numeric animation replaces the autonomous pulse and the AR
            # compositor freezes its value at local zero. Its full identity,
            # timing and point contract is checked before transition planning.
            keyframed_flash = (
                len(exact_matches) == 1
                and isinstance(points, list) and 1 <= len(points) <= bridge_anim.MAX_KEYFRAME_POINTS
                and all(isinstance(point, dict)
                        and isinstance(point.get("value"), (int, float))
                        and not isinstance(point["value"], bool)
                        and math.isfinite(point["value"]) and 0 <= point["value"] <= 2
                        and isinstance(point.get("time"), (int, float))
                        and not isinstance(point["time"], bool)
                        and math.isfinite(point["time"]) and point["time"] >= 0
                        and point.get("ease", "linear") in bridge_anim.KEYFRAME_EASINGS
                        for point in points)
            )
        if effect_type in autonomous and not keyframed_flash:
            return f"incoming temporal effect '{effect_type}' cannot be frozen during source pre-roll"
        if effect_type == "scanlines" and (
            abs(number(effect.get("scroll_speed"))) > 0.001
            or number(effect.get("flicker")) > 0.001
        ):
            return "incoming temporal scanlines cannot be frozen during source pre-roll"
        if effect_type == "zoom_blur" and number(effect.get("pulse")) > 0.001:
            return "incoming zoom-blur pulse cannot be frozen during source pre-roll"
        if effect_type == "chromatic_aberration" and number(effect.get("jitter")) > 0.001:
            return "incoming chromatic jitter cannot be frozen during source pre-roll"
    return None


def _legacy_pairs(clips: list[dict], transitions: list[dict]) -> list[dict]:
    """Convert the old N-1 array only when each non-cut edge is unambiguous."""
    out: list[dict] = []
    for index, raw in enumerate(transitions or []):
        if not isinstance(raw, dict) or str(raw.get("type", "cut") or "cut").lower() == "cut":
            continue
        if index + 1 >= len(clips):
            out.append({"_legacy_index": index, **raw})
            continue
        out.append({
            "schema": TRANSITION_PAIR_SCHEMA,
            "from_clip_id": _clip_id(clips[index], index),
            "to_clip_id": _clip_id(clips[index + 1], index + 1),
            "type": raw.get("type", "cut"),
            "duration": raw.get("duration", 0.5),
            "_legacy_index": index,
        })
    return out


def plan_transitions(
    clips: list[dict],
    *,
    transition_pairs: list[dict] | None = None,
    legacy_transitions: list[dict] | None = None,
    durations: list[float] | None = None,
    defer_unknown_durations: bool = False,
) -> dict[str, Any]:
    """Validate and resolve transition pairs without invoking FFmpeg.

    Returns ``{ok, transitions, warnings, errors}``.  Each resolved transition
    carries clip indexes, boundary, requested/effective duration, and the
    canonical xfade/preview identifiers.
    """
    clips = [c for c in (clips or []) if isinstance(c, dict)]
    errors: list[str] = []
    warnings: list[str] = []
    ids: dict[str, int] = {}
    duplicate_ids: set[str] = set()
    for index, clip in enumerate(clips):
        clip_id = _clip_id(clip, index)
        if clip_id in ids:
            duplicate_ids.add(clip_id)
        else:
            ids[clip_id] = index
    if duplicate_ids:
        errors.append("duplicate clip identity: " + ", ".join(sorted(duplicate_ids)))

    raw_pairs = transition_pairs if isinstance(transition_pairs, list) else None
    if raw_pairs is None:
        legacy = legacy_transitions or []
        for legacy_index, raw in enumerate(legacy):
            if not isinstance(raw, dict):
                errors.append(f"legacy transition[{legacy_index}] must be an object")
        raw_pairs = _legacy_pairs(clips, legacy)

    visual_by_track: dict[int, list[int]] = {}
    for index, clip in enumerate(clips):
        if _visual(clip):
            visual_by_track.setdefault(int(clip.get("track", 0) or 0), []).append(index)
    for indexes in visual_by_track.values():
        indexes.sort(key=lambda i: (_start_at(clips[i]), _clip_id(clips[i], i)))
    visual_neighbors = {
        (indexes[pos], indexes[pos + 1])
        for indexes in visual_by_track.values()
        for pos in range(len(indexes) - 1)
    }

    resolved: list[dict[str, Any]] = []
    seen_edges: set[tuple[int, int]] = set()
    windows_by_track: dict[int, list[tuple[float, float, str, bool]]] = {}
    for pair_index, raw in enumerate(raw_pairs):
        if not isinstance(raw, dict):
            errors.append(f"transition pair[{pair_index}] must be an object")
            continue
        pair_schema = str(raw.get("schema", "") or "")
        if pair_schema and pair_schema != TRANSITION_PAIR_SCHEMA:
            errors.append(
                f"transition pair[{pair_index}] has unsupported schema '{pair_schema}'"
            )
            continue
        if not pair_schema and "_legacy_index" not in raw:
            warnings.append(
                f"transition pair[{pair_index}] omitted schema; interpreted as {TRANSITION_PAIR_SCHEMA}"
            )
        t_type = str(raw.get("type", "cut") or "cut").lower()
        if t_type == "cut":
            continue
        if t_type not in TRANSITIONS:
            errors.append(f"transition pair[{pair_index}] has unsupported type '{t_type}'")
            continue
        from_id = str(raw.get("from_clip_id", raw.get("from", "")) or "").strip()
        to_id = str(raw.get("to_clip_id", raw.get("to", "")) or "").strip()
        if not from_id or not to_id:
            legacy_index = raw.get("_legacy_index")
            errors.append(
                f"transition pair[{pair_index}]"
                + (f" (legacy transition[{legacy_index}])" if legacy_index is not None else "")
                + " must identify from_clip_id and to_clip_id"
            )
            continue
        if from_id not in ids or to_id not in ids:
            missing = [value for value in (from_id, to_id) if value not in ids]
            errors.append(f"transition pair[{pair_index}] references missing clip(s): {', '.join(missing)}")
            continue
        a_i, b_i = ids[from_id], ids[to_id]
        edge = (a_i, b_i)
        if edge in seen_edges:
            errors.append(f"duplicate transition pair {from_id} -> {to_id}")
            continue
        seen_edges.add(edge)
        a, b = clips[a_i], clips[b_i]
        if not _visual(a) or not _visual(b):
            errors.append(f"transition {from_id} -> {to_id} requires two visual clips")
            continue
        track_a = int(a.get("track", 0) or 0)
        track_b = int(b.get("track", 0) or 0)
        if track_a != track_b:
            errors.append(f"transition {from_id} -> {to_id} crosses tracks {track_a} and {track_b}")
            continue
        blend_a = str(a.get("blend_mode", a.get("blendMode", "normal")) or "normal").lower()
        blend_b = str(b.get("blend_mode", b.get("blendMode", "normal")) or "normal").lower()
        if blend_a != blend_b:
            errors.append(
                f"transition {from_id} -> {to_id} has conflicting track blend modes "
                f"'{blend_a}' and '{blend_b}'"
            )
            continue
        opacity_a = _track_opacity(a)
        opacity_b = _track_opacity(b)
        if abs(opacity_a - opacity_b) > 0.001:
            errors.append(
                f"transition {from_id} -> {to_id} has conflicting track opacities "
                f"{opacity_a:.3f} and {opacity_b:.3f}"
            )
            continue
        if edge not in visual_neighbors:
            errors.append(f"transition {from_id} -> {to_id} is not between adjacent visual clips on track {track_a}")
            continue
        a_d = _duration(a, durations[a_i] if durations and a_i < len(durations) else None)
        b_d = _duration(b, durations[b_i] if durations and b_i < len(durations) else None)
        duration_deferred = a_d is None or b_d is None
        if duration_deferred and not defer_unknown_durations:
            errors.append(f"transition {from_id} -> {to_id} requires nonzero clip durations")
            continue
        if (a_d is not None and a_d <= 0) or (b_d is not None and b_d <= 0):
            errors.append(f"transition {from_id} -> {to_id} requires nonzero clip durations")
            continue
        boundary = _start_at(a) + a_d if a_d is not None else _start_at(b)
        if a_d is not None:
            delta = _start_at(b) - boundary
            if abs(delta) > 0.05:
                relation = "gap" if delta > 0 else "overlap"
                errors.append(
                    f"transition {from_id} -> {to_id} has a {abs(delta):.3f}s {relation}; clips must touch"
                )
                continue
        if (
            any(_endpoint_noncut(a, key) for key in ("outro", "fade_out"))
            or any(_endpoint_noncut(b, key) for key in ("intro", "fade_in"))
        ):
            errors.append(
                f"transition {from_id} -> {to_id} conflicts with a non-cut clip endpoint fade"
            )
            continue
        preroll_conflict = _incoming_preroll_conflict(b)
        if preroll_conflict:
            errors.append(f"transition {from_id} -> {to_id}: {preroll_conflict}")
            continue
        raw_duration = raw.get("duration", 0.5)
        if raw_duration in (None, ""):
            raw_duration = 0.5
        try:
            requested = float(raw_duration)
        except (TypeError, ValueError):
            requested = math.nan
        if not math.isfinite(requested) or requested <= 0:
            errors.append(f"transition {from_id} -> {to_id} has invalid duration")
            continue
        input_requested = requested
        requested = max(MIN_TRANSITION_SECONDS, min(MAX_TRANSITION_SECONDS, requested))
        if abs(requested - input_requested) > 1e-9:
            warnings.append(
                f"transition {from_id} -> {to_id} requested duration bounded from "
                f"{input_requested:.3f}s to {requested:.3f}s"
            )
        duration_limits = [requested]
        if a_d is not None:
            duration_limits.append(a_d * TRANSITION_CLIP_FRACTION)
        if b_d is not None:
            duration_limits.append(b_d * TRANSITION_CLIP_FRACTION)
        effective = min(duration_limits)
        if effective < MIN_TRANSITION_SECONDS - 1e-9:
            errors.append(f"transition {from_id} -> {to_id} has insufficient clip duration")
            continue
        if effective + 1e-6 < requested:
            warnings.append(
                f"transition {from_id} -> {to_id} duration clamped from {requested:.3f}s to {effective:.3f}s"
            )
        start = boundary - effective
        if duration_deferred:
            warnings.append(
                f"transition {from_id} -> {to_id} duration/touch validation deferred until media probe"
            )
        label = f"{from_id} -> {to_id}"
        for prior_start, prior_end, prior_label, prior_deferred in windows_by_track.setdefault(track_a, []):
            if (
                not duration_deferred and not prior_deferred
                and start < prior_end - 0.001 and boundary > prior_start + 0.001
            ):
                errors.append(f"transition window {label} overlaps {prior_label} on track {track_a}")
        windows_by_track[track_a].append((start, boundary, label, duration_deferred))
        meta = TRANSITIONS[t_type]
        resolved.append({
            "schema": TRANSITION_PAIR_SCHEMA,
            "from_clip_id": from_id,
            "to_clip_id": to_id,
            "from_index": a_i,
            "to_index": b_i,
            "track": track_a,
            "type": t_type,
            "xfade": str(meta["xfade"]),
            "preview": str(meta["preview"]),
            "input_duration": round(input_requested, 6),
            "requested_duration": round(requested, 6),
            "duration": round(effective, 6),
            "boundary": round(boundary, 6),
            "start": round(start, 6),
            "duration_deferred": duration_deferred,
        })

    return {
        "ok": not errors,
        "contract": CONTRACT_ID,
        "transitions": resolved,
        "warnings": warnings,
        "errors": errors,
    }


def _source_identity(path: str) -> dict[str, Any]:
    try:
        resolved = Path(path).resolve(strict=True)
        stat = resolved.stat()
    except (OSError, RuntimeError):
        return {"name": Path(path).name, "available": False}
    raw = f"{os.path.normcase(str(resolved))}\0{stat.st_size}\0{stat.st_mtime_ns}"
    return {
        "name": resolved.name,
        "available": True,
        "size": int(stat.st_size),
        "mtime_ns": int(stat.st_mtime_ns),
        "identity": hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:24],
    }


def _current_media_metadata(clip: dict, source: dict[str, Any] | None) -> dict | None:
    raw = clip.get("media_metadata", clip.get("mediaMetadata"))
    if not isinstance(raw, dict) or not source or not source.get("available"):
        return None
    try:
        size = int(raw.get("source_size", -1))
        mtime_ns = int(raw.get("source_mtime_ns", -1))
    except (TypeError, ValueError, OverflowError):
        return None
    if size != int(source.get("size", -2)) or mtime_ns != int(source.get("mtime_ns", -2)):
        return None
    return raw


def build_preflight(
    clips: list[dict],
    output: dict,
    *,
    transition_pairs: list[dict] | None = None,
    legacy_transitions: list[dict] | None = None,
    intro: dict | None = None,
    outro: dict | None = None,
) -> dict[str, Any]:
    """Cheap, no-subprocess admission estimate used before a render slot."""
    output_modes = validate_render_output_modes(output)
    clips = [c for c in (clips or []) if isinstance(c, dict)]
    plan = plan_transitions(
        clips,
        transition_pairs=transition_pairs,
        legacy_transitions=legacy_transitions,
        defer_unknown_durations=True,
    )
    unique_sources: dict[str, dict[str, Any]] = {}
    total_seconds = 0.0
    decoded_frames = 0
    width = max(16, int(output.get("width", 1920) or 1920))
    height = max(16, int(output.get("height", 1080) or 1080))
    fps = max(1, int(output.get("fps", 30) or 30))
    effect_count = 0
    text_chars = 0
    known_visual = 0
    unknown_visual_dimensions = 0
    unknown_visual_fps = 0
    upscale_needed = False
    fps_needed = False
    endpoint_upscale_needed = False
    endpoint_unknown_dimensions = 0
    endpoint_fps_needed = False
    endpoint_unknown_fps = 0
    source_frames = 0
    stale_visual_metadata = 0
    transition_endpoint_ids = {
        str(row.get(key) or "")
        for row in plan["transitions"]
        for key in ("from_clip_id", "to_clip_id")
        if str(row.get(key) or "")
    }
    for clip_index, clip in enumerate(clips):
        duration = _duration(clip) or 0.0
        total_seconds = max(total_seconds, _start_at(clip) + duration)
        clip_output_frames = int(math.ceil(duration * fps))
        decoded_frames += clip_output_frames
        effect_count += len(clip.get("effects") or []) + len(clip.get("track_effects") or [])
        text_chars += len(str(clip.get("text", "") or ""))
        path = str(clip.get("path", "") or "")
        source_identity: dict[str, Any] | None = None
        if path:
            source_identity = _source_identity(path)
            key = str(source_identity.get("identity") or f"missing:{path}")
            unique_sources.setdefault(key, source_identity)
        if _visual(clip):
            endpoint = _clip_id(clip, clip_index) in transition_endpoint_ids
            raw_metadata = clip.get("media_metadata", clip.get("mediaMetadata"))
            metadata = _current_media_metadata(clip, source_identity)
            if isinstance(raw_metadata, dict) and metadata is None:
                stale_visual_metadata += 1
            if isinstance(metadata, dict):
                try:
                    source_width = int(metadata.get("width") or 0)
                    source_height = int(metadata.get("height") or 0)
                    source_fps_value = float(metadata.get("fps") or 0.0)
                except (TypeError, ValueError):
                    source_width = source_height = 0
                    source_fps_value = 0.0
                if source_width > 0 and source_height > 0:
                    known_visual += 1
                    clip_upscale_needed = width * height > source_width * source_height * 1.08
                    upscale_needed = upscale_needed or clip_upscale_needed
                    if endpoint:
                        endpoint_upscale_needed = endpoint_upscale_needed or clip_upscale_needed
                else:
                    unknown_visual_dimensions += 1
                    if endpoint:
                        endpoint_unknown_dimensions += 1
                if source_fps_value > 0:
                    clip_fps_needed = fps > source_fps_value + 0.5
                    fps_needed = fps_needed or clip_fps_needed
                    if endpoint:
                        endpoint_fps_needed = endpoint_fps_needed or clip_fps_needed
                    count = max(1, int(math.ceil(duration * source_fps_value)))
                    source_frames += count
                else:
                    unknown_visual_fps += 1
                    if endpoint:
                        endpoint_unknown_fps += 1
            else:
                unknown_visual_dimensions += 1
                unknown_visual_fps += 1
                if endpoint:
                    endpoint_unknown_dimensions += 1
                    endpoint_unknown_fps += 1
    transition_count = len(plan["transitions"])
    transition_frames = sum(
        int(math.ceil(float(row.get("duration") or 0.0) * fps))
        for row in plan["transitions"]
    )
    estimated_filter_nodes = len(clips) * 9 + effect_count * 3 + transition_count * 10 + 12
    estimated_filter_chars = estimated_filter_nodes * 110 + text_chars * 2
    rgba_frame_bytes = width * height * 4
    scale_mode = output_modes.requested_scale_quality
    fps_mode = output_modes.requested_fps_interpolation
    ai_requested = scale_mode == "ai" or fps_mode == "rife"
    upscale_may_run = False
    rife_may_run = False
    ai_may_run = False
    ai_frame_sets = 0
    # The qualified path creates no AI frame trees. Only transition frame
    # working storage belongs in this cheap estimate.
    temp_bytes = min(
        2**63 - 1,
        transition_frames * rgba_frame_bytes,
    )
    renderer = "positioned-v2" if transition_count or any(
        str(c.get("type", "video")).lower() in {"audio", "text"}
        or int(c.get("track", 0) or 0) != 0
        or abs(_start_at(c)) > 1e-9
        or _track_opacity(c) < 0.999
        or str(c.get("blend_mode", "normal") or "normal") != "normal"
        for c in clips
    ) else "contiguous-v1"
    errors = [*plan["errors"], *output_modes.errors]
    warnings = list(plan["warnings"])
    if stale_visual_metadata:
        warnings.append(
            f"ignored stale/unverifiable media metadata for {stale_visual_metadata} visual clip(s)"
        )
    for spec, label in ((intro, "timeline intro"), (outro, "timeline outro")):
        endpoint_error = _endpoint_validation_error(spec, label)
        if endpoint_error:
            errors.append(endpoint_error)
    for clip_index, clip in enumerate(clips):
        for keys, label in (
            (("intro", "fade_in"), "intro"),
            (("outro", "fade_out"), "outro"),
        ):
            spec = next((clip.get(key) for key in keys if key in clip), None)
            endpoint_error = _endpoint_validation_error(
                spec, f"clip[{clip_index}] {label}"
            )
            if endpoint_error:
                errors.append(endpoint_error)
    missing = [item["name"] for item in unique_sources.values() if not item.get("available")]
    if missing:
        errors.append("missing render source(s): " + ", ".join(sorted(missing)[:12]))
    return {
        "schema": "vme.render-preflight",
        "version": 1,
        "ok": not errors,
        "contract": CONTRACT_ID,
        "renderer": renderer,
        "estimates": {
            "clips": len(clips),
            "unique_sources": len(unique_sources),
            "transition_count": transition_count,
            "timeline_seconds": round(total_seconds, 3),
            "decoded_frames": decoded_frames,
            "filter_nodes": estimated_filter_nodes,
            "filter_graph_chars": estimated_filter_chars,
            "temporary_bytes": temp_bytes,
            "ai_requested": ai_requested,
            "ai_may_run": ai_may_run,
            "ai_frame_sets": ai_frame_sets,
            "ai_candidate_frames": 0,
            "transition_frames": transition_frames,
            "rife_inferences": 0,
        },
        "quality_preflight": {
            "qualified": output_modes.qualified,
            "acceleration_mode": output_modes.requested_acceleration,
            "effective_acceleration": output_modes.effective_acceleration,
            "scale_mode": scale_mode,
            "effective_scale_mode": output_modes.effective_scale_quality,
            "fps_mode": fps_mode,
            "effective_fps_mode": output_modes.effective_fps_interpolation,
            "upscale_may_run": upscale_may_run,
            "rife_may_run": rife_may_run,
            "upscale_model": None,
            "rife_model": None,
            "upscale_needed_from_known_metadata": upscale_needed,
            "fps_needed_from_known_metadata": fps_needed,
            "known_visual_metadata": known_visual,
            "unknown_visual_dimensions": unknown_visual_dimensions,
            "unknown_visual_fps": unknown_visual_fps,
            "stale_visual_metadata": stale_visual_metadata,
            "source_frames_from_known_metadata": source_frames,
            "rife_inferences_from_known_metadata": 0,
            "transition_endpoint_upscale_needed": endpoint_upscale_needed,
            "transition_endpoint_unknown_dimensions": endpoint_unknown_dimensions,
            "transition_endpoint_fps_needed": endpoint_fps_needed,
            "transition_endpoint_unknown_fps": endpoint_unknown_fps,
        },
        "sources": list(unique_sources.values()),
        "transition_plan": plan,
        "warnings": warnings,
        "errors": errors,
    }


def new_manifest(preflight: dict[str, Any], clips: list[dict]) -> dict[str, Any]:
    """Create a bounded manifest; source paths and full graphs are excluded."""
    transitions = []
    plan = preflight.get("transition_plan") if isinstance(preflight, dict) else {}
    for row in (plan.get("transitions") if isinstance(plan, dict) else []) or []:
        transitions.append({
            key: row[key]
            for key in (
                "from_clip_id", "to_clip_id", "track", "type", "input_duration", "requested_duration",
                "duration", "start", "boundary",
            )
            if key in row
        })
    effects: list[dict[str, Any]] = []
    for index, clip in enumerate(clips or []):
        if not isinstance(clip, dict):
            continue
        ids = []
        for effect in list(clip.get("effects") or []) + list(clip.get("track_effects") or []):
            if isinstance(effect, dict) and effect.get("enabled", True):
                value = str(effect.get("type", "") or "").lower()
                if value and value not in ids:
                    ids.append(value)
        if ids:
            effects.append({"clip_id": _clip_id(clip, index), "identifiers": ids[:24]})
    return {
        "schema": MANIFEST_SCHEMA,
        "version": MANIFEST_VERSION,
        "contract": CONTRACT_ID,
        "contract_sha256": contract_digest(),
        "renderer": preflight.get("renderer"),
        "estimates": copy.deepcopy(preflight.get("estimates") or {}),
        "sources": copy.deepcopy((preflight.get("sources") or [])[:2048]),
        "transitions": transitions[:2048],
        "effects": effects[:2048],
        "warnings": list(preflight.get("warnings") or [])[:256],
    }
