// Source309b (auditor item 1 part B): the follow-up card and its one press. The server decides everything; the page
// shows what it says and sends back only the card's id with the message the server saved for it.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import { ConversationClient } from "../../src/agent_rocko/ui/conversation-client.js";

const ID = "fu-" + "a".repeat(40);
const PRESS = "follow-up-" + "a".repeat(40) + "-1";
const REASON = "The review asked for a test of the empty-input case.";
const row = (changes = {}) => ({ suggestion_id: ID, reason: REASON, summary: "Workflow successor: 2 worker steps, 2 reviews.",
  state: "open", mode: "full_auto", press_request_id: PRESS, press_prompt: "Start this follow-up: " + REASON, ...changes });

function card(followUp, onStart = null) {
  const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  const start = source.indexOf("function conversationTurn(");
  const end = source.indexOf("\nfunction sameConversationTurns(", start);
  assert.ok(start > 0 && end > start);
  const element = (tag, className, textContent) => ({ tag, className, textContent, children: [], dataset: {},
    listeners: {}, append(...children) { this.children.push(...children); },
    addEventListener(event, handler) { this.listeners[event] = handler; } });
  const context = vm.createContext({ element, humanizeToken: (value) => value,
    conversationMessage: (role, content) => element("div", role, content),
    requestFailureTitle: () => "Model run failed", requestFailureExplanation: () => "Provider failed",
    renderChatArtifactActions: () => null });
  vm.runInContext(source.slice(start, end), context);
  // A result turn whose reply failed renders with the fewest page helpers; the card is the same on any turn.
  const turn = { requestId: "result-turn", status: "failed", assistant: null, failure: { errorCode: "provider_failed" },
    notification: { workflowId: "first", status: "blocked", content: "{}" }, followUps: [followUp] };
  const rendered = context.conversationTurn(turn, null, null, null, onStart);
  return rendered.children.find((node) => node.dataset.followUpSuggestion === ID);
}
const texts = (node) => node.children.map((child) => child.textContent);
const button = (node) => node.children.find((child) => child.tag === "button");
const shown = { suggestionId: ID, reason: REASON, summary: "Workflow successor: 2 worker steps, 2 reviews.",
  state: "open", mode: "full_auto", detail: null };

test("the card shows the reason, what would start, and a button that names its mode and fires once", () => {
  const pressed = [];
  const open = card(shown, (id) => pressed.push(id));
  assert.deepEqual(texts(open), ["Follow-up: " + REASON, shown.summary, "Start it (Full auto)"]);
  button(open).listeners.click();
  assert.deepEqual(pressed, [ID]);
  assert.equal(button(open).disabled, true);
  assert.equal(button(card({ ...shown, mode: null }, () => {})).textContent, "Start it (Guided)");
  assert.equal(button(card({ ...shown, state: "pressed" }, () => {})).textContent, "Starting…");
  // A refused attempt says why, and the card can be pressed again.
  const refused = card({ ...shown, detail: "the project is gone" }, () => {});
  assert.deepEqual(texts(refused).slice(2), ["Can't start: the project is gone", "Start it (Full auto)"]);
  // Started and expired cards have no button; neither does a page that can't send.
  for (const [state, line] of [["started", "Started"], ["expired", "Expired: the request it belongs to has ended."]]) {
    const done = card({ ...shown, state }, assert.fail);
    assert.deepEqual(texts(done).slice(2), [line]);
    assert.equal(button(done), undefined);
  }
  assert.equal(button(card(shown)), undefined);
});

class Orchestrators {
  async resolveCapsule(capsuleId) {
    return Object.freeze({ capsuleId, sessionId: `session-${capsuleId}`, capsuleKind: "master_orchestrator",
      status: "active", revision: 1, name: "Rocko", projectIds: Object.freeze([]) });
  }
}

function savedTurn(requestId, first, extra = {}) {
  return { request_id: requestId, first_sequence: first, last_sequence: first + 3, submitted_at_ns: first,
    status: "completed", user: { sequence: first, occurred_at_ns: first, content: "Hello" },
    assistant: { sequence: first + 3, occurred_at_ns: first + 3, content: "Hi" },
    result: { observed_model: "model-a", finish_reason: "stop", usage: { prompt_tokens: 2, completion_tokens: 3,
      total_tokens: 5 }, latency_ms: 12.5, time_to_first_token_ms: 3.5, response_sha256: "b".repeat(64) },
    pause: null, failure: null, ...extra };
}

function transcript(turns) {
  const last = turns.length ? turns.at(-1).last_sequence : 0;
  return { schema_version: 1, capsule_id: "rocko", session_id: "session-rocko", stream_sequence: last,
    stream_head_sha256: last ? "a".repeat(64) : null, turns, has_older: false, older_before_sequence: null,
    has_newer: false, newer_after_sequence: null };
}

test("the press is the person's ordinary message: the saved text and request id, plus only the card's id", async () => {
  let state = "open";
  const saved = [];
  const sent = [];
  const turns = () => [savedTurn("first", 1, { follow_ups: [row({ state })] }), ...saved];
  const app = {
    invoke: async () => transcript(turns()),
    async stream(_path, options) {
      sent.push(options.body);
      state = "started";
      saved.push(savedTurn(options.body.request_id, 5));
      return { result: { session_id: "session-rocko", request_id: options.body.request_id, status: "completed",
        result: { content: "Hi" }, context: {}, replayed: false }, eventCount: 0 };
    }
  };
  const client = new ConversationClient({ applicationClient: app, orchestratorClient: new Orchestrators(),
    requestIdFactory: () => assert.fail("a press uses the card's own request id") });
  const handle = await client.open("rocko");
  client.setExecutionPolicy?.(handle, "full_auto", 128);
  assert.equal(client.state(handle).turns[0].followUps[0].state, "open");
  await assert.rejects(client.startFollowUp(handle, "fu-" + "c".repeat(40)), /can't be started/);
  await client.startFollowUp(handle, ID);
  assert.equal(sent.length, 1);
  assert.deepEqual(Object.keys(sent[0]).sort(), ["action", "capsule_id", "follow_up_suggestion", "prompt",
    "request_id", "stream"]);
  assert.deepEqual([sent[0].request_id, sent[0].prompt, sent[0].follow_up_suggestion],
    [PRESS, "Start this follow-up: " + REASON, ID]);
  // The earlier turn's card is read again and shows what the server now says; a started card can't be pressed.
  assert.equal(client.state(handle).turns[0].followUps[0].state, "started");
  await assert.rejects(client.startFollowUp(handle, ID), /can't be started/);
  assert.equal(sent.length, 1);
  client.disposeAll();
});

test("a card the server didn't write is refused whole", async () => {
  for (const bad of [row({ state: "ready" }), row({ suggestion_id: "x" }), row({ mode: "auto" }),
    row({ arguments: {} }), row({ press_request_id: "anything" })]) {
    const client = new ConversationClient({ applicationClient: { stream: assert.fail, invoke: async () => transcript([
      savedTurn("first", 1, { follow_ups: [bad] })]) }, orchestratorClient: new Orchestrators() });
    await assert.rejects(client.open("rocko"));
    client.disposeAll();
  }
  const five = Array.from({ length: 5 }, () => row());
  const client = new ConversationClient({ applicationClient: { stream: assert.fail, invoke: async () => transcript([
    savedTurn("first", 1, { follow_ups: five })]) }, orchestratorClient: new Orchestrators() });
  await assert.rejects(client.open("rocko"));
  client.disposeAll();
});
