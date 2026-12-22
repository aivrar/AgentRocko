// Video Editor text clips: the donor text picker (font, size, color, alignment,
// background box, outline, shadow) over AR's existing text_style render
// contract. Values use the same bounds as vme_subtitles.normalize_subtitle_style
// and the FFmpeg compiler, so every edit renders exactly as previewed here.

export const TEXT_FONT_FAMILIES = Object.freeze([
  "DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono", "Arial", "Segoe UI", "Calibri",
  "Times New Roman", "Georgia", "Verdana", "Tahoma", "Trebuchet MS", "Courier New", "Impact"
]);
export const DEFAULT_TEXT_STYLE = Object.freeze({
  font_family: "DejaVu Sans", font_size: 72, color: "#ffffff", box: true, box_color: "#000000",
  box_opacity: 0.35, align: "center", valign: "middle", stroke: false, stroke_color: "#000000",
  stroke_width: 2, shadow: false
});
export const MAX_TEXT_CHARS = 2000;
export const DEFAULT_TEXT_SECONDS = 3;
export const TEXT_ANIMATION_PRESETS = Object.freeze([
  ["pop_in", "Pop in"], ["lyric_bounce", "Lyric bounce"], ["fade_drift", "Fade drift"], ["card_push", "Card push"]
]);
export const TEXT_ANIMATION_DIRECTIONS = Object.freeze([["bottom", "Bottom"], ["top", "Top"], ["left", "Left"], ["right", "Right"]]);
export const KEYFRAME_EASES = Object.freeze([
  ["ease_out", "Ease out"], ["ease_in", "Ease in"], ["ease_in_out", "Ease in/out"], ["linear", "Linear"], ["hold", "Hold"]
]);
// The last animation choice persists across editor redraws, like the donor picker.
const motionChoice = { preset: "pop_in", direction: "bottom", duration: 0.6, ease: "ease_out" };
const TEXT_KEYFRAME_LIMITS = Object.freeze({
  "text.scale": [0.25, 3], "text.opacity": [0, 1], "text.x": [-2, 3], "text.y": [-2, 3], "text.rotation": [-720, 720]
});

const HEX = /^#[0-9a-f]{6}$/i;
const FAMILY = /^[A-Za-z0-9 ._-]{1,80}$/;
const integer = (value, fallback, minimum, maximum) => {
  const number = Math.round(Number(value));
  return Number.isFinite(number) ? Math.min(maximum, Math.max(minimum, number)) : fallback;
};

export function normalizeTextStyle(style = {}) {
  const raw = style && typeof style === "object" ? style : {};
  const pick = (key) => (key in raw ? raw[key] : DEFAULT_TEXT_STYLE[key]);
  const color = (key) => (HEX.test(String(pick(key))) ? String(pick(key)).toLowerCase() : DEFAULT_TEXT_STYLE[key]);
  const opacity = Number(pick("box_opacity"));
  return {
    font_family: FAMILY.test(String(pick("font_family"))) ? String(pick("font_family")) : DEFAULT_TEXT_STYLE.font_family,
    font_size: integer(pick("font_size"), DEFAULT_TEXT_STYLE.font_size, 12, 240),
    color: color("color"),
    box: pick("box") === true,
    box_color: color("box_color"),
    box_opacity: Number.isFinite(opacity) ? Math.min(1, Math.max(0, opacity)) : DEFAULT_TEXT_STYLE.box_opacity,
    align: ["left", "center", "right"].includes(pick("align")) ? pick("align") : DEFAULT_TEXT_STYLE.align,
    valign: ["top", "middle", "bottom"].includes(pick("valign")) ? pick("valign") : DEFAULT_TEXT_STYLE.valign,
    stroke: pick("stroke") === true,
    stroke_color: color("stroke_color"),
    stroke_width: integer(pick("stroke_width"), DEFAULT_TEXT_STYLE.stroke_width, 1, 16),
    shadow: pick("shadow") === true
  };
}

export function textClipCommand(clip, { text, style }) {
  const value = String(text ?? "").trim();
  if (!value) throw new TypeError("Text clips need some text.");
  const existing = String(clip?.text ?? "").trim();
  if (value.length > MAX_TEXT_CHARS && value !== existing) throw new RangeError(`Text is limited to ${MAX_TEXT_CHARS} characters.`);
  return { type: "update_clip", clip_id: clip.id, patch: { text: value, text_style: normalizeTextStyle(style) } };
}

