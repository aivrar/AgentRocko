import assert from "node:assert/strict";
import test from "node:test";
import { liveTimelineView } from "../../src/agent_rocko/ui/vme-live-preview.js";

const artifact = `sha256:${"a".repeat(64)}`;
function project() {
  return { output: { width: 640, height: 360 }, media_bin: [{ media_id: "source", artifact_id: artifact, display_name: "Take" }],
    timeline: { tracks: [{ track: 0, type: "video" }, { track: 1, type: "audio" }, { track: 2, type: "text" }],
      clips: [
        { id: "first", type: "video", track: 0, media_id: "source", timeline_start: 3, in_time: 2, out_time: 6 },
        { id: "second", type: "image", track: 0, media_id: "source", timeline_start: 7, duration: 2 },
        { id: "sound", type: "audio", track: 1, media_id: "source", timeline_start: 1, duration: 9, volume: 0 },
        { id: "caption", type: "text", track: 2, timeline_start: 4, duration: 2, text: "Caption", text_style: { font_size: 32 } }
      ], transition_pairs: [{ from_clip_id: "first", to_clip_id: "second", type: "fade", duration: 0.5 }] } };
}

test("live view preserves absolute gaps, source trims, transitions and audio/text extents", () => {
  const source = project(); const before = structuredClone(source); const view = liveTimelineView(source);
  assert.equal(view.visual[0].startAt, 3);
  assert.equal(view.visual[0].inTime, 2);
  assert.equal(view.visual[0].outTime, 6);
  assert.equal(view.visual[0].duration, 4);
  assert.equal(view.visual[0].ref, artifact);
  assert.equal(view.visual[1].mediaType, "image");
  assert.equal(view.transitions[0].type, "fade");
  assert.equal(view.audio[0].volume, 0);
  assert.equal(view.text[0].style.font_size, 32);
  assert.equal(view.duration, 10);
  assert.deepEqual(source, before, "Preview cannot mutate the saved project.");
});

test("track solo, explicit zero and legacy clip mixes follow renderer semantics", () => {
  const source = project();
  Object.assign(source.timeline.tracks[0], { opacity: 0, volume: 0, blend_mode: "screen" });
  source.timeline.tracks[1].solo = true;
  let view = liveTimelineView(source);
  assert.equal(view.visual[0].trackMuted, true);
  assert.equal(view.visual[0].trackOpacity, 0);
  assert.equal(view.visual[0].trackVolume, 0);
  assert.equal(view.visual[0].blendMode, "screen");
  assert.equal(view.audio[0].trackMuted, false);
  delete source.timeline.tracks[1].solo;
  source.timeline.tracks[2].solo = true;
  view = liveTimelineView(source);
  assert.equal(view.visual[0].trackOpacity, 0);
  assert.equal(view.visual[0].trackMuted, true);
  assert.equal(view.text[0].trackOpacity, 1);
  delete source.timeline.tracks[2].solo;
  source.timeline.clips[2].track_muted = true;
  assert.equal(liveTimelineView(source).audio[0].trackMuted, true);
});

test("preview rejects unresolved media and external URLs instead of using donor paths", () => {
  const source = project(); source.media_bin = [];
  assert.throws(() => liveTimelineView(source), /missing its media artifact/);
  source.media_bin = [{ media_id: "source", artifact_id: "https://example.com/video.mp4" }];
  assert.throws(() => liveTimelineView(source), /missing its media artifact/);
});

test("live view indexes transition pairs while preserving first-match precedence", () => {
  const source = project();
  source.timeline.transitions = [
    { id: "legacy-first", from_clip_id: "first", to_clip_id: "second", type: "dissolve", duration: 0.8 }
  ];
  const view = liveTimelineView(source);
  assert.equal(view.transitions.length, 1);
  assert.equal(view.transitions[0].type, "dissolve");
  assert.equal(view.transitions[0].duration, 0.8);
});
