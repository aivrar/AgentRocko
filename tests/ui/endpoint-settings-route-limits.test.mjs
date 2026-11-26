// Limits piece: a saved connection's bounds (routes, context, capacity, timeout) come from the server's status
// "limits" (endpoint_configuration.endpoint_route_limits), the one copy of them; the page holds no second copy.
import assert from "node:assert/strict";
import test from "node:test";
import { createEndpointSettingsRenderer } from "../../src/agent_rocko/ui/endpoint-settings.js";

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.dataset = {}; this.listeners = {}; this.value = ""; this._text = ""; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { for (const child of children) { if (child.parentNode) child.parentNode.children = child.parentNode.children.filter(n => n !== child); child.parentNode = this; this.children.push(child); } }
  prepend(...children) { const kept = this.children; this.children = []; this.append(...children); this.children.push(...kept.filter(n => !children.includes(n))); }
  replaceChildren(...children) { this.children = []; this._text = ""; this.append(...children); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  dispatch(name) { for (const callback of this.listeners[name] || []) callback({ target: this }); }
  click() { if (!this.disabled) this.dispatch("click"); }
  querySelectorAll(tag) { return all(this).filter(node => node.tagName === tag.toUpperCase()); }
}
const all = root => root.children.flatMap(child => [child, ...all(child)]);
const settle = async () => { await new Promise(resolve => setTimeout(resolve, 0)); await new Promise(resolve => setTimeout(resolve, 0)); };

function status(limits) {
  return { schema_version: 1, available: true, saved: { schema_version: 1, revision: 0, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 0, restart_required: false, load_error: null, ...(limits === undefined ? {} : { limits }),
    provider_limits: { openrouter: 2 }, running_provider_limits: { openrouter: 2 }, credentials: [],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null }, sha256: "b".repeat(64) }, loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
}

async function page(value, effect) {
  const panel = new Element("main");
  let identity = 0;
  createEndpointSettingsRenderer({ panel: () => panel, documentRef: { createElement: tag => new Element(tag) },
    makeIdentity: prefix => `${prefix}-${++identity}`,
    applicationClient: { invoke: async (path, options) => {
      if (path === "/resources?action=hardware") return null;
      assert.equal(path, "/models/fleet");
      if (options.body.action === "endpoints.status") return structuredClone(value);
      if (options.body.action === "load_presets") return { schema_version: 1, presets: [] };
      if (effect) return effect(options.body);
      assert.fail(`unexpected effect ${options.body.action}`);
    } } })();
  await settle();
  const field = label => all(panel).find(node => node.attributes["aria-label"] === label);
  return { panel, field };
}

test("a saved connection's number fields take their bounds from the status limits", async () => {
  const { field, panel } = await page(status({ routes: 4, context_tokens: [1024, 65536], capacity: [1, 9], timeout_seconds: [0.5, 600] }));
  for (const [label, low, high] of [["Context tokens", "1024", "65536"], ["Concurrent requests", "1", "9"],
                                    ["Request timeout (seconds)", "0.5", "600"]]) {
    const node = field(label);
    assert.ok(node, label);
    assert.equal(node.min, low, label);
    assert.equal(node.max, high, label);
  }
  assert.match(panel.textContent, /0\.5–600 seconds\. The task deadline can stop a request sooner\./);
});

test("more saved routes than the status allows, or no limits at all, is an invalid response", async () => {
  const many = status({ routes: 1, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] });
  many.saved.routes = [{}, {}];
  for (const value of [many, status(undefined), status({ routes: 32, context_tokens: [512], capacity: [1, 64], timeout_seconds: [0.1, 3600] })]) {
    const { panel } = await page(value);
    assert.match(panel.textContent, /Connection settings response is invalid\./);
  }
});

test("the advanced form reads and saves the exact model's output limit", async () => {
  const value = status({routes: 4, context_tokens: [512, 65536], capacity: [1, 9], timeout_seconds: [0.5, 600]});
  let saved;
  const {field, panel} = await page(value, body => {
    if (body.action === "endpoints.models") return {verification: "advertised_only", provider_id: body.provider_id,
      endpoint: body.endpoint, models: [{id: "different", max_output_tokens: 1200}, {id: "selected", max_output_tokens: 8192}]};
    assert.equal(body.action, "endpoints.update");
    saved = body.route;
    value.saved.routes.push(saved);
    value.saved.revision++;
    return {schema_version: 1, saved: value.saved};
  });
  const set = (label, text) => { const input = field(label); input.value = text; input.dispatch("input"); };
  const click = label => all(panel).find(node => node.tagName === "BUTTON" && node.textContent === label).click();
  set("Connection ID", "endpoint:example"); set("Base URL", "https://example.test/v1"); set("Model ID", "selected");
  click("Read advertised output limit"); await settle();
  assert.equal(field("Model output limit").value, "8192");
  click("Save connection"); await settle();
  assert.equal(saved.max_output_tokens, 8192);
  set("Model ID", "another-model");
  assert.equal(field("Model output limit").value, "8192");
  set("Saved credential", "");
  assert.equal(field("Model output limit").value, "8192");
  set("Model output limit", ""); click("Save connection"); await settle();
  assert.equal(saved.max_output_tokens, null);
});
