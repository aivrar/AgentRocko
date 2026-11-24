import assert from "node:assert/strict";
import test from "node:test";
import { createSetupChatBridge } from "../../src/agent_rocko/ui/setup-chat-bridge.js";

test("setup handoff is owner-scoped, one-use, and never overwrites a draft", () => {
  const bridge = createSetupChatBridge(1000);
  assert.equal(bridge.stage("owner", "Inspect resources before suggesting a local model."), true);
  assert.equal(bridge.take("worker", ""), null);
  assert.equal(bridge.take("owner", "My unfinished question"), null);
  assert.equal(bridge.peek("owner"), "Inspect resources before suggesting a local model.");
  assert.equal(bridge.take("owner", "My unfinished question", true),
    "My unfinished question\n\nInspect resources before suggesting a local model.");
  assert.equal(bridge.take("owner", ""), null);
});

test("UTF-8 capacity refuses oversized append without losing either draft", () => {
  const bridge = createSetupChatBridge(12);
  assert.equal(bridge.stage("owner", "éé"), true);
  assert.equal(bridge.take("owner", "existing draft", true), null);
  assert.equal(bridge.peek("owner"), "éé");
  assert.equal(bridge.take("owner", ""), "éé");
  assert.equal(bridge.stage("owner", "é".repeat(7)), false);
});

test("dismissal cannot affect a different conversation", () => {
  const bridge = createSetupChatBridge(100);
  bridge.stage("owner", "Help me connect.");
  bridge.dismiss("worker"); assert.ok(bridge.peek("owner"));
  bridge.dismiss("owner"); assert.equal(bridge.peek("owner"), null);
});
