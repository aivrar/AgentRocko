// The owner (2026-11-24): "No need to restart AR whenever anything at all is updated in the app". A harness save
// answers which saved fields still wait for a restart (restart_fields); the page says exactly that, says nothing about a
// restart when the list is empty, and keeps its old words for an answer without the list.
import assert from "node:assert/strict";
import test from "node:test";
import { createEndpointSettingsRenderer, harnessRestartWords } from "../../src/agent_rocko/ui/endpoint-settings.js";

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

function initial(settings = {}) {
  return { schema_version: 1, available: true, saved: { schema_version: 1, revision: 0, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 0, restart_required: false, load_error: null, limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] }, provider_limits: { openrouter: 2 }, running_provider_limits: { openrouter: 2 }, credentials: [],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null, ...settings }, sha256: "b".repeat(64) }, loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
}

function page(value = initial(), answer = {}) {
  const panel = new Element("main");
  let identity = 0;
  const server = body => {
    if (body.action === "endpoints.status") return structuredClone(value);
    if (body.action === "load_presets") return { schema_version: 1, presets: [] };
    if (body.action === "endpoints.harness_save") {
      assert.equal(body.expected_revision, value.harness.saved.revision, "harness revision");
      value.harness.saved = { ...value.harness.saved, revision: value.harness.saved.revision + 1, settings: structuredClone(body.settings) };
      value.harness.restart_required = Boolean(answer.restart_fields?.length) || !("restart_fields" in answer);
      if (Array.isArray(answer.restart_fields)) value.harness.restart_fields = answer.restart_fields;
      return { schema_version: 1, saved: structuredClone(value.harness.saved), ...answer };
    }
    assert.fail(`unexpected effect ${body.action}`);
  };
  const mount = createEndpointSettingsRenderer({ panel: () => panel, documentRef: { createElement: tag => new Element(tag) },
    makeIdentity: prefix => `${prefix}-${++identity}`,
    applicationClient: { invoke: async (path, options) => {
      if (path === "/resources?action=hardware") return null;
      assert.equal(path, "/models/fleet");
      return server(structuredClone(options.body));
    } } })();
  const field = label => { const node = all(panel).find(node => node.attributes["aria-label"] === label); assert.ok(node, label); return node; };
  const button = text => { const node = all(panel).find(node => node.tagName === "BUTTON" && node.textContent === text); assert.ok(node, text); return node; };
  const set = (label, val) => { const node = field(label); node.value = val; node.dispatch(node.tagName === "SELECT" ? "change" : "input"); };
  const save = async () => { button("Save harness settings").click(); await settle(); return value.harness.saved.settings; };
  const options = label => field(label).children.map(child => child.value);
  return { panel, value, mount, field, set, save, options };
}

test("the words for a save and for the status, with and without the server's list", () => {
  assert.equal(harnessRestartWords([], true), "They apply now; no restart needed.");
  assert.equal(harnessRestartWords(["model_timeout_seconds", "provider_limits"], true),
    "These wait for a restart: model_timeout_seconds, provider_limits. The rest apply now.");
  assert.equal(harnessRestartWords(undefined, true), "Changes apply on restart.");
  assert.equal(harnessRestartWords(["provider_limits"], false), "Saved changes waiting for a restart: provider_limits.");
  assert.equal(harnessRestartWords(undefined, false), "Saved harness changes are waiting for a restart.");
  // A field whose follower failed carries the server's reason (not_applied).
  assert.equal(harnessRestartWords(["log_detail", "provider_limits"], true, { log_detail: "the holder is busy" }),
    "These wait for a restart: log_detail (not applied yet: the holder is busy), provider_limits. The rest apply now.");
});

test("a save of live fields only says they apply now and never mentions a restart", async () => {
  const { panel, set, save, mount } = page(initial(), { apply_mode: "live", restart_fields: [] });
  await settle();
  set("Wait for the network before switching models (seconds)", "30");
  await save(); await settle();
  const said = all(panel).find(node => node._text.startsWith("Harness settings saved."));
  assert.equal(said._text, "Harness settings saved. They apply now; no restart needed.");
  assert.doesNotMatch(panel.textContent, /waiting for a restart|wait for a restart|Changes apply on restart\./);
  mount.dispose();
});

test("a save that changed a restart field names exactly those fields, on the save and in the status", async () => {
  const { panel, set, save, mount } = page(initial(), { apply_mode: "restart_required", restart_fields: ["provider_limits"] });
  await settle();
  set("Wait for the network before switching models (seconds)", "30");
  await save(); await settle();
  assert.match(panel.textContent, /Harness settings saved\. These wait for a restart: provider_limits\. The rest apply now\./);
  assert.match(panel.textContent, /Saved changes waiting for a restart: provider_limits\./);
  mount.dispose();
});

test("an answer without the list (an older server) keeps the old words", async () => {
  const { panel, set, save, mount } = page();
  await settle();
  set("Wait for the network before switching models (seconds)", "30");
  await save(); await settle();
  assert.match(panel.textContent, /Harness settings saved\. Changes apply on restart\./);
  assert.match(panel.textContent, /Saved harness changes are waiting for a restart\./);
  mount.dispose();
});

test("the hints of live fields say no restart is needed; restart-only ones still say restart", async () => {
  const { panel, mount, field } = page();
  await settle();
  const text = panel.textContent;
  for (const live of ["When this computer loses its internet connection", "Doubling stops here", "keeps none out"]) {
    const at = text.indexOf(live === "Doubling stops here" ? "The doubling stops here." : live);
    assert.ok(at >= 0, live);
    assert.match(text.slice(at, at + 600), /No restart needed\./, live);
  }
  const backgroundHelp = field("Agents moved in the background (days)").parentNode.children
    .find(node => node.tagName === "SMALL");
  assert.ok(backgroundHelp, "background routing hint");
  assert.match(backgroundHelp.textContent, /Applies on restart\./);
  mount.dispose();
});
