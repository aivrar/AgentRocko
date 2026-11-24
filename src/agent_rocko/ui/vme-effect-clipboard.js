// Video Editor effect-stack copy/paste (donor clipEffectCopy/Paste and
// trackEffectCopy/Paste) and Clear timeline (donor btnClearTimeline). Each edit
// is one undoable timeline command.

import { layerMix } from "./vme-layers.js";

// Opacity, transform.* and text.* keyframes belong to the clip, not to an
// effect; every other keyframe group animates an effect parameter.
export function isEffectKeyframe(group) {
  const property = String(group?.property ?? "");
  return !(property === "opacity" || property.startsWith("transform.") || property.startsWith("text."));
}

function sameEffects(a, b) {
  return JSON.stringify(a ?? []) === JSON.stringify(b ?? []);
}

export function copyEffectStack(owner) {
  const effects = owner?.effects;
  return Array.isArray(effects) && effects.length ? structuredClone(effects) : null;
}

// Donor onClipEffectPaste: replace the stack and drop effect keyframes that
// animated the old stack.
export function pasteClipEffectsCommand(clip, effects) {
  if (!clip?.id || !["video", "image"].includes(clip.type)) throw new TypeError("Effects paste onto a video or image clip.");
  if (!Array.isArray(effects) || !effects.length) throw new TypeError("Copy an effect stack first.");
  if (sameEffects(clip.effects, effects)) return null;
  const patch = { effects: structuredClone(effects) };
  const keyframes = Array.isArray(clip.keyframes) ? clip.keyframes : [];
  if (keyframes.some(isEffectKeyframe)) patch.keyframes = structuredClone(keyframes.filter((group) => !isEffectKeyframe(group)));
  return { type: "update_clip", clip_id: clip.id, patch };
}

// Donor onTrackEffectPaste: video layers only.
export function pasteLayerEffectsCommand(track, effects) {
  if (track?.type !== "video") throw new TypeError("Effects paste onto a video layer.");
  if (!Array.isArray(effects) || !effects.length) throw new TypeError("Copy an effect stack first.");
  if (sameEffects(track.effects, effects)) return null;
  return { type: "update_track", track: track.track, patch: { effects: structuredClone(effects) } };
}

// Donor Clear: remove every clip (transitions go with them), undoable as one
// step. Clips on locked layers stay, like every other edit.
export function clearTimelineCommand(project) {
  const locked = new Set((project?.timeline?.tracks ?? []).filter((track) => layerMix(track).locked).map((track) => track.track));
  const clips = (project?.timeline?.clips ?? []).filter((clip) => !locked.has(clip.track));
  if (!clips.length) return null;
  // The service preserves original indices, including clips left on locked layers.
  const commands = clips.reverse().map((clip) => ({ type: "remove_clip", clip_id: clip.id }));
  return commands.length === 1 ? commands[0] : { type: "compound", commands };
}

function node(tag, className = "", text = null) {
  const value = document.createElement(tag);
  if (className) value.className = className;
  if (text !== null) value.textContent = text;
  return value;
}

// "Effect stack: Copy / Paste" row for a clip or a layer.
export function createEffectClipboardRow({ owner, clipboard, busy = false, onCopy, onPaste }) {
  const row = node("div", "creator-actions vme-effect-clipboard");
  const count = Array.isArray(owner?.effects) ? owner.effects.length : 0;
  row.append(node("small", "", `Effect stack: ${count} effect${count === 1 ? "" : "s"}${clipboard ? ` · clipboard ${clipboard.length}` : ""}`));
  const copy = node("button", "button secondary", "Copy effects");
  copy.type = "button";
  copy.disabled = busy || !count;
  copy.addEventListener("click", () => onCopy(copyEffectStack(owner)));
  const paste = node("button", "button secondary", "Paste effects");
  paste.type = "button";
  paste.disabled = busy || !clipboard;
  paste.addEventListener("click", onPaste);
  row.append(copy, paste);
  return row;
}
