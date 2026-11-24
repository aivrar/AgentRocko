import assert from "node:assert/strict";
import test from "node:test";
import {PERMISSION_LEVELS, permissionLevelLines} from "../../src/agent_rocko/ui/conversation-client.js";

test("perm-levels: the card names each permission level a save changes, in plain words", () => {
  assert.deepEqual(PERMISSION_LEVELS.map(([value]) => value), ["read_only", "ask", "ask_risky", "full_auto"]);
  const saved = { orchestrator_levels: { rocko: "ask" }, ask_before_raising_level: true };
  const proposed = { orchestrator_levels: { rocko: "full_auto", "sub-1": "read_only" }, orchestrator_level_default: "ask_risky" };
  const lines = permissionLevelLines(saved, proposed);
  assert.deepEqual(lines, [
    "Changes the permission level of Rocko to Full auto (now Ask before actions)",
    "Changes the permission level of the orchestrator sub-1 to Read only (now not set)",
    "Changes the permission level for new orchestrators to Ask only for risky actions (now not set)",
    "Turns off: Ask me before an agent raises a permission level"]);
  assert.ok(lines.every((line) => !/capsule/i.test(line)));
  assert.deepEqual(permissionLevelLines(saved, saved), []);
});
