// Video Editor beat tools: the donor beat panel's auto-edit tools (suggest
// cuts, snap clip starts, split a clip on beats, beat montage). Beat times come
// from a BPM grid or verified analyzed source, filtered by
// the donor trigger rules; every edit becomes one undoable timeline command.

import { MIN_CLIP_SECONDS, clipTiming, splitCommand } from "./vme-timeline-edits.js";
import { layerMix, orderedLayers } from "./vme-layers.js";
import { mediaClipType, placementDuration } from "./vme-media-placement.js";

export const DEFAULT_BEAT_GRID = Object.freeze({ bpm: 120, offset: 0, beats_per_bar: 4 });
export const BEAT_FILTERS = Object.freeze(["all", "strong", "downbeat"]);
export const BEAT_DIVISIONS = Object.freeze(["beat", "two_beats", "bar", "half"]);
export const DEFAULT_BEAT_LIMIT = 16;
export const DEFAULT_MONTAGE_SECONDS = 0.75;
const MAX_GRID_EVENTS = 20000;

const finite = (value, fallback) => {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
};
const clamp = (value, minimum, maximum) => Math.min(maximum, Math.max(minimum, value));
const round = (value) => Math.round(value * 1000) / 1000;

export function normalizeBeatGrid(grid = {}) {
  return {
    bpm: clamp(finite(grid.bpm, DEFAULT_BEAT_GRID.bpm), 20, 320),
    offset: clamp(finite(grid.offset, 0), -3600, 86400),
    beats_per_bar: clamp(Math.round(finite(grid.beats_per_bar, 4)), 1, 32)
  };
}

// The project's first BPM beat source (timeline, then layers, then clips).
export function beatGridFromProject(project) {
  const timeline = project?.timeline ?? {};
  const owners = [timeline, ...(timeline.tracks ?? []), ...(timeline.clips ?? [])];
  for (const owner of owners) {
    const source = (Array.isArray(owner?.beat_sources) ? owner.beat_sources : [])
      .find((item) => item?.mode === "manual_bpm");
    if (source) {
      return normalizeBeatGrid({ bpm: source.bpm, offset: source.offset,
        beats_per_bar: Array.isArray(source.time_signature) ? source.time_signature[0] : 4 });
    }
  }
  return { ...DEFAULT_BEAT_GRID };
}

// Donor manualBeatMapForAutoSource.
export function gridBeatEvents(grid, duration, cap = MAX_GRID_EVENTS) {
  const { bpm, offset, beats_per_bar: perBar } = normalizeBeatGrid(grid);
  const period = 60 / bpm;
  const limit = clamp(Math.round(finite(cap, MAX_GRID_EVENTS)), 1, MAX_GRID_EVENTS);
  const end = Math.max(0, finite(duration, 0));
  const beats = [];
  if (end <= 0) return beats;
  let index = Math.max(0, Math.ceil((0 - offset) / period - 1e-9));
  while (beats.length < limit) {
    const time = offset + index * period;
    if (time > end + 1e-9) break;
    const downbeat = index % perBar === 0;
    beats.push({ time: Math.max(0, Math.round(time * 1e6) / 1e6), strength: downbeat ? 1 : 0.65,
      kind: downbeat ? "downbeat" : "beat" });
    index += 1;
  }
  return beats;
}

function allowed(beat, index, filter, division, minStrength) {
  const strength = clamp(finite(beat?.strength, 1), 0, 1);
  if (strength < clamp(finite(minStrength, 0), 0, 1)) return false;
  const kind = String(beat?.kind ?? "beat").toLowerCase();
  const bar = kind === "downbeat" || kind === "bar";
  if (filter === "strong" && strength < 0.72 && !(bar || kind === "strong")) return false;
  if (filter === "downbeat" && !bar) return false;
  if (division === "two_beats" && index % 2) return false;
  if (division === "bar" && !bar) return false;
  return true;
}

