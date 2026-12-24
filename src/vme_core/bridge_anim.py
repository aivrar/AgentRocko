"""Shared animation target contract for beat reactors and keyframes.

This module is intentionally data-only and dependency-light so backend
normalization, render helpers, docs checks, and future UI generation can agree
on the same property names without importing the project or render layers.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any


TRANSFORM_JSON_FIELD = "transform"
KEYFRAMES_JSON_FIELD = "keyframes"
EFFECT_ID_FIELD = "effect_id"

KEYFRAME_EASINGS = {"hold", "linear", "ease_in", "ease_out", "ease_in_out"}
DEFAULT_KEYFRAME_EASING = "linear"
MAX_KEYFRAME_GROUPS = 64
MAX_KEYFRAME_POINTS = 64
MAX_KEYFRAME_TIME = 24 * 3600.0

BEAT_EFFECT_RENDER_TARGETS = {
    "brightness_contrast.strength",
    "exposure.strength",
    "saturate.strength",
    "camera_shake.strength",
    "camera_push_in.strength",
    "camera_push_out.strength",
    "camera_shake.amount",
    "camera_push_in.amount",
    "chromatic_aberration.strength",
    "chromatic_aberration.offset",
    "strobe.strength",
    "vignette.strength",
    "vignette.radius",
    "blur.strength",
    "hue_shift.strength",
    "grain.strength",
    "scanlines.line_opacity",
    "glitch.strength",
    "vhs_damage.strength",
    "rgb_jitter.strength",
    "zoom_blur.strength",
    "pixelate.strength",
    "echo_trails.strength",
    "light_flash.strength",
    "highlight_pop.strength",
    "glow.strength",
    "opacity",
}
BEAT_TEXT_RENDER_TARGETS = {
    "text.opacity",
    "text.scale",
}
BEAT_BACKGROUND_RENDER_TARGETS = {
    "background.opacity",
    "background.pattern_opacity",
}
BEAT_TRANSFORM_RENDER_TARGETS = {
    "transform.scale",
    "transform.x",
    "transform.y",
    "transform.rotation",
    "transform.opacity",
}

BEAT_RENDER_TARGETS = (
    BEAT_EFFECT_RENDER_TARGETS
    | BEAT_TEXT_RENDER_TARGETS
    | BEAT_BACKGROUND_RENDER_TARGETS
    | BEAT_TRANSFORM_RENDER_TARGETS
)

BEAT_TARGET_DEFAULTS: dict[str, dict[str, float | str]] = {
    "camera_shake.strength": {"property": "camera_shake.strength", "base": 0.0, "amount": 1.05, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "camera_push_in.strength": {"property": "camera_push_in.strength", "base": 0.0, "amount": 0.85, "min": 0.0, "max": 1.5, "bound_min": 0.0, "bound_max": 2.0},
    "camera_push_out.strength": {"property": "camera_push_out.strength", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 1.0, "bound_min": 0.0, "bound_max": 2.0},
    "camera_shake.amount": {"property": "camera_shake.amount", "base": 0.0, "amount": 8.0, "min": 0.0, "max": 18.0, "bound_min": 0.0, "bound_max": 32.0},
    "camera_push_in.amount": {"property": "camera_push_in.amount", "base": 0.0, "amount": 0.12, "min": 0.0, "max": 0.32, "bound_min": 0.0, "bound_max": 0.5},
    "brightness_contrast.strength": {"property": "brightness_contrast.strength", "base": 1.0, "amount": 0.32, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "exposure.strength": {"property": "exposure.strength", "base": 1.0, "amount": 0.35, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "saturate.strength": {"property": "saturate.strength", "base": 0.2, "amount": 0.35, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "chromatic_aberration.strength": {"property": "chromatic_aberration.strength", "base": 0.0, "amount": 1.2, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "chromatic_aberration.offset": {"property": "chromatic_aberration.offset", "base": 0.0, "amount": 18.0, "min": 0.0, "max": 32.0, "bound_min": 0.0, "bound_max": 48.0},
    "strobe.strength": {"property": "strobe.strength", "base": 0.0, "amount": 1.1, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "vignette.strength": {"property": "vignette.strength", "base": 0.0, "amount": 1.1, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "vignette.radius": {"property": "vignette.radius", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "blur.strength": {"property": "blur.strength", "base": 0.0, "amount": 1.1, "min": 0.0, "max": 1.6, "bound_min": 0.0, "bound_max": 2.0},
    "hue_shift.strength": {"property": "hue_shift.strength", "base": 1.0, "amount": 0.25, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "grain.strength": {"property": "grain.strength", "base": 0.0, "amount": 1.15, "min": 0.0, "max": 1.8, "bound_min": 0.0, "bound_max": 2.0},
    "scanlines.line_opacity": {"property": "scanlines.line_opacity", "base": 0.0, "amount": 0.35, "min": 0.0, "max": 0.65, "bound_min": 0.0, "bound_max": 0.8},
    "glitch.strength": {"property": "glitch.strength", "base": 0.0, "amount": 1.2, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "vhs_damage.strength": {"property": "vhs_damage.strength", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 1.6, "bound_min": 0.0, "bound_max": 2.0},
    "rgb_jitter.strength": {"property": "rgb_jitter.strength", "base": 0.0, "amount": 1.2, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0},
    "zoom_blur.strength": {"property": "zoom_blur.strength", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 1.5, "bound_min": 0.0, "bound_max": 2.0},
    "pixelate.strength": {"property": "pixelate.strength", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 1.5, "bound_min": 0.0, "bound_max": 2.0},
    "echo_trails.strength": {"property": "echo_trails.strength", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 1.5, "bound_min": 0.0, "bound_max": 2.0},
    "light_flash.strength": {"property": "light_flash.strength", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 1.5, "bound_min": 0.0, "bound_max": 2.0},
    "highlight_pop.strength": {"property": "highlight_pop.strength", "base": 0.0, "amount": 0.55, "min": 0.0, "max": 1.6, "bound_min": 0.0, "bound_max": 2.0},
    "glow.strength": {"property": "glow.strength", "base": 0.0, "amount": 1.0, "min": 0.0, "max": 1.6, "bound_min": 0.0, "bound_max": 2.0},
    "opacity": {"property": "opacity", "base": 1.0, "amount": -0.18, "min": 0.2, "max": 1.0, "bound_min": 0.0, "bound_max": 1.0},
    "text.scale": {"property": "text.scale", "base": 1.0, "amount": 0.22, "min": 0.5, "max": 1.8, "bound_min": 0.25, "bound_max": 3.0},
    "text.opacity": {"property": "text.opacity", "base": 0.82, "amount": 0.18, "min": 0.0, "max": 1.0, "bound_min": 0.0, "bound_max": 1.0},
    "background.opacity": {"property": "background.opacity", "base": 0.0, "amount": 0.65, "min": 0.0, "max": 1.0, "bound_min": 0.0, "bound_max": 1.0},
    "background.pattern_opacity": {"property": "background.pattern_opacity", "base": 0.2, "amount": 0.45, "min": 0.0, "max": 1.0, "bound_min": 0.0, "bound_max": 1.0},
    "transform.scale": {"property": "transform.scale", "base": 1.0, "amount": 0.18, "min": 0.5, "max": 1.6, "bound_min": 0.01, "bound_max": 8.0, "mix_mode": "multiply"},
    "transform.x": {"property": "transform.x", "base": 0.5, "amount": 0.08, "min": -2.0, "max": 3.0, "bound_min": -2.0, "bound_max": 3.0, "mix_mode": "add"},
    "transform.y": {"property": "transform.y", "base": 0.5, "amount": -0.08, "min": -2.0, "max": 3.0, "bound_min": -2.0, "bound_max": 3.0, "mix_mode": "add"},
    "transform.rotation": {"property": "transform.rotation", "base": 0.0, "amount": 5.0, "min": -45.0, "max": 45.0, "bound_min": -720.0, "bound_max": 720.0, "mix_mode": "add"},
    "transform.opacity": {"property": "transform.opacity", "base": 1.0, "amount": -0.25, "min": 0.0, "max": 1.0, "bound_min": 0.0, "bound_max": 1.0, "mix_mode": "multiply"},
}
BEAT_TARGET_PROPERTIES = set(BEAT_TARGET_DEFAULTS)

DEFAULT_TRANSFORM_FIT = "output"
TRANSFORM_FIT_ALIASES = {
    "": DEFAULT_TRANSFORM_FIT,
    "auto": DEFAULT_TRANSFORM_FIT,
    "global": DEFAULT_TRANSFORM_FIT,
    "output": DEFAULT_TRANSFORM_FIT,
    "letterbox": "contain",
    "contain": "contain",
    "fill": "cover",
    "cover": "cover",
    "stretch": "stretch",
    "original": "original",
    "manual": "manual",
}
TRANSFORM_FITS = set(TRANSFORM_FIT_ALIASES.values())

TRANSFORM_TARGET_DEFAULTS: dict[str, dict[str, float | str]] = {
    "transform.x": {"property": "transform.x", "scope": "transform", "default": 0.5, "min": -2.0, "max": 3.0},
    "transform.y": {"property": "transform.y", "scope": "transform", "default": 0.5, "min": -2.0, "max": 3.0},
    "transform.scale": {"property": "transform.scale", "scope": "transform", "default": 1.0, "min": 0.01, "max": 8.0},
    "transform.scale_x": {"property": "transform.scale_x", "scope": "transform", "default": 1.0, "min": 0.01, "max": 8.0},
    "transform.scale_y": {"property": "transform.scale_y", "scope": "transform", "default": 1.0, "min": 0.01, "max": 8.0},
    "transform.rotation": {"property": "transform.rotation", "scope": "transform", "default": 0.0, "min": -720.0, "max": 720.0},
    "transform.opacity": {"property": "transform.opacity", "scope": "transform", "default": 1.0, "min": 0.0, "max": 1.0},
    "transform.anchor_x": {"property": "transform.anchor_x", "scope": "transform", "default": 0.5, "min": 0.0, "max": 1.0},
    "transform.anchor_y": {"property": "transform.anchor_y", "scope": "transform", "default": 0.5, "min": 0.0, "max": 1.0},
    "transform.crop_left": {"property": "transform.crop_left", "scope": "transform", "default": 0.0, "min": 0.0, "max": 0.95},
    "transform.crop_right": {"property": "transform.crop_right", "scope": "transform", "default": 0.0, "min": 0.0, "max": 0.95},
    "transform.crop_top": {"property": "transform.crop_top", "scope": "transform", "default": 0.0, "min": 0.0, "max": 0.95},
    "transform.crop_bottom": {"property": "transform.crop_bottom", "scope": "transform", "default": 0.0, "min": 0.0, "max": 0.95},
}
TRANSFORM_FIELD_DEFAULTS: dict[str, dict[str, float | str]] = {
    prop[len("transform."):]: spec
    for prop, spec in TRANSFORM_TARGET_DEFAULTS.items()
}
DEFAULT_TRANSFORM: dict[str, float | str] = {
    "fit": DEFAULT_TRANSFORM_FIT,
    **{field: float(spec["default"]) for field, spec in TRANSFORM_FIELD_DEFAULTS.items()},
}
TRANSFORM_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "fit": ("fit", "fit_mode", "mode"),
    "x": ("x", "position_x", "pos_x"),
    "y": ("y", "position_y", "pos_y"),
    "scale": ("scale", "zoom"),
    "scale_x": ("scale_x", "scaleX"),
    "scale_y": ("scale_y", "scaleY"),
    "rotation": ("rotation", "rotate"),
    "opacity": ("opacity", "alpha"),
    "anchor_x": ("anchor_x", "anchorX"),
    "anchor_y": ("anchor_y", "anchorY"),
    "crop_left": ("crop_left", "cropLeft"),
    "crop_right": ("crop_right", "cropRight"),
    "crop_top": ("crop_top", "cropTop"),
    "crop_bottom": ("crop_bottom", "cropBottom"),
}

EFFECT_KEYFRAME_TARGET_DEFAULTS: dict[str, dict[str, float | str]] = {
    prop: {
        "property": prop,
        "scope": "effect" if "." in prop else "clip",
        "default": float(defaults.get("base", 0.0)),
        "min": float(defaults.get("bound_min", defaults.get("min", 0.0))),
        "max": float(defaults.get("bound_max", defaults.get("max", 2.0))),
    }
    for prop, defaults in BEAT_TARGET_DEFAULTS.items()
    if (
        not prop.startswith("text.")
        and not prop.startswith("background.")
        and not prop.startswith("transform.")
    )
}
EFFECT_KEYFRAME_TARGET_DEFAULTS.update({
    "strobe.rate": {"property": "strobe.rate", "scope": "effect", "default": 6.0, "min": 0.5, "max": 30.0},
    "chromatic_aberration.angle": {"property": "chromatic_aberration.angle", "scope": "effect", "default": 0.0, "min": -180.0, "max": 180.0},
    "glow.glow_intensity": {"property": "glow.glow_intensity", "scope": "effect", "default": 0.65, "min": 0.0, "max": 2.0},
    "zoom_blur.zoom": {"property": "zoom_blur.zoom", "scope": "effect", "default": 0.14, "min": 0.0, "max": 0.5},
})

TEXT_KEYFRAME_TARGET_DEFAULTS: dict[str, dict[str, float | str]] = {
    "text.scale": {"property": "text.scale", "scope": "text", "default": 1.0, "min": 0.25, "max": 3.0},
    "text.opacity": {"property": "text.opacity", "scope": "text", "default": 1.0, "min": 0.0, "max": 1.0},
    "text.x": {"property": "text.x", "scope": "text", "default": 0.5, "min": -2.0, "max": 3.0},
    "text.y": {"property": "text.y", "scope": "text", "default": 0.5, "min": -2.0, "max": 3.0},
    "text.rotation": {"property": "text.rotation", "scope": "text", "default": 0.0, "min": -720.0, "max": 720.0},
}

BACKGROUND_KEYFRAME_TARGET_DEFAULTS: dict[str, dict[str, float | str]] = {
    "background.opacity": {"property": "background.opacity", "scope": "background", "default": 0.0, "min": 0.0, "max": 1.0},
    "background.pattern_opacity": {"property": "background.pattern_opacity", "scope": "background", "default": 0.2, "min": 0.0, "max": 1.0},
}

KEYFRAME_TARGET_DEFAULTS: dict[str, dict[str, float | str]] = {}
for _table in (
    TRANSFORM_TARGET_DEFAULTS,
    EFFECT_KEYFRAME_TARGET_DEFAULTS,
    TEXT_KEYFRAME_TARGET_DEFAULTS,
    BACKGROUND_KEYFRAME_TARGET_DEFAULTS,
):
    KEYFRAME_TARGET_DEFAULTS.update(_table)
KEYFRAME_TARGET_PROPERTIES = set(KEYFRAME_TARGET_DEFAULTS)

ANIMATABLE_TARGET_PROPERTIES = KEYFRAME_TARGET_PROPERTIES | BEAT_TARGET_PROPERTIES


def normalize_property_name(value: Any) -> str:
    return str(value or "").strip().lower()


def normalize_effect_id(value: Any) -> str:
    raw = str(value or "").strip()[:96]
    return re.sub(r"[^A-Za-z0-9._:-]", "_", raw)


def is_beat_target(prop: Any) -> bool:
    return normalize_property_name(prop) in BEAT_TARGET_PROPERTIES


def is_keyframe_target(prop: Any) -> bool:
    return normalize_property_name(prop) in KEYFRAME_TARGET_PROPERTIES


def target_scope(prop: Any) -> str:
    spec = KEYFRAME_TARGET_DEFAULTS.get(normalize_property_name(prop))
    return str(spec.get("scope", "")) if spec else ""


def beat_target_defaults(prop: Any) -> dict[str, float | str] | None:
    defaults = BEAT_TARGET_DEFAULTS.get(normalize_property_name(prop))
    return copy.deepcopy(defaults) if defaults else None


def keyframe_target_defaults(prop: Any) -> dict[str, float | str] | None:
    defaults = KEYFRAME_TARGET_DEFAULTS.get(normalize_property_name(prop))
    return copy.deepcopy(defaults) if defaults else None


def transform_defaults() -> dict[str, float | str]:
    return copy.deepcopy(DEFAULT_TRANSFORM)


def normalize_transform_fit(value: Any) -> str:
    fit = str(value or "").strip().lower()
    return TRANSFORM_FIT_ALIASES.get(fit, DEFAULT_TRANSFORM_FIT)


def _transform_raw_value(raw: dict[str, Any], field: str) -> Any:
    for key in TRANSFORM_FIELD_ALIASES.get(field, (field,)):
        if key in raw:
            return raw.get(key)
    return None


def clamp_transform_value(field: Any, value: Any) -> float | None:
    spec = TRANSFORM_FIELD_DEFAULTS.get(str(field or "").strip())
    if not spec:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = float(spec.get("default", 0.0))
    if not math.isfinite(number):
        number = float(spec.get("default", 0.0))
    lo = float(spec.get("min", -1.0e9))
    hi = float(spec.get("max", 1.0e9))
    if lo > hi:
        lo, hi = hi, lo
    return max(lo, min(hi, number))


def normalize_transform(raw: Any) -> dict[str, float | str]:
    out = transform_defaults()
    if not isinstance(raw, dict):
        return out
    fit_raw = _transform_raw_value(raw, "fit")
    out["fit"] = normalize_transform_fit(fit_raw if fit_raw is not None else out["fit"])
    for field in TRANSFORM_FIELD_DEFAULTS:
        value = _transform_raw_value(raw, field)
        out[field] = round(clamp_transform_value(field, value), 4)
    return out


def clamp_keyframe_value(prop: Any, value: Any) -> float | None:
    spec = KEYFRAME_TARGET_DEFAULTS.get(normalize_property_name(prop))
    if not spec:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = float(spec.get("default", 0.0))
    if not math.isfinite(number):
        number = float(spec.get("default", 0.0))
    lo = float(spec.get("min", -1.0e9))
    hi = float(spec.get("max", 1.0e9))
    if lo > hi:
        lo, hi = hi, lo
    return max(lo, min(hi, number))


def normalize_easing(value: Any) -> str:
    easing = str(value or DEFAULT_KEYFRAME_EASING).strip().lower()
    return easing if easing in KEYFRAME_EASINGS else DEFAULT_KEYFRAME_EASING


def _coerce_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if not math.isfinite(number):
        number = default
    return number


def keyframe_time_limit(duration: float | None = None) -> float:
    try:
        upper = float(duration) if duration is not None else MAX_KEYFRAME_TIME
    except (TypeError, ValueError):
        upper = MAX_KEYFRAME_TIME
    if not math.isfinite(upper) or upper <= 0:
        upper = MAX_KEYFRAME_TIME
    return min(MAX_KEYFRAME_TIME, max(0.001, upper))


def clamp_keyframe_time(value: Any, duration: float | None = None) -> float:
    t = _coerce_float(value, 0.0)
    return max(0.0, min(keyframe_time_limit(duration), t))


def keyframe_default_value(prop: Any, default_value: Any = None) -> float:
    normalized = normalize_property_name(prop)
    spec = KEYFRAME_TARGET_DEFAULTS.get(normalized)
    fallback = float(spec.get("default", 0.0)) if spec else 0.0
    value = _coerce_float(default_value, fallback) if default_value is not None else fallback
    clamped = clamp_keyframe_value(normalized, value)
    return value if clamped is None else float(clamped)


def _raw_keyframe_point_parts(point: Any) -> tuple[Any, Any, Any] | None:
    if isinstance(point, dict):
        return (
            point.get("time", point.get("t", point.get("at", 0.0))),
            point.get("value", point.get("v")),
            point.get("ease", point.get("easing", DEFAULT_KEYFRAME_EASING)),
        )
    if isinstance(point, (list, tuple)) and len(point) >= 2:
        return (
            point[0],
            point[1],
            point[2] if len(point) >= 3 else DEFAULT_KEYFRAME_EASING,
        )
    return None


def normalize_keyframe_points(prop: Any, raw: Any, duration: float | None = None,
                              errors: list[str] | None = None,
                              prefix: str = "keyframes.points") -> list[dict]:
    normalized_prop = normalize_property_name(prop)
    if not is_keyframe_target(normalized_prop):
        if errors is not None:
            label = normalized_prop or "(blank)"
            errors.append(f"{prefix} unsupported property: {label}")
        return []
    if not isinstance(raw, list):
        if errors is not None:
            errors.append(f"{prefix} must be a list")
        return []

    points: list[tuple[dict, int]] = []
    for point_idx, point in enumerate(raw[:MAX_KEYFRAME_POINTS]):
        parts = _raw_keyframe_point_parts(point)
        if parts is None:
            if errors is not None:
                errors.append(f"{prefix}[{point_idx}] must be a point")
            continue
        t_raw, v_raw, ease_raw = parts
        value = clamp_keyframe_value(normalized_prop, v_raw)
        if value is None:
            if errors is not None:
                errors.append(f"{prefix} unsupported property: {normalized_prop}")
            continue
        points.append(({
            "time": round(clamp_keyframe_time(t_raw, duration), 3),
            "value": round(float(value), 4),
            "ease": normalize_easing(ease_raw),
        }, point_idx))

    points.sort(key=lambda item: (item[0]["time"], item[1]))
    deduped: list[dict] = []
    for point, _idx in points:
        if deduped and abs(deduped[-1]["time"] - point["time"]) <= 0.001:
            deduped[-1] = point
        else:
            deduped.append(point)
    return deduped


def normalize_keyframe_groups(raw: Any, duration: float | None = None,
                              errors: list[str] | None = None,
                              prefix: str = "clip") -> list[dict]:
    if raw in (None, ""):
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        if errors is not None:
            errors.append(f"{prefix} keyframes must be a list")
        return []

    grouped: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    for group_idx, item in enumerate(raw[:MAX_KEYFRAME_GROUPS]):
        if not isinstance(item, dict):
            if errors is not None:
                errors.append(f"{prefix} keyframes[{group_idx}] must be an object")
            continue
        prop = normalize_property_name(item.get("property", item.get("target", "")))
        if not is_keyframe_target(prop):
            if errors is not None:
                label = prop or "(blank)"
                errors.append(f"{prefix} keyframes[{group_idx}] unsupported property: {label}")
            continue

        points_raw = item.get("points", item.get("values", item.get("keyframes")))
        if points_raw is None and any(k in item for k in ("time", "value", "t", "v")):
            points_raw = [item]
        if not isinstance(points_raw, list):
            if errors is not None:
                errors.append(f"{prefix} keyframes[{group_idx}].points must be a list")
            continue

        points = normalize_keyframe_points(
            prop,
            points_raw,
            duration,
            errors=errors,
            prefix=f"{prefix} keyframes[{group_idx}].points",
        )
        if not points:
            if errors is not None:
                errors.append(f"{prefix} keyframes[{group_idx}] has no valid points")
            continue

        effect_id = ""
        if target_scope(prop) == "effect":
            effect_id = normalize_effect_id(
                item.get(EFFECT_ID_FIELD, item.get("effectId", ""))
            )
        key = (prop, effect_id)
        entry = {"property": prop, "points": points}
        if effect_id:
            entry[EFFECT_ID_FIELD] = effect_id
        if key not in grouped:
            order.append(key)
        grouped[key] = entry

    return [grouped[key] for key in order]


def find_keyframe_group(groups: Any, prop: Any, effect_id: Any = "") -> dict | None:
    normalized_prop = normalize_property_name(prop)
    normalized_effect_id = normalize_effect_id(effect_id)
    if not isinstance(groups, list):
        return None
    for group in groups:
        if not isinstance(group, dict):
            continue
        if normalize_property_name(group.get("property")) != normalized_prop:
            continue
        group_effect_id = normalize_effect_id(group.get(EFFECT_ID_FIELD, group.get("effectId", "")))
        if group_effect_id == normalized_effect_id:
            return group
    return None


def _eased_progress(progress: float, easing: Any) -> float:
    p = max(0.0, min(1.0, float(progress)))
    easing = normalize_easing(easing)
    if easing == "hold":
        return 0.0
    if easing == "ease_in":
        return p * p
    if easing == "ease_out":
        return 1.0 - ((1.0 - p) * (1.0 - p))
    if easing == "ease_in_out":
        return p * p * (3.0 - 2.0 * p)
    return p


def evaluate_keyframe_points(prop: Any, points: Any, time_value: Any,
                             default_value: Any = None,
                             duration: float | None = None) -> float:
    normalized_prop = normalize_property_name(prop)
    default = keyframe_default_value(normalized_prop, default_value)
    normalized = normalize_keyframe_points(normalized_prop, points, duration)
    if not normalized:
        return default
    t = clamp_keyframe_time(time_value, duration)
    if t <= float(normalized[0]["time"]):
        return float(normalized[0]["value"])
    if t >= float(normalized[-1]["time"]):
        return float(normalized[-1]["value"])
    for idx in range(len(normalized) - 1):
        a = normalized[idx]
        b = normalized[idx + 1]
        t0 = float(a["time"])
        t1 = float(b["time"])
        if t <= t1:
            if t1 <= t0 + 0.001:
                return float(b["value"])
            p = (t - t0) / (t1 - t0)
            eased = _eased_progress(p, a.get("ease", DEFAULT_KEYFRAME_EASING))
            return float(a["value"]) + (float(b["value"]) - float(a["value"])) * eased
    return float(normalized[-1]["value"])


def evaluate_keyframes(groups: Any, prop: Any, time_value: Any,
                       effect_id: Any = "", default_value: Any = None,
                       duration: float | None = None) -> float:
    group = find_keyframe_group(groups, prop, effect_id)
    if not group:
        return keyframe_default_value(prop, default_value)
    return evaluate_keyframe_points(
        prop,
        group.get("points", []),
        time_value,
        default_value=default_value,
        duration=duration,
    )


def _fmt_expr_number(value: Any) -> str:
    return f"{_coerce_float(value, 0.0):.6f}".rstrip("0").rstrip(".") or "0"


def _ff_arg_join(args: tuple[str, ...], escape_commas: bool) -> str:
    return ("\\," if escape_commas else ",").join(args)


def _ff_func(name: str, args: tuple[str, ...], escape_commas: bool) -> str:
    return f"{name}({_ff_arg_join(args, escape_commas)})"


def _ffmpeg_eased_progress_expr(progress_expr: str, easing: Any) -> str:
    easing = normalize_easing(easing)
    if easing == "hold":
        return "0"
    if easing == "ease_in":
        return f"(({progress_expr})*({progress_expr}))"
    if easing == "ease_out":
        return f"(1-(1-({progress_expr}))*(1-({progress_expr})))"
    if easing == "ease_in_out":
        return f"(({progress_expr})*({progress_expr})*(3-2*({progress_expr})))"
    return progress_expr


def ffmpeg_keyframe_expr(prop: Any, points: Any, default_value: Any = None,
                         duration: float | None = None,
                         time_var: str = "t",
                         escape_commas: bool = True,
                         time_offset: Any = 0.0) -> str:
    """Return a sanitized FFmpeg expression for a numeric keyframe curve.

    The returned expression uses clip-local `time_var` by default. Commas are
    escaped so callers can place it directly inside filtergraph option values.
    """
    normalized_prop = normalize_property_name(prop)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(time_var or "")):
        time_var = "t"
    offset = _coerce_float(time_offset, 0.0)
    if not math.isfinite(offset):
        offset = 0.0
    time_expr = str(time_var)
    if abs(offset) > 0.0005:
        time_expr = f"({time_expr}-{_fmt_expr_number(offset)})"
    normalized = normalize_keyframe_points(normalized_prop, points, duration)
    if not normalized:
        return _fmt_expr_number(keyframe_default_value(normalized_prop, default_value))
    if len(normalized) == 1:
        return _fmt_expr_number(normalized[0]["value"])

    expr = _fmt_expr_number(normalized[-1]["value"])
    for idx in range(len(normalized) - 2, -1, -1):
        a = normalized[idx]
        b = normalized[idx + 1]
        t0 = float(a["time"])
        t1 = float(b["time"])
        v0 = float(a["value"])
        v1 = float(b["value"])
        if t1 <= t0 + 0.001:
            segment = _fmt_expr_number(v1)
        elif normalize_easing(a.get("ease")) == "hold":
            segment = _fmt_expr_number(v0)
        else:
            progress = f"(({time_expr}-{_fmt_expr_number(t0)})/{_fmt_expr_number(t1 - t0)})"
            eased = _ffmpeg_eased_progress_expr(progress, a.get("ease"))
            segment = f"({_fmt_expr_number(v0)}+({_fmt_expr_number(v1)}-{_fmt_expr_number(v0)})*({eased}))"
        expr = _ff_func("if", (f"lt({time_expr}\\,{_fmt_expr_number(t1)})" if escape_commas else f"lt({time_expr},{_fmt_expr_number(t1)})", segment, expr), escape_commas)

    first = normalized[0]
    cond = f"lte({time_expr}\\,{_fmt_expr_number(first['time'])})" if escape_commas else f"lte({time_expr},{_fmt_expr_number(first['time'])})"
    return _ff_func("if", (cond, _fmt_expr_number(first["value"]), expr), escape_commas)
