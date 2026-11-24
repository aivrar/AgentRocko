import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_TEXT_STYLE, addTextClipCommand, normalizeTextStyle, textClipCommand, textPresetKeyframes
} from "../../src/agent_rocko/ui/vme-text-style.js";

test("styles are bounded exactly like the render contract", () => {
  assert.deepEqual(normalizeTextStyle(), { ...DEFAULT_TEXT_STYLE });
  const style = normalizeTextStyle({
    font_family: "Impact", font_size: 999, color: "#ABCDEF", box: "yes", box_opacity: 7,
    align: "justify", valign: "bottom", stroke: true, stroke_width: 0.4, shadow: true
  });
  assert.equal(style.font_family, "Impact");
  assert.equal(style.font_size, 240);
  assert.equal(style.color, "#abcdef");
  assert.equal(style.box, false, "only a real boolean enables the box");
  assert.equal(style.box_opacity, 1);
  assert.equal(style.align, "center");
  assert.equal(style.valign, "bottom");
  assert.equal(style.stroke_width, 1);
  assert.equal(normalizeTextStyle({ font_family: "Evil'; rm" }).font_family, "DejaVu Sans");
  assert.equal(normalizeTextStyle({ color: "red" }).color, "#ffffff");
});

test("text edits become one update_clip command", () => {
  assert.deepEqual(textClipCommand({ id: "t1" }, { text: "  Hello  ", style: { font_size: 40 } }), {
    type: "update_clip", clip_id: "t1", patch: { text: "Hello", text_style: { ...DEFAULT_TEXT_STYLE, font_size: 40 } }
  });
  assert.throws(() => textClipCommand({ id: "t1" }, { text: "   " }));
  assert.throws(() => textClipCommand({ id: "t1" }, { text: "x".repeat(2001) }));
});

test("adding text uses the first text layer or creates one", () => {
  const withText = { timeline: { tracks: [{ track: 0, type: "video" }, { track: 4, type: "text" }] } };
  const command = addTextClipCommand(withText, 2.5, () => "text-1");
  assert.equal(command.type, "add_clip");
  assert.deepEqual({ ...command.clip, text_style: undefined }, {
    id: "text-1", type: "text", track: 4, timeline_start: 2.5, duration: 3, text: "Text", text_style: undefined
  });
  const without = { timeline: { tracks: [{ track: 0, type: "video" }, { track: 1, type: "audio" }] } };
  const compound = addTextClipCommand(without, -1, () => "text-2");
  assert.equal(compound.type, "compound");
  assert.deepEqual(compound.commands[0], { type: "add_track", track: { track: 2, type: "text", name: "Text" } });
  assert.equal(compound.commands[1].clip.track, 2);
  assert.equal(compound.commands[1].clip.timeline_start, 0);
});

test("text animation presets reproduce the donor keyframes", async () => {
  const { textPresetKeyframes, textAnimationCommand, clearTextAnimationCommand, textAnimationSummary } =
    await import("../../src/agent_rocko/ui/vme-text-style.js");
  const clip = { id: "t1", type: "text", duration: 3 };
  assert.deepEqual(textPresetKeyframes(clip), [
    { property: "text.opacity", points: [{ time: 0, value: 0, ease: "ease_out" }, { time: 0.6, value: 1, ease: "ease_out" }] },
    { property: "text.scale", points: [{ time: 0, value: 0.65, ease: "ease_out" }, { time: 0.432, value: 1.08, ease: "ease_out" },
      { time: 0.6, value: 1, ease: "ease_in_out" }] }
  ]);
  const push = textPresetKeyframes(clip, "card_push", "left", 1, "linear");
  assert.deepEqual(push.map((group) => group.property), ["text.opacity", "text.x", "text.y", "text.scale", "text.rotation"]);
  assert.deepEqual(push[1].points[0], { time: 0, value: -0.28, ease: "linear" });
  assert.deepEqual(push[4].points[0], { time: 0, value: -4, ease: "linear" });
  // Duration never exceeds the clip.
  assert.equal(textPresetKeyframes({ ...clip, duration: 0.3 })[0].points.at(-1).time, 0.3);

  const animated = { ...clip, keyframes: [
    { property: "text.rotation", points: [{ time: 0, value: 5, ease: "linear" }] },
    { property: "text.opacity", points: [{ time: 0, value: 0.5, ease: "linear" }] }
  ] };
  const command = textAnimationCommand(animated, { preset: "pop_in" });
  assert.deepEqual(command.patch.keyframes.map((group) => group.property), ["text.rotation", "text.opacity", "text.scale"]);
  assert.equal(command.patch.keyframes[1].points.length, 2, "the preset replaces text.opacity");
  assert.equal(textAnimationSummary(animated), "2 text keyframe groups: rotation, opacity");
  assert.deepEqual(clearTextAnimationCommand(animated).patch.keyframes, []);
  assert.equal(clearTextAnimationCommand(clip), null);
});


test("new text avoids locked layers and animations fit a sub-120 ms clip", () => {
  const p = { timeline: { tracks: [{ track: 2, type: "text", locked: true }] } };
  const command = addTextClipCommand(p, 0, () => "title");
  assert.equal(command.type, "compound");
  assert.equal(command.commands[1].clip.track, 3);
  assert.throws(() => addTextClipCommand(p, 86399, () => "title"), /24 hours/);
  for (const preset of ["pop_in", "lyric_bounce", "fade_drift", "card_push"]) {
    const groups = textPresetKeyframes({ id: "short", type: "text", out_time: null, duration: 0.04 }, preset);
    assert.ok(groups.every((g) => g.points.every((point) => point.time <= 0.04)));
  }
});
