import assert from "node:assert/strict";
import test from "node:test";
import { createFirstConnectionRenderer } from "../../src/agent_rocko/ui/first-connection.js";
import { createEndpointSettingsRenderer } from "../../src/agent_rocko/ui/endpoint-settings.js";

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.dataset = {}; this.listeners = {}; this.value = ""; this._text = ""; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { for (const child of children) { if (child.parentNode) child.parentNode.children = child.parentNode.children.filter(n => n !== child); child.parentNode = this; this.children.push(child); } }
  prepend(...children) { const original = this.children; this.children = []; this.append(...children, ...original); }
  replaceChildren(...children) { this.children = []; this._text = ""; this.append(...children); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; if (name === "href") delete this.href; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  dispatch(name) { for (const callback of this.listeners[name] || []) callback({ target: this }); }
  click() { if (!this.disabled) this.dispatch("click"); }
  querySelectorAll(tag) { return all(this).filter(node => node.tagName === tag.toUpperCase()); }
}
const all = root => root.children.flatMap(child => [child, ...all(child)]);
const settle = async () => { await new Promise(resolve => setTimeout(resolve, 0)); await new Promise(resolve => setTimeout(resolve, 0)); };
const route = (ref = "endpoint:existing") => ({ route_ref: ref, provider_id: "openrouter", endpoint: "https://openrouter.ai/api/v1", model: "existing/model", privacy: "remote_allowed", context_tokens: 16384, capacity: 1, credential_ref: "openrouter:saved", timeout_seconds: 180 });
const cli = () => ({ transport: "codex_cli", model: "configured-default", reasoning_effort: "high", context_tokens: 16384, capacity: 1, timeout_seconds: 90 });
function initial() {
  return { schema_version: 1, available: true, saved: { schema_version: 1, revision: 0, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 0, restart_required: false, load_error: null, limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] }, provider_limits: { openrouter: 2 }, running_provider_limits: { openrouter: 2 }, credentials: [],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null }, sha256: "b".repeat(64) }, loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
}
function harness({ value = initial(), hook = null, advanced = false, prepareResult = true, resourceValue = null, localPresets = [], initialPath = null, runtimeHook = null, runtimeInventory = null } = {}) {
  const panel = new Element("main"), calls = [], navigation = [], drafts = [], receipts = new Map();
  let identity = 0;
  const server = body => {
    if (body.action === "endpoints.status") return structuredClone(value);
    if (body.action === "load_presets") return { schema_version: 1, presets: structuredClone(localPresets) };
    if (body.command_id && receipts.has(body.command_id)) return structuredClone(receipts.get(body.command_id));
    let result;
    if (body.action === "endpoints.check") {
      result = { schema_version:1, provider_id:body.provider_id, endpoint:body.endpoint, credential_ref:body.credential_ref,
        verified:true, verification:"small_inference", model:body.model_ids[0] || "advertised/working", advertised_context_tokens:131072,
        attempts:[{model:body.model_ids[0] || "advertised/working",status:"verified"}], next_step:"Save the verified connection." };
    } else if (body.action === "endpoints.credential_save") {
      const credential = { credential_ref: `${body.provider}:${body.nickname}`, provider: body.provider, nickname: body.nickname, base_url: body.base_url, version: "c".repeat(32) };
      assert.equal(value.credentials.some(row => row.credential_ref === credential.credential_ref), false, "duplicate key effect");
      value.credentials.push(credential); result = { schema_version: 1, secret_included: false, credential };
    } else if (body.action === "endpoints.update") {
      assert.equal(body.expected_revision, value.saved.revision, "route revision");
      assert.equal(value.saved.routes.some(row => row.route_ref === body.route.route_ref), false, "duplicate route effect");
      value.saved = { ...value.saved, revision: value.saved.revision + 1, routes: [...value.saved.routes, structuredClone(body.route)] };
      value.restart_required = true; result = { schema_version: 1, saved: value.saved };
    } else if (body.action === "endpoints.harness_save") {
      assert.equal(body.expected_revision, value.harness.saved.revision, "harness revision");
      value.harness.saved = { ...value.harness.saved, revision: value.harness.saved.revision + 1, settings: structuredClone(body.settings) };
      value.provider_limits = { ...value.provider_limits, ...body.settings.provider_limits };
      value.harness.primary.configured_route_ref = body.settings.primary_route_ref || null;
      value.harness.restart_required = true; result = { schema_version: 1, saved: value.harness.saved };
    } else assert.fail(`unexpected endpoint effect ${body.action}`);
    if (body.command_id) receipts.set(body.command_id, structuredClone(result));
    return structuredClone(result);
  };
  const renderer = (advanced ? createEndpointSettingsRenderer : createFirstConnectionRenderer)({ panel: () => panel,
    prepareChat: prompt => { drafts.push(prompt); return prepareResult; }, initialPath,
    documentRef: { createElement: tag => new Element(tag) }, makeIdentity: prefix => `${prefix}-${++identity}`, navigate: (...args) => navigation.push(args),
    applicationClient: { invoke: async (path, options) => {
      if (path.startsWith("/components")) {
        assert.ok(runtimeHook, "No runtime job starts without an explicit click");
        const body=structuredClone(options.body || {action:"runtime_updates"}); calls.push(body);
        if (body.action === "runtime_updates") return runtimeInventory ?? {schema_version:1,automatic_installation_from_upstream:false,entries:[],jobs:{jobs:[]},notice:"Saved update state"};
        return runtimeHook(path, body, options);
      }
      if (path === "/resources?action=hardware") { assert.equal(options.method, "GET"); assert.equal(options.readOnly, true); calls.push({ action: "resources.hardware" }); return structuredClone(resourceValue); }
      assert.equal(path, "/models/fleet"); assert.equal(options.readOnly, ["endpoints.status", "cli.auth.status", "load_presets"].includes(options.body.action));
      const body = structuredClone(options.body); calls.push(body);
      return hook ? hook(body, () => server(body), options) : server(body);
    } } });
  const mount = renderer();
  const field = label => { const node = all(panel).find(node => node.attributes["aria-label"] === label); assert.ok(node, label); return node; };
  const button = text => { const node = all(panel).find(node => node.tagName === "BUTTON" && node.textContent === text); assert.ok(node, text); return node; };
  const set = (label, value) => { const node = field(label); node.value = value; node.dispatch(node.tagName === "SELECT" ? "change" : "input"); };
  return { panel, calls, value, navigation, drafts, mount, field, button, set, effects: () => calls.filter(body => body.action !== "endpoints.status") };
}
function fillNew(t, keyed = true) { t.set("Model ID", "vendor/model"); if (keyed) t.set("New API key", "test-only-key"); else t.set("API key choice", "none"); }

const accountUpdateJob = (active = false) => ({ job_id: "runtime-update-"+"d".repeat(40), state: active ? "running" : "completed", active, revision:1, message:"Account software checked.", created_at_ns:1780000000000000000 });
test("an already active CLI update is observed without submitting a second job", async () => {
  const requested=[]; const t=harness({runtimeHook(_path,body){requested.push(body);return accountUpdateJob();},
    runtimeInventory:{schema_version:1,automatic_installation_from_upstream:false,entries:[],jobs:{jobs:[]},notice:"Saved state",
      cli_updates:{components:[{component_id:"cli.grok",update_phase:"checking"}]}}});
  await settle();t.set("Connection path","cli");t.set("AI account","grok_cli");
  t.button("Update account software and model list").click();await settle();
  assert.equal(requested.length,0);assert.equal(t.button("Updating Grok…").disabled,true);
  assert.equal(t.field("AI account").disabled,false);assert.equal(t.button("Use this model for chat").disabled,false);
  assert.match(t.panel.textContent,/No second update was started/);t.mount.dispose();
});
test("account update refreshes choices for the selected account without saving or replacing draft settings", async () => {
  const value=initial(), requested=[];
  const t=harness({value,runtimeHook(_path,body){requested.push(body);value.cli_model_catalogs={grok_cli:{models:[{model:"new-model",display_name:"New model",reasoning_efforts:["default"]}]}};return accountUpdateJob();}});
  await settle();t.set("Connection path","cli");t.set("AI account","grok_cli");t.set("Custom model ID","my-model");t.set("Context budget (tokens)","8192");
  t.button("Update account software and model list").click();await settle();
  assert.deepEqual(requested[0].component_ids,["cli.grok"]);assert.equal(requested[0].confirmed,true);
  assert.equal(t.field("Custom model ID").value,"my-model");assert.equal(t.field("Context budget (tokens)").value,"8192");
  assert.ok(t.field("Model").children.some(n=>n.value==="new-model"));assert.equal(value.harness.saved.revision,0);
  assert.match(t.panel.textContent,/Model choices are ready/);t.mount.dispose();
});
test("unknown account update submission retries the identical job request", async () => {
  const requested=[];const t=harness({runtimeHook(_path,body){requested.push(body);if(requested.length===1)throw Error("lost response");return accountUpdateJob();}});
  await settle();t.set("Connection path","cli");t.button("Update account software and model list").click();await settle();
  assert.equal(t.field("AI account").disabled,false);assert.equal(t.button("Use this model for chat").disabled,false);
  t.set("AI account","grok_cli");
  t.button("Check Codex update request").click();await settle();
  assert.deepEqual(requested[0],requested[1]);assert.equal(requested.length,2);t.mount.dispose();
});
for (const [status, code, message, expected] of [[409,"components.update_busy","Busy",/Another runtime update is running/],
  [400,"ui.invalid_request","Runtime update history is full; remove a finished record first",/Update history is full/]]) {
  test(`definite account update rejection ${code} leaves setup usable and permits a fresh request`, async () => {
    const requests=[]; const t=harness({runtimeHook(_path,body) {requests.push(body);throw Object.assign(new Error(message),{status,code});}});
    await settle();t.set("Connection path","cli");
    t.button("Update account software and model list").click();await settle();
    assert.match(t.panel.textContent,expected);assert.equal(t.field("AI account").disabled,false);
    assert.equal(t.button("Use this model for chat").disabled,false);
    t.button("Update account software and model list").click();await settle();
    assert.notEqual(requests[0].operation_id,requests[1].operation_id);
    t.mount.dispose();
  });
}
test("account update cancellation targets the admitted job and reports its terminal state", async () => {
  const requested=[];const t=harness({runtimeHook(_path,body){requested.push(body);return body.action==="runtime_update_cancel"?{...accountUpdateJob(),state:"cancelled",revision:2}:accountUpdateJob(true);}});
  await settle();t.set("Connection path","cli");t.button("Update account software and model list").click();await settle();
  t.button("Cancel account update").click();await settle();
  assert.deepEqual(requested.map(r=>r.action),["runtime_cli_update","runtime_update_cancel"]);
  assert.equal(requested[1].job_id,accountUpdateJob().job_id);assert.match(t.panel.textContent,/update cancelled/);t.mount.dispose();
});