function clipSeconds(clip) {
  const inTime = Number(clip?.in_time ?? clip?.start ?? 0) || 0;
  const out = typeof clip?.out_time === "number" ? clip.out_time : NaN;
  const seconds = Number.isFinite(out) ? out - inTime : Number(clip?.duration);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : DEFAULT_TEXT_SECONDS;
}

const isTextGroup = (group) => Object.hasOwn(TEXT_KEYFRAME_LIMITS, group?.property ?? "");

// Donor copyClipKeyframes for text groups: times inside the clip, values in
// bounds, points in time order.
function boundedTextGroups(groups, duration) {
  return groups.filter(isTextGroup).map((group) => {
    const [low, high] = TEXT_KEYFRAME_LIMITS[group.property];
    const points = group.points
      .map((point) => ({
        time: Math.round(Math.max(0, Math.min(duration, Number(point.time) || 0)) * 1000) / 1000,
        value: Math.round(Math.max(low, Math.min(high, Number(point.value) || 0)) * 10000) / 10000,
        ease: KEYFRAME_EASES.some(([key]) => key === point.ease) ? point.ease : "ease_out"
      }))
      .sort((a, b) => a.time - b.time);
    return { property: group.property, points };
  }).filter((group) => group.points.length);
}

// Donor textPresetKeyframes.
export function textPresetKeyframes(clip, preset = "pop_in", direction = "bottom", rawDuration = 0.6, ease = "ease_out") {
  const length = Math.max(0.04, clipSeconds(clip));
  const requested = Number(rawDuration);
  const d = Math.round(Math.min(length, Math.max(0.12, Math.min(10, Number.isFinite(requested) ? requested : 0.6))) * 1000) / 1000;
  const e = KEYFRAME_EASES.some(([key]) => key === ease) ? ease : "ease_out";
  const vector = { top: { x: 0, y: -1, rotation: 3 }, left: { x: -1, y: 0, rotation: -4 },
    right: { x: 1, y: 0, rotation: 4 } }[direction] ?? { x: 0, y: 1, rotation: -3 };
  const point = (time, value, pointEase = e) => ({ time, value, ease: pointEase });
  const groups = [];
  const add = (property, points) => groups.push({ property, points });
  if (preset === "lyric_bounce") {
    add("text.opacity", [point(0, 0), point(Math.min(d, 0.18), 1)]);
    add("text.scale", [point(0, 0.92), point(d * 0.48, 1.12, "ease_out"), point(d, 1, "ease_in_out")]);
    add("text.y", [point(0, 0.5 + Math.max(-0.12, Math.min(0.12, vector.y * 0.06))),
      point(d * 0.52, 0.47, "ease_out"), point(d, 0.5, "ease_in_out")]);
  } else if (preset === "fade_drift") {
    add("text.opacity", [point(0, 0), point(d, 1)]);
    add("text.x", [point(0, 0.5 + vector.x * 0.22), point(d, 0.5)]);
    add("text.y", [point(0, 0.5 + vector.y * 0.16), point(d, 0.5)]);
  } else if (preset === "card_push") {
    add("text.opacity", [point(0, 0), point(Math.min(d, 0.24), 1)]);
    add("text.x", [point(0, 0.5 + vector.x * 0.78), point(d, 0.5)]);
    add("text.y", [point(0, 0.5 + vector.y * 0.58), point(d, 0.5)]);
    add("text.scale", [point(0, 0.96), point(d, 1)]);
    add("text.rotation", [point(0, vector.rotation), point(d, 0)]);
  } else {
    add("text.opacity", [point(0, 0), point(d, 1)]);
    add("text.scale", [point(0, 0.65), point(d * 0.72, 1.08, "ease_out"), point(d, 1, "ease_in_out")]);
  }
  return boundedTextGroups(groups, length);
}

