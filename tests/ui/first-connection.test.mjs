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
const authStatus = (...providers) => ({ schema_version: 1, available: true, providers });
const route = (ref = "endpoint:existing") => ({ route_ref: ref, provider_id: "openrouter", endpoint: "https://openrouter.ai/api/v1", model: "existing/model", privacy: "remote_allowed", context_tokens: 16384, capacity: 1, credential_ref: "openrouter:saved", timeout_seconds: 180 });
const cli = () => ({ transport: "codex_cli", model: "configured-default", reasoning_effort: "high", context_tokens: 16384, capacity: 1, timeout_seconds: 90 });
function initial() {
  return { schema_version: 1, available: true, saved: { schema_version: 1, revision: 0, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 0, restart_required: false, load_error: null, limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] }, provider_limits: { openrouter: 2 }, running_provider_limits: { openrouter: 2 }, credentials: [],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null }, sha256: "b".repeat(64) }, loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
}
function harness({ value = initial(), hook = null, advanced = false, prepareResult = true, resourceValue = null, localPresets = [], initialPath = null, runtimeHook = null, runtimeInventory = null, defaultView = null } = {}) {
  const panel = new Element("main"), calls = [], navigation = [], drafts = [], receipts = new Map();
  const documentRef = { createElement: tag => new Element(tag), defaultView, activeElement: null };
  let identity = 0;
  const server = body => {
    if (body.action === "endpoints.status") return structuredClone(value);
    if (body.action === "cli.auth.status") return authStatus(...["codex_cli", "grok_cli", "claude_agent_sdk"].map(transport =>
      ({ transport, installed: true, account_status: "not_checked", jobs: [] })));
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
      value.harness.primary.loaded_transport = body.settings.cli.worker?.transport ?? (body.settings.primary_route_ref || body.settings.primary_local_setup ? "openai_compatible" : null);
      value.harness.primary.loaded_route_ref = body.settings.primary_route_ref;
      value.harness.primary.apply_mode = "live";
      value.primary_chat_ready = Boolean(value.harness.primary.loaded_transport);
      result = { schema_version: 1, saved: value.harness.saved, primary_apply_mode: "live" };
    } else assert.fail(`unexpected endpoint effect ${body.action}`);
    if (body.command_id) receipts.set(body.command_id, structuredClone(result));
    return structuredClone(result);
  };
  const renderer = (advanced ? createEndpointSettingsRenderer : createFirstConnectionRenderer)({ panel: () => panel,
    prepareChat: prompt => { drafts.push(prompt); return prepareResult; }, initialPath,
    documentRef, makeIdentity: prefix => `${prefix}-${++identity}`, navigate: (...args) => navigation.push(args),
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
  return { panel, calls, value, navigation, drafts, mount, field, button, set, documentRef,
    effects: () => calls.filter(body => !["endpoints.status", "cli.auth.status", "runtime_updates"].includes(body.action)) };
}
function fillNew(t, keyed = true) { t.set("Model ID", "vendor/model"); if (keyed) t.set("New API key", "test-only-key"); else t.set("API key choice", "none"); }

const accountUpdateJob = (active = false) => ({ job_id: "runtime-update-"+"d".repeat(40), state: active ? "running" : "completed", active, revision:1, message:"Account software checked.", created_at_ns:1780000000000000000 });
for (const [name, transport, component, model] of [
  ["Claude", "claude_agent_sdk", "cli.claude", "sonnet"],
  ["Codex", "codex_cli", "cli.codex", "advertised-coder"],
]) test(`${name} software steps track install progress`, async () => {
  const value = initial();
  const inventory = { schema_version: 1, automatic_installation_from_upstream: false, entries: [], jobs: { jobs: [] }, notice: "Saved state" };
  const originalSet = globalThis.setTimeout;
  let installed = false, poll, t;
  globalThis.setTimeout = (callback, delay, ...args) => {
    if (delay !== 5000) return originalSet(callback, delay, ...args);
    poll = callback; return { unref() {} };
  };
  try {
    t = harness({ value, runtimeInventory: inventory,
      hook: (body, commit) => body.action === "cli.auth.status"
        ? authStatus({ transport, installed, account_status: "not_checked", jobs: [] }) : commit(),
      runtimeHook: () => accountUpdateJob(true),
    });
    await settle(); t.set("Connection path", "cli"); t.set("AI account", transport); await settle();
    assert.match(t.panel.textContent, new RegExp(`1\\. Install ${name} software\\. 2\\. Choose a model\\. 3\\. Sign in if needed\\. 4\\. Use this model, then open Chat\\.`));
    assert.equal(t.field("Model").parentNode.children[2].textContent, "The full model list is available after step 1. You can still use the default or enter a model ID in Advanced.");
    const reasoning = t.field("Reasoning level");
    assert.equal(reasoning.parentNode.children[2].textContent, "Model-specific reasoning choices are available after step 1.");
    const install = t.button(`Install ${name} software`);
    assert.equal(install.className, "button primary");
    assert.ok(all(t.panel).indexOf(install) < all(t.panel).indexOf(t.field("Model")));
    assert.equal(t.button("Sign in").hidden, true);
    assert.deepEqual(t.effects(), []);
    install.click(); await settle();
    assert.deepEqual(t.effects().map(row => [row.action, row.component_ids]), [["runtime_cli_update", [component]]]);
    assert.equal(t.button(`Getting ${name} software…`).disabled, true);
    assert.equal(all(t.panel).find(node => node.tagName === "PROGRESS").hidden, false);
    installed = true; inventory.jobs.jobs = [accountUpdateJob()];
    value.cli_model_catalogs = { [transport]: { status: "available", cli_version: "1.0.0", checked_at_ns: 10,
      models: [{ model, reasoning_efforts: ["medium", "high"], default_reasoning_effort: "medium" }] } };
    poll(); await settle();
    assert.match(t.panel.textContent, /1\. Choose an account and model\. 2\. Sign in if needed\. 3\. Use this model, then open Chat\./);
    assert.equal(install.textContent, "Update account software and model list");
    assert.equal(install.className, "button secondary");
    assert.equal(install.parentNode.parentNode.tagName, "DETAILS");
    assert.equal(t.button("Sign in").disabled, false);
    assert.equal(t.field("Model").value, "configured-default");
    assert.ok(t.field("Model").children.some(node => node.value === model));
    const reported = "Higher levels can take longer. These choices come from the model's reported support.";
    if (name === "Claude") {
      assert.equal(reasoning.parentNode.children[2].textContent, reported);
      assert.deepEqual(reasoning.children.map(node => node.value), ["", "medium", "high"]);
    } else {
      assert.equal(reasoning.parentNode.children[2].textContent, "Reasoning support depends on the model your Codex account uses. Choose Default if unsure.");
      t.set("Model", model);
      assert.equal(reasoning.parentNode.children[2].textContent, reported);
    }
    assert.match(t.panel.textContent, /software check finished\. Model choices are ready\./);
    assert.equal(t.effects().length, 1);
  } finally { t?.mount.dispose(); globalThis.setTimeout = originalSet; }
});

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

test("fresh missing software overrides Claude's cached catalog version", async () => {
  const value = initial();
  value.harness.saved.settings.cli.worker = { ...cli(), transport: "claude_agent_sdk" };
  value.cli_model_catalogs = { claude_agent_sdk: { status: "available", cli_version: "1.0",
    models: [{ model: "sonnet", reasoning_efforts: ["medium"] }] } };
  let installed = true;
  const t = harness({ value, initialPath: "cli",
    hook: (body, commit) => body.action === "cli.auth.status"
      ? authStatus({ transport: "claude_agent_sdk", installed, jobs: [] }) : commit(),
    runtimeHook: () => assert.fail("The form must not start a download"),
  });
  try {
    await settle();
    assert.ok(t.field("Model").children.some(node => node.value === "sonnet"));
    installed = false;
    t.button("Check saved sign-in status").click(); await settle();
    assert.match(t.panel.textContent, /1\. Install Claude software\./);
    assert.equal(t.button("Install Claude software").disabled, false);
    assert.equal(t.button("Sign in").hidden, true);
    assert.equal(t.field("Model").children.some(node => node.value === "sonnet"), false);
    assert.deepEqual(t.effects(), []);
  } finally { t.mount.dispose(); }
});
test("account update refreshes choices for the selected account without saving or replacing draft settings", async () => {
  const value=initial(), requested=[];
  const t=harness({value,runtimeHook(_path,body){requested.push(body);value.cli_model_catalogs={grok_cli:{status:"available",checked_at_ns:10,models:[{model:"new-model",display_name:"New model",reasoning_efforts:["default"]}]}};return accountUpdateJob();}});
  await settle();t.set("Connection path","cli");t.set("AI account","grok_cli");t.set("Custom model ID","my-model");t.set("Context budget (tokens)","8192");
  t.button("Update account software and model list").click();await settle();
  assert.deepEqual(requested[0].component_ids,["cli.grok"]);assert.equal(requested[0].confirmed,true);
  assert.equal(t.field("Custom model ID").value,"my-model");assert.equal(t.field("Context budget (tokens)").value,"8192");
  assert.ok(t.field("Model").children.some(n=>n.value==="new-model"));assert.equal(value.harness.saved.revision,0);
  assert.match(t.panel.textContent,/Model choices are ready/);t.mount.dispose();
});

for (const [name, transport, status] of [
  ["Grok", "grok_cli", "stale"],
  ["Codex", "codex_cli", "available"],
]) test(`${name} update announces a kept model list and names the account in Advanced`, async () => {
  const value = initial();
  const catalog = { status: "available", cli_version: "1.0", checked_at_ns: 20,
    models: [{ model: "kept-model", reasoning_efforts: ["default"] }] };
  value.cli_model_catalogs = { [transport]: catalog };
  const t = harness({ value, runtimeHook() { catalog.status = status; return accountUpdateJob(); } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", transport); await settle();
    t.button("Update account software and model list").click(); await settle();
    assert.ok(t.panel.textContent.includes(`${name} software check finished. The previous model list was kept.`));
    assert.equal(t.panel.textContent.includes("Model choices are ready."), false);
    assert.ok(t.field("Model").children.some(node => node.value === "kept-model"));
    assert.match(t.field("Custom model ID").parentNode.children[2].textContent, new RegExp(`default shown for ${name}`));
    assert.match(t.field("Context budget (tokens)").parentNode.children[2].textContent, new RegExp(`${name} adds its own instructions`));
  } finally { t.mount.dispose(); }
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
  assert.match(t.panel.textContent, /Local model selected/);
  assert.match(t.panel.textContent, /Load the saved setup in Models/);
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
  assert.deepEqual(t.calls, [{ action: "endpoints.status" }, { action: "cli.auth.status" }]);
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
  assert.match(t.panel.textContent, /Your next message will use this model/); assert.match(t.panel.textContent, /No account or model was contacted/);
  assert.equal(t.button("Save and use for chat").disabled, true);
  t.button("Save and use for chat").click(); await settle(); assert.equal(t.effects().length, 1); t.mount.dispose();
});

test("first connection discloses budget and saves budget, key, route, primary once", async () => {
  const value = initial(); value.provider_limits = {}; value.harness.saved.settings.background_slots = 2;
  const t = harness({ value }); await settle(); fillNew(t);
  assert.match(t.panel.textContent, /openrouter request budget to at least 3/);
  const save = t.button("Save and use for chat"); save.click(); save.click(); await settle();
  assert.deepEqual(t.effects().map(row => row.action), ["endpoints.harness_save", "endpoints.credential_save", "endpoints.update", "endpoints.harness_save"]);
  assert.equal(t.effects()[0].settings.provider_limits.openrouter, 3);
  assert.equal(t.effects()[3].expected_revision, 1); assert.equal(value.harness.saved.settings.primary_route_ref, value.saved.routes[0].route_ref);
  assert.equal(t.field("New API key").value, ""); assert.equal(t.panel.textContent.includes("test-only-key"), false);
  assert.equal(t.effects().filter(row => Object.hasOwn(row, "secret")).length, 1);
  assert.equal(t.field("Connection to use").value, value.saved.routes[0].route_ref);
  assert.equal(t.button("Save and use for chat").disabled, true); t.mount.dispose();
});

test("DeepSeek preset respects an explicit model and key without contacting the remote connection", async () => {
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
  assert.deepEqual(t.effects().map(row => row.action), ["endpoints.harness_save", "endpoints.credential_save", "endpoints.update", "endpoints.harness_save"]);
  const key = t.effects().find(row => row.action === "endpoints.credential_save");
  const saved = t.value.saved.routes[0];
  assert.equal(key.provider, "deepseek"); assert.equal(key.base_url, "https://api.deepseek.com/v1");
  assert.equal(saved.provider_id, "deepseek"); assert.equal(saved.endpoint, key.base_url);
  assert.equal(saved.credential_ref, "deepseek:" + key.nickname); assert.equal(saved.privacy, "remote_allowed");
  assert.equal(saved.model, "user-chosen-model"); assert.equal(saved.context_tokens, 32768);
  assert.equal(t.field("New API key").value, ""); assert.equal(t.panel.textContent.includes("test-only-deepseek-key"), false);
  assert.match(t.panel.textContent, /Your next message will use this model/); t.mount.dispose();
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

for (const label of ["Save API key", "Save and use for chat"]) test(`${label} trims pasted spaces and tabs and stays disabled for blank keys`, async () => {
  const t = harness(); await settle();
  try {
    t.set("Model ID", "vendor/model");
    const save = t.button(label);
    for (const blank of ["", "   ", "\t \t"]) {
      t.set("New API key", blank);
      assert.equal(save.disabled, true, JSON.stringify(blank));
      save.click();
    }
    assert.deepEqual(t.effects(), []);
    t.set("New API key", " \t test-only-key \t ");
    assert.equal(save.disabled, false);
    save.click(); await settle();
    assert.deepEqual(t.effects().filter(row => row.action === "endpoints.credential_save").map(row => row.secret), ["test-only-key"]);
  } finally { t.mount.dispose(); }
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
  if (!committed) {
    t.set("New API key", "\t \t");
    assert.equal(t.button("Continue setup").disabled, true);
    t.button("Continue setup").click(); await settle(); assert.equal(t.effects().length, 1);
    t.set("New API key", " \treentered-test-key\t ");
  }
  t.button("Continue setup").click(); await settle();
  assert.deepEqual(t.effects().filter(row => row.action === "endpoints.credential_save").map(row => row.secret),
    committed ? ["test-only-key"] : ["test-only-key", "reentered-test-key"]);
  assert.equal(t.value.saved.routes.length, 1); assert.match(t.panel.textContent, /Your next message will use this model/); t.mount.dispose();
});

for (const action of ["endpoints.update", "endpoints.harness_save"]) test(`first connection replays exact uncertain ${action} without repeating key`, async () => {
  let lost = false;
  const t = harness({ hook(body, commit) { const result = commit(); if (body.action === action && !lost) { lost = true; throw new Error("lost receipt"); } return result; } });
  await settle(); fillNew(t); t.button("Save and use for chat").click(); await settle();
  assert.equal(t.field("Model ID").disabled, true); assert.match(t.panel.textContent, /same request/);
  t.button("Check save").click(); await settle();
  const writes = t.effects().filter(row => row.action === action); assert.deepEqual(writes[0], writes[1]);
  assert.equal(t.effects().filter(row => row.action === "endpoints.credential_save").length, 1);
  assert.equal(t.value.saved.routes.length, 1); assert.match(t.panel.textContent, /Your next message will use this model/); t.mount.dispose();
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
  assert.equal(t.button("Check save").disabled, false); assert.doesNotMatch(t.panel.textContent, /Your next message will use this model/); t.mount.dispose();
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
  t.button("Check connection").click(); await settle();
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
  if (keyed) { t.set("New API key", "test-only-key"); t.button("Save API key").click(); await settle(); }
  else t.set("API key choice", "none");
  t.button("Check connection").click(); await settle();
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes.length, 0);
  assert.equal(t.value.harness.saved.settings.primary_route_ref, undefined);
  assert.equal(t.value.credentials.length, Number(keyed));
  assert.match(t.panel.textContent, /Enter the usable context explicitly before saving/);
  assert.equal(t.field("Context size").disabled, false);
  t.set("Context size", "65536");
  t.button("Save and use for chat").click(); await settle();
  assert.equal(t.value.saved.routes[0].context_tokens, 65536);
  assert.equal(t.calls.filter(row => row.action === "endpoints.check").length, 1);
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
  t.button("Check connection").click(); await settle();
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
  assert.match(t.panel.textContent, /Your next message will use this model/); t.mount.dispose();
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

const authJob = (changes = {}) => ({ job_id: "auth-fixture", role: "worker", phase: "waiting", detail: "Complete official browser sign-in", started_at_ns: 1, updated_at_ns: 2, seconds_remaining: 600, sign_in_url: "https://claude.com/cai/oauth/authorize?state=fixture", device_code: null, requires_code: true, ...changes });

test("a saved Claude change waiting for idle names the old loaded model", async () => {
  const value = initial();
  value.harness.saved.settings.cli.worker = { ...cli(), transport: "claude_agent_sdk", model: "sonnet" };
  value.harness.primary = { configured_cli_transport: "claude_agent_sdk", loaded_transport: "claude_agent_sdk",
    loaded_model: "sonnet", apply_mode: "live" };
  const t = harness({ value, initialPath: "cli", hook(body, commit) {
    const result = commit();
    if (body.action !== "endpoints.harness_save") return result;
    value.harness.primary.apply_mode = "when_idle";
    return { ...result, primary_apply_mode: "when_idle" };
  } });
  try {
    await settle();
    t.set("Custom model ID", "opus");
    t.button("Use this model for chat").click(); await settle();
    assert.equal(t.button("Use this model for chat").disabled, true);
    const queued = "Saved; it applies when the current task finishes. Still using Claude · Sonnet now.";
    assert.ok(all(t.panel).some(node => node.textContent === queued && !node.hidden));
    assert.ok(!all(t.panel).some(node => node.textContent === "This is your current chat model." && !node.hidden));
    value.harness.primary.apply_mode = "live"; value.harness.primary.loaded_model = "opus";
    t.button("Refresh saved status").click(); await settle();
    assert.ok(all(t.panel).some(node => node.textContent === "This is your current chat model." && !node.hidden));
  } finally { t.mount.dispose(); }
});

const finishedSignInText = "Sign-in finished. The first chat reply confirms the account.";
const savedSignInText = "A sign-in was completed earlier; the first chat reply confirms it still works.";
const foundSignInText = "An existing sign-in was found; the first chat reply confirms it still works.";
const foundReviewText = "An existing sign-in was found. It is used when this account reviews work.";
test("reopened account form shows recorded sign-in and recognizes Claude's shared login", async () => {
  const providers = [
    { transport: "codex_cli", installed: true, account_status: "sign_in_completed", completed_profiles: { worker: 1792522247397 }, jobs: [] },
    { transport: "grok_cli", installed: true, account_status: "not_checked", completed_profiles: {}, jobs: [] },
    { transport: "claude_agent_sdk", installed: true, account_status: "sign_in_completed",
      completed_profiles: { worker: 1792522247397 }, verified_profiles: ["worker"], credential_profiles: [], jobs: [] }
  ];
  const t = harness({ initialPath: "cli", hook: (body, commit) =>
    body.action === "cli.auth.status" ? authStatus(...providers) : commit() });
  try {
    await settle();
    assert.ok(t.panel.textContent.includes(savedSignInText));
    assert.equal(t.button("Sign in again").className, "button secondary");
    t.set("Sign-in profile", "reviewer"); await settle();
    assert.equal(t.button("Sign in").className, "button primary");
    t.set("AI account", "claude_agent_sdk"); await settle();
    assert.equal(t.button("Sign in again").className, "button secondary");
    assert.ok(t.panel.textContent.includes(foundReviewText));
    assert.doesNotMatch(t.panel.textContent, /sign-in confirmed/i);
    t.set("Sign-in profile", "worker"); await settle();
    assert.ok(t.panel.textContent.includes("Signed in and confirmed by a chat reply."));
    t.set("AI account", "grok_cli"); await settle();
    assert.equal(t.button("Sign in").className, "button primary");
    assert.deepEqual(t.effects(), []);
  } finally { t.mount.dispose(); }
});

test("an existing on-disk login reads as signed in for its own profile without claiming a guided or verified sign-in", async () => {
  const providers = [
    { transport: "codex_cli", installed: true, account_status: "sign_in_completed", completed_profiles: { worker: 1792522247397 },
      credential_profiles: ["reviewer"], jobs: [] },
    { transport: "grok_cli", installed: true, account_status: "credential_present", completed_profiles: {},
      credential_profiles: ["worker"], jobs: [] },
    { transport: "claude_agent_sdk", installed: true, account_status: "not_checked", completed_profiles: {}, credential_profiles: [], jobs: [] }
  ];
  const t = harness({ initialPath: "cli", hook: (body, commit) =>
    body.action === "cli.auth.status" ? authStatus(...providers) : commit() });
  try {
    await settle();
    // The guided record keeps its own copy; the found login does not override it.
    assert.ok(t.panel.textContent.includes(savedSignInText));
    t.set("Sign-in profile", "reviewer"); await settle();
    assert.ok(t.panel.textContent.includes(foundReviewText));
    assert.equal(t.button("Sign in again").className, "button secondary");
    assert.equal(t.button("Sign in again").parentNode.parentNode.tagName, "DETAILS");
    assert.equal(t.button("Use this model for chat").className, "button secondary");
    t.set("AI account", "grok_cli"); await settle();
    assert.equal(t.button("Sign in").className, "button primary");
    t.set("Sign-in profile", "worker"); await settle();
    assert.ok(t.panel.textContent.includes(foundSignInText));
    assert.equal(t.panel.textContent.includes("confirmed"), false);
    assert.equal(t.button("Sign in again").className, "button secondary");
    assert.equal(t.button("Use this model for chat").className, "button primary");
    t.set("AI account", "claude_agent_sdk"); await settle();
    assert.equal(t.button("Sign in").className, "button primary");
    assert.equal(t.panel.textContent.includes("An existing sign-in was found"), false);
    assert.deepEqual(t.effects(), []);
  } finally { t.mount.dispose(); }
});

for (const [phase, action, message] of [
  ["failed", "complete", "The sign-in could not finish. Your existing sign-in is still in place, or you can sign in again."],
  ["cancelled", "cancel", "Sign-in was cancelled. Your existing sign-in is still in place."],
]) test(`a ${phase} re-sign-in keeps the existing login and its secondary action`, async () => {
  const t = harness({ initialPath: "cli", hook(body, commit) {
    if (body.action === "cli.auth.status") return authStatus({ transport: "claude_agent_sdk", installed: true,
      account_status: "credential_present", credential_profiles: ["worker"], jobs: [] });
    if (body.action === "cli.auth.start") return { schema_version: 1, job: authJob() };
    if (body.action === `cli.auth.${action}`) return { schema_version: 1,
      job: authJob({ phase, sign_in_url: null, requires_code: false }) };
    return commit();
  } });
  try {
    await settle(); t.set("AI account", "claude_agent_sdk"); await settle();
    t.button("Sign in again").click(); await settle();
    if (action === "complete") {
      t.set("Sign-in authorization code", "private-test-code");
      t.button("3. Submit").click();
    } else {
      t.button("Cancel sign-in").click();
    }
    await settle();
    assert.ok(t.panel.textContent.includes(message));
    assert.doesNotMatch(t.panel.textContent, /Start again\./);
    const retry = t.button("Sign in again");
    assert.equal(retry.className, "button secondary");
    assert.equal(retry.parentNode.parentNode.tagName, "DETAILS");
    assert.equal(retry.disabled, false);
  } finally { t.mount.dispose(); }
});

const devicePrompts = [
  ["Codex", "codex_cli", authJob({ sign_in_url: "https://auth.openai.com/codex/device", device_code: "ABCD-1234", requires_code: false })],
  ["Grok", "grok_cli", authJob({ sign_in_url: "https://accounts.x.ai/oauth2/device/?user_code=ABCD-1234", device_code: "ABCD-1234", requires_code: false })],
];
for (const [name, transport, prompt] of [
  ["Claude", "claude_agent_sdk", authJob()],
  ...devicePrompts,
]) test(`${name} sign-in controls follow saved progress`, async () => {
  const value = initial();
  value.harness.saved.settings.cli.worker = { ...cli(), transport };
  const completed = authJob({ phase: "completed", sign_in_url: null, requires_code: false });
  let job = null;
  const hook = (body, commit) => {
    if (body.action === "cli.auth.status") return authStatus({ transport, installed: true,
      account_status: job?.phase === "completed" ? "sign_in_completed" : "not_checked", jobs: job ? [job] : [] });
    if (body.action === "cli.auth.start") {
      job = authJob({ phase: "starting", sign_in_url: null, requires_code: false });
      return { schema_version: 1, job };
    }
    if (body.action === "cli.auth.complete") { job = completed; return { schema_version: 1, job }; }
    return commit();
  };
  const t = harness({ value, hook, initialPath: "cli" });
  await settle();
  const start = t.button("Sign in"), recheck = t.button("Check saved sign-in status");
  assert.equal(start.className, "button primary");
  assert.equal(start.disabled, false);
  assert.equal(recheck.parentNode.parentNode.tagName, "DETAILS");
  assert.deepEqual(t.effects(), []);
  start.click(); await settle();
  assert.equal(start.hidden, true);
  assert.ok(t.panel.textContent.includes(`Getting the ${name} sign-in page ready…`));
  job = prompt; recheck.click(); await settle();
  const open = all(t.panel).find(node => node.tagName === "A" && node.href === prompt.sign_in_url);
  assert.equal(open.textContent, "1. Open the sign-in page");
  assert.equal(open.hidden, false);
  assert.equal(t.button("Cancel sign-in").hidden, false);
  const code = t.field("Sign-in authorization code"), submit = t.button("3. Submit");
  if (prompt.requires_code) {
    assert.equal(code.parentNode.children[0].textContent, "2. Paste the code here");
    assert.ok(all(t.panel).indexOf(open) < all(t.panel).indexOf(code));
    assert.ok(all(t.panel).indexOf(code) < all(t.panel).indexOf(submit));
    assert.ok(t.panel.textContent.includes("Finish signing in to Claude using the steps below."));
    assert.equal(submit.hidden, false);
    t.set("Sign-in authorization code", "test-only-code"); submit.click();
  } else {
    assert.equal(code.parentNode.hidden, true);
    assert.equal(submit.hidden, true);
    if (name === "Grok") {
      assert.ok(t.panel.textContent.includes("Approve the sign-in in your browser."));
      assert.ok(t.panel.textContent.includes("Your code, if asked: ABCD-1234"));
      assert.equal(t.panel.textContent.includes("Enter this code"), false);
    } else {
      assert.ok(t.panel.textContent.includes("2. Enter this code on the sign-in page: ABCD-1234."));
      assert.ok(t.panel.textContent.includes("Finish signing in to Codex in your browser. This page checks for completion automatically."));
    }
    job = completed; recheck.click();
  }
  await settle();
  assert.ok(t.panel.textContent.includes(finishedSignInText));
  assert.equal(t.button("Use this model for chat").className, "button primary");
  assert.equal(t.button("Sign in again").parentNode.parentNode.tagName, "DETAILS");
  assert.equal(recheck.className, "button secondary");
  assert.equal(open.hidden, true);
  t.mount.dispose();
  const reopened = harness({ value, hook, initialPath: "cli" }); await settle();
  assert.ok(reopened.panel.textContent.includes(savedSignInText));
  assert.equal(reopened.button("Sign in again").className, "button secondary");
  assert.deepEqual(reopened.effects(), []);
  reopened.mount.dispose();
});

for (const [name, transport, waiting] of devicePrompts) {
  test(`${name} keeps the device code visible during sign-in cleanup`, async () => {
    let job = waiting;
    const t = harness({ hook(body, commit) {
      if (body.action === "cli.auth.status") return authStatus({ transport, installed: true, jobs: [job] });
      return commit();
    } });
    try {
      await settle(); t.set("Connection path", "cli"); t.set("AI account", transport); await settle();
      assert.match(t.panel.textContent, /ABCD-1234/);
      job = { ...job, phase: "running" };
      t.button("Check saved sign-in status").click(); await settle();
      assert.ok(t.panel.textContent.includes("Your code, if asked: ABCD-1234"));
      assert.ok(t.panel.textContent.includes(`Finishing sign-in to ${name}…`));
      assert.equal(t.button("3. Submit").hidden, true);
      job = { ...job, phase: "completed", sign_in_url: null, device_code: null };
      t.button("Check saved sign-in status").click(); await settle();
      assert.equal(t.panel.textContent.includes("ABCD-1234"), false);
      assert.ok(t.panel.textContent.includes(finishedSignInText));
    } finally { t.mount.dispose(); }
  });
  test(`${name} start and cancel failures describe checking status without code submission`, async () => {
    let job = null;
    const t = harness({ hook(body, commit) {
      if (body.action === "cli.auth.status") return authStatus({ transport, installed: true, jobs: job ? [job] : [] });
      if (["cli.auth.start", "cli.auth.cancel"].includes(body.action)) throw new Error("lost response");
      return commit();
    } });
    const message = "Could not confirm sign-in. Use Check saved sign-in status before trying again.";
    try {
      await settle(); t.set("Connection path", "cli"); t.set("AI account", transport); await settle();
      t.button("Sign in").click(); await settle();
      assert.ok(all(t.panel).some(node => node.textContent === message));
      job = waiting;
      t.button("Check saved sign-in status").click(); await settle();
      t.button("Cancel sign-in").click(); await settle();
      assert.ok(all(t.panel).some(node => node.textContent === message));
      assert.equal(t.button("3. Submit").hidden, true);
    } finally { t.mount.dispose(); }
  });
}

test("CLI sign-in reconciles a lost submit response automatically without replaying", async () => {
  let submitted = false;
  const t = harness({ hook(body, commit) {
    if (body.action === "cli.auth.start") return { schema_version: 1, job: authJob() };
    if (body.action === "cli.auth.complete") { submitted = true; throw new Error("lost acknowledgement"); }
    if (body.action === "cli.auth.status" && submitted) return authStatus({ transport: "claude_agent_sdk", installed: true,
      account_status: "sign_in_completed", jobs: [authJob({ phase: "completed", requires_code: false, sign_in_url: null })] });
    return commit();
  } }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk");
  assert.deepEqual(t.effects(), []);
  t.button("Sign in").click(); await settle(); assert.deepEqual(t.effects()[0], { action: "cli.auth.start", transport: "claude_agent_sdk", role: "worker", confirmed: true });
  const link = all(t.panel).find(node => node.tagName === "A" && node.href === authJob().sign_in_url); assert.ok(link); assert.equal(link.rel, "noopener noreferrer");
  t.set("Sign-in authorization code", "test-only-code"); t.button("3. Submit").click(); await settle();
  assert.equal(t.field("Sign-in authorization code").value, ""); assert.equal(t.panel.textContent.includes("test-only-code"), false);
  assert.equal(t.calls.filter(row => row.action === "cli.auth.complete").length, 1);
  assert.equal(link.hidden, true); assert.ok(t.panel.textContent.includes(finishedSignInText)); t.mount.dispose();
});

test("CLI auth rejects unofficial link and clears authorization input when path changes", async () => {
  const t = harness({ hook(body, commit) { return body.action === "cli.auth.start" ? { schema_version: 1, job: authJob({ sign_in_url: "https://malicious.invalid/login" }) } : commit(); } }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk");
  t.button("Sign in").click(); await settle(); assert.equal(all(t.panel).find(node => node.tagName === "A").hidden, true); assert.match(t.panel.textContent, /Could not confirm sign-in/);
  t.set("Sign-in authorization code", "not-for-next-path"); t.set("Connection path", "local"); assert.equal(t.field("Sign-in authorization code").value, ""); t.mount.dispose();
});

test("Claude opens the validated browser page from the sign-in click and keeps a reopen link", async () => {
  const waiting = authJob(), opened = [], navigated = [];
  let openDuringClick = false, job = null;
  const popup = { closed: false, opener: {}, location: { replace: url => navigated.push(url) }, close() { this.closed = true; } };
  const t = harness({ defaultView: { open(...args) { assert.equal(openDuringClick, true); opened.push(args); return popup; } },
    hook(body, commit) {
      if (body.action === "cli.auth.start") {
        job = authJob({ phase: "starting", sign_in_url: null, requires_code: false });
        return { schema_version: 1, job };
      }
      if (body.action === "cli.auth.status" && job) return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [job] });
      return commit();
    } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    openDuringClick = true; t.button("Sign in").click(); openDuringClick = false; await settle();
    assert.deepEqual(opened, [["about:blank", "_blank"]]);
    assert.equal(popup.opener, null);
    assert.deepEqual(navigated, []);
    const link = all(t.panel).find(node => node.tagName === "A" && node.textContent === "1. Open the sign-in page");
    assert.equal(link.hidden, true);
    job = waiting; t.button("Check saved sign-in status").click(); await settle();
    assert.deepEqual(navigated, [waiting.sign_in_url]);
    assert.equal(link.textContent, "Open the sign-in page again");
    assert.equal(link.className, "button primary");
    assert.equal(link.hidden, false);
  } finally { t.mount.dispose(); }
});

function mockAuthClock(t, wallSkew = 0) {
  const timers = new Map(), set = globalThis.setTimeout, clear = globalThis.clearTimeout, originalNow = Date.now;
  let now = 0;
  Date.now = () => 1780000000000 + wallSkew + now;
  globalThis.setTimeout = (callback, delay, ...args) => {
    if (!delay) return set(callback, delay, ...args);
    const timer = { unref() {} }; timers.set(timer, { callback, at: now + delay }); return timer;
  };
  globalThis.clearTimeout = timer => { if (!timers.delete(timer)) clear(timer); };
  t.after(() => { Date.now = originalNow; globalThis.setTimeout = set; globalThis.clearTimeout = clear; });
  const advance = async elapsed => {
    const end = now + elapsed;
    while (timers.size) {
      const [timer, { callback, at }] = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (at > end) break;
      now = at; timers.delete(timer); callback(); await Promise.resolve();
    }
    now = end; await settle();
  };
  advance.view = { performance: { now: () => now } };
  return advance;
}

test("Grok explains a missing browser prompt after 30 seconds and leaves Cancel available", async (testContext) => {
  const advance = mockAuthClock(testContext);
  const [, transport, waiting] = devicePrompts[1];
  let started = false, pageReady = false;
  const job = () => {
    const elapsed_seconds = Math.floor(advance.view.performance.now() / 1000);
    return pageReady ? waiting : authJob({ phase: "starting", sign_in_url: null, requires_code: false,
      elapsed_seconds, seconds_remaining: 600 - elapsed_seconds });
  };
  const t = harness({ defaultView: advance.view, hook(body, commit) {
    if (body.action === "cli.auth.start") { started = true; return { schema_version: 1, job: job() }; }
    if (body.action === "cli.auth.status") return authStatus({ transport, installed: true, jobs: started ? [job()] : [] });
    return commit();
  } });
  const delayed = "The sign-in page has not appeared yet. If this continues, cancel, update the account software and try again.";
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", transport); await settle();
    t.button("Sign in").click(); await settle();
    await advance(29000);
    assert.ok(t.panel.textContent.includes("Getting the Grok sign-in page ready…"));
    assert.equal(t.panel.textContent.includes(delayed), false);
    await advance(1000);
    assert.ok(t.panel.textContent.includes(delayed));
    assert.equal(t.button("Cancel sign-in").hidden, false);
    assert.equal(t.button("Cancel sign-in").disabled, false);
    pageReady = true;
    t.button("Check saved sign-in status").click(); await settle();
    assert.equal(t.panel.textContent.includes(delayed), false);
    assert.ok(t.panel.textContent.includes("Approve the sign-in in your browser."));
  } finally { t.mount.dispose(); }
});

test("Claude pasted code survives multiple auth poll intervals and submits once", async (testContext) => {
  const advance = mockAuthClock(testContext);
  const waiting = authJob(), completed = authJob({ phase: "completed", sign_in_url: null, requires_code: false });
  let accountJob = null;
  const t = harness({ defaultView: advance.view, hook(body, commit) {
    if (body.action === "cli.auth.start") { accountJob = waiting; return { schema_version: 1, job: waiting }; }
    if (body.action === "cli.auth.complete") return { schema_version: 1, job: completed };
    if (body.action === "cli.auth.status" && accountJob) return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [accountJob] });
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    t.button("Sign in").click(); await settle();
    const code = t.field("Sign-in authorization code"), submit = t.button("3. Submit");
    const statusReads = t.calls.filter(call => call.action === "cli.auth.status").length;
    t.documentRef.activeElement = code;
    await advance(5000);
    t.set("Sign-in authorization code", "private-test-code");
    for (let interval = 0; interval < 3; interval++) {
      t.documentRef.activeElement = interval === 0 ? code : null;
      await advance(5000);
      assert.equal(code.value, "private-test-code");
      assert.equal(submit.disabled, false);
    }
    assert.equal(t.calls.filter(call => call.action === "cli.auth.status").length, statusReads + 4);
    t.button("Check saved sign-in status").click(); await settle();
    assert.equal(code.value, "private-test-code");
    submit.click(); await settle();
    assert.equal(code.value, "");
    assert.deepEqual(t.calls.filter(call => call.action === "cli.auth.complete"),
      [{ action: "cli.auth.complete", job_id: waiting.job_id, code: "private-test-code" }]);
    assert.ok(t.panel.textContent.includes(finishedSignInText));
  } finally { t.mount.dispose(); }
});

test("Claude clears replaced drafts and adopts new attempts after completion", async () => {
  let job = authJob({ job_id: "attempt-a" });
  const t = harness({ hook(body, commit) {
    if (body.action === "cli.auth.status") return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [job] });
    if (body.action === "cli.auth.complete") {
      job = authJob({ job_id: body.job_id, phase: "completed", sign_in_url: null, requires_code: false });
      return { schema_version: 1, job };
    }
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    const code = t.field("Sign-in authorization code"), submit = t.button("3. Submit");
    t.set("Sign-in authorization code", "draft-a");
    job = authJob({ job_id: "attempt-b" });
    t.button("Check saved sign-in status").click(); await settle();
    assert.equal(code.value, "");
    submit.click(); await settle();
    assert.deepEqual(t.effects(), []);
    t.set("Sign-in authorization code", "draft-b"); submit.click(); await settle();
    assert.deepEqual(t.effects(), [{ action: "cli.auth.complete", job_id: "attempt-b", code: "draft-b" }]);
    assert.ok(t.panel.textContent.includes(finishedSignInText));
    job = authJob({ job_id: "attempt-c" });
    t.button("Check saved sign-in status").click(); await settle();
    assert.equal(submit.hidden, false);
    assert.equal(code.value, "");
    assert.match(t.panel.textContent, /Finish signing in to Claude using the steps below/);
  } finally { t.mount.dispose(); }
});

test("Claude polling notices completion elsewhere while a code has focus and text", async (testContext) => {
  const advance = mockAuthClock(testContext);
  let job = authJob();
  const t = harness({ defaultView: advance.view, hook(body, commit) {
    if (body.action === "cli.auth.status") return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [job] });
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    const code = t.field("Sign-in authorization code");
    t.documentRef.activeElement = code;
    t.set("Sign-in authorization code", "draft-from-first-tab");
    job = authJob({ phase: "completed", sign_in_url: null, requires_code: false });
    await advance(5000);
    assert.equal(code.value, "");
    assert.equal(t.button("3. Submit").hidden, true);
    assert.ok(t.panel.textContent.includes(finishedSignInText));
    assert.deepEqual(t.effects(), []);
  } finally { t.mount.dispose(); }
});

test("Claude countdown uses seconds remaining with a skewed browser clock and clears on server expiry", async (testContext) => {
  const advance = mockAuthClock(testContext, -3600000);
  let started = false;
  const job = () => {
    const seconds = Math.max(0, 63 - Math.floor(advance.view.performance.now() / 1000));
    return seconds ? authJob({ seconds_remaining: seconds }) : authJob({ phase: "timeout", seconds_remaining: 0,
      sign_in_url: null, requires_code: false });
  };
  const t = harness({ defaultView: advance.view, hook(body, commit) {
    if (body.action === "cli.auth.start") { started = true; return { schema_version: 1, job: job() }; }
    if (body.action === "cli.auth.status" && started) return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [job()] });
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    t.button("Sign in").click(); await settle();
    const code = t.field("Sign-in authorization code");
    t.documentRef.activeElement = code;
    t.set("Sign-in authorization code", "unsubmitted-draft");
    await advance(0);
    assert.match(t.panel.textContent, /Time left: 1 minute and 3 seconds\./);
    await advance(62000);
    assert.match(t.panel.textContent, /Time left: 1 second\./);
    await advance(1000);
    assert.match(t.panel.textContent, /This sign-in ran out of time\. Start again\./);
    assert.equal(t.button("Sign in").disabled, false);
    assert.equal(t.button("3. Submit").hidden, true);
    assert.equal(code.value, "");
    assert.deepEqual(t.effects().map(effect => effect.action), ["cli.auth.start"]);
  } finally { t.mount.dispose(); }
});

for (const [outcome, phase, errorCode, message, retry] of [
  ["completed", "completed", null, finishedSignInText, false],
  ["worker failure", "failed", null, "The sign-in could not finish. Start again.", false],
  ["cancelled", "cancelled", null, "Sign-in was cancelled.", false],
  ["invalid format", null, "models.cli_auth.code_invalid", "Paste the complete sign-in code without spaces or line breaks.", true],
  ["attempt missing", null, "models.cli_auth.attempt_unavailable", "This sign-in is no longer running. Start again.", false],
  ["connection lost", null, "network", "The connection was lost. Check the sign-in again.", true],
  ["attempt expired", "timeout", null, "This sign-in ran out of time. Start again.", false],
]) test(`Claude submit resolves ${outcome} without another click`, async (testContext) => {
  const advance = mockAuthClock(testContext);
  const waiting = authJob(), terminal = authJob({ phase, sign_in_url: null, requires_code: false });
  let submitted = false;
  const t = harness({ defaultView: advance.view, hook(body, commit) {
    if (body.action === "cli.auth.start") return { schema_version: 1, job: waiting };
    if (body.action === "cli.auth.complete") {
      submitted = true;
      if (errorCode) throw Object.assign(new Error("private provider text"), { code: errorCode });
      if (phase === "failed") return { schema_version: 1, job: { ...terminal, phase: "running" } };
      return { schema_version: 1, job: terminal };
    }
    if (body.action === "cli.auth.status" && submitted) {
      if (errorCode === "network") throw new Error("connection lost");
      return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [terminal] });
    }
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    t.button("Sign in").click(); await settle();
    t.set("Sign-in authorization code", "private-test-code");
    t.button("3. Submit").click(); await settle();
    if (phase === "failed") await advance(5000);
    assert.ok(t.panel.textContent.includes(message));
    assert.equal(t.field("Sign-in authorization code").value, "");
    assert.equal(t.panel.textContent.includes("private"), false);
    assert.equal(t.panel.textContent.includes("The code was not accepted."), false);
    assert.equal(t.button("3. Submit").hidden, !retry);
    if (!retry && phase !== "completed") assert.equal(t.button("Sign in").disabled, false);
  } finally { t.mount.dispose(); }
});

test("hardware reads remain explicit and never infer absence of GPUs from an empty map", async () => {
  const resourceValue = { state: "available", freshness: "fresh", observed_at_ns: 1, logical_cpu_count: 8, ram_total_bytes: 16 * 1073741824, ram_available_bytes: 8 * 1073741824, process_count: 1, disk_read_bytes_cumulative: 0, disk_write_bytes_cumulative: 0, network_receive_bytes_cumulative: 0, network_send_bytes_cumulative: 0, vram_used_bytes_by_device: {} };
  const t = harness({ resourceValue: { schema_version: 1, host: resourceValue, gpu: { state: "available", source: "nvidia-smi", scope: "visible_nvidia_devices", observed_at_ns: 1, devices: [], reason: null } } }); await settle(); t.set("Connection path", "local"); assert.equal(t.calls.some(row => row.action === "resources.hardware"), false);
  t.button("Check hardware").click(); await settle(); assert.match(t.panel.textContent, /8 logical CPUs/); assert.match(t.panel.textContent, /does not rule out other GPUs/);
  assert.equal(t.calls.filter(row => row.action === "resources.hardware").length, 1); t.mount.dispose();
});


test("Claude resume checks the server before declaring an overdue attempt", async (testContext) => {
  const advance = mockAuthClock(testContext);
  let release, resuming = false;
  const waiting = authJob({ seconds_remaining: 6 });
  const completed = authJob({ phase: "completed", sign_in_url: null, requires_code: false });
  const t = harness({ defaultView: advance.view, hook(body, commit) {
    if (body.action === "cli.auth.status") {
      if (!resuming) return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [waiting] });
      return new Promise(resolve => { release = () => resolve(authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [completed] })); });
    }
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    const statusReads = () => t.calls.filter(row => row.action === "cli.auth.status").length;
    const beforeSuspend = statusReads();
    t.mount.suspend(); await advance(15000);
    assert.equal(statusReads(), beforeSuspend);
    resuming = true; t.mount.resume(); await settle();
    assert.equal(statusReads(), beforeSuspend + 1);
    assert.equal(t.panel.textContent.includes("This sign-in ran out of time."), false);
    assert.match(t.panel.textContent, /Checking sign-in status/);
    release(); await settle();
    assert.ok(t.panel.textContent.includes(finishedSignInText));
    await advance(10000);
    assert.equal(statusReads(), beforeSuspend + 1);
  } finally { t.mount.dispose(); }
});

test("Claude elapsed countdown with the server unreachable asks to check again", async (testContext) => {
  const advance = mockAuthClock(testContext);
  let offline = false;
  const waiting = authJob({ seconds_remaining: 2 });
  const t = harness({ defaultView: advance.view, hook(body, commit) {
    if (body.action === "cli.auth.status") {
      if (offline) throw new Error("offline");
      return authStatus({ transport: "claude_agent_sdk", installed: true, jobs: [waiting] });
    }
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk"); await settle();
    t.set("Sign-in authorization code", "draft");
    offline = true; await advance(2000);
    assert.match(t.panel.textContent, /Check the sign-in again\./);
    assert.equal(t.panel.textContent.includes("This sign-in ran out of time."), false);
    assert.equal(t.field("Sign-in authorization code").value, "");
    assert.equal(t.button("Check saved sign-in status").disabled, false);
  } finally { t.mount.dispose(); }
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
  let savedJob = null;
  const t = harness({ hook(body, commit) {
    if (body.action === "cli.auth.start") { savedJob = authJob({ role: body.role }); return { schema_version: 1, job: savedJob }; }
    if (body.action === "cli.auth.status") return authStatus({ transport: "claude_agent_sdk", installed: true,
      account_status: "not_checked", jobs: savedJob ? [savedJob] : [] });
    return commit();
  } }); await settle(); t.set("Connection path", "cli"); t.set("AI account", "claude_agent_sdk");
  assert.equal(t.field("Sign-in authorization code").maxLength, 4096); assert.match(t.panel.textContent, /share one login/);
  t.button("Sign in").click(); await settle(); t.set("Sign-in authorization code", "discard-on-switch");
  t.set("Sign-in profile", "reviewer"); assert.equal(t.field("Sign-in authorization code").value, ""); assert.equal(t.button("Cancel sign-in").hidden, true);
  assert.equal(t.button("Sign in").hidden, true);
  assert.match(t.panel.textContent, /A sign-in for Primary is in progress\. Finish or cancel it first\./);
  savedJob = authJob({ job_id: "auth-review", role: "reviewer" });
  t.button("Check saved sign-in status").click(); await settle(); assert.equal(t.button("3. Submit").hidden, false);
  savedJob = null;
  t.set("Sign-in profile", "worker"); t.set("Sign-in profile", "reviewer"); await settle(); t.button("Sign in").click(); await settle();
  const starts = t.calls.filter(row => row.action === "cli.auth.start"); assert.deepEqual(starts.map(row => row.role), ["worker", "reviewer"]);
  t.set("AI account", "grok_cli"); assert.match(t.panel.textContent, /separate Primary and Review/); assert.equal(t.button("Cancel sign-in").hidden, true); t.mount.dispose();
});

test("Codex Review waits for Primary and shows its own completion", async () => {
  const [, transport, waiting] = devicePrompts[0];
  let primary = waiting, review = null;
  const finish = job => ({ ...job, phase: "completed", sign_in_url: null, device_code: null });
  const t = harness({ hook(body, commit) {
    if (body.action === "cli.auth.status") return authStatus({ transport, installed: true,
      account_status: primary.phase === "completed" ? "sign_in_completed" : "not_checked",
      jobs: [primary, review].filter(Boolean) });
    if (body.action === "cli.auth.start") {
      assert.equal(body.role, "reviewer");
      review = { ...waiting, job_id: "auth-review", role: "reviewer" };
      return { schema_version: 1, job: review };
    }
    return commit();
  } });
  try {
    await settle(); t.set("Connection path", "cli"); await settle();
    t.set("Sign-in profile", "reviewer"); await settle();
    assert.equal(t.button("Sign in").hidden, true);
    assert.equal(t.button("Sign in").disabled, true);
    assert.match(t.panel.textContent, /A sign-in for Primary is in progress\. Finish or cancel it first\./);
    assert.deepEqual(t.effects(), []);
    primary = finish(primary);
    t.button("Check saved sign-in status").click(); await settle();
    t.button("Sign in").click(); await settle();
    review = finish(review);
    t.button("Check saved sign-in status").click(); await settle();
    assert.ok(t.panel.textContent.includes("Review sign-in finished. It is used when this account reviews work."));
    assert.equal(t.button("Use this model for chat").className, "button secondary");
    t.set("Sign-in profile", "worker"); await settle();
    assert.ok(t.panel.textContent.includes(savedSignInText));
    assert.equal(t.button("Use this model for chat").className, "button primary");
  } finally { t.mount.dispose(); }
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
  assert.match(fresh.field("Context budget (tokens)").parentNode.children[2].textContent, /Codex adds its own instructions/);
  fresh.button("Use this model for chat").click(); await settle();
  assert.equal(fresh.effects()[0].settings.cli.worker.context_tokens, 32768); fresh.mount.dispose();
  const value = initial(); value.harness.saved.settings.cli.worker = { ...cli(), context_tokens: 8192 };
  const saved = harness({ value }); await settle(); saved.set("Connection path", "cli");
  assert.equal(saved.field("Context budget (tokens)").value, "8192");
  assert.equal(saved.button("Use this model for chat").disabled, true);
  saved.set("Reasoning level", "medium");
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
  const t=harness();await settle();fillNew(t, false);t.set("Model ID","");
  t.button("Save and use for chat").click();await settle();
  assert.deepEqual(t.effects(), []);
  t.button("Check connection").click();await settle();
  t.button("Save and use for chat").click();await settle();
  const probe=t.calls.find(row=>row.action==="endpoints.check");
  assert.deepEqual(probe.model_ids,[]);
  assert.equal(t.value.saved.routes[0].model,"advertised/working");
  assert.match(t.panel.textContent,/Your next message will use this model/);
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
  }});await settle();fillNew(t);t.button("Save API key").click();await settle();t.button("Check connection").click();await settle();
  assert.equal(t.value.credentials.length,1);
  assert.equal(t.value.saved.routes.length,0);
  assert.equal(t.value.harness.saved.settings.primary_route_ref,undefined);
  assert.ok(!t.calls.some(row=>row.action==="endpoints.update"));
  assert.match(t.panel.textContent,/service is busy; retry later/);
  assert.match(t.panel.textContent,/Nothing was saved/);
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
  t.button("Check connection").click(); await settle();
  t.button("Save connection only").click(); await settle();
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
