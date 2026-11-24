import assert from "node:assert/strict";
import test from "node:test";

import {
  addLayerCommand, canDeleteLayer, formatVolume, isClipLocked, layerAudibility, layerDeleteCommand,
  layerDisplayName, layerDuplicateCommand, layerMix, layerMoveCommand, layerSettingsCommand,
  layerToggleCommand, nextLayerNumber, orderedLayers
} from "../../src/agent_rocko/ui/vme-layers.js";

function project(tracks, clips = []) {
  return { timeline: { tracks, clips } };
}

const base = () => project([
  { track: 2, type: "text", name: "Text" },
  { track: 0, type: "video", name: "Video" },
  { track: 1, type: "audio", name: "Audio" }
], [
  { id: "a", track: 0, type: "video" },
  { id: "b", track: 0, type: "video" },
  { id: "c", track: 1, type: "audio" }
]);

test("layers are ordered by number and new layers take the next free number", () => {
  const value = base();
  assert.deepEqual(orderedLayers(value).map((item) => item.track), [0, 1, 2]);
  assert.deepEqual(addLayerCommand(value, "video"),
    { type: "add_track", track: { track: 3, type: "video", name: "Video 2" } });
  assert.equal(addLayerCommand(value, "audio").track.name, "Audio 2");
  assert.throws(() => addLayerCommand(value, "subtitle"));
  const full = project([{ track: 200, type: "video" }, { track: 0, type: "audio" }]);
  assert.equal(nextLayerNumber(full), 1);
});

test("moving swaps neighbours but never moves text layers (donor rule)", () => {
  const value = base();
  assert.deepEqual(layerMoveCommand(value, 1, -1), {
    type: "renumber_tracks", mapping: [{ from: 1, to: 0 }, { from: 0, to: 1 }]
  });
  assert.equal(layerMoveCommand(value, 0, -1), null, "top layer cannot move up");
  assert.equal(layerMoveCommand(value, 1, 1), null, "cannot swap with a text layer");
  assert.equal(layerMoveCommand(value, 2, -1), null, "text layers keep their place");
});

test("duplicate inserts below the source, shifting later layers when needed", () => {
  const value = base();
  let counter = 0;
  const command = layerDuplicateCommand(value, 0, () => `copy-${++counter}`);
  assert.deepEqual(command, {
    type: "compound",
    commands: [
      { type: "renumber_tracks", mapping: [{ from: 1, to: 2 }, { from: 2, to: 3 }] },
      { type: "duplicate_track", track: 0, to_track: 1, clip_ids: ["copy-1", "copy-2"] }
    ]
  });
  const gap = project([{ track: 0, type: "video" }, { track: 5, type: "audio" }], [{ id: "a", track: 0 }]);
  assert.deepEqual(layerDuplicateCommand(gap, 0, () => "x"),
    { type: "duplicate_track", track: 0, to_track: 1, clip_ids: ["x"] });
  assert.equal(layerDuplicateCommand(value, 2, () => "x"), null, "text layers are not duplicated");
  assert.throws(() => layerDuplicateCommand(project([{ track: 199, type: "video" }, { track: 200, type: "video" }]), 199, () => "x"));
  assert.throws(() => layerDuplicateCommand(project([{ track: 200, type: "video" }]), 200, () => "x"), RangeError,
    "the last layer number has no free slot below it");
});

test("the last video layer cannot be deleted; delete cascades its clips", () => {
  const value = base();
  assert.equal(canDeleteLayer(value, 0), false);
  assert.throws(() => layerDeleteCommand(value, 0));
  assert.deepEqual(layerDeleteCommand(value, 1), { type: "remove_track", track: 1, cascade: true });
  const two = project([{ track: 0, type: "video" }, { track: 3, type: "video" }]);
  assert.equal(canDeleteLayer(two, 3), true);
});

test("toggles, settings, lock checks and display helpers", () => {
  const track = { track: 4, type: "audio", muted: true, volume: 0.5 };
  assert.deepEqual(layerToggleCommand(track, "muted"), { type: "update_track", track: 4, patch: { muted: false } });
  assert.deepEqual(layerToggleCommand(track, "solo"), { type: "update_track", track: 4, patch: { solo: true } });
  assert.throws(() => layerToggleCommand(track, "type"));
  assert.deepEqual(layerSettingsCommand(4, { opacity: 0.3 }), { type: "update_track", track: 4, patch: { opacity: 0.3 } });
  assert.equal(layerMix({ opacity: 2, blend_mode: "dissolve", quality: "loud" }).blendMode, "normal");
  assert.equal(formatVolume(1), "+0.0 dB");
  assert.equal(formatVolume(0), "Silent");
  assert.equal(formatVolume(0.5), "-6.0 dB");
  assert.equal(layerDisplayName({ track: 3, type: "video" }), "Video 3");
  const locked = project([{ track: 0, type: "video", locked: true }], [{ id: "a", track: 0 }]);
  assert.equal(isClipLocked(locked, locked.timeline.clips[0]), true);
  assert.equal(isClipLocked(base(), { track: 0 }), false);
});

test("solo dims other layers exactly like the donor", () => {
  const value = project([
    { track: 0, type: "video", solo: true }, { track: 1, type: "video" }, { track: 2, type: "audio" }
  ]);
  assert.equal(layerAudibility(value, value.timeline.tracks[1]).hidden, true);
  assert.equal(layerAudibility(value, value.timeline.tracks[0]).hidden, false);
  assert.equal(layerAudibility(value, value.timeline.tracks[2]).silenced, false);
  value.timeline.tracks[2].solo = true;
  assert.equal(layerAudibility(value, value.timeline.tracks[0]).silenced, true, "audio solo silences video audio");
});
