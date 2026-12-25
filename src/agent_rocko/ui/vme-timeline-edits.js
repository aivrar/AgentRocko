"use strict";

// Direct NLE edits (trim, split, delete, nudge) expressed as exact VME timeline
// commands, plus an undo/redo history built only from server-issued inverses.
// Semantics follow the donor editor: an edge trim moves one boundary without
// rippling neighbours, and a split keeps both halves on the same source.

export const MIN_CLIP_SECONDS = 0.04;
export const MAX_HISTORY = 100;
const MAX_SECONDS = 86_400;

function finite(value, fallback) {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function round(value) {
  return Math.round(value * 1_000_000) / 1_000_000;
}

function requireClip(clip) {
  if (!clip || typeof clip !== "object" || typeof clip.id !== "string" || !clip.id) {
    throw new TypeError("A timeline clip with an identity is required.");
  }
  return clip;
}

// start: timeline position; inTime: source in-point; outTime: source out-point
// or null when the clip is sized by `duration` (images, text, generated clips).
export function clipTiming(clip) {
  requireClip(clip);
  const start = Math.max(0, finite(clip.timeline_start ?? clip.start_at, 0));
  const inTime = Math.max(0, finite(clip.in_time ?? clip.start, 0));
  const hasOut = typeof clip.out_time === "number" && Number.isFinite(clip.out_time);
  const outTime = hasOut ? clip.out_time : null;
  const duration = hasOut ? Math.max(0, outTime - inTime) : Math.max(0, finite(clip.duration, 0));
  return { start, inTime, outTime, duration, end: start + duration };
}

function durationPatch(timing, inTime, duration) {
  return timing.outTime === null
    ? { duration: round(duration) }
    : { out_time: round(inTime + duration) };
}

function sliceVolumeKeyframes(points, shift, newDuration) {
  if (!Array.isArray(points)) return null;
  if (!points.length) return [];
  const epsilon = 0.001;
  const start = shift;
  const end = shift + newDuration;
  const out = [];
  let hadAtOrBeforeStart = false;
  let hadAtOrAfterEnd = false;
  for (const point of points) {
    if (typeof point?.value !== "number") continue;
    const t = finite(point.time, 0);
    if (t <= start + epsilon) {
      hadAtOrBeforeStart = true;
    } else if (t >= end - epsilon) {
      hadAtOrAfterEnd = true;
    } else {
      out.push({ ...point, time: round(t - start) });
    }
  }
  if (hadAtOrBeforeStart) {
    const startVal = keyframeValueAt(points, start);
    if (startVal !== null) out.unshift({ time: 0, value: round(startVal) });
  }
  if (hadAtOrAfterEnd) {
    const endVal = keyframeValueAt(points, end);
    if (endVal !== null) out.push({ time: round(newDuration), value: round(endVal) });
  }
  out.sort((a, b) => a.time - b.time);
  return out;
}

// Move one edge to `time` (timeline seconds). `sourceDuration` bounds outward
// trims into real source media when it is known.
export function trimCommand(clip, edge, time, { sourceDuration = null } = {}) {
  const timing = clipTiming(clip);
  const target = finite(time, NaN);
  if (!Number.isFinite(target)) throw new TypeError("Trim position must be a number.");
  const source = finite(sourceDuration, null);
  const volKey = Array.isArray(clip.volume_keyframes)
    ? "volume_keyframes"
    : Array.isArray(clip.volumeKeyframes)
      ? "volumeKeyframes"
      : null;
  if (edge === "start") {
    // The start cannot pass the source beginning or leave less than the minimum.
    const earliest = Math.max(0, timing.start - timing.inTime);
    if (earliest > timing.end - MIN_CLIP_SECONDS + 1e-9) return null;
    const start = Math.min(timing.end - MIN_CLIP_SECONDS, Math.max(earliest, target));
    const delta = start - timing.start;
    const inTime = timing.inTime + delta;
    const duration = timing.end - start;
    if (Math.abs(delta) < 1e-9) return null;
    const patch = {
      timeline_start: round(start),
      in_time: round(inTime),
      ...durationPatch(timing, inTime, duration)
    };
    if (volKey) patch[volKey] = sliceVolumeKeyframes(clip[volKey], delta, duration);
    return { type: "update_clip", clip_id: clip.id, patch };
  }
  if (edge === "end") {
    let maxEnd = MAX_SECONDS;
    if (source !== null && timing.outTime !== null) maxEnd = Math.min(maxEnd, timing.start + (source - timing.inTime));
    if (maxEnd < timing.start + MIN_CLIP_SECONDS - 1e-9) return null;
    const end = Math.max(timing.start + MIN_CLIP_SECONDS, Math.min(maxEnd, target));
    const duration = end - timing.start;
    if (Math.abs(duration - timing.duration) < 1e-9) return null;
    const patch = durationPatch(timing, timing.inTime, duration);
    if (volKey) patch[volKey] = sliceVolumeKeyframes(clip[volKey], 0, duration);
    return { type: "update_clip", clip_id: clip.id, patch };
  }
  throw new TypeError("Trim edge must be start or end.");
}

function transitionsTouching(project, clipId) {
  const timeline = project?.timeline ?? {};
  return [...(timeline.transitions ?? []), ...(timeline.transition_pairs ?? [])]
    .filter((item) => item?.from_clip_id === clipId || item?.to_clip_id === clipId);
}

const EASINGS = new Set(["hold", "linear", "ease_in", "ease_out", "ease_in_out"]);

// Mirrors vme_core.bridge_anim._eased_progress: easing belongs to the
// segment's starting point.
function easedProgress(progress, easing) {
  const p = Math.max(0, Math.min(1, progress));
  const name = String(easing ?? "linear").trim().toLowerCase();
  switch (EASINGS.has(name) ? name : "linear") {
    case "hold": return 0;
    case "ease_in": return p * p;
    case "ease_out": return 1 - (1 - p) * (1 - p);
    case "ease_in_out": return p * p * (3 - 2 * p);
    default: return p;
  }
}

// Value of a clip-local keyframe curve at `time`, evaluated exactly as the
// renderer's bridge_anim.evaluate_keyframe_points does.
export function keyframeValueAt(points, time) {
  const sorted = [];
  for (const point of points.filter((point) => typeof point?.value === "number")
    .map((point) => ({ time: finite(point.time, 0), value: point.value, ease: point.ease ?? point.easing }))
    .sort((a, b) => a.time - b.time)) {
    // normalize_keyframe_points keeps the later of two points within 1 ms.
    if (sorted.length && Math.abs(sorted.at(-1).time - point.time) <= 0.001) sorted[sorted.length - 1] = point;
    else sorted.push(point);
  }
  if (!sorted.length) return null;
  if (time <= sorted[0].time) return sorted[0].value;
  const last = sorted.at(-1);
  if (time >= last.time) return last.value;
  for (let index = 0; index < sorted.length - 1; index += 1) {
    const a = sorted[index];
    const b = sorted[index + 1];
    if (time <= b.time) {
      if (b.time <= a.time + 0.001) return b.value;
      return a.value + (b.value - a.value) * easedProgress((time - a.time) / (b.time - a.time), a.ease);
    }
  }
  return last.value;
}

// Keyframe times are clip-local.  Like the donor, both halves receive a
// boundary point at the cut so the animation continues without a jump.
function splitKeyframes(groups, cut) {
  const epsilon = 0.001;
  const left = [];
  const right = [];
  for (const group of Array.isArray(groups) ? groups : []) {
    const points = Array.isArray(group?.points) ? group.points : [];
    const boundary = keyframeValueAt(points, cut);
    const before = points.filter((point) => finite(point?.time, 0) < cut - epsilon);
    const after = points.filter((point) => finite(point?.time, 0) > cut + epsilon)
      .map((point) => ({ ...point, time: round(finite(point.time, 0) - cut) }));
    if (boundary !== null) {
      const prior = points
        .filter((point) => typeof point?.value === "number" && finite(point.time, 0) <= cut + epsilon)
        .sort((a, b) => finite(a.time, 0) - finite(b.time, 0))
        .at(-1);
      const rightEase = prior?.ease ?? prior?.easing ?? "linear";
      before.push({ time: round(cut), value: boundary, ease: "linear" });
      after.unshift({ time: 0, value: boundary, ease: rightEase });
    }
    if (before.length) left.push({ ...group, points: before });
    if (after.length) right.push({ ...group, points: after });
  }
  return { left, right };
}

// Split at `time` into two clips on the same source. One compound command, so
// the server returns one exact inverse that undoes both halves.
export function splitCommand(project, clip, time, newClipId) {
  const timing = clipTiming(clip);
  if (typeof newClipId !== "string" || !newClipId) throw new TypeError("A new clip identity is required.");
  const at = finite(time, NaN);
  if (!(at >= timing.start + MIN_CLIP_SECONDS - 1e-9 && at <= timing.end - MIN_CLIP_SECONDS + 1e-9)) {
    throw new RangeError("Place the playhead inside the clip to split it.");
  }
  if (transitionsTouching(project, clip.id).length) {
    throw new RangeError("Remove this clip's transitions before splitting it.");
  }
  const cut = at - timing.start;
  const rightIn = timing.inTime + cut;
  const leftPatch = durationPatch(timing, timing.inTime, cut);
  const { left: leftKeys, right: rightKeys } = splitKeyframes(clip.keyframes, cut);
  const right = {
    ...structuredClone(clip),
    id: newClipId,
    timeline_start: round(at),
    in_time: round(rightIn),
    ...(timing.outTime === null ? { duration: round(timing.duration - cut) } : { out_time: timing.outTime })
  };
  delete right.intro;
  const leftUpdate = { type: "update_clip", clip_id: clip.id, patch: leftPatch };
  if (Array.isArray(clip.keyframes)) {
    right.keyframes = rightKeys;
    leftUpdate.patch.keyframes = leftKeys;
  }
  const volKey = Array.isArray(clip.volume_keyframes)
    ? "volume_keyframes"
    : Array.isArray(clip.volumeKeyframes)
      ? "volumeKeyframes"
      : null;
  if (volKey) {
    leftUpdate.patch[volKey] = sliceVolumeKeyframes(clip[volKey], 0, cut);
    right[volKey] = sliceVolumeKeyframes(clip[volKey], cut, timing.duration - cut);
  }
  if (clip.outro !== undefined) leftUpdate.remove_fields = ["outro"];
  return { type: "compound", commands: [leftUpdate, { type: "add_clip", clip: right }] };
}

export function deleteCommand(clip) {
  return { type: "remove_clip", clip_id: requireClip(clip).id };
}

export function nudgeCommand(clip, seconds) {
  const timing = clipTiming(clip);
  const start = Math.max(0, Math.min(MAX_SECONDS, timing.start + finite(seconds, 0)));
  if (Math.abs(start - timing.start) < 1e-9) return null;
  return { type: "move_clip", clip_id: clip.id, timeline_start: round(start), track: clip.track };
}

// Undo/redo over applied commands.  Each entry keeps the exact inverse the
// server returned; undo applies it, and the undo's own receipt inverse becomes
// the redo command, so neither direction is reconstructed on the client.
export class TimelineEditHistory {
  constructor(limit = MAX_HISTORY) {
    this.limit = limit;
    this.undoStack = [];
    this.redoStack = [];
    this._inFlight = false;
    this._generation = 0;
  }

  record(label, inverse) {
    if (!inverse || typeof inverse !== "object") return;
    this._generation += 1;
    this.undoStack.push({ label, command: inverse });
    if (this.undoStack.length > this.limit) this.undoStack.shift();
    this.redoStack = [];
  }

  get canUndo() { return this.undoStack.length > 0; }
  get canRedo() { return this.redoStack.length > 0; }
  get undoLabel() { return this.undoStack.at(-1)?.label ?? null; }
  get redoLabel() { return this.redoStack.at(-1)?.label ?? null; }

  // `apply(command)` must resolve to the server receipt (with `inverse`).
  async undo(apply) {
    if (this._inFlight) return null;
    const entry = this.undoStack.at(-1);
    if (!entry) return null;
    const generation = this._generation;
    this._inFlight = true;
    try {
      const receipt = await apply(entry.command);
      const index = this.undoStack.lastIndexOf(entry);
      if (index !== -1) this.undoStack.splice(index, 1);
      if (this._generation === generation && receipt?.inverse) {
        this.redoStack.push({ label: entry.label, command: receipt.inverse });
      }
      return receipt;
    } finally {
      this._inFlight = false;
    }
  }

  async redo(apply) {
    if (this._inFlight) return null;
    const entry = this.redoStack.at(-1);
    if (!entry) return null;
    const generation = this._generation;
    this._inFlight = true;
    try {
      const receipt = await apply(entry.command);
      const index = this.redoStack.lastIndexOf(entry);
      if (index !== -1) this.redoStack.splice(index, 1);
      if (this._generation === generation && receipt?.inverse) {
        this.undoStack.push({ label: entry.label, command: receipt.inverse });
      }
      return receipt;
    } finally {
      this._inFlight = false;
    }
  }

  clear() {
    this._generation += 1;
    this.undoStack = [];
    this.redoStack = [];
  }
}

// SVG path (viewBox 0 0 100 100) for the part of a peaks array that a clip
// actually plays: source seconds [inTime, outTime] of a `duration`-long file.
// `peaks` are [min, max] pairs in -1..1 as returned by media.audio peaks.
export function waveformPath(peaks, duration, inTime, outTime) {
  if (!Array.isArray(peaks) || !peaks.length || !(duration > 0)) return null;
  const from = Math.max(0, Math.min(1, inTime / duration));
  const to = Math.max(from, Math.min(1, outTime / duration));
  const first = Math.floor(from * peaks.length);
  const last = Math.max(first + 1, Math.ceil(to * peaks.length));
  const window = peaks.slice(first, last);
  if (!window.length) return null;
  const x = (index) => round((index / Math.max(1, window.length - 1)) * 100);
  const y = (value) => round(50 - Math.max(-1, Math.min(1, value)) * 48);
  const upper = window.map(([, high], index) => `${index ? "L" : "M"}${x(index)} ${y(high)}`);
  const lower = window.map(([low], index) => `L${x(index)} ${y(low)}`).reverse();
  return `${upper.join(" ")} ${lower.join(" ")} Z`;
}

// Snap targets: timeline zero, the playhead, and every other clip's edges.
export function snapCandidates(clips, excludeClipId, playhead) {
  const points = [0];
  if (typeof playhead === "number" && Number.isFinite(playhead)) points.push(playhead);
  for (const clip of Array.isArray(clips) ? clips : []) {
    if (!clip || clip.id === excludeClipId) continue;
    const timing = clipTiming(clip);
    points.push(timing.start, timing.end);
  }
  return points;
}

// Nearest candidate within `tolerance` seconds, otherwise `time` unchanged.
export function snapTime(time, candidates, tolerance) {
  let best = time;
  let distance = tolerance;
  for (const candidate of candidates) {
    const gap = Math.abs(candidate - time);
    if (gap <= distance) {
      best = candidate;
      distance = gap;
    }
  }
  return best;
}

// Snap a moved clip by whichever of its edges lands closest to a target.
export function snapMoveStart(start, duration, candidates, tolerance) {
  const byStart = snapTime(start, candidates, tolerance);
  const byEnd = snapTime(start + duration, candidates, tolerance) - duration;
  const startGap = Math.abs(byStart - start);
  const endGap = Math.abs(byEnd - start);
  if (byStart !== start && (byEnd === start || startGap <= endGap)) return byStart;
  if (byEnd !== start) return Math.max(0, byEnd);
  return start;
}