// Donor beatAutoTimes: filter, optional half-beats, then unique sorted times.
export function beatTimes(events, { filter = "all", division = "beat", phase = 0, minStrength = 0 } = {}, limit = DEFAULT_BEAT_LIMIT, duration = 0) {
  const cap = clamp(Math.round(finite(limit, DEFAULT_BEAT_LIMIT)), 1, 500);
  const base = [];
  (events ?? []).forEach((beat, index) => {
    const time = finite(beat?.time ?? beat?.t, NaN);
    if (Number.isFinite(time) && allowed(beat, index, filter, division, minStrength)) base.push(time + clamp(finite(phase, 0), -8, 8));
  });
  const times = base.slice();
  if (division === "half") {
    for (let index = 0; index < base.length - 1; index += 1) {
      if (base[index + 1] > base[index] + 0.02) times.push(base[index] + (base[index + 1] - base[index]) / 2);
    }
  }
  const out = [];
  const end = Math.max(0, finite(duration, 0));
  times.map((time) => Math.max(0, round(time))).sort((a, b) => a - b).forEach((time) => {
    if (end > 0 && time > end + 1e-6) return;
    if (out.length && Math.abs(out.at(-1) - time) <= 0.001) return;
    if (out.length < cap) out.push(time);
  });
  return out;
}

export function timelineDuration(project) {
  return (project?.timeline?.clips ?? []).reduce((end, clip) => Math.max(end, clipTiming(clip).end), 0);
}

// Donor beatAutoSourceContext: cover the timeline, or enough beats for the limit.
export function beatToolTimes(project, { grid, filter, division, phase = 0, minStrength = 0, events = null, limit = DEFAULT_BEAT_LIMIT, clipLength = DEFAULT_MONTAGE_SECONDS } = {}) {
  if (events !== null) {
    const end = events.reduce((value, event) => Math.max(value, event.time), timelineDuration(project));
    return beatTimes(events, { filter, division, phase, minStrength }, limit, end);
  }
  const normalized = normalizeBeatGrid(grid);
  const cap = clamp(Math.round(finite(limit, DEFAULT_BEAT_LIMIT)), 1, 500);
  const duration = Math.max(timelineDuration(project), Math.max(finite(clipLength, DEFAULT_MONTAGE_SECONDS), 60 / normalized.bpm) * cap);
  const generated = gridBeatEvents(normalized, duration, Math.min(MAX_GRID_EVENTS, Math.max(1024, cap * 12)));
  return beatTimes(generated, { filter, division, phase, minStrength }, cap, duration);
}

export function nextCut(times, playhead) {
  if (!times.length) return null;
  return times.find((time) => time > finite(playhead, 0) + 0.001) ?? times[0];
}

export function visualLayers(project) {
  return orderedLayers(project).filter((track) => track.type !== "audio");
}

function nearest(time, times) {
  return times.reduce((best, value) => (Math.abs(time - value) < Math.abs(time - best) ? value : best), times[0]);
}

// Donor onBeatAutoSnapStarts: each visual clip moves to its nearest beat
// without overlapping the clip before it.
export function snapStartsCommand(project, trackNumber, times) {
  const track = (project?.timeline?.tracks ?? []).find((item) => item.track === trackNumber);
  if (!track || track.type === "audio") throw new TypeError("Choose a video or text layer.");
  if (layerMix(track).locked) throw new RangeError("That layer is locked.");
  if (!times.length) throw new RangeError("No beat grid is available.");
  const clips = (project.timeline.clips ?? []).filter((clip) => clip.track === trackNumber && clip.type !== "audio")
    .sort((a, b) => clipTiming(a).start - clipTiming(b).start);
  if (!clips.length) throw new RangeError("That layer has no clips to snap.");
  const commands = [];
  let runningEnd = 0;
  for (const clip of clips) {
    const timing = clipTiming(clip);
    const start = round(Math.max(0, runningEnd, nearest(timing.start, times)));
    if (Math.abs(timing.start - start) > 0.001) {
      commands.push({ type: "move_clip", clip_id: clip.id, timeline_start: start, track: trackNumber });
    }
    runningEnd = Math.max(runningEnd, start + timing.duration);
  }
  if (!commands.length) return null;
  return commands.length === 1 ? commands[0] : { type: "compound", commands };
}