for (const transport of ["codex_cli", "grok_cli", "claude_agent_sdk"]) {
  test(`account model picker and reasoning work for ${transport} without changing saved settings`, async () => {
    const value = initial();
    value.cli_model_catalogs = { [transport]: { models: [{ model: "available-model", display_name: "Available model",
      reasoning_efforts: ["default", "low", "high"], default_reasoning_effort: "default" }] } };
    const t = harness({ value }); await settle();
    t.set("Connection path", "cli"); t.set("AI account", transport);
    assert.ok(t.field("Model").children.some(n => n.value === "available-model"));
    t.set("Model", "available-model");
    assert.equal(t.field("Custom model ID").value, "available-model");
    assert.deepEqual(t.field("Reasoning level").children.map(n => n.value), ["", "low", "high"]);
    assert.equal(t.effects().length, 0);
    t.set("Model", "__custom");
    assert.ok(all(t.panel).some(n => n.tagName === "DETAILS" && n.open));
    t.set("Custom model ID", "manual-model");
    assert.equal(t.field("Model").value, "__custom");
    assert.equal(t.effects().length, 0); t.mount.dispose();
  });
}
test("missing account metadata retains usable default and reasoning controls", async () => {
  const t = harness(); await settle(); t.set("Connection path", "cli"); t.set("AI account", "grok_cli");
  assert.deepEqual(t.field("Reasoning level").children.map(n => n.value), ["", "low", "medium", "high", "xhigh"]);
  assert.ok(t.field("Model").children.some(n => n.value === "configured-default"));
  t.mount.dispose();
});
test("choosing a model without adjustable reasoning clears the earlier effort", async () => {
  const value = initial(); value.cli_model_catalogs = { claude_agent_sdk: { models: [{ model: "fixed", display_name: "Fixed", reasoning_efforts: ["default"], reasoning_supported: false }] } };
  const t = harness({ value }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk");
  t.set("Reasoning level", "high"); t.set("Model", "fixed");
  assert.deepEqual(t.field("Reasoning level").children.map(node => node.value), [""]);
  assert.equal(t.field("Reasoning level").value, ""); t.mount.dispose();
});
test("Connect opens the saved account while explicit Welcome choices and user steering are preserved", async () => {
  const value = initial(); value.harness.primary.configured_cli_transport = "grok_cli";
  value.harness.saved.settings.cli.worker = { transport: "grok_cli", model: "configured-default", reasoning_effort: "high", context_tokens: 8192, capacity: 1 };
  const t = harness({ value }); await settle();
  assert.equal(t.field("Connection path").value, "cli"); assert.equal(t.field("AI account").value, "grok_cli");
  t.set("Connection path", "api"); t.button("Refresh saved status").click(); await settle();
  assert.equal(t.field("Connection path").value, "api"); t.mount.dispose();
  const explicit = harness({ value, initialPath: "api" }); await settle();
  assert.equal(explicit.field("Connection path").value, "api"); explicit.mount.dispose();
});

for (const [name, primary, routes, expected] of [
  ["first use", {}, [], "Connect your first model"],
  ["saved API primary", { configured_route_ref: "endpoint:existing" }, [route()], "Manage model connections"],
  ["saved CLI primary", { configured_cli_transport: "codex_cli", loaded_transport: "codex_cli" }, [], "Manage model connections"],
  ["saved native primary", { configured_local_route_ref: "local:main" }, [], "Manage model connections"],
  ["saved connection without a primary", {}, [route()], "Choose a chat model"]
]) {
  test(`Connect heading reflects ${name} without claiming connection health`, async () => {
    const value = initial();
    Object.assign(value.harness.primary, primary); value.saved.routes = routes;
    const t = harness({ value }); await settle();
    assert.equal(all(t.panel).find(node => node.tagName === "H2").textContent, expected);
    assert.ok(t.calls.every(call => ["endpoints.status", "cli.auth.status"].includes(call.action)));
    if (primary.loaded_transport) assert.match(t.panel.textContent, /Send a message in Chat to check the connection/);
    t.mount.dispose();
  });
}

test("saved native primary uses exact recipe and preserves other connections without loading", async () => {
  const value = initial();
  value.harness.saved.settings.cli.reviewer = cli();
  const configuration = { instance_id: "native-main", gpu_uuids: ["GPU-owned"],
    engine_options: { tensor_split: [1, 0] }, model_binding: { revision: "frozen" } };
  const t = harness({ value, localPresets: [{ name: "Qwen 16K", configuration }] }); await settle();
  t.set("Connection type", "local");
  assert.equal(t.button("Use local setup for chat").disabled, true);
  t.button("Show saved local setups").click(); await settle();
  t.set("Local primary setup", "Qwen 16K");
  t.button("Use local setup for chat").click(); await settle();
  const save = t.calls.find(row => row.action === "endpoints.harness_save");
  assert.deepEqual(save.settings.primary_local_setup, configuration);
  assert.deepEqual(save.settings.cli.reviewer, cli());
  assert.equal(save.settings.cli.worker, undefined);
  assert.equal(save.settings.primary_route_ref, null);
  assert.equal(save.settings.provider_limits["agent-rocko-local"], 2);
  assert.match(t.panel.textContent, /Local default saved/);
  assert.match(t.panel.textContent, /review and load it/);
  assert.deepEqual(t.calls.map(row => row.action), ["endpoints.status", "load_presets", "endpoints.harness_save", "endpoints.status"]);
});

test("switching from native primary to API or CLI clears only the old primary recipe", async () => {
  for (const choice of ["api", "cli"]) {
    const value = initial();
    value.harness.saved.settings.primary_local_setup = { instance_id: "native-main", gpu_uuids: [] };
    value.harness.saved.settings.cli.reviewer = cli();
    const t = harness({ value }); await settle();
    if (choice === "api") { fillNew(t, false); t.button("Save and use for chat").click(); }
    else { t.set("Connection path", "cli"); t.button("Use this model for chat").click(); }
    await settle();
    const save = t.calls.find(row => row.action === "endpoints.harness_save");
    assert.equal(Object.hasOwn(save.settings, "primary_local_setup"), false);
    assert.deepEqual(save.settings.cli.reviewer, cli());
  }
});

test("first connection reads only saved metadata and labels loaded configuration honestly", async () => {
  const value = initial(); value.harness.primary.loaded_transport = "openai_compatible";
  value.source = "startup_override"; value.load_error = "fixture"; value.harness.overridden = ["primary_route_ref"];
  const t = harness({ value }); await settle();
  assert.deepEqual(t.calls, [{ action: "endpoints.status" }]);
  assert.equal(t.field("Provider name").parentNode.hidden, true); assert.equal(t.field("API base URL").parentNode.hidden, true);
  assert.match(t.panel.textContent, /Send a message in Chat to check the connection/); assert.match(t.panel.textContent, /Explicit launch settings override/); assert.match(t.panel.textContent, /Startup configuration needs attention/);
  t.button("Open current Chat").click(); t.button("Advanced connections and role settings").click();
  assert.deepEqual(t.navigation, [["chat", "conversation"], ["models", "connections"]]);
  t.mount.dispose();
});

test("first connection selects primary on first successful read and preserves deliberate choices thereafter", async () => {
  const value = initial(); value.saved.routes = [route(), route("endpoint:other")];
  value.harness.saved.settings.primary_route_ref = "endpoint:existing";
  value.harness.primary.configured_route_ref = "endpoint:existing"; value.harness.primary.loaded_route_ref = "endpoint:existing";
  let unavailable = true;
  const t = harness({ value, hook(body, commit) { if (body.action === "endpoints.status" && unavailable) { unavailable = false; return { schema_version: 1, available: false }; } return commit(); } });
  await settle(); assert.equal(t.field("Connection to use").value, "new");
  t.button("Refresh saved status").click(); await settle();
  assert.equal(t.field("Connection to use").value, "endpoint:existing"); assert.equal(t.button("Save and use for chat").disabled, true);
  t.button("Save and use for chat").click(); assert.deepEqual(t.effects(), []);
  t.set("Connection to use", "new"); t.set("Connection type", "compatible"); t.set("API base URL", "https://example.invalid/v1"); t.set("Model ID", "deliberate/draft"); t.set("Context size", "32768");
  assert.equal(t.field("Provider name").parentNode.hidden, false); assert.equal(t.field("API base URL").parentNode.hidden, false);
  t.button("Refresh saved status").click(); await settle();
  assert.equal(t.field("Connection to use").value, "new"); assert.equal(t.field("Model ID").value, "deliberate/draft"); assert.equal(t.field("Context size").value, "32768");
  t.set("Connection to use", "endpoint:other"); t.button("Refresh saved status").click(); await settle();
  assert.equal(t.field("Connection to use").value, "endpoint:other"); assert.equal(t.button("Save and use for chat").disabled, false);
  t.set("Connection to use", "endpoint:existing"); assert.equal(t.button("Save and use for chat").disabled, true);
  assert.deepEqual(t.effects(), []); t.mount.dispose();
});

test("first connection reuses existing route and preserves all unrelated startup settings", async () => {
  const value = initial(); value.saved.routes = [route()]; value.provider_limits.openrouter = 4;
  value.harness.saved.settings = { schema_version: 1, provider_limits: { openrouter: 4, other: 7 }, cli: { worker: cli(), reviewer: cli() }, background_slots: 3, model_timeout_seconds: 240, model_temperature: 0.3, lm_studio: { endpoint: "http://localhost:1234", windows_python: "" } };
  const original = structuredClone(value.harness.saved.settings);
  const t = harness({ value }); await settle(); t.set("Connection to use", "endpoint:existing"); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.effects().length, 1);
  const settings = t.effects()[0].settings;
  delete original.cli.worker; original.primary_route_ref = "endpoint:existing"; assert.deepEqual(settings, original);
  assert.equal(value.saved.routes[0].credential_ref, "openrouter:saved");
  assert.match(t.panel.textContent, /Restart Rocko/); assert.match(t.panel.textContent, /No model was contacted/);
  assert.equal(t.button("Save and use for chat").disabled, true);
  t.button("Save and use for chat").click(); await settle(); assert.equal(t.effects().length, 1); t.mount.dispose();
});

