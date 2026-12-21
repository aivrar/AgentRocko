// Video Editor media placement: the donor's "send selected media to the
// timeline" (media-library multi-select, drop from library). Placement follows
// the donor rules: each item goes to the first unlocked layer of its kind (a
// new layer when none is free), appended after the timeline end unless a start
// is given, and items for the same layer are laid end to end. At a given time
// the timeline edit mode applies like the donor's insertFromLibrary: Free takes
// the next gap that fits, Insert ripples later clips right, Overwrite carves
// what the new clips cover.

import { addLayerCommand, layerMix, orderedLayers } from "./vme-layers.js";
import { freeStart, insertStart, overwriteCommands, rippleCommands } from "./vme-edit-modes.js";

export { freeStart };

export const DEFAULT_IMAGE_SECONDS = 4;
export const MAX_PLACEMENT_ITEMS = 200;
export const MEDIA_DRAG_TYPE = "application/x-agent-rocko-vme-media";
const MAX_SECONDS = 86400;

const round = (value) => Math.round(value * 1000) / 1000;

export function mediaClipType(item) {
  const family = String(item?.media_type ?? "").split("/", 1)[0].trim().toLowerCase();
  return ["video", "image", "audio"].includes(family) ? family : null;
}

function layerTypeFor(clipType) {
  return clipType === "audio" ? "audio" : "video";
}

function clipSpan(clip) {
  const start = Number(clip.timeline_start ?? clip.start_at ?? 0) || 0;
  const hasOut = typeof clip.out_time === "number" && Number.isFinite(clip.out_time);
  const duration = hasOut
    ? Math.max(0, clip.out_time - (Number(clip.in_time ?? clip.start ?? 0) || 0))
    : Math.max(0, Number(clip.duration) || 0);
  return { start, end: start + duration };
}

export function timelineEnd(project) {
  return (project?.timeline?.clips ?? []).reduce((end, clip) => Math.max(end, clipSpan(clip).end), 0);
}

// Seconds each item occupies. Audio/video need their probed source length;
// images take the donor's default still duration.
export function placementDuration(item, durations) {
  const type = mediaClipType(item);
  if (type === "image") return DEFAULT_IMAGE_SECONDS;
  const known = Number(durations?.get?.(item.artifact_id ?? item.media_id));
  return Number.isFinite(known) && known > 0 ? known : null;
}