// Donor onBeatAutoSplitClip: cut the clip at every usable beat inside it.
export function splitAtBeatsCommand(project, clip, times, makeClipId) {
  if (!clip || clip.type === "audio") throw new TypeError("Select a video, image or text clip first.");
  const track = (project?.timeline?.tracks ?? []).find((item) => item.track === clip.track);
  if (track && layerMix(track).locked) throw new RangeError("The selected clip's layer is locked.");
  const timing = clipTiming(clip);
  const cuts = times.filter((time) => time > timing.start + MIN_CLIP_SECONDS && time < timing.end - MIN_CLIP_SECONDS);
  if (!cuts.length) throw new RangeError("No usable beats fall inside the selected clip.");
  const commands = [];
  let piece = clip;
  for (const time of cuts) {
    const pieceTiming = clipTiming(piece);
    if (!(time > pieceTiming.start + MIN_CLIP_SECONDS && time < pieceTiming.end - MIN_CLIP_SECONDS)) continue;
    const split = splitCommand(project, piece, time, makeClipId());
    commands.push(...split.commands);
    piece = split.commands[1].clip;
  }
  if (!commands.length) throw new RangeError("No split points were usable.");
  return { type: "compound", commands };
}

// Donor onBeatAutoMontage: one selected image/video per beat on the target
// layer; slots that would overlap an existing clip are skipped.
export function montageCommand(project, items, times, { track: trackNumber, clipLength = DEFAULT_MONTAGE_SECONDS, limit = DEFAULT_BEAT_LIMIT, durations = new Map(), makeClipId }) {
  const visuals = Array.from(items ?? []).filter((item) => ["image", "video"].includes(mediaClipType(item)));
  if (!visuals.length) throw new TypeError("Select image or video media first.");
  if (!times.length) throw new RangeError("No beat markers are available for a montage.");
  const track = (project?.timeline?.tracks ?? []).find((item) => item.track === trackNumber);
  if (!track || track.type !== "video") throw new TypeError("Choose a video layer for the montage.");
  if (layerMix(track).locked) throw new RangeError("That layer is locked.");
  const length = clamp(finite(clipLength, DEFAULT_MONTAGE_SECONDS), MIN_CLIP_SECONDS, 30);
  const count = Math.min(visuals.length, times.length, clamp(Math.round(finite(limit, DEFAULT_BEAT_LIMIT)), 1, 500));
  const taken = (project.timeline.clips ?? []).filter((clip) => clip.track === trackNumber)
    .map((clip) => clipTiming(clip));
  const commands = [];
  let skipped = 0;
  for (let index = 0; index < count; index += 1) {
    const item = visuals[index];
    const start = times[index];
    const next = times[index + 1];
    const slot = Number.isFinite(next) && next > start + MIN_CLIP_SECONDS ? Math.min(length, next - start) : length;
    const type = mediaClipType(item);
    const source = type === "video" ? placementDuration(item, durations) : null;
    if (type === "video" && source === null) throw new TypeError(`The length of ${item.display_name || item.media_id} is not known yet.`);
    if (type === "video" && source < MIN_CLIP_SECONDS) throw new RangeError("That video is shorter than the minimum clip length.");
    const duration = type === "video" ? Math.min(source, round(Math.max(MIN_CLIP_SECONDS, slot))) : round(Math.max(MIN_CLIP_SECONDS, slot));
    const end = start + duration;
    if (start < 0 || !Number.isFinite(start) || end > 86400) throw new RangeError("Montage clips must fit within the 24-hour timeline.");
    if (taken.some((span) => Math.max(start, span.start) < Math.min(end, span.end) - 1e-6)) { skipped += 1; continue; }
    taken.push({ start, end });
    const clip = { id: makeClipId(), type, track: trackNumber, media_id: item.media_id, timeline_start: round(start), in_time: 0 };
    if (type === "image") clip.duration = duration; else clip.out_time = duration;
    commands.push({ type: "add_clip", clip });
  }
  if (!commands.length) throw new RangeError(skipped ? "No open beat slots on that layer." : "No montage clips were added.");
  return { command: commands.length === 1 ? commands[0] : { type: "compound", commands }, placed: commands.length, skipped };
}

function node(tag, className = "", text = null) {
  const value = document.createElement(tag);
  if (className) value.className = className;
  if (text !== null) value.textContent = text;
  return value;
}

