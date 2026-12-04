// Sprint track 1 (SA6, SL1, SL2, SA2): new drafts start with a chat-safe window, the chat-token hint and the key
// receipt say when a change applies, and a disabled harness save says why.
import assert from "node:assert/strict";
import test from "node:test";
import { createEndpointSettingsRenderer, pastedApiKey } from "../../src/agent_rocko/ui/endpoint-settings.js";

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.dataset = {}; this.listeners = {}; this.value = ""; this._text = ""; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { for (const child of children) { if (child.parentNode) child.parentNode.children = child.parentNode.children.filter(n => n !== child); child.parentNode = this; this.children.push(child); } }
  replaceChildren(...children) { this.children = []; this._text = ""; this.append(...children); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  dispatch(name) { for (const callback of this.listeners[name] || []) callback({ target: this }); }
  click() { if (!this.disabled) this.dispatch("click"); }
  querySelectorAll(tag) { return all(this).filter(node => node.tagName === tag.toUpperCase()); }
}
class Select extends Element {
  set value(value) { this._chosen = String(value); }
  get value() {
    const options = (this.children || []).filter(child => child.tagName === "OPTION");
    return options.some(child => child.value === this._chosen) ? this._chosen : (options[0]?.value ?? "");
  }
}
const all = root => root.children.flatMap(child => [child, ...all(child)]);
const settle = async () => { for (let i = 0; i < 4; i++) await new Promise(resolve => setTimeout(resolve, 0)); };

function page({ keyReceipt = {} } = {}) {
  const value = { schema_version: 1, available: true,
    saved: { schema_version: 1, revision: 1, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 1, restart_required: false, load_error: null,
    limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] },
    provider_limits: { openrouter: 2 }, running_provider_limits: { openrouter: 2 },
    credentials: [{ credential_ref: "openrouter:main", provider: "openrouter", nickname: "main", base_url: "https://openrouter.ai/api/v1", version: "v1" }],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null, chat_max_output_tokens: 7168 }, sha256: "b".repeat(64) },
      loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
  const sent = [];
  const panel = new Element("main");
  let identity = 0;
  const server = body => {
    if (body.action === "endpoints.status") return structuredClone(value);
    if (body.action === "load_presets") return { schema_version: 1, presets: [] };
    sent.push(body);
    if (body.action === "endpoints.credential_save") {
      return { schema_version: 1, secret_included: false,
        credential: { credential_ref: "openrouter:main", provider: "openrouter", nickname: "main", base_url: body.base_url, version: "v2" },
        ...keyReceipt };
    }
    if (body.action === "endpoints.credential_remove") {
      value.credentials = [];
      return { schema_version: 1, removed: true, secret_included: false, apply_mode: "live" };
    }
    if (body.action === "endpoints.harness_save") {
      value.harness.saved = { revision: body.expected_revision + 1, settings: structuredClone(body.settings), sha256: "c".repeat(64) };
      return { schema_version: 1, saved: structuredClone(value.harness.saved), apply_mode: "live", restart_fields: [] };
    }
    assert.fail(`unexpected effect ${body.action}`);
  };
  const mount = createEndpointSettingsRenderer({ panel: () => panel,
    documentRef: { createElement: tag => tag === "select" ? new Select(tag) : new Element(tag) },
    makeIdentity: prefix => `${prefix}-${++identity}`,
    applicationClient: { invoke: async (path, options) => {
      if (path === "/resources?action=hardware") return null;
      assert.equal(path, "/models/fleet");
      return server(structuredClone(options.body));
    } } })();
  const field = label => { const node = all(panel).find(node => node.attributes["aria-label"] === label); assert.ok(node, label); return node; };
  const button = text => { const node = all(panel).find(node => node.tagName === "BUTTON" && node.textContent === text); assert.ok(node, text); return node; };
  const set = (label, val) => { const node = field(label); node.value = val; node.dispatch(node.tagName === "SELECT" ? "change" : "input"); };
  const help = label => field(label).parentNode.children[2].textContent;
  return { mount, panel, field, button, set, help, sent };
}

test("SA6: a new connection and a new CLI role start with a 16,384-token window; smaller values still save", async () => {
  const t = page(); await settle();
  assert.equal(t.field("Saved connection").value, "");
  assert.equal(String(t.field("Context tokens").value), "16384");
  t.set("Coding CLI", "codex_cli"); await settle();
  assert.equal(String(t.field("Coding context tokens").value), "16384");
  t.set("Coding context tokens", "8192");
  t.button("Save harness settings").click(); await settle();
  const saved = t.sent.find(body => body.action === "endpoints.harness_save");
  assert.equal(saved.settings.cli.worker.context_tokens, 8192);
  t.mount.dispose();
});

