import assert from "node:assert/strict";
import test from "node:test";
import { createWelcomeWorkspaceRenderer } from "../../src/agent_rocko/ui/welcome-workspace.js";

class Node {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.dataset = {}; this.listeners = {}; this._text = ""; this.value = ""; }
  set value(v) { this._value = this.tagName === "SELECT" && !this.children.some(n => n.value === v) ? "" : v; }
  get value() { return this._value; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(""); }
  append(...nodes) { for (const n of nodes) { n.parentNode = this; this.children.push(n); } }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(k, f) { (this.listeners[k] ||= []).push(f); }
  fire(k) { for (const f of this.listeners[k] || []) f({ target: this }); }
  click() { if (!this.disabled) this.fire("click"); }
  querySelectorAll(tag) { return all(this).filter(n => n.tagName === tag.toUpperCase()); }
  focus() {}
}
const all = n => n.children.flatMap(c => [c, ...all(c)]);
const settle = async () => { await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r)); };
function saved() {
  return { schema_version: 1, available: true, saved: { revision: 0, routes: [] }, credentials: [], provider_limits: {},
    harness: { saved: { revision: 0, settings: { cli: {}, provider_limits: {}, background_slots: null } },
      primary: {}, overridden: [], restart_required: false }, restart_required: false };
}
function resources() {
  return { schema_version: 1, host: { state: "unavailable", freshness: "unknown" },
    gpu: { state: "available", source: "nvidia-smi", scope: "visible_nvidia_devices", observed_at_ns: 100, reason: null,
      devices: [{ id: "GPU-test", name: "Sample GPU", vram_total_bytes: 24 * 1073741824, vram_free_bytes: 8 * 1073741824 }] } };
}
function harness({ snapshot = saved(), hardware = resources(), hook = null } = {}) {
  const panel = new Node("main"), calls = [], drafts = [], navigation = [];
  const renderer = createWelcomeWorkspaceRenderer({ panel: () => panel, documentRef: { createElement: tag => new Node(tag) },
    makeIdentity: () => "fixture", getPreferences: () => ({ ready: true, saving: false }), hideWelcome: () => {},
    prepareChat: text => { drafts.push(text); return true; }, navigate: (...route) => navigation.push(route),
    applicationClient: { invoke: async (path, options) => {
      calls.push({ path, ...options });
      if (hook) return hook(path, options);
      assert.equal(options.readOnly, true, "Welcome must not perform setup effects on load");
      if (options.body?.action === "cli.auth.status") return { schema_version: 1, available: true,
        providers: [{ transport: "codex_cli", installed: true, account_status: "not_checked", jobs: [] }] };
      return structuredClone(path.startsWith("/resources") ? hardware : snapshot);
    } },
  });
  const mount = renderer();
  const button = text => { const n = all(panel).find(n => n.tagName === "BUTTON" && n.textContent === text); assert.ok(n, text); return n; };
  return { panel, mount, calls, drafts, navigation, button };
}

test("after a restart with no route in the address, the app comes back to the last route it showed", async () => {
  // Source157 (P135O finding b): a self-install restart reopened the window on Welcome instead of the chat.
  const { readFileSync } = await import("node:fs");
  const vm = await import("node:vm");
  const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  const piece = (name) => {
    const start = source.indexOf(name);
    assert.ok(start >= 0, name);
    return source.slice(start, source.indexOf("\n}", start) + 2);
  };
  const code = ['const LAST_ROUTE_KEY = "agent-rocko.last-route";', piece("function safeStorageGet("),
    piece("function rememberedRoute("), piece("function rememberRoute("), piece("function routeFromHash(")].join("\n");
  const run = (hash, stored, showWelcome = true) => {
    const items = new Map(stored === undefined ? [] : [["agent-rocko.last-route", stored]]);
    const localStorage = { getItem: (key) => items.get(key) ?? null, setItem: (key, value) => items.set(key, value) };
    const context = vm.createContext({ window: { location: { hash } }, localStorage, uiState: { showWelcome },
      normalizeRoute: (workspaceId, tabId) => ({ workspaceId, tabId }) });
    vm.runInContext(code, context);
    return { route: { ...context.routeFromHash() }, items, context };
  };
  assert.deepEqual(run("", "chat/conversation").route, { workspaceId: "chat", tabId: "conversation" });
  assert.deepEqual(run("", undefined).route, { workspaceId: "welcome", tabId: "start" });
  assert.deepEqual(run("", undefined, false).route, { workspaceId: "home", tabId: "overview" });
  assert.deepEqual(run("#/work/workflows", "chat/conversation").route, { workspaceId: "work", tabId: "workflows" });
  for (const bad of ["javascript:alert(1)", "chat", "chat/conversation/extra", "../x/y", ""]) {
    assert.deepEqual(run("", bad).route, { workspaceId: "welcome", tabId: "start" }, bad);
  }
  const shown = run("", undefined);
  shown.context.rememberRoute({ workspaceId: "chat", tabId: "conversation" });
  assert.equal(shown.items.get("agent-rocko.last-route"), "chat/conversation");
  const broken = vm.createContext({ localStorage: { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } },
    window: { location: { hash: "" } }, uiState: { showWelcome: true }, normalizeRoute: (w, t) => ({ workspaceId: w, tabId: t }) });
  vm.runInContext(code, broken);
  assert.deepEqual({ ...broken.routeFromHash() }, { workspaceId: "welcome", tabId: "start" });
  assert.doesNotThrow(() => broken.rememberRoute({ workspaceId: "chat", tabId: "conversation" }));
  const activate = piece("function activateRoute(");
  assert.match(activate, /uiState\.route = normalized;[\s\S]*rememberRoute\(normalized\);/);
});

