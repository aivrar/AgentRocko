// Video Editor layers: pure command builders for the donor layer controls
// (add, move up/down, duplicate below, delete, lock/mute/solo/collapse and
// settings). Every command is applied through vme.timeline with the server's
// exact inverse, so undo/redo covers layer changes like clip edits.

export const LAYER_TYPES = Object.freeze(["video", "audio", "text"]);
export const LAYER_BLEND_MODES = Object.freeze(["normal", "multiply", "screen", "overlay", "darken", "lighten"]);
export const LAYER_QUALITIES = Object.freeze(["neutral", "voice", "music"]);
export const MAX_LAYER_NUMBER = 200;

const LABELS = Object.freeze({ video: "Video", audio: "Audio", text: "Text" });

export function orderedLayers(project) {
  return [...(project?.timeline?.tracks ?? [])].sort((a, b) => a.track - b.track);
}

export function layerMix(track) {
  const number = (value, fallback) => (typeof value === "number" && Number.isFinite(value) ? value : fallback);
  return {
    volume: number(track?.volume, 1),
    opacity: number(track?.opacity, 1),
    normalizeTarget: number(track?.normalize_target, -16),
    quality: LAYER_QUALITIES.includes(track?.quality) ? track.quality : "neutral",
    blendMode: LAYER_BLEND_MODES.includes(track?.blend_mode) ? track.blend_mode : "normal",
    muted: track?.muted === true,
    solo: track?.solo === true,
    normalize: track?.normalize === true,
    locked: track?.locked === true,
    collapsed: track?.collapsed === true
  };
}

export function layerDisplayName(track) {
  return track?.name || `${LABELS[track?.type] ?? "Layer"} ${track?.track ?? ""}`.trim();
}

// Donor solo rules: an audio solo silences other audio and all embedded audio;
// a visual solo hides other visual layers.
export function layerAudibility(project, track) {
  const layers = orderedLayers(project);
  const audioSolo = layers.some((item) => item.type === "audio" && item.solo === true);
  const visualSolo = layers.some((item) => item.type !== "audio" && item.solo === true);
  const mix = layerMix(track);
  const silenced = mix.muted || (audioSolo ? track.type !== "audio" || !mix.solo : false);
  const hidden = track.type !== "audio" && visualSolo && !mix.solo;
  return { silenced, hidden, audioSolo, visualSolo };
}

export function nextLayerNumber(project) {
  const used = new Set(orderedLayers(project).map((item) => item.track));
  const highest = used.size ? Math.max(...used) : -1;
  if (highest + 1 <= MAX_LAYER_NUMBER) return highest + 1;
  for (let number = 0; number <= MAX_LAYER_NUMBER; number += 1) if (!used.has(number)) return number;
  throw new RangeError("The project already has the maximum number of layers.");
}

export function addLayerCommand(project, type) {
  if (!LAYER_TYPES.includes(type)) throw new TypeError("Choose a video, audio, or text layer.");
  const count = orderedLayers(project).filter((item) => item.type === type).length;
  return { type: "add_track", track: { track: nextLayerNumber(project), type, name: `${LABELS[type]} ${count + 1}` } };
}

export function layerMoveCommand(project, trackNumber, direction) {
  const layers = orderedLayers(project);
  const index = layers.findIndex((item) => item.track === trackNumber);
  const neighbour = layers[index + (direction < 0 ? -1 : 1)];
  if (index < 0 || !neighbour) return null;
  // Donor rule: text layers keep their place.
  if (layers[index].type === "text" || neighbour.type === "text") return null;
  return {
    type: "renumber_tracks",
    mapping: [{ from: trackNumber, to: neighbour.track }, { from: neighbour.track, to: trackNumber }]
  };
}

export function layerDuplicateCommand(project, trackNumber, makeClipId) {
  const layers = orderedLayers(project);
  const source = layers.find((item) => item.track === trackNumber);
  if (!source || source.type === "text") return null;
  const clipIds = (project.timeline.clips ?? [])
    .filter((clip) => clip.track === trackNumber)
    .map(() => makeClipId());
  const target = trackNumber + 1;
  if (target > MAX_LAYER_NUMBER) throw new RangeError("There is no room to insert a layer below this one.");
  const duplicate = { type: "duplicate_track", track: trackNumber, to_track: target, clip_ids: clipIds };
  if (!layers.some((item) => item.track === target)) return duplicate;
  // Make room directly below the source, like the donor's insert-after.
  const later = layers.filter((item) => item.track > trackNumber);
  if (later.some((item) => item.track + 1 > MAX_LAYER_NUMBER)) {
    throw new RangeError("There is no room to insert a layer below this one.");
  }
  return {
    type: "compound",
    commands: [
      { type: "renumber_tracks", mapping: later.map((item) => ({ from: item.track, to: item.track + 1 })) },
      duplicate
    ]
  };
}

export function canDeleteLayer(project, trackNumber) {
  const layers = orderedLayers(project);
  const layer = layers.find((item) => item.track === trackNumber);
  if (!layer) return false;
  return !(layer.type === "video" && layers.filter((item) => item.type === "video").length <= 1);
}

export function layerDeleteCommand(project, trackNumber) {
  if (!canDeleteLayer(project, trackNumber)) throw new RangeError("Keep at least one video layer.");
  return { type: "remove_track", track: trackNumber, cascade: true };
}

export function layerSettingsCommand(trackNumber, patch) {
  return { type: "update_track", track: trackNumber, patch: { ...patch } };
}

export function layerToggleCommand(track, field) {
  if (!["muted", "solo", "locked", "collapsed"].includes(field)) throw new TypeError("Unsupported layer toggle.");
  return layerSettingsCommand(track.track, { [field]: !layerMix(track)[field] });
}

export function layerClipCount(project, trackNumber) {
  return (project?.timeline?.clips ?? []).filter((clip) => clip.track === trackNumber).length;
}

export function isClipLocked(project, clip) {
  const track = orderedLayers(project).find((item) => item.track === clip?.track);
  return layerMix(track).locked;
}

export function volumeToDb(volume) {
  return volume <= 0 ? -Infinity : 20 * Math.log10(volume);
}

export function formatVolume(volume) {
  const db = volumeToDb(volume);
  return Number.isFinite(db) ? `${db >= 0 ? "+" : ""}${db.toFixed(1)} dB` : "Silent";
}
