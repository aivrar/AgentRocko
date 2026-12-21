import assert from "node:assert/strict";
import test from "node:test";

import { editModeMoveCommand, insertStart, normalizeEditMode } from "../../src/agent_rocko/ui/vme-edit-modes.js";

const image = (id, start, duration, track = 0) => ({ id, type: "image", track, media_id: "m", timeline_start: start, duration });
const project = (clips, transitions = []) => ({ timeline: { tracks: [{ track: 0, type: "video" }, { track: 1, type: "video" }],
  clips, transitions, transition_pairs: [] } });
const ids = () => { let next = 0; return () => `cut-${++next}`; };

test("modes default to the donor Overwrite", () => {
  assert.equal(normalizeEditMode("insert"), "insert");
  assert.equal(normalizeEditMode("ripple"), "overwrite");
  assert.equal(insertStart([{ start: 0, end: 2 }], 1), 2);
  assert.equal(insertStart([{ start: 0, end: 2 }], 2), 2);
});

test("free slides to the next gap that fits", () => {
  const p = project([image("a", 0, 2), image("b", 3, 2), image("c", 0, 2, 1)]);
  assert.deepEqual(editModeMoveCommand(p, p.timeline.clips[2], 1, 0, "free", ids()),
    { type: "move_clip", clip_id: "c", timeline_start: 5, track: 0 });
});

test("insert leaves the clip it lands in and ripples later clips right", () => {
  const p = project([image("a", 0, 2), image("b", 3, 2), image("c", 0, 2, 1)]);
  assert.deepEqual(editModeMoveCommand(p, p.timeline.clips[2], 1, 0, "insert", ids()), { type: "compound", commands: [
    { type: "move_clip", clip_id: "c", timeline_start: 2, track: 0 },
    { type: "move_clip", clip_id: "b", timeline_start: 5, track: 0 }
  ] });
});

test("overwrite trims, splits or removes what the clip covers", () => {
  const trim = project([image("a", 0, 2), image("b", 3, 2), image("c", 0, 2, 1)]);
  assert.deepEqual(editModeMoveCommand(trim, trim.timeline.clips[2], 1, 0, "overwrite", ids()), { type: "compound", commands: [
    { type: "move_clip", clip_id: "c", timeline_start: 1, track: 0 },
    { type: "update_clip", clip_id: "a", patch: { duration: 1 } }
  ] });
  const split = project([image("a", 0, 6), image("c", 0, 2, 1)]);
  const command = editModeMoveCommand(split, split.timeline.clips[1], 2, 0, "overwrite", ids());
  assert.deepEqual(command.commands.map((item) => item.type), ["move_clip", "update_clip", "add_clip", "update_clip"]);
  assert.deepEqual(command.commands[1], { type: "update_clip", clip_id: "a", patch: { duration: 2 } });
  assert.equal(command.commands[2].clip.id, "cut-1");
  assert.deepEqual(command.commands[3], { type: "update_clip", clip_id: "cut-1",
    patch: { timeline_start: 4, in_time: 4, duration: 2 } });
  const cover = project([image("a", 1, 1), image("c", 0, 3, 1)]);
  assert.deepEqual(editModeMoveCommand(cover, cover.timeline.clips[1], 0, 0, "overwrite", ids()).commands[1],
    { type: "remove_clip", clip_id: "a" });
  const untouched = project([image("a", 0, 2), image("c", 5, 1, 1)]);
  assert.equal(editModeMoveCommand(untouched, untouched.timeline.clips[1], 5, 0, "overwrite", ids()).type, "move_clip");
});

test("overwrite refuses to split a clip that has transitions", () => {
  const p = project([image("a", 0, 6), image("b", 6, 2), image("c", 0, 2, 1)],
    [{ id: "t", type: "fade", duration: 0.5, from_clip_id: "a", to_clip_id: "b" }]);
  assert.throws(() => editModeMoveCommand(p, p.timeline.clips[2], 2, 0, "overwrite", ids()), /transitions/);
});

test("multi-clip selection and deletion follow the donor rules", async () => {
  const { toggleSelection, rangeSelection, deleteClipsCommand } = await import("../../src/agent_rocko/ui/vme-edit-modes.js");
  const p = project([image("a", 0, 1), image("b", 1, 1), image("c", 2, 1), image("d", 0, 1, 1)]);
  assert.deepEqual([...toggleSelection(new Set(), "a", "c")], ["a", "c"]);
  assert.deepEqual([...toggleSelection(new Set(["a", "c"]), "a", "c")], ["a"]);
  assert.deepEqual([...toggleSelection(new Set(["a"]), "a", "a")], ["a"], "the focused clip stays selected");
  assert.deepEqual([...rangeSelection(p, "c", "a")].sort(), ["a", "b", "c"]);
  assert.deepEqual([...rangeSelection(p, "a", "d")].sort(), ["a", "d"], "other layers: just the two clips");
  assert.deepEqual(deleteClipsCommand(p, ["a", "c", "d"], new Set([1])), { type: "compound", commands: [
    { type: "remove_clip", clip_id: "c" }, { type: "remove_clip", clip_id: "a" }] });
  assert.equal(deleteClipsCommand(p, ["d"], new Set([1])), null);
});


