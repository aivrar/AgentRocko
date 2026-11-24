import assert from "node:assert/strict";
import test from "node:test";

import {
  clearTimelineCommand, copyEffectStack, isEffectKeyframe, pasteClipEffectsCommand, pasteLayerEffectsCommand
} from "../../src/agent_rocko/ui/vme-effect-clipboard.js";

const glow = { type: "glow", strength: 0.5 };
const grain = { type: "grain", strength: 0.2 };

test("copy returns a detached stack or nothing", () => {
  const clip = { id: "a", type: "video", effects: [glow] };
  const copied = copyEffectStack(clip);
  copied[0].strength = 1;
  assert.equal(clip.effects[0].strength, 0.5);
  assert.equal(copyEffectStack({ effects: [] }), null);
  assert.equal(copyEffectStack({}), null);
});

test("pasting onto a clip replaces the stack and drops effect keyframes only", () => {
  assert.equal(isEffectKeyframe({ property: "glow.strength" }), true);
  assert.equal(isEffectKeyframe({ property: "transform.x" }), false);
  assert.equal(isEffectKeyframe({ property: "opacity" }), false);
  const clip = { id: "a", type: "image", effects: [grain], keyframes: [
    { property: "transform.x", points: [] }, { property: "grain.strength", points: [] }, { property: "text.opacity", points: [] }
  ] };
  const command = pasteClipEffectsCommand(clip, [glow]);
  assert.deepEqual(command, { type: "update_clip", clip_id: "a", patch: {
    effects: [glow], keyframes: [{ property: "transform.x", points: [] }, { property: "text.opacity", points: [] }] } });
  assert.deepEqual(pasteClipEffectsCommand({ id: "b", type: "video" }, [glow]).patch, { effects: [glow] });
  assert.equal(pasteClipEffectsCommand({ ...clip, effects: [glow] }, [glow]), null);
  assert.throws(() => pasteClipEffectsCommand({ id: "t", type: "text" }, [glow]), /video or image/);
  assert.throws(() => pasteClipEffectsCommand(clip, null), /Copy an effect stack/);
});

test("pasting onto a layer targets video layers", () => {
  assert.deepEqual(pasteLayerEffectsCommand({ track: 3, type: "video" }, [glow]),
    { type: "update_track", track: 3, patch: { effects: [glow] } });
  assert.throws(() => pasteLayerEffectsCommand({ track: 1, type: "audio" }, [glow]), /video layer/);
  assert.equal(pasteLayerEffectsCommand({ track: 3, type: "video", effects: [glow] }, [glow]), null);
});

test("clear removes every clip except those on locked layers", () => {
  const project = { timeline: {
    tracks: [{ track: 0, type: "video" }, { track: 1, type: "audio", locked: true }],
    clips: [{ id: "a", track: 0 }, { id: "b", track: 1 }, { id: "c", track: 0 }]
  } };
  assert.deepEqual(clearTimelineCommand(project), { type: "compound", commands: [
    { type: "remove_clip", clip_id: "c" }, { type: "remove_clip", clip_id: "a" }] });
  assert.equal(clearTimelineCommand({ timeline: { tracks: [], clips: [] } }), null);
});