test("fresh Welcome observes only hardware and saved metadata, shows actual VRAM and all choices", async () => {
  const t = harness(); await settle();
  assert.deepEqual(t.calls.map(c => c.path), ["/models/fleet", "/resources?action=hardware"]);
  assert.deepEqual(t.calls[0].body, { action: "endpoints.status" });
  assert.match(t.panel.textContent, /first AI connection/);
  assert.match(t.panel.textContent, /8.0 GiB VRAM free \/ 24.0 GiB/);
  assert.match(t.panel.textContent, /Other GPU|visible NVIDIA/);
  assert.equal(t.button("Open Chat").hidden, true);
  const sections = t.panel.children[0].children;
  assert.ok(sections.findIndex(n => n.className === "welcome-chooser") < sections.findIndex(n => n.className.includes("welcome-hardware")));
  assert.ok(t.button("Choose a connection"));
  for (const label of ["Use an AI account", "Connect an API", "Use LM Studio", "Run on this computer"]) assert.equal(t.button(label).disabled, undefined);
  t.mount.dispose();
});

test("Welcome shortcuts navigate to real workspaces without sending, loading or installing", async () => {
  const t = harness(); await settle();
  for (const [label, route] of [["Chat with Rocko", ["chat", "conversation"]], ["AI connections", ["models", "connect"]], ["Find local models", ["models", "library"]], ["Load a model", ["models", "load"]], ["Active work", ["work", "active"]], ["Media library", ["media", "library"]], ["Video projects", ["projects", "video"]]]) {
    const link = all(t.panel).find(n => n.tagName === "BUTTON" && n.textContent.startsWith(label));
    assert.ok(link, label); link.click(); assert.deepEqual(t.navigation.at(-1), route);
  }
  assert.equal(t.calls.length, 2); assert.equal(t.drafts.length, 0); t.mount.dispose();
});

test("each Welcome choice opens the existing form at that path without setup side effects", async () => {
  const t = harness(); await settle();
  for (const [label, path] of [["Use an AI account", "cli"], ["Connect an API", "api"], ["Use LM Studio", "lmstudio"], ["Run on this computer", "local"]]) {
    t.button(label).click(); await settle();
    const select = all(t.panel).find(n => n.attributes["aria-label"] === "Connection path");
    assert.equal(select.value, path);
    t.mount.onProductState(); // Background product refresh must preserve the open form.
    assert.equal(select.value, path);
    t.button("Choose another way").click();
  }
  assert.ok(t.calls.every(c => c.readOnly));
  assert.ok(t.calls.every(c => c.path.startsWith("/resources") || ["endpoints.status", "cli.auth.status"].includes(c.body.action)));
  assert.equal(t.calls.filter(c => c.body?.action === "cli.auth.status").length, 1);
  t.mount.dispose();
});

test("unknown or malformed hardware keeps account/API paths and never invents GPU absence", async () => {
  for (const hardware of [null, { ...resources(), gpu: { ...resources().gpu, devices: [{ ...resources().gpu.devices[0], vram_free_bytes: -1 }] } }]) {
    const t = harness({ hardware }); await settle();
    assert.match(t.panel.textContent, /Hardware could not be checked/);
    assert.match(t.panel.textContent, /No CPU, GPU or memory capacity has been assumed/);
    assert.equal(t.panel.textContent.includes("No NVIDIA device visible"), false);
    assert.ok(t.button("Connect an API")); t.mount.dispose();
  }
});

