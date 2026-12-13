import { KEYFRAME_EASES } from "./vme-text-style.js";

const EASES = KEYFRAME_EASES.map(([name]) => name);
const transforms = [
  ["x", "Horizontal position", 0.5, -2, 3], ["y", "Vertical position", 0.5, -2, 3],
  ["scale", "Size", 1, 0.01, 8], ["rotation", "Rotation", 0, -720, 720],
  ["opacity", "Transform opacity", 1, 0, 1], ["scale_x", "Width", 1, 0.01, 8],
  ["scale_y", "Height", 1, 0.01, 8], ["anchor_x", "Horizontal anchor", 0.5, 0, 1],
  ["anchor_y", "Vertical anchor", 0.5, 0, 1]
];
const texts = [["x", "Text position X", 0.5, -2, 3], ["y", "Text position Y", 0.5, -2, 3],
  ["scale", "Text size", 1, 0.25, 3], ["rotation", "Text rotation", 0, -720, 720], ["opacity", "Text opacity", 1, 0, 1]];
export function clipCurveFields(clip) {
  const result = clip.type === "audio" ? [] : [["opacity", "Clip opacity", clip.opacity ?? 1, 0, 1]];
  const prefix = clip.type === "text" ? "text" : "transform";
  if (["image", "video", "text"].includes(clip.type)) {
    for (const [key, label, fallback, low, high] of (clip.type === "text" ? texts : transforms))
      result.push([`${prefix}.${key}`, label, clip[prefix]?.[key] ?? fallback, low, high]);
  }
  if (["audio", "video"].includes(clip.type)) result.push(["volume", "Audio volume", 1, 0, 4]);
  return result;
}
export function curveDuration(clip) {
  const outTime = clip.out_time === undefined ? clip.end : clip.out_time;
  const seconds = outTime == null ? Number(clip.duration) : Number(outTime) - Number(clip.in_time ?? clip.start ?? 0);
  if (!Number.isFinite(seconds) || seconds <= 0) throw new TypeError("The clip needs a finite duration.");
  return seconds;
}
export function clipCurveCommand(clip, property, rawPoints, { remove = false } = {}) {
  const spec = clipCurveFields(clip).find(item => item[0] === property);
  if (!spec || !clip.id) throw new TypeError("Choose a supported clip property.");
  const duration = curveDuration(clip), groups = structuredClone(clip.keyframes ?? []);
  if (!Array.isArray(groups) || groups.length > 64) throw new TypeError("Saved curves need review in JSON Studio.");
  const matches = groups.flatMap((item, index) => item?.property === property ? [index] : []);
  if (matches.length > 1) throw new TypeError("Duplicate property curves need review in JSON Studio.");
  if (property === "volume" && clip.volume_keyframes?.length && clip.volumeKeyframes?.length)
    throw new TypeError("Conflicting volume curves need review in JSON Studio.");
  if (remove) return { type: "update_clip", clip_id: clip.id, patch: property === "volume"
    ? { volume_keyframes: [], volumeKeyframes: [] } : { keyframes: groups.filter(item => item.property !== property) } };
  if (!Array.isArray(rawPoints) || rawPoints.length < (property === "volume" ? 2 : 1) || rawPoints.length > 64)
    throw new TypeError(property === "volume" ? "Use 2–64 volume points." : "Use 1–64 points.");
  const times = new Set();
  const points = rawPoints.map(point => {
    const time = Number(point.time), value = Number(point.value), ease = point.ease ?? "linear";
    if (String(point.time ?? "").trim() === "" || !Number.isFinite(time) || time < 0 || time > duration)
      throw new TypeError(`Time must be between 0 and ${duration}.`);
    if (String(point.value ?? "").trim() === "" || !Number.isFinite(value) || value < spec[3] || value > spec[4])
      throw new TypeError(`${spec[1]} must be between ${spec[3]} and ${spec[4]}.`);
    const tick = Math.round(time * 1000);
    if (times.has(tick)) throw new TypeError("Times must be distinct to the millisecond."); times.add(tick);
    if (!EASES.includes(ease)) throw new TypeError("Choose a supported easing.");
    return property === "volume" ? { ...point, time, value } : { ...point, time, value, ease };
  }).sort((a, b) => a.time - b.time);
  if (property === "volume") {
    // The audio renderer uses linear interpolation only; do not promise easing.
    for (const point of points) delete point.ease;
    return { type: "update_clip", clip_id: clip.id, patch: { volume_keyframes: points, ...(clip.volumeKeyframes !== undefined ? { volumeKeyframes: [] } : {}) } };
  }
  const index = matches[0] ?? -1;
  if (index >= 0) groups[index] = { ...groups[index], points }; else groups.push({ property, points });
  if (groups.length > 64) throw new TypeError("A clip can have at most 64 curves.");
  return { type: "update_clip", clip_id: clip.id, patch: { keyframes: groups } };
}