test("first connection discloses budget and saves budget, key, route, primary once", async () => {
  const value = initial(); value.provider_limits = {}; value.harness.saved.settings.background_slots = 2;
  const t = harness({ value }); await settle(); fillNew(t);
  assert.match(t.panel.textContent, /openrouter request budget to at least 3/);
  const save = t.button("Save and use for chat"); save.click(); save.click(); await settle();
  assert.deepEqual(t.effects().map(row => row.action), ["endpoints.harness_save", "endpoints.credential_save", "endpoints.check", "endpoints.update", "endpoints.harness_save"]);
  assert.equal(t.effects()[0].settings.provider_limits.openrouter, 3);
  assert.equal(t.effects()[4].expected_revision, 1); assert.equal(value.harness.saved.settings.primary_route_ref, value.saved.routes[0].route_ref);
  assert.equal(t.field("New API key").value, ""); assert.equal(t.panel.textContent.includes("test-only-key"), false);
  assert.equal(t.effects().filter(row => Object.hasOwn(row, "secret")).length, 1);
  assert.equal(t.field("Connection to use").value, value.saved.routes[0].route_ref);
  assert.equal(t.button("Save and use for chat").disabled, true); t.mount.dispose();
});

test("DeepSeek preset respects an explicit model and key and checks before saving the remote connection", async () => {
  const t = harness(); await settle();
  t.set("New API key", "unsent-openrouter-key"); t.set("Connection type", "deepseek");
  assert.equal(t.field("Provider name").value, "deepseek");
  assert.equal(t.field("Provider name").parentNode.hidden, true);
  assert.equal(t.field("API base URL").value, "https://api.deepseek.com/v1");
  assert.equal(t.field("API base URL").parentNode.hidden, true);
  assert.equal(t.field("API key choice").value, "new");
  assert.equal(t.field("New API key").value, "");
  assert.equal(t.field("Model ID").value, "");
  assert.equal(t.field("Context size").value, "16384");
  assert.equal(t.button("Find available models").disabled, true);
  assert.deepEqual(t.calls, [{ action: "endpoints.status" }]);
  t.set("Model ID", " user-chosen-model "); t.set("Context size", "32768"); t.set("New API key", "test-only-deepseek-key");
  t.button("Save and use for chat").click(); await settle();
  assert.deepEqual(t.effects().map(row => row.action), ["endpoints.harness_save", "endpoints.credential_save", "endpoints.check", "endpoints.update", "endpoints.harness_save"]);
  const key = t.effects().find(row => row.action === "endpoints.credential_save");
  const saved = t.value.saved.routes[0];
  assert.equal(key.provider, "deepseek"); assert.equal(key.base_url, "https://api.deepseek.com/v1");
  assert.equal(saved.provider_id, "deepseek"); assert.equal(saved.endpoint, key.base_url);
  assert.equal(saved.credential_ref, "deepseek:" + key.nickname); assert.equal(saved.privacy, "remote_allowed");
  assert.equal(saved.model, "user-chosen-model"); assert.equal(saved.context_tokens, 32768);
  assert.equal(t.field("New API key").value, ""); assert.equal(t.panel.textContent.includes("test-only-deepseek-key"), false);
  assert.match(t.panel.textContent, /Restart Rocko/); t.mount.dispose();
});

test("DeepSeek preset reuses only a key matching its provider and exact API base", async () => {
  const value = initial();
  value.credentials = [
    { credential_ref: "deepseek:other", provider: "deepseek", base_url: "https://example.invalid/v1", version: "c".repeat(32) },
    { credential_ref: "openrouter:wrong-provider", provider: "openrouter", base_url: "https://api.deepseek.com/v1", version: "d".repeat(32) },
    { credential_ref: "deepseek:matching", provider: "deepseek", base_url: "https://api.deepseek.com/v1", version: "e".repeat(32) },
  ];
  const t = harness({ value }); await settle(); t.set("Connection type", "deepseek");
  assert.equal(t.field("API key choice").value, "deepseek:matching");
  assert.deepEqual(t.field("API key choice").children.map(row => row.value), ["none", "new", "deepseek:matching"]);
  assert.deepEqual(t.calls, [{ action: "endpoints.status" }]);
  t.set("Model ID", "exact-model"); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.effects().some(row => row.action === "endpoints.credential_save"), false);
  assert.equal(value.saved.routes[0].credential_ref, "deepseek:matching");
  assert.equal(value.saved.routes[0].privacy, "remote_allowed");
  assert.equal(value.saved.routes[0].endpoint, "https://api.deepseek.com/v1"); t.mount.dispose();
});

test("first connection saves local API without credentials and keeps configured context", async () => {
  const t = harness(); await settle(); t.set("Connection type", "local"); t.set("Model ID", "served-model"); t.set("Context size", "32768");
  assert.equal(t.field("Provider name").parentNode.hidden, true); assert.equal(t.field("API base URL").parentNode.hidden, false);
  t.button("Save and use for chat").click(); await settle();
  const saved = t.effects().find(row => row.action === "endpoints.update").route;
  assert.equal(saved.privacy, "local_only"); assert.equal(saved.credential_ref, null); assert.equal(saved.context_tokens, 32768);
  assert.equal(saved.endpoint, "http://127.0.0.1:1234/v1"); assert.equal(t.effects().some(row => row.action === "endpoints.credential_save"), false); t.mount.dispose();
});

for (const [label, change, error] of [
  ["bad context", t => t.set("Context size", "4"), /Context size must/],
  ["credential URL", t => { t.set("Connection type", "compatible"); t.set("API base URL", "https://user:password@example.invalid/v1"); }, /without credentials/],
  ["HTTP key", t => { t.set("Connection type", "local"); t.set("API key choice", "new"); t.set("New API key", "test-only-key"); }, /requires HTTPS/],
  ["null key", t => t.set("New API key", "test\0key"), /without null characters/],
]) test(`first connection rejects ${label} before any effect`, async () => {
  const t = harness(); await settle(); fillNew(t); change(t); t.button("Save and use for chat").click(); await settle();
  assert.deepEqual(t.effects(), []); assert.match(t.panel.textContent, error); t.mount.dispose();
});

for (const committed of [true, false]) test(`first connection reconciles uncertain key without automatic secret replay (${committed})`, async () => {
  let first = true;
  const t = harness({ hook(body, commit) {
    if (body.action === "endpoints.credential_save" && first) { first = false; if (committed) commit(); throw new Error("lost key acknowledgement"); }
    return commit();
  } }); await settle(); fillNew(t); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.field("New API key").value, ""); assert.equal(t.button("Continue setup").disabled, true);
  t.button("Continue setup").click(); assert.equal(t.effects().length, 1);
  t.button("Refresh saved status").click(); await settle();
  if (!committed) { t.button("Continue setup").click(); await settle(); assert.equal(t.effects().length, 1); t.set("New API key", "reentered-test-key"); }
  t.button("Continue setup").click(); await settle();
  assert.equal(t.effects().filter(row => row.action === "endpoints.credential_save").length, committed ? 1 : 2);
  assert.equal(t.value.saved.routes.length, 1); assert.match(t.panel.textContent, /Connection and primary choice saved/); t.mount.dispose();
});

for (const action of ["endpoints.update", "endpoints.harness_save"]) test(`first connection replays exact uncertain ${action} without repeating key`, async () => {
  let lost = false;
  const t = harness({ hook(body, commit) { const result = commit(); if (body.action === action && !lost) { lost = true; throw new Error("lost receipt"); } return result; } });
  await settle(); fillNew(t); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.field("Model ID").disabled, true); assert.match(t.panel.textContent, /same request/);
  t.button("Check save").click(); await settle();
  const writes = t.effects().filter(row => row.action === action); assert.deepEqual(writes[0], writes[1]);
  assert.equal(t.effects().filter(row => row.action === "endpoints.credential_save").length, 1);
  assert.equal(t.value.saved.routes.length, 1); assert.match(t.panel.textContent, /Connection and primary choice saved/); t.mount.dispose();
});

test("first connection refreshes a partial rejection and reuses the committed route", async () => {
  let first = true;
  const t = harness({ hook(body, commit) { if (body.action === "endpoints.harness_save" && first) { first = false; throw Object.assign(new Error("conflict"), { code: "models.endpoints.conflict" }); } return commit(); } });
  await settle(); fillNew(t); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.button("Save and use for chat").disabled, true); assert.equal(t.value.saved.routes.length, 1);
  t.button("Refresh saved status").click(); await settle(); assert.equal(t.field("Connection to use").value, t.value.saved.routes[0].route_ref);
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.effects().filter(row => row.action === "endpoints.update").length, 1); assert.equal(t.effects().filter(row => row.action === "endpoints.credential_save").length, 1); t.mount.dispose();
});

test("first connection refreshes route rejection and reuses the committed key", async () => {
  let first = true;
  const t = harness({ hook(body, commit) { if (body.action === "endpoints.update" && first) { first = false; throw Object.assign(new Error("conflict"), { code: "models.endpoints.conflict" }); } return commit(); } });
  await settle(); fillNew(t); t.button("Save and use for chat").click(); await settle();
  t.button("Refresh saved status").click(); await settle(); assert.equal(t.field("API key choice").value, t.value.credentials[0].credential_ref);
  t.button("Save and use for chat").click(); await settle(); assert.equal(t.effects().filter(row => row.action === "endpoints.credential_save").length, 1); t.mount.dispose();
});

