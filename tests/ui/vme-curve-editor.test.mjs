import assert from "node:assert/strict";
import test from "node:test";
import { clipCurveCommand, volumePreset } from "../../src/agent_rocko/ui/vme-curve-editor.js";

test("curve edits preserve unrelated effect identity and group metadata; exact remove stays scoped", () => {
  const clip = { id: "v", type: "video", duration: 3, keyframes: [
    { property: "glow.strength", effect_id: "my-glow", points: [{ time: 0, value: .2 }] },
    { property: "transform.x", tag: "keep", points: [{ time: 0, value: .5 }] }
  ] };
  const edit = clipCurveCommand(clip, "transform.x", [{ time: "3", value: "1", ease: "hold" }, { time: "0", value: "0", ease: "ease_out" }]);
  assert.deepEqual(edit.patch.keyframes[0], clip.keyframes[0]);
  assert.equal(edit.patch.keyframes[1].tag, "keep");
  assert.deepEqual(edit.patch.keyframes[1].points.map(p => p.time), [0, 3]);
  assert.equal(clip.keyframes[1].points[0].value, .5);
  assert.deepEqual(clipCurveCommand(clip, "transform.x", [], { remove: true }).patch.keyframes, [clip.keyframes[0]]);
  assert.throws(() => clipCurveCommand({ ...clip, keyframes: [...clip.keyframes, clip.keyframes[1]] }, "transform.x", [{ time: 0, value: 1 }]), /Duplicate/);
});

test("volume presets stay linear and independent of clip gain; invalid point edits fail before mutation", () => {
  const clip = { id: "a", type: "audio", in_time: 10, out_time: 14, volume: .7, volumeKeyframes: [{ time: 0, value: 1 }, { time: 4, value: 1 }] };
  const edit = clipCurveCommand(clip, "volume", volumePreset("duck_mid", 4));
  assert.equal(edit.patch.volume, undefined);
  assert.deepEqual(edit.patch.volumeKeyframes, []);
  assert.equal(edit.patch.volume_keyframes[2].value, .35);
  assert.equal(edit.patch.volume_keyframes.at(-1).time, 4);
  for (const points of [[{ time: 0, value: 1 }], [{ time: 0, value: 1 }, { time: .0001, value: 1 }], [{ time: -1, value: 1 }, { time: 4, value: 5 }]])
    assert.throws(() => clipCurveCommand(clip, "volume", points));
  assert.throws(() => clipCurveCommand({ ...clip, volume_keyframes: [{ time: 0, value: 1 }] }, "volume", volumePreset("fade_in", 4)), /Conflicting/);
});
