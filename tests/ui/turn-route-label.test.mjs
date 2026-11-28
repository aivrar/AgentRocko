// Source308c (auditor item c): the label under a responding Rocko names the call running in this turn. It never
// carries the last turn's model, never shows the raw "configured-default", and follows a backup to another route.
import assert from "node:assert/strict";
import test from "node:test";

import { ConversationClient } from "../../src/agent_rocko/ui/conversation-client.js";
import { conversationModelMetadata as modelIdentity, replyModelParts } from "../../src/agent_rocko/ui/saved-chat-activity.js";

const conversationModelMetadata = snapshot => replyModelParts(modelIdentity(snapshot)).join(" · ");

class Orchestrators {
  async resolveCapsule(capsuleId) {
    return Object.freeze({ capsuleId, sessionId: `session-${capsuleId}`, capsuleKind: "master_orchestrator",
      status: "active", revision: 1, name: "Rocko", projectIds: Object.freeze([]) });
  }
}

const step = (sequence, id, status, model, providerId) => ({ sequence, eventType: "activity.progress",
  data: { delta: "", observed_model: null, finish_reason: null, activity: { activity_id: id, kind: "model", status,
    label: "Model · step", elapsed_ms: status === "completed" ? 5 : null,
    detail: JSON.stringify({ model, reasoning_effort: null, provider_id: providerId,
      reasoning_source: providerId.endsWith("-cli") ? "cli_default" : "default" }) } } });
const delta = (sequence, text, observed) => ({ sequence, eventType: "content.delta",
  data: { delta: text, observed_model: observed, finish_reason: null } });

function savedTurn(requestId, first, observed) {
  return { request_id: requestId, first_sequence: first, last_sequence: first + 3, submitted_at_ns: first,
    status: "completed", user: { sequence: first, occurred_at_ns: first, content: "Hello" },
    assistant: { sequence: first + 3, occurred_at_ns: first + 3, content: "Hi" },
    result: { observed_model: observed, finish_reason: "stop", usage: { prompt_tokens: 2, completion_tokens: 3,
      total_tokens: 5 }, latency_ms: 12.5, time_to_first_token_ms: 3.5, response_sha256: "b".repeat(64) },
    pause: null, failure: null };
}

function transcript(turns) {
  const last = turns.length ? turns.at(-1).last_sequence : 0;
  return { schema_version: 1, capsule_id: "rocko", session_id: "session-rocko", stream_sequence: last,
    stream_head_sha256: last ? "a".repeat(64) : null, turns, has_older: false, older_before_sequence: null,
    has_newer: false, newer_after_sequence: null };
}

test("a second turn on another route never shows the first turn's model, and follows its backup", async () => {
  const saved = [];
  const labels = [];
  let client, handle;
  const look = () => labels.push(conversationModelMetadata(client.state(handle)));
  const turns = {
    // The first turn runs on an endpoint model.
    "turn-one": [step(1, "model-1", "running", "model-a", "deepseek"), delta(2, "A", "model-a"),
      step(3, "model-1", "completed", "model-a", "deepseek")],
    // The second runs on a CLI login that reports its model later, then a backup moves it to another route.
    "turn-two": [step(1, "model-1", "running", "configured-default", "xai.grok-cli"), delta(2, "B", "grok-4.7"),
      step(3, "model-1", "completed", "grok-4.7", "xai.grok-cli"), step(4, "model-2", "running", "model-c", "deepseek"),
      delta(5, "C", "model-c"), step(6, "model-2", "completed", "model-c", "deepseek")],
  };
  const app = {
    invoke: async () => transcript(saved),
    async stream(_path, options) {
      const requestId = options.body.request_id;
      look();  // started, before any event of this turn
      for (const event of turns[requestId]) {
        options.onEvent(event);
        look();
      }
      saved.push(savedTurn(requestId, saved.length * 4 + 1, turns[requestId].at(-2).data.observed_model));
      return { result: { session_id: "session-rocko", request_id: requestId, status: "completed",
        result: { content: "Hi" }, context: {}, replayed: false }, eventCount: turns[requestId].length };
    }
  };
  const ids = ["turn-one", "turn-two"];
  client = new ConversationClient({ applicationClient: app, orchestratorClient: new Orchestrators(),
    requestIdFactory: () => ids.shift() });
  handle = await client.open("rocko");
  await client.send(handle, "First");
  assert.equal(client.state(handle).error, null);
  labels.length = 0;
  await client.send(handle, "Second");
  assert.equal(client.state(handle).error, null, "a backup to another model doesn't break the stream");
  assert.equal(client.state(handle).phase, "ready");
  assert.ok(labels.every((label) => !label.includes("model-a")), `the first turn's model shown: ${labels}`);
  assert.ok(labels.every((label) => !label.includes("configured-default")), `raw default shown: ${labels}`);
  assert.equal(labels[0], "", "nothing is known about this turn's call before its first step");
  assert.equal(labels[1], "Grok · Account default");  // the route chosen
  assert.equal(labels[2], "Grok · grok-4.7");  // the model the CLI reported
  // The backup's step starts: its route is shown at once, not the model the earlier call reported.
  assert.ok(labels[4].startsWith("model-c"), `the backup's route isn't followed: ${labels[4]}`);
  assert.ok(labels.slice(4).every((label) => label.startsWith("model-c")), `${labels}`);
  client.disposeAll();
});