export function mediaPlacementCommand(project, items, { durations = new Map(), start = null, track = null, mode = "free", makeClipId }) {
  const list = Array.from(items ?? []);
  if (!list.length) throw new TypeError("Select media to add to the timeline.");
  if (list.length > MAX_PLACEMENT_ITEMS) throw new RangeError(`Add at most ${MAX_PLACEMENT_ITEMS} items at once.`);
  const rawRequested = start === null || start === undefined ? null : Number(start);
  if (rawRequested !== null && !Number.isFinite(rawRequested)) throw new TypeError("Placement time must be a number.");
  const requested = rawRequested === null ? null : Math.max(0, rawRequested);
  const commands = [];
  const layers = orderedLayers(project).map((item) => ({ ...item }));
  const created = new Map();
  const spans = new Map();
  const cursors = new Map();
  const end = timelineEnd(project);
  const groups = new Map();
  const existingCounts = new Map();
  const spansFor = (number) => {
    if (!spans.has(number)) {
      spans.set(number, (project?.timeline?.clips ?? []).filter((clip) => clip.track === number).map(clipSpan));
      existingCounts.set(number, spans.get(number).length);
    }
    return spans.get(number);
  };
  const targetLayer = (clipType) => {
    const kind = layerTypeFor(clipType);
    const chosen = layers.find((item) => item.track === track);
    if (chosen && chosen.type === kind && !layerMix(chosen).locked) return chosen.track;
    const open = layers.find((item) => item.type === kind && !layerMix(item).locked);
    if (open) return open.track;
    if (!created.has(kind)) {
      const command = addLayerCommand({ timeline: { tracks: layers } }, kind);
      commands.push(command);
      layers.push(command.track);
      created.set(kind, command.track.track);
    }
    return created.get(kind);
  };
  const clips = list.map((item) => {
    const type = mediaClipType(item);
    if (!type) throw new TypeError(`${item?.display_name || item?.media_id || "This item"} cannot go on the timeline.`);
    const duration = placementDuration(item, durations);
    if (duration === null) throw new TypeError(`The length of ${item.display_name || item.media_id} is not known yet.`);
    const number = targetLayer(type);
    const layerSpans = spansFor(number);
    const existing = layerSpans.slice(0, existingCounts.get(number) ?? 0);
    const base = cursors.has(number)
      ? cursors.get(number)
      : requested === null ? Math.max(end, layerSpans.reduce((value, span) => Math.max(value, span.end), 0))
        : mode === "insert" ? insertStart(existing, requested) : requested;
    const at = round(requested === null || mode === "free" ? freeStart(layerSpans, base, duration) : base);
    if (!groups.has(number)) groups.set(number, { start: at, end: at });
    groups.get(number).end = at + duration;
    if (at + duration > MAX_SECONDS) throw new RangeError("The timeline cannot be longer than 24 hours.");
    layerSpans.push({ start: at, end: at + duration });
    cursors.set(number, at + duration);
    const clip = { id: makeClipId(), type, track: number, media_id: item.media_id, timeline_start: at, in_time: 0 };
    if (type === "image") clip.duration = round(duration);
    else clip.out_time = round(duration);
    return { type: "add_clip", clip };
  });
  // At a given time, Insert and Overwrite edit the existing clips each group covers.
  if (requested !== null && mode !== "free") {
    for (const [number, group] of groups) {
      if (mode === "insert") {
        const shift = group.end - group.start;
        const existing = spansFor(number).slice(0, existingCounts.get(number) ?? 0);
        for (const span of existing) {
          if (span.start < group.start - 1e-6) continue;
          const shiftedEnd = span.end + shift;
          const roundedEnd = round(span.start + shift) + (span.end - span.start);
          if (shiftedEnd > MAX_SECONDS + 1e-6 || roundedEnd > MAX_SECONDS + 1e-6) {
            throw new RangeError("The timeline cannot be longer than 24 hours.");
          }
        }
        commands.push(...rippleCommands(project, number, group.start, shift));
      } else {
        commands.push(...overwriteCommands(project, number, group.start, group.end, makeClipId));
      }
    }
  }
  commands.push(...clips);
  return commands.length === 1 ? commands[0] : { type: "compound", commands };
}

export function placedClipIds(command) {
  const commands = command?.type === "compound" ? command.commands : [command];
  return commands.filter((item) => item?.type === "add_clip").map((item) => item.clip.id);
}

// Read an audio/video source length from its metadata only.
export function probeMediaDuration(source, type, { timeoutMs = 15000, signal = null } = {}) {
  return new Promise((resolve, reject) => {
    const media = document.createElement(type === "audio" ? "audio" : "video");
    let timer = null;
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      media.removeEventListener("loadedmetadata", metadata);
      media.removeEventListener("error", failed);
      signal?.removeEventListener?.("abort", aborted);
      media.removeAttribute("src");
      media.load();
      if (error) reject(error); else resolve(value);
    };
    const aborted = () => finish(new DOMException("Media probe cancelled.", "AbortError"));
    if (signal?.aborted) { reject(new DOMException("Media probe cancelled.", "AbortError")); return; }
    signal?.addEventListener?.("abort", aborted, { once: true });
    timer = setTimeout(() => finish(new Error("Media length could not be read in time.")), timeoutMs);
    media.preload = "metadata";
    media.muted = true;
    const metadata = () => {
      const value = media.duration;
      if (Number.isFinite(value) && value > 0) finish(null, value);
      else finish(new Error("Media has no readable length."));
    };
    const failed = () => finish(new Error("Media could not be read."));
    media.addEventListener("loadedmetadata", metadata, { once: true });
    media.addEventListener("error", failed, { once: true });
    media.src = source;
  });
}
