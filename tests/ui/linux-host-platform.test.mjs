// Linux portable (phase 1): the UI session names the host ("linux" or "windows"); on a Linux host the four
// Windows-only controls hide themselves and their Windows reads are never made. Windows (or a client that does not
// say) keeps every control as before.
import assert from "node:assert/strict";
import test from "node:test";

import { FirstPartyApplicationClient } from "../../src/agent_rocko/ui/application-client.js";
import { createEndpointSettingsRenderer } from "../../src/agent_rocko/ui/endpoint-settings.js";
import { createFirstConnectionRenderer } from "../../src/agent_rocko/ui/first-connection.js";
import { createStoragePanel } from "../../src/agent_rocko/ui/storage-panel.js";

const encoder = new TextEncoder();
function jsonResponse(value, headers = {}) {
  const body = JSON.stringify(value);
  return new Response(body, { status: 200, headers: { "Content-Type": "application/json",
    "Content-Length": String(encoder.encode(body).byteLength), ...headers } });
}
function session(extra = {}, platform) {
  return jsonResponse({ schema_version: 1, session_id: `ui-${"a".repeat(32)}`, csrf_token: "b".repeat(43),
    api_prefix: "/api/ui/v1", expires_at_ms: 9_000_000_000_000, idle_timeout_seconds: 900, ...extra },
    platform ? { "X-Agent-Rocko-Host-Platform": platform } : {});
}

for (const [said, expected] of [[{ host_platform: "linux" }, "linux"], [{ host_platform: "windows" }, "windows"],
  [{}, "windows"], [{ host_platform: "LINUX" }, "windows"], [{ host_platform: 7 }, "windows"]]) {
  test(`the client reports host ${expected} for a session that says ${JSON.stringify(said)}`, async () => {
    const client = new FirstPartyApplicationClient({ fetchImpl: async (path) =>
      path === "/api/ui/session" ? session(said) : jsonResponse({ ok: true, result: { fine: true } }) });
    try {
      assert.equal(client.hostPlatform(), "windows");
      assert.deepEqual(await client.invoke("/anything", { method: "POST", body: {}, readOnly: true }), { fine: true });
      assert.equal(client.hostPlatform(), expected);
    } finally { client.dispose(); }
  });
}

test("session bootstrap uses the host-platform header ahead of a legacy payload value", async t => {
  const client = new FirstPartyApplicationClient({ fetchImpl: async () => session({ host_platform: "windows" }, "linux") });
  t.after(() => client.dispose());
  assert.equal(await client.readHostPlatform(), "linux");
  assert.equal(client.hostPlatform(), "linux");
});

class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.dataset = {}; this.listeners = {};
    this.value = ""; this._text = ""; this.hidden = false; this.disabled = false; this.checked = false; this.open = false;
  }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child?.textContent ?? String(child)).join(""); }
  append(...children) {
    for (const child of children) {
      if (typeof child !== "object") { this.children.push({ textContent: String(child), children: [] }); continue; }
      if (child.parentNode) child.parentNode.children = child.parentNode.children.filter(n => n !== child);
      child.parentNode = this; this.children.push(child);
    }
  }
  prepend(...children) { const kept = this.children; this.children = []; this.append(...children); this.children.push(...kept.filter(n => !children.includes(n))); }
  replaceChildren(...children) { this.children = []; this._text = ""; this.append(...children); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  dispatch(name) { for (const callback of this.listeners[name] || []) callback({ target: this }); }
  click() { if (!this.disabled) this.dispatch("click"); }
  querySelectorAll(tag) { return all(this).filter(node => node.tagName === tag.toUpperCase()); }
}
const all = root => (root.children ?? []).flatMap(child => [child, ...all(child)]);
const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise(resolve => setTimeout(resolve, 0)); };
globalThis.document ??= { createElement: tag => new Element(tag) };

// host: "linux", "windows" or null (a client without hostPlatform, as every older stub).
function withHost(host, invoke) {
  return host === null ? { invoke } : { invoke, hostPlatform: () => host };
}

const STATUS = { schema_version: 1, running: null, last_inventory: null, last_plan: null, last_apply: null, last_error: null,
  keep_settings: { readable: true }, freed_by_cleanups: { readable: true, freed_bytes: 0 }, categories: [], mutates: false };
const SHRINK = { schema_version: 1, available: true, takes_requests: true, automatic: "off", automatic_requested: null,
  pending_once: null, facts: "Facts.", disks: [] };

for (const host of ["windows", null, "linux"]) {
  test(`storage: the Windows shrink section is ${host === "linux" ? "hidden and never read" : "shown and read"} (host ${host ?? "not said"})`, async t => {
    const calls = [];
    const applicationClient = withHost(host, async (path, { body }) => {
      calls.push(body.action);
      if (path === "/models/fleet") return { harness: { saved: { revision: 1, settings: {} } } };
      if (body.action === "status") return STATUS;
      if (body.action === "shrink_status") return SHRINK;
      throw new Error(`unexpected ${body.action}`);
    });
    const panel = createStoragePanel({ applicationClient, confirm: () => true, setTimer: () => 0, clearTimer: () => {},
      makeId: () => "keep-1" });
    t.after(() => panel.dispose());
    await settle();
    const shrink = all(panel.element).find(node => node.dataset?.storageShrink === "true");
    assert.ok(shrink);
    assert.equal(shrink.hidden, host === "linux");
    shrink.open = true; shrink.dispatch("toggle"); await settle();
    assert.equal(calls.includes("shrink_status"), host !== "linux");
  });
}

