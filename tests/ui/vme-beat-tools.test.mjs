import assert from "node:assert/strict";
import test from "node:test";

import {
  beatGridFromProject, beatTimes, beatToolTimes, gridBeatEvents, montageCommand, nextCut,
  snapStartsCommand, splitAtBeatsCommand
} from "../../src/agent_rocko/ui/vme-beat-tools.js";

const tracks = () => [{ track: 0, type: "video" }, { track: 1, type: "audio" }, { track: 2, type: "text" }];
const project = (clips = [], extra = {}) => ({ media_bin: [], timeline: { tracks: tracks(), clips, ...extra } });
const ids = () => { let next = 0; return () => `piece-${++next}`; };

test("the BPM grid matches the donor manual source", () => {
  const events = gridBeatEvents({ bpm: 120, offset: 0, beats_per_bar: 4 }, 2);
  assert.deepEqual(events.map((item) => item.time), [0, 0.5, 1, 1.5, 2]);
  assert.deepEqual(events.map((item) => item.kind), ["downbeat", "beat", "beat", "beat", "downbeat"]);
  assert.deepEqual(gridBeatEvents({ bpm: 60, offset: -0.5 }, 2).map((item) => item.time), [0.5, 1.5]);
  assert.deepEqual(gridBeatEvents({ bpm: 120 }, 0), []);
});

test("trigger filters, divisions and limits follow the donor rules", () => {
  const events = gridBeatEvents({ bpm: 120 }, 4);
  assert.deepEqual(beatTimes(events, { filter: "downbeat" }, 16, 4), [0, 2, 4]);
  assert.deepEqual(beatTimes(events, { division: "two_beats" }, 16, 4), [0, 1, 2, 3, 4]);
  assert.deepEqual(beatTimes(events, { division: "bar" }, 16, 4), [0, 2, 4]);
  assert.deepEqual(beatTimes(events.slice(0, 3), { division: "half" }, 16, 4), [0, 0.25, 0.5, 0.75, 1]);
  assert.equal(beatTimes(events, {}, 3, 4).length, 3);
  assert.deepEqual(beatTimes(events, {}, 16, 1), [0, 0.5, 1]);
});

test("the grid starts from the project's BPM source and covers the limit", () => {
  const withSource = project([], { beat_sources: [{ id: "s", mode: "manual_bpm", bpm: 90, offset: 0.2, time_signature: [3, 4] }] });
  assert.deepEqual(beatGridFromProject(withSource), { bpm: 90, offset: 0.2, beats_per_bar: 3 });
  assert.deepEqual(beatGridFromProject(project()), { bpm: 120, offset: 0, beats_per_bar: 4 });
  const times = beatToolTimes(project(), { grid: { bpm: 120 }, limit: 16 });
  assert.equal(times.length, 16);
  assert.equal(times.at(-1), 7.5);
  assert.equal(nextCut(times, 1), 1.5);
  assert.equal(nextCut(times, 99), 0);
});

test("snap moves each clip to its nearest beat without overlapping", () => {
  const clips = [
    { id: "a", type: "image", track: 0, timeline_start: 0.2, duration: 1 },
    { id: "b", type: "video", track: 0, timeline_start: 1.1, in_time: 0, out_time: 0.5 },
    { id: "s", type: "audio", track: 1, timeline_start: 0.3, duration: 1 }
  ];
  const command = snapStartsCommand(project(clips), 0, [0, 0.5, 1, 1.5]);
  assert.deepEqual(command, { type: "compound", commands: [
    { type: "move_clip", clip_id: "a", timeline_start: 0, track: 0 },
    { type: "move_clip", clip_id: "b", timeline_start: 1, track: 0 }
  ] });
  assert.equal(snapStartsCommand(project([{ ...clips[0], timeline_start: 0.5 }]), 0, [0, 0.5]), null);
  const locked = project(clips);
  locked.timeline.tracks[0].locked = true;
  assert.throws(() => snapStartsCommand(locked, 0, [0]), /locked/);
  assert.throws(() => snapStartsCommand(project(clips), 1, [0]), /video or text layer/);
});

test("split on beats cuts the selected clip at every inner beat", () => {
  const clip = { id: "long", type: "image", track: 0, timeline_start: 0, duration: 2.2 };
  const command = splitAtBeatsCommand(project([clip]), clip, [0, 0.5, 1, 1.5, 2], ids());
  const added = command.commands.filter((item) => item.type === "add_clip").map((item) => item.clip);
  assert.deepEqual(added.map((item) => item.timeline_start), [0.5, 1, 1.5, 2]);
  assert.deepEqual(command.commands.filter((item) => item.type === "update_clip").map((item) => item.clip_id),
    ["long", "piece-1", "piece-2", "piece-3"]);
  assert.equal(added.at(-1).duration, 0.2);
  assert.throws(() => splitAtBeatsCommand(project([clip]), clip, [0, 3], ids()), /No usable beats/);
  assert.throws(() => splitAtBeatsCommand(project([clip]), { ...clip, type: "audio" }, [1], ids()), /Select a video/);
});

