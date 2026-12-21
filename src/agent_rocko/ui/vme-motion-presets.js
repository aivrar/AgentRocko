// Video Editor motion presets: the donor clip picker's Motion block
// (buildMotionPreset). Presets write transform.* keyframes, which AR's
// compiler and live preview already render; only the preset's properties are
// replaced (donor replaceMotionKeyframes).

import { KEYFRAME_EASES } from "./vme-text-style.js";

export const MOTION_PRESETS = Object.freeze([
  ["slide_in", "Slide in"], ["slide_out", "Slide out"], ["ken_burns_in", "Ken Burns in"],
  ["ken_burns_out", "Ken Burns out"], ["punch_zoom", "Punch zoom"], ["float", "Float"], ["bounce", "Bounce"],
  ["rotate_in", "Rotate in"], ["fade_move", "Fade move"], ["center_reset", "Center reset"]
]);
export const MOTION_DIRECTIONS = Object.freeze([
  ["left", "Left"], ["right", "Right"], ["top", "Top"], ["bottom", "Bottom"], ["near", "Near"], ["far", "Far"]
]);
const TRANSFORM_DEFAULT = Object.freeze({ x: 0.5, y: 0.5, scale: 1, rotation: 0, opacity: 1 });
// Donor defaultTransform(), used by Center reset.
const RESET_TRANSFORM = Object.freeze({ fit: "output", ...TRANSFORM_DEFAULT, scale_x: 1, scale_y: 1, anchor_x: 0.5,
  anchor_y: 0.5, crop_left: 0, crop_right: 0, crop_top: 0, crop_bottom: 0 });
const TRANSFORM_LIMITS = Object.freeze({ x: [-2, 3], y: [-2, 3], scale: [0.01, 8], rotation: [-720, 720], opacity: [0, 1] });
const MOTION_FIELDS = Object.freeze(["x", "y", "scale", "scale_x", "scale_y", "rotation", "opacity", "anchor_x", "anchor_y",
  "crop_left", "crop_right", "crop_top", "crop_bottom"]);
const isMotionGroup = (group) => MOTION_FIELDS.some((field) => group?.property === `transform.${field}`);

function clipSeconds(clip) {
  const inTime = Number(clip?.in_time ?? clip?.start ?? 0) || 0;
  const out = typeof clip?.out_time === "number" ? clip.out_time : NaN;
  const seconds = Number.isFinite(out) ? out - inTime : Number(clip?.duration);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : 5;
}

// Donor readMotionPresetDuration: default min(1.2, clip), bounded to the clip.
export function motionPresetDuration(clip, requested) {
  const length = Math.max(0.04, clipSeconds(clip));
  let value = Number(requested);
  if (!Number.isFinite(value) || value <= 0) value = Math.min(1.2, length);
  return Math.round(Math.min(length, Math.max(0.1, value)) * 1000) / 1000;
}

function transformOf(clip) {
  const raw = clip?.transform && typeof clip.transform === "object" && !Array.isArray(clip.transform) ? clip.transform : {};
  return Object.fromEntries(Object.entries(TRANSFORM_DEFAULT).map(([key, fallback]) => {
    const entry = raw[key];
    const value = entry === null || entry === undefined || typeof entry === "boolean"
      || (typeof entry === "string" && entry.trim() === "")
      ? NaN
      : Number(entry);
    const [low, high] = TRANSFORM_LIMITS[key];
    return [key, Number.isFinite(value) ? Math.min(high, Math.max(low, value)) : fallback];
  }));
}