test("first connection rejects a receipt that changes nested reviewer settings", async () => {
  const value = initial(); value.saved.routes = [route()]; value.harness.saved.settings.cli.reviewer = cli();
  const t = harness({ value, hook(body, commit) { const result = commit(); if (body.action === "endpoints.harness_save") result.saved.settings.cli.reviewer.model = "wrong/model"; return result; } });
  await settle(); t.set("Connection to use", "endpoint:existing"); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.button("Check save").disabled, false); assert.doesNotMatch(t.panel.textContent, /Connection and primary choice saved/); t.mount.dispose();
});

for (const value of [{ schema_version: 1, available: false }, { ...initial(), saved: { revision: 0, routes: [null] } }]) test(`first connection blocks unavailable or malformed status (${value.available})`, async () => {
  const t = harness({ value }); await settle(); assert.equal(t.button("Save and use for chat").disabled, true); assert.equal(t.field("New API key").disabled, true);
  t.button("Save and use for chat").click(); assert.deepEqual(t.effects(), []); t.mount.dispose();
});

test("first connection matches an existing key after trimming all trailing URL slashes", async () => {
  const value = initial(); value.credentials = [{ credential_ref: "compatible:saved", provider: "compatible", base_url: "https://example.invalid/v1", version: "c".repeat(32) }];
  const t = harness({ value }); await settle(); t.set("Connection type", "compatible"); t.set("API base URL", "https://example.invalid/v1///"); t.set("Model ID", "served-model");
  assert.equal(t.field("API key choice").value, "compatible:saved"); t.button("Save and use for chat").click(); await settle();
  const saved = t.effects().find(row => row.action === "endpoints.update").route;
  assert.equal(saved.endpoint, "https://example.invalid/v1"); assert.equal(saved.credential_ref, "compatible:saved"); assert.equal(t.effects().some(row => row.action === "endpoints.credential_save"), false); t.mount.dispose();
});

test("first connection creates a budget for a valid provider name inherited by plain objects", async () => {
  const t = harness(); await settle(); t.set("Connection type", "compatible"); t.set("Provider name", "constructor"); t.set("API base URL", "https://example.invalid/v1"); t.set("Model ID", "served-model");
  assert.match(t.panel.textContent, /constructor request budget to at least 2/);
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.effects()[0].action, "endpoints.harness_save"); assert.equal(t.effects()[0].settings.provider_limits.constructor, 2); t.mount.dispose();
});

test("first connection suspension scrubs secret, rejects late receipt and resumes exact route check", async () => {
  let deliver; let hold = true;
  const t = harness({ hook(body, commit) { const result = commit(); if (body.action === "endpoints.update" && hold) { hold = false; return new Promise(resolve => { deliver = () => resolve(result); }); } return result; } });
  await settle(); fillNew(t); t.button("Save and use for chat").click(); await settle();
  t.mount.suspend(); assert.equal(t.field("New API key").value, ""); deliver(); await settle();
  assert.equal(t.effects().filter(row => row.action === "endpoints.harness_save").length, 0);
  t.mount.resume(); await settle(); t.button("Check save").click(); await settle();
  assert.equal(t.value.saved.routes.length, 1); assert.equal(t.effects().filter(row => row.action === "endpoints.credential_save").length, 1); t.mount.dispose();
});

test("first connection disposal clears unsubmitted secret and ignores late initial status", async () => {
  const t = harness(); await settle(); t.set("New API key", "unsent-test-key"); t.mount.dispose(); assert.equal(t.field("New API key").value, "");
  let deliver;
  const late = harness({ hook: (_body, commit) => new Promise(resolve => { deliver = () => resolve(commit()); }) });
  late.mount.dispose(); deliver(); await settle(); assert.deepEqual(late.effects(), []); assert.equal(late.button("Save and use for chat").disabled, true);
});

for (const role of ["Coding", "Review"]) test(`advanced ${role} CLI selection respects mutually exclusive API primary`, async () => {
  const value = initial(); value.saved.routes = [route()]; value.harness.saved.settings.primary_route_ref = "endpoint:existing";
  const t = harness({ value, advanced: true }); await settle(); t.set(`${role} CLI`, "codex_cli"); t.button("Save harness settings").click(); await settle();
  assert.equal(t.effects()[0].settings.primary_route_ref, role === "Coding" ? null : "endpoint:existing"); t.mount.dispose();
});

test("guided paths show one form and prepare a user-reviewed setup draft without sending work", async () => {
  const t = harness(); await settle();
  const visible = node => !node.hidden && (!node.parentNode || visible(node.parentNode));
  assert.equal(visible(t.field("Model ID")), true); assert.equal(visible(t.field("Custom model ID")), false);
  t.set("Connection path", "cli"); assert.equal(visible(t.field("Model ID")), false); assert.equal(visible(t.field("Custom model ID")), true);
  t.set("Connection path", "lmstudio"); assert.equal(visible(t.field("Custom model ID")), false); assert.equal(visible(t.field("LM Studio server URL")), true);
  t.button("Ask Rocko about LM Studio").click(); assert.equal(t.drafts.length, 1); assert.match(t.drafts[0], /read-only tools/); assert.match(t.drafts[0], /Use saved credentials when available and offer the connection form/);
  assert.deepEqual(t.effects(), []); t.mount.dispose();
  const missing = harness({ prepareResult: false }); await settle(); missing.button("Ask Rocko to guide setup").click();
  assert.match(missing.panel.textContent, /primary chat first/); assert.deepEqual(missing.effects(), []); missing.mount.dispose();
});

const modelList = (body, models = [{ id: "vendor/advertised", context_tokens: 131072, max_output_tokens: 2048 }]) => ({ schema_version: 1, provider_id: body.provider_id, endpoint: body.endpoint, source: "endpoint_models", verification: "advertised_only", models, count: models.length, returned_count: models.length, truncated: false });

test("hosted presets use the advertised URL and preserve explicit free-tier and context choices", async () => {
  const value=initial();
  value.hosted_providers=[{provider_id:"groq",name:"Groq",endpoint:"https://api.groq.com/openai/v1",available:true,note:"Account access needs verification.",usage_url:"https://console.groq.com/settings/limits"}];
  const t=harness({value,hook(body,commit){return body.action==="endpoints.models"?modelList(body):commit();}});await settle();
  t.set("Connection type","groq");t.set("Account usage","free_tier");t.set("API key choice","none");
  t.button("Find available models").click();await settle();t.set("Advertised model","vendor/advertised");
  assert.equal(t.field("API base URL").value,"https://api.groq.com/openai/v1");
  assert.equal(t.field("Context size").value,"131072");t.set("Context size","65536");
  t.button("Save and use for chat").click();await settle();
  assert.equal(t.value.saved.routes[0].max_output_tokens,2048);
  assert.equal(t.value.saved.routes[0].usage_policy,"free_tier");assert.equal(t.value.saved.routes[0].context_tokens,65536);
  t.mount.dispose();
});

for (const [label, chosen, advertised, expected] of [
  ["automatic discovered ceiling", null, 1048576, 1048576],
  ["explicit smaller cap", "32768", 1048576, 32768],
  ["explicit cap above advertised maximum", "131072", 65536, 65536],
]) test(`hosted connection check saves ${label}`, async () => {
  const t = harness({ hook(body, commit) {
    const result = commit();
    if (body.action === "endpoints.check") result.advertised_context_tokens = advertised;
    return result;
  } }); await settle();
  t.set("API key choice", "none");
  if (chosen !== null) t.set("Context size", chosen);
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes.length, 1);
  assert.equal(t.value.saved.routes[0].context_tokens, expected);
  t.mount.dispose();
});

for (const keyed of [false, true]) test(`unknown hosted limit requires explicit input and preserves earlier setup (${keyed})`, async () => {
  const t = harness({ hook(body, commit) {
    const result = commit();
    if (body.action === "endpoints.check") result.advertised_context_tokens = null;
    return result;
  } }); await settle();
  if (keyed) t.set("New API key", "test-only-key");
  else t.set("API key choice", "none");
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes.length, 0);
  assert.equal(t.value.harness.saved.settings.primary_route_ref, undefined);
  assert.equal(t.value.credentials.length, Number(keyed));
  assert.match(t.panel.textContent, /Enter the usable context explicitly before saving/);
  assert.equal(t.field("Context size").disabled, false);
  t.set("Context size", "65536");
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes[0].context_tokens, 65536);
  // A just-saved key first acquires its version metadata during refresh;
  // that changed credential binding correctly invalidates the small-check cache.
  assert.equal(t.calls.filter(row => row.action === "endpoints.check").length, 1 + Number(keyed));
  assert.equal(t.calls.filter(row => row.action === "endpoints.credential_save").length, Number(keyed));
  t.mount.dispose();
});

for (const change of ["kind", "endpoint", "provider"]) test(`manual cap does not follow a different hosted connection (${change})`, async () => {
  const t = harness(); await settle();
  t.set("Connection type", "compatible"); t.set("API base URL", "https://first.test/v1");
  t.set("Provider name", "custom"); t.set("Context size", "8192");
  if (change === "kind") t.set("Connection type", "deepseek");
  else if (change === "endpoint") t.set("API base URL", "https://second.test/v1");
  else t.set("Provider name", "other");
  t.set("API key choice", "none");
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes[0].context_tokens, 131072);
  t.mount.dispose();
});

test("hosted catalog selection preserves a deliberate cap", async () => {
  const t = harness({ hook(body, commit) {
    return body.action === "endpoints.models" ? modelList(body) : commit();
  } }); await settle();
  t.set("API key choice", "none"); t.set("Context size", "32768");
  t.button("Find available models").click(); await settle();
  t.set("Advertised model", "vendor/advertised");
  assert.equal(t.field("Context size").value, "32768");
  t.mount.dispose();
});

