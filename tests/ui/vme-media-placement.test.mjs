import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_IMAGE_SECONDS, freeStart, mediaClipType, mediaPlacementCommand, placedClipIds
} from "../../src/agent_rocko/ui/vme-media-placement.js";

const media = [
  { media_id: "m-still", media_type: "image/png", display_name: "Still" },
  { media_id: "m-video", media_type: "video/mp4", display_name: "Video" },
  { media_id: "m-sound", media_type: "audio/wav", display_name: "Sound" },
  { media_id: "m-doc", media_type: "application/pdf", display_name: "Doc" }
];
const project = (tracks, clips = []) => ({ media_bin: media, timeline: { tracks, clips } });
const standard = () => project(
  [{ track: 0, type: "video" }, { track: 1, type: "audio" }, { track: 2, type: "text" }],
  [
    { id: "a", type: "image", track: 0, media_id: "m-still", timeline_start: 0, duration: 2 },
    { id: "b", type: "audio", track: 1, media_id: "m-sound", timeline_start: 0, in_time: 0, out_time: 10 }
  ]
);
const ids = () => { let next = 0; return () => `clip-${++next}`; };
const durations = new Map([["m-video", 5], ["m-sound", 3]]);

test("media families map to clip types", () => {
  assert.deepEqual(media.map(mediaClipType), ["image", "video", "audio", null]);
});

test("add to timeline appends each item after the timeline end on its own layer", () => {
  const command = mediaPlacementCommand(standard(), media.slice(0, 3), { durations, makeClipId: ids() });
  assert.equal(command.type, "compound");
  assert.deepEqual(command.commands.map((item) => item.clip), [
    { id: "clip-1", type: "image", track: 0, media_id: "m-still", timeline_start: 10, in_time: 0, duration: DEFAULT_IMAGE_SECONDS },
    { id: "clip-2", type: "video", track: 0, media_id: "m-video", timeline_start: 14, in_time: 0, out_time: 5 },
    { id: "clip-3", type: "audio", track: 1, media_id: "m-sound", timeline_start: 10, in_time: 0, out_time: 3 }
  ]);
  assert.deepEqual(placedClipIds(command), ["clip-1", "clip-2", "clip-3"]);
});

test("placing at the playhead takes the next free gap, never an existing clip", () => {
  assert.equal(freeStart([{ start: 0, end: 2 }, { start: 3, end: 10 }], 1, 1), 2);
  assert.equal(freeStart([{ start: 0, end: 2 }, { start: 3, end: 10 }], 1, 2), 10);
  const command = mediaPlacementCommand(standard(), [media[0], media[0]], { start: 1, makeClipId: ids() });
  assert.deepEqual(command.commands.map((item) => item.clip.timeline_start), [2, 6]);
  const single = mediaPlacementCommand(standard(), [media[1]], { durations, start: 4, makeClipId: ids() });
  assert.equal(single.type, "add_clip");
  assert.equal(single.clip.timeline_start, 4);
});

test("locked layers are skipped and a new layer is created when none is free", () => {
  const locked = standard();
  locked.timeline.tracks[0].locked = true;
  const command = mediaPlacementCommand(locked, [media[0], media[1]], { durations, makeClipId: ids() });
  assert.deepEqual(command.commands[0], { type: "add_track", track: { track: 3, type: "video", name: "Video 2" } });
  assert.deepEqual(command.commands.slice(1).map((item) => [item.clip.track, item.clip.timeline_start]), [[3, 10], [3, 14]]);
});

test("a drop uses the target layer when compatible and unlocked", () => {
  const layered = standard();
  layered.timeline.tracks.push({ track: 5, type: "video" });
  const onVideo = mediaPlacementCommand(layered, [media[0]], { start: 0, track: 5, makeClipId: ids() });
  assert.equal(onVideo.clip.track, 5);
  assert.equal(onVideo.clip.timeline_start, 0);
  const soundOnVideo = mediaPlacementCommand(layered, [media[2]], { durations, start: 0, track: 5, makeClipId: ids() });
  assert.equal(soundOnVideo.clip.track, 1, "audio falls back to the first audio layer");
  assert.equal(soundOnVideo.clip.timeline_start, 10);
});