export function volumePreset(name, duration) {
  const p = (time, value) => ({ time, value });
  if (name === "fade_in") return [p(0, 0), p(duration, 1)];
  if (name === "fade_out") return [p(0, 1), p(duration, 0)];
  if (name === "duck_mid") return [p(0, 1), p(duration * .35, 1), p(duration * .45, .35), p(duration * .65, .35), p(duration * .75, 1), p(duration, 1)];
  return [p(0, 1), p(duration, 1)];
}
function el(tag, text = "", className = "") { const node = document.createElement(tag); node.textContent = text; node.className = className; return node; }
export function createClipCurveEditor({ clip, state = {}, busy = false, onPrepare }) {
  const root = el("details", "", "vme-clip-curves"); root.open = state.open === true;
  root.append(el("summary", "Animation curves")); root.addEventListener("toggle", () => { state.open = root.open; });
  const content = el("div", "", "work-stack"); root.append(content);
  const signature = JSON.stringify([
    clip.keyframes, clip.volume_keyframes, clip.volumeKeyframes, clip.transform, clip.text, clip.opacity,
    clip.duration, clip.in_time ?? clip.start, clip.out_time === undefined ? clip.end : clip.out_time
  ]);
  const reset = () => { state.signature = signature; state.drafts = {}; state.dirty = false; };
  if (!state.drafts || (!state.dirty && state.signature !== signature)) reset();
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(el("p", "The clip changed. Reload before applying your retained draft.", "inline-notice"));
      const reload = el("button", "Reload curves", "button secondary"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    let duration; try { duration = curveDuration(clip); } catch (error) { content.append(el("p", error.message, "inline-error")); return; }
    const fields = clipCurveFields(clip); if (!fields.some(item => item[0] === state.property)) state.property = fields[0]?.[0];
    const spec = fields.find(item => item[0] === state.property); if (!spec) return;
    const property = spec[0], volume = property === "volume";
    const select = el("select", "", "creator-input"); select.setAttribute("aria-label", "Animated property"); select.disabled = busy;
    for (const [id, label] of fields) select.append(new Option(label, id)); select.value = property;
    select.addEventListener("change", () => { state.property = select.value; draw(); }); content.append(select);
    const groups = clip.keyframes ?? [];
    const saved = volume ? (clip.volume_keyframes ?? clip.volumeKeyframes) : Array.isArray(groups) ? groups.find(item => item?.property === property)?.points : null;
    if (saved && (!Array.isArray(saved) || saved.length > 64 || saved.some(point => !point || typeof point !== "object"))) {
      content.append(el("p", "This saved curve needs review in JSON Studio. Its data is preserved.", "inline-notice")); return;
    }
    state.drafts[property] ??= structuredClone(saved?.length ? saved : [{ time: 0, value: spec[2] }, { time: duration, value: spec[2] }]);
    const points = state.drafts[property];
    content.append(el("p", `${spec[1]}: ${spec[3]}–${spec[4]}. Time: 0–${duration} seconds from the clip start.${volume ? " Linear volume: 0 silent, 1 unchanged, 4 maximum." : " Easing controls movement toward the next point."}`, "creator-field-help"));
    const error = el("p", "", "inline-error"); error.setAttribute("role", "alert"); error.hidden = true;
    const act = (name, handler, disabled = false) => { const b = el("button", name, "button secondary"); b.disabled = busy || disabled; b.addEventListener("click", handler); return b; };
    if (volume) {
      const presets = el("div", "", "creator-actions");
      for (const [name, label] of [["fade_in", "Fade in"], ["fade_out", "Fade out"], ["duck_mid", "Duck middle"], ["custom", "Reset volume"]])
        presets.append(act(label, () => { state.drafts[property] = volumePreset(name, duration); state.dirty = true; draw(); }));
      content.append(presets);
    }
    const pointList = el("div", "", "vme-curve-points work-stack");
    points.forEach((point, index) => {
      const row = el("div", "", `creator-form-grid vme-animation-point${volume ? " volume" : ""}`);
      for (const name of ["time", "value"]) {
        const label = el("label", `${name === "time" ? "Time" : spec[1]} ${index + 1}`, "creator-field");
        const input = el("input", "", "creator-input"); input.type = "number"; input.step = name === "time" ? ".001" : "any";
        input.min = String(name === "time" ? 0 : spec[3]); input.max = String(name === "time" ? duration : spec[4]); input.value = String(point[name]); input.disabled = busy;
        input.addEventListener("input", () => { point[name] = input.value; state.dirty = true; error.hidden = true; }); label.append(input); row.append(label);
      }
      if (!volume) {
        const ease = el("select", "", "creator-input"); ease.setAttribute("aria-label", `Curve easing ${index + 1}`); ease.disabled = busy;
        for (const name of EASES) ease.append(new Option(name.replaceAll("_", " "), name)); ease.value = point.ease ?? "linear";
        ease.addEventListener("change", () => { point.ease = ease.value; state.dirty = true; }); row.append(ease);
      }
      row.append(act(`Remove point ${index + 1}`, () => { points.splice(index, 1); state.dirty = true; draw(); })); pointList.append(row);
    });
    const prepare = options => { try { onPrepare(clipCurveCommand(clip, property, points, options)); error.hidden = true; } catch (failure) { error.textContent = failure.message; error.hidden = false; } };
    const actions = el("div", "", "creator-actions");
    actions.append(act("Add point", () => {
      const times = [0, ...points.map(p => Number(p.time)).filter(Number.isFinite), duration].sort((a, b) => a - b);
      let a = 0, b = duration, gap = -1;
      for (let i = 1; i < times.length; i++) if (times[i] - times[i - 1] > gap) { a = times[i - 1]; b = times[i]; gap = b - a; }
      points.push({ time: Math.round((a + b) * 500) / 1000, value: spec[2] }); points.sort((a, b) => Number(a.time) - Number(b.time)); state.dirty = true; draw();
    }, points.length >= 64), act("Prepare curve", () => prepare()), act("Prepare remove curve", () => prepare({ remove: true }), !saved?.length));
    content.append(pointList, error, actions);
  }
  draw(); return { element: root, capture: () => { state.open = root.open; } };
}