function endpointStatus() {
  return { schema_version: 1, available: true, saved: { schema_version: 1, revision: 0, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 0, restart_required: false, load_error: null,
    limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] },
    provider_limits: { openrouter: 2 }, running_provider_limits: { openrouter: 2 }, credentials: [],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null }, sha256: "b".repeat(64) },
      loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
}

for (const host of ["windows", null, "linux"]) {
  test(`endpoint settings: Windows start options and the Windows Python path are ${host === "linux" ? "hidden, guardian never asked" : "shown as before"} (host ${host ?? "not said"})`, async t => {
    const panel = new Element("main");
    const actions = [];
    let identity = 0;
    const applicationClient = withHost(host, async (path, options) => {
      if (path === "/resources?action=hardware") return null;
      assert.equal(path, "/models/fleet");
      actions.push(options.body.action);
      if (options.body.action === "endpoints.status") return endpointStatus();
      if (options.body.action === "endpoints.guardian_options") return { available: false, reason: "Not in this test." };
      if (options.body.action === "load_presets") return { schema_version: 1, presets: [] };
      throw new Error(`unexpected ${options.body.action}`);
    });
    const mount = createEndpointSettingsRenderer({ panel: () => panel, documentRef: { createElement: tag => new Element(tag) },
      makeIdentity: prefix => `${prefix}-${++identity}`, applicationClient })();
    t.after(() => mount.dispose());
    await settle();
    const startEditor = all(panel).find(node => node.tagName === "DETAILS" &&
      node.children[0]?.textContent === "Windows start options");
    assert.ok(startEditor);
    assert.equal(startEditor.hidden, host === "linux");
    assert.equal(actions.includes("endpoints.guardian_options"), host !== "linux");
    const control = label => { const node = all(panel).find(n => n.attributes?.["aria-label"] === label); assert.ok(node, label); return node; };
    // The bridge field shows only for a local-only http loopback address, and never on a Linux host.
    const privacy = control("Privacy"); privacy.value = "local_only"; privacy.dispatch("change");
    const endpoint = control("Base URL"); endpoint.value = "http://127.0.0.1:1234/v1"; endpoint.dispatch("input");
    assert.equal(control("API Windows Python path").parentNode.hidden, host === "linux");
  });
}

function mountColdLinux(t, createRenderer) {
  const panel = new Element("main"), calls = [];
  const status = endpointStatus();
  status.provider_limits.local = 2;
  status.harness.saved.settings.lm_studio = { endpoint: "http://127.0.0.1:1234", windows_python: "/mnt/c/Python/python.exe" };
  let finishSession, identity = 0;
  const bootstrap = new Promise(resolve => { finishSession = () => resolve(session({}, "linux")); });
  const applicationClient = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    if (path === "/api/ui/session") return bootstrap;
    const body = options.body ? JSON.parse(options.body) : {};
    calls.push(body);
    const result = body.action === "endpoints.status" ? status
      : body.action === "load_presets" ? { schema_version: 1, presets: [] }
      : body.action === "endpoints.update" ? { schema_version: 1, saved: { revision: 1 } }
      : null;
    return jsonResponse({ ok: true, result });
  } });
  const mount = createRenderer({ panel: () => panel, applicationClient, makeIdentity: prefix => `${prefix}-${++identity}`,
    documentRef: { createElement: tag => new Element(tag) } })();
  t.after(() => { finishSession(); mount.dispose(); applicationClient.dispose(); });
  const field = label => all(panel).find(node => node.attributes?.["aria-label"] === label);
  const button = label => all(panel).find(node => node.tagName === "BUTTON" && node.textContent === label);
  return { panel, calls, finishSession, field, button };
}

test("cold navigation to Connections skips the guardian and the LM Studio Windows bridge on Linux", async t => {
  const { panel, calls, finishSession, field } = mountColdLinux(t, createEndpointSettingsRenderer);
  await settle();
  assert.deepEqual(calls, []);
  finishSession();
  await settle();
  assert.ok(calls.some(body => body.action === "endpoints.status"));
  assert.ok(!calls.some(body => body.action?.startsWith("endpoints.guardian_")));
  const startEditor = all(panel).find(node => node.tagName === "DETAILS" && node.children[0]?.textContent === "Windows start options");
  assert.equal(startEditor.hidden, true);
  assert.ok(field("LM Studio server URL"));
  assert.equal(field("Windows Python path"), undefined);
});

test("cold First Connection on Linux hides both bridges and sends direct endpoint requests", async t => {
  const { calls, finishSession, field, button } = mountColdLinux(t, createFirstConnectionRenderer);
  finishSession();
  await settle();
  assert.equal(field("Windows Python path").parentNode.hidden, true);
  const kind = field("Connection type");
  kind.value = "local"; kind.dispatch("change");
  const bridge = field("API Windows Python path");
  assert.equal(bridge.parentNode.hidden, true);
  bridge.value = "/mnt/c/Python/python.exe";
  field("API base URL").value = "http://127.0.0.1:1234/v1";
  const key = field("API key choice");
  key.value = "none"; key.dispatch("change");
  button("Find available models").click();
  await settle();
  const discovery = calls.find(body => body.action === "endpoints.models");
  assert.equal(discovery?.endpoint, "http://127.0.0.1:1234/v1");
  assert.equal(Object.hasOwn(discovery, "transport"), false);

  const model = field("Model ID");
  model.value = "local-model"; model.dispatch("input");
  button("Save and use for chat").click();
  await settle();
  const saved = calls.find(body => body.action === "endpoints.update");
  assert.equal(saved?.route.model, "local-model");
  assert.equal(Object.hasOwn(saved.route, "transport"), false);
});
