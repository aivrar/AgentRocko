import assert from "node:assert/strict";
import test from "node:test";
import { createSavedActivityPanel } from "../../src/agent_rocko/ui/saved-chat-activity.js";

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.dataset = {}; this.attributes = {}; this._text = ""; this.open = false; }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.listeners[key] = callback; }
}

test("saved activity displays an older route page without the optional group hint", async (t) => {
  const oldDocument = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  t.after(() => { globalThis.document = oldDocument; });
  const oldPage = JSON.stringify({ result_view: "available_routes_v2", current_capacity_group: "cli:shared",
    routes: [{ route_ref: "cli:example", capacity_group: "cli:shared" }] });
  const saved = { schema_version: 1, capsule_id: "rocko", session_id: "session", request_id: "saved",
    status: "completed", summary: "Saved summary", after_sequence: 0, next_sequence: 1, stream_sequence: 1,
    has_more: false, entries: [{ sequence: 1, event_type: "mediated_tool.succeeded", occurred_at_ns: 1e9,
      event_hash: "a".repeat(64), kind: "tool", status: "completed", label: "Available routes", detail: oldPage }] };
  const panel = createSavedActivityPanel({ invoke: async () => saved });
  try {
    panel.select({ capsuleId: "rocko", sessionId: "session" }, "saved");
    panel.setVisible(true, true);
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(panel.element.textContent, /Available routes/);
    assert.ok(panel.element.textContent.includes(oldPage));
    assert.ok(!panel.element.textContent.includes("could not be verified"));
    assert.ok(!oldPage.includes("shares_your_capacity_group"));
  } finally { panel.dispose(); }
});