test("SL1: the custom chat-token hint says the next reply uses it, with no restart", async () => {
  const t = page(); await settle();
  assert.equal(t.field("Chat output limit").value, "custom");
  const hint = t.help("Custom chat tokens");
  assert.match(hint, /No restart needed: the next reply uses it; a reply already started keeps its limit\./);
  assert.doesNotMatch(hint, /restart\./i);
  assert.doesNotMatch(t.panel.textContent, /Changes apply on restart after active work ends/);
  assert.match(t.panel.textContent, /Most settings apply when saved/);
  t.mount.dispose();
});

test("SL2: an unchanged harness save is disabled with a hint; a change enables it and clears the hint", async () => {
  const t = page(); await settle();
  const save = t.button("Save harness settings");
  const hint = save.parentNode.children[1];
  assert.equal(save.disabled, true);
  assert.equal(save.title, "Change a setting above to enable saving.");
  assert.equal(hint.textContent, save.title);
  assert.equal(hint.hidden, false);
  t.set("Custom chat tokens", "6000");
  assert.equal(save.disabled, false);
  assert.equal(save.title, "");
  assert.equal(hint.hidden, true);
  save.click(); await settle();
  assert.equal(save.disabled, true);
  assert.equal(save.title, "Change a setting above to enable saving.");
  assert.equal(hint.textContent, save.title);
  assert.equal(hint.hidden, false);
  t.mount.dispose();
});

async function saveKey(receipt, secret = "sk-replacement") {
  const t = page({ keyReceipt: receipt }); await settle();
  t.set("Key to manage", "openrouter:main"); await settle();
  t.set("Key base URL", "https://openrouter.ai/api/v1");
  t.set("API key", secret);
  t.button("Save key").click(); await settle();
  return t;
}

test("SA2: key save receipts describe when a change applies", async () => {
  for (const [receipt, words] of [
    [{ apply_mode: "live" }, /Key saved\. Available for new connections\./],
    [{ apply_mode: "when_idle" }, /Key saved\. It will apply when the current task finishes\./],
    [{ apply_mode: "restart_required", apply_reason: "Running connections use this key until Rocko restarts." }, /Key saved\. Running connections use this key until Rocko restarts\./],
    [{ apply_mode: "restart_required" }, /Key saved\. Restart Rocko to update running connections\./],
  ]) {
    const t = await saveKey(receipt);
    assert.equal(t.sent.filter(body => body.action === "endpoints.credential_save").length, 1);
    assert.match(t.panel.textContent, words);
    assert.doesNotMatch(t.panel.textContent, /sk-replacement/);
    t.mount.dispose();
  }
});

test("removing an unused key confirms removal", async () => {
  const t = page(); await settle();
  t.set("Key to manage", "openrouter:main"); await settle();
  t.button("Remove key").click(); await settle();
  assert.equal(t.sent.filter(body => body.action === "endpoints.credential_remove").length, 1);
  assert.ok(all(t.panel).some(node => node.textContent === "Key removed."));
  t.mount.dispose();
});

test("Track 6: a pasted key is sent without a stray space or tab at either end; CR and LF are kept for the server", async () => {
  assert.equal(pastedApiKey(" \tsk-key \t "), "sk-key");
  assert.equal(pastedApiKey("sk key"), "sk key", "an inner space is not touched");
  assert.equal(pastedApiKey("sk-key\r\n"), "sk-key\r\n", "control characters stay so the server still refuses them");
  const t = await saveKey({ apply_mode: "live" }, "  sk-replacement\t ");
  const sent = t.sent.filter(body => body.action === "endpoints.credential_save");
  assert.equal(sent.length, 1);
  assert.equal(sent[0].secret, "sk-replacement");
  t.mount.dispose();
});

test("Track 6: a blank or whitespace-only key cannot be saved", async () => {
  const t = page(); await settle();
  t.set("Key to manage", "openrouter:main"); await settle();
  t.set("Key base URL", "https://openrouter.ai/api/v1");
  for (const blank of ["", "   ", "\t \t"]) {
    t.set("API key", blank);
    assert.equal(t.button("Save key").disabled, true, JSON.stringify(blank));
  }
  t.set("API key", " sk-replacement ");
  assert.equal(t.button("Save key").disabled, false);
  t.mount.dispose();
});
