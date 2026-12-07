import assert from "node:assert/strict";
import test from "node:test";

import {
  MIN_CLIP_SECONDS,
  TimelineEditHistory,
  clipTiming,
  deleteCommand,
  keyframeValueAt,
  nudgeCommand,
  splitCommand,
  trimCommand
} from "../../src/agent_rocko/ui/vme-timeline-edits.js";

const video = { id: "v1", type: "video", media_id: "m1", track: 0, timeline_start: 2, in_time: 1, out_time: 6 };
const image = { id: "i1", type: "image", media_id: "m2", track: 0, timeline_start: 0, duration: 4 };
const project = (clips, transitions = [], pairs = []) => ({ timeline: { clips, transitions, transition_pairs: pairs } });

test("clip timing reads source range or explicit duration", () => {
  assert.deepEqual(clipTiming(video), { start: 2, inTime: 1, outTime: 6, duration: 5, end: 7 });
  assert.deepEqual(clipTiming(image), { start: 0, inTime: 0, outTime: null, duration: 4, end: 4 });
});

test("start trim moves in-point with the boundary and never passes the source start", () => {
  assert.deepEqual(trimCommand(video, "start", 3.5), {
    type: "update_clip", clip_id: "v1", patch: { timeline_start: 3.5, in_time: 2.5, out_time: 6 }
  });
  // Outward trim reveals at most the one second of source before in_time.
  assert.deepEqual(trimCommand(video, "start", 0).patch, { timeline_start: 1, in_time: 0, out_time: 6 });
  // Cannot collapse below the minimum.
  const collapsed = trimCommand(video, "start", 99).patch;
  assert.equal(collapsed.timeline_start, 7 - MIN_CLIP_SECONDS);
  assert.equal(trimCommand(video, "start", 2), null, "No-op trims produce no command");
});

test("end trim changes out_time or duration and respects known source length", () => {
  assert.deepEqual(trimCommand(video, "end", 5).patch, { out_time: 4 });
  assert.deepEqual(trimCommand(video, "end", 20, { sourceDuration: 8 }).patch, { out_time: 8 });
  assert.deepEqual(trimCommand(image, "end", 9).patch, { duration: 9 }, "Stills extend freely");
  assert.deepEqual(trimCommand(image, "end", -3).patch, { duration: MIN_CLIP_SECONDS });
  assert.throws(() => trimCommand(video, "middle", 3), TypeError);
});

test("split is one compound command with continuous keyframes", () => {
  const clip = {
    ...video, intro: { type: "fade" }, outro: { type: "fade" },
    keyframes: [{ property: "light_flash.strength", effect_id: "fx", points: [
      { time: 0, value: 0, ease: "linear" }, { time: 4, value: 1, ease: "linear" }
    ] }]
  };
  const command = splitCommand(project([clip]), clip, 4, "v1-b");
  assert.equal(command.type, "compound");
  const [left, add] = command.commands;
  assert.deepEqual(left.patch.out_time, 3);
  assert.deepEqual(left.remove_fields, ["outro"]);
  assert.deepEqual(left.patch.keyframes[0].points.at(-1), { time: 2, value: 0.5, ease: "linear" });
  assert.equal(add.type, "add_clip");
  assert.equal(add.clip.id, "v1-b");
  assert.equal(add.clip.timeline_start, 4);
  assert.equal(add.clip.in_time, 3);
  assert.equal(add.clip.out_time, 6);
  assert.equal(add.clip.intro, undefined, "Right half starts on a cut");
  assert.deepEqual(add.clip.outro, { type: "fade" }, "Right half keeps the original outro");
  assert.equal(add.clip.keyframes[0].effect_id, "fx");
  assert.deepEqual(add.clip.keyframes[0].points, [
    { time: 0, value: 0.5, ease: "linear" }, { time: 2, value: 1, ease: "linear" }
  ]);
  assert.equal(clip.keyframes[0].points.length, 2, "Input is never mutated");
});

test("split refuses the edges and clips joined by transitions", () => {
  assert.throws(() => splitCommand(project([video]), video, 2.01, "x"), RangeError);
  assert.throws(() => splitCommand(project([video]), video, 7, "x"), RangeError);
  const joined = project([video], [{ id: "t", from_clip_id: "v1", to_clip_id: "v2" }]);
  assert.throws(() => splitCommand(joined, video, 4, "x"), /transitions/);
  const still = splitCommand(project([image]), image, 1, "i1-b");
  assert.deepEqual(still.commands[0].patch, { duration: 1 });
  assert.equal(still.commands[1].clip.duration, 3);
});

test("keyframe evaluation matches renderer easing", () => {
  const points = [{ time: 0, value: 0, ease: "ease_in" }, { time: 2, value: 1 }];
  assert.equal(keyframeValueAt(points, 1), 0.25);
  assert.equal(keyframeValueAt([{ time: 0, value: 3, ease: "hold" }, { time: 2, value: 9 }], 1.5), 3);
  assert.equal(keyframeValueAt([{ time: 0, value: 0, ease: "ease_in_out" }, { time: 2, value: 1 }], 1), 0.5);
  assert.equal(keyframeValueAt([], 1), null);
  // Like bridge_anim.normalize_keyframe_points, the later of two points within 1 ms wins.
  assert.equal(keyframeValueAt([{ time: 0, value: 1 }, { time: 0, value: 5 }, { time: 2, value: 9 }], 0), 5);
  assert.equal(keyframeValueAt([{ time: 1, value: 2 }, { time: 1.0005, value: 4 }], 1), 4);
});