// Donor beat panel "Auto edit" row. Settings live in `state` so they survive
// redraws; results are reported in the panel's status line.
export function createBeatToolsPanel({
  project, projectKey = "current", state, busy = false, playhead = 0, selectedClip = null, visualMediaCount = 0,
  makeClipId, onSeek, onEdit, onMontage, projectVersion = "", onLoadBeats = null, onSourceChange = null
}) {
  if (state.projectKey !== projectKey) {
    Object.assign(state, { projectKey, grid: beatGridFromProject(project), filter: "all", division: "beat", phase: 0, minStrength: 0,
      limit: DEFAULT_BEAT_LIMIT, clipLength: DEFAULT_MONTAGE_SECONDS, track: null, status: null, sourceId: "", verified: null });
  }
  const sources = (Array.isArray(project.timeline.beat_sources) ? project.timeline.beat_sources : [])
    .filter((source) => source && typeof source === "object" && ["audio_clip", "audio_track"].includes(source.mode));
  if (state.sourceId && !sources.some((source) => source.id === state.sourceId)) { state.sourceId = ""; state.verified = null; }
  const analyzed = Boolean(state.sourceId);
  const verified = analyzed && state.verified?.version === projectVersion && state.verified?.source_id === state.sourceId;
  const ready = !analyzed || verified;
  const layers = visualLayers(project);
  if (!layers.some((item) => item.track === state.track)) state.track = layers[0]?.track ?? null;
  const root = node("details", "vme-beat-tools");
  root.open = state.open === true;
  root.addEventListener("toggle", () => { if (root.isConnected) state.open = root.open; });
  root.append(node("summary", "", "Beat tools"));
  root.append(node("p", "creator-field-help",
    "Cut, snap, split and montage using a BPM grid or an analyzed audio source. Analyzed beats follow the audio clip's trim, timeline position and beat offset. Strength runs from 0 to 1; positive timing shifts place cuts later."));
  const status = node("p", "vme-beat-tools-status");
  status.setAttribute("role", "status");
  const report = (kind, text) => {
    state.status = text ? { kind, text } : null;
    status.textContent = text || "";
    status.dataset.kind = kind || "";
  };
  report(state.status?.kind, state.status?.text);
  if (analyzed && !verified) report("warn", busy ? "Verifying analyzed beats..." : "Load beats for the current project revision.");
  else if (verified && !state.status?.text) report("ok", `${state.verified.events.length} verified beats loaded.`);
  const field = (label, control) => {
    const wrap = node("label", "vme-text-field");
    wrap.append(node("span", "", label), control);
    return wrap;
  };
  const number = (value, attributes, update) => {
    const control = node("input", "creator-input");
    control.type = "number";
    for (const [name, attribute] of Object.entries(attributes)) control.setAttribute(name, attribute);
    control.value = String(value);
    control.disabled = busy;
    // Store a bounded value and show what was stored.
    control.addEventListener("change", () => { control.value = String(update(Number(control.value))); });
    return control;
  };
  const choice = (options, value, update) => {
    const control = node("select", "creator-input");
    for (const [key, label] of options) {
      const option = node("option", "", label);
      option.value = String(key);
      option.selected = String(key) === String(value);
      control.append(option);
    }
    control.disabled = busy;
    control.addEventListener("change", () => update(control.value));
    return control;
  };
  const gridSetter = (key) => (value) => {
    if (Number.isFinite(value)) state.grid = normalizeBeatGrid({ ...state.grid, [key]: value });
    return state.grid[key];
  };
  const bounded = (key, minimum, maximum, integer = false) => (value) => {
    if (Number.isFinite(value)) state[key] = clamp(integer ? Math.round(value) : value, minimum, maximum);
    return state[key];
  };
  const sourceField = field("Beat source", choice([["", "BPM grid"], ...sources.map((source) =>
    [source.id, `${source.id} (${source.mode === "audio_track" ? "audio track" : "audio clip"})`])], state.sourceId,
    (value) => { state.sourceId = value; state.verified = null; state.status = null; onSourceChange?.(); }));
  const grid = node("div", "vme-text-grid");
  grid.append(
    field("BPM", number(state.grid.bpm, { min: "20", max: "320", step: "0.1" }, gridSetter("bpm"))),
    field("Offset (s)", number(state.grid.offset, { step: "0.01" }, gridSetter("offset"))),
    field("Beats per bar", number(state.grid.beats_per_bar, { min: "1", max: "32", step: "1" }, gridSetter("beats_per_bar"))),
    field("Beats", choice([["all", "All beats"], ["strong", "Strong beats"], ["downbeat", "Downbeats"]], state.filter,
      (value) => { state.filter = value; })),
    field("Every", choice([["beat", "Beat"], ["two_beats", "2 beats"], ["bar", "Bar"], ["half", "Half beat"]], state.division,
      (value) => { state.division = value; })),
    field("Min. strength", number(state.minStrength, { min: "0", max: "1", step: "0.05" }, bounded("minStrength", 0, 1))),
    field("Timing shift (s)", number(state.phase, { min: "-8", max: "8", step: "0.01" }, bounded("phase", -8, 8))),
    field("Limit", number(state.limit, { min: "1", max: "500", step: "1" }, bounded("limit", 1, 500, true))),
    field("Montage clip (s)", number(state.clipLength, { min: "0.05", max: "30", step: "0.05" }, bounded("clipLength", 0.05, 30))),
    field("Layer", layers.length
      ? choice(layers.map((item) => [item.track, `${item.track} · ${item.name || item.type}`]), state.track,
        (value) => { state.track = Number(value); })
      : choice([["", "No visual layers"]], "", () => {}))
  );
  for (const field of [...grid.children].slice(0, 3)) {
    if (analyzed) field.querySelector("input").disabled = true;
  }
  const settings = () => {
    if (!ready) throw new TypeError("Load verified beats for this project revision first.");
    return { grid: state.grid, filter: state.filter, division: state.division, limit: state.limit,
      clipLength: state.clipLength, minStrength: state.minStrength, phase: state.phase, events: analyzed ? state.verified.events : null };
  };
  const actions = node("div", "creator-actions");
  const action = (label, title, enabled, run) => {
    const control = node("button", "button secondary", label);
    control.type = "button";
    control.title = title;
    control.disabled = busy || !enabled;
    control.addEventListener("click", () => {
      try { run(); } catch (error) { report("error", error.message || String(error)); }
    });
    actions.append(control);
  };
  if (analyzed) action("Load beats", "Verify the saved audio analysis for this project revision", Boolean(onLoadBeats),
    () => { state.status = null; onLoadBeats(state.sourceId); });
  const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
  action("Suggest cuts", "Move the playhead to the next beat cut", ready, () => {
    const times = beatToolTimes(project, settings());
    if (!times.length) { report("warn", "No beat cut points found."); return; }
    const next = nextCut(times, playhead);
    report("ok", `${plural(times.length, "cut")}, next ${next.toFixed(2)}s`);
    onSeek(next);
  });
  action("Snap clip starts", "Move each clip on the layer to its nearest beat", ready && layers.length > 0, () => {
    const command = snapStartsCommand(project, state.track, beatToolTimes(project, settings()));
    if (!command) { report("warn", "Clip starts already match beats."); return; }
    const count = command.type === "compound" ? command.commands.length : 1;
    report(null, "");
    onEdit(command, "Snap clips to beats", () => report("ok", `Snapped ${plural(count, "clip")}.`));
  });
  action("Split on beats", "Cut the selected clip at every beat inside it",
    Boolean(ready && selectedClip && selectedClip.type !== "audio"), () => {
      const command = splitAtBeatsCommand(project, selectedClip, beatToolTimes(project, settings()), makeClipId);
      const pieces = command.commands.filter((item) => item.type === "add_clip").length + 1;
      report(null, "");
      onEdit(command, "Split clip on beats", () => report("ok", `Split into ${pieces} pieces.`));
    });
  action("Beat montage", "Place the selected image/video media one per beat on the layer",
    ready && layers.some((item) => item.type === "video") && visualMediaCount > 0, () => {
      const track = layers.find((item) => item.track === state.track);
      if (!track || track.type !== "video") throw new TypeError("Choose a video layer for the montage.");
      report(null, "");
      onMontage({ ...settings(), track: state.track }, ({ placed, skipped }) =>
        report("ok", `Placed ${plural(placed, "clip")}${skipped ? `, ${skipped} skipped` : ""}.`));
    });
  root.append(sourceField, grid, actions, status);
  return root;
}