test("insert resolves unsorted overlapping spans and stationary drops do not edit neighbours", () => {
  assert.equal(insertStart([{ start: 1, end: 5 }, { start: 0, end: 2 }], 0.5), 5);
  const p = project([image("a", 0, 3), image("b", 0, 2)]);
  for (const mode of ["insert", "overwrite", "free"]) {
    assert.equal(editModeMoveCommand(p, p.timeline.clips[1], 0, 0, mode, ids()), null);
  }
  const p2 = project([image("a", 0, 6), image("b", 0, 1, 1)]);
  assert.doesNotThrow(() => editModeMoveCommand(p2, p2.timeline.clips[1], 0.04, 0, "overwrite", ids()));
});

test("group moves preserve time and layer offsets, clamp together and validate every layer", async () => {
  const { editModeGroupMoveCommand: move } = await import("../../src/agent_rocko/ui/vme-edit-modes.js");
  const p = project([image("a", 1, 2), image("b", 4, 1, 1)]);
  const selected = ["a", "b"];
  assert.deepEqual(move(p, p.timeline.clips[1], selected, 0, 1, "overwrite", ids()).commands,
    [{ type: "move_clip", clip_id: "a", timeline_start: 0, track: 0 },
     { type: "move_clip", clip_id: "b", timeline_start: 3, track: 1 }]);
  assert.equal(move(p, p.timeline.clips[0], selected, 1, 0, "insert", ids()), null);
  assert.throws(() => move(p, p.timeline.clips[0], selected, 2, 1, "free", ids()), /matching/);
  p.timeline.tracks[1].locked = true;
  assert.throws(() => move(p, p.timeline.clips[0], selected, 2, 0, "free", ids()), /Unlock/);
  p.timeline.tracks[1].locked = false;
  p.timeline.tracks[1].type = "audio";
  assert.throws(() => move(p, p.timeline.clips[0], selected, 2, 0, "free", ids()), /matching/);
});

test("group Free resolves collisions across layers; Insert ripples only outsiders", async () => {
  const { editModeGroupMoveCommand: move } = await import("../../src/agent_rocko/ui/vme-edit-modes.js");
  const p = project([image("a", 0, 1), image("b", 0, 1, 1), image("x", 2, 2), image("y", 3, 3, 1)]);
  const free = move(p, p.timeline.clips[0], ["a", "b"], 2, 0, "free", ids());
  assert.deepEqual(free.commands.map((c) => c.timeline_start), [6, 6]);
  const insert = move(p, p.timeline.clips[0], ["a", "b"], 2, 0, "insert", ids());
  assert.deepEqual(insert.commands.map((c) => [c.clip_id, c.timeline_start]), [["a", 2], ["b", 2], ["x", 3], ["y", 4]]);
});

test("group Overwrite cuts disjoint intervals in a long clip without consuming the gap", async () => {
  const { editModeGroupMoveCommand: move } = await import("../../src/agent_rocko/ui/vme-edit-modes.js");
  const p = project([image("long", 0, 10), image("a", 0, 1, 1), image("b", 4, 1, 1)]);
  const result = move(p, p.timeline.clips[1], ["a", "b"], 2, 0, "overwrite", ids());
  const updates = result.commands.filter((c) => c.type === "update_clip" && c.clip_id === "long");
  assert.deepEqual(updates.map((c) => c.patch.duration), [6, 2]);
  assert.deepEqual(result.commands.filter((c) => c.type === "move_clip").map((c) => c.timeline_start), [2, 6]);
  assert.equal(p.timeline.clips[0].duration, 10, "builder never mutates the loaded project");
});

test("group overwrite keeps a long clip's fade-out only on its last piece", async () => {
  const { editModeGroupMoveCommand } = await import("../../src/agent_rocko/ui/vme-edit-modes.js");
  const p = project([
    { ...image("long", 0, 10), outro: { type: "fade", duration: 0.5 } },
    image("s1", 2, 1, 1), image("s2", 6, 1, 1)
  ]);
  const command = editModeGroupMoveCommand(p, p.timeline.clips[1], ["s1", "s2"], 2, 0, "overwrite", ids());
  const added = command.commands.filter((item) => item.type === "add_clip").map((item) => item.clip);
  // Right to left: cut-1 becomes the 7-10 s tail, cut-2 the 3-6 s inner piece.
  assert.deepEqual(added.map((clip) => [clip.id, "outro" in clip]), [["cut-1", true], ["cut-2", false]]);
});

test("insert mode rejects moves whose rippled clips would exceed 24 hours", () => {
  const p = project([image("tail", 86395, 4, 0), image("mover", 0, 5, 1)]);
  assert.throws(
    () => editModeMoveCommand(p, p.timeline.clips[1], 0, 0, "insert", ids()),
    /24 hours/
  );
});
