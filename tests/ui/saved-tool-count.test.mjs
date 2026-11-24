// Source314a (TRIAL16): a turn the page did not run itself takes its tool count from the turn's saved records.
import assert from "node:assert/strict";
import test from "node:test";
import { pathToFileURL } from "node:url";
const { createSavedToolCounter, activityHistory } = await import(process.env.AR_BACKGROUND_ACTIVITY_MODULE
  ? pathToFileURL(process.env.AR_BACKGROUND_ACTIVITY_MODULE).href
  : new URL("../../src/agent_rocko/ui/saved-chat-activity.js", import.meta.url).href);

const capsule = { capsuleId: "rocko", sessionId: "session-1" };
const KINDS = { "mediated_tool.prepared": ["tool", "accepted"], "mediated_tool.succeeded": ["tool", "completed"],
  "mediated_tool.failed": ["tool", "failed"], "mediated_model_turn.model_prepared": ["model", "accepted"],
  "mediated_model_turn.model_observed": ["model", "completed"] };
// A saved stream: one event type per sequence number (null = an event the view doesn't list).
function server(stream, requestId = "turn-1") {
  const calls = [];
  return { calls, stream, async invoke(path) {
    const query = new URL(path, "http://ar").searchParams;
    assert.equal(query.get("action"), "saved_chat_activity");
    assert.equal(query.get("request_id"), requestId);
    const after = Number(query.get("after_sequence"));
    calls.push(after);
    if (this.fail) throw new Error("unreadable");
    const next = Math.min(after + 16, this.stream.length);
    const entries = [];
    for (let sequence = after + 1; sequence <= next; sequence += 1) {
      const type = this.stream[sequence - 1];
      if (!type) continue;
      entries.push({ sequence, event_type: type, occurred_at_ns: sequence * 1e9, event_hash: "a".repeat(64),
        kind: KINDS[type][0], status: KINDS[type][1], label: type, detail: "" });
    }
    return { schema_version: 1, capsule_id: "rocko", session_id: "session-1", request_id: requestId,
      status: "completed", summary: "{}", entries, after_sequence: after, next_sequence: next,
      has_more: next < this.stream.length, stream_sequence: this.stream.length };
  } };
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const call = ["mediated_model_turn.model_prepared", "mediated_model_turn.model_observed", "mediated_tool.prepared",
  "mediated_tool.succeeded", null];

test("the count is one per tool call, read on from where the last read stopped, and unknown until read", async () => {
  const client = server([...call, ...call, ...call, ...call]);  // 20 events, 4 tool calls, two pages
  let now = 1000, changes = 0;
  const counter = createSavedToolCounter(client, () => { changes += 1; }, () => now);
  assert.equal(counter.count(capsule, "turn-1", false), null);  // Never a "0 tools" that isn't known.
  await settle();
  assert.deepEqual(client.calls, [0, 16]);
  assert.deepEqual(counter.count(capsule, "turn-1", false), { tools: 4, lastAtMs: 19000 });
  assert.equal(changes, 1);
  // Still running: nothing is read again for 15 seconds, then only what is new.
  client.stream.push(...call, "mediated_tool.prepared", "mediated_tool.failed");
  now += 14999;
  counter.count(capsule, "turn-1", false);
  await settle();
  assert.deepEqual(client.calls, [0, 16]);
  now += 1;
  counter.count(capsule, "turn-1", false);
  await settle();
  assert.deepEqual(client.calls, [0, 16, 20]);
  assert.deepEqual(counter.count(capsule, "turn-1", false), { tools: 6, lastAtMs: 27000 });  // A failed call counts once.
  // Ended: read to its end once more, and never again.
  now += 15000;
  counter.count(capsule, "turn-1", true);
  await settle();
  now += 60000;
  assert.deepEqual(counter.count(capsule, "turn-1", true), { tools: 6, lastAtMs: 27000 });
  await settle();
  assert.deepEqual(client.calls, [0, 16, 20, 27]);
});

test("a long turn is read a bounded number of pages at a time and goes on at once", async () => {
  const client = server(Array.from({ length: 16 * 20 }, (_, index) => index % 16 === 0 ? "mediated_tool.prepared" : null));
  let now = 0;
  const counter = createSavedToolCounter(client, () => {}, () => now);
  counter.count(capsule, "turn-1", true);
  await settle();
  assert.equal(client.calls.length, 16);
  assert.equal(counter.count(capsule, "turn-1", true).tools, 16);  // No wait: more is known to be there.
  await settle();
  assert.equal(client.calls.length, 20);
  assert.equal(counter.count(capsule, "turn-1", true).tools, 20);
  await settle();
  assert.equal(client.calls.length, 20);
});

test("records that can't be read show no count, keep what was read, and are tried again later", async () => {
  const client = server([...call]);
  client.fail = true;
  let now = 0;
  const counter = createSavedToolCounter(client, () => {}, () => now);
  counter.count(capsule, "turn-1", true);
  await settle();
  assert.equal(counter.count(capsule, "turn-1", true), null);
  await settle();
  assert.equal(client.calls.length, 1);  // Not hammered.
  client.fail = false;
  now += 15000;
  counter.count(capsule, "turn-1", true);
  await settle();
  assert.deepEqual(counter.count(capsule, "turn-1", true), { tools: 1, lastAtMs: 4000 });
  // Another chat's turn of the same id is another count; a disposed counter reads nothing.
  assert.equal(counter.count({ capsuleId: "other", sessionId: "session-1" }, "turn-1", true), null);
  counter.dispose();
});

test("a saved turn with an answer carries the time it ended", () => {
  const turn = { requestId: "t", submittedAtNs: 2e9, lastSequence: 9, status: "completed" };
  const [plain] = activityHistory({ turns: [turn] });
  assert.equal(Object.hasOwn(plain, "endedAtMs"), false);
  const [answered] = activityHistory({ turns: [{ ...turn, assistant: { occurredAtNs: 5e9 } }] });
  assert.equal(answered.endedAtMs, 5000);
  assert.equal(answered.saved, true);
});
