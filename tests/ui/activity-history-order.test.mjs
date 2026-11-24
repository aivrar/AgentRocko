import assert from "node:assert/strict";
import test from "node:test";
import { pathToFileURL } from "node:url";

const moduleUrl = process.env.AR_ACTIVITY_HISTORY_TEST_MODULE
  ? pathToFileURL(process.env.AR_ACTIVITY_HISTORY_TEST_MODULE).href
  : new URL("../../src/agent_rocko/ui/saved-chat-activity.js", import.meta.url).href;
const { activityHistory } = await import(moduleUrl);

test("an earlier refused send stays in history without replacing a later completed turn", () => {
  const refused = { requestId: "refused", status: "failed", startedAtMs: 100, entries: [] };
  const snapshot = { turns: [{ requestId: "completed", status: "completed", submittedAtNs: 200_000_000, lastSequence: 4 }],
    activityTurns: [refused] };
  const history = activityHistory(snapshot);
  assert.deepEqual(history.map((turn) => turn.requestId), ["refused", "completed"]);
  assert.equal(history.at(-1).status, "completed");
  assert.equal(history[0], refused);
  assert.deepEqual(snapshot.activityTurns, [refused]);
});

test("a newly refused send remains the latest activity after an older saved turn", () => {
  const refused = { requestId: "refused", status: "failed", startedAtMs: 300, entries: [] };
  const snapshot = { turns: [{ requestId: "completed", status: "completed", submittedAtNs: 200_000_000, lastSequence: 4 }],
    activityTurns: [refused] };
  assert.deepEqual(activityHistory(snapshot).map((turn) => turn.requestId), ["completed", "refused"]);
});
