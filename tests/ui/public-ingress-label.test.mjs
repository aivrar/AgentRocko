// The Creator home shows where this page was served from, not a constant: a copy of Agent Rocko listens on its own
// port. The two functions run on their own, as in the other tests that cut a function out of app.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");

function cut(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.ok(start >= 0, `${name} must exist in app.js`);
  return source.slice(start, source.indexOf("\n}", start) + 2);
}

const label = window => vm.runInNewContext(`${cut("formatValue")}\n${cut("publicIngressLabel")}\npublicIngressLabel()`, { window, String });

test("the label is the address the page was served from", () => {
  assert.equal(label({ location: { host: "127.0.0.1:10190" } }), "127.0.0.1:10190");
  assert.equal(label({ location: { host: "127.0.0.1:10191" } }), "127.0.0.1:10191");
});

test("without a location the label says it is unavailable instead of naming a port", () => {
  assert.equal(label({}), "Unavailable");
  assert.equal(label({ location: { host: "" } }), "Unavailable");
});

test("the metric card no longer carries a fixed port", () => {
  assert.ok(!source.includes('metricCard("Public ingress", "10190"'));
  assert.ok(source.includes('metricCard("Public ingress", publicIngressLabel()'));
});