// Donor buildMotionPreset: returns the keyframe groups (empty for center_reset).
export function motionPresetKeyframes(clip, preset = "slide_in", direction = "left", requested = null, ease = "ease_out") {
  const d = motionPresetDuration(clip, requested);
  const e = KEYFRAME_EASES.some(([key]) => key === ease) ? ease : "ease_out";
  const { x, y, scale, opacity, rotation } = transformOf(clip);
  const offset = (amount) => (direction === "right" ? { field: "x", value: amount } : direction === "top"
    ? { field: "y", value: -amount } : direction === "bottom" ? { field: "y", value: amount } : { field: "x", value: -amount });
  const off = offset(1.1);
  const soft = offset(0.08);
  const sign = ["left", "top", "far"].includes(direction) ? -1 : 1;
  const depth = direction === "near" || direction === "far";
  const around = (multiplier) => Math.max(0.01, Math.min(8, scale * multiplier));
  const base = (field) => (field === "x" ? x : y);
  const at = (time, value, pointEase = e) => ({ time, value, ease: pointEase });
  const groups = [];
  const push = (field, points) => {
    const [low, high] = TRANSFORM_LIMITS[field];
    groups.push({ property: `transform.${field}`, points: points.map((point) => ({
      time: Math.round(Math.max(0, Math.min(d, point.time)) * 1000) / 1000,
      value: Math.round(Math.max(low, Math.min(high, point.value)) * 10000) / 10000,
      ease: point.ease
    })) });
  };
  if (preset === "slide_in") {
    if (depth) push("scale", [at(0, direction === "near" ? around(1.35) : around(0.65)), at(d, scale)]);
    else push(off.field, [at(0, base(off.field) + off.value), at(d, base(off.field))]);
  } else if (preset === "slide_out") {
    if (depth) push("scale", [at(0, scale), at(d, direction === "near" ? around(1.35) : around(0.65))]);
    else push(off.field, [at(0, base(off.field)), at(d, base(off.field) + off.value)]);
  } else if (preset === "ken_burns_in" || preset === "ken_burns_out") {
    const zoomIn = preset === "ken_burns_in";
    push("scale", [at(0, zoomIn ? scale : around(1.18)), at(d, zoomIn ? around(1.18) : scale)]);
    if (!depth) push(soft.field, [at(0, base(soft.field) - soft.value), at(d, base(soft.field) + soft.value)]);
  } else if (preset === "punch_zoom") {
    const peak = direction === "far" ? around(0.82) : around(1.24);
    push("scale", [at(0, scale, "ease_out"), at(d * 0.32, peak, "ease_out"), at(d, scale, "ease_in_out")]);
  } else if (preset === "float") {
    const field = direction === "left" || direction === "right" ? "x" : "y";
    const amount = direction === "right" || direction === "bottom" ? 0.04 : -0.04;
    push(field, [at(0, base(field), "ease_in_out"), at(d * 0.33, base(field) + amount, "ease_in_out"),
      at(d * 0.66, base(field) - amount, "ease_in_out"), at(d, base(field), "ease_in_out")]);
  } else if (preset === "bounce") {
    push("scale", [at(0, around(0.92), "ease_out"), at(d * 0.35, around(1.1), "ease_out"),
      at(d * 0.62, around(0.98), "ease_in_out"), at(d, scale, "ease_in_out")]);
    push("y", [at(0, y + 0.04, "ease_out"), at(d * 0.35, y - 0.02, "ease_out"), at(d, y, "ease_in_out")]);
  } else if (preset === "rotate_in") {
    push("rotation", [at(0, rotation + sign * 18), at(d, rotation)]);
    push("opacity", [at(0, 0), at(d, opacity)]);
  } else if (preset === "fade_move") {
    push("opacity", [at(0, 0), at(d, opacity)]);
    if (depth) push("scale", [at(0, direction === "near" ? around(1.18) : around(0.82)), at(d, scale)]);
    else push(soft.field, [at(0, base(soft.field) + soft.value), at(d, base(soft.field))]);
  }
  return groups;
}

export function motionPresetCommand(clip, { preset = "slide_in", direction = "left", duration = null, ease = "ease_out" } = {}) {
  if (!clip?.id || !["video", "image"].includes(clip.type)) throw new TypeError("Motion presets need a video or image clip.");
  const current = Array.isArray(clip.keyframes) ? clip.keyframes : [];
  if (preset === "center_reset") {
    return { type: "update_clip", clip_id: clip.id, patch: {
      transform: { ...RESET_TRANSFORM },
      keyframes: structuredClone(current.filter((group) => !isMotionGroup(group)))
    } };
  }
  const groups = motionPresetKeyframes(clip, preset, direction, duration, ease);
  const replaced = new Set(groups.map((group) => group.property));
  return { type: "update_clip", clip_id: clip.id, patch: {
    keyframes: [...structuredClone(current.filter((group) => !replaced.has(group?.property))), ...groups]
  } };
}

export function clearMotionCommand(clip) {
  const current = Array.isArray(clip?.keyframes) ? clip.keyframes : [];
  if (!current.some(isMotionGroup)) return null;
  return { type: "update_clip", clip_id: clip.id, patch: { keyframes: structuredClone(current.filter((group) => !isMotionGroup(group))) } };
}

export function motionSummary(clip) {
  const groups = (Array.isArray(clip?.keyframes) ? clip.keyframes : []).filter(isMotionGroup);
  if (!groups.length) return "No motion keyframes";
  return `${groups.length} motion keyframe group${groups.length === 1 ? "" : "s"}: ${groups.map((group) => group.property.slice(10)).join(", ")}`;
}