// Donor replaceTextKeyframes: only the preset's text properties are replaced;
// every other keyframe group is kept unchanged.
export function textAnimationCommand(clip, { preset, direction, duration, ease } = {}) {
  const groups = textPresetKeyframes(clip, preset, direction, duration, ease);
  const replaced = new Set(groups.map((group) => group.property));
  const kept = (Array.isArray(clip.keyframes) ? clip.keyframes : []).filter((group) => !replaced.has(group?.property));
  return { type: "update_clip", clip_id: clip.id, patch: { keyframes: [...structuredClone(kept), ...groups] } };
}

export function clearTextAnimationCommand(clip) {
  const current = Array.isArray(clip.keyframes) ? clip.keyframes : [];
  if (!current.some(isTextGroup)) return null;
  return { type: "update_clip", clip_id: clip.id,
    patch: { keyframes: structuredClone(current.filter((group) => !isTextGroup(group))) } };
}

export function textAnimationSummary(clip) {
  const groups = (Array.isArray(clip?.keyframes) ? clip.keyframes : []).filter(isTextGroup);
  if (!groups.length) return "No text animation";
  return `${groups.length} text keyframe group${groups.length === 1 ? "" : "s"}: ${groups.map((group) => group.property.slice(5)).join(", ")}`;
}

export function addTextClipCommand(project, playhead, makeClipId) {
  const tracks = project?.timeline?.tracks ?? [];
  let textTrack = [...tracks].filter((item) => item.type === "text" && item.locked !== true).sort((a, b) => a.track - b.track)[0];
  const commands = [];
  if (!textTrack) {
    const used = new Set(tracks.map((item) => item.track));
    let number = Math.max(-1, ...used) + 1;
    if (number > 200) number = Array.from({ length: 201 }, (_value, index) => index).find((index) => !used.has(index));
    if (number === undefined) throw new RangeError("The project already has the maximum number of layers.");
    textTrack = { track: number, type: "text", name: "Text" };
    commands.push({ type: "add_track", track: textTrack });
  }
  const start = Math.max(0, Number(playhead) || 0);
  if (start + DEFAULT_TEXT_SECONDS > 86400) throw new RangeError("The timeline cannot be longer than 24 hours.");
  commands.push({ type: "add_clip", clip: {
    id: makeClipId(), type: "text", track: textTrack.track, timeline_start: start,
    duration: DEFAULT_TEXT_SECONDS, text: "Text", text_style: { ...DEFAULT_TEXT_STYLE }
  } });
  return commands.length === 1 ? commands[0] : { type: "compound", commands };
}

function node(tag, className = "", text = null) {
  const value = document.createElement(tag);
  if (className) value.className = className;
  if (text !== null) value.textContent = text;
  return value;
}

