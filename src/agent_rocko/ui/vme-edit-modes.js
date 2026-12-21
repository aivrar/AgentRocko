// Video Editor timeline edit modes: the donor's Overwrite / Insert / Free
// (timeline.js editMode, resolveInsertStart, resolveFreeStart,
// rippleInsertOnTrack, applyTrackOverwrite). A move becomes one compound
// command: the move itself plus the edits it causes on the destination layer,
// so undo restores everything in one step. Carving reuses AR's split and trim
// commands, so keyframes, fades and the transition guard behave exactly as a
// manual split or trim would.

import { MIN_CLIP_SECONDS, clipTiming, splitCommand, trimCommand } from "./vme-timeline-edits.js";

export const EDIT_MODES = Object.freeze([["overwrite", "Overwrite"], ["insert", "Insert"], ["free", "Free"]]);
export const DEFAULT_EDIT_MODE = "overwrite";
const EPS = 1e-6;
const round = (value) => Math.round(value * 1000) / 1000;

export function normalizeEditMode(mode) {
  return EDIT_MODES.some(([key]) => key === mode) ? mode : DEFAULT_EDIT_MODE;
}

// Donor resolveFreeStart: the earliest start at or after `start` where
// `duration` fits between the layer's clips.
export function freeStart(spans, start, duration) {
  let cursor = Math.max(0, start);
  for (const span of [...spans].sort((a, b) => a.start - b.start)) {
    if (span.end <= cursor + 1e-9) continue;
    if (span.start >= cursor + duration - 1e-9) break;
    cursor = span.end;
  }
  return cursor;
}

// Donor resolveInsertStart: landing inside a clip moves to that clip's end.
export function insertStart(spans, start) {
  let value = start;
  for (const span of [...spans].sort((a, b) => a.start - b.start)) if (span.start < value - EPS && span.end > value + EPS) value = span.end;
  return value;
}

// Donor applyTrackOverwrite for one overlapped clip: keep the parts outside
// [cutStart, cutEnd); a part shorter than the minimum clip length is dropped.
function carve(project, clip, cutStart, cutEnd, makeClipId) {
  const timing = clipTiming(clip);
  const leftOk = cutStart - timing.start >= MIN_CLIP_SECONDS - 1e-9;
  const rightOk = timing.end - cutEnd >= MIN_CLIP_SECONDS - 1e-9;
  if (leftOk && rightOk) {
    const split = splitCommand(project, clip, cutStart, makeClipId());
    const middle = split.commands[1].clip;
    return [...split.commands, trimCommand(middle, "start", cutEnd)].filter(Boolean);
  }
  if (leftOk) return [trimCommand(clip, "end", cutStart)].filter(Boolean);
  if (rightOk) return [trimCommand(clip, "start", cutEnd)].filter(Boolean);
  return [{ type: "remove_clip", clip_id: clip.id }];
}

// Donor rippleInsertOnTrack: clips on the layer at or after `from` shift right.
export function rippleCommands(project, track, from, shift, excludeIds = []) {
  const excluded = new Set(excludeIds);
  return (project?.timeline?.clips ?? [])
    .filter((item) => item.track === track && !excluded.has(item.id) && clipTiming(item).start >= from - EPS)
    .sort((a, b) => clipTiming(a).start - clipTiming(b).start)
    .map((item) => ({ type: "move_clip", clip_id: item.id, timeline_start: round(clipTiming(item).start + shift), track }));
}

// Donor applyTrackOverwrite over a range: carve every clip on the layer that
// overlaps [cutStart, cutEnd).
export function overwriteCommands(project, track, cutStart, cutEnd, makeClipId, excludeIds = []) {
  const excluded = new Set(excludeIds);
  return (project?.timeline?.clips ?? [])
    .filter((item) => item.track === track && !excluded.has(item.id))
    .sort((a, b) => clipTiming(a).start - clipTiming(b).start)
    .filter((item) => Math.min(clipTiming(item).end, cutEnd) - Math.max(clipTiming(item).start, cutStart) > EPS)
    .flatMap((item) => carve(project, item, cutStart, cutEnd, makeClipId));
}

// Move `clip` to (start, track) under `mode`. Returns one command (a plain
// move when the mode changes nothing else).
export function editModeMoveCommand(project, clip, start, track, mode, makeClipId) {
  return editModeGroupMoveCommand(project, clip, [clip.id], start, track, mode, makeClipId);
}