test("montage places one visual per beat and skips occupied slots", () => {
  const items = [
    { media_id: "m-image", media_type: "image/png" },
    { media_id: "m-video", media_type: "video/mp4" },
    { media_id: "m-sound", media_type: "audio/wav" }
  ];
  const durations = new Map([["m-video", 0.3]]);
  const open = montageCommand(project(), items, [0, 0.5, 1], { track: 0, clipLength: 0.75, durations, makeClipId: ids() });
  assert.equal(open.placed, 2);
  assert.deepEqual(open.command.commands.map((item) => item.clip), [
    { id: "piece-1", type: "image", track: 0, media_id: "m-image", timeline_start: 0, in_time: 0, duration: 0.5 },
    { id: "piece-2", type: "video", track: 0, media_id: "m-video", timeline_start: 0.5, in_time: 0, out_time: 0.3 }
  ]);
  const busy = project([{ id: "x", type: "image", track: 0, timeline_start: 0, duration: 0.2 }]);
  const partial = montageCommand(busy, items, [0, 0.5, 1], { track: 0, durations, makeClipId: ids() });
  assert.equal(partial.placed, 1);
  assert.equal(partial.skipped, 1);
  assert.throws(() => montageCommand(project(), [items[2]], [0], { track: 0, makeClipId: ids() }), /Select image or video/);
  assert.throws(() => montageCommand(project(), items, [0], { track: 2, makeClipId: ids() }), /video layer/);
});


test("montage never extends a short video past its source or the timeline limit", () => {
  const p = { timeline: { tracks: [{ track: 0, type: "video" }], clips: [] } };
  const media = [{ media_id: "short", artifact_id: "source", media_type: "video/mp4" }];
  const options = { track: 0, durations: new Map([["source", 0.04]]), makeClipId: () => "clip" };
  assert.equal(montageCommand(p, media, [0], options).command.clip.out_time, 0.04);
  options.durations.set("source", 0.02);
  assert.throws(() => montageCommand(p, media, [0], options), /minimum clip/);
  options.durations.set("source", 1);
  assert.throws(() => montageCommand(p, media, [86399.9], options), /24-hour/);
});


test("analyzed events replace the grid for cuts, snapping, splitting and montage", () => {
  const p = project([{ id: "visual", type: "image", track: 0, timeline_start: 0, duration: 2 }]);
  const events = [{ time: 0.2, strength: 0.95, kind: "downbeat" }, { time: 0.7, strength: 0.7, kind: "beat" },
    { time: 1.2, strength: 0.8, kind: "strong" }, { time: 1.7, strength: 0.65, kind: "beat" }];
  const times = beatToolTimes(p, { events, filter: "strong", grid: { bpm: 240 } });
  assert.deepEqual(times, [0.2, 1.2]);
  assert.equal(nextCut(times, 0.3), 1.2);
  assert.equal(snapStartsCommand(p, 0, times).timeline_start, 0.2);
  const split = splitAtBeatsCommand(p, p.timeline.clips[0], times, ids());
  assert.deepEqual(split.commands.filter(c => c.type === "add_clip").map(c => c.clip.timeline_start), times);
  const montage = montageCommand(project(), [{ media_id: "image", media_type: "image/png" }], times,
    { track: 0, makeClipId: ids() });
  assert.equal(montage.command.clip.timeline_start, 0.2);
  assert.deepEqual(beatToolTimes(p, { events: [] }), [], "empty analysis must never fall back to BPM");
});


test("strength and timing shift apply to both analyzed edits and the BPM grid", () => {
  const p = project([{ id: "a", type: "image", track: 0, timeline_start: 0, duration: 2 }]);
  const events = [
    { time: 0.2, kind: "downbeat", strength: 0.95 },
    { time: 0.7, kind: "beat", strength: 0.7 },
    { time: 1.2, kind: "strong", strength: 0.8 }
  ];
  assert.deepEqual(beatToolTimes(p, { events, minStrength: 0.8, phase: 0.1 }), [0.3, 1.3]);
  assert.deepEqual(beatToolTimes(p, { events, minStrength: 1 }), []);
  assert.deepEqual(beatToolTimes(p, { events, phase: -0.3 }), [0, 0.4, 0.9]);
  assert.deepEqual(beatToolTimes(p, { grid: { bpm: 120 }, limit: 2, minStrength: 0.8, phase: 0.1 }), [0.1]);
});