function node(tag, className = "", text = null) {
  const value = document.createElement(tag);
  if (className) value.className = className;
  if (text !== null) value.textContent = text;
  return value;
}

// The last choice persists across editor redraws, like the donor picker.
const choice = { preset: "slide_in", direction: "left", duration: 1.2, ease: "ease_out" };

export function createMotionPresetPanel({ clip, busy = false, onApply, selectionCount = 0, onApplyTransform = null }) {
  const root = node("section", "vme-text-style vme-motion-presets");
  root.setAttribute("aria-label", "Motion presets");
  root.append(node("h4", "", "Motion"));
  const field = (label, control) => {
    const wrap = node("label", "vme-text-field");
    wrap.append(node("span", "", label), control);
    return wrap;
  };
  const select = (options, value, update) => {
    const control = node("select", "creator-input");
    for (const [key, label] of options) {
      const option = node("option", "", label);
      option.value = key;
      option.selected = key === value;
      control.append(option);
    }
    control.disabled = busy;
    control.addEventListener("change", () => update(control.value));
    return control;
  };
  const duration = node("input", "creator-input");
  duration.type = "number";
  Object.assign(duration, { min: "0.1", max: "60", step: "0.05" });
  duration.value = String(choice.duration);
  duration.disabled = busy;
  duration.addEventListener("change", () => { choice.duration = Number(duration.value); });
  const grid = node("div", "vme-text-grid");
  grid.append(
    field("Preset", select(MOTION_PRESETS, choice.preset, (value) => { choice.preset = value; })),
    field("Direction", select(MOTION_DIRECTIONS, choice.direction, (value) => { choice.direction = value; })),
    field("Duration (s)", duration),
    field("Ease", select(KEYFRAME_EASES, choice.ease, (value) => { choice.ease = value; }))
  );
  const error = node("p", "inline-error");
  error.hidden = true;
  const attempt = (build, label) => {
    try {
      error.hidden = true;
      const command = build();
      if (command) onApply(command, label);
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  };
  const actions = node("div", "creator-actions");
  const apply = node("button", "button secondary", "Apply motion");
  apply.type = "button";
  apply.disabled = busy;
  apply.addEventListener("click", () => attempt(() => motionPresetCommand(clip, choice), "Motion preset"));
  const clear = node("button", "button secondary", "Clear motion");
  clear.type = "button";
  clear.disabled = busy || motionSummary(clip) === "No motion keyframes";
  clear.addEventListener("click", () => attempt(() => clearMotionCommand(clip), "Clear motion"));
  actions.append(apply, clear);
  if (onApplyTransform) {
    // Donor "apply to selected / to layer": copies this clip's transform.
    const toSelected = node("button", "button secondary", "Transform to selected");
    toSelected.type = "button";
    toSelected.title = "Copy this clip's position, size and rotation to the other selected clips";
    toSelected.disabled = busy || selectionCount < 2;
    toSelected.addEventListener("click", () => attempt(() => onApplyTransform("selected"), "Apply transform to selected"));
    const toLayer = node("button", "button secondary", "Transform to layer");
    toLayer.type = "button";
    toLayer.title = "Copy this clip's position, size and rotation to every video/image clip on its layer";
    toLayer.disabled = busy;
    toLayer.addEventListener("click", () => attempt(() => onApplyTransform("layer"), "Apply transform to layer"));
    actions.append(toSelected, toLayer);
  }
  root.append(grid, node("p", "creator-field-help", motionSummary(clip)), actions, error);
  return root;
}

// Donor onClipMotionApplySelected / onClipMotionApplyTrack: copy the focused
// clip's transform (not its keyframes) to other video/image clips, skipping
// clips that already match and clips on locked layers.
export function applyTransformCommand(project, clip, targetIds, lockedTracks = new Set()) {
  const source = clip?.transform && typeof clip.transform === "object" && !Array.isArray(clip.transform) ? clip.transform : {};
  const wanted = new Set(targetIds);
  const commands = (project?.timeline?.clips ?? [])
    .filter((item) => item.id !== clip.id && wanted.has(item.id) && ["video", "image"].includes(item.type) &&
      !lockedTracks.has(item.track) && JSON.stringify(item.transform ?? {}) !== JSON.stringify(source))
    .map((item) => ({ type: "update_clip", clip_id: item.id, patch: { transform: structuredClone(source) } }));
  if (!commands.length) return null;
  return commands.length === 1 ? commands[0] : { type: "compound", commands };
}
