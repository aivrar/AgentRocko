import assert from "node:assert/strict";
import test from "node:test";

import { ConversationClient } from "../../src/agent_rocko/ui/conversation-client.js";

const helpers = await import("../../src/agent_rocko/ui/chat-starters.js")
  .catch(error => {
    if (error.code !== "ERR_MODULE_NOT_FOUND") throw error;
    return {};
  });
const defaults = ["Happy birthday, Rocko", "What can you do?", "Tell me what's next", "Run a resource check"];

class Element {
  constructor(tag, text) {
    this.tag = tag;
    this.text = text;
    this.children = [];
    this.listeners = {};
    this.value = "";
    this.hidden = false;
  }
  setAttribute() {}
  append(...children) {
    for (const child of children) child.parent = this;
    this.children.push(...children);
  }
  replaceChildren(...children) { this.children = []; this.append(...children); }
  remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  dispatch(name) { this.listeners[name]({ preventDefault() {} }); }
  click() { this.dispatch("click"); }
  focus() {}
}

const element = (tag, _class, text) => new Element(tag, text);
const descendants = node => node.children.flatMap(child => [child, ...descendants(child)]);
const mount = send => helpers.createChatStarterRow?.(element, send)
  ?? { element: element("div"), update() {} };
const buttons = row => descendants(row.element).filter(node => node.tag === "button");

test("an empty master transcript offers starters only while a model is usable", () => {
  const row = mount(() => {});
  row.update(defaults, { available: false, canSend: true });
  assert.deepEqual(buttons(row), [], "a reachable server without a model must offer no starter");
  row.update(defaults, { available: true, canSend: false });
  assert.deepEqual(buttons(row), []);
  row.update(defaults, { available: true, canSend: true });
  assert.deepEqual(buttons(row).map(button => button.text), defaults);
  assert.ok(buttons(row).every(button => button.type === "button"));
});

test("a starter sends the exact visible message immediately", () => {
  const sent = [];
  const row = mount(prompt => sent.push(prompt));
  row.update(defaults, { available: true, canSend: true });
  const [first] = buttons(row);
  first?.click();
  assert.deepEqual(sent, [defaults[0]]);
  assert.equal(first.text, sent[0]);
});

test("an accepted typed message removes the starters with the composer still in place", () => {
  const row = mount(() => {});
  row.update(defaults, { available: true, canSend: true });
  assert.equal(buttons(row).length, 4);
  row.update(defaults, { available: false, canSend: true });
  assert.deepEqual(buttons(row), []);
  assert.equal(row.element.hidden, false);
});

test("settings edit one visible, sent string per starter", () => {
  const changes = [];
  const key = "general.first_chat_starters";
  const panel = helpers.renderChatStarterSettings?.(element, null, false, change => changes.push(change))
    ?? element("article");
  const add = descendants(panel).find(item => item.text === "Add starter");
  add?.click();
  const fields = descendants(panel).filter(item => item.tag === "input");
  assert.equal(fields.length, 1, "there is exactly one editable string for the button and message");
  fields[0].value = "Read setup";
  descendants(panel).find(item => item.tag === "form").dispatch("submit");
  assert.deepEqual(changes, [{ operation: "set", key, value: ["Read setup"] }]);
  const items = [{ definition: { key }, effective_value: changes[0].value }];
  const sent = [];
  const row = mount(prompt => sent.push(prompt));
  row.update(helpers.chatStartersFromSettings({items}), { available: true, canSend: true });
  const [button] = buttons(row);
  button.click();
  assert.deepEqual(sent, [button.text]);
  assert.equal(button.text, "Read setup");
});

test("server eligibility can recover after a model becomes usable or a read fails", async () => {
  let eligible = false;
  const client = new ConversationClient({
    orchestratorClient: { resolveCapsule: async capsuleId => ({
      capsuleId, sessionId: "session-rocko", capsuleKind: "master_orchestrator", status: "active", name: "Rocko"
    }) },
    applicationClient: { invoke: async () => ({
      schema_version: 1, capsule_id: "rocko", session_id: "session-rocko", stream_sequence: 0,
      stream_head_sha256: null, turns: [], has_older: false, older_before_sequence: null,
      has_newer: false, newer_after_sequence: null,
      ...(eligible === undefined ? {} : { first_chat_available: eligible })
    }), stream: async () => {} }
  });
  const handle = await client.open("rocko");
  try {
    assert.equal(client.state(handle).firstChatAvailable, false);
    eligible = true;
    await client.refresh(handle);
    assert.equal(client.state(handle).firstChatAvailable, true);
    eligible = undefined;
    await client.refresh(handle);
    assert.equal(client.state(handle).firstChatAvailable, false);
    eligible = true;
    await client.refresh(handle);
    assert.equal(client.state(handle).firstChatAvailable, true);
  } finally {
    client.dispose(handle);
  }
});
