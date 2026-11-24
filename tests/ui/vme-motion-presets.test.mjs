import assert from "node:assert/strict";
import test from "node:test";

import {
  clearMotionCommand, motionPresetCommand, motionPresetDuration, motionPresetKeyframes, motionSummary
} from "../../src/agent_rocko/ui/vme-motion-presets.js";

const clip = { id: "v1", type: "video", in_time: 0, out_time: 4 };

test("duration defaults to the donor 1.2 s and stays inside the clip", () => {
  assert.equal(motionPresetDuration(clip, null), 1.2);
  assert.equal(motionPresetDuration(clip, 9), 4);
  assert.equal(motionPresetDuration({ ...clip, out_time: 0.8 }, null), 0.8);
  assert.equal(motionPresetDuration(clip, 0.01), 0.1);
});

test("presets reproduce the donor keyframes", () => {
  assert.deepEqual(motionPresetKeyframes(clip, "slide_in", "left", 1, "linear"), [
    { property: "transform.x", points: [{ time: 0, value: -0.6, ease: "linear" }, { time: 1, value: 0.5, ease: "linear" }] }
  ]);
  assert.deepEqual(motionPresetKeyframes(clip, "slide_out", "near", 1).map((group) => group.points.map((point) => point.value)),
    [[1, 1.35]]);
  const burns = motionPresetKeyframes({ ...clip, transform: { scale: 2 } }, "ken_burns_in", "top", 2);
  assert.deepEqual(burns.map((group) => group.property), ["transform.scale", "transform.y"]);
  assert.deepEqual(burns[0].points.map((point) => point.value), [2, 2.36]);
  assert.deepEqual(burns[1].points.map((point) => point.value), [0.58, 0.42]);
  assert.deepEqual(motionPresetKeyframes(clip, "punch_zoom", "far", 1)[0].points.map((point) => [point.time, point.value]),
    [[0, 1], [0.32, 0.82], [1, 1]]);
  assert.deepEqual(motionPresetKeyframes(clip, "rotate_in", "right", 1).map((group) => group.points[0].value), [18, 0]);
  assert.deepEqual(motionPresetKeyframes(clip, "bounce", "left", 1).map((group) => group.property), ["transform.scale", "transform.y"]);
});

test("applying replaces only the preset's properties; reset and clear drop motion", () => {
  const animated = { ...clip, transform: { x: 0.2, crop_left: 0.1 }, keyframes: [
    { property: "transform.x", points: [{ time: 0, value: 0, ease: "linear" }] },
    { property: "glow.strength", points: [{ time: 0, value: 1, ease: "linear" }] }
  ] };
  const command = motionPresetCommand(animated, { preset: "rotate_in", direction: "left", duration: 1 });
  assert.deepEqual(command.patch.keyframes.map((group) => group.property),
    ["transform.x", "glow.strength", "transform.rotation", "transform.opacity"]);
  const reset = motionPresetCommand(animated, { preset: "center_reset" });
  assert.equal(reset.patch.transform.x, 0.5);
  assert.equal(reset.patch.transform.crop_left, 0);
  assert.deepEqual(reset.patch.keyframes.map((group) => group.property), ["glow.strength"]);
  assert.deepEqual(clearMotionCommand(animated).patch.keyframes.map((group) => group.property), ["glow.strength"]);
  assert.equal(clearMotionCommand(clip), null);
  assert.equal(motionSummary(animated), "1 motion keyframe group: x");
  assert.throws(() => motionPresetCommand({ id: "t", type: "text" }), /video or image/);
});

test("transform copies to selected or layer clips, skipping matches and locked layers", async () => {
  const { applyTransformCommand } = await import("../../src/agent_rocko/ui/vme-motion-presets.js");
  const source = { id: "s", type: "image", track: 0, transform: { x: 0.2, scale: 1.5 } };
  const project = { timeline: { clips: [
    source,
    { id: "a", type: "video", track: 0 },
    { id: "b", type: "image", track: 0, transform: { x: 0.2, scale: 1.5 } },
    { id: "t", type: "text", track: 2 },
    { id: "l", type: "image", track: 1 }
  ] } };
  assert.deepEqual(applyTransformCommand(project, source, ["s", "a", "b", "t", "l"], new Set([1])),
    { type: "update_clip", clip_id: "a", patch: { transform: { x: 0.2, scale: 1.5 } } });
  assert.equal(applyTransformCommand(project, source, ["b"]), null);
});


test("short motion presets fit nullable-outpoint image clips", () => {
  const short = { id: "short", type: "image", out_time: null, duration: 0.04 };
  assert.equal(motionPresetDuration(short, 2), 0.04);
  assert.ok(motionPresetKeyframes(short, "punch_zoom", "left", 2)
    .every((g) => g.points.every((point) => point.time <= 0.04)));
});
