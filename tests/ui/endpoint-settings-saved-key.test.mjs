// Source337a: editing a saved connection never drops its saved-key reference. On 2026-11-14 a label-only save of the
// Mistral connection (picked after an OpenRouter one) wrote credential_ref null: the page set the key while the field's
// list still held OpenRouter's keys, so it fell to "No API key", and the list was rebuilt from that empty value.
// The stand-in select below behaves as a browser's does: a value with no option selects nothing (shown as the first).
import assert from "node:assert/strict";
import test from "node:test";
import { createEndpointSettingsRenderer } from "../../src/agent_rocko/ui/endpoint-settings.js";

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

const OPENROUTER = { route_ref: "openrouter-mini", provider_id: "openrouter", endpoint: "https://openrouter.ai/api/v1",
  model: "openai/gpt-4.1-mini", privacy: "remote_allowed", credential_ref: "openrouter:main", context_tokens: 32768,
  capacity: 2, timeout_seconds: 120 };
const MISTRAL = { route_ref: "endpoint:mistral-contract-test-20261021", provider_id: "mistral",
  endpoint: "https://api.mistral.ai/v1", model: "ministral-3b-2512", privacy: "remote_allowed",
  credential_ref: "mistral:chat", context_tokens: 131072, capacity: 1, timeout_seconds: 120, usage_policy: "unknown" };

function page() {
  const value = { schema_version: 1, available: true,
    saved: { schema_version: 1, revision: 23, routes: [structuredClone(OPENROUTER), structuredClone(MISTRAL)], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 23, restart_required: false, load_error: null, limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] },
    provider_limits: { openrouter: 2, mistral: 1 }, running_provider_limits: { openrouter: 2, mistral: 1 },
    credentials: [{ credential_ref: "openrouter:main", provider: "openrouter", nickname: "main", base_url: "https://openrouter.ai/api/v1" },
                  { credential_ref: "mistral:chat", provider: "mistral", nickname: "chat", base_url: "https://api.mistral.ai/v1" }],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null }, sha256: "b".repeat(64) },
      loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
  const sent = [];
  const panel = new Element("main");
  let identity = 0;
  const server = body => {
    if (body.action === "endpoints.status") return structuredClone(value);
    if (body.action === "load_presets") return { schema_version: 1, presets: [] };
    if (body.action === "endpoints.update") {
      sent.push(body.route);
      value.saved.revision += 1;
      value.saved.routes = value.saved.routes.map(row => row.route_ref === body.route.route_ref ? structuredClone(body.route) : row);
      return { schema_version: 1, saved: structuredClone(value.saved), apply_mode: "restart_required", source: "saved" };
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
  const saveConnection = async () => { button("Save connection").click(); await settle(); };
  return { mount, field, set, saveConnection, sent };
}

async function mistralAfterOpenRouter() {
  const t = page(); await settle();
  t.set("Saved connection", OPENROUTER.route_ref); await settle();
  assert.equal(t.field("Saved credential").value, "openrouter:main");
  t.set("Saved connection", MISTRAL.route_ref); await settle();
  return t;
}

test("337a: a connection picked after another shows its own saved key", async () => {
  const t = await mistralAfterOpenRouter();
  assert.equal(t.field("Saved credential").value, "mistral:chat");
  assert.deepEqual(t.field("Saved credential").children.map(child => child.value), ["", "mistral:chat"],
    "the list holds this provider's keys only");
  t.mount.dispose();
});

test("337a: changing only the usage label saves the saved key and every other field unchanged", async () => {
  const t = await mistralAfterOpenRouter();
  t.set("Account usage", "free_tier");
  await t.saveConnection();
  assert.equal(t.sent.length, 1);
  assert.deepEqual(t.sent[0], { ...MISTRAL, usage_policy: "free_tier" }, "the saved row with the new label only");
  t.mount.dispose();
});

test("337a: a field that cannot show the saved key still saves it", async () => {
  const t = await mistralAfterOpenRouter();
  t.field("Saved credential").value = "";  // As the field showed it before the fix; no choice was made in it.
  t.set("Account usage", "free_tier");
  await t.saveConnection();
  assert.equal(t.sent[0].credential_ref, "mistral:chat");
  t.mount.dispose();
});

test("337a: when a step leaves an unreliable route is a number from 0 to 10000; blank keeps 100", async () => {
  const t = page(); await settle();
  const input = t.field("Leave a route that loses more time than it works (percent)");
  assert.deepEqual([input.type, input.min, input.max, input.placeholder, input.value], ["number", "0", "10000", "100", ""]);
  t.mount.dispose();
});

test("337a: choosing No API key is the one way to clear it", async () => {
  const t = await mistralAfterOpenRouter();
  t.set("Saved credential", "");
  await t.saveConnection();
  assert.equal(t.sent[0].credential_ref, null);
  t.mount.dispose();
});