test("busy system recommendation is advisory and never starts a load", async () => {
  const hardware = resources(); hardware.headroom = { state: "available", advisory_only: true, ram_headroom_bytes: 1073741824, suggested_action: "defer_new_batch" };
  const t = harness({ hardware }); await settle();
  assert.match(t.panel.textContent, /Your system is busy/);
  assert.match(t.panel.textContent, /1.0 GiB RAM after system reserves/);
  assert.ok(t.calls.every(c => c.readOnly)); t.mount.dispose();
});

test("Welcome lists dozens of discovered GPUs and describes selecting a group without pooling their VRAM", async () => {
  for (const count of [32, 64]) {
    const hardware = resources();
    hardware.gpu.devices = Array.from({ length: count }, (_, i) => ({
      id: `GPU-test-${i}`, name: `Lab card ${i + 1}`, vram_total_bytes: 24 * 1073741824, vram_free_bytes: 8 * 1073741824,
    }));
    const t = harness({ hardware }); await settle();
    const facts = all(t.panel).filter(n => n.className === "welcome-hardware-fact");
    assert.equal(facts.filter(n => n.textContent.startsWith("Lab card ")).length, count);
    assert.match(t.panel.textContent, new RegExp(`${count} visible NVIDIA GPUs`));
    assert.match(t.panel.textContent, /Choose your GPU group in Models > Load/);
    assert.match(t.panel.textContent, /memory budgets remain per card/);
    assert.equal(t.panel.textContent.includes("roomiest"), false);
    assert.ok(t.calls.every(c => c.readOnly)); t.mount.dispose();
  }
});

test("selected AI offers a draft handoff; pending restart never claims chat is ready", async () => {
  for (const restart of [false, true]) {
    const snapshot = saved(); snapshot.harness.primary = { configured_cli_transport: "grok_cli", loaded_transport: "grok_cli" };
    snapshot.harness.restart_required = restart;
    const t = harness({ snapshot }); await settle();
    assert.equal(t.button("Open Chat").hidden, restart);
    assert.equal(t.button("Let Rocko guide my setup").hidden, restart);
    assert.equal(t.button("Choose a connection").hidden, !restart);
    assert.equal(t.button("Talk to Rocko").disabled, restart);
    if (restart) assert.match(t.panel.textContent, /Shut down and reopen/);
    else {
      t.button("Let Rocko guide my setup").click();
      assert.equal(t.drafts.length, 1); assert.match(t.drafts[0], /system resources/);
      assert.deepEqual(t.navigation, [["chat", "conversation"]]);
    }
    assert.ok(t.calls.every(c => c.readOnly)); t.mount.dispose();
  }
});

test("unavailable saved status never enables chat from stale loaded metadata", async () => {
  const snapshot = saved(); snapshot.available = false;
  snapshot.harness.primary = { configured_cli_transport: "grok_cli", loaded_transport: "grok_cli" };
  const t = harness({ snapshot }); await settle();
  assert.equal(t.button("Open Chat").hidden, true);
  assert.equal(t.button("Talk to Rocko").disabled, true);
  assert.equal(t.button("Choose a connection").hidden, false);
  assert.ok(t.calls.every(call => call.readOnly)); t.mount.dispose();
});

test("suspend/resume rejects late old observations and disposed Welcome cannot mutate", async () => {
  const pending = [];
  const t = harness({ hook: (path, options) => new Promise(resolve => pending.push({ path, options, resolve })) });
  t.mount.suspend(); assert.ok(pending.every(p => p.options.signal.aborted));
  t.mount.resume();
  pending[2].resolve(saved()); pending[3].resolve(resources()); await settle();
  const latest = t.panel.textContent;
  pending[0].resolve({ schema_version: 1, available: false }); pending[1].resolve(null); await settle();
  assert.equal(t.panel.textContent, latest);
  t.mount.dispose(); t.mount.resume(); assert.equal(pending.length, 4);
});