// Donor-style text panel. Edits stay local until Apply, then become one
// undoable timeline command.
export function createTextStyleInspector({ clip, busy = false, onApply }) {
  const draft = { text: clip.text ?? "", style: normalizeTextStyle(clip.text_style) };
  const root = node("section", "vme-text-style");
  root.setAttribute("aria-label", "Text clip");
  root.append(node("h4", "", "Text"));
  const sample = node("div", "vme-text-sample");
  sample.setAttribute("aria-label", "Text style preview");
  const sampleText = node("span");
  sample.append(sampleText);
  const paint = () => {
    const style = draft.style;
    sample.style.textAlign = style.align;
    sampleText.textContent = draft.text || "Text";
    Object.assign(sampleText.style, {
      fontFamily: `"${style.font_family}", sans-serif`,
      fontSize: `${Math.max(12, Math.min(48, style.font_size / 2))}px`,
      color: style.color, padding: "0.15em 0.3em", borderRadius: "3px",
      background: style.box ? `${style.box_color}${Math.round(style.box_opacity * 255).toString(16).padStart(2, "0")}` : "transparent",
      WebkitTextStroke: style.stroke ? `${Math.max(1, style.stroke_width / 2)}px ${style.stroke_color}` : "0",
      textShadow: style.shadow ? "0 2px 6px rgba(0,0,0,.7)" : "none"
    });
  };
  const field = (label, control) => {
    const wrap = node("label", "vme-text-field");
    wrap.append(node("span", "", label), control);
    return wrap;
  };
  const input = (type, value, update, attributes = {}) => {
    const control = node("input", ["number", "text"].includes(type) ? "creator-input" : "");
    control.type = type;
    // Bounds first: a range input would otherwise snap the value to its default step.
    for (const [name, attribute] of Object.entries(attributes)) control.setAttribute(name, attribute);
    if (type === "checkbox") control.checked = value === true; else control.value = String(value);
    control.disabled = busy;
    control.addEventListener(type === "checkbox" ? "change" : "input", () => {
      update(type === "checkbox" ? control.checked : control.value);
      paint();
    });
    return control;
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
    control.addEventListener("change", () => { update(control.value); paint(); });
    return control;
  };
  const text = node("textarea", "creator-input");
  text.rows = 3;
  text.maxLength = MAX_TEXT_CHARS;
  text.value = draft.text;
  text.disabled = busy;
  text.addEventListener("input", () => { draft.text = text.value; paint(); });
  const set = (key, cast = (value) => value) => (value) => { draft.style[key] = cast(value); };
  const grid = node("div", "vme-text-grid");
  const families = TEXT_FONT_FAMILIES.includes(draft.style.font_family)
    ? TEXT_FONT_FAMILIES : [draft.style.font_family, ...TEXT_FONT_FAMILIES];
  grid.append(
    field("Font", select(families.map((name) => [name, name]), draft.style.font_family, set("font_family"))),
    field("Size", input("number", draft.style.font_size, set("font_size", Number), { min: "12", max: "240", step: "1" })),
    field("Color", input("color", draft.style.color, set("color"))),
    field("Align", select([["left", "Left"], ["center", "Center"], ["right", "Right"]], draft.style.align, set("align"))),
    field("Position", select([["top", "Top"], ["middle", "Middle"], ["bottom", "Bottom"]], draft.style.valign, set("valign"))),
    field("Background box", input("checkbox", draft.style.box, set("box"))),
    field("Box color", input("color", draft.style.box_color, set("box_color"))),
    field("Box opacity", input("range", draft.style.box_opacity, set("box_opacity", Number), { min: "0", max: "1", step: "0.05" })),
    field("Outline", input("checkbox", draft.style.stroke, set("stroke"))),
    field("Outline color", input("color", draft.style.stroke_color, set("stroke_color"))),
    field("Outline width", input("number", draft.style.stroke_width, set("stroke_width", Number), { min: "1", max: "16", step: "1" })),
    field("Shadow", input("checkbox", draft.style.shadow, set("shadow")))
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
  const apply = node("button", "button primary", "Apply text");
  apply.type = "button";
  apply.disabled = busy;
  apply.addEventListener("click", () => attempt(() => textClipCommand(clip, draft), "Edit text"));
  // Donor text picker Animation block.
  const motion = motionChoice;
  const animation = node("div", "vme-text-animation");
  animation.append(node("h4", "", "Animation"));
  const motionGrid = node("div", "vme-text-grid");
  motionGrid.append(
    field("Preset", select(TEXT_ANIMATION_PRESETS, motion.preset, (value) => { motion.preset = value; })),
    field("Direction", select(TEXT_ANIMATION_DIRECTIONS, motion.direction, (value) => { motion.direction = value; })),
    field("Duration (s)", input("number", motion.duration, (value) => { motion.duration = Number(value); },
      { min: "0.12", max: "10", step: "0.05" })),
    field("Ease", select(KEYFRAME_EASES, motion.ease, (value) => { motion.ease = value; }))
  );
  const summary = node("p", "creator-field-help", textAnimationSummary(clip));
  const motionActions = node("div", "creator-actions");
  const animate = node("button", "button secondary", "Apply animation");
  animate.type = "button";
  animate.disabled = busy;
  animate.addEventListener("click", () => attempt(() => textAnimationCommand(clip, motion), "Animate text"));
  const clear = node("button", "button secondary", "Clear animation");
  clear.type = "button";
  clear.disabled = busy || textAnimationSummary(clip) === "No text animation";
  clear.addEventListener("click", () => attempt(() => clearTextAnimationCommand(clip), "Clear text animation"));
  motionActions.append(animate, clear);
  animation.append(motionGrid, summary, motionActions);
  root.append(field("Text", text), grid, sample, apply, animation, error);
  paint();
  return root;
}
