"""Bounded timeline backgrounds; only this compiler constructs filter syntax."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from vme_core import bridge_anim


BACKGROUND_PATTERNS = ("none", "grid", "diagonal", "dots", "checker", "scanlines")
BACKGROUND_ANIMATIONS = ("none", "slow_drift", "horizontal_scroll", "vertical_scroll", "pulse", "shimmer")
BACKGROUND_CURVES = ("background.opacity", "background.pattern_opacity")


def _number(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"background {name} must be between {low:g} and {high:g}")
    return float(value)


def compile_background_source(
    background: Mapping[str, Any], *, width: int, height: int, fps: float,
    duration: float, beat_values: Mapping[str, str],
) -> str:
    """Return one canvas source, including numeric curves and existing beat pulses.

    Motion uses GEQ's documented frame time T. Donor drawgrid x/y use t, which
    denotes line thickness, so they do not actually scroll with frame time.
    Patterns use fixed pixel sizes and bounded color blending; no extra sources,
    external files, frame buffering, or caller expressions are involved.
    """
    color = background.get("color", "#000000")
    if not isinstance(color, str) or re.fullmatch(r"#[0-9a-fA-F]{6}", color) is None:
        raise ValueError("background color must be a six-digit hex color")
    pattern = background.get("pattern", "none")
    animation = background.get("animation", "none")
    if pattern not in BACKGROUND_PATTERNS or animation not in BACKGROUND_ANIMATIONS:
        raise ValueError("background pattern or animation is unsupported")
    opacity = _number(background.get("opacity", 1.0), "opacity", 0, 1)
    alpha = _number(background.get("pattern_opacity", 0.2), "pattern opacity", 0, 1)
    grain = _number(background.get("grain", 0.0), "grain", 0, 1)
    speed = _number(background.get("speed", 0.35), "speed", 0.05, 2)
    groups = background.get("keyframes", [])
    if not isinstance(groups, list) or len(groups) > 2:
        raise ValueError("background supports at most two numeric animation curves")
    curves: dict[str, str] = {}
    for group in groups:
        if not isinstance(group, Mapping):
            raise ValueError("background animation curves must be objects")
        prop = group.get("property")
        if prop not in BACKGROUND_CURVES or prop in curves:
            raise ValueError("background animation must name each supported property once")
        points = group.get("points")
        if not isinstance(points, list) or not 1 <= len(points) <= bridge_anim.MAX_KEYFRAME_POINTS:
            raise ValueError("background animation needs 1 to 64 points")
        times: set[float] = set()
        for point in points:
            if not isinstance(point, Mapping):
                raise ValueError("background animation points must be objects")
            when = round(_number(point.get("time"), "point time", 0, duration), 3)
            _number(point.get("value"), "point value", 0, 1)
            if when in times:
                raise ValueError("background point times must be distinct to the millisecond")
            times.add(when)
            if not isinstance(point.get("ease", "linear"), str) or point.get("ease", "linear") not in bridge_anim.KEYFRAME_EASINGS:
                raise ValueError("background animation easing is unsupported")
        curves[prop] = bridge_anim.ffmpeg_keyframe_expr(
            prop, points, default_value=opacity if prop == BACKGROUND_CURVES[0] else alpha,
            duration=duration, time_var="T",
        )

    channels = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    opacity_curve = curves.get(BACKGROUND_CURVES[0])
    # As in the donor, an opacity curve scales the complete background. Without
    # that curve static opacity affects the base color, independently of pattern.
    base = channels if opacity_curve else [round(c * opacity) for c in channels]
    canvas = "0x" + "".join(f"{c:02x}" for c in base)
    filters = [f"color=c={canvas}:s={width}x{height}:r={fps:.6f}:d={duration:.6f}"]
    pattern_curve = curves.get(BACKGROUND_CURVES[1])
    pattern_visible = pattern != "none" and (alpha > 0 or pattern_curve is not None)
    if pattern_visible or opacity_curve is not None:
        step_x = step_y = 0.0
        if animation == "horizontal_scroll":
            step_x = speed * 18
        elif animation == "vertical_scroll":
            step_y = speed * 18
        elif animation in {"slow_drift", "shimmer"}:
            step_x, step_y = speed * 10, speed * 7
        x, y = f"(X-{step_x:.3f}*T)", f"(Y-{step_y:.3f}*T)"
        # abs(mod()) is unsuitable for negative positions: floor-based wrapping
        # preserves the cell width on both sides as a pattern scrolls.
        def cell(coordinate: str, size: int) -> str:
            return f"({coordinate}-{size}*floor({coordinate}/{size}))"

        checker = f"(floor({x}/48)+floor({y}/48))"
        masks = {
            "grid": f"min(1\\,lt({cell(x, 64)}\\,1)+lt({cell(y, 64)}\\,1))",
            "diagonal": f"lt({cell(f'({x}+{y})', 72)}\\,2)",
            "dots": f"lt(pow({cell(x, 28)}-14\\,2)+pow({cell(y, 28)}-14\\,2)\\,4)",
            "checker": f"({checker}-2*floor({checker}/2))",
            "scanlines": f"lt({cell(y, 4)}\\,1)",
        }
        scales = {"grid": 0.35, "diagonal": 0.22, "dots": 0.20, "checker": 0.08, "scanlines": 0.45}
        mix = (f"(({pattern_curve or f'{alpha:.6f}'})*{scales[pattern]:.3f}*({masks[pattern]}))"
               if pattern_visible else "0")
        pattern_color = 0 if pattern == "scanlines" else 255
        expressions = []
        for name, channel in zip(("r", "g", "b"), base, strict=True):
            value = f"({channel}+({pattern_color-channel})*{mix})"
            if opacity_curve is not None:
                value = f"({value}*({opacity_curve}))"
            expressions.append(f"{name}='{value}'")
        filters.extend(("format=rgb24", "geq=" + ":".join(expressions)))
    if amount := round(grain * 28):
        filters.append(f"noise=alls={amount}:allf=t+u")
    if animation in {"pulse", "shimmer"} and (pattern_visible or opacity > 0 or grain > 0 or opacity_curve):
        pulse = f"sin(2*PI*t*{speed:.3f})"
        filters.append(f"eq=brightness='0.035*{pulse}':contrast='1+0.035*{pulse}':eval=frame")
    # These are already bounded compiler-owned expressions from beat_plan.
    if value := beat_values.get("background.opacity"):
        filters.append(f"eq=brightness='min(0.35\\,0.20*({value}))':contrast='1+0.12*({value})':eval=frame")
    if value := beat_values.get("background.pattern_opacity"):
        filters.append(f"eq=brightness='min(0.25\\,0.12*({value}))':saturation='1+0.20*({value})':eval=frame")
    return ",".join(filters) + "[basev0]"