// Move a selection by one time/track offset. Free reserves each layer's group
// span; Insert opens that span; Overwrite cuts only the occupied intervals so
// unselected clips in gaps survive. All edits remain one undo transaction.
export function editModeGroupMoveCommand(project, anchor, clipIds, start, track, mode, makeClipId) {
  const wanted = new Set(clipIds);
  if (!wanted.has(anchor.id)) wanted.clear();
  wanted.add(anchor.id);
  const clips = project.timeline.clips.filter((clip) => wanted.has(clip.id));
  const layers = new Map(project.timeline.tracks.map((layer) => [layer.track, layer]));
  const trackDelta = track - anchor.track;
  const origin = clipTiming(anchor).start;
  let delta = Math.max(Number(start) - origin, -Math.min(...clips.map((clip) => clipTiming(clip).start)));
  if (!Number.isFinite(delta) || !Number.isInteger(trackDelta)) throw new TypeError("Choose a valid drop position.");
  const groups = new Map();
  for (const clip of clips) {
    const target = layers.get(clip.track + trackDelta);
    if (layers.get(clip.track)?.locked || target?.locked) throw new TypeError("Unlock every affected layer before moving the selection.");
    const kind = clip.type === "image" ? "video" : clip.type;
    if (!target || target.type !== kind) throw new TypeError("Each selected clip needs a matching destination layer.");
    if (!groups.has(target.track)) groups.set(target.track, []);
    groups.get(target.track).push(clipTiming(clip));
  }
  if (trackDelta === 0 && Math.abs(delta) < EPS) return null;
  const selected = normalizeEditMode(mode);
  const destinations = [...groups].map(([number, spans]) => ({ number, spans,
    start: Math.min(...spans.map((span) => span.start)), end: Math.max(...spans.map((span) => span.end)),
    others: project.timeline.clips.filter((clip) => clip.track === number && !wanted.has(clip.id)) }));
  // Each advance clears at least one destination boundary. Recheck earlier
  // layers after a later layer advances the whole selection, with a finite cap.
  const limit = destinations.reduce((count, group) => count + group.others.length, 1);
  if (selected !== "overwrite") {
    for (let pass = 0; pass <= limit; pass += 1) {
      const previous = delta;
      for (const group of destinations) {
        const spans = group.others.map(clipTiming);
        const at = group.start + delta;
        const resolved = selected === "free" ? freeStart(spans, at, group.end - group.start) : insertStart(spans, at);
        delta = Math.max(delta, resolved - group.start);
      }
      if (Math.abs(delta - previous) < EPS) break;
      if (pass === limit) throw new RangeError("No room for the selection at that position.");
    }
  }
  delta = round(delta);
  if (clips.some((clip) => clipTiming(clip).end + delta > 86400 + EPS)) {
    throw new RangeError("The timeline cannot be longer than 24 hours.");
  }
  if (selected === "insert") {
    for (const group of destinations) {
      const from = group.start + delta;
      const shift = group.end - group.start;
      if (group.others.some((item) => {
        const timing = clipTiming(item);
        return timing.start >= from - EPS && (
          timing.end + shift > 86400 + EPS
          || round(timing.start + shift) + (timing.end - timing.start) > 86400 + EPS
        );
      })) {
        throw new RangeError("The timeline cannot be longer than 24 hours.");
      }
    }
  }
  const commands = clips.map((clip) => ({ type: "move_clip", clip_id: clip.id,
    timeline_start: round(clipTiming(clip).start + delta), track: clip.track + trackDelta }));
  for (const group of destinations) {
    if (selected === "insert") {
      commands.push(...rippleCommands(project, group.number, group.start + delta, group.end - group.start, [...wanted]));
    } else if (selected === "overwrite") {
      const ranges = [];
      for (const span of [...group.spans].sort((a, b) => a.start - b.start)) {
        const cut = { start: round(span.start + delta), end: round(span.end + delta) };
        const last = ranges.at(-1);
        if (last && cut.start <= last.end + EPS) last.end = Math.max(last.end, cut.end);
        else ranges.push(cut);
      }
      // Right to left: after a split only the original (left) piece can meet
      // the next cut. This avoids carving stale originals or new right pieces.
      for (const original of group.others) {
        let remaining = original;
        for (const cut of [...ranges].reverse()) {
          const timing = clipTiming(remaining);
          if (Math.min(timing.end, cut.end) - Math.max(timing.start, cut.start) <= EPS) continue;
          const edits = carve(project, remaining, cut.start, cut.end, makeClipId);
          commands.push(...edits);
          if (edits.some((edit) => edit.type === "remove_clip" && edit.clip_id === remaining.id)) break;
          for (const edit of edits) {
            if (edit.type !== "update_clip" || edit.clip_id !== remaining.id) continue;
            // Mirror the service: the patch applies and remove_fields (e.g. a split's
            // outro) disappear, so later cuts do not copy stale fields into new pieces.
            remaining = { ...remaining, ...edit.patch };
            for (const field of edit.remove_fields ?? []) delete remaining[field];
          }
        }
      }
    }
  }
  return commands.length === 1 ? commands[0] : { type: "compound", commands };
}

// Donor multi-clip selection. Ctrl-click toggles one clip (the focused clip
// joins the selection); Shift-click selects every clip on the focused clip's
// layer between the two.
export function toggleSelection(selection, focusedId, clipId) {
  const next = new Set(selection.size ? selection : [focusedId]);
  if (next.has(clipId) && clipId !== focusedId) next.delete(clipId);
  else next.add(clipId);
  return next;
}

export function rangeSelection(project, focusedId, clipId) {
  const clips = project?.timeline?.clips ?? [];
  const focused = clips.find((item) => item.id === focusedId);
  const target = clips.find((item) => item.id === clipId);
  if (!focused || !target || focused.track !== target.track) return new Set([focusedId, clipId].filter(Boolean));
  const [low, high] = [clipTiming(focused).start, clipTiming(target).start].sort((a, b) => a - b);
  return new Set(clips.filter((item) => item.track === focused.track &&
    clipTiming(item).start >= low - EPS && clipTiming(item).start <= high + EPS).map((item) => item.id));
}

// Delete several clips as one step; clips on locked layers stay. The service
// records each removed clip's index so undo restores compositing order exactly.
export function deleteClipsCommand(project, clipIds, lockedTracks = new Set()) {
  const wanted = new Set(clipIds);
  const clips = (project?.timeline?.clips ?? []).filter((item) => wanted.has(item.id) && !lockedTracks.has(item.track));
  if (!clips.length) return null;
  const commands = clips.reverse().map((item) => ({ type: "remove_clip", clip_id: item.id }));
  return commands.length === 1 ? commands[0] : { type: "compound", commands };
}
