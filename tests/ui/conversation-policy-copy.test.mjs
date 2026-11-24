import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const start = source.indexOf("function conversationPhaseLabel(");
const end = source.indexOf("\n}", start) + 2;
const label = vm.runInNewContext(`(${source.slice(start, end)})`, { humanizeToken: value => value });

test("policy rejection identifies the corrective action without hiding uncertain outcomes", () => {
  assert.equal(label("failed", { code: "orchestrators.chat.routing_policy_rejected" }), "Update model routing");
  assert.equal(label("failed", { code: "orchestrators.chat.system_policy_rejected" }), "Session policy blocked");
  assert.equal(label("unresolved", { code: "orchestrators.chat.conflict" }), "Result unconfirmed");
  assert.equal(label("failed"), "Unavailable");
  assert.equal(label("ready"), "Ready");
});