test("a call whose provider falls back to another model mid-reply is followed, not ended", async () => {
  // An endpoint's own fallback answers with another model inside one call: no new step, only the reported model.
  const events = [step(1, "model-1", "running", "model-a", "deepseek"), delta(2, "A", "model-a"),
    delta(3, "B", "model-b"), step(4, "model-1", "completed", "model-b", "deepseek")];
  const labels = [];
  const saved = [];
  let client, handle;
  const app = {
    invoke: async () => transcript(saved),
    async stream(_path, options) {
      for (const event of events) {
        options.onEvent(event);
        labels.push(conversationModelMetadata(client.state(handle)));
      }
      saved.push(savedTurn("fallback", 1, "model-b"));
      return { result: { session_id: "session-rocko", request_id: "fallback", status: "completed",
        result: { content: "Hi" }, context: {}, replayed: false }, eventCount: events.length };
    }
  };
  client = new ConversationClient({ applicationClient: app, orchestratorClient: new Orchestrators(),
    requestIdFactory: () => "fallback" });
  handle = await client.open("rocko");
  await client.send(handle, "Hello");
  assert.equal(client.state(handle).error, null, "the fallback's model doesn't end the stream");
  assert.ok(labels[1].startsWith("model-a") && labels[2].startsWith("model-b"), `${labels}`);
  client.disposeAll();
});

const chatModel = (sequence, label, detail = "", status = "running") => ({ sequence, eventType: "activity.progress",
  data: { delta: "", observed_model: null, finish_reason: null, activity: { activity_id: "chat-model", kind: "model",
    status, label, detail, elapsed_ms: status === "running" ? null : 5 } } });

async function labelsFor(requestId, events) {
  const labels = [];
  const saved = [];
  let client, handle;
  const app = {
    invoke: async () => transcript(saved),
    async stream(_path, options) {
      for (const event of events) {
        options.onEvent(event);
        labels.push(conversationModelMetadata(client.state(handle)));
      }
      saved.push(savedTurn(requestId, 1, "x"));
      return { result: { session_id: "session-rocko", request_id: requestId, status: "completed",
        result: { content: "Hi" }, context: {}, replayed: false }, eventCount: events.length };
    }
  };
  client = new ConversationClient({ applicationClient: app, orchestratorClient: new Orchestrators(),
    requestIdFactory: () => requestId });
  handle = await client.open("rocko");
  await client.send(handle, "Hello");
  assert.equal(client.state(handle).error, null);
  client.disposeAll();
  return labels;
}

test("a call switching between thinking and writing keeps the model it reported", async () => {
  // model_provider and native_cli_provider send "chat-model" (kind model, running, no detail) on each switch, and a
  // mediated step may repeat its own running row. Neither is a new call, so the label stays on the reported model.
  // The CLI reports its model before its first state switch.
  const mediated = await labelsFor("mediated", [step(1, "model-1", "running", "configured-default", "xai.grok-cli"),
    delta(2, "", "grok-4.7"), chatModel(3, "Thinking"), delta(4, "A", "grok-4.7"), chatModel(5, "Writing"),
    step(6, "model-1", "running", "configured-default", "xai.grok-cli"), delta(7, "B", "grok-4.7"),
    step(8, "model-1", "completed", "grok-4.7", "xai.grok-cli")]);
  assert.ok(mediated.slice(1).every((label) => label.startsWith("Grok · grok-4.7")), `${mediated}`);
  // A direct chat: model_harness_runtime's "Requesting model" names the requested model, the provider's switches
  // reuse that row's id with no detail, and a backup call requests another model under the same id.
  const request = (sequence, model) => chatModel(sequence, "Requesting model",
    JSON.stringify({ provider_id: "deepseek", requested_model: model, reasoning_effort: "high", reasoning_source: "configured" }));
  const direct = await labelsFor("direct", [request(1, "model-a"), chatModel(2, "Thinking"), delta(3, "A", "model-a"),
    chatModel(4, "Writing"), chatModel(5, "Thinking"), request(6, "model-b"), chatModel(7, "Thinking"),
    delta(8, "B", "model-b"), chatModel(9, "Model response received",
      JSON.stringify({ provider_id: "deepseek", requested_model: "model-b" }), "completed")]);
  // The call's finished row names its requested model too; it ends the call, it doesn't start one.
  assert.deepEqual(direct.map((label) => label.split(" · ")[0]),
    ["model-a", "model-a", "model-a", "model-a", "model-a", "model-b", "model-b", "model-b", "model-b"]);
  assert.ok(direct.slice(0, -1).every(label => label.endsWith("Reasoning: High")), `${direct}`);
});