test("a local server advertised maximum never overwrites its actual loaded context", async () => {
  const t=harness({hook(body,commit){return body.action==="endpoints.models"?modelList(body):commit();}});await settle();
  t.set("Connection type","local");t.set("Context size","8192");
  t.button("Find available models").click();await settle();t.set("Advertised model","vendor/advertised");
  assert.equal(t.field("Context size").value,"8192");t.mount.dispose();
});

test("hosted model discovery saves only the key first and uses the editable advertised context", async () => {
  const t = harness({ hook(body, commit) { return body.action === "endpoints.models" ? modelList(body) : commit(); } }); await settle();
  t.set("New API key", "test-only-key"); t.button("Save API key").click(); await settle();
  assert.deepEqual(t.effects().map(row => row.action), ["endpoints.credential_save"]); assert.equal(t.value.saved.routes.length, 0);
  assert.equal(t.field("New API key").value, ""); assert.equal(t.field("API key choice").value, t.value.credentials[0].credential_ref);
  t.button("Find available models").click(); await settle();
  const request = t.effects().find(row => row.action === "endpoints.models");
  assert.equal(Object.hasOwn(request, "secret"), false); assert.equal(request.credential_ref, t.value.credentials[0].credential_ref);
  t.set("Advertised model", "vendor/advertised"); assert.equal(t.field("Model ID").value, "vendor/advertised");
  assert.equal(t.field("Context size").value, "131072"); assert.match(t.panel.textContent, /adjust it for your account/);
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.effects().filter(row => row.action === "endpoints.credential_save").length, 1); assert.equal(t.value.saved.routes[0].model, "vendor/advertised"); t.mount.dispose();
});

for (const committed of [true, false]) test(`standalone key discovery reconciles lost acknowledgement without replay (${committed})`, async () => {
  const t = harness({ hook(body, commit) { if (body.action === "endpoints.credential_save") { if (committed) commit(); throw new Error("lost"); } return commit(); } }); await settle();
  t.set("New API key", "test-only-key"); t.button("Save API key").click(); await settle();
  assert.equal(t.field("New API key").value, ""); assert.equal(t.button("Save API key").disabled, true);
  t.button("Refresh saved status").click(); await settle();
  assert.equal(t.effects().length, 1); assert.equal(t.field("API key choice").value, committed ? t.value.credentials[0].credential_ref : "new");
  assert.equal(t.value.saved.routes.length, 0); t.mount.dispose();
});

test("public model catalog discovery uses no key and changing endpoint clears stale choices", async () => {
  const t = harness({ hook(body, commit) { return body.action === "endpoints.models" ? modelList(body, [{ id: "<literal-model>", context_tokens: null }]) : commit(); } }); await settle();
  t.set("API key choice", "none"); t.button("Find available models").click(); await settle();
  assert.equal(t.effects()[0].credential_ref, null); t.set("Advertised model", "<literal-model>");
  assert.equal(t.field("Model ID").value, "<literal-model>"); assert.match(t.panel.textContent, /did not advertise a context/);
  t.set("Connection type", "compatible"); assert.equal(t.field("Advertised model").parentNode.hidden, true); t.mount.dispose();
});

test("malformed model catalog leaves manual setup available", async () => {
  const t = harness({ hook(body, commit) { return body.action === "endpoints.models" ? { ...modelList(body), verification: "account_verified" } : commit(); } }); await settle();
  t.set("API key choice", "none"); t.button("Find available models").click(); await settle();
  assert.match(t.panel.textContent, /enter the model ID manually/); assert.equal(t.field("Advertised model").parentNode.hidden, true); assert.equal(t.field("Model ID").disabled, false); t.mount.dispose();
});

test("guided CLI primary merges settings, explicit budget and advertised reasoning without touching reviewer", async () => {
  const value = initial(); value.harness.saved.settings = { schema_version: 1, provider_limits: { other: 4 }, cli: { reviewer: cli() }, background_slots: 2, primary_route_ref: "endpoint:existing", model_timeout_seconds: 240, lm_studio: { endpoint: "http://localhost:1234", windows_python: "" } };
  value.cli_model_catalogs = { codex_cli: { models: [{ model: "advertised-coder", display_name: "Coder", reasoning_efforts: ["medium", "high"], default_reasoning_effort: "medium" }], detail: "Saved CLI list" } };
  const original = structuredClone(value.harness.saved.settings), t = harness({ value }); await settle(); t.set("Connection path", "cli");
  t.set("Model", "advertised-coder"); t.set("Reasoning level", "high"); t.set("Context budget (tokens)", "32768");
  t.button("Use this model for chat").click(); await settle();
  assert.equal(t.effects().length, 1); const saved = t.effects()[0].settings;
  assert.deepEqual(saved.cli.reviewer, original.cli.reviewer); assert.deepEqual(saved.lm_studio, original.lm_studio); assert.equal(saved.model_timeout_seconds, 240);
  assert.equal(saved.primary_route_ref, null); assert.equal(saved.provider_limits["openai.codex-cli"], 3); assert.equal(saved.provider_limits.other, 4);
  assert.deepEqual(saved.cli.worker, { transport: "codex_cli", model: "advertised-coder", reasoning_effort: "high", context_tokens: 32768, capacity: 1 });
  assert.match(t.panel.textContent, /Restart Rocko/); t.mount.dispose();
});

test("uncertain guided CLI settings save retries identical request, not sign-in", async () => {
  let lost = true; const t = harness({ hook(body, commit) { const result = commit(); if (body.action === "endpoints.harness_save" && lost) { lost = false; throw new Error("lost"); } return result; } }); await settle();
  t.set("Connection path", "cli"); t.button("Use this model for chat").click(); await settle();
  assert.equal(t.field("Custom model ID").disabled, true); assert.equal(t.field("Connection path").disabled, true);
  t.button("Check model save").click(); await settle(); assert.deepEqual(t.effects()[0], t.effects()[1]);
  assert.equal(t.value.harness.saved.revision, 1); assert.equal(t.effects().some(row => row.action.startsWith("cli.auth")), false); t.mount.dispose();
});

test("LM Studio management preserves primary and reviewer and can prepare a direct API form", async () => {
  const value = initial(); value.harness.saved.settings.cli.worker = cli(); value.harness.saved.settings.cli.reviewer = cli();
  const original = structuredClone(value.harness.saved.settings), t = harness({ value }); await settle(); t.set("Connection path", "lmstudio");
  t.set("LM Studio server URL", "http://localhost:1234/v1"); t.button("Save LM Studio connection").click(); await settle(); assert.deepEqual(t.effects(), []);
  t.set("LM Studio server URL", "http://localhost:1234"); t.button("Save LM Studio connection").click(); await settle();
  assert.deepEqual(t.effects()[0].settings, { ...original, lm_studio: { endpoint: "http://localhost:1234", windows_python: "" } });
  t.button("Use its API for chat").click(); assert.equal(t.field("Connection path").value, "api"); assert.equal(t.field("API base URL").value, "http://localhost:1234/v1");
  assert.equal(t.field("Connection type").value, "local"); assert.equal(t.effects().length, 1); t.mount.dispose();
});

const authJob = (changes = {}) => ({ job_id: "auth-fixture", role: "worker", phase: "waiting", detail: "Complete official browser sign-in", started_at_ns: 1, updated_at_ns: 2, sign_in_url: "https://claude.com/cai/oauth/authorize?state=fixture", device_code: null, requires_code: true, ...changes });