test("first model save enables Talk to Rocko in the open Welcome page", async () => {
  const snapshot = saved();
  const t = harness({hook(path, {body}) {
    if (path.startsWith("/resources")) return resources();
    if (body.action === "endpoints.status") return structuredClone(snapshot);
    if (body.action === "cli.auth.status") return {schema_version:1, available:true, providers:[]};
    assert.equal(body.action, "endpoints.harness_save");
    snapshot.harness.saved = {revision:1, settings:structuredClone(body.settings)};
    snapshot.harness.primary = {configured_cli_transport:body.settings.cli.worker.transport,
      loaded_transport:body.settings.cli.worker.transport, apply_mode:"live"};
    snapshot.primary_chat_ready = true;
    return {schema_version:1, saved:snapshot.harness.saved, primary_apply_mode:"live", restart_fields:[]};
  }});
  await settle();
  assert.equal(t.button("Open Chat").hidden, true);
  t.button("Use an AI account").click(); await settle();
  t.button("Use this model for chat").click(); await settle();
  assert.equal(t.button("Open Chat").hidden, false);
  assert.equal(t.button("Use this model for chat").disabled, true);
  assert.match(t.panel.textContent, /Ready to try a message/);
  assert.match(t.panel.textContent, /No account or model was contacted/);
  t.button("Open Chat").click();
  assert.deepEqual(t.navigation.at(-1), ["chat", "conversation"]);
  t.mount.dispose();
});

test("Welcome restores saved Claude Opus and High whenever the saved account is selected", async () => {
  const snapshot = saved();
  snapshot.harness.saved.settings.cli.worker = { transport: "claude_agent_sdk", model: "opus",
    reasoning_effort: "high", context_tokens: 16384, capacity: 1 };
  snapshot.harness.primary = { configured_cli_transport: "claude_agent_sdk", loaded_transport: "claude_agent_sdk" };
  snapshot.cli_model_catalogs = { claude_agent_sdk: { models: [
    { model: "opus", display_name: "Opus", reasoning_efforts: ["medium", "high"] }
  ] } };
  const t = harness({ snapshot });
  const field = label => all(t.panel).find(n => n.attributes["aria-label"] === label);
  const set = (label, value, event = "change") => { field(label).value = value; field(label).fire(event); };
  const save = () => t.button("Use this model for chat");
  const isCurrent = () => all(t.panel).some(n => n.textContent === "This is your current chat model." && !n.hidden);
  const assertSaved = () => {
    assert.equal(field("AI account").value, "claude_agent_sdk");
    assert.equal(field("Model").value, "opus");
    assert.equal(field("Reasoning level").value, "high");
    assert.equal(field("Context budget (tokens)").value, "16384");
    assert.equal(save().disabled, true);
    assert.equal(isCurrent(), true);
  };
  try {
    await settle(); t.button("Use an AI account").click(); await settle(); assertSaved();
    set("Reasoning level", "medium"); assert.equal(save().disabled, false); assert.equal(isCurrent(), false);
    set("Reasoning level", "high"); assertSaved();
    set("Context budget (tokens)", "32768", "input"); assert.equal(save().disabled, false);
    set("AI account", "codex_cli"); await settle();
    assert.equal(field("Model").value, "configured-default");
    assert.equal(field("Reasoning level").value, "");
    assert.equal(field("Context budget (tokens)").value, "32768");
    assert.equal(save().disabled, false);
    set("AI account", "claude_agent_sdk"); await settle(); assertSaved();
    save().fire("click"); await settle(); assert.ok(t.calls.every(call => call.readOnly));
    t.button("Choose another way").click();
    delete snapshot.cli_model_catalogs;
    t.button("Use an AI account").click(); await settle(); assertSaved();
    assert.equal(field("Model").children.find(n => n.value === "opus").textContent, "opus (saved)");
  } finally { t.mount.dispose(); }
});

test("missing Claude software keeps Welcome on Connect and opens the account setup", async () => {
  const snapshot = saved();
  snapshot.harness.primary = {configured_cli_transport:"claude_agent_sdk", loaded_transport:"claude_agent_sdk",
    installation_message:"Saved. Install Claude software to use it.", apply_mode:"live"};
  snapshot.primary_chat_ready = false;
  const t = harness({snapshot}); await settle();
  assert.equal(t.button("Talk to Rocko").disabled, true);
  assert.equal(t.button("Open Chat").hidden, true);
  assert.match(t.panel.textContent, /Saved\. Install Claude software to use it\./);
  t.button("Install Claude software").click(); await settle();
  assert.ok(t.button("Use this model for chat"));
  t.mount.dispose();
});