test("unknown lengths, unsupported types and empty selections are rejected", () => {
  assert.throws(() => mediaPlacementCommand(standard(), [media[1]], { makeClipId: ids() }), /length/);
  assert.throws(() => mediaPlacementCommand(standard(), [media[3]], { makeClipId: ids() }), /cannot go on the timeline/);
  assert.throws(() => mediaPlacementCommand(standard(), [], { makeClipId: ids() }), /Select media/);
  assert.throws(() => mediaPlacementCommand(standard(), [media[0]], { start: "soon", makeClipId: ids() }), /number/);
});

test("placing at a time follows the edit mode like the donor insertFromLibrary", () => {
  const still = [media[0]];
  const inserted = mediaPlacementCommand(standard(), still, { start: 1, mode: "insert", makeClipId: ids() });
  // Landing inside clip a moves to its end; nothing after the insert point needs to ripple.
  assert.deepEqual(inserted, { type: "add_clip", clip: {
    id: "clip-1", type: "image", track: 0, media_id: "m-still", timeline_start: 2, in_time: 0, duration: 4 } });
  const busy = standard();
  busy.timeline.clips.push({ id: "late", type: "image", track: 0, media_id: "m-still", timeline_start: 5, duration: 1 });
  const rippled = mediaPlacementCommand(busy, still, { start: 1, mode: "insert", makeClipId: ids() });
  assert.deepEqual(rippled.commands[0], { type: "move_clip", clip_id: "late", timeline_start: 9, track: 0 });
  assert.equal(rippled.commands[1].clip.timeline_start, 2);
  const overwritten = mediaPlacementCommand(standard(), still, { start: 1, mode: "overwrite", makeClipId: ids() });
  assert.deepEqual(overwritten.commands[0], { type: "update_clip", clip_id: "a", patch: { duration: 1 } });
  assert.equal(overwritten.commands[1].clip.timeline_start, 1);
  const appended = mediaPlacementCommand(standard(), still, { mode: "overwrite", makeClipId: ids() });
  assert.equal(appended.type, "add_clip", "appending never edits existing clips");
});


test("duration cache follows the artifact when media IDs are reused", async () => {
  const { placementDuration } = await import("../../src/agent_rocko/ui/vme-media-placement.js");
  const cache = new Map([["old-artifact", 10], ["new-artifact", 3]]);
  assert.equal(placementDuration({ ...media[1], artifact_id: "new-artifact" }, cache), 3);
  assert.equal(placementDuration({ ...media[1], artifact_id: "unknown-artifact" }, cache), null);
});

test("metadata probe releases decoder and listeners exactly once, including cancellation", async () => {
  const { probeMediaDuration } = await import("../../src/agent_rocko/ui/vme-media-placement.js");
  const original = globalThis.document;
  let media;
  globalThis.document = { createElement: () => {
    media = new EventTarget(); media.duration = 3; media.loads = 0;
    media.removeAttribute = () => {};
    media.load = () => { media.loads++; media.dispatchEvent(new Event("error")); };
    return media;
  } };
  try {
    const result = probeMediaDuration("source", "video");
    media.dispatchEvent(new Event("loadedmetadata"));
    assert.equal(await result, 3);
    assert.equal(media.loads, 1, "cleanup errors must not trigger cleanup recursively");
    const abort = new AbortController();
    const stopped = probeMediaDuration("source", "audio", { signal: abort.signal });
    abort.abort();
    await assert.rejects(stopped, { name: "AbortError" });
    assert.equal(media.loads, 1);
  } finally { globalThis.document = original; }
});

test("mediaClipType is case-insensitive and negative start clamps to zero in overwrite mode", () => {
  assert.equal(mediaClipType({ media_type: "IMAGE/WEBP" }), "image");
  assert.equal(mediaClipType({ media_type: "VIDEO/MP4" }), "video");
  assert.equal(mediaClipType({ media_type: "AUDIO/WAV" }), "audio");
  const overwritten = mediaPlacementCommand(standard(), [media[0]], { start: -3, mode: "overwrite", makeClipId: ids() });
  const added = overwritten.type === "compound" ? overwritten.commands.find((c) => c.type === "add_clip") : overwritten;
  assert.equal(added.clip.timeline_start, 0);
});