test("CLI sign-in is explicit, clears codes after failure and refreshes instead of replaying", async () => {
  const t = harness({ hook(body, commit) {
    if (body.action === "cli.auth.start") return { schema_version: 1, job: authJob() };
    if (body.action === "cli.auth.complete") throw new Error("lost acknowledgement");
    if (body.action === "cli.auth.status") return { schema_version: 1, available: true, providers: [{ transport: "claude_agent_sdk", installed: true, account_status: "sign_in_completed", jobs: [authJob({ phase: "completed", requires_code: false, sign_in_url: null })] }] };
    return commit();
  } }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk");
  assert.equal(t.calls.some(row => row.action.startsWith("cli.auth")), false);
  t.button("Sign in").click(); await settle(); assert.deepEqual(t.effects()[0], { action: "cli.auth.start", transport: "claude_agent_sdk", role: "worker", confirmed: true });
  const link = all(t.panel).find(node => node.tagName === "A" && node.href === authJob().sign_in_url); assert.ok(link); assert.equal(link.rel, "noopener noreferrer");
  t.set("Sign-in authorization code", "test-only-code"); t.button("Submit authorization code").click(); await settle();
  assert.equal(t.field("Sign-in authorization code").value, ""); assert.equal(t.panel.textContent.includes("test-only-code"), false); assert.equal(t.button("Submit authorization code").disabled, true);
  t.button("Refresh sign-in").click(); await settle(); assert.equal(t.calls.filter(row => row.action === "cli.auth.complete").length, 1);
  assert.equal(link.hidden, true); assert.match(t.panel.textContent, /normal chat checks model access/); t.mount.dispose();
});

test("CLI auth rejects unofficial link and clears authorization input when path changes", async () => {
  const t = harness({ hook(body, commit) { return body.action === "cli.auth.start" ? { schema_version: 1, job: authJob({ sign_in_url: "https://malicious.invalid/login" }) } : commit(); } }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk");
  t.button("Sign in").click(); await settle(); assert.equal(all(t.panel).find(node => node.tagName === "A").hidden, true); assert.match(t.panel.textContent, /could not be confirmed/);
  t.set("Sign-in authorization code", "not-for-next-path"); t.set("Connection path", "local"); assert.equal(t.field("Sign-in authorization code").value, ""); t.mount.dispose();
});

test("hardware reads remain explicit and never infer absence of GPUs from an empty map", async () => {
  const resourceValue = { state: "available", freshness: "fresh", observed_at_ns: 1, logical_cpu_count: 8, ram_total_bytes: 16 * 1073741824, ram_available_bytes: 8 * 1073741824, process_count: 1, disk_read_bytes_cumulative: 0, disk_write_bytes_cumulative: 0, network_receive_bytes_cumulative: 0, network_send_bytes_cumulative: 0, vram_used_bytes_by_device: {} };
  const t = harness({ resourceValue: { schema_version: 1, host: resourceValue, gpu: { state: "available", source: "nvidia-smi", scope: "visible_nvidia_devices", observed_at_ns: 1, devices: [], reason: null } } }); await settle(); t.set("Connection path", "local"); assert.equal(t.calls.some(row => row.action === "resources.hardware"), false);
  t.button("Check hardware").click(); await settle(); assert.match(t.panel.textContent, /8 logical CPUs/); assert.match(t.panel.textContent, /does not rule out other GPUs/);
  assert.equal(t.calls.filter(row => row.action === "resources.hardware").length, 1); t.mount.dispose();
});


test("active CLI sign-in polling is visible-only, bounded and cancelled with its view", async () => {
  const originalSet = globalThis.setTimeout, originalClear = globalThis.clearTimeout, originalNow = Date.now;
  const timers = new Map(); let now = 10000;
  globalThis.setTimeout = (callback, delay, ...args) => {
    if (delay !== 5000) return originalSet(callback, delay, ...args);
    const timer = { unref() {} }; timers.set(timer, callback); return timer;
  };
  globalThis.clearTimeout = timer => { if (!timers.delete(timer)) originalClear(timer); };
  Date.now = () => now;
  let t;
  try {
    t = harness({ hook(body, commit) {
      if (body.action === "cli.auth.start") return { schema_version: 1, job: authJob() };
      if (body.action === "cli.auth.status") return { schema_version: 1, available: true, providers: [{ transport: "claude_agent_sdk", installed: true, account_status: "not_checked", jobs: [authJob()] }] };
      return commit();
    } }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); t.button("Sign in").click(); await settle();
    assert.equal(timers.size, 1);
    const [id, callback] = timers.entries().next().value; timers.delete(id); callback(); await settle();
    assert.equal(t.calls.filter(row => row.action === "cli.auth.status").length, 1); assert.equal(timers.size, 1);
    t.set("Connection path", "local"); assert.equal(timers.size, 0); t.set("Connection path", "cli"); assert.equal(timers.size, 1);
    t.mount.suspend(); assert.equal(timers.size, 0); t.mount.resume(); await settle(); assert.equal(timers.size, 1);
    now += 600001; const [lastId, lastCallback] = timers.entries().next().value; timers.delete(lastId); lastCallback(); await settle();
    assert.equal(t.calls.filter(row => row.action === "cli.auth.status").length, 1); assert.equal(timers.size, 0);
  } finally { t?.mount.dispose(); globalThis.setTimeout = originalSet; globalThis.clearTimeout = originalClear; Date.now = originalNow; }
});

test("saved-state refresh prevents overlapping guided settings mutations", async () => {
  let release = null, wait = false;
  const t = harness({ hook(body, commit) { if (body.action === "endpoints.status" && wait) return new Promise(resolve => { release = () => resolve(commit()); }); return commit(); } });
  await settle(); t.set("Connection path", "cli"); wait = true; t.button("Refresh saved status").click(); await settle();
  assert.equal(t.button("Use this model for chat").disabled, true); t.button("Use this model for chat").click(); assert.deepEqual(t.effects(), []);
  release(); await settle(); assert.equal(t.button("Use this model for chat").disabled, false); t.mount.dispose();
});


test("key save and discovery use the same canonical endpoint identity as route storage", async () => {
  const t = harness({ hook(body, commit) { return body.action === "endpoints.models" ? modelList(body) : commit(); } }); await settle();
  t.set("Connection type", "compatible"); t.set("Provider name", "example"); t.set("API base URL", "https://EXAMPLE.TEST:443/v1/");
  t.set("API key choice", "new"); t.set("New API key", "test-only-key"); t.button("Save API key").click(); await settle();
  assert.equal(t.effects()[0].base_url, "https://example.test/v1"); assert.equal(t.field("API key choice").value, t.value.credentials[0].credential_ref);
  t.button("Find available models").click(); await settle(); assert.equal(t.effects()[1].endpoint, "https://example.test/v1");
  t.set("Advertised model", "vendor/advertised"); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes[0].endpoint, "https://example.test/v1"); t.mount.dispose();
});


test("CLI auth profile switch clears code and job and targets the selected role", async () => {
  const t = harness({ hook(body, commit) {
    if (body.action === "cli.auth.start") return { schema_version: 1, job: authJob({ role: body.role }) };
    if (body.action === "cli.auth.status") return { schema_version: 1, available: true, providers: [{ transport: "claude_agent_sdk", installed: true, account_status: "not_checked", jobs: [authJob({ role: "worker" }), authJob({ job_id: "auth-review", role: "reviewer" })] }] };
    return commit();
  } }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk");
  assert.equal(t.field("Sign-in authorization code").maxLength, 4096); assert.match(t.panel.textContent, /share one login/);
  t.button("Sign in").click(); await settle(); t.set("Sign-in authorization code", "discard-on-switch");
  t.set("Sign-in profile", "reviewer"); assert.equal(t.field("Sign-in authorization code").value, ""); assert.equal(t.button("Cancel sign-in").hidden, true);
  t.button("Refresh sign-in").click(); await settle(); assert.equal(t.button("Submit authorization code").hidden, false);
  t.set("Sign-in profile", "worker"); t.set("Sign-in profile", "reviewer"); t.button("Sign in").click(); await settle();
  const starts = t.calls.filter(row => row.action === "cli.auth.start"); assert.deepEqual(starts.map(row => row.role), ["worker", "reviewer"]);
  t.set("AI account", "grok_cli"); assert.match(t.panel.textContent, /separate Primary and Review/); assert.equal(t.button("Cancel sign-in").hidden, true); t.mount.dispose();
});


test("setup hardware shows observed NVIDIA names, total and free VRAM and clears stale observations", async () => {
  const resourceValue = { schema_version: 1, host: { state: "unavailable", freshness: "unknown" }, gpu: { state: "available", source: "nvidia-smi", scope: "visible_nvidia_devices", observed_at_ns: 1, reason: null, devices: [{ id: "GPU-11111111", name: "NVIDIA Example 24G", vram_total_bytes: 24 * 1073741824, vram_free_bytes: 19 * 1073741824 }, { id: "GPU-22222222", name: "NVIDIA Example 12G", vram_total_bytes: 12 * 1073741824, vram_free_bytes: 3 * 1073741824 }] } };
  const t = harness({ resourceValue }); await settle(); t.set("Connection path", "local"); t.button("Check hardware").click(); await settle();
  assert.match(t.panel.textContent, /NVIDIA Example 24G: 19.0 GiB VRAM free of 24.0 GiB/);
  assert.match(t.panel.textContent, /NVIDIA Example 12G: 3.0 GiB VRAM free of 12.0 GiB/);
  assert.match(t.panel.textContent, /not a reserved model budget/); assert.match(t.panel.textContent, /CPU and RAM observations are unavailable/);
  resourceValue.gpu.devices[0].vram_free_bytes = 25 * 1073741824; t.button("Check hardware").click(); await settle();
  assert.match(t.panel.textContent, /No current hardware snapshot/); assert.equal(t.panel.textContent.includes("NVIDIA Example 24G"), false); t.mount.dispose();
});


test("existing primary switches to a new LM Studio API connection without changing the old route", async () => {
  const value = initial(), previous = route(); value.saved.routes = [structuredClone(previous)];
  value.harness.saved.settings.primary_route_ref = previous.route_ref;
  value.harness.primary.configured_route_ref = previous.route_ref;
  const t = harness({ value }); await settle(); assert.equal(t.field("Connection to use").value, previous.route_ref);
  t.set("Connection path", "lmstudio"); t.set("LM Studio server URL", "http://localhost:1234"); t.button("Use its API for chat").click();
  assert.equal(t.field("Connection to use").value, "new"); assert.equal(t.field("Model ID").parentNode.parentNode.hidden, false);
  assert.equal(t.field("Connection type").value, "local"); assert.equal(t.field("API base URL").value, "http://localhost:1234/v1");
  t.set("Model ID", "local-model"); t.button("Save and use for chat").click(); await settle();
  const writes = t.effects().filter(row => row.action === "endpoints.update"); assert.equal(writes.length, 1);
  assert.equal(writes[0].route.endpoint, "http://localhost:1234/v1"); assert.equal(writes[0].route.model, "local-model");
  assert.notEqual(writes[0].route.route_ref, previous.route_ref); assert.deepEqual(t.value.saved.routes[0], previous);
  assert.equal(t.value.harness.saved.settings.primary_route_ref, writes[0].route.route_ref); t.mount.dispose();
});


test("chat allowance supports presets, exact custom values, restart and clearing", async () => {
  const t = harness({ advanced: true }); await settle();
  assert.equal(t.field("Chat output limit").value, "");
  assert.equal(Object.hasOwn(t.value.harness.saved.settings, "chat_max_output_tokens"), false);
  assert.match(t.panel.textContent, /Reasoning and reply tokens/);
  assert.match(t.panel.textContent, /automatic uses up to 4,096 and reduces the allowance/);
  t.set("Chat output limit", "4096");
  t.button("Save harness settings").click(); await settle();
  assert.equal(t.value.harness.saved.settings.chat_max_output_tokens, 4096);
  assert.equal(t.field("Chat output limit").value, "4096");
  assert.match(t.panel.textContent, /Changes apply on restart/);
  t.set("Chat output limit", "custom"); t.set("Custom chat tokens", "7168");
  t.button("Save harness settings").click(); await settle();
  assert.equal(t.value.harness.saved.settings.chat_max_output_tokens, 7168);
  t.mount.dispose();
  const reopened = harness({ advanced: true, value: t.value }); await settle();
  assert.equal(reopened.field("Chat output limit").value, "custom");
  assert.equal(reopened.field("Custom chat tokens").value, "7168");
  reopened.set("Chat output limit", "");
  reopened.button("Save harness settings").click(); await settle();
  assert.equal(reopened.value.harness.saved.settings.chat_max_output_tokens, null);
  assert.deepEqual(reopened.value.harness.saved.settings.cli, {});
  reopened.mount.dispose();
});

test("rejected chat allowance retains its draft without an uncertain automatic retry", async () => {
  const t = harness({ advanced: true, hook(body, commit) {
    if (body.action === "endpoints.harness_save") throw Object.assign(new Error("Chat output tokens must be an integer between 1 and 32768"), { code: "models.endpoints.invalid_request" });
    return commit();
  } }); await settle();
  t.set("Chat output limit", "custom"); t.set("Custom chat tokens", "32769");
  t.button("Save harness settings").click(); await settle();
  assert.equal(t.field("Custom chat tokens").value, "32769");
  assert.equal(t.value.harness.saved.revision, 0);
  assert.match(t.panel.textContent, /must be an integer between 1 and 32768/);
  assert.equal(t.button("Save harness settings").disabled, false);
  assert.equal(t.effects().length, 1);
  t.mount.dispose();
});


test("new CLI defaults match bootstrap budget and saved smaller budgets stay explicit", async () => {
  const fresh = harness(); await settle(); fresh.set("Connection path", "cli");
  assert.equal(fresh.field("Context budget (tokens)").value, "32768");
  assert.match(fresh.panel.textContent, /CLI adds its own instructions/);
  fresh.button("Use this model for chat").click(); await settle();
  assert.equal(fresh.effects()[0].settings.cli.worker.context_tokens, 32768); fresh.mount.dispose();
  const value = initial(); value.harness.saved.settings.cli.worker = { ...cli(), context_tokens: 8192 };
  const saved = harness({ value }); await settle(); saved.set("Connection path", "cli");
  assert.equal(saved.field("Context budget (tokens)").value, "8192");
  saved.button("Use this model for chat").click(); await settle();
  assert.equal(saved.effects()[0].settings.cli.worker.context_tokens, 8192); saved.mount.dispose();
});


test("Windows LM Studio API setup carries one exact transport through discovery and primary save", async () => {
  const bridge = { kind: "windows_loopback", windows_python: "/mnt/c/Portable Python/python.exe" };
  const t = harness({ hook(body, commit) {
    if (body.action === "endpoints.models") return { schema_version: 1, provider_id: body.provider_id, endpoint: body.endpoint,
      source: "endpoint_models", verification: "advertised_only", models: [{ id: "external-model", context_tokens: 32768 }], count: 1, returned_count: 1, truncated: false };
    return commit();
  } }); await settle();
  t.set("Connection path", "lmstudio"); t.set("Windows Python path", bridge.windows_python);
  t.button("Use its API for chat").click();
  assert.equal(t.field("API Windows Python path").value, bridge.windows_python);
  assert.deepEqual(t.effects(), []);
  t.set("Context size", "8192"); t.button("Find available models").click(); await settle();
  assert.deepEqual(t.effects()[0], { action: "endpoints.models", provider_id: "local", endpoint: "http://127.0.0.1:1234/v1", privacy: "local_only", transport: bridge, credential_ref: null });
  t.set("Advertised model", "external-model"); assert.equal(t.field("Context size").value, "8192");
  t.button("Save and use for chat").click(); await settle();
  const saved = t.value.saved.routes[0];
  assert.deepEqual(saved.transport, bridge); assert.equal(saved.context_tokens, 8192); assert.equal(saved.capacity, 1);
  assert.equal(t.value.harness.saved.settings.primary_route_ref, saved.route_ref);
  assert.equal(Object.hasOwn(t.value.harness.saved.settings, "lm_studio"), false);
  assert.equal(t.effects().some(row => /load|unload/.test(row.action)), false);
  assert.match(t.panel.textContent, /does not load or unload/); t.mount.dispose();
});

test("leaving local API clears the Windows transport and a direct route omits the new field", async () => {
  const t = harness(); await settle();
  t.set("Connection path", "lmstudio"); t.set("Windows Python path", "/mnt/c/Python/python.exe"); t.button("Use its API for chat").click();
  t.set("Connection type", "openrouter"); assert.equal(t.field("API Windows Python path").value, "");
  fillNew(t, false); t.button("Save and use for chat").click(); await settle();
  assert.equal(Object.hasOwn(t.value.saved.routes[0], "transport"), false); t.mount.dispose();
});

test("Windows bridge setup refuses HTTPS before explicit discovery or saving", async () => {
  const t = harness(); await settle();
  t.set("Connection path", "lmstudio"); t.set("Windows Python path", "/mnt/c/Python/python.exe"); t.button("Use its API for chat").click();
  t.set("API base URL", "https://127.0.0.1:1234/v1"); t.set("Model ID", "external-model");
  t.button("Find available models").click(); await settle(); t.button("Save and use for chat").click(); await settle();
  assert.deepEqual(t.effects(), []); assert.match(t.panel.textContent, /HTTP Windows loopback URL/); t.mount.dispose();
});

test("primary setup rejects a receipt that silently changes the Windows executable", async () => {
  const t = harness({ hook(body, commit) {
    const result = commit();
    if (body.action === "endpoints.update") result.saved.routes[0].transport.windows_python = "/mnt/c/Other/python.exe";
    return result;
  } }); await settle();
  t.set("Connection path", "lmstudio"); t.set("Windows Python path", "/mnt/c/Python/python.exe"); t.button("Use its API for chat").click();
  t.set("Model ID", "external-model"); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.harness.saved.settings.primary_route_ref, undefined);
  assert.equal(t.effects().filter(row => row.action === "endpoints.update").length, 1);
  assert.match(t.panel.textContent, /could not be confirmed|needs checking|Check save/); t.mount.dispose();
});

test("advanced endpoint edits preserve the Windows transport and allow explicit local clearing", async () => {
  const value = initial(), bridge = { kind: "windows_loopback", windows_python: "/mnt/c/Python/python.exe" };
  const saved = { ...route(), provider_id: "local", endpoint: "http://localhost:1234/v1", privacy: "local_only", credential_ref: null, transport: bridge };
  value.saved.routes = [saved]; value.provider_limits.local = 2;
  const t = harness({ advanced: true, value, hook(body, commit) {
    if (body.action !== "endpoints.update") return commit();
    assert.equal(body.expected_revision, value.saved.revision);
    value.saved = { ...value.saved, revision: value.saved.revision + 1, routes: [structuredClone(body.route)] };
    return { schema_version: 1, saved: structuredClone(value.saved), source: "saved" };
  } }); await settle();
  t.set("Saved connection", saved.route_ref);
  assert.equal(t.field("API Windows Python path").value, bridge.windows_python);
  t.set("Model ID", "new-external-model"); t.button("Save connection").click(); await settle();
  assert.deepEqual(value.saved.routes[0].transport, bridge);
  assert.equal(value.saved.routes[0].model, "new-external-model");
  t.set("API Windows Python path", ""); t.button("Save connection").click(); await settle();
  assert.equal(Object.hasOwn(value.saved.routes[0], "transport"), false);
  assert.equal(t.field("API Windows Python path").value, ""); t.mount.dispose();
});


test("reopened local primary starts on its saved path without loading or overriding later choices", async () => {
  const value = initial();
  value.harness.saved.settings.primary_local_setup = { instance_id: "native-main" };
  value.harness.primary.configured_local_route_ref = "local.native-main";
  const t = harness({ value }); await settle();
  assert.equal(t.field("Connection path").value, "local");
  assert.match(t.panel.textContent, /Saved local primary: local.native-main/);
  assert.match(t.panel.textContent, /Models > Load/);
  assert.deepEqual(t.calls, [{ action: "endpoints.status" }]);
  t.set("Connection path", "api"); t.button("Refresh saved status").click(); await settle();
  assert.equal(t.field("Connection path").value, "api");
  t.mount.dispose();
});


for (const busy of [0.95, 0.2]) test(`hardware planning displays physical-host pressure at ${busy}`, async () => {
  const resourceValue = { schema_version: 1, host: { state: "unavailable", freshness: "unknown" },
    gpu: { state: "unavailable", source: "nvidia-smi", scope: "visible_nvidia_devices", observed_at_ns: null, devices: [], reason: "query_failed" },
    headroom: { state: "available", advisory_only: true, requires_admission_recheck: true,
      cpu_busy_fraction: busy, ram_headroom_bytes: 2 * 1073741824, cpu_limiting_domain: "windows", ram_limiting_domain: "windows",
      suggested_action: busy > .85 ? "defer_new_batch" : "check_job_reservations" } };
  const t = harness({ resourceValue }); await settle(); t.set("Connection path", "local");
  t.button("Check hardware").click(); await settle();
  assert.match(t.panel.textContent, /2.0 GiB RAM after reserve \(Windows\)/);
  assert.ok(t.panel.textContent.includes(`Windows CPU ${Math.round(busy * 100)}% busy`));
  assert.match(t.panel.textContent, busy > .85 ? /Heavy jobs should wait/ : /capacity determines concurrency/);
  assert.equal(t.calls.filter(row => row.action === "resources.hardware").length, 1);
  resourceValue.headroom.cpu_busy_fraction = 5;
  t.button("Check hardware").click(); await settle();
  assert.match(t.panel.textContent, /Live system headroom is unavailable/);
  assert.ok(!t.panel.textContent.includes("500% busy"));
  resourceValue.headroom = { state: "unavailable", reason: busy > .85 ? "query_busy" : "insufficient_probe_time" };
  t.button("Check hardware").click(); await settle();
  assert.match(t.panel.textContent, busy > .85 ? /Another resource check is running/ : /too little time left/);
  t.mount.dispose();
});


test("new hosted setup discovers a working model before saving when the user leaves the ID blank", async () => {
  const t=harness();await settle();fillNew(t);t.set("Model ID","");
  t.button("Save and use for chat").click();await settle();
  const probe=t.calls.find(row=>row.action==="endpoints.check");
  assert.deepEqual(probe.model_ids,[]);
  assert.equal(t.value.saved.routes[0].model,"advertised/working");
  assert.match(t.panel.textContent,/passed a small inference check/);
  assert.equal(t.calls.filter(row=>row.action==="endpoints.check").length,1);
  t.mount.dispose();
});

test("advanced connections offer matching keys and explain a retained key that no longer matches", async () => {
  const value=initial();value.provider_limits.groq=2;
  value.credentials=[{credential_ref:"credential:openrouter/main",provider:"openrouter",nickname:"Main",base_url:"https://openrouter.ai/api/v1",version:"1"},
    {credential_ref:"credential:groq/main",provider:"groq",nickname:"Groq",base_url:"https://api.groq.com/openai/v1",version:"1"}];
  const t=harness({value,advanced:true});await settle();
  t.set("Provider","openrouter");t.set("Base URL","https://openrouter.ai/api/v1/");
  let keys=t.field("Saved credential");
  assert.ok(keys.children.some(n=>n.value==="credential:openrouter/main"));
  assert.ok(!keys.children.some(n=>n.value==="credential:groq/main"));
  t.set("Saved credential","credential:openrouter/main");t.set("Provider","groq");
  assert.equal(t.button("Save connection").disabled,true);
  assert.match(keys.textContent,/does not match this provider or address/);
  t.set("Base URL","https://api.groq.com/openai/v1");t.set("Saved credential","credential:groq/main");
  assert.equal(t.button("Save connection").disabled,false);t.mount.dispose();
});

test("advanced Windows bridge is shown only for local-only HTTP loopback and hidden values are not submitted", async () => {
  const t=harness({advanced:true});await settle();
  const bridge=t.field("API Windows Python path");
  for(const [url,privacy,visible] of [["http://127.0.0.1:1234/v1","local_only",true],
    ["http://localhost:1234/v1","local_only",true],["https://127.0.0.1/v1","local_only",false],
    ["http://127.0.0.1:1234/v1","remote_allowed",false],["http://127.0.0.1.example.test/v1","local_only",false]]) {
    t.set("Base URL",url);t.set("Privacy",privacy);assert.equal(bridge.parentNode.hidden,!visible);
  }
  t.set("Connection ID","endpoint:bridge-check");t.set("Model ID","model");t.set("Provider","openrouter");
  t.set("Base URL","http://127.0.0.1:1234/v1");t.set("Privacy","local_only");t.set("API Windows Python path","C:\\Python\\python.exe");
  t.set("Privacy","remote_allowed");t.button("Save connection").click();await settle();
  const save=t.calls.find(row=>row.action==="endpoints.update");assert.ok(save);
  assert.equal(save.route.transport,undefined);t.mount.dispose();
});

test("a failed check retains the vaulted key and diagnosis without saving a connection or primary", async () => {
  const t=harness({hook(body,commit){
    if(body.action!=="endpoints.check")return commit();
    return {schema_version:1,provider_id:body.provider_id,endpoint:body.endpoint,credential_ref:body.credential_ref,
      verified:false,attempts:[{model:"unavailable",status:"failed"}],next_step:"The service is busy; retry later. Balance is unknown."};
  }});await settle();fillNew(t);t.button("Save and use for chat").click();await settle();
  assert.equal(t.value.credentials.length,1);
  assert.equal(t.value.saved.routes.length,0);
  assert.equal(t.value.harness.saved.settings.primary_route_ref,undefined);
  assert.ok(!t.calls.some(row=>row.action==="endpoints.update"));
  assert.match(t.panel.textContent,/service is busy; retry later/);
  assert.match(t.panel.textContent,/No connection or primary choice was saved/);
  t.mount.dispose();
});

test("manual connection check normalizes a full call URL and a recent verified result is reused when saving", async () => {
  const t=harness();await settle();t.set("Connection type","compatible");t.set("Provider name","example");
  t.set("API base URL","https://example.test/v1/chat/completions");t.set("API key choice","none");t.set("Model ID","selected");
  t.button("Check connection").click();await settle();
  const probe=t.calls.find(row=>row.action==="endpoints.check");assert.equal(probe.endpoint,"https://example.test/v1");
  assert.equal(t.value.saved.routes.length,0);assert.match(t.panel.textContent,/Nothing was saved/);
  t.button("Save and use for chat").click();await settle();
  assert.equal(t.value.saved.routes[0].endpoint,"https://example.test/v1");
  assert.equal(t.calls.filter(row=>row.action==="endpoints.check").length,1);
  t.mount.dispose();
});

test("connection quota observations are visible only for the currently loaded saved routes", async () => {
  const value=initial();value.saved.routes=[route()];
  value.running_routes=[{route_ref:"endpoint:existing",rate_limits:{remaining_requests:12,remaining_tokens:345,limit_tokens:8000},cooldown_seconds:29.5}];
  const t=harness({value,advanced:true});await settle();t.set("Saved connection","endpoint:existing");
  assert.match(t.panel.textContent,/remaining requests 12/);
  assert.match(t.panel.textContent,/remaining tokens 345/);
  assert.match(t.panel.textContent,/not a monetary balance/);
  assert.match(t.panel.textContent,/about 30 seconds/);
  value.restart_required=true;t.button("Refresh").click();await settle();
  assert.ok(!t.panel.textContent.includes("remaining tokens 345"));
  t.mount.dispose();
});

test("hardware separates pagefile and swap from RAM and shows reservation partitions", async () => {
  const g = 1073741824;
  const resourceValue = { schema_version: 1, host: { state: "unavailable", freshness: "unknown" },
    gpu: { state: "unavailable", source: "nvidia-smi", scope: "visible_nvidia_devices", observed_at_ns: null, devices: [], reason: "query_failed" },
    headroom: { state: "available", advisory_only: true, requires_admission_recheck: true, cpu_busy_fraction: .2,
      ram_headroom_bytes: 2*g, cpu_limiting_domain: "windows", ram_limiting_domain: "windows", suggested_action: "check_job_reservations",
      domains: [{domain:"windows",ram_total_bytes:8*g,ram_available_bytes:3*g,margin_bytes:g,memory_details:{commit_limit_bytes:128*g,commit_used_bytes:16*g}},
                {domain:"linux",ram_total_bytes:6*g,ram_available_bytes:4*g,margin_bytes:g,memory_details:{swap_total_bytes:8*g,swap_used_bytes:g}}]},
    reservation_accounting: {state:"available",advisory_only:true,dimensions:[{resource:"ram_bytes",configured_total:6*g,interactive_reserve:g,recovery_reserve:g,batch_limit:4*g,batch_reserved:g,batch_remaining:3*g}]} };
  const t=harness({resourceValue}); await settle();t.set("Connection path","local");t.button("Check hardware").click();await settle();
  assert.match(t.panel.textContent,/2.0 GiB RAM after reserve/);
  assert.match(t.panel.textContent,/Windows commit: 16.0 \/ 128.0 GiB/);
  assert.match(t.panel.textContent,/Linux swap: 1.0 \/ 8.0 GiB/);
  assert.match(t.panel.textContent,/3.0 GiB batch remaining/);
  assert.match(t.panel.textContent,/not additional RAM/);
  assert.match(t.panel.textContent,/Available RAM already accounts for reclaimable cache/);
  resourceValue.headroom.domains[0].memory_details.commit_used_bytes=129*g;
  resourceValue.headroom.ram_limiting_domain="cgroup";
  resourceValue.headroom.domains.push({domain:"cgroup",ram_total_bytes:4*g,ram_available_bytes:3*g,margin_bytes:g});
  resourceValue.headroom.allocation_limits={state:"available",source:"cgroup_v2_and_affinity",cpu_capacity_millicores:1500};
  t.button("Check hardware").click();await settle();
  assert.ok(!t.panel.textContent.includes("Windows commit:"));
  assert.match(t.panel.textContent,/RAM after reserve \(Linux cgroup\)/);
  assert.match(t.panel.textContent,/3.0 GiB allocation room/);
  assert.match(t.panel.textContent,/Linux CPU ceiling: 1.5 cores/);
  assert.equal(t.calls.filter(row=>row.action==="resources.hardware").length,2);
  t.mount.dispose();
});

test("a verified small model is saved as a connection only", async () => {
  const t = harness({ hook(body, commit) {
    const result = commit();
    return body.action === "endpoints.check"
      ? {...result, advertised_context_tokens:8192, minimum_chat_tokens:9123} : result;
  } });
  await settle(); fillNew(t, false);
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes[0].context_tokens, 8192);
  assert.equal(t.value.harness.saved.settings.primary_route_ref, undefined);
  assert.match(t.panel.textContent, /has 8,192 tokens, chat needs about 9,123/);
  t.mount.dispose();
});