test("delete and nudge produce exact commands", () => {
  assert.deepEqual(deleteCommand(video), { type: "remove_clip", clip_id: "v1" });
  assert.deepEqual(nudgeCommand(video, -0.5), { type: "move_clip", clip_id: "v1", timeline_start: 1.5, track: 0 });
  assert.equal(nudgeCommand(image, -1), null, "Already at zero");
});

test("history undoes with server inverses and redoes with the undo's inverse", async () => {
  const history = new TimelineEditHistory(2);
  const applied = [];
  const apply = async (command) => { applied.push(command); return { inverse: { type: "inverse-of", of: command } }; };
  history.record("Trim", { type: "undo-trim" });
  history.record("Move", { type: "undo-move" });
  history.record("Split", { type: "undo-split" });
  assert.equal(history.undoStack.length, 2, "History is bounded");
  assert.equal(history.undoLabel, "Split");
  await history.undo(apply);
  assert.deepEqual(applied.at(-1), { type: "undo-split" });
  assert.equal(history.redoLabel, "Split");
  await history.redo(apply);
  assert.deepEqual(applied.at(-1), { type: "inverse-of", of: { type: "undo-split" } });
  assert.equal(history.undoLabel, "Split");
  history.record("New", { type: "undo-new" });
  assert.equal(history.canRedo, false, "A new edit clears redo");
});

test("a failed undo keeps the entry so nothing is lost", async () => {
  const history = new TimelineEditHistory();
  history.record("Trim", { type: "undo-trim" });
  await assert.rejects(history.undo(async () => { throw new Error("conflict"); }));
  assert.equal(history.undoLabel, "Trim");
  assert.equal(history.canRedo, false);
});

test("waveform path covers only the clip's trimmed source range", async () => {
  const { waveformPath } = await import("../../src/agent_rocko/ui/vme-timeline-edits.js");
  const peaks = [[-1, 1], [-0.5, 0.5], [0, 0], [-0.25, 0.25]];
  const whole = waveformPath(peaks, 4, 0, 4);
  assert.match(whole, /^M0 2 /);
  assert.ok(whole.endsWith("Z"));
  const tail = waveformPath(peaks, 4, 2, 4);
  assert.match(tail, /^M0 50 L100 38 /, "Starts at the in-point bucket");
  assert.equal(waveformPath([], 4, 0, 4), null);
  assert.equal(waveformPath(peaks, 0, 0, 4), null);
});

test("snapping picks the nearest edge within tolerance", async () => {
  const { snapCandidates, snapTime, snapMoveStart } = await import("../../src/agent_rocko/ui/vme-timeline-edits.js");
  const candidates = snapCandidates([video, image, { ...image, id: "i2", timeline_start: 10 }], "i1", 8.5);
  assert.deepEqual(candidates, [0, 8.5, 2, 7, 10, 14]);
  assert.equal(snapTime(6.9, candidates, 0.2), 7);
  assert.equal(snapTime(6.5, candidates, 0.2), 6.5, "Outside tolerance stays put");
  assert.equal(snapTime(8.45, [8.4, 8.5], 0.2), 8.4, "Nearest wins");
  // A 3 s clip dropped at 6.9 snaps its start to 7; dropped at 7.05 its end snaps to 10.
  assert.equal(snapMoveStart(6.9, 3, candidates, 0.2), 7);
  assert.equal(snapMoveStart(7.05, 3, [10], 0.2), 7);
  assert.equal(snapMoveStart(5, 1, [], 0.2), 5);
});

test("split preserves active segment easing on the right half boundary", () => {
  const clip = {
    ...video,
    keyframes: [{
      property: "opacity",
      points: [
        { time: 0, value: 0, ease: "hold" },
        { time: 4, value: 1, ease: "linear" }
      ]
    }]
  };
  const command = splitCommand(project([clip]), clip, 4, "v1-b");
  const rightPoints = command.commands[1].clip.keyframes[0].points;
  assert.deepEqual(rightPoints[0], { time: 0, value: 0, ease: "hold" });
});

test("history prevents double-undo and keeps newly recorded edits intact during in-flight undo", async () => {
  const history = new TimelineEditHistory();
  history.record("Trim", { type: "undo-trim" });
  let release;
  const applied = [];
  const firstUndo = history.undo(async (command) => {
    applied.push(command);
    await new Promise((resolve) => { release = resolve; });
    return { inverse: { type: "redo-trim" } };
  });
  // Overlapping Ctrl+Z returns null without re-applying.
  assert.equal(await history.undo(async (command) => { applied.push(command); return {}; }), null);
  assert.equal(applied.length, 1);
  // A new edit recorded while undo is in flight stays on the stack and is not popped.
  history.record("Move", { type: "undo-move" });
  release();
  await firstUndo;
  assert.equal(history.undoLabel, "Move");
  assert.equal(history.undoStack.length, 1);
  assert.equal(history.canRedo, false);
});