test("chat history choices save through harness settings", async () => {
  const t = harness({advanced:true}); await settle();
  assert.equal(t.field("Chat history budget").value, "auto");
  assert.equal(t.field("Earlier tool results").value, "references");
  t.set("Earlier tool results", "off");
  t.set("Chat history budget", "custom"); assert.equal(t.field("Chat history tokens").min, "2048");
  t.set("Chat history tokens", "64000");
  t.button("Save harness settings").click(); await settle();
  assert.equal(t.value.harness.saved.settings.chat_history_budget, 64000);
  assert.equal(t.value.harness.saved.settings.chat_earlier_tool_results, "off");
  t.set("Earlier tool results", "off");
  t.set("Chat history budget", "economy");
  t.button("Save harness settings").click(); await settle();
  assert.equal(t.value.harness.saved.settings.chat_history_budget, "economy");
  assert.equal(t.value.harness.saved.settings.chat_earlier_tool_results, "off");
  t.mount.dispose();
});

test("an undersized local draft offers connection-only save before submitting", async () => {
  const value=initial(); value.draft_minimum_chat_tokens=9123;
  const t=harness({value}); await settle();
  t.set("Connection type","local"); t.set("Model ID","local-model"); t.set("Context size","8192");
  assert.match(t.panel.textContent,/has 8,192 tokens, chat needs about 9,123/);
  t.button("Save connection only").click(); await settle();
  assert.equal(value.saved.routes[0].context_tokens,8192);
  assert.equal(value.harness.saved.settings.primary_route_ref,undefined);
  t.mount.dispose();
});
